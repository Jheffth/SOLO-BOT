"""Agente Solo Render do PC (tools/solo_render): monta o workflow, roda o ComfyUI e entrega ao Solo Bot."""
import base64
import io
import json
import os
import sys
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ / "tools" / "solo_render"))

import agente  # noqa: E402
import comfy_cliente  # noqa: E402
from comfy_cliente import ErroComfy, Workflow  # noqa: E402

PASTA_WF = RAIZ / "tools" / "solo_render" / "workflows"


def _png(largura=40, altura=70) -> bytes:
    try:
        from PIL import Image
    except ImportError:
        return b"\x89PNG\r\n\x1a\n" + b"0" * 64
    saida = io.BytesIO()
    Image.new("RGB", (largura, altura), (200, 120, 90)).save(saida, "PNG")
    return saida.getvalue()


# ── Workflow e manifesto ────────────────────────────────────────────
def test_workflow_modelo_monta_prompt_negativo_padrao_e_seed():
    wf = Workflow(PASTA_WF / "modelo")
    pronto, usados = wf.montar({"positivo": "Mulher ruiva na praia", "negativo": None})
    assert pronto["10"]["inputs"]["prompt"] == "Mulher ruiva na praia"
    assert pronto["10"]["inputs"]["negative_prompt"] == wf.campos["negativo"]["padrao"] and "__NEGATIVO__" not in json.dumps(pronto)
    assert isinstance(pronto["12"]["inputs"]["seed"], int) and pronto["12"]["inputs"]["seed"] == usados["seed"]
    assert pronto["2"]["inputs"]["strength_model"] == 0.7 and pronto["11"]["inputs"]["batch_size"] == 1
    assert wf.api["10"]["inputs"]["prompt"] == "__POSITIVO__"          # o original não é alterado
    outro, _ = wf.montar({"positivo": "x", "negativo": "borrado"})
    assert outro["10"]["inputs"]["negative_prompt"] == "borrado"


def test_campo_obrigatorio_e_limites():
    wf = Workflow(PASTA_WF / "modelo")
    with pytest.raises(ErroComfy, match="obrigatório"):
        wf.montar({"positivo": ""})
    pronto, _ = wf.montar({"positivo": "x", "lora": 5, "seed": "123"})
    assert pronto["2"]["inputs"]["strength_model"] == 0.9 and pronto["12"]["inputs"]["seed"] == 123


def test_manifesto_com_no_que_nao_existe(tmp_path):
    pasta = tmp_path / "quebrado"
    pasta.mkdir()
    (pasta / "workflow_api.json").write_text(json.dumps({"1": {"inputs": {"text": ""}, "class_type": "X"}}))
    (pasta / "manifesto.json").write_text(json.dumps({"campos": [{"id": "positivo", "no": "9", "entrada": "text"}], "saida": {"no": "1"}}))
    with pytest.raises(ErroComfy, match="nó 9.text"):
        Workflow(pasta)
    with pytest.raises(ErroComfy, match="falta"):
        Workflow(tmp_path / "nao-existe")


def test_resumo_dos_erros_do_comfyui():
    detalhe = {"error": {"message": "Prompt outputs failed validation"},
               "node_errors": {"1": {"class_type": "UNETLoader", "errors": [{"message": "Value not in list", "details": "unet_name: x.safetensors"}]}}}
    texto = comfy_cliente.erro_de_validacao(detalhe)
    assert "nó 1 (UNETLoader)" in texto and "x.safetensors" in texto
    status = {"status_str": "error", "messages": [["execution_error", {"node_id": "12", "node_type": "KSampler",
                                                                       "exception_message": "Traceback\nCUDA out of memory"}]]}
    assert comfy_cliente.erro_de_execucao(status) == "nó 12 (KSampler): CUDA out of memory"


# ── O agente com ComfyUI e Solo Bot de mentira ──────────────────────
class ComfyFalso:
    def __init__(self, no_ar=True, erro=None, demora=0):
        self.ar, self.erro, self.demora = no_ar, erro, demora
        self.enfileirados, self.interrompido = [], False

    def no_ar(self):
        return self.ar

    def enfileirar(self, wf):
        self.enfileirados.append(wf)
        return "pid-1"

    def esperar(self, prompt_id, limite, ao_progredir=None, relogio=None, dormir=None):
        if ao_progredir:
            for s in range(0, self.demora + 1, 30):
                ao_progredir(s)
        if self.erro:
            raise ErroComfy(self.erro)
        return {"outputs": {"23": {"images": [{"filename": "modelo_upscale_00001_.png", "subfolder": "modelo", "type": "output"}]}},
                "status": {"status_str": "success", "completed": True}}

    def baixar(self, imagem):
        return _png()

    def interromper(self):
        self.interrompido = True


class BotFalso:
    def __init__(self, pedidos=(), concluir=(200,), progresso=200):
        self.pedidos = list(pedidos)
        self.respostas_concluir = list(concluir)
        self.status_progresso = progresso
        self.chamadas = []

    def proximo(self):
        self.chamadas.append(("proximo",))
        return (200, self.pedidos.pop(0)) if self.pedidos else (204, None)

    def progresso(self, pid, valor):
        self.chamadas.append(("progresso", pid, valor))
        return self.status_progresso, {}

    def concluir(self, pid, b64, mime, seed=None, segundos=None, **k):
        self.chamadas.append(("concluir", pid, mime, base64.b64decode(b64)[:3]))
        st = self.respostas_concluir.pop(0) if len(self.respostas_concluir) > 1 else self.respostas_concluir[0]
        return st, {"detail": "x"} if st != 200 else {"ok": True}

    def falhar(self, pid, erro):
        self.chamadas.append(("falhar", pid, erro))
        return 200, {}


def _cfg(tmp_path, **extra):
    cfg = dict(agente.PADROES, render_token="t", pasta_resultados=str(tmp_path / "res"), pasta_workflows=str(PASTA_WF))
    cfg.update(extra)
    return cfg


PEDIDO = {"id": 5, "workflow": "modelo", "positivo": "Mulher ruiva", "negativo": None, "titulo": "Ruiva", "prompt_id": "p1", "tentativa": 1}


def test_fila_vazia_e_comfy_fora(tmp_path):
    bot = BotFalso()
    a = agente.Agente(_cfg(tmp_path), bot, ComfyFalso(), dormir=lambda s: None)
    assert a.uma_volta() == 10 and bot.chamadas == [("proximo",)]
    bot.chamadas.clear()
    a = agente.Agente(_cfg(tmp_path), bot, ComfyFalso(no_ar=False), dormir=lambda s: None)
    assert a.uma_volta() == 30 and bot.chamadas == []          # sem ComfyUI, não pega pedido


def test_gera_entrega_e_guarda_copia(tmp_path):
    bot, comfy = BotFalso([dict(PEDIDO)]), ComfyFalso(demora=120)
    a = agente.Agente(_cfg(tmp_path), bot, comfy, dormir=lambda s: None)
    assert a.uma_volta() == 0
    assert comfy.enfileirados[0]["10"]["inputs"]["prompt"] == "Mulher ruiva"
    tipos = [c[0] for c in bot.chamadas]
    assert tipos.count("progresso") == 2 and tipos[-1] == "concluir"
    try:
        import PIL  # noqa: F401
        assert bot.chamadas[-1][2:] == ("image/jpeg", b"\xff\xd8\xff")
    except ImportError:
        assert bot.chamadas[-1][2] == "image/png"
    copias = list((tmp_path / "res").rglob("render_5.*"))
    assert {c.suffix for c in copias} == {".png", ".json"}
    meta = json.loads(next(c for c in copias if c.suffix == ".json").read_text(encoding="utf-8"))
    assert meta["prompt_id"] == "p1" and isinstance(meta["valores"]["seed"], int)


def test_erro_do_comfyui_avisa_o_solo_bot(tmp_path):
    bot = BotFalso([dict(PEDIDO)])
    agente.Agente(_cfg(tmp_path), bot, ComfyFalso(erro="nó 12 (KSampler): CUDA out of memory"), dormir=lambda s: None).uma_volta()
    assert bot.chamadas[-1] == ("falhar", 5, "nó 12 (KSampler): CUDA out of memory")


def test_workflow_inexistente_vira_falha_legivel(tmp_path):
    bot = BotFalso([dict(PEDIDO, workflow="sumiu")])
    agente.Agente(_cfg(tmp_path), bot, ComfyFalso(), dormir=lambda s: None).uma_volta()
    assert bot.chamadas[-1][0] == "falhar" and "sumiu" in bot.chamadas[-1][2]


def test_envio_tenta_de_novo_e_desiste(tmp_path):
    esperas = []
    bot = BotFalso([dict(PEDIDO)], concluir=(502, 0, 200))
    agente.Agente(_cfg(tmp_path), bot, ComfyFalso(), dormir=esperas.append).uma_volta()
    # só o envio é repetido, com espera crescente (30 s, depois 1 min em dois passos de 30 s, dando notícia no meio)
    assert [c[0] for c in bot.chamadas].count("concluir") == 3 and esperas == [30, 30, 30]
    bot = BotFalso([dict(PEDIDO)], concluir=(502,))
    agente.Agente(_cfg(tmp_path), bot, ComfyFalso(), dormir=lambda s: None).uma_volta()
    assert [c[0] for c in bot.chamadas].count("concluir") == 6       # o envio e as 5 novas tentativas
    assert bot.chamadas[-1][0] == "falhar" and "falha de envio" in bot.chamadas[-1][2] and "6 tentativas" in bot.chamadas[-1][2]


