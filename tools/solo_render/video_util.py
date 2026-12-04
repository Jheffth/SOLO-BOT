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
    das mesmas cores que o espectador viu. Se o PNG saiu em outro tamanho (o trecho novo foi gerado numa resolução
    diferente da do vídeo base: corrente que mudou de executor, vídeo enviado com /base), ele é redimensionado para o
    tamanho do vídeo final, que é o que o trecho seguinte continua."""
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
        img = img.convert("RGB")
        if img.size != (ref.shape[1], ref.shape[0]):
            img = img.resize((ref.shape[1], ref.shape[0]), Image.LANCZOS)
        alvo = np.asarray(img, dtype=np.float32)
    ajuste = correcao(ref, alvo)
    if ajuste is not None:
        alvo = alvo * ajuste[0] + ajuste[1]
    saida = io.BytesIO()
    Image.fromarray(np.clip(np.rint(alvo), 0, 255).astype(np.uint8)).save(saida, "PNG")
    return saida.getvalue()


def quadros_e_fps(conteudo: bytes):
    """(quadros, fps) do vídeo. Usa a contagem que o arquivo informa; sem ela, conta os pacotes (não decodifica)."""
    av = _av()
    with av.open(io.BytesIO(conteudo)) as c:
        v = c.streams.video[0]
        fps = float(v.average_rate or 24)
        n = int(v.frames or 0) or sum(1 for p in c.demux(v) if p.size)
    return n, fps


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
    Com `corrigir_cor`, o trecho novo ganha as cores do último quadro do anterior (ver `correcao`).
    A imagem do anterior é copiada sem recodificar (ver `_emendar_copiando`); só o trecho novo passa pelo codificador."""
    copia = _emendar_copiando(anterior, novo, crf, corrigir_cor, repete_primeiro)
    if copia is not None:
        return copia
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


def _codificador(av, saida, fps, largura: int, altura: int, crf: int):
    """A trilha de imagem H.264 da saída. Sempre as mesmas opções: é isso que deixa copiar trechos já codificados."""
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
    return vs


class _Som:
    """A trilha de som da saída (AAC), contando as amostras para o som seguir a imagem."""

    def __init__(self, av, saida, taxa: int, com_som: bool):
        self.av, self.saida, self.taxa, self.amostras = av, saida, taxa, 0
        self.aud = None
        if com_som:
            self.aud = saida.add_stream("aac", rate=taxa)
            self.aud.layout = "stereo"

    def _por(self, quadro):
        quadro.pts, quadro.time_base = self.amostras, Fraction(1, self.taxa)
        self.amostras += quadro.samples
        for pacote in self.aud.encode(quadro):
            self.saida.mux(pacote)

    def de(self, entrada, pular: int = 0, ate: int = None):
        """Manda o som de `entrada`, pulando as primeiras `pular` amostras e parando em `ate` (total da saída)."""
        if not self.aud or not entrada.streams.audio:
            return
        reamostra = self.av.AudioResampler(format="fltp", layout="stereo", rate=self.taxa)   # um por entrada
        entrada.seek(0)

        def brutos():
            for bruto in entrada.decode(audio=0):
                yield bruto
            yield None                                        # esvazia o reamostrador

        for bruto in brutos():
            for q in reamostra.resample(bruto) or []:
                if pular > 0:
                    pular -= q.samples
                    continue
                if ate is not None and self.amostras >= ate:
                    return
                self._por(q)

    def completar_ate(self, alvo: int):
        if self.aud and self.amostras < alvo:
            self._por(_silencio(self.av, alvo - self.amostras, self.taxa))

    def fechar(self):
        if self.aud:
            for pacote in self.aud.encode(None):
                self.saida.mux(pacote)


def _taxa_som(*entradas) -> int:
    for e in entradas:
        if e is not None and e.streams.audio:
            return e.streams.audio[0].rate or 48000
    return 48000


