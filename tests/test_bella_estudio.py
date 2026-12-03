"""Solo Camarim: Estúdio e Galeria do Solo Render pelo app de desktop (routers/bella_estudio.py)."""
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

import pytest

import config
from canais import midia
from database import Conta, RenderPedido, SessionLocal
from nucleo import fila_render, models
from routers import bella_estudio

JPEG = b"\xff\xd8\xff" + b"0" * 64
MP4 = b"\x00\x00\x00\x18ftypmp42" + b"0" * 64


@pytest.fixture(autouse=True)
def _ambiente(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "RENDER_TOKEN", "tok-render")
    monkeypatch.setattr(config, "RENDER_DIR", str(tmp_path / "render"))
    from nucleo import grok
    monkeypatch.setattr(grok, "gerar", lambda *a, **k: None)
    bella_estudio._JANELAS.clear()


def _conta(cliente, email, usuario):
    r = cliente.post("/api/auth/cadastro", json={"nome": usuario, "usuario": usuario, "email": email, "senha": "senha-forte-1"})
    assert r.status_code == 200, r.text
    chave = cliente.post("/api/conta/bella").json()["chave"]
    cliente.post("/api/auth/sair")
    db = SessionLocal()
    try:
        return db.query(Conta).filter(Conta.usuario == usuario).one().id, {"X-Bella-Chave": chave}
    finally:
        db.close()


@pytest.fixture()
def admin(cliente):
    cid, h = _conta(cliente, "arquiteto@solo.dev", "arq")
    db = SessionLocal()
    db.get(Conta, cid).render_auto = True
    db.commit()
    db.close()
    return cliente, h, cid


def _pronto(conta_id, comando="fotoedit", tipo="imagem", conteudo=JPEG, mime="image/jpeg", **campos):
    """Um resultado pronto, com arquivo, como o agente do PC deixaria."""
    db = SessionLocal()
    try:
        p = RenderPedido(conta_id=conta_id, workflow=campos.pop("workflow", "edicao"), comando=comando, tipo=tipo,
                         prompt_solo_id="", usuario_solo_id="", titulo=campos.pop("titulo", comando), positivo="x",
                         status="pronto", progresso=100, concluido_em=datetime.utcnow(), **campos)
        db.add(p)
        db.flush()
        fila_render._guardar(p, conteudo, mime)
        db.commit()
        return p.id
    finally:
        db.close()


ROTAS = [("get", "/api/bella/estudio/estado", None), ("get", "/api/bella/estudio/resultados", None),
         ("get", "/api/bella/estudio/arquivo/1", None), ("post", "/api/bella/estudio/base", None),
         ("post", "/api/bella/estudio/acao", {"comando": "fotoedit", "texto": "sentada"}),
         ("post", "/api/bella/estudio/pessoa", None), ("post", "/api/bella/estudio/video-base", {"id": 1}),
         ("post", "/api/bella/estudio/cancelar", {"id": 1}), ("post", "/api/bella/estudio/autorender", {}),
         ("post", "/api/bella/estudio/modelo", {"id": None}), ("post", "/api/bella/estudio/quadro/1", None), ("post", "/api/bella/estudio/final", None),
         ("post", "/api/bella/estudio/trecho/quadro", None), ("post", "/api/bella/estudio/trecho?fim=1", None),
         ("post", "/api/bella/estudio/destino", {"destino": "nuvem"}), ("post", "/api/bella/estudio/refazer", {"id": 1}),
         ("post", "/api/bella/estudio/danca", None), ("get", "/api/bella/estudio/acoes", None),
         ("post", "/api/bella/estudio/danca/foto", None),
         ("post", "/api/bella/estudio/workflow/danca", None)]


def _chamar(cliente, metodo, rota, corpo, headers):
    if metodo == "get":
        return cliente.get(rota, headers=headers)
    if corpo is None:
        return cliente.post(rota, content=JPEG, headers={**headers, "Content-Type": "image/jpeg"})
    return cliente.post(rota, json=corpo, headers=headers)


@pytest.mark.parametrize("metodo,rota,corpo", ROTAS)
def test_toda_rota_exige_chave_valida_e_conta_admin(cliente, metodo, rota, corpo):
    assert _chamar(cliente, metodo, rota, corpo, {}).status_code == 401
    assert _chamar(cliente, metodo, rota, corpo, {"X-Bella-Chave": "bella_" + "x" * 43}).status_code == 401
    _, comum = _conta(cliente, "comum@solo.dev", "comum")
    r = _chamar(cliente, metodo, rota, corpo, comum)
    assert r.status_code == 403 and "administradora" in r.json()["detail"]
    db = SessionLocal()
    assert db.query(RenderPedido).count() == 0
    db.close()


def test_estado_vazio_e_depois_com_base_fila_e_resultados(admin):
    c, h, cid = admin
    e = c.get("/api/bella/estudio/estado", headers=h).json()
    assert e["base"] is None and e["video_base"] is None and e["fila"] == [] and e["linha_do_tempo"] == []
    assert e["autorender"] is True and e["servidor_pronto"] is True
    assert e["modelo"] == {"id": None, "nome": "Bella (Legado)", "erro": None}
    assert e["duracao"] == {"min": config.RENDER_VIDEO_MIN_S, "max": config.RENDER_VIDEO_MAX_S,
                            "padrao": config.RENDER_VIDEO_PADRAO_S}
    foto = _pronto(cid, titulo="sentada no balcão")
    _pronto(cid, comando="quadro", workflow="quadro")            # interno: nunca aparece
    r = c.post("/api/bella/estudio/acao", json={"comando": "animafoto", "texto": "!ela sorri", "duracao": 3}, headers=h).json()
    assert r["ok"] and r["pedido"]["comando"] == "animafoto" and r["pedido"]["duracao"] == 3 and "*" not in r["texto"]
    e = c.get("/api/bella/estudio/estado", headers=h).json()
    assert e["base"]["id"] == foto and e["base"]["tem_arquivo"]
    assert [p["id"] for p in e["fila"]] == [r["pedido"]["id"]] and e["fila"][0]["estimado_s"] is None
    assert [p["id"] for p in e["resultados"]] == [foto]


def test_tempo_estimado_e_a_media_do_mesmo_comando_e_duracao(admin):
    c, h, cid = admin
    _pronto(cid)
    for segundos, duracao in ((100, 6), (200, 6), (900, 10)):
        _pronto(cid, comando="animafoto", tipo="video", conteudo=MP4, mime="video/mp4", workflow="video_ref",
                duracao=duracao, video_total=duracao, segundos=segundos)
    db = SessionLocal()
    db.get(Conta, cid).render_video_id = None
    db.commit()
    db.close()
    novo = c.post("/api/bella/estudio/acao", json={"comando": "animafoto", "texto": "!ela acena", "duracao": 6}, headers=h).json()
    assert novo["ok"]
    db = SessionLocal()
    p = db.get(RenderPedido, novo["pedido"]["id"])
    p.status, p.progresso = "rodando", 50
    db.commit()
    db.close()
    item = c.get("/api/bella/estudio/estado", headers=h).json()["fila"][0]
    assert item["estimado_s"] == 150 and item["restante_s"] == 75


@pytest.mark.parametrize("comando", ["animafoto", "estender", "fotoedit"])
def test_animar_estender_e_editar_exigem_texto(admin, comando):
    c, h, cid = admin
    _pronto(cid)
    r = c.post("/api/bella/estudio/acao", json={"comando": comando, "texto": "  ", "duracao": 6}, headers=h).json()
    assert r["ok"] is False and r["pedido"] is None and r["texto"].startswith("Diga")


def test_acao_monta_a_duracao_como_o_chat_e_recusa_comando_de_fora(admin, monkeypatch):
    c, h, cid = admin
    visto = []
    monkeypatch.setattr(fila_render, "pedir", lambda db, conta, canal, comando, texto: visto.append((canal, comando, texto)) or "ok")
    c.post("/api/bella/estudio/acao", json={"comando": "continuar", "texto": "", "duracao": 8}, headers=h)
    c.post("/api/bella/estudio/acao", json={"comando": "corte", "texto": "close no rosto"}, headers=h)
    c.post("/api/bella/estudio/acao", json={"comando": "fotoedit", "texto": "de vestido", "duracao": 8}, headers=h)
    assert visto == [("bella", "continuar", "8s"), ("bella", "corte", "close no rosto"), ("bella", "fotoedit", "de vestido")]
    assert c.post("/api/bella/estudio/acao", json={"comando": "removeroupa", "texto": "tudo"}, headers=h).status_code == 422
    assert c.post("/api/bella/estudio/acao", json={"comando": "render", "texto": "cancelar 1"}, headers=h).status_code == 422


