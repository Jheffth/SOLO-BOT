# -*- coding: utf-8 -*-
"""Vídeo para o /estender: o último quadro de um .mp4 e a emenda de dois .mp4 (imagem e som).

Usa o PyAV (pacote `av`), que o ComfyUI já instala para o Save Video: roda com o Python do venv dele.
"""
import io
from fractions import Fraction
from typing import Optional

from comfy_cliente import ErroComfy

CODECS_VIDEO = ("libx264", "h264", "mpeg4")


def _av():
    try:
        import av
        return av
    except ImportError:
        raise ErroComfy("falta o PyAV (pacote 'av') para estender vídeos: rode o agente com o Python do venv do ComfyUI") from None


def ultimo_quadro(conteudo: bytes) -> bytes:
    """O último quadro do vídeo, em PNG, na resolução original."""
    av = _av()
    try:
        with av.open(io.BytesIO(conteudo)) as c:
            if not c.streams.video:
                raise ErroComfy("o vídeo base não tem imagem")
            ultimo = None
            for quadro in c.decode(video=0):
                ultimo = quadro
    except av.FFmpegError as e:
        raise ErroComfy(f"não consegui ler o vídeo base ({e})") from None
    if ultimo is None:
        raise ErroComfy("o vídeo base não tem quadros")
    saida = io.BytesIO()
    ultimo.to_image().save(saida, "PNG")
    return saida.getvalue()


def alinhar_quadro(png: bytes, video: bytes) -> bytes:
    """O PNG do último quadro que o workflow salvou (sem a compressão do mp4) com as cores do último quadro de
    `video` (o vídeo final, já com a correção de cor da emenda). Assim o trecho seguinte parte da nitidez cheia e
    das mesmas cores que o espectador viu. Erro se o tamanho não bater com o do vídeo."""
    av = _av()
    from PIL import Image
    import numpy as np
    with av.open(io.BytesIO(video)) as c:
        ultimo = None
        for quadro in c.decode(video=0):
            ultimo = quadro
    if ultimo is None:
        raise ErroComfy("o vídeo não tem quadros")
    ref = _rgb(ultimo)
    with Image.open(io.BytesIO(png)) as img:
        alvo = np.asarray(img.convert("RGB"), dtype=np.float32)
    if alvo.shape != ref.shape:
        raise ErroComfy(f"o PNG do último quadro tem {alvo.shape[1]}x{alvo.shape[0]}, o vídeo {ref.shape[1]}x{ref.shape[0]}")
    ajuste = correcao(ref, alvo)
    if ajuste is not None:
        alvo = alvo * ajuste[0] + ajuste[1]
    saida = io.BytesIO()
    Image.fromarray(np.clip(np.rint(alvo), 0, 255).astype(np.uint8)).save(saida, "PNG")
    return saida.getvalue()


def duracao(conteudo: bytes) -> float:
    """Segundos de imagem do vídeo (quadros / fps)."""
    av = _av()
    with av.open(io.BytesIO(conteudo)) as c:
        v = c.streams.video[0]
        fps = v.average_rate or Fraction(24)
        n = sum(1 for _ in c.decode(video=0))
    return float(n / fps)


def _silencio(av, amostras: int, taxa: int):
    quadro = av.AudioFrame(format="fltp", layout="stereo", samples=amostras)
    for plano in quadro.planes:
        plano.update(bytes(plano.buffer_size))
    quadro.sample_rate = taxa
    return quadro


# ── Cor: o modelo de vídeo devolve o 1º quadro um pouco mais escuro e com outro tom do que a imagem que recebeu.
# Numa corrente de /estender isso acumula a cada trecho (medido em 30/11/2026: ~4,5 níveis de luz por emenda, o verde
# caindo mais). A correção é uma só para o trecho inteiro: média e desvio de cada canal do 1º quadro do trecho novo
# passam a bater com os da imagem de partida (o último quadro do anterior, ou a foto base no /animafoto).
GANHO_MIN, GANHO_MAX = 0.8, 1.25
DIFERENCA_MIN = 0.8          # níveis (0-255): abaixo disso não mexe
# Âncora (01/12/2026): alinhar só com o trecho anterior mata o salto na emenda, mas guarda o desvio acumulado: num
# vídeo de 72 s o contraste subiu de 37 para 47, a nitidez caiu ~35% e o brilho estourou no fim ("HDR forçado").
# Agora a correção vira uma rampa: começa batendo com o último quadro do anterior (emenda invisível) e termina
# puxando o trecho ANCORA_PESO do caminho de volta para as cores do 1º quadro do vídeo inteiro. O desvio deixa de
# somar e converge; mudanças de verdade da cena (ela se aproxima, a luz muda) só são puxadas em parte.
ANCORA_PESO = 0.35


def _rgb(quadro):
    import numpy as np
    return quadro.to_ndarray(format="rgb24").astype(np.float32)


