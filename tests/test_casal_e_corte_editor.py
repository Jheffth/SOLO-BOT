"""Juntar casal (workflow casal: duas pessoas, cada uma de uma foto, numa foto nova, com o prompt escrito pela IA) e o
corte de câmera nos espaços do editor do Solo Camarim. Sem rede e sem IA de verdade: nucleo/fila_render.py,
routers/bella_estudio.py, nucleo/acoes_render.py e tools/solo_render/workflows/casal."""
import base64
import json
import sys
from pathlib import Path
from urllib.parse import quote

import pytest

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ / "tools" / "solo_render"))

import config  # noqa: E402
from comfy_cliente import Workflow  # noqa: E402
from database import Conta, RenderPedido, SessionLocal  # noqa: E402
from nucleo import acoes_render, fila_render, grok, roteador  # noqa: E402
from routers import bella_estudio  # noqa: E402

PASTA_WF = RAIZ / "tools" / "solo_render" / "workflows"
JPEG = b"\xff\xd8\xff" + b"0" * 64
OUTRA = b"\xff\xd8\xff" + b"1" * 64
MP4 = b"\x00\x00\x00\x18ftypmp42" + b"0" * 64
PROMPT = ("Picture 1 is a woman with long dark curly hair and glasses. Picture 2 is a tall man with a short beard. Create "
          "one photorealistic photo of the two of them together, hugging on a beach at sunset. Keep the exact same face, "
          "hair and body of each person from their reference. Sharp focus, natural skin texture.")
CORTE = json.dumps({"azimute": "right side view", "elevacao": "eye-level shot", "distancia": "close-up",
                    "video": "She keeps smiling and turns her face to the camera, static camera", "titulo": "close de lado"})


class IA:
    def __init__(self, resposta=PROMPT):
        self.resposta, self.chamadas = resposta, []

    def __call__(self, instrucao, entrada, **k):
        self.chamadas.append((instrucao, entrada, k))
        return self.resposta


@pytest.fixture()
def ia(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "RENDER_TOKEN", "tok-render")
    monkeypatch.setattr(config, "RENDER_DIR", str(tmp_path / "render"))
    monkeypatch.setattr(config, "RENDER_NUVEM_ESTUDIO", False)
    falsa = IA()
    monkeypatch.setattr(grok, "gerar", falsa)
    bella_estudio._JANELAS.clear()
    return falsa


@pytest.fixture()
def admin(cliente, ia):
    r = cliente.post("/api/auth/cadastro", json={"nome": "arq", "usuario": "arq", "email": "arquiteto@solo.dev", "senha": "senha-forte-1"})
    assert r.status_code == 200, r.text
    chave = cliente.post("/api/conta/bella").json()["chave"]
    cliente.post("/api/auth/sair")
    db = SessionLocal()
    conta = db.query(Conta).filter(Conta.usuario == "arq").one()
    conta.render_auto = True
    db.commit()
    yield cliente, {"X-Bella-Chave": chave}, db, conta
    db.close()


def _base(db, conta, conteudo=JPEG):
    p = RenderPedido(conta_id=conta.id, workflow="modelo", comando="modelo", tipo="imagem", prompt_solo_id="",
                     usuario_solo_id="", positivo="x", titulo="foto da modelo", status="pronto")
    db.add(p)
    db.flush()
    fila_render._guardar(p, conteudo, "image/jpeg")
    conta.render_base_id = p.id
    db.commit()
    return p


def _ultimo(db):
    db.expire_all()
    return db.query(RenderPedido).order_by(RenderPedido.id.desc()).first()


