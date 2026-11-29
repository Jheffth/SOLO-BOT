# -*- coding: utf-8 -*-
"""Solo Render: a fila de fotos que o ComfyUI do PC gera sozinho. Plano completo em RENDER.md.

Fluxo:
  1. A Bella cria um /promptmodelo e o acervo_prompts salva no Solo Prompts (que devolve o id do prompt).
  2. Com /autorender ligado, `enfileirar` grava um RenderPedido "pendente".
  3. O agente do PC (tools/solo_render) chama /api/render/proximo, roda o workflow e devolve a foto.
  4. `concluir` repassa a foto ao Solo Prompts (vira a capa do prompt) e avisa no chat de onde veio o pedido.

O PC é quem busca o trabalho: o ComfyUI nunca fica exposto, e com o PC desligado os pedidos só esperam
(até RENDER_VALIDADE_DIAS; depois são descartados para não acumular).
"""
import logging
import re
import unicodedata
from datetime import datetime, timedelta
from typing import Optional, Tuple

from sqlalchemy.orm import Session

import config
from database import Conta, RenderPedido, SessionLocal

log = logging.getLogger("solobot.render")

# Categoria do prompt → pasta do workflow em tools/solo_render/workflows/. Só o /promptmodelo, por enquanto.
WORKFLOWS = {"modelo": "modelo"}
SEPARADOR_NEGATIVO = "\n\nNegative prompt: "
ESTADOS_ABERTOS = ("pendente", "rodando")


class ErroRender(Exception):
    """Algo que o agente ou a pessoa precisa saber, em português."""


def _agora() -> datetime:
    return datetime.utcnow()


