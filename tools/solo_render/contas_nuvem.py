# -*- coding: utf-8 -*-
"""Duas contas da Modal no agente da nuvem ("principal" e "reserva"), com uma trava de crédito.

O agente da VPS usa isto só quando a conta reserva está configurada (SOLO_RENDER_NUVEM_URL_2 e _CHAVE_2). Sem ela,
o executor é o `ExecutorModal` de sempre, sem livro nem teto: tudo como antes.

  - `Livro`: o gasto estimado de cada conta, por mês (UTC), num arquivo do volume do agente (`contas_nuvem.json`, ao
    lado do `em_andamento.json`). Sobrevive ao reinício do contêiner.
  - `ExecutorNuvens`: o mesmo contrato do `ExecutorModal` (e do `Comfy`). Escolhe a primeira conta disponível na ORDEM;
    soma o custo de cada pedido pelos `tempos` que o executor da Modal devolve; ao chegar no TETO a conta fica
    "esgotada" até o dia 1º do mês seguinte (o mês do livro vira). Se a Modal recusar por falta de crédito antes do
    teto, a conta fica esgotada na hora e o MESMO pedido vai para a próxima conta, uma vez só.
  - Os pedidos vão em sequência para a mesma conta (a primeira disponível), aproveitando a GPU que já está ligada.
  - O id da tarefa leva a conta na frente ("reserva:abc123"): a retomada depois de um deploy espera a tarefa na conta
    certa e um pedido nunca roda nas duas. Id sem conta (anotação de antes) = principal.

Preços e o porquê do fator de CPU e memória: RENDER.md, "Nuvem (Modal)" → "Custos" e "Conta reserva".
"""
import logging
import re
import time
from datetime import datetime, timezone
from pathlib import Path
import json
import os
from urllib.parse import urlparse

from comfy_cliente import ErroComfy

log = logging.getLogger("solo_render")

CONTAS = ("principal", "reserva")
TETO_PADRAO_USD = 28.0
PRECO_GPU_S = 3.39 / 3600           # RTX PRO 6000 (`modal billing rates`, 03/12/2026)
PRECO_CPU_S = 0.0473 / 3600         # por núcleo
PRECO_RAM_S = 0.008 / 3600          # por GiB
# CPU e memória do contêiner da GPU, por cima da GPU, quando o app da nuvem não mede (deploy antigo). No relatório da
# conta principal em dezembro de 2026: +38% no mês e +50% no dia 03/12 (a memória pesa nas variantes grandes).
FATOR_SEM_MEDIDA = 1.5
# scaledown_window do Executor (nuvem/app.py): a GPU segue cobrando depois do pedido. O app informa o dele em
# tempos.espera_s (60 s desde 03/12/2026); um deploy de antes não informa e esperava 120 s.
ESPERA_GPU_S = 120
NUCLEOS_WEB = 0.125                 # o contêiner da fila (padrão da Modal)
TAREFAS_LEMBRADAS = 300
MESES_GUARDADOS = 3

# Recusa da Modal por crédito (o texto vem em inglês da Modal). "crédito" fica de fora: é a dica que o ExecutorModal
# acrescenta a toda recusa.
PALAVRAS_DE_CREDITO = ("spend limit", "spending limit", "billing", "credit", "budget", "quota", "payment",
                       "insufficient funds", "out of funds", "usage limit")


def falta_de_credito(texto: str) -> bool:
    from executor_modal import SEM_CREDITO
    t = (texto or "").replace(SEM_CREDITO, "").lower()
    return "http 402" in t or any(p in t for p in PALAVRAS_DE_CREDITO)


def mes_de(agora: float) -> str:
    return datetime.fromtimestamp(agora, timezone.utc).strftime("%Y-%m")


def virada(mes: str) -> str:
    """O dia 1º do mês seguinte (UTC), quando a conta esgotada volta."""
    ano, m = (int(x) for x in mes.split("-"))
    ano, m = (ano + 1, 1) if m == 12 else (ano, m + 1)
    return f"{ano:04d}-{m:02d}-01"


