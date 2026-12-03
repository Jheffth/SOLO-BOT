# -*- coding: utf-8 -*-
"""Teste real das variantes de qualidade estúdio na nuvem (RENDER.md, "Qualidade estúdio na nuvem").

    python teste_estudio.py variante --rotulo c --workflow PASTA --imagem foto.png --positivo "..." --seed 3737 --duracao 6
    python teste_estudio.py corrente --workflow PASTA --imagem foto.png --prompts prompts.json --seed 3737 --duracao 6
    python teste_estudio.py lado --saida lado.mp4 a.mp4 b.mp4 c.mp4 d.mp4 --rotulos "a) int8 512" "b) ..." ...
    python teste_estudio.py medir video.mp4 [--trechos 4]

`variante`: um trecho, pelo mesmo caminho do agente (manifesto → executor da nuvem), sem passar pelo Solo Bot.
`corrente`: N trechos seguidos como o /continuar faz: cada um salva o latente, o seguinte continua dele e parte do PNG do
último quadro; a emenda e a âncora de cor são as do agente (video_util). `--prompts` é um JSON com a lista dos textos.
`lado`: os vídeos lado a lado, na mesma altura, com o rótulo em cima. `medir`: nitidez e cor por trecho.

Tudo o que sai vai para --saida (padrão: %LOCALAPPDATA%\\Solo\\Render\\testes), fora do repositório: é mídia privada.
Precisa do PyAV, do numpy e do Pillow: use o Python do venv do ComfyUI.
"""
import argparse
import io
import json
import os
import sys
import time
from pathlib import Path

AQUI = Path(__file__).resolve().parent
sys.path.insert(0, str(AQUI.parent))

from comfy_cliente import Workflow  # noqa: E402

PASTA_DADOS = Path(os.getenv("LOCALAPPDATA") or Path.home()) / "Solo" / "Render"
PRECO_GPU_S = 0.000942                   # RTX PRO 6000 na Modal, US$/s (RENDER.md, "Custos")
LATENTE_DE_TESTE = 9900                  # números de trecho longe dos pedidos reais (o nó aceita até 9999)


class ExecutorPasta:
    """O contrato do executor, falando com `modal run app.py::servir_pasta --pasta ...`: testa o app.py desta pasta
    (região, imagem) sem publicar. Cada pedido vira arquivos na pasta; a resposta volta do mesmo jeito."""

    def __init__(self, pasta):
        self.pasta = Path(pasta)
        self.pasta.mkdir(parents=True, exist_ok=True)
        self._entradas, self._arquivos, self.ultimos_tempos, self.ultimos_avisos, self.limite_s = {}, {}, {}, [], None
        self._n = 0

    def enviar_imagem(self, conteudo: bytes, nome: str) -> str:
        self._entradas[f"input/solo_render/{nome}"] = conteudo
        return f"solo_render/{nome}"

    def por_arquivo(self, caminho: str, conteudo: bytes) -> bool:
        self._entradas[caminho] = conteudo
        return True

    def enfileirar(self, workflow: dict) -> str:
        self._n += 1
        nome = f"p{int(time.time())}_{self._n}"
        entradas, self._entradas = self._entradas, {}
        mapa = {}
        for i, (caminho, conteudo) in enumerate(entradas.items()):
            (self.pasta / f"{nome}.entrada{i}").write_bytes(conteudo)
            mapa[caminho] = f"{nome}.entrada{i}"
        corpo = {"workflow": workflow, "entradas": mapa, "limite_s": int(self.limite_s or 3600)}
        (self.pasta / f"{nome}.tmp").write_text(json.dumps(corpo), encoding="utf-8")
        (self.pasta / f"{nome}.tmp").replace(self.pasta / f"{nome}.pedido.json")
        return nome

    def esperar(self, tarefa: str, limite_s: float, ao_progredir=None, **_k) -> dict:
        alvo, inicio = self.pasta / f"{tarefa}.resposta.json", time.monotonic()
        while not alvo.exists():
            if time.monotonic() - inicio > limite_s + 1500:
                raise RuntimeError("tempo esgotado esperando o servir_pasta")
            time.sleep(1)
        resp = json.loads(alvo.read_text(encoding="utf-8"))
        if resp.get("estado") != "pronto":
            raise RuntimeError(f"erro na nuvem: {resp.get('erro')}")
        self._arquivos = {n: (self.pasta / f).read_bytes() for n, f in resp["arquivos"].items()}
        self.ultimos_tempos, self.ultimos_avisos = resp.get("tempos") or {}, resp.get("avisos") or []
        for sobra in list(self.pasta.glob(f"{tarefa}.entrada*")) + list((self.pasta / tarefa).glob("*")):
            sobra.unlink()
        return {"outputs": resp.get("outputs") or {}}

    def baixar(self, item: dict) -> bytes:
        tipo = item.get("type") if item.get("type") in ("output", "temp", "input") else "output"
        return self._arquivos["/".join(p for p in (tipo, (item.get("subfolder") or "").replace("\\", "/"), item["filename"]) if p)]

    def ler_arquivo(self, caminho: str):
        return self._arquivos.get(caminho.replace("\\", "/"))


