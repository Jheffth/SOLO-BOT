# -*- coding: utf-8 -*-
"""
As duas portas de entrada: Telegram e WhatsApp.

Respondem 200 na hora e processam em segundo plano — os sistemas podem
levar alguns segundos, e o Telegram/Evolution reentregam o que demora.
A idempotência cuida das reentregas que escaparem.
"""
import logging
import time
from contextlib import contextmanager
from typing import Optional

from fastapi import APIRouter, BackgroundTasks, HTTPException, Request

import config
from canais import entrega, telegram
from database import SessionLocal
from nucleo import roteador
from seguranca import iguais

log = logging.getLogger("solobot.webhooks")
TELEGRAM_BAIXAR_MAX = 20 * 1024 * 1024        # a API dos bots só deixa baixar arquivos até 20 MB
router = APIRouter(prefix="/api", tags=["webhooks"])

# O último QR que a Evolution mandou — o painel admin mostra.
ULTIMO_QR = {"base64": None, "estado": None}


# ══════════════════════════════════════════════════════════════════════
# TELEGRAM
# ══════════════════════════════════════════════════════════════════════
def _processar_telegram(update: dict):
    db = SessionLocal()
    try:
        if not roteador.ja_processada(db, "telegram", f"u{update.get('update_id')}"):
            toque = update.get("callback_query")
            if toque:
                chat = str(((toque.get("message") or {}).get("chat") or {}).get("id") or "")
                if chat:
                    r = roteador.atender_toque(db, "telegram", chat, toque.get("data") or "")
                    telegram.responder_toque(toque["id"], r.curta or "")
                    entrega.entregar(db, "telegram", chat, r)
                return
            msg = update.get("message") or {}
            chat = msg.get("chat") or {}
            if chat.get("type") != "private":
                return                       # grupo não é conosco
            texto = msg.get("text") or ""
            de = msg.get("from") or {}
            rotulo = ("@" + de["username"]) if de.get("username") else de.get("first_name")
            som = msg.get("voice") or msg.get("audio")
            if (som or not texto) and not roteador.conta_de(db, "telegram", str(chat["id"])) \
                    and not config.RESPONDER_DESCONHECIDOS:
                return                       # estranho: nem baixa o áudio, nem responde
            if som:
                r = roteador.atender_audio(db, "telegram", str(chat["id"]), telegram.baixar(som.get("file_id", "")),
                                           som.get("mime_type") or "audio/ogg", rotulo,
                                           int(som.get("duration") or 0))
                entrega.entregar(db, "telegram", str(chat["id"]), r, entrada_audio=True)
                return
            foto = (msg.get("photo") or [None])[-1] or (
                msg.get("document") if str((msg.get("document") or {}).get("mime_type", "")).startswith("image/") else None)
            if foto and not texto:
                if not roteador.conta_de(db, "telegram", str(chat["id"])) and not config.RESPONDER_DESCONHECIDOS:
                    return
                r = roteador.atender_imagem(db, "telegram", str(chat["id"]), telegram.baixar(foto.get("file_id", "")),
                                            foto.get("mime_type") or "image/jpeg", msg.get("caption") or "", rotulo,
                                            enviado_em=msg.get("date"))
                entrega.entregar(db, "telegram", str(chat["id"]), r)
                return
            doc = msg.get("document") or {}
            video = msg.get("video") or (doc if str(doc.get("mime_type", "")).startswith("video/") else None)
            if video and not texto:                  # vídeo (ou vídeo como documento): /base vira o vídeo base
                if not roteador.conta_de(db, "telegram", str(chat["id"])) and not config.RESPONDER_DESCONHECIDOS:
                    return
                grande = int(video.get("file_size") or 0) > TELEGRAM_BAIXAR_MAX     # o bot só baixa até 20 MB
                conteudo = b"" if grande else telegram.baixar(video.get("file_id", ""))
                r = roteador.atender_video(db, "telegram", str(chat["id"]), conteudo,
                                           video.get("mime_type") or "video/mp4", msg.get("caption") or "", rotulo)
                entrega.entregar(db, "telegram", str(chat["id"]), r)
                return
            contato = msg.get("contact")
            if contato and not texto:
                nome = " ".join(p for p in (contato.get("first_name"), contato.get("last_name")) if p)
                numero = str(contato.get("phone_number") or "").strip()
                if numero and not numero.startswith("+"):
                    numero = "+" + numero            # o Telegram manda com DDI, às vezes sem o "+"
                r = roteador.atender_contato(db, "telegram", str(chat["id"]), [(nome, numero)] if numero else [], rotulo)
                entrega.entregar(db, "telegram", str(chat["id"]), r)
                return
            if not texto:
                telegram.enviar(str(chat["id"]), "Por enquanto eu leio texto, áudio e imagem de referência. 🙂")
                return
            r = roteador.atender_texto(db, "telegram", str(chat["id"]), texto, rotulo)
            entrega.entregar(db, "telegram", str(chat["id"]), r)
    except Exception:  # noqa: BLE001
        log.exception("Falha ao processar update do Telegram")
        db.rollback()
    finally:
        db.close()


