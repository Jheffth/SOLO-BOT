"""Qualidade estúdio na nuvem: as variantes video_ref_nuvem, video_ref_latente_nuvem e corte_nuvem (H3 completo, mais
resolução), a chave RENDER_NUVEM_ESTUDIO, a regra da corrente que muda de executor e a Versão HD (/hd, só na nuvem).
Sem rede e sem GPU: nucleo/fila_render.py, nucleo/acoes_render.py, tools/solo_render/agente.py e os manifestos."""
import base64
import json
import sys
from datetime import datetime
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ / "tools" / "solo_render"))

import agente  # noqa: E402
import config  # noqa: E402
import database  # noqa: E402
from comfy_cliente import Workflow  # noqa: E402
from database import CanalVinculo, Conta, RenderPedido, SessionLocal  # noqa: E402
from nucleo import acoes_render, fila_render, roteador  # noqa: E402

PASTA_WF = RAIZ / "tools" / "solo_render" / "workflows"
TOKEN = "tok-render"
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 64
JPG = b"\xff\xd8\xff" + b"0" * 64
MP4 = b"\x00\x00\x00\x18ftypmp42" + b"0" * 64
LATENTE = b"latente-safetensors-" + b"1" * 200
PARES = {"video_ref": "video_ref_nuvem", "video_ref_latente": "video_ref_latente_nuvem", "corte_nuvem": "video_ref_latente"}
# só isto pode mudar de um workflow do PC para a variante da nuvem: o modelo, o codificador, o VAE, a resolução e o
# nome do arquivo de saída. Nós, ligações, passos, LoRAs, sampler e o texto fixo ficam iguais.
PODE_MUDAR = {("1", "unet_name"), ("4", "clip_name"), ("5", "vae_name"), ("8", "width"), ("8", "height"), ("9", "width"),
              ("9", "height"), ("18", "filename_prefix"), ("32", "filename_prefix")}


# ══ 1. As variantes: mesma estrutura, só modelo e parâmetros ════════
@pytest.mark.parametrize("variante,origem", [("video_ref_nuvem", "video_ref"), ("video_ref_latente_nuvem", "video_ref_latente"),
                                             ("corte_nuvem", "video_ref_latente")])
def test_variante_tem_a_mesma_estrutura_do_workflow_do_pc(variante, origem):
    pc, nuvem = Workflow(PASTA_WF / origem), Workflow(PASTA_WF / variante)
    assert set(pc.api) == set(nuvem.api)
    mudou = set()
    for no, dados in pc.api.items():
        assert dados["class_type"] == nuvem.api[no]["class_type"] and set(dados["inputs"]) == set(nuvem.api[no]["inputs"])
        mudou |= {(no, k) for k, v in dados["inputs"].items() if nuvem.api[no]["inputs"][k] != v}
    assert mudou <= PODE_MUDAR and {("1", "unet_name"), ("4", "clip_name")} <= mudou
    api = nuvem.api
    assert api["1"]["inputs"]["unet_name"] == "minimax_h3_ref2va_bf16.safetensors"          # o H3 completo
    assert (api["8"]["inputs"]["width"], api["8"]["inputs"]["height"]) == (api["9"]["inputs"]["width"], api["9"]["inputs"]["height"])
    assert api["8"]["inputs"]["crop"] == "center"                                           # a foto não deforma
    # o texto fixo do nó 22 e a âncora do rosto continuam iguais
    assert api["22"]["inputs"]["string_a"] == pc.api["22"]["inputs"]["string_a"] and "<Picture 1>" in api["22"]["inputs"]["string_a"]
    assert api["3"]["inputs"] == pc.api["3"]["inputs"] and api["3"]["inputs"]["lora_name"] == "MysticXXX_MMH3-V5-ref2va.safetensors"
    # o manifesto é o mesmo (campos, saída, latente); só mudam o id, o nome, o tempo previsto e as ações
    assert nuvem.manifesto["id"] == variante and nuvem.manifesto["campos"] == pc.manifesto["campos"]
    assert nuvem.manifesto["saida"] == pc.manifesto["saida"] and "so_nuvem" not in nuvem.manifesto
    assert (nuvem.manifesto.get("latente") or {}).get("arquivo") == (pc.manifesto.get("latente") or {}).get("arquivo")
    pronto, _ = nuvem.montar({"imagem": "a.png", "ref1": "b.png", "positivo": "she waves", "duracao": 6, "seed": 3737})
    assert pronto["22"]["inputs"]["string_b"] == "she waves" and "__POSITIVO__" not in json.dumps(pronto)


