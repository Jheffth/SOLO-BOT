# -*- coding: utf-8 -*-
"""Aba Admin do Solo Camarim: créditos e contas da Modal, estado dos servidores e a escolha manual da conta da nuvem.

Só a conta administradora (`Conta.admin`, ligado por ADMIN_EMAILS no .env do servidor). A checagem é pela CONTA
dona da chave, nunca pela chave em si: uma chave válida de outra conta recebe 403. Quando o login por usuário chegar,
basta trocar a dependência que acha a conta (`admin_do_app`), e estas rotas continuam iguais.

Nada aqui acorda GPU nem chama a Modal: o painel lê o último resumo que o agente da nuvem mandou, o último contato de
cada agente e a fila do banco (nucleo/admin_nuvem.py). RENDER.md, "Aba Admin".
"""
from datetime import datetime, timedelta
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func
from sqlalchemy.orm import Session

from database import Conta, RenderPedido, get_db
from nucleo import admin_nuvem
from routers.bella_estudio import admin_do_app

router = APIRouter(prefix="/api/bella/admin", tags=["solo camarim admin"])
Nome = Literal["principal", "reserva"]


def _quem(conta: Conta) -> str:
    return (conta.nome or conta.usuario or "admin")[:40]


@router.get("/nuvem")
def nuvem(conta: Conta = Depends(admin_do_app), db: Session = Depends(get_db)):
    painel = admin_nuvem.painel(db)
    # o texto completo dos erros recentes da nuvem (no Estúdio eles aparecem sem provedor, crédito nem conta)
    erros = (db.query(RenderPedido).filter(RenderPedido.status == "erro",
                                           func.coalesce(RenderPedido.destino, "local") == "nuvem",
                                           RenderPedido.criado_em > datetime.utcnow() - timedelta(hours=48))
             .order_by(RenderPedido.id.desc()).limit(5).all())
    painel["erros_nuvem"] = [{"id": p.id, "comando": p.comando, "erro": p.erro,
                              "em": p.criado_em.isoformat(timespec="seconds") + "Z" if p.criado_em else None} for p in erros]
    return painel


class Escolha(BaseModel):
    escolha: Literal["auto", "principal", "reserva"]


@router.post("/nuvem/escolha")
def escolher(corpo: Escolha, conta: Conta = Depends(admin_do_app), db: Session = Depends(get_db)):
    """Automático (padrão), Principal ou Reserva: vale para os próximos pedidos de nuvem; o em andamento não muda."""
    aviso = admin_nuvem.escolher(corpo.escolha, _quem(conta))
    texto = ("Conta da nuvem: automática." if corpo.escolha == "auto" else
             f"Os próximos pedidos de nuvem vão para a conta {corpo.escolha}.")
    return {"ok": True, "texto": texto, "aviso": aviso or None, "painel": admin_nuvem.painel(db)}


class Confirmado(BaseModel):
    conta: Nome
    confirmar: bool = False


class Teto(Confirmado):
    teto_usd: float = Field(gt=0, le=admin_nuvem.TETO_MAX)


def _confirmado(corpo: Confirmado) -> None:
    if not corpo.confirmar:
        raise HTTPException(409, "Confirme a mudança (confirmar: true).")


@router.post("/nuvem/disponivel")
def disponivel(corpo: Confirmado, conta: Conta = Depends(admin_do_app), db: Session = Depends(get_db)):
    """Tira a marca de esgotada (o dono pôs crédito, ou o painel da Modal mostra saldo). O teto volta a contar a partir
    do gasto de agora. O agente aplica no próximo contato (até ~1 min)."""
    _confirmado(corpo)
    admin_nuvem.liberar(corpo.conta, _quem(conta))
    return {"ok": True, "texto": f"A conta {corpo.conta} volta a receber pedidos assim que o agente da nuvem ler (até 1 min).",
            "painel": admin_nuvem.painel(db)}


@router.post("/nuvem/teto")
def teto(corpo: Teto, conta: Conta = Depends(admin_do_app), db: Session = Depends(get_db)):
    """O teto do mês desta conta, sem mexer no .env (vale até ser mudado de novo)."""
    _confirmado(corpo)
    admin_nuvem.ajustar_teto(corpo.conta, corpo.teto_usd, _quem(conta))
    return {"ok": True, "texto": f"Teto da conta {corpo.conta}: US$ {corpo.teto_usd:.2f}".replace(".", ",") + ".",
            "painel": admin_nuvem.painel(db)}