def test_cancelado_no_meio_interrompe_o_comfyui(tmp_path):
    bot, comfy = BotFalso([dict(PEDIDO)], progresso=409), ComfyFalso(demora=120)
    agente.Agente(_cfg(tmp_path), bot, comfy, dormir=lambda s: None).uma_volta()
    assert comfy.interrompido and "concluir" not in [c[0] for c in bot.chamadas] and "falhar" not in [c[0] for c in bot.chamadas]


def test_config_exige_token(tmp_path, monkeypatch):
    monkeypatch.delenv("SOLO_RENDER_TOKEN", raising=False)
    (tmp_path / "config.json").write_text(json.dumps({"render_token": ""}))
    with pytest.raises(agente.ErroAgente, match="render_token"):
        agente.carregar_config(tmp_path / "config.json")
    (tmp_path / "config.json").write_text(json.dumps({"render_token": "abc", "solo_bot_url": "https://x.dev/"}))
    cfg = agente.carregar_config(tmp_path / "config.json")
    assert cfg["render_token"] == "abc" and cfg["solo_bot_url"] == "https://x.dev" and cfg["envio_esperas_s"] == [30, 60, 120, 240, 480]
    (tmp_path / "config.json").write_text(json.dumps({"render_token": "abc", "comfyui_url": "http://127.0.0.1:8189",
                                                      "workflows_dir": "workflows"}))
    cfg = agente.carregar_config(tmp_path / "config.json")
    assert cfg["comfy_url"] == "http://127.0.0.1:8189" and Path(cfg["pasta_workflows"]) == PASTA_WF


# ── Ponta a ponta: agente → Solo Bot de verdade (TestClient) → Solo Prompts de mentira ──
class SoloBotDoTeste(agente.SoloBot):
    def __init__(self, cliente, token):
        super().__init__("http://teste", token)
        self.cliente = cliente

    def _pedir(self, metodo, rota, corpo=None):
        r = self.cliente.request(metodo, f"/api/render{rota}", json=corpo, headers={"X-Render-Token": self.token})
        return r.status_code, (r.json() if r.content else None)

    def baixar_base(self, pid):
        r = self.cliente.get(f"/api/render/{pid}/base", headers={"X-Render-Token": self.token})
        return r.status_code, (r.content if r.status_code == 200 else None)

    def baixar_ref(self, pid, n):
        r = self.cliente.get(f"/api/render/{pid}/ref/{n}", headers={"X-Render-Token": self.token})
        return r.status_code, (r.content if r.status_code == 200 else None)


def test_ponta_a_ponta(cliente, caixa, monkeypatch, tmp_path):
    import config
    from database import CanalVinculo, Conta, RenderPedido, SessionLocal
    from nucleo import fila_render, modulos
    monkeypatch.setattr(config, "RENDER_TOKEN", "tok")
    monkeypatch.setattr(config, "RENDER_DIR", str(tmp_path / "render"))
    recebidas = []
    monkeypatch.setattr(modulos, "por_chave", lambda k: modulos.Modulo("prompts", "Solo Prompts", "", "", "", "http://p", "t", ""))
    monkeypatch.setattr(modulos, "chamar", lambda mod, rota, corpo: recebidas.append((rota, corpo["mime"])) or {"ok": True})
    db = SessionLocal()
    conta = Conta(nome="Arquiteto", usuario="arq-e2e", senha_hash="x", admin=True, render_auto=True)
    db.add(conta)
    db.commit()
    db.add(CanalVinculo(conta_id=conta.id, canal="telegram", origem="tg-e2e"))
    db.commit()
    pid = fila_render.enfileirar(conta.id, "modelo", "p77", "7", "Ruiva", "Mulher ruiva na praia", canal="telegram")

    a = agente.Agente(_cfg(tmp_path), SoloBotDoTeste(cliente, "tok"), ComfyFalso(), dormir=lambda s: None)
    assert a.uma_volta() == 0
    assert recebidas and recebidas[0][0] == "prompts/p77/imagem"
    assert db.get(RenderPedido, pid).status == "pronto"
    assert [e for e in caixa if e[0] == "midia-telegram"]
    assert a.uma_volta() == 10                     # fila vazia de novo
    db.close()


# ── HTTP de verdade (urllib) contra servidores locais de mentira ────
def _servidor(tratar):
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _responder(self):
            tamanho = int(self.headers.get("Content-Length") or 0)
            corpo = json.loads(self.rfile.read(tamanho)) if tamanho else None
            status, saida, tipo = tratar(self.command, self.path, dict(self.headers), corpo)
            dados = saida if isinstance(saida, bytes) else (json.dumps(saida).encode() if saida is not None else b"")
            self.send_response(status)
            self.send_header("Content-Type", tipo)
            self.send_header("Content-Length", str(len(dados)))
            self.end_headers()
            self.wfile.write(dados)
        do_GET = do_POST = _responder

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}"


def test_clientes_http_reais():
    imagem = _png()
    historico = {"pid-9": {"outputs": {"23": {"images": [{"filename": "a.png", "subfolder": "modelo", "type": "output"}]}},
                           "status": {"status_str": "success", "completed": True}}}

    def comfy(metodo, rota, cab, corpo):
        if rota == "/system_stats":
            return 200, {"devices": [{"vram_free": 8 * 1024 ** 3}]}, "application/json"
        if rota == "/prompt":
            if corpo["prompt"].get("ruim"):
                return 400, {"error": {"message": "Prompt outputs failed validation"}, "node_errors": {}}, "application/json"
            return 200, {"prompt_id": "pid-9", "node_errors": {}}, "application/json"
        if rota.startswith("/history/"):
            return 200, historico, "application/json"
        if rota.startswith("/view?") and "filename=a.png" in rota and "subfolder=modelo" in rota:
            return 200, imagem, "image/png"
        return 404, {}, "application/json"

    srv, url = _servidor(comfy)
    try:
        c = comfy_cliente.Comfy(url)
        assert c.no_ar() and c.vram_livre_gb() == 8.0
        assert c.enfileirar({"1": {}}) == "pid-9"
        with pytest.raises(ErroComfy, match="failed validation"):
            c.enfileirar({"ruim": True})
        h = c.esperar("pid-9", 5, dormir=lambda s: None)
        assert c.baixar(Workflow(PASTA_WF / "modelo").imagem_de_saida(h)) == imagem
    finally:
        srv.shutdown()
    assert not comfy_cliente.Comfy("http://127.0.0.1:9").no_ar()

    vistos = []

    def bot(metodo, rota, cab, corpo):
        vistos.append((metodo, rota, cab.get("X-Render-Token"), corpo))
        if cab.get("X-Render-Token") != "tok":
            return 403, {"detail": "token"}, "application/json"
        if rota == "/api/render/proximo":
            return 204, None, "application/json"
        return 200, {"ok": True}, "application/json"

    srv, url = _servidor(bot)
    try:
        b = agente.SoloBot(url, "tok")
        assert b.proximo() == (204, None)
        assert b.concluir(3, "QUJD", "image/jpeg", 42, 1.5) == (200, {"ok": True})
        assert vistos[-1][3] == {"base64": "QUJD", "mime": "image/jpeg", "seed": "42", "segundos": 1.5}
        assert agente.SoloBot(url, "errado").saude()[0] == 403
    finally:
        srv.shutdown()
    assert agente.SoloBot("http://127.0.0.1:9", "tok").proximo() == (0, None)


def test_abre_o_comfyui_uma_vez_sem_start(tmp_path, monkeypatch):
    bat = tmp_path / "iniciar_comfyui.bat"
    bat.write_text("@echo off")
    chamadas = []
    monkeypatch.setattr(agente.subprocess, "Popen", lambda cmd, **k: chamadas.append((cmd, k)))
    a = agente.Agente(_cfg(tmp_path, comfy_iniciar=str(bat)), BotFalso(), ComfyFalso(no_ar=False), dormir=lambda s: None)
    a.uma_volta()
    a.uma_volta()
    assert len(chamadas) == 1
    cmd, k = chamadas[0]
    assert cmd == ["cmd", "/c", str(bat)] and "start" not in cmd and k["cwd"] == str(tmp_path)
    a = agente.Agente(_cfg(tmp_path, comfy_iniciar=str(tmp_path / "nao-existe.bat")), BotFalso(), ComfyFalso(no_ar=False))
    a.uma_volta()
    assert len(chamadas) == 1                      # caminho errado: não tenta abrir


