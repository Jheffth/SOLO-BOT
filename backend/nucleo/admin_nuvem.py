# -*- coding: utf-8 -*-
"""A parte do dono: as contas da Modal, o estado dos servidores e a escolha manual de conta (aba Admin do Camarim e
/nuvem no bot). Só a conta administradora chega aqui (`Conta.admin`, ligado por ADMIN_EMAILS no .env do servidor).

O livro de gasto e a trava de crédito continuam no agente da nuvem (tools/solo_render/contas_nuvem.py); o servidor
guarda só o que o dono decide e o agente lê a cada pedido (`config_para_agente`):
  - a escolha manual: "auto" (padrão), "principal" ou "reserva";
  - o teto de cada conta, quando o dono muda sem mexer no .env;
  - "marcar como disponível": um número que sobe a cada pedido; o agente aplica uma vez cada um.
Mais o histórico curto das trocas de conta (as manuais e as que o agente fez sozinho, vistas no resumo que ele manda).

Nada de custo ou de conta sai por outra rota: as do Estúdio só sabem `admin: true|false` (RENDER.md, "Aba Admin").
"""
import json
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional

from sqlalchemy import func
from sqlalchemy.orm import Session

import config
from database import RenderPedido

CONTAS = ("principal", "reserva")
ESCOLHAS = ("auto",) + CONTAS
HISTORICO_MAX = 30
ONLINE_S = 150                      # sem contato por mais que isso, o agente conta como fora do ar
TETO_MAX = 1000.0
_SINAIS = {}                        # destino → {"em": datetime, "comfy": bool|None}: o último contato de cada agente
# O custo previsto de um pedido da nuvem (só sai daqui, para a aba Admin): os segundos previstos pelo manifesto vezes o
# que a Modal cobra por segundo de contêiner ligado (GPU RTX PRO 6000 + CPU + memória: US$ 0,00098/s nas medidas de
# 04/12/2026), mais a janela em que a GPU fica ligada depois do pedido. É estimativa: a conta oficial é a da Modal.
CUSTO_NUVEM_USD_S = 0.001
JANELA_OCIOSA_S = 60


def custo_previsto(p: RenderPedido) -> dict:
    """{"estimado_s", "custo_usd"} de um pedido da nuvem, ou {} se o manifesto não diz quanto ele leva."""
    from nucleo import progresso_render
    try:
        segundos = progresso_render.estimativa_do_manifesto(p)
    except Exception:  # noqa: BLE001 — o painel não cai por causa da previsão
        segundos = None
    if not segundos:
        return {}
    return {"estimado_s": int(segundos), "custo_usd": round((segundos + JANELA_OCIOSA_S) * CUSTO_NUVEM_USD_S, 2)}


def _arquivo() -> Path:
    return Path(config.RENDER_DIR) / "nuvem_admin.json"


def _ler() -> dict:
    try:
        dados = json.loads(_arquivo().read_text(encoding="utf-8"))
        if isinstance(dados, dict):
            return dados
    except (OSError, ValueError):
        pass
    return {}


def _gravar(dados: dict) -> None:
    dados["historico"] = (dados.get("historico") or [])[-HISTORICO_MAX:]
    alvo = _arquivo()
    alvo.parent.mkdir(parents=True, exist_ok=True)
    parcial = alvo.with_suffix(".parcial")
    parcial.write_text(json.dumps(dados, ensure_ascii=False), encoding="utf-8")
    parcial.replace(alvo)


def _agora_iso() -> str:
    return datetime.utcnow().isoformat(timespec="seconds") + "Z"


def _registrar(dados: dict, de: Optional[str], para: Optional[str], motivo: str, quem: str) -> None:
    dados.setdefault("historico", []).append({"em": _agora_iso(), "de": de, "para": para, "motivo": motivo, "quem": quem})


def escolha() -> str:
    e = _ler().get("escolha")
    return e if e in ESCOLHAS else "auto"


def tetos() -> dict:
    return {n: float(v) for n, v in (_ler().get("tetos") or {}).items() if n in CONTAS}


