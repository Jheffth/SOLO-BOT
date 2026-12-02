"""Solo Camarim: o Criar da Galeria (routers/bella_criar.py): prompt livre gera, edita ou anima, sem mexer na base."""
import base64

import pytest

import config
from database import Conta, RenderPedido, SessionLocal
from nucleo import fila_render
from routers import bella_estudio
from test_bella_estudio import JPEG, MP4, _conta, _pronto

TOKEN = "tok-render"


@pytest.fixture(autouse=True)
def _ambiente(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "RENDER_TOKEN", TOKEN)
    monkeypatch.setattr(config, "RENDER_DIR", str(tmp_path / "render"))
    from nucleo import grok
    monkeypatch.setattr(grok, "gerar", lambda *a, **k: None)
    monkeypatch.setattr(fila_render, "_versao_comfy", lambda texto: None)
    bella_estudio._JANELAS.clear()


@pytest.fixture()
def admin(cliente):
    cid, h = _conta(cliente, "arquiteto@solo.dev", "arq")
    return cliente, h, cid


def _gerar(c, h, **corpo):
    r = c.post("/api/bella/criar/gerar", json=corpo, headers=h)
    assert r.status_code == 200, r.text
    return r.json()


def _agente_conclui(c, conteudo=JPEG, mime="image/jpeg"):
    """O agente do PC pega o próximo pedido e entrega o resultado."""
    ag = {"X-Render-Token": TOKEN}
    p = c.post("/api/render/proximo", headers=ag)
    assert p.status_code == 200, p.text
    pedido = p.json()
    r = c.post(f"/api/render/{pedido['id']}/concluir", headers=ag,
               json={"base64": base64.b64encode(conteudo).decode(), "mime": mime, "seed": "1", "segundos": 30})
    assert r.status_code == 200, r.text
    return pedido


def _conta_db(cid):
    db = SessionLocal()
    try:
        c = db.get(Conta, cid)
        return c.render_base_id, c.render_video_id
    finally:
        db.close()


@pytest.mark.parametrize("metodo,rota,corpo", [("get", "/api/bella/criar/itens", None), ("get", "/api/bella/criar/fio/1", None),
                                               ("post", "/api/bella/criar/gerar", {"texto": "uma praia"}), ("post", "/api/bella/criar/foto", "foto")])
def test_criar_exige_chave_valida_e_conta_admin(cliente, metodo, rota, corpo):
    def chamar(h):
        if metodo == "get":
            return cliente.get(rota, headers=h)
        if corpo == "foto":
            return cliente.post(rota, content=JPEG, headers={**h, "Content-Type": "image/jpeg"})
        return cliente.post(rota, json=corpo, headers=h)
    assert chamar({}).status_code == 401
    _, comum = _conta(cliente, "comum@solo.dev", "comum")
    assert chamar(comum).status_code == 403
    db = SessionLocal()
    assert db.query(RenderPedido).count() == 0
    db.close()


def test_sem_imagem_o_prompt_gera_uma_imagem_e_ela_nao_vira_a_base(admin, caixa):
    c, h, cid = admin
    foto_base = _pronto(cid)                       # a foto base da sessão de edição
    db = SessionLocal()
    db.get(Conta, cid).render_base_id = foto_base
    db.commit()
    db.close()
    r = _gerar(c, h, texto="Uma cidade futurista ao pôr do sol")
    assert r["ok"] and r["pedido"]["comando"] == "imagem" and r["pedido"]["status"] == "pendente" and "*" not in r["texto"]
    pedido = _agente_conclui(c)
    assert pedido["workflow"] == "modelo" and pedido["base"] is False and pedido["positivo"] == "Uma cidade futurista ao pôr do sol"
    assert _conta_db(cid) == (foto_base, None)                    # a foto base continua a mesma
    assert caixa == []                                            # nada é avisado no chat: aparece no Camarim
    lista = c.get("/api/bella/criar/itens", headers=h).json()
    assert [(i["id"], i["comando"], i["tem_arquivo"]) for i in lista["itens"]] == [(r["pedido"]["id"], "imagem", True)]
    assert lista["abertos"] == [] and lista["tem_mais"] is False
    db = SessionLocal()
    assert fila_render.base_atual(db, db.get(Conta, cid)).id == foto_base
    db.close()


