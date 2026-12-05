"""Âncora fixa de identidade nas correntes do /continuar e do /estender (backend/nucleo/continuidade.py), atrás da chave
fila_render.CONTINUIDADE_FIXA (ligada desde o A/B de 04/12/2026). Desligada, o pedido que vai para o agente é o de antes,
byte a byte."""
import base64
import re

import pytest

from database import RenderPedido
from nucleo import continuidade, fila_render, grok
from test_render import MP4, _conta, _db_conta, _falha_desligada, _h, _limpo, _pronto, solo_prompts  # noqa: F401

FOTO1 = b"\xff\xd8\xff" + b"1" * 64
FOTO2 = b"\xff\xd8\xff" + b"2" * 64
QUADRO = base64.b64encode(b"\xff\xd8\xff" + b"Q" * 64).decode()
FICHA = ("A young adult woman, adult features, long straight platinum blonde hair, light blue almond eyes, oval face, "
         "light blonde eyebrows, pale skin with freckles, slender build, medium breasts, narrow waist, soft hips.")
TRECHO = "She walks to the sofa and sits down, static camera."


class IA:
    """A IA de texto de mentira: a ficha, a continuação e a tradução do /estender."""

    def __init__(self, ficha=FICHA):
        self.ficha, self.fichas, self.continuacoes = ficha, [], []

    def __call__(self, instrucao, texto, **k):
        if instrucao == continuidade.INSTRUCAO_FICHA:
            self.fichas.append(k.get("imagens"))
            return self.ficha
        if instrucao.startswith(fila_render.INSTRUCAO_CONTINUAR):
            self.continuacoes.append(instrucao)
            return TRECHO
        return None


@pytest.fixture()
def ia(monkeypatch):
    falsa = IA()
    monkeypatch.setattr(grok, "gerar", falsa)
    monkeypatch.setattr(fila_render, "traduzir", lambda texto, cmd: "EN " + texto)
    return falsa


def _ligada(monkeypatch, valor=True):
    monkeypatch.setattr(fila_render, "CONTINUIDADE_FIXA", valor)


def _corrente(cliente, cid, foto=FOTO1) -> int:
    """Foto enviada com /base → /animafoto pronto (com o último quadro). Devolve o id do /animafoto."""
    db, conta = _db_conta(cid)
    fila_render.base_de_upload(db, conta, foto, "image/jpeg")
    fila_render.pedir(db, conta, "telegram", "animafoto", "ela sorri")
    db.close()
    r = cliente.post("/api/render/proximo", headers=_h()).json()
    assert cliente.post(f"/api/render/{r['id']}/concluir", headers=_h(),
                        json={"base64": MP4, "mime": "video/mp4", "quadro_final": QUADRO}).status_code == 200
    return r["id"]


def _trecho(cliente, cid, comando="continuar", texto="") -> dict:
    """Pede um trecho, o agente pega (devolve o que ele recebeu, com a ref1) e o conclui."""
    db, conta = _db_conta(cid)
    resposta = fila_render.pedir(db, conta, "telegram", comando, texto)
    db.close()
    assert "na fila" in resposta, resposta
    r = cliente.post("/api/render/proximo", headers=_h()).json()
    r["ref1"] = cliente.get(f"/api/render/{r['id']}/ref/1", headers=_h()).content if r["refs"] else None
    db, _conta_ = _db_conta(cid)
    r["guardado"] = db.get(RenderPedido, r["id"]).positivo
    db.close()
    assert cliente.post(f"/api/render/{r['id']}/concluir", headers=_h(),
                        json={"base64": MP4, "mime": "video/mp4", "quadro_final": QUADRO}).status_code == 200
    return r


def _detalhes(pid):
    db, _c = _db_conta(1)
    try:
        return db.get(RenderPedido, pid).detalhes
    finally:
        db.close()


# ── A chave ─────────────────────────────────────────────────────────
def test_chave_ligada_depois_do_ab():
    texto = open(fila_render.__file__, encoding="utf-8").read()              # o valor do arquivo, não o dos testes
    assert re.search(r"^CONTINUIDADE_FIXA = True$", texto, re.M)


# ── Desligada: o pedido de hoje ─────────────────────────────────────
def test_desligada_o_pedido_e_o_de_hoje(cliente, solo_prompts, ia, monkeypatch):
    _ligada(monkeypatch, False)
    cid = _conta()
    pai = _corrente(cliente, cid)
    for comando, texto, esperado in (("continuar", "", TRECHO), ("estender", "ela se levanta", "EN ela se levanta"),
                                     ("continuar", "", TRECHO)):
        r = _trecho(cliente, cid, comando, texto)
        assert r["positivo"] == r["guardado"] == esperado            # sem ficha nem frase contra a deriva
        assert r["negativo"] is None
        assert r["ref1"] == FOTO1                                     # a foto que começou o vídeo, como hoje
    assert ia.continuacoes == [fila_render.INSTRUCAO_CONTINUAR] * 2   # a instrução de sempre, sem as regras novas
    assert not ia.fichas
    assert _detalhes(pai) is None                                     # nada gravado no pedido-pai


