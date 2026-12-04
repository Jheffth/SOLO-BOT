"""O /continuar com a ideia do usuário no comando: instrução nova, verificação, modo literal e divisão em até 3 partes
(backend/nucleo/continuar_partes.py). A IA de texto é sempre de mentira."""
import json
import sys
from datetime import datetime
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ / "tools" / "solo_render"))

import agente  # noqa: E402
from comfy_cliente import Workflow  # noqa: E402
from database import RenderPedido, SessionLocal  # noqa: E402
from nucleo import continuar_partes, fila_render, grok, progresso_render  # noqa: E402
from test_render import MP4, _conta, _db_conta, _falha_desligada, _h, _limpo, _pedido, _pronto, solo_prompts  # noqa: E402,F401

PASTA_WF = RAIZ / "tools" / "solo_render" / "workflows"
NORMAL, MUDA = fila_render.QUADROS_PRESOS_NORMAL, fila_render.QUADROS_PRESOS_MUDANCA      # os quadros presos de cada tipo de parte
IDEIA = "ela se vira, apoia as mãos e os joelhos na cama e ele se posiciona atrás dela, depois a câmera se afasta"
PLANO_3 = {"partes": 3, "segmentos": [{"acao": "ela solta, se vira e apoia as mãos e os joelhos na cama", "mudanca": True},
                                      {"acao": "ele se posiciona atrás dela e os dois seguem nessa posição", "mudanca": False},
                                      {"acao": "a câmera se afasta um pouco e mostra os dois de corpo inteiro", "mudanca": True}]}


class IA:
    """A IA de texto de mentira: responde conforme a instrução que recebe e guarda tudo o que lhe pediram."""

    def __init__(self, planos=(), verificacoes=(), prompts=()):
        self.planos, self.verificacoes, self.prompts = list(planos), list(verificacoes), list(prompts)
        self.chamadas, self.fieis = [], []

    def __call__(self, instrucao, texto, **k):
        self.chamadas.append((instrucao, texto))
        if instrucao == continuar_partes.INSTRUCAO_PLANO:
            plano = self.planos.pop(0) if self.planos else "isto não é JSON"
            return json.dumps(plano, ensure_ascii=False) if isinstance(plano, dict) else plano
        if instrucao == continuar_partes.INSTRUCAO_PLANO_FIEL:
            return self.fieis.pop(0) if self.fieis else "YES"
        if instrucao == continuar_partes.INSTRUCAO_VERIFICAR:
            return self.verificacoes.pop(0) if self.verificacoes else "YES"
        if instrucao == continuar_partes.INSTRUCAO_LITERAL:
            return "EN: " + texto
        if instrucao == fila_render.INSTRUCAO_CONTINUAR:
            n = len(self.de(fila_render.INSTRUCAO_CONTINUAR))
            return self.prompts.pop(0) if self.prompts else f"Prompt {n}: she lets go, turns around and kneels on the bed"
        return "EN " + texto

    def de(self, instrucao) -> list:
        return [t for i, t in self.chamadas if i == instrucao]


@pytest.fixture()
def video(cliente, solo_prompts, monkeypatch):
    """Uma conta com um vídeo base pronto (foto → /animafoto) e a IA de mentira no lugar."""
    continuar_partes.esquecer_pendentes()
    monkeypatch.setattr(fila_render, "traduzir", lambda texto, cmd: "EN " + texto)
    cid = _conta()
    _pronto(cliente, _pedido(cid, texto="adult woman and adult man in a bedroom\n\nNegative prompt: blurry"))
    db, conta = _db_conta(cid)
    fila_render.pedir(db, conta, "telegram", "animafoto", "os dois na cama")
    r = cliente.post("/api/render/proximo", headers=_h()).json()
    assert cliente.post(f"/api/render/{r['id']}/concluir", headers=_h(), json={"base64": MP4, "mime": "video/mp4"}).status_code == 200
    ia = IA()
    monkeypatch.setattr(grok, "gerar", ia)
    yield db, conta, ia, r["id"]
    db.close()
    continuar_partes.esquecer_pendentes()