def test_termo_de_menor_e_recusado_pelo_filtro_do_fila_render(admin):
    c, h, cid = admin
    _pronto(cid)
    r = c.post("/api/bella/estudio/acao", json={"comando": "fotoedit", "texto": "uma menina de 12 anos"}, headers=h).json()
    assert r["ok"] is False and "menor de idade" in r["texto"]
    r = c.post("/api/bella/estudio/base", content=MP4, headers={**h, "Content-Type": "video/mp4",
                                                                 "X-Bella-Descricao": quote("uma criança brincando")}).json()
    assert r["ok"] is False and "menor de idade" in r["texto"]
    db = SessionLocal()
    assert db.query(RenderPedido).filter(RenderPedido.status != "pronto").count() == 0
    assert db.query(RenderPedido).filter(RenderPedido.tipo == "video").count() == 0
    db.close()


def test_foto_e_video_enviados_viram_as_bases(admin):
    c, h, cid = admin
    r = c.post("/api/bella/estudio/base", content=JPEG, headers={**h, "Content-Type": "image/jpeg"}).json()
    assert r["ok"] and r["pedido"]["comando"] == "base"
    r = c.post("/api/bella/estudio/base", content=MP4, headers={
        **h, "Content-Type": "video/mp4", "X-Bella-Descricao": quote("ela dança na sala, câmera parada")}).json()
    assert r["ok"] and r["pedido"]["comando"] == "video_base" and r["pedido"]["titulo"] == "ela dança na sala, câmera parada"
    e = c.get("/api/bella/estudio/estado", headers=h).json()
    assert e["base"]["comando"] == "base" and e["video_base"]["id"] == r["pedido"]["id"]
    assert [(p["id"], p["base"]) for p in e["linha_do_tempo"]] == [(r["pedido"]["id"], True)]
    assert e["resultados"] == []                                  # o que foi enviado não é resultado
    ruim = c.post("/api/bella/estudio/base", content=b"MZ" + b"0" * 30, headers={**h, "Content-Type": "image/jpeg"}).json()
    assert ruim["ok"] is False and "JPG, PNG ou WebP" in ruim["texto"]
    assert c.post("/api/bella/estudio/base", content=b"", headers={**h, "Content-Type": "image/jpeg"}).status_code == 422


def test_quadro_do_video_enviado_vira_a_referencia_da_continuacao(admin, cliente):
    c, h, cid = admin
    foto = c.post("/api/bella/estudio/base", content=JPEG, headers={**h, "Content-Type": "image/jpeg"}).json()["pedido"]["id"]
    vid = c.post("/api/bella/estudio/base", content=MP4, headers={**h, "Content-Type": "video/mp4"}).json()["pedido"]["id"]
    quadro = b"\xff\xd8\xff" + b"7" * 80
    seg = _pronto(cid, comando="continuar", tipo="video", conteudo=MP4, mime="video/mp4", workflow="video_ref", base_id=vid)
    anima = _pronto(cid, comando="animafoto", tipo="video", conteudo=MP4, mime="video/mp4", workflow="video_ref", base_id=foto)
    db = SessionLocal()
    try:
        video = db.get(RenderPedido, vid)
        assert fila_render.quadro_final(video) is None and fila_render._rosto_do_envio(db, video) is None
        # só vídeo enviado da própria conta, e só JPEG
        assert c.post(f"/api/bella/estudio/quadro/{foto}", content=quadro, headers={**h, "Content-Type": "image/jpeg"}).json() == {"ok": False}
        assert c.post(f"/api/bella/estudio/quadro/{vid}", content=b"MZ" + b"0" * 30, headers={**h, "Content-Type": "image/jpeg"}).json() == {"ok": False}
        assert c.post(f"/api/bella/estudio/quadro/{vid}", content=quadro, headers={**h, "Content-Type": "image/jpeg"}).json() == {"ok": True}
        assert fila_render.quadro_final(video).read_bytes() == quadro
        # a continuação (e a continuação dela) leva como rosto o quadro do vídeo, não a foto base da modelo
        novo = RenderPedido(conta_id=cid, workflow="video_ref", comando="continuar", tipo="video", prompt_solo_id="",
                            usuario_solo_id="", positivo="x", base_id=seg)
        db.add(novo)
        db.flush()
        fila_render._por_rosto(db, novo, db.get(RenderPedido, seg))
        assert novo.workflow == "video_ref" and fila_render._arquivo_ref(novo, 1).read_bytes() == quadro
        # com o primeiro quadro guardado, é ele a trava de rosto; o último segue sendo o fim do vídeo
        primeiro = b"\xff\xd8\xff" + b"1" * 80
        r = c.post(f"/api/bella/estudio/quadro/{vid}?qual=rosto", content=b"MZ" + b"0" * 30, headers={**h, "Content-Type": "image/jpeg"})
        assert r.json() == {"ok": False}
        r = c.post(f"/api/bella/estudio/quadro/{vid}?qual=rosto", content=primeiro, headers={**h, "Content-Type": "image/jpeg"})
        assert r.json() == {"ok": True}
        assert c.post(f"/api/bella/estudio/quadro/{vid}?qual=outro", content=primeiro, headers={**h, "Content-Type": "image/jpeg"}).status_code == 422
        assert fila_render.quadro_final(video).read_bytes() == quadro
        fila_render._por_rosto(db, novo, db.get(RenderPedido, seg))
        assert fila_render._arquivo_ref(novo, 1).read_bytes() == primeiro
        # vídeo que nasceu de uma foto nossa continua com a foto como rosto
        assert fila_render._rosto_do_envio(db, db.get(RenderPedido, anima)) is None
        db.rollback()
    finally:
        db.close()
    _, outra = _conta(cliente, "outra@solo.dev", "outra")
    assert c.post(f"/api/bella/estudio/quadro/{vid}", content=quadro, headers={**outra, "Content-Type": "image/jpeg"}).status_code == 403


def test_rascunho_de_projeto_nao_e_entregue_e_o_final_e(admin, monkeypatch):
    c, h, cid = admin
    avisos, pedidos = [], []
    monkeypatch.setattr(fila_render, "_canal_do_aviso", lambda conta, canal: avisos.append(canal) or None)
    monkeypatch.setattr(fila_render, "pedir", lambda db, conta, canal, comando, texto: pedidos.append((canal, comando)) or "ok")
    # só as continuações viram rascunho; animar e editar foto seguem o caminho de sempre
    c.post("/api/bella/estudio/acao", json={"comando": "continuar", "rascunho": True}, headers=h)
    c.post("/api/bella/estudio/acao", json={"comando": "continuar"}, headers=h)
    c.post("/api/bella/estudio/acao", json={"comando": "fotoedit", "texto": "sentada", "rascunho": True}, headers=h)
    assert pedidos == [("rascunho", "continuar"), ("bella", "continuar"), ("bella", "fotoedit")]
    monkeypatch.undo()
    monkeypatch.setattr(fila_render, "_canal_do_aviso", lambda conta, canal: avisos.append(canal) or None)
    rasc = _pronto(cid, comando="continuar", tipo="video", conteudo=MP4, mime="video/mp4", workflow="video_ref", canal="rascunho")
    normal = _pronto(cid, comando="continuar", tipo="video", conteudo=MP4, mime="video/mp4", workflow="video_ref", canal="bella")
    db = SessionLocal()
    try:
        assert fila_render._avisar_conta(db, cid, "rascunho", "x") is False and avisos == []      # nem procura o chat
        fila_render._avisar_conta(db, cid, "bella", "x")
        assert avisos == ["bella"]
    finally:
        db.close()
    # o rascunho aparece no Estúdio (com a marca), mas não na Galeria
    estado = {p["id"]: p["rascunho"] for p in c.get("/api/bella/estudio/estado", headers=h).json()["resultados"]}
    assert estado == {rasc: True, normal: False}
    assert [p["id"] for p in c.get("/api/bella/estudio/resultados", headers=h).json()["itens"]] == [normal]
    # finalizar: o vídeo inteiro vira resultado, entra na Galeria, vai para o chat e não troca o vídeo base
    assert c.post("/api/bella/estudio/video-base", json={"id": normal}, headers=h).json()["ok"]
    base_antes = c.get("/api/bella/estudio/estado", headers=h).json()["video_base"]
    r = c.post("/api/bella/estudio/final", content=MP4, headers={**h, "Content-Type": "video/mp4",
                                                                 "X-Bella-Descricao": quote("dança na piscina")}).json()
    assert r["ok"] and r["pedido"]["comando"] == "projeto" and r["pedido"]["titulo"] == "dança na piscina" and not r["pedido"]["rascunho"]
    assert avisos == ["bella", "bella"]
    assert [p["id"] for p in c.get("/api/bella/estudio/resultados", headers=h).json()["itens"]] == [r["pedido"]["id"], normal]
    assert c.get("/api/bella/estudio/estado", headers=h).json()["video_base"] == base_antes
    # o final também guarda os quadros (para continuar dele sem trocar a pessoa)
    quadro = b"\xff\xd8\xff" + b"3" * 80
    assert c.post(f"/api/bella/estudio/quadro/{r['pedido']['id']}?qual=rosto", content=quadro,
                  headers={**h, "Content-Type": "image/jpeg"}).json() == {"ok": True}
    ruim = c.post("/api/bella/estudio/final", content=JPEG, headers={**h, "Content-Type": "image/jpeg"}).json()
    assert ruim["ok"] is False and ".mp4" in ruim["texto"]


