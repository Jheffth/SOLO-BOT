# -*- coding: utf-8 -*-
"""Progresso real de um pedido: o que o ComfyUI já informa pelo websocket, sem gastar GPU a mais.

O ComfyUI avisa pelo /ws qual nó está executando ("executing") e o passo do amostrador ("progress", value/max).
Um workflow com laço (a danca2 gera a dança em pedaços de 81 quadros) roda o amostrador várias vezes: cada volta é
um "pedaço". Este módulo só escuta e conta; quem decide o total de pedaços é o agente (pelo manifesto e pela duração).

Só biblioteca padrão, de propósito: roda no agente do PC (o Python do ComfyUI), no agente da VPS e dentro do contêiner
da Modal. Tudo aqui é "melhor esforço": se o websocket não abrir ou cair, o pedido segue igual, só sem o progresso real.
"""
import base64
import json
import math
import os
import socket
import struct
import threading
import time
import urllib.parse

PESO_INICIO = 0.05            # carregar modelos e preparar as entradas
PESO_FIM = 0.10               # decodificar, emendar e enviar
PESO_GERACAO = 1 - PESO_INICIO - PESO_FIM


def pedacos_do_video(quadros, por_pedaco: int, sobreposicao: int = 0):
    """Em quantos pedaços um laço divide `quadros` (cada pedaço tem `por_pedaco` quadros e repete `sobreposicao` do
    anterior). None se não dá para saber."""
    try:
        quadros, por_pedaco, sobreposicao = int(quadros), int(por_pedaco), int(sobreposicao or 0)
    except (TypeError, ValueError):
        return None
    if quadros <= 0 or por_pedaco <= 0 or sobreposicao < 0 or sobreposicao >= por_pedaco:
        return None
    if quadros <= por_pedaco:
        return 1
    return 1 + math.ceil((quadros - por_pedaco) / (por_pedaco - sobreposicao))


_ENTRADAS_DE_AMOSTRADOR = ("latent_image", "samples", "image_embeds", "steps", "sigmas")


def _amostrador(no: dict) -> bool:
    """O nó que gera de fato (KSampler, SamplerCustomAdvanced, WanVideoSampler...). Os nós que só escolhem o método
    (KSamplerSelect, SamplerEuler...) também têm "sampler" no nome, mas não recebem latente nem passos."""
    t = str(no.get("class_type") or "").lower()
    entradas = no.get("inputs") if isinstance(no.get("inputs"), dict) else {}
    return "sampler" in t and "loader" not in t and any(e in entradas for e in _ENTRADAS_DE_AMOSTRADOR)