def test_workflows_do_pc_nao_mudaram():
    for nome, unet in (("video_ref", "minimax_h3_ref2va_pruned_int8_convrot.safetensors"),
                       ("video_ref_latente", "minimax_h3_ref2va_pruned_int8_convrot.safetensors")):
        api = Workflow(PASTA_WF / nome).api
        assert api["1"]["inputs"]["unet_name"] == unet and (api["9"]["inputs"]["width"], api["9"]["inputs"]["height"]) == (512, 896)
        assert api["13"]["inputs"]["steps"] == 4
    assert fila_render.WORKFLOW_NA_NUVEM == {"danca": "danca_nuvem"}                         # a troca da dancinha não muda


def test_variantes_e_modelos_estao_no_inventario():
    nuvem = RAIZ / "tools" / "solo_render" / "nuvem"
    inv = json.loads((nuvem / "inventario.json").read_text(encoding="utf-8"))
    assert fila_render.variantes_da_nuvem() <= set(inv["workflows"]) and "upscale_nuvem" in inv["workflows"]
    assert inv["faltando"] == {}
    modelos = {m["caminho"]: m for m in inv["modelos"]}
    extras = {m["caminho"] for m in json.loads((nuvem / "modelos_extras.json").read_text(encoding="utf-8"))["so_nuvem"]}
    for caminho in ("diffusion_models/minimax_h3_ref2va_bf16.safetensors",
                    "text_encoders/qwen3vl_32b_minimax_h3_int8_convrot.safetensors",
                    "vae/minimax_h3_video_vae_fp16.safetensors"):
        # só existem no volume da Modal: nada disso é baixado para o PC nem enviado dele
        assert caminho in extras and modelos[caminho]["so_nuvem"] is True
        assert {"video_ref_nuvem", "video_ref_latente_nuvem", "corte_nuvem"} <= set(modelos[caminho]["usado_por"])
    assert not any("_nuvem" in quem for quem in modelos["diffusion_models/minimax_h3_ref2va_pruned_int8_convrot.safetensors"]["usado_por"])
    assert "ComfyUI-SeedVR2_VideoUpscaler" in inv["workflows"]["upscale_nuvem"]["nos_personalizados"]


def test_resolucao_das_variantes_cabe_na_grade_do_h3():
    for variante in fila_render.VARIANTES_ESTUDIO:           # o H3 só aceita lados múltiplos de 32 (720 não serve)
        no = Workflow(PASTA_WF / variante).api["9"]["inputs"]
        assert no["width"] % 32 == 0 and no["height"] % 32 == 0 and (no["width"], no["height"]) == (736, 1280)


# ══ 2. A troca para _nuvem só com a chave ligada ════════════════════
@pytest.fixture()
def banco(monkeypatch, tmp_path):
    database.Base.metadata.drop_all(bind=database.engine)
    database.Base.metadata.create_all(bind=database.engine)
    monkeypatch.setattr(config, "RENDER_TOKEN", TOKEN)
    monkeypatch.setattr(config, "RENDER_DIR", str(tmp_path / "render"))
    monkeypatch.setattr(config, "RENDER_TENTATIVAS", 3)
    monkeypatch.setattr(config, "RENDER_NUVEM_ESTUDIO", False)
    monkeypatch.setattr(config, "RENDER_VIDEO_WORKFLOW", "video_ref_latente")
    for comando in ("animafoto", "estender", "continuar", "corte"):
        monkeypatch.setitem(fila_render.EDICOES, comando, ("video_ref_latente", "video"))
    from nucleo import grok
    monkeypatch.setattr(grok, "gerar", lambda *a, **k: None)
    db = SessionLocal()
    conta = Conta(nome="Arquiteto", usuario=f"u{datetime.utcnow().timestamp()}", senha_hash="x", admin=True, render_auto=True)
    db.add(conta)
    db.commit()
    db.add(CanalVinculo(conta_id=conta.id, canal="telegram", origem=f"telegram-{conta.id}-0"))
    db.commit()
    yield db, conta
    db.close()