def test_video_acima_do_limite_e_recusado_antes_de_guardar(admin, monkeypatch):
    c, h, cid = admin
    monkeypatch.setattr(midia, "VIDEO_MAX", 40)
    r = c.post("/api/bella/estudio/base", content=MP4, headers={**h, "Content-Type": "video/mp4"})
    assert r.status_code == 413 and "passa de" in r.json()["detail"]
    db = SessionLocal()
    assert db.query(RenderPedido).count() == 0
    db.close()
    assert not Path(config.RENDER_DIR).exists()


def test_pessoa_usa_o_addperson_com_a_foto_e_o_texto(admin, monkeypatch):
    c, h, cid = admin
    visto = []
    monkeypatch.setattr(fila_render, "adicionar_pessoa",
                        lambda db, conta, canal, conteudo, mime, pedido="": visto.append((canal, conteudo, mime, pedido)) or "👥 na fila")
    r = c.post("/api/bella/estudio/pessoa", content=JPEG, headers={**h, "Content-Type": "image/jpg",
                                                                   "X-Bella-Texto": quote("sentado ao lado dela no sofá")})
    assert r.status_code == 200 and r.json()["texto"] == "👥 na fila"
    assert visto == [("bella", JPEG, "image/jpeg", "sentado ao lado dela no sofá")]


def test_linha_do_tempo_segue_a_corrente_e_clicar_troca_o_video_base(admin):
    c, h, cid = admin
    foto = _pronto(cid)
    video = dict(tipo="video", conteudo=MP4, mime="video/mp4", workflow="video_ref")
    a = _pronto(cid, comando="animafoto", base_id=foto, duracao=6, video_total=6, **video)
    b = _pronto(cid, comando="estender", base_id=a, duracao=6, video_total=12, **video)
    outro = _pronto(cid, comando="animafoto", base_id=foto, duracao=3, video_total=3, **video)
    db = SessionLocal()
    db.get(Conta, cid).render_video_id = b
    db.commit()
    db.close()
    linha = c.get("/api/bella/estudio/estado", headers=h).json()["linha_do_tempo"]
    assert [(p["id"], p["comando"], p["video_total"], p["base"]) for p in linha] == [
        (a, "animafoto", 6, False), (b, "estender", 12, True)]
    r = c.post("/api/bella/estudio/video-base", json={"id": a}, headers=h).json()
    assert r["ok"] and "voltou a ser o vídeo base" in r["texto"]
    linha = c.get("/api/bella/estudio/estado", headers=h).json()["linha_do_tempo"]
    assert [(p["id"], p["base"]) for p in linha] == [(a, True)]
    assert c.post("/api/bella/estudio/video-base", json={"id": foto}, headers=h).json()["ok"] is False
    assert outro not in [p["id"] for p in linha]


def test_cancelar_so_o_proprio_pedido_aberto(admin, cliente):
    c, h, cid = admin
    _pronto(cid)
    pid = c.post("/api/bella/estudio/acao", json={"comando": "fotoedit", "texto": "!de vestido"}, headers=h).json()["pedido"]["id"]
    db = SessionLocal()
    outra = Conta(nome="Outra", usuario="outra", senha_hash="x", admin=True)
    db.add(outra)
    db.flush()
    alheio = RenderPedido(conta_id=outra.id, workflow="edicao", comando="fotoedit", prompt_solo_id="", usuario_solo_id="", positivo="x")
    db.add(alheio)
    db.commit()
    alheio_id = alheio.id
    db.close()
    assert c.post("/api/bella/estudio/cancelar", json={"id": alheio_id}, headers=h).json()["ok"] is False
    r = c.post("/api/bella/estudio/cancelar", json={"id": pid}, headers=h).json()
    assert r["ok"] and "cancelado" in r["texto"]
    assert c.post("/api/bella/estudio/cancelar", json={"id": pid}, headers=h).json()["ok"] is True   # já estava cancelado
    db = SessionLocal()
    assert db.get(RenderPedido, alheio_id).status == "pendente" and db.get(RenderPedido, pid).status == "cancelado"
    db.close()
    assert c.get("/api/bella/estudio/estado", headers=h).json()["fila"] == []


def test_autorender_alterna_liga_e_desliga(admin):
    c, h, cid = admin
    assert c.post("/api/bella/estudio/autorender", json={}, headers=h).json()["ligado"] is False
    assert c.post("/api/bella/estudio/autorender", json={"ligado": True}, headers=h).json()["ligado"] is True
    assert c.post("/api/bella/estudio/autorender", json={"ligado": True}, headers=h).json()["ligado"] is True
    r = c.post("/api/bella/estudio/autorender", json={"ligado": False}, headers=h).json()
    assert r["ligado"] is False and "desligada" in r["texto"]
    assert c.get("/api/bella/estudio/estado", headers=h).json()["autorender"] is False


def test_modelo_mostra_e_troca_pela_mesma_escolha_do_models(admin, monkeypatch):
    c, h, cid = admin
    escolhas = []
    catalogo = [{"id": "m-1", "nome": "Bella", "classificacao": "adulto"}, {"id": "m-2", "nome": "Luna", "classificacao": "geral"}]
    monkeypatch.setattr(models, "catalogo", lambda conta: catalogo)
    monkeypatch.setattr(models, "pacote", lambda conta, ident, fresco=False: {"nome": {"m-1": "Bella", "m-2": "Luna"}[ident]})

    def escolher(db, conta, ident):
        if ident == "m-9":
            raise models.ErroModels("Esse modelo ainda não possui uma voz principal ativa.")
        escolhas.append(ident)
        from database import gravar_config
        gravar_config(db, "models_selecao:" + str(conta.id), ident or "")
    monkeypatch.setattr(models, "escolher", escolher)
    e = c.get("/api/bella/estudio/estado?modelos=1", headers=h).json()["modelo"]
    assert e["id"] is None and e["catalogo"] == [{"id": "m-1", "nome": "Bella"}, {"id": "m-2", "nome": "Luna"}]
    r = c.post("/api/bella/estudio/modelo", json={"id": "m-2"}, headers=h).json()
    assert r["modelo"] == {"id": "m-2", "nome": "Luna", "erro": None} and escolhas == ["m-2"]
    assert "catalogo" not in c.get("/api/bella/estudio/estado", headers=h).json()["modelo"]
    ruim = c.post("/api/bella/estudio/modelo", json={"id": "m-9"}, headers=h)
    assert ruim.status_code == 503 and "voz principal" in ruim.json()["detail"]
    assert c.post("/api/bella/estudio/modelo", json={"id": "../x"}, headers=h).status_code == 422
    assert c.post("/api/bella/estudio/modelo", json={"id": None}, headers=h).json()["modelo"]["id"] is None


def test_models_fora_do_ar_nao_derruba_o_estado(admin, monkeypatch):
    c, h, cid = admin

    def cair(conta_id):
        raise models.ErroModels("Não consegui conectar ao Models.")
    monkeypatch.setattr(models, "selecionado", cair)
    monkeypatch.setattr(fila_render, "_selecionado", lambda conta: None)
    e = c.get("/api/bella/estudio/estado?modelos=1", headers=h)
    assert e.status_code == 200 and e.json()["modelo"]["erro"].startswith("Não consegui") and e.json()["modelo"]["catalogo"] == []


def test_resultados_paginados_com_filtros_e_sem_os_internos(admin):
    c, h, cid = admin
    fotos = [_pronto(cid, comando=cmd, workflow=wf, modelo_id=mod)
             for cmd, wf, mod in (("modelo", "modelo", None), ("fotoedit", "edicao", "m-1"), ("cosplay", "edicao", "m-2"))]
    video = _pronto(cid, comando="animafoto", tipo="video", conteudo=MP4, mime="video/mp4", workflow="video_ref", modelo_id="m-1")
    for interno in fila_render.INTERNOS:
        _pronto(cid, comando=interno, workflow="quadro")
    _pronto(cid, comando="base", workflow="upload")
    _pronto(cid, comando="base", workflow="models")
    db = SessionLocal()
    db.add(RenderPedido(conta_id=cid, workflow="edicao", comando="fotoedit", prompt_solo_id="", usuario_solo_id="", positivo="x"))
    db.commit()
    db.close()

    def ids(**filtros):
        return [p["id"] for p in c.get("/api/bella/estudio/resultados", params=filtros, headers=h).json()["itens"]]
    assert ids() == [video] + fotos[::-1]
    assert ids(tipo="video") == [video] and ids(tipo="imagem") == fotos[::-1]
    assert ids(modelo="m-1") == [video, fotos[1]] and ids(modelo="-") == [fotos[0]]
    pagina = c.get("/api/bella/estudio/resultados", params={"limite": 2}, headers=h).json()
    assert [p["id"] for p in pagina["itens"]] == [video, fotos[2]] and pagina["tem_mais"] is True
    resto = c.get("/api/bella/estudio/resultados", params={"limite": 2, "antes": fotos[2]}, headers=h).json()
    assert [p["id"] for p in resto["itens"]] == [fotos[1], fotos[0]] and resto["tem_mais"] is False
    assert c.get("/api/bella/estudio/resultados", params={"tipo": "audio"}, headers=h).status_code == 422


