"""Progresso real dos pedidos do Solo Render: o que o ComfyUI conta pelo websocket (pedaço e passo) chega ao Solo Bot
pelo agente do PC e pela nuvem, e vira um texto só para o Camarim e o bot. Tudo com ComfyUI e Modal de mentira."""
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
from fastapi.testclient import TestClient

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ / "tools" / "solo_render"))
sys.path.insert(0, str(RAIZ / "tools" / "solo_render" / "nuvem"))

import agente  # noqa: E402
import comfy_cliente  # noqa: E402
import config  # noqa: E402
import database  # noqa: E402
import executor_modal  # noqa: E402
import fila_api  # noqa: E402
import progresso_comfy  # noqa: E402
import rodador  # noqa: E402
from comfy_cliente import Workflow  # noqa: E402
from database import Conta, RenderPedido, SessionLocal  # noqa: E402
from nucleo import fila_render, progresso_render  # noqa: E402

PASTA_WF = RAIZ / "tools" / "solo_render" / "workflows"
TOKEN = "tok-render"
AGORA = datetime(2026, 12, 3, 12, 0, 0)

# um workflow com laço, do jeito da danca2: o amostrador do corpo do laço e o nó que só escolhe o método
WF_LACO = {"240": {"class_type": "LoadVideo", "inputs": {"file": "x.mp4"}},
           "672:593": {"class_type": "KSamplerSelect", "inputs": {"sampler_name": "lcm"}},
           "672:597": {"class_type": "SamplerCustom", "inputs": {"sigmas": ["1", 0], "latent_image": ["2", 0]}},
           "672:605": {"class_type": "VAEDecode", "inputs": {"samples": ["672:597", 0]}},
           "246": {"class_type": "SaveVideo", "inputs": {}}}
# sem laço: ruído alto e ruído baixo em fila (os trechos de vídeo)
WF_DOIS = {"10": {"class_type": "KSamplerAdvanced", "inputs": {"steps": 4, "latent_image": ["1", 0]}},
           "11": {"class_type": "KSamplerAdvanced", "inputs": {"steps": 4, "latent_image": ["10", 0]}},
           "12": {"class_type": "VAEDecode", "inputs": {"samples": ["11", 0]}}}


class Relogio:
    def __init__(self, t=0.0):
        self.t = t

    def __call__(self):
        return self.t


def _laco(acomp, relogio, voltas, passos=6, por_passo=10.0, ate=None):
    """O ComfyUI rodando um laço: a 1ª volta usa o nó do workflow; as seguintes, cópias com outro id."""
    for volta in range(voltas):
        no = "672:597" if volta == 0 else f"672:647.0.{volta}.672:597"
        acomp.receber("executing", {"node": no, "prompt_id": "p1"})
        acomp.receber("progress_state", {"prompt_id": "p1", "nodes": {no: {"real_node_id": "672:597", "value": 0, "max": passos}}})
        for passo in range(1, passos + 1):
            relogio.t += por_passo
            acomp.receber("progress", {"node": no, "value": passo, "max": passos, "prompt_id": "p1"})
            if ate == (volta + 1, passo):
                return
        acomp.receber("executing", {"node": "672:605" if volta == 0 else f"672:647.0.{volta}.672:605", "prompt_id": "p1"})


# ══ 1. Os pedaços da danca2 pela duração ════════════════════════════
@pytest.mark.parametrize("segundos,fps,pedacos", [(1, 30, 1), (2.7, 30, 1), (2.74, 30, 2), (5, 30, 2), (5.4, 30, 3),
                                                  (10, 30, 4), (30, 30, 12), (5, 16, 1), (30, 24, 9)])
def test_pedacos_da_danca2_pela_duracao(segundos, fps, pedacos):
    bloco = json.loads((PASTA_WF / "danca2" / "manifesto.json").read_text(encoding="utf-8"))["progresso"]
    quadros = int(round(segundos * fps))
    assert progresso_comfy.pedacos_do_video(quadros, bloco["quadros_por_pedaco"], bloco["sobreposicao"]) == pedacos
    assert pedacos == (quadros - 2) // 80 + 1 if quadros >= 2 else True       # a conta que o próprio workflow faz


def test_pedacos_sem_dados_nao_inventa():
    assert progresso_comfy.pedacos_do_video(None, 81, 1) is None
    assert progresso_comfy.pedacos_do_video(0, 81, 1) is None
    assert progresso_comfy.pedacos_do_video(100, 81, 81) is None


def test_manifestos_trazem_o_tempo_por_segundo_de_video():
    ler = lambda nome: json.loads((PASTA_WF / nome / "manifesto.json").read_text(encoding="utf-8"))  # noqa: E731
    assert ler("danca2")["tempo_por_segundo_video_s"] == 90 and ler("danca_nuvem")["tempo_por_segundo_video_s"] == 18


