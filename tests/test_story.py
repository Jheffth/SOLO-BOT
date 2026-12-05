"""O /Story, fase 1 (backend/nucleo/story.py): roteiro em cenas, estado da cena, trecho escrito só quando o anterior
fica pronto, entrega no fim de cada cena, falha, cancelamento e retomada. A IA de texto é sempre de mentira."""
import json
import sys
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ / "tools" / "solo_render"))

from database import RenderPedido, StoryRun  # noqa: E402
from nucleo import continuar_partes, fila_render, grok, story  # noqa: E402
from test_render import FOTO, MP4, _conta, _db_conta, _falha_desligada, _h, _limpo, _pedido, _pronto, solo_prompts  # noqa: E402,F401

PEDIDO = "ela chega em casa e tira o casaco; depois deita no sofá e olha para a câmera"
ROTEIRO = {"cenas": [{"acao": "ela chega em casa e tira o casaco", "trechos": 2, "mudanca": False},
                     {"acao": "ela deita no sofá e olha para a câmera", "trechos": 2, "mudanca": True}]}
ESTADO = {"roupa": [{"peca": "casaco", "como": "vestida", "quem": "ela"}], "pessoas": ["ela"],
          "posicao": "em pé na porta", "lugar": "sala, luz da tarde"}


class IA:
    """A IA de mentira: responde conforme a instrução e guarda o que lhe pediram."""

    def __init__(self):
        self.roteiros, self.prompts, self.chamadas = [ROTEIRO], [], []
        self.estado, self.fiel, self.recusar_trechos = ESTADO, "YES", False
        self.inventados = []

    def __call__(self, instrucao, texto, **k):
        self.chamadas.append((instrucao, texto, k.get("imagens")))
        if instrucao == story.INSTRUCAO_ROTEIRO:
            r = self.roteiros.pop(0) if self.roteiros else "isto não é JSON"
            return json.dumps(r, ensure_ascii=False) if isinstance(r, dict) else r
        if instrucao == story.INSTRUCAO_ALEATORIO:
            r = self.inventados.pop(0) if self.inventados else "não sei"
            return json.dumps(r, ensure_ascii=False) if isinstance(r, dict) else r
        if instrucao == story.INSTRUCAO_ESTADO:
            return json.dumps(self.estado, ensure_ascii=False)
        if instrucao == continuar_partes.INSTRUCAO_PLANO_FIEL:
            return self.fiel
        if instrucao == continuar_partes.INSTRUCAO_VERIFICAR:
            return "YES"
        if instrucao == fila_render.INSTRUCAO_CONTINUAR:
            if self.recusar_trechos:
                return "RECUSA"
            n = len(self.de(fila_render.INSTRUCAO_CONTINUAR))
            return self.prompts.pop(0) if self.prompts else f"Trecho {n}: she keeps going, static camera"
        return "EN " + texto

    def de(self, instrucao) -> list:
        return [t for i, t, _ in self.chamadas if i == instrucao]


@pytest.fixture()
def base(cliente, solo_prompts, monkeypatch):
    """Uma conta com a foto base pronta e a IA de mentira no lugar; o próximo trecho é escrito na mesma chamada."""
    monkeypatch.setattr(story, "EM_SEGUNDO_PLANO", False)
    monkeypatch.setattr(fila_render, "traduzir", lambda texto, cmd: "EN " + texto)
    cid = _conta()
    _pronto(cliente, _pedido(cid, texto="adult woman at the door of her living room\n\nNegative prompt: blurry"))
    ia = IA()
    monkeypatch.setattr(grok, "gerar", ia)
    db, conta = _db_conta(cid)
    yield db, conta, ia
    db.close()


def _trechos(db) -> list:
    db.expire_all()
    return [p for p in db.query(RenderPedido).order_by(RenderPedido.id).all() if story._detalhes(p).get("story")]