def test_arquivo_so_da_propria_conta(admin):
    c, h, cid = admin
    meu = _pronto(cid)
    video = _pronto(cid, comando="animafoto", tipo="video", conteudo=MP4, mime="video/mp4", workflow="video_ref")
    db = SessionLocal()
    outra = Conta(nome="Outra", usuario="outra", senha_hash="x", admin=True)
    db.add(outra)
    db.commit()
    outra_id = outra.id
    db.close()
    alheio = _pronto(outra_id)
    r = c.get(f"/api/bella/estudio/arquivo/{meu}", headers=h)
    assert r.status_code == 200 and r.content == JPEG and r.headers["content-type"] == "image/jpeg"
    assert "no-store" in r.headers["cache-control"]
    assert c.get(f"/api/bella/estudio/arquivo/{video}", headers=h).headers["content-type"] == "video/mp4"
    assert c.get(f"/api/bella/estudio/arquivo/{alheio}", headers=h).status_code == 404
    assert c.get("/api/bella/estudio/arquivo/9999", headers=h).status_code == 404
    Path(config.RENDER_DIR, str(cid), f"{meu}.jpg").unlink()
    apagado = c.get(f"/api/bella/estudio/arquivo/{meu}", headers=h)
    assert apagado.status_code == 404 and "saiu do servidor" in apagado.json()["detail"]


def test_limite_de_pedidos_por_minuto(admin):
    c, h, cid = admin
    for _ in range(40):
        assert c.post("/api/bella/estudio/autorender", json={"ligado": True}, headers=h).status_code == 200
    assert c.post("/api/bella/estudio/autorender", json={"ligado": True}, headers=h).status_code == 429
    assert c.get("/api/bella/estudio/estado", headers=h).status_code == 200      # a consulta não entra no limite


def test_trecho_do_editor_vai_de_um_quadro_ao_outro_e_fica_so_no_projeto(admin, monkeypatch):
    c, h, cid = admin
    avisos = []
    monkeypatch.setattr(fila_render, "_canal_do_aviso", lambda conta, canal: avisos.append(canal) or None)
    monkeypatch.setattr(fila_render, "traduzir", lambda texto, comando, espera=20: "she turns to the camera")
    base = _pronto(cid, comando="continuar", tipo="video", conteudo=MP4, mime="video/mp4", workflow="video_ref", canal="bella")
    assert c.post("/api/bella/estudio/video-base", json={"id": base}, headers=h).json()["ok"]
    img = {**h, "Content-Type": "image/jpeg"}
    fim = c.post("/api/bella/estudio/trecho/quadro", content=JPEG, headers=img).json()
    assert fim["ok"] and fim["id"] > 0
    assert c.post("/api/bella/estudio/trecho/quadro", content=MP4, headers={**h, "Content-Type": "video/mp4"}).json() == {"ok": False, "id": 0}
    # sem o quadro do fim (ou com o id de outra coisa), nada entra na fila
    ruim = c.post(f"/api/bella/estudio/trecho?fim={base}&duracao=5", content=JPEG, headers=img).json()
    assert ruim["ok"] is False and "quadro do fim" in ruim["texto"]
    r = c.post(f"/api/bella/estudio/trecho?fim={fim['id']}&duracao=5", content=JPEG,
               headers={**img, "X-Bella-Descricao": quote("ela vira para a câmera")}).json()
    assert r["ok"] and r["pedido"]["comando"] == "trecho" and r["pedido"]["rascunho"] and r["pedido"]["duracao"] == 5
    db = SessionLocal()
    try:
        p = db.get(RenderPedido, r["pedido"]["id"])
        inicio = db.get(RenderPedido, p.base_id)
        assert p.workflow == "video_quadro_final" and p.positivo == "she turns to the camera" and p.status == "pendente"
        assert inicio.comando == "quadro" and inicio.workflow == "upload" and fila_render.caminho(inicio).read_bytes() == JPEG
        assert fila_render.refs_do_pedido(p) == 1 and fila_render._arquivo_ref(p, 1).read_bytes() == JPEG
        # o agente pega o pedido com a base (o quadro do começo) e a referência (o quadro do fim), e entrega
        pego = fila_render.reservar(db)
        assert pego.id == p.id and fila_render.arquivo_da_base(db, p.id).read_bytes() == JPEG
        import base64 as b64
        fila_render.concluir(db, p.id, b64.b64encode(MP4).decode(), "video/mp4")
    finally:
        db.close()
    estado = c.get("/api/bella/estudio/estado", headers=h).json()
    assert estado["video_base"]["id"] == base                      # o trecho não vira o vídeo base
    assert avisos == []                                            # nem vai para o chat
    assert [(x["id"], x["rascunho"]) for x in estado["resultados"]][0] == (r["pedido"]["id"], True)
    assert [x["id"] for x in c.get("/api/bella/estudio/resultados", headers=h).json()["itens"]] == [base]   # nem para a Galeria
    # os quadros do editor não viram foto base
    assert estado["base"] is None
    # sem texto, o trecho só liga um quadro ao outro
    fim2 = c.post("/api/bella/estudio/trecho/quadro", content=JPEG, headers=img).json()["id"]
    vazio = c.post(f"/api/bella/estudio/trecho?fim={fim2}&duracao=60", content=JPEG, headers=img).json()
    assert vazio["ok"] and vazio["pedido"]["duracao"] == 15
    # continuar: só o quadro do começo; a IA vê o quadro e decide. estender e animar: o texto manda
    vistos = []
    monkeypatch.setattr(fila_render, "criar_continuacao", lambda itens, ideia, duracao, espera=30, quadro=None: vistos.append((ideia, quadro)) or "she keeps dancing")
    cont = c.post("/api/bella/estudio/trecho?modo=continuar&duracao=4", content=JPEG, headers=img).json()
    assert cont["ok"] and cont["pedido"]["titulo"] == "continuação automática" and vistos == [("", JPEG)]
    sem = c.post("/api/bella/estudio/trecho?modo=estender&duracao=4", content=JPEG, headers=img).json()
    assert sem["ok"] is False and "Escreva" in sem["texto"]
    est = c.post("/api/bella/estudio/trecho?modo=estender&duracao=4", content=JPEG, headers={**img, "X-Bella-Descricao": quote("ela senta")}).json()
    ani = c.post("/api/bella/estudio/trecho?modo=animar&duracao=7", content=JPEG, headers={**img, "X-Bella-Descricao": quote("ela sorri")}).json()
    assert est["ok"] and ani["ok"] and ani["pedido"]["duracao"] == 7
    assert c.post("/api/bella/estudio/trecho?modo=outro", content=JPEG, headers=img).status_code == 422
    db = SessionLocal()
    try:
        for r2, positivo in ((cont, "she keeps dancing"), (est, "she turns to the camera"), (ani, "she turns to the camera")):
            p = db.get(RenderPedido, r2["pedido"]["id"])
            assert p.workflow == fila_render.EDICOES["animafoto"][0] and p.comando == "trecho" and p.canal == "rascunho"
            assert p.positivo == positivo and fila_render.refs_do_pedido(p) == 0 and fila_render.caminho(db.get(RenderPedido, p.base_id)).read_bytes() == JPEG
    finally:
        db.close()


# ── Destino: PC ou nuvem ────────────────────────────────────────────
def _destino_de(pedido_id):
    db = SessionLocal()
    try:
        p = db.get(RenderPedido, pedido_id)
        return p.destino, p.workflow
    finally:
        db.close()


def test_destino_padrao_da_conta_aparece_no_estado_e_muda_por_rota(admin):
    c, h, cid = admin
    assert c.get("/api/bella/estudio/estado", headers=h).json()["destino"] == "local"
    r = c.post("/api/bella/estudio/destino", json={"destino": "nuvem"}, headers=h).json()
    assert r["ok"] and r["destino"] == "nuvem" and "nuvem" in r["texto"]
    assert c.get("/api/bella/estudio/estado", headers=h).json()["destino"] == "nuvem"
    assert c.get("/api/bella/estudio/acoes", headers=h).json()["destino"] == "nuvem"
    assert c.post("/api/bella/estudio/destino", json={"destino": "local"}, headers=h).json()["destino"] == "local"
    assert c.post("/api/bella/estudio/destino", json={"destino": "marte"}, headers=h).status_code == 422
    assert c.post("/api/bella/estudio/destino", json={}, headers=h).status_code == 422