def _pronto(db, conta, tipo="imagem", conteudo=JPG, **k):
    p = RenderPedido(conta_id=conta.id, workflow=k.pop("workflow", "modelo"), comando=k.pop("comando", "modelo"), tipo=tipo,
                     prompt_solo_id="", usuario_solo_id="", positivo="x", titulo=k.pop("titulo", "base"), status="pronto", **k)
    db.add(p)
    db.flush()
    fila_render._guardar(p, conteudo, "video/mp4" if tipo == "video" else "image/jpeg")
    if tipo == "video":
        conta.render_video_id = p.id
    else:
        conta.render_base_id = p.id
    db.commit()
    return p


def _video(db, conta, workflow="video_ref_latente", destino="local", **k):
    return _pronto(db, conta, tipo="video", conteudo=MP4, workflow=workflow, comando=k.pop("comando", "animafoto"),
                   duracao=6, video_total=6, destino=destino, **k)


def _ultimo(db):
    return db.query(RenderPedido).order_by(RenderPedido.id.desc()).first()


def test_chave_desligada_por_padrao_e_lida_do_ambiente():
    assert fila_render.estudio_na_nuvem() is False                       # o padrão do servidor: nada muda
    fonte = (RAIZ / "backend" / "config.py").read_text(encoding="utf-8-sig")
    assert 'RENDER_NUVEM_ESTUDIO = _env("RENDER_NUVEM_ESTUDIO", "")' in fonte


def test_troca_para_a_variante_so_com_a_chave_ligada(banco, monkeypatch):
    db, conta = banco
    _pronto(db, conta)
    fila_render.pedir(db, conta, "telegram", "animafoto", "nuvem !ela acena")
    assert (_ultimo(db).destino, _ultimo(db).workflow) == ("nuvem", "video_ref_latente")     # chave desligada: como hoje
    for wf in ("video_ref", "video_ref_latente"):
        assert fila_render.workflow_do_destino(wf, "nuvem") == wf
    monkeypatch.setattr(config, "RENDER_NUVEM_ESTUDIO", True)
    assert fila_render.workflow_do_destino("video_ref", "nuvem") == "video_ref_nuvem"
    assert fila_render.workflow_do_destino("video_ref_latente", "nuvem", "corte") == "corte_nuvem"
    assert fila_render.workflow_do_destino("video_mystic", "nuvem") == "video_mystic"        # só o H3 Ref2VA tem variante
    assert fila_render.workflow_do_destino("danca", "nuvem") == "danca_nuvem"
    fila_render.pedir(db, conta, "telegram", "animafoto", "nuvem !ela acena")
    na_nuvem = _ultimo(db)
    assert (na_nuvem.destino, na_nuvem.workflow) == ("nuvem", "video_ref_latente_nuvem")
    fila_render.pedir(db, conta, "telegram", "animafoto", "!ela acena")
    assert (_ultimo(db).destino, _ultimo(db).workflow) == ("local", "video_ref_latente")     # no PC nunca muda
    # /render local N e /render nuvem N trocam junto, na ida e na volta
    assert "no ComfyUI do PC" in fila_render.mudar_destino(db, conta, "local", str(na_nuvem.id))
    db.refresh(na_nuvem)
    assert (na_nuvem.destino, na_nuvem.workflow) == ("local", "video_ref_latente")
    assert "GPU da nuvem" in fila_render.mudar_destino(db, conta, "nuvem", str(na_nuvem.id))
    db.refresh(na_nuvem)
    assert (na_nuvem.destino, na_nuvem.workflow) == ("nuvem", "video_ref_latente_nuvem")
    for variante in fila_render.VARIANTES_ESTUDIO:                        # toda variante volta para um workflow do PC
        assert fila_render.workflow_do_destino(variante, "local") in fila_render.ESTUDIO_NA_NUVEM
        assert (PASTA_WF / variante / "manifesto.json").is_file()


