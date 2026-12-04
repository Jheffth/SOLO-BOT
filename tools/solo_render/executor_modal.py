# -*- coding: utf-8 -*-
"""Executor "modal": o mesmo papel do `Comfy` (comfy_cliente.py), mas a GPU é a da nuvem (nuvem/app.py).

O agente não muda: ele monta o workflow pelo manifesto, "envia" as imagens, enfileira, espera e baixa. Aqui cada
passo vira uma chamada ao endpoint da nuvem (nuvem/fila_api.py):

  enviar_imagem / por_arquivo → guardam a entrada; ela viaja junto no POST /tarefas
  enfileirar                  → POST /tarefas (devolve o id na hora)
  esperar                     → GET /tarefas/{id} de tempos em tempos; pronto, baixa tudo e apaga a tarefa da nuvem
  baixar / ler_arquivo        → entregam os bytes já baixados
  retomar / liberar           → o agente da VPS reiniciou no meio do pedido (deploy): `retomar(id)` volta a esperar a
                                MESMA tarefa, e a nuvem só a apaga em `liberar()`, depois que o Solo Bot recebeu o
                                resultado (`manter_ate_liberar`). Sem isso, um deploy jogava fora a geração já paga.

Só biblioteca padrão. Qualquer recusa da Modal (crédito do mês esgotado, GPU negada, endpoint fora) vira ErroComfy
com texto claro: o pedido fica em erro no Solo Bot, com a oferta de refazer no PC.
"""
import base64
import json
import logging
import time
import urllib.error
import urllib.request

from comfy_cliente import ErroComfy

log = logging.getLogger("solo_render")

SEM_CREDITO = ("Se o crédito do mês da Modal acabou, a nuvem só volta no mês seguinte (ou aumentando o limite de "
               "gasto no painel da Modal).")


def _progresso_de_agora(prog, agora=None):
    """O progresso que o executor guardou na nuvem, com os tempos trazidos para agora: ele foi gravado há alguns
    segundos (`em`), e o silêncio da GPU continua contando desde então."""
    if not isinstance(prog, dict) or not prog.get("etapa"):
        return None
    try:
        atraso = max(0.0, (time.time() if agora is None else agora) - float(prog.get("em") or 0)) if prog.get("em") else 0.0
    except (TypeError, ValueError):
        atraso = 0.0
    saida = dict(prog)
    for campo in ("decorrido_s", "geracao_s", "sem_sinal_s"):
        if isinstance(saida.get(campo), (int, float)):
            saida[campo] = round(saida[campo] + atraso, 1)
    return saida


