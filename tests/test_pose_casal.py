"""Workflow pose_casal (foto de cena do Story: o mesmo casal em outra posição), a referência opcional que sai do grafo
quando falta, o roteiro do teste comparativo e o protótipo da conferência automática. Sem rede, sem GPU e sem IA."""
import importlib.util
import json
import sys
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ / "tools" / "solo_render"))

import agente  # noqa: E402
from comfy_cliente import ErroComfy, Workflow  # noqa: E402
from nucleo import acoes_render  # noqa: E402

PASTA = RAIZ / "tools" / "solo_render" / "workflows" / "pose_casal"
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 64


def _modulo(nome):
    spec = importlib.util.spec_from_file_location(f"pose_casal_{nome}", PASTA / f"{nome}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_workflow_pose_casal_tres_imagens_lora_e_sampler():
    wf = Workflow(PASTA)
    api = wf.api
    assert wf.tipo_saida == "imagem" and wf.precisa_de_base() and wf.referencias() == ["ref1", "ref2"]
    assert list(wf.campos) == ["imagem", "ref1", "ref2", "positivo", "negativo", "seed", "lora_forca", "unlocked_forca", "cfg", "passos"]
    assert wf.campos["ref1"]["obrigatorio"] is True and wf.campos["ref2"]["obrigatorio"] is False
    # dois encaixes entre o modelo e o sampler: nó 2 = Unlocked (desligado por padrão), nó 3 = o LoRA da posição.
    # NADA do LoRA Consistency (ele prende o enquadramento)
    loras = [n for n in api.values() if n["class_type"] == "LoraLoaderModelOnly"]
    assert len(loras) == 2 and api["2"]["inputs"]["model"] == ["1", 0] and api["3"]["inputs"]["model"] == ["2", 0]
    assert api["4"]["inputs"]["model"] == ["3", 0]
    assert api["2"]["inputs"]["lora_name"] == "Qwen_2.1_Unlocked_V1.safetensors" and api["2"]["inputs"]["strength_model"] == 0.0
    assert not [n for n in loras if "consistency" in n["inputs"]["lora_name"].lower()]
    assert wf.campos["unlocked_forca"]["no"] == "2" and wf.campos["lora_forca"]["no"] == "3"
    # nó 3 = o LoRA (a) a 0,9: foi o que manteve rostos e roupa no teste de troca de pose (o Omni tira a roupa e muda ela)
    assert (api["3"]["inputs"]["lora_name"], api["3"]["inputs"]["strength_model"]) == ("NSFW Qwen by TheseAlpacas V2.safetensors", 0.9)
    # er_sde / beta (euler muda o rosto); CFG 4 e 30 passos
    s = api["9"]["inputs"]
    assert (s["sampler_name"], s["scheduler"], s["cfg"], s["steps"], s["model"]) == ("er_sde", "beta", 4.0, 30, ["4", 0])
    # a saída tem o tamanho da image 1: resolution 0 e o latente que o próprio nó do prompt devolve
    e = api["8"]["inputs"]
    assert e["resolution"] == 0 and s["latent_image"] == ["8", 2]
    assert (e["images.image_1"], e["images.image_2"], e["images.image_3"]) == (["7", 0], ["16", 0], ["17", 0])
    assert api["7"]["class_type"] == "LoadImage" and not [n for n in api.values() if n["class_type"] == "ImageScale"]
    # as três entradas são imagens DIFERENTES (a mesma foto em duas entradas duplica a pessoa)
    assert len({api[n]["inputs"]["image"] for n in ("7", "13", "14")}) == 3


def test_pose_casal_monta_com_e_sem_o_rosto_dele():
    wf = Workflow(PASTA)
    cheio, usados = wf.montar({"imagem": "casal.png", "ref1": "ela.png", "ref2": "ele.png", "positivo": "they sit on the sofa"})
    assert cheio["8"]["inputs"]["images.image_3"] == ["17", 0] and cheio["14"]["inputs"]["image"] == "ele.png"
    assert (usados["lora_forca"], usados["unlocked_forca"], usados["cfg"], usados["passos"]) == (0.9, 0.0, 4.0, 30)
    assert isinstance(cheio["9"]["inputs"]["steps"], int)
    assert "merged faces" in cheio["8"]["inputs"]["negative_prompt"] and "__" not in json.dumps(cheio)
    # sem o rosto dele: a entrada e os dois nós dela saem do grafo, em vez de repetir a foto do casal
    sem, _ = wf.montar({"imagem": "casal.png", "ref1": "ela.png", "positivo": "x", "lora_forca": 0, "cfg": 1, "passos": 99})
    assert "images.image_3" not in sem["8"]["inputs"] and "14" not in sem and "17" not in sem and "__" not in json.dumps(sem)
    assert sem["8"]["inputs"]["images.image_2"] == ["16", 0]
    assert (sem["3"]["inputs"]["strength_model"], sem["9"]["inputs"]["cfg"], sem["9"]["inputs"]["steps"]) == (0.0, 1.0, 50)   # limites do manifesto
    with pytest.raises(ErroComfy, match="obrigatório"):
        wf.montar({"imagem": "casal.png", "positivo": "x"})                     # o rosto dela é obrigatório
    # os outros workflows não mudam: referência opcional sem `se_faltar` continua no grafo
    cena = Workflow(PASTA.parent / "cena")
    pronto, _ = cena.montar({"imagem": "a.png", "positivo": "x"})
    assert "13" in pronto and "14" in pronto


class _Bot:
    def __init__(self):
        self.refs, self.falhas, self.prontos = [], [], []

    def baixar_base(self, pid):
        return 200, PNG

    def baixar_ref(self, pid, n):
        self.refs.append(n)
        return 200, PNG

    def progresso(self, pid, valor):
        return 200, {}

    def concluir(self, pid, b64, mime, seed=None, segundos=None, **k):
        self.prontos.append(pid)
        return 200, {"ok": True}

    def falhar(self, pid, erro):
        self.falhas.append(erro)
        return 200, {}


class _Comfy:
    def __init__(self):
        self.enviados, self.prompts = [], []

    def no_ar(self):
        return True

    def enviar_imagem(self, conteudo, nome):
        self.enviados.append(nome)
        return "solo_render/" + nome

    def enfileirar(self, wf):
        self.prompts.append(wf)
        return "p1"

    def esperar(self, prompt_id, limite, ao_progredir=None, **k):
        return {"outputs": {"11": {"images": [{"filename": "pose_00001_.png", "subfolder": "solo_render", "type": "output"}]}}}

    def baixar(self, item):
        return PNG

    def interromper(self):
        pass


def test_agente_nao_repete_a_foto_do_casal_quando_falta_o_rosto_dele(tmp_path):
    cfg = dict(agente.PADROES, render_token="t", pasta_resultados=str(tmp_path / "res"), pasta_workflows=str(PASTA.parent))
    bot, comfy = _Bot(), _Comfy()
    agente.Agente(cfg, bot, comfy).processar({"id": 21, "workflow": "pose_casal", "comando": "pose", "positivo": "they sit on the sofa",
                                              "titulo": "cena", "refs": 1, "tentativa": 1})
    assert bot.falhas == [] and bot.prontos == [21] and bot.refs == [1]
    wf = comfy.prompts[0]
    assert "images.image_3" not in wf["8"]["inputs"] and "14" not in wf
    usadas = [wf[n]["inputs"]["image"] for n in ("7", "13")]
    assert len(set(usadas)) == 2                                                # a foto do casal entra uma vez só
    # com as duas referências, entram as três imagens
    bot, comfy = _Bot(), _Comfy()
    agente.Agente(cfg, bot, comfy).processar({"id": 22, "workflow": "pose_casal", "comando": "pose", "positivo": "x", "refs": 2, "tentativa": 1})
    assert bot.refs == [1, 2] and len({comfy.prompts[0][n]["inputs"]["image"] for n in ("7", "13", "14")}) == 3


def test_pose_casal_e_etapa_interna_nao_vira_botao():
    m = next(x for x in acoes_render.manifestos() if x["id"] == "pose_casal")
    assert m["interno"] is True and acoes_render.do_workflow("pose_casal") is None
    inv = json.loads((RAIZ / "tools" / "solo_render" / "nuvem" / "inventario.json").read_text(encoding="utf-8"))
    assert "pose_casal" in inv["workflows"] and inv["faltando"] == {}


def test_roteiro_do_comparativo_monta_os_loras_de_cada_rodada():
    comparar = _modulo("comparar")
    assert list(comparar.CONFIGURACOES) == ["puro_cfg1", "puro_cfg4", "unlocked", "omni", "omni_unlocked", "lora_a", "lora_a_unlocked"]
    c = comparar.CONFIGURACOES
    assert (c["puro_cfg1"]["cfg"], c["puro_cfg4"]["cfg"]) == (1.0, 4.0)
    assert c["unlocked"] == {"unlocked": 0.5, "lora": "", "forca": 0.0, "cfg": 4.0, "passos": 30}
    assert c["omni"] == {"unlocked": 0.0, "lora": "c", "forca": 1.0, "cfg": 5.0, "passos": 35}       # os valores do cartão do (c)
    assert c["omni_unlocked"]["unlocked"] == 0.5 and c["lora_a"]["forca"] == 0.9 and c["lora_a_unlocked"]["unlocked"] == 0.5
    pronto, _ = Workflow(PASTA).montar({"imagem": "a", "ref1": "b", "positivo": "x"})
    puro = comparar.com_loras(pronto, 0, "", 0)
    assert "2" not in puro and "3" not in puro and puro["4"]["inputs"]["model"] == ["1", 0]        # sem LoRA nenhum
    so_unlocked = comparar.com_loras(pronto, 0.5, "", 0)
    assert so_unlocked["2"]["inputs"] == {"lora_name": comparar.UNLOCKED, "strength_model": 0.5, "model": ["1", 0]}
    assert "3" not in so_unlocked and so_unlocked["4"]["inputs"]["model"] == ["2", 0]
    so_omni = comparar.com_loras(pronto, 0, comparar.LORA_C, 1.0)
    assert "2" not in so_omni and so_omni["3"]["inputs"] == {"lora_name": comparar.LORA_C, "strength_model": 1.0, "model": ["1", 0]}
    juntos = comparar.com_loras(pronto, 0.5, comparar.LORA_A, 0.9)
    assert juntos["3"]["inputs"]["lora_name"] == comparar.LORA_A and juntos["3"]["inputs"]["model"] == ["2", 0]
    assert juntos["4"]["inputs"]["model"] == ["3", 0]
    assert pronto["4"]["inputs"]["model"] == ["3", 0] and "2" in pronto                              # o original não muda
    exemplo = json.loads((PASTA / "prompts.exemplo.json").read_text(encoding="utf-8"))
    assert exemplo and {"id", "titulo", "positivo"} <= set(exemplo[0])


def test_prancha_do_comparativo_e_cumulativa(tmp_path):
    """O que já foi gerado continua na prancha: as linhas do LoRA (a) entram depois, ao lado das antigas."""
    pytest.importorskip("PIL")
    import io
    from PIL import Image
    comparar = _modulo("comparar")

    def png(cor):
        b = io.BytesIO()
        Image.new("RGB", (90, 160), cor).save(b, "PNG")
        return b.getvalue()
    (tmp_path / "p1_puro_cfg1.png").write_bytes(png((200, 0, 0)))
    (tmp_path / "p1_lora_a.png").write_bytes(png((0, 0, 200)))
    feitos = {("p1", "puro_cfg1"): {"arquivo": str(tmp_path / "p1_puro_cfg1.png"), "segundos": 96.1, "vram_pico_mib": 15524},
              ("p1", "lora_a"): {"arquivo": str(tmp_path / "p1_lora_a.png"), "segundos": 310.0, "vram_pico_mib": 15600},
              ("p1", "omni"): {"pulado": "falta o LoRA (x.safetensors)"},
              ("p2", "puro_cfg1"): {"arquivo": str(tmp_path / "nao_existe.png"), "segundos": 1, "vram_pico_mib": 1}}
    alvo = comparar.montar_prancha(tmp_path, {"id": "p1", "titulo": "posição 1"}, png((0, 200, 0)), feitos, 3737)
    with Image.open(alvo) as img:
        largura, altura = img.size
    celula = round(720 * 90 / 160)
    assert alvo.name == "prancha_p1.png" and altura == 720 + 118
    assert largura == 3 * celula + round(720 * 0.5625) + 8 * 5      # entrada + puro_cfg1 + omni (pulado, cinza) + lora_a
    assert comparar.rotulo("puro_cfg1", feitos[("p1", "puro_cfg1")]) == "96 s · 15.2 GB · CFG 1 · 30 p"
    assert comparar.rotulo("omni", feitos[("p1", "omni")]) == "falta o LoRA (x.safetensors)"


def test_conferencia_automatica_le_o_json_da_ia(tmp_path):
    conferir = _modulo("conferir")
    gerada, entrada = tmp_path / "g.png", tmp_path / "e.jpg"
    gerada.write_bytes(PNG)
    entrada.write_bytes(b"\xff\xd8\xff" + b"0" * 32)
    visto = {}

    def ia(instrucao, texto, imagens):
        visto.update(instrucao=instrucao, texto=texto, imagens=imagens)
        return '```json\n{"pessoas": 2, "posicao_ok": true, "rosto_ok": true, "problemas": []}\n```'
    r = conferir.conferir(gerada, entrada, "sentados no sofá", chamar=ia)
    assert r == {"pessoas": 2, "posicao_ok": True, "rosto_ok": True, "problemas": [], "aprovada": True}
    assert visto["texto"] == "REQUESTED: sentados no sofá" and [m for m, _ in visto["imagens"]] == ["image/png", "image/jpeg"]
    assert "under 18" in visto["instrucao"] and '"pessoas"' in visto["instrucao"]
    ruim = conferir.conferir(gerada, entrada, "x", chamar=lambda *a: '{"pessoas": "3", "posicao_ok": "sim", "rosto_ok": true, "problemas": ["uma terceira pessoa ao fundo", ""]}')
    assert ruim == {"pessoas": 3, "posicao_ok": False, "rosto_ok": True, "problemas": ["uma terceira pessoa ao fundo"], "aprovada": False}
    assert conferir.conferir(gerada, entrada, "x", chamar=lambda *a: "não sei")["problemas"] == ["a IA não devolveu um JSON legível"]
    assert conferir.aprovada({"pessoas": 2, "posicao_ok": True, "rosto_ok": True, "problemas": []})
    assert not conferir.aprovada({"pessoas": 2, "posicao_ok": True, "rosto_ok": True, "problemas": ["mão deformada"]})
    env = tmp_path / ".env"
    env.write_text("# comentário\nPOSE_CASAL_TESTE_A = 'um valor'\nPOSE_CASAL_TESTE_B=dois\n", encoding="utf-8")
    import os
    os.environ.pop("POSE_CASAL_TESTE_A", None)
    os.environ["POSE_CASAL_TESTE_B"] = "já existia"
    conferir.carregar_env(env)
    assert os.environ.pop("POSE_CASAL_TESTE_A") == "um valor" and os.environ.pop("POSE_CASAL_TESTE_B") == "já existia"