def _sem_acento(texto: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", texto) if not unicodedata.combining(c))


# ── Liga e desliga ──────────────────────────────────────────────────
def ligado(conta) -> bool:
    """Só o Arquiteto, por enquanto (decisão de 29/11/2026), e só com /autorender ligado."""
    return bool(getattr(conta, "admin", False) and getattr(conta, "render_auto", False))


def alternar(db: Session, conta: Conta, argumento: str = "") -> str:
    """/autorender [ligar|desligar|status]"""
    if not conta.admin:
        return "🔒 A foto automática pelo ComfyUI é só do Arquiteto, por enquanto."
    arg = _sem_acento((argumento or "").strip().lower())
    atual = bool(conta.render_auto)
    if arg in ("status", "estado", "?", "ver"):
        novo = atual
    elif arg == "":
        novo = not atual
    elif arg in ("ligar", "liga", "on", "ligado", "ativar", "ativa", "sim", "1"):
        novo = True
    elif arg in ("desligar", "desliga", "off", "desligado", "desativar", "desativa", "nao", "0"):
        novo = False
    else:
        return "Use `/autorender` para alternar, ou `/autorender ligar`, `/autorender desligar` e `/autorender status`."
    if novo != atual:
        conta.render_auto = novo
        db.commit()
    if not novo:
        return "🎨 Foto automática *desligada*: o `/promptmodelo` volta a salvar só o texto no Solo Prompts."
    aviso = "" if config.RENDER_TOKEN else "\n⚠️ Falta `RENDER_TOKEN` no .env do servidor: os pedidos ficam na fila até ele existir."
    return ("🎨 Foto automática *ligada*: cada `/promptmodelo` salvo no Solo Prompts vai para o ComfyUI do PC, "
            "e a foto pronta vira a capa do prompt e chega aqui no chat. Veja a fila com `/render`." + aviso)


# ── Entrada na fila ─────────────────────────────────────────────────
def separar(texto: str) -> Tuple[str, Optional[str]]:
    """(positivo, negativo). Prompt no formato ComfyUI traz 'Negative prompt:'; o normal vai inteiro."""
    texto = (texto or "").strip()
    if SEPARADOR_NEGATIVO in texto:
        positivo, negativo = texto.split(SEPARADOR_NEGATIVO, 1)
        return positivo.strip(), (negativo.strip() or None)
    return texto, None


def _tem_termo_de_menor(texto: str) -> bool:
    from nucleo import comfy
    return bool(comfy._MENORES.search(texto or ""))


def enfileirar(conta_id: int, categoria: str, prompt_solo_id, usuario_solo_id, titulo: str, texto: str,
               canal: Optional[str] = None, criado: bool = True) -> Optional[int]:
    """Cria o pedido (abre a própria sessão: roda na thread do acervo). Devolve o id, ou None se não entrou.

    Nunca levanta erro: a fila jamais atrapalha o salvamento do prompt.
    """
    workflow = WORKFLOWS.get(categoria)
    if not workflow or not prompt_solo_id or not usuario_solo_id or not (texto or "").strip():
        return None
    if not criado:                    # o Solo Prompts já tinha este texto: não gera outra foto para ele
        log.info("Render não enfileirado: prompt %s já existia no Solo Prompts", prompt_solo_id)
        return None
    positivo, negativo = separar(texto)
    if _tem_termo_de_menor(positivo):
        log.warning("Render recusado: o prompt %s tem termos que sugerem menor de idade", prompt_solo_id)
        return None
    db = SessionLocal()
    try:
        conta = db.get(Conta, conta_id)
        if not conta or not ligado(conta):
            return None
        pedido = RenderPedido(conta_id=conta_id, workflow=workflow, prompt_solo_id=str(prompt_solo_id)[:64],
                              usuario_solo_id=str(usuario_solo_id)[:64], titulo=(titulo or "")[:120] or None,
                              positivo=positivo, negativo=negativo, canal=(canal or None) and canal[:16])
        db.add(pedido)
        db.commit()
        log.info("Render enfileirado #%s (%s) para o prompt %s", pedido.id, workflow, prompt_solo_id)
        return pedido.id
    except Exception:  # noqa: BLE001
        db.rollback()
        log.exception("Falha ao enfileirar o render do prompt %s", prompt_solo_id)
        return None
    finally:
        db.close()


# ── O lado do agente ────────────────────────────────────────────────
def descartar_antigos(db: Session) -> int:
    """Pedidos abertos mais velhos que RENDER_VALIDADE_DIAS viram 'cancelado' (o PC ficou desligado demais)."""
    limite = _agora() - timedelta(days=config.RENDER_VALIDADE_DIAS)
    velhos = (db.query(RenderPedido)
              .filter(RenderPedido.status.in_(ESTADOS_ABERTOS), RenderPedido.criado_em < limite).all())
    for p in velhos:
        p.status, p.erro, p.reservado_ate = "cancelado", "descartado: mais velho que o prazo da fila", None
    if velhos:
        db.commit()
        log.info("Render: %d pedido(s) antigo(s) descartado(s)", len(velhos))
    return len(velhos)


def reservar(db: Session) -> Optional[RenderPedido]:
    """O próximo pedido para o agente: o pendente mais antigo, ou um 'rodando' cujo prazo venceu."""
    descartar_antigos(db)
    agora = _agora()
    candidatos = (db.query(RenderPedido)
                  .filter((RenderPedido.status == "pendente")
                          | ((RenderPedido.status == "rodando") & (RenderPedido.reservado_ate < agora)))
                  .order_by(RenderPedido.criado_em, RenderPedido.id).limit(5).all())
    for p in candidatos:
        if p.status == "rodando":                      # o agente sumiu no meio: conta como tentativa
            p.tentativas += 1
            if p.tentativas >= config.RENDER_TENTATIVAS:
                p.status, p.erro, p.reservado_ate = "erro", "o agente parou de responder durante a geração", None
                db.commit()
                _avisar_erro(db, p)
                continue
        p.status, p.progresso = "rodando", 0
        p.reservado_ate = agora + timedelta(minutes=config.RENDER_RESERVA_MINUTOS)
        db.commit()
        return p
    return None


def _do_agente(db: Session, pedido_id: int) -> RenderPedido:
    p = db.get(RenderPedido, pedido_id)
    if not p:
        raise ErroRender("pedido não existe")
    if p.status != "rodando":
        raise ErroRender(f"pedido não está rodando (status: {p.status})")
    return p


def progresso(db: Session, pedido_id: int, valor: int) -> RenderPedido:
    """O agente dá notícia: renova o prazo e guarda o andamento."""
    p = _do_agente(db, pedido_id)
    p.progresso = max(0, min(100, int(valor or 0)))
    p.reservado_ate = _agora() + timedelta(minutes=config.RENDER_RESERVA_MINUTOS)
    db.commit()
    return p


def concluir(db: Session, pedido_id: int, b64: str, mime: str, seed=None, segundos=None) -> RenderPedido:
    """Repassa a foto ao Solo Prompts e avisa no chat. Se o Solo Prompts falhar, o pedido continua 'rodando'
    (prazo renovado) e o agente tenta de novo com a cópia que guardou."""
    from canais import midia as _midia
    from nucleo import modulos
    p = _do_agente(db, pedido_id)
    foto = _midia.validar({"base64": b64, "mime": mime})
    if not foto or foto["tipo"] != "imagem":
        raise ErroRender("a foto não é uma imagem JPEG, PNG ou WebP válida")
    mod = modulos.por_chave("prompts")
    if not mod:
        raise ErroRender("o módulo prompts não está configurado no Solo Bot")
    try:
        modulos.chamar(mod, f"prompts/{p.prompt_solo_id}/imagem",
                       {"usuario_id": p.usuario_solo_id, "base64": foto["base64"], "mime": foto["mime"]})
    except modulos.ErroModulo as erro:
        p.reservado_ate = _agora() + timedelta(minutes=config.RENDER_RESERVA_MINUTOS)
        db.commit()
        raise ErroRender(f"o Solo Prompts não aceitou a foto agora: {erro}") from None
    p.status, p.progresso, p.erro, p.reservado_ate = "pronto", 100, None, None
    p.seed = str(seed)[:30] if seed is not None else None
    p.segundos = int(segundos) if isinstance(segundos, (int, float)) else None
    p.concluido_em = _agora()
    p.positivo, p.negativo = "", None          # o texto já mora no Solo Prompts; aqui não precisa mais
    db.commit()
    _avisar_pronto(db, p, foto)
    return p


def falhar(db: Session, pedido_id: int, erro: str) -> RenderPedido:
    """O ComfyUI deu erro. Volta para a fila até RENDER_TENTATIVAS; depois fica em 'erro' e avisa."""
    p = _do_agente(db, pedido_id)
    p.tentativas += 1
    p.erro = re.sub(r"\s+", " ", (erro or "erro sem descrição")).strip()[:300]
    p.reservado_ate = None
    if p.tentativas >= config.RENDER_TENTATIVAS:
        p.status = "erro"
        db.commit()
        _avisar_erro(db, p)
    else:
        p.status = "pendente"
        db.commit()
    return p


# ── Avisos no chat ──────────────────────────────────────────────────
def _canal_do_aviso(conta: Conta, canal: Optional[str]):
    """O chat de onde veio o pedido; da Bella.exe (ou sem canal), o primeiro canal com avisos, WhatsApp antes."""
    canais = [c for c in conta.canais if c.avisos]
    mesmo = [c for c in canais if c.canal == canal]
    if mesmo:
        return mesmo[0]
    return sorted(canais, key=lambda c: c.canal != "whatsapp")[0] if canais else None


def _entregar(db: Session, p: RenderPedido, texto: str, midia=None) -> bool:
    try:
        from canais import entrega
        from nucleo import roteador
        conta = db.get(Conta, p.conta_id)
        destino = _canal_do_aviso(conta, p.canal) if conta else None
        if not destino:
            return False
        entrega.entregar(db, destino.canal, destino.origem, roteador.Resposta().diz(texto, midia=midia), falar=False)
        return True
    except Exception:  # noqa: BLE001 — o aviso nunca desfaz a foto já salva
        log.exception("Render #%s: não consegui avisar no chat", p.id)
        return False


def _avisar_pronto(db: Session, p: RenderPedido, foto: dict) -> bool:
    titulo = p.titulo or "seu prompt"
    texto = f"📸 A foto de *{titulo}* ficou pronta e já é a capa do prompt no Solo Prompts."
    return _entregar(db, p, texto, {**foto, "legenda": titulo[:100]})


def _avisar_erro(db: Session, p: RenderPedido) -> bool:
    titulo = p.titulo or "seu prompt"
    return _entregar(db, p, f"⚠️ Não consegui gerar a foto de *{titulo}* no ComfyUI: {p.erro or 'erro desconhecido'}. "
                            "O prompt continua salvo no Solo Prompts.")


# ── /render ─────────────────────────────────────────────────────────
_ROTULOS = {"pendente": "⏳ na fila", "rodando": "🎨 gerando", "pronto": "✅ pronta", "erro": "⚠️ erro", "cancelado": "🚫 cancelado"}


def _linha(p: RenderPedido) -> str:
    extra = f" {p.progresso}%" if p.status == "rodando" and p.progresso else ""
    erro = f" — {p.erro}" if p.status in ("erro", "cancelado") and p.erro else ""
    quando = (p.criado_em + timedelta(hours=config.BELLA_FUSO_HORAS)).strftime("%d/%m %H:%M")
    return f"`#{p.id}` {_ROTULOS.get(p.status, p.status)}{extra} · {p.titulo or 'sem título'} · {quando}{erro}"


def comando(db: Session, conta: Conta, argumento: str = "") -> str:
    """/render: a fila da conta. /render cancelar N tira um pedido aberto."""
    if not conta.admin:
        return "🔒 A fila do ComfyUI é só do Arquiteto, por enquanto."
    partes = (argumento or "").strip().split()
    if partes and _sem_acento(partes[0].lower()) in ("cancelar", "cancela", "tirar"):
        if len(partes) < 2 or not partes[1].lstrip("#").isdigit():
            return "Diga qual: `/render cancelar 12`."
        p = db.get(RenderPedido, int(partes[1].lstrip("#")))
        if not p or p.conta_id != conta.id:
            return "Não achei esse pedido na sua fila."
        if p.status not in ESTADOS_ABERTOS:
            return f"O pedido #{p.id} já terminou ({_ROTULOS.get(p.status, p.status)})."
        p.status, p.erro, p.reservado_ate = "cancelado", "cancelado pelo Arquiteto", None
        db.commit()
        return f"🚫 Pedido #{p.id} cancelado. O prompt continua no Solo Prompts, só sem a foto automática."
    descartar_antigos(db)
    abertos = (db.query(RenderPedido).filter(RenderPedido.conta_id == conta.id, RenderPedido.status.in_(ESTADOS_ABERTOS))
               .order_by(RenderPedido.criado_em).all())
    recentes = (db.query(RenderPedido).filter(RenderPedido.conta_id == conta.id, ~RenderPedido.status.in_(ESTADOS_ABERTOS))
                .order_by(RenderPedido.id.desc()).limit(5).all())
    estado = "ligada" if conta.render_auto else "desligada (`/autorender ligar`)"
    linhas = [f"🎨 *Solo Render* — foto automática {estado}."]
    if not config.RENDER_TOKEN:
        linhas.append("⚠️ Falta `RENDER_TOKEN` no .env do servidor: o agente do PC não consegue buscar os pedidos.")
    linhas.append(f"\n*Na fila ({len(abertos)})*" if abertos else "\nNada na fila.")
    linhas += [_linha(p) for p in abertos]
    if recentes:
        linhas.append("\n*Últimos*")
        linhas += [_linha(p) for p in recentes]
    if abertos:
        linhas.append("\nTire um da fila com `/render cancelar N`.")
    return "\n".join(linhas)
