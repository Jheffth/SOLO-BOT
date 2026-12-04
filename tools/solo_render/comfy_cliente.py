# -*- coding: utf-8 -*-
"""Conversa com o ComfyUI local (127.0.0.1) e monta o workflow a partir do manifesto.

Só biblioteca padrão: roda com o Python do venv do ComfyUI, sem instalar nada.
API usada: /system_stats, /prompt, /history/{id}, /view, /interrupt e /upload/image (foto base).

Tipos de campo do manifesto:
  texto    — vai como está (positivo, negativo)
  seed     — número; "aleatoria" sorteia
  numero   — com min/max opcionais
  imagem   — a foto base: o agente envia ao ComfyUI e grava aqui o nome do arquivo (nó Load Image)
  video_entrada — um vídeo de referência (.mp4) enviado com o pedido: é a referência 1 do pedido; o agente envia ao
             ComfyUI e grava aqui o nome do arquivo (nó VHS_LoadVideo, entrada "video")
  duracao  — segundos do vídeo; com "fps" vira quadros: round(segundos * fps) + "mais" (padrão 0)
  latente_salvar   — o agente grava aqui o número do pedido (clip_index do nó que salva o latente do trecho novo)
  latente_carregar — o número do pedido base cujo latente continua o vídeo, ou 0 (sem latente: o trecho nasce só da
                     imagem inicial). Ver "latente" abaixo.
"latente": {"repete_primeiro_quadro": false, "arquivo": "clip_{:05d}.safetensors"} — com o latente carregado, o
workflow já corta a cabeça repetida e a emenda mantém todos os quadros do trecho novo; "arquivo" (opcional) é o nome
do latente salvo, para o agente conferir na pasta do ComfyUI se ele ainda existe.
Saída: {"no": "...", "tipo": "imagem" | "video", "reserva": "..."}; "limite_s" muda o tempo máximo da geração.
"acertar_cor": false — o vídeo não começa na foto base (ex.: danca): o agente não acerta a cor pela foto.
"""
import json
import random
import uuid
import time
import urllib.error
import urllib.parse
import urllib.request
from copy import deepcopy
from pathlib import Path

import progresso_comfy


class ErroComfy(Exception):
    """Mensagem legível para o Arquiteto (vai para o chat quando o pedido desiste)."""