def test_prompt_no_formato_comfy_separa_o_negativo_e_o_normal_e_convertido(admin, monkeypatch):
    c, h, cid = admin
    _gerar(c, h, texto="1girl, beach\n\nNegative prompt: blurry")
    monkeypatch.setattr(fila_render, "_versao_comfy", lambda texto: "woman at the beach\n\nNegative prompt: lowres")
    _gerar(c, h, texto="mulher na praia")
    _gerar(c, h, texto="!texto exatamente assim")
    db = SessionLocal()
    pares = [(p.positivo, p.negativo) for p in db.query(RenderPedido).order_by(RenderPedido.id)]
    db.close()
    assert pares == [("1girl, beach", "blurry"), ("woman at the beach", "lowres"), ("texto exatamente assim", None)]


def test_foto_enviada_e_modificada_em_fio_sem_tocar_na_base(admin, monkeypatch):
    c, h, cid = admin
    r = c.post("/api/bella/criar/foto", content=JPEG, headers={**h, "Content-Type": "image/jpeg"}).json()
    assert r["ok"] and r["pedido"]["comando"] == "imagem_foto" and r["pedido"]["origem_id"] is None
    foto = r["pedido"]["id"]
    assert _conta_db(cid) == (None, None)
    db = SessionLocal()
    assert fila_render.base_atual(db, db.get(Conta, cid)) is None          # a foto enviada aqui nunca serve de base
    db.close()
    vistos = []
    monkeypatch.setattr(fila_render, "traduzir_roupa", lambda texto, foto=None, mime=None, espera=40, instrucao=None:
                        vistos.append((instrucao, foto)) or "Replace her entire outfit. Red dress.")
    monkeypatch.setattr(fila_render, "traduzir", lambda texto, comando, espera=20: f"[{comando}] {texto}")
    a = _gerar(c, h, texto="Vista a pessoa da imagem de referência com um vestido vermelho", origem_id=foto)
    assert a["ok"] and a["pedido"]["comando"] == "imagem_edit" and a["pedido"]["origem_id"] == foto
    assert vistos == [(fila_render.INSTRUCAO_ROUPA, JPEG)]                 # prompt de roupa: convertido vendo a foto
    pedido = _agente_conclui(c)
    assert pedido["workflow"] == "edicao" and pedido["base_id"] == foto and pedido["positivo"].startswith("Replace her entire outfit")
    assert pedido["negativo"] == fila_render.NEGATIVO_ROUPA
    b = _gerar(c, h, texto="agora de óculos escuros", origem_id=a["pedido"]["id"])     # pedido curto: vai como edição simples
    assert _agente_conclui(c)["positivo"] == "[fotoedit] agora de óculos escuros"
    assert _conta_db(cid) == (None, None)
    fio = c.get(f"/api/bella/criar/fio/{b['pedido']['id']}", headers=h).json()["itens"]
    assert [(i["id"], i["origem_id"], i["comando"]) for i in fio] == [
        (foto, None, "imagem_foto"), (a["pedido"]["id"], foto, "imagem_edit"), (b["pedido"]["id"], a["pedido"]["id"], "imagem_edit")]
    assert [i["id"] for i in c.get(f"/api/bella/criar/fio/{foto}", headers=h).json()["itens"]] == [i["id"] for i in fio]
    ruim = c.post("/api/bella/criar/foto", content=b"MZ" + b"0" * 40, headers={**h, "Content-Type": "image/jpeg"}).json()
    assert ruim["ok"] is False and "JPG, PNG ou WebP" in ruim["texto"]


