"""Workflow prompt_hq (o /prompt): uma imagem só (a referência da modelo), saída em retrato e o 4x-UltraSharp a 0,5."""
import importlib.util
import json
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
PASTA = RAIZ / "tools" / "solo_render" / "workflows"
sys.path.insert(0, str(RAIZ / "tools" / "solo_render"))

from comfy_cliente import Workflow  # noqa: E402


def _api():
    return json.loads((PASTA / "prompt_hq" / "workflow_api.json").read_text(encoding="utf-8"))


def _manifesto():
    return json.loads((PASTA / "prompt_hq" / "manifesto.json").read_text(encoding="utf-8"))


def test_manifesto_tem_os_campos_certos():
    m = _manifesto()
    assert m["id"] == "prompt_hq" and m["tipo"] == "imagem" and m["comando"] == "/prompt"
    campos = {c["id"]: c for c in m["campos"]}
    assert set(campos) == {"imagem", "positivo", "negativo", "seed", "unlocked_forca", "cfg", "passos"}
    assert campos["imagem"]["obrigatorio"] and campos["positivo"]["obrigatorio"]
    assert [c for c in campos.values() if c["tipo"] == "imagem"] == [campos["imagem"]]     # nada de ref1/ref2
    assert (campos["imagem"]["no"], campos["imagem"]["entrada"]) == ("7", "image")
    assert m["saida"] == {"no": "23", "tipo": "imagem", "reserva": "11"}
    assert m["envio"]["formato"] == "image/jpeg" and m["limite_s"] >= m["tempo_estimado_s"]
    assert "duplicated person" in campos["negativo"]["padrao"]


def test_padroes_do_manifesto_sao_os_valores_do_workflow():
    """Os valores vencedores do comparativo ficam nos dois lugares, iguais."""
    api = _api()
    for c in _manifesto()["campos"]:
        if "padrao" in c and c["tipo"] == "numero":
            assert api[c["no"]]["inputs"][c["entrada"]] == c["padrao"], c["id"]


def test_uma_imagem_so_e_nunca_a_mesma_em_duas_entradas():
    api = _api()
    carregar = [k for k, no in api.items() if no["class_type"] == "LoadImage"]
    assert carregar == ["7"] and api["7"]["inputs"]["image"] == "__IMAGEM__"
    texto = api["8"]
    assert texto["class_type"] == "TextEncodeQwenImage21"
    assert [k for k in texto["inputs"] if k.startswith("images.")] == ["images.image_1"]
    assert texto["inputs"]["images.image_1"] == ["15", 0] and api["15"]["inputs"]["image"] == ["7", 0]
    wf = Workflow(PASTA / "prompt_hq")
    assert wf.referencias() == [] and wf.precisa_de_base()
    pronto, usados = wf.montar({"imagem": "solo_render/base_1.jpg", "positivo": "Image 1 is the only reference", "seed": 7})
    assert [no["inputs"]["image"] for no in pronto.values() if no["class_type"] == "LoadImage"] == ["solo_render/base_1.jpg"]
    assert "__" not in json.dumps(pronto)


def test_mesmos_modelos_do_cena_e_saida_em_retrato_ampliada():
    api, cena = _api(), json.loads((PASTA / "cena" / "workflow_api.json").read_text(encoding="utf-8"))
    for no_cena, no_hq, entrada in (("1", "1", "unet_name"), ("5", "5", "clip_name"), ("6", "6", "vae_name"),
                                    ("2", "2", "lora_name")):
        assert api[no_hq]["inputs"][entrada] == cena[no_cena]["inputs"][entrada]
    latente = api[api["9"]["inputs"]["latent_image"][0]]
    if latente["class_type"] == "EmptyHunyuanImageLatent":       # este nó gera a metade do que recebe
        assert (latente["inputs"]["width"] // 2, latente["inputs"]["height"] // 2) == (1152, 2016)
    else:
        assert api["15"]["inputs"]["width"] == 1152 and api["15"]["inputs"]["height"] == 2016
    assert api["20"]["inputs"]["model_name"] == "4x-UltraSharp.pth"
    assert api["22"]["inputs"]["scale_by"] == 0.5 and api["21"]["inputs"]["image"] == ["10", 0]
    assert api["23"]["inputs"]["images"] == ["22", 0] and api["11"]["inputs"]["images"] == ["10", 0]


def test_comparativo_troca_a_abertura_de_tres_imagens_pela_de_uma():
    spec = importlib.util.spec_from_file_location("comparar_prompt_hq", PASTA / "prompt_hq" / "comparar.py")
    comparar = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(comparar)
    texto = comparar.para_hq(comparar.ABERTURA_CENA + " She sits on a bench.")
    assert texto.startswith(comparar.ABERTURA_HQ) and "image 2" not in texto.lower() and texto.endswith("bench.")
    from nucleo import fila_render
    assert comparar.ABERTURA_HQ == fila_render.ABERTURA_PROMPT_HQ
