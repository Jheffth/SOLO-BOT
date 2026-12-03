# -*- coding: utf-8 -*-
"""Inventário do Solo Render para a nuvem: que modelos e que nós personalizados os workflows usam.

    python inventariar.py                      (lê workflows/*/workflow_api.json e grava inventario.json)
    python inventariar.py --extra "C:\\...\\DANCINHAS WANN.json"   (soma um workflow ainda não convertido)

Só lê: a pasta do ComfyUI local, o git de cada nó e, se o ComfyUI estiver no ar, o /object_info (para saber
de que pasta vem cada nó). Não apaga nem muda nada. O resultado alimenta app.py (imagem) e
sincronizar_modelos.py (volume). Só biblioteca padrão.
"""
import argparse
import json
import subprocess
import sys
import urllib.request
from datetime import datetime
from pathlib import Path

AQUI = Path(__file__).resolve().parent
EXTENSOES = (".safetensors", ".gguf", ".pth", ".pt", ".onnx", ".ckpt", ".bin", ".sft")
# Nós que só existem na tela (formato de interface) e não viram nó no workflow de API.
SO_DE_TELA = {"Note", "MarkdownNote", "Reroute", "SetNode", "GetNode", "PrimitiveNode"}


def _textos(valor):
    """Todas as strings dentro de um valor JSON (lista, dicionário ou a própria string)."""
    if isinstance(valor, str):
        yield valor
    elif isinstance(valor, dict):
        for v in valor.values():
            yield from _textos(v)
    elif isinstance(valor, list):
        for v in valor:
            yield from _textos(v)


def ler_workflow(caminho: Path) -> dict:
    """{"classes": {...}, "arquivos": {...}} de um workflow em formato de API ou de interface."""
    dados = json.loads(caminho.read_text(encoding="utf-8-sig"))
    classes, arquivos = set(), set()
    if isinstance(dados.get("nodes"), list):                 # formato de interface (o que a tela salva)
        nos = [(n.get("type"), n.get("widgets_values")) for n in dados["nodes"] if n.get("mode", 0) not in (2, 4)]
    else:                                                    # formato de API
        nos = [(n.get("class_type"), n.get("inputs")) for n in dados.values() if isinstance(n, dict)]
    for classe, valores in nos:
        if not classe or classe in SO_DE_TELA:
            continue
        classes.add(classe)
        for texto in _textos(valores):
            limpo = texto.strip().replace("\\", "/")
            if limpo.lower().endswith(EXTENSOES) and "://" not in limpo and len(limpo) < 200:
                arquivos.add(limpo)
    return {"classes": classes, "arquivos": arquivos}


def indice_de_modelos(pasta_modelos: Path) -> dict:
    """{caminho relativo em minúsculas: (caminho relativo, bytes)} de tudo o que há em models/."""
    indice = {}
    for arq in pasta_modelos.rglob("*"):
        if arq.is_file():
            rel = arq.relative_to(pasta_modelos).as_posix()
            indice[rel.lower()] = (rel, arq.stat().st_size)
    return indice


def achar(nome: str, indice: dict) -> list:
    """Os arquivos de models/ que batem com o nome citado no workflow (o nome pode trazer subpasta)."""
    alvo = nome.lower()
    return sorted(rel for chave, (rel, _) in indice.items() if chave == alvo or chave.endswith("/" + alvo))


def modulos_dos_nos(comfy_url: str) -> dict:
    """{classe: pasta em custom_nodes | "(núcleo)"} pelo /object_info. Vazio se o ComfyUI não respondeu."""
    try:
        with urllib.request.urlopen(comfy_url.rstrip("/") + "/object_info", timeout=60) as r:
            info = json.loads(r.read())
    except Exception:  # noqa: BLE001 — sem o ComfyUI no ar, o inventário sai sem a coluna "de onde vem"
        return {}
    saida = {}
    for classe, dados in info.items():
        modulo = dados.get("python_module") or ""
        saida[classe] = modulo.split(".", 1)[1].split(".")[0] if modulo.startswith("custom_nodes.") else "(núcleo)"
    return saida