def test_desligada_positivo_do_agente_e_o_do_pedido(monkeypatch):
    _ligada(monkeypatch, False)
    p = RenderPedido(comando="continuar", positivo="  texto com espaços  ", base_id=5)
    assert continuidade.positivo(None, p) is p.positivo


# ── Ligada ──────────────────────────────────────────────────────────
def test_ligada_ref1_ficha_e_frase_iguais_em_todos_os_trechos(cliente, solo_prompts, ia, monkeypatch):
    _ligada(monkeypatch)
    cid = _conta()
    pai = _corrente(cliente, cid)
    trechos = [_trecho(cliente, cid), _trecho(cliente, cid, "estender", "ela se levanta"), _trecho(cliente, cid)]
    fim = f" Her fixed appearance: {FICHA} {continuidade.CONTRA_DERIVA}"
    assert [r["positivo"] for r in trechos] == [TRECHO + fim, "EN ela se levanta" + fim, TRECHO + fim]
    assert [r["guardado"] for r in trechos] == [TRECHO, "EN ela se levanta", TRECHO]   # o histórico fica sem a ficha
    assert all(r["ref1"] == FOTO1 and r["negativo"] is None for r in trechos)
    assert len(ia.fichas) == 1 and base64.b64decode(ia.fichas[0][0][1]) == FOTO1      # a ficha sai uma vez, da foto
    assert ia.continuacoes == [fila_render.INSTRUCAO_CONTINUAR + continuidade.REGRAS_DO_TEXTO] * 2
    assert FICHA in _detalhes(pai)


def test_ligada_troca_manual_de_base_vira_a_ancora(cliente, solo_prompts, ia, monkeypatch):
    _ligada(monkeypatch)
    cid = _conta()
    _corrente(cliente, cid)
    primeiro = _trecho(cliente, cid)
    db, conta = _db_conta(cid)
    fila_render.base_de_upload(db, conta, FOTO2, "image/jpeg")       # o Arquiteto troca a base de propósito
    db.close()
    ia.ficha = FICHA.replace("platinum blonde", "dark brown")
    depois = [_trecho(cliente, cid), _trecho(cliente, cid)]
    assert primeiro["ref1"] == FOTO1 and FICHA in primeiro["positivo"]
    assert all(r["ref1"] == FOTO2 and ia.ficha in r["positivo"] for r in depois)
    assert len(ia.fichas) == 2 and base64.b64decode(ia.fichas[1][0][1]) == FOTO2      # nova ficha uma vez só


def test_ligada_foto_gerada_no_meio_nao_troca_a_ancora(cliente, solo_prompts, ia, monkeypatch):
    _ligada(monkeypatch)
    cid = _conta()
    _corrente(cliente, cid)
    _trecho(cliente, cid)
    db, conta = _db_conta(cid)
    outra = RenderPedido(conta_id=cid, workflow="modelo", comando="modelo", tipo="imagem", prompt_solo_id="x",
                         usuario_solo_id="7", positivo="outra mulher", status="pronto")
    db.add(outra)
    db.flush()
    fila_render._guardar(outra, FOTO2, "image/jpeg")
    conta.render_base_id = outra.id                                 # um /promptmodelo ficou pronto no meio
    db.commit()
    db.close()
    r = _trecho(cliente, cid)
    assert r["ref1"] == FOTO1 and FICHA in r["positivo"] and len(ia.fichas) == 1


def test_ligada_sem_ficha_o_texto_fica_como_hoje(cliente, solo_prompts, ia, monkeypatch):
    _ligada(monkeypatch)
    ia.ficha = None                                                  # a IA não escreveu a ficha
    cid = _conta()
    _corrente(cliente, cid)
    r = _trecho(cliente, cid)
    assert r["positivo"] == TRECHO and r["ref1"] == FOTO1
    assert ia.continuacoes == [fila_render.INSTRUCAO_CONTINUAR]       # sem ficha a IA segue descrevendo a aparência


def test_ficha_so_de_mulher_adulta(monkeypatch):
    respostas = iter(["Long blonde hair, blue eyes.", "A young adult woman, adult features, 19 years old, blonde.",
                      "RECUSA", "I cannot describe this person.", "x" * 1000])
    monkeypatch.setattr(grok, "gerar", lambda *a, **k: next(respostas))
    assert continuidade.ficha_de(FOTO1) == "A young adult woman, adult features. Long blonde hair, blue eyes."
    assert [continuidade.ficha_de(FOTO1) for _ in range(4)] == [None] * 4


def test_instrucao_da_ficha_e_regras_do_texto():
    assert "young adult woman, adult features" in continuidade.INSTRUCAO_FICHA
    assert "RECUSA" in continuidade.INSTRUCAO_FICHA
    assert "dry" in continuidade.REGRAS_DO_TEXTO and "never describe her appearance" in continuidade.REGRAS_DO_TEXTO
    for termo in ("makeup", "jawline", "breasts and hips", "same person"):
        assert termo in continuidade.CONTRA_DERIVA