# ── Fase B: foto base, duração e vídeo ──────────────────────────────
def _workflows_de_edicao(raiz: Path) -> Path:
    """Cópia do 'modelo' real + 'edicao' e 'video_mystic' de mentira, no formato que o Claude Code vai entregar."""
    import shutil
    shutil.copytree(PASTA_WF / "modelo", raiz / "modelo")
    (raiz / "edicao").mkdir()
    (raiz / "edicao" / "workflow_api.json").write_text(json.dumps({
        "1": {"class_type": "LoadImage", "inputs": {"image": "__IMAGEM__"}},
        "2": {"class_type": "TextEncodeQwenImageEdit", "inputs": {"prompt": "__POSITIVO__", "image": ["1", 0]}},
        "3": {"class_type": "KSampler", "inputs": {"seed": 1}},
        "9": {"class_type": "SaveImage", "inputs": {"filename_prefix": "edicao/edicao"}}}))
    (raiz / "edicao" / "manifesto.json").write_text(json.dumps({
        "id": "edicao", "tempo_estimado_s": 60, "campos": [
            {"id": "imagem", "tipo": "imagem", "no": "1", "entrada": "image", "obrigatorio": True},
            {"id": "positivo", "tipo": "texto", "no": "2", "entrada": "prompt", "obrigatorio": True},
            {"id": "seed", "tipo": "seed", "no": "3", "entrada": "seed", "padrao": "aleatoria"}],
        "saida": {"no": "9", "tipo": "imagem"}, "envio": {"lado_maior": 2048, "qualidade": 92}}))
    (raiz / "video_mystic").mkdir()
    (raiz / "video_mystic" / "workflow_api.json").write_text(json.dumps({
        "1": {"class_type": "LoadImage", "inputs": {"image": "__IMAGEM__"}},
        "2": {"class_type": "CLIPTextEncode", "inputs": {"text": "__POSITIVO__"}},
        "4": {"class_type": "MiniMaxI2V", "inputs": {"length": 121, "seed": 1}},
        "9": {"class_type": "VHS_VideoCombine", "inputs": {"frame_rate": 24}}}))
    (raiz / "video_mystic" / "manifesto.json").write_text(json.dumps({
        "id": "video_mystic", "limite_s": 1800, "campos": [
            {"id": "imagem", "tipo": "imagem", "no": "1", "entrada": "image", "obrigatorio": True},
            {"id": "positivo", "tipo": "texto", "no": "2", "entrada": "text", "obrigatorio": True},
            {"id": "duracao", "tipo": "duracao", "no": "4", "entrada": "length", "padrao": 6, "fps": 24, "mais": 1, "min": 2, "max": 15},
            {"id": "seed", "tipo": "seed", "no": "4", "entrada": "seed", "padrao": "aleatoria"}],
        "saida": {"no": "9", "tipo": "video"}}))
    (raiz / "video_ref").mkdir()                     # Ref2VA: 1º quadro + foto do rosto da modelo (ref1)
    (raiz / "video_ref" / "workflow_api.json").write_text(json.dumps({
        "1": {"class_type": "LoadImage", "inputs": {"image": "__IMAGEM__"}},
        "3": {"class_type": "LoadImage", "inputs": {"image": "__ROSTO__"}},
        "2": {"class_type": "StringConcatenate", "inputs": {"string_a": "<Picture 1> is only the face.", "string_b": "__POSITIVO__"}},
        "4": {"class_type": "MiniMaxRef2VA", "inputs": {"length": 121, "seed": 1}},
        "9": {"class_type": "VHS_VideoCombine", "inputs": {"frame_rate": 24}}}))
    (raiz / "video_ref" / "manifesto.json").write_text(json.dumps({
        "id": "video_ref", "limite_s": 1800, "campos": [
            {"id": "imagem", "tipo": "imagem", "no": "1", "entrada": "image", "obrigatorio": True},
            {"id": "ref1", "tipo": "imagem", "no": "3", "entrada": "image", "obrigatorio": False, "papel": "rosto da modelo"},
            {"id": "positivo", "tipo": "texto", "no": "2", "entrada": "string_b", "obrigatorio": True},
            {"id": "duracao", "tipo": "duracao", "no": "4", "entrada": "length", "padrao": 6, "fps": 24, "mais": 1, "min": 2, "max": 15},
            {"id": "seed", "tipo": "seed", "no": "4", "entrada": "seed", "padrao": "aleatoria"}],
        "saida": {"no": "9", "tipo": "video"}}))
    return raiz


MP4_FALSO = b"\x00\x00\x00\x18ftypmp42" + b"0" * 64


class ComfyDeEdicao(ComfyFalso):
    def __init__(self, video=False, **k):
        super().__init__(**k)
        self.video, self.subidas, self.limites = video, [], []

    def enviar_imagem(self, conteudo, nome):
        self.subidas.append((nome, conteudo[:3]))
        return f"solo_render/{nome}"

    def esperar(self, prompt_id, limite, ao_progredir=None, relogio=None, dormir=None):
        self.limites.append(limite)
        if self.video:
            return {"outputs": {"9": {"gifs": [{"filename": "minimax_00001.png"}, {"filename": "minimax_00001.mp4", "subfolder": "", "type": "output"}]}}}
        return {"outputs": {"9": {"images": [{"filename": "edicao_00001_.png", "subfolder": "edicao", "type": "output"}]}}}

    def baixar(self, item):
        return MP4_FALSO if item["filename"].endswith(".mp4") else _png()


class BotComBase(BotFalso):
    def __init__(self, *a, base=(200, b"\xff\xd8\xff" + b"0" * 40), **k):
        super().__init__(*a, **k)
        self.resposta_base = base

    def baixar_base(self, pid):
        self.chamadas.append(("base", pid))
        return self.resposta_base

    def concluir(self, pid, b64, mime, seed=None, segundos=None, **k):
        self.chamadas.append(("concluir", pid, mime, base64.b64decode(b64)[:8]))
        self.quadro = k.get("quadro_final")
        return 200, {"ok": True}


def test_duracao_vira_quadros_e_respeita_limites(tmp_path):
    wf = Workflow(_workflows_de_edicao(tmp_path) / "video_mystic")
    pronto, usados = wf.montar({"positivo": "she turns", "imagem": "solo_render/base_1.jpg", "duracao": 6})
    assert pronto["4"]["inputs"]["length"] == 145 and usados["duracao"] == 6.0          # 6 s × 24 + 1
    assert pronto["1"]["inputs"]["image"] == "solo_render/base_1.jpg"
    assert wf.montar({"positivo": "x", "imagem": "a", "duracao": 40})[0]["4"]["inputs"]["length"] == 15 * 24 + 1
    assert wf.montar({"positivo": "x", "imagem": "a"})[0]["4"]["inputs"]["length"] == 145   # sem duração: padrão
    with pytest.raises(ErroComfy, match="obrigatório"):
        wf.montar({"positivo": "x"})                                                       # sem foto base
    assert wf.precisa_de_base() and wf.tipo_saida == "video"
    assert not Workflow(PASTA_WF / "modelo").precisa_de_base()


def test_saida_de_video_procura_o_mp4():
    wf = Workflow.__new__(Workflow)
    wf.manifesto = {"saida": {"no": "9", "tipo": "video"}}
    hist = {"outputs": {"9": {"images": [{"filename": "previa.png"}, {"filename": "clip.mp4"}]}}}
    assert wf.arquivo_de_saida(hist)["filename"] == "clip.mp4"
    with pytest.raises(ErroComfy, match="mp4"):
        wf.arquivo_de_saida({"outputs": {"9": {"gifs": [{"filename": "clip.webm"}]}}})


def test_fotoedit_sobe_a_base_e_devolve_foto(tmp_path):
    bot, comfy = BotComBase([dict(PEDIDO, workflow="edicao", comando="fotoedit", tipo="imagem", base=True,
                                  positivo="Make her sit on the counter")]), ComfyDeEdicao()
    agente.Agente(_cfg(tmp_path, pasta_workflows=str(_workflows_de_edicao(tmp_path / "wf"))), bot, comfy,
                  dormir=lambda s: None).uma_volta()
    assert bot.chamadas[1] == ("base", 5) and comfy.subidas == [("base_5.jpg", b"\xff\xd8\xff")]
    enviado = comfy.enfileirados[0]
    assert enviado["1"]["inputs"]["image"] == "solo_render/base_5.jpg" and enviado["2"]["inputs"]["prompt"] == "Make her sit on the counter"
    assert bot.chamadas[-1][0] == "concluir" and comfy.limites == [900]


def test_animafoto_devolve_mp4_sem_converter(tmp_path):
    bot = BotComBase([dict(PEDIDO, workflow="video_mystic", comando="animafoto", tipo="video", base=True,
                           positivo="she turns around, static camera", duracao=8)])
    comfy = ComfyDeEdicao(video=True)
    agente.Agente(_cfg(tmp_path, pasta_workflows=str(_workflows_de_edicao(tmp_path / "wf"))), bot, comfy,
                  dormir=lambda s: None).uma_volta()
    assert comfy.enfileirados[0]["4"]["inputs"]["length"] == 8 * 24 + 1 and comfy.limites == [1800]
    assert bot.chamadas[-1] == ("concluir", 5, "video/mp4", MP4_FALSO[:8])
    assert list((tmp_path / "res").rglob("render_5.mp4"))


def test_sem_base_no_solo_bot_vira_falha(tmp_path):
    bot = BotComBase([dict(PEDIDO, workflow="edicao", comando="fotoedit", base=True)], base=(404, None))
    comfy = ComfyDeEdicao()
    agente.Agente(_cfg(tmp_path, pasta_workflows=str(_workflows_de_edicao(tmp_path / "wf"))), bot, comfy,
                  dormir=lambda s: None).uma_volta()
    assert bot.chamadas[-1][0] == "falhar" and "baixar a base" in bot.chamadas[-1][2] and not comfy.enfileirados


