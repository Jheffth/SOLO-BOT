"""Dançar com o Wan Animate 2 (workflow danca2, comando /danca2): só na nuvem, com o texto estruturado escrito pela IA.
Sem rede e sem IA de verdade: nucleo/fila_render.py, nucleo/roteador.py e tools/solo_render/workflows/danca2."""
import base64
import json
import sys
from datetime import datetime
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ / "tools" / "solo_render"))

import config  # noqa: E402
import database  # noqa: E402
from comfy_cliente import ErroComfy, Workflow  # noqa: E402
from database import CanalVinculo, Conta, RenderPedido, SessionLocal  # noqa: E402
from nucleo import fila_render, grok, roteador  # noqa: E402

PASTA_WF = RAIZ / "tools" / "solo_render" / "workflows"
TOKEN = "tok-render"
JPG = b"\xff\xd8\xff" + b"0" * 64
MP4 = b"\x00\x00\x00\x18ftypmp42" + b"0" * 64
TEXTO_DA_IA = ("Character Description: adult woman with long dark curly hair, round glasses and a white satin dress.\n"
               "Background description: A dark studio lit by pink and blue neon tubes, with a reflective floor.")


# ══ O workflow e o manifesto ════════════════════════════════════════
def test_manifesto_do_danca2_e_so_nuvem_e_segue_o_template_base():
    wf = Workflow(PASTA_WF / "danca2")
    assert wf.manifesto["so_nuvem"] is True and wf.manifesto["acertar_cor"] is False and wf.tipo_saida == "video"
    assert fila_render.so_nuvem("danca2") and not fila_render.so_nuvem("danca") and not fila_render.so_nuvem("danca_nuvem")
    assert not fila_render.so_nuvem(None) and not fila_render.so_nuvem("video_ref")
    assert wf.referencias() == ["video_entrada"] and wf.precisa_de_base()
    api = wf.api
    # a prévia lado a lado do template saiu: só o vídeo final é salvo
    assert [n for n, d in api.items() if d["class_type"] == "SaveVideo"] == ["246"] and not [n for n in api if n.startswith("291:")]
    # modelo bf16 e sem economia de memória; o resto é o do template (lcm, 6 passos, shift 5, trechos de 81 quadros)
    assert api["672:578"]["inputs"]["unet_name"] == "wan_animate_2_bf16.safetensors"
    assert api["672:594"]["inputs"]["device"] == "gpu" and api["672:594"]["inputs"]["dtype"] == "default"
    assert api["672:579"]["inputs"] == {"lora_name": "lightx2v_I2V_14B_480p_cfg_step_distill_rank64_bf16.safetensors",
                                        "strength_model": 1, "model": ["672:578", 0]}
    assert api["672:580"]["inputs"]["clip_name"] == "umt5_xxl_fp8_e4m3fn_scaled.safetensors"
    assert api["672:584"]["inputs"]["vae_name"] == "Wan2_1_VAE_bf16.safetensors"
    assert (api["672:591"]["inputs"]["steps"], api["672:591"]["inputs"]["scheduler"]) == (6, "simple")
    assert api["672:593"]["inputs"]["sampler_name"] == "lcm" and api["672:592"]["inputs"]["shift"] == 5
    assert api["672:635"]["inputs"]["value"] == 81
    # 720x1280 vertical
    assert (api["672:600"]["inputs"]["resize_type.width"], api["672:600"]["inputs"]["resize_type.height"]) == (720, 1280)
    # o loop automático do template continua (vídeo de qualquer duração) e o som vem do vídeo de referência
    assert {"StartLoop", "EndLoop"} <= {d["class_type"] for d in api.values()}
    assert api["672:245"]["inputs"]["audio"] == ["672:288", 1] and api["672:288"]["inputs"]["video"] == ["700", 0]
    # o limite de duração corta o vídeo (imagem e som) logo depois de carregar
    assert api["700"]["class_type"] == "Video Slice" and api["700"]["inputs"]["video"] == ["240", 0]
    assert api["672:595"]["inputs"]["video"] == ["700", 0]


