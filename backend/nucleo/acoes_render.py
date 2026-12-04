# -*- coding: utf-8 -*-
"""As ações do Solo Render que o Solo Camarim oferece, lidas dos manifestos dos workflows.

Cada pasta de `tools/solo_render/workflows/` tem um `manifesto.json`. A tela não guarda mais uma lista fixa de botões:
ela pergunta aqui o que existe e o que cada ação pede (foto base, vídeo, texto, duração). Um workflow novo aparece no
Camarim sem tela nova.

De onde sai cada ação:
- do bloco `"acoes"` do manifesto, quando ele existe (um workflow pode servir vários comandos: o de vídeo serve
  Animar, Estender, Continuar e Corte de câmera);
- sem o bloco, de uma ação só, deduzida dos `campos`: `imagem` pede a foto base, `video_entrada` pede um vídeo,
  `texto` pede o texto e `duracao` traz os limites.

Como cada ação é executada (`como`): "acao" (o comando de sempre, por /estudio/acao), "pessoa" (/estudio/pessoa),
"danca" (/estudio/danca) ou "workflow" (um workflow que o Solo Bot ainda não conhece por comando: /estudio/workflow).
"""
import json
import logging
from pathlib import Path
from typing import Optional

from sqlalchemy import func
from sqlalchemy.orm import Session

import config
from database import Conta, RenderPedido
from nucleo import fila_render

log = logging.getLogger("solobot.render")

# Workflows que só servem a etapas internas ou a comandos de prompt (não são ações do Estúdio).
INTERNOS = ("corte_quadro", "video_quadro_final")
VIDEO = ("video_ref", "video_ref_latente", "video_mystic")
ICONES = {"animafoto": "animar", "estender": "estender", "continuar": "continuar", "corte": "camera", "fotoedit": "editar",
          "addperson": "pessoa", "danca": "danca", "danca2": "danca"}
NOMES = {"animafoto": "Animar", "estender": "Estender", "continuar": "Continuar", "corte": "Corte de câmera",
         "fotoedit": "Editar foto", "addperson": "Adicionar pessoa", "danca": "Dançar", "danca2": "Dançar (Animate 2)", "removeroupa": "Remover roupa"}
COMO = {"addperson": "pessoa", "danca": "danca", "danca2": "danca"}      # o Animate 2 usa o mesmo modal do Dançar
ORDEM = ("animafoto", "estender", "continuar", "corte", "fotoedit", "addperson", "danca", "danca2")     # depois, os workflows novos
BASE = {"estender": "video", "continuar": "video", "corte": "video"}       # partem do vídeo base, não da foto base
# Dancinha: segundos de espera = fixo + por segundo de vídeo (RENDER.md, "Custos": 5 s levam ~1110 s no PC; na nuvem,
# ~107 s com a GPU quente e ~213 s com ela fria).
POR_SEGUNDO = {"danca": {"local": (0, 222), "nuvem": (60, 25)},
               # Animate 2 em 720x1280 (teste de 02/12/2026): 5 s de vídeo levaram 449 s de geração na nuvem
               "danca2": {"nuvem": (60, 90)}}
# Custo da nuvem não sai mais nas ações (03/12/2026): o Camarim vai ser vendido e custo é do dono (aba Admin).


def pasta() -> Path:
    return Path(config.RENDER_WORKFLOWS_DIR)