def custo_estimado(tempos: dict = None, parede_s: float = None, ociosa_s: float = 0.0) -> tuple:
    """(usd, segundos de GPU) de um pedido.

    Com os `tempos` do executor (pedido que terminou): a geração, mais o arranque e a espera antes de desligar quando a
    GPU estava fria (o arranque é a fila_s: ligar o contêiner e subir o ComfyUI), ou o tempo que a GPU ficou parada
    desde o pedido anterior quando estava quente (`ociosa_s`). Cada sessão de GPU tem um arranque e uma espera final,
    então a soma bate com o que a Modal cobra. Sem `tempos` (erro, cancelado): o pior caso, o tempo de parede inteiro
    com a GPU ligada mais a espera final.
    CPU e memória do contêiner da GPU: pelo que o app mediu na geração (`cpu_s`, `ram_gib_s`); sem medida,
    FATOR_SEM_MEDIDA. A fila (web) soma o tempo de parede com 0,125 núcleo."""
    tempos = tempos or {}
    espera = float(tempos.get("espera_s") or ESPERA_GPU_S)
    if tempos.get("geracao_s") is not None:
        geracao = float(tempos.get("geracao_s") or 0)
        if tempos.get("frio"):
            gpu_s = float(tempos.get("fila_s") or 0) + geracao + espera
        else:
            gpu_s = geracao + max(0.0, min(float(ociosa_s or 0), espera))
        fator = FATOR_SEM_MEDIDA
        if tempos.get("ram_gib_s") is not None and tempos.get("cpu_s") is not None and geracao > 0:
            extra = float(tempos["ram_gib_s"]) * PRECO_RAM_S + float(tempos["cpu_s"]) * PRECO_CPU_S
            fator = 1 + extra / (geracao * PRECO_GPU_S)
        web_s = parede_s if parede_s is not None else float(tempos.get("fila_s") or 0) + geracao
    elif parede_s is not None:
        gpu_s, fator, web_s = float(parede_s) + ESPERA_GPU_S, FATOR_SEM_MEDIDA, float(parede_s)
    else:
        return 0.0, 0.0
    return gpu_s * PRECO_GPU_S * fator + web_s * NUCLEOS_WEB * PRECO_CPU_S, gpu_s