def _git(pasta: Path, *args) -> str:
    try:
        r = subprocess.run(["git", "-C", str(pasta), *args], capture_output=True, text=True, timeout=30)
        return r.stdout.strip() if r.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def nos_personalizados(pasta_nos: Path) -> list:
    saida = []
    for pasta in sorted(pasta_nos.iterdir(), key=lambda p: p.name.lower()):
        if not pasta.is_dir() or pasta.name.startswith(("__", ".")):
            continue
        tem_git = (pasta / ".git").exists()
        saida.append({
            "pasta": pasta.name,
            "url": _git(pasta, "remote", "get-url", "origin") if tem_git else "",
            "commit": _git(pasta, "rev-parse", "HEAD") if tem_git else "",
            "alterado_localmente": bool(_git(pasta, "status", "--short")) if tem_git else False,
            "requirements": (pasta / "requirements.txt").exists(),
            "sem_git": not tem_git,
        })
    return saida


def pacotes_do_venv(pasta_comfy: Path) -> dict:
    """{pacote: versão} do venv do ComfyUI local (pip list), para a imagem da nuvem fixar as mesmas versões."""
    for python in (pasta_comfy / "venv" / "Scripts" / "python.exe", pasta_comfy / "venv" / "bin" / "python"):
        if python.exists():
            try:
                r = subprocess.run([str(python), "-m", "pip", "list", "--format=json", "--disable-pip-version-check"],
                                   capture_output=True, text=True, timeout=120)
                return {p["name"]: p["version"] for p in json.loads(r.stdout)}
            except (OSError, ValueError, subprocess.SubprocessError):
                return {}
    return {}


# Pacotes do PC que não servem de trava no Linux: só existem no Windows, vieram de arquivo local ou são do próprio pip.
SEM_TRAVA = {"triton-windows", "sageattention", "insightface", "win32-setctime", "pip", "setuptools", "wheel", "uv"}


def constraints(pacotes: dict) -> str:
    """O constraints.txt da imagem da nuvem: as mesmas versões do venv do PC (sem o sufixo +cu130)."""
    linhas = ["# Gerado por inventariar.py a partir do venv do ComfyUI local. Não edite à mão."]
    for nome in sorted(pacotes, key=str.lower):
        if nome.lower().replace("_", "-") not in SEM_TRAVA:
            linhas.append(f"{nome}=={str(pacotes[nome]).split('+')[0]}")
    return "\n".join(linhas) + "\n"