def executor(pasta_direta=None):
    if pasta_direta:
        return ExecutorPasta(pasta_direta)
    from executor_modal import ExecutorModal
    dados = {}
    arq = PASTA_DADOS / "nuvem.json"
    if arq.exists():
        dados = json.loads(arq.read_text(encoding="utf-8"))
    return ExecutorModal(os.getenv("SOLO_RENDER_NUVEM_URL") or dados.get("nuvem_url", ""),
                         os.getenv("SOLO_RENDER_NUVEM_CHAVE") or dados.get("nuvem_chave", ""))


def custo(tempos: dict, multiplicador: float) -> float:
    """US$ pelos segundos de GPU do pedido (ComfyUI subindo + geração), com o acréscimo da região fixada."""
    segundos = float(tempos.get("arranque_comfy_s") or 0) + float(tempos.get("geracao_s") or 0)
    return round(segundos * PRECO_GPU_S * multiplicador, 4)


def rodar_trecho(ex, wf: Workflow, imagem: bytes, rosto: bytes, positivo: str, seed, duracao, marca: str,
                 salvar: int = 0, carregar: int = 0, latente: bytes = None) -> dict:
    """Um trecho na nuvem. Devolve o vídeo, o PNG do último quadro, o latente salvo e os tempos."""
    valores = {"positivo": positivo, "seed": seed, "duracao": duracao,
               "imagem": ex.enviar_imagem(imagem, f"{marca}_base.png")}
    for n, campo in enumerate(wf.referencias(), 1):
        valores[campo] = ex.enviar_imagem(rosto, f"{marca}_ref{n}.png")
    modelo = (wf.manifesto.get("latente") or {}).get("arquivo")
    campo_salvar, campo_carregar = wf.campo_do_tipo("latente_salvar"), wf.campo_do_tipo("latente_carregar")
    if campo_salvar:
        valores[campo_salvar] = salvar or LATENTE_DE_TESTE
    if campo_carregar:
        valores[campo_carregar] = carregar if (carregar and latente) else 0
        if carregar and latente:
            ex.por_arquivo("output/" + modelo.format(int(carregar)), latente)
    pronto, usados = wf.montar(valores)
    limite = float(wf.manifesto.get("limite_s") or 900)
    ex.limite_s = limite
    inicio = time.monotonic()
    tarefa = ex.enfileirar(pronto)
    hist = ex.esperar(tarefa, limite, lambda s: None)
    total = round(time.monotonic() - inicio, 1)
    video = ex.baixar(wf.arquivo_de_saida(hist))
    item = wf.arquivo_ultimo_quadro(hist)
    png = ex.baixar(item) if item else None
    salvo = ex.ler_arquivo("output/" + modelo.format(int(valores[campo_salvar]))) if (modelo and campo_salvar) else None
    return {"video": video, "png": png, "latente": salvo, "tempos": dict(ex.ultimos_tempos), "total_s": total,
            "usados": usados, "avisos": list(ex.ultimos_avisos)}


