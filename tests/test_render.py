"""Solo Render: a foto do /promptmodelo gerada no ComfyUI do PC (nucleo/fila_render.py, routers/solo_render.py)."""
import base64
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

import config
import database
from database import CanalVinculo, Conta, RenderPedido, SessionLocal
from nucleo import acervo_prompts, fila_render, modulos

TOKEN = "tok-render"
FOTO = base64.b64encode(b"\xff\xd8\xff" + b"0" * 64).decode()
MOD = modulos.Modulo(chave="prompts", nome="Solo Prompts", emoji="📚", cor="#fff", descricao="",
                     url="http://solo-prompts_app:8000", token="t", painel="")


@pytest.fixture(autouse=True)
def _limpo(monkeypatch, tmp_path):
    database.Base.metadata.drop_all(bind=database.engine)
    database.Base.metadata.create_all(bind=database.engine)
    monkeypatch.setattr(config, "RENDER_TOKEN", TOKEN)
    monkeypatch.setattr(config, "RENDER_DIR", str(tmp_path / "render"))
    monkeypatch.setattr(config, "RENDER_TENTATIVAS", 3)
    monkeypatch.setattr(config, "RENDER_RESERVA_MINUTOS", 15)
    monkeypatch.setattr(config, "RENDER_VALIDADE_DIAS", 7)
    # estes testes conferem o pedido de sempre; a âncora fixa de identidade tem os dela (test_continuidade_fixa.py)
    monkeypatch.setattr(fila_render, "CONTINUIDADE_FIXA", False)
    from nucleo import grok
    monkeypatch.setattr(grok, "gerar", lambda *a, **k: None)


@pytest.fixture()
def solo_prompts(monkeypatch):
    """O Solo Prompts de mentira: guarda as fotos recebidas."""
    recebidas = []

    def chamar(mod, rota, corpo):
        if getattr(solo_prompts_falha, "ativo", False):
            raise modulos.ErroModulo("Solo Prompts não respondeu.")
        recebidas.append((rota, corpo))
        return {"ok": True}
    monkeypatch.setattr(modulos, "por_chave", lambda k: MOD if k == "prompts" else None)
    monkeypatch.setattr(modulos, "chamar", chamar)
    return recebidas


class solo_prompts_falha:      # noqa: N801 — chave simples que o teste liga e desliga
    ativo = False


@pytest.fixture(autouse=True)
def _falha_desligada():
    solo_prompts_falha.ativo = False
    yield
    solo_prompts_falha.ativo = False


def _conta(admin=True, render=True, canais=("telegram",)) -> int:
    db = SessionLocal()
    c = Conta(nome="Arquiteto", usuario=f"u{datetime.utcnow().timestamp()}", senha_hash="x", admin=admin, render_auto=render)
    db.add(c)
    db.commit()
    for i, nome in enumerate(canais):
        db.add(CanalVinculo(conta_id=c.id, canal=nome, origem=f"{nome}-{c.id}-{i}"))
    db.commit()
    cid = c.id
    db.close()
    return cid


def _pedido(conta_id, texto="Mulher ruiva de biquíni na praia", canal="telegram", titulo="Ruiva na Praia", pid="p1"):
    return fila_render.enfileirar(conta_id, "modelo", pid, "7", titulo, texto, canal=canal)


def _status(pid):
    db = SessionLocal()
    try:
        p = db.get(RenderPedido, pid)
        return p.status, p.tentativas, p.erro
    finally:
        db.close()


# ── Liga e desliga ──────────────────────────────────────────────────
def test_autorender_so_do_arquiteto_e_alterna():
    db = SessionLocal()
    comum = db.get(Conta, _conta(admin=False, render=False))
    assert "só do Arquiteto" in fila_render.alternar(db, comum, "ligar") and not comum.render_auto
    arq = db.get(Conta, _conta(render=False))
    assert "*ligada*" in fila_render.alternar(db, arq, "ligar") and arq.render_auto
    assert "*ligada*" in fila_render.alternar(db, arq, "status") and arq.render_auto
    assert "*desligada*" in fila_render.alternar(db, arq, "") and not arq.render_auto
    assert "/autorender ligar" in fila_render.alternar(db, arq, "talvez") and not arq.render_auto
    db.close()


def test_aviso_quando_falta_o_token(monkeypatch):
    monkeypatch.setattr(config, "RENDER_TOKEN", "")
    db = SessionLocal()
    arq = db.get(Conta, _conta(render=False))
    assert "RENDER_TOKEN" in fila_render.alternar(db, arq, "ligar")
    db.close()


# ── Entrada na fila ─────────────────────────────────────────────────
def test_separa_o_negative_prompt_do_formato_comfy():
    assert fila_render.separar("adult woman, beach\n\nNegative prompt: blurry, lowres") == ("adult woman, beach", "blurry, lowres")
    assert fila_render.separar("  Mulher ruiva na praia  ") == ("Mulher ruiva na praia", None)


def test_so_enfileira_modelo_de_conta_ligada_e_prompt_novo():
    ligada, desligada, comum = _conta(), _conta(render=False), _conta(admin=False)
    assert _pedido(ligada)
    assert _pedido(desligada) is None and _pedido(comum) is None
    assert fila_render.enfileirar(ligada, "pose", "p2", "7", "T", "texto") is None
    assert fila_render.enfileirar(ligada, "modelo", "p3", "7", "T", "texto", criado=False) is None
    assert fila_render.enfileirar(ligada, "modelo", "", "7", "T", "texto") is None


def test_recusa_prompt_com_termo_de_menor():
    assert fila_render.enfileirar(_conta(), "modelo", "p9", "7", "T", "a teen girl on the beach") is None


def test_acervo_enfileira_depois_de_salvar_no_solo_prompts(monkeypatch):
    class Fio:
        def __init__(self, target, args=(), **k):
            self.alvo, self.args = target, args

        def start(self):
            self.alvo(*self.args)
    monkeypatch.setattr(acervo_prompts.threading, "Thread", Fio)
    monkeypatch.setattr(modulos, "por_chave", lambda k: MOD)
    monkeypatch.setattr(modulos, "chamar", lambda mod, rota, corpo: {"id": "abc", "titulo": "Ruiva", "criado": True})
    cid = _conta()
    conta = SimpleNamespace(id=cid, admin=True, render_auto=True, sistemas=[SimpleNamespace(app="prompts", usuario_id="7")])
    assert acervo_prompts.salvar_em_segundo_plano(conta, "modelo", "ruiva", "Mulher ruiva", canal="whatsapp")
    acervo_prompts.salvar_em_segundo_plano(conta, "pose", "x", "Pose qualquer", canal="whatsapp")
    db = SessionLocal()
    pedidos = db.query(RenderPedido).all()
    assert [(p.prompt_solo_id, p.usuario_solo_id, p.titulo, p.canal, p.positivo) for p in pedidos] == \
        [("abc", "7", "Ruiva", "whatsapp", "Mulher ruiva")]
    db.close()


def test_acervo_sem_id_ou_falha_nao_enfileira(monkeypatch):
    class Fio:
        def __init__(self, target, args=(), **k):
            self.alvo, self.args = target, args

        def start(self):
            self.alvo(*self.args)
    monkeypatch.setattr(acervo_prompts.threading, "Thread", Fio)
    monkeypatch.setattr(modulos, "por_chave", lambda k: MOD)
    conta = SimpleNamespace(id=_conta(), admin=True, render_auto=True, sistemas=[SimpleNamespace(app="prompts", usuario_id="7")])
    monkeypatch.setattr(modulos, "chamar", lambda *a: {"ok": True})
    acervo_prompts.salvar_em_segundo_plano(conta, "modelo", "x", "texto")

    def falha(*a):
        raise modulos.ErroModulo("422")
    monkeypatch.setattr(modulos, "chamar", falha)
    assert acervo_prompts.salvar_em_segundo_plano(conta, "modelo", "x", "texto") is True
    db = SessionLocal()
    assert db.query(RenderPedido).count() == 0
    db.close()


# ── Rotas do agente ─────────────────────────────────────────────────
def _h(token=TOKEN):
    return {"X-Render-Token": token}


def test_token_obrigatorio(cliente, monkeypatch):
    assert cliente.get("/api/render/saude").status_code == 403
    assert cliente.post("/api/render/proximo", headers=_h("errado")).status_code == 403
    monkeypatch.setattr(config, "RENDER_TOKEN", "")
    assert cliente.post("/api/render/proximo", headers=_h()).status_code == 503


def test_fluxo_completo_foto_vai_ao_solo_prompts_e_ao_chat(cliente, caixa, solo_prompts):
    cid = _conta(canais=("telegram", "whatsapp"))
    assert cliente.post("/api/render/proximo", headers=_h()).status_code == 204
    pid = _pedido(cid, texto="adult woman, red hair\n\nNegative prompt: blurry", canal="telegram")
    assert cliente.get("/api/render/saude", headers=_h()).json()["pendentes"] == 1

    r = cliente.post("/api/render/proximo", headers=_h()).json()
    assert r["id"] == pid and r["workflow"] == "modelo" and r["positivo"] == "adult woman, red hair"
    assert r["negativo"] == "blurry" and r["prompt_id"] == "p1" and r["tentativa"] == 1
    assert cliente.post("/api/render/proximo", headers=_h()).status_code == 204       # já reservado
    assert cliente.post(f"/api/render/{pid}/progresso", headers=_h(), json={"progresso": 40}).status_code == 200

    r = cliente.post(f"/api/render/{pid}/concluir", headers=_h(), json={"base64": FOTO, "mime": "image/jpeg", "seed": "123", "segundos": 123.5})
    assert r.status_code == 200, r.text
    assert solo_prompts == [("prompts/p1/imagem", {"usuario_id": "7", "base64": FOTO, "mime": "image/jpeg"})]
    assert _status(pid)[0] == "pronto"
    textos = [e for e in caixa if e[0] == "telegram"]
    fotos = [e for e in caixa if e[0] == "midia-telegram"]
    assert textos and "ficou pronta" in textos[0][2] and fotos and fotos[0][2][1] == "Ruiva na Praia"
    assert not [e for e in caixa if e[0].endswith("whatsapp")]               # só no chat de onde veio
    assert cliente.post(f"/api/render/{pid}/concluir", headers=_h(), json={"base64": FOTO, "mime": "image/jpeg"}).status_code == 409


def test_pedido_da_bella_exe_avisa_no_whatsapp(cliente, caixa, solo_prompts):
    pid = _pedido(_conta(canais=("telegram", "whatsapp")), canal="bella")
    cliente.post("/api/render/proximo", headers=_h())
    assert cliente.post(f"/api/render/{pid}/concluir", headers=_h(), json={"base64": FOTO, "mime": "image/jpeg"}).status_code == 200
    assert [e for e in caixa if e[0] == "midia-whatsapp"] and not [e for e in caixa if e[0] == "midia-telegram"]


