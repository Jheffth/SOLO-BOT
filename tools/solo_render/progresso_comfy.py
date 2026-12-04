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
import re
import socket
import struct
import threading
import time
import urllib.parse
import urllib.request

PESO_INICIO = 0.05            # carregar modelos e preparar as entradas
PESO_FIM = 0.10               # decodificar, emendar e enviar
PESO_GERACAO = 1 - PESO_INICIO - PESO_FIM
PESO_ATE_ENVIO = 0.95         # com fases declaradas: elas ocupam a barra até aqui; o resto é baixar e enviar

# Fases que o websocket não separa. Um nó que faz tudo sozinho (o SeedVR2 da Versão HD codifica, amplia e decodifica o
# vídeo inteiro em lotes) manda uma barra só, e os decodificadores comuns não mandam barra nenhuma: o pedido parecia
# parado no fim. O terminal do ComfyUI diz a fase e o lote; o websocket repassa essas linhas a quem assina
# (PATCH /internal/logs/subscribe). É só leitura: nada roda a mais na GPU.
LINHAS_DE_FASE = (
    ("codificando", re.compile(r"\bEncoding batch (\d+)\s*/\s*(\d+)", re.I)),
    ("ampliando", re.compile(r"\bUpscaling batch (\d+)\s*/\s*(\d+)", re.I)),
    ("decodificando", re.compile(r"\bDecoding batch (\d+)\s*/\s*(\d+)", re.I)),
)
LINHAS_SEM_LOTE = (("montando", re.compile(r"\bPhase 4: Post-processing", re.I)),)
ETAPAS_DE_LOTE = tuple(nome for nome, _ in LINHAS_DE_FASE)
# Sem pesos no manifesto (bloco "progresso": {"fases": {...}}): a proporção medida na Versão HD em 04/12/2026.
FASES_PADRAO = (("preparando", 3), ("codificando", 25), ("ampliando", 14), ("decodificando", 50), ("montando", 8))


def fase_da_linha(texto):
    """O que uma linha do terminal do ComfyUI diz do andamento: ("decodificando", 41, 85) para "Decoding batch 41/85",
    ("montando", 0, 0) para o início da montagem; None se a linha não fala de fase."""
    if not isinstance(texto, str) or not texto:
        return None
    for nome, padrao in LINHAS_DE_FASE:
        m = padrao.search(texto)
        if m:
            lote, lotes = int(m.group(1)), int(m.group(2))
            if 0 < lote <= lotes <= 100000:
                return nome, lote, lotes
            return None
    for nome, padrao in LINHAS_SEM_LOTE:
        if padrao.search(texto):
            return nome, 0, 0
    return None


def fases_do_manifesto(manifesto):
    """Os pesos das fases de um workflow, na ordem em que acontecem: [(etapa, peso), ...], ou None. O manifesto traz
    `"progresso": {"fases": {"preparando": 3, "codificando": 25, ...}}` (a unidade não importa: vale a proporção)."""
    bloco = (manifesto or {}).get("progresso") if isinstance(manifesto, dict) else None
    fases = bloco.get("fases") if isinstance(bloco, dict) else None
    if not isinstance(fases, dict):
        return None
    limpas = []
    for nome, peso in fases.items():
        try:
            if float(peso) > 0:
                limpas.append((str(nome)[:20], float(peso)))
        except (TypeError, ValueError):
            continue
    return limpas or None


def fracao_por_fases(etapa: str, lote: int, lotes: int, fases):
    """Onde a barra está (0 a PESO_ATE_ENVIO) quando o pedido anda por fases com peso. A linha do lote sai quando ele
    COMEÇA: "Decoding batch 41/85" são 40 lotes prontos. None se a etapa não está entre as fases."""
    total = sum(peso for _, peso in fases) or 1.0
    antes = 0.0
    for nome, peso in fases:
        if nome == etapa:
            dentro = min(1.0, max(0, int(lote or 0) - 1) / int(lotes)) if lotes else 0.0
            return round(PESO_ATE_ENVIO * (antes + peso * dentro) / total, 4)
        antes += peso
    return None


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