def test_animar_uma_imagem_usa_o_workflow_de_video_e_nao_vira_o_video_base(admin, monkeypatch):
    c, h, cid = admin
    video_base = _pronto(cid, comando="animafoto", tipo="video", conteudo=MP4, mime="video/mp4", workflow="video_ref", duracao=6, video_total=6)
    db = SessionLocal()
    db.get(Conta, cid).render_video_id = video_base
    db.commit()
    db.close()
    foto = c.post("/api/bella/criar/foto", content=JPEG, headers={**h, "Content-Type": "image/jpeg"}).json()["pedido"]["id"]
    assert _gerar(c, h, texto="ela sorri", animar=True)["ok"] is False                       # animar pede uma imagem
    assert _gerar(c, h, texto="  ", origem_id=foto, animar=True)["texto"].startswith("Escreva o que acontece")
    r = _gerar(c, h, texto="!she smiles", origem_id=foto, animar=True, duracao=3)
    assert r["ok"] and r["pedido"]["comando"] == "imagem_anima" and r["pedido"]["tipo"] == "video" and r["pedido"]["duracao"] == 3
    aberto = c.get("/api/bella/criar/itens", headers=h).json()["abertos"]
    assert [i["id"] for i in aberto] == [r["pedido"]["id"]] and aberto[0]["origem_id"] == foto
    pedido = _agente_conclui(c, MP4, "video/mp4")
    assert pedido["workflow"] == config.RENDER_VIDEO_WORKFLOW and pedido["base_id"] == foto and pedido["duracao"] == 3
    assert pedido["comando"] == "imagem_anima"                    # o agente não trata como continuação de vídeo
    assert _conta_db(cid) == (None, video_base)                   # o vídeo base da sessão continua o mesmo
    db = SessionLocal()
    assert fila_render.video_base_atual(db, db.get(Conta, cid)).id == video_base
    db.close()
    limite = _gerar(c, h, texto="!x", origem_id=foto, animar=True, duracao=60)
    assert limite["pedido"]["duracao"] == config.RENDER_VIDEO_MAX_S
    assert _gerar(c, h, texto="!y", origem_id=r["pedido"]["id"])["ok"] is False             # vídeo não é origem de edição


def test_origem_precisa_ser_imagem_pronta_da_propria_conta_com_arquivo(admin):
    c, h, cid = admin
    db = SessionLocal()
    outra = Conta(nome="Outra", usuario="outra", senha_hash="x", admin=True)
    db.add(outra)
    db.commit()
    outra_id = outra.id
    db.close()
    alheia = _pronto(outra_id)
    interna = _pronto(cid, comando="quadro", workflow="quadro")
    minha = _pronto(cid, comando="imagem", workflow="modelo")
    for origem in (alheia, interna, 9999):
        r = _gerar(c, h, texto="!de chapéu", origem_id=origem)
        assert r["ok"] is False and "Não achei" in r["texto"]
    assert c.get(f"/api/bella/criar/fio/{alheia}", headers=h).status_code == 404
    assert c.get(f"/api/bella/criar/fio/{interna}", headers=h).status_code == 404
    from pathlib import Path
    Path(config.RENDER_DIR, str(cid), f"{minha}.jpg").unlink()
    r = _gerar(c, h, texto="!de chapéu", origem_id=minha)
    assert r["ok"] is False and "saiu do servidor" in r["texto"]
    db = SessionLocal()
    assert db.query(RenderPedido).filter(RenderPedido.status != "pronto").count() == 0
    db.close()


def test_resultado_do_estudio_tambem_pode_ser_modificado_no_criar(admin):
    c, h, cid = admin
    do_estudio = _pronto(cid, comando="fotoedit", titulo="sentada no balcão")
    r = _gerar(c, h, texto="!wearing a red dress", origem_id=do_estudio)
    assert r["ok"] and r["pedido"]["origem_id"] == do_estudio
    fio = c.get(f"/api/bella/criar/fio/{r['pedido']['id']}", headers=h).json()["itens"]
    assert [(i["id"], i["origem_id"]) for i in fio] == [(do_estudio, None), (r["pedido"]["id"], do_estudio)]
    assert [i["id"] for i in c.get("/api/bella/criar/itens", headers=h).json()["itens"]] == []       # ainda na fila
    assert [i["id"] for i in c.get("/api/bella/criar/itens", headers=h).json()["abertos"]] == [r["pedido"]["id"]]


def test_prompt_vazio_e_termo_de_menor_sao_recusados(admin, monkeypatch):
    c, h, cid = admin
    assert _gerar(c, h, texto="   ")["texto"] == "Escreva o prompt."
    r = _gerar(c, h, texto="uma menina de 12 anos na praia")
    assert r["ok"] is False and "menor de idade" in r["texto"]
    monkeypatch.setattr(fila_render, "_versao_comfy", lambda texto: "a teen girl at the beach\n\nNegative prompt: x")
    r = _gerar(c, h, texto="mulher na praia")
    assert r["ok"] is False and "menor de idade" in r["texto"]          # o filtro vale também para o texto convertido
    assert c.post("/api/bella/criar/gerar", json={"texto": "x" * 8001}, headers=h).status_code == 422
    db = SessionLocal()
    assert db.query(RenderPedido).count() == 0
    db.close()