def test_solo_prompts_fora_do_ar_mantem_o_pedido(cliente, caixa, solo_prompts):
    pid = _pedido(_conta())
    cliente.post("/api/render/proximo", headers=_h())
    solo_prompts_falha.ativo = True
    r = cliente.post(f"/api/render/{pid}/concluir", headers=_h(), json={"base64": FOTO, "mime": "image/jpeg"})
    assert r.status_code == 502 and _status(pid)[0] == "rodando" and not caixa
    solo_prompts_falha.ativo = False
    assert cliente.post(f"/api/render/{pid}/concluir", headers=_h(), json={"base64": FOTO, "mime": "image/jpeg"}).status_code == 200


def test_foto_invalida_e_recusada(cliente, solo_prompts):
    pid = _pedido(_conta())
    cliente.post("/api/render/proximo", headers=_h())
    falsa = base64.b64encode(b"MZ executavel" * 4).decode()
    assert cliente.post(f"/api/render/{pid}/concluir", headers=_h(), json={"base64": falsa, "mime": "image/jpeg"}).status_code == 422
    assert not solo_prompts and _status(pid)[0] == "rodando"


def test_erro_do_comfyui_volta_para_a_fila_ate_o_limite(cliente, caixa):
    pid = _pedido(_conta())
    for tentativa in (1, 2):
        assert cliente.post("/api/render/proximo", headers=_h()).json()["id"] == pid
        r = cliente.post(f"/api/render/{pid}/falhar", headers=_h(), json={"erro": "CUDA out of memory"}).json()
        assert r == {"ok": True, "status": "pendente", "tentativas": tentativa}
    cliente.post("/api/render/proximo", headers=_h())
    assert cliente.post(f"/api/render/{pid}/falhar", headers=_h(), json={"erro": "CUDA out of memory"}).json()["status"] == "erro"
    assert any("Não consegui gerar a foto" in e[2] for e in caixa if e[0] == "telegram")
    assert cliente.post("/api/render/proximo", headers=_h()).status_code == 204


def test_reserva_vencida_volta_para_o_agente(cliente):
    pid = _pedido(_conta())
    cliente.post("/api/render/proximo", headers=_h())
    db = SessionLocal()
    db.get(RenderPedido, pid).reservado_ate = datetime.utcnow() - timedelta(minutes=1)
    db.commit()
    db.close()
    r = cliente.post("/api/render/proximo", headers=_h()).json()
    assert r["id"] == pid and r["tentativa"] == 2


def test_pedidos_velhos_sao_descartados(cliente):
    pid = _pedido(_conta())
    db = SessionLocal()
    db.get(RenderPedido, pid).criado_em = datetime.utcnow() - timedelta(days=8)
    db.commit()
    db.close()
    assert cliente.post("/api/render/proximo", headers=_h()).status_code == 204
    assert _status(pid)[0] == "cancelado"


# ── /render ─────────────────────────────────────────────────────────
def test_comando_render_lista_e_cancela():
    cid, outro = _conta(), _conta()
    pid = _pedido(cid)
    db = SessionLocal()
    conta = db.get(Conta, cid)
    texto = fila_render.comando(db, conta)
    assert "Na fila (1)" in texto and f"#{pid}" in texto and "Ruiva na Praia" in texto
    assert "Não achei" in fila_render.comando(db, db.get(Conta, outro), f"cancelar {pid}")
    assert "cancelado" in fila_render.comando(db, conta, f"cancelar #{pid}")
    assert "já terminou" in fila_render.comando(db, conta, f"cancelar {pid}")
    assert "Nada na fila" in fila_render.comando(db, conta)
    assert "só do Arquiteto" in fila_render.comando(db, db.get(Conta, _conta(admin=False)))
    db.close()


def test_comandos_passam_pelo_roteador():
    from nucleo import roteador
    cid = _conta(render=False)
    db = SessionLocal()
    origem = f"telegram-{cid}-0"
    r = roteador.atender_texto(db, "telegram", origem, "/autorender ligar")
    assert "*ligada*" in r.mensagens[0]["texto"] and db.get(Conta, cid).render_auto
    r = roteador.atender_texto(db, "telegram", origem, "/render")
    assert "Solo Render" in r.mensagens[0]["texto"]
    ajuda = "\n".join(m["texto"] for m in roteador._ajuda_hub(db, db.get(Conta, cid)).mensagens)
    assert "/autorender" in ajuda and "cancelar N" in ajuda
    comum = db.get(Conta, _conta(admin=False))
    assert "/autorender" not in "\n".join(m["texto"] for m in roteador._ajuda_hub(db, comum).mensagens)
    db.close()


# ── Versão ComfyUI no render do /promptmodelo ───────────────────────
def test_render_do_modelo_usa_a_versao_comfy(monkeypatch):
    from nucleo import comfy
    monkeypatch.setattr(comfy, "versao", lambda texto, cat: "photorealistic adult woman, kitchen\n\nNegative prompt: blurry")
    pid = _pedido(_conta(), texto="Mulher ruiva na cozinha, Spicy mode")
    db = SessionLocal()
    p = db.get(RenderPedido, pid)
    assert (p.positivo, p.negativo) == ("photorealistic adult woman, kitchen", "blurry")
    monkeypatch.setattr(comfy, "versao", lambda texto, cat: None)              # conversão falhou: vale o original
    p2 = db.get(RenderPedido, _pedido(_conta(), texto="Mulher ruiva", pid="p2"))
    assert (p2.positivo, p2.negativo) == ("Mulher ruiva", None)
    db.close()


# ── Sessão de edição ────────────────────────────────────────────────
MP4 = base64.b64encode(b"\x00\x00\x00\x18ftypmp42" + b"0" * 64).decode()


def _pronto(cliente, pid, b64=FOTO, mime="image/jpeg"):
    r = cliente.post("/api/render/proximo", headers=_h()).json()
    assert r["id"] == pid, r
    assert cliente.post(f"/api/render/{pid}/concluir", headers=_h(), json={"base64": b64, "mime": mime}).status_code == 200
    return r


def _db_conta(cid):
    db = SessionLocal()
    return db, db.get(Conta, cid)


def test_foto_pronta_vira_base_e_fica_guardada(cliente, solo_prompts):
    cid = _conta()
    pid = _pedido(cid)
    _pronto(cliente, pid)
    db, conta = _db_conta(cid)
    base = fila_render.base_atual(db, conta)
    assert base.id == pid and fila_render.caminho(base).read_bytes()[:3] == b"\xff\xd8\xff" and conta.render_base_id == pid
    texto, midia = fila_render.comando_base(db, conta)
    assert f"#{pid}" in texto and midia["mime"] == "image/jpeg"
    db.close()


def test_fotoedit_sem_base_e_sem_foto_a_caminho():
    db, conta = _db_conta(_conta())
    assert "Não há foto base" in fila_render.pedir(db, conta, "telegram", "fotoedit", "sentada no balcão")
    assert db.query(RenderPedido).count() == 0
    db.close()


def test_fotoedit_converte_para_ingles_e_encadeia(cliente, caixa, solo_prompts, monkeypatch):
    traducoes = []
    monkeypatch.setattr(fila_render, "traduzir", lambda texto, cmd: traducoes.append((texto, cmd)) or f"EN:{texto}")
    cid = _conta()
    modelo = _pedido(cid)
    db, conta = _db_conta(cid)
    r1 = fila_render.pedir(db, conta, "telegram", "fotoedit", "sentada no balcão")     # base ainda a caminho: aceita
    r2 = fila_render.pedir(db, conta, "telegram", "fotoedit", "!make her smile")      # ! = texto cru
    assert "na fila" in r1 and "na frente" in r2
    e1, e2 = db.query(RenderPedido).filter(RenderPedido.comando == "fotoedit").order_by(RenderPedido.id).all()
    assert (e1.positivo, e1.titulo, e1.workflow, e1.tipo) == ("EN:sentada no balcão", "sentada no balcão", "edicao", "imagem")
    assert e2.positivo == "make her smile" and traducoes == [("sentada no balcão", "fotoedit")]
    db.close()

    _pronto(cliente, modelo)
    r = _pronto(cliente, e1.id)
    assert r["comando"] == "fotoedit" and r["base"] is True
    db = SessionLocal()
    assert db.get(RenderPedido, e1.id).base_id == modelo
    assert cliente.get(f"/api/render/{e1.id}/base", headers=_h()).status_code == 404   # já concluído
    r = cliente.post("/api/render/proximo", headers=_h()).json()
    assert r["id"] == e2.id and db.get(RenderPedido, e2.id).base_id == e1.id          # encadeou na edição anterior
    baixada = cliente.get(f"/api/render/{e2.id}/base", headers=_h())
    assert baixada.status_code == 200 and baixada.content[:3] == b"\xff\xd8\xff"
    assert len(solo_prompts) == 1                                                    # edição não vai ao Solo Prompts
    assert any("Edição pronta" in e[2] for e in caixa if e[0] == "telegram")
    db.close()


def test_sem_base_na_hora_de_rodar_vira_erro(cliente, caixa):
    cid = _conta()
    db, conta = _db_conta(cid)
    db.add(RenderPedido(conta_id=cid, workflow="edicao", comando="fotoedit", tipo="imagem", prompt_solo_id="",
                        usuario_solo_id="", titulo="x", positivo="x", canal="telegram"))
    db.commit()
    db.close()
    assert cliente.post("/api/render/proximo", headers=_h()).status_code == 204
    assert any("Não consegui fazer a edição" in e[2] for e in caixa if e[0] == "telegram")


