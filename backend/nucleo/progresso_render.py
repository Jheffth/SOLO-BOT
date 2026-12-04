# -*- coding: utf-8 -*-
"""O andamento de um pedido do Solo Render, como o Camarim e o bot mostram.

O agente informa o que o ComfyUI conta pelo websocket (etapa, pedaço, passo) e o Solo Bot guarda só o último valor.
Daqui sai um texto só, igual na fila do Camarim, no Estúdio, no editor e no /render do bot:

    Pedaço 5 de 8 · passo 4/6 · faltam ~6 min

- o tempo que falta vem da velocidade real do pedido (o agente calcula) e desconta o tempo desde o último aviso;
- mais de 3 min sem notícia: "Sem notícias da GPU há X min"; mais de 15 min: aviso com a opção de cancelar ou refazer;
- agente antigo ou pedido sem progresso real: a estimativa pelo tempo, que não para em 95% — passou do previsto, o
  texto diz "Demorando mais que o previsto · ainda rodando" com o tempo decorrido.

Nada aqui cita conta da nuvem, GPU usada ou custo: isso é só da aba Admin.
"""
import json
import logging
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional

import config
from database import RenderPedido

log = logging.getLogger("solobot.render")

SILENCIO_S = 180              # sem notícia há mais que isto: o texto avisa
PARADO_S = 900                # e há mais que isto: aviso claro, com a opção de cancelar ou refazer
CAMPOS = ("etapa", "pedaco", "pedacos", "passo", "passos", "lote", "lotes", "decorrido_s", "restante_s")
ETAPAS = {"preparando": "Preparando", "gerando": "Gerando", "finalizando": "Finalizando",
          # fases em lotes (a Versão HD e os decodificadores): o agente lê do terminal do ComfyUI "Decoding batch 41/85"
          "codificando": "Lendo o vídeo", "ampliando": "Ampliando", "decodificando": "Decodificando",
          "montando": "Montando o vídeo", "emendando": "Emendando o vídeo", "enviando": "Enviando",
          "reenviando": "Enviando de novo"}
EM_LOTES = ("codificando", "ampliando", "decodificando")


def _agora() -> datetime:
    return datetime.utcnow()


def guardar(p: RenderPedido, valor: int, info: Optional[dict], agora: datetime) -> None:
    """O aviso do agente: a porcentagem e, se ele tem o progresso real, onde o pedido está. Só o último valor fica."""
    p.progresso = max(0, min(100, int(valor or 0)))
    limpo = {c: info[c] for c in CAMPOS if info and info.get(c) is not None}
    if limpo.get("etapa"):
        limpo["etapa"] = str(limpo["etapa"])[:20]
        limpo["em"] = agora.isoformat()
        p.progresso_info = json.dumps(limpo, ensure_ascii=False)
        # o silêncio conta desde a última mensagem do ComfyUI, não desde este aviso do agente
        p.sinal_em = agora - timedelta(seconds=max(0.0, float(info.get("sem_sinal_s") or 0)))
    else:                                     # agente sem o progresso real: o aviso em si é a notícia
        p.progresso_info = None
        p.sinal_em = agora


def _info(p: RenderPedido) -> Optional[dict]:
    try:
        info = json.loads(p.progresso_info) if p.progresso_info else None
    except (TypeError, ValueError):
        return None
    return info if isinstance(info, dict) and info.get("etapa") else None


def tempo(segundos) -> str:
    """"40 s", "6 min", "1 h 20 min"."""
    s = max(0, int(round(float(segundos or 0))))
    if s < 60:
        return f"{s} s"
    minutos = int(round(s / 60))
    if minutos < 60:
        return f"{minutos} min"
    return f"{minutos // 60} h {minutos % 60:02d} min" if minutos % 60 else f"{minutos // 60} h"


def _falta(segundos) -> str:
    return "falta menos de 1 min" if segundos < 50 else f"faltam ~{tempo(segundos)}"


def soltar_parado(db, conta, pedido_id: int) -> bool:
    """O "Refazer" de um pedido parado: rodando e sem notícia há mais de 15 min, ele volta para a fila (como voltaria
    sozinho ao vencer a reserva). Se o agente ainda estiver com ele, o próximo aviso recebe 409 e ele interrompe a
    geração. True se soltou."""
    p = db.get(RenderPedido, int(pedido_id))
    andamento = situacao(p) if p and p.conta_id == conta.id else None
    if not andamento or andamento["alerta"] != "parado":
        return False
    p.status, p.progresso, p.reservado_ate = "pendente", 0, None
    p.progresso_info = p.sinal_em = p.iniciado_em = None
    db.commit()
    log.info("Pedido #%s estava parado (sem notícia há %s s): voltou para a fila a pedido do dono", p.id, andamento["sem_sinal_s"])
    return True


def estimativa_do_manifesto(p: RenderPedido) -> Optional[int]:
    """Segundos previstos pelo manifesto do workflow que roda no destino do pedido: `tempo_fixo_s` mais
    `tempo_por_segundo_video_s` vezes a duração (workflows cujo tempo cresce com o vídeo) ou, sem ele, o
    `tempo_estimado_s`. Na Versão HD a duração é a do vídeo inteiro que ela refaz."""
    from nucleo import fila_render
    try:
        nome = fila_render.workflow_do_destino(p.workflow, fila_render._destino(p), p.comando) or p.workflow
        duracao = p.duracao or (p.video_total if p.comando == fila_render.HD else None)
        return previsao(str(nome), duracao)
    except (ValueError, TypeError):
        return None