def _decodificador(no: dict) -> bool:
    """O nó que transforma o latente em quadros (VAEDecode, VAEDecodeTiled, WanVideoDecode...)."""
    t = str(no.get("class_type") or "").lower()
    return "decode" in t and "loader" not in t


_MONTADORES = ("videocombine", "createvideo", "savevideo", "saveanimated", "savewebm")


def _montador(no: dict) -> bool:
    """O nó que junta os quadros num arquivo de vídeo (VHS_VideoCombine, CreateVideo, SaveVideo...)."""
    t = str(no.get("class_type") or "").lower()
    return any(m in t for m in _MONTADORES)


class Acompanhamento:
    """Recebe as mensagens do ComfyUI e guarda só onde o pedido está: etapa, pedaço e passo do amostrador e, nas
    fases que andam em lotes (codificar, ampliar, decodificar), o lote."""

    def __init__(self, workflow: dict = None, prompt_id: str = None, relogio=time.monotonic):
        nos = {str(k): v for k, v in (workflow or {}).items() if isinstance(v, dict)}
        self.amostradores = {k for k, v in nos.items() if _amostrador(v)}
        self.decodificadores = {k for k, v in nos.items() if _decodificador(v)} - self.amostradores
        self.montadores = {k for k, v in nos.items() if _montador(v)} - self.amostradores - self.decodificadores
        self._conhecidos = self.amostradores | self.decodificadores | self.montadores
        self._real = {}                      # id de um nó criado por um laço → id do nó do workflow
        self.prompt_id, self.relogio = prompt_id, relogio
        self.etapa, self.no = "preparando", None
        self.pedaco = self.passo = self.passos = 0
        self.lote = self.lotes = 0           # o lote em curso de uma fase em lotes ("Decoding batch 41/85")
        self._por_linhas = False             # o terminal já disse a fase: a barra única do nó deixa de contar
        self._valor = {}                     # nó → último value do "progress"
        self.inicio = relogio()
        self.inicio_geracao = None           # quando o primeiro passo do amostrador (ou a primeira fase) chegou
        self.sinal = None                    # quando chegou a última mensagem
        self.trava = threading.Lock()

    def _do_workflow(self, no: str) -> str:
        """Um laço copia os nós do corpo com outro id ("700.0.1.672:597"): devolve o id do nó original."""
        if no in self._conhecidos or no not in self._real and "." not in no:
            return no
        if no in self._real:
            return self._real[no]
        return next((a for a in self._conhecidos if no.endswith("." + a)), no)

    def _linhas(self, dados: dict, agora: float) -> None:
        """As linhas do terminal do ComfyUI (mensagem "logs"): só interessam as que dizem a fase e o lote."""
        for entrada in dados.get("entries") or []:
            achado = fase_da_linha(entrada.get("m") if isinstance(entrada, dict) else None)
            if not achado:
                continue
            self.etapa, self.lote, self.lotes = achado
            self._por_linhas, self.sinal = True, agora
            if self.inicio_geracao is None:
                self.inicio_geracao = agora

    def receber(self, tipo: str, dados: dict) -> None:
        dados = dados if isinstance(dados, dict) else {}
        if self.prompt_id and dados.get("prompt_id") not in (None, self.prompt_id):
            return                           # mensagem de outro pedido na mesma fila do ComfyUI
        with self.trava:
            agora = self.relogio()
            if tipo == "logs":
                self._linhas(dados, agora)
            elif tipo == "progress":
                no = str(dados.get("node") if dados.get("node") is not None else self.no or "")
                try:
                    valor, maximo = int(dados.get("value") or 0), int(dados.get("max") or 0)
                except (TypeError, ValueError):
                    return
                real = self._do_workflow(no)
                # sem saber quem é amostrador (workflow não informado, ou sem amostrador nenhum), vale qualquer barra de
                # mais de um passo; menos a de um decodificador e a de um nó cujas fases o terminal já está contando
                conta = (real in self.amostradores if self.amostradores
                         else maximo > 1 and not self._por_linhas and real not in self.decodificadores)
                if conta:
                    if no not in self._valor or valor < self._valor[no]:     # a barra recomeçou: outro pedaço
                        self.pedaco += 1
                    self._valor[no] = valor
                    self.passo, self.passos, self.etapa = valor, maximo, "gerando"
                    self.lote = self.lotes = 0
                    if self.inicio_geracao is None:
                        self.inicio_geracao = agora
                elif real in self.decodificadores and maximo > 1:    # decodificação em ladrilhos: a barra do nó conta
                    self.etapa, self.lote, self.lotes = "decodificando", min(maximo, valor + 1), maximo
                elif self.pedaco and not self._por_linhas and self.etapa not in ("decodificando", "montando"):
                    self.etapa = "finalizando"
                self.sinal = agora
            elif tipo == "executing":
                no = dados.get("node")
                if no is None:
                    self.etapa = "finalizando"
                    self.lote = self.lotes = 0
                else:
                    self.no = str(no)
                    real = self._do_workflow(self.no)
                    depois = bool(self.pedaco or self._por_linhas or not self.amostradores)   # já houve geração
                    if real in self.amostradores:
                        self.etapa = "gerando"
                        self.lote = self.lotes = 0
                    elif real in self.decodificadores and depois:
                        self.etapa = "decodificando"
                        self.lote = self.lotes = 0
                    elif real in self.montadores and depois:
                        self.etapa = "montando"
                        self.lote = self.lotes = 0
                    elif self._por_linhas:
                        pass                     # o terminal diz a fase: outro nó começando não a muda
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
                    "lote": self.lote, "lotes": self.lotes, "por_linhas": self._por_linhas,
                    "amostradores": len(self.amostradores), "decorrido_s": round(agora - self.inicio, 1),
                    "geracao_s": round(agora - self.inicio_geracao, 1) if self.inicio_geracao is not None else None,
                    "sem_sinal_s": round(agora - self.sinal, 1)}