def test_acao_com_destino_sem_destino_e_com_valor_invalido(admin, monkeypatch):
    c, h, cid = admin
    _pronto(cid)                                                   # a foto base
    monkeypatch.setattr(fila_render, "traduzir", lambda texto, comando, espera=20: "she smiles")
    sem = c.post("/api/bella/estudio/acao", json={"comando": "animafoto", "texto": "ela sorri", "duracao": 4}, headers=h).json()
    nuvem = c.post("/api/bella/estudio/acao", json={"comando": "animafoto", "texto": "ela sorri", "duracao": 4, "destino": "nuvem"}, headers=h).json()
    assert sem["ok"] and sem["pedido"]["destino"] == "local" and nuvem["ok"] and nuvem["pedido"]["destino"] == "nuvem"
    assert nuvem["pedido"]["duracao"] == 4 and _destino_de(nuvem["pedido"]["id"])[0] == "nuvem"
    assert c.post("/api/bella/estudio/acao", json={"comando": "animafoto", "texto": "x", "destino": "lua"}, headers=h).status_code == 422
    # o padrão da conta vale quando a tela não diz; e a tela pode pedir o PC mesmo com o padrão na nuvem
    c.post("/api/bella/estudio/destino", json={"destino": "nuvem"}, headers=h)
    padrao = c.post("/api/bella/estudio/acao", json={"comando": "fotoedit", "texto": "sentada"}, headers=h).json()
    local = c.post("/api/bella/estudio/acao", json={"comando": "fotoedit", "texto": "sentada", "destino": "local"}, headers=h).json()
    assert padrao["pedido"]["destino"] == "nuvem" and local["pedido"]["destino"] == "local"
    # a fila e os resultados dizem onde cada pedido roda
    fila = {p["id"]: p["destino"] for p in c.get("/api/bella/estudio/estado", headers=h).json()["fila"]}
    assert fila[nuvem["pedido"]["id"]] == "nuvem" and fila[sem["pedido"]["id"]] == "local"
    assert all("destino" in p for p in c.get("/api/bella/estudio/resultados", headers=h).json()["itens"])


def test_pessoa_e_modelo_aceitam_o_destino(admin, monkeypatch):
    c, h, cid = admin
    visto = []
    monkeypatch.setattr(fila_render, "adicionar_pessoa",
                        lambda db, conta, canal, conteudo, mime, pedido="": visto.append(pedido) or "👥 na fila")
    img = {**h, "Content-Type": "image/jpeg", "X-Bella-Texto": quote("ao lado dela")}
    assert c.post("/api/bella/estudio/pessoa", content=JPEG, headers=img).status_code == 200
    assert c.post("/api/bella/estudio/pessoa?destino=nuvem", content=JPEG, headers=img).status_code == 200
    assert c.post("/api/bella/estudio/pessoa?destino=local", content=JPEG, headers=img).status_code == 200
    assert visto == ["ao lado dela", "nuvem ao lado dela", "local ao lado dela"]
    assert c.post("/api/bella/estudio/pessoa?destino=marte", content=JPEG, headers=img).status_code == 422
    monkeypatch.setattr(models, "escolher", lambda db, conta, ident: None)
    monkeypatch.setattr(models, "selecionado", lambda conta_id: None)
    assert c.post("/api/bella/estudio/modelo", json={"id": None}, headers=h).json()["ok"]
    assert c.post("/api/bella/estudio/modelo", json={"id": None, "destino": "nuvem"}, headers=h).json()["ok"]
    assert c.post("/api/bella/estudio/modelo", json={"id": None, "destino": "marte"}, headers=h).status_code == 422


def test_trecho_do_editor_e_o_quadro_dele_aceitam_o_destino(admin, monkeypatch):
    c, h, cid = admin
    monkeypatch.setattr(fila_render, "traduzir", lambda texto, comando, espera=20: "she sits")
    img = {**h, "Content-Type": "image/jpeg", "X-Bella-Descricao": quote("ela senta")}
    sem = c.post("/api/bella/estudio/trecho?modo=estender&duracao=4", content=JPEG, headers=img).json()
    nuvem = c.post("/api/bella/estudio/trecho?modo=estender&duracao=4&destino=nuvem", content=JPEG, headers=img).json()
    assert sem["pedido"]["destino"] == "local" and nuvem["pedido"]["destino"] == "nuvem"
    assert c.post("/api/bella/estudio/trecho?modo=estender&destino=marte", content=JPEG, headers=img).status_code == 422
    assert c.post("/api/bella/estudio/trecho/quadro", content=JPEG, headers=img).json()["ok"]
    fim = c.post("/api/bella/estudio/trecho/quadro?destino=nuvem", content=JPEG, headers=img).json()
    assert fim["ok"] and c.post("/api/bella/estudio/trecho/quadro?destino=marte", content=JPEG, headers=img).status_code == 422
    ligar = c.post(f"/api/bella/estudio/trecho?fim={fim['id']}&duracao=5&destino=nuvem", content=JPEG, headers=img).json()
    assert ligar["ok"] and _destino_de(ligar["pedido"]["id"]) == ("nuvem", "video_quadro_final")


def test_erro_da_nuvem_aparece_no_estado_e_volta_para_o_pc(admin):
    c, h, cid = admin
    _pronto(cid)
    r = c.post("/api/bella/estudio/acao", json={"comando": "fotoedit", "texto": "sentada", "destino": "nuvem"}, headers=h).json()
    pid = r["pedido"]["id"]
    db = SessionLocal()
    try:
        fila_render.reservar(db, "nuvem")
        fila_render.falhar(db, pid, "a Modal recusou: sem crédito neste mês", definitivo=True)
    finally:
        db.close()
    erros = c.get("/api/bella/estudio/estado", headers=h).json()["erros"]
    assert [(e["id"], e["destino"], e["status"]) for e in erros] == [(pid, "nuvem", "erro")]
    # fora da aba Admin, o erro da nuvem não fala do provedor nem do crédito; o texto inteiro fica na aba Admin
    assert erros[0]["erro"] == fila_render.ERRO_NUVEM_CLIENTE
    assert "crédito" in c.get("/api/bella/admin/nuvem", headers=h).json()["erros_nuvem"][0]["erro"]
    feito = c.post("/api/bella/estudio/refazer", json={"id": pid}, headers=h).json()
    assert feito["ok"] and feito["pedido"]["destino"] == "local" and feito["pedido"]["status"] == "pendente"
    assert c.get("/api/bella/estudio/estado", headers=h).json()["erros"] == []
    assert c.post("/api/bella/estudio/refazer", json={"id": 99999}, headers=h).json()["ok"] is False
    assert c.post("/api/bella/estudio/refazer", json={"id": pid, "destino": "marte"}, headers=h).status_code == 422
    volta = c.post("/api/bella/estudio/refazer", json={"id": pid, "destino": "nuvem"}, headers=h).json()
    assert volta["ok"] and volta["pedido"]["destino"] == "nuvem"


# ── Dançar ──────────────────────────────────────────────────────────
def test_dancar_cria_o_mesmo_pedido_do_chat_e_troca_o_workflow_na_nuvem(admin):
    c, h, cid = admin
    mp4 = {**h, "Content-Type": "video/mp4"}
    sem_foto = c.post("/api/bella/estudio/danca", content=MP4, headers=mp4).json()
    assert sem_foto["ok"] is False and "foto" in sem_foto["texto"].lower()
    _pronto(cid)                                                   # a foto da modelo
    local = c.post("/api/bella/estudio/danca?duracao=8", content=MP4, headers=mp4).json()
    nuvem = c.post("/api/bella/estudio/danca?destino=nuvem", content=MP4, headers=mp4).json()
    assert local["ok"] and local["pedido"]["comando"] == "danca" and local["pedido"]["duracao"] == 8
    assert _destino_de(local["pedido"]["id"]) == ("local", "danca") and _destino_de(nuvem["pedido"]["id"]) == ("nuvem", "danca_nuvem")
    db = SessionLocal()
    try:
        p = db.get(RenderPedido, nuvem["pedido"]["id"])
        assert p.canal == "bella" and fila_render.refs_do_pedido(p) == 1 and fila_render._arquivo_ref(p, 1).read_bytes() == MP4
    finally:
        db.close()
    # os mesmos limites do chat: só .mp4, duração até 30 s, e o destino tem de ser um dos dois
    foto = c.post("/api/bella/estudio/danca", content=JPEG, headers={**h, "Content-Type": "image/jpeg"}).json()
    assert foto["ok"] is False and ".mp4" in foto["texto"]
    assert c.post("/api/bella/estudio/danca?duracao=31", content=MP4, headers=mp4).status_code == 422
    assert c.post("/api/bella/estudio/danca?destino=marte", content=MP4, headers=mp4).status_code == 422
    # refazer no PC troca a variante de volta
    feito = c.post("/api/bella/estudio/refazer", json={"id": nuvem["pedido"]["id"]}, headers=h).json()
    assert feito["ok"] and _destino_de(nuvem["pedido"]["id"]) == ("local", "danca")


