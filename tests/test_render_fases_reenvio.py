"""Progresso por fases (a decodificação conta) e reenvio sem refazer.

1. As linhas do terminal do ComfyUI ("Decoding batch 41/85", do SeedVR2) viram progresso: a barra da Versão HD anda
   por fases com peso medido, em vez de chegar ao fim e parar. Os decodificadores comuns (VAEDecode, WanVideoDecode)
   e a montagem do vídeo também aparecem como fase.
2. O resultado pronto nunca é gerado de novo só porque a entrega falhou: o agente repete só o envio (30 s, 1, 2, 4 e
   8 min), e esgotado isso o arquivo fica guardado para o pedido ser só reenviado.
Tudo com ComfyUI, Modal e Solo Bot de mentira."""
import base64
import hashlib
import json
import socket
import struct
import sys
import threading
from datetime import datetime, timedelta
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ / "tools" / "solo_render"))
sys.path.insert(0, str(RAIZ / "tools" / "solo_render" / "nuvem"))

import agente  # noqa: E402
import config  # noqa: E402
import database  # noqa: E402
import progresso_comfy  # noqa: E402
import rodador  # noqa: E402
from comfy_cliente import Workflow  # noqa: E402
from database import Conta, RenderPedido, SessionLocal  # noqa: E402
from nucleo import fila_render, progresso_render  # noqa: E402

PASTA_WF = RAIZ / "tools" / "solo_render" / "workflows"
TOKEN = "tok-render"
AGORA = datetime(2026, 12, 4, 12, 0, 0)
HD = json.loads((PASTA_WF / "upscale_nuvem" / "workflow_api.json").read_text(encoding="utf-8-sig"))
MANIFESTO_HD = json.loads((PASTA_WF / "upscale_nuvem" / "manifesto.json").read_text(encoding="utf-8-sig"))
NO_SEEDVR2 = next(k for k, v in HD.items() if v.get("class_type") == "SeedVR2VideoUpscaler")


class Relogio:
    def __init__(self, t=0.0):
        self.t = t

    def __call__(self):
        return self.t


def _linha(acomp, texto):
    """Uma linha do terminal do ComfyUI, como o websocket a repassa (o print manda o texto e a quebra em separado)."""
    acomp.receber("logs", {"entries": [{"t": "2026-12-04T04:08:04", "m": texto}, {"t": "2026-12-04T04:08:04", "m": "\n"}],
                           "size": None})


# ══ 1. O leitor das linhas "Decoding batch N/M" ═════════════════════
@pytest.mark.parametrize("linha,esperado", [
    ("[04:08:04.723] 🎨 Decoding batch 2/8", ("decodificando", 2, 8)),
    ("Decoding batch 41/85", ("decodificando", 41, 85)),
    ("\x1b[32m[04:06:23.999] 🎨 Encoding batch 1/8\x1b[0m\n", ("codificando", 1, 8)),
    ("[04:07:46.701] 🎬 Upscaling batch 85/85", ("ampliando", 85, 85)),
    ("decoding BATCH 3 / 10", ("decodificando", 3, 10)),
    ("[04:18:45.478]  ━━━━━━━━ Phase 4: Post-processing ━━━━━━━━", ("montando", 0, 0)),
    ("[04:18:47.374] 📹 Post-processing batch 2/8", None),          # a montagem não tem lote que valha mostrar
    ("⚡ Decoded batch 3 in 14.2s", None),
    ("Decoding batch 9/8", None),                                    # lote maior que o total: linha estranha, não conta
    ("Decoding batch 0/8", None),
    ("Prompt executed in 209.76 seconds", None),
    ("", None), (None, None), (41, None),
])
def test_leitor_das_linhas_de_lote(linha, esperado):
    assert progresso_comfy.fase_da_linha(linha) == esperado


# ══ 2. A Versão HD: a configuração medida, fases com peso, e a barra nunca volta ═
def test_versao_hd_usa_a_configuracao_medida_em_04_12_2026():
    """A mais rápida das aprovadas no teste de 04/12/2026 (INFO.md): nada de offload nem de ladrilhos (a GPU tem 96 GB)
    e lotes de 65 quadros. O que define o resultado (modelo, resolução, cor, seed, sobreposição) não mudou."""
    vae = next(v["inputs"] for v in HD.values() if v["class_type"] == "SeedVR2LoadVAEModel")
    dit = next(v["inputs"] for v in HD.values() if v["class_type"] == "SeedVR2LoadDiTModel")
    up = HD[NO_SEEDVR2]["inputs"]
    assert (vae["encode_tiled"], vae["decode_tiled"], vae["offload_device"]) == (False, False, "none")
    assert (up["batch_size"], up["temporal_overlap"], up["uniform_batch_size"], up["offload_device"]) == (65, 3, True, "none")
    assert (up["batch_size"] - 1) % 4 == 0                             # o SeedVR2 exige 4n+1
    assert (dit["model"], dit["blocks_to_swap"], dit["offload_device"]) == ("seedvr2_ema_3b_fp8_e4m3fn.safetensors", 0, "none")
    assert (up["resolution"], up["color_correction"], up["seed"], vae["model"]) == (1080, "lab", 42, "ema_vae_fp16.safetensors")
    assert "torch_compile_args" not in vae and "torch_compile_args" not in dit   # compilar o VAE: só com cache em disco (INFO.md)



