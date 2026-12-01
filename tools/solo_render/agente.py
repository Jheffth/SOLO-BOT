# -*- coding: utf-8 -*-
"""Agente Solo Render: busca os pedidos de foto no Solo Bot, roda o ComfyUI deste PC e devolve a foto.

    python agente.py            (laço sem fim; Ctrl+C para parar)
    python agente.py --teste    (confere config, Solo Bot e ComfyUI e sai)

Só faz conexões de SAÍDA: para o Solo Bot (HTTPS) e para o ComfyUI local (127.0.0.1).
Use o Python do venv do ComfyUI (já tem o Pillow). Plano e contrato: RENDER.md na raiz do repositório.
"""
import argparse
import base64
import io
import json
import logging
import os
import re
import shutil
import subprocess
import tempfile
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path

AQUI = Path(__file__).resolve().parent
sys.path.insert(0, str(AQUI))

from comfy_cliente import Comfy, ErroComfy, Workflow  # noqa: E402

log = logging.getLogger("solo_render")

PASTA_DADOS = Path(os.getenv("LOCALAPPDATA") or Path.home()) / "Solo" / "Render"
PADROES = {
    "solo_bot_url": "https://solobot.duckdns.org",
    "render_token": "",
    "comfy_url": "http://127.0.0.1:8188",
    "comfy_iniciar": "",                     # caminho do iniciar_comfyui.bat (opcional): o agente abre o ComfyUI se estiver fechado
    "pasta_workflows": str(AQUI / "workflows"),
    "pasta_resultados": str(PASTA_DADOS / "resultados"),
    "pasta_saida_comfy": "",                 # pasta output do ComfyUI (opcional): confere se o latente do base ainda existe
    "latentes_manter": 20,                   # com pasta_saida_comfy: quantos latentes (os mais novos) ficam; o resto se apaga
    "espera_fila_vazia_s": 10,
    "espera_comfy_fora_s": 30,
    "espera_solo_bot_fora_s": 60,
    "limite_geracao_s": 900,
    "aviso_progresso_s": 60,
    "envio_tentativas": 5,
    "envio_espera_s": 30,
}


class ErroAgente(Exception):
    pass


# ── Configuração ────────────────────────────────────────────────────
def carregar_config(caminho: Path = AQUI / "config.json") -> dict:
    lido = {}
    if caminho.exists():
        try:
            lido = json.loads(caminho.read_text(encoding="utf-8-sig"))
        except ValueError as e:
            raise ErroAgente(f"config.json inválido: {e}") from None
    for antigo, novo in (("comfyui_url", "comfy_url"), ("workflows_dir", "pasta_workflows")):   # nomes aceitos também
        if antigo in lido and novo not in lido:
            lido[novo] = lido.pop(antigo)
    cfg = {**PADROES, **lido}
    pasta = Path(cfg["pasta_workflows"])
    cfg["pasta_workflows"] = str(pasta if pasta.is_absolute() else AQUI / pasta)
    cfg["render_token"] = os.getenv("SOLO_RENDER_TOKEN") or cfg.get("render_token") or ""
    if not cfg["render_token"]:
        raise ErroAgente("Falta o render_token: copie config.exemplo.json para config.json e cole o RENDER_TOKEN do servidor.")
    cfg["solo_bot_url"] = cfg["solo_bot_url"].rstrip("/")
    return cfg


