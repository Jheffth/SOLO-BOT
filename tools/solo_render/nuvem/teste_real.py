# -*- coding: utf-8 -*-
"""Teste real: roda UM workflow do Solo Render no PC ou na nuvem, com a mesma seed, e mede o tempo.

    python teste_real.py --onde local --workflow video_ref --imagem foto.jpg --positivo "she waves" --seed 3737 --duracao 6
    python teste_real.py --onde nuvem --workflow video_ref --imagem foto.jpg --positivo "she waves" --seed 3737 --duracao 6
    python teste_real.py --onde nuvem --workflow danca --imagem foto.jpg --video ref.mp4 --seed 42 --duracao 5
    python teste_real.py --comparar local.mp4 nuvem.mp4
    python teste_real.py --onde nuvem --conta reserva --minimo   (pedido sem modelo: carrega e salva uma imagem)

Usa o mesmo caminho do agente (manifesto → executor), sem passar pelo Solo Bot: nada entra na fila de ninguém.
A saída vai para --saida (padrão: %LOCALAPPDATA%\\Solo\\Render\\testes), fora do repositório: é mídia privada.
A chave da nuvem vem de %LOCALAPPDATA%\\Solo\\Render\\nuvem.json (ou SOLO_RENDER_NUVEM_URL / SOLO_RENDER_NUVEM_CHAVE).
Com --conta reserva, a URL e a chave vêm de nuvem_reserva.json (a conta reserva da Modal), na mesma pasta.
--minimo confere o caminho inteiro (endpoint, fila, GPU, ComfyUI) gastando o mínimo: um workflow sem modelo.
--comparar precisa do PyAV e do numpy (use o Python do venv do ComfyUI).
"""
import argparse
import json
import os
import struct
import sys
import time
import zlib
from pathlib import Path

AQUI = Path(__file__).resolve().parent
sys.path.insert(0, str(AQUI.parent))

from comfy_cliente import Comfy, Workflow  # noqa: E402

PASTA_DADOS = Path(os.getenv("LOCALAPPDATA") or Path.home()) / "Solo" / "Render"
LATENTE_DE_TESTE = 99990                 # número de trecho que nenhum pedido real usa


def executor(onde: str, comfy_url: str, conta: str = "principal"):
    if onde == "local":
        return Comfy(comfy_url)
    from executor_modal import ExecutorModal
    dados = {}
    arq = PASTA_DADOS / ("nuvem.json" if conta == "principal" else f"nuvem_{conta}.json")
    if arq.exists():
        dados = json.loads(arq.read_text(encoding="utf-8"))
    if conta != "principal":                 # a reserva só lê o arquivo dela: nunca cai na principal por engano
        return ExecutorModal(dados.get("nuvem_url", ""), dados.get("nuvem_chave", ""))
    return ExecutorModal(os.getenv("SOLO_RENDER_NUVEM_URL") or dados.get("nuvem_url", ""),
                         os.getenv("SOLO_RENDER_NUVEM_CHAVE") or dados.get("nuvem_chave", ""))


def png_cinza(lado: int = 64) -> bytes:
    """Um PNG cinza feito aqui mesmo (o pedido mínimo não precisa de foto nenhuma)."""
    def bloco(tipo, dados):
        return struct.pack(">I", len(dados)) + tipo + dados + struct.pack(">I", zlib.crc32(tipo + dados) & 0xFFFFFFFF)
    linhas = b"".join(b"\x00" + b"\x80" * (lado * 3) for _ in range(lado))
    return (b"\x89PNG\r\n\x1a\n" + bloco(b"IHDR", struct.pack(">IIBBBBB", lado, lado, 8, 2, 0, 0, 0))
            + bloco(b"IDAT", zlib.compress(linhas)) + bloco(b"IEND", b""))


def minimo(args) -> int:
    """O pedido mais barato que passa por tudo: o endpoint recebe a imagem, a GPU liga, o ComfyUI sobe, carrega e salva."""
    ex = executor("nuvem", args.comfy_url, args.conta)
    if not ex.no_ar():
        print(f"✘ a nuvem (conta {args.conta}) não respondeu")
        return 1
    inicio = time.monotonic()
    nome = ex.enviar_imagem(png_cinza(), f"minimo_{int(time.time())}.png")
    tarefa = ex.enfileirar({"1": {"class_type": "LoadImage", "inputs": {"image": nome}},
                            "2": {"class_type": "SaveImage", "inputs": {"images": ["1", 0],
                                                                        "filename_prefix": "solo_render/minimo"}}})
    hist = ex.esperar(tarefa, 300, lambda s: None)
    total = time.monotonic() - inicio
    volta = ex.baixar(hist["outputs"]["2"]["images"][0])
    resumo = {"conta": args.conta, "total_s": round(total, 1), "voltou_png": volta[:8] == b"\x89PNG\r\n\x1a\n",
              "bytes": len(volta), "nuvem": ex.ultimos_tempos, "avisos": ex.ultimos_avisos}
    print(json.dumps(resumo, ensure_ascii=False, indent=2))
    return 0 if resumo["voltou_png"] else 1


