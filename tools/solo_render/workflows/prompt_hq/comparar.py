# -*- coding: utf-8 -*-
"""Teste comparativo do /prompt: o workflow `cena` de hoje contra o `prompt_hq` em várias configurações, com a mesma
seed, e uma prancha (PNG com rótulos) por prompt.

    python comparar.py --prompts prompts.json [--onde nuvem|local] [--conta principal|reserva] [--seed 3737]
                       [--so cena,hq_cfg1,...] [--refazer] [--saida PASTA] [--comfy-url http://127.0.0.1:8188]

`--prompts` é um JSON: [{"id", "titulo", "base": "caminho da foto de referência", "positivo": "prompt do /prompt"}],
com o prompt do jeito que o servidor escreve para o `cena` ("Recreate the woman from image 1 ... Images 2 and 3 ...").
Para o `prompt_hq` a abertura vira a de uma imagem só (`para_hq`). "negativo" é opcional.

Configurações (CONFIGURACOES): `cena` roda o workflow de produção como o servidor manda hoje (a mesma foto em image 1,
2 e 3, CFG 1, 25 passos, Unlocked 0,7); as `hq_*` rodam o `prompt_hq` com CFG, passos, amostrador, Unlocked e o jeito
de entrar a referência (`ref`: "1mp" = reduzida sem cortar, com latente próprio em retrato; "cheia" = cortada em
1152x2016, que vira também o tamanho da saída, como no `cena`).

Cada imagem é medida (`medir`, com o InsightFace do venv do ComfyUI): quantos rostos aparecem (mais de um = mulher
duplicada), a semelhança do maior rosto com a referência (ArcFace, cosseno; acima de ~0,5 é a mesma pessoa) e a
nitidez do rosto (variância do Laplaciano no recorte). Tudo vai para --saida (padrão:
%LOCALAPPDATA%\\Solo\\Render\\testes\\prompt_hq), fora do repositório: é mídia privada. Rode com o Python do venv do
ComfyUI (Pillow, numpy, OpenCV e InsightFace).
"""
import argparse
import io
import json
import os
import sys
import time
from copy import deepcopy
from pathlib import Path

AQUI = Path(__file__).resolve().parent
RAIZ = AQUI.parent.parent
sys.path.insert(0, str(RAIZ))

from comfy_cliente import Comfy, ErroComfy, Workflow  # noqa: E402

PASTA_DADOS = Path(os.getenv("LOCALAPPDATA") or Path.home()) / "Solo" / "Render"
ABERTURA_CENA = ("Recreate the woman from image 1 in a new photo. Images 2 and 3 show the same woman: use them only "
                 "as reference for her face and identity.")
ABERTURA_HQ = ("Image 1 is the only reference: create a completely new photo of this same single woman, with her "
               "face, identity and body from image 1.")

# nome → workflow e o que muda nele
CONFIGURACOES = {
    "cena": {"workflow": "cena"},
    "hq_cfg1": {"cfg": 1.0, "passos": 25, "sampler": "euler", "unlocked": 0.5, "ref": "1mp"},
    "hq_cfg2.5": {"cfg": 2.5, "passos": 25, "sampler": "euler", "unlocked": 0.5, "ref": "1mp"},
    "hq_cfg4": {"cfg": 4.0, "passos": 25, "sampler": "euler", "unlocked": 0.5, "ref": "1mp"},
    "hq_30p_euler": {"cfg": 2.5, "passos": 30, "sampler": "euler", "unlocked": 0.5, "ref": "1mp"},
    "hq_30p_ersde": {"cfg": 2.5, "passos": 30, "sampler": "er_sde", "unlocked": 0.5, "ref": "1mp"},
    "hq_sem_lora": {"cfg": 2.5, "passos": 30, "sampler": "er_sde", "unlocked": 0.0, "ref": "1mp"},
    "hq_ref_cheia": {"cfg": 2.5, "passos": 30, "sampler": "er_sde", "unlocked": 0.5, "ref": "cheia"},
    "hq_ref_2.3mp": {"cfg": 2.5, "passos": 30, "sampler": "er_sde", "unlocked": 0.5, "ref": "2.3mp"},
}