class Livro:
    """O gasto estimado de cada conta no mês (UTC), em disco. Um mês novo começa zerado e sem conta esgotada."""

    def __init__(self, caminho, agora=time.time):
        self.caminho, self.agora = Path(caminho), agora

    def _ler(self) -> dict:
        try:
            dados = json.loads(self.caminho.read_text(encoding="utf-8"))
            if isinstance(dados, dict):
                return dados
        except (OSError, ValueError):
            pass
        return {}

    def _gravar(self, dados: dict) -> None:
        meses = dados.get("meses") or {}
        for velho in sorted(meses)[:-MESES_GUARDADOS]:
            meses.pop(velho, None)
        dados["tarefas"] = (dados.get("tarefas") or [])[-TAREFAS_LEMBRADAS:]
        try:
            self.caminho.parent.mkdir(parents=True, exist_ok=True)
            parcial = self.caminho.with_suffix(".parcial")
            parcial.write_text(json.dumps(dados, ensure_ascii=False, indent=1), encoding="utf-8")
            os.replace(parcial, self.caminho)
        except OSError:
            log.warning("Não consegui gravar o livro das contas da nuvem em %s", self.caminho, exc_info=True)

    def mes(self) -> str:
        return mes_de(self.agora())

    def conta(self, nome: str, dados: dict = None) -> dict:
        reg = ((dados or self._ler()).get("meses") or {}).get(self.mes(), {}).get(nome) or {}
        return {"usd": float(reg.get("usd") or 0), "pedidos": int(reg.get("pedidos") or 0),
                "gpu_s": float(reg.get("gpu_s") or 0), "esgotada": bool(reg.get("esgotada")),
                "motivo": reg.get("motivo") or "",
                # "marcar como disponível" (aba Admin): o teto volta a contar a partir do gasto daquele momento
                "base_usd": float(reg.get("base_usd") or 0)}

    def _mexer(self, nome: str, mudar) -> dict:
        dados = self._ler()
        reg = dados.setdefault("meses", {}).setdefault(self.mes(), {}).setdefault(nome, {})
        mudar(dados, reg)
        self._gravar(dados)
        return self.conta(nome, dados)

    def disponivel(self, nome: str, teto: float) -> bool:
        c = self.conta(nome)
        return not c["esgotada"] and c["usd"] - c["base_usd"] < teto

    def liberar(self, nome: str, serial: int) -> bool:
        """O dono marcou a conta como disponível na aba Admin (pedido número `serial`). Aplica cada pedido uma vez só:
        tira a marca de esgotada e o teto passa a contar do gasto de agora. True = aplicou agora."""
        dados = self._ler()
        if int(serial) <= int((dados.get("liberados") or {}).get(nome) or 0):
            return False

        def mudar(dados, reg):
            reg["esgotada"], reg["motivo"] = False, ""
            reg["base_usd"] = float(reg.get("usd") or 0)
            dados.setdefault("liberados", {})[nome] = int(serial)
        self._mexer(nome, mudar)
        return True

    def somar(self, nome: str, tarefa: str, usd: float, gpu_s: float, fim_gpu: float = None) -> bool:
        """Soma um pedido (uma vez por tarefa). False = esta tarefa já tinha sido somada."""
        if tarefa and tarefa in (self._ler().get("tarefas") or []):
            return False

        def mudar(dados, reg):
            reg["usd"] = round(float(reg.get("usd") or 0) + usd, 4)
            reg["gpu_s"] = round(float(reg.get("gpu_s") or 0) + gpu_s, 1)
            reg["pedidos"] = int(reg.get("pedidos") or 0) + 1
            if tarefa:
                dados.setdefault("tarefas", []).append(tarefa)
            if fim_gpu:
                dados.setdefault("fim_gpu", {})[nome] = fim_gpu
        self._mexer(nome, mudar)
        return True

    def esgotar(self, nome: str, motivo: str) -> None:
        def mudar(_dados, reg):
            reg["esgotada"], reg["motivo"] = True, motivo[:200]
        self._mexer(nome, mudar)

    def fim_gpu(self, nome: str):
        """Quando a GPU desta conta terminou o último pedido (relógio de parede), para contar a GPU parada entre dois."""
        return (self._ler().get("fim_gpu") or {}).get(nome)