def test_trecho_do_corte_usa_a_variante_do_corte(banco, monkeypatch):
    db, conta = banco
    monkeypatch.setattr(config, "RENDER_NUVEM_ESTUDIO", True)
    _pronto(db, conta)
    video = _video(db, conta, workflow="video_ref_latente_nuvem", destino="nuvem")
    etapa = RenderPedido(conta_id=conta.id, workflow="corte_quadro", comando="quadro_corte", tipo="imagem", prompt_solo_id="",
                         usuario_solo_id="", titulo="corte", positivo="<qma> x", status="pronto", destino="nuvem",
                         seguinte=json.dumps({"positivo": "she turns", "duracao": 6, "titulo": "corte"}))
    db.add(etapa)
    db.flush()
    fila_render._guardar(etapa, JPG, "image/jpeg")
    trecho = fila_render._corte_seguinte(db, etapa)
    db.commit()
    assert (trecho.comando, trecho.destino, trecho.workflow) == ("corte", "nuvem", "corte_nuvem")
    pego = fila_render.reservar(db, "nuvem")
    assert pego.id == trecho.id and pego.base_id == video.id and pego.workflow == "corte_nuvem"
    assert fila_render.refs_do_pedido(pego) >= 1                          # a foto do rosto foi junto, como no video_ref
    assert fila_render.trava_o_rosto("corte_nuvem") and fila_render.trava_o_rosto("video_ref_nuvem")
    assert not fila_render.trava_o_rosto("video_mystic")
    # de volta ao PC, o trecho do corte roda no workflow de vídeo de lá
    trecho.status = "pendente"
    db.commit()
    fila_render.mudar_destino(db, conta, "local", str(trecho.id))
    db.refresh(trecho)
    assert trecho.workflow == "video_ref_latente"


def test_variantes_nao_viram_botao_no_camarim(banco, monkeypatch):
    db, conta = banco
    monkeypatch.setattr(config, "RENDER_NUVEM_ESTUDIO", True)
    acoes = acoes_render.listar(db, conta)
    assert not {a["workflow"] for a in acoes} & fila_render.variantes_da_nuvem()
    assert {"animafoto", "estender", "continuar", "corte"} <= {a["id"] for a in acoes}
    for variante in fila_render.variantes_da_nuvem():
        assert acoes_render.do_workflow(variante) is None
    animar = next(a for a in acoes if a["id"] == "animafoto")
    assert animar["estimado_s"] == {"local": 160, "nuvem": 90}            # o tempo previsto na nuvem é o da variante