def previsao(workflow: str, duracao=None) -> Optional[int]:
    """Segundos previstos para `workflow` gerar um vídeo de `duracao` segundos, pelo manifesto dele (ou None)."""
    try:
        m = json.loads((Path(config.RENDER_WORKFLOWS_DIR) / workflow / "manifesto.json").read_text(encoding="utf-8-sig"))
        por_segundo = m.get("tempo_por_segundo_video_s")
        if por_segundo and duracao:
            return max(1, int(round(float(m.get("tempo_fixo_s") or 0) + float(por_segundo) * float(duracao))))
        return int(m["tempo_estimado_s"]) if m.get("tempo_estimado_s") else None
    except (OSError, ValueError, TypeError, KeyError):
        return None


def situacao(p: RenderPedido, estimado_s: Optional[int] = None, agora: Optional[datetime] = None) -> Optional[dict]:
    """O andamento de um pedido que está rodando (None nos outros estados):
    {porcento, texto, real, etapa, pedaco, pedacos, passo, passos, lote, lotes, decorrido_s, restante_s, sem_sinal_s,
    alerta, atrasado}.
    `alerta`: None | "silencio" (mais de 3 min sem notícia) | "parado" (mais de 15: cancelar ou refazer).
    `estimado_s`: a previsão de quem chama (a média da conta); sem ela, vale a do manifesto."""
    if not p or p.status != "rodando":
        return None
    agora = agora or _agora()
    info = _info(p)
    decorrido = max(0, int((agora - p.iniciado_em).total_seconds())) if p.iniciado_em else None
    sem_sinal = max(0, int((agora - p.sinal_em).total_seconds())) if p.sinal_em else None
    s = {"porcento": max(0, min(99, int(p.progresso or 0))), "texto": "Rodando", "real": bool(info),
         "etapa": (info or {}).get("etapa"), "pedaco": None, "pedacos": None, "passo": None, "passos": None,
         "lote": None, "lotes": None,
         "decorrido_s": decorrido, "restante_s": None, "sem_sinal_s": sem_sinal, "alerta": None, "atrasado": False}
    partes = []
    if info:
        for campo in ("pedaco", "pedacos", "passo", "passos", "lote", "lotes"):
            s[campo] = int(info[campo]) if isinstance(info.get(campo), (int, float)) else None
        etapa = s["etapa"]
        varios = (s["pedacos"] or 0) > 1 and s["pedaco"]
        if etapa == "gerando" and s["pedaco"]:
            if varios:
                partes.append(f"Pedaço {s['pedaco']} de {s['pedacos']}")
            if s["passos"]:
                partes.append(("passo" if partes else "Passo") + f" {s['passo'] or 0}/{s['passos']}")
        elif etapa in EM_LOTES or etapa == "montando":
            # "Decodificando 41/85"; num workflow com laço, o pedaço vem na frente ("Pedaço 3 de 6 · decodificando")
            nome = ETAPAS[etapa] + (f" {s['lote']}/{s['lotes']}" if s["lote"] and s["lotes"] else "")
            if varios and s["pedaco"] < s["pedacos"]:
                partes.append(f"Pedaço {s['pedaco']} de {s['pedacos']}")
                nome = nome[0].lower() + nome[1:]
            partes.append(nome)
        if not partes:
            partes.append(ETAPAS.get(etapa, "Rodando"))
        if isinstance(info.get("restante_s"), (int, float)):
            try:
                idade = max(0.0, (agora - datetime.fromisoformat(info["em"])).total_seconds())
            except (KeyError, TypeError, ValueError):
                idade = 0.0
            s["restante_s"] = max(0, int(info["restante_s"] - idade))
            partes.append(_falta(s["restante_s"]))
    else:
        previsto = estimado_s or estimativa_do_manifesto(p)
        if decorrido is not None and previsto:
            if decorrido <= previsto:
                s["porcento"] = int(90 * decorrido / previsto)
                s["restante_s"] = max(1, int(previsto - decorrido))
                partes = ["Gerando", _falta(s["restante_s"]) + " (estimativa)"]
            else:                             # passou do previsto: a barra segue andando, cada vez mais devagar
                s["atrasado"] = True
                s["porcento"] = min(99, int(90 + 9 * (1 - previsto / decorrido)))
                partes = ["Demorando mais que o previsto", "ainda rodando", f"há {tempo(decorrido)}"]
        elif decorrido is not None:
            partes = [f"Rodando há {tempo(decorrido)}"]
        else:                                 # pedido de antes desta mudança: só a porcentagem que o agente mandou
            partes = ["Rodando"]
            if previsto:
                s["restante_s"] = max(1, round(previsto * (100 - s["porcento"]) / 100))
    if sem_sinal is not None and sem_sinal >= SILENCIO_S:
        s["alerta"] = "parado" if sem_sinal >= PARADO_S else "silencio"
        s["restante_s"] = None
        aviso = f"Sem notícias da GPU há {tempo(sem_sinal)}"
        if s["alerta"] == "parado":
            partes = [aviso, "você pode cancelar ou refazer"]
        else:
            onde = [x for x in partes if x.lower().startswith(("pedaço", "passo", "decodificando", "ampliando", "lendo o vídeo"))]
            partes = [aviso] + onde
    from nucleo import continuar_partes
    cena = continuar_partes.parte_de(p)           # /continuar em partes: "Parte 2 de 3" na frente do andamento
    s["parte"], s["partes"] = cena if cena else (None, None)
    if cena:
        partes.insert(0, f"Parte {cena[0]} de {cena[1]}")
    s["texto"] = " · ".join(partes)
    return s