def _rodar(cliente, quadro=True) -> dict:
    r = cliente.post("/api/render/proximo", headers=_h())
    assert r.status_code == 200, r.text
    pedido = r.json()
    corpo = {"base64": MP4, "mime": "video/mp4"}
    if quadro:
        corpo["quadro_final"] = FOTO
    assert cliente.post(f"/api/render/{pedido['id']}/concluir", headers=_h(), json=corpo).status_code == 200
    return pedido


def _story(db) -> StoryRun:
    db.expire_all()
    return db.query(StoryRun).order_by(StoryRun.id.desc()).first()


# ══ Roteiro ══════════════════════════════════════════════════════════
def test_ler_roteiro_valida_e_limita():
    assert story.ler_roteiro("nada") is None
    assert story.ler_roteiro('{"cenas": []}') is None
    assert story.ler_roteiro('{"cenas": [{"acao": "x", "trechos": "3", "mudanca": false}]}') is None
    r = story.ler_roteiro('```json\n{"cenas": [{"acao": "a", "trechos": 1, "mudanca": true}, '
                          '{"acao": "b", "trechos": 20, "mudanca": true}]}\n```')
    assert r["cenas"][0] == {"acao": "a", "trechos": 2, "mudanca": False}        # mínimo 2; a 1ª cena nunca "muda"
    assert r["cenas"][1]["trechos"] == story.TRECHOS_MAX and r["cenas"][1]["mudanca"] is True


def test_caber_respeita_o_teto():
    roteiro = {"cenas": [{"acao": f"c{n}", "trechos": 8, "mudanca": False} for n in range(5)]}
    assert sum(c["trechos"] for c in story.caber(roteiro, 12)["cenas"]) <= 12
    junto = story.caber(roteiro, 4)["cenas"]
    assert len(junto) == 2 and "depois c4" in junto[-1]["acao"] and all(c["trechos"] == 2 for c in junto)


def test_roteiro_infiel_ou_invalido_vira_uma_cena(base):
    db, conta, ia = base
    ia.roteiros, ia.fiel = [ROTEIRO, "lixo"], "NO: trocou a posição"
    r = story.planejar(PEDIDO, 6, None)
    assert r == {"cenas": [{"acao": PEDIDO, "trechos": 3, "mudanca": False}]}


# ══ Começar ══════════════════════════════════════════════════════════
def test_iniciar_poe_o_animafoto_com_o_roteiro(base):
    db, conta, ia = base
    r = story.comando(db, conta, "telegram", PEDIDO)
    assert "Story `S" in r and "2 cenas, 4 trechos de 6 s" in r and "Cena 2" in r
    (p,) = _trechos(db)
    d = story._detalhes(p)
    assert p.comando == "animafoto" and p.positivo == "EN ela chega em casa e tira o casaco"
    assert d == {"story": d["story"], "cena": 1, "cenas": 2, "trecho": 1, "trechos": 2,
                 "acao": "ela chega em casa e tira o casaco", "mudanca": False}
    assert continuar_partes.parte_de(p) is None                                  # não é um /continuar em partes
    s = _story(db)
    assert s.status == "rodando" and s.total == 4 and json.loads(s.estado) == ESTADO
    assert ia.chamadas[0][2], "o roteiro é feito vendo a foto base"


def test_iniciar_recusa_sem_texto_menor_sem_base_e_em_dobro(base):
    db, conta, ia = base
    assert "menor" in story.comando(db, conta, "telegram", "uma colegial no quarto")
    story.comando(db, conta, "telegram", PEDIDO)
    assert "Já há um Story" in story.comando(db, conta, "telegram", PEDIDO)
    outra = db.get(type(conta), _conta())
    assert "foto base" in story.comando(db, outra, "telegram", PEDIDO)


def test_so_o_arquiteto(base):
    db, conta, ia = base
    conta.admin = False
    assert "só do Arquiteto" in story.comando(db, conta, "telegram", PEDIDO)


def test_duracao_e_destino(base):
    db, conta, ia = base
    r = story.comando(db, conta, "telegram", "8s nuvem " + PEDIDO)
    assert "trechos de 8 s" in r and "nuvem" in r
    (p,) = _trechos(db)
    assert p.duracao == 8 and p.destino == "nuvem" and _story(db).destino == "nuvem"