# ══ O workflow ══════════════════════════════════════════════════════
def test_workflow_casal_segue_o_qwen21_casal_2_pessoas():
    wf = Workflow(PASTA_WF / "casal")
    api = wf.api
    assert wf.tipo_saida == "imagem" and wf.precisa_de_base() and wf.referencias() == ["ref1"]
    assert api["1"]["inputs"]["unet_name"] == "qwen_image_2.1_bf16.safetensors"
    assert not [n for n in api.values() if n["class_type"] == "LoraLoaderModelOnly"]       # LoRAs desligadas, como no original
    assert api["4"]["inputs"]["model"] == ["1", 0] and api["10"]["inputs"]["model"] == ["4", 0]
    assert (api["10"]["inputs"]["steps"], api["10"]["inputs"]["cfg"], api["10"]["inputs"]["sampler_name"],
            api["10"]["inputs"]["scheduler"]) == (25, 1.0, "euler", "simple")
    no = api["9"]["inputs"]
    assert no["resolution"] == 1024 and no["images.image_1"] == ["7", 0] and no["images.image_2"] == ["8", 0]
    # a foto sai sempre em pé (4:7), mesmo quando a pessoa 1 é um recorte estreito feito com a tesoura do editor
    assert api["13"]["class_type"] == "EmptyHunyuanImageLatent" and api["10"]["inputs"]["latent_image"] == ["13", 0]
    assert (api["13"]["inputs"]["width"], api["13"]["inputs"]["height"]) == (1536, 2688)     # o nó gera a METADE: 768x1344
    pronto, usados = wf.montar({"imagem": "solo_render/base_9.jpg", "ref1": "solo_render/ref1_9.jpg", "positivo": PROMPT})
    assert pronto["7"]["inputs"]["image"] == "solo_render/base_9.jpg" and pronto["8"]["inputs"]["image"] == "solo_render/ref1_9.jpg"
    assert pronto["9"]["inputs"]["prompt"] == PROMPT and "merged faces" in pronto["9"]["inputs"]["negative_prompt"]
    assert isinstance(pronto["10"]["inputs"]["seed"], int) and "__" not in json.dumps(pronto)
    inv = json.loads((RAIZ / "tools" / "solo_render" / "nuvem" / "inventario.json").read_text(encoding="utf-8"))
    assert "casal" in inv["workflows"] and inv["faltando"] == {}


# ══ Estúdio: foto base + a foto da outra pessoa ═════════════════════
def test_juntar_casal_no_estudio_a_ia_monta_o_prompt(admin, monkeypatch):
    _c, _h, db, conta = admin
    ia = grok.gerar
    assert "Não há foto base" in fila_render.juntar_casal(db, conta, "bella", OUTRA, "image/jpeg", "abraçados na praia")
    base = _base(db, conta)
    r = fila_render.juntar_casal(db, conta, "bella", OUTRA, "image/jpeg", "abraçados na praia ao pôr do sol")
    p = _ultimo(db)
    assert (p.workflow, p.comando, p.tipo, p.base_id, p.positivo, p.canal) == ("casal", "casal", "imagem", base.id, PROMPT, "bella")
    assert p.titulo == "casal: abraçados na praia ao pôr do sol" and "👫" in r and "foto base" in r
    assert fila_render._arquivo_ref(p, 1).read_bytes() == OUTRA
    instrucao, entrada, k = ia.chamadas[-1]
    assert instrucao == fila_render.INSTRUCAO_CASAL and "abraçados na praia" in entrada
    assert [base64.b64decode(b) for _m, b in k["imagens"]] == [JPEG, OUTRA]            # Picture 1 = a base, Picture 2 = a enviada
    # pronta, a foto do casal vira a foto base (para animar)
    pego = fila_render.reservar(db, "local")
    assert pego.id == p.id
    fila_render.concluir(db, p.id, base64.b64encode(JPEG).decode(), "image/jpeg")
    db.refresh(conta)
    assert conta.render_base_id == p.id
    # com "!" o texto vai como está, sem IA
    antes = len(ia.chamadas)
    fila_render.juntar_casal(db, conta, "bella", OUTRA, "image/jpeg", "!Picture 1 and Picture 2 kiss")
    assert _ultimo(db).positivo == "Picture 1 and Picture 2 kiss" and len(ia.chamadas) == antes
    # recusas e falhas não criam pedido
    total = db.query(RenderPedido).count()
    monkeypatch.setattr(grok, "gerar", IA("RECUSA: a pessoa parece menor de idade"))
    assert "menor de idade" in fila_render.juntar_casal(db, conta, "bella", OUTRA, "image/jpeg", "juntos")
    monkeypatch.setattr(grok, "gerar", IA(None))
    assert "IA não conseguiu" in fila_render.juntar_casal(db, conta, "bella", OUTRA, "image/jpeg", "juntos")
    assert "menor de idade" in fila_render.juntar_casal(db, conta, "bella", OUTRA, "image/jpeg", "ela é uma criança")
    assert "JPG, PNG ou WebP" in fila_render.juntar_casal(db, conta, "bella", MP4, "video/mp4", "juntos")
    assert db.query(RenderPedido).count() == total
    comum = Conta(nome="Comum", usuario="c9", senha_hash="x")
    assert "🔒" in fila_render.juntar_casal(db, comum, "bella", OUTRA, "image/jpeg", "juntos")