def _ajustes_do_novo(av, novos, referencia, ancora, largura: int, altura: int):
    """(ajuste do 1º quadro, ajuste do último) do trecho novo: começa com as cores da `referencia` (o último quadro
    do anterior, ou a foto base) e, numa emenda, termina puxado em direção à `ancora` (o 1º quadro do vídeo)."""
    if not novos or referencia is None:
        return None, None
    amostra = _rgb(novos[0].reformat(width=largura, height=altura))
    bruto = correcao(referencia, amostra)
    inicio = _sem_vies(av, bruto, amostra)
    if ancora is not None and len(novos) > 2:          # emenda: a rampa leva o fim de volta em direção à âncora
        ultima = _rgb(novos[-1].reformat(width=largura, height=altura))
        puxao = correcao_ancorada(ancora, ultima, bruto)
        return inicio, (_sem_vies(av, puxao, ultima) if puxao else inicio)
    return inicio, inicio


def _quadros_novos(av, novos, inicio, fim_aj, pular_primeiro: bool):
    """Os quadros do trecho novo já com a rampa de cor; sem o 1º quando ele repete o último do anterior."""
    total = max(1, len(novos) - 1)
    for i, q in enumerate(novos):
        if i == 0 and pular_primeiro:
            continue
        yield _aplicar(av, q, _rampa(inicio, fim_aj, i / total) if (inicio or fim_aj) else None)


# ── Emenda sem recodificar o anterior (01/12/2026). Recodificar o vídeo inteiro a cada /estender tirava ~4% da
# nitidez dos trechos antigos por emenda (#189: 61,8 → 55,4 em 4 emendas). Agora só o trecho novo é codificado, com
# as mesmas opções de sempre, e a imagem do anterior é copiada pacote a pacote. Só vale quando o H.264 do anterior
# saiu deste mesmo codificador (mesmos SPS/PPS e mesmo tamanho); senão (vídeo do ComfyUI sem correção de cor, vídeo
# enviado com /base), volta para a recodificação inteira, uma vez: o resultado já serve para a emenda seguinte.
# O som (pouco) continua recodificado inteiro, para seguir a imagem quadro a quadro.

def _emendar_copiando(anterior: bytes, novo: bytes, crf: int, corrigir: bool, repete_primeiro: bool):
    """A emenda copiando a imagem do anterior, ou None quando não dá para copiar (aí o chamador recodifica tudo)."""
    av = _av()
    try:
        ea = av.open(io.BytesIO(anterior))
    except av.FFmpegError:
        return None
    eb = et = None
    try:
        if not ea.streams.video:
            return None
        va = ea.streams.video[0]
        if va.codec_context.name != "h264" or not va.codec_context.extradata:
            return None
        fps = Fraction(va.average_rate or 24).limit_denominator(1001)
        largura, altura = va.codec_context.width, va.codec_context.height

        n, ancora, ultimo = 0, None, None
        for q in ea.decode(video=0):
            if ancora is None and corrigir:
                ancora = _rgb(q.reformat(width=largura, height=altura))
            ultimo, n = q, n + 1
        if not n:
            return None
        referencia = _rgb(ultimo.reformat(width=largura, height=altura)) if corrigir else None

        eb = av.open(io.BytesIO(novo))
        novos = list(eb.decode(video=0))
        inicio, fim_aj = _ajustes_do_novo(av, novos, referencia, ancora, largura, altura)

        # 1) só o trecho novo, codificado à parte com as opções de sempre
        tmp = io.BytesIO()
        tb_video = Fraction(fps.denominator, fps.numerator)
        with av.open(tmp, "w", format="mp4") as t:
            vt = _codificador(av, t, fps, largura, altura, crf)
            k = 0
            for q in _quadros_novos(av, novos, inicio, fim_aj, repete_primeiro):
                f = q.reformat(width=largura, height=altura, format="yuv420p")
                f.pts, f.time_base = k, tb_video
                k += 1
                for p in vt.encode(f):
                    t.mux(p)
            for p in vt.encode(None):
                t.mux(p)
        if not k:
            return None
        et = av.open(io.BytesIO(tmp.getvalue()))
        tv = et.streams.video[0]
        if (bytes(tv.codec_context.extradata or b"") != bytes(va.codec_context.extradata)
                or (tv.codec_context.width, tv.codec_context.height) != (largura, altura)):
            return None                                   # codificado de outro jeito: não dá para juntar

        ea.seek(0)
        pacotes_a = [p for p in ea.demux(va) if p.dts is not None]
        pacotes_b = [p for p in et.demux(tv) if p.dts is not None]
        if len(pacotes_a) != n or len(pacotes_b) != k:
            return None
        desloc = Fraction(n) / fps                        # o trecho novo começa onde a imagem do anterior acaba
        for p in pacotes_b:
            d = desloc / p.time_base
            if d.denominator != 1:
                return None
            p.pts, p.dts = p.pts + int(d), p.dts + int(d)
        if pacotes_b[0].dts * pacotes_b[0].time_base <= max(p.dts * p.time_base for p in pacotes_a):
            return None                                   # a ordem de decodificação não ficaria crescente

        # 2) a saída: imagem copiada (anterior + novo) e o som recodificado seguindo a imagem
        buf = io.BytesIO()
        saida = av.open(buf, "w", format="mp4")
        vs = saida.add_stream_from_template(va)
        som = _Som(av, saida, _taxa_som(ea, eb), bool(ea.streams.audio) or bool(eb.streams.audio))
        for p in pacotes_a + pacotes_b:
            p.stream = vs
            saida.mux(p)
        fim_anterior = round(n / fps * som.taxa)
        som.de(ea, ate=fim_anterior)
        som.completar_ate(fim_anterior)
        fim = round((n + k) / fps * som.taxa)
        som.de(eb, pular=round(som.taxa / fps) if repete_primeiro else 0, ate=fim)
        som.completar_ate(fim)
        som.fechar()
        saida.close()
        return buf.getvalue()
    except av.FFmpegError:
        return None
    finally:
        for c in (ea, eb, et):
            if c is not None:
                c.close()