def _partes(db) -> list:
    db.expire_all()
    return db.query(RenderPedido).filter(RenderPedido.comando == "continuar").order_by(RenderPedido.id).all()


def _rodar(cliente, pid=None) -> dict:
    r = cliente.post("/api/render/proximo", headers=_h())
    assert r.status_code == 200, r.text
    pedido = r.json()
    if pid:
        assert pedido["id"] == pid
    assert cliente.post(f"/api/render/{pedido['id']}/concluir", headers=_h(), json={"base64": MP4, "mime": "video/mp4"}).status_code == 200
    return pedido


# ══ A instrução: a ideia do usuário manda ═══════════════════════════
def test_instrucao_tem_a_hierarquia_pedida():
    i = fila_render.INSTRUCAO_CONTINUAR
    com, sem = i.split("WHEN THERE IS NO USER IDEA")
    assert "MANDATORY" in com and "main action" in com and "in the\n  order asked" in com
    assert "continuity applies to IDENTITY only" in com and "TRANSITION" in com and "never a hard cut" in com
    assert 'do not write "static camera"' in com and "never overrides the idea" in com
    assert "the image wins" not in com and "the image wins" in sem            # a imagem só manda quando não há ideia
    assert 'keep "static camera"' in sem and "natural next action" in sem
    assert "ONE English prompt" in i and "Adults only" in i and "RECUSA" in i


def test_a_sem_ideia_uma_parte_e_o_comportamento_antigo(video):
    db, conta, ia, _ = video
    ia.prompts = ["She keeps moving slowly, static camera"]
    r = fila_render.pedir(db, conta, "telegram", "continuar", "")
    assert "Continuação" in r and "static camera" in r and not getattr(r, "opcoes", None)
    assert len(ia.chamadas) == 1 and "USER IDEA: none" in ia.chamadas[0][1]     # nem plano nem verificação
    (p,) = _partes(db)
    assert p.positivo == "She keeps moving slowly, static camera" and p.detalhes is None and p.titulo == "continuação automática"


def test_b_ideia_com_mudanca_de_posicao_vira_a_acao_principal(video):
    db, conta, ia, _ = video
    ia.planos = [{"partes": 1, "segmentos": [{"acao": "outra coisa que a IA inventou", "mudanca": True}]}]   # com 1 parte vale a ideia, não a reescrita
    ia.prompts = ["She lets go, turns around, places her hands and knees on the bed and he moves behind her."]
    r = fila_render.pedir(db, conta, "telegram", "continuar", "ela se vira e apoia as mãos e os joelhos na cama")
    assert "turns around" in r
    escrita = ia.de(fila_render.INSTRUCAO_CONTINUAR)[0]
    assert "USER IDEA (Portuguese): ela se vira e apoia as mãos e os joelhos na cama" in escrita
    assert "FULL PLAN" not in escrita                                           # uma parte só: a ideia já é tudo
    (p,) = _partes(db)
    d = continuar_partes.detalhes(p)
    assert "turns around" in p.positivo and "hands and knees on the bed" in p.positivo
    assert d["mudanca"] is True and d["quadros_presos"] == fila_render.QUADROS_PRESOS_MUDANCA and d["verificado"] is True
    assert continuar_partes.parte_de(p) is None and p.titulo.startswith("ela se vira")


def test_c_camera_que_se_move_nao_fica_estatica(video):
    db, conta, ia, _ = video
    ia.planos = [{"partes": 1, "segmentos": [{"acao": "a câmera se afasta devagar", "mudanca": True}]}]
    ia.prompts = ["The camera slowly pulls back, revealing both of them and the whole bed."]
    fila_render.pedir(db, conta, "bella", "continuar", "a câmera se afasta devagar")
    (p,) = _partes(db)
    assert "static camera" not in p.positivo.lower() and "pulls back" in p.positivo
    assert 'do not write "static camera"' in ia.chamadas[1][0]                  # a regra foi para a IA que escreve