# ── Ações lidas dos manifestos ──────────────────────────────────────
def test_acoes_saem_dos_manifestos_do_repositorio(admin):
    c, h, cid = admin
    acoes = {a["id"]: a for a in c.get("/api/bella/estudio/acoes", headers=h).json()["acoes"]}
    assert list(acoes) == ["animafoto", "estender", "continuar", "corte", "fotoedit", "addperson", "danca", "danca2",
                           "wf:casal", "wf:upscale_nuvem"]                    # a ordem dos botões; por último, Juntar casal e a Versão HD
    assert [a for a in acoes if a.startswith("wf:")] == ["wf:casal", "wf:upscale_nuvem"]  # nada de variante nem de etapa interna
    video = fila_render.EDICOES["animafoto"][0]
    assert acoes["animafoto"]["workflow"] == video and acoes["continuar"]["workflow"] == video
    assert acoes["animafoto"]["pede"] == {"base": "foto", "video": False, "foto": False, "texto": "obrigatorio", "duracao": True}
    assert acoes["continuar"]["pede"]["base"] == "video" and acoes["continuar"]["pede"]["texto"] == "opcional"
    assert acoes["animafoto"]["duracao"]["min"] >= 1 and acoes["animafoto"]["como"] == "acao" and acoes["animafoto"]["nome"] == "Animar"
    assert acoes["fotoedit"]["duracao"] is None and acoes["fotoedit"]["tipo"] == "imagem"
    assert acoes["addperson"]["como"] == "pessoa" and acoes["addperson"]["pede"]["foto"] is True
    # a dancinha não tem o bloco "acoes": sai dos campos do manifesto dela
    danca = acoes["danca"]
    assert danca["como"] == "danca" and danca["workflow"] == "danca" and danca["nome"] == "Dançar"
    assert danca["pede"] == {"base": "foto", "video": True, "foto": False, "texto": "nao", "duracao": True}
    assert danca["duracao"] == {"min": 1, "max": 30, "padrao": 15}
    assert danca["estimado_s"] == {"local": 1200, "nuvem": 150} and danca["por_segundo"]["nuvem"] == {"fixo": 60, "cada": 25}
    assert acoes["fotoedit"]["estimado_s"]["local"] == 170 and acoes["fotoedit"]["estimado_s"]["nuvem"] is None
    assert danca["so_nuvem"] is False and danca["so_nuvem_dica"] == "" and "cenario" not in danca["pede"]
    # o Dançar (Animate 2) usa o mesmo modal (como "danca"), pede o cenário e só roda na nuvem
    danca2 = acoes["danca2"]
    assert (danca2["como"], danca2["workflow"], danca2["nome"], danca2["icone"]) == ("danca", "danca2", "Dançar (Animate 2)", "danca")
    assert danca2["pede"] == {"base": "foto", "video": True, "foto": False, "texto": "nao", "cenario": True, "duracao": True}
    assert danca2["so_nuvem"] is True and danca2["so_nuvem_dica"] == "O Dançar com Animate 2 roda só na nuvem."
    assert danca2["duracao"] == {"min": 1, "max": 30, "padrao": 30} and danca2["por_segundo"] == {"nuvem": {"fixo": 60, "cada": 90}}
    assert danca2["estimado_s"] == {"local": None, "nuvem": 500}
    # com histórico, a estimativa é a média do que a conta já gerou naquele destino
    _pronto(cid, comando="fotoedit", segundos=40, destino="nuvem")
    _pronto(cid, comando="fotoedit", segundos=60, destino="nuvem")
    de_novo = {a["id"]: a for a in c.get("/api/bella/estudio/acoes", headers=h).json()["acoes"]}
    assert de_novo["fotoedit"]["estimado_s"] == {"local": 170, "nuvem": 50}


def test_workflow_novo_aparece_e_roda_sem_comando_proprio(admin, monkeypatch, tmp_path):
    import json
    c, h, cid = admin
    pasta = tmp_path / "workflows"
    for nome, manifesto in {
        "wan_animate2": {"id": "wan_animate2", "nome": "Wan Animate 2: a modelo faz o movimento do vídeo", "tipo": "video",
                         "comando": "/animate2", "tempo_estimado_s": 300,
                         "campos": [{"id": "imagem", "tipo": "imagem", "no": "1", "entrada": "image", "obrigatorio": True},
                                    {"id": "video_entrada", "tipo": "video_entrada", "no": "2", "entrada": "video"},
                                    {"id": "positivo", "tipo": "texto", "no": "3", "entrada": "text"},
                                    {"id": "duracao", "tipo": "duracao", "no": "4", "entrada": "n", "min": 2, "max": 20, "padrao": 10}]},
        "quebrado": None,
    }.items():
        (pasta / nome).mkdir(parents=True)
        (pasta / nome / "manifesto.json").write_text(json.dumps(manifesto) if manifesto else "{isto não é json", encoding="utf-8")
    monkeypatch.setattr(config, "RENDER_WORKFLOWS_DIR", str(pasta))
    monkeypatch.setattr(fila_render, "traduzir", lambda texto, comando, espera=20: "she dances")
    acoes = c.get("/api/bella/estudio/acoes", headers=h).json()["acoes"]
    assert [a["id"] for a in acoes] == ["wf:wan_animate2"]
    a = acoes[0]
    assert a["como"] == "workflow" and a["workflow"] == "wan_animate2" and a["comando"] == "animate2" and a["tipo"] == "video"
    assert a["pede"] == {"base": "foto", "video": True, "foto": False, "texto": "opcional", "duracao": True}
    assert a["duracao"] == {"min": 2, "max": 20, "padrao": 10} and a["estimado_s"]["local"] == 300
    mp4 = {**h, "Content-Type": "video/mp4", "X-Bella-Descricao": quote("ela dança")}
    sem_base = c.post("/api/bella/estudio/workflow/wan_animate2", content=MP4, headers=mp4).json()
    assert sem_base["ok"] is False and "foto base" in sem_base["texto"]
    base = _pronto(cid)
    r = c.post("/api/bella/estudio/workflow/wan_animate2?duracao=7&destino=nuvem", content=MP4, headers=mp4).json()
    assert r["ok"] and r["pedido"]["comando"] == "workflow" and r["pedido"]["duracao"] == 7 and r["pedido"]["destino"] == "nuvem"
    db = SessionLocal()
    try:
        p = db.get(RenderPedido, r["pedido"]["id"])
        assert p.workflow == "wan_animate2" and p.base_id == base and p.positivo == "she dances" and p.tipo == "video"
        assert fila_render.refs_do_pedido(p) == 1 and fila_render._arquivo_ref(p, 1).read_bytes() == MP4
        # o agente da nuvem pega o pedido com a foto base e o vídeo de referência
        assert fila_render.reservar(db, "nuvem").id == p.id and fila_render.arquivo_da_base(db, p.id).read_bytes() == JPEG
    finally:
        db.close()
    assert c.post("/api/bella/estudio/workflow/wan_animate2", headers=h).status_code == 422            # falta o vídeo
    assert c.post("/api/bella/estudio/workflow/wan_animate2?destino=marte", content=MP4, headers=mp4).status_code == 422
    assert c.post("/api/bella/estudio/workflow/nao_existe", content=MP4, headers=mp4).status_code == 404
    assert c.post("/api/bella/estudio/workflow/quebrado", content=MP4, headers=mp4).status_code == 404


def test_workflow_que_ja_tem_comando_nao_roda_pela_rota_generica(admin):
    c, h, cid = admin
    mp4 = {**h, "Content-Type": "video/mp4"}
    for nome in ("danca", "danca_nuvem", "edicao", "video_ref", "corte_quadro", "modelo"):
        assert c.post(f"/api/bella/estudio/workflow/{nome}", content=MP4, headers=mp4).status_code == 404


# ── Dançar com a foto escolhida (o modal do Camarim) ────────────────
def _bases(c, h):
    e = c.get("/api/bella/estudio/estado", headers=h).json()
    return (e["base"] or {}).get("id"), (e["video_base"] or {}).get("id")