def config_para_agente() -> dict:
    """O que o agente da nuvem lê antes de escolher a conta (GET /api/render/nuvem/config)."""
    dados = _ler()
    return {"escolha": escolha(), "tetos": tetos(),
            "liberar": {n: int(v) for n, v in (dados.get("liberar") or {}).items() if n in CONTAS}}


# ── O resumo que o agente manda (o livro dele) ──────────────────────
def ler_resumo() -> Optional[dict]:
    try:
        resumo = json.loads((Path(config.RENDER_DIR) / "nuvem_contas.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return resumo if isinstance(resumo, dict) else None


def _conta_do_resumo(resumo: Optional[dict], nome: str) -> dict:
    for c in (resumo or {}).get("contas") or []:
        if isinstance(c, dict) and c.get("nome") == nome:
            return c
    return {}


def ao_receber_resumo(anterior: Optional[dict], novo: dict) -> None:
    """Uma troca que o agente fez sozinho (a conta da vez mudou porque a anterior esgotou) entra no histórico."""
    de, para = (anterior or {}).get("proxima"), novo.get("proxima")
    if not anterior or de == para or not de:
        return
    saiu = _conta_do_resumo(novo, de)
    if not saiu.get("esgotada"):
        return                                   # a troca foi a escolha manual, que já está no histórico
    motivo = "teto" if saiu.get("motivo") == "teto" else "recusa por crédito"
    dados = _ler()
    _registrar(dados, de, para, motivo, "automático")
    _gravar(dados)


# ── O que o dono decide ─────────────────────────────────────────────
def escolher(nova: str, quem: str) -> str:
    """A conta dos próximos pedidos de nuvem. Um pedido em andamento nunca muda de conta (o agente só olha isto ao
    mandar um pedido novo). Devolve o aviso para a tela, ou ""."""
    if nova not in ESCOLHAS:
        raise ValueError("Use auto, principal ou reserva.")
    dados = _ler()
    antes = dados.get("escolha") if dados.get("escolha") in ESCOLHAS else "auto"
    if antes != nova:
        dados["escolha"] = nova
        _registrar(dados, antes, nova, "escolha manual", quem)
        _gravar(dados)
    if nova == "auto":
        return ""
    c = _conta_do_resumo(ler_resumo(), nova)
    if c.get("esgotada") and not _mes_virou(ler_resumo()):
        return (f"A conta {nova} está esgotada: enquanto estiver, os pedidos não vão para ela e seguem a ordem automática. "
                "Marque como disponível quando houver crédito.")
    return ""


def liberar(nome: str, quem: str) -> None:
    """"Marcar como disponível": o agente tira a marca de esgotada e o teto volta a contar a partir do gasto de agora."""
    if nome not in CONTAS:
        raise ValueError("Conta desconhecida.")
    dados = _ler()
    dados.setdefault("liberar", {})[nome] = int((dados.get("liberar") or {}).get(nome) or 0) + 1
    _registrar(dados, None, nome, "marcada como disponível", quem)
    _gravar(dados)


def ajustar_teto(nome: str, valor: float, quem: str) -> None:
    if nome not in CONTAS:
        raise ValueError("Conta desconhecida.")
    if not (0 < float(valor) <= TETO_MAX):
        raise ValueError(f"O teto vai de US$ 0,01 a US$ {TETO_MAX:.0f}.")
    dados = _ler()
    dados.setdefault("tetos", {})[nome] = round(float(valor), 2)
    _registrar(dados, None, nome, f"teto do mês ajustado para US$ {float(valor):.2f}".replace(".", ","), quem)
    _gravar(dados)


# ── Os agentes: último contato (sem acordar GPU nenhuma) ────────────
def sinal(destino: str, comfy: Optional[bool] = None) -> None:
    """O agente deste destino falou com o servidor agora. `comfy`: o ComfyUI do PC respondeu (o agente do PC só pede
    pedido com ele no ar; com ele fora, manda POST /api/render/sinal com comfy=false)."""
    if destino not in ("local", "nuvem"):
        return
    atual = _SINAIS.get(destino) or {}
    _SINAIS[destino] = {"em": datetime.utcnow(), "comfy": comfy if comfy is not None else atual.get("comfy")}


def _agente(db: Session, destino: str) -> dict:
    s = _SINAIS.get(destino) or {}
    em = s.get("em")
    rodando = (db.query(RenderPedido).filter(RenderPedido.status == "rodando",
                                             func.coalesce(RenderPedido.destino, "local") == destino)
               .order_by(RenderPedido.id).all())
    agente = {"online": bool(em and datetime.utcnow() - em < timedelta(seconds=ONLINE_S)),
              "ultimo_contato": em.isoformat(timespec="seconds") + "Z" if em else None,
              "pedidos": [{"id": p.id, "comando": p.comando, "workflow": p.workflow, "progresso": p.progresso,
                           **(custo_previsto(p) if destino == "nuvem" else {})} for p in rodando]}
    if destino == "local":
        agente["comfy"] = s.get("comfy")
    else:                                # o que ainda vai rodar na nuvem, com o tempo e o custo previstos
        na_fila = (db.query(RenderPedido).filter(RenderPedido.status == "pendente", RenderPedido.destino == "nuvem")
                   .order_by(RenderPedido.id).limit(10).all())
        agente["na_fila"] = [{"id": p.id, "comando": p.comando, "workflow": p.workflow, **custo_previsto(p)} for p in na_fila]
    return agente


def _mes_virou(resumo: Optional[dict]) -> bool:
    return bool(resumo) and resumo.get("mes") != datetime.utcnow().strftime("%Y-%m")


def painel(db: Session) -> dict:
    """Tudo o que a aba Admin mostra. Só leitura: nada aqui fala com a Modal."""
    resumo = ler_resumo()
    virou = _mes_virou(resumo)
    escolhida, teto_env = escolha(), float((resumo or {}).get("teto_usd") or 0)
    contas = []
    for nome in ((resumo or {}).get("ordem") or list(CONTAS)):
        c = _conta_do_resumo(resumo, nome)
        if not c:
            continue
        contas.append({"nome": nome, "gasto_usd": 0.0 if virou else float(c.get("usd") or 0),
                       "teto_usd": float(c.get("teto_usd") or teto_env),
                       "pedidos": 0 if virou else int(c.get("pedidos") or 0),
                       "esgotada": bool(c.get("esgotada")) and not virou,
                       "motivo": "" if virou else (c.get("motivo") or ""),
                       "ate": c.get("ate"), "ultimo_uso": None if virou else c.get("ultimo_uso"),
                       "painel": c.get("painel") if str(c.get("painel") or "").startswith("https://modal.com/") else None,
                       "escolhida_agora": nome == (resumo or {}).get("proxima") and not virou})
    if virou and contas:
        ordem = [c["nome"] for c in contas]
        vez = escolhida if escolhida in ordem else ordem[0]
        for c in contas:
            c["escolhida_agora"] = c["nome"] == vez
    pendentes = dict(db.query(func.coalesce(RenderPedido.destino, "local"), func.count(RenderPedido.id))
                     .filter(RenderPedido.status == "pendente").group_by(func.coalesce(RenderPedido.destino, "local")).all())
    dados = _ler()
    return {"duas_contas": bool(contas), "contas": contas, "escolha": escolhida,
            "resumo_em": (resumo or {}).get("em"), "mes": (resumo or {}).get("mes"),
            "servidores": {"pc": _agente(db, "local"), "nuvem": _agente(db, "nuvem")},
            "fila": {"local": int(pendentes.get("local") or 0), "nuvem": int(pendentes.get("nuvem") or 0)},
            "historico": list(reversed((dados.get("historico") or [])[-HISTORICO_MAX:]))[:15],
            "cenas": _cenas(db),                 # /continuar em partes: quantas gerações cada pedido usou
            "agora": _agora_iso(), "online_s": ONLINE_S}


def _cenas(db: Session) -> list:
    try:
        from nucleo import continuar_partes
        return continuar_partes.cenas_recentes(db)
    except Exception:  # noqa: BLE001 — o painel não cai por causa desta lista
        import logging
        logging.getLogger("solobot.render").exception("Admin: não consegui listar os /continuar em partes")
        return []


def limpar_sinais() -> None:
    """Para os testes."""
    _SINAIS.clear()