def test_botao_juntar_casal_no_estudio_vem_do_manifesto(admin):
    c, h, db, conta = admin
    base = _base(db, conta)
    acoes = {a["id"]: a for a in c.get("/api/bella/estudio/acoes", headers=h).json()["acoes"]}
    acao = acoes["wf:casal"]
    assert (acao["nome"], acao["como"], acao["workflow"], acao["tipo"]) == ("Juntar casal", "workflow", "casal", "imagem")
    assert acao["pede"]["base"] == "foto" and acao["pede"]["foto"] is True and acao["pede"]["texto"] == "opcional"
    assert acoes_render.do_workflow("casal")["pede"]["foto"] is True
    img = {**h, "Content-Type": "image/jpeg"}
    assert c.post("/api/bella/estudio/workflow/casal", headers=h).status_code == 422       # faltou a foto da outra pessoa
    r = c.post("/api/bella/estudio/workflow/casal?destino=nuvem", content=OUTRA,
               headers={**img, "X-Bella-Descricao": quote("dançando na sala")}).json()
    p = _ultimo(db)
    assert r["ok"] is True and r["pedido"]["comando"] == "casal" and r["pedido"]["destino"] == "nuvem"
    assert (p.workflow, p.base_id, p.destino, p.positivo) == ("casal", base.id, "nuvem", PROMPT)


def test_legenda_casal_no_chat(admin):
    _c, _h, db, conta = admin
    from database import CanalVinculo
    db.add(CanalVinculo(conta_id=conta.id, canal="telegram", origem="tg-1"))
    db.commit()
    base = _base(db, conta)
    r = roteador.atender_imagem(db, "telegram", "tg-1", OUTRA, "image/jpeg", legenda="/casal nuvem na cozinha").mensagens[0]["texto"]
    p = _ultimo(db)
    assert "👫" in r and (p.comando, p.base_id, p.destino, p.titulo) == ("casal", base.id, "nuvem", "casal: na cozinha")
    assert "/casal" in roteador.atender_texto(db, "telegram", "tg-1", "/casal").mensagens[0]["texto"]


# ══ Editor: dois quadros capturados viram a foto do casal no projeto ═
def test_juntar_casal_pelo_editor_e_rascunho(admin):
    c, h, db, conta = admin
    base = _base(db, conta)
    img = {**h, "Content-Type": "image/jpeg"}
    segunda = c.post("/api/bella/estudio/trecho/quadro", content=OUTRA, headers=img).json()["id"]
    assert c.post("/api/bella/estudio/casal?pessoa2=999999", content=JPEG, headers=img).status_code == 404
    assert c.post(f"/api/bella/estudio/casal?pessoa2={base.id}", content=JPEG, headers=img).status_code == 404   # não é quadro do editor
    r = c.post(f"/api/bella/estudio/casal?pessoa2={segunda}", content=JPEG,
               headers={**img, "X-Bella-Descricao": quote("os dois se beijando")}).json()
    p = _ultimo(db)
    assert r["ok"] is True and r["pedido"]["comando"] == "casal" and r["pedido"]["rascunho"] is True
    assert (p.workflow, p.canal, p.positivo) == ("casal", fila_render.RASCUNHO, PROMPT)
    primeira = db.get(RenderPedido, p.base_id)
    assert (primeira.comando, primeira.workflow) == ("quadro", "upload") and fila_render.caminho(primeira).read_bytes() == JPEG
    assert fila_render._arquivo_ref(p, 1).read_bytes() == OUTRA
    assert [base64.b64decode(b) for _m, b in grok.gerar.chamadas[-1][2]["imagens"]] == [JPEG, OUTRA]
    # pronta: NÃO vira a foto base (só volta para o projeto) e aparece no estado para o Camarim baixar
    fila_render.reservar(db, "local")
    fila_render.concluir(db, p.id, base64.b64encode(JPEG).decode(), "image/jpeg")
    db.refresh(conta)
    assert conta.render_base_id == base.id
    estado = c.get("/api/bella/estudio/estado", headers=h).json()
    item = next(x for x in estado["resultados"] if x["id"] == p.id)
    assert item["comando"] == "casal" and item["rascunho"] is True and item["tem_arquivo"] is True
    galeria = c.get("/api/bella/estudio/resultados", headers=h).json()["itens"]
    assert p.id not in [x["id"] for x in galeria]                                  # rascunho não entra na Galeria
    assert c.post("/api/bella/estudio/casal?pessoa2=1", headers=h).status_code == 422   # sem o quadro da primeira pessoa