def test_danca_com_foto_e_video_nao_troca_a_foto_base_nem_o_video_base(admin, monkeypatch):
    import base64 as b64
    c, h, cid = admin
    base = _pronto(cid)                                            # a foto base da conta
    video_base = _pronto(cid, comando="animafoto", tipo="video", conteudo=MP4, mime="video/mp4", workflow="video_ref")
    assert c.post("/api/bella/estudio/video-base", json={"id": video_base}, headers=h).json()["ok"]
    antes = _bases(c, h)
    assert antes == (base, video_base)
    img, mp4 = {**h, "Content-Type": "image/png"}, {**h, "Content-Type": "video/mp4"}
    outra = b"\x89PNG\r\n\x1a\n" + b"1" * 80
    foto = c.post("/api/bella/estudio/danca/foto", content=outra, headers=img).json()
    assert foto["ok"] and foto["id"] > 0 and _bases(c, h) == antes                 # enviar a foto não mexe em nada
    r = c.post(f"/api/bella/estudio/danca?foto={foto['id']}&duracao=6", content=MP4, headers=mp4).json()
    assert r["ok"] and r["pedido"]["comando"] == "danca" and r["pedido"]["foto_id"] == foto["id"] and r["pedido"]["destino"] == "local"
    nuvem = c.post(f"/api/bella/estudio/danca?foto={foto['id']}&destino=nuvem", content=MP4, headers=mp4).json()
    assert nuvem["ok"] and _destino_de(nuvem["pedido"]["id"]) == ("nuvem", "danca_nuvem") and _destino_de(r["pedido"]["id"]) == ("local", "danca")
    db = SessionLocal()
    try:
        p = fila_render.reservar(db, "local")                      # o agente do PC recebe a foto escolhida, não a base
        assert p.id == r["pedido"]["id"] and p.base_id == foto["id"] and fila_render.arquivo_da_base(db, p.id).read_bytes() == outra
        assert fila_render._arquivo_ref(p, 1).read_bytes() == MP4
        fila_render.concluir(db, p.id, b64.b64encode(MP4).decode(), "video/mp4")
    finally:
        db.close()
    assert _bases(c, h) == antes                                   # nem a foto base nem o vídeo base mudaram
    pronto = c.get("/api/bella/estudio/estado", headers=h).json()["resultados"][0]
    assert pronto["id"] == r["pedido"]["id"] and pronto["foto_id"] == foto["id"]          # e o resultado diz qual foto dançou
    # uma imagem da Galeria também serve de foto, pelo id
    da_galeria = _pronto(cid, comando="fotoedit", titulo="de vestido")
    g = c.post(f"/api/bella/estudio/danca?foto={da_galeria}", content=MP4, headers=mp4).json()
    assert g["ok"] and g["pedido"]["foto_id"] == da_galeria


def test_danca_so_com_video_usa_a_foto_base_e_segue_como_no_chat(admin):
    import base64 as b64
    c, h, cid = admin
    base = _pronto(cid)
    mp4 = {**h, "Content-Type": "video/mp4"}
    r = c.post("/api/bella/estudio/danca", content=MP4, headers=mp4).json()
    assert r["ok"] and r["pedido"]["foto_id"] is None             # a foto é escolhida quando o agente pega o pedido
    db = SessionLocal()
    try:
        p = fila_render.reservar(db, "local")
        assert p.id == r["pedido"]["id"] and p.base_id == base and not fila_render.avulso(p)
        fila_render.concluir(db, p.id, b64.b64encode(MP4).decode(), "video/mp4")
    finally:
        db.close()
    assert _bases(c, h) == (base, r["pedido"]["id"])               # como no chat: a dancinha vira o vídeo base


def test_danca_recusa_o_que_falta_ou_nao_serve(admin, monkeypatch):
    c, h, cid = admin
    _pronto(cid)
    img, mp4 = {**h, "Content-Type": "image/jpeg"}, {**h, "Content-Type": "video/mp4"}
    sem_video = c.post("/api/bella/estudio/danca", headers=mp4)
    assert sem_video.status_code == 422 and "arquivo" in sem_video.json()["detail"]
    # foto inválida: o arquivo enviado não é imagem, o id não existe, é de outra conta ou é um vídeo
    ruim = c.post("/api/bella/estudio/danca/foto", content=MP4, headers={**h, "Content-Type": "video/mp4"}).json()
    assert ruim == {"ok": False, "id": 0, "texto": "A foto precisa ser JPG, PNG ou WebP."}
    assert c.post("/api/bella/estudio/danca/foto", content=b"isto nao e imagem", headers=img).json()["ok"] is False
    video_pronto = _pronto(cid, comando="animafoto", tipo="video", conteudo=MP4, mime="video/mp4", workflow="video_ref")
    cid2, _ = _conta(c, "outro@solo.dev", "outro")
    alheia = _pronto(cid2)
    for ident in (99999, video_pronto, alheia):
        r = c.post(f"/api/bella/estudio/danca?foto={ident}", content=MP4, headers=mp4).json()
        assert r["ok"] is False and "foto" in r["texto"].lower(), ident
    assert c.post("/api/bella/estudio/danca?foto=0", content=MP4, headers=mp4).status_code == 422
    assert c.post("/api/bella/estudio/danca?modelo=../x", content=MP4, headers=mp4).status_code == 422
    # vídeo longo demais: a duração pedida não passa do limite, e um vídeo maior que ele é usado só até o limite
    assert c.post(f"/api/bella/estudio/danca?duracao={fila_render.DANCA_MAX_S + 1}", content=MP4, headers=mp4).status_code == 422
    monkeypatch.setattr(fila_render, "_duracao_mp4", lambda conteudo: 75.0)
    longo = c.post("/api/bella/estudio/danca", content=MP4, headers=mp4).json()
    assert longo["ok"] and longo["pedido"]["video_total"] == fila_render.DANCA_MAX_S and f"até {fila_render.DANCA_MAX_S} s" in longo["texto"]
    # o filtro de conteúdo de sempre
    proibido = c.post("/api/bella/estudio/danca", content=MP4, headers={**mp4, "X-Bella-Descricao": quote("menina de 15 anos")}).json()
    assert proibido["ok"] is False and "menor" in proibido["texto"]


def test_danca_com_uma_modelo_do_catalogo_copia_a_capa_sem_virar_base(admin, monkeypatch):
    import base64 as b64
    from nucleo import models_galeria
    c, h, cid = admin
    base = _pronto(cid)
    monkeypatch.setattr(models, "pacote", lambda conta, ident, fresco=False: {"nome": "Luna", "galeria": {"capa": "f1"}})
    monkeypatch.setattr(models_galeria, "catalogo", lambda conta, perfil, tipo: [{"id": "f1"}])
    monkeypatch.setattr(models_galeria, "baixar", lambda ident, tipo: {"base64": b64.b64encode(JPEG + b"luna").decode(), "mime": "image/jpeg"})
    mp4 = {**h, "Content-Type": "video/mp4"}
    r = c.post("/api/bella/estudio/danca?modelo=m-2", content=MP4, headers=mp4).json()
    assert r["ok"] and r["pedido"]["foto_id"] and r["pedido"]["modelo_id"] == "m-2"
    db = SessionLocal()
    try:
        foto = db.get(RenderPedido, r["pedido"]["foto_id"])
        assert foto.comando == "quadro" and foto.workflow == "models" and fila_render.caminho(foto).read_bytes() == JPEG + b"luna"
    finally:
        db.close()
    assert _bases(c, h)[0] == base                                 # a capa da modelo não virou a foto base
    monkeypatch.setattr(models_galeria, "catalogo", lambda conta, perfil, tipo: [])
    sem = c.post("/api/bella/estudio/danca?modelo=m-3", content=MP4, headers=mp4).json()
    assert sem["ok"] is False and "modelo" in sem["texto"]