# ── HTTP ────────────────────────────────────────────────────────────
class Comfy:
    def __init__(self, url="http://127.0.0.1:8188", client_id="solo-render", timeout=30):
        self.url = url.rstrip("/")
        self.client_id = client_id
        self.timeout = timeout
        self.ouvir = True                    # escuta o /ws do ComfyUI enquanto espera (o progresso real)
        self.ultimo_progresso = None         # o último resumo do progresso (progresso_comfy.Acompanhamento.resumo)
        self._enviado = None                 # o workflow do pedido em curso: diz quais nós são amostradores

    def _pedir(self, metodo, rota, corpo=None, cru=False):
        dados = json.dumps(corpo).encode("utf-8") if corpo is not None else None
        req = urllib.request.Request(self.url + rota, data=dados, method=metodo,
                                     headers={"Content-Type": "application/json"} if dados else {})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                conteudo = r.read()
        except urllib.error.HTTPError as e:
            texto = e.read().decode("utf-8", "replace")
            try:
                detalhe = json.loads(texto)
            except ValueError:
                detalhe = texto[:300]
            raise ErroHTTP(e.code, detalhe) from None
        except (urllib.error.URLError, OSError) as e:
            raise ErroComfy(f"ComfyUI não respondeu em {self.url} ({e})") from None
        return conteudo if cru else (json.loads(conteudo) if conteudo else {})

    def no_ar(self) -> bool:
        try:
            self._pedir("GET", "/system_stats")
            return True
        except (ErroComfy, ErroHTTP):
            return False

    def vram_livre_gb(self):
        try:
            dev = (self._pedir("GET", "/system_stats").get("devices") or [{}])[0]
            return round(dev.get("vram_free", 0) / 1024 ** 3, 1)
        except Exception:  # noqa: BLE001
            return None

    def enfileirar(self, workflow: dict) -> str:
        try:
            r = self._pedir("POST", "/prompt", {"prompt": workflow, "client_id": self.client_id})
        except ErroHTTP as e:
            raise ErroComfy("o ComfyUI recusou o workflow: " + erro_de_validacao(e.detalhe)) from None
        if r.get("node_errors"):
            raise ErroComfy("o ComfyUI recusou o workflow: " + erro_de_validacao(r))
        if not r.get("prompt_id"):
            raise ErroComfy("o ComfyUI não devolveu o prompt_id")
        self._enviado = workflow
        return r["prompt_id"]

    def historico(self, prompt_id: str):
        return self._pedir("GET", f"/history/{prompt_id}").get(prompt_id)

    def enviar_imagem(self, conteudo: bytes, nome: str) -> str:
        """Sobe a foto base para a pasta input do ComfyUI. Devolve o nome que o nó Load Image usa."""
        fronteira = "----solorender" + uuid.uuid4().hex
        tipo = ("image/png" if conteudo[:8] == b"\x89PNG\r\n\x1a\n" else "image/webp" if conteudo[8:12] == b"WEBP"
                else "video/mp4" if conteudo[4:8] == b"ftyp" else "image/jpeg")      # o /upload/image aceita o .mp4 também
        partes = [
            f'--{fronteira}\r\nContent-Disposition: form-data; name="image"; filename="{nome}"\r\n'
            f"Content-Type: {tipo}\r\n\r\n".encode() + conteudo + b"\r\n",
            f'--{fronteira}\r\nContent-Disposition: form-data; name="overwrite"\r\n\r\ntrue\r\n'.encode(),
            f'--{fronteira}\r\nContent-Disposition: form-data; name="subfolder"\r\n\r\nsolo_render\r\n'.encode(),
            f"--{fronteira}--\r\n".encode(),
        ]
        req = urllib.request.Request(self.url + "/upload/image", data=b"".join(partes), method="POST",
                                     headers={"Content-Type": f"multipart/form-data; boundary={fronteira}"})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                resp = json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as e:
            raise ErroComfy(f"o ComfyUI recusou a foto base (HTTP {e.code})") from None
        except (urllib.error.URLError, OSError) as e:
            raise ErroComfy(f"não consegui enviar a foto base ao ComfyUI ({e})") from None
        if not resp.get("name"):
            raise ErroComfy("o ComfyUI não devolveu o nome da foto base")
        return f"{resp['subfolder']}/{resp['name']}" if resp.get("subfolder") else resp["name"]

    def baixar(self, imagem: dict) -> bytes:
        q = urllib.parse.urlencode({"filename": imagem["filename"], "subfolder": imagem.get("subfolder", ""),
                                    "type": imagem.get("type", "output")})
        return self._pedir("GET", f"/view?{q}", cru=True)

    def interromper(self):
        try:
            self._pedir("POST", "/interrupt", {})
        except Exception:  # noqa: BLE001
            pass

    def esperar(self, prompt_id: str, limite_s: float, ao_progredir=None, intervalo=2.0, relogio=time.monotonic,
                dormir=time.sleep) -> dict:
        """Espera o fim da execução. Devolve a entrada do /history. `ao_progredir(segundos)` é chamado a cada volta.
        Enquanto espera, escuta o websocket do ComfyUI e deixa em `ultimo_progresso` onde o pedido está (pedaço e
        passo): é só leitura do que o ComfyUI já informa. Sem o websocket, tudo segue igual, só sem esse resumo."""
        inicio = relogio()
        self.ultimo_progresso = None
        acomp = progresso_comfy.Acompanhamento(self._enviado, prompt_id, relogio=relogio)
        ouvinte = None
        if self.ouvir:
            try:
                ouvinte = progresso_comfy.Ouvinte(self.url, self.client_id, acomp.receber)
                ouvinte.start()
            except Exception:  # noqa: BLE001 — o progresso nunca derruba o pedido
                ouvinte = None
        try:
            while True:
                h = self.historico(prompt_id)       # o /history só traz o prompt depois que a execução terminou
                if h:
                    status = h.get("status") or {}
                    if status.get("status_str") == "error":
                        raise ErroComfy("erro na execução: " + erro_de_execucao(status))
                    return h
                gasto = relogio() - inicio
                if gasto > limite_s:
                    self.interromper()
                    raise ErroComfy(f"tempo esgotado ({int(limite_s)} s) esperando o ComfyUI")
                self.ultimo_progresso = acomp.resumo()
                if ao_progredir:
                    ao_progredir(gasto)
                dormir(intervalo)
        finally:
            if ouvinte:
                ouvinte.parar()


