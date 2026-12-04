# -*- coding: utf-8 -*-
"""Conferência automática de uma foto de cena do pose_casal (protótipo isolado: ainda não ligado ao fila_render).

Manda ao DeepSeek (o mesmo cliente de texto e visão do Solo Bot, nucleo/llm_provedores.py) a foto gerada, a foto do
casal que entrou e a posição pedida, e recebe um JSON:

    {"pessoas": 2, "posicao_ok": true, "rosto_ok": true, "problemas": ["..."]}

    python conferir.py --gerada saida.png --entrada casal.png --pedido "o que foi pedido" [--env C:\\...\\.env]
    python conferir.py --resultados resultados.json --entrada casal.png --prompts prompts.json   (as rodadas do comparar.py)

A chave vem de DEEPSEEK_API_KEY (no ambiente, ou no .env indicado; nunca é impressa). As imagens saem deste
computador para o DeepSeek: use só com as fotos do teste. Precisa do httpx (o venv do Solo Bot tem).
"""
import argparse
import base64
import json
import os
import re
import sys
from pathlib import Path

AQUI = Path(__file__).resolve().parent
RAIZ = AQUI.parents[3]

INSTRUCAO = """You check one generated photo for a production pipeline. You receive two pictures and a short text.
Picture 1 is the GENERATED photo. Picture 2 is the INPUT photo of the same couple (the reference for who the two
people are: faces, hair, skin tone, build). The text says which position or pose was REQUESTED for the generated photo.
Answer with ONE JSON object and nothing else:
{"pessoas": <how many people are visible in Picture 1, integer>,
 "posicao_ok": <true if Picture 1 shows the requested position or pose, else false>,
 "rosto_ok": <true if every face visible in Picture 1 clearly belongs to the same person as in Picture 2, else false;
              a face that is hidden or turned away does not count against it>,
 "problemas": [<short notes in Portuguese, one per problem: wrong number of people, wrong position, a face that
               changed, extra or missing limbs, merged bodies, deformed hands, different place or light, different
               clothes from Picture 2 where clothes are visible; empty list if there is none>]}
Be strict and literal: judge only what is visible. If anyone in either picture looks under 18, answer exactly
{"pessoas": 0, "posicao_ok": false, "rosto_ok": false, "problemas": ["RECUSA: aparência de menor de idade"]}."""
MIMES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}


def carregar_env(caminho) -> None:
    """Põe no ambiente as variáveis de um .env (sem sobrescrever as que já existem). Nada é impresso."""
    if not caminho or not Path(caminho).is_file():
        return
    for linha in Path(caminho).read_text(encoding="utf-8-sig", errors="replace").splitlines():
        m = re.match(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*?)\s*$", linha)
        if m and not linha.lstrip().startswith("#"):
            os.environ.setdefault(m.group(1), m.group(2).strip().strip('"').strip("'"))


def _imagem(caminho) -> tuple:
    p = Path(caminho)
    return MIMES.get(p.suffix.lower(), "image/jpeg"), base64.b64encode(p.read_bytes()).decode("ascii")


def ler_resposta(texto) -> dict:
    """O JSON da resposta, com os quatro campos sempre presentes e nos tipos certos. Resposta ilegível vira um problema."""
    try:
        m = re.search(r"\{.*\}", texto or "", re.S)
        d = json.loads(m.group(0)) if m else None
    except ValueError:
        d = None
    if not isinstance(d, dict):
        return {"pessoas": 0, "posicao_ok": False, "rosto_ok": False, "problemas": ["a IA não devolveu um JSON legível"]}
    try:
        pessoas = int(d.get("pessoas") or 0)
    except (TypeError, ValueError):
        pessoas = 0
    problemas = d.get("problemas")
    problemas = [str(x)[:200] for x in problemas if str(x).strip()] if isinstance(problemas, list) else []
    return {"pessoas": pessoas, "posicao_ok": d.get("posicao_ok") is True, "rosto_ok": d.get("rosto_ok") is True,
            "problemas": problemas}


def aprovada(r: dict) -> bool:
    """O critério de aceite da foto de cena: exatamente duas pessoas, a posição pedida, os rostos certos e nenhum problema."""
    return r.get("pessoas") == 2 and r.get("posicao_ok") is True and r.get("rosto_ok") is True and not r.get("problemas")


def conferir(gerada, entrada, pedido: str, chamar=None, espera: float = 60) -> dict:
    """Confere uma foto. `chamar(instrucao, texto, imagens)` devolve o texto da IA (para os testes); sem ele, o DeepSeek."""
    texto = "REQUESTED: " + (pedido or "").strip()
    imagens = [_imagem(gerada), _imagem(entrada)]
    if chamar is None:
        sys.path.insert(0, str(RAIZ / "backend"))
        from nucleo import llm_provedores
        motivos = []
        saida = llm_provedores.deepseek(INSTRUCAO, texto, True, 600, 0.1, espera, None, imagens, motivos.append)
        if saida is None:
            return {"pessoas": 0, "posicao_ok": False, "rosto_ok": False,
                    "problemas": ["a conferência não rodou: " + (motivos[-1] if motivos else "sem resposta do DeepSeek")]}
    else:
        saida = chamar(INSTRUCAO, texto, imagens)
    r = ler_resposta(saida)
    r["aprovada"] = aprovada(r)
    return r


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Conferência automática de uma foto de cena (pose_casal)")
    ap.add_argument("--gerada")
    ap.add_argument("--entrada", required=True, help="a foto do casal que entrou no workflow")
    ap.add_argument("--pedido", default="", help="a posição pedida, em uma frase")
    ap.add_argument("--resultados", help="resultados.json do comparar.py: confere todas as rodadas que têm arquivo")
    ap.add_argument("--prompts", help="com --resultados: o JSON das posições (o título de cada uma é o pedido)")
    ap.add_argument("--env", default=str(RAIZ / ".env"))
    args = ap.parse_args(argv)
    for fluxo in (sys.stdout, sys.stderr):
        try:
            fluxo.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    carregar_env(args.env)
    if args.resultados:
        titulos = {}
        if args.prompts:
            for p in json.loads(Path(args.prompts).read_text(encoding="utf-8-sig")):
                titulos[p.get("id")] = p.get("pedido") or p.get("titulo") or p.get("positivo") or ""
        linhas = []
        for r in json.loads(Path(args.resultados).read_text(encoding="utf-8")):
            if not r.get("arquivo"):
                continue
            veredito = conferir(r["arquivo"], args.entrada, titulos.get(r.get("posicao"), args.pedido))
            linhas.append({"posicao": r.get("posicao"), "configuracao": r.get("configuracao"), **veredito})
            print(json.dumps(linhas[-1], ensure_ascii=False))
        alvo = Path(args.resultados).with_name("conferencia.json")
        alvo.write_text(json.dumps(linhas, ensure_ascii=False, indent=2), encoding="utf-8")
        print("conferência:", alvo)
        return 0
    if not args.gerada:
        ap.error("diga --gerada (ou --resultados)")
    print(json.dumps(conferir(args.gerada, args.entrada, args.pedido), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