# ══ 2. O que o ComfyUI conta: executing e progress em laço ══════════
def test_laco_cada_volta_do_amostrador_e_um_pedaco():
    relogio = Relogio()
    acomp = progresso_comfy.Acompanhamento(WF_LACO, "p1", relogio=relogio)
    assert acomp.amostradores == {"672:597"} and acomp.resumo() is None       # o KSamplerSelect não é amostrador
    acomp.receber("executing", {"node": "240", "prompt_id": "p1"})
    assert acomp.resumo()["etapa"] == "preparando" and acomp.resumo()["pedaco"] == 0
    _laco(acomp, relogio, 8, ate=(5, 4))
    r = acomp.resumo()
    assert (r["etapa"], r["pedaco"], r["passo"], r["passos"]) == ("gerando", 5, 4, 6)
    info = progresso_comfy.completar(r, 8)
    assert (info["pedaco"], info["pedacos"], info["passo"], info["passos"]) == (5, 8, 4, 6)
    assert 0.05 < info["fracao"] < 0.95 and round(info["fracao"], 3) == round(0.05 + 0.85 * (4 + 4 / 6) / 8, 3)
    # mensagem de outro pedido na mesma fila do ComfyUI não conta
    acomp.receber("progress", {"node": "672:597", "value": 1, "max": 6, "prompt_id": "outro"})
    assert acomp.resumo()["pedaco"] == 5


def test_entre_um_pedaco_e_outro_ainda_e_geracao_e_no_fim_finaliza():
    relogio = Relogio()
    acomp = progresso_comfy.Acompanhamento(WF_LACO, "p1", relogio=relogio)
    _laco(acomp, relogio, 1)                                   # terminou a 1ª volta e está decodificando
    assert acomp.resumo()["etapa"] == "decodificando"
    entre = progresso_comfy.completar(acomp.resumo(), 3)       # faltam 2 pedaços: a barra segue na parte da geração
    assert entre["etapa"] == "decodificando" and entre["fracao"] == round(0.05 + 0.85 / 3, 4)
    fim = progresso_comfy.completar(acomp.resumo(), 1)
    assert fim["etapa"] == "decodificando" and 0.9 <= fim["fracao"] < 1 and fim["restante_s"] is None
    # o laço rodou mais voltas do que a conta previa: o total acompanha
    _laco(acomp, relogio, 4)
    assert progresso_comfy.completar(acomp.resumo(), 3)["pedacos"] >= acomp.resumo()["pedaco"]


def test_sem_laco_e_um_pedaco_so_com_os_passos_em_fila():
    relogio = Relogio()
    acomp = progresso_comfy.Acompanhamento(WF_DOIS, "p1", relogio=relogio)
    for no in ("10", "11"):
        acomp.receber("executing", {"node": no, "prompt_id": "p1"})
        for passo in range(1, 5):
            relogio.t += 20
            acomp.receber("progress", {"node": no, "value": passo, "max": 4, "prompt_id": "p1"})
            if no == "11" and passo == 2:
                break
    info = progresso_comfy.completar(acomp.resumo())
    assert (info["pedaco"], info["pedacos"], info["passo"], info["passos"]) == (1, 1, 6, 8)
    assert info["fracao"] == round(0.05 + 0.85 * 6 / 8, 4)


def test_estimativa_do_que_falta_vem_da_velocidade_real():
    relogio = Relogio()
    acomp = progresso_comfy.Acompanhamento(WF_LACO, "p1", relogio=relogio)
    _laco(acomp, relogio, 8, por_passo=10.0, ate=(2, 6))       # 2 de 8 pedaços em 110 s (o 1º passo marca o início)
    info = progresso_comfy.completar(acomp.resumo(), 8)
    inteiro = 110 / 0.25
    assert info["restante_s"] == int(round(inteiro * 0.75 + min(90, inteiro * 0.10 / 0.85)))
    lento = Relogio()
    devagar = progresso_comfy.Acompanhamento(WF_LACO, "p1", relogio=lento)
    _laco(devagar, lento, 8, por_passo=30.0, ate=(2, 6))       # a mesma posição, três vezes mais devagar
    assert progresso_comfy.completar(devagar.resumo(), 8)["restante_s"] > 2.5 * info["restante_s"]