class ErroHTTP(Exception):
    def __init__(self, codigo, detalhe):
        super().__init__(f"HTTP {codigo}")
        self.codigo, self.detalhe = codigo, detalhe


def erro_de_validacao(detalhe) -> str:
    """Resume o node_errors do ComfyUI: qual nó e o que faltou (ex.: modelo não encontrado, nó desconhecido)."""
    if not isinstance(detalhe, dict):
        return str(detalhe)[:250]
    partes = []
    err = detalhe.get("error")
    if isinstance(err, dict) and err.get("message"):
        partes.append(err["message"])
    for no, info in (detalhe.get("node_errors") or {}).items():
        tipo = info.get("class_type", "?")
        msgs = "; ".join(f"{e.get('message', '')} {e.get('details', '')}".strip() for e in info.get("errors", []))
        partes.append(f"nó {no} ({tipo}): {msgs}")
    return " | ".join(partes)[:280] or "motivo não informado"


def erro_de_execucao(status: dict) -> str:
    for tipo, dados in status.get("messages") or []:
        if tipo == "execution_error":
            msg = (dados.get("exception_message") or "").strip().splitlines()
            return f"nó {dados.get('node_id')} ({dados.get('node_type')}): {msg[-1] if msg else 'sem mensagem'}"[:280]
    return "o ComfyUI marcou erro sem detalhes"