class ExecutorNuvens:
    """Várias contas da Modal atrás do contrato de um executor só."""
    destino = "nuvem"
    nome = "modal"

    def __init__(self, contas: dict, ordem, livro: Livro, teto_usd: float = TETO_PADRAO_USD, agora=None):
        self.contas = dict(contas)                           # nome → ExecutorModal (cada um com a sua URL e chave)
        ordem = [n for n in (ordem or []) if n in self.contas]
        self.ordem = ordem + [n for n in self.contas if n not in ordem]
        self.livro, self.teto = livro, float(teto_usd)
        self.agora = agora or livro.agora
        self._entradas = {}
        self._sub = None                                     # o executor da conta do pedido atual
        self._em = None                                      # o pedido atual: conta, tarefa, workflow, entradas, início
        self._respondeu = None                               # a conta que respondeu no último no_ar
        self.limite_s = None
        self.ultimos_tempos, self.ultimos_avisos = {}, []
        self.manter_ate_liberar = True
        self.ao_trocar = None        # o agente põe aqui: a tarefa mudou de conta no meio da espera (reanota o pedido)
        # o que o dono decide na aba Admin do Camarim (ou no /nuvem do bot): o agente lê do Solo Bot (`aplicar`)
        self.escolha = "auto"        # auto | principal | reserva: a conta dos próximos pedidos, se estiver disponível
        self.tetos = {}              # teto do mês por conta, quando o dono muda sem mexer no .env
        self.relatar = None          # o agente põe aqui: manda o resumo das contas ao Solo Bot (para o /nuvem)

    # ── contas ──────────────────────────────────────────────────────
    @staticmethod
    def separar(tarefa: str) -> tuple:
        conta, _, bruto = (tarefa or "").rpartition(":")
        return (conta or "principal"), bruto

    def teto_de(self, nome: str) -> float:
        return float(self.tetos.get(nome) or self.teto)

    def disponiveis(self) -> list:
        return [n for n in self.ordem if self.livro.disponivel(n, self.teto_de(n))]

    def livres_agora(self) -> list:
        """As disponíveis, com a escolha manual na frente. Escolha esgotada: a ordem de sempre."""
        livres = self.disponiveis()
        if self.escolha in livres:
            livres.remove(self.escolha)
            livres.insert(0, self.escolha)
        return livres

    def aplicar(self, cfg: dict) -> bool:
        """A configuração que o dono deixou no Solo Bot (GET /api/render/nuvem/config). True = algo mudou. Vale para
        os próximos pedidos: o que já está na nuvem não muda de conta."""
        mudou = False
        escolha = (cfg or {}).get("escolha")
        escolha = escolha if escolha in self.contas else "auto"
        if escolha != self.escolha:
            log.info("Conta da nuvem: escolha %s (era %s)", escolha, self.escolha)
            self.escolha, mudou = escolha, True
        tetos = {}
        for n, v in ((cfg or {}).get("tetos") or {}).items():
            try:
                if n in self.contas and float(v) > 0:
                    tetos[n] = float(v)
            except (TypeError, ValueError):
                pass
        if tetos != self.tetos:
            log.info("Tetos das contas da nuvem: %s", tetos or "os do .env")
            self.tetos, mudou = tetos, True
        for n, serial in ((cfg or {}).get("liberar") or {}).items():
            try:
                if n in self.contas and self.livro.liberar(n, int(serial)):
                    log.info("Conta %s da nuvem marcada como disponível pelo dono", n)
                    mudou = True
            except (TypeError, ValueError):
                pass
        return mudou

    def _painel(self, nome: str):
        """O painel de uso da conta na Modal (só o link; o workspace vem do endereço do endpoint)."""
        try:
            host = urlparse(self.contas[nome].url).hostname or ""
        except (AttributeError, ValueError):
            return None
        workspace = host.split("--")[0] if "--" in host and host.endswith(".modal.run") else ""
        return f"https://modal.com/settings/{workspace}/usage" if workspace else None

    def resumo(self) -> dict:
        mes = self.livro.mes()
        contas = []
        for n in self.ordem:
            c = self.livro.conta(n)
            no_teto = c["usd"] - c["base_usd"] >= self.teto_de(n)
            fim = self.livro.fim_gpu(n)
            contas.append({"nome": n, "usd": round(c["usd"], 2), "pedidos": c["pedidos"], "gpu_s": round(c["gpu_s"]),
                           "esgotada": c["esgotada"] or no_teto,
                           "motivo": c["motivo"] or ("teto" if no_teto else ""),
                           "ate": virada(mes), "teto_usd": self.teto_de(n),
                           "ultimo_uso": datetime.fromtimestamp(fim, timezone.utc).isoformat(timespec="seconds") if fim else None,
                           "painel": self._painel(n)})
        livres = self.livres_agora()
        return {"mes": mes, "teto_usd": self.teto, "ordem": self.ordem, "contas": contas, "escolha": self.escolha,
                "proxima": livres[0] if livres else None,
                "em": datetime.fromtimestamp(self.agora(), timezone.utc).isoformat(timespec="seconds")}

    def informar(self) -> None:
        if self.relatar:
            try:
                self.relatar(self.resumo())
            except Exception:  # noqa: BLE001 — o resumo do /nuvem nunca atrapalha um pedido
                log.warning("Não consegui mandar o resumo das contas da nuvem ao Solo Bot", exc_info=True)

    def _esgotar(self, nome: str, motivo: str) -> None:
        log.warning("Conta %s da nuvem esgotada (%s): os pedidos vão para a próxima até o dia 1º", nome, motivo)
        self.livro.esgotar(nome, motivo)
        self.informar()

    def _sem_conta(self, detalhe: str = "") -> ErroComfy:
        return ErroComfy("as contas da nuvem (Modal) estão sem crédito este mês" + (f" ({detalhe})" if detalhe else "")
                         + ". A nuvem volta no dia 1º, ou aumentando o limite de gasto no painel da Modal.")

    # ── o contrato do executor ──────────────────────────────────────
    def no_ar(self) -> bool:
        """A primeira conta disponível que responde. Todas esgotadas: True, e o pedido falha com o aviso (e a oferta
        de refazer no PC), em vez de ficar parado na fila da nuvem."""
        livres = self.livres_agora()
        if not livres:
            return True
        for n in livres:
            if self.contas[n].no_ar():
                self._respondeu = n
                return True
        return False

    def vram_livre_gb(self):
        return None

    def enviar_imagem(self, conteudo: bytes, nome: str) -> str:
        self._entradas[f"input/solo_render/{nome}"] = conteudo
        return f"solo_render/{nome}"

    def por_arquivo(self, caminho: str, conteudo: bytes) -> bool:
        self._entradas[caminho] = conteudo
        return True

    def enfileirar(self, workflow: dict) -> str:
        entradas, self._entradas = self._entradas, {}
        self.ultimos_tempos, self.ultimos_avisos = {}, []
        livres = self.livres_agora()
        if self._respondeu in livres:                        # a que respondeu agora (a escolhida, se ela respondeu)
            livres.remove(self._respondeu)
            livres.insert(0, self._respondeu)
        if not livres:
            raise self._sem_conta()
        return self._enviar(livres[0], workflow, entradas, trocou=False)

    def _enviar(self, nome: str, workflow: dict, entradas: dict, trocou: bool) -> str:
        sub = self.contas[nome]
        sub.limite_s = self.limite_s
        for caminho, conteudo in entradas.items():
            sub.por_arquivo(caminho, conteudo)
        try:
            bruto = sub.enfileirar(workflow)
        except ErroComfy as e:
            if not falta_de_credito(str(e)):
                raise
            self._esgotar(nome, f"a Modal recusou: {e}"[:200])
            proxima = None if trocou else next((n for n in self.disponiveis() if n != nome), None)
            if not proxima:
                raise self._sem_conta(f"a conta {nome} recusou por crédito") from None
            log.info("A conta %s recusou por crédito; o mesmo pedido vai para a conta %s", nome, proxima)
            return self._enviar(proxima, workflow, entradas, trocou=True)
        self._sub = sub
        self._em = {"conta": nome, "tarefa": f"{nome}:{bruto}", "workflow": workflow, "entradas": entradas,
                    "inicio": self.agora(), "trocou": trocou}
        log.info("Pedido enviado à conta %s da nuvem", nome)
        return self._em["tarefa"]

    def retomar(self, tarefa: str) -> str:
        """A tarefa já estava na nuvem (o agente reiniciou): volta a esperá-la NA MESMA conta. Sem o workflow em mãos,
        uma recusa por crédito aqui não passa o pedido para a outra conta (ele falha com a oferta do PC)."""
        self._entradas, self.ultimos_tempos, self.ultimos_avisos = {}, {}, []
        nome, bruto = self.separar(tarefa)
        if nome not in self.contas:
            raise ErroComfy(f"a tarefa estava na conta {nome} da nuvem, que não está mais configurada")
        self._sub = self.contas[nome]
        self._sub.retomar(bruto)
        self._em = {"conta": nome, "tarefa": f"{nome}:{bruto}", "workflow": None, "entradas": None, "inicio": None,
                    "trocou": True}
        return self._em["tarefa"]

    @property
    def ultimo_progresso(self):
        """O progresso do pedido em curso, da conta que o está rodando."""
        return getattr(getattr(self, "_sub", None), "ultimo_progresso", None)

    def esperar(self, tarefa: str, limite_s: float, ao_progredir=None, intervalo=None, relogio=time.monotonic,
                dormir=time.sleep) -> dict:
        nome, bruto = self.separar(tarefa)
        sub = self.contas.get(nome)
        if not sub:
            raise ErroComfy(f"a tarefa estava na conta {nome} da nuvem, que não está mais configurada")
        self._sub = sub
        em = self._em if self._em and self._em["tarefa"] == f"{nome}:{bruto}" else None
        try:
            hist = sub.esperar(bruto, limite_s, ao_progredir, intervalo, relogio=relogio, dormir=dormir)
        except ErroComfy as e:
            self._somar(nome, em, None)                      # a GPU pode ter rodado: conta o pior caso
            if not falta_de_credito(str(e)):
                raise
            self._esgotar(nome, f"a Modal recusou: {e}"[:200])
            proxima = None if (not em or em["trocou"]) else next((n for n in self.disponiveis() if n != nome), None)
            if not proxima:
                raise self._sem_conta(f"a conta {nome} recusou por crédito") from None
            sub.interromper()                                # nada da conta esgotada fica pendurado
            log.info("A conta %s recusou por crédito no meio do pedido; ele vai para a conta %s", nome, proxima)
            nova = self._enviar(proxima, em["workflow"], em["entradas"], trocou=True)
            if self.ao_trocar:
                self.ao_trocar(nova)
            return self.esperar(nova, limite_s, ao_progredir, intervalo, relogio, dormir)
        self.ultimos_tempos = {**(sub.ultimos_tempos or {}), "conta": nome}
        self.ultimos_avisos = list(sub.ultimos_avisos or [])
        self._somar(nome, em or {"tarefa": f"{nome}:{bruto}", "inicio": None}, sub.ultimos_tempos or {})
        return hist

    def _somar(self, nome: str, em: dict, tempos) -> None:
        """Soma o custo do pedido no livro da conta e marca a conta esgotada se chegou no teto."""
        if not em:
            return
        agora = self.agora()
        parede = (agora - em["inicio"]) if em.get("inicio") else None
        if tempos and tempos.get("geracao_s") is not None:
            geracao = float(tempos.get("geracao_s") or 0)
            inicio_gpu = (em["inicio"] + float(tempos.get("fila_s") or 0)) if em.get("inicio") else agora - geracao
            anterior = self.livro.fim_gpu(nome)
            ociosa = (inicio_gpu - anterior) if anterior else 0.0
            usd, gpu_s = custo_estimado(tempos, parede, ociosa)
            fim = inicio_gpu + geracao
        else:
            if parede is None:
                return
            usd, gpu_s = custo_estimado(None, parede)
            fim = agora
        if not self.livro.somar(nome, em["tarefa"], usd, gpu_s, fim):
            return                                           # retomada de uma tarefa já somada
        c = self.livro.conta(nome)
        log.info("Conta %s da nuvem: este pedido ~US$ %.2f; no mês ~US$ %.2f de US$ %.2f", nome, usd, c["usd"],
                 self.teto_de(nome))
        if c["usd"] - c["base_usd"] >= self.teto_de(nome) and not c["esgotada"]:
            self._esgotar(nome, "teto")
        else:
            self.informar()

    def baixar(self, item: dict) -> bytes:
        if not self._sub:
            raise ErroComfy("nenhum pedido da nuvem para baixar")
        return self._sub.baixar(item)

    def ler_arquivo(self, caminho: str):
        return self._sub.ler_arquivo(caminho) if self._sub else None

    def liberar(self) -> None:
        if self._sub:
            self._sub.liberar()

    def interromper(self):
        if self._sub:
            if self._em and self._em.get("inicio"):
                self._somar(self._em["conta"], self._em, None)
            self._sub.interromper()