# ══ A cadeia ═════════════════════════════════════════════════════════
def test_story_inteiro_entrega_no_fim_de_cada_cena(cliente, base, caixa):
    db, conta, ia = base
    story.comando(db, conta, "telegram", PEDIDO)
    antes = len(caixa)
    for _ in range(4):
        _rodar(cliente)
    trechos = _trechos(db)
    assert [(story._detalhes(p)["cena"], story._detalhes(p)["trecho"]) for p in trechos] == [(1, 1), (1, 2), (2, 1), (2, 2)]
    assert [p.comando for p in trechos] == ["animafoto", "continuar", "continuar", "continuar"]
    assert all(p.status == "pronto" for p in trechos)
    # o 1º trecho da cena 2 muda de posição (prefixo e quadros presos da mudança); os outros mantêm a ação
    d3, d4 = story._detalhes(trechos[2]), story._detalhes(trechos[3])
    assert d3["mudanca"] is True and d3["quadros_presos"] == fila_render.QUADROS_PRESOS_MUDANCA and d3["verificado"] is True
    assert d4["mudanca"] is False and d4["quadros_presos"] == fila_render.QUADROS_PRESOS_NORMAL
    # cada trecho foi escrito com o estado da cena; a ação nova da cena 2 foi a USER IDEA; os outros mantêm a ação
    escritos = ia.de(fila_render.INSTRUCAO_CONTINUAR)
    assert len(escritos) == 3 and all("SCENE STATE" in t for t in escritos)
    assert "USER IDEA (Portuguese): ela deita no sofá e olha para a câmera" in escritos[1]
    assert "sem ação nova" in escritos[0] and "NEXT SCENE OF THE STORY" in escritos[0]
    # entrega: só no fim da cena 1 e no fim do Story, sempre com o vídeo
    avisos = [e for e in caixa[antes:] if e[0] == "telegram"]
    textos = [e[2] for e in avisos]
    assert len(textos) == 2 and "cena 1 de 2 pronta" in textos[0] and "pronto: 4 trechos" in textos[1]
    assert sum(1 for e in caixa[antes:] if e[0].startswith("midia")) == 2
    s = _story(db)
    assert s.status == "pronto" and s.feitos == 4
    assert cliente.post("/api/render/proximo", headers=_h()).status_code == 204


def test_agente_recebe_quadros_presos_e_o_plano(cliente, base):
    db, conta, ia = base
    story.comando(db, conta, "telegram", PEDIDO)
    primeiro = _rodar(cliente)
    assert "opcoes" not in primeiro or "contexto" not in primeiro.get("opcoes", {})      # o animafoto não prende quadros
    r = cliente.post("/api/render/proximo", headers=_h()).json()
    assert r["comando"] == "continuar" and r["opcoes"]["contexto"] == str(fila_render.QUADROS_PRESOS_NORMAL)


def test_ia_que_recusa_nao_para_o_story(cliente, base):
    db, conta, ia = base
    story.comando(db, conta, "telegram", PEDIDO)
    ia.recusar_trechos = True
    _rodar(cliente)
    _, segundo = _trechos(db)
    assert segundo.positivo.startswith(fila_render.TRECHO_SEGUE) and story._detalhes(segundo)["falta"] == "fixo"


def test_falha_de_vez_para_e_entrega_o_que_existe(cliente, base, caixa):
    db, conta, ia = base
    story.comando(db, conta, "telegram", PEDIDO)
    _rodar(cliente)
    antes = len(caixa)
    r = cliente.post("/api/render/proximo", headers=_h()).json()
    assert cliente.post(f"/api/render/{r['id']}/falhar", headers=_h(), json={"erro": "CUDA out of memory", "definitivo": True}).status_code == 200
    s = _story(db)
    assert s.status == "erro" and "falhou" in s.erro
    avisos = [e[2] for e in caixa[antes:] if e[0] == "telegram" and "Story `S" in str(e[2])]
    assert len(avisos) == 1 and "1 de 4 trechos" in avisos[0] and "parei por aí" in avisos[0]
    assert any(e[0].startswith("midia") for e in caixa[antes:])
    assert cliente.post("/api/render/proximo", headers=_h()).status_code == 204