# ══ 3. O websocket: um ComfyUI de mentira mandando as mensagens ═════
class ComfyWs(threading.Thread):
    """Aceita uma conexão de websocket e manda as mensagens dadas (texto), com uma prévia binária e um ping no meio."""

    def __init__(self, mensagens):
        super().__init__(daemon=True)
        self.mensagens, self.pediu, self.pong = mensagens, None, threading.Event()
        self.servidor = socket.socket()
        self.servidor.bind(("127.0.0.1", 0))
        self.servidor.listen(1)
        self.porta = self.servidor.getsockname()[1]
        self.fim = threading.Event()

    @staticmethod
    def _quadro(codigo, corpo: bytes) -> bytes:
        n = len(corpo)
        cabeca = bytes([0x80 | codigo]) + (bytes([n]) if n < 126 else bytes([126]) + struct.pack(">H", n))
        return cabeca + corpo

    def run(self):
        c, _ = self.servidor.accept()
        pedido = b""
        while b"\r\n\r\n" not in pedido:
            pedido += c.recv(4096)
        self.pediu = pedido.decode()
        chave = next(l.split(":", 1)[1].strip() for l in self.pediu.split("\r\n") if l.lower().startswith("sec-websocket-key"))
        aceite = base64.b64encode(hashlib.sha1((chave + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest()).decode()
        c.sendall(f"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: {aceite}\r\n\r\n".encode())
        c.sendall(self._quadro(2, b"\x00\x00\x00\x01previa-em-binario"))
        c.sendall(self._quadro(9, b"oi"))
        for m in self.mensagens:
            c.sendall(self._quadro(1, json.dumps(m).encode()))
        c.settimeout(3)
        try:
            if c.recv(64)[:1] == b"\x8a":
                self.pong.set()
        except OSError:
            pass
        self.fim.wait(5)
        c.close()
        self.servidor.close()


def _mensagens_do_laco(voltas, passos, ate):
    msgs = [{"type": "status", "data": {"status": {}}}, {"type": "execution_start", "data": {"prompt_id": "p1"}},
            {"type": "executing", "data": {"node": "240", "prompt_id": "p1"}}]
    for volta in range(voltas):
        no = "672:597" if volta == 0 else f"672:647.0.{volta}.672:597"
        msgs.append({"type": "executing", "data": {"node": no, "prompt_id": "p1"}})
        for passo in range(1, passos + 1):
            msgs.append({"type": "progress", "data": {"node": no, "value": passo, "max": passos, "prompt_id": "p1"}})
            if (volta + 1, passo) == ate:
                return msgs
    return msgs


def test_comfy_do_pc_le_o_websocket_enquanto_espera(monkeypatch):
    ws = ComfyWs(_mensagens_do_laco(8, 6, ate=(3, 2)))
    ws.start()
    comfy = comfy_cliente.Comfy(f"http://127.0.0.1:{ws.porta}", client_id="solo-render")
    comfy._enviado = WF_LACO
    vistos, voltas = [], [0]

    def historico(prompt_id):
        voltas[0] += 1
        return {"status": {"status_str": "success"}, "outputs": {}} if voltas[0] > 200 or (vistos and vistos[-1] and vistos[-1]["pedaco"] == 3 and vistos[-1]["passo"] == 2) else None
    monkeypatch.setattr(comfy, "historico", historico)
    comfy.esperar("p1", 600, ao_progredir=lambda gasto: vistos.append(comfy.ultimo_progresso), intervalo=0.02)
    ws.fim.set()
    assert "GET /ws?clientId=solo-render HTTP/1.1" in ws.pediu and "Upgrade: websocket" in ws.pediu
    ultimo = vistos[-1]
    assert ultimo and (ultimo["etapa"], ultimo["pedaco"], ultimo["passo"], ultimo["passos"]) == ("gerando", 3, 2, 6)
    assert progresso_comfy.completar(ultimo, 8)["pedacos"] == 8
    assert ws.pong.wait(3)                                    # respondeu ao ping do ComfyUI


def test_sem_websocket_o_pedido_segue_igual(monkeypatch):
    livre = socket.socket()
    livre.bind(("127.0.0.1", 0))
    porta = livre.getsockname()[1]
    livre.close()                                             # ninguém escuta nesta porta
    comfy = comfy_cliente.Comfy(f"http://127.0.0.1:{porta}")
    respostas = [None, None, {"status": {"status_str": "success"}, "outputs": {"1": {}}}]
    monkeypatch.setattr(comfy, "historico", lambda pid: respostas.pop(0))
    gastos = []
    assert comfy.esperar("p1", 600, ao_progredir=gastos.append, intervalo=0)["outputs"] == {"1": {}}
    assert len(gastos) == 2 and comfy.ultimo_progresso is None


# ══ 4. A nuvem: o executor guarda e o GET /tarefas/{id} devolve ═════
class Estado(dict):
    def put(self, k, v):
        self[k] = v


def test_rodador_da_nuvem_repassa_o_progresso(tmp_path):
    relogio = Relogio()
    acomp = progresso_comfy.Acompanhamento(WF_LACO, "p1", relogio=relogio)
    historico, parado = [0], []

    def pedir(metodo, rota, corpo=None, cru=False):
        if rota == "/prompt":
            return 200, {"prompt_id": "p1"}
        if rota.startswith("/history/"):
            historico[0] += 1
            return 200, ({"p1": {"status": {"status_str": "success"}, "outputs": {}}} if historico[0] > 6 else {})
        return 200, {}

    def dormir(_s):                                           # a cada volta da espera, a GPU anda um passo
        relogio.t += 4
        _laco_passo.send(None)

    def passos():
        for volta in range(8):
            no = "672:597" if volta == 0 else f"x.0.{volta}.672:597"
            for passo in range(1, 7):
                acomp.receber("progress", {"node": no, "value": passo, "max": 6, "prompt_id": "p1"})
                yield
    _laco_passo = passos()
    next(_laco_passo)

    class Ouvinte:
        def parar(self):
            parado.append(True)
    r = rodador.Rodador(tmp_path, pedir=pedir, dormir=dormir, relogio=relogio, ouvir=lambda wf, pid: (acomp, Ouvinte()))
    recebidos = []
    r.rodar(dict(WF_LACO), {}, 600, ao_progresso=recebidos.append)
    assert parado == [True] and len(recebidos) >= 3
    assert [x["passo"] for x in recebidos] == sorted(x["passo"] for x in recebidos) and recebidos[-1]["pedaco"] == 1
    # sem quem peça o progresso, ninguém escuta nada
    historico[0] = 0
    chamado = []
    rodador.Rodador(tmp_path, pedir=pedir, dormir=lambda s: None, relogio=relogio,
                    ouvir=lambda wf, pid: chamado.append(1)).rodar(dict(WF_LACO), {}, 600)
    assert chamado == []


def test_get_da_nuvem_devolve_o_progresso_e_o_agente_le(tmp_path):
    estado = Estado()
    api = TestClient(fila_api.criar_api(chave="c", enfileirar=lambda *a: "fc-1", estado=estado, pasta_saidas=tmp_path,
                                        agora=lambda: 1000.0))
    h = {"X-Nuvem-Chave": "c"}
    tid = api.post("/tarefas", json={"workflow": {"1": {"class_type": "X", "inputs": {}}}, "entradas": {}, "limite_s": 600},
                   headers=h).json()["id"]
    assert "progresso" not in api.get(f"/tarefas/{tid}", headers=h).json()        # na fila: ainda não há o que contar
    estado.put(f"t:{tid}", {**estado[f"t:{tid}"], "estado": "rodando"})
    assert "progresso" not in api.get(f"/tarefas/{tid}", headers=h).json()
    # o executor (app.py) grava só o último valor, numa chave à parte
    estado.put(f"p:{tid}", {"etapa": "gerando", "pedaco": 5, "passo": 4, "passos": 6, "amostradores": 1,
                            "decorrido_s": 300.0, "geracao_s": 280.0, "sem_sinal_s": 2.0, "em": 990.0})
    r = api.get(f"/tarefas/{tid}", headers=h).json()
    assert r["estado"] == "rodando" and r["progresso"]["pedaco"] == 5
    assert api.get(f"/tarefas/{tid}", headers={"X-Nuvem-Chave": "errada"}).status_code == 401

    # o executor do agente lê o mesmo GET (sem chamada nova) e traz os tempos para agora
    def pedir(metodo, rota, corpo=None, cru=False):
        resp = api.request(metodo, rota, json=corpo, headers=h)
        return resp.status_code, resp.json()
    ex = executor_modal.ExecutorModal("https://nuvem.exemplo", "c", pedir=pedir)
    vistos = []

    class Chega(Exception):
        pass

    def ao_progredir(gasto):
        vistos.append(ex.ultimo_progresso)
        raise Chega()
    with pytest.raises(Chega):
        ex.esperar(tid, 600, ao_progredir, relogio=lambda: 0.0, dormir=lambda s: None)
    assert vistos[0]["pedaco"] == 5 and vistos[0]["sem_sinal_s"] >= 2.0
    de_agora = executor_modal._progresso_de_agora(r["progresso"], agora=1000.0)
    assert (de_agora["sem_sinal_s"], de_agora["geracao_s"], de_agora["decorrido_s"]) == (12.0, 290.0, 310.0)
    info = progresso_comfy.completar(de_agora, 8)
    assert (info["pedaco"], info["pedacos"], info["passo"]) == (5, 8, 4) and info["restante_s"] > 0
    # apagar a tarefa apaga o progresso junto
    assert api.delete(f"/tarefas/{tid}", headers=h).status_code == 200 and f"p:{tid}" not in estado


def test_app_da_modal_leva_o_modulo_e_grava_so_o_ultimo_valor():
    fonte = (RAIZ / "tools" / "solo_render" / "nuvem" / "app.py").read_text(encoding="utf-8")
    assert 'AQUI.parent / "progresso_comfy.py", "/root/progresso_comfy.py"' in fonte
    assert 'estado.put(f"p:{tarefa}"' in fonte and "ao_progresso=ao_progresso" in fonte


# ══ 5. O agente: manda ao Solo Bot o pedaço, o passo e o que falta ══
class BotFalso:
    def __init__(self, status=200):
        self.status, self.avisos = status, []

    def progresso(self, pid, valor, info=None):
        self.avisos.append((valor, dict(info) if info else None))
        return self.status, {}


def _png() -> bytes:
    import io
    try:
        from PIL import Image
    except ImportError:
        return b"\x89PNG\r\n\x1a\n" + b"0" * 64
    saida = io.BytesIO()
    Image.new("RGB", (40, 70), (200, 120, 90)).save(saida, "PNG")
    return saida.getvalue()


class ComfyComProgresso:
    """Um ComfyUI que, a cada volta da espera, já tem um progresso novo para contar."""

    def __init__(self, resumos, cada=6):
        self.resumos, self.cada, self.ultimo_progresso, self.interrompido = resumos, cada, None, False

    def no_ar(self):
        return True

    def enfileirar(self, wf):
        return "p1"

    def esperar(self, prompt_id, limite, ao_progredir=None, relogio=None, dormir=None):
        for n, resumo in enumerate(self.resumos):
            self.ultimo_progresso = resumo
            ao_progredir(n * self.cada)
        return {"outputs": {"23": {"images": [{"filename": "m.png", "subfolder": "", "type": "output"}]}},
                "status": {"status_str": "success"}}

    def baixar(self, imagem):
        return _png()

    def interromper(self):
        self.interrompido = True


def _resumo(pedaco, passo, etapa="gerando", geracao=None, sem_sinal=1.0):
    return {"etapa": etapa, "pedaco": pedaco, "passo": passo, "passos": 6, "amostradores": 1,
            "decorrido_s": 30.0, "geracao_s": geracao, "sem_sinal_s": sem_sinal}


def _agente(tmp_path, bot, comfy):
    cfg = dict(agente.PADROES, render_token="t", pasta_resultados=str(tmp_path / "res"), pasta_workflows=str(PASTA_WF))
    a = agente.Agente(cfg, bot=bot, comfy=comfy, dormir=lambda s: None)
    return a


def test_agente_envia_o_progresso_real_e_cai_para_o_tempo_sem_ele(tmp_path, monkeypatch):
    pedido = {"id": 5, "workflow": "modelo", "positivo": "Mulher ruiva", "negativo": None, "titulo": "Ruiva", "prompt_id": "p1", "tentativa": 1}
    resumos = [None, _resumo(0, 0, "preparando"), _resumo(1, 2, geracao=20.0), _resumo(1, 2, geracao=26.0),
               _resumo(1, 5, geracao=50.0), _resumo(1, 6, "finalizando", geracao=60.0)]
    bot = BotFalso()
    bot.concluir = lambda *a, **k: (200, {"ok": True})
    bot.falhar = lambda *a, **k: (200, {})
    monkeypatch.setattr(agente.Agente, "_pedacos", lambda self, wf, pedido, usados: None)
    _agente(tmp_path, bot, ComfyComProgresso(resumos)).processar(pedido)
    reais = [(v, i) for v, i in bot.avisos if i and i.get("pedaco") is not None]
    # sem novidade (o mesmo passo de novo) não avisa; com novidade, avisa em segundos, não a cada minuto
    assert [(i["etapa"], i["passo"]) for _, i in reais] == [("preparando", 0), ("gerando", 2), ("gerando", 5), ("finalizando", 6)]
    assert [v for v, _ in reais] == sorted(v for v, _ in reais) and reais[-1][0] < 100
    assert reais[2][1]["restante_s"] > 0 and reais[2][1]["pedacos"] == 1
    assert bot.avisos[-1][1]["etapa"] == "enviando"           # depois da geração, diz a etapa

    # sem progresso real (agente sem websocket, GPU ainda ligando): a estimativa pelo tempo, de minuto em minuto
    bot2 = BotFalso()
    bot2.concluir, bot2.falhar = bot.concluir, bot.falhar
    _agente(tmp_path, bot2, ComfyComProgresso([None] * 31, cada=6)).processar(dict(pedido, id=6))
    assert [i for _, i in bot2.avisos[:-1]] == [None, None, None] and all(v <= 95 for v, _ in bot2.avisos[:-1])


def test_agente_conta_os_pedacos_pelo_video_de_referencia(tmp_path, monkeypatch):
    import video_util
    a = _agente(tmp_path, BotFalso(), ComfyComProgresso([]))
    wf = Workflow(PASTA_WF / "danca2")
    a._video_ref = b"\x00\x00\x00\x18ftypmp42" + b"0" * 64
    monkeypatch.setattr(video_util, "quadros_e_fps", lambda conteudo: (900, 30.0))     # 30 s de referência
    assert a._pedacos(wf, {"id": 1, "duracao": 30}, {}) == 12
    assert a._pedacos(wf, {"id": 1, "duracao": 5}, {}) == 2                          # a duração pedida corta o vídeo
    assert a._pedacos(wf, {"id": 1, "duracao": 5}, {"duracao": 10}) == 4
    assert a._pedacos(Workflow(PASTA_WF / "modelo"), {"id": 1}, {}) is None          # workflow sem laço
    a._video_ref = None
    assert a._pedacos(wf, {"id": 1, "duracao": 5}, {}) is None


def test_cancelado_no_solo_bot_interrompe_tambem_com_progresso_real(tmp_path, monkeypatch):
    bot = BotFalso(status=409)
    bot.falhar = lambda *a, **k: (200, {})
    comfy = ComfyComProgresso([_resumo(1, 1, geracao=5.0), _resumo(1, 3, geracao=20.0)])
    monkeypatch.setattr(agente.Agente, "_pedacos", lambda self, wf, pedido, usados: None)
    _agente(tmp_path, bot, comfy).processar({"id": 7, "workflow": "modelo", "positivo": "x", "negativo": None,
                                             "titulo": "t", "prompt_id": "p1", "tentativa": 1})
    assert comfy.interrompido


# ══ 6. O Solo Bot: a rota, o que guarda e o texto ═══════════════════
@pytest.fixture()
def banco(monkeypatch, tmp_path):
    database.Base.metadata.drop_all(bind=database.engine)
    database.Base.metadata.create_all(bind=database.engine)
    monkeypatch.setattr(config, "RENDER_TOKEN", TOKEN)
    monkeypatch.setattr(config, "RENDER_DIR", str(tmp_path / "render"))
    monkeypatch.setattr(config, "RENDER_RESERVA_MINUTOS", 15)
    monkeypatch.setattr(fila_render, "_agora", lambda: AGORA)
    monkeypatch.setattr(progresso_render, "_agora", lambda: AGORA)


def _pedido(workflow="danca2", comando="danca2", destino="nuvem", duracao=10, **campos) -> int:
    db = SessionLocal()
    c = Conta(nome="Arquiteto", usuario=f"u{datetime.utcnow().timestamp()}", senha_hash="x", admin=True)
    db.add(c)
    db.commit()
    p = RenderPedido(conta_id=c.id, workflow=workflow, comando=comando, tipo="video", destino=destino, duracao=duracao,
                     prompt_solo_id="p", usuario_solo_id="7", titulo="Dança", positivo="x", status="rodando",
                     iniciado_em=AGORA, sinal_em=AGORA, reservado_ate=AGORA + timedelta(minutes=15), **campos)
    db.add(p)
    db.commit()
    pid = p.id
    db.close()
    return pid


def _ver(pid, depois_s=0, estimado=None) -> dict:
    db = SessionLocal()
    try:
        return progresso_render.situacao(db.get(RenderPedido, pid), estimado, AGORA + timedelta(seconds=depois_s))
    finally:
        db.close()


H = {"X-Render-Token": TOKEN}
REAL = {"progresso": 54, "etapa": "gerando", "pedaco": 5, "pedacos": 8, "passo": 4, "passos": 6, "decorrido_s": 400,
        "restante_s": 372, "sem_sinal_s": 2}


def test_rota_do_progresso_com_e_sem_token(cliente, banco):
    pid = _pedido()
    rota = f"/api/render/{pid}/progresso"
    assert cliente.post(rota, json=REAL).status_code in (401, 403)                     # sem o RENDER_TOKEN
    assert cliente.post(rota, json=REAL, headers={"X-Render-Token": "errado"}).status_code in (401, 403)
    assert _ver(pid)["real"] is False
    r = cliente.post(rota, json=REAL, headers=H)
    assert r.status_code == 200 and r.json()["ok"], r.text
    s = _ver(pid)
    assert s["real"] and s["texto"] == "Pedaço 5 de 8 · passo 4/6 · faltam ~6 min" and s["porcento"] == 54
    assert (s["pedaco"], s["pedacos"], s["passo"], s["passos"], s["alerta"]) == (5, 8, 4, 6, None)
    # só o último valor fica guardado
    assert cliente.post(rota, json=dict(REAL, progresso=61, pedaco=6, passo=1, restante_s=250), headers=H).status_code == 200
    db = SessionLocal()
    guardado = json.loads(db.get(RenderPedido, pid).progresso_info)
    db.close()
    assert guardado["pedaco"] == 6 and guardado["passo"] == 1 and _ver(pid)["texto"].startswith("Pedaço 6 de 8 · passo 1/6")
    # o agente antigo manda só a porcentagem: continua valendo, e o progresso real antigo não fica pendurado
    assert cliente.post(rota, json={"progresso": 70}, headers=H).status_code == 200
    assert _ver(pid)["real"] is False
    assert cliente.post(rota, json=dict(REAL, pedaco=-1), headers=H).status_code == 422
    assert cliente.post("/api/render/99999/progresso", json=REAL, headers=H).status_code in (404, 409)


def test_o_que_falta_desconta_o_tempo_desde_o_ultimo_aviso(cliente, banco):
    pid = _pedido()
    cliente.post(f"/api/render/{pid}/progresso", json=REAL, headers=H)
    assert _ver(pid, 0)["restante_s"] == 372 and _ver(pid, 120)["restante_s"] == 252
    assert _ver(pid, 120)["texto"].endswith("faltam ~4 min")
    cliente.post(f"/api/render/{pid}/progresso", json=dict(REAL, pedaco=8, passo=5, restante_s=70), headers=H)
    assert _ver(pid, 30)["texto"] == "Pedaço 8 de 8 · passo 5/6 · falta menos de 1 min" and _ver(pid, 100)["restante_s"] == 0
    # um pedaço só (os trechos de vídeo): não fala em pedaço
    cliente.post(f"/api/render/{pid}/progresso", json=dict(REAL, pedaco=1, pedacos=1, passo=3, passos=8, restante_s=95), headers=H)
    assert _ver(pid)["texto"] == "Passo 3/8 · faltam ~2 min"
    for etapa, texto in (("preparando", "Preparando"), ("finalizando", "Finalizando"), ("emendando", "Emendando o vídeo"),
                         ("enviando", "Enviando")):
        cliente.post(f"/api/render/{pid}/progresso", json={"progresso": 96, "etapa": etapa, "sem_sinal_s": 0}, headers=H)
        assert _ver(pid)["texto"] == texto


def test_avisos_de_3_e_15_minutos_sem_noticia(cliente, banco):
    pid = _pedido()
    cliente.post(f"/api/render/{pid}/progresso", json=REAL, headers=H)
    assert _ver(pid, 170)["alerta"] is None
    quieto = _ver(pid, 4 * 60)
    assert quieto["alerta"] == "silencio" and quieto["texto"] == "Sem notícias da GPU há 4 min · Pedaço 5 de 8 · passo 4/6"
    assert quieto["restante_s"] is None and quieto["porcento"] == 54
    parado = _ver(pid, 16 * 60)
    assert parado["alerta"] == "parado" and parado["texto"] == "Sem notícias da GPU há 16 min · você pode cancelar ou refazer"
    # o silêncio conta desde a última mensagem do ComfyUI, não desde o aviso do agente
    cliente.post(f"/api/render/{pid}/progresso", json=dict(REAL, sem_sinal_s=200), headers=H)
    assert _ver(pid, 0)["alerta"] == "silencio"
    # voltou a dar notícia: o aviso some
    cliente.post(f"/api/render/{pid}/progresso", json=dict(REAL, pedaco=6), headers=H)
    assert _ver(pid, 10)["alerta"] is None
    # agente sem progresso real que parou de avisar: o mesmo aviso
    pid2 = _pedido()
    assert _ver(pid2, 200)["alerta"] == "silencio" and _ver(pid2, 1000)["alerta"] == "parado"


def test_sem_progresso_real_a_estimativa_nao_trava_em_95(banco):
    pid = _pedido(duracao=10)                                 # danca2: 90 s por segundo de vídeo → 900 s previstos
    db = SessionLocal()
    p = db.get(RenderPedido, pid)
    assert progresso_render.estimativa_do_manifesto(p) == 900

    def ver(depois_s, estimado=None):
        p.sinal_em = AGORA + timedelta(seconds=depois_s)      # o agente segue avisando (sem progresso real)
        return progresso_render.situacao(p, estimado, AGORA + timedelta(seconds=depois_s))
    meio = ver(450)
    assert meio["porcento"] == 45 and meio["texto"] == "Gerando · faltam ~8 min (estimativa)" and not meio["atrasado"]
    vistos = [ver(s) for s in (901, 1200, 1800, 3600, 7200)]
    assert all(v["atrasado"] and v["alerta"] is None for v in vistos)
    assert vistos[0]["texto"] == "Demorando mais que o previsto · ainda rodando · há 15 min"
    assert vistos[2]["texto"] == "Demorando mais que o previsto · ainda rodando · há 30 min"
    porcentos = [v["porcento"] for v in vistos]
    assert porcentos == sorted(porcentos) and len(set(porcentos)) > 2 and 90 <= porcentos[0] and porcentos[-1] <= 99
    # a média da conta (quem chama informa) vale mais que o manifesto
    assert ver(100, estimado=200)["porcento"] == 45
    # danca_nuvem: 18 s por segundo de vídeo; workflow sem o campo: o tempo fixo do manifesto
    p.workflow, p.comando = "danca_nuvem", "danca"
    assert progresso_render.estimativa_do_manifesto(p) == 180
    p.workflow, p.comando, p.destino = "modelo", "modelo", "local"
    fixo = json.loads((PASTA_WF / "modelo" / "manifesto.json").read_text(encoding="utf-8")).get("tempo_estimado_s")
    assert progresso_render.estimativa_do_manifesto(p) == (int(fixo) if fixo else None)
    # pedido de antes desta mudança (sem a hora em que começou): mostra o que o agente mandou
    p.iniciado_em, p.sinal_em, p.progresso = None, None, 50
    antigo = progresso_render.situacao(p, 150, AGORA)
    assert (antigo["porcento"], antigo["restante_s"], antigo["texto"], antigo["alerta"]) == (50, 75, "Rodando", None)
    p.status = "pendente"
    assert progresso_render.situacao(p, 150, AGORA) is None
    db.close()


def test_reservar_zera_o_andamento_e_o_bot_mostra_o_mesmo_texto(cliente, banco):
    pid = _pedido()
    cliente.post(f"/api/render/{pid}/progresso", json=REAL, headers=H)
    db = SessionLocal()
    p = db.get(RenderPedido, pid)
    linha = fila_render._linha(p)
    assert "54% (Pedaço 5 de 8 · passo 4/6 · faltam ~6 min)" in linha
    assert "Modal" not in linha and "$" not in linha and "conta" not in linha.lower()   # nada de conta, GPU ou custo
    db.close()
    # voltou para a fila (o agente caiu) e foi pego de novo: o andamento antigo não fica pendurado
    pid2 = _pedido(workflow="modelo", comando="modelo", destino="local", duracao=None)
    cliente.post(f"/api/render/{pid2}/progresso", json=REAL, headers=H)
    db = SessionLocal()
    for x in db.query(RenderPedido).all():
        x.status = "pendente" if x.id == pid2 else "cancelado"
    db.commit()
    db.close()
    r = cliente.post("/api/render/proximo", headers=H)
    assert r.status_code == 200 and r.json()["id"] == pid2, r.text
    s = _ver(pid2)
    assert s["real"] is False and s["decorrido_s"] == 0 and s["porcento"] == 0


def test_pedido_parado_pode_ser_refeito_pelo_camarim(cliente, banco):
    pid = _pedido(workflow="modelo", comando="modelo", destino="local", duracao=None)
    db = SessionLocal()
    conta = db.get(Conta, db.get(RenderPedido, pid).conta_id)
    assert progresso_render.soltar_parado(db, conta, pid) is False             # com notícia: segue rodando
    p = db.get(RenderPedido, pid)
    p.sinal_em = AGORA - timedelta(minutes=16)
    db.commit()
    outra = Conta(nome="Outra", usuario="outra", senha_hash="x")
    db.add(outra)
    db.commit()
    assert progresso_render.soltar_parado(db, outra, pid) is False             # só o dono
    assert progresso_render.soltar_parado(db, conta, pid) is True
    db.refresh(p)
    assert (p.status, p.progresso, p.reservado_ate, p.progresso_info) == ("pendente", 0, None, None)
    db.close()
    # o agente que ainda estava com ele descobre no próximo aviso e interrompe
    assert cliente.post(f"/api/render/{pid}/progresso", json=REAL, headers=H).status_code == 409


def test_migracao_cria_as_colunas_do_progresso(tmp_path, monkeypatch):
    from sqlalchemy import create_engine, inspect, text
    motor = create_engine(f"sqlite:///{tmp_path / 'velho.db'}")
    with motor.begin() as con:
        con.execute(text("CREATE TABLE contas (id INTEGER PRIMARY KEY, nome VARCHAR(80), email VARCHAR(120))"))
        con.execute(text("CREATE TABLE render_pedidos (id INTEGER PRIMARY KEY, conta_id INTEGER, workflow VARCHAR(40), "
                         "status VARCHAR(16), progresso INTEGER)"))
    monkeypatch.setattr(database, "engine", motor)
    database._migrar()
    colunas = {c["name"] for c in inspect(motor).get_columns("render_pedidos")}
    assert {"progresso_info", "sinal_em", "iniciado_em"} <= colunas


def test_imagem_do_agente_da_vps_leva_o_modulo_do_progresso():
    docker = (RAIZ / "tools" / "solo_render" / "Dockerfile.nuvem").read_text(encoding="utf-8")
    assert "tools/solo_render/progresso_comfy.py" in docker