# ── Solo Bot ────────────────────────────────────────────────────────
class SoloBot:
    def __init__(self, url: str, token: str, timeout: float = 60):
        self.url, self.token, self.timeout = url.rstrip("/"), token, timeout

    def _pedir(self, metodo: str, rota: str, corpo=None):
        """(status, json|None). Falha de rede vira status 0."""
        dados = json.dumps(corpo).encode("utf-8") if corpo is not None else None
        cab = {"X-Render-Token": self.token, "User-Agent": "solo-render/1"}
        if dados:
            cab["Content-Type"] = "application/json"
        req = urllib.request.Request(f"{self.url}/api/render{rota}", data=dados, method=metodo, headers=cab)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                txt = r.read()
                return r.status, (json.loads(txt) if txt else None)
        except urllib.error.HTTPError as e:
            try:
                return e.code, json.loads(e.read() or b"{}")
            except ValueError:
                return e.code, None
        except (urllib.error.URLError, OSError) as e:
            log.warning("Solo Bot fora do alcance (%s): %s", rota, e)
            return 0, None

    def saude(self):
        return self._pedir("GET", "/saude")

    def baixar_base(self, pid: int):
        """(status, bytes|None): a foto base do pedido."""
        return self._baixar(pid, f"/api/render/{pid}/base")

    def baixar_ref(self, pid: int, n: int):
        """(status, bytes|None): a referência extra n do pedido (ex.: a pessoa do /addperson)."""
        return self._baixar(pid, f"/api/render/{pid}/ref/{n}")

    def _baixar(self, pid: int, caminho: str):
        req = urllib.request.Request(f"{self.url}{caminho}", method="GET",
                                     headers={"X-Render-Token": self.token, "User-Agent": "solo-render/1"})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            return e.code, None
        except (urllib.error.URLError, OSError) as e:
            log.warning("Solo Bot fora do alcance (%s): %s", caminho, e)
            return 0, None

    def proximo(self):
        return self._pedir("POST", "/proximo", {})

    def progresso(self, pid: int, valor: int):
        return self._pedir("POST", f"/{pid}/progresso", {"progresso": int(valor)})

    def concluir(self, pid: int, b64: str, mime: str, seed=None, segundos=None, quadro_final=None):
        corpo = {"base64": b64, "mime": mime, "seed": None if seed is None else str(seed), "segundos": segundos}
        if quadro_final:
            corpo["quadro_final"] = quadro_final
        return self._pedir("POST", f"/{pid}/concluir", corpo)

    def falhar(self, pid: int, erro: str):
        return self._pedir("POST", f"/{pid}/falhar", {"erro": (erro or "erro sem descrição")[:2000]})


# ── Imagem ──────────────────────────────────────────────────────────
def para_envio(conteudo: bytes, envio: dict) -> tuple:
    """(bytes, mime). JPEG reduzido ao lado maior do manifesto; sem Pillow, manda como veio."""
    try:
        from PIL import Image
    except ImportError:
        log.warning("Pillow ausente: envio a imagem original (rode o agente com o Python do venv do ComfyUI)")
        return conteudo, "image/png" if conteudo[:8] == b"\x89PNG\r\n\x1a\n" else "image/jpeg"
    lado = int(envio.get("lado_maior") or 2048)
    qualidade = int(envio.get("qualidade") or 92)
    with Image.open(io.BytesIO(conteudo)) as img:
        img = img.convert("RGB")
        img.thumbnail((lado, lado), Image.LANCZOS)
        saida = io.BytesIO()
        img.save(saida, "JPEG", quality=qualidade, optimize=True)
    return saida.getvalue(), "image/jpeg"


def comando_comfy(bat: str) -> list:
    """O comando que abre o .bat do ComfyUI."""
    return ["cmd", "/c", str(Path(bat))]


VIDEO_MAX = 48 * 1024 * 1024          # o Solo Bot aceita até 50 MB; folga para o base64 e a legenda


def video_para_envio(conteudo: bytes, limite: int = VIDEO_MAX, ffmpeg: str = None) -> bytes:
    """O .mp4 como veio; acima do limite, recomprime com o ffmpeg (do PATH ou do imageio-ffmpeg do ComfyUI)."""
    if len(conteudo) <= limite:
        return conteudo
    ffmpeg = ffmpeg or shutil.which("ffmpeg")
    if not ffmpeg:
        try:
            import imageio_ffmpeg
            ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
        except Exception:  # noqa: BLE001
            ffmpeg = None
    if not ffmpeg:
        raise ErroComfy(f"o vídeo tem {len(conteudo) // 1048576} MB (máximo 48) e não achei o ffmpeg para comprimir")
    with tempfile.TemporaryDirectory() as tmp:
        entrada, saida = Path(tmp) / "in.mp4", Path(tmp) / "out.mp4"
        entrada.write_bytes(conteudo)
        for crf in (28, 32, 36):
            subprocess.run([ffmpeg, "-y", "-loglevel", "error", "-i", str(entrada), "-c:v", "libx264", "-preset", "veryfast",
                            "-crf", str(crf), "-pix_fmt", "yuv420p", "-movflags", "+faststart", "-c:a", "aac", "-b:a", "96k",
                            str(saida)], check=True, timeout=600)
            menor = saida.read_bytes()
            if len(menor) <= limite:
                return menor
    raise ErroComfy("o vídeo continua acima de 48 MB mesmo comprimido; diminua a duração ou a resolução do workflow")