def _compor(anterior: Optional[bytes], novo: bytes, referencia, crf: int, corrigir: bool,
            repete_primeiro: bool = True) -> bytes:
    """Recodifica tudo: `anterior` (se houver) + `novo`. É o caminho do 1º trecho (correção de cor contra a foto) e
    da emenda quando a imagem do anterior não pode ser copiada."""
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

        buf = io.BytesIO()
        saida = av.open(buf, "w", format="mp4")
        vs = _codificador(av, saida, fps, largura, altura, crf)
        tb_video = Fraction(fps.denominator, fps.numerator)
        som = _Som(av, saida, _taxa_som(ea, eb), bool(ea and ea.streams.audio) or bool(eb.streams.audio))
        estado = {"quadros": 0}

        def por_video(quadro):
            q = quadro.reformat(width=largura, height=altura, format="yuv420p")
            q.pts, q.time_base = estado["quadros"], tb_video
            estado["quadros"] += 1
            for pacote in vs.encode(q):
                saida.mux(pacote)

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
            fim_anterior = round(estado["quadros"] / fps * som.taxa)
            som.de(ea, ate=fim_anterior)
            som.completar_ate(fim_anterior)

        # 2) o novo; numa emenda, sem o 1º quadro (repete o último do anterior)
        novos = list(eb.decode(video=0))
        inicio, fim_aj = _ajustes_do_novo(av, novos, referencia if corrigir else None, ancora, largura, altura)
        for q in _quadros_novos(av, novos, inicio, fim_aj, bool(ea) and repete_primeiro):
            por_video(q)
        fim = round(estado["quadros"] / fps * som.taxa)
        som.de(eb, pular=round(som.taxa / fps) if ea and repete_primeiro else 0, ate=fim)
        som.completar_ate(fim)

        for pacote in vs.encode(None):
            saida.mux(pacote)
        som.fechar()
        saida.close()
        return buf.getvalue()
    except av.FFmpegError as e:
        raise ErroComfy(f"falha ao emendar os vídeos ({e})") from None
    finally:
        if ea:
            ea.close()
        eb.close()