# ══ 3. A corrente e o latente ═══════════════════════════════════════
def test_corrente_que_muda_de_executor_cai_para_o_png(banco, monkeypatch, tmp_path):
    db, conta = banco
    monkeypatch.setattr(config, "RENDER_NUVEM_ESTUDIO", True)
    _pronto(db, conta)
    do_pc = _video(db, conta, workflow="video_ref_latente", destino="local")
    fila_render._arquivo_latente(do_pc).write_bytes(LATENTE)              # o PC mandou o latente do trecho dele
    fila_render.pedir(db, conta, "telegram", "estender", "nuvem !ela vira")
    pego = fila_render.reservar(db, "nuvem")
    assert (pego.base_id, pego.workflow) == (do_pc.id, "video_ref_latente_nuvem")
    dados = fila_render.dados_da_base(db, pego)
    assert dados == {"base_workflow": "video_ref_latente", "base_latente": True}
    # o agente da nuvem: o latente existe, mas é de outro modelo e de outra resolução → 0 = nasce do último quadro em PNG
    wf = Workflow(PASTA_WF / "video_ref_latente_nuvem")
    bot = BotLatente()
    a = agente.Agente(_cfg(tmp_path, executor="modal", nuvem_url="https://x", nuvem_chave="c"), bot, ExecutorDeMentira())
    pedido = {"id": pego.id, "base_id": do_pc.id, "workflow": pego.workflow, "comando": "estender", **dados}
    assert a._latente_de(do_pc.id, pego.workflow, wf, pedido) == 0 and bot.baixados == []
    # e na volta: trecho da nuvem (variante) → PC
    fila_render.concluir(db, pego.id, base64.b64encode(MP4).decode(), "video/mp4")
    fila_render._arquivo_latente(pego).write_bytes(LATENTE)
    fila_render.pedir(db, conta, "telegram", "estender", "local !ela senta")
    no_pc = fila_render.reservar(db, "local")
    assert (no_pc.base_id, no_pc.workflow) == (pego.id, "video_ref_latente")
    dados = fila_render.dados_da_base(db, no_pc)
    assert dados["base_workflow"] == "video_ref_latente_nuvem" and dados["base_latente"] is True
    local = agente.Agente(_cfg(tmp_path, pasta_saida_comfy=str(tmp_path / "out")), bot, ExecutorDeMentira())
    pc = Workflow(PASTA_WF / "video_ref_latente")
    assert local._latente_de(pego.id, "video_ref_latente", pc, {"id": no_pc.id, **dados}) == 0 and bot.baixados == []


def test_mesmo_executor_e_mesmo_workflow_continua_do_latente(tmp_path):
    wf = Workflow(PASTA_WF / "video_ref_latente_nuvem")
    bot = BotLatente()
    ex = ExecutorDeMentira()
    a = agente.Agente(_cfg(tmp_path, executor="modal", nuvem_url="https://x", nuvem_chave="c"), bot, ex)
    base = {"id": 9, "base_id": 7, "workflow": "video_ref_latente_nuvem", "base_latente": True}
    assert a._latente_de(7, "video_ref_latente_nuvem", wf, dict(base, base_workflow="video_ref_latente_nuvem")) == 7
    assert ex.arquivos == {"output/solo_render_latente/clip_00007.safetensors": LATENTE}
    # o trecho do corte (mesmo modelo, mesma resolução) também serve à continuação: o manifesto declara
    assert wf.manifesto["latente"]["aceita_de"] == ["corte_nuvem"]
    assert a._latente_de(7, "video_ref_latente_nuvem", wf, dict(base, base_workflow="corte_nuvem")) == 7
    for outro in ("video_ref_latente", "video_ref_nuvem", "video_mystic", "upload", None):
        assert a._latente_de(7, "video_ref_latente_nuvem", wf, dict(base, base_workflow=outro)) == 0, outro
    assert agente.Agente._mesmo_latente("video_ref_latente", "video_ref_latente", Workflow(PASTA_WF / "video_ref_latente"))


def test_corrente_segue_no_workflow_em_que_comecou(banco, monkeypatch):
    db, conta = banco
    _pronto(db, conta)
    # começou na nuvem ANTES de a chave ligar (512x896): os trechos seguintes ficam no mesmo workflow, com o latente
    antigo = _video(db, conta, workflow="video_ref_latente", destino="nuvem")
    monkeypatch.setattr(config, "RENDER_NUVEM_ESTUDIO", True)
    fila_render.pedir(db, conta, "telegram", "estender", "nuvem !ela vira")
    assert _ultimo(db).workflow == "video_ref_latente_nuvem"              # ao pedir, vale a chave...
    pego = fila_render.reservar(db, "nuvem")
    assert (pego.base_id, pego.workflow) == (antigo.id, "video_ref_latente")   # ...ao escolher a base, vale a corrente
    fila_render.concluir(db, pego.id, base64.b64encode(MP4).decode(), "video/mp4")
    # um vídeo novo, já com a chave: nasce na variante e segue nela, mesmo que a chave desligue no meio
    novo = _video(db, conta, workflow="video_ref_latente_nuvem", destino="nuvem")
    monkeypatch.setattr(config, "RENDER_NUVEM_ESTUDIO", False)
    fila_render.pedir(db, conta, "telegram", "estender", "nuvem !ela sorri")
    assert _ultimo(db).workflow == "video_ref_latente"
    pego = fila_render.reservar(db, "nuvem")
    assert (pego.base_id, pego.workflow) == (novo.id, "video_ref_latente_nuvem")
    fila_render.concluir(db, pego.id, base64.b64encode(MP4).decode(), "video/mp4")
    # vídeo enviado (/base) não tem corrente: vale a chave do momento
    _video(db, conta, workflow="upload", destino="local", comando="video_base")
    fila_render.pedir(db, conta, "telegram", "estender", "nuvem !ela anda")
    assert fila_render.reservar(db, "nuvem").workflow == "video_ref_latente"