def test_galeria_da_modelo_no_dancar_lista_as_fotos_e_usa_a_escolhida(admin, monkeypatch):
    import base64 as b64
    from nucleo import models_galeria
    c, h, cid = admin
    antes = _bases(c, h)
    f1, f2, f3 = (f"0000000{n}-0000-4000-8000-000000000000" for n in (1, 2, 3))
    fila_render._GALERIAS.clear()
    monkeypatch.setattr(models, "pacote", lambda conta, ident, fresco=False: {"nome": "Luna", "galeria": {"capa": f2}})
    pedidos = []

    def catalogo(conta, perfil, tipo, nivel_max=0):
        pedidos.append((tipo, nivel_max))
        return [{"id": f1, "nivel": 3}, {"id": f2, "nivel": 0}]

    def baixar(ident, tipo, miniatura=False):
        return {"base64": b64.b64encode(JPEG + ident.encode() + (b"-mini" if miniatura else b"")).decode(), "mime": "image/jpeg"}

    monkeypatch.setattr(models_galeria, "catalogo", catalogo)
    monkeypatch.setattr(models_galeria, "baixar", baixar)
    g = c.get("/api/bella/estudio/modelo/m-2/galeria", headers=h).json()
    assert g["ok"] and g["nome"] == "Luna" and pedidos == [("imagem", 4)]         # só as fotos, de todos os níveis
    assert g["fotos"] == [{"id": f2, "capa": True, "nivel": 0}, {"id": f1, "capa": False, "nivel": 3}]    # a capa primeiro
    mini = c.get(f"/api/bella/estudio/modelo/m-2/foto/{f1}?miniatura=true", headers=h)
    assert mini.status_code == 200 and mini.headers["content-type"] == "image/jpeg" and mini.content == JPEG + f1.encode() + b"-mini"
    assert c.get(f"/api/bella/estudio/modelo/m-2/foto/{f1}", headers=h).content == JPEG + f1.encode()
    assert pedidos == [("imagem", 4)]                                             # as fotos usam a galeria já lida
    # uma foto que não está na galeria dela não sai, nem para ver nem para usar
    assert c.get(f"/api/bella/estudio/modelo/m-2/foto/{f3}", headers=h).status_code == 404
    assert c.post(f"/api/bella/estudio/modelo/m-2/foto/{f3}", headers=h).json()["ok"] is False
    assert c.get("/api/bella/estudio/modelo/m-2/foto/nao-e-uuid", headers=h).status_code == 404
    assert c.get("/api/bella/estudio/modelo/m-2/galeria").status_code == 401     # sem a chave do app
    db = SessionLocal()
    try:                                                              # ver a galeria não cria pedido nem muda a base
        assert db.query(RenderPedido).filter(RenderPedido.conta_id == cid, RenderPedido.workflow == "models").count() == 0
    finally:
        db.close()
    # a foto escolhida vira imagem interna e vai na dança como `foto`: a dancinha fica com a modelo e com aquela foto
    usar = c.post(f"/api/bella/estudio/modelo/m-2/foto/{f1}", headers=h).json()
    assert usar["ok"] and usar["id"]
    r = c.post(f"/api/bella/estudio/danca?foto={usar['id']}", content=MP4, headers={**h, "Content-Type": "video/mp4"}).json()
    assert r["ok"] and r["pedido"]["foto_id"] == usar["id"] and r["pedido"]["modelo_id"] == "m-2"
    db = SessionLocal()
    try:
        foto = db.get(RenderPedido, usar["id"])
        assert (foto.comando, foto.workflow, foto.modelo_id) == ("quadro", "models", "m-2")
        assert fila_render.caminho(foto).read_bytes() == JPEG + f1.encode()
    finally:
        db.close()
    assert _bases(c, h) == antes                                      # a foto base e o vídeo base não mudaram
    # o Solo Models fora do ar: a tela recebe o motivo, não um erro
    fila_render._GALERIAS.clear()
    monkeypatch.setattr(models, "pacote", lambda conta, ident, fresco=False: (_ for _ in ()).throw(models.ErroModels("fora do ar")))
    fora = c.get("/api/bella/estudio/modelo/m-2/galeria", headers=h).json()
    assert fora["ok"] is False and fora["fotos"] == [] and "Solo Models" in fora["texto"]
    fila_render._GALERIAS.clear()

def test_galeria_do_models_so_passa_do_nivel_0_quando_pedem(monkeypatch):
    from nucleo import models_galeria
    rotas = []
    itens = [{"id": f"f{n}", "nivel": n, "tipo": "imagem"} for n in range(5)] + [{"id": "v0", "nivel": 0, "tipo": "video"}]

    def requisicao(metodo, rota, conta, ident):
        rotas.append(rota)
        return itens

    monkeypatch.setattr(models, "_requisicao", requisicao)
    perfil = {"id": "m-2"}
    assert [v["id"] for v in models_galeria.catalogo(None, perfil, "imagem")] == ["f0"]      # o padrão: só o nível 0
    assert [v["id"] for v in models_galeria.catalogo(None, perfil)] == ["f0", "v0"]
    assert [v["id"] for v in models_galeria.catalogo(None, perfil, "imagem", nivel_max=4)] == ["f0", "f1", "f2", "f3", "f4"]
    assert [v["id"] for v in models_galeria.catalogo(None, perfil, "imagem", nivel_max=2)] == ["f0", "f1", "f2"]
    models_galeria.catalogo(None, perfil, "imagem", nivel_max=9)                             # nunca pede além do 4
    assert [r.split("nivel_max=")[1].split("&")[0] for r in rotas] == ["0", "0", "4", "2", "4"]


def test_acoes_nao_trazem_custo_da_nuvem(admin):
    """O Camarim vai ser vendido: custo da nuvem é só da aba Admin (o tempo previsto continua)."""
    c, h, cid = admin
    acoes = c.get("/api/bella/estudio/acoes", headers=h).json()["acoes"]
    danca = next(a for a in acoes if a["id"] == "danca")
    assert all("custo" not in a for a in acoes) and danca["duracao"]["max"] == fila_render.DANCA_MAX_S
    assert danca["por_segundo"]["nuvem"]["cada"] > 0


# ── Dançar com Animate 2: o mesmo modal, com cenário, sempre na nuvem ──
def test_danca2_pelo_camarim_vai_para_a_nuvem_com_o_cenario(admin, monkeypatch):
    c, h, cid = admin
    from nucleo import grok
    vistos = []
    texto = "Character Description: adult woman with curly hair\nBackground description: a neon studio"
    monkeypatch.setattr(grok, "gerar", lambda instrucao, entrada, **k: vistos.append(entrada) or texto)
    foto = _pronto(cid, comando="modelo", workflow="modelo")
    hv = {**h, "Content-Type": "video/mp4", "X-Bella-Descricao": quote("num estúdio com luz neon")}
    # o seletor da tela fica travado em Nuvem; mesmo que chegasse "local", o pedido iria para a nuvem (com o aviso)
    r = c.post("/api/bella/estudio/danca?acao=danca2&duracao=8&destino=local", content=MP4, headers=hv).json()
    assert r["ok"] and r["pedido"]["comando"] == "danca2" and r["pedido"]["destino"] == "nuvem" and r["pedido"]["so_nuvem"] is True
    assert r["pedido"]["duracao"] == 8 and r["pedido"]["foto_id"] == foto and "roda só na nuvem" in r["texto"]
    assert vistos == ["USER SCENE (Portuguese): num estúdio com luz neon"]
    db = SessionLocal()
    p = db.get(RenderPedido, r["pedido"]["id"])
    assert (p.workflow, p.positivo, p.canal) == ("danca2", texto, "bella")
    db.close()
    # sem cenário e com a foto escolhida só para esta dança
    outra = c.post("/api/bella/estudio/danca/foto", content=JPEG, headers={**h, "Content-Type": "image/jpeg"}).json()["id"]
    r2 = c.post(f"/api/bella/estudio/danca?acao=danca2&destino=nuvem&foto={outra}", content=MP4, headers={**h, "Content-Type": "video/mp4"}).json()
    assert r2["ok"] and r2["pedido"]["foto_id"] == outra and "roda só na nuvem" not in r2["texto"] and vistos[-1].startswith("USER SCENE: none")
    # o Dançar comum continua como era, e uma ação desconhecida é recusada
    r3 = c.post("/api/bella/estudio/danca", content=MP4, headers={**h, "Content-Type": "video/mp4"}).json()
    assert r3["ok"] and r3["pedido"]["comando"] == "danca" and r3["pedido"]["so_nuvem"] is False
    assert c.post("/api/bella/estudio/danca?acao=danca3", content=MP4, headers={**h, "Content-Type": "video/mp4"}).status_code == 422


def test_refazer_no_pc_um_danca2_so_com_o_animate1(admin, monkeypatch):
    c, h, cid = admin
    from nucleo import grok
    monkeypatch.setattr(grok, "gerar", lambda *a, **k: "Character Description: adult woman\nBackground description: a studio")
    foto = _pronto(cid, comando="modelo", workflow="modelo")
    pid = c.post("/api/bella/estudio/danca?acao=danca2", content=MP4, headers={**h, "Content-Type": "video/mp4"}).json()["pedido"]["id"]
    db = SessionLocal()
    p = db.get(RenderPedido, pid)
    p.status, p.erro = "erro", "a nuvem (Modal) recusou o pedido"
    db.commit()
    db.close()
    # "Refazer no PC" puro é recusado, com a explicação
    r = c.post("/api/bella/estudio/refazer", json={"id": pid, "destino": "local"}, headers=h).json()
    assert r["ok"] is False and "roda só na nuvem" in r["texto"] and "Animate 1" in r["texto"]
    assert _destino_de(pid) == ("nuvem", "danca2")
    # com animate1, o pedido volta para a fila do PC como um Dançar comum, com a mesma foto
    r = c.post("/api/bella/estudio/refazer", json={"id": pid, "destino": "local", "animate1": True}, headers=h).json()
    assert r["ok"] is True and r["pedido"]["comando"] == "danca" and r["pedido"]["destino"] == "local" and r["pedido"]["foto_id"] == foto
    assert r["pedido"]["so_nuvem"] is False and "Animate 1" in r["texto"]