@router.post("/telegram/webhook")
async def webhook_telegram(request: Request, background: BackgroundTasks):
    # Sem segredo configurado, recusa TUDO: bot mudo é suporte, bot que responde a estranhos é estrago.
    if not config.TELEGRAM_SECRET:
        raise HTTPException(503, "TELEGRAM_SECRET ausente")
    if not iguais(request.headers.get("x-telegram-bot-api-secret-token", ""), config.TELEGRAM_SECRET):
        raise HTTPException(403, "segredo inválido")
    background.add_task(_processar_telegram, await request.json())
    return {"ok": True}


# ══════════════════════════════════════════════════════════════════════
# WHATSAPP (Evolution)
# ══════════════════════════════════════════════════════════════════════
def _texto(mensagem: dict) -> str:
    return (mensagem.get("conversation")
            or (mensagem.get("extendedTextMessage") or {}).get("text")
            or "").strip()


def _contatos(mensagem: dict) -> list:
    """[(nome, número)] de um cartão de contato (um ou vários) compartilhado no WhatsApp."""
    from nucleo import contatos_audio
    cartoes = []
    if isinstance(mensagem.get("contactMessage"), dict):
        cartoes.append(mensagem["contactMessage"])
    varios = mensagem.get("contactsArrayMessage")
    if isinstance(varios, dict):
        cartoes += [c for c in (varios.get("contacts") or []) if isinstance(c, dict)]
    contatos = [contatos_audio.do_vcard(str(c.get("vcard") or ""), str(c.get("displayName") or "")) for c in cartoes]
    return [c for c in contatos if c[1]]


def _eh_contato(mensagem: dict) -> bool:
    return "contactMessage" in mensagem or "contactsArrayMessage" in mensagem


def _remetente(data: dict) -> Optional[str]:
    chave = data.get("key") or {}
    jid = chave.get("remoteJid") or ""
    if jid.endswith("@s.whatsapp.net"):
        return jid
    if jid.endswith("@lid"):
        alt = chave.get("remoteJidAlt") or chave.get("senderPn") or data.get("senderPn") or ""
        return alt if alt.endswith("@s.whatsapp.net") else jid
    return None     # grupo, status, newsletter


def _bytes_do_audio(data: dict, mensagem: dict, audio: dict) -> tuple:
    """(conteúdo, mimetype): do próprio webhook (base64) ou pedindo à Evolution."""
    import base64
    from canais import evolution
    mime = (audio.get("mimetype") or "audio/ogg").split(";")[0].strip() or "audio/ogg"
    b64 = mensagem.get("base64") or data.get("base64")
    if not b64:
        r = evolution.midia_base64(data.get("key") or {}, mensagem)
        b64 = r.get("base64")
        mime = (r.get("mimetype") or mime).split(";")[0].strip() or mime
    try:
        return (base64.b64decode(b64) if b64 else b""), mime
    except (ValueError, TypeError):
        return b"", mime


@contextmanager
def _tempo_whatsapp(etapa):
    inicio = time.monotonic()
    try:
        yield
    finally:
        log.info("WhatsApp etapa=%s segundos=%.3f", etapa, time.monotonic() - inicio)