def test_video_grande_precisa_de_ffmpeg(monkeypatch):
    assert agente.video_para_envio(MP4_FALSO) == MP4_FALSO
    monkeypatch.setattr(agente.shutil, "which", lambda n: None)
    monkeypatch.setitem(sys.modules, "imageio_ffmpeg", None)
    with pytest.raises(ErroComfy, match="ffmpeg"):
        agente.video_para_envio(MP4_FALSO, limite=10)


def test_video_grande_e_comprimido_com_ffmpeg(tmp_path):
    import shutil
    import subprocess
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        pytest.skip("sem ffmpeg nesta máquina")
    clip = tmp_path / "c.mp4"
    subprocess.run([ffmpeg, "-y", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=size=640x360:rate=24", "-t", "2",
                    "-c:v", "libx264", "-crf", "0", "-pix_fmt", "yuv420p", str(clip)], check=True)
    grande = clip.read_bytes()
    menor = agente.video_para_envio(grande, limite=len(grande) // 3, ffmpeg=ffmpeg)
    assert len(menor) <= len(grande) // 3 and menor[4:8] == b"ftyp"


def test_upload_e_base_por_http_real():
    vistos = []

    def comfy(metodo, rota, cab, corpo):
        return 200, {}, "application/json"

    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_POST(self):
            corpo = self.rfile.read(int(self.headers["Content-Length"]))
            vistos.append((self.path, self.headers["Content-Type"], corpo))
            dados = json.dumps({"name": "base_7.jpg", "subfolder": "solo_render", "type": "input"}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(dados)))
            self.end_headers()
            self.wfile.write(dados)

        def do_GET(self):
            ok = self.headers.get("X-Render-Token") == "tok" and self.path == "/api/render/7/base"
            dados = b"\xff\xd8\xffFOTO" if ok else b""
            self.send_response(200 if ok else 404)
            self.send_header("Content-Length", str(len(dados)))
            self.end_headers()
            self.wfile.write(dados)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{srv.server_address[1]}"
    try:
        assert comfy_cliente.Comfy(url).enviar_imagem(b"\xff\xd8\xffFOTO", "base_7.jpg") == "solo_render/base_7.jpg"
        rota, tipo, corpo = vistos[0]
        assert rota == "/upload/image" and tipo.startswith("multipart/form-data; boundary=")
        assert b'filename="base_7.jpg"' in corpo and b"\xff\xd8\xffFOTO" in corpo and b'name="overwrite"' in corpo
        assert agente.SoloBot(url, "tok").baixar_base(7) == (200, b"\xff\xd8\xffFOTO")
        assert agente.SoloBot(url, "errado").baixar_base(7)[0] == 404
    finally:
        srv.shutdown()


def test_sessao_completa_ponta_a_ponta(cliente, caixa, monkeypatch, tmp_path):
    """/promptmodelo → /fotoedit → /animafoto: Solo Bot de verdade, agente de verdade, ComfyUI de mentira."""
    import config
    from database import CanalVinculo, Conta, RenderPedido, SessionLocal
    from nucleo import fila_render, modulos
    monkeypatch.setattr(config, "RENDER_TOKEN", "tok")
    monkeypatch.setattr(config, "RENDER_DIR", str(tmp_path / "render"))
    monkeypatch.setattr(modulos, "por_chave", lambda k: modulos.Modulo("prompts", "Solo Prompts", "", "", "", "http://p", "t", ""))
    monkeypatch.setattr(modulos, "chamar", lambda mod, rota, corpo: {"ok": True})
    monkeypatch.setattr(fila_render, "traduzir", lambda texto, cmd: "EN " + texto)
    monkeypatch.setattr(agente, "para_envio", lambda conteudo, envio: (b"\xff\xd8\xff\xe0" + conteudo[:20], "image/jpeg"))
    db = SessionLocal()
    conta = Conta(nome="Arquiteto", usuario="arq-sessao", senha_hash="x", admin=True, render_auto=True)
    db.add(conta)
    db.commit()
    db.add(CanalVinculo(conta_id=conta.id, canal="whatsapp", origem="wa-sessao"))
    db.commit()
    cid = conta.id
    fila_render.enfileirar(cid, "modelo", "p1", "7", "Ruiva", "Mulher ruiva\n\nNegative prompt: blurry", canal="whatsapp")
    fila_render.pedir(db, db.get(Conta, cid), "whatsapp", "fotoedit", "sentada no balcão")
    fila_render.pedir(db, db.get(Conta, cid), "whatsapp", "animafoto", "8s vira de costas")

    class ComfySessao(ComfyDeEdicao):
        def esperar(self, prompt_id, limite, ao_progredir=None, relogio=None, dormir=None):
            wf = self.enfileirados[-1]
            if "4" in wf and "length" in wf["4"]["inputs"]:
                return {"outputs": {"9": {"gifs": [{"filename": "v.mp4"}]}}}
            no = "9" if "1" in wf and wf["1"]["class_type"] == "LoadImage" else "23"
            return {"outputs": {no: {"images": [{"filename": f"{no}.png"}]}}}

    comfy = ComfySessao()
    a = agente.Agente(_cfg(tmp_path, pasta_workflows=str(_workflows_de_edicao(tmp_path / "wf"))),
                      SoloBotDoTeste(cliente, "tok"), comfy, dormir=lambda s: None)
    assert [a.uma_volta() for _ in range(4)] == [0, 0, 0, 10]
    modelo, edicao, video = db.query(RenderPedido).order_by(RenderPedido.id).all()
    db.expire_all()
    assert [p.status for p in (modelo, edicao, video)] == ["pronto"] * 3
    assert edicao.base_id == modelo.id and video.base_id == edicao.id            # a edição virou a base do vídeo
    assert comfy.enfileirados[1]["2"]["inputs"]["prompt"] == "EN sentada no balcão"
    assert comfy.enfileirados[2]["4"]["inputs"]["length"] == 8 * 24 + 1
    assert [s[0] for s in comfy.subidas] == [f"base_{edicao.id}.jpg", f"base_{video.id}.jpg"]
    mimes = [e[2]["mime"] for e in caixa if e[0] == "midia-whatsapp"]
    assert mimes == ["image/jpeg", "image/jpeg", "video/mp4"]
    assert fila_render.base_atual(db, db.get(Conta, cid)).id == edicao.id
    db.close()


# ── /estender: último quadro + emenda ───────────────────────────────
def _mp4(tmp_path, nome, segundos, fonte="testsrc", tom=440, taxa=48000, som=True):
    import shutil
    import subprocess
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        pytest.skip("sem ffmpeg nesta máquina")
    pytest.importorskip("av")
    alvo = tmp_path / f"{nome}.mp4"
    cmd = [ffmpeg, "-y", "-loglevel", "error", "-f", "lavfi", "-i", (f"{fonte}size=512x896:rate=24" if fonte.endswith(":") else f"{fonte}=size=512x896:rate=24")]
    if som:
        cmd += ["-f", "lavfi", "-i", f"sine=frequency={tom}:sample_rate={taxa}", "-c:a", "aac", "-shortest"]
    subprocess.run(cmd + ["-t", str(segundos), "-c:v", "libx264", "-pix_fmt", "yuv420p", str(alvo)], check=True)
    return alvo.read_bytes()


def _quadros_e_som(conteudo):
    import av
    with av.open(io.BytesIO(conteudo)) as c:
        n = sum(1 for _ in c.decode(video=0))
        som = c.streams.audio[0].duration * c.streams.audio[0].time_base if c.streams.audio else None
    return n, (float(som) if som is not None else None)


def test_emenda_tira_o_quadro_repetido_e_alinha_o_som(tmp_path):
    import video_util
    a = _mp4(tmp_path, "a", 3, taxa=44100)
    b = _mp4(tmp_path, "b", 2, fonte="testsrc2", tom=880, taxa=48000)
    mudo = _mp4(tmp_path, "m", 2, fonte="color=c=red:", som=False)
    assert video_util.ultimo_quadro(a)[:4] == b"\x89PNG"
    ab = video_util.emendar(a, b)
    quadros, som = _quadros_e_som(ab)
    assert quadros == 72 + 48 - 1 and abs(som - quadros / 24) < 0.03         # som termina junto com a imagem
    assert _quadros_e_som(video_util.emendar(a, mudo))[0] == 72 + 47        # o novo sem som: completa com silêncio
    assert _quadros_e_som(video_util.emendar(mudo, mudo))[1] is None        # nenhum com som: sai sem som
    abb = video_util.emendar(ab, b)
    assert _quadros_e_som(abb)[0] == 119 + 47