def montar(pasta_comfy: Path, workflows: dict, extras: dict, comfy_url: str) -> dict:
    """`workflows`: {nome: caminho do JSON}. `extras`: o conteúdo de modelos_extras.json."""
    indice = indice_de_modelos(pasta_comfy / "models")
    modulos = modulos_dos_nos(comfy_url)
    modelos, faltando, por_workflow = {}, {}, {}
    # Só na nuvem: baixados do Hugging Face para o volume, nunca no PC. Valem mais que um arquivo de mesmo nome no PC.
    da_nuvem = {m["caminho"]: m for m in extras.get("so_nuvem", []) if isinstance(m, dict) and m.get("caminho")}

    def somar(rel, quem, origem):
        nuvem = da_nuvem.get(rel)
        item = modelos.setdefault(rel, {"caminho": rel, "bytes": nuvem["bytes"] if nuvem else indice[rel.lower()][1],
                                        "usado_por": [], "origem": "hugging face (só na nuvem)" if nuvem else origem,
                                        **({"so_nuvem": True, "hf": {"repo": nuvem.get("repo"), "arquivo": nuvem.get("arquivo"),
                                                                     "licenca": nuvem.get("licenca")}} if nuvem else {})})
        if quem not in item["usado_por"]:
            item["usado_por"].append(quem)

    uso_dos_nos = {}
    for nome, caminho in sorted(workflows.items()):
        lido = ler_workflow(Path(caminho))
        pastas = sorted({modulos.get(c, "(desconhecido)") for c in lido["classes"]} - {"(núcleo)"})
        citados = []
        for arquivo in sorted(lido["arquivos"]):
            achados = [rel for rel in sorted(da_nuvem) if rel.lower() == arquivo.lower() or rel.lower().endswith("/" + arquivo.lower())]
            achados = achados or achar(arquivo, indice)
            if not achados:
                faltando.setdefault(arquivo, []).append(nome)
            for rel in achados:
                somar(rel, nome, "workflow")
                citados.append(rel)
        for regra in extras.get("por_classe", []):           # modelos que o nó carrega sem o nome estar no workflow
            if regra["classe"] in lido["classes"]:
                for padrao in regra["arquivos"]:
                    achados = sorted(rel for chave, (rel, _) in indice.items() if Path(chave).match(padrao.lower()))
                    if not achados:
                        faltando.setdefault(padrao, []).append(nome)
                    for rel in achados:
                        somar(rel, nome, f"extra ({regra['classe']})")
                        citados.append(rel)
        for pasta in pastas:
            uso_dos_nos.setdefault(pasta, []).append(nome)
        por_workflow[nome] = {"arquivo": str(caminho), "classes": sorted(lido["classes"]),
                              "nos_personalizados": pastas, "modelos": sorted(set(citados))}

    nos = nos_personalizados(pasta_comfy / "custom_nodes")
    for no in nos:
        no["usado_por"] = sorted(uso_dos_nos.get(no["pasta"], []))
    lista = sorted(modelos.values(), key=lambda m: m["caminho"].lower())
    total = sum(m["bytes"] for m in lista)
    so_nuvem = sum(m["bytes"] for m in lista if m.get("so_nuvem"))
    tudo = sum(b for _, b in indice.values())
    fora = sorted((rel for rel, b in indice.values() if rel not in modelos and b > 1_000_000), key=str.lower)
    return {
        "gerado_em": datetime.now().isoformat(timespec="seconds"),
        "comfyui": {"pasta": str(pasta_comfy), "url": _git(pasta_comfy, "remote", "get-url", "origin"),
                    "commit": _git(pasta_comfy, "rev-parse", "HEAD"), "object_info": bool(modulos)},
        "workflows": por_workflow,
        "modelos": lista,
        "faltando": {k: sorted(set(v)) for k, v in sorted(faltando.items())},
        "fora_do_inventario": [{"caminho": rel, "bytes": indice[rel.lower()][1]} for rel in fora],
        "nos": nos,
        "pacotes": pacotes_do_venv(pasta_comfy),
        "total_bytes": total,
        "total_gb": round(total / 1024 ** 3, 2),
        "so_nuvem_gb": round(so_nuvem / 1024 ** 3, 2),            # desta parte, o que só existe no volume (não sai do PC)
        "pasta_models_gb": round(tudo / 1024 ** 3, 2),
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Inventário de modelos e nós para o Solo Render na nuvem")
    ap.add_argument("--comfy", default=r"C:\JEFFERSON\IA\ComfyUI", help="pasta do ComfyUI local")
    ap.add_argument("--comfy-url", default="http://127.0.0.1:8188")
    ap.add_argument("--workflows", default=str(AQUI.parent / "workflows"))
    ap.add_argument("--extra", action="append", default=[], help="workflow avulso (formato de interface ou de API)")
    ap.add_argument("--saida", default=str(AQUI / "inventario.json"))
    args = ap.parse_args(argv)
    for fluxo in (sys.stdout, sys.stderr):
        try:
            fluxo.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    workflows = {p.parent.name: p for p in sorted(Path(args.workflows).glob("*/workflow_api.json"))}
    for extra in args.extra:
        workflows.setdefault(Path(extra).stem, Path(extra))
    extras_arq = AQUI / "modelos_extras.json"
    extras = json.loads(extras_arq.read_text(encoding="utf-8")) if extras_arq.exists() else {}
    inv = montar(Path(args.comfy), workflows, extras, args.comfy_url)
    Path(args.saida).write_text(json.dumps(inv, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    if inv["pacotes"]:
        Path(args.saida).with_name("constraints.txt").write_text(constraints(inv["pacotes"]), encoding="utf-8", newline="\n")
    print(f"{len(inv['workflows'])} workflows · {len(inv['modelos'])} modelos · {inv['total_gb']} GB "
          f"(a pasta models inteira tem {inv['pasta_models_gb']} GB)")
    for m in inv["modelos"]:
        print(f"  {m['bytes'] / 1024 ** 3:8.3f} GB  {m['caminho']}  ← {', '.join(m['usado_por'])}")
    if inv["faltando"]:
        print("Citados nos workflows e NÃO encontrados em models/:")
        for nome, quem in inv["faltando"].items():
            print(f"  {nome}  ← {', '.join(quem)}")
    print("Nós personalizados em uso:")
    for no in inv["nos"]:
        if no["usado_por"]:
            print(f"  {no['pasta']}  {no['commit'][:10] or '(sem git)'}  ← {', '.join(no['usado_por'])}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