def test_danca2_monta_com_foto_video_texto_e_duracao():
    wf = Workflow(PASTA_WF / "danca2")
    pronto, usados = wf.montar({"imagem": "solo_render/base_9.png", "video_entrada": "solo_render/ref1_9.mp4",
                                "positivo": TEXTO_DA_IA, "duracao": 8})
    assert pronto["189"]["inputs"]["image"] == "solo_render/base_9.png" and pronto["240"]["inputs"] == {"file": "solo_render/ref1_9.mp4"}
    assert pronto["672:582"]["inputs"]["text"] == TEXTO_DA_IA and "\n" in pronto["672:582"]["inputs"]["text"]
    assert pronto["700"]["inputs"]["duration"] == 8 and usados["duracao"] == 8
    assert isinstance(pronto["672:597"]["inputs"]["noise_seed"], int)
    padrao, _ = wf.montar({"imagem": "a", "video_entrada": "b", "positivo": TEXTO_DA_IA})
    assert padrao["700"]["inputs"]["duration"] == fila_render.DANCA_MAX_S == 30           # o limite atual da dança
    assert wf.montar({"imagem": "a", "video_entrada": "b", "positivo": TEXTO_DA_IA, "duracao": 99})[0]["700"]["inputs"]["duration"] == 30
    with pytest.raises(ErroComfy, match="obrigatório"):
        wf.montar({"imagem": "a", "video_entrada": "b"})                                  # sem o texto estruturado
    assert "__" not in json.dumps(pronto)                                                 # nenhum marcador sobrou


def test_danca_e_danca_nuvem_nao_mudaram():
    assert fila_render.EDICOES["danca"] == ("danca", "video") and fila_render.WORKFLOW_NA_NUVEM == {"danca": "danca_nuvem"}
    assert "so_nuvem" not in Workflow(PASTA_WF / "danca").manifesto and "so_nuvem" not in Workflow(PASTA_WF / "danca_nuvem").manifesto
    assert fila_render.workflow_do_destino("danca2", "local") == "danca2" == fila_render.workflow_do_destino("danca2", "nuvem")


# ══ O pedido ════════════════════════════════════════════════════════
class IA:
    """A IA de mentira: guarda o que recebeu e devolve o que o teste mandar."""

    def __init__(self, resposta=TEXTO_DA_IA):
        self.resposta, self.chamadas = resposta, []

    def __call__(self, instrucao, entrada, **k):
        self.chamadas.append((instrucao, entrada, k))
        return self.resposta


@pytest.fixture()
def banco(monkeypatch, tmp_path):
    """O banco limpo com a conta do Arquiteto. Nos testes que usam a API, peça `cliente` ANTES (ele recria as tabelas)."""
    database.Base.metadata.drop_all(bind=database.engine)
    database.Base.metadata.create_all(bind=database.engine)
    monkeypatch.setattr(config, "RENDER_TOKEN", TOKEN)
    monkeypatch.setattr(config, "RENDER_DIR", str(tmp_path / "render"))
    monkeypatch.setattr(config, "RENDER_TENTATIVAS", 3)
    ia = IA()
    monkeypatch.setattr(grok, "gerar", ia)
    db = SessionLocal()
    conta = Conta(nome="Arquiteto", usuario=f"u{datetime.utcnow().timestamp()}", senha_hash="x", admin=True, render_auto=True)
    db.add(conta)
    db.commit()
    db.add(CanalVinculo(conta_id=conta.id, canal="telegram", origem=f"telegram-{conta.id}-0"))
    db.commit()
    yield db, conta, ia
    db.close()


def _foto(db, conta, **k):
    p = RenderPedido(conta_id=conta.id, workflow="modelo", comando="modelo", tipo="imagem", prompt_solo_id="",
                     usuario_solo_id="", positivo="x", titulo="foto da modelo", status="pronto", **k)
    db.add(p)
    db.flush()
    fila_render._guardar(p, JPG, "image/jpeg")
    conta.render_base_id = p.id
    db.commit()
    return p


def _ultimo(db):
    return db.query(RenderPedido).order_by(RenderPedido.id.desc()).first()


def _h():
    return {"X-Render-Token": TOKEN}