# ══ 4. Versão HD: /hd, só na nuvem ══════════════════════════════════
def test_hd_roda_so_na_nuvem(banco):
    db, conta = banco
    origem = f"telegram-{conta.id}-0"
    assert "Não há vídeo" in fila_render.pedir_hd(db, conta, "telegram")
    video = _video(db, conta, titulo="ela acena")
    assert fila_render.destino_da_conta(conta) == "local" and fila_render.so_nuvem("upscale_nuvem")
    r = roteador.atender_texto(db, "telegram", origem, "/hd").mensagens[0]["texto"]
    p = _ultimo(db)
    assert (p.workflow, p.comando, p.tipo, p.destino, p.base_id, p.video_total) == ("upscale_nuvem", "hd", "video", "nuvem", video.id, 6)
    assert f"`#{p.id}`" in r and "na nuvem" in r and fila_render.avulso(p)
    assert "só na nuvem" in fila_render.pedir_hd(db, conta, "telegram", "local")        # /hd local: recusado
    assert "já está na fila" in fila_render.pedir_hd(db, conta, "telegram", str(video.id))
    assert "Não achei" in fila_render.pedir_hd(db, conta, "telegram", "9999")
    assert "Use `/hd`" in fila_render.pedir_hd(db, conta, "telegram", "agora")
    assert fila_render.reservar(db, "local") is None                                   # o PC nunca pega
    assert "só na nuvem" in fila_render.mudar_destino(db, conta, "local", str(p.id))    # /render local N: recusado
    db.refresh(p)
    assert (p.destino, p.workflow) == ("nuvem", "upscale_nuvem")
    pego = fila_render.reservar(db, "nuvem")
    assert pego.id == p.id and fila_render.arquivo_da_base(db, p.id).read_bytes() == MP4   # a base é o vídeo inteiro
    fila_render.concluir(db, p.id, base64.b64encode(MP4).decode(), "video/mp4")
    db.refresh(conta)
    assert conta.render_video_id == video.id                 # o HD não vira o vídeo base: o /continuar segue do original
    assert "já é uma versão HD" in fila_render.pedir_hd(db, conta, "telegram", str(p.id))
    comum = Conta(nome="Comum", usuario="c3", senha_hash="x")
    assert "🔒" in fila_render.pedir_hd(db, comum, "telegram")
    assert "`/hd`" in "\n".join(m["texto"] for m in roteador._ajuda_hub(db, conta).mensagens)