def correcao(referencia, alvo):
    """(ganho, deslocamento) por canal que leva `alvo` às cores de `referencia` (arrays RGB do mesmo tamanho),
    ou None quando a diferença é pequena demais para valer a pena."""
    import numpy as np
    mr, sr = referencia.reshape(-1, 3).mean(0), referencia.reshape(-1, 3).std(0)
    ma, sa = alvo.reshape(-1, 3).mean(0), alvo.reshape(-1, 3).std(0)
    if np.abs(mr - ma).max() < DIFERENCA_MIN and np.abs(sr - sa).max() < DIFERENCA_MIN:
        return None
    ganho = np.clip(sr / np.maximum(sa, 1.0), GANHO_MIN, GANHO_MAX)
    return ganho, mr - ganho * ma


def _estat(rgb):
    pixels = rgb.reshape(-1, 3)
    return pixels.mean(0), pixels.std(0)


def correcao_ancorada(ancora, fim, ajuste_inicio, peso: float = None):
    """O ajuste do ÚLTIMO quadro do trecho novo: o do início (`ajuste_inicio`, ou nenhum) mais um puxão de `peso` em
    direção às cores da `ancora` (o 1º quadro do vídeo). None quando o puxão não muda nada que valha a pena."""
    import numpy as np
    peso = ANCORA_PESO if peso is None else peso
    ganho0, desloc0 = ajuste_inicio if ajuste_inicio else (np.ones(3, np.float32), np.zeros(3, np.float32))
    mf, sf = _estat(fim)
    mc, sc = mf * ganho0 + desloc0, sf * ganho0                 # o fim, só com a correção do início
    mancora, sancora = _estat(ancora)
    malvo, salvo = mc + peso * (mancora - mc), sc + peso * (sancora - sc)
    if np.abs(malvo - mc).max() < DIFERENCA_MIN and np.abs(salvo - sc).max() < DIFERENCA_MIN:
        return None
    ganho = np.clip(salvo / np.maximum(sf, 1.0), GANHO_MIN, GANHO_MAX)
    return ganho, malvo - ganho * mf


def _rampa(inicio, fim, t: float):
    """O ajuste do quadro na posição t (0 = 1º quadro do trecho, 1 = último), entre o do início e o do fim."""
    import numpy as np
    um = (np.ones(3, np.float32), np.zeros(3, np.float32))
    a, b = inicio or um, fim or um
    return a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t


def _sem_vies(av, ajuste, amostra):
    """A volta RGB → yuv420p do codificador puxa cada canal ~1 nível para baixo: o deslocamento já compensa isso."""
    if not ajuste:
        return ajuste
    import numpy as np
    ganho, desloc = ajuste
    rgb = np.clip(amostra * ganho + desloc, 0, 255).astype(np.uint8)
    volta = av.VideoFrame.from_ndarray(rgb, format="rgb24").reformat(format="yuv420p").to_ndarray(format="rgb24")
    vies = volta.reshape(-1, 3).astype(np.float32).mean(0) - rgb.reshape(-1, 3).astype(np.float32).mean(0)
    return ganho, desloc - vies


def _aplicar(av, quadro, ajuste):
    if not ajuste:
        return quadro
    import numpy as np
    ganho, desloc = ajuste
    rgb = np.clip(_rgb(quadro) * ganho + desloc, 0, 255).astype(np.uint8)
    return av.VideoFrame.from_ndarray(rgb, format="rgb24")


def emendar(anterior: bytes, novo: bytes, crf: int = 16, corrigir_cor: bool = True, repete_primeiro: bool = True) -> bytes:
    """`anterior` + `novo` num .mp4 só. O 1º quadro do novo é o último do anterior: sai, para não "travar" na emenda.
    Na continuação em latente o workflow já corta a cabeça repetida: `repete_primeiro=False` mantém todos os quadros.
    O som segue a imagem: o do anterior é cortado ou completado com silêncio até o fim dos quadros dele.
    Com `corrigir_cor`, o trecho novo ganha as cores do último quadro do anterior (ver `correcao`)."""
    return _compor(anterior, novo, None, crf, corrigir_cor, repete_primeiro)


def corrigir_cor(video: bytes, imagem: bytes, crf: int = 16) -> bytes:
    """O vídeo com as cores da imagem de partida (a foto base do /animafoto). Sem diferença relevante, volta igual."""
    av = _av()
    try:
        from PIL import Image
        import numpy as np
        with av.open(io.BytesIO(video)) as c:
            primeiro = next(c.decode(video=0))
            largura, altura = primeiro.width, primeiro.height
            alvo = _rgb(primeiro)
        with Image.open(io.BytesIO(imagem)) as img:
            ref = np.asarray(img.convert("RGB").resize((largura, altura)), dtype=np.float32)
    except Exception:  # noqa: BLE001 — sem correção, o vídeo segue como veio
        return video
    if correcao(ref, alvo) is None:
        return video
    return _compor(None, video, ref, crf, True)