def test_cancelar_pelo_story_e_pelo_render(cliente, base):
    db, conta, ia = base
    story.comando(db, conta, "telegram", PEDIDO)
    r = story.comando(db, conta, "telegram", "cancelar")
    assert "cancelado" in r and "1 tirado" in r
    assert _story(db).status == "cancelado" and all(p.status == "cancelado" for p in _trechos(db))
    assert cliente.post("/api/render/proximo", headers=_h()).status_code == 204
    # de novo, agora cancelando o trecho pelo /render
    story.comando(db, conta, "telegram", PEDIDO)
    p = _trechos(db)[-1]
    assert "e com ele o Story" in fila_render.comando(db, conta, f"cancelar {p.id}")
    assert _story(db).status == "cancelado"


def test_trecho_que_termina_depois_de_cancelado_nao_avisa_nem_segue(cliente, base, caixa):
    db, conta, ia = base
    story.comando(db, conta, "telegram", PEDIDO)
    r = cliente.post("/api/render/proximo", headers=_h()).json()          # o agente já pegou o 1º trecho
    s = _story(db)
    s.status = "cancelado"
    db.commit()
    antes = len(caixa)
    assert cliente.post(f"/api/render/{r['id']}/concluir", headers=_h(), json={"base64": MP4, "mime": "video/mp4"}).status_code == 200
    assert caixa[antes:] == [] and len(_trechos(db)) == 1


def test_status_e_retomar(cliente, base):
    db, conta, ia = base
    assert "Nenhum Story" in story.comando(db, conta, "telegram", "status")
    story.comando(db, conta, "telegram", PEDIDO)
    st = story.comando(db, conta, "telegram", "status")
    assert "0 de 4 trechos" in st and "▶️ *Cena 1*" in st and "Agora:" in st
    assert "já tem um trecho na fila" in story.comando(db, conta, "telegram", "retomar")
    # o servidor caiu enquanto a IA escrevia: o 2º trecho nunca entrou na fila
    story.EM_SEGUNDO_PLANO = True
    try:
        import threading
        ligado = threading.Thread.start
        threading.Thread.start = lambda self: None                         # o fio "morre" antes de rodar
        _rodar(cliente)
    finally:
        threading.Thread.start = ligado
        story.EM_SEGUNDO_PLANO = False
    assert len(_trechos(db)) == 1
    assert "IA está escrevendo" in story.comando(db, conta, "telegram", "status")
    r = story.comando(db, conta, "telegram", "retomar")
    assert "retomado" in r and len(_trechos(db)) == 2


def test_roteador_chama_o_story(base):
    db, conta, ia = base
    from nucleo import roteador
    canal = conta.canais[0]
    r = roteador.atender_texto(db, canal.canal, canal.origem, "/Story " + PEDIDO)
    texto = "\n".join(m["texto"] for m in r.mensagens)
    assert "Story `S" in texto and _story(db).canal == "telegram"
    ajuda = "\n".join(m["texto"] for m in roteador._ajuda_hub(db, conta).mensagens)
    assert "/Story" in ajuda


# ══ Modo aleatório (fase 4) ══════════════════════════════════════════
INVENTADO = {"titulo": "O vizinho da piscina", "situacao": "tomando sol na beira da piscina",
             "formato": "com parceiro criado pela IA", "papel": "vizinho", "gancho": "o reflexo dela no espelho",
             "cenas": [{"acao": "ela passa protetor devagar olhando para a câmera", "trechos": 3, "mudanca": False},
                       {"acao": "o vizinho chega e se aproxima dela", "trechos": 3, "mudanca": True},
                       {"acao": "os dois chegam ao clímax na espreguiçadeira", "trechos": 3, "mudanca": True}]}