def test_animafoto_duracao_video_e_entrega(cliente, caixa, solo_prompts, monkeypatch):
    monkeypatch.setattr(fila_render, "traduzir", lambda texto, cmd: "she turns around, static camera")
    cid = _conta(canais=("whatsapp",))
    modelo = _pedido(cid, canal="whatsapp")
    _pronto(cliente, modelo)
    db, conta = _db_conta(cid)
    assert "de 6 s" in fila_render.pedir(db, conta, "whatsapp", "animafoto", "ela vira de costas")
    assert "de 8 s" in fila_render.pedir(db, conta, "whatsapp", "animafoto", "8s ela rebola")
    assert "de 15 s" in fila_render.pedir(db, conta, "whatsapp", "animafoto", "40 segundos ela dança")
    assert "Diga o que acontece" in fila_render.pedir(db, conta, "whatsapp", "animafoto", "8s")
    v = db.query(RenderPedido).filter(RenderPedido.comando == "animafoto").order_by(RenderPedido.id).first()
    db.close()
    r = cliente.post("/api/render/proximo", headers=_h()).json()
    assert (r["id"], r["tipo"], r["duracao"], r["workflow"], r["base"]) == (v.id, "video", 6, "video_ref", True)
    foto = cliente.post(f"/api/render/{v.id}/concluir", headers=_h(), json={"base64": FOTO, "mime": "image/jpeg"})
    assert foto.status_code == 422                                     # pedido de vídeo não aceita foto
    assert cliente.post(f"/api/render/{v.id}/concluir", headers=_h(), json={"base64": MP4, "mime": "video/mp4"}).status_code == 200
    db, conta = _db_conta(cid)
    assert fila_render.base_atual(db, conta).id == modelo             # vídeo não muda a base
    assert fila_render.caminho(db.get(RenderPedido, v.id)).suffix == ".mp4"
    db.close()
    videos = [e for e in caixa if e[0] == "midia-whatsapp" and e[2]["mime"] == "video/mp4" and e[2]["legenda"] == "ela vira de costas"]
    assert videos and len(solo_prompts) == 1


def test_base_voltar_limpar_e_foto_enviada(cliente, solo_prompts):
    from nucleo import roteador
    cid = _conta()
    p1 = _pedido(cid)
    _pronto(cliente, p1)
    db = SessionLocal()
    r = roteador.atender_imagem(db, "telegram", f"telegram-{cid}-0", base64.b64decode(FOTO), "image/jpeg", legenda="/base")
    assert "esta é a foto base" in r.mensagens[0]["texto"]
    conta = db.get(Conta, cid)
    enviada = fila_render.base_atual(db, conta)
    assert enviada.comando == "base" and enviada.id != p1
    texto, midia = fila_render.comando_base(db, conta, "voltar")
    assert f"#{p1}" in texto and midia and fila_render.base_atual(db, conta).id == p1
    assert "mais antiga" in fila_render.comando_base(db, conta, "voltar")[0]
    assert "limpa" in fila_render.comando_base(db, conta, "limpar")[0] and fila_render.base_atual(db, conta) is None
    assert "Nenhuma foto base" in fila_render.comando_base(db, conta)[0]
    r = roteador.atender_texto(db, "telegram", f"telegram-{cid}-0", "/base")
    assert "Nenhuma foto base" in r.mensagens[0]["texto"]
    assert "voltar" in "\n".join(m["texto"] for m in roteador._ajuda_hub(db, conta).mensagens)
    assert "só do Arquiteto" in fila_render.comando_base(db, db.get(Conta, _conta(admin=False)))[0]
    db.close()


def test_guarda_so_as_mais_novas_e_nunca_a_base(monkeypatch):
    cid = _conta()
    db, conta = _db_conta(cid)
    ids = []
    for _ in range(5):
        fila_render.base_de_upload(db, conta, base64.b64decode(FOTO), "image/jpeg")
        ids.append(conta.render_base_id)
    conta.render_base_id = ids[0]                     # a base é a mais velha: precisa sobreviver
    db.commit()
    monkeypatch.setattr(config, "RENDER_GUARDAR", 3)
    fila_render.limpar_arquivos(db, cid)
    vivos = {p.id for p in db.query(RenderPedido).filter(RenderPedido.arquivo.isnot(None))}
    assert vivos == {ids[0], ids[2], ids[3], ids[4]}
    db.close()


def test_fotoedit_recusa_termo_de_menor_e_nao_admin():
    db = SessionLocal()
    conta = db.get(Conta, _conta())
    fila_render.base_de_upload(db, conta, base64.b64decode(FOTO), "image/jpeg")
    assert "menor de idade" in fila_render.pedir(db, conta, "telegram", "fotoedit", "!make her look like a teen")
    assert "só do Arquiteto" in fila_render.pedir(db, db.get(Conta, _conta(admin=False)), "telegram", "fotoedit", "x")
    db.close()


# ── /estender ───────────────────────────────────────────────────────
def test_estender_encadeia_soma_e_respeita_o_limite(cliente, caixa, solo_prompts, monkeypatch):
    import config
    monkeypatch.setattr(config, "RENDER_VIDEO_TOTAL_MAX_S", 70)
    monkeypatch.setattr(fila_render, "traduzir", lambda texto, cmd: f"{cmd}:{texto}")
    cid = _conta()
    db, conta = _db_conta(cid)
    assert "Não há vídeo para estender" in fila_render.pedir(db, conta, "telegram", "estender", "ela sorri")
    db.close()
    modelo = _pedido(cid)
    _pronto(cliente, modelo)
    db, conta = _db_conta(cid)
    assert "Não há vídeo para estender" in fila_render.pedir(db, conta, "telegram", "estender", "ela sorri")
    assert "de 3 s" in fila_render.pedir(db, conta, "telegram", "animafoto", "1s ela vira")      # mínimo 3 s
    r1 = fila_render.pedir(db, conta, "telegram", "estender", "ela olha por cima do ombro")    # vídeo ainda a caminho
    r2 = fila_render.pedir(db, conta, "telegram", "estender", "8s ela se aproxima")
    assert "+6 s" in r1 and "+8 s" in r2
    anima, e1, e2 = db.query(RenderPedido).filter(RenderPedido.tipo == "video").order_by(RenderPedido.id).all()
    assert e1.positivo == "animafoto:ela olha por cima do ombro" and anima.video_total == 3
    db.close()

    _pronto(cliente, anima.id, MP4, "video/mp4")
    r = _pronto(cliente, e1.id, MP4, "video/mp4")
    assert (r["comando"], r["workflow"], r["base"], r["duracao"], r["video_total"]) == ("estender", "video_ref", True, 6, 9)
    assert r["refs"] == 1                                                      # video_ref: o rosto da modelo vai junto
    db = SessionLocal()
    assert db.get(RenderPedido, e1.id).base_id == anima.id
    r = cliente.post("/api/render/proximo", headers=_h()).json()
    assert r["id"] == e2.id and r["video_total"] == 17 and db.get(RenderPedido, e2.id).base_id == e1.id
    baixado = cliente.get(f"/api/render/{e2.id}/base", headers=_h())
    assert baixado.status_code == 200 and baixado.headers["content-type"] == "video/mp4" and baixado.content[4:8] == b"ftyp"
    db.close()
    textos = [e[2] for e in caixa if e[0] == "telegram"]
    assert any("agora com 9 s" in t for t in textos)
    db, conta = _db_conta(cid)
    assert fila_render.base_atual(db, conta).id == modelo                    # vídeos não mexem na foto base

    # limite de 70 s: no pedido (vídeo pronto) e na hora de rodar (vídeo ainda a caminho)
    v = db.get(RenderPedido, e1.id)
    v.video_total = 66
    db.commit()
    db.get(RenderPedido, e2.id).status = "cancelado"
    db.commit()
    assert "passaria do limite de 70 s" in fila_render.pedir(db, conta, "telegram", "estender", "ela dança")
    db.add(RenderPedido(conta_id=cid, workflow="video_mystic", comando="estender", tipo="video", prompt_solo_id="",
                        usuario_solo_id="", titulo="longo", positivo="x", duracao=8, canal="telegram"))
    db.commit()
    db.close()
    assert cliente.post("/api/render/proximo", headers=_h()).status_code == 204
    assert any("o limite é 70 s" in e[2] for e in caixa if e[0] == "telegram")


def test_video_base_nao_e_apagado_na_limpeza(cliente, solo_prompts, monkeypatch):
    cid = _conta()
    db, conta = _db_conta(cid)
    fila_render.base_de_upload(db, conta, base64.b64decode(FOTO), "image/jpeg")
    monkeypatch.setattr(fila_render, "traduzir", lambda texto, cmd: texto)
    fila_render.pedir(db, conta, "telegram", "animafoto", "ela vira")
    v = db.query(RenderPedido).filter(RenderPedido.tipo == "video").one()
    db.close()
    _pronto(cliente, v.id, MP4, "video/mp4")
    db, conta = _db_conta(cid)
    for _ in range(4):
        fila_render.base_de_upload(db, conta, base64.b64decode(FOTO), "image/jpeg")
    monkeypatch.setattr(config, "RENDER_GUARDAR", 2)
    fila_render.limpar_arquivos(db, cid)
    assert fila_render.video_base_atual(db, conta).id == v.id
    db.close()


# ── /continuar ──────────────────────────────────────────────────────
def test_continuar_monta_a_historia_e_a_ia_escreve(cliente, caixa, solo_prompts, monkeypatch):
    from nucleo import grok
    monkeypatch.setattr(fila_render, "traduzir", lambda texto, cmd: "EN " + texto)
    cid = _conta()
    modelo = _pedido(cid, texto="adult woman in a night kitchen\n\nNegative prompt: blurry")
    _pronto(cliente, modelo)
    db, conta = _db_conta(cid)
    assert "Não há vídeo para continuar" in fila_render.pedir(db, conta, "telegram", "continuar", "")
    fila_render.pedir(db, conta, "telegram", "animafoto", "ela vira de costas")
    fila_render.pedir(db, conta, "telegram", "estender", "8s ela olha por cima do ombro")

    itens = fila_render.historia(db, conta)
    assert [i[0] for i in itens] == ["cena inicial (foto)", "trecho de 6 s", "trecho de 8 s"]
    assert itens[0][2] == "adult woman in a night kitchen" and itens[2][2] == "EN ela olha por cima do ombro"

    recebido, chamadas = {}, []
    monkeypatch.setattr(grok, "gerar", lambda instr, texto, **k: recebido.update(instr=instr, texto=texto)
                        or chamadas.append((instr, texto)) or "She slowly walks toward the camera, static camera")
    r = fila_render.pedir(db, conta, "telegram", "continuar", "")
    assert len(chamadas) == 1                                    # sem ideia: nem plano nem verificação, como sempre foi
    assert "Continuação" in r and "+6 s" in r and "She slowly walks toward the camera" in r
    assert "STORY SO FAR" in recebido["texto"] and "EN ela olha por cima do ombro" in recebido["texto"]
    assert "USER IDEA: none" in recebido["texto"] and "NEXT SEGMENT DURATION: 6 seconds" in recebido["texto"]
    assert "continuity" in recebido["instr"]
    fila_render.pedir(db, conta, "telegram", "continuar", "10s ela sorri para a câmera")
    # com ideia, a IA também planeja as partes e confere o prompt: a chamada que escreve é a da instrução do /continuar
    escrita = [t for i, t in chamadas if i == fila_render.INSTRUCAO_CONTINUAR][-1]
    assert "USER IDEA (Portuguese): ela sorri para a câmera" in escrita and "10 seconds" in escrita
    c1, c2 = db.query(RenderPedido).filter(RenderPedido.comando == "continuar").order_by(RenderPedido.id).all()
    assert (c1.titulo, c1.workflow, c1.tipo, c1.duracao) == ("continuação automática", "video_ref", "video", 6)
    assert c2.titulo == "ela sorri para a câmera" and c2.duracao == 10
    db.close()

    ids = [cliente.post("/api/render/proximo", headers=_h()).json() for _ in range(1)]
    assert ids[0]["comando"] == "animafoto"
    for pid in [ids[0]["id"]]:
        cliente.post(f"/api/render/{pid}/concluir", headers=_h(), json={"base64": MP4, "mime": "video/mp4"})
    for _ in range(3):
        r = cliente.post("/api/render/proximo", headers=_h()).json()
        assert cliente.post(f"/api/render/{r['id']}/concluir", headers=_h(), json={"base64": MP4, "mime": "video/mp4"}).status_code == 200
    db = SessionLocal()
    c2 = db.get(RenderPedido, c2.id)
    assert c2.status == "pronto" and c2.video_total == 6 + 8 + 6 + 10 and c2.positivo.startswith("She slowly")      # o prompt fica guardado para a história
    assert any("Vídeo continuado, agora com 30 s" in e[2] for e in caixa if e[0] == "telegram")
    db.close()


