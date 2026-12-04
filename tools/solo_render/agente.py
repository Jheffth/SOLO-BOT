# -*- coding: utf-8 -*-
"""Agente Solo Render: busca os pedidos de foto no Solo Bot, roda o ComfyUI deste PC e devolve a foto.

    python agente.py            (laço sem fim; Ctrl+C para parar)
    python agente.py --teste    (confere config, Solo Bot e ComfyUI e sai)

Só faz conexões de SAÍDA: para o Solo Bot (HTTPS) e para o ComfyUI local (127.0.0.1).
Use o Python do venv do ComfyUI (já tem o Pillow). Plano e contrato: RENDER.md na raiz do repositório.

Executor plugável (`"executor"` no config.json ou SOLO_RENDER_EXECUTOR):
  comfy_local — o ComfyUI deste PC (padrão); pega os pedidos com destino "local".
  modal       — a GPU da nuvem (executor_modal.py + nuvem/); pega os pedidos com destino "nuvem". É o que roda na VPS.
Todo o resto (manifesto, emenda, âncora de cor, latente, PNG do último quadro) é igual nos dois.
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

import progresso_comfy  # noqa: E402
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
    "aviso_progresso_real_s": 5,             # com o progresso real do ComfyUI (pedaço e passo), avisa quando ele muda
    "envio_tentativas": 5,
    "envio_espera_s": 30,
    "executor": "comfy_local",               # comfy_local (o ComfyUI deste PC) | modal (a GPU da nuvem)
    "nuvem_url": "",                         # executor modal: o endereço do endpoint (nuvem/app.py)
    "nuvem_chave": "",                       # executor modal: a chave do Secret solo-render-nuvem (nunca vai ao git)
    "nuvem_arranque_s": 900,                 # executor modal: folga para a GPU ligar e o ComfyUI subir
    "nuvem_url_2": "",                       # executor modal: a conta reserva da Modal (vazio = só a principal, como antes)
    "nuvem_chave_2": "",
    "nuvem_ordem": "principal,reserva",      # com a reserva: a ordem em que as contas são usadas
    "nuvem_teto_usd": 28,                    # com a reserva: gasto estimado por conta e por mês que a deixa "esgotada"
    "latente_enviar": True,                  # manda o latente de cada trecho ao Solo Bot (corrente que mistura PC e nuvem)
    "resultados_dias": 0,                    # apaga as cópias de resultados mais velhas que N dias (0 = guarda tudo, como no PC)
}
EXECUTORES = ("comfy_local", "modal")
# Variáveis de ambiente que valem mais que o config.json (na VPS o agente roda sem arquivo de configuração).
DO_AMBIENTE = {"SOLO_RENDER_EXECUTOR": "executor", "SOLO_RENDER_NUVEM_URL": "nuvem_url",
               "SOLO_RENDER_NUVEM_CHAVE": "nuvem_chave", "SOLO_RENDER_SOLO_BOT_URL": "solo_bot_url",
               "SOLO_RENDER_RESULTADOS": "pasta_resultados", "SOLO_RENDER_RESULTADOS_DIAS": "resultados_dias",
               "SOLO_RENDER_NUVEM_URL_2": "nuvem_url_2", "SOLO_RENDER_NUVEM_CHAVE_2": "nuvem_chave_2",
               "SOLO_RENDER_NUVEM_ORDEM": "nuvem_ordem", "SOLO_RENDER_NUVEM_TETO_USD": "nuvem_teto_usd"}


CAMPOS_DO_PROGRESSO = ("etapa", "pedaco", "pedacos", "passo", "passos", "decorrido_s", "restante_s", "sem_sinal_s")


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
    for variavel, chave in DO_AMBIENTE.items():
        if os.getenv(variavel):
            cfg[chave] = os.getenv(variavel)
    cfg["executor"] = str(cfg.get("executor") or "comfy_local").strip().lower()
    if cfg["executor"] not in EXECUTORES:
        raise ErroAgente(f"executor desconhecido: {cfg['executor']} (use comfy_local ou modal)")
    if cfg["executor"] == "modal" and not (cfg.get("nuvem_url") and cfg.get("nuvem_chave")):
        raise ErroAgente("O executor modal precisa de nuvem_url e nuvem_chave (config.json, ou as variáveis "
                         "SOLO_RENDER_NUVEM_URL e SOLO_RENDER_NUVEM_CHAVE).")
    pasta = Path(cfg["pasta_workflows"])
    cfg["pasta_workflows"] = str(pasta if pasta.is_absolute() else AQUI / pasta)
    cfg["render_token"] = os.getenv("SOLO_RENDER_TOKEN") or cfg.get("render_token") or ""
    if not cfg["render_token"]:
        raise ErroAgente("Falta o render_token: copie config.exemplo.json para config.json e cole o RENDER_TOKEN do servidor.")
    cfg["solo_bot_url"] = cfg["solo_bot_url"].rstrip("/")
    return cfg


# ── Solo Bot ────────────────────────────────────────────────────────
class SoloBot:
    def __init__(self, url: str, token: str, timeout: float = 60, destino: str = "local", definitivo: bool = False):
        self.url, self.token, self.timeout = url.rstrip("/"), token, timeout
        self.destino = destino               # que pedidos este agente pega: "local" (ComfyUI do PC) ou "nuvem"
        self.definitivo = definitivo         # nuvem: uma falha não volta para a fila (cada tentativa custa crédito)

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
        return self._pedir("POST", "/proximo", {"destino": self.destino})

    def devolver(self, pid: int):
        """O agente vai parar no meio do pedido: ele volta para a fila agora, sem contar como tentativa."""
        return self._pedir("POST", f"/{pid}/devolver", {})

    def baixar_latente(self, pid: int):
        """(status, bytes|None): o latente do pedido BASE do pedido `pid` (gerado no PC ou na nuvem)."""
        return self._baixar(pid, f"/api/render/{pid}/latente")

    def enviar_latente(self, pid: int, conteudo: bytes):
        """Guarda no Solo Bot o latente do trecho `pid`, para o próximo trecho continuar dele em qualquer executor."""
        req = urllib.request.Request(f"{self.url}/api/render/{pid}/latente", data=conteudo, method="POST",
                                     headers={"X-Render-Token": self.token, "User-Agent": "solo-render/1",
                                              "Content-Type": "application/octet-stream"})
        try:
            with urllib.request.urlopen(req, timeout=max(self.timeout, 120)) as r:
                return r.status, None
        except urllib.error.HTTPError as e:
            return e.code, None
        except (urllib.error.URLError, OSError) as e:
            log.warning("Solo Bot fora do alcance (latente do #%s): %s", pid, e)
            return 0, None

    def progresso(self, pid: int, valor: int, info: dict = None):
        """`info` (opcional): o progresso real, do websocket do ComfyUI (etapa, pedaço, passo, tempos)."""
        corpo = {"progresso": int(valor)}
        for campo in CAMPOS_DO_PROGRESSO:
            if info and info.get(campo) is not None:
                corpo[campo] = info[campo]
        return self._pedir("POST", f"/{pid}/progresso", corpo)

    def concluir(self, pid: int, b64: str, mime: str, seed=None, segundos=None, quadro_final=None):
        corpo = {"base64": b64, "mime": mime, "seed": None if seed is None else str(seed), "segundos": segundos}
        if quadro_final:
            corpo["quadro_final"] = quadro_final
        return self._pedir("POST", f"/{pid}/concluir", corpo)

    def config_nuvem(self):
        """(status, dict): o que o dono decidiu na aba Admin do Camarim: a escolha manual da conta, os tetos e as contas
        marcadas como disponíveis."""
        return self._pedir("GET", "/nuvem/config")

    def sinal(self, comfy: bool = None):
        """Vivo, sem pedir pedido (o PC com o ComfyUI fora do ar): a aba Admin mostra o agente online e o ComfyUI fora."""
        return self._pedir("POST", "/sinal", {"destino": self.destino, "comfy": comfy})

    def contas_nuvem(self, resumo: dict):
        """O gasto estimado do mês de cada conta da Modal e qual está esgotada (o /nuvem do bot mostra isto)."""
        return self._pedir("POST", "/nuvem/contas", resumo)

    def falhar(self, pid: int, erro: str):
        corpo = {"erro": (erro or "erro sem descrição")[:2000]}
        if self.definitivo:
            corpo["definitivo"] = True
        return self._pedir("POST", f"/{pid}/falhar", corpo)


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


# ── O executor: quem roda o workflow ────────────────────────────────
def criar_executor(cfg: dict):
    """O executor escolhido no config: o ComfyUI deste PC ou a GPU da nuvem. Os dois têm o mesmo contrato
    (no_ar, enviar_imagem, enfileirar, esperar, baixar, interromper)."""
    if cfg.get("executor") == "modal":
        # a tarefa só sai da nuvem depois da entrega (ver _anotar). Com a conta reserva configurada, as duas contas e a
        # trava de crédito (contas_nuvem.py); sem ela, o ExecutorModal de sempre.
        import contas_nuvem
        return contas_nuvem.criar(cfg, Path(cfg["pasta_resultados"]).parent)
    return Comfy(cfg["comfy_url"])


# ── O agente ────────────────────────────────────────────────────────
class Agente:
    def __init__(self, cfg: dict, bot: SoloBot = None, comfy: Comfy = None, dormir=time.sleep, relogio=time.monotonic,
                 agora=time.time):
        self.cfg = cfg
        self.na_nuvem = cfg.get("executor") == "modal"
        self.bot = bot or SoloBot(cfg["solo_bot_url"], cfg["render_token"],
                                  destino="nuvem" if self.na_nuvem else "local", definitivo=self.na_nuvem)
        self.comfy = comfy or criar_executor(cfg)
        self.dormir, self.relogio = dormir, relogio
        self._abri_comfy = False
        self._pedido_atual = None            # o pedido em andamento (para o agente da nuvem saber o que fazer ao parar)
        self.agora = agora                   # relógio de parede: o tempo gasto precisa atravessar um reinício
        # O pedido que está na nuvem agora, em disco (na VPS, no volume /dados): sobrevive ao reinício do agente.
        self._estado = Path(cfg["pasta_resultados"]).parent / "em_andamento.json"
        if hasattr(self.comfy, "relatar"):   # duas contas da Modal: o resumo de cada uma vai ao Solo Bot (o /nuvem)
            self.comfy.relatar = getattr(self.bot, "contas_nuvem", None)
        self._ultima_config = None           # quando o agente da nuvem leu a configuração das contas pela última vez

    def _sincronizar_contas(self, agora_mesmo: bool = False) -> None:
        """Duas contas da Modal: lê do Solo Bot a escolha manual, os tetos e as contas marcadas como disponíveis (aba
        Admin do Camarim, /nuvem). Antes de cada pedido novo e, parado, a cada minuto. Só fala com o Solo Bot."""
        aplicar, ler = getattr(self.comfy, "aplicar", None), getattr(self.bot, "config_nuvem", None)
        if not (aplicar and ler):
            return
        if not agora_mesmo and self._ultima_config is not None and self.relogio() - self._ultima_config < 60:
            return
        self._ultima_config = self.relogio()
        try:
            st, cfg = ler()
            if st == 200 and isinstance(cfg, dict) and aplicar(cfg):
                self.comfy.informar()
        except Exception:  # noqa: BLE001 — sem a configuração, vale a última lida (ou a automática)
            log.warning("Não consegui ler a configuração das contas da nuvem", exc_info=True)

    # ── Retomada: o agente da nuvem reinicia sem perder o pedido que está na GPU ──
    def _anotar(self, pedido: dict, tarefa: str, usados: dict, estimado: float) -> None:
        """Guarda em disco o pedido que acabou de ir para a nuvem. Um deploy na VPS recria o contêiner do agente; o
        arranque seguinte lê isto e volta a esperar a MESMA tarefa (`retomar_pendente`), em vez de cancelá-la e pagar
        outra geração do zero (foi o que custou 18 min de GPU no pedido #349, em 03/12/2026)."""
        if not self.na_nuvem:
            return
        try:
            self._estado.parent.mkdir(parents=True, exist_ok=True)
            parcial = self._estado.with_suffix(".parcial")
            parcial.write_text(json.dumps({"pedido": pedido, "tarefa": tarefa, "usados": usados, "estimado": estimado,
                                           "inicio": self.agora()}, ensure_ascii=False), encoding="utf-8")
            os.replace(parcial, self._estado)
        except (OSError, TypeError, ValueError):
            log.warning("Não consegui anotar o pedido #%s para retomada", pedido.get("id"), exc_info=True)

    def _ler_retomada(self):
        if not (self.na_nuvem and self._estado.exists()):
            return None
        try:
            estado = json.loads(self._estado.read_text(encoding="utf-8"))
            if isinstance(estado, dict) and isinstance(estado.get("pedido"), dict) and estado["pedido"].get("id") and estado.get("tarefa"):
                return estado
        except (OSError, ValueError):
            pass
        log.warning("A anotação de retomada estava ilegível; descarto")
        self._esquecer()
        return None

    def _esquecer(self) -> None:
        try:
            self._estado.unlink()
        except OSError:
            pass

    def _fim_do_pedido(self) -> None:
        """O resultado está no Solo Bot, ou o pedido acabou de vez: some a anotação e a tarefa sai da nuvem."""
        self._esquecer()
        liberar = getattr(self.comfy, "liberar", None)
        if liberar:
            try:
                liberar()
            except Exception:  # noqa: BLE001 — a faxina da nuvem apaga a tarefa em 6 h
                log.warning("Não consegui apagar a tarefa na nuvem", exc_info=True)

    def retomar_pendente(self) -> bool:
        """Há um pedido anotado (o agente foi reiniciado no meio dele, ou o Solo Bot estava fora na hora da entrega):
        volta a esperar a mesma tarefa na nuvem e entrega. True = tratado (entregue, falhou ou descartado); False = o
        Solo Bot não respondeu agora (tenta de novo na próxima volta; a tarefa segue guardada na nuvem)."""
        estado = self._ler_retomada()
        if not estado:
            return False
        pedido, tarefa = estado["pedido"], estado["tarefa"]
        pid = pedido["id"]
        gasto = max(0.0, self.agora() - float(estado.get("inicio") or self.agora()))
        st, _ = self.bot.progresso(pid, min(95, int(gasto / float(estado.get("estimado") or 120) * 100)))
        if st in (404, 409):                 # cancelado, concluído ou devolvido enquanto o agente esteve fora
            log.info("Pedido #%s não está mais rodando no Solo Bot (HTTP %s): descarto a tarefa da nuvem", pid, st)
            self.comfy.retomar(tarefa)
            self.comfy.interromper()
            self._esquecer()
            return True
        if st != 200:
            log.warning("Pedido #%s a retomar, mas o Solo Bot não respondeu (HTTP %s); a tarefa segue na nuvem", pid, st)
            return False
        log.info("Retomo o pedido #%s: a tarefa %s seguiu na nuvem enquanto o agente esteve fora (%d s)", pid, tarefa, gasto)
        self._pedido_atual = pid
        self.processar(pedido, retomada=estado)
        self._pedido_atual = None
        return True

    def ao_parar(self) -> bool:
        """O agente foi encerrado (deploy na VPS, docker stop) no meio de um pedido da nuvem. Se a tarefa já está na
        Modal, ela SEGUE rodando: o pedido está anotado em disco e o próximo arranque o retoma (`retomar_pendente`).
        Se ainda estava preparando (nada foi para a nuvem), devolve o pedido à fila agora; sem resposta do Solo Bot,
        ele volta sozinho quando a reserva vencer. No PC não faz nada: o ComfyUI termina. True = devolvido à fila."""
        pid = self._pedido_atual
        if not (self.na_nuvem and pid):
            return False
        if self._estado.exists():
            log.info("Agente encerrado no meio do pedido #%s: a tarefa segue na nuvem e eu a retomo ao voltar", pid)
            return False
        log.info("Agente encerrado preparando o pedido #%s (nada foi para a nuvem): devolvo à fila", pid)
        try:
            devolver = getattr(self.bot, "devolver", None)
            st = devolver(pid)[0] if devolver else 0
        except Exception:  # noqa: BLE001
            st = 0
        if st != 200:
            log.warning("Pedido #%s: o Solo Bot não respondeu à devolução (HTTP %s); ele volta quando a reserva vencer", pid, st)
        return st == 200

    # Uma volta do laço: devolve quantos segundos esperar antes da próxima.
    def uma_volta(self) -> float:
        # Na nuvem, o endpoint só é consultado quando há o que fazer: cada consulta acorda o contêiner da fila na Modal,
        # e a checagem a cada volta (10 s) o deixava ligado o dia inteiro (~US$ 0,17/dia por conta, visto no relatório de
        # uso de 03/12/2026). No PC, como sempre: confere o ComfyUI antes (e o abre, se estiver fechado).
        if not self.na_nuvem and not self.comfy.no_ar():
            sinal = getattr(self.bot, "sinal", None)
            if sinal:                        # vivo, com o ComfyUI fora: a aba Admin mostra isso
                sinal(False)
            self._tentar_abrir_comfy()
            log.info("ComfyUI fora do ar em %s; espero", self.cfg["comfy_url"])
            return self.cfg["espera_comfy_fora_s"]
        if self.na_nuvem:
            self._sincronizar_contas()
        if self.na_nuvem and self._estado.exists():      # antes de pegar outro: o que já está pago na nuvem
            if not self.comfy.no_ar():
                log.info("A nuvem não respondeu em %s; espero", self.cfg.get("nuvem_url"))
                return self.cfg["espera_comfy_fora_s"]
            if self.retomar_pendente():
                return 0
            if self._estado.exists():                    # o Solo Bot não respondeu: espera e tenta de novo
                return self.cfg["espera_solo_bot_fora_s"]
            # a anotação estava ilegível e foi descartada: segue para a fila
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
        if self.na_nuvem:                    # a escolha manual de conta vale a partir deste pedido
            self._sincronizar_contas(agora_mesmo=True)
        if self.na_nuvem and not self.comfy.no_ar():     # a nuvem está fora: o pedido volta à fila sem contar tentativa
            log.info("A nuvem não respondeu em %s; devolvo o pedido #%s e espero", self.cfg.get("nuvem_url"), pedido.get("id"))
            devolver = getattr(self.bot, "devolver", None)
            if devolver:
                devolver(pedido.get("id"))
            return self.cfg["espera_comfy_fora_s"]
        self._pedido_atual = pedido.get("id")
        self.processar(pedido)
        self._pedido_atual = None            # só chega aqui se o pedido terminou (pronto ou com erro avisado)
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

    def processar(self, pedido: dict, retomada: dict = None):
        """`retomada` (só na nuvem): o pedido já tem uma tarefa na Modal, de antes de o agente reiniciar. A preparação
        é refeita (a base, as referências), mas nada é enviado de novo: volta-se a esperar a mesma tarefa."""
        pid = pedido["id"]
        titulo = pedido.get("titulo") or "sem título"
        log.info("Pedido #%s (%s/%s): %s — tentativa %s", pid, pedido.get("comando", "modelo"), pedido.get("workflow"),
                 titulo, pedido.get("tentativa"))
        inicio = self.relogio()
        ja_gasto = max(0.0, self.agora() - float(retomada.get("inicio") or self.agora())) if retomada else 0.0
        self._video_ref = None               # o vídeo de referência do pedido (a conta dos pedaços parte dele)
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
            elif wf.campo_do_tipo("video_base"):     # o vídeo base inteiro entra no workflow (a Versão HD)
                video_base = self._video_local(pedido.get("base_id")) or self._baixar_base(pid)
                if video_base[4:8] != b"ftyp":
                    raise ErroComfy("a base deste pedido não é um vídeo .mp4")
                valores[wf.campo_do_tipo("video_base")] = self.comfy.enviar_imagem(video_base, f"base_{pid}.mp4")
            # continuação em latente: o trecho novo salva o próprio latente; o /estender continua do latente do base
            com_latente = False
            salvar, carregar = wf.campo_do_tipo("latente_salvar"), wf.campo_do_tipo("latente_carregar")
            if salvar:
                valores[salvar] = pid
            if carregar:
                # no corte a imagem muda de ângulo: o latente do trecho anterior não serve
                indice = (self._latente_de(pedido.get("base_id"), pedido.get("workflow"), wf, pedido)
                          if estender and not corte else 0)
                valores[carregar] = indice
                com_latente = bool(indice)
                if com_latente:
                    log.info("Pedido #%s: continua do latente do pedido #%s (sem recodificar a imagem)", pid, indice)
            if "imagem" in valores:          # ref1, ref2...: sem a referência n, vai a própria imagem inicial
                vindas = int(pedido.get("refs") or 0)
                for n, campo in enumerate(wf.referencias(), 1):
                    if n <= vindas:
                        valores[campo] = self._enviar_ref(pid, n)
                    elif wf.campos[campo].get("tipo") == "video_entrada":
                        raise ErroComfy("o pedido veio sem o vídeo de referência")
                    elif wf.campos[campo].get("se_faltar"):
                        continue             # o manifesto manda tirar a entrada do grafo (Workflow._tirar), não repetir a base
                    else:
                        valores[campo] = valores["imagem"]
            self._opcoes_do_pedido(wf, pedido, valores)
            pronto, usados = wf.montar(valores)
            limite = float(wf.manifesto.get("limite_s") or self.cfg["limite_geracao_s"])
            if hasattr(self.comfy, "limite_s"):      # a nuvem interrompe o ComfyUI de lá no mesmo prazo
                self.comfy.limite_s = limite
            estimado = float(wf.manifesto.get("tempo_estimado_s") or 120)
            if retomada:
                usados = retomada.get("usados") or usados        # a seed que a tarefa da nuvem usou de verdade
                prompt_id = self.comfy.retomar(retomada["tarefa"])
            else:
                prompt_id = self.comfy.enfileirar(pronto)
                self._anotar(pedido, prompt_id, usados, estimado)
            if hasattr(self.comfy, "ao_trocar"):     # duas contas: o pedido mudou de conta (crédito) no meio da espera
                self.comfy.ao_trocar = lambda nova: self._anotar(pedido, nova, usados, estimado)
            ultimo = [0.0, None]             # quando foi o último aviso e o que ele dizia (etapa, pedaço, passo)
            pedacos = self._pedacos(wf, pedido, usados)

            def ao_progredir(gasto):
                # o que o ComfyUI contou pelo websocket (PC) ou o que a nuvem devolveu na consulta; None = sem notícia
                info = progresso_comfy.completar(getattr(self.comfy, "ultimo_progresso", None), pedacos)
                real = bool(info and info.get("fracao") is not None)
                chave = (info["etapa"], info["pedaco"], info["passo"]) if real else None
                espera = self.cfg["aviso_progresso_real_s"] if real and chave != ultimo[1] else self.cfg["aviso_progresso_s"]
                if gasto - ultimo[0] < espera:
                    return
                ultimo[0], ultimo[1] = gasto, chave
                if real:
                    info["decorrido_s"] = int(gasto + ja_gasto)
                    st, _ = self.bot.progresso(pid, max(1, min(99, int(info["fracao"] * 100))), info)
                else:                        # sem progresso real: a estimativa pelo tempo, como sempre foi
                    st, _ = self.bot.progresso(pid, min(95, int((gasto + ja_gasto) / estimado * 100)))
                if st == 409:
                    log.warning("Pedido #%s foi cancelado no Solo Bot; interrompo o ComfyUI", pid)
                    self.comfy.interromper()
                    raise ErroAgente("cancelado")

            hist = self.comfy.esperar(prompt_id, limite, ao_progredir, relogio=self.relogio, dormir=self.dormir)
            original = self.comfy.baixar(wf.arquivo_de_saida(hist))
            if salvar:                       # o latente deste trecho vai ao Solo Bot: o próximo pode rodar em outro executor
                self._enviar_latente(pid, wf)
            if estender:
                import video_util
                self._etapa(pid, "emendando", 96, inicio, ja_gasto)
                repete = not com_latente or (wf.manifesto.get("latente") or {}).get("repete_primeiro_quadro", True)
                if corte:                    # corte: o 1º quadro é o ângulo novo, nada se repete nem se "emenda" a cor
                    original = video_util.emendar(video_anterior, original, repete_primeiro=False, corrigir_cor=False)
                else:
                    original = video_util.emendar(video_anterior, original, repete_primeiro=repete)   # já acerta a cor
            elif wf.tipo_saida == "video" and foto_base and wf.manifesto.get("acertar_cor", True):
                original = self._acertar_cor(pid, original, foto_base)
            quadro = ultimo_png = None
            if wf.tipo_saida == "video":
                ultimo_png = self._ultimo_png(pid, wf, hist, original)
                midia, mime = video_para_envio(original), "video/mp4"
                quadro = self._quadro_final(pid, original)
            else:
                midia, mime = para_envio(original, wf.manifesto.get("envio") or {})
        except ErroAgente:
            self._esquecer()                 # cancelado no Solo Bot: a tarefa já saiu da nuvem
            return
        except ErroComfy as e:
            log.error("Pedido #%s falhou: %s", pid, e)
            self.bot.falhar(pid, str(e))
            self._fim_do_pedido()
            return
        except Exception as e:  # noqa: BLE001 — o laço nunca morre por causa de um pedido
            log.exception("Pedido #%s: erro inesperado", pid)
            self.bot.falhar(pid, f"erro inesperado no agente: {type(e).__name__}: {e}")
            self._fim_do_pedido()
            return
        segundos = round(self.relogio() - inicio + ja_gasto, 1)
        if salvar:
            usados["latente"] = pid                  # o próximo /estender sabe que pode continuar daqui
        self._guardar(pid, pedido, original, usados, segundos, ultimo_png)
        if salvar:
            self._limpar_latentes(wf)
        self._etapa(pid, "enviando", 98, inicio, ja_gasto)
        if self._enviar(pid, midia, mime, usados.get("seed"), segundos, quadro) is None:
            return                           # nuvem: o Solo Bot não respondeu; a anotação fica e a entrega é refeita
        self._fim_do_pedido()

    def _latente_de(self, base_id, workflow: str, wf=None, pedido: dict = None) -> int:
        """O número do pedido base, se o latente dele pode continuar o vídeo; senão 0 (o trecho nasce do último quadro).
        No PC, vale primeiro o latente que já está na pasta do ComfyUI (`_latente_local`). Se não houver (o trecho
        anterior rodou em outro executor, ou este é o da nuvem), busca o latente guardado no Solo Bot e o entrega ao
        executor: a corrente pode misturar PC e nuvem."""
        if not base_id:
            return 0
        if not self.na_nuvem:
            local = self._latente_local(base_id, workflow, wf)
            if local:
                return local
        return self._latente_do_servidor(base_id, workflow, wf, pedido or {})

    @staticmethod
    def _mesmo_latente(do_base, workflow: str, wf=None) -> bool:
        """O latente do trecho base serve a este workflow? Só o do MESMO workflow, ou o de um que o manifesto declara
        em `latente.aceita_de` (mesmo modelo e mesma resolução: o trecho do corte e a continuação dele). Um latente de
        outro modelo ou de outra resolução (PC × nuvem) nunca serve: o trecho nasce do último quadro em PNG."""
        if not do_base or not workflow:
            return False
        aceitos = ((wf.manifesto.get("latente") or {}).get("aceita_de") or []) if wf else []
        return do_base == workflow or do_base in aceitos

    def _latente_do_servidor(self, base_id, workflow: str, wf, pedido: dict) -> int:
        modelo = ((wf.manifesto.get("latente") or {}).get("arquivo") if wf else None)
        baixar = getattr(self.bot, "baixar_latente", None)
        if not (modelo and baixar and pedido.get("base_latente")
                and self._mesmo_latente(pedido.get("base_workflow"), workflow, wf)):
            return 0
        try:
            st, dados = baixar(pedido["id"])
            if st != 200 or not dados:
                log.info("O Solo Bot não tem o latente do pedido #%s (HTTP %s); continuo pelo último quadro", base_id, st)
                return 0
            if not self._por_arquivo("output/" + modelo.format(int(base_id)), dados):
                log.info("Sem `pasta_saida_comfy` no config, não dá para pôr o latente do #%s no ComfyUI; "
                         "continuo pelo último quadro", base_id)
                return 0
        except Exception:  # noqa: BLE001 — sem o latente, o trecho nasce do último quadro
            log.warning("Não consegui trazer o latente do pedido #%s", base_id, exc_info=True)
            return 0
        log.info("Latente do pedido #%s trazido do Solo Bot (%d KB)", base_id, len(dados) // 1024)
        return int(base_id)

    def _por_arquivo(self, caminho: str, dados: bytes) -> bool:
        """Põe um arquivo num caminho relativo à pasta do ComfyUI (só output/). Na nuvem, ele viaja com o pedido."""
        por = getattr(self.comfy, "por_arquivo", None)
        if por:
            return bool(por(caminho, dados))
        pasta = self.cfg.get("pasta_saida_comfy")
        if not pasta or not caminho.startswith("output/"):
            return False
        alvo = Path(pasta) / caminho[len("output/"):]
        alvo.parent.mkdir(parents=True, exist_ok=True)
        alvo.write_bytes(dados)
        return True

    def _ler_arquivo(self, caminho: str):
        """Os bytes de um arquivo de saída do ComfyUI pelo caminho relativo (o latente salvo), ou None."""
        ler = getattr(self.comfy, "ler_arquivo", None)
        if ler:
            return ler(caminho)
        pasta = self.cfg.get("pasta_saida_comfy")
        alvo = Path(pasta) / caminho[len("output/"):] if pasta and caminho.startswith("output/") else None
        return alvo.read_bytes() if alvo and alvo.is_file() else None

    def _enviar_latente(self, pid, wf) -> bool:
        """Manda o latente do trecho ao Solo Bot. Nunca derruba o pedido: sem ele, o próximo continua pelo último quadro."""
        modelo = (wf.manifesto.get("latente") or {}).get("arquivo")
        enviar = getattr(self.bot, "enviar_latente", None)
        if not (modelo and enviar and self.cfg.get("latente_enviar", True)):
            return False
        try:
            dados = self._ler_arquivo("output/" + modelo.format(int(pid)))
            if not dados:
                return False
            st, _ = enviar(pid, dados)
            if st != 200:
                log.warning("Pedido #%s: o Solo Bot não guardou o latente (HTTP %s)", pid, st)
            return st == 200
        except Exception:  # noqa: BLE001
            log.warning("Pedido #%s: não consegui mandar o latente ao Solo Bot", pid, exc_info=True)
            return False

    def _latente_local(self, base_id, workflow: str, wf=None) -> int:
        """O pedido base salvou um latente (cópia local diz) com o mesmo workflow? Então devolve o número dele, senão 0.
        Workflow diferente, vídeo enviado pelo usuário, cópia apagada ou arquivo do latente sumido da pasta do ComfyUI
        (quando `pasta_saida_comfy` e o "arquivo" do manifesto estão configurados): 0."""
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
                if (self._mesmo_latente(dados.get("workflow"), workflow, wf)
                        and int((dados.get("valores") or {}).get("latente") or 0) == int(base_id)):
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

    def _opcoes_do_pedido(self, wf, pedido: dict, valores: dict) -> None:
        """O que o Solo Bot decide por pedido (`opcoes`): um campo do manifesto marcado "do_pedido" recebe o valor que
        veio (os quadros presos do trecho anterior), e um campo com "alternativas" troca de texto quando a opção vem
        ligada (a parte de um /continuar que muda de posição solta a pose e a câmera). Registra o plano no log."""
        opcoes = pedido.get("opcoes") if isinstance(pedido.get("opcoes"), dict) else {}
        for cid, campo in wf.campos.items():
            if campo.get("do_pedido") and opcoes.get(cid) not in (None, ""):
                valores[cid] = opcoes[cid]
            for chave, texto in (campo.get("alternativas") or {}).items():
                if opcoes.get(chave) is True:
                    valores[cid] = texto
        plano = pedido.get("plano") if isinstance(pedido.get("plano"), dict) else None
        if plano:
            log.info("Pedido #%s: parte %s de %s (pai #%s) · ação: %s · verificação: %s · regenerações: %s · "
                     "quadros presos: %s · ideia: %s", pedido.get("id"), plano.get("parte"), plano.get("total"),
                     plano.get("pai") or pedido.get("id"), plano.get("acao"),
                     {True: "passou", False: "não passou"}.get(plano.get("verificado"), "não feita"),
                     plano.get("regenerou") or 0, valores.get("contexto") or "padrão do workflow", plano.get("ideia"))

    def _etapa(self, pid: int, etapa: str, valor: int, inicio: float, ja_gasto: float) -> None:
        """Depois da geração (emendar, enviar): diz ao Solo Bot em que etapa o pedido está. Falhar aqui não muda nada."""
        try:
            self.bot.progresso(pid, valor, {"etapa": etapa, "decorrido_s": int(self.relogio() - inicio + ja_gasto),
                                            "sem_sinal_s": 0})
        except Exception:  # noqa: BLE001
            pass

    def _pedacos(self, wf, pedido: dict, usados: dict):
        """Em quantos pedaços o laço do workflow vai gerar este pedido, ou None (workflow sem laço: é um pedaço só).
        O manifesto diz o tamanho do pedaço (bloco "progresso"); os quadros vêm do vídeo de referência, cortado na
        duração pedida."""
        bloco = wf.manifesto.get("progresso")
        if not isinstance(bloco, dict) or not bloco.get("quadros_por_pedaco") or not self._video_ref:
            return None
        try:
            import video_util
            quadros, fps = video_util.quadros_e_fps(self._video_ref)
            duracao = (usados or {}).get("duracao") or pedido.get("duracao")
            if duracao and fps:
                quadros = min(quadros, int(round(float(duracao) * fps)))
            return progresso_comfy.pedacos_do_video(quadros, bloco["quadros_por_pedaco"], bloco.get("sobreposicao") or 0)
        except Exception:  # noqa: BLE001 — sem a conta, o progresso mostra só o pedaço atual
            log.debug("Não consegui contar os pedaços do pedido #%s", pedido.get("id"), exc_info=True)
            return None

    def _enviar_ref(self, pid: int, n: int) -> str:
        st, conteudo = self.bot.baixar_ref(pid, n)
        if st != 200 or not conteudo:
            raise ErroComfy(f"não consegui baixar a referência {n} do Solo Bot (HTTP {st})")
        if conteudo[4:8] == b"ftyp":
            self._video_ref = conteudo
        ext = (".png" if conteudo[:8] == b"\x89PNG\r\n\x1a\n" else ".webp" if conteudo[8:12] == b"WEBP"
               else ".mp4" if conteudo[4:8] == b"ftyp" else ".jpg")          # .mp4: o vídeo de referência (video_entrada)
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
            if isinstance(pedido.get("plano"), dict):      # /continuar: a ideia, a parte, a verificação, os quadros presos
                meta["plano"] = pedido["plano"]
            if self.na_nuvem:                # onde rodou e quanto tempo a nuvem levou para ligar e gerar
                meta["executor"] = "modal"
                meta["nuvem"] = getattr(self.comfy, "ultimos_tempos", None) or {}
            base.with_suffix(".json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        except OSError:
            log.exception("Pedido #%s: não consegui guardar a cópia local", pid)
        self._limpar_resultados()

    def _limpar_resultados(self) -> int:
        """Com `resultados_dias` > 0 (a VPS, de disco pequeno): apaga as pastas de dia mais velhas que isso.
        Um /estender cuja cópia saiu daqui baixa a base do Solo Bot, como já acontece entre o PC e o servidor."""
        try:
            dias = int(self.cfg.get("resultados_dias") or 0)
        except (TypeError, ValueError):
            dias = 0
        if dias <= 0:
            return 0
        limite, apagadas = datetime.now().date(), 0
        try:
            for pasta in Path(self.cfg["pasta_resultados"]).iterdir():
                try:
                    dia = datetime.strptime(pasta.name, "%Y-%m-%d").date()
                except ValueError:
                    continue
                if pasta.is_dir() and (limite - dia).days > dias:
                    shutil.rmtree(pasta, ignore_errors=True)
                    apagadas += 1
        except OSError:
            return 0
        return apagadas

    def _enviar(self, pid, foto: bytes, mime: str, seed, segundos, quadro=None):
        """True = entregue; False = recusado ou falhou de vez (já avisado); None = só na nuvem: o Solo Bot não
        respondeu em nenhuma tentativa (está reiniciando), e o resultado segue guardado na nuvem para a retomada."""
        b64 = base64.b64encode(foto).decode("ascii")
        ultimo, st = None, 0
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
        if self.na_nuvem and self._estado.exists() and (st == 0 or (st >= 500 and st != 502)):
            log.warning("Pedido #%s: o Solo Bot não respondeu à entrega (%s); o resultado fica na nuvem e eu entrego "
                        "quando ele voltar", pid, ultimo)
            return None
        self.bot.falhar(pid, f"não consegui entregar a foto depois de {self.cfg['envio_tentativas']} tentativas ({ultimo}); "
                             "a cópia ficou no PC")
        return False

    def rodar(self):
        log.info("Solo Render no ar: %s · ComfyUI %s", self.cfg["solo_bot_url"], self.cfg["comfy_url"])
        informar = getattr(self.comfy, "informar", None)
        if informar:                         # duas contas da Modal: o /nuvem já mostra o mês ao subir
            log.info("Contas da nuvem na ordem %s, teto de US$ %.2f por conta no mês", ",".join(self.comfy.ordem),
                     self.comfy.teto)
            informar()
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
    if cfg.get("executor") == "modal":
        ex = criar_executor(cfg)
        for nome, conta in (getattr(ex, "contas", None) or {"principal": ex}).items():
            url = conta.url
            if conta.no_ar():
                print(f"✔ Nuvem ok, conta {nome} ({url}): a chave foi aceita (a GPU só liga quando chega pedido)")
            else:
                ok = False
                print(f"✘ A nuvem não respondeu na conta {nome} ({url}): endereço errado, chave errada ou app fora do ar")
    else:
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

    def encerrar(_sinal, _quadro):           # docker stop manda SIGTERM: trata como o Ctrl+C
        raise KeyboardInterrupt
    try:
        import signal
        signal.signal(signal.SIGTERM, encerrar)
    except (ImportError, ValueError, OSError):
        pass
    agente = Agente(cfg)
    try:
        agente.rodar()
    except KeyboardInterrupt:
        agente.ao_parar()
        log.info("Solo Render parado")
    return 0


if __name__ == "__main__":
    sys.exit(main())