def test_emenda_copia_a_imagem_do_anterior_sem_recodificar(tmp_path):
    """Recodificar o vídeo inteiro a cada /estender tirava ~4% da nitidez dos trechos antigos por emenda. Depois da
    1ª emenda (que recodifica o vídeo vindo de fora), as seguintes copiam a imagem do anterior pacote a pacote."""
    np = pytest.importorskip("numpy")
    a = _mp4(tmp_path, "a", 3)                                   # pula sem ffmpeg ou sem o PyAV
    b = _mp4(tmp_path, "b", 2, fonte="testsrc2", tom=880)
    import av
    import video_util

    def quadros(v):
        with av.open(io.BytesIO(v)) as c:
            return [f.to_ndarray(format="rgb24") for f in c.decode(video=0)]

    ab = video_util.emendar(a, b)
    abb = video_util._emendar_copiando(ab, b, 16, True, True)
    assert abb is not None                                        # mesmo codificador: copia
    q_ab, q_abb = quadros(ab), quadros(abb)
    assert len(q_abb) == 119 + 47
    assert all(np.array_equal(x, y) for x, y in zip(q_ab, q_abb[:119]))    # o anterior sai idêntico, bit a bit
    n, som = _quadros_e_som(abb)
    assert abs(som - n / 24) < 0.03                               # o som continua terminando junto com a imagem
    sem_repetir = video_util._emendar_copiando(ab, b, 16, True, False)
    assert len(quadros(sem_repetir)) == 119 + 48                  # latente: o 1º quadro do novo fica
    assert _quadros_e_som(video_util.emendar(abb, b))[0] == 166 + 47


def test_agente_estende_com_o_ultimo_quadro(tmp_path):
    a = _mp4(tmp_path, "a", 3)
    b = _mp4(tmp_path, "b", 2, fonte="testsrc2")

    class ComfyVideo(ComfyDeEdicao):
        def baixar(self, item):
            return b

    bot = BotComBase([dict(PEDIDO, workflow="video_mystic", comando="estender", tipo="video", base=True,
                           positivo="she looks over her shoulder", duracao=6, video_total=9)], base=(200, a))
    enviados = {}
    bot.concluir = lambda pid, b64, mime, seed=None, segundos=None, **k: enviados.update(pid=pid, mime=mime, video=base64.b64decode(b64), **k) or (200, {})
    comfy = ComfyVideo(video=True)
    agente.Agente(_cfg(tmp_path, pasta_workflows=str(_workflows_de_edicao(tmp_path / "wf"))), bot, comfy,
                  dormir=lambda s: None).uma_volta()
    assert comfy.subidas == [("ultimo_5.png", b"\x89PN")]
    assert comfy.enfileirados[0]["1"]["inputs"]["image"] == "solo_render/ultimo_5.png"
    assert enviados["mime"] == "video/mp4" and _quadros_e_som(enviados["video"])[0] == 72 + 47
    assert base64.b64decode(enviados["quadro_final"])[:3] == b"\xff\xd8\xff"            # o último quadro vai junto
    assert list((tmp_path / "res").rglob("render_5.mp4"))


def test_estender_com_base_que_nao_e_video(tmp_path):
    bot = BotComBase([dict(PEDIDO, workflow="video_mystic", comando="estender", tipo="video", base=True)])
    agente.Agente(_cfg(tmp_path, pasta_workflows=str(_workflows_de_edicao(tmp_path / "wf"))), bot, ComfyDeEdicao(video=True),
                  dormir=lambda s: None).uma_volta()
    assert bot.chamadas[-1][0] == "falhar" and "não é um vídeo" in bot.chamadas[-1][2]


def test_estender_ponta_a_ponta(cliente, caixa, monkeypatch, tmp_path):
    import config
    from database import CanalVinculo, Conta, RenderPedido, SessionLocal
    from nucleo import fila_render
    a = _mp4(tmp_path, "a", 3)
    b = _mp4(tmp_path, "b", 2, fonte="testsrc2")
    monkeypatch.setattr(config, "RENDER_TOKEN", "tok")
    monkeypatch.setattr(config, "RENDER_DIR", str(tmp_path / "render"))
    monkeypatch.setattr(fila_render, "traduzir", lambda texto, cmd: "EN " + texto)
    db = SessionLocal()
    conta = Conta(nome="Arquiteto", usuario="arq-estender", senha_hash="x", admin=True)
    db.add(conta)
    db.commit()
    db.add(CanalVinculo(conta_id=conta.id, canal="telegram", origem="tg-estender"))
    db.commit()
    cid = conta.id
    fila_render.base_de_upload(db, db.get(Conta, cid), _png(), "image/png")
    fila_render.pedir(db, db.get(Conta, cid), "telegram", "animafoto", "3s ela vira de costas")
    fila_render.pedir(db, db.get(Conta, cid), "telegram", "estender", "ela olha por cima do ombro")
    fila_render.pedir(db, db.get(Conta, cid), "telegram", "estender", "ela acena")

    class ComfyClipes(ComfyDeEdicao):
        def baixar(self, item):
            return a if len(self.enfileirados) == 1 else b

    comfy = ComfyClipes(video=True)
    ag = agente.Agente(_cfg(tmp_path, pasta_workflows=str(_workflows_de_edicao(tmp_path / "wf"))),
                       SoloBotDoTeste(cliente, "tok"), comfy, dormir=lambda s: None)
    assert [ag.uma_volta() for _ in range(4)] == [0, 0, 0, 10]
    db.expire_all()
    anima, e1, e2 = db.query(RenderPedido).filter(RenderPedido.tipo == "video").order_by(RenderPedido.id).all()
    assert [p.status for p in (anima, e1, e2)] == ["pronto"] * 3 and (e1.base_id, e2.base_id) == (anima.id, e1.id)
    assert [p.video_total for p in (anima, e1, e2)] == [3, 9, 15]
    final = fila_render.caminho(e2).read_bytes()
    assert _quadros_e_som(final)[0] == 72 + 47 + 47                 # vídeo inteiro, sem quadros repetidos nas emendas
    # video_ref: cada trecho sobe o último quadro e a foto do rosto (a base que começou o vídeo)
    assert [s[0] for s in comfy.subidas][1:] == [f"ultimo_{e1.id}.png", f"ref1_{e1.id}.png", f"ultimo_{e2.id}.png", f"ref1_{e2.id}.png"]
    assert [s[1] for s in comfy.subidas][1:] == [b"\x89PN"] * 4
    assert (e1.workflow, e2.workflow) == ("video_ref", "video_ref")
    assert any("agora com 15 s" in e[2] for e in caixa if e[0] == "telegram")
    assert fila_render.quadro_final(e2) is not None                                     # guardado para o /continuar
    db.close()


def test_agente_continuar_emenda_igual_ao_estender(tmp_path):
    a = _mp4(tmp_path, "a", 3)
    b = _mp4(tmp_path, "b", 2, fonte="testsrc2")

    class ComfyVideo(ComfyDeEdicao):
        def baixar(self, item):
            return b

    bot = BotComBase([dict(PEDIDO, workflow="video_mystic", comando="continuar", tipo="video", base=True,
                           positivo="She walks toward the camera", duracao=6)], base=(200, a))
    enviados = {}
    bot.concluir = lambda pid, b64, mime, seed=None, segundos=None, **k: enviados.update(video=base64.b64decode(b64), **k) or (200, {})
    comfy = ComfyVideo(video=True)
    agente.Agente(_cfg(tmp_path, pasta_workflows=str(_workflows_de_edicao(tmp_path / "wf"))), bot, comfy,
                  dormir=lambda s: None).uma_volta()
    assert comfy.subidas == [("ultimo_5.png", b"\x89PN")] and _quadros_e_som(enviados["video"])[0] == 72 + 47


def test_workflows_de_video_salvam_o_ultimo_quadro_em_png():
    for nome in ("video_ref", "video_mystic"):
        wf = Workflow(PASTA_WF / nome)
        no = wf.manifesto["saida"]["ultimo_quadro"]
        salvar = wf.api[no]
        assert salvar["class_type"] == "SaveImage"
        lote = wf.api[salvar["inputs"]["images"][0]]
        assert lote["class_type"] == "ImageFromBatch" and lote["inputs"]["batch_index"] == -1 and lote["inputs"]["length"] == 1
        decodificado = lote["inputs"]["image"][0]
        assert wf.api[decodificado]["class_type"] == "VAEDecode"
        assert any(n["inputs"].get("images") == [decodificado, 0] for n in wf.api.values() if n["class_type"] == "CreateVideo")
        hist = {"outputs": {no: {"images": [{"filename": "video_ultimo_00001_.png", "subfolder": "solo_render", "type": "output"}]}}}
        assert wf.arquivo_ultimo_quadro(hist)["filename"] == "video_ultimo_00001_.png"
        assert wf.arquivo_ultimo_quadro({"outputs": {}}) is None


