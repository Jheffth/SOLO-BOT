# -*- coding: utf-8 -*-
"""Teste comparativo do workflow pose_casal no ComfyUI local: cada posição roda em várias configurações (com e sem
LoRA), com a mesma seed, e sai uma prancha (grade em PNG, com rótulos) por posição.

    python comparar.py --casal casal.png --rosto-dela ela.jpg [--rosto-dele ele.jpg] --prompts prompts.json
                       [--seed 3737] [--passos 30] [--lora-a "A.safetensors"] [--lora-b "B.safetensors"]
                       [--so puro_cfg1,lora_a] [--saida PASTA] [--comfy-url http://127.0.0.1:8188]

`--prompts` é um JSON com as posições (ver prompts.exemplo.json): [{"id", "titulo", "positivo", "positivo_zh"}].
`positivo` é o prompt em inglês; `positivo_zh` é o prompt curto em chinês que o LoRA B espera (sem ele, a posição não
roda nas configurações do LoRA B e a prancha anota "não cobre").

Configurações (as do plano de teste; a mesma seed em todas as de uma posição):
    puro_cfg1   sem LoRA, CFG 1
    puro_cfg4   sem LoRA, CFG 4
    lora_a      LoRA A a 0,9, CFG 4, prompt em inglês
    lora_b      LoRA B a 1,0, CFG 4, prompt em chinês
    a_b         LoRA A a 0,7 + LoRA B a 0,7, CFG 4, prompt em inglês

Mede o tempo de cada rodada e o pico de VRAM (nvidia-smi, a placa inteira). Tudo o que sai vai para --saida (padrão:
%LOCALAPPDATA%\\Solo\\Render\\testes\\pose_casal), fora do repositório: é mídia privada. Precisa do Pillow (use o
Python do venv do ComfyUI). Um LoRA que não está em models/loras é pulado, com o aviso na prancha.
"""
import argparse
import io
import json
import os
import subprocess
import sys
import threading
import time
from copy import deepcopy
from pathlib import Path

AQUI = Path(__file__).resolve().parent
sys.path.insert(0, str(AQUI.parent.parent))

from comfy_cliente import Comfy, ErroComfy, Workflow  # noqa: E402

PASTA_DADOS = Path(os.getenv("LOCALAPPDATA") or Path.home()) / "Solo" / "Render"
LORA_A = "NSFW Qwen by TheseAlpacas V2.safetensors"
LORA_B = "Qwen-Image-2.1 NSFW Image Edit.safetensors"
# nome → (força do A, força do B, CFG, qual prompt)
CONFIGURACOES = {
    "puro_cfg1": (0.0, 0.0, 1.0, "positivo"),
    "puro_cfg4": (0.0, 0.0, 4.0, "positivo"),
    "lora_a": (0.9, 0.0, 4.0, "positivo"),
    "lora_b": (0.0, 1.0, 4.0, "positivo_zh"),
    "a_b": (0.7, 0.7, 4.0, "positivo"),
}


def com_loras(pronto: dict, lora_a: str, forca_a: float, lora_b: str, forca_b: float) -> dict:
    """O grafo com os LoRAs desta rodada: o nó 2 é o LoRA A; o B entra como nó "3", depois dele. LoRA com força 0 sai
    do grafo (assim a rodada "puro" não depende de o arquivo existir)."""
    wf = deepcopy(pronto)
    origem = ["1", 0]
    if forca_a > 0:
        wf["2"]["inputs"].update(lora_name=lora_a, strength_model=forca_a, model=origem)
        origem = ["2", 0]
    else:
        wf.pop("2", None)
    if forca_b > 0:
        wf["3"] = {"class_type": "LoraLoaderModelOnly", "inputs": {"lora_name": lora_b, "strength_model": forca_b, "model": origem},
                   "_meta": {"title": "LoRA B"}}
        origem = ["3", 0]
    wf["4"]["inputs"]["model"] = origem
    return wf