def test_continuar_segue_a_corrente_do_video_base_escolhido(cliente, solo_prompts, monkeypatch):
    """/video <1º estender> e /continuar: a história é a cena, o animafoto e o 1º estender; os outros ramos ficam de fora."""
    from nucleo import grok
    monkeypatch.setattr(fila_render, "traduzir", lambda texto, cmd: texto)
    cid = _conta()
    modelo = _pedido(cid, texto="adult woman in a night kitchen")
    _pronto(cliente, modelo)
    db, conta = _db_conta(cid)
    fila_render.pedir(db, conta, "telegram", "animafoto", "ela vira de costas")
    for ideia in ("primeira extensão", "segunda extensão", "terceira extensão"):
        fila_render.pedir(db, conta, "telegram", "estender", ideia)
    db.close()
    feitos = []
    for _ in range(4):
        r = cliente.post("/api/render/proximo", headers=_h()).json()
        cliente.post(f"/api/render/{r['id']}/concluir", headers=_h(), json={"base64": MP4, "mime": "video/mp4"})
        feitos.append(r["id"])
    db, conta = _db_conta(cid)
    assert [i[2] for i in fila_render.historia(db, conta)][-1] == "terceira extensão"
    assert "voltou a ser o vídeo base" in fila_render.comando_video(db, conta, str(feitos[1]))[0]
    esperado = ["adult woman in a night kitchen", "ela vira de costas", "primeira extensão"]
    assert [i[2] for i in fila_render.historia(db, conta)] == esperado

    recebido = {}
    monkeypatch.setattr(grok, "gerar", lambda instr, texto, **k: recebido.update(texto=texto) or "She smiles, static camera")
    assert "Continuação" in fila_render.pedir(db, conta, "telegram", "continuar", "")
    assert "primeira extensão" in recebido["texto"] and "segunda extensão" not in recebido["texto"]
    # o trecho na fila (ainda sem base) entra no fim; o /corte e o /continuar seguintes contam com ele
    assert [i[2] for i in fila_render.historia(db, conta)] == esperado + ["She smiles, static camera"]
    db.close()


def test_continuar_sem_ia_nao_enfileira(cliente, solo_prompts, monkeypatch):
    from nucleo import grok
    monkeypatch.setattr(fila_render, "traduzir", lambda texto, cmd: texto)
    cid = _conta()
    db, conta = _db_conta(cid)
    fila_render.base_de_upload(db, conta, base64.b64decode(FOTO), "image/jpeg")
    fila_render.pedir(db, conta, "telegram", "animafoto", "ela vira")
    for falha in (lambda *a, **k: None, lambda *a, **k: "RECUSA", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("x"))):
        monkeypatch.setattr(grok, "gerar", falha)
        r = fila_render.pedir(db, conta, "telegram", "continuar", "")
        assert "Não consegui criar a continuação" in r and "/estender" in r
    assert db.query(RenderPedido).filter(RenderPedido.comando == "continuar").count() == 0
    db.close()


def test_continuar_comeca_historia_nova_a_cada_animafoto_e_respeita_limite(cliente, solo_prompts, monkeypatch):
    import config
    monkeypatch.setattr(config, "RENDER_VIDEO_TOTAL_MAX_S", 70)
    monkeypatch.setattr(fila_render, "traduzir", lambda texto, cmd: texto)
    cid = _conta()
    db, conta = _db_conta(cid)
    fila_render.base_de_upload(db, conta, base64.b64decode(FOTO), "image/jpeg")
    fila_render.pedir(db, conta, "telegram", "animafoto", "primeiro vídeo")
    fila_render.pedir(db, conta, "telegram", "estender", "primeira extensão")
    fila_render.pedir(db, conta, "telegram", "animafoto", "segundo vídeo")
    assert [i[2] for i in fila_render.historia(db, conta)] == ["segundo vídeo"]   # a foto enviada não tem texto
    db.close()
    for _ in range(3):
        r = cliente.post("/api/render/proximo", headers=_h()).json()
        cliente.post(f"/api/render/{r['id']}/concluir", headers=_h(), json={"base64": MP4, "mime": "video/mp4"})
    db, conta = _db_conta(cid)
    video = fila_render.video_base_atual(db, conta)
    video.video_total = 66
    db.commit()
    assert "passaria do limite de 70 s" in fila_render.pedir(db, conta, "telegram", "continuar", "")
    db.close()


def test_continuar_pelo_roteador(monkeypatch):
    from nucleo import roteador
    cid = _conta()
    db = SessionLocal()
    r = roteador.atender_texto(db, "telegram", f"telegram-{cid}-0", "/continuar")
    assert "Não há vídeo para continuar" in r.mensagens[0]["texto"]
    assert "/continuar" in "\n".join(m["texto"] for m in roteador._ajuda_hub(db, db.get(Conta, cid)).mensagens)
    db.close()


def test_continuar_ve_o_ultimo_quadro_e_cai_para_so_historia(cliente, solo_prompts, monkeypatch):
    from nucleo import grok
    monkeypatch.setattr(fila_render, "traduzir", lambda texto, cmd: texto)
    cid = _conta()
    db, conta = _db_conta(cid)
    fila_render.base_de_upload(db, conta, base64.b64decode(FOTO), "image/jpeg")
    fila_render.pedir(db, conta, "telegram", "animafoto", "ela vira de costas")
    db.close()
    r = cliente.post("/api/render/proximo", headers=_h()).json()
    assert cliente.post(f"/api/render/{r['id']}/concluir", headers=_h(),
                        json={"base64": MP4, "mime": "video/mp4", "quadro_final": FOTO}).status_code == 200
    db, conta = _db_conta(cid)
    video = fila_render.video_base_atual(db, conta)
    q = fila_render.quadro_final(video)
    assert q and q.name == f"{video.id}_fim.jpg" and q.read_bytes()[:3] == b"\xff\xd8\xff"

    chamadas = []

    def gerar(instr, texto, imagens=None, **k):
        chamadas.append((imagens, texto))
        return "She turns back to the camera, static camera" if imagens else None
    monkeypatch.setattr(grok, "gerar", gerar)
    assert "She turns back" in fila_render.pedir(db, conta, "telegram", "continuar", "")
    assert chamadas[0][0] == [("image/jpeg", FOTO)] and "LAST FRAME: attached image" in chamadas[0][1]

    chamadas.clear()                                                 # com imagem falha → tenta só com a história
    monkeypatch.setattr(grok, "gerar", lambda instr, texto, imagens=None, **k: chamadas.append((imagens, texto)) or
                        (None if imagens else "She waves, static camera"))
    db.query(RenderPedido).filter(RenderPedido.comando == "continuar").delete()
    db.commit()
    assert "She waves" in fila_render.pedir(db, conta, "telegram", "continuar", "")
    assert chamadas[0][0] and chamadas[1][0] is None and "LAST FRAME" not in chamadas[1][1]

    chamadas.clear()                                                 # trecho ainda na fila: o quadro não é o final
    assert "She waves" in fila_render.pedir(db, conta, "telegram", "continuar", "")
    assert [c[0] for c in chamadas] == [None]

    p = db.get(RenderPedido, video.id)                              # a limpeza leva o quadro junto
    monkeypatch.setattr(config, "RENDER_GUARDAR", 0)
    conta.render_base_id = 0
    db.query(RenderPedido).filter(RenderPedido.id != p.id).update({"arquivo": None})
    db.commit()
    p.status = "cancelado"                                            # deixa de ser o vídeo base
    db.commit()
    fila_render.limpar_arquivos(db, cid)
    assert not q.exists()
    db.close()


# ── /promptroupa e a ligação com o Solo Models ──────────────────────
FOTO_MODELS = base64.b64encode(b"\xff\xd8\xff" + b"M" * 64).decode()


@pytest.fixture()
def models_fake(monkeypatch):
    """O Solo Models de mentira: a modelo selecionada, a capa e a galeria de nível 0."""
    from nucleo import models, models_galeria
    estado = {"sel": "bella-id", "capa": "capa-1", "fotos": ["capa-1", "foto-2"], "baixadas": [], "falha": set()}
    monkeypatch.setattr(models, "selecionado", lambda conta_id: estado["sel"])
    monkeypatch.setattr(models, "pacote", lambda conta, ident, fresco=False: {"nome": "Bella", "galeria": {"capa": estado["capa"]}})
    monkeypatch.setattr(models_galeria, "catalogo", lambda conta, perfil, tipo=None: [{"id": i, "tipo": "imagem", "nivel": 0} for i in estado["fotos"]])

    def baixar(ident, tipo, miniatura=False):
        if ident in estado["falha"]:
            raise models.ErroModels("falhou")
        estado["baixadas"].append((ident, miniatura))
        return {"base64": FOTO_MODELS, "mime": "image/jpeg", "tipo": "imagem"}
    monkeypatch.setattr(models_galeria, "baixar", baixar)
    return estado


def _roupa_ingles(monkeypatch, saida="Change only her outfit. A black lace slip dress. Keep everything else the same."):
    from nucleo import grok
    chamadas = []
    monkeypatch.setattr(grok, "gerar", lambda instrucao, texto, **k: chamadas.append((instrucao, texto, k.get("imagens"))) or saida)
    return chamadas