def test_alinhar_quadro_leva_o_png_as_cores_do_video(tmp_path):
    b = _mp4(tmp_path, "b", 1, fonte="testsrc2", som=False)
    np = pytest.importorskip("numpy")
    import video_util
    from PIL import Image
    with Image.open(io.BytesIO(video_util.ultimo_quadro(b))) as img:
        quadro = np.asarray(img.convert("RGB"), dtype=np.float32)
    claro = io.BytesIO()
    Image.fromarray(np.clip(quadro * 1.1 + 15, 0, 255).astype(np.uint8)).save(claro, "PNG")
    with Image.open(io.BytesIO(video_util.alinhar_quadro(claro.getvalue(), b))) as img:
        alinhado = np.asarray(img.convert("RGB"), dtype=np.float32)
    assert np.abs(alinhado.mean((0, 1)) - quadro.mean((0, 1))).max() < 2
    # PNG de outro tamanho (trecho gerado noutra resolução: a corrente mudou de executor, ou o vídeo veio com /base):
    # é redimensionado para o tamanho do vídeo final, em vez de ser descartado
    pequeno = io.BytesIO()
    Image.fromarray(quadro.astype(np.uint8)).resize((quadro.shape[1] // 2, quadro.shape[0] // 2)).save(pequeno, "PNG")
    with Image.open(io.BytesIO(video_util.alinhar_quadro(pequeno.getvalue(), b))) as img:
        assert img.size == (quadro.shape[1], quadro.shape[0])
        assert np.abs(np.asarray(img.convert("RGB"), dtype=np.float32).mean((0, 1)) - quadro.mean((0, 1))).max() < 3


def test_trecho_seguinte_parte_do_png_do_ultimo_quadro(tmp_path):
    a = _mp4(tmp_path, "a", 3)
    b = _mp4(tmp_path, "b", 2, fonte="testsrc2")
    import video_util
    png_do_comfy = video_util.ultimo_quadro(b)
    pasta = _workflows_de_edicao(tmp_path / "wf")
    manifesto = json.loads((pasta / "video_mystic" / "manifesto.json").read_text())
    manifesto["saida"]["ultimo_quadro"] = "32"
    (pasta / "video_mystic" / "manifesto.json").write_text(json.dumps(manifesto))

    class ComfyComPng(ComfyDeEdicao):
        def enviar_imagem(self, conteudo, nome):
            self.subidas.append((nome, conteudo))
            return f"solo_render/{nome}"

        def esperar(self, *a, **k):
            hist = super().esperar(*a, **k)
            hist["outputs"]["32"] = {"images": [{"filename": "video_ultimo_00001_.png", "subfolder": "solo_render", "type": "output"}]}
            return hist

        def baixar(self, item):
            return png_do_comfy if item["filename"].endswith(".png") else b

    def pedido(pid, base_id=None):
        return dict(PEDIDO, id=pid, workflow="video_mystic", comando="continuar", tipo="video", base=True,
                    positivo="She walks", duracao=6, base_id=base_id)

    def rodar(*pedidos):
        comfy = ComfyComPng(video=True)
        agente.Agente(_cfg(tmp_path, pasta_workflows=str(pasta)), BotComBase(list(pedidos), base=(200, a)), comfy,
                      dormir=lambda s: None).uma_volta()
        return comfy

    rodar(pedido(5))
    video5 = next((tmp_path / "res").rglob("render_5.mp4"))
    png5 = video5.with_name("render_5_ultimo.png")
    assert png5.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
    assert png5.read_bytes() != video_util.ultimo_quadro(video5.read_bytes())     # não é o quadro tirado do mp4
    # o trecho seguinte parte do PNG guardado, não do mp4
    assert rodar(pedido(6, base_id=5)).subidas == [("ultimo_6.png", png5.read_bytes())]
    # sem o PNG, continua tirando o quadro do mp4 como antes
    png5.unlink()
    assert rodar(pedido(7, base_id=5)).subidas == [("ultimo_7.png", video_util.ultimo_quadro(video5.read_bytes()))]


def _media_quadros(conteudo):
    import io
    import av
    import numpy as np
    with av.open(io.BytesIO(conteudo)) as c:
        return np.array([q.to_ndarray(format="rgb24").astype(float).mean((0, 1)) for q in c.decode(video=0)])


def test_emenda_acerta_a_cor_do_trecho_novo(tmp_path):
    """O modelo de vídeo devolve a partida mais escura: a emenda não pode "pular" de cor (nem acumular a cada trecho)."""
    import video_util
    anterior = _mp4(tmp_path, "a", 1, fonte="color=c=0xB48C78:")
    escuro = _mp4(tmp_path, "b", 1, fonte="color=c=0xA07C6E:")          # o mesmo tom, uns 15 níveis abaixo
    sem = _media_quadros(video_util.emendar(anterior, escuro, corrigir_cor=False))
    com = _media_quadros(video_util.emendar(anterior, escuro))
    assert abs(sem[-1] - sem[0]).max() > 8
    assert abs(com[-1] - com[0]).max() < 4 and len(com) == len(sem)     # cor chapada: o yuv420p arredonda uns 3 níveis


def test_animafoto_acerta_a_cor_pela_foto_base(tmp_path):
    pytest.importorskip("PIL")
    import io
    import video_util
    from PIL import Image
    video = _mp4(tmp_path, "v", 1, fonte="color=c=0xA07C6E:")
    foto = io.BytesIO()
    Image.new("RGB", (512, 896), (0xB4, 0x8C, 0x78)).save(foto, "PNG")
    corrigido = _media_quadros(video_util.corrigir_cor(video, foto.getvalue()))
    assert abs(corrigido[0] - [0xB4, 0x8C, 0x78]).max() < 4 and abs(_media_quadros(video)[0] - [0xB4, 0x8C, 0x78]).max() > 10
    igual = io.BytesIO()
    Image.new("RGB", (512, 896), tuple(int(x) for x in _media_quadros(video)[0].round())).save(igual, "PNG")
    assert video_util.corrigir_cor(video, igual.getvalue()) == video        # sem diferença, não recodifica


class BotComRefs(BotComBase):
    def baixar_ref(self, pid, n):
        self.chamadas.append(("ref", pid, n))
        return 200, b"\x89PNG\r\n\x1a\n" + bytes([n]) * 30


class ComfyCena(ComfyDeEdicao):
    def esperar(self, prompt_id, limite, ao_progredir=None, relogio=None, dormir=None):
        self.limites.append(limite)
        return {"outputs": {"11": {"images": [{"filename": "cena_00001_.png", "subfolder": "cena", "type": "output"}]}}}


def _wf_cena(raiz: Path) -> Path:
    import shutil
    _workflows_de_edicao(raiz)
    shutil.copytree(PASTA_WF / "cena", raiz / "cena")
    return raiz


def test_workflow_cena_tem_duas_referencias():
    wf = Workflow(PASTA_WF / "cena")
    assert wf.referencias() == ["ref1", "ref2"] and wf.precisa_de_base()
    assert Workflow(PASTA_WF / "edicao").referencias() == []


def test_referencia_que_nao_veio_repete_a_base(tmp_path):
    bot, comfy = BotComRefs([dict(PEDIDO, workflow="cena", comando="realismo", tipo="imagem", base=True, refs=0,
                                  positivo="Recreate the woman from image 1")]), ComfyCena()
    agente.Agente(_cfg(tmp_path, pasta_workflows=str(_wf_cena(tmp_path / "wf"))), bot, comfy,
                  dormir=lambda s: None).uma_volta()
    enviado = comfy.enfileirados[0]
    assert enviado["7"]["inputs"]["image"] == enviado["13"]["inputs"]["image"] == enviado["14"]["inputs"]["image"] \
        == "solo_render/base_5.jpg"
    assert not [c for c in bot.chamadas if c[0] == "ref"] and bot.chamadas[-1][0] == "concluir"


class ComfyPromptHq(ComfyDeEdicao):
    def esperar(self, prompt_id, limite, ao_progredir=None, relogio=None, dormir=None):
        self.limites.append(limite)
        return {"outputs": {"11": {"images": [{"filename": "prompt_hq_00001_.png", "subfolder": "solo_render", "type": "output"}]},
                            "23": {"images": [{"filename": "prompt_hq_upscale_00001_.png", "subfolder": "solo_render", "type": "output"}]}}}


def test_prompt_hq_manda_a_referencia_uma_vez_so(tmp_path):
    """O /prompt no prompt_hq: a foto de referência entra numa entrada só (no `cena`, repetida em 3, duplicava a
    mulher). Mesmo que o pedido diga que vieram referências, o workflow não tem onde pô-las e nada é baixado."""
    import shutil
    raiz = _workflows_de_edicao(tmp_path / "wf")
    shutil.copytree(PASTA_WF / "prompt_hq", raiz / "prompt_hq")
    for refs in (0, 2):
        bot, comfy = BotComRefs([dict(PEDIDO, workflow="prompt_hq", comando="realismo", tipo="imagem", base=True,
                                      refs=refs, positivo="Image 1 is the only reference: ...")]), ComfyPromptHq()
        agente.Agente(_cfg(tmp_path, pasta_workflows=str(raiz)), bot, comfy, dormir=lambda s: None).uma_volta()
        enviado = comfy.enfileirados[0]
        carregadas = [no["inputs"]["image"] for no in enviado.values() if no["class_type"] == "LoadImage"]
        assert carregadas == ["solo_render/base_5.jpg"]
        imagens = [k for k in enviado["8"]["inputs"] if k.startswith("images.")]
        assert imagens == ["images.image_1"]
        assert len(comfy.subidas) == 1 and not [c for c in bot.chamadas if c[0] == "ref"]
        assert bot.chamadas[-1][0] == "concluir"


def test_referencia_que_veio_sobe_e_a_outra_repete_a_base(tmp_path):
    bot, comfy = BotComRefs([dict(PEDIDO, workflow="cena", comando="addperson", tipo="imagem", base=True, refs=1,
                                  positivo="Add the person from image 2 into image 1")]), ComfyCena()
    agente.Agente(_cfg(tmp_path, pasta_workflows=str(_wf_cena(tmp_path / "wf"))), bot, comfy,
                  dormir=lambda s: None).uma_volta()
    enviado = comfy.enfileirados[0]
    assert ("ref", 5, 1) in bot.chamadas and ("ref1_5.png", b"\x89PN") in comfy.subidas
    assert enviado["13"]["inputs"]["image"] == "solo_render/ref1_5.png"
    assert enviado["14"]["inputs"]["image"] == "solo_render/base_5.jpg" and bot.chamadas[-1][0] == "concluir"


def test_agente_entrada_usa_o_ultimo_quadro_e_o_quadro_final(tmp_path):
    """Pessoa entrando: 1º quadro = último quadro do vídeo base, ref1 = o quadro com a pessoa, e o clipe é emendado."""
    import shutil
    a = _mp4(tmp_path, "a", 3)
    b = _mp4(tmp_path, "b", 2, fonte="testsrc2")
    raiz = _workflows_de_edicao(tmp_path / "wf")
    shutil.copytree(PASTA_WF / "video_quadro_final", raiz / "video_quadro_final")

    class ComfyQF(ComfyDeEdicao):
        def baixar(self, item):
            return b

        def esperar(self, prompt_id, limite, ao_progredir=None, relogio=None, dormir=None):
            return {"outputs": {"18": {"images": [{"filename": "qf_00001_.mp4", "subfolder": "solo_render", "type": "output"}]}}}

    bot = BotComRefs([dict(PEDIDO, workflow="video_quadro_final", comando="entrada", tipo="video", base=True, refs=1,
                           positivo="a man walks in", duracao=8, video_total=11)], base=(200, a))
    enviados = {}
    bot.concluir = lambda pid, b64, mime, seed=None, segundos=None, **k: enviados.update(video=base64.b64decode(b64)) or (200, {})
    comfy = ComfyQF(video=True)
    agente.Agente(_cfg(tmp_path, pasta_workflows=str(raiz)), bot, comfy, dormir=lambda s: None).uma_volta()
    enviado = comfy.enfileirados[0]
    assert enviado["7"]["inputs"]["image"] == "solo_render/ultimo_5.png"
    assert enviado["20"]["inputs"]["image"] == "solo_render/ref1_5.png"
    assert _quadros_e_som(enviados["video"])[0] == 72 + 47                       # emendado no vídeo base


def test_estender_usa_a_copia_local_do_video_base(tmp_path):
    """O servidor pode ter recebido o vídeo comprimido: a emenda parte da cópia local em qualidade cheia."""
    a = _mp4(tmp_path, "a", 3)
    b = _mp4(tmp_path, "b", 2, fonte="testsrc2")
    (tmp_path / "res" / "2026-11-30").mkdir(parents=True)
    (tmp_path / "res" / "2026-11-30" / "render_4.mp4").write_bytes(a)

    class ComfyVideo(ComfyDeEdicao):
        def baixar(self, item):
            return b

    bot = BotComBase([dict(PEDIDO, workflow="video_mystic", comando="estender", tipo="video", base=True, base_id=4,
                           positivo="she waves", duracao=6, video_total=9)], base=(200, b"nao deveria baixar"))
    enviados = {}
    bot.concluir = lambda pid, b64, mime, seed=None, segundos=None, **k: enviados.update(video=base64.b64decode(b64)) or (200, {})
    agente.Agente(_cfg(tmp_path, pasta_workflows=str(_workflows_de_edicao(tmp_path / "wf"))), bot, ComfyVideo(video=True),
                  dormir=lambda s: None).uma_volta()
    assert not [c for c in bot.chamadas if c[0] == "base"] and _quadros_e_som(enviados["video"])[0] == 72 + 47


def _clipe_que_deriva(inicio_rgb, ganho_final, quadros=25, lado=64):
    """Um .mp4 que começa em `inicio_rgb` (array) e vai ganhando contraste até `ganho_final` em volta da média,
    como o modelo de vídeo faz a cada trecho."""
    import av
    import numpy as np
    buf = io.BytesIO()
    with av.open(buf, "w", format="mp4") as saida:
        vs = saida.add_stream("libx264", rate=24)
        vs.width, vs.height, vs.pix_fmt = lado, lado, "yuv420p"
        vs.options = {"crf": "10"}
        media = inicio_rgb.reshape(-1, 3).mean(0)
        for i in range(quadros):
            g = 1 + (ganho_final - 1) * i / (quadros - 1)
            q = np.clip((inicio_rgb - media) * g + media + 6 * i / (quadros - 1), 0, 255).astype(np.uint8)
            for pacote in vs.encode(av.VideoFrame.from_ndarray(q, format="rgb24")):
                saida.mux(pacote)
        for pacote in vs.encode(None):
            saida.mux(pacote)
    return buf.getvalue()


def _ultimo_rgb(conteudo):
    import av
    with av.open(io.BytesIO(conteudo)) as c:
        ultimo = None
        for q in c.decode(video=0):
            ultimo = q
    return ultimo.to_ndarray(format="rgb24").astype(float)


def test_emendas_seguidas_nao_acumulam_contraste_e_brilho(monkeypatch):
    """Vídeo de 72 s do Arquiteto (01/12/2026): cada trecho ganhava um pouco de contraste e brilho e a emenda guardava o
    desvio. Com a âncora no 1º quadro do vídeo, o desvio para de somar e a emenda continua sem salto."""
    pytest.importorskip("av")
    import numpy as np
    import video_util
    rng = np.random.default_rng(1)
    blocos = rng.normal(110, 25, (4, 4, 3))                      # manchas grandes: o h264 não "come" o contraste
    base = np.clip(np.kron(blocos, np.ones((16, 16, 1))), 0, 255)

    def corrente(peso):
        monkeypatch.setattr(video_util, "ANCORA_PESO", peso)
        video = _clipe_que_deriva(base, 1.0)
        saltos = []
        for _ in range(8):                              # 8 trechos, cada um nascendo do último quadro do anterior
            novo = _clipe_que_deriva(_ultimo_rgb(video), 1.12)
            antes = _ultimo_rgb(video)
            video = video_util.emendar(video, novo, crf=10)
            import av
            with av.open(io.BytesIO(video)) as c:
                quadros = [q.to_ndarray(format="rgb24").astype(float) for q in c.decode(video=0)]
            n = len(quadros)
            primeiro_novo = quadros[n - 24]
            saltos.append(abs(primeiro_novo.mean() - antes.mean()))
        fim = _ultimo_rgb(video)
        return fim.std() / base.std(), abs(fim.mean() - base.mean()), max(saltos)

    contraste_sem, brilho_sem, _ = corrente(0.0)
    contraste_com, brilho_com, salto_com = corrente(0.35)
    assert contraste_sem > 1.5                           # sem âncora o contraste dispara (1,12^8 ≈ 2,5)
    assert contraste_com < 1.3 and contraste_com < contraste_sem - 0.3
    assert brilho_com < brilho_sem
    assert salto_com < 3                                 # e a emenda continua invisível


def _com_latente(pasta_wf, arquivo=None):
    """O video_ref de teste com os campos da continuação em latente (nós 5 = salvar, 6 = carregar)."""
    ref = pasta_wf / "video_ref"
    api = json.loads((ref / "workflow_api.json").read_text())
    api["5"] = {"class_type": "H3MotionContextSaveLatent", "inputs": {"clip_index": 0}}
    api["6"] = {"class_type": "H3MotionContextLoadLatent", "inputs": {"clip_index": 0}}
    (ref / "workflow_api.json").write_text(json.dumps(api))
    man = json.loads((ref / "manifesto.json").read_text())
    man["campos"] += [{"id": "latente_salvar", "tipo": "latente_salvar", "no": "5", "entrada": "clip_index"},
                      {"id": "latente_carregar", "tipo": "latente_carregar", "no": "6", "entrada": "clip_index", "padrao": 0}]
    man["latente"] = {"repete_primeiro_quadro": False, **({"arquivo": arquivo} if arquivo else {})}
    (ref / "manifesto.json").write_text(json.dumps(man))
    return pasta_wf


def _corrente_com_latente(cliente, monkeypatch, tmp_path, **cfg):
    import config
    from database import CanalVinculo, Conta, RenderPedido, SessionLocal
    from nucleo import fila_render
    a = _mp4(tmp_path, "a", 3)
    b = _mp4(tmp_path, "b", 2, fonte="testsrc2")
    monkeypatch.setattr(config, "RENDER_TOKEN", "tok")
    monkeypatch.setattr(config, "RENDER_DIR", str(tmp_path / "render"))
    monkeypatch.setattr(fila_render, "traduzir", lambda texto, cmd: "EN " + texto)
    db = SessionLocal()
    conta = Conta(nome="Arquiteto", usuario=f"arq-lat-{tmp_path.name}", senha_hash="x", admin=True)
    db.add(conta)
    db.commit()
    db.add(CanalVinculo(conta_id=conta.id, canal="telegram", origem=f"tg-lat-{tmp_path.name}"))
    db.commit()
    cid = conta.id
    fila_render.base_de_upload(db, db.get(Conta, cid), _png(), "image/png")
    fila_render.pedir(db, db.get(Conta, cid), "telegram", "animafoto", "3s ela vira de costas")
    fila_render.pedir(db, db.get(Conta, cid), "telegram", "estender", "ela olha por cima do ombro")
    fila_render.pedir(db, db.get(Conta, cid), "telegram", "estender", "ela acena")

    class ComfyClipes(ComfyDeEdicao):
        def baixar(self, item):
            return a if len(self.enfileirados) == 1 else b

    comfy = ComfyClipes(video=True)
    wf = _com_latente(_workflows_de_edicao(tmp_path / "wf"), cfg.pop("arquivo", None))
    ag = agente.Agente(_cfg(tmp_path, pasta_workflows=str(wf), **cfg), SoloBotDoTeste(cliente, "tok"), comfy,
                       dormir=lambda s: None)
    assert [ag.uma_volta() for _ in range(4)] == [0, 0, 0, 10]
    db.expire_all()
    pedidos = db.query(RenderPedido).filter(RenderPedido.conta_id == cid, RenderPedido.tipo == "video").order_by(RenderPedido.id).all()
    final = fila_render.caminho(pedidos[-1]).read_bytes()
    db.close()
    return pedidos, comfy.enfileirados, final


def test_continuacao_em_latente_passa_o_latente_do_trecho_anterior(cliente, monkeypatch, tmp_path):
    (anima, e1, e2), enfileirados, final = _corrente_com_latente(cliente, monkeypatch, tmp_path)
    salvos = [w["5"]["inputs"]["clip_index"] for w in enfileirados]
    carregados = [w["6"]["inputs"]["clip_index"] for w in enfileirados]
    assert salvos == [anima.id, e1.id, e2.id]                         # cada trecho salva o próprio latente
    assert carregados == [0, anima.id, e1.id]                         # e continua do latente do anterior
    assert _quadros_e_som(final)[0] == 72 + 48 + 48                   # o workflow já cortou a cabeça: nada sai na emenda


def test_continuacao_em_latente_sem_o_arquivo_volta_ao_ultimo_quadro(cliente, monkeypatch, tmp_path):
    saida = tmp_path / "comfy_output"
    saida.mkdir()
    (anima, e1, e2), enfileirados, final = _corrente_com_latente(
        cliente, monkeypatch, tmp_path, arquivo="clip_{:05d}.safetensors", pasta_saida_comfy=str(saida))
    assert [w["6"]["inputs"]["clip_index"] for w in enfileirados] == [0, 0, 0]   # nenhum latente na pasta do ComfyUI
    assert _quadros_e_som(final)[0] == 72 + 47 + 47                   # pelo último quadro: a emenda tira o repetido


def _latentes_velhos(tmp_path, n=5):
    saida = tmp_path / "comfy_output"
    (saida / "lat").mkdir(parents=True)
    for i in range(1, n + 1):                                         # do mais antigo ao mais novo
        f = saida / "lat" / f"clip_{i:05d}.safetensors"
        f.write_bytes(b"x")
        os.utime(f, (1000 + i, 1000 + i))
    (saida / "lat" / "outro.png").write_bytes(b"x")                   # o que não é latente fica
    return saida


def test_limpa_os_latentes_antigos_e_deixa_os_mais_novos(tmp_path):
    saida = _latentes_velhos(tmp_path)
    ag = agente.Agente(_cfg(tmp_path, pasta_saida_comfy=str(saida), latentes_manter=2), BotComBase([]), ComfyFalso(),
                       dormir=lambda s: None)

    class Wf:
        manifesto = {"latente": {"arquivo": "lat/clip_{:05d}.safetensors"}}
    assert ag._limpar_latentes(Wf) == 3
    assert sorted(f.name for f in (saida / "lat").iterdir()) == ["clip_00004.safetensors", "clip_00005.safetensors",
                                                                  "outro.png"]
    assert ag._limpar_latentes(Wf) == 0                               # já no limite: nada a apagar
    ag.cfg["pasta_saida_comfy"] = ""                                  # sem a pasta configurada, não mexe em nada
    ag.cfg["latentes_manter"] = 1
    assert ag._limpar_latentes(Wf) == 0
    Wf.manifesto = {}                                                 # workflow sem latente: idem
    ag.cfg["pasta_saida_comfy"] = str(saida)
    assert ag._limpar_latentes(Wf) == 0
    assert len(list((saida / "lat").iterdir())) == 3


def test_pedido_com_latente_limpa_os_antigos(cliente, monkeypatch, tmp_path):
    saida = _latentes_velhos(tmp_path)
    _corrente_com_latente(cliente, monkeypatch, tmp_path, arquivo="lat/clip_{:05d}.safetensors",
                          pasta_saida_comfy=str(saida), latentes_manter=3)
    assert sorted(f.name for f in (saida / "lat").iterdir()) == [
        "clip_00003.safetensors", "clip_00004.safetensors", "clip_00005.safetensors", "outro.png"]


def test_latente_de_outro_workflow_nao_vale(tmp_path):
    ag = agente.Agente(_cfg(tmp_path), BotComBase([]), ComfyFalso(), dormir=lambda s: None)
    pasta = tmp_path / "res" / "2026-12-01"
    pasta.mkdir(parents=True)
    (pasta / "render_7.json").write_text(json.dumps({"workflow": "video_mystic", "valores": {"latente": 7}}))
    (pasta / "render_8.json").write_text(json.dumps({"workflow": "video_ref", "valores": {"seed": 1}}))
    (pasta / "render_9.json").write_text(json.dumps({"workflow": "video_ref", "valores": {"latente": 9}}))
    ag.cfg["pasta_resultados"] = str(tmp_path / "res")
    assert [ag._latente_de(n, "video_ref") for n in (7, 8, 9, None)] == [0, 0, 9, 0]


def test_corte_de_camera_ponta_a_ponta(cliente, caixa, monkeypatch, tmp_path):
    """/corte: o Qwen gera o quadro do ângulo novo, o vídeo parte dele e entra como corte (nada sai, cor intacta)."""
    import shutil
    import config
    from database import CanalVinculo, Conta, RenderPedido, SessionLocal
    from nucleo import fila_render, grok
    a = _mp4(tmp_path, "a", 3)
    b = _mp4(tmp_path, "b", 2, fonte="testsrc2")
    monkeypatch.setattr(config, "RENDER_TOKEN", "tok")
    monkeypatch.setattr(config, "RENDER_DIR", str(tmp_path / "render"))
    monkeypatch.setattr(fila_render, "traduzir", lambda texto, cmd: "EN " + texto)
    monkeypatch.setattr(grok, "gerar", lambda *x, **k: '{"azimute": "right side view", "elevacao": "eye-level shot", '
                        '"distancia": "close-up", "video": "She smiles at him, static camera", "titulo": "close de perfil"}')
    db = SessionLocal()
    conta = Conta(nome="Arquiteto", usuario="arq-corte", senha_hash="x", admin=True, render_auto=True)
    db.add(conta)
    db.commit()
    db.add(CanalVinculo(conta_id=conta.id, canal="telegram", origem="tg-corte"))
    db.commit()
    cid = conta.id
    fila_render.base_de_upload(db, db.get(Conta, cid), _png(), "image/png")
    fila_render.pedir(db, db.get(Conta, cid), "telegram", "animafoto", "3s ela sorri")
    db.close()

    angulo = _png(41, 71)                                                        # outro tamanho: outra imagem

    class ComfyCorte(ComfyDeEdicao):
        def esperar(self, prompt_id, limite, ao_progredir=None, relogio=None, dormir=None):
            self.video = len(self.enfileirados) != 2                                # o 2º é a foto do ângulo novo
            return super().esperar(prompt_id, limite)

        def baixar(self, item):
            return {1: a, 2: angulo}.get(len(self.enfileirados), b)

    pasta = _workflows_de_edicao(tmp_path / "wf")
    shutil.copytree(pasta / "edicao", pasta / "corte_quadro")
    comfy = ComfyCorte(video=True)
    ag = agente.Agente(_cfg(tmp_path, pasta_workflows=str(pasta)), SoloBotDoTeste(cliente, "tok"), comfy, dormir=lambda s: None)
    assert ag.uma_volta() == 0                                                   # o /animafoto
    db = SessionLocal()
    assert "🎥" in fila_render.pedir(db, db.get(Conta, cid), "telegram", "corte", "")
    db.close()
    assert [ag.uma_volta() for _ in range(3)] == [0, 0, 10]                                                   # câmera nova, depois o trecho
    db = SessionLocal()
    quadro, corte = (db.query(RenderPedido).filter(RenderPedido.conta_id == cid, RenderPedido.comando.in_(("quadro_corte", "corte")))
                     .order_by(RenderPedido.id).all())
    assert (quadro.status, corte.status, corte.workflow) == ("pronto", "pronto", "video_ref")
    assert comfy.enfileirados[1]["2"]["inputs"]["prompt"] == "<qma> right side view eye-level shot close-up"
    # o trecho parte do ângulo novo (o JPEG que o servidor guardou), não do último quadro do vídeo (PNG)
    assert comfy.subidas[-2] == (f"ultimo_{corte.id}.png", b"\xff\xd8\xff")
    final = fila_render.caminho(corte).read_bytes()
    assert _quadros_e_som(final)[0] == 72 + 48                                  # corte: nenhum quadro sai
    assert any("Corte de câmera feito" in e[2] for e in caixa if e[0] == "telegram")
    db.close()
