# -*- coding: utf-8 -*-
"""Teste comparativo do workflow pose_casal no ComfyUI local: cada posição roda em várias configurações (com e sem
LoRA), com a mesma seed, e sai uma prancha (grade em PNG, com rótulos) por posição.

    python comparar.py --casal casal.png --rosto-dela ela.jpg [--rosto-dele ele.jpg] --prompts prompts.json
                       [--seed 3737] [--so omni,omni_unlocked] [--refazer] [--saida PASTA]
                       [--lora-a "A.safetensors"] [--lora-c "C.safetensors"] [--comfy-url http://127.0.0.1:8188]

`--prompts` é um JSON com as posições (ver prompts.exemplo.json): [{"id", "titulo", "positivo"}], com o prompt em
inglês; "negativo" é opcional (sem ele vale o do manifesto). A mesma seed vale para todas as configurações de uma posição.

Configurações (nó 2 = LoRA Unlocked; nó 3 = LoRA da posição):
    puro_cfg1        sem LoRA, CFG 1, 30 passos
    puro_cfg4        sem LoRA, CFG 4, 30 passos
    unlocked         só o Unlocked a 0,5, CFG 4, 30 passos
    omni             Uncensored Omni (c) a 1,0 no nó 3, com os valores do cartão dele: CFG 5, 35 passos
    omni_unlocked    o mesmo, com o Unlocked a 0,5
    lora_a           LoRA (a) a 0,9 no nó 3, CFG 4, 30 passos
    lora_a_unlocked  o mesmo, com o Unlocked a 0,5

A prancha é cumulativa: o que já foi gerado na pasta de saída é reaproveitado (a não ser com --refazer), e toda rodada
nova entra na mesma prancha. Assim dá para rodar hoje o que já está no PC e, quando o LoRA (a) chegar, só
`--so lora_a,lora_a_unlocked`: as linhas novas aparecem ao lado das antigas. Uma configuração cujo LoRA não está em
models/loras é pulada, com o aviso na prancha.

Mede o tempo de cada rodada e o pico de VRAM (nvidia-smi, a placa inteira). Tudo vai para --saida (padrão:
%LOCALAPPDATA%\\Solo\\Render\\testes\\pose_casal), fora do repositório: é mídia privada. Precisa do Pillow (use o
Python do venv do ComfyUI).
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
UNLOCKED = "Qwen_2.1_Unlocked_V1.safetensors"
LORA_A = "NSFW Qwen by TheseAlpacas V2.safetensors"
LORA_C = "chatrlabs-omni-lora-v0.1-bf16.safetensors"
# nome → força do Unlocked (nó 2), qual LoRA no nó 3 ("" | "a" | "c"), força dele, CFG e passos
CONFIGURACOES = {
    "puro_cfg1": {"unlocked": 0.0, "lora": "", "forca": 0.0, "cfg": 1.0, "passos": 30},
    "puro_cfg4": {"unlocked": 0.0, "lora": "", "forca": 0.0, "cfg": 4.0, "passos": 30},
    "unlocked": {"unlocked": 0.5, "lora": "", "forca": 0.0, "cfg": 4.0, "passos": 30},
    "omni": {"unlocked": 0.0, "lora": "c", "forca": 1.0, "cfg": 5.0, "passos": 35},
    "omni_unlocked": {"unlocked": 0.5, "lora": "c", "forca": 1.0, "cfg": 5.0, "passos": 35},
    "lora_a": {"unlocked": 0.0, "lora": "a", "forca": 0.9, "cfg": 4.0, "passos": 30},
    "lora_a_unlocked": {"unlocked": 0.5, "lora": "a", "forca": 0.9, "cfg": 4.0, "passos": 30},
}


def com_loras(pronto: dict, unlocked: float, lora: str, forca: float) -> dict:
    """O grafo com os LoRAs desta rodada: nó 2 = Unlocked, nó 3 = o LoRA da posição (`lora` é o nome do arquivo).
    LoRA com força 0 sai do grafo, e o modelo liga direto no que sobrou (a rodada "puro" não carrega arquivo nenhum)."""
    wf = deepcopy(pronto)
    origem = ["1", 0]
    if unlocked > 0:
        wf["2"]["inputs"].update(lora_name=UNLOCKED, strength_model=unlocked, model=origem)
        origem = ["2", 0]
    else:
        wf.pop("2", None)
    if forca > 0 and lora:
        wf["3"]["inputs"].update(lora_name=lora, strength_model=forca, model=origem)
        origem = ["3", 0]
    else:
        wf.pop("3", None)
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


def rotulo(nome: str, r: dict) -> str:
    """A linha de baixo de cada célula da prancha: o que a rodada mediu, ou por que não rodou."""
    if r.get("pulado"):
        return r["pulado"]
    if r.get("erro"):
        return "erro: " + r["erro"][:60]
    c = CONFIGURACOES.get(nome, {})
    return f"{r.get('segundos', 0):.0f} s · {r.get('vram_pico_mib', 0) / 1024:.1f} GB · CFG {c.get('cfg', 0):g} · {c.get('passos', 0)} p"


def prancha(titulo: str, celulas: list, alvo: Path, altura: int = 720) -> None:
    """Uma grade de uma linha: cada célula é (rótulo, bytes da imagem | None, nota)."""
    from PIL import Image, ImageDraw, ImageFont
    try:
        fonte, pequena = ImageFont.truetype("arial.ttf", 22), ImageFont.truetype("arial.ttf", 17)
    except OSError:
        fonte = pequena = ImageFont.load_default()
    quadros = []
    for nome, conteudo, nota in celulas:
        if conteudo:
            with Image.open(io.BytesIO(conteudo)) as img:
                img = img.convert("RGB")
                img = img.resize((max(1, round(img.width * altura / img.height)), altura), Image.LANCZOS)
        else:
            img = Image.new("RGB", (round(altura * 0.5625), altura), (40, 40, 40))
        quadros.append((nome, img, nota))
    largura = sum(q[1].width for q in quadros) + 8 * (len(quadros) + 1)
    folha = Image.new("RGB", (largura, altura + 118), (16, 16, 16))
    desenho = ImageDraw.Draw(folha)
    desenho.text((8, 8), titulo, fill=(255, 255, 255), font=fonte)
    x = 8
    for nome, img, nota in quadros:
        folha.paste(img, (x, 44))
        desenho.text((x, altura + 50), nome, fill=(255, 220, 140), font=fonte)
        desenho.text((x, altura + 80), nota, fill=(210, 210, 210), font=pequena)
        x += img.width + 8
    alvo.parent.mkdir(parents=True, exist_ok=True)
    folha.save(alvo, "PNG")


def montar_prancha(pasta: Path, pos: dict, casal: bytes, feitos: dict, seed) -> Path:
    """A prancha da posição com TUDO o que já existe dela na pasta, na ordem das configurações."""
    celulas = [("entrada", casal, "foto do casal")]
    for nome in CONFIGURACOES:
        r = feitos.get((pos.get("id"), nome))
        if not r:
            continue
        arquivo = Path(r["arquivo"]) if r.get("arquivo") else None
        celulas.append((nome, arquivo.read_bytes() if arquivo and arquivo.is_file() else None, rotulo(nome, r)))
    alvo = pasta / f"prancha_{pos.get('id')}.png"
    prancha(f"pose_casal · {pos.get('titulo') or pos.get('id')} · seed {seed}", celulas, alvo)
    return alvo


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Teste comparativo do pose_casal no ComfyUI local")
    ap.add_argument("--casal", required=True, help="foto do casal (image 1)")
    ap.add_argument("--rosto-dela", required=True, help="foto do rosto dela (image 2)")
    ap.add_argument("--rosto-dele", help="foto do rosto dele (image 3, opcional)")
    ap.add_argument("--prompts", required=True, help="JSON com as posições")
    ap.add_argument("--seed", default="3737")
    ap.add_argument("--lora-a", default=LORA_A)
    ap.add_argument("--lora-c", default=LORA_C)
    ap.add_argument("--so", default="", help="só estas configurações, separadas por vírgula")
    ap.add_argument("--refazer", action="store_true", help="gera de novo o que já existe na pasta de saída")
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
    arquivos = {"a": args.lora_a, "c": args.lora_c, "": ""}
    casal = Path(args.casal).read_bytes()
    pasta = Path(args.saida)
    pasta.mkdir(parents=True, exist_ok=True)
    registro_geral = pasta / "resultados.json"
    feitos = {}
    if registro_geral.is_file():                     # o que já foi rodado antes continua valendo (prancha cumulativa)
        for r in json.loads(registro_geral.read_text(encoding="utf-8")):
            feitos[(r.get("posicao"), r.get("configuracao"))] = r
    marca = f"pose_casal_teste_{int(time.time())}"
    valores_fixos = {"imagem": comfy.enviar_imagem(casal, f"{marca}_casal{Path(args.casal).suffix.lower()}"),
                     "ref1": comfy.enviar_imagem(Path(args.rosto_dela).read_bytes(), f"{marca}_ela{Path(args.rosto_dela).suffix.lower()}")}
    if args.rosto_dele:
        valores_fixos["ref2"] = comfy.enviar_imagem(Path(args.rosto_dele).read_bytes(), f"{marca}_ele{Path(args.rosto_dele).suffix.lower()}")
    limite = float(wf.manifesto.get("limite_s") or 1500)
    for pos in posicoes:
        for nome in escolhidas:
            c = CONFIGURACOES[nome]
            chave = (pos.get("id"), nome)
            antigo = feitos.get(chave)
            if antigo and antigo.get("arquivo") and Path(antigo["arquivo"]).is_file() and not args.refazer:
                print(json.dumps({**antigo, "reaproveitado": True}, ensure_ascii=False))
                continue
            texto = (pos.get("positivo") or "").strip()
            lora = arquivos[c["lora"]]
            motivo = ("sem prompt" if not texto
                      else f"falta o LoRA Unlocked ({UNLOCKED})" if c["unlocked"] > 0 and UNLOCKED not in instalados
                      else f"falta o LoRA ({lora})" if c["forca"] > 0 and lora not in instalados else "")
            registro = {"posicao": pos.get("id"), "configuracao": nome, "unlocked": c["unlocked"], "lora": lora,
                        "lora_forca": c["forca"], "cfg": c["cfg"], "passos": c["passos"], "seed": int(args.seed)}
            if motivo:
                registro["pulado"] = motivo
            else:
                proprio = {"negativo": pos["negativo"]} if (pos.get("negativo") or "").strip() else {}
                pronto, _usados = wf.montar({**valores_fixos, **proprio, "positivo": texto, "seed": args.seed,
                                             "cfg": c["cfg"], "passos": c["passos"]})
                pronto = com_loras(pronto, c["unlocked"], lora, c["forca"])
                inicio = time.monotonic()
                try:
                    with MedidorDeVram() as vram:
                        hist = comfy.esperar(comfy.enfileirar(pronto), limite, lambda s: None)
                        imagem = comfy.baixar(wf.arquivo_de_saida(hist))
                    alvo = pasta / f"{pos.get('id')}_{nome}.png"
                    alvo.write_bytes(imagem)
                    registro.update(segundos=round(time.monotonic() - inicio, 1), vram_pico_mib=vram.pico, arquivo=str(alvo))
                except ErroComfy as e:
                    registro["erro"] = str(e)[:300]
            feitos[chave] = registro
            print(json.dumps(registro, ensure_ascii=False))
            registro_geral.write_text(json.dumps(list(feitos.values()), ensure_ascii=False, indent=2), encoding="utf-8")
        print("prancha:", montar_prancha(pasta, pos, casal, feitos, args.seed))
    print("resultados:", registro_geral)
    return 0


if __name__ == "__main__":
    sys.exit(main())
