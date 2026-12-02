# -*- coding: utf-8 -*-
"""Solo Camarim: o "Criar" da Galeria. Uma caixa de texto e o ComfyUI do PC (pelo Solo Render), sem API de imagem.

Sem imagem, o prompt gera uma imagem. Com uma imagem (criada aqui, do Estúdio ou enviada), o prompt a modifica ou a
anima; o resultado aparece abaixo dela, formando um fio. Nada daqui mexe na foto base nem no vídeo base.
As regras moram em nucleo/fila_render.py (livre_criar, livre_foto, livre_fio); aqui só se traduz a tela.
"""
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from database import Conta, RenderPedido, get_db
from nucleo import fila_render
from routers.atalho import _sem_marcacao
from routers.bella_estudio import _corpo, _item, _limitar, _mime, _na_fila, admin_do_app

router = APIRouter(prefix="/api/bella/criar", tags=["solo camarim"])


def _do_fio(db: Session, conta: Conta, p: RenderPedido) -> dict:
    item = _na_fila(db, conta, p) if p.status in fila_render.ESTADOS_ABERTOS else _item(p)
    item["origem_id"] = p.base_id if p.comando in fila_render.LIVRES else None
    return item


def _resposta(db: Session, conta: Conta, aviso: str, p: Optional[RenderPedido]) -> dict:
    return {"ok": bool(p), "texto": _sem_marcacao(aviso), "pedido": _do_fio(db, conta, p) if p else None}


@router.get("/itens")
def itens(antes: int = Query(default=0, ge=0), limite: int = Query(default=30, ge=1, le=100),
          conta: Conta = Depends(admin_do_app), db: Session = Depends(get_db)):
    """A galeria do Criar: o que foi gerado, modificado, animado ou enviado aqui, do mais novo para o mais antigo,
    e os pedidos ainda abertos (para o andamento)."""
    q = db.query(RenderPedido).filter(RenderPedido.conta_id == conta.id, RenderPedido.comando.in_(fila_render.LIVRES),
                                      RenderPedido.status == "pronto")
    if antes:
        q = q.filter(RenderPedido.id < antes)
    prontos = q.order_by(RenderPedido.id.desc()).limit(limite + 1).all()
    abertos = (db.query(RenderPedido).filter(RenderPedido.conta_id == conta.id, RenderPedido.comando.in_(fila_render.LIVRES),
                                             RenderPedido.status.in_(fila_render.ESTADOS_ABERTOS))
               .order_by(RenderPedido.id.desc()).all())
    return {"itens": [_do_fio(db, conta, p) for p in prontos[:limite]], "tem_mais": len(prontos) > limite,
            "abertos": [_do_fio(db, conta, p) for p in abertos]}


@router.get("/fio/{pedido_id}")
def fio(pedido_id: int, conta: Conta = Depends(admin_do_app), db: Session = Depends(get_db)):
    """A imagem escolhida e tudo o que saiu dela, em ordem (cada item diz de qual saiu em origem_id)."""
    lista = fila_render.livre_fio(db, conta, pedido_id)
    if not lista:
        raise HTTPException(404, "Não achei essa imagem na sua galeria.")
    return {"itens": [_do_fio(db, conta, p) for p in lista]}


class Prompt(BaseModel):
    model_config = {"extra": "forbid"}
    texto: str = Field(default="", max_length=8000)
    origem_id: Optional[int] = Field(default=None, ge=1)     # vazio: gera uma imagem nova pelo prompt
    animar: bool = False
    duracao: Optional[int] = Field(default=None, ge=1, le=60)
    destino: Optional[Literal["local", "nuvem"]] = None     # PC ou nuvem; vazio: o padrão da conta


@router.post("/gerar")
def gerar(p: Prompt, conta: Conta = Depends(admin_do_app), db: Session = Depends(get_db)):
    _limitar(conta)
    aviso, pedido = fila_render.livre_criar(db, conta, p.texto, p.origem_id, p.animar, p.duracao, destino=p.destino)
    return _resposta(db, conta, aviso, pedido)


@router.post("/foto")
def foto(request: Request, conteudo: bytes = Depends(_corpo), destino: Optional[Literal["local", "nuvem"]] = Query(None),
         conta: Conta = Depends(admin_do_app), db: Session = Depends(get_db)):
    """Uma foto sua entra na galeria do Criar para ser modificada com prompts (não vira a foto base)."""
    _limitar(conta)
    with fila_render.usando_destino(destino):
        aviso, pedido = fila_render.livre_foto(db, conta, conteudo, _mime(request))
    return _resposta(db, conta, aviso, pedido)