def test_itens_paginados_e_cancelar_tira_do_fio(admin):
    c, h, cid = admin
    ids = [_pronto(cid, comando="imagem", workflow="modelo") for _ in range(3)]
    _pronto(cid, comando="fotoedit")                              # do Estúdio: não entra na galeria do Criar
    pagina = c.get("/api/bella/criar/itens", params={"limite": 2}, headers=h).json()
    assert [i["id"] for i in pagina["itens"]] == ids[:0:-1] and pagina["tem_mais"] is True
    resto = c.get("/api/bella/criar/itens", params={"limite": 2, "antes": ids[1]}, headers=h).json()
    assert [i["id"] for i in resto["itens"]] == [ids[0]] and resto["tem_mais"] is False
    filho = _gerar(c, h, texto="!blue hair", origem_id=ids[0])["pedido"]["id"]
    assert c.post("/api/bella/estudio/cancelar", json={"id": filho}, headers=h).json()["ok"] is True
    assert [i["id"] for i in c.get(f"/api/bella/criar/fio/{ids[0]}", headers=h).json()["itens"]] == [ids[0]]
    assert c.get("/api/bella/criar/itens", headers=h).json()["abertos"] == []


def test_erro_do_agente_aparece_no_fio_e_nao_vai_para_o_chat(admin, caixa, monkeypatch):
    c, h, cid = admin
    monkeypatch.setattr(config, "RENDER_TENTATIVAS", 1)
    origem = _pronto(cid, comando="imagem", workflow="modelo")
    filho = _gerar(c, h, texto="!blue hair", origem_id=origem)["pedido"]["id"]
    ag = {"X-Render-Token": TOKEN}
    assert c.post("/api/render/proximo", headers=ag).json()["id"] == filho
    assert c.post(f"/api/render/{filho}/falhar", headers=ag, json={"erro": "faltou memória na GPU"}).status_code == 200
    fio = c.get(f"/api/bella/criar/fio/{origem}", headers=h).json()["itens"]
    assert (fio[1]["status"], fio[1]["erro"]) == ("erro", "faltou memória na GPU") and caixa == []


def test_criar_aceita_o_destino_no_prompt_e_na_foto(admin, monkeypatch):
    c, h, cid = admin
    monkeypatch.setattr(fila_render, "_versao_comfy", lambda texto: None)
    sem = c.post("/api/bella/criar/gerar", json={"texto": "uma praia ao pôr do sol"}, headers=h).json()
    nuvem = c.post("/api/bella/criar/gerar", json={"texto": "uma praia ao pôr do sol", "destino": "nuvem"}, headers=h).json()
    assert sem["ok"] and sem["pedido"]["destino"] == "local" and nuvem["ok"] and nuvem["pedido"]["destino"] == "nuvem"
    assert c.post("/api/bella/criar/gerar", json={"texto": "x", "destino": "marte"}, headers=h).status_code == 422
    img = {**h, "Content-Type": "image/jpeg"}
    foto = c.post("/api/bella/criar/foto", content=JPEG, headers=img).json()
    foto_nuvem = c.post("/api/bella/criar/foto?destino=nuvem", content=JPEG, headers=img).json()
    assert foto["ok"] and foto["pedido"]["destino"] == "local" and foto_nuvem["ok"] and foto_nuvem["pedido"]["destino"] == "nuvem"
    assert c.post("/api/bella/criar/foto?destino=marte", content=JPEG, headers=img).status_code == 422
    # o padrão da conta vale quando o Criar não diz
    c.post("/api/bella/estudio/destino", json={"destino": "nuvem"}, headers=h)
    padrao = c.post("/api/bella/criar/gerar", json={"texto": "outra praia"}, headers=h).json()
    local = c.post("/api/bella/criar/gerar", json={"texto": "outra praia", "destino": "local"}, headers=h).json()
    assert padrao["pedido"]["destino"] == "nuvem" and local["pedido"]["destino"] == "local"