def test_d_modo_literal_so_traduz(video):
    db, conta, ia, _ = video
    r = fila_render.pedir(db, conta, "telegram", "continuar", "!ela senta na beira da cama e olha para ele")
    assert "Continuação" in r and not getattr(r, "opcoes", None)
    assert [i for i, _ in ia.chamadas] == [continuar_partes.INSTRUCAO_LITERAL]  # sem plano, sem reescrita, sem verificação
    (p,) = _partes(db)
    assert p.positivo == "EN: ela senta na beira da cama e olha para ele. " + continuar_partes.IDENTIDADE_FIXA
    d = continuar_partes.detalhes(p)
    assert d["literal"] is True and d["total"] == 1 and p.titulo == "ela senta na beira da cama e olha para ele"
    # o filtro de menor vale no modo literal também
    assert "menor" in fila_render.pedir(db, conta, "telegram", "continuar", "!uma menina de 15 anos entra no quarto")
    assert len(_partes(db)) == 1
    assert "escreva o que acontece" in fila_render.pedir(db, conta, "telegram", "continuar", "!")


def test_e_verificacao_no_regenera_uma_vez(video):
    db, conta, ia, _ = video
    ia.planos = [continuar_partes.uma_parte("ela se vira e ele vai para trás dela")]
    ia.verificacoes = ["NO\n- he never moves behind her", "YES"]
    ia.prompts = ["She turns around.", "She turns around and he moves behind her."]
    fila_render.pedir(db, conta, "bella", "continuar", "ela se vira e ele vai para trás dela")
    escritas = ia.de(fila_render.INSTRUCAO_CONTINUAR)
    assert len(escritas) == 2 and "MISSING" not in escritas[0]
    assert "MISSING (must include): he never moves behind her" in escritas[1]
    assert len(ia.de(continuar_partes.INSTRUCAO_VERIFICAR)) == 2
    (p,) = _partes(db)
    d = continuar_partes.detalhes(p)
    assert p.positivo == "She turns around and he moves behind her." and (d["verificado"], d["regenerou"], d["falta"]) == (True, 1, "")


def test_e_verificacao_que_falha_de_novo_usa_o_segundo_e_avisa(video, caplog):
    db, conta, ia, _ = video
    ia.planos = [continuar_partes.uma_parte("ela se vira e ele vai para trás dela")]
    ia.verificacoes = ["NO: the turn", "No. still missing the man"]
    ia.prompts = ["First.", "Second."]
    with caplog.at_level("WARNING"):
        fila_render.pedir(db, conta, "bella", "continuar", "ela se vira e ele vai para trás dela")
    (p,) = _partes(db)
    d = continuar_partes.detalhes(p)
    assert p.positivo == "Second." and (d["verificado"], d["regenerou"]) == (False, 1) and "still missing the man" in d["falta"]
    assert len(ia.de(fila_render.INSTRUCAO_CONTINUAR)) == 2 and len(ia.de(continuar_partes.INSTRUCAO_VERIFICAR)) == 2   # nunca mais que isso
    assert any("ainda não cumpre tudo" in r.message for r in caplog.records)