def para_hq(texto: str) -> str:
    """O prompt do `cena` com a abertura de uma imagem só (o resto, a cena, fica igual)."""
    texto = (texto or "").strip()
    if texto.startswith(ABERTURA_CENA):
        return ABERTURA_HQ + texto[len(ABERTURA_CENA):]
    return texto.replace("image 2", "image 1").replace("Images 2 and 3", "Image 1")


def ajustar_hq(pronto: dict, c: dict) -> dict:
    """O grafo do prompt_hq com o amostrador, o Unlocked (0 = fora do grafo) e o jeito de entrar a referência."""
    wf = deepcopy(pronto)
    wf["9"]["inputs"]["sampler_name"] = c["sampler"]
    if c["unlocked"] <= 0:
        wf.pop("2", None)
        wf["4"]["inputs"]["model"] = ["1", 0]
    if c["ref"].endswith("mp"):                      # a referência reduzida a N megapixels, sem cortar
        wf["15"]["inputs"]["megapixels"] = float(c["ref"][:-2])
    if c["ref"] == "cheia":
        wf["15"] = {"inputs": {"image": ["7", 0], "upscale_method": "lanczos", "width": 1152, "height": 2016,
                               "crop": "center"}, "class_type": "ImageScale"}
        wf["9"]["inputs"]["latent_image"] = ["8", 2]
        wf.pop("18", None)
    return wf


def executor(onde: str, comfy_url: str, conta: str):
    if onde == "local":
        return Comfy(comfy_url)
    from executor_modal import ExecutorModal
    arq = PASTA_DADOS / ("nuvem.json" if conta == "principal" else f"nuvem_{conta}.json")
    dados = json.loads(arq.read_text(encoding="utf-8")) if arq.exists() else {}
    return ExecutorModal(dados.get("nuvem_url", ""), dados.get("nuvem_chave", ""))


class Medidor:
    """Rostos (InsightFace buffalo_l): quantos, semelhança com a referência e nitidez do maior."""

    def __init__(self):
        import numpy as np
        from insightface.app import FaceAnalysis
        self.np = np
        self.app = FaceAnalysis(name="buffalo_l", providers=["CUDAExecutionProvider", "CPUExecutionProvider"])
        self.app.prepare(ctx_id=0, det_size=(640, 640))

    def _rostos(self, conteudo: bytes):
        import cv2
        img = cv2.imdecode(self.np.frombuffer(conteudo, self.np.uint8), cv2.IMREAD_COLOR)
        return img, [f for f in self.app.get(img) if f.det_score >= 0.6]

    def embedding(self, conteudo: bytes):
        _, rostos = self._rostos(conteudo)
        if not rostos:
            return None
        maior = max(rostos, key=lambda f: (f.bbox[2] - f.bbox[0]) * (f.bbox[3] - f.bbox[1]))
        return maior.normed_embedding

    def medir(self, conteudo: bytes, ref) -> dict:
        import cv2
        img, rostos = self._rostos(conteudo)
        r = {"rostos": len(rostos)}
        if not rostos:
            return r
        maior = max(rostos, key=lambda f: (f.bbox[2] - f.bbox[0]) * (f.bbox[3] - f.bbox[1]))
        if ref is not None:
            r["arcface"] = round(float(self.np.dot(maior.normed_embedding, ref)), 3)
        x0, y0, x1, y1 = (int(v) for v in maior.bbox)
        recorte = img[max(0, y0):max(0, y1), max(0, x0):max(0, x1)]
        if recorte.size:
            cinza = cv2.cvtColor(cv2.resize(recorte, (256, 256)), cv2.COLOR_BGR2GRAY)
            r["nitidez_rosto"] = round(float(cv2.Laplacian(cinza, cv2.CV_64F).var()), 1)
        return r


