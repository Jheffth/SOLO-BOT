# -*- coding: utf-8 -*-
"""Agente Solo Render (PC) → Solo Bot. Ver nucleo/fila_render.py e RENDER.md.

O PC só faz conexões de saída: pergunta se há pedido, roda o ComfyUI local e devolve a foto.
Fica em /api (o Caddy já publica) e exige o cabeçalho X-Render-Token igual ao RENDER_TOKEN do .env.
"""
from typing import Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

import config
from database import RenderPedido, get_db
from nucleo import fila_render
from seguranca import iguais

router = APIRouter(prefix="/api/render", tags=["solo render"])

# Mídia até 50 MB (o limite de vídeo do hub) em base64; o tipo e o tamanho exatos são conferidos no núcleo.
_B64_MAX = ((50 * 1024 * 1024 + 2) // 3) * 4


def _agente(x_render_token: str = Header("")):
    if not config.RENDER_TOKEN:
        raise HTTPException(503, "Solo Render desligado: falta RENDER_TOKEN no .env do Solo Bot.")
    if not iguais(x_render_token or "", config.RENDER_TOKEN):
        raise HTTPException(403, "token do Solo Render inválido")


@router.get("/saude", dependencies=[Depends(_agente)])
def saude(db: Session = Depends(get_db)):
    """O agente confere a URL e o token ao subir."""
    pendentes = db.query(RenderPedido).filter(RenderPedido.status == "pendente").count()
    return {"ok": True, "pendentes": pendentes, "workflows": sorted(set(fila_render.WORKFLOWS.values()))}


@router.post("/proximo", dependencies=[Depends(_agente)])
def proximo(db: Session = Depends(get_db)):
    """O pedido mais antigo, já reservado para o agente; 204 quando a fila está vazia."""
    p = fila_render.reservar(db)
    if not p:
        return Response(status_code=204)
    return {"id": p.id, "workflow": p.workflow, "positivo": p.positivo, "negativo": p.negativo,
            "titulo": p.titulo, "prompt_id": p.prompt_solo_id, "tentativa": p.tentativas + 1,
            "comando": p.comando or "modelo", "tipo": p.tipo or "imagem", "duracao": p.duracao,
            "video_total": p.video_total,
            "base": bool(p.base_id), "base_id": p.base_id, "refs": fila_render.refs_do_pedido(p),
            "reservado_ate": p.reservado_ate.isoformat() + "Z", "reserva_minutos": config.RENDER_RESERVA_MINUTOS}


def _conflito(erro: fila_render.ErroRender):
    return HTTPException(409, str(erro))


@router.get("/{pedido_id}/base", dependencies=[Depends(_agente)])
def base(pedido_id: int, db: Session = Depends(get_db)):
    """A base do pedido: a foto (/fotoedit, /animafoto) ou o vídeo a continuar (/estender)."""
    try:
        alvo = fila_render.arquivo_da_base(db, pedido_id)
    except fila_render.ErroRender as e:
        raise HTTPException(404, str(e))
    mime = {".png": "image/png", ".webp": "image/webp", ".mp4": "video/mp4"}.get(alvo.suffix.lower(), "image/jpeg")
    return FileResponse(alvo, media_type=mime, filename=f"base_{pedido_id}{alvo.suffix}")


@router.get("/{pedido_id}/ref/{n}", dependencies=[Depends(_agente)])
def referencia(pedido_id: int, n: int, db: Session = Depends(get_db)):
    """A referência extra n do pedido (ex.: a foto da pessoa do /addperson)."""
    try:
        alvo = fila_render.arquivo_da_ref(db, pedido_id, n)
    except fila_render.ErroRender as e:
        raise HTTPException(404, str(e))
    mime = {".png": "image/png", ".webp": "image/webp"}.get(alvo.suffix.lower(), "image/jpeg")
    return FileResponse(alvo, media_type=mime, filename=f"ref{n}_{pedido_id}{alvo.suffix}")


class Progresso(BaseModel):
    progresso: int = Field(default=0, ge=0, le=100)


@router.post("/{pedido_id}/progresso", dependencies=[Depends(_agente)])
def progresso(pedido_id: int, corpo: Progresso, db: Session = Depends(get_db)):
    try:
        p = fila_render.progresso(db, pedido_id, corpo.progresso)
    except fila_render.ErroRender as e:
        raise _conflito(e)
    return {"ok": True, "reservado_ate": p.reservado_ate.isoformat() + "Z"}


class Conclusao(BaseModel):
    base64: str = Field(min_length=8, max_length=_B64_MAX)
    mime: str = Field(max_length=20)
    seed: Optional[str] = Field(default=None, max_length=30)
    segundos: Optional[float] = Field(default=None, ge=0, le=86400)
    quadro_final: Optional[str] = Field(default=None, max_length=((8 * 1024 * 1024 + 2) // 3) * 4)   # vídeo: último quadro (JPEG)


@router.post("/{pedido_id}/concluir", dependencies=[Depends(_agente)])
def concluir(pedido_id: int, corpo: Conclusao, db: Session = Depends(get_db)):
    """Repassa a foto ao Solo Prompts. 502 = o Solo Prompts falhou: guarde a foto e tente de novo depois."""
    try:
        fila_render.concluir(db, pedido_id, corpo.base64, corpo.mime, corpo.seed, corpo.segundos, corpo.quadro_final)
    except fila_render.ErroRender as e:
        texto = str(e)
        if texto.startswith("o Solo Prompts"):
            raise HTTPException(502, texto)
        if texto.startswith("a mídia"):
            raise HTTPException(422, texto)
        raise _conflito(e)
    return {"ok": True}


class Falha(BaseModel):
    erro: str = Field(min_length=1, max_length=2000)


@router.post("/{pedido_id}/falhar", dependencies=[Depends(_agente)])
def falhar(pedido_id: int, corpo: Falha, db: Session = Depends(get_db)):
    try:
        p = fila_render.falhar(db, pedido_id, corpo.erro)
    except fila_render.ErroRender as e:
        raise _conflito(e)
    return {"ok": True, "status": p.status, "tentativas": p.tentativas}