class Acompanhamento:
    """Recebe as mensagens do ComfyUI e guarda só onde o pedido está: etapa, pedaço e passo do amostrador."""

    def __init__(self, workflow: dict = None, prompt_id: str = None, relogio=time.monotonic):
        nos = {str(k): v for k, v in (workflow or {}).items() if isinstance(v, dict)}
        self.amostradores = {k for k, v in nos.items() if _amostrador(v)}
        self._real = {}                      # id de um nó criado por um laço → id do nó do workflow
        self.prompt_id, self.relogio = prompt_id, relogio
        self.etapa, self.no = "preparando", None
        self.pedaco = self.passo = self.passos = 0
        self._valor = {}                     # nó → último value do "progress"
        self.inicio = relogio()
        self.inicio_geracao = None           # quando o primeiro passo do amostrador chegou
        self.sinal = None                    # quando chegou a última mensagem
        self.trava = threading.Lock()

    def _do_workflow(self, no: str) -> str:
        """Um laço copia os nós do corpo com outro id ("700.0.1.672:597"): devolve o id do nó original."""
        if no in self.amostradores or no not in self._real and "." not in no:
            return no
        if no in self._real:
            return self._real[no]
        return next((a for a in self.amostradores if no.endswith("." + a)), no)

    def receber(self, tipo: str, dados: dict) -> None:
        dados = dados if isinstance(dados, dict) else {}
        if self.prompt_id and dados.get("prompt_id") not in (None, self.prompt_id):
            return                           # mensagem de outro pedido na mesma fila do ComfyUI
        with self.trava:
            agora = self.relogio()
            if tipo == "progress":
                no = str(dados.get("node") if dados.get("node") is not None else self.no or "")
                try:
                    valor, maximo = int(dados.get("value") or 0), int(dados.get("max") or 0)
                except (TypeError, ValueError):
                    return
                # sem saber quem é amostrador (workflow não informado), vale qualquer barra de mais de um passo
                conta = self._do_workflow(no) in self.amostradores if self.amostradores else maximo > 1
                if conta:
                    if no not in self._valor or valor < self._valor[no]:     # a barra recomeçou: outro pedaço
                        self.pedaco += 1
                    self._valor[no] = valor
                    self.passo, self.passos, self.etapa = valor, maximo, "gerando"
                    if self.inicio_geracao is None:
                        self.inicio_geracao = agora
                elif self.pedaco:
                    self.etapa = "finalizando"
                self.sinal = agora
            elif tipo == "executing":
                no = dados.get("node")
                if no is None:
                    self.etapa = "finalizando"
                else:
                    self.no = str(no)
                    if self._do_workflow(self.no) in self.amostradores:
                        self.etapa = "gerando"
                    elif self.pedaco and self.passos and self.passo >= self.passos:
                        self.etapa = "finalizando"
                    elif not self.pedaco:
                        self.etapa = "preparando"
                self.sinal = agora
            elif tipo == "progress_state":       # traz o id original de cada nó que o laço copiou
                for no, info in (dados.get("nodes") or {}).items():
                    if isinstance(info, dict) and info.get("real_node_id") is not None:
                        self._real[str(no)] = str(info["real_node_id"])
                self.sinal = agora
            elif tipo in ("execution_start", "execution_cached", "executed", "execution_success"):
                self.sinal = agora

    def resumo(self):
        """O que há para contar agora, ou None enquanto o ComfyUI ainda não mandou nada."""
        with self.trava:
            if self.sinal is None:
                return None
            agora = self.relogio()
            return {"etapa": self.etapa, "pedaco": self.pedaco, "passo": self.passo, "passos": self.passos,
                    "amostradores": len(self.amostradores), "decorrido_s": round(agora - self.inicio, 1),
                    "geracao_s": round(agora - self.inicio_geracao, 1) if self.inicio_geracao is not None else None,
                    "sem_sinal_s": round(agora - self.sinal, 1)}


def completar(resumo, pedacos=None):
    """Junta o que o ComfyUI contou com o total de pedaços que o agente calculou. Devolve o que vai para o Solo Bot:
    etapa, pedaco, pedacos, passo, passos, decorrido_s, sem_sinal_s, fracao (0 a 1, ou None se não dá para saber) e
    restante_s (pela velocidade real até aqui, ou None). None se não há nada para informar.

    Sem `pedacos` o workflow não tem laço: é um pedaço só, e os amostradores que rodam em fila (ruído alto e baixo,
    por exemplo) viram passos seguidos desse pedaço."""
    if not isinstance(resumo, dict) or not resumo.get("etapa"):
        return None
    etapa = str(resumo["etapa"])[:20]
    pedaco, passo, passos = int(resumo.get("pedaco") or 0), int(resumo.get("passo") or 0), int(resumo.get("passos") or 0)
    if pedacos:
        total = max(int(pedacos), pedaco)    # o laço rodou mais do que o previsto: o total era só uma estimativa
    else:
        em_fila = max(int(resumo.get("amostradores") or 0), pedaco, 1)
        if pedaco:
            passo, passos = (pedaco - 1) * passos + passo, em_fila * passos
            pedaco = 1
        total = 1
    saida = {"etapa": etapa, "pedaco": pedaco, "pedacos": total, "passo": passo, "passos": passos,
             "decorrido_s": resumo.get("decorrido_s"), "sem_sinal_s": resumo.get("sem_sinal_s"),
             "fracao": None, "restante_s": None}
    if not pedaco:
        saida["fracao"] = 0.02
        return saida
    feito = min(1.0, (pedaco - 1 + (passo / passos if passos else 0)) / total)
    if etapa == "finalizando" and feito < 1:     # entre um pedaço e outro o laço decodifica e junta: ainda é geração
        etapa = saida["etapa"] = "gerando"
    if etapa == "finalizando":
        saida["fracao"] = round(PESO_INICIO + PESO_GERACAO + PESO_FIM * 0.3, 4)
        saida["restante_s"] = None
        return saida
    saida["fracao"] = round(PESO_INICIO + PESO_GERACAO * feito, 4)
    gasto = resumo.get("geracao_s")
    if gasto and feito >= 0.03:
        inteiro = gasto / feito              # quanto a geração toda leva nesta velocidade
        saida["restante_s"] = int(round(inteiro * (1 - feito) + min(90.0, inteiro * PESO_FIM / PESO_GERACAO)))
    return saida