def test_manifesto_da_hd_traz_os_pesos_das_fases_e_o_tempo_por_segundo():
    fases = progresso_comfy.fases_do_manifesto(MANIFESTO_HD)
    assert [n for n, _ in fases] == ["preparando", "codificando", "ampliando", "decodificando", "montando"]
    pesos = dict(fases)
    assert pesos["decodificando"] == max(pesos.values())               # é a fase mais longa: por isso a barra parava
    assert MANIFESTO_HD["tempo_por_segundo_video_s"] > 0 and MANIFESTO_HD["tempo_fixo_s"] > 0
    assert progresso_comfy.fases_do_manifesto({"progresso": {"quadros_por_pedaco": 81}}) is None     # a danca2: só o laço
    assert progresso_comfy.fases_do_manifesto({}) is None and progresso_comfy.fases_do_manifesto(None) is None
    assert progresso_comfy.fases_do_manifesto({"progresso": {"fases": {"a": "x", "b": 0, "c": 2}}}) == [("c", 2.0)]


def test_fracao_por_fases_soma_as_fases_prontas_e_a_parte_da_atual():
    fases = [("preparando", 5), ("codificando", 20), ("ampliando", 15), ("decodificando", 50), ("montando", 10)]
    f = lambda etapa, lote=0, lotes=0: progresso_comfy.fracao_por_fases(etapa, lote, lotes, fases)   # noqa: E731
    teto = progresso_comfy.PESO_ATE_ENVIO
    assert f("preparando") == 0.0 and f("codificando", 1, 8) == round(teto * 0.05, 4)
    # "Decoding batch 41/85" sai quando o lote 41 COMEÇA: 40 prontos
    assert f("decodificando", 41, 85) == round(teto * (0.40 + 0.50 * 40 / 85), 4)
    assert f("decodificando", 85, 85) < f("montando") == round(teto * 0.90, 4) < teto
    assert f("decodificando") == round(teto * 0.40, 4)                 # sem lote: o início da fase
    assert f("emendando") is None                                      # etapa que não é do ComfyUI