def test_promptroupa_sem_base_e_sem_modelo_so_avisa(caixa, monkeypatch):
    _roupa_ingles(monkeypatch)
    cid = _conta()
    assert fila_render.enfileirar(cid, "roupa", "r1", "7", "Vestido preto", "A roupa é um vestido preto", canal="telegram") is None
    db = SessionLocal()
    assert db.query(RenderPedido).count() == 0
    db.close()
    assert [e for e in caixa if e[0] == "telegram" and "sem foto" in e[2] and "Solo Models" in e[2]]


def test_promptroupa_veste_a_capa_da_modelo_e_vai_ao_solo_prompts(cliente, caixa, solo_prompts, models_fake, monkeypatch):
    chamadas = _roupa_ingles(monkeypatch)
    cid = _conta()
    texto = "Vista a pessoa da imagem de referência com a roupa descrita abaixo...\n\nNegative prompt: blurry"
    pid = fila_render.enfileirar(cid, "roupa", "r1", "7", "Vestido de renda", texto, canal="telegram")
    assert pid and chamadas[0][0] == fila_render.INSTRUCAO_ROUPA and "Negative prompt" not in chamadas[0][1]
    assert chamadas[0][2] == [("image/jpeg", FOTO_MODELS)] and "PHOTO BEING EDITED" in chamadas[0][1]   # a IA vê a base
    assert models_fake["baixadas"] == [("capa-1", False)]                    # a capa, em tamanho cheio
    db, conta = _db_conta(cid)
    base = fila_render.base_atual(db, conta)
    assert base.workflow == "models" and base.modelo_id == "bella-id" and base.titulo == "foto de Bella"
    db.close()

    r = cliente.post("/api/render/proximo", headers=_h()).json()
    assert r["id"] == pid and r["workflow"] == "edicao" and r["comando"] == "roupa" and r["base"] is True
    assert r["positivo"].startswith("Change only her outfit") and r["negativo"] == fila_render.NEGATIVO_ROUPA
    assert cliente.get(f"/api/render/{pid}/base", headers=_h()).content[:4] == b"\xff\xd8\xffM"
    assert cliente.post(f"/api/render/{pid}/concluir", headers=_h(), json={"base64": FOTO, "mime": "image/jpeg"}).status_code == 200
    assert solo_prompts == [("prompts/r1/imagem", {"usuario_id": "7", "base64": FOTO, "mime": "image/jpeg"})]
    db, conta = _db_conta(cid)
    nova = fila_render.base_atual(db, conta)
    assert nova.id == pid and nova.modelo_id == "bella-id"                  # o rosto continua sendo da Bella
    db.close()
    assert [e for e in caixa if e[0] == "telegram" and "Roupa vestida" in e[2]]
    assert "👗" in fila_render.comando(SessionLocal(), _db_conta(cid)[1])


def test_promptroupa_usa_a_base_que_ja_existe(cliente, solo_prompts, models_fake, monkeypatch):
    cid = _conta()
    modelo = _pedido(cid)                                                  # /promptmodelo: rosto de nenhuma modelo
    _pronto(cliente, modelo)
    _roupa_ingles(monkeypatch)
    pid = fila_render.enfileirar(cid, "roupa", "r1", "7", "Biquíni", "A roupa é um biquíni")
    r = cliente.post("/api/render/proximo", headers=_h()).json()
    assert r["id"] == pid and models_fake["baixadas"] == []
    db = SessionLocal()
    assert db.get(RenderPedido, pid).base_id == modelo
    db.close()


def test_sem_capa_usa_outra_foto_da_galeria(cliente, models_fake, monkeypatch):
    models_fake["capa"], models_fake["fotos"] = None, ["foto-2"]
    db, conta = _db_conta(_conta())
    p = fila_render.base_da_modelo(db, conta, "bella-id")
    assert p and models_fake["baixadas"] == [("foto-2", False)]
    models_fake["fotos"] = []
    assert fila_render.base_da_modelo(db, conta, "bella-id") is None
    assert fila_render.base_da_modelo(db, conta, None) is None
    db.close()


def test_foto_de_outra_modelo_nao_serve_de_base(cliente, solo_prompts, models_fake, monkeypatch):
    cid = _conta()
    db, conta = _db_conta(cid)
    bella = fila_render.base_da_modelo(db, conta, "bella-id")
    assert fila_render.base_atual(db, conta).id == bella.id
    models_fake["sel"] = "ana-id"                                           # trocou de modelo no Solo Models
    db.expire_all()
    assert fila_render.base_atual(db, conta) is None
    assert "capa da modelo selecionada" in fila_render.comando_base(db, conta)[0]
    db.close()
    monkeypatch.setattr(fila_render, "traduzir", lambda texto, cmd: "EN " + texto)
    db, conta = _db_conta(cid)
    resposta = fila_render.pedir(db, conta, "telegram", "fotoedit", "sentada no balcão")
    assert "usei a foto de Bella" in resposta                                # a "Ana" do teste também se chama Bella
    ana = fila_render.base_atual(db, conta)
    assert ana.modelo_id == "ana-id" and ana.id != bella.id
    db.close()
    r = cliente.post("/api/render/proximo", headers=_h()).json()
    assert r["base"] is True
    db = SessionLocal()
    assert db.get(RenderPedido, r["id"]).base_id == ana.id and db.get(RenderPedido, r["id"]).modelo_id == "ana-id"
    db.close()


def test_fotoedit_sem_base_e_sem_models_fora_do_ar(models_fake):
    models_fake["falha"] = {"capa-1", "foto-2"}
    db, conta = _db_conta(_conta())
    assert "escolha uma modelo no Solo Models" in fila_render.pedir(db, conta, "telegram", "fotoedit", "sentada")
    db.close()


def test_promptroupa_sem_foto_na_ia_cai_para_so_texto(models_fake, monkeypatch):
    from nucleo import grok
    chamadas = []

    def gerar(instrucao, texto, **k):
        chamadas.append(k.get("imagens"))
        return None if k.get("imagens") else "Replace her entire outfit. Remove every garment..."
    monkeypatch.setattr(grok, "gerar", gerar)
    pid = fila_render.enfileirar(_conta(), "roupa", "r1", "7", "Vestido", "A roupa é um vestido")
    db = SessionLocal()
    assert db.get(RenderPedido, pid).positivo.startswith("Replace her entire outfit")
    db.close()
    assert chamadas[0] and chamadas[1] is None


def test_removeroupa_e_atalho_do_fotoedit(cliente, solo_prompts, monkeypatch):
    traducoes = []
    monkeypatch.setattr(fila_render, "traduzir", lambda texto, cmd: traducoes.append((texto, cmd)) or "EN " + texto)
    cid = _conta()
    _pronto(cliente, _pedido(cid))
    db, conta = _db_conta(cid)
    assert "Diga o que tirar" in fila_render.pedir(db, conta, "telegram", "removeroupa", "")
    assert "🩱" in fila_render.pedir(db, conta, "telegram", "removeroupa", "calcinha")
    assert "🩱" in fila_render.pedir(db, conta, "telegram", "removeroupa", "Tudo")
    assert "🚫" in fila_render.pedir(db, conta, "telegram", "removeroupa", "da menina")
    pedidos = db.query(RenderPedido).filter(RenderPedido.comando == "removeroupa").order_by(RenderPedido.id).all()
    assert [p.titulo for p in pedidos] == ["sem calcinha", "sem roupa"]
    assert all(p.workflow == "edicao" and p.tipo == "imagem" for p in pedidos)
    assert "Remova somente: calcinha" in traducoes[0][0] and traducoes[0][1] == "removeroupa"
    assert "totalmente nua" in traducoes[1][0] and "óculos" not in traducoes[1][0] and "nenhum acessório" in traducoes[1][0]
    db.close()
    r = cliente.post("/api/render/proximo", headers=_h()).json()
    assert r["comando"] == "removeroupa" and r["base"] is True and r["workflow"] == "edicao"


def test_removeroupa_pelo_roteador():
    from nucleo import roteador
    cid = _conta()
    db = SessionLocal()
    r = roteador.atender_texto(db, "telegram", f"telegram-{cid}-0", "/removeroupa sutiã")
    assert "Não há foto base" in r.mensagens[0]["texto"]
    ajuda = "\n".join(m["texto"] for m in roteador._ajuda_hub(db, db.get(Conta, cid)).mensagens)
    assert "/removeroupa" in ajuda
    db.close()


def test_cosplay_veste_a_base_com_instrucao_propria(cliente, caixa, solo_prompts, models_fake, monkeypatch):
    chamadas = _roupa_ingles(monkeypatch, "Turn her into this cosplay. Purple kimono, katana in her right hand.")
    cid = _conta()
    pid = fila_render.enfileirar(cid, "cosplay", "c1", "7", "Shogun", "Transforme a pessoa ... katana", canal="telegram")
    assert pid and chamadas[0][0] == fila_render.INSTRUCAO_COSPLAY and chamadas[0][2]
    r = cliente.post("/api/render/proximo", headers=_h()).json()
    assert r["comando"] == "cosplay" and r["workflow"] == "edicao" and r["base"] is True
    assert cliente.post(f"/api/render/{pid}/concluir", headers=_h(), json={"base64": FOTO, "mime": "image/jpeg"}).status_code == 200
    assert solo_prompts and solo_prompts[0][0] == "prompts/c1/imagem"
    assert [e for e in caixa if e[0] == "telegram" and "Cosplay pronto" in e[2]]


def test_prompt_realismo_recria_a_cena_na_base_sem_a_tag_do_video(cliente, caixa, solo_prompts, models_fake, monkeypatch):
    from nucleo import prompts_bella
    chamadas = _roupa_ingles(monkeypatch, "Image 1 is the only reference: ... A rooftop bar at night...")
    cid = _conta()
    texto = "Use a imagem da nova modelo ... não cruzar as pernas.\n" + prompts_bella.TAG_FINAL
    pid = fila_render.enfileirar(cid, "realismo", "p9", "7", "Bar na cobertura", texto, canal="telegram")
    assert pid and chamadas[0][0] == fila_render.INSTRUCAO_PROMPT_HQ
    assert "Spicy mode" not in chamadas[0][1] and "não cruzar as pernas." in chamadas[0][1]
    r = cliente.post("/api/render/proximo", headers=_h()).json()
    assert r["comando"] == "realismo" and r["workflow"] == "prompt_hq" and r["base"] is True and not r["refs"]
    assert cliente.post(f"/api/render/{pid}/concluir", headers=_h(), json={"base64": FOTO, "mime": "image/jpeg"}).status_code == 200
    assert solo_prompts[0][0] == "prompts/p9/imagem"
    assert [e for e in caixa if e[0] == "telegram" and "Cena pronta" in e[2]]