# ── Workflow + manifesto ────────────────────────────────────────────
class Workflow:
    """Uma pasta de tools/solo_render/workflows/: workflow_api.json + manifesto.json."""

    def __init__(self, pasta: Path):
        self.pasta = Path(pasta)
        try:
            self.api = json.loads((self.pasta / "workflow_api.json").read_text(encoding="utf-8"))
            self.manifesto = json.loads((self.pasta / "manifesto.json").read_text(encoding="utf-8"))
        except FileNotFoundError as e:
            raise ErroComfy(f"workflow '{self.pasta.name}' incompleto no PC: falta {Path(e.filename).name}") from None
        except ValueError as e:
            raise ErroComfy(f"workflow '{self.pasta.name}' com JSON inválido: {e}") from None
        self.campos = {c["id"]: c for c in self.manifesto.get("campos", [])}
        self._conferir()

    def _conferir(self):
        """Todo nó citado no manifesto precisa existir no workflow (o workflow pode ter sido reexportado)."""
        for c in self.campos.values():
            no = self.api.get(str(c["no"]))
            if not no or c["entrada"] not in no.get("inputs", {}):
                raise ErroComfy(f"o manifesto de '{self.pasta.name}' aponta para o nó {c['no']}.{c['entrada']}, "
                                "que não existe no workflow_api.json (exporte de novo e confira os IDs)")
        saida = self.manifesto.get("saida") or {}
        if str(saida.get("no")) not in self.api:
            raise ErroComfy(f"o nó de saída {saida.get('no')} não existe no workflow '{self.pasta.name}'")

    @staticmethod
    def _tirar(wf: dict, campo: dict) -> None:
        """Campo opcional que veio vazio e tem `se_faltar` no manifesto: a entrada sai do grafo, em vez de ficar com o
        marcador ou de repetir outra imagem (no Qwen, a mesma foto em duas entradas duplica a pessoa).
        `"se_faltar": {"desligar": [{"no": "8", "entrada": "images.image_3"}], "remover": ["14", "17"]}`."""
        regra = campo.get("se_faltar")
        if not isinstance(regra, dict):
            return
        for alvo in regra.get("desligar") or []:
            no = wf.get(str(alvo.get("no")))
            if no:
                no.get("inputs", {}).pop(alvo.get("entrada"), None)
        for no in regra.get("remover") or []:
            wf.pop(str(no), None)

    def montar(self, valores: dict, sorteio=random.Random()) -> tuple:
        """(workflow pronto, valores usados). Campo sem valor usa o padrão do manifesto; seed 'aleatoria' é sorteada."""
        wf = deepcopy(self.api)
        usados = {}
        for cid, c in self.campos.items():
            valor = valores.get(cid)
            if valor in (None, ""):
                valor = c.get("padrao")
            if c.get("tipo") == "seed" and (valor in (None, "", "aleatoria") or not str(valor).isdigit()):
                valor = sorteio.randint(1, 2 ** 50)
            if valor in (None, ""):
                if c.get("obrigatorio"):
                    raise ErroComfy(f"o campo '{c.get('rotulo', cid)}' é obrigatório e veio vazio")
                self._tirar(wf, c)
                continue
            if c.get("tipo") == "numero":
                valor = float(valor)
                if "min" in c:
                    valor = max(float(c["min"]), valor)
                if "max" in c:
                    valor = min(float(c["max"]), valor)
                if valor.is_integer() and isinstance(c.get("padrao"), int):
                    valor = int(valor)
            if c.get("tipo") in ("seed", "latente_salvar", "latente_carregar"):
                valor = int(valor)
            if c.get("tipo") == "duracao":
                segundos = float(valor)
                if "min" in c:
                    segundos = max(float(c["min"]), segundos)
                if "max" in c:
                    segundos = min(float(c["max"]), segundos)
                usados[cid] = segundos
                valor = int(round(segundos * float(c["fps"]))) + int(c.get("mais", 0)) if c.get("fps") else segundos
                if not c.get("fps") and segundos.is_integer():
                    valor = int(segundos)
                wf[str(c["no"])]["inputs"][c["entrada"]] = valor
                continue
            wf[str(c["no"])]["inputs"][c["entrada"]] = valor
            usados[cid] = valor
        return wf, usados

    @property
    def tipo_saida(self) -> str:
        return (self.manifesto.get("saida") or {}).get("tipo", "imagem")

    def referencias(self) -> list:
        """Os campos que chegam como referência do pedido, na ordem do manifesto: as imagens além da base ("ref1",
        "ref2"...) e o vídeo de entrada."""
        return [cid for cid, c in self.campos.items()
                if (c.get("tipo") == "imagem" and cid != "imagem") or c.get("tipo") == "video_entrada"]

    def campo_do_tipo(self, tipo: str):
        """O id do primeiro campo do `tipo`, ou None."""
        return next((cid for cid, c in self.campos.items() if c.get("tipo") == tipo), None)

    def precisa_de_base(self) -> bool:
        return any(c.get("tipo") == "imagem" for c in self.campos.values())

    def arquivo_de_saida(self, historico: dict) -> dict:
        """O primeiro arquivo do nó de saída (ou do de reserva): imagem em 'images'; vídeo em 'gifs', 'videos' ou 'images'."""
        saidas = historico.get("outputs") or {}
        saida = self.manifesto.get("saida") or {}
        video = self.tipo_saida == "video"
        chaves = ("gifs", "videos", "images") if video else ("images",)
        for no in (saida.get("no"), saida.get("reserva")):
            dados = saidas.get(str(no)) or {}
            for chave in chaves:
                for item in dados.get(chave) or []:
                    nome = (item.get("filename") or "").lower()
                    if not video or nome.endswith(".mp4"):
                        return item
        raise ErroComfy("o ComfyUI terminou, mas o nó de saída não gerou " + ("um vídeo .mp4" if video else "imagem"))

    def arquivo_ultimo_quadro(self, historico: dict):
        """O PNG do último quadro (nó `saida.ultimo_quadro` dos workflows de vídeo), ou None se o workflow não tem."""
        no = (self.manifesto.get("saida") or {}).get("ultimo_quadro")
        dados = (historico.get("outputs") or {}).get(str(no)) or {} if no else {}
        for item in dados.get("images") or []:
            if (item.get("filename") or "").lower().endswith(".png"):
                return item
        return None

    def imagem_de_saida(self, historico: dict) -> dict:
        """Compatibilidade: o mesmo que arquivo_de_saida."""
        return self.arquivo_de_saida(historico)