def _por_fases(resumo: dict, etapa: str, lote: int, lotes: int, fases) -> dict:
    """O pedido anda por fases com peso (a Versão HD: codificar, ampliar, decodificar e montar, cada uma em lotes)."""
    fracao = fracao_por_fases(etapa, lote, lotes, fases)
    saida = {"etapa": etapa, "pedaco": 0, "pedacos": 1, "passo": 0, "passos": 0, "lote": lote, "lotes": lotes,
             "decorrido_s": resumo.get("decorrido_s"), "sem_sinal_s": resumo.get("sem_sinal_s"),
             "fracao": max(0.02, fracao), "restante_s": None}
    # o que falta, pela velocidade real: o tempo desde a primeira fase em lotes contra o quanto dessas fases já andou
    inicio = fracao_por_fases(next((n for n, _ in fases if n != "preparando"), etapa), 0, 0, fases) or 0.0
    andou = (fracao - inicio) / (PESO_ATE_ENVIO - inicio) if PESO_ATE_ENVIO > inicio else 0.0
    gasto = resumo.get("geracao_s")
    if gasto and andou >= 0.05:
        inteiro = gasto / andou
        saida["restante_s"] = int(round(inteiro * (1 - andou) + min(60.0, inteiro * 0.05)))
    return saida