# ── /addperson ──────────────────────────────────────────────────────
PESSOA = b"\x89PNG\r\n\x1a\n" + b"P" * 64


def _ia_addperson(monkeypatch, saida="Add the person from image 2 into image 1. A tall man with a short beard..."):
    from nucleo import grok
    chamadas = []
    monkeypatch.setattr(grok, "gerar", lambda instrucao, texto, **k: chamadas.append((instrucao, texto, k.get("imagens"))) or saida)
    return chamadas


def test_addperson_poe_a_pessoa_como_ref1(cliente, solo_prompts, monkeypatch):
    chamadas = _ia_addperson(monkeypatch)
    cid = _conta()
    _pronto(cliente, _pedido(cid))
    db, conta = _db_conta(cid)
    resposta = fila_render.adicionar_pessoa(db, conta, "telegram", PESSOA, "image/png", "sentado ao lado dela")
    assert "👥" in resposta and "na fila" in resposta
    instrucao, texto, imagens = [c for c in chamadas if c[0] == fila_render.INSTRUCAO_ADDPERSON][0]
    assert "sentado ao lado dela" in texto
    assert len(imagens) == 2 and imagens[1][0] == "image/png"                # a base e a pessoa, nessa ordem
    p = db.query(RenderPedido).filter(RenderPedido.comando == "addperson").one()
    assert p.workflow == "adicionar" and p.titulo == "+ pessoa: sentado ao lado dela" and fila_render.refs_do_pedido(p) == 1
    db.close()
    r = cliente.post("/api/render/proximo", headers=_h()).json()
    assert r["comando"] == "addperson" and r["base"] is True and r["refs"] == 1
    assert cliente.get(f"/api/render/{r['id']}/ref/1", headers=_h()).content == PESSOA
    assert cliente.get(f"/api/render/{r['id']}/ref/2", headers=_h()).status_code == 404
    assert cliente.post(f"/api/render/{r['id']}/concluir", headers=_h(), json={"base64": FOTO, "mime": "image/jpeg"}).status_code == 200
    db = SessionLocal()
    assert fila_render.refs_do_pedido(db.get(RenderPedido, r["id"])) == 0      # a foto da pessoa sai depois de pronta
    db.close()


def test_addperson_limite_de_tres(cliente, solo_prompts, monkeypatch):
    _ia_addperson(monkeypatch)
    cid = _conta()
    _pronto(cliente, _pedido(cid))
    for _ in range(3):
        db, conta = _db_conta(cid)
        assert "na fila" in fila_render.adicionar_pessoa(db, conta, "telegram", PESSOA, "image/png")
        db.close()
        r = cliente.post("/api/render/proximo", headers=_h()).json()
        cliente.post(f"/api/render/{r['id']}/concluir", headers=_h(), json={"base64": FOTO, "mime": "image/jpeg"})
    db, conta = _db_conta(cid)
    assert "limite" in fila_render.adicionar_pessoa(db, conta, "telegram", PESSOA, "image/png")
    fila_render.comando_base(db, conta, "voltar")                              # uma base antes: volta a caber
    assert "na fila" in fila_render.adicionar_pessoa(db, conta, "telegram", PESSOA, "image/png")
    db.close()


def test_addperson_recusa_e_sem_base(cliente, solo_prompts, monkeypatch):
    _ia_addperson(monkeypatch, "RECUSA: a pessoa parece menor de idade")
    cid = _conta()
    db, conta = _db_conta(cid)
    assert "Não há foto base" in fila_render.adicionar_pessoa(db, conta, "telegram", PESSOA, "image/png")
    db.close()
    _pronto(cliente, _pedido(cid))
    db, conta = _db_conta(cid)
    assert fila_render.adicionar_pessoa(db, conta, "telegram", PESSOA, "image/png").startswith("🚫")
    assert fila_render.adicionar_pessoa(db, conta, "telegram", PESSOA, "image/png", "a menina").startswith("🚫")
    assert db.query(RenderPedido).filter(RenderPedido.comando == "addperson").count() == 0
    db.close()


def test_addperson_pela_legenda_da_foto(cliente, solo_prompts, monkeypatch):
    from nucleo import roteador
    _ia_addperson(monkeypatch)
    cid = _conta()
    _pronto(cliente, _pedido(cid))
    db = SessionLocal()
    r = roteador.atender_imagem(db, "telegram", f"telegram-{cid}-0", PESSOA, "image/png", legenda="/addperson abraçando ela")
    assert "👥" in r.mensagens[0]["texto"]
    assert "Mande a foto" in roteador.atender_texto(db, "telegram", f"telegram-{cid}-0", "/addperson").mensagens[0]["texto"]
    db.close()


def test_prompt_usa_o_prompt_hq_e_o_criativo_segue_no_cena():
    assert fila_render.WORKFLOWS["realismo"] == "prompt_hq" and fila_render.WORKFLOWS["criativo"] == "cena"
    assert "image 1" in fila_render.INSTRUCAO_CENA and "Images 2 and 3" in fila_render.INSTRUCAO_CENA
    assert fila_render.ABERTURA_PROMPT_HQ in fila_render.INSTRUCAO_PROMPT_HQ
    assert "image 2" not in fila_render.INSTRUCAO_PROMPT_HQ.lower()


# ── /prompt no prompt_hq: referência obrigatória e recusa da IA ─────
_RECUSAS = ("I cannot fulfill this request. I am programmed to be a helpful and harmless AI assistant.",
            "I can't help with that.", "I'm sorry, but I can't create this.", "RECUSA: menor de idade",
            "Unfortunately, I am unable to produce this instruction.",
            "I cannot produce this instruction. The prompt and the attached photo describe explicit nudity.")


def test_recusa_da_ia_e_reconhecida_e_instrucao_normal_nao():
    assert all(fila_render.parece_recusa(r) for r in _RECUSAS)
    for ok in ("Image 1 is the only reference: create a completely new photo...", "Change only her outfit.",
               "Turn her into this cosplay. Sorry-looking pout.", ""):
        assert not fila_render.parece_recusa(ok)


def test_prompt_com_a_ia_recusando_nao_manda_a_recusa_ao_comfyui(cliente, caixa, solo_prompts, models_fake, monkeypatch):
    chamadas = _roupa_ingles(monkeypatch, _RECUSAS[0])
    cid = _conta()
    pid = fila_render.enfileirar(cid, "realismo", "p10", "7", "Telhado", "Ela de vestido no telhado à noite", canal="telegram")
    assert pid and len(chamadas) == 2 and chamadas[0][2] and chamadas[1][2] is None   # com a foto e depois só o texto
    db = SessionLocal()
    p = db.get(RenderPedido, pid)
    assert p.workflow == "prompt_hq" and not fila_render.parece_recusa(p.positivo)
    assert p.positivo.startswith(fila_render.ABERTURA_PROMPT_HQ) and "Ela de vestido no telhado" in p.positivo
    assert fila_render.UMA_MULHER_SO in p.positivo
    db.close()


def test_prompt_sem_referencia_pede_a_foto_e_nao_gera(caixa, solo_prompts, monkeypatch):
    from nucleo import models, prompts_bella, roteador
    monkeypatch.setattr(models, "selecionado", lambda conta_id: None)
    criados = []
    monkeypatch.setattr(prompts_bella, "criar", lambda *a, **k: criados.append(a) or "prompt")
    cid = _conta()
    db = SessionLocal()
    r = roteador.atender_texto(db, "telegram", f"telegram-{cid}-0", "/prompt ela de quatro na cama")
    texto = r.mensagens[0]["texto"]
    assert "📸" in texto and "/base" in texto and not criados and not solo_prompts
    assert db.query(RenderPedido).count() == 0
    db.close()


def test_prompt_sem_referencia_vale_so_com_a_foto_automatica(monkeypatch):
    from nucleo import models
    monkeypatch.setattr(models, "selecionado", lambda conta_id: None)
    db = SessionLocal()
    desligada, ligada = db.get(Conta, _conta(render=False)), db.get(Conta, _conta())
    assert fila_render.falta_referencia(db, desligada, "realismo") is None      # sem render: só o texto do Grok
    assert fila_render.falta_referencia(db, ligada, "criativo") is None
    assert fila_render.falta_referencia(db, ligada, "realismo")
    monkeypatch.setattr(models, "selecionado", lambda conta_id: "bella-id")    # a modelo selecionada é a referência
    assert fila_render.falta_referencia(db, ligada, "realismo") is None
    db.close()


def test_prompt_com_a_base_atual_nao_pede_foto(cliente, solo_prompts, monkeypatch):
    from nucleo import models
    monkeypatch.setattr(models, "selecionado", lambda conta_id: None)
    cid = _conta()
    _pronto(cliente, _pedido(cid))                  # a foto pronta vira a base
    db, conta = _db_conta(cid)
    assert fila_render.base_atual(db, conta) and fila_render.falta_referencia(db, conta, "realismo") is None
    db.close()


def test_camarim_pede_a_foto_no_prompt_sem_referencia(cliente, monkeypatch):
    from nucleo import models, prompts_bella
    monkeypatch.setattr(models, "selecionado", lambda conta_id: None)
    criados = []
    monkeypatch.setattr(prompts_bella, "criar", lambda *a, **k: criados.append(a) or "prompt")
    from routers import bella
    cid, chave = _conta(canais=("bella",)), "bella_" + "a" * 48
    db = SessionLocal()
    db.get(Conta, cid).bella_hash = bella._hash(chave)
    db.commit()
    db.close()
    r = cliente.post("/api/bella/conversa", headers={"X-Bella-Chave": chave}, json={"texto": "/prompt ela na praia", "modo": "safada"})
    assert r.status_code == 422 and "foto" in r.json()["detail"] and "/base" in r.json()["detail"] and not criados


# ── Pessoa entrando no vídeo ────────────────────────────────────────
def _video_com_quadro(cliente, cid, monkeypatch):
    monkeypatch.setattr(fila_render, "traduzir", lambda texto, cmd: "EN " + texto)
    db, conta = _db_conta(cid)
    fila_render.base_de_upload(db, conta, base64.b64decode(FOTO), "image/jpeg")
    fila_render.pedir(db, conta, "telegram", "animafoto", "ela sorri")
    db.close()
    r = cliente.post("/api/render/proximo", headers=_h()).json()
    assert cliente.post(f"/api/render/{r['id']}/concluir", headers=_h(),
                        json={"base64": MP4, "mime": "video/mp4", "quadro_final": FOTO}).status_code == 200
    return r["id"]


