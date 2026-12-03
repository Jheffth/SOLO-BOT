# -*- coding: utf-8 -*-
"""Publica o app da nuvem (app.py) numa conta da Modal, conferindo antes o que faria o deploy falhar ou refazer a
imagem inteira.

    python publicar.py                              (o perfil ativo: a conta principal)
    python publicar.py --perfil reserva             (a conta reserva)
    python publicar.py --perfil reserva --conferir  (só confere; não publica)

Confere: o constraints.txt em LF (com CRLF o conteúdo muda e a Modal reconstrói a imagem do zero, ~8 min de CPU, em vez
de usar o cache), o inventario.json, e os Secrets que o app exige naquela conta (só os nomes). Rode com o Python do
venv-nuvem (%LOCALAPPDATA%\\Solo\\Render\\venv-nuvem), que tem a modal. Nunca imprime chave nem token.
"""
import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

AQUI = Path(__file__).resolve().parent
SECRETS = ("solo-render-nuvem", "solo-render-hf")


def problemas_locais(pasta: Path = AQUI) -> list:
    erros = []
    constraints = pasta / "constraints.txt"
    if not constraints.is_file():
        erros.append("falta o constraints.txt (rode o inventariar.py)")
    elif b"\r\n" in constraints.read_bytes():
        erros.append("o constraints.txt está em CRLF: a Modal refaria a imagem inteira. Volte para LF "
                     "(git checkout -- tools/solo_render/nuvem/constraints.txt; o .gitattributes já pede LF)")
    if not (pasta / "inventario.json").is_file():
        erros.append("falta o inventario.json (rode o inventariar.py)")
    return erros


def _modal(args: list, perfil: str, capturar: bool = True):
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    if perfil:
        env["MODAL_PROFILE"] = perfil
    return subprocess.run([sys.executable, "-m", "modal", *args], env=env, text=True, encoding="utf-8",
                          errors="replace", capture_output=capturar)


def secrets_faltando(perfil: str) -> list:
    r = _modal(["secret", "list", "--json"], perfil)
    if r.returncode != 0:
        return [f"(não consegui listar os Secrets: {r.stderr.strip()[:200]})"]
    try:
        nomes = {s.get("Name") or s.get("name") for s in json.loads(r.stdout or "[]")}
    except ValueError:
        return ["(a lista de Secrets veio ilegível)"]
    return [s for s in SECRETS if s not in nomes]


def workspace(perfil: str) -> str:
    """O workspace da Modal para onde o deploy vai (o do perfil pedido, ou o do ativo)."""
    try:
        perfis = json.loads(_modal(["profile", "list", "--json"], "").stdout or "[]")
    except ValueError:
        return ""
    alvo = next((p for p in perfis if (p.get("name") == perfil if perfil else p.get("active"))), {})
    return alvo.get("workspace") or ""


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Publica o Solo Render na nuvem numa conta da Modal")
    ap.add_argument("--perfil", default="", help="perfil da Modal (python -m modal profile list); sem isto, o ativo")
    ap.add_argument("--conferir", action="store_true", help="só confere; não publica")
    args = ap.parse_args(argv)
    for fluxo in (sys.stdout, sys.stderr):
        try:
            fluxo.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    erros = problemas_locais()
    faltam = secrets_faltando(args.perfil)
    if faltam:
        erros.append("faltam Secrets na conta: " + ", ".join(faltam))
    print(f"Perfil da Modal: {args.perfil or '(o ativo)'} → workspace {workspace(args.perfil) or '?'}")
    for e in erros:
        print(f"✘ {e}")
    if erros:
        return 1
    print("✔ constraints.txt em LF, inventário e Secrets ok")
    if args.conferir:
        return 0
    return _modal(["deploy", str(AQUI / "app.py")], args.perfil, capturar=False).returncode


if __name__ == "__main__":
    sys.exit(main())