def _processar_whatsapp(evento: dict, recebido_em=None):
    inicio = time.monotonic()
    if recebido_em is not None:
        log.info("WhatsApp etapa=fila segundos=%.3f", inicio - recebido_em)
    db = SessionLocal()
    try:
        data = evento.get("data") or {}
        chave = data.get("key") or {}
        jid = _remetente(data)
        mensagem = data.get("message") or {}
        texto = _texto(mensagem)
        audio = mensagem.get("audioMessage")
        if jid and audio and not chave.get("fromMe"):
            if roteador.ja_processada(db, "whatsapp", chave.get("id")):
                return
            if not roteador.conta_de(db, "whatsapp", jid) and not config.RESPONDER_DESCONHECIDOS:
                return                       # estranho: nem baixa o áudio, nem responde
            with _tempo_whatsapp("baixar_audio"):
                conteudo, mime = _bytes_do_audio(data, mensagem, audio)
            with _tempo_whatsapp("rotear_audio"):
                r = roteador.atender_audio(db, "whatsapp", jid, conteudo, mime, data.get("pushName"),
                                           int(audio.get("seconds") or 0))
            with _tempo_whatsapp("entrega"):
                entrega.entregar(db, "whatsapp", jid, r, entrada_audio=True)
            return
        imagem = mensagem.get("imageMessage")
        if jid and imagem and not chave.get("fromMe"):
            if roteador.ja_processada(db, "whatsapp", chave.get("id")):
                return
            if not roteador.conta_de(db, "whatsapp", jid) and not config.RESPONDER_DESCONHECIDOS:
                return
            with _tempo_whatsapp("baixar_imagem"):
                conteudo, mime = _bytes_do_audio(data, mensagem, {**imagem, "mimetype": imagem.get("mimetype") or "image/jpeg"})
            with _tempo_whatsapp("rotear_imagem"):
                r = roteador.atender_imagem(db, "whatsapp", jid, conteudo, mime, imagem.get("caption") or "", data.get("pushName"),
                                             enviado_em=data.get("messageTimestamp"))
            with _tempo_whatsapp("entrega"):
                entrega.entregar(db, "whatsapp", jid, r)
            return
        doc = mensagem.get("documentMessage") or (mensagem.get("documentWithCaptionMessage") or {}).get("message", {}).get("documentMessage") or {}
        video = mensagem.get("videoMessage") or (doc if str(doc.get("mimetype", "")).startswith("video/") else None)
        if jid and video and not chave.get("fromMe"):   # vídeo (ou vídeo como documento): /base vira o vídeo base
            if roteador.ja_processada(db, "whatsapp", chave.get("id")):
                return
            if not roteador.conta_de(db, "whatsapp", jid) and not config.RESPONDER_DESCONHECIDOS:
                return
            with _tempo_whatsapp("baixar_video"):
                conteudo, mime = _bytes_do_audio(data, mensagem, {**video, "mimetype": video.get("mimetype") or "video/mp4"})
            with _tempo_whatsapp("rotear_video"):
                r = roteador.atender_video(db, "whatsapp", jid, conteudo, mime, video.get("caption") or "",
                                           data.get("pushName"))
            with _tempo_whatsapp("entrega"):
                entrega.entregar(db, "whatsapp", jid, r)
            return
        if jid and _eh_contato(mensagem):
            # Do próprio aparelho, só vale se este chat acabou de pedir com /salvarcontato.
            if chave.get("fromMe") and not roteador.esperando_contato("whatsapp", jid):
                return
            if roteador.ja_processada(db, "whatsapp", chave.get("id")):
                return
            if not roteador.conta_de(db, "whatsapp", jid) and not config.RESPONDER_DESCONHECIDOS:
                return
            with _tempo_whatsapp("rotear_contato"):
                r = roteador.atender_contato(db, "whatsapp", jid, _contatos(mensagem), data.get("pushName"))
            with _tempo_whatsapp("entrega"):
                entrega.entregar(db, "whatsapp", jid, r)
            return
        if not jid or not texto:
            return
        # O ECO DO PRÓPRIO APARELHO. O número do bot pode ser o celular do
        # dono: tudo que ele digita — para qualquer pessoa — e tudo que o bot
        # responde volta marcado `fromMe`. Só passa o que é inequivocamente
        # para o bot: comando, código de vínculo, ou número de uma lista
        # que acabamos de oferecer. (Mesma regra que o Rotinas já usava.)
        if chave.get("fromMe"):
            t = texto.strip()
            eh_escolha = t.isdigit() and len(t) <= 2 and bool(roteador.sessao_de(db, "whatsapp", jid).escolhas)
            if not (t.startswith("/") or roteador.RE_WHATS.match(t) or eh_escolha):
                return
            # Um "/ok" digitado para um amigo não pode fazer o bot falar com o amigo.
            if not roteador.RE_WHATS.match(t) and not roteador.conta_de(db, "whatsapp", jid):
                return
        if roteador.ja_processada(db, "whatsapp", chave.get("id")):
            return
        with _tempo_whatsapp("rotear_texto"):
            r = roteador.atender_texto(db, "whatsapp", jid, texto, data.get("pushName"))
        with _tempo_whatsapp("entrega"):
            entrega.entregar(db, "whatsapp", jid, r)
    except Exception:  # noqa: BLE001
        log.exception("Falha ao processar mensagem do WhatsApp")
        db.rollback()
    finally:
        db.close()
        log.info("WhatsApp etapa=total segundos=%.3f", time.monotonic() - inicio)


@router.post("/whatsapp/webhook/{segredo}")
@router.post("/whatsapp/webhook/{segredo}/{evento:path}")
async def webhook_whatsapp(segredo: str, request: Request, background: BackgroundTasks,
                           evento: str = ""):
    if not iguais(segredo, config.EVOLUTION_WEBHOOK_SECRET):
        raise HTTPException(403, "segredo inválido")
    corpo = await request.json()
    tipo = (corpo.get("event") or evento or "").lower().replace("_", ".").replace("-", ".")
    if tipo == "qrcode.updated":
        b64 = ((corpo.get("data") or {}).get("qrcode") or {}).get("base64") or (corpo.get("data") or {}).get("base64")
        if b64 and not b64.startswith("data:"):
            b64 = f"data:image/png;base64,{b64}"
        ULTIMO_QR["base64"] = b64
    elif tipo == "connection.update":
        ULTIMO_QR["estado"] = (corpo.get("data") or {}).get("state")
        if ULTIMO_QR["estado"] == "open":
            ULTIMO_QR["base64"] = None
    elif tipo == "messages.upsert":
        background.add_task(_processar_whatsapp, corpo, time.monotonic())
    return {"ok": True}