# ══ Editor: corte de câmera num espaço vazio ════════════════════════
def test_corte_de_camera_no_espaco_do_editor(admin, monkeypatch):
    c, h, db, conta = admin
    monkeypatch.setattr(grok, "gerar", IA(CORTE))
    img = {**h, "Content-Type": "image/jpeg"}
    r = c.post("/api/bella/estudio/trecho?modo=corte&duracao=5&destino=nuvem", content=JPEG,
               headers={**img, "X-Bella-Descricao": quote("close no rosto dela")}).json()
    etapa = _ultimo(db)
    assert r["ok"] is True and r["pedido"]["comando"] == "quadro_corte" and r["pedido"]["rascunho"] is True
    assert (etapa.workflow, etapa.comando, etapa.tipo, etapa.canal, etapa.destino) == ("corte_quadro", "quadro_corte", "imagem", fila_render.RASCUNHO, "nuvem")
    assert etapa.positivo == "<qma> right side view eye-level shot close-up"
    quadro = db.get(RenderPedido, etapa.base_id)
    assert quadro.comando == "quadro" and fila_render.caminho(quadro).read_bytes() == JPEG   # parte do quadro de antes do espaço
    assert grok.gerar.chamadas[-1][0] == fila_render.INSTRUCAO_CORTE
    # a câmera nova fica pronta: o trecho entra na fila sozinho, anima o ângulo novo e aponta para a 1ª etapa
    assert fila_render.reservar(db, "nuvem").id == etapa.id
    fila_render.concluir(db, etapa.id, base64.b64encode(OUTRA).decode(), "image/jpeg")
    trecho = _ultimo(db)
    assert (trecho.comando, trecho.tipo, trecho.canal, trecho.destino, trecho.base_id, trecho.duracao) == (
        fila_render.TRECHO, "video", fila_render.RASCUNHO, "nuvem", etapa.id, 5)
    assert trecho.positivo.endswith("static camera") and fila_render.origem_do_trecho(trecho) == etapa.id
    assert fila_render.origem_do_trecho(etapa) is None
    db.refresh(conta)
    assert conta.render_base_id is None                                         # o quadro do ângulo novo não vira foto base
    pego = fila_render.reservar(db, "nuvem")
    assert pego.id == trecho.id and fila_render.arquivo_da_base(db, trecho.id).read_bytes() == OUTRA
    fila_render.concluir(db, trecho.id, base64.b64encode(MP4).decode(), "video/mp4")
    db.refresh(conta)
    assert conta.render_video_id is None                                        # rascunho: não vira o vídeo base
    item = next(x for x in c.get("/api/bella/estudio/estado", headers=h).json()["resultados"] if x["id"] == trecho.id)
    assert item["comando"] == "trecho" and item["de"] == etapa.id and item["rascunho"] is True
    # a IA não respondeu: nada entra na fila
    monkeypatch.setattr(grok, "gerar", IA(None))
    total = db.query(RenderPedido).filter(RenderPedido.comando == "quadro_corte").count()
    ruim = c.post("/api/bella/estudio/trecho?modo=corte&duracao=5", content=JPEG, headers=img).json()
    assert ruim["ok"] is False and "planejar o corte" in ruim["texto"]
    assert db.query(RenderPedido).filter(RenderPedido.comando == "quadro_corte").count() == total
    # os outros modos continuam sem o campo "de"
    monkeypatch.setattr(grok, "gerar", IA("she walks to the window"))
    cont = c.post("/api/bella/estudio/trecho?modo=continuar&duracao=4", content=JPEG, headers=img).json()
    assert cont["ok"] is True and cont["pedido"]["comando"] == "trecho" and cont["pedido"]["de"] is None