class Ouvinte(threading.Thread):
    """Escuta o /ws do ComfyUI e entrega cada mensagem de texto a `ao_receber(tipo, dados)`. Cliente de websocket
    mínimo (só leitura, com resposta a ping), para não depender de pacote nenhum."""

    def __init__(self, url_http: str, client_id: str, ao_receber, espera_s: float = 1.0):
        super().__init__(daemon=True, name="solo-render-progresso")
        self.url, self.client_id, self.ao_receber, self.espera_s = url_http, client_id, ao_receber, espera_s
        self._parar = threading.Event()
        self._soquete = None

    def parar(self) -> None:
        self._parar.set()
        try:
            if self._soquete:
                self._soquete.close()
        except OSError:
            pass

    def run(self) -> None:
        try:
            self._escutar()
        except Exception:  # noqa: BLE001 — o progresso nunca derruba o pedido
            pass

    def _ler(self, n: int) -> bytes:
        dados = b""
        while len(dados) < n:
            if self._parar.is_set():
                raise ConnectionError("parado")
            try:
                parte = self._soquete.recv(n - len(dados))
            except socket.timeout:
                continue
            if not parte:
                raise ConnectionError("o ComfyUI fechou o websocket")
            dados += parte
        return dados

    def _escutar(self) -> None:
        u = urllib.parse.urlsplit(self.url)
        if u.scheme != "http":               # o ComfyUI local e o do contêiner falam http puro
            return
        porta = u.port or 80
        self._soquete = socket.create_connection((u.hostname, porta), timeout=10)
        self._soquete.settimeout(self.espera_s)
        chave = base64.b64encode(os.urandom(16)).decode("ascii")
        caminho = (u.path.rstrip("/") or "") + "/ws?clientId=" + urllib.parse.quote(self.client_id)
        self._soquete.sendall((f"GET {caminho} HTTP/1.1\r\nHost: {u.hostname}:{porta}\r\nUpgrade: websocket\r\n"
                               f"Connection: Upgrade\r\nSec-WebSocket-Key: {chave}\r\nSec-WebSocket-Version: 13\r\n\r\n").encode("ascii"))
        cabecalho = b""
        while b"\r\n\r\n" not in cabecalho:
            cabecalho += self._ler(1)
            if len(cabecalho) > 8192:
                return
        if b" 101 " not in cabecalho.split(b"\r\n", 1)[0]:
            return
        texto = b""
        while not self._parar.is_set():
            b1, b2 = self._ler(2)
            fim, codigo, tamanho = b1 & 0x80, b1 & 0x0F, b2 & 0x7F
            if tamanho == 126:
                tamanho = struct.unpack(">H", self._ler(2))[0]
            elif tamanho == 127:
                tamanho = struct.unpack(">Q", self._ler(8))[0]
            mascara = self._ler(4) if b2 & 0x80 else None
            if tamanho > 64 * 1024 * 1024:
                return
            corpo = self._ler(tamanho) if tamanho else b""
            if mascara:
                corpo = bytes(c ^ mascara[i % 4] for i, c in enumerate(corpo))
            if codigo == 8:                  # fechar
                return
            if codigo == 9:                  # ping → pong (quadro do cliente vai mascarado)
                m = os.urandom(4)
                carga = corpo[:125]
                self._soquete.sendall(bytes([0x8A, 0x80 | len(carga)]) + m + bytes(c ^ m[i % 4] for i, c in enumerate(carga)))
                continue
            if codigo == 1 or (codigo == 0 and texto is not None):
                texto = (texto or b"") + corpo if codigo == 0 else corpo
                if fim:
                    try:
                        msg = json.loads(texto.decode("utf-8"))
                        if isinstance(msg, dict) and msg.get("type"):
                            self.ao_receber(str(msg["type"]), msg.get("data") or {})
                    except (ValueError, UnicodeDecodeError):
                        pass
                    texto = b""
            elif codigo == 2:                # prévia em binário: não interessa
                texto = None if not fim else b""
            elif codigo == 0 and texto is None and fim:
                texto = b""