class MedidorDeVram:
    """Pico de memória usada na placa enquanto a rodada acontece (MiB), pelo nvidia-smi."""

    def __init__(self):
        self.pico, self._parar, self._linha = 0, threading.Event(), None

    def _ler(self):
        while not self._parar.is_set():
            try:
                saida = subprocess.run(["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
                                       capture_output=True, text=True, timeout=10).stdout.split()
                self.pico = max(self.pico, int(saida[0]))
            except Exception:  # noqa: BLE001 — sem a medida, a rodada segue
                pass
            self._parar.wait(1.0)

    def __enter__(self):
        self._linha = threading.Thread(target=self._ler, daemon=True)
        self._linha.start()
        return self

    def __exit__(self, *_):
        self._parar.set()


def loras_instalados(comfy_url: str) -> set:
    import urllib.request
    try:
        with urllib.request.urlopen(comfy_url.rstrip("/") + "/object_info/LoraLoaderModelOnly", timeout=30) as r:
            dados = json.loads(r.read())
        return set(dados["LoraLoaderModelOnly"]["input"]["required"]["lora_name"][0])
    except Exception:  # noqa: BLE001
        return set()


def prancha(titulo: str, celulas: list, alvo: Path, altura: int = 720) -> None:
    """Uma grade de uma linha: cada célula é (rótulo, bytes da imagem | None, nota)."""
    from PIL import Image, ImageDraw, ImageFont
    try:
        fonte, pequena = ImageFont.truetype("arial.ttf", 22), ImageFont.truetype("arial.ttf", 17)
    except OSError:
        fonte = pequena = ImageFont.load_default()
    quadros = []
    for rotulo, conteudo, nota in celulas:
        if conteudo:
            with Image.open(io.BytesIO(conteudo)) as img:
                img = img.convert("RGB")
                img = img.resize((max(1, round(img.width * altura / img.height)), altura), Image.LANCZOS)
        else:
            img = Image.new("RGB", (round(altura * 0.5625), altura), (40, 40, 40))
        quadros.append((rotulo, img, nota))
    largura = sum(q[1].width for q in quadros) + 8 * (len(quadros) + 1)
    folha = Image.new("RGB", (largura, altura + 118), (16, 16, 16))
    desenho = ImageDraw.Draw(folha)
    desenho.text((8, 8), titulo, fill=(255, 255, 255), font=fonte)
    x = 8
    for rotulo, img, nota in quadros:
        folha.paste(img, (x, 44))
        desenho.text((x, altura + 50), rotulo, fill=(255, 220, 140), font=fonte)
        desenho.text((x, altura + 80), nota, fill=(210, 210, 210), font=pequena)
        x += img.width + 8
    alvo.parent.mkdir(parents=True, exist_ok=True)
    folha.save(alvo, "PNG")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Teste comparativo do pose_casal no ComfyUI local")
    ap.add_argument("--casal", required=True, help="foto do casal (image 1)")
    ap.add_argument("--rosto-dela", required=True, help="foto do rosto dela (image 2)")
    ap.add_argument("--rosto-dele", help="foto do rosto dele (image 3, opcional)")
    ap.add_argument("--prompts", required=True, help="JSON com as posições")
    ap.add_argument("--seed", default="3737")
    ap.add_argument("--passos", type=int, default=30)
    ap.add_argument("--lora-a", default=LORA_A)
    ap.add_argument("--lora-b", default=LORA_B)
    ap.add_argument("--so", default="", help="só estas configurações, separadas por vírgula")
    ap.add_argument("--saida", default=str(PASTA_DADOS / "testes" / "pose_casal"))
    ap.add_argument("--comfy-url", default="http://127.0.0.1:8188")
    args = ap.parse_args(argv)
    for fluxo in (sys.stdout, sys.stderr):
        try:
            fluxo.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    wf = Workflow(AQUI)
    comfy = Comfy(args.comfy_url)
    if not comfy.no_ar():
        print("✘ o ComfyUI local não respondeu em " + args.comfy_url)
        return 1
    posicoes = json.loads(Path(args.prompts).read_text(encoding="utf-8-sig"))
    escolhidas = [c for c in (args.so.split(",") if args.so else CONFIGURACOES) if c in CONFIGURACOES]
    instalados = loras_instalados(args.comfy_url)
    falta_a, falta_b = args.lora_a not in instalados, args.lora_b not in instalados
    casal = Path(args.casal).read_bytes()
    pasta = Path(args.saida)
    pasta.mkdir(parents=True, exist_ok=True)
    marca = f"pose_casal_teste_{int(time.time())}"
    valores_fixos = {"imagem": comfy.enviar_imagem(casal, f"{marca}_casal{Path(args.casal).suffix.lower()}"),
                     "ref1": comfy.enviar_imagem(Path(args.rosto_dela).read_bytes(), f"{marca}_ela{Path(args.rosto_dela).suffix.lower()}")}
    if args.rosto_dele:
        valores_fixos["ref2"] = comfy.enviar_imagem(Path(args.rosto_dele).read_bytes(), f"{marca}_ele{Path(args.rosto_dele).suffix.lower()}")
    limite = float(wf.manifesto.get("limite_s") or 1500)
    resultados = []
    for pos in posicoes:
        celulas = [("entrada", casal, "foto do casal")]
        for nome in escolhidas:
            forca_a, forca_b, cfg, qual = CONFIGURACOES[nome]
            texto = (pos.get(qual) or "").strip()
            motivo = ("não cobre (sem prompt em chinês)" if not texto and qual == "positivo_zh" else "sem prompt" if not texto
                      else f"falta o LoRA A ({args.lora_a})" if forca_a > 0 and falta_a
                      else f"falta o LoRA B ({args.lora_b})" if forca_b > 0 and falta_b else "")
            registro = {"posicao": pos.get("id"), "configuracao": nome, "lora_a": forca_a, "lora_b": forca_b, "cfg": cfg,
                        "passos": args.passos, "seed": int(args.seed)}
            if motivo:
                registro["pulado"] = motivo
                celulas.append((nome, None, motivo))
                resultados.append(registro)
                print(json.dumps(registro, ensure_ascii=False))
                continue
            pronto, _usados = wf.montar({**valores_fixos, "positivo": texto, "seed": args.seed, "cfg": cfg, "passos": args.passos,
                                         "lora_forca": max(forca_a, 0.0)})
            pronto = com_loras(pronto, args.lora_a, forca_a, args.lora_b, forca_b)
            inicio = time.monotonic()
            try:
                with MedidorDeVram() as vram:
                    hist = comfy.esperar(comfy.enfileirar(pronto), limite, lambda s: None)
                    imagem = comfy.baixar(wf.arquivo_de_saida(hist))
                registro.update(segundos=round(time.monotonic() - inicio, 1), vram_pico_mib=vram.pico)
                alvo = pasta / f"{pos.get('id')}_{nome}.png"
                alvo.write_bytes(imagem)
                registro["arquivo"] = str(alvo)
                celulas.append((nome, imagem, f"{registro['segundos']:.0f} s · {vram.pico / 1024:.1f} GB · CFG {cfg:g}"))
            except ErroComfy as e:
                registro["erro"] = str(e)[:300]
                celulas.append((nome, None, "erro: " + str(e)[:60]))
            resultados.append(registro)
            print(json.dumps(registro, ensure_ascii=False))
        folha = pasta / f"prancha_{pos.get('id')}.png"
        prancha(f"pose_casal · {pos.get('titulo') or pos.get('id')} · seed {args.seed} · {args.passos} passos", celulas, folha)
        print("prancha:", folha)
    (pasta / "resultados.json").write_text(json.dumps(resultados, ensure_ascii=False, indent=2), encoding="utf-8")
    print("resultados:", pasta / "resultados.json")
    return 0


if __name__ == "__main__":
    sys.exit(main())