def variante(args) -> int:
    wf = Workflow(Path(args.workflow))
    ex = executor(args.pasta_direta)
    foto = Path(args.imagem).read_bytes()
    r = rodar_trecho(ex, wf, foto, foto, args.positivo, args.seed, args.duracao, f"estudio_{args.rotulo}_{int(time.time())}")
    pasta = Path(args.saida)
    pasta.mkdir(parents=True, exist_ok=True)
    alvo = pasta / f"estudio_{args.rotulo}.mp4"
    alvo.write_bytes(r["video"])
    resumo = {"rotulo": args.rotulo, "workflow": wf.pasta.name, "valores": r["usados"], "total_s": r["total_s"],
              "nuvem": r["tempos"], "custo_usd": custo(r["tempos"], args.multiplicador), "bytes": len(r["video"]),
              "arquivo": str(alvo), "avisos": r["avisos"], **medir_video(r["video"], 1)}
    alvo.with_suffix(".json").write_text(json.dumps(resumo, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(resumo, ensure_ascii=False, indent=2))
    return 0


def hd(args) -> int:
    """A Versão HD (upscale_nuvem) de um vídeo pronto, pelo mesmo caminho do agente."""
    wf = Workflow(Path(args.workflow))
    ex = executor(args.pasta_direta)
    campo = wf.campo_do_tipo("video_base")
    marca = f"estudio_hd_{int(time.time())}"
    pronto, usados = wf.montar({campo: ex.enviar_imagem(Path(args.video).read_bytes(), f"{marca}.mp4")})
    limite = float(wf.manifesto.get("limite_s") or 3600)
    ex.limite_s = limite
    inicio = time.monotonic()
    hist = ex.esperar(ex.enfileirar(pronto), limite, lambda s: None)
    total = round(time.monotonic() - inicio, 1)
    video = ex.baixar(wf.arquivo_de_saida(hist))
    pasta = Path(args.saida)
    pasta.mkdir(parents=True, exist_ok=True)
    alvo = pasta / f"estudio_hd_{Path(args.video).stem}.mp4"
    alvo.write_bytes(video)
    tempos = dict(ex.ultimos_tempos)
    resumo = {"workflow": wf.pasta.name, "origem": args.video, "valores": usados, "total_s": total, "nuvem": tempos,
              "custo_usd": custo(tempos, args.multiplicador), "bytes": len(video), "arquivo": str(alvo),
              "avisos": list(ex.ultimos_avisos), "antes": medir_video(Path(args.video).read_bytes(), args.trechos),
              "depois": medir_video(video, args.trechos)}
    alvo.with_suffix(".json").write_text(json.dumps(resumo, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(resumo, ensure_ascii=False, indent=2))
    return 0


def corrente(args) -> int:
    import video_util
    wf = Workflow(Path(args.workflow))
    ex = executor(args.pasta_direta)
    foto = Path(args.imagem).read_bytes()
    prompts = json.loads(Path(args.prompts).read_text(encoding="utf-8-sig"))
    pasta = Path(args.saida)
    pasta.mkdir(parents=True, exist_ok=True)
    repete_com_latente = (wf.manifesto.get("latente") or {}).get("repete_primeiro_quadro", True)
    video = semente = latente = None
    trechos = []
    for i, positivo in enumerate(prompts, 1):
        marca = f"estudio_corrente_{int(time.time())}_{i}"
        r = rodar_trecho(ex, wf, semente or foto, foto, positivo, int(args.seed) + i - 1, args.duracao, marca,
                         salvar=LATENTE_DE_TESTE + i, carregar=LATENTE_DE_TESTE + i - 1 if latente else 0, latente=latente)
        (pasta / f"estudio_corrente_trecho{i}.mp4").write_bytes(r["video"])
        com_latente = bool(latente)
        if video is None:                 # o 1º trecho, como o /animafoto: as cores da foto base
            video = video_util.corrigir_cor(r["video"], foto)
        else:                             # os seguintes, como o /continuar: emenda com a âncora de cor
            video = video_util.emendar(video, r["video"], repete_primeiro=not com_latente or repete_com_latente)
        semente = video_util.alinhar_quadro(r["png"], video) if r["png"] else video_util.ultimo_quadro(video)
        latente = r["latente"]
        trechos.append({"trecho": i, "positivo": positivo, "seed": r["usados"].get("seed"), "com_latente": com_latente,
                        "latente_kb": len(latente) // 1024 if latente else 0, "total_s": r["total_s"],
                        "nuvem": r["tempos"], "custo_usd": custo(r["tempos"], args.multiplicador)})
        print(json.dumps(trechos[-1], ensure_ascii=False))
    alvo = pasta / "estudio_corrente.mp4"
    alvo.write_bytes(video)
    resumo = {"workflow": wf.pasta.name, "trechos": trechos, "arquivo": str(alvo),
              "custo_usd": round(sum(t["custo_usd"] for t in trechos), 4), **medir_video(video, len(trechos))}
    alvo.with_suffix(".json").write_text(json.dumps(resumo, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(resumo, ensure_ascii=False, indent=2))
    return 0


# ── Medidas ─────────────────────────────────────────────────────────
def quadros(conteudo):
    import av
    fonte = io.BytesIO(conteudo) if isinstance(conteudo, (bytes, bytearray)) else str(conteudo)
    with av.open(fonte) as c:
        fluxo = c.streams.video[0]
        return [q.to_ndarray(format="rgb24") for q in c.decode(fluxo)], float(fluxo.average_rate or 24)


def nitidez(rgb) -> float:
    """Variância do Laplaciano na luminância (a mesma medida do RENDER.md)."""
    import numpy as np
    y = rgb.astype(np.float32) @ np.array([0.299, 0.587, 0.114], dtype=np.float32)
    lap = y[1:-1, :-2] + y[1:-1, 2:] + y[:-2, 1:-1] + y[2:, 1:-1] - 4 * y[1:-1, 1:-1]
    return float(lap.var())


def medir_video(conteudo, trechos: int = 1) -> dict:
    """Por trecho (o vídeo dividido em partes iguais): nitidez, brilho, contraste e saturação médios."""
    import numpy as np
    qs, fps = quadros(conteudo)
    if not qs:
        return {"quadros": 0}
    partes = np.array_split(np.arange(len(qs)), max(1, trechos))
    saida = []
    for parte in partes:
        amostra = [qs[i] for i in parte[::4]]
        pixels = np.concatenate([q.reshape(-1, 3)[::16] for q in amostra]).astype(np.float32)
        maximo, minimo = pixels.max(1), pixels.min(1)
        saida.append({"nitidez": round(float(np.mean([nitidez(q) for q in amostra])), 1),
                      "brilho": round(float(pixels.mean()), 1), "contraste": round(float(pixels.mean(1).std()), 1),
                      "saturacao": round(float(((maximo - minimo) / np.maximum(maximo, 1)).mean()), 3)})
    return {"quadros": len(qs), "fps": fps, "tamanho": [int(qs[0].shape[1]), int(qs[0].shape[0])], "medidas": saida}


def medir(args) -> int:
    for caminho in args.videos:
        print(json.dumps({"arquivo": caminho, **medir_video(Path(caminho).read_bytes(), args.trechos)},
                         ensure_ascii=False, indent=2))
    return 0


# ── Lado a lado ─────────────────────────────────────────────────────
def lado(args) -> int:
    import av
    import numpy as np
    from PIL import Image, ImageDraw, ImageFont
    series = [quadros(Path(v).read_bytes()) for v in args.videos]
    fps = series[0][1]
    altura = int(args.altura)
    rotulos = list(args.rotulos or []) + [Path(v).stem for v in args.videos[len(args.rotulos or []):]]
    try:
        fonte = ImageFont.truetype("arial.ttf", 30)
    except OSError:
        fonte = ImageFont.load_default()
    larguras = [int(round(qs[0].shape[1] * altura / qs[0].shape[0] / 2)) * 2 for qs, _ in series]
    total = max(len(qs) for qs, _ in series)
    saida = io.BytesIO()
    with av.open(saida, "w", format="mp4") as c:
        fluxo = c.add_stream("libx264", rate=int(round(fps)))
        fluxo.width, fluxo.height, fluxo.pix_fmt = sum(larguras), altura + 48, "yuv420p"
        fluxo.options = {"crf": "17", "preset": "medium"}
        for i in range(total):
            tela = Image.new("RGB", (sum(larguras), altura + 48), (16, 16, 16))
            desenho, x = ImageDraw.Draw(tela), 0
            for (qs, _), largura, rotulo in zip(series, larguras, rotulos):
                quadro = Image.fromarray(qs[min(i, len(qs) - 1)]).resize((largura, altura), Image.LANCZOS)
                tela.paste(quadro, (x, 48))
                desenho.text((x + 10, 8), rotulo, fill=(255, 255, 255), font=fonte)
                x += largura
            for pacote in fluxo.encode(av.VideoFrame.from_ndarray(np.asarray(tela), format="rgb24")):
                c.mux(pacote)
        for pacote in fluxo.encode():
            c.mux(pacote)
    Path(args.saida).write_bytes(saida.getvalue())
    print(json.dumps({"arquivo": args.saida, "quadros": total, "tamanho": [sum(larguras), altura + 48],
                      "bytes": len(saida.getvalue())}, ensure_ascii=False))
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Teste real das variantes de qualidade estúdio na nuvem")
    sub = ap.add_subparsers(dest="oque", required=True)
    for nome in ("variante", "corrente"):
        p = sub.add_parser(nome)
        p.add_argument("--workflow", required=True, help="pasta do workflow (workflow_api.json + manifesto.json)")
        p.add_argument("--imagem", required=True)
        p.add_argument("--seed", default="3737")
        p.add_argument("--duracao", type=float, default=6)
        p.add_argument("--multiplicador", type=float, default=1.0, help="acréscimo da região fixada na Modal")
        p.add_argument("--saida", default=str(PASTA_DADOS / "testes"))
        p.add_argument("--pasta-direta", help="pasta atendida por `modal run app.py::servir_pasta` (testa sem publicar)")
        if nome == "variante":
            p.add_argument("--rotulo", required=True)
            p.add_argument("--positivo", required=True)
        else:
            p.add_argument("--prompts", required=True)
    p = sub.add_parser("hd")
    p.add_argument("--workflow", default=str(AQUI.parent / "workflows" / "upscale_nuvem"))
    p.add_argument("--video", required=True)
    p.add_argument("--trechos", type=int, default=1)
    p.add_argument("--multiplicador", type=float, default=1.0)
    p.add_argument("--saida", default=str(PASTA_DADOS / "testes"))
    p.add_argument("--pasta-direta")
    p = sub.add_parser("lado")
    p.add_argument("videos", nargs="+")
    p.add_argument("--saida", required=True)
    p.add_argument("--rotulos", nargs="*")
    p.add_argument("--altura", default=1280)
    p = sub.add_parser("medir")
    p.add_argument("videos", nargs="+")
    p.add_argument("--trechos", type=int, default=1)
    args = ap.parse_args(argv)
    for fluxo in (sys.stdout, sys.stderr):
        try:
            fluxo.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    return {"variante": variante, "corrente": corrente, "hd": hd, "lado": lado, "medir": medir}[args.oque](args)


if __name__ == "__main__":
    sys.exit(main())