def criar(cfg: dict, pasta_dados) -> object:
    """O executor da nuvem a partir do config do agente: só a principal (como sempre) ou as duas contas."""
    from executor_modal import ExecutorModal
    folga = float(cfg.get("nuvem_arranque_s") or 900)
    principal = ExecutorModal(cfg["nuvem_url"], cfg["nuvem_chave"], folga_arranque_s=folga, manter_ate_liberar=True)
    if not (cfg.get("nuvem_url_2") and cfg.get("nuvem_chave_2")):
        return principal                                     # sem a reserva: exatamente como antes, sem livro nem teto
    reserva = ExecutorModal(cfg["nuvem_url_2"], cfg["nuvem_chave_2"], folga_arranque_s=folga, manter_ate_liberar=True)
    ordem = [n.strip().lower() for n in re.split(r"[,\s;]+", str(cfg.get("nuvem_ordem") or "")) if n.strip()]
    try:
        teto = float(str(cfg.get("nuvem_teto_usd") or TETO_PADRAO_USD).replace(",", "."))
    except ValueError:
        teto = TETO_PADRAO_USD
    return ExecutorNuvens({"principal": principal, "reserva": reserva}, ordem or list(CONTAS),
                          Livro(Path(pasta_dados) / "contas_nuvem.json"), teto)