# ── O agente ────────────────────────────────────────────────────────
class Agente:
    def __init__(self, cfg: dict, bot: SoloBot = None, comfy: Comfy = None, dormir=time.sleep, relogio=time.monotonic):
        self.cfg = cfg
        self.bot = bot or SoloBot(cfg["solo_bot_url"], cfg["render_token"])
        self.comfy = comfy or Comfy(cfg["comfy_url"])
        self.dormir, self.relogio = dormir, relogio
        self._abri_comfy = False

    # Uma volta do laço: devolve quantos segundos esperar antes da próxima.
    def uma_volta(self) -> float:
        if not self.comfy.no_ar():
            self._tentar_abrir_comfy()
            log.info("ComfyUI fora do ar em %s; espero", self.cfg["comfy_url"])
            return self.cfg["espera_comfy_fora_s"]
        status, pedido = self.bot.proximo()
        if status == 204:
            return self.cfg["espera_fila_vazia_s"]
        if status != 200 or not pedido:
            if status in (401, 403):
                log.error("O Solo Bot recusou o token (HTTP %s): confira render_token no config.json", status)
            elif status == 503:
                log.error("O Solo Bot está sem RENDER_TOKEN no .env (HTTP 503)")
            else:
                log.warning("Não consegui buscar pedido (HTTP %s)", status)
            return self.cfg["espera_solo_bot_fora_s"]
        self.processar(pedido)
        return 0

    def _tentar_abrir_comfy(self):
        bat = self.cfg.get("comfy_iniciar")
        if not bat or self._abri_comfy or not Path(bat).exists():
            return
        self._abri_comfy = True
        log.info("Abrindo o ComfyUI: %s", bat)
        try:
            # Console próprio para o ComfyUI (sem o "start" do cmd, que lê o 1º argumento entre aspas como título).
            subprocess.Popen(comando_comfy(bat), cwd=str(Path(bat).parent),
                             creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0))
        except OSError:
            log.exception("Não consegui abrir o ComfyUI")

    def processar(self, pedido: dict):
        pid = pedido["id"]
        titulo = pedido.get("titulo") or "sem título"
        log.info("Pedido #%s (%s/%s): %s — tentativa %s", pid, pedido.get("comando", "modelo"), pedido.get("workflow"),
                 titulo, pedido.get("tentativa"))
        inicio = self.relogio()
        try:
            wf = Workflow(Path(self.cfg["pasta_workflows"]) / pedido["workflow"])
            valores = {"positivo": pedido.get("positivo"), "negativo": pedido.get("negativo"),
                       "duracao": pedido.get("duracao")}
            estender = pedido.get("comando") in ("estender", "continuar", "entrada", "corte")   # continuam o vídeo base
            corte = pedido.get("comando") == "corte"    # câmera nova: o trecho parte do quadro do ângulo novo (ref2)
            video_anterior = foto_base = None
            if estender:                     # o vídeo base vai inteiro; o último quadro dele é a imagem inicial
                # a cópia local tem a qualidade cheia; a do servidor pode ter sido comprimida para caber na entrega
                video_anterior = self._video_local(pedido.get("base_id"))
                semente = self._quadro_local(pedido.get("base_id")) if video_anterior else None
                video_anterior = video_anterior or self._baixar_base(pid)
                if video_anterior[4:8] != b"ftyp":
                    raise ErroComfy("a base do /estender não é um vídeo .mp4")
                import video_util
                if corte:
                    st, semente = self.bot.baixar_ref(pid, 2)
                    if st != 200 or not semente:
                        raise ErroComfy(f"não consegui baixar o quadro da câmera nova (HTTP {st})")
                # o PNG que o workflow salvou (sem a compressão do mp4); sem ele, o quadro tirado do mp4
                semente = semente or video_util.ultimo_quadro(video_anterior)
                valores["imagem"] = self.comfy.enviar_imagem(semente, f"ultimo_{pid}.png")
            elif wf.precisa_de_base():
                foto_base = self._baixar_base(pid)
                valores["imagem"] = self._enviar_base(pid, foto_base)
            # continuação em latente: o trecho novo salva o próprio latente; o /estender continua do latente do base
            com_latente = False
            salvar, carregar = wf.campo_do_tipo("latente_salvar"), wf.campo_do_tipo("latente_carregar")
            if salvar:
                valores[salvar] = pid
            if carregar:
                # no corte a imagem muda de ângulo: o latente do trecho anterior não serve
                indice = self._latente_de(pedido.get("base_id"), pedido.get("workflow"), wf) if estender and not corte else 0
                valores[carregar] = indice
                com_latente = bool(indice)
                if com_latente:
                    log.info("Pedido #%s: continua do latente do pedido #%s (sem recodificar a imagem)", pid, indice)
            if "imagem" in valores:          # ref1, ref2...: sem a referência n, vai a própria imagem inicial
                vindas = int(pedido.get("refs") or 0)
                for n, campo in enumerate(wf.referencias(), 1):
                    valores[campo] = self._enviar_ref(pid, n) if n <= vindas else valores["imagem"]
            pronto, usados = wf.montar(valores)
            prompt_id = self.comfy.enfileirar(pronto)
            estimado = float(wf.manifesto.get("tempo_estimado_s") or 120)
            ultimo = [0.0]

            def ao_progredir(gasto):
                if gasto - ultimo[0] >= self.cfg["aviso_progresso_s"]:
                    ultimo[0] = gasto
                    st, _ = self.bot.progresso(pid, min(95, int(gasto / estimado * 100)))
                    if st == 409:
                        log.warning("Pedido #%s foi cancelado no Solo Bot; interrompo o ComfyUI", pid)
                        self.comfy.interromper()
                        raise ErroAgente("cancelado")

            limite = float(wf.manifesto.get("limite_s") or self.cfg["limite_geracao_s"])
            hist = self.comfy.esperar(prompt_id, limite, ao_progredir, relogio=self.relogio, dormir=self.dormir)
            original = self.comfy.baixar(wf.arquivo_de_saida(hist))
            if estender:
                import video_util
                repete = not com_latente or (wf.manifesto.get("latente") or {}).get("repete_primeiro_quadro", True)
                if corte:                    # corte: o 1º quadro é o ângulo novo, nada se repete nem se "emenda" a cor
                    original = video_util.emendar(video_anterior, original, repete_primeiro=False, corrigir_cor=False)
                else:
                    original = video_util.emendar(video_anterior, original, repete_primeiro=repete)   # já acerta a cor
            elif wf.tipo_saida == "video" and foto_base:
                original = self._acertar_cor(pid, original, foto_base)
            quadro = ultimo_png = None
            if wf.tipo_saida == "video":
                ultimo_png = self._ultimo_png(pid, wf, hist, original)
                midia, mime = video_para_envio(original), "video/mp4"
                quadro = self._quadro_final(pid, original)
            else:
                midia, mime = para_envio(original, wf.manifesto.get("envio") or {})
        except ErroAgente:
            return
        except ErroComfy as e:
            log.error("Pedido #%s falhou: %s", pid, e)
            self.bot.falhar(pid, str(e))
            return
        except Exception as e:  # noqa: BLE001 — o laço nunca morre por causa de um pedido
            log.exception("Pedido #%s: erro inesperado", pid)
            self.bot.falhar(pid, f"erro inesperado no agente: {type(e).__name__}: {e}")
            return
        segundos = round(self.relogio() - inicio, 1)
        if salvar:
            usados["latente"] = pid                  # o próximo /estender sabe que pode continuar daqui
        self._guardar(pid, pedido, original, usados, segundos, ultimo_png)
        if salvar:
            self._limpar_latentes(wf)
        self._enviar(pid, midia, mime, usados.get("seed"), segundos, quadro)

    def _latente_de(self, base_id, workflow: str, wf=None) -> int:
        """O pedido base salvou um latente (cópia local diz) com o mesmo workflow? Então devolve o número dele, senão 0.
        Workflow diferente, vídeo enviado pelo usuário, cópia apagada ou arquivo do latente sumido da pasta do ComfyUI
        (quando `pasta_saida_comfy` e o "arquivo" do manifesto estão configurados): 0, e o trecho nasce do último quadro."""
        if not base_id:
            return 0
        modelo = ((wf.manifesto.get("latente") or {}).get("arquivo") if wf else None)
        if modelo and self.cfg.get("pasta_saida_comfy"):
            if not (Path(self.cfg["pasta_saida_comfy"]) / modelo.format(int(base_id))).exists():
                log.info("O latente do pedido #%s não está mais na pasta do ComfyUI; continuo pelo último quadro", base_id)
                return 0
        try:
            for meta in sorted(Path(self.cfg["pasta_resultados"]).glob(f"*/render_{int(base_id)}.json")):
                dados = json.loads(meta.read_text(encoding="utf-8"))
                if dados.get("workflow") == workflow and int((dados.get("valores") or {}).get("latente") or 0) == int(base_id):
                    return int(base_id)
        except (OSError, ValueError, TypeError):
            log.warning("Não consegui ler a cópia local do pedido #%s", base_id, exc_info=True)
        return 0

    def _limpar_latentes(self, wf) -> int:
        """Apaga da pasta do ComfyUI os latentes mais antigos, deixando os `latentes_manter` mais novos (por data).
        Só com `pasta_saida_comfy` e o "arquivo" do manifesto. Um /estender de vídeo cujo latente saiu continua pelo
        último quadro (ver _latente_de). Devolve quantos apagou."""
        modelo = (wf.manifesto.get("latente") or {}).get("arquivo")
        manter = int(self.cfg.get("latentes_manter") or 0)
        if not (modelo and self.cfg.get("pasta_saida_comfy") and manter > 0):
            return 0
        caminho = Path(self.cfg["pasta_saida_comfy"]) / re.sub(r"\{[^}]*\}", "*", modelo)
        try:
            arquivos = sorted(caminho.parent.glob(caminho.name), key=lambda f: f.stat().st_mtime, reverse=True)
            for velho in arquivos[manter:]:
                velho.unlink()
        except OSError:
            log.warning("Não consegui limpar os latentes antigos em %s", caminho.parent, exc_info=True)
            return 0
        apagados = max(0, len(arquivos) - manter)
        if apagados:
            log.info("Apaguei %s latente(s) antigo(s); ficam os %s mais novos", apagados, manter)
        return apagados

    def _ultimo_png(self, pid, wf, hist, video: bytes):
        """O PNG do último quadro que o workflow salvou, com as cores do vídeo final. None se não veio ou não deu."""
        try:
            item = wf.arquivo_ultimo_quadro(hist)
            if not item:
                return None
            import video_util
            return video_util.alinhar_quadro(self.comfy.baixar(item), video)
        except Exception:  # noqa: BLE001 — sem o PNG, o trecho seguinte tira o quadro do mp4
            log.warning("Pedido #%s: não consegui guardar o PNG do último quadro", pid, exc_info=True)
            return None

    @staticmethod
    def _quadro_final(pid, video: bytes):
        """O último quadro do vídeo em JPEG (base64), para a IA do /continuar ver onde o vídeo parou. None se não der."""
        try:
            import video_util
            from PIL import Image
            with Image.open(io.BytesIO(video_util.ultimo_quadro(video))) as img:
                img = img.convert("RGB")
                img.thumbnail((1024, 1024))
                saida = io.BytesIO()
                img.save(saida, "JPEG", quality=88)
            return base64.b64encode(saida.getvalue()).decode("ascii")
        except Exception:  # noqa: BLE001 — sem o quadro, o /continuar escreve só pela história
            log.warning("Pedido #%s: não consegui tirar o último quadro do vídeo", pid, exc_info=True)
            return None

    def _baixar_base(self, pid: int) -> bytes:
        st, conteudo = self.bot.baixar_base(pid)
        if st != 200 or not conteudo:
            raise ErroComfy(f"não consegui baixar a base do Solo Bot (HTTP {st})")
        return conteudo

    @staticmethod
    def _acertar_cor(pid, video: bytes, foto: bytes) -> bytes:
        """/animafoto: o vídeo com as cores da foto base (o modelo de vídeo escurece um pouco a partida)."""
        try:
            import video_util
            return video_util.corrigir_cor(video, foto)
        except Exception:  # noqa: BLE001 — sem a correção, vai o vídeo como veio
            log.warning("Pedido #%s: não consegui acertar a cor do vídeo", pid, exc_info=True)
            return video

    def _enviar_ref(self, pid: int, n: int) -> str:
        st, conteudo = self.bot.baixar_ref(pid, n)
        if st != 200 or not conteudo:
            raise ErroComfy(f"não consegui baixar a referência {n} do Solo Bot (HTTP {st})")
        ext = ".png" if conteudo[:8] == b"\x89PNG\r\n\x1a\n" else ".webp" if conteudo[8:12] == b"WEBP" else ".jpg"
        return self.comfy.enviar_imagem(conteudo, f"ref{n}_{pid}{ext}")

    def _enviar_base(self, pid: int, conteudo: bytes = None) -> str:
        """Sobe a foto base para o ComfyUI (baixa do Solo Bot se não veio). Devolve o nome para o nó Load Image."""
        conteudo = conteudo if conteudo is not None else self._baixar_base(pid)
        ext = ".png" if conteudo[:8] == b"\x89PNG\r\n\x1a\n" else ".webp" if conteudo[8:12] == b"WEBP" else ".jpg"
        return self.comfy.enviar_imagem(conteudo, f"base_{pid}{ext}")

    def _copia_local(self, pid):
        """O caminho da cópia local mais recente do vídeo do pedido `pid` (resultados/<dia>/render_<id>.mp4), ou None."""
        if not pid:
            return None
        try:
            achados = sorted(Path(self.cfg["pasta_resultados"]).glob(f"*/render_{int(pid)}.mp4"))
        except (OSError, ValueError):
            return None
        return achados[-1] if achados else None

    def _video_local(self, pid):
        """O vídeo que este PC gerou para o pedido `pid` (cópia de resultados/), ou None."""
        try:
            caminho = self._copia_local(pid)
            if caminho:
                conteudo = caminho.read_bytes()
                if conteudo[4:8] == b"ftyp":
                    log.info("Pedido base #%s: usando a cópia local em qualidade cheia", pid)
                    return conteudo
        except OSError:
            log.warning("Não consegui ler a cópia local do pedido #%s", pid, exc_info=True)
        return None

    def _quadro_local(self, pid):
        """O PNG do último quadro guardado ao lado da cópia local (render_<id>_ultimo.png), ou None."""
        try:
            caminho = self._copia_local(pid)
            png = caminho.with_name(f"render_{int(pid)}_ultimo.png") if caminho else None
            if png and png.is_file():
                conteudo = png.read_bytes()
                if conteudo[:8] == b"\x89PNG\r\n\x1a\n":
                    log.info("Pedido base #%s: o trecho novo parte do PNG do último quadro", pid)
                    return conteudo
        except OSError:
            log.warning("Não consegui ler o PNG do último quadro do pedido #%s", pid, exc_info=True)
        return None

    def _guardar(self, pid, pedido, original: bytes, usados: dict, segundos: float, ultimo_png: bytes = None):
        """Cópia local por dia: a foto original e um .json com o que foi usado (num vídeo, também o PNG do último
        quadro, que vira a imagem inicial do trecho seguinte)."""
        try:
            pasta = Path(self.cfg["pasta_resultados"]) / datetime.now().strftime("%Y-%m-%d")
            pasta.mkdir(parents=True, exist_ok=True)
            base = pasta / f"render_{pid}"
            ext = (".mp4" if original[4:8] == b"ftyp" else ".png" if original[:8] == b"\x89PNG\r\n\x1a\n" else ".jpg")
            base.with_suffix(ext).write_bytes(original)
            png = base.with_name(f"render_{pid}_ultimo.png")
            if ultimo_png:
                png.write_bytes(ultimo_png)
            elif png.exists():
                png.unlink()                 # de uma tentativa anterior: não vale para este vídeo
            meta = {"pedido": pid, "workflow": pedido.get("workflow"), "titulo": pedido.get("titulo"),
                    "prompt_id": pedido.get("prompt_id"), "valores": usados, "segundos": segundos,
                    "gerado_em": datetime.now().isoformat(timespec="seconds")}
            base.with_suffix(".json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        except OSError:
            log.exception("Pedido #%s: não consegui guardar a cópia local", pid)

    def _enviar(self, pid, foto: bytes, mime: str, seed, segundos, quadro=None):
        b64 = base64.b64encode(foto).decode("ascii")
        ultimo = None
        for tentativa in range(1, int(self.cfg["envio_tentativas"]) + 1):
            st, corpo = self.bot.concluir(pid, b64, mime, seed, segundos, **({"quadro_final": quadro} if quadro else {}))
            if st == 200:
                log.info("Pedido #%s pronto em %.0f s (%d KB enviados)", pid, segundos, len(foto) // 1024)
                return True
            detalhe = (corpo or {}).get("detail") if isinstance(corpo, dict) else None
            if st in (409, 422):                # cancelado no meio, ou imagem recusada: não adianta repetir
                log.error("Pedido #%s: o Solo Bot recusou a foto (HTTP %s): %s", pid, st, detalhe)
                if st == 422:
                    self.bot.falhar(pid, f"o Solo Bot recusou a imagem gerada: {detalhe}")
                return False
            ultimo = f"HTTP {st}: {detalhe}" if st else "Solo Bot fora do alcance"
            log.warning("Pedido #%s: envio %d falhou (%s); tento de novo", pid, tentativa, ultimo)
            if tentativa < int(self.cfg["envio_tentativas"]):
                self.dormir(self.cfg["envio_espera_s"])
        self.bot.falhar(pid, f"não consegui entregar a foto depois de {self.cfg['envio_tentativas']} tentativas ({ultimo}); "
                             "a cópia ficou no PC")
        return False

    def rodar(self):
        log.info("Solo Render no ar: %s · ComfyUI %s", self.cfg["solo_bot_url"], self.cfg["comfy_url"])
        while True:
            try:
                espera = self.uma_volta()
            except Exception:  # noqa: BLE001
                log.exception("Erro no laço; sigo em frente")
                espera = self.cfg["espera_solo_bot_fora_s"]
            if espera:
                self.dormir(espera)


def testar(cfg: dict) -> int:
    """--teste: confere tudo e diz o que falta, sem pegar pedido."""
    ok = True
    st, corpo = SoloBot(cfg["solo_bot_url"], cfg["render_token"]).saude()
    if st == 200:
        print(f"✔ Solo Bot ok ({cfg['solo_bot_url']}) · pendentes: {corpo.get('pendentes')}")
    else:
        ok = False
        print(f"✘ Solo Bot: HTTP {st} — " + {0: "sem conexão", 403: "token errado", 503: "servidor sem RENDER_TOKEN"}.get(st, str(corpo)))
    comfy = Comfy(cfg["comfy_url"])
    if comfy.no_ar():
        print(f"✔ ComfyUI ok ({cfg['comfy_url']}) · VRAM livre: {comfy.vram_livre_gb()} GB")
    else:
        ok = False
        print(f"✘ ComfyUI fora do ar em {cfg['comfy_url']}")
    for pasta in sorted(Path(cfg["pasta_workflows"]).iterdir()) if Path(cfg["pasta_workflows"]).is_dir() else []:
        if pasta.is_dir():
            try:
                Workflow(pasta)
                print(f"✔ workflow {pasta.name}")
            except ErroComfy as e:
                ok = False
                print(f"✘ workflow {pasta.name}: {e}")
    return 0 if ok else 1


def configurar_log():
    PASTA_DADOS.mkdir(parents=True, exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(message)s")
    arquivo = RotatingFileHandler(PASTA_DADOS / "render.log", maxBytes=2_000_000, backupCount=3, encoding="utf-8")
    arquivo.setFormatter(fmt)
    tela = logging.StreamHandler()
    tela.setFormatter(fmt)
    log.setLevel(logging.INFO)
    log.addHandler(arquivo)
    log.addHandler(tela)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Agente Solo Render (ComfyUI do PC → Solo Bot)")
    ap.add_argument("--teste", action="store_true", help="confere configuração e conexões e sai")
    ap.add_argument("--config", default=str(AQUI / "config.json"))
    args = ap.parse_args(argv)
    for fluxo in (sys.stdout, sys.stderr):          # o console do Windows não é UTF-8 por padrão
        try:
            fluxo.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    try:
        cfg = carregar_config(Path(args.config))
    except ErroAgente as e:
        print(f"✘ {e}")
        return 2
    if args.teste:
        return testar(cfg)
    configurar_log()
    try:
        Agente(cfg).rodar()
    except KeyboardInterrupt:
        log.info("Solo Render parado")
    return 0


if __name__ == "__main__":
    sys.exit(main())