def test_a_ideia_nunca_e_cortada_num_video_longo(monkeypatch):
    """Os pedidos #396 e #397: com ~19 trechos a história passava de 9000 caracteres e a ideia, no fim, era cortada."""
    visto = {}
    monkeypatch.setattr(grok, "gerar", lambda instr, texto, **k: visto.update(texto=texto) or "She turns around.")
    molde = "The woman continues from the exact pose of the last frame. " * 24 + "Static camera."      # ~1400 caracteres
    itens = [("cena inicial (foto)", "Ruiva", "adult woman and adult man in a bedroom, pink corset, bunny ears")]
    itens += [(f"trecho de 6 s", f"ideia {n}", f"SEG{n:02d} " + molde) for n in range(1, 20)]
    assert sum(len(i[2]) for i in itens) > 20000
    fila_render.criar_continuacao(itens, "ela se vira e senta na cama", 6, plano="plano inteiro", parte=(2, 3), falta="the turn")
    t = visto["texto"]
    assert len(t) <= 9000 and "USER IDEA (Portuguese): ela se vira e senta na cama" in t
    assert "MISSING (must include): the turn" in t and "THIS IS PART 2 OF 3" in t and "REMINDER: the main action" in t
    assert "pink corset, bunny ears" in t                                       # a cena (identidade, roupa, lugar) fica
    assert "SEG19" in t and "SEG18" in t and "SEG17" not in t and "17 earlier segments omitted" in t   # só onde o vídeo está
    # sem ideia: a história vai até onde cabe, do mais recente para trás, e o fim também não é cortado
    fila_render.criar_continuacao(itens, "", 6)
    t = visto["texto"]
    assert len(t) <= 9000 and t.rstrip().endswith("USER IDEA: none — choose a natural next action")
    assert t.startswith("STORY SO FAR:\n1. [cena inicial (foto)]") and "SEG19" in t and "SEG16" in t and "SEG01" not in t
    assert "REMINDER" not in t and "earlier segments omitted" in t


# ══ O planejador ════════════════════════════════════════════════════
def test_plano_so_vale_json_estrito():
    ler = continuar_partes.ler_plano
    assert ler(json.dumps(PLANO_3)) == PLANO_3 and ler("```json\n" + json.dumps(PLANO_3) + "\n```") == PLANO_3
    assert ler("claro! aqui vai") is None and ler("") is None and ler(None) is None
    assert ler(json.dumps({"partes": 2, "segmentos": PLANO_3["segmentos"]})) is None            # partes ≠ segmentos
    assert ler(json.dumps({"partes": 4, "segmentos": PLANO_3["segmentos"] + [{"acao": "x", "mudanca": False}]})) is None
    assert ler(json.dumps({"partes": 1, "segmentos": [{"acao": "x", "mudanca": "sim"}]})) is None  # mudanca não é booleano
    assert ler(json.dumps({"partes": 1, "segmentos": [{"acao": "  ", "mudanca": True}]})) is None
    junto = continuar_partes.limitar(PLANO_3, 2)
    assert junto["partes"] == 2 and "; depois " in junto["segmentos"][1]["acao"] and junto["segmentos"][1]["mudanca"] is True
    assert continuar_partes.limitar(PLANO_3, 5) == PLANO_3


def test_plano_que_inventa_etapas_e_refeito_e_depois_vira_uma_parte(video):
    """O teste real de 03/12/2026: o planejador continuou o ato anterior e trocou a posição pedida."""
    db, conta, ia, _ = video
    ia.planos, ia.fieis = [PLANO_3, PLANO_3], ["NO\nthe first part continues the previous act", "YES"]
    fila_render.pedir(db, conta, "bella", "continuar", IDEIA)
    planos = ia.de(continuar_partes.INSTRUCAO_PLANO)
    assert len(planos) == 2 and len(_partes(db)) == 3                            # o 2º plano passou
    assert "STORY SO FAR" not in planos[0] and planos[0].endswith("USER IDEA (Portuguese): " + IDEIA)   # só a ideia vai ao planejador
    assert IDEIA in ia.de(continuar_partes.INSTRUCAO_PLANO_FIEL)[0]
    for p in _partes(db):
        p.status = "cancelado"
    db.commit()
    ia.planos, ia.fieis = [PLANO_3, PLANO_3], ["NO", "NO"]
    fila_render.pedir(db, conta, "bella", "continuar", IDEIA)
    (unica,) = [p for p in _partes(db) if p.status == "pendente"]
    assert continuar_partes.detalhes(unica)["acao"] == IDEIA                     # nunca um plano infiel: a ideia inteira
    i = continuar_partes.INSTRUCAO_PLANO
    assert "use ONLY what the idea says" in i and "never continue, repeat or mention what was happening before" in i
    assert "never swap it for another" in i and "nothing is dropped" in i