def rotulo(nome: str, r: dict) -> str:
    if r.get("erro"):
        return "erro: " + r["erro"][:50]
    partes = [f"{r.get('segundos', 0):.0f} s"]
    if "rostos" in r:
        partes.append(f"{r['rostos']} rosto(s)")
    if "arcface" in r:
        partes.append(f"ArcFace {r['arcface']:.2f}")
    if "nitidez_rosto" in r:
        partes.append(f"nit {r['nitidez_rosto']:.0f}")
    return " · ".join(partes)


def descricao(nome: str) -> str:
    c = CONFIGURACOES[nome]
    if c.get("workflow") == "cena":
        return "cena (3 imgs) CFG1 25p euler U0.7"
    return f"CFG{c['cfg']:g} {c['passos']}p {c['sampler']} U{c['unlocked']:g} ref {c['ref']}"


def prancha(titulo: str, celulas: list, alvo: Path, altura: int = 760) -> None:
    """Uma grade de uma linha: cada célula é (rótulo, bytes da imagem | None, linha 2, linha 3)."""
    from PIL import Image, ImageDraw, ImageFont
    try:
        fonte, pequena = ImageFont.truetype("arial.ttf", 20), ImageFont.truetype("arial.ttf", 16)
    except OSError:
        fonte = pequena = ImageFont.load_default()
    quadros = []
    for nome, conteudo, l2, l3 in celulas:
        if conteudo:
            with Image.open(io.BytesIO(conteudo)) as img:
                img = img.convert("RGB")
                img = img.resize((max(1, round(img.width * altura / img.height)), altura), Image.LANCZOS)
        else:
            img = Image.new("RGB", (round(altura * 0.5714), altura), (40, 40, 40))
        quadros.append((nome, img, l2, l3))
    largura = sum(q[1].width for q in quadros) + 8 * (len(quadros) + 1)
    folha = Image.new("RGB", (largura, altura + 130), (16, 16, 16))
    desenho = ImageDraw.Draw(folha)
    desenho.text((8, 8), titulo, fill=(255, 255, 255), font=fonte)
    x = 8
    for nome, img, l2, l3 in quadros:
        folha.paste(img, (x, 44))
        desenho.text((x, altura + 50), nome, fill=(255, 220, 140), font=fonte)
        desenho.text((x, altura + 78), l2, fill=(210, 210, 210), font=pequena)
        desenho.text((x, altura + 100), l3, fill=(170, 200, 255), font=pequena)
        x += img.width + 8
    alvo.parent.mkdir(parents=True, exist_ok=True)
    folha.save(alvo, "PNG")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Teste comparativo do /prompt: cena x prompt_hq")
    ap.add_argument("--prompts", required=True)
    ap.add_argument("--onde", choices=("local", "nuvem"), default="nuvem")
    ap.add_argument("--conta", default="principal")
    ap.add_argument("--seed", default="3737")
    ap.add_argument("--so", default="", help="só estas configurações, separadas por vírgula")
    ap.add_argument("--refazer", action="store_true")
    ap.add_argument("--sem-medir", action="store_true")
    ap.add_argument("--saida", default=str(PASTA_DADOS / "testes" / "prompt_hq"))
    ap.add_argument("--comfy-url", default="http://127.0.0.1:8188")
    args = ap.parse_args(argv)
    for fluxo in (sys.stdout, sys.stderr):
        try:
            fluxo.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    workflows = {"cena": Workflow(RAIZ / "workflows" / "cena"), "prompt_hq": Workflow(AQUI)}
    ex = executor(args.onde, args.comfy_url, args.conta)
    if not ex.no_ar():
        print(f"✘ o executor ({args.onde}) não respondeu")
        return 1
    medidor = None if args.sem_medir else Medidor()
    prompts = json.loads(Path(args.prompts).read_text(encoding="utf-8-sig"))
    escolhidas = [c for c in (args.so.split(",") if args.so else CONFIGURACOES) if c in CONFIGURACOES]
    pasta = Path(args.saida)
    pasta.mkdir(parents=True, exist_ok=True)
    registro_geral = pasta / "resultados.json"
    feitos = {}
    if registro_geral.is_file():
        for r in json.loads(registro_geral.read_text(encoding="utf-8")):
            feitos[(r.get("prompt"), r.get("configuracao"))] = r
    for p in prompts:
        base = Path(p["base"]).read_bytes()
        ref = medidor.embedding(base) if medidor else None
        for nome in escolhidas:
            c = CONFIGURACOES[nome]
            chave = (p["id"], nome)
            antigo = feitos.get(chave)
            if antigo and antigo.get("arquivo") and Path(antigo["arquivo"]).is_file() and not args.refazer:
                continue
            wf = workflows[c.get("workflow", "prompt_hq")]
            marca = f"phq_{p['id']}_{int(time.time())}{Path(p['base']).suffix.lower()}"
            nome_img = ex.enviar_imagem(base, marca)
            registro = {"prompt": p["id"], "configuracao": nome, "descricao": descricao(nome), "seed": int(args.seed),
                        "onde": args.onde}
            proprio = {"negativo": p["negativo"]} if (p.get("negativo") or "").strip() else {}
            if c.get("workflow") == "cena":
                pronto, _ = wf.montar({"imagem": nome_img, "ref1": nome_img, "ref2": nome_img, **proprio,
                                       "positivo": p["positivo"], "seed": args.seed})
            else:
                pronto, _ = wf.montar({"imagem": nome_img, "positivo": para_hq(p["positivo"]), "seed": args.seed,
                                       "cfg": c["cfg"], "passos": c["passos"], "unlocked_forca": c["unlocked"]})
                pronto = ajustar_hq(pronto, c)
            inicio = time.monotonic()
            try:
                hist = ex.esperar(ex.enfileirar(pronto), float(wf.manifesto.get("limite_s") or 1500), lambda s: None)
                saidas = hist.get("outputs") or {}
                principal = ex.baixar(wf.arquivo_de_saida(hist))
                alvo = pasta / f"{p['id']}_{nome}.png"
                alvo.write_bytes(principal)
                registro.update(segundos=round(time.monotonic() - inicio, 1), arquivo=str(alvo))
                tempos = getattr(ex, "ultimos_tempos", None)
                if tempos:
                    registro["tempos_nuvem"] = tempos
                reserva = (saidas.get(str((wf.manifesto.get("saida") or {}).get("reserva"))) or {}).get("images") or []
                if reserva:
                    nativo = ex.baixar(reserva[0])
                    alvo_n = pasta / f"{p['id']}_{nome}_nativo.png"
                    alvo_n.write_bytes(nativo)
                    registro["arquivo_nativo"] = str(alvo_n)
                    if medidor:
                        registro["nativo"] = medidor.medir(nativo, ref)
                if medidor:
                    registro.update(medidor.medir(principal, ref))
            except ErroComfy as e:
                registro["erro"] = str(e)[:300]
            feitos[chave] = registro
            print(json.dumps(registro, ensure_ascii=False), flush=True)
            registro_geral.write_text(json.dumps(list(feitos.values()), ensure_ascii=False, indent=2), encoding="utf-8")
        celulas = [("referência", base, "image 1", "")]
        for nome in CONFIGURACOES:
            r = feitos.get((p["id"], nome))
            if not r:
                continue
            arq = Path(r.get("arquivo_nativo") or r.get("arquivo") or "")
            celulas.append((nome, arq.read_bytes() if arq.is_file() else None, descricao(nome), rotulo(nome, r)))
        alvo = pasta / f"prancha_{p['id']}.png"
        prancha(f"/prompt · {p.get('titulo') or p['id']} · seed {args.seed} · {args.onde}", celulas, alvo)
        print("prancha:", alvo, flush=True)
    print("resultados:", registro_geral)
    return 0


if __name__ == "__main__":
    sys.exit(main())
