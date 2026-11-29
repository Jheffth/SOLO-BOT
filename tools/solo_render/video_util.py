# -*- coding: utf-8 -*-
"""Vídeo para o /estender: o último quadro de um .mp4 e a emenda de dois .mp4 (imagem e som).

Usa o PyAV (pacote `av`), que o ComfyUI já instala para o Save Video: roda com o Python do venv dele.
"""
import io
from fractions import Fraction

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


def emendar(anterior: bytes, novo: bytes, crf: int = 18) -> bytes:
    """`anterior` + `novo` num .mp4 só. O 1º quadro do novo é o último do anterior: sai, para não "travar" na emenda.
    O som segue a imagem: o do anterior é cortado ou completado com silêncio até o fim dos quadros dele."""
    av = _av()
    try:
        ea, eb = av.open(io.BytesIO(anterior)), av.open(io.BytesIO(novo))
    except av.FFmpegError as e:
        raise ErroComfy(f"não consegui abrir os vídeos para emendar ({e})") from None
    try:
        va = ea.streams.video[0]
        fps = Fraction(va.average_rate or 24).limit_denominator(1001)
        largura, altura = va.codec_context.width, va.codec_context.height
        com_som = bool(ea.streams.audio) or bool(eb.streams.audio)
        taxa = (ea.streams.audio[0].rate if ea.streams.audio else eb.streams.audio[0].rate if eb.streams.audio else 48000) or 48000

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

        def por_video(quadro):
            q = quadro.reformat(width=largura, height=altura, format="yuv420p")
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

        # 1) o vídeo anterior inteiro
        ea.seek(0)
        for q in ea.decode(video=0):
            por_video(q)
        fim_anterior = round(estado["quadros"] / fps * taxa)
        audio_de(ea, ate=fim_anterior)
        completar_ate(fim_anterior)

        # 2) o novo, sem o 1º quadro (repete o último do anterior)
        pulados = 0
        for q in eb.decode(video=0):
            if pulados == 0:
                pulados = 1
                continue
            por_video(q)
        fim = round(estado["quadros"] / fps * taxa)
        audio_de(eb, pular=round(taxa / fps), ate=fim)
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
        ea.close()
        eb.close()