def test_g_plano_invalido_duas_vezes_vira_uma_parte(video):
    db, conta, ia, _ = video
    ia.planos = ["não sei", '{"partes": 9}']
    r = fila_render.pedir(db, conta, "telegram", "continuar", IDEIA)
    assert len(ia.de(continuar_partes.INSTRUCAO_PLANO)) == 2 and not getattr(r, "opcoes", None)
    (p,) = _partes(db)
    assert continuar_partes.detalhes(p)["acao"] == IDEIA and continuar_partes.detalhes(p)["total"] == 1


def test_f_tres_partes_encadeadas(cliente, video, caixa):
    db, conta, ia, animafoto = video
    ia.planos = [PLANO_3]
    r = fila_render.pedir(db, conta, "bella", "continuar", IDEIA)               # no Camarim não há pergunta
    assert "em 3 partes" in r and "Parte 3 de 3" in r and not getattr(r, "opcoes", None)
    p1, p2, p3 = _partes(db)
    assert [continuar_partes.parte_de(p) for p in (p1, p2, p3)] == [(1, 3), (2, 3), (3, 3)]
    assert [continuar_partes.detalhes(p)["grupo"] for p in (p1, p2, p3)] == [p1.id] * 3
    # cada prompt recebeu a etapa da parte como ideia e a ideia inteira como contexto; só a 1ª viu o último quadro
    escritas = ia.de(fila_render.INSTRUCAO_CONTINUAR)
    assert len(escritas) == 3
    for n, texto in enumerate(escritas, 1):
        assert f"FULL PLAN (Portuguese, context only): {IDEIA}" in texto and f"THIS IS PART {n} OF 3" in texto
        assert f"USER IDEA (Portuguese): {PLANO_3['segmentos'][n - 1]['acao']}" in texto
    assert "Prompt 1" in escritas[1] and "Prompt 2" in escritas[2]              # a parte seguinte lê a anterior na história
    assert [continuar_partes.detalhes(p)["quadros_presos"] for p in (p1, p2, p3)] == [MUDA, NORMAL, MUDA]
    antes = len(caixa)
    # a fila de sempre encadeia: a parte 2 parte do resultado da 1, a 3 do da 2 (o agente carrega o latente do base_id)
    a = _rodar(cliente, p1.id)
    assert a["base_id"] == animafoto and a["opcoes"] == {"contexto": str(MUDA), "mudanca": True}
    assert a["plano"]["parte"] == 1 and a["plano"]["total"] == 3 and a["plano"]["pai"] == p1.id and a["plano"]["ideia"] == IDEIA
    b = _rodar(cliente, p2.id)
    assert b["base_id"] == p1.id and b["opcoes"] == {"contexto": str(NORMAL)} and b["plano"]["acao"] == PLANO_3["segmentos"][1]["acao"]
    assert len(caixa) == antes                                                  # as partes 1 e 2 não vão para o chat
    c = _rodar(cliente, p3.id)
    assert c["base_id"] == p2.id and c["opcoes"]["contexto"] == str(MUDA) and c["opcoes"]["mudanca"] is True
    entregues = [e for e in caixa[antes:] if "Vídeo continuado" in str(e[2])]
    assert len(entregues) == 1 and "em 3 partes" in entregues[0][2] and "agora com 24 s" in entregues[0][2]
    db.expire_all()
    assert db.get(RenderPedido, p3.id).video_total == 24 and conta.id and db.get(type(conta), conta.id).render_video_id == p3.id