class ExecutorModal:
    destino = "nuvem"
    nome = "modal"

    def __init__(self, url: str, chave: str, timeout: float = 120, intervalo: float = 5.0, folga_arranque_s: float = 900,
                 pedir=None, manter_ate_liberar: bool = False):
        if not url or not chave:
            raise ErroComfy("faltam nuvem_url e nuvem_chave (config.json ou SOLO_RENDER_NUVEM_URL / SOLO_RENDER_NUVEM_CHAVE)")
        self.url, self.chave, self.timeout = url.rstrip("/"), chave, timeout
        self.intervalo, self.folga_arranque_s = intervalo, folga_arranque_s
        self._pedir = pedir or self._http
        self._entradas, self._arquivos, self._tarefa = {}, {}, None
        self.ultimos_tempos, self.ultimos_avisos = {}, []
        self.ultimo_progresso = None         # o progresso que a nuvem devolveu na última consulta (ou None)
        self.limite_s = None                 # o agente grava aqui o limite do manifesto antes de enfileirar
        # True (o agente): a tarefa pronta fica na nuvem até `liberar()`; False (os testes avulsos): some ao baixar
        self.manter_ate_liberar = manter_ate_liberar

    # (status, json | bytes | None). Falha de rede vira status 0.
    def _http(self, metodo: str, rota: str, corpo=None, cru: bool = False):
        dados = json.dumps(corpo).encode("utf-8") if corpo is not None else None
        cab = {"X-Nuvem-Chave": self.chave, "User-Agent": "solo-render/1"}
        if dados:
            cab["Content-Type"] = "application/json"
        req = urllib.request.Request(self.url + rota, data=dados, method=metodo, headers=cab)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                conteudo = r.read()
                return r.status, (conteudo if cru else (json.loads(conteudo) if conteudo else {}))
        except urllib.error.HTTPError as e:
            texto = e.read().decode("utf-8", "replace")
            try:
                return e.code, json.loads(texto)
            except ValueError:
                return e.code, {"detail": texto[:300]}
        except (urllib.error.URLError, OSError) as e:
            log.warning("Nuvem fora do alcance (%s): %s", rota, e)
            return 0, None

    @staticmethod
    def _detalhe(corpo) -> str:
        return str((corpo or {}).get("detail") or corpo or "sem detalhe")[:300] if isinstance(corpo, dict) else "sem resposta"

    def _recusa(self, st: int, corpo, oque: str) -> ErroComfy:
        if st == 401:
            return ErroComfy("a nuvem recusou a chave (nuvem_chave diferente do Secret solo-render-nuvem da Modal)")
        if st == 0:
            return ErroComfy(f"não consegui falar com a nuvem para {oque} (sem conexão com a Modal)")
        return ErroComfy(f"a nuvem (Modal) recusou {oque} (HTTP {st}): {self._detalhe(corpo)}. {SEM_CREDITO}")

    # ── o mesmo contrato do Comfy ───────────────────────────────────
    def no_ar(self) -> bool:
        return self._pedir("GET", "/saude")[0] == 200

    def vram_livre_gb(self):
        return None

    def enviar_imagem(self, conteudo: bytes, nome: str) -> str:
        """Guarda a entrada (foto ou vídeo) e devolve o nome que o nó de carregar usa, como o /upload/image local."""
        self._entradas[f"input/solo_render/{nome}"] = conteudo
        return f"solo_render/{nome}"

    def por_arquivo(self, caminho: str, conteudo: bytes) -> bool:
        """Um arquivo em caminho relativo à pasta do ComfyUI (o latente do trecho anterior, em output/...)."""
        self._entradas[caminho] = conteudo
        return True

    def enfileirar(self, workflow: dict) -> str:
        entradas, self._entradas = self._entradas, {}
        self._arquivos, self._tarefa, self.ultimos_tempos, self.ultimos_avisos = {}, None, {}, []
        corpo = {"workflow": workflow, "entradas": {n: base64.b64encode(c).decode("ascii") for n, c in entradas.items()}}
        if self.limite_s:
            corpo["limite_s"] = int(self.limite_s)
        st, resp = self._pedir("POST", "/tarefas", corpo)
        if st != 200 or not isinstance(resp, dict) or not resp.get("id"):
            raise self._recusa(st, resp, "o pedido")
        self._tarefa = resp["id"]
        return self._tarefa

    def retomar(self, tarefa: str) -> str:
        """Volta a acompanhar uma tarefa que já estava na nuvem (o agente reiniciou no meio do pedido). As entradas
        preparadas de novo são descartadas: a tarefa já as recebeu."""
        self._entradas, self._arquivos, self.ultimos_tempos, self.ultimos_avisos = {}, {}, {}, []
        self._tarefa = tarefa
        return tarefa

    def liberar(self) -> None:
        """O resultado já está no Solo Bot (ou o pedido acabou de vez): a tarefa pode sair da nuvem."""
        if self._tarefa:
            self._apagar(self._tarefa)

    def esperar(self, tarefa: str, limite_s: float, ao_progredir=None, intervalo=None, relogio=time.monotonic,
                dormir=time.sleep) -> dict:
        """Espera o fim. Devolve algo com a cara do /history do ComfyUI ("outputs"), que o manifesto sabe ler."""
        inicio = relogio()
        limite = float(limite_s) + self.folga_arranque_s        # a nuvem ainda precisa ligar a GPU e subir o ComfyUI
        falhas = 0
        self.ultimo_progresso = None
        while True:
            st, resp = self._pedir("GET", f"/tarefas/{tarefa}")
            if st == 200 and isinstance(resp, dict):
                falhas = 0
                estado = resp.get("estado")
                self.ultimo_progresso = _progresso_de_agora(resp.get("progresso"))
                if estado == "erro":
                    self._apagar(tarefa)
                    raise ErroComfy(f"erro na nuvem: {resp.get('erro') or 'sem descrição'}")
                if estado == "pronto":
                    return self._buscar(tarefa, resp)
            elif st in (401, 404):
                raise self._recusa(st, resp, "a consulta do pedido") if st == 401 else ErroComfy(
                    "a nuvem perdeu o pedido (tarefa não existe mais)")
            else:
                falhas += 1
                if falhas >= 6:                                  # ~30 s sem resposta: desiste e avisa
                    raise self._recusa(st, resp, "a consulta do pedido")
            gasto = relogio() - inicio
            if gasto > limite:
                self.interromper()
                raise ErroComfy(f"tempo esgotado ({int(limite)} s) esperando a GPU da nuvem")
            if ao_progredir:
                ao_progredir(gasto)
            dormir(intervalo or self.intervalo)

    def _buscar(self, tarefa: str, resp: dict) -> dict:
        arquivos = {}
        for item in resp.get("arquivos") or []:
            st, conteudo = self._pedir("GET", f"/tarefas/{tarefa}/arquivos/{item['n']}", cru=True)
            if st != 200 or not isinstance(conteudo, (bytes, bytearray)):
                raise ErroComfy(f"não consegui baixar {item.get('nome')} da nuvem (HTTP {st})")
            arquivos[item["nome"]] = bytes(conteudo)
        self._arquivos = arquivos
        self.ultimos_tempos, self.ultimos_avisos = resp.get("tempos") or {}, resp.get("avisos") or []
        if self.ultimos_tempos:
            log.info("Nuvem: fila+arranque %s s · ComfyUI subiu em %s s · geração %s s%s",
                     self.ultimos_tempos.get("fila_s"), self.ultimos_tempos.get("arranque_comfy_s"),
                     self.ultimos_tempos.get("geracao_s"), " (GPU fria)" if self.ultimos_tempos.get("frio") else "")
        for aviso in self.ultimos_avisos:
            log.warning("Nuvem: %s", aviso)
        if not self.manter_ate_liberar:
            self._apagar(tarefa)                                # nada do pedido fica guardado na Modal
        return {"outputs": resp.get("outputs") or {}, "status": {"status_str": "success", "completed": True}}

    def baixar(self, item: dict) -> bytes:
        tipo = item.get("type") if item.get("type") in ("output", "temp", "input") else "output"
        nome = "/".join(p for p in (tipo, (item.get("subfolder") or "").replace("\\", "/"), item["filename"]) if p)
        if nome not in self._arquivos:
            raise ErroComfy(f"a nuvem não devolveu o arquivo {nome}")
        return self._arquivos[nome]

    def ler_arquivo(self, caminho: str):
        """Um arquivo de saída pelo caminho relativo à pasta do ComfyUI (o latente salvo), ou None."""
        return self._arquivos.get(caminho.replace("\\", "/"))

    def _apagar(self, tarefa: str) -> None:
        try:
            self._pedir("DELETE", f"/tarefas/{tarefa}")
        except Exception:  # noqa: BLE001 — a faxina da nuvem apaga depois
            pass
        if self._tarefa == tarefa:
            self._tarefa = None

    def interromper(self):
        if self._tarefa:
            self._apagar(self._tarefa)