def test_versao_hd_anda_por_fases_e_a_decodificacao_conta():
    relogio = Relogio()
    acomp = progresso_comfy.Acompanhamento(HD, "p1", relogio=relogio)
    fases = progresso_comfy.fases_do_manifesto(MANIFESTO_HD)
    assert acomp.amostradores == set() and acomp.montadores and NO_SEEDVR2 not in acomp.montadores
    vistos = []

    def ver():
        info = progresso_comfy.completar(acomp.resumo(), None, fases)
        vistos.append(info)
        return info
    acomp.receber("executing", {"node": "1", "prompt_id": "p1"})
    assert ver()["etapa"] == "preparando" and vistos[-1]["fracao"] == 0.02
    acomp.receber("executing", {"node": NO_SEEDVR2, "prompt_id": "p1"})
    lotes = 85
    for fase, por_lote in (("Encoding", 6.0), ("Upscaling", 3.4), ("Decoding", 14.0)):
        for n in range(1, lotes + 1):
            _linha(acomp, f"[04:06:23.999] 🎨 {fase} batch {n}/{lotes}")
            # a barra única do SeedVR2 (0 a 100, com pesos fixos dele) chega junto: não pode virar "gerando 37/100"
            acomp.receber("progress", {"node": NO_SEEDVR2, "value": 20 + n // 4, "max": 100, "prompt_id": "p1"})
            relogio.t += por_lote
            ver()
            if (fase, n) == ("Decoding", 41):
                meio = vistos[-1]
    assert (meio["etapa"], meio["lote"], meio["lotes"], meio["pedaco"]) == ("decodificando", 41, 85, 0)
    assert 0.45 < meio["fracao"] < 0.85                               # no meio da decodificação a barra está no meio dela
    # o que falta sai da velocidade real: faltam 44 lotes de 14 s e a montagem (com os pesos medidos, ~11 a 13 min)
    assert 44 * 14 * 0.7 < meio["restante_s"] < 44 * 14 * 1.6
    _linha(acomp, "[04:18:45.478]  ━━━━━━━━ Phase 4: Post-processing ━━━━━━━━")
    assert ver()["etapa"] == "montando" and vistos[-1]["lote"] == 0
    for no in sorted(acomp.montadores):                               # CreateVideo e SaveVideo: ainda é montar
        acomp.receber("executing", {"node": no, "prompt_id": "p1"})
        assert ver()["etapa"] == "montando"
    acomp.receber("executing", {"node": None, "prompt_id": "p1"})
    fim = ver()
    assert fim["etapa"] == "finalizando" and fim["fracao"] == progresso_comfy.PESO_ATE_ENVIO
    fracoes = [v["fracao"] for v in vistos]
    assert fracoes == sorted(fracoes) and fracoes[0] == 0.02 and fracoes[-1] < 1          # nunca volta, nunca passa de 95%
    etapas = [v["etapa"] for v in vistos]
    assert "gerando" not in etapas and etapas.count("decodificando") == 85
    # a decodificação ocupa a maior fatia da barra, como ocupa a maior fatia do tempo
    dec = [v["fracao"] for v in vistos if v["etapa"] == "decodificando"]
    assert dec[-1] - dec[0] > 0.3


def test_sem_pesos_no_manifesto_as_linhas_de_lote_usam_a_proporcao_padrao():
    acomp = progresso_comfy.Acompanhamento(HD, "p1", relogio=Relogio())
    _linha(acomp, "Decoding batch 5/10")
    info = progresso_comfy.completar(acomp.resumo())
    assert (info["etapa"], info["lote"], info["lotes"]) == ("decodificando", 5, 10)
    assert info["fracao"] == progresso_comfy.fracao_por_fases("decodificando", 5, 10, progresso_comfy.FASES_PADRAO)
    acomp.receber("executing", {"node": None, "prompt_id": "p1"})
    assert progresso_comfy.completar(acomp.resumo())["fracao"] == progresso_comfy.PESO_ATE_ENVIO


# ══ 3. Workflows com amostrador: decodificar e montar também são fases ═
WF_WAN = {"1": {"class_type": "WanVideoSampler", "inputs": {"steps": 6, "image_embeds": ["0", 0]}},
          "2": {"class_type": "WanVideoDecode", "inputs": {"samples": ["1", 0]}},
          "3": {"class_type": "VHS_VideoCombine", "inputs": {"images": ["2", 0]}},
          "4": {"class_type": "WanVideoModelLoader", "inputs": {}},
          "5": {"class_type": "WanVideoVAELoader", "inputs": {}}}
WF_LACO = {"240": {"class_type": "LoadVideo", "inputs": {"file": "x.mp4"}},
           "672:597": {"class_type": "SamplerCustom", "inputs": {"sigmas": ["1", 0], "latent_image": ["2", 0]}},
           "672:605": {"class_type": "VAEDecode", "inputs": {"samples": ["672:597", 0]}},
           "245": {"class_type": "CreateVideo", "inputs": {}}, "246": {"class_type": "SaveVideo", "inputs": {}}}


def _amostrar(acomp, relogio, no, passos=6):
    acomp.receber("executing", {"node": no, "prompt_id": "p1"})
    for passo in range(1, passos + 1):
        relogio.t += 10
        acomp.receber("progress", {"node": no, "value": passo, "max": passos, "prompt_id": "p1"})


def test_decodificar_e_montar_aparecem_depois_do_ultimo_passo():
    relogio = Relogio()
    acomp = progresso_comfy.Acompanhamento(WF_WAN, "p1", relogio=relogio)
    assert (acomp.amostradores, acomp.decodificadores, acomp.montadores) == ({"1"}, {"2"}, {"3"})   # carregador não é fase
    acomp.receber("executing", {"node": "2", "prompt_id": "p1"})       # antes de gerar, um decodificador não é "o fim"
    assert acomp.resumo()["etapa"] == "preparando"
    _amostrar(acomp, relogio, "1")
    gerando = progresso_comfy.completar(acomp.resumo())
    acomp.receber("executing", {"node": "2", "prompt_id": "p1"})
    dec = progresso_comfy.completar(acomp.resumo())
    assert dec["etapa"] == "decodificando" and dec["fracao"] > gerando["fracao"] - 1e-9 and dec["restante_s"] is None
    # decodificação em ladrilhos: a barra do nó diz em que ladrilho está
    acomp.receber("progress", {"node": "2", "value": 11, "max": 40, "prompt_id": "p1"})
    ladrilho = progresso_comfy.completar(acomp.resumo())
    assert (ladrilho["etapa"], ladrilho["lote"], ladrilho["lotes"]) == ("decodificando", 12, 40) and ladrilho["pedaco"] == 1
    acomp.receber("executing", {"node": "3", "prompt_id": "p1"})
    montar = progresso_comfy.completar(acomp.resumo())
    assert montar["etapa"] == "montando" and ladrilho["fracao"] < montar["fracao"] < 0.98
    acomp.receber("executing", {"node": None, "prompt_id": "p1"})
    assert acomp.resumo()["etapa"] == "finalizando"


def test_no_laco_decodificar_entre_pedacos_nao_e_o_fim():
    relogio = Relogio()
    acomp = progresso_comfy.Acompanhamento(WF_LACO, "p1", relogio=relogio)
    _amostrar(acomp, relogio, "672:597")
    acomp.receber("executing", {"node": "672:605", "prompt_id": "p1"})
    entre = progresso_comfy.completar(acomp.resumo(), 3)               # 1 de 3 pedaços: decodifica e segue gerando
    assert (entre["etapa"], entre["pedaco"], entre["pedacos"]) == ("decodificando", 1, 3)
    assert entre["fracao"] == round(0.05 + 0.85 / 3, 4)
    _amostrar(acomp, relogio, "672:647.0.1.672:597")                   # a volta seguinte: cópia do nó, outro id
    acomp.receber("executing", {"node": "672:647.0.1.672:605", "prompt_id": "p1"})
    assert acomp.resumo()["etapa"] == "decodificando" and acomp.resumo()["pedaco"] == 2
    _amostrar(acomp, relogio, "672:647.0.2.672:597")
    acomp.receber("executing", {"node": "672:647.0.2.672:605", "prompt_id": "p1"})
    ultimo = progresso_comfy.completar(acomp.resumo(), 3)
    assert ultimo["etapa"] == "decodificando" and ultimo["fracao"] > 0.9
    acomp.receber("executing", {"node": "246", "prompt_id": "p1"})
    assert progresso_comfy.completar(acomp.resumo(), 3)["etapa"] == "montando"


# ══ 4. O websocket: o ouvinte pede as linhas do terminal e as recebe ═
class ComfyComTerminal(threading.Thread):
    """Um ComfyUI de mentira: aceita o websocket, espera o PATCH /internal/logs/subscribe e só então manda as linhas."""

    def __init__(self, mensagens):
        super().__init__(daemon=True)
        self.mensagens, self.assinatura, self.fim = mensagens, None, threading.Event()
        self.servidor = socket.socket()
        self.servidor.bind(("127.0.0.1", 0))
        self.servidor.listen(4)
        self.porta = self.servidor.getsockname()[1]

    @staticmethod
    def _quadro(corpo: bytes) -> bytes:
        n = len(corpo)
        return bytes([0x81]) + (bytes([n]) if n < 126 else bytes([126]) + struct.pack(">H", n)) + corpo

    @staticmethod
    def _cabecalho(c) -> bytes:
        pedido = b""
        while b"\r\n\r\n" not in pedido:
            pedido += c.recv(4096)
        return pedido

    def run(self):
        ws, _ = self.servidor.accept()
        pedido = self._cabecalho(ws).decode()
        chave = next(l.split(":", 1)[1].strip() for l in pedido.split("\r\n") if l.lower().startswith("sec-websocket-key"))
        aceite = base64.b64encode(hashlib.sha1((chave + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest()).decode()
        ws.sendall(f"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: {aceite}\r\n\r\n".encode())
        ws.sendall(self._quadro(json.dumps({"type": "status", "data": {"sid": "x"}}).encode()))
        http, _ = self.servidor.accept()                           # o pedido das linhas chega depois do 1º quadro
        bruto = self._cabecalho(http)
        cabeca, _, corpo = bruto.partition(b"\r\n\r\n")
        tamanho = int(next(l.split(b":")[1] for l in cabeca.split(b"\r\n") if l.lower().startswith(b"content-length")))
        while len(corpo) < tamanho:
            corpo += http.recv(4096)
        self.assinatura = (cabeca.split(b"\r\n")[0].decode(), json.loads(corpo))
        http.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
        http.close()
        for m in self.mensagens:
            ws.sendall(self._quadro(json.dumps(m).encode()))
        self.fim.wait(5)
        ws.close()
        self.servidor.close()


def test_ouvinte_assina_as_linhas_do_terminal_e_conta_o_lote():
    linhas = [{"type": "logs", "data": {"entries": [{"t": "x", "m": f"[04:08:0{n}.000] 🎨 Decoding batch {n}/8"},
                                                    {"t": "x", "m": "\n"}], "size": None}} for n in (1, 2, 3)]
    comfy = ComfyComTerminal([{"type": "executing", "data": {"node": NO_SEEDVR2, "prompt_id": "p1"}}] + linhas)
    comfy.start()
    acomp = progresso_comfy.Acompanhamento(HD, "p1")
    ouvinte = progresso_comfy.Ouvinte(f"http://127.0.0.1:{comfy.porta}", "solo-render", acomp.receber, espera_s=0.05)
    ouvinte.start()
    try:
        for _ in range(200):
            r = acomp.resumo()
            if r and r["lote"] == 3:
                break
            threading.Event().wait(0.02)
    finally:
        comfy.fim.set()
        ouvinte.parar()
    assert comfy.assinatura == ("PATCH /internal/logs/subscribe HTTP/1.1", {"clientId": "solo-render", "enabled": True})
    assert (r["etapa"], r["lote"], r["lotes"]) == ("decodificando", 3, 8)


def test_rodador_da_nuvem_repassa_cada_lote_da_decodificacao(tmp_path):
    relogio = Relogio()
    acomp = progresso_comfy.Acompanhamento(HD, "p1", relogio=relogio)
    voltas = [0]

    def pedir(metodo, rota, corpo=None, cru=False):
        if rota == "/prompt":
            return 200, {"prompt_id": "p1"}
        if rota.startswith("/history/"):
            voltas[0] += 1
            return 200, ({"p1": {"status": {"status_str": "success"}, "outputs": {}}} if voltas[0] > 8 else {})
        return 200, {}

    def dormir(_s):                                               # a cada volta da espera, um lote novo começa
        relogio.t += 14
        _linha(acomp, f"Decoding batch {voltas[0]}/8")

    class Ouvinte:
        def parar(self):
            pass
    recebidos = []
    rodador.Rodador(tmp_path, pedir=pedir, dormir=dormir, relogio=relogio,
                    ouvir=lambda wf, pid: (acomp, Ouvinte())).rodar(dict(HD), {}, 600, ao_progresso=recebidos.append)
    assert [r["lote"] for r in recebidos] == list(range(1, len(recebidos) + 1)) and len(recebidos) >= 6
    assert {r["etapa"] for r in recebidos} == {"decodificando"} and recebidos[0]["lotes"] == 8


# ══ 5. O Solo Bot: o texto que o Camarim e o bot mostram ════════════
@pytest.fixture()
def banco(monkeypatch, tmp_path):
    database.Base.metadata.drop_all(bind=database.engine)
    database.Base.metadata.create_all(bind=database.engine)
    monkeypatch.setattr(config, "RENDER_TOKEN", TOKEN)
    monkeypatch.setattr(config, "RENDER_DIR", str(tmp_path / "render"))
    monkeypatch.setattr(config, "RENDER_RESERVA_MINUTOS", 15)
    monkeypatch.setattr(config, "RENDER_WORKFLOWS_DIR", str(PASTA_WF))
    monkeypatch.setattr(fila_render, "_agora", lambda: AGORA)
    monkeypatch.setattr(progresso_render, "_agora", lambda: AGORA)


def _pedido(workflow="upscale_nuvem", comando="hd", destino="nuvem", duracao=None, status="rodando", **campos) -> int:
    db = SessionLocal()
    c = Conta(nome="Arquiteto", usuario=f"u{datetime.utcnow().timestamp()}", senha_hash="x", admin=True)
    db.add(c)
    db.commit()
    p = RenderPedido(conta_id=c.id, workflow=workflow, comando=comando, tipo="video", destino=destino, duracao=duracao,
                     prompt_solo_id="p", usuario_solo_id="7", titulo="HD: dança", positivo="", status=status,
                     iniciado_em=AGORA, sinal_em=AGORA, reservado_ate=AGORA + timedelta(minutes=15), **campos)
    db.add(p)
    db.commit()
    pid = p.id
    db.close()
    return pid


def _ver(pid, depois_s=0) -> dict:
    db = SessionLocal()
    try:
        return progresso_render.situacao(db.get(RenderPedido, pid), None, AGORA + timedelta(seconds=depois_s))
    finally:
        db.close()


H = {"X-Render-Token": TOKEN}


def test_texto_da_fase_decodificando_41_de_85(cliente, banco):
    pid = _pedido(video_total=105)
    rota = f"/api/render/{pid}/progresso"
    corpo = {"progresso": 61, "etapa": "decodificando", "pedaco": 0, "pedacos": 1, "passo": 0, "passos": 0, "lote": 41,
             "lotes": 85, "decorrido_s": 900, "restante_s": 640, "sem_sinal_s": 3}
    assert cliente.post(rota, json=corpo, headers=H).status_code == 200
    s = _ver(pid)
    assert s["texto"] == "Decodificando 41/85 · faltam ~11 min" and (s["lote"], s["lotes"], s["porcento"]) == (41, 85, 61)
    for etapa, lote, texto in (("codificando", 3, "Lendo o vídeo 3/85"), ("ampliando", 85, "Ampliando 85/85"),
                               ("montando", 0, "Montando o vídeo"), ("enviando", 0, "Enviando"),
                               ("reenviando", 0, "Enviando de novo")):
        cliente.post(rota, json={"progresso": 70, "etapa": etapa, "lote": lote, "lotes": 85 if lote else 0, "sem_sinal_s": 0}, headers=H)
        assert _ver(pid)["texto"] == texto
    # num laço (a danca2), a decodificação entre os pedaços diz de qual pedaço é
    cliente.post(rota, json={"progresso": 40, "etapa": "decodificando", "pedaco": 3, "pedacos": 6, "passo": 6, "passos": 6,
                             "sem_sinal_s": 1}, headers=H)
    assert _ver(pid)["texto"] == "Pedaço 3 de 6 · decodificando"
    cliente.post(rota, json={"progresso": 93, "etapa": "decodificando", "pedaco": 6, "pedacos": 6, "passo": 6, "passos": 6,
                             "sem_sinal_s": 1}, headers=H)
    assert _ver(pid)["texto"] == "Decodificando"
    # o silêncio continua avisando, e diz onde parou
    cliente.post(rota, json=corpo, headers=H)
    assert _ver(pid, 5 * 60)["texto"] == "Sem notícias da GPU há 5 min · Decodificando 41/85"
    assert cliente.post(rota, json=dict(corpo, lote=-1), headers=H).status_code == 422
    # nada disso cita custo nem conta
    assert not any(t in json.dumps(_ver(pid), ensure_ascii=False).lower() for t in ("us$", "custo", "modal", "conta"))


def test_previsao_da_hd_pela_duracao_do_video(banco):
    fixo, cada = MANIFESTO_HD["tempo_fixo_s"], MANIFESTO_HD["tempo_por_segundo_video_s"]
    assert progresso_render.previsao("upscale_nuvem", 30) == int(round(fixo + cada * 30))
    assert progresso_render.previsao("upscale_nuvem", 60) > progresso_render.previsao("upscale_nuvem", 30)
    assert progresso_render.previsao("upscale_nuvem", None) == MANIFESTO_HD["tempo_estimado_s"]
    assert progresso_render.previsao("nao_existe", 30) is None
    pid = _pedido(video_total=30, status="pendente")
    db = SessionLocal()
    try:
        p = db.get(RenderPedido, pid)
        assert progresso_render.estimativa_do_manifesto(p) == int(round(fixo + cada * 30))     # a duração é a do vídeo inteiro
        # o custo previsto existe só no painel do dono
        from nucleo import admin_nuvem
        previsto = admin_nuvem.custo_previsto(p)
        assert previsto["estimado_s"] == int(round(fixo + cada * 30))
        assert previsto["custo_usd"] == round((previsto["estimado_s"] + admin_nuvem.JANELA_OCIOSA_S) * admin_nuvem.CUSTO_NUVEM_USD_S, 2)
        painel = admin_nuvem.painel(db)
        assert painel["servidores"]["nuvem"]["na_fila"] == [{"id": pid, "comando": "hd", "workflow": "upscale_nuvem", **previsto}]
        assert "na_fila" not in painel["servidores"]["pc"]
        p.status = "rodando"
        db.commit()
        rodando = admin_nuvem.painel(db)["servidores"]["nuvem"]
        assert rodando["pedidos"][0]["custo_usd"] == previsto["custo_usd"] and rodando["na_fila"] == []
    finally:
        db.close()


# ══ 6. O agente: só o envio é repetido; o ComfyUI não roda de novo ══
def _png() -> bytes:
    import io
    try:
        from PIL import Image
    except ImportError:
        return b"\x89PNG\r\n\x1a\n" + b"0" * 64
    saida = io.BytesIO()
    Image.new("RGB", (40, 70), (200, 120, 90)).save(saida, "PNG")
    return saida.getvalue()


class ComfyQueConta:
    """Um ComfyUI de mentira que conta quantas vezes foi chamado para gerar."""

    def __init__(self):
        self.gerou, self.ultimo_progresso = 0, None

    def no_ar(self):
        return True

    def enfileirar(self, wf):
        self.gerou += 1
        return "p1"

    def esperar(self, prompt_id, limite, ao_progredir=None, relogio=None, dormir=None):
        return {"outputs": {"23": {"images": [{"filename": "m.png", "subfolder": "", "type": "output"}]}},
                "status": {"status_str": "success"}}

    def baixar(self, imagem):
        return _png()

    def interromper(self):
        pass


class BotInstavel:
    """O Solo Bot visto pelo agente: cada entrega responde com o próximo status da lista (0 = sem conexão)."""

    def __init__(self, respostas):
        self.respostas, self.entregas, self.avisos, self.falhas, self.falhas_de_envio = list(respostas), [], [], [], []

    def progresso(self, pid, valor, info=None):
        self.avisos.append((pid, valor, (info or {}).get("etapa")))
        return 200, {}

    def concluir(self, pid, b64, mime, seed=None, segundos=None, **k):
        st = self.respostas.pop(0) if self.respostas else 200
        self.entregas.append((pid, st, k))
        return st, ({"ok": True} if st == 200 else {"detail": "Bad Gateway"} if st else None)

    def falhar(self, pid, erro):
        self.falhas.append((pid, erro))
        return 200, {}

    def falha_de_envio(self, pid, erro):
        self.falhas_de_envio.append((pid, erro))
        return 200, {}


PEDIDO = {"id": 5, "workflow": "modelo", "positivo": "Mulher ruiva", "negativo": None, "titulo": "Ruiva", "prompt_id": "p1",
          "tentativa": 1}


def _agente(tmp_path, bot, comfy, **cfg):
    dormidas = []
    config_ = dict(agente.PADROES, render_token="t", pasta_resultados=str(tmp_path / "res"), pasta_workflows=str(PASTA_WF))
    config_.update(cfg)
    return agente.Agente(config_, bot=bot, comfy=comfy, dormir=dormidas.append), dormidas


def test_envio_que_falha_duas_vezes_passa_na_terceira_sem_gerar_de_novo(tmp_path):
    bot, comfy = BotInstavel([0, 502, 200]), ComfyQueConta()         # tempo esgotado, 502 e então passou
    a, dormidas = _agente(tmp_path, bot, comfy)
    a.processar(dict(PEDIDO))
    assert comfy.gerou == 1                                          # o ComfyUI rodou uma vez só
    assert [st for _, st, _ in bot.entregas] == [0, 502, 200]
    assert sum(dormidas) == 30 + 60 and max(dormidas) <= 30          # esperou 30 s e depois 1 min, dando notícia no meio
    assert [e for _, _, e in bot.avisos].count("reenviando") == 3     # a reserva do pedido foi renovada durante a espera
    assert bot.falhas == [] and bot.falhas_de_envio == []
    assert next((tmp_path / "res").rglob("render_5.png")).read_bytes() == _png()
    assert not (tmp_path / "envio_pendente" / "5.json").exists()      # entregue: nada fica pendente


def test_envio_que_falha_sempre_vira_falha_de_envio_com_o_arquivo_guardado(tmp_path):
    bot, comfy = BotInstavel([0, 0, 502, 0, 504, 0]), ComfyQueConta()
    a, dormidas = _agente(tmp_path, bot, comfy)
    a.processar(dict(PEDIDO))
    # o envio e as 5 novas tentativas, com espera crescente: 30 s, 1, 2, 4 e 8 min
    assert len(bot.entregas) == 6 and sum(dormidas) == 30 + 60 + 120 + 240 + 480 and comfy.gerou == 1
    assert bot.falhas == [] and len(bot.falhas_de_envio) == 1         # não é "erro de geração": o pedido não volta à fila
    pid, texto = bot.falhas_de_envio[0]
    assert pid == 5 and texto.startswith("falha de envio") and "render_5.png" in texto and "sem gerar outra vez" in texto
    assert len(texto) <= 300 and fila_render.erro_para_cliente(texto) == texto     # cabe no pedido e pode ir ao cliente
    guardado = next((tmp_path / "res").rglob("render_5.png"))
    assert guardado.read_bytes() == _png()                            # o arquivo pronto continua em resultados
    marca = json.loads((tmp_path / "envio_pendente" / "5.json").read_text(encoding="utf-8"))
    assert marca["arquivo"] == str(guardado) and marca["workflow"] == "modelo" and marca["pedido"] == 5

    # o pedido volta (o dono pediu para refazer, ou a reserva venceu): um agente recém-subido só envia
    bot2, comfy2 = BotInstavel([200]), ComfyQueConta()
    b, _ = _agente(tmp_path, bot2, comfy2)
    b.processar(dict(PEDIDO, tentativa=2))
    assert comfy2.gerou == 0 and [st for _, st, _ in bot2.entregas] == [200]
    assert (5, 98, "reenviando") in bot2.avisos and bot2.falhas == [] and bot2.falhas_de_envio == []
    assert bot2.entregas[0][2].get("tempo_limite") is None            # arquivo pequeno: o tempo-limite comum basta
    assert not (tmp_path / "envio_pendente" / "5.json").exists()
    # entregue: da próxima vez que o mesmo pedido vier, ele é gerado de verdade
    b.processar(dict(PEDIDO, tentativa=3))
    assert comfy2.gerou == 1


def test_arquivo_guardado_de_outro_workflow_ou_apagado_nao_e_reenviado(tmp_path):
    bot, comfy = BotInstavel([0] * 6), ComfyQueConta()
    a, _ = _agente(tmp_path, bot, comfy)
    a.processar(dict(PEDIDO))
    assert (tmp_path / "envio_pendente" / "5.json").exists()
    assert a._envio_pendente(dict(PEDIDO, workflow="edicao")) is None           # o pedido virou outro workflow: gera de novo
    assert not (tmp_path / "envio_pendente" / "5.json").exists()
    a.processar(dict(PEDIDO))                                                  # falha de novo: a marca volta
    next((tmp_path / "res").rglob("render_5.png")).unlink()                     # o arquivo saiu do disco
    assert a._envio_pendente(dict(PEDIDO)) is None and not (tmp_path / "envio_pendente" / "5.json").exists()
    assert a._envio_pendente({"id": 77, "workflow": "modelo"}) is None


def test_recusa_do_solo_bot_nao_e_repetida(tmp_path):
    for status, repetidas in ((409, 1), (422, 1), (413, 1), (401, 1)):
        bot, comfy = BotInstavel([status] * 6), ComfyQueConta()
        a, dormidas = _agente(tmp_path / str(status), bot, comfy)
        a.processar(dict(PEDIDO))
        assert len(bot.entregas) == repetidas and dormidas == []
    assert bot.falhas_de_envio and "HTTP 401" in bot.falhas_de_envio[0][1]      # token recusado: avisa de uma vez


def test_tempo_limite_do_envio_cresce_com_o_arquivo(tmp_path, monkeypatch):
    bot, comfy = BotInstavel([200]), ComfyQueConta()
    a, _ = _agente(tmp_path, bot, comfy)
    mb = 1048576
    assert a._limite_do_envio(1 * mb) == 60.0 and a._limite_do_envio(64 * mb) == 30 + 64 * 6
    assert a._limite_do_envio(64 * mb) > a._limite_do_envio(32 * mb) > a._limite_do_envio(4 * mb)
    assert a._enviar(9, b"x" * (12 * mb), "video/mp4", 7, 100.0) is True
    assert bot.entregas[0][2]["tempo_limite"] == 30 + 16 * 6           # 12 MB viram 16 MB em base64
    # o cliente de verdade usa esse tempo-limite na chamada
    vistos = []

    class Resposta:
        status = 200

        def read(self):
            return b"{}"

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False
    monkeypatch.setattr(agente.urllib.request, "urlopen", lambda req, timeout=None: vistos.append(timeout) or Resposta())
    solo = agente.SoloBot("https://x.dev", "t")
    solo.concluir(9, "QUJD", "video/mp4", tempo_limite=300)
    solo.concluir(9, "QUJD", "image/jpeg")
    solo.falha_de_envio(9, "falha de envio: x")
    assert vistos == [300, 60, 60]


def test_esperas_de_envio_do_config(tmp_path):
    a, _ = _agente(tmp_path, BotInstavel([]), ComfyQueConta())
    assert a._esperas_de_envio() == [30.0, 60.0, 120.0, 240.0, 480.0]
    a.cfg["envio_esperas_s"] = [5, 10]
    assert a._esperas_de_envio() == [5.0, 10.0]
    a.cfg["envio_esperas_s"] = "muitas"                               # valor estranho: vale o padrão
    assert a._esperas_de_envio() == [30.0, 60.0, 120.0, 240.0, 480.0]
    # o config.json copiado do exemplo antigo traz `envio_tentativas`: ele não encurta mais as tentativas
    arq = tmp_path / "config.json"
    arq.write_text(json.dumps({"render_token": "abc", "envio_tentativas": 2}), encoding="utf-8")
    assert agente.carregar_config(arq)["envio_esperas_s"] == [30, 60, 120, 240, 480]
    exemplo = json.loads((RAIZ / "tools" / "solo_render" / "config.exemplo.json").read_text(encoding="utf-8-sig"))
    assert exemplo["envio_esperas_s"] == [30, 60, 120, 240, 480] and "envio_tentativas" not in exemplo


def test_solo_bot_marca_a_falha_de_envio_como_definitiva(cliente, banco):
    """O agente avisa "falha de envio": o pedido fica em erro (não volta para a fila: gerar de novo seria desperdício)."""
    pid = _pedido(workflow="modelo", comando="modelo", destino="local")
    vistos = []

    class Resposta:
        status = 200

        def __init__(self, corpo):
            self.corpo = corpo

        def read(self):
            return json.dumps(self.corpo).encode()

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def abrir(req, timeout=None):
        r = cliente.post(req.full_url.replace("https://x.dev", ""), content=req.data, headers=dict(req.header_items()))
        vistos.append(r.status_code)
        return Resposta(r.json())
    import pytest as _pytest
    mp = _pytest.MonkeyPatch()
    mp.setattr(agente.urllib.request, "urlopen", abrir)
    try:
        st, corpo = agente.SoloBot("https://x.dev", TOKEN).falha_de_envio(pid, "falha de envio: o resultado ficou pronto")
    finally:
        mp.undo()
    assert st == 200 and corpo["status"] == "erro" and vistos == [200]
    db = SessionLocal()
    p = db.get(RenderPedido, pid)
    assert p.status == "erro" and p.erro.startswith("falha de envio")
    db.close()