def test_agente_aplica_os_quadros_presos_e_solta_a_pose_na_parte_que_muda(tmp_path):
    wf = Workflow(PASTA_WF / "video_ref_latente")
    a = agente.Agente(dict(agente.PADROES, render_token="t", pasta_resultados=str(tmp_path / "res"),
                           pasta_workflows=str(PASTA_WF)), bot=object(), comfy=object())
    base = {"imagem": "a.png", "ref1": "b.png", "positivo": "she turns", "duracao": 6, "seed": 1}
    normal, _ = wf.montar(dict(base))
    assert normal["41"]["inputs"]["context_length"] == "22" and "keeps its scene, people, pose, camera" in normal["22"]["inputs"]["string_a"]
    valores = dict(base)
    a._opcoes_do_pedido(wf, {"id": 9, "opcoes": {"contexto": "5", "mudanca": True, "seed": 7},
                             "plano": {"parte": 1, "total": 3, "acao": "ela se vira", "ideia": IDEIA}}, valores)
    pronto, usados = wf.montar(valores)
    assert pronto["41"]["inputs"]["context_length"] == "5" and usados["contexto"] == "5" and usados["seed"] == 1   # só o campo "do_pedido"
    fixo = pronto["22"]["inputs"]["string_a"]
    assert "the pose, the body position, the action and the camera then change" in fixo and "keeps its people, outfits, place" in fixo
    assert "only her face follows <Picture 1>" in fixo and pronto["22"]["inputs"]["string_b"] == "she turns"
    valores = dict(base)
    a._opcoes_do_pedido(wf, {"id": 9, "opcoes": {"contexto": "22"}}, valores)   # parte sem mudança: o texto de sempre
    assert wf.montar(valores)[0]["22"]["inputs"]["string_a"] == normal["22"]["inputs"]["string_a"]
    # só existem estes valores no nó: o que o servidor manda tem de ser um deles
    assert {str(fila_render.QUADROS_PRESOS_NORMAL), str(fila_render.QUADROS_PRESOS_MUDANCA)} <= {"5", "22", "39", "56"}


def test_h_falha_na_parte_2_entrega_a_1_e_nao_roda_a_3(cliente, video, caixa):
    db, conta, ia, _ = video
    ia.planos = [PLANO_3]
    fila_render.pedir(db, conta, "telegram", "continuar", IDEIA)
    fila_render.pedir(db, conta, "telegram", "continuar", "confirmar")
    p1, p2, p3 = _partes(db)
    _rodar(cliente, p1.id)
    antes = len(caixa)
    r = cliente.post("/api/render/proximo", headers=_h()).json()
    assert r["id"] == p2.id
    assert cliente.post(f"/api/render/{p2.id}/falhar", headers=_h(), json={"erro": "CUDA out of memory", "definitivo": True}).status_code == 200
    db.expire_all()
    assert [db.get(RenderPedido, x.id).status for x in (p1, p2, p3)] == ["pronto", "erro", "cancelado"]
    assert "parte 2 de 3" in db.get(RenderPedido, p3.id).erro
    assert cliente.post("/api/render/proximo", headers=_h()).status_code == 204         # a 3 não roda
    avisos = [e for e in caixa[antes:] if "parei por aí" in str(e[2])]
    assert len(avisos) == 1 and "1 de 3 partes" in avisos[0][2]
    assert any(e[0].startswith("midia") for e in caixa[antes:])                         # o vídeo que já existia foi junto


def test_cancelar_uma_parte_cancela_as_abertas(cliente, video):
    db, conta, ia, _ = video
    ia.planos = [PLANO_3]
    fila_render.pedir(db, conta, "bella", "continuar", IDEIA)
    p1, p2, p3 = _partes(db)
    r = fila_render.comando(db, conta, f"cancelar {p1.id}")
    assert "com mais 2 partes" in r
    db.expire_all()
    assert [db.get(RenderPedido, x.id).status for x in (p1, p2, p3)] == ["cancelado"] * 3