def test_arsenal_so_tem_papeis_aprovados():
    banco = story.arsenal()
    aprovados = json.loads((RAIZ / "PENDENCIAS.json").read_text(encoding="utf-8"))
    texto = json.dumps(aprovados, ensure_ascii=False)
    assert all(p in texto for p in banco["papeis"])
    assert not {"pai", "mãe", "irmão", "irmã", "tio", "tia", "primo", "padrasto"} & set(banco["papeis"])
    assert len(banco["situacoes"]) >= 10 and banco["arcos"] and banco["ganchos"]
    assert not any(fila_render._tem_termo_de_menor(x) for x in json.dumps(banco, ensure_ascii=False).split(", "))


def test_limites_e_esticar():
    assert story.limites_aleatorio(6) == (10, 40)              # 1 a 5 min em trechos de 6 s, teto de 40
    assert story.limites_aleatorio(8) == (8, 37)
    r = story.esticar({"titulo": "x", "cenas": [{"acao": "a", "trechos": 2, "mudanca": False},
                                                {"acao": "b", "trechos": 2, "mudanca": True}]}, 10)
    assert [c["trechos"] for c in r["cenas"]] == [5, 5] and r["titulo"] == "x"


def test_papel_fora_da_lista_nao_serve():
    banco = story.arsenal()
    assert story.ler_aleatorio(json.dumps({**INVENTADO, "papel": "padrasto"}), banco) is None
    ok = story.ler_aleatorio(json.dumps(INVENTADO), banco)
    assert ok["sorteio"]["papel"] == "vizinho" and ok["titulo"] == "O vizinho da piscina"


def test_story_sozinho_e_aleatorio(base):
    db, conta, ia = base
    ia.inventados = [{**INVENTADO, "papel": "padrasto"}, INVENTADO]     # o 1º tem papel proibido: tenta de novo
    r = story.comando(db, conta, "telegram", "")
    assert "aleatório começou" in r and "O vizinho da piscina" in r and "10 trechos" in r
    s = _story(db)
    roteiro = story.roteiro_de(s)
    assert roteiro["sorteio"]["situacao"] == "tomando sol na beira da piscina" and s.pedido == "(aleatório)"
    assert sum(c["trechos"] for c in roteiro["cenas"]) == 10 == s.total        # esticado até 1 min
    assert not ia.de(continuar_partes.INSTRUCAO_PLANO_FIEL)                     # sem texto, nada a conferir
    pedido = ia.de(story.INSTRUCAO_ALEATORIO)[0]
    assert "ARSENAL" in pedido and "between 10 and 40" in pedido and "RECENT STORIES (do not repeat):\n(none)" in pedido
    assert "O vizinho da piscina" in story.comando(db, conta, "telegram", "status")


def test_aleatorio_com_tom_e_memoria(base):
    db, conta, ia = base
    ia.inventados = [INVENTADO, {**INVENTADO, "situacao": "no provador de uma loja", "papel": ""}]
    story.comando(db, conta, "telegram", "aleatório bem provocante")
    assert _story(db).pedido == "(aleatório) bem provocante"
    assert "TONE (Portuguese): bem provocante" in ia.de(story.INSTRUCAO_ALEATORIO)[0]
    story.comando(db, conta, "telegram", "cancelar")
    story.comando(db, conta, "telegram", "surpresa")
    assert "tomando sol na beira da piscina · com parceiro criado pela IA vizinho" in ia.de(story.INSTRUCAO_ALEATORIO)[1]
    assert len(story.recentes(db, conta)) == 2


def test_aleatorio_sem_resposta_da_ia(base):
    db, conta, ia = base
    assert "não conseguiu inventar" in story.comando(db, conta, "telegram", "")
    assert _story(db) is None and _trechos(db) == []


def test_texto_comum_nao_vira_aleatorio(base):
    db, conta, ia = base
    story.comando(db, conta, "telegram", "aleatoriamente ela dança; depois deita")
    assert not ia.de(story.INSTRUCAO_ALEATORIO) and ia.de(story.INSTRUCAO_ROTEIRO)