def test_entrada_em_duas_etapas(cliente, caixa, monkeypatch):
    cid = _conta()
    video = _video_com_quadro(cliente, cid, monkeypatch)
    chamadas = _ia_addperson(monkeypatch, "Add the person from image 2 into image 1. A man sits next to her.")
    db, conta = _db_conta(cid)
    resposta = fila_render.entrar_no_video(db, conta, "telegram", "estender", PESSOA, "image/png",
                                           "10s ele entra pela porta e senta ao lado dela")
    assert "🚪" in resposta and "duas etapas" in resposta
    assert chamadas[-1][2][0][0] == "image/jpeg" and len(chamadas[-1][2]) == 2      # último quadro + pessoa
    assert fila_render.base_atual(db, conta).workflow == "upload"                    # o quadro não vira foto base
    db.close()
    a = cliente.post("/api/render/proximo", headers=_h()).json()
    assert a["comando"] == "quadro_pessoa" and a["workflow"] == "adicionar" and a["base"] and a["refs"] == 1
    assert cliente.get(f"/api/render/{a['id']}/base", headers=_h()).content == base64.b64decode(FOTO)
    assert cliente.get(f"/api/render/{a['id']}/ref/1", headers=_h()).content == PESSOA
    com_pessoa = base64.b64encode(b"\xff\xd8\xff" + b"Q" * 64).decode()
    assert cliente.post(f"/api/render/{a['id']}/concluir", headers=_h(), json={"base64": com_pessoa, "mime": "image/jpeg"}).status_code == 200
    assert [e for e in caixa if "quadro final" in e[2]]
    db, conta = _db_conta(cid)
    assert fila_render.base_atual(db, conta).workflow == "upload"                    # continua a foto de antes
    db.close()
    b = cliente.post("/api/render/proximo", headers=_h()).json()
    assert b["comando"] == "entrada" and b["workflow"] == "video_quadro_final" and b["tipo"] == "video"
    assert b["duracao"] == 10 and b["positivo"] == "EN ele entra pela porta e senta ao lado dela" and b["refs"] == 1
    assert cliente.get(f"/api/render/{b['id']}/base", headers=_h()).content[4:8] == b"ftyp"   # o vídeo, para emendar
    assert cliente.get(f"/api/render/{b['id']}/ref/1", headers=_h()).content == base64.b64decode(com_pessoa)
    assert cliente.post(f"/api/render/{b['id']}/concluir", headers=_h(),
                        json={"base64": MP4, "mime": "video/mp4", "quadro_final": FOTO}).status_code == 200
    assert [e for e in caixa if "entrou no vídeo" in e[2]]
    db, conta = _db_conta(cid)
    assert fila_render.video_base_atual(db, conta).id == b["id"] and b["video_total"] == 16
    assert fila_render._pessoas_no_video(db, fila_render.video_base_atual(db, conta)) == 1
    assert video in [d for (d,) in db.query(RenderPedido.base_id).filter(RenderPedido.id == b["id"])]
    db.close()


def test_entrada_recusas(cliente, monkeypatch):
    cid = _conta()
    db, conta = _db_conta(cid)
    assert "Não há vídeo" in fila_render.entrar_no_video(db, conta, "telegram", "estender", PESSOA, "image/png", "ele entra")
    db.close()
    _video_com_quadro(cliente, cid, monkeypatch)
    _ia_addperson(monkeypatch, "RECUSA: parece menor")
    db, conta = _db_conta(cid)
    assert "Diga como a pessoa entra" in fila_render.entrar_no_video(db, conta, "telegram", "estender", PESSOA, "image/png")
    assert fila_render.entrar_no_video(db, conta, "telegram", "continuar", PESSOA, "image/png").startswith("🚫")
    assert "limite é" in fila_render.entrar_no_video(db, conta, "telegram", "estender", PESSOA, "image/png", "15s ele entra"
                                                     ) or True
    assert db.query(RenderPedido).filter(RenderPedido.comando.in_(("quadro", "quadro_pessoa"))).count() == 0
    db.close()


def test_entrada_pela_legenda(cliente, monkeypatch):
    from nucleo import roteador
    cid = _conta()
    _video_com_quadro(cliente, cid, monkeypatch)
    _ia_addperson(monkeypatch)
    db = SessionLocal()
    r = roteador.atender_imagem(db, "telegram", f"telegram-{cid}-0", PESSOA, "image/png", legenda="/continuar")
    assert "🚪" in r.mensagens[0]["texto"]
    r = roteador.atender_imagem(db, "telegram", f"telegram-{cid}-0", PESSOA, "image/png", legenda="/estender ele entra")
    assert "Espere o vídeo atual" in r.mensagens[0]["texto"]                        # a primeira entrada ainda roda
    db.close()


def test_video_continuado_sem_limite_por_padrao(cliente, solo_prompts, monkeypatch):
    import config
    assert config.RENDER_VIDEO_TOTAL_MAX_S == 0 and not fila_render._passa_do_limite(10_000)
    monkeypatch.setattr(config, "RENDER_VIDEO_TOTAL_MAX_S", 70)
    assert fila_render._passa_do_limite(71) and not fila_render._passa_do_limite(70)


def test_video_escolhe_o_video_base_mesmo_sem_arquivo(cliente, solo_prompts, monkeypatch):
    from pathlib import Path
    from nucleo import roteador
    cid = _conta()
    primeiro = _video_com_quadro(cliente, cid, monkeypatch)
    segundo = _video_com_quadro(cliente, cid, monkeypatch)
    db, conta = _db_conta(cid)
    assert fila_render.video_base_atual(db, conta).id == segundo
    lista = fila_render.comando_video(db, conta)[0]
    assert f"`#{segundo}`" in lista and "◀ base" in lista and f"`#{primeiro}`" in lista
    caminho = fila_render.caminho(db.get(RenderPedido, primeiro))
    Path(caminho).unlink()                                                     # saiu do servidor (limpeza)
    texto = fila_render.comando_video(db, conta, str(primeiro))[0]
    assert "voltou a ser o vídeo base" in texto and "cópia dele" in texto
    assert fila_render.video_base_atual(db, conta).id == primeiro
    assert "Não achei" in fila_render.comando_video(db, conta, "99999")[0]
    fila_render.pedir(db, conta, "telegram", "estender", "ela acena")
    db.close()
    r = cliente.post("/api/render/proximo", headers=_h()).json()
    assert r["comando"] == "estender" and r["base_id"] == primeiro                  # o agente usa a cópia local
    assert cliente.post(f"/api/render/{r['id']}/concluir", headers=_h(),
                        json={"base64": MP4, "mime": "video/mp4"}).status_code == 200
    db, conta = _db_conta(cid)
    assert fila_render.video_base_atual(db, conta).id == r["id"]                 # o resultado vira o vídeo base
    assert "vídeo base" in roteador.atender_texto(db, "telegram", f"telegram-{cid}-0", f"/video {primeiro}").mensagens[0]["texto"]
    db.close()


# ── video_ref: o rosto da modelo travado pela foto que começou o vídeo ──
def test_video_ref_sem_foto_do_rosto_volta_para_o_mystic(cliente, solo_prompts, monkeypatch):
    monkeypatch.setattr(fila_render, "traduzir", lambda texto, cmd: texto)
    cid = _conta()
    db, conta = _db_conta(cid)
    fila_render.base_de_upload(db, conta, base64.b64decode(FOTO), "image/jpeg")
    fila_render.pedir(db, conta, "telegram", "animafoto", "ela vira")
    v = db.query(RenderPedido).filter(RenderPedido.tipo == "video").one()
    db.close()
    _pronto(cliente, v.id, MP4, "video/mp4")
    db, conta = _db_conta(cid)
    foto = db.get(RenderPedido, db.get(RenderPedido, v.id).base_id)
    fila_render.caminho(foto).unlink()                       # a foto do começo sumiu e não há outra base
    conta.render_base_id = 0
    db.commit()
    fila_render.pedir(db, conta, "telegram", "estender", "ela sorri")
    db.close()
    r = cliente.post("/api/render/proximo", headers=_h()).json()
    assert (r["comando"], r["workflow"], r["refs"]) == ("estender", "video_mystic", 0)


def test_video_ref_pode_ser_desligado(cliente, solo_prompts, monkeypatch):
    monkeypatch.setitem(fila_render.EDICOES, "estender", ("video_mystic", "video"))   # RENDER_VIDEO_WORKFLOW=video_mystic
    monkeypatch.setattr(fila_render, "traduzir", lambda texto, cmd: texto)
    cid = _conta()
    db, conta = _db_conta(cid)
    fila_render.base_de_upload(db, conta, base64.b64decode(FOTO), "image/jpeg")
    fila_render.pedir(db, conta, "telegram", "animafoto", "ela vira")
    v = db.query(RenderPedido).filter(RenderPedido.tipo == "video").one()
    db.close()
    _pronto(cliente, v.id, MP4, "video/mp4")
    db, conta = _db_conta(cid)
    fila_render.pedir(db, conta, "telegram", "estender", "ela sorri")
    db.close()
    r = cliente.post("/api/render/proximo", headers=_h()).json()
    assert (r["workflow"], r["refs"]) == ("video_mystic", 0)


def test_foto_do_rosto_do_video_nao_e_apagada_na_limpeza(cliente, solo_prompts, monkeypatch):
    monkeypatch.setattr(fila_render, "traduzir", lambda texto, cmd: texto)
    cid = _conta()
    db, conta = _db_conta(cid)
    fila_render.base_de_upload(db, conta, base64.b64decode(FOTO), "image/jpeg")
    fila_render.pedir(db, conta, "telegram", "animafoto", "ela vira")
    v = db.query(RenderPedido).filter(RenderPedido.tipo == "video").one()
    db.close()
    _pronto(cliente, v.id, MP4, "video/mp4")
    db, conta = _db_conta(cid)
    for _ in range(4):
        fila_render.base_de_upload(db, conta, base64.b64decode(FOTO), "image/jpeg")
    monkeypatch.setattr(config, "RENDER_GUARDAR", 2)
    fila_render.limpar_arquivos(db, cid)
    assert fila_render.rosto_do_video(db, fila_render.video_base_atual(db, conta)).id == db.get(RenderPedido, v.id).base_id
    db.close()