def test_i_bot_pergunta_antes_e_respeita_o_saldo(video, monkeypatch):
    db, conta, ia, _ = video
    ia.planos = [PLANO_3, PLANO_3, PLANO_3, PLANO_3]
    r = fila_render.pedir(db, conta, "telegram", "continuar", IDEIA)
    assert "vai sair em 3 partes, usa 3 gerações. Confirmar?" in r and _partes(db) == []         # nada entra antes do sim
    assert [o["rotulo"] for o in r.opcoes] == ["Confirmar", "Só 1 parte"]
    assert [o["dados"] for o in r.opcoes] == ["hub:partes|todas", "hub:partes|uma"]
    assert "em 3 partes" in fila_render.pedir(db, conta, "telegram", "continuar", "confirmar") and len(_partes(db)) == 3
    assert "Não há continuação esperando" in fila_render.pedir(db, conta, "telegram", "continuar", "confirmar")
    for p in _partes(db):
        p.status = "cancelado"
    db.commit()
    # saldo para 2 das 3: oferece a quantidade que cabe
    monkeypatch.setattr(continuar_partes, "saldo_de_geracoes", lambda conta: 2)
    r = fila_render.pedir(db, conta, "telegram", "continuar", IDEIA)
    assert "sairia em 3 partes (3 gerações), mas você tem 2 gerações" in r and r.opcoes[0]["rotulo"] == "Confirmar 2 partes"
    assert "em 2 partes" in continuar_partes.responder(db, conta, "todas")
    novas = [p for p in _partes(db) if p.status == "pendente"]
    assert len(novas) == 2 and "; depois " in continuar_partes.detalhes(novas[1])["acao"]      # a 3ª etapa não se perde
    for p in novas:
        p.status = "cancelado"
    db.commit()
    # "Só 1 parte": a ideia inteira num trecho
    fila_render.pedir(db, conta, "telegram", "continuar", IDEIA)
    assert "Continuação" in continuar_partes.responder(db, conta, "uma")
    (unica,) = [p for p in _partes(db) if p.status == "pendente"]
    assert continuar_partes.detalhes(unica)["acao"] == IDEIA and continuar_partes.parte_de(unica) is None
    unica.status = "cancelado"
    db.commit()
    # sem saldo nenhum: nada é oferecido
    monkeypatch.setattr(continuar_partes, "saldo_de_geracoes", lambda conta: 0)
    r = fila_render.pedir(db, conta, "telegram", "continuar", IDEIA)
    assert "não tem gerações disponíveis" in r and not getattr(r, "opcoes", None)


def test_botao_do_telegram_responde_a_pergunta(video, monkeypatch):
    from nucleo import roteador
    db, conta, ia, _ = video
    ia.planos = [PLANO_3]
    canal = conta.canais[0]
    r = roteador.atender_texto(db, canal.canal, canal.origem, "/continuar " + IDEIA)
    assert r.mensagens[-1]["opcoes"] and r.mensagens[-1]["opcoes"][0]["dados"] == "hub:partes|todas"
    r = roteador.atender_toque(db, canal.canal, canal.origem, "hub:partes|todas")
    assert "em 3 partes" in r.mensagens[-1]["texto"] and len(_partes(db)) == 3


def test_andamento_e_fila_mostram_a_parte(cliente, video):
    db, conta, ia, _ = video
    ia.planos = [PLANO_3]
    fila_render.pedir(db, conta, "bella", "continuar", IDEIA)
    p1, p2, p3 = _partes(db)
    _rodar(cliente, p1.id)
    r = cliente.post("/api/render/proximo", headers=_h()).json()
    assert r["id"] == p2.id
    db.expire_all()
    s = progresso_render.situacao(db.get(RenderPedido, p2.id), 100, datetime.utcnow())
    assert s["texto"].startswith("Parte 2 de 3 · ") and (s["parte"], s["partes"]) == (2, 3)
    assert "(Parte 2 de 3 · " in fila_render._linha(db.get(RenderPedido, p2.id))               # o /render do bot
    plano = continuar_partes.resumo(db, db.get(RenderPedido, p2.id))
    assert plano["ideia"] == IDEIA and [x["status"] for x in plano["partes"]] == ["pronto", "rodando", "pendente"]
    assert plano["partes"][0]["acao"] == PLANO_3["segmentos"][0]["acao"] and plano["partes"][0]["positivo"].startswith("Prompt 1")
    assert [x["quadros_presos"] for x in plano["partes"]] == [MUDA, NORMAL, MUDA] and plano["partes"][0]["verificado"] is True
    assert continuar_partes.resumo(db, db.get(RenderPedido, _)) is None                         # o /animafoto não tem plano
