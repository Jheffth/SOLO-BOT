# -*- coding: utf-8 -*-
"""Envia para o volume da Modal os modelos do inventário (e só eles). Pode rodar de novo: não duplica.

    python sincronizar_modelos.py                     (só mostra o que falta e o tamanho; não envia nada)
    python sincronizar_modelos.py --enviar            (envia o que falta)
    python sincronizar_modelos.py --enviar --workflow video_ref --workflow danca   (só os modelos desses workflows)
    python sincronizar_modelos.py --perfil reserva --enviar      (a conta reserva da Modal; sem --perfil, o perfil ativo)
    python sincronizar_modelos.py --perfil reserva --baixar-hf   (baixa do Hugging Face os "só na nuvem" que faltam)

Compara com o volume pelo caminho e pelo tamanho: o que já está lá com o mesmo tamanho é pulado; tamanho diferente
é enviado de novo. Cada arquivo sobe sozinho, então uma queda no meio só perde o arquivo que estava subindo.
Rode com o Python do ambiente do Solo Render na nuvem (%LOCALAPPDATA%\\Solo\\Render\\venv-nuvem), que tem a modal.
"""
import argparse
import json
import os
import sys
import time
from pathlib import Path

AQUI = Path(__file__).resolve().parent
VOLUME = "solo-render-modelos"


def plano(inventario: dict, remoto: dict, workflows=None) -> tuple:
    """(a enviar, já no volume). `remoto`: {caminho: bytes} do volume. `workflows`: filtra pelos que usam o modelo."""
    enviar, prontos = [], []
    for m in inventario.get("modelos") or []:
        if workflows and not set(workflows) & set(m.get("usado_por") or []):
            continue
        if m.get("so_nuvem"):                      # veio do Hugging Face direto para o volume: nunca sai do PC
            continue
        (prontos if remoto.get(m["caminho"]) == m["bytes"] else enviar).append(m)
    return enviar, prontos


def faltam_na_nuvem(inventario: dict, remoto: dict, workflows=None) -> list:
    """Os modelos "só na nuvem" que não estão no volume (ou estão com outro tamanho): baixe com baixar_do_hf."""
    return [m for m in inventario.get("modelos") or []
            if m.get("so_nuvem") and remoto.get(m["caminho"]) != m["bytes"]
            and (not workflows or set(workflows) & set(m.get("usado_por") or []))]


def baixar_faltando(inventario: dict, remoto: dict, funcao, workflows=None, dizer=print) -> dict:
    """Os modelos "só na nuvem" que faltam, baixados do Hugging Face pelo `baixar_do_hf` do app publicado (só CPU).
    Todos de uma vez (`spawn`): cada um no seu contêiner, o custo é o mesmo de um por vez e termina antes."""
    faltam = faltam_na_nuvem(inventario, remoto, workflows)
    chamadas = []
    for m in faltam:
        hf = m.get("hf") or {}
        pasta, nome = m["caminho"].rsplit("/", 1)
        dizer(f"baixando do Hugging Face: {m['caminho']} ({gb(m['bytes'])}) de {hf.get('repo')}")
        chamadas.append((m, funcao.spawn(repo=hf.get("repo"), arquivo=hf.get("arquivo"), pasta=pasta, nome=nome)))
    baixados, erros = 0, []
    for m, chamada in chamadas:
        inicio = time.monotonic()
        try:
            r = chamada.get()
        except Exception as e:  # noqa: BLE001 — um arquivo que falhou não derruba os outros
            erros.append(m["caminho"])
            dizer(f"✘ {m['caminho']}: {type(e).__name__}: {e}"[:300])
            continue
        if int(r.get("bytes") or 0) != m["bytes"]:
            erros.append(m["caminho"])
            dizer(f"✘ {m['caminho']}: chegou com {r.get('bytes')} bytes, o inventário diz {m['bytes']}")
            continue
        baixados += m["bytes"]
        dizer(f"    ok {m['caminho']} (esperei {(time.monotonic() - inicio) / 60:.1f} min)")
    return {"faltavam": len(faltam), "bytes_baixados": baixados, "erros": erros}


def listar_remoto(volume) -> dict:
    return {e.path.lstrip("/"): e.size for e in volume.listdir("/", recursive=True) if getattr(e, "size", None) is not None}


