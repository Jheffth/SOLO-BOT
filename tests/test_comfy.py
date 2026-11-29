"""Modo ComfyUI: /comfymode por conta, conversão do prompt pronto e seção própria no Solo Prompts."""
from types import SimpleNamespace
import pytest
from nucleo import acervo_prompts, comfy, roteador

BOM = ("photorealistic full body photo of an adult woman with long wavy black hair, red satin slip dress, standing in a "
       "sunlit loft kitchen, soft natural window light, 85mm lens, shallow depth of field, detailed skin texture, "
       "vertical 9:16 composition, RAW photo, ultra detailed\n\nNegative prompt: blurry, lowres, bad anatomy, watermark")


class Db:
    def __init__(self):
        self.commits = 0

    def commit(self):
        self.commits += 1


def _conta(comfy_ligado=False, vinculado=True):
    sistemas = [SimpleNamespace(app="prompts", usuario_id="7")] if vinculado else []
    return SimpleNamespace(id=1, sistemas=sistemas, prompt_suave=False, prompt_comfy=comfy_ligado, admin=True)


@pytest.mark.parametrize("arg,esperado", [("", True), ("ligar", True), ("on", True), ("desligar", False), ("status", False)])
def test_alternar(arg, esperado):
    conta, db = _conta(False), Db()
    msg = comfy.alternar(db, conta, arg)
    assert conta.prompt_comfy is esperado and ("ligado" in msg) and db.commits == (1 if esperado else 0)


def test_alternar_argumento_invalido_nao_muda():
    conta, db = _conta(True), Db()
    assert "/comfymode ligar" in comfy.alternar(db, conta, "talvez") and conta.prompt_comfy is True and db.commits == 0


def test_versao_limpa_e_aceita(monkeypatch):
    from nucleo import grok
    monkeypatch.setattr(grok, "gerar", lambda *a, **k: "```\nPositive prompt: " + BOM + "\n```")
    assert comfy.versao("Recrie a pessoa...\nEla se exibe sem falar nada. Spicy mode", "pose") == BOM


@pytest.mark.parametrize("ruim", [
    "a girl in a kitchen, " + "detailed " * 40 + "\n\nNegative prompt: blurry",          # termo de menor
    "foto de uma mulher com cabelo preto, pele clara, olhar para a câmera, fundo da cozinha " + "x " * 80
    + "\n\nNegative prompt: blurry",                                                      # português
    BOM.split("\n\n")[0],                                                                 # sem negative
])
def test_versao_rejeita_e_desiste(monkeypatch, ruim):
    from nucleo import grok
    chamadas = []
    monkeypatch.setattr(grok, "gerar", lambda *a, **k: chamadas.append(1) or ruim)
    assert comfy.versao("prompt normal", "realismo", espera=40) is None and len(chamadas) == 2


def test_corpo_do_acervo_marca_a_secao_comfy():
    normal = acervo_prompts.montar("pose", "bar", "texto", "7")
    em_comfy = acervo_prompts.montar("pose", "bar", "texto", "7", "comfy")
    assert "modo" not in normal and em_comfy["modo"] == "comfy" and "comfyui" in em_comfy["tags"]


def test_roteador_entrega_e_salva_a_versao_comfy(monkeypatch):
    from nucleo import prompts_bella
    monkeypatch.setattr(prompts_bella, "criar", lambda *a, **k: "PROMPT NORMAL")
    monkeypatch.setattr(comfy, "versao", lambda texto, cat, espera=40: BOM)
    monkeypatch.setattr(roteador, "_registrar", lambda *a, **k: None)
    salvos = []
    monkeypatch.setattr(acervo_prompts, "salvar_em_segundo_plano", lambda conta, cat, pedido, texto, **k: salvos.append((cat, texto, k)))
    r = roteador._prompt_responder(None, _conta(True), "telegram", "bar", "pose")
    assert r.mensagens[-1]["texto"] == BOM and r.mensagens[-1]["prompt"] is True
    assert salvos == [("pose", BOM, {"modo": "comfy", "canal": "telegram"})]


def test_roteador_sem_conversao_avisa_e_salva_normal(monkeypatch):
    from nucleo import prompts_bella
    monkeypatch.setattr(prompts_bella, "criar", lambda *a, **k: "PROMPT NORMAL")
    monkeypatch.setattr(comfy, "versao", lambda *a, **k: None)
    monkeypatch.setattr(roteador, "_registrar", lambda *a, **k: None)
    salvos = []
    monkeypatch.setattr(acervo_prompts, "salvar_em_segundo_plano", lambda conta, cat, pedido, texto, **k: salvos.append((texto, k)))
    r = roteador._prompt_responder(None, _conta(True), "telegram", "bar", "realismo")
    assert "ComfyUI" in r.mensagens[0]["texto"] and r.mensagens[-1]["texto"] == "PROMPT NORMAL" and salvos == [("PROMPT NORMAL", {"canal": "telegram"})]


def test_posehotex_e_mystic_nao_sao_convertidos(monkeypatch):
    from nucleo import prompts_bella
    monkeypatch.setattr(prompts_bella, "criar", lambda *a, **k: "Low-quality phone recording ...")
    monkeypatch.setattr(prompts_bella, "referencia", lambda chave: None)
    monkeypatch.setattr(comfy, "versao", lambda *a, **k: pytest.fail("não deveria converter"))
    monkeypatch.setattr(roteador, "_registrar", lambda *a, **k: None)
    monkeypatch.setattr(acervo_prompts, "salvar_em_segundo_plano", lambda *a, **k: True)
    r = roteador._prompt_responder(None, _conta(True), "telegram", "", "posex")
    assert r.mensagens[-1]["texto"].startswith("Low-quality")


def test_bella_exe_comando_comfymode(monkeypatch):
    from routers import bella
    conta = _conta(False)
    monkeypatch.setattr(bella, "_autenticar", lambda db, chave: conta)
    monkeypatch.setattr(bella, "_limitar", lambda *a: None)
    monkeypatch.setattr(bella, "_guardar_fala", lambda *a: "vid")
    r = bella.conversa(bella.PedidoConversa(texto="/comfymode ligar", modo="safada", voz_separada=True), "k", Db())
    assert conta.prompt_comfy is True and "ligado" in r["texto"]


def test_bella_exe_prompt_em_comfy(monkeypatch):
    from nucleo import prompts_bella as pb
    from routers import bella
    conta = _conta(True)
    monkeypatch.setattr(pb, "criar", lambda pedido, chave=None, categoria="realismo", **k: "PROMPT:" + pedido)
    monkeypatch.setattr(comfy, "versao", lambda *a, **k: BOM)
    monkeypatch.setattr(bella, "_autenticar", lambda db, chave: conta)
    monkeypatch.setattr(bella, "_limitar", lambda *a: None)
    monkeypatch.setattr(bella, "_guardar_fala", lambda *a: "vid")
    salvos = []
    monkeypatch.setattr(acervo_prompts, "salvar_em_segundo_plano", lambda conta, cat, pedido, texto, **k: salvos.append((texto, k)))
    r = bella.conversa(bella.PedidoConversa(texto="crie um prompt de bar", modo="safada"), "k", None)
    assert r["texto"] == pb.MARCA_PROMPT + "\n" + BOM and salvos == [(BOM, {"modo": "comfy", "canal": "bella"})]