def rodar(args) -> int:
    wf = Workflow(AQUI.parent / "workflows" / args.workflow)
    ex = executor(args.onde, args.comfy_url, args.conta)
    if not ex.no_ar():
        print(f"✘ {'ComfyUI local' if args.onde == 'local' else 'a nuvem'} não respondeu")
        return 1
    marca = f"teste_{args.onde}_{int(time.time())}"
    valores = {"positivo": args.positivo, "negativo": args.negativo, "seed": args.seed, "duracao": args.duracao}
    inicio = time.monotonic()
    if wf.precisa_de_base():
        foto = Path(args.imagem).read_bytes()
        valores["imagem"] = ex.enviar_imagem(foto, f"{marca}_base{Path(args.imagem).suffix.lower()}")
        for n, campo in enumerate(wf.referencias(), 1):
            if wf.campos[campo].get("tipo") == "video_entrada":
                video = Path(args.video).read_bytes()
                valores[campo] = ex.enviar_imagem(video, f"{marca}_ref{n}.mp4")
            else:
                ref = Path(args.ref[n - 1]).read_bytes() if len(args.ref) >= n else foto
                valores[campo] = ex.enviar_imagem(ref, f"{marca}_ref{n}.jpg")
    salvar, carregar = wf.campo_do_tipo("latente_salvar"), wf.campo_do_tipo("latente_carregar")
    if salvar:
        valores[salvar] = LATENTE_DE_TESTE
    if carregar:
        valores[carregar] = 0
    pronto, usados = wf.montar(valores)
    limite = float(wf.manifesto.get("limite_s") or 900)
    if hasattr(ex, "limite_s"):
        ex.limite_s = limite
    tarefa = ex.enfileirar(pronto)
    enviado = time.monotonic() - inicio
    print(f"enfileirado em {enviado:.1f} s (id {tarefa}); esperando...")
    hist = ex.esperar(tarefa, limite, lambda s: None)
    total = time.monotonic() - inicio
    saida = ex.baixar(wf.arquivo_de_saida(hist))
    pasta = Path(args.saida)
    pasta.mkdir(parents=True, exist_ok=True)
    ext = ".mp4" if saida[4:8] == b"ftyp" else ".png"
    alvo = pasta / f"{args.workflow}_{args.onde}_seed{usados.get('seed')}{ext}"
    alvo.write_bytes(saida)
    resumo = {"onde": args.onde, "workflow": args.workflow, "valores": usados, "total_s": round(total, 1),
              "envio_s": round(enviado, 1), "bytes": len(saida), "arquivo": str(alvo),
              "nuvem": getattr(ex, "ultimos_tempos", None), "avisos": getattr(ex, "ultimos_avisos", None)}
    alvo.with_suffix(".json").write_text(json.dumps(resumo, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(resumo, ensure_ascii=False, indent=2))
    return 0


def quadros(caminho: str):
    import av
    with av.open(caminho) as c:
        fluxo = c.streams.video[0]
        return [q.to_ndarray(format="rgb24") for q in c.decode(fluxo)], float(fluxo.average_rate or 0)


def comparar(a: str, b: str) -> int:
    """Diferença quadro a quadro entre dois vídeos (0 = idênticos; até ~3 é o ruído da compressão do mp4)."""
    import numpy as np
    qa, fa = quadros(a)
    qb, fb = quadros(b)
    n = min(len(qa), len(qb))
    if not n or qa[0].shape != qb[0].shape:
        print(json.dumps({"quadros": [len(qa), len(qb)], "tamanho": [list(qa[0].shape) if qa else None,
                                                                    list(qb[0].shape) if qb else None],
                          "comparavel": False}))
        return 1
    difs = [float(np.abs(qa[i].astype(np.int16) - qb[i].astype(np.int16)).mean()) for i in range(n)]
    mse = float(np.mean([((qa[i].astype(np.float32) - qb[i].astype(np.float32)) ** 2).mean() for i in range(n)]))
    psnr = float("inf") if mse == 0 else 10 * float(np.log10(255 ** 2 / mse))
    print(json.dumps({"quadros": [len(qa), len(qb)], "fps": [fa, fb], "tamanho": list(qa[0].shape),
                      "diferenca_media": round(sum(difs) / n, 2), "diferenca_1o_quadro": round(difs[0], 2),
                      "diferenca_ultimo_quadro": round(difs[-1], 2), "diferenca_maxima": round(max(difs), 2),
                      "psnr_db": round(psnr, 2)}, ensure_ascii=False, indent=2))
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Teste real do Solo Render: PC contra nuvem")
    ap.add_argument("--comparar", nargs=2, metavar=("A", "B"))
    ap.add_argument("--onde", choices=("local", "nuvem"))
    ap.add_argument("--workflow")
    ap.add_argument("--imagem")
    ap.add_argument("--ref", action="append", default=[])
    ap.add_argument("--video")
    ap.add_argument("--positivo", default="")
    ap.add_argument("--negativo")
    ap.add_argument("--seed", default="3737")
    ap.add_argument("--duracao", type=float)
    ap.add_argument("--comfy-url", default="http://127.0.0.1:8188")
    ap.add_argument("--saida", default=str(PASTA_DADOS / "testes"))
    ap.add_argument("--conta", default="principal", help="conta da Modal: principal (nuvem.json) ou reserva")
    ap.add_argument("--minimo", action="store_true", help="pedido sem modelo na nuvem (só confere o caminho)")
    args = ap.parse_args(argv)
    for fluxo in (sys.stdout, sys.stderr):
        try:
            fluxo.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    if args.comparar:
        return comparar(*args.comparar)
    if args.minimo:
        return minimo(args)
    if not (args.onde and args.workflow):
        ap.error("diga --onde e --workflow (ou --comparar A B)")
    return rodar(args)


if __name__ == "__main__":
    sys.exit(main())