def _compor(anterior: Optional[bytes], novo: bytes, referencia, crf: int, corrigir: bool,
            repete_primeiro: bool = True) -> bytes:
    av = _av()
    try:
        ea = av.open(io.BytesIO(anterior)) if anterior else None
        eb = av.open(io.BytesIO(novo))
    except av.FFmpegError as e:
        raise ErroComfy(f"não consegui abrir os vídeos para emendar ({e})") from None
    try:
        va = (ea or eb).streams.video[0]
        fps = Fraction(va.average_rate or 24).limit_denominator(1001)
        largura, altura = va.codec_context.width, va.codec_context.height
        com_som = bool(ea and ea.streams.audio) or bool(eb.streams.audio)
        taxa = (ea.streams.audio[0].rate if ea and ea.streams.audio else eb.streams.audio[0].rate if eb.streams.audio else 48000) or 48000

        buf = io.BytesIO()
        saida = av.open(buf, "w", format="mp4")
        vs = None
        for codec in CODECS_VIDEO:
            try:
                vs = saida.add_stream(codec, rate=fps)
                break
            except (av.FFmpegError, ValueError):
                continue
        if vs is None:
            raise ErroComfy("o PyAV deste Python não tem codificador H.264")
        vs.width, vs.height, vs.pix_fmt = largura, altura, "yuv420p"
        if vs.codec_context.name in ("libx264", "h264"):
            vs.options = {"crf": str(crf), "preset": "veryfast"}
        tb_video = Fraction(fps.denominator, fps.numerator)

        aud = None
        if com_som:
            aud = saida.add_stream("aac", rate=taxa)
            aud.layout = "stereo"
        estado = {"quadros": 0, "amostras": 0}

        def por_video(quadro, ajuste=None):
            q = _aplicar(av, quadro, ajuste).reformat(width=largura, height=altura, format="yuv420p")
            q.pts, q.time_base = estado["quadros"], tb_video
            estado["quadros"] += 1
            for pacote in vs.encode(q):
                saida.mux(pacote)

        def por_audio(quadro):
            quadro.pts, quadro.time_base = estado["amostras"], Fraction(1, taxa)
            estado["amostras"] += quadro.samples
            for pacote in aud.encode(quadro):
                saida.mux(pacote)

        def audio_de(entrada, pular: int = 0, ate: int = None):
            """Manda o som de `entrada`, pulando as primeiras `pular` amostras e parando em `ate` (total da saída)."""
            if not aud or not entrada.streams.audio:
                return
            reamostra = av.AudioResampler(format="fltp", layout="stereo", rate=taxa)   # um por entrada: taxas diferem
            entrada.seek(0)

            def brutos():
                for bruto in entrada.decode(audio=0):
                    yield bruto
                yield None                                    # esvazia o reamostrador

            for bruto in brutos():
                for q in reamostra.resample(bruto) or []:
                    if pular > 0:
                        pular -= q.samples
                        continue
                    if ate is not None and estado["amostras"] >= ate:
                        return
                    por_audio(q)

        def completar_ate(alvo: int):
            if aud and estado["amostras"] < alvo:
                por_audio(_silencio(av, alvo - estado["amostras"], taxa))

        # 1) o vídeo anterior inteiro (o último quadro dele é a referência de cor do trecho novo)
        ancora = None
        if ea:
            ea.seek(0)
            ultimo = None
            for q in ea.decode(video=0):
                if ancora is None and corrigir:          # o 1º quadro do vídeo inteiro: as cores de referência
                    ancora = _rgb(q.reformat(width=largura, height=altura))
                por_video(q)
                ultimo = q
            if ultimo is not None and corrigir:
                referencia = _rgb(ultimo.reformat(width=largura, height=altura))
            fim_anterior = round(estado["quadros"] / fps * taxa)
            audio_de(ea, ate=fim_anterior)
            completar_ate(fim_anterior)

        # 2) o novo; numa emenda, sem o 1º quadro (repete o último do anterior)
        novos = list(eb.decode(video=0))
        inicio = fim_aj = None
        if novos and corrigir and referencia is not None:
            amostra = _rgb(novos[0].reformat(width=largura, height=altura))
            bruto = correcao(referencia, amostra)
            inicio = _sem_vies(av, bruto, amostra)
            if ancora is not None and len(novos) > 2:   # emenda: a rampa leva o fim de volta em direção à âncora
                ultima = _rgb(novos[-1].reformat(width=largura, height=altura))
                puxao = correcao_ancorada(ancora, ultima, bruto)
                fim_aj = _sem_vies(av, puxao, ultima) if puxao else inicio
            else:
                fim_aj = inicio
        total = max(1, len(novos) - 1)
        for i, q in enumerate(novos):
            if i == 0 and ea and repete_primeiro:
                continue                                  # repete o último quadro do anterior
            ajuste = _rampa(inicio, fim_aj, i / total) if (inicio or fim_aj) else None
            por_video(q, ajuste)
        fim = round(estado["quadros"] / fps * taxa)
        audio_de(eb, pular=round(taxa / fps) if ea and repete_primeiro else 0, ate=fim)
        completar_ate(fim)

        for pacote in vs.encode(None):
            saida.mux(pacote)
        if aud:
            for pacote in aud.encode(None):
                saida.mux(pacote)
        saida.close()
        return buf.getvalue()
    except av.FFmpegError as e:
        raise ErroComfy(f"falha ao emendar os vídeos ({e})") from None
    finally:
        if ea:
            ea.close()
        eb.close()