def manifestos() -> list:
    """Os manifestos que estão na pasta de workflows, em ordem de nome. Manifesto ilegível é pulado (e registrado)."""
    lidos = []
    raiz = pasta()
    if not raiz.is_dir():
        return lidos
    for alvo in sorted(raiz.glob("*/manifesto.json")):
        try:
            m = json.loads(alvo.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            log.warning("Manifesto ilegível: %s", alvo)
            continue
        if isinstance(m, dict) and isinstance(m.get("campos"), list):
            m.setdefault("id", alvo.parent.name)
            lidos.append(m)
    return lidos


def _campo(m: dict, tipo: str) -> Optional[dict]:
    return next((c for c in m["campos"] if isinstance(c, dict) and c.get("tipo") == tipo), None)


def _deduzida(m: dict) -> dict:
    """A ação de um manifesto sem o bloco "acoes": o que os campos dele pedem."""
    texto = next((c for c in m["campos"] if isinstance(c, dict) and c.get("tipo") == "texto" and c.get("id") == "positivo"), None)
    comando = str(m.get("comando") or "").strip().lstrip("/").lower() or m["id"]
    return {"comando": comando,
            "pede": {"base": "foto" if _campo(m, "imagem") else None, "video": bool(_campo(m, "video_entrada")), "foto": False,
                     "texto": "nao" if not texto else "obrigatorio" if texto.get("obrigatorio") else "opcional",
                     "duracao": bool(_campo(m, "duracao"))}}


def _duracao(m: dict) -> Optional[dict]:
    c = _campo(m, "duracao")
    if not c:
        return None
    return {"min": int(c.get("min") or config.RENDER_VIDEO_MIN_S), "max": int(c.get("max") or config.RENDER_VIDEO_MAX_S),
            "padrao": int(c.get("padrao") or config.RENDER_VIDEO_PADRAO_S)}


def _media(db: Session, conta: Conta, comando: str, destino: str) -> Optional[int]:
    media = db.query(func.avg(RenderPedido.segundos)).filter(
        RenderPedido.conta_id == conta.id, RenderPedido.status == "pronto", RenderPedido.comando == comando,
        RenderPedido.segundos.isnot(None), RenderPedido.segundos > 0,
        func.coalesce(RenderPedido.destino, "local") == destino).scalar()
    return int(round(media)) if media else None


def _estimativa(db: Session, conta: Conta, comando: str, m: dict, todos: dict) -> dict:
    """Segundos previstos em cada destino: a média do que a conta já gerou ali; sem histórico, o número do manifesto."""
    saida = {}
    if fila_render.so_nuvem(m["id"]):                  # só roda na nuvem: o tempo do manifesto é o de lá, e no PC não há
        declarado = m.get("tempo_estimado_s")
        return {"local": None, "nuvem": _media(db, conta, comando, "nuvem") or (int(declarado) if declarado else None)}
    for destino in fila_render.DESTINOS:
        do_destino = todos.get(fila_render.workflow_do_destino(m["id"], destino, comando), m)
        declarado = do_destino.get("tempo_estimado_s") if (destino == "local" or do_destino is not m) else None
        saida[destino] = _media(db, conta, comando, destino) or (int(declarado) if declarado else None)
    return saida


def listar(db: Session, conta: Conta) -> list:
    """As ações que o Camarim pode oferecer agora, na ordem dos workflows."""
    todos = {m["id"]: m for m in manifestos()}
    variantes = fila_render.variantes_da_nuvem()
    de_prompt = set(fila_render.WORKFLOWS.values())
    saida, vistos = [], set()
    for m in todos.values():
        if m["id"] in variantes or m["id"] in INTERNOS or m.get("interno") is True:   # "interno" no manifesto: etapa de outro fluxo (ex.: pose_casal, do Story)
            continue
        blocos = m.get("acoes") if isinstance(m.get("acoes"), list) and m.get("acoes") else [_deduzida(m)]
        for bloco in blocos:
            if not isinstance(bloco, dict) or not bloco.get("comando"):
                continue
            comando = str(bloco["comando"]).strip().lstrip("/").lower()
            conhecido = fila_render.EDICOES.get(comando)
            if conhecido:
                if conhecido[0] != m["id"]:            # este comando roda em outro workflow (ex.: o de vídeo escolhido)
                    continue
                chave, como = comando, COMO.get(comando, "acao")
            elif m["id"] in de_prompt or m["id"] in VIDEO:
                continue                              # workflow de prompt ou de vídeo que não é o escolhido
            else:
                chave, como = f"wf:{m['id']}", "workflow"
            if chave in vistos:
                continue
            vistos.add(chave)
            deduzida = _deduzida(m)["pede"]
            pede = {**deduzida, **(bloco.get("pede") if isinstance(bloco.get("pede"), dict) else {})}
            estimado = _estimativa(db, conta, comando if conhecido else "workflow", m, todos)
            if m["id"] == fila_render.HD_WORKFLOW:     # a Versão HD: o tempo é o do vídeo base atual, pela duração dele
                from nucleo import progresso_render
                video = fila_render.video_base_atual(db, conta)
                previsto = progresso_render.previsao(m["id"], fila_render._total(video)) if video else None
                estimado = {"local": None, "nuvem": previsto or estimado.get("nuvem")}
            if "base" not in (bloco.get("pede") or {}) and comando in BASE:
                pede["base"] = BASE[comando]
            saida.append({"id": chave, "comando": comando, "workflow": m["id"], "como": como,
                          "nome": str(bloco.get("nome") or NOMES.get(comando) or m.get("nome") or m["id"])[:60],
                          "descricao": str(bloco.get("descricao") or m.get("nome") or "")[:200],
                          "icone": str(bloco.get("icone") or ICONES.get(comando) or "acao")[:20],
                          "tipo": m.get("tipo") or "imagem", "pede": pede, "duracao": _duracao(m) if pede.get("duracao") else None,
                          # só na nuvem: a tela trava o seletor PC/Nuvem em Nuvem e explica por quê
                          "so_nuvem": fila_render.so_nuvem(m["id"]),
                          "so_nuvem_dica": fila_render.aviso_so_nuvem(m["id"]),
                          "estimado_s": estimado,
                          "por_segundo": {d: {"fixo": v[0], "cada": v[1]} for d, v in POR_SEGUNDO.get(comando, {}).items()} or None})
    return sorted(saida, key=lambda a: ORDEM.index(a["id"]) if a["id"] in ORDEM else len(ORDEM))


def do_workflow(workflow: str) -> Optional[dict]:
    """A ação "workflow" (genérica) de um workflow, ou None se ele não é oferecido assim."""
    m = next((x for x in manifestos() if x["id"] == workflow), None)
    if not m or m.get("interno") is True or m["id"] in fila_render.variantes_da_nuvem() or m["id"] in INTERNOS + VIDEO \
            or m["id"] in fila_render.WORKFLOWS.values() or any(v[0] == m["id"] for v in fila_render.EDICOES.values()):
        return None
    bloco = (m.get("acoes") or [None])[0] if isinstance(m.get("acoes"), list) else None
    deduzida = _deduzida(m)
    pede = {**deduzida["pede"], **((bloco or {}).get("pede") if isinstance((bloco or {}).get("pede"), dict) else {})}
    return {"workflow": m["id"], "tipo": m.get("tipo") or "imagem", "pede": pede, "duracao": _duracao(m)}