def test_danca2_vai_sempre_para_a_nuvem(banco):
    db, conta, ia = banco
    foto = _foto(db, conta)
    origem = f"telegram-{conta.id}-0"
    assert fila_render.destino_da_conta(conta) == "local"
    # padrão da conta = local: vai para a nuvem do mesmo jeito, e a resposta avisa
    r = roteador.atender_video(db, "telegram", origem, MP4, "video/mp4", legenda="/danca2 num estúdio com luz neon").mensagens[0]["texto"]
    p = _ultimo(db)
    assert (p.workflow, p.comando, p.tipo, p.destino, p.base_id) == ("danca2", "danca2", "video", "nuvem", foto.id)
    assert p.positivo == TEXTO_DA_IA and p.titulo == "num estúdio com luz neon"
    assert r.startswith("☁️ 💃 Dancinha (Animate 2)") and "GPU da nuvem" in r and "O Dançar com Animate 2 roda só na nuvem." in r
    assert fila_render._arquivo_ref(p, 1).suffix == ".mp4"                       # o vídeo de referência foi guardado
    # "local" no texto: idem, e o "local" não vira cenário
    r = roteador.atender_video(db, "telegram", origem, MP4, "video/mp4", legenda="/danca2 local 8s na praia").mensagens[0]["texto"]
    p = _ultimo(db)
    assert (p.destino, p.duracao, p.titulo) == ("nuvem", 8, "na praia") and "roda só na nuvem" in r
    assert "USER SCENE (Portuguese): na praia" == ia.chamadas[-1][1]
    # com "nuvem" pedido (ou com o padrão da conta em nuvem), não há o que avisar
    r = roteador.atender_video(db, "telegram", origem, MP4, "video/mp4", legenda="/dança2 nuvem").mensagens[0]["texto"]
    assert _ultimo(db).destino == "nuvem" and "roda só na nuvem" not in r and r.startswith("☁️ 💃")
    conta.render_destino = "nuvem"
    db.commit()
    r = fila_render.dancar2(db, conta, "telegram", MP4, "video/mp4", "")
    assert "roda só na nuvem" not in r and _ultimo(db).destino == "nuvem"
    # qualquer RenderPedido de danca2, criado por onde for, cai na nuvem
    solto = RenderPedido(conta_id=conta.id, workflow="danca2", comando="danca2", tipo="video", prompt_solo_id="",
                         usuario_solo_id="", positivo="x", destino="local")
    db.add(solto)
    db.commit()
    assert solto.destino == "nuvem"
    # o /danca comum continua indo para onde a conta manda
    conta.render_destino = "local"
    db.commit()
    roteador.atender_video(db, "telegram", origem, MP4, "video/mp4", legenda="/danca")
    assert (_ultimo(db).workflow, _ultimo(db).destino) == ("danca", "local")


def test_texto_estruturado_com_e_sem_cenario(banco):
    db, conta, ia = banco
    _foto(db, conta)
    # sem cenário: a IA descreve o lugar da própria foto
    fila_render.dancar2(db, conta, "telegram", MP4, "video/mp4", "")
    instrucao, entrada, k = ia.chamadas[-1]
    assert entrada.startswith("USER SCENE: none") and "Character Description:" in instrucao and "Background description:" in instrucao
    assert k["imagens"] == [("image/jpeg", base64.b64encode(JPG).decode())]      # a IA vê a foto de quem dança
    assert _ultimo(db).titulo == "dancinha (Animate 2)" and _ultimo(db).positivo == TEXTO_DA_IA
    # com cenário: vai o pedido do usuário
    fila_render.dancar2(db, conta, "telegram", MP4, "video/mp4", "12s num estúdio com luz neon")
    assert ia.chamadas[-1][1] == "USER SCENE (Portuguese): num estúdio com luz neon" and _ultimo(db).duracao == 12
    # a resposta da IA é arrumada no formato exato de duas linhas (sem cercas, sem linhas a mais)
    ia.resposta = "```\ncharacter description:   a tall adult man in a black suit \n\n background Description: a rooftop at dusk \n```"
    fila_render.dancar2(db, conta, "telegram", MP4, "video/mp4", "num terraço")
    assert _ultimo(db).positivo == "Character Description: a tall adult man in a black suit\nBackground description: a rooftop at dusk"
    # fora do formato, ou sem resposta: não entra na fila
    antes = _ultimo(db).id
    for ruim in ("A woman dancing in a studio.", "", None, "Background description: só o fundo"):
        ia.resposta = ruim
        assert "não conseguiu descrever a foto" in fila_render.dancar2(db, conta, "telegram", MP4, "video/mp4", "num terraço")
    assert _ultimo(db).id == antes
    # "!" = o texto já vem pronto, e a IA nem é chamada
    chamadas = len(ia.chamadas)
    pronto = "! Character Description: adult woman in a red dress\nBackground description: an empty white room"
    assert "na fila" in fila_render.dancar2(db, conta, "telegram", MP4, "video/mp4", pronto)
    assert _ultimo(db).positivo == "Character Description: adult woman in a red dress\nBackground description: an empty white room"
    assert "duas linhas" in fila_render.dancar2(db, conta, "telegram", MP4, "video/mp4", "! a woman dancing")
    assert len(ia.chamadas) == chamadas
    assert fila_render.texto_do_animate2("qualquer coisa") is None