def completar(resumo, pedacos=None, fases=None):
    """Junta o que o ComfyUI contou com o total de pedaços que o agente calculou. Devolve o que vai para o Solo Bot:
    etapa, pedaco, pedacos, passo, passos, lote, lotes, decorrido_s, sem_sinal_s, fracao (0 a 1, ou None se não dá para
    saber) e restante_s (pela velocidade real até aqui, ou None). None se não há nada para informar.

    Sem `pedacos` o workflow não tem laço: é um pedaço só, e os amostradores que rodam em fila (ruído alto e baixo,
    por exemplo) viram passos seguidos desse pedaço.

    `fases` ([(etapa, peso), ...], do manifesto): o workflow anda por fases em lotes, sem amostrador (a Versão HD). A
    barra soma o peso das fases prontas e a parte feita da atual, em vez de parar perto do fim."""
    if not isinstance(resumo, dict) or not resumo.get("etapa"):
        return None
    etapa = str(resumo["etapa"])[:20]
    pedaco, passo, passos = int(resumo.get("pedaco") or 0), int(resumo.get("passo") or 0), int(resumo.get("passos") or 0)
    lote, lotes = int(resumo.get("lote") or 0), int(resumo.get("lotes") or 0)
    if not pedaco:                           # nenhum amostrador rodou: as fases contam (as do manifesto ou as padrão)
        em_lotes = bool(resumo.get("por_linhas")) or etapa in ETAPAS_DE_LOTE
        tabela = fases or (FASES_PADRAO if em_lotes or (etapa == "montando" and not resumo.get("amostradores")) else None)
        if tabela and etapa == "finalizando":        # o ComfyUI terminou tudo: falta só buscar o arquivo e enviar
            return {"etapa": etapa, "pedaco": 0, "pedacos": 1, "passo": 0, "passos": 0, "lote": 0, "lotes": 0,
                    "decorrido_s": resumo.get("decorrido_s"), "sem_sinal_s": resumo.get("sem_sinal_s"),
                    "fracao": PESO_ATE_ENVIO, "restante_s": None}
        if tabela and any(n == etapa for n, _ in tabela):
            return _por_fases(resumo, etapa, lote, lotes, tabela)
    if pedacos:
        total = max(int(pedacos), pedaco)    # o laço rodou mais do que o previsto: o total era só uma estimativa
    else:
        em_fila = max(int(resumo.get("amostradores") or 0), pedaco, 1)
        if pedaco:
            passo, passos = (pedaco - 1) * passos + passo, em_fila * passos
            pedaco = 1
        total = 1
    saida = {"etapa": etapa, "pedaco": pedaco, "pedacos": total, "passo": passo, "passos": passos,
             "lote": lote, "lotes": lotes,
             "decorrido_s": resumo.get("decorrido_s"), "sem_sinal_s": resumo.get("sem_sinal_s"),
             "fracao": None, "restante_s": None}
    if not pedaco:
        saida["fracao"] = 0.02
        return saida
    feito = min(1.0, (pedaco - 1 + (passo / passos if passos else 0)) / total)
    if etapa == "finalizando" and feito < 1:     # entre um pedaço e outro o laço decodifica e junta: ainda é geração
        etapa = saida["etapa"] = "gerando"
    if feito >= 1 and etapa in ("finalizando", "decodificando", "montando"):
        # depois do último passo: decodificar ocupa a primeira metade do fim (com a barra do nó, lote a lote), montar
        # o vídeo vem depois; emendar e enviar são do agente
        dentro = {"finalizando": 0.3, "montando": 0.7}.get(etapa)
        if dentro is None:
            dentro = 0.6 * (max(0, lote - 1) / lotes) if lotes else 0.3
        saida["fracao"] = round(PESO_INICIO + PESO_GERACAO + PESO_FIM * dentro, 4)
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

    def __init__(self, url_http: str, client_id: str, ao_receber, espera_s: float = 1.0, linhas: bool = True):
        super().__init__(daemon=True, name="solo-render-progresso")
        self.url, self.client_id, self.ao_receber, self.espera_s = url_http, client_id, ao_receber, espera_s
        self.linhas = linhas                 # pede também as linhas do terminal (as fases que a barra não separa)
        self._parar = threading.Event()
        self._soquete = None

    def _assinar_linhas(self) -> None:
        """Pede ao ComfyUI que repasse as linhas do terminal por este websocket (mensagem "logs"). Um ComfyUI antigo
        não tem a rota: fica só o progresso de sempre."""
        try:
            req = urllib.request.Request(self.url.rstrip("/") + "/internal/logs/subscribe", method="PATCH",
                                         data=json.dumps({"clientId": self.client_id, "enabled": True}).encode("utf-8"),
                                         headers={"Content-Type": "application/json"})
            urllib.request.urlopen(req, timeout=5).close()
        except Exception:  # noqa: BLE001 — o progresso nunca derruba o pedido
            pass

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
        assinou = not self.linhas
        while not self._parar.is_set():
            b1, b2 = self._ler(2)
            if not assinou:                  # depois do 1º quadro: o ComfyUI já registrou este cliente
                assinou = True
                threading.Thread(target=self._assinar_linhas, daemon=True, name="solo-render-linhas").start()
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