def gb(n: int) -> str:
    return f"{n / 1024 ** 3:.2f} GB"


def sincronizar(inventario: dict, volume, pasta_modelos: Path, workflows=None, enviar: bool = False, dizer=print) -> dict:
    remoto = listar_remoto(volume)
    faltam, prontos = plano(inventario, remoto, workflows)
    total = sum(m["bytes"] for m in faltam)
    dizer(f"No volume: {len(prontos)} arquivo(s), {gb(sum(m['bytes'] for m in prontos))}. "
          f"Faltam {len(faltam)} arquivo(s), {gb(total)}.")
    for m in faltam:
        motivo = "tamanho diferente" if m["caminho"] in remoto else "novo"
        dizer(f"  {gb(m['bytes']):>10}  {m['caminho']}  ({motivo})")
    for m in faltam_na_nuvem(inventario, remoto, workflows):
        hf = m.get("hf") or {}
        dizer(f"✘ só na nuvem e fora do volume: {m['caminho']} ({gb(m['bytes'])}). Baixe com: modal run app.py::baixar_do_hf "
              f"--repo {hf.get('repo')} --arquivo {hf.get('arquivo')} --pasta {m['caminho'].rsplit('/', 1)[0]}")
    enviados = 0
    if enviar:
        for n, m in enumerate(faltam, 1):
            origem = pasta_modelos / m["caminho"]
            if not origem.is_file() or origem.stat().st_size != m["bytes"]:
                dizer(f"✘ {m['caminho']}: o arquivo local sumiu ou mudou de tamanho; rode o inventariar.py de novo")
                continue
            inicio = time.monotonic()
            dizer(f"[{n}/{len(faltam)}] enviando {m['caminho']} ({gb(m['bytes'])})...")
            with volume.batch_upload(force=True) as lote:
                lote.put_file(str(origem), "/" + m["caminho"])
            gasto = max(time.monotonic() - inicio, 0.001)
            enviados += m["bytes"]
            dizer(f"    ok em {gasto / 60:.1f} min ({m['bytes'] / 1024 ** 2 / gasto:.1f} MB/s) · "
                  f"{gb(enviados)} de {gb(total)}")
    return {"faltavam": len(faltam), "bytes_faltando": total, "bytes_enviados": enviados, "prontos": len(prontos)}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Sincroniza os modelos do inventário com o volume da Modal")
    ap.add_argument("--inventario", default=str(AQUI / "inventario.json"))
    ap.add_argument("--enviar", action="store_true", help="sem isto, só mostra o plano")
    ap.add_argument("--workflow", action="append", default=[], help="só os modelos deste workflow (pode repetir)")
    ap.add_argument("--perfil", default="", help="perfil da Modal (python -m modal profile list); sem isto, o ativo")
    ap.add_argument("--baixar-hf", action="store_true",
                    help="baixa do Hugging Face os modelos 'só na nuvem' que faltam (precisa do app publicado na conta)")
    args = ap.parse_args(argv)
    if args.perfil:                          # antes de importar a modal: é na importação que ela lê o perfil
        os.environ["MODAL_PROFILE"] = args.perfil
    for fluxo in (sys.stdout, sys.stderr):
        try:
            fluxo.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    import modal
    inventario = json.loads(Path(args.inventario).read_text(encoding="utf-8"))
    volume = modal.Volume.from_name(VOLUME, create_if_missing=True, version=2)
    pasta = Path(inventario["comfyui"]["pasta"]) / "models"
    print(f"Perfil da Modal: {os.environ.get('MODAL_PROFILE') or '(o ativo)'}")
    r = sincronizar(inventario, volume, pasta, args.workflow or None, args.enviar)
    if not args.enviar and r["faltavam"]:
        print("Nada foi enviado. Para enviar: acrescente --enviar.")
    if args.baixar_hf:
        funcao = modal.Function.from_name("solo-render-nuvem", "baixar_do_hf")
        h = baixar_faltando(inventario, listar_remoto(volume), funcao, args.workflow or None)
        print(f"Baixados do Hugging Face: {h['faltavam'] - len(h['erros'])} de {h['faltavam']} ({gb(h['bytes_baixados'])}).")
        if h["erros"]:
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