def test_filtro_de_conteudo_do_danca2(banco):
    db, conta, ia = banco
    _foto(db, conta)
    # termo de menor no cenário: recusado antes de a IA ser chamada
    assert "menor de idade" in fila_render.dancar2(db, conta, "telegram", MP4, "video/mp4", "uma novinha de 15 anos na escola")
    assert ia.chamadas == [] and _ultimo(db).comando != "danca2"
    # a IA vê um menor ou uma pessoa real na foto: recusa com o motivo
    ia.resposta = "RECUSA: a pessoa da foto parece menor de idade"
    r = fila_render.dancar2(db, conta, "telegram", MP4, "video/mp4", "na praia")
    assert r.startswith("🚫") and "parece menor de idade" in r and _ultimo(db).comando != "danca2"
    ia.resposta = "RECUSA: é uma pessoa famosa"
    assert "pessoa famosa" in fila_render.dancar2(db, conta, "telegram", MP4, "video/mp4", "")
    # termo de menor no texto que a IA devolveu: também não entra
    ia.resposta = "Character Description: a 15 year old girl in a school uniform\nBackground description: a classroom"
    assert "menor de idade" in fila_render.dancar2(db, conta, "telegram", MP4, "video/mp4", "")
    assert _ultimo(db).comando != "danca2"
    # e as recusas de sempre
    assert ".mp4" in fila_render.dancar2(db, conta, "telegram", JPG, "image/jpeg", "")
    comum = Conta(nome="Comum", usuario="comum", senha_hash="x")
    assert "🔒" in fila_render.dancar2(db, comum, "telegram", MP4, "video/mp4", "")


def test_danca2_precisa_de_uma_foto_pronta(banco):
    db, conta, ia = banco
    sem = fila_render.dancar2(db, conta, "telegram", MP4, "video/mp4", "")
    assert "Não há foto de quem vai dançar" in sem and ia.chamadas == []
    assert "legenda `/danca2`" in roteador.atender_texto(db, "telegram", f"telegram-{conta.id}-0", "/danca2").mensagens[0]["texto"]
    # a foto escolhida no Camarim vale só para esta dança (não vira vídeo base)
    base = _foto(db, conta)
    outra = RenderPedido(conta_id=conta.id, workflow="upload", comando="quadro", tipo="imagem", prompt_solo_id="",
                         usuario_solo_id="", positivo="", status="pronto")
    db.add(outra)
    db.flush()
    fila_render._guardar(outra, JPG, "image/jpeg")
    db.commit()
    assert "na fila" in fila_render.dancar2(db, conta, "bella", MP4, "video/mp4", "", foto_id=outra.id)
    p = _ultimo(db)
    assert p.base_id == outra.id and fila_render.avulso(p) and p.destino == "nuvem"
    assert "Não achei essa foto" in fila_render.dancar2(db, conta, "bella", MP4, "video/mp4", "", foto_id=99999)
    fila_render.dancar2(db, conta, "telegram", MP4, "video/mp4", "")
    assert _ultimo(db).base_id == base.id and not fila_render.avulso(_ultimo(db))


def test_agente_do_pc_nunca_recebe_danca2_e_o_da_nuvem_recebe_tudo(cliente, banco):
    db, conta, ia = banco
    foto = _foto(db, conta)
    fila_render.dancar2(db, conta, "telegram", MP4, "video/mp4", "local num estúdio")
    pid = _ultimo(db).id
    assert cliente.post("/api/render/proximo", headers=_h(), json={"destino": "local"}).status_code == 204
    pego = cliente.post("/api/render/proximo", headers=_h(), json={"destino": "nuvem"}).json()
    assert (pego["id"], pego["workflow"], pego["comando"], pego["refs"], pego["base_id"]) == (pid, "danca2", "danca2", 1, foto.id)
    assert pego["positivo"] == TEXTO_DA_IA
    ref = cliente.get(f"/api/render/{pid}/ref/1", headers=_h())
    assert ref.headers["content-type"] == "video/mp4" and ref.content == MP4
    assert cliente.get(f"/api/render/{pid}/base", headers=_h()).content == JPG
    assert cliente.post(f"/api/render/{pid}/concluir", headers=_h(),
                        json={"base64": base64.b64encode(MP4).decode(), "mime": "video/mp4"}).status_code == 200
    db.expire_all()
    assert db.get(Conta, conta.id).render_video_id == pid                       # a dança pronta vira o vídeo base