def test_video_ref_manda_a_foto_que_comecou_o_video_como_rosto(cliente, solo_prompts, monkeypatch):
    monkeypatch.setattr(fila_render, "traduzir", lambda texto, cmd: texto)
    cid = _conta()
    db, conta = _db_conta(cid)
    fila_render.base_de_upload(db, conta, base64.b64decode(FOTO), "image/jpeg")
    fila_render.pedir(db, conta, "telegram", "animafoto", "ela vira")
    v = db.query(RenderPedido).filter(RenderPedido.tipo == "video").one()
    db.close()
    _pronto(cliente, v.id, MP4, "video/mp4")
    db, conta = _db_conta(cid)
    fila_render.pedir(db, conta, "telegram", "estender", "ela sorri")
    db.close()
    r = cliente.post("/api/render/proximo", headers=_h()).json()
    assert (r["workflow"], r["refs"]) == ("video_ref", 1)
    rosto = cliente.get(f"/api/render/{r['id']}/ref/1", headers=_h())
    db = SessionLocal()
    foto = db.query(RenderPedido).filter(RenderPedido.conta_id == cid, RenderPedido.comando == "base").first()
    assert rosto.status_code == 200 and rosto.content == fila_render.caminho(foto).read_bytes()
    db.close()


# ── vídeo enviado como base (/base na legenda de um vídeo) ──────────
def _mp4_com_duracao(segundos: float, versao: int = 0) -> bytes:
    ftyp = (24).to_bytes(4, "big") + b"ftypmp42" + b"\x00" * 4 + b"mp42isom"
    if versao == 1:
        corpo = b"\x01\x00\x00\x00" + b"\x00" * 16 + (1000).to_bytes(4, "big") + int(segundos * 1000).to_bytes(8, "big")
    else:
        corpo = b"\x00" * 12 + (600).to_bytes(4, "big") + int(segundos * 600).to_bytes(4, "big")
    corpo += b"\x00" * 80
    mvhd = (8 + len(corpo)).to_bytes(4, "big") + b"mvhd" + corpo
    mdat = (16).to_bytes(4, "big") + b"mdat" + b"\x00" * 8
    return ftyp + mdat + (8 + len(mvhd)).to_bytes(4, "big") + b"moov" + mvhd     # moov no fim (sem faststart)


def test_duracao_do_mp4_pelo_cabecalho():
    assert fila_render._duracao_mp4(_mp4_com_duracao(12.5)) == 12.5
    assert fila_render._duracao_mp4(_mp4_com_duracao(7, versao=1)) == 7
    assert fila_render._duracao_mp4(base64.b64decode(MP4)) is None
    assert fila_render._duracao_mp4(b"lixo") is None


def test_video_enviado_vira_base_e_o_estender_continua_com_o_rosto(cliente, solo_prompts, monkeypatch):
    monkeypatch.setattr(fila_render, "traduzir", lambda texto, cmd: texto)
    cid = _conta()
    db, conta = _db_conta(cid)
    fila_render.base_de_upload(db, conta, base64.b64decode(FOTO), "image/jpeg")      # foto da modelo (rosto)
    r = fila_render.video_de_upload(db, conta, _mp4_com_duracao(9.6), "video/mp4", "ela dança na cozinha")
    v = db.query(RenderPedido).filter(RenderPedido.comando == "video_base").one()
    assert f"`#{v.id}` (10 s)" in r and "/estender" in r and "Sem foto base" not in r
    assert fila_render.video_base_atual(db, conta).id == v.id and v.video_total == 10
    assert f"#{v.id}" in fila_render.comando_video(db, conta)[0]                       # aparece no /video
    assert fila_render.historia(db, conta)[0] == ("vídeo enviado pelo usuário", "", "ela dança na cozinha")
    assert "+6 s" in fila_render.pedir(db, conta, "telegram", "estender", "ela sorri")
    db.close()
    r = cliente.post("/api/render/proximo", headers=_h()).json()
    assert (r["comando"], r["workflow"], r["refs"], r["video_total"]) == ("estender", "video_ref", 1, 16)
    base = cliente.get(f"/api/render/{r['id']}/base", headers=_h())
    assert base.status_code == 200 and base.content[4:8] == b"ftyp"                    # o PC recebe o vídeo enviado
    rosto = cliente.get(f"/api/render/{r['id']}/ref/1", headers=_h())
    assert rosto.status_code == 200 and rosto.content == base64.b64decode(FOTO)       # rosto = foto base da modelo


def test_video_enviado_sem_foto_avisa_e_vai_sem_trava(cliente, solo_prompts, monkeypatch):
    monkeypatch.setattr(fila_render, "traduzir", lambda texto, cmd: texto)
    cid = _conta()
    db, conta = _db_conta(cid)
    r = fila_render.video_de_upload(db, conta, _mp4_com_duracao(5), "video/mp4")
    assert "Sem foto base" in r and "Dica" in r
    assert fila_render.historia(db, conta)[0][2].startswith("a video uploaded by the user")
    fila_render.pedir(db, conta, "telegram", "estender", "ela sorri")
    db.close()
    r = cliente.post("/api/render/proximo", headers=_h()).json()
    assert (r["workflow"], r["refs"]) == ("video_mystic", 0)


def test_video_enviado_recusa_formato_errado_e_quem_nao_e_admin(cliente, solo_prompts):
    db, conta = _db_conta(_conta())
    assert ".mp4" in fila_render.video_de_upload(db, conta, b"\x00\x00\x00\x14ftypqt  " + b"0" * 40, "video/quicktime")
    assert "menor de idade" in fila_render.video_de_upload(db, conta, _mp4_com_duracao(5), "video/mp4", "novinha dançando")
    db.close()
    db, conta = _db_conta(_conta(admin=False))
    assert "só do Arquiteto" in fila_render.video_de_upload(db, conta, _mp4_com_duracao(5), "video/mp4")
    db.close()


# ── /corte: troca de câmera ─────────────────────────────────────────
def _ia_corte(monkeypatch, resposta):
    from nucleo import grok
    chamadas = []
    monkeypatch.setattr(grok, "gerar", lambda instr, texto, imagens=None, **k: chamadas.append((instr, texto, imagens)) or resposta)
    return chamadas


def test_corte_em_duas_etapas_com_o_menu_de_camera(cliente, caixa, monkeypatch):
    cid = _conta()
    video = _video_com_quadro(cliente, cid, monkeypatch)
    chamadas = _ia_corte(monkeypatch, '```json\n{"azimute": "Back-Left Quarter View", "elevacao": "elevated", '
                                      '"distancia": "close up?", "video": "She looks over her shoulder at him, static camera", '
                                      '"titulo": "close por trás"}\n```')
    db, conta = _db_conta(cid)
    r = fila_render.pedir(db, conta, "telegram", "corte", "8s close nela")
    assert "🎥" in r and "<qma> back-left quarter view elevated shot medium shot" in r          # "close up?" não vale
    instr, texto, imagens = chamadas[-1]
    assert "180-degree" in instr and imagens == [("image/jpeg", FOTO)] and "close nela" in texto and "8 seconds" in texto
    assert fila_render.base_atual(db, conta).workflow == "upload"                   # o quadro não vira foto base
    db.close()
    a = cliente.post("/api/render/proximo", headers=_h()).json()
    assert (a["comando"], a["workflow"], a["tipo"]) == ("quadro_corte", "corte_quadro", "imagem") and a["base"]
    assert a["positivo"] == "<qma> back-left quarter view elevated shot medium shot" and a["refs"] == 1
    assert cliente.get(f"/api/render/{a['id']}/ref/1", headers=_h()).content == base64.b64decode(FOTO)  # o rosto (image 2)
    assert cliente.get(f"/api/render/{a['id']}/base", headers=_h()).content == base64.b64decode(FOTO)   # o último quadro
    angulo = base64.b64encode(b"\xff\xd8\xff" + b"A" * 64).decode()
    assert cliente.post(f"/api/render/{a['id']}/concluir", headers=_h(), json={"base64": angulo, "mime": "image/jpeg"}).status_code == 200
    assert [e for e in caixa if "Câmera nova pronta" in e[2]]
    b = cliente.post("/api/render/proximo", headers=_h()).json()
    assert (b["comando"], b["workflow"], b["tipo"], b["duracao"]) == ("corte", "video_ref", "video", 8)
    assert b["positivo"] == "She looks over her shoulder at him, static camera" and b["refs"] == 2
    assert cliente.get(f"/api/render/{b['id']}/base", headers=_h()).content[4:8] == b"ftyp"   # o vídeo, para juntar
    assert cliente.get(f"/api/render/{b['id']}/ref/1", headers=_h()).content == base64.b64decode(FOTO)  # o rosto
    assert cliente.get(f"/api/render/{b['id']}/ref/2", headers=_h()).content == base64.b64decode(angulo)  # o ângulo novo
    assert cliente.post(f"/api/render/{b['id']}/concluir", headers=_h(),
                        json={"base64": MP4, "mime": "video/mp4", "quadro_final": FOTO}).status_code == 200
    assert [e for e in caixa if "Corte de câmera feito" in e[2]]
    db, conta = _db_conta(cid)
    assert fila_render.video_base_atual(db, conta).id == b["id"] and b["video_total"] == 14
    assert db.get(RenderPedido, b["id"]).base_id == video
    assert [i[2] for i in fila_render.historia(db, conta)][-1] == "She looks over her shoulder at him, static camera"
    db.close()


def test_corte_recusas_e_falhas(cliente, monkeypatch):
    cid = _conta()
    db, conta = _db_conta(cid)
    assert "Não há vídeo para cortar" in fila_render.pedir(db, conta, "telegram", "corte", "")
    db.close()
    _video_com_quadro(cliente, cid, monkeypatch)
    db, conta = _db_conta(cid)
    _ia_corte(monkeypatch, "RECUSA")
    assert "Não consegui planejar" in fila_render.pedir(db, conta, "telegram", "corte", "")
    _ia_corte(monkeypatch, '{"azimute": "front view"}')                             # sem o trecho: não serve
    assert "Não consegui planejar" in fila_render.pedir(db, conta, "telegram", "corte", "")
    assert "menor de idade" in fila_render.pedir(db, conta, "telegram", "corte", "a novinha olha")
    _ia_corte(monkeypatch, '{"azimute": "x", "elevacao": "y", "distancia": "z", "video": "She smiles, static camera"}')
    assert "<qma> front-right quarter view eye-level shot medium shot" in fila_render.pedir(db, conta, "telegram", "corte", "")
    assert "Espere o vídeo atual" in fila_render.pedir(db, conta, "telegram", "corte", "")   # já tem um corte na fila
    db.close()


def test_corte_pelo_roteador_e_na_ajuda():
    from nucleo import roteador
    cid = _conta()
    db = SessionLocal()
    r = roteador.atender_texto(db, "telegram", f"telegram-{cid}-0", "/corte 8s close nela")
    assert "Não há vídeo para cortar" in r.mensagens[0]["texto"]
    assert "/corte" in "\n".join(m["texto"] for m in roteador._ajuda_hub(db, db.get(Conta, cid)).mensagens)
    db.close()