def test_botao_versao_hd_vem_do_manifesto(banco):
    db, conta = banco
    acao = next(a for a in acoes_render.listar(db, conta) if a["workflow"] == "upscale_nuvem")
    assert (acao["id"], acao["como"], acao["nome"], acao["tipo"]) == ("wf:upscale_nuvem", "workflow", "Versão HD", "video")
    assert acao["so_nuvem"] is True and acao["so_nuvem_dica"] == "A Versão HD roda só na nuvem."
    assert acao["pede"]["base"] == "video" and acao["pede"]["texto"] == "nao" and not acao["pede"]["video"] and not acao["duracao"]
    assert acao["estimado_s"]["local"] is None
    danca2 = next(a for a in acoes_render.listar(db, conta) if a["id"] == "danca2")
    assert danca2["so_nuvem_dica"] == "O Dançar com Animate 2 roda só na nuvem."       # a dica de cada um é a sua
    # o botão roda por /estudio/workflow/upscale_nuvem → pedir_workflow, que é o mesmo /hd
    assert acoes_render.do_workflow("upscale_nuvem")["pede"]["base"] == "video"
    video = _video(db, conta)
    r = fila_render.pedir_workflow(db, conta, "bella", "upscale_nuvem", "video", com_base=True, destino="nuvem")
    p = _ultimo(db)
    assert "Versão HD" in r and (p.comando, p.destino, p.base_id, p.canal) == ("hd", "nuvem", video.id, "bella")
    assert "só na nuvem" in fila_render.pedir_workflow(db, conta, "bella", "upscale_nuvem", "video", destino="local")


def test_versao_hd_diz_antes_quanto_tempo_leva_pela_duracao_do_video(banco):
    """Antes de começar: o tempo previsto sai da duração do vídeo e da medida de GPU por segundo de vídeo do manifesto.
    Só o tempo: custo é da aba Admin."""
    from nucleo import progresso_render
    db, conta = banco
    m = json.loads((PASTA_WF / "upscale_nuvem" / "manifesto.json").read_text(encoding="utf-8"))
    acao = next(a for a in acoes_render.listar(db, conta) if a["workflow"] == "upscale_nuvem")
    assert acao["estimado_s"]["nuvem"] == m["tempo_estimado_s"]           # sem vídeo base: o número fixo do manifesto
    video = _video(db, conta, titulo="ela acena")
    previsto = int(round(m["tempo_fixo_s"] + m["tempo_por_segundo_video_s"] * fila_render._total(video)))
    acao = next(a for a in acoes_render.listar(db, conta) if a["workflow"] == "upscale_nuvem")
    assert acao["estimado_s"] == {"local": None, "nuvem": previsto}
    assert "custo" not in json.dumps(acao) and "US$" not in json.dumps(acao, ensure_ascii=False)
    r = fila_render.pedir_hd(db, conta, "telegram")
    assert f"Deve levar cerca de {progresso_render.tempo(previsto)}." in r and "US$" not in r and "custo" not in r.lower()
    assert progresso_render.estimativa_do_manifesto(_ultimo(db)) == previsto


def test_agente_manda_o_video_inteiro_para_a_versao_hd(tmp_path):
    wf = Workflow(PASTA_WF / "upscale_nuvem")
    assert wf.manifesto["so_nuvem"] is True and wf.campo_do_tipo("video_base") == "video" and not wf.precisa_de_base()
    assert wf.api["5"]["inputs"]["resolution"] == 1080 and wf.api["3"]["inputs"]["blocks_to_swap"] == 0
    assert wf.api["6"]["inputs"]["audio"] == ["2", 1] and wf.api["6"]["inputs"]["fps"] == ["2", 2]     # mesmo som e fps
    bot, ex = BotLatente(base=MP4), ExecutorDeMentira()
    a = agente.Agente(_cfg(tmp_path, executor="modal", nuvem_url="https://x", nuvem_chave="c"), bot, ex)
    a.processar({"id": 12, "workflow": "upscale_nuvem", "comando": "hd", "base_id": 5, "titulo": "HD", "tentativa": 1})
    assert ex.enviados == {"base_12.mp4": MP4}
    assert ex.prompts[0]["1"]["inputs"]["file"] == "solo_render/base_12.mp4"
    assert bot.concluidos == [(12, "video/mp4")] and bot.falhas == []
    foto = BotLatente(base=JPG)                                           # a base precisa ser um vídeo
    agente.Agente(_cfg(tmp_path, executor="modal", nuvem_url="https://x", nuvem_chave="c"), foto, ExecutorDeMentira()).processar(
        {"id": 13, "workflow": "upscale_nuvem", "comando": "hd", "base_id": 5, "tentativa": 1})
    assert foto.falhas and "não é um vídeo" in foto.falhas[0][1]