def test_render_local_n_e_recusado_e_oferece_o_animate1(banco):
    db, conta, ia = banco
    _foto(db, conta)
    fila_render.dancar2(db, conta, "telegram", MP4, "video/mp4", "")
    pid = _ultimo(db).id
    r = fila_render.comando(db, conta, f"local {pid}")
    assert "O Dançar com Animate 2 roda só na nuvem." in r and f"/render danca {pid}" in r and "Animate 1" in r
    db.expire_all()
    p = db.get(RenderPedido, pid)
    assert (p.destino, p.workflow, p.status) == ("nuvem", "danca2", "pendente")          # nada mudou
    assert "mudou" in fila_render.comando(db, conta, f"nuvem {pid}")                       # para a nuvem pode sempre
    assert "Diga qual" in fila_render.comando(db, conta, "danca")
    assert "Não achei" in fila_render.comando(db, conta, "danca 99999")
    outro = RenderPedido(conta_id=conta.id, workflow="modelo", comando="modelo", prompt_solo_id="p", usuario_solo_id="7", positivo="a")
    db.add(outro)
    db.commit()
    assert "não é um Dançar com Animate 2" in fila_render.comando(db, conta, f"danca {outro.id}")


def test_nuvem_falhou_o_pedido_fica_e_e_refeito_com_o_animate1_no_pc(cliente, banco, caixa):
    db, conta, ia = banco
    foto = _foto(db, conta)
    fila_render.dancar2(db, conta, "telegram", MP4, "video/mp4", "8s num estúdio com luz neon")
    pid = _ultimo(db).id
    assert cliente.post("/api/render/proximo", headers=_h(), json={"destino": "nuvem"}).json()["id"] == pid
    erro = "a nuvem (Modal) recusou o pedido (HTTP 503): spend limit. Se o crédito do mês da Modal acabou..."
    r = cliente.post(f"/api/render/{pid}/falhar", headers=_h(), json={"erro": erro, "definitivo": True}).json()
    assert (r["status"], r["tentativas"]) == ("erro", 1)
    aviso = [e[2] for e in caixa if e[0] == "telegram"][-1]
    assert "dancinha (Animate 2)" in aviso and "spend limit" in aviso and "na nuvem" in aviso
    assert f"/render danca {pid}" in aviso and "Animate 1" in aviso and "mesma foto e o mesmo vídeo" in aviso
    assert f"/render local {pid}" not in aviso                                   # no PC o Animate 2 não existe
    # outro pedido termina e a faxina roda: o vídeo de referência do pedido com erro continua guardado
    fila_render.limpar_arquivos(db, conta.id)
    db.expire_all()
    assert fila_render._arquivo_ref(db.get(RenderPedido, pid), 1)
    # /render danca N: o mesmo pedido vira um /danca (Animate 1) no PC, com a mesma foto e o mesmo vídeo
    r = fila_render.comando(db, conta, f"danca {pid}")
    assert r.startswith("🖥️") and "Animate 1" in r and "mesma foto e o mesmo vídeo" in r
    db.expire_all()
    p = db.get(RenderPedido, pid)
    assert (p.workflow, p.comando, p.destino, p.status, p.tentativas, p.erro, p.base_id) == ("danca", "danca", "local", "pendente", 0, None, foto.id)
    assert p.positivo == "" and p.duracao == 8
    assert cliente.post("/api/render/proximo", headers=_h(), json={"destino": "nuvem"}).status_code == 204
    pego = cliente.post("/api/render/proximo", headers=_h(), json={"destino": "local"}).json()
    assert (pego["id"], pego["workflow"], pego["refs"], pego["base_id"], pego["duracao"]) == (pid, "danca", 1, foto.id, 8)
    assert cliente.get(f"/api/render/{pid}/ref/1", headers=_h()).content == MP4
    assert "rodando agora" in fila_render.comando(db, conta, f"danca {pid}") or "não é um Dançar" in fila_render.comando(db, conta, f"danca {pid}")


def test_refazer_com_animate1_sem_o_video_guardado(banco):
    db, conta, ia = banco
    _foto(db, conta)
    fila_render.dancar2(db, conta, "telegram", MP4, "video/mp4", "")
    p = _ultimo(db)
    fila_render._arquivo_ref(p, 1).unlink()
    assert "já saiu do servidor" in fila_render.comando(db, conta, f"danca {p.id}")
    db.expire_all()
    assert db.get(RenderPedido, p.id).workflow == "danca2"


def test_avisos_e_ajuda_do_danca2(banco):
    db, conta, ia = banco
    _foto(db, conta)
    fila_render.dancar2(db, conta, "telegram", MP4, "video/mp4", "na praia")
    p = _ultimo(db)
    linha = fila_render.comando(db, conta, "")
    assert f"`#{p.id}` ☁️ 💃" in linha
    ajuda = [m["texto"] for m in roteador._ajuda_hub(db, conta).mensagens]
    assert "/danca[2]" in "\n".join(ajuda) and all(len(m) < 4096 for m in ajuda)
