"""Agente Solo Render do PC (tools/solo_render): monta o workflow, roda o ComfyUI e entrega ao Solo Bot."""
import base64
import io
import json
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

    def concluir(self, pid, b64, mime, seed=None, segundos=None):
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
    assert [c[0] for c in bot.chamadas].count("concluir") == 3 and esperas == [30, 30]
    bot = BotFalso([dict(PEDIDO)], concluir=(502,))
    agente.Agente(_cfg(tmp_path), bot, ComfyFalso(), dormir=lambda s: None).uma_volta()
    assert [c[0] for c in bot.chamadas].count("concluir") == 5
    assert bot.chamadas[-1][0] == "falhar" and "5 tentativas" in bot.chamadas[-1][2]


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
    assert cfg["render_token"] == "abc" and cfg["solo_bot_url"] == "https://x.dev" and cfg["envio_tentativas"] == 5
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