# ══ 5. A nuvem falhou: nada se perde e o PC é oferecido ═════════════
@pytest.fixture()
def avisos(monkeypatch):
    lista = []
    monkeypatch.setattr(fila_render, "_avisar_conta", lambda db, conta_id, canal, texto, midia=None: lista.append(texto) or True)
    return lista


def test_falha_na_variante_oferece_refazer_no_pc(banco, monkeypatch, avisos):
    db, conta = banco
    monkeypatch.setattr(config, "RENDER_NUVEM_ESTUDIO", True)
    _pronto(db, conta)
    fila_render.pedir(db, conta, "telegram", "animafoto", "nuvem !ela acena")
    p = fila_render.reservar(db, "nuvem")
    assert p.workflow == "video_ref_latente_nuvem"
    fila_render.falhar(db, p.id, "a nuvem (Modal) recusou o pedido (HTTP 503): spend limit", definitivo=True)
    assert p.status == "erro" and "na nuvem" in avisos[-1] and f"/render local {p.id}" in avisos[-1]
    assert "voltou para a fila" in fila_render.comando(db, conta, f"local {p.id}")
    db.refresh(p)
    assert (p.destino, p.workflow, p.status, p.tentativas) == ("local", "video_ref_latente", "pendente", 0)
    assert fila_render.reservar(db, "local").id == p.id                   # o PC refaz com o workflow dele


def test_falha_na_versao_hd_avisa_sem_oferecer_o_pc(banco, avisos):
    db, conta = banco
    video = _video(db, conta)
    fila_render.pedir_hd(db, conta, "telegram")
    p = fila_render.reservar(db, "nuvem")
    fila_render.falhar(db, p.id, "spend limit", definitivo=True)
    assert "versão HD" in avisos[-1] and f"/hd {video.id}" in avisos[-1] and "/render local" not in avisos[-1]
    db.refresh(conta)
    assert conta.render_video_id == video.id                              # o vídeo original continua sendo a base


# ── de mentira ──────────────────────────────────────────────────────
def _cfg(tmp_path, **extra):
    cfg = dict(agente.PADROES, render_token="t", pasta_resultados=str(tmp_path / "res"), pasta_workflows=str(PASTA_WF))
    cfg.update(extra)
    return cfg


class BotLatente:
    def __init__(self, base=PNG):
        self.base, self.baixados, self.concluidos, self.falhas = base, [], [], []

    def baixar_base(self, pid):
        return 200, self.base

    def baixar_latente(self, pid):
        self.baixados.append(pid)
        return 200, LATENTE

    def enviar_latente(self, pid, conteudo):
        return 200, None

    def progresso(self, pid, valor):
        return 200, {}

    def concluir(self, pid, b64, mime, seed=None, segundos=None, **k):
        self.concluidos.append((pid, mime))
        return 200, {"ok": True}

    def falhar(self, pid, erro):
        self.falhas.append((pid, erro))
        return 200, {}


class ExecutorDeMentira:
    """O contrato do executor (Comfy / ExecutorModal), guardando o que recebeu."""

    def __init__(self):
        self.enviados, self.arquivos, self.prompts, self.limite_s = {}, {}, [], None

    def no_ar(self):
        return True

    def enviar_imagem(self, conteudo, nome):
        self.enviados[nome] = conteudo
        return f"solo_render/{nome}"

    def por_arquivo(self, caminho, conteudo):
        self.arquivos[caminho] = conteudo
        return True

    def ler_arquivo(self, caminho):
        return None

    def enfileirar(self, workflow):
        self.prompts.append(workflow)
        return "t1"

    def esperar(self, tarefa, limite, ao_progredir=None, **k):
        return {"outputs": {"7": {"images": [{"filename": "hd_00001_.mp4", "subfolder": "solo_render", "type": "output"}]}}}

    def baixar(self, item):
        return MP4

    def interromper(self):
        pass
