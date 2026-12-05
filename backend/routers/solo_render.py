# -*- coding: utf-8 -*-
"""Agente Solo Render (PC) → Solo Bot. Ver nucleo/fila_render.py e RENDER.md.

O PC só faz conexões de saída: pergunta se há pedido, roda o ComfyUI local e devolve a foto.
Fica em /api (o Caddy já publica) e exige o cabeçalho X-Render-Token igual ao RENDER_TOKEN do .env.
"""
from typing import Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

import config
from database import RenderPedido, get_db
from nucleo import admin_nuvem, continuar_partes, continuidade, fila_render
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


class Pergunta(BaseModel):
    destino: str = Field(default="local", max_length=8)      # que fila o agente atende: local (PC) | nuvem (Modal)


@router.post("/proximo", dependencies=[Depends(_agente)])
def proximo(corpo: Optional[Pergunta] = None, db: Session = Depends(get_db)):
    """O pedido mais antigo do destino do agente, já reservado; 204 quando a fila está vazia.
    O agente do PC manda {"destino": "local"} (ou nada, como antes); o da nuvem, {"destino": "nuvem"}."""
    destino = corpo.destino if corpo and corpo.destino in fila_render.DESTINOS else "local"
    # o agente está vivo (aba Admin); o do PC só pede pedido com o ComfyUI no ar
    admin_nuvem.sinal(destino, comfy=True if destino == "local" else None)
    p = fila_render.reservar(db, destino)
    if not p:
        return Response(status_code=204)
    return {"id": p.id, "workflow": p.workflow, "positivo": continuidade.positivo(db, p), "negativo": p.negativo,
            "titulo": p.titulo, "prompt_id": p.prompt_solo_id, "tentativa": p.tentativas + 1,
            "comando": p.comando or "modelo", "tipo": p.tipo or "imagem", "duracao": p.duracao,
            "video_total": p.video_total, "destino": destino,
            "base": bool(p.base_id), "base_id": p.base_id, "refs": fila_render.refs_do_pedido(p),
            **fila_render.dados_da_base(db, p),
            **continuar_partes.para_o_agente(p),     # /continuar: quadros presos, se a parte muda de posição e o plano
            "reservado_ate": p.reservado_ate.isoformat() + "Z", "reserva_minutos": config.RENDER_RESERVA_MINUTOS}


def _conflito(erro: fila_render.ErroRender):
    return HTTPException(409, str(erro))


class ContasNuvem(BaseModel):
    """O resumo que o agente da nuvem manda quando usa duas contas da Modal (contas_nuvem.py)."""
    mes: str = Field(max_length=7)
    teto_usd: float = Field(ge=0, le=100000)
    contas: list = Field(default_factory=list, max_length=10)
    proxima: Optional[str] = Field(default=None, max_length=40)
    em: Optional[str] = Field(default=None, max_length=40)


@router.post("/nuvem/contas", dependencies=[Depends(_agente)])
def contas_nuvem(corpo: ContasNuvem):
    """O gasto estimado do mês em cada conta da Modal; o /nuvem do bot e a aba Admin do Camarim mostram."""
    admin_nuvem.sinal("nuvem")
    anterior = admin_nuvem.ler_resumo()
    fila_render.guardar_contas_nuvem(corpo.model_dump())
    admin_nuvem.ao_receber_resumo(anterior, corpo.model_dump())
    return {"ok": True}


@router.get("/nuvem/config", dependencies=[Depends(_agente)])
def config_nuvem():
    """O que o dono decidiu na aba Admin (ou no /nuvem): a escolha manual da conta, os tetos e as contas marcadas como
    disponíveis. O agente da nuvem lê antes de mandar cada pedido novo."""
    admin_nuvem.sinal("nuvem")
    return admin_nuvem.config_para_agente()


class Sinal(BaseModel):
    destino: str = Field(default="local", max_length=8)
    comfy: Optional[bool] = None


@router.post("/sinal", dependencies=[Depends(_agente)])
def sinal(corpo: Sinal):
    """O agente está vivo mas não vai pedir pedido agora (o do PC, com o ComfyUI fora do ar)."""
    admin_nuvem.sinal(corpo.destino, corpo.comfy)
    return {"ok": True}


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
    mime = {".png": "image/png", ".webp": "image/webp", ".mp4": "video/mp4"}.get(alvo.suffix.lower(), "image/jpeg")
    return FileResponse(alvo, media_type=mime, filename=f"ref{n}_{pedido_id}{alvo.suffix}")


@router.get("/{pedido_id}/latente", dependencies=[Depends(_agente)])
def latente(pedido_id: int, db: Session = Depends(get_db)):
    """O latente (.safetensors) do pedido BASE deste pedido: o próximo trecho continua dele no PC ou na nuvem."""
    try:
        alvo = fila_render.latente_da_base(db, pedido_id)
    except fila_render.ErroRender as e:
        raise HTTPException(404, str(e))
    return FileResponse(alvo, media_type="application/octet-stream", filename=f"latente_{pedido_id}.safetensors")


@router.post("/{pedido_id}/latente", dependencies=[Depends(_agente)])
async def guardar_latente(pedido_id: int, request: Request, db: Session = Depends(get_db)):
    """O agente guarda aqui o latente do trecho que acabou de gerar (corpo = os bytes; antes do /concluir)."""
    tamanho = int(request.headers.get("content-length") or 0)
    if tamanho > fila_render.LATENTE_MAX:
        raise HTTPException(413, "latente grande demais")
    conteudo = await request.body()
    try:
        fila_render.guardar_latente(db, pedido_id, conteudo)
    except fila_render.ErroRender as e:
        raise HTTPException(422 if "latente" in str(e) else 409, str(e))
    return {"ok": True, "bytes": len(conteudo)}


class Progresso(BaseModel):
    progresso: int = Field(default=0, ge=0, le=100)
    # o progresso real, do websocket do ComfyUI (opcional: o agente antigo manda só a porcentagem)
    etapa: Optional[str] = Field(default=None, max_length=20)      # preparando | gerando | finalizando | emendando | enviando
    pedaco: Optional[int] = Field(default=None, ge=0, le=100000)    # a volta do laço em curso (1 = a primeira)
    pedacos: Optional[int] = Field(default=None, ge=0, le=100000)
    passo: Optional[int] = Field(default=None, ge=0, le=100000)     # o passo do amostrador
    passos: Optional[int] = Field(default=None, ge=0, le=100000)
    lote: Optional[int] = Field(default=None, ge=0, le=100000)      # fase em lotes: "Decoding batch 41/85" → 41
    lotes: Optional[int] = Field(default=None, ge=0, le=100000)
    decorrido_s: Optional[float] = Field(default=None, ge=0)
    restante_s: Optional[float] = Field(default=None, ge=0)         # pela velocidade real do pedido
    sem_sinal_s: Optional[float] = Field(default=None, ge=0)        # há quanto tempo o ComfyUI não manda nada


@router.post("/{pedido_id}/progresso", dependencies=[Depends(_agente)])
def progresso(pedido_id: int, corpo: Progresso, db: Session = Depends(get_db)):
    try:
        p = fila_render.progresso(db, pedido_id, corpo.progresso, corpo.model_dump(exclude={"progresso"}, exclude_none=True))
    except fila_render.ErroRender as e:
        raise _conflito(e)
    admin_nuvem.sinal(fila_render._destino(p))          # gerando: o agente não pede outro, mas está vivo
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


@router.post("/{pedido_id}/devolver", dependencies=[Depends(_agente)])
def devolver(pedido_id: int, db: Session = Depends(get_db)):
    """O agente vai parar no meio do pedido: volta para a fila agora, sem contar tentativa."""
    try:
        p = fila_render.devolver(db, pedido_id)
    except fila_render.ErroRender as e:
        raise _conflito(e)
    return {"ok": True, "status": p.status}


class Falha(BaseModel):
    erro: str = Field(min_length=1, max_length=2000)
    definitivo: bool = False             # o agente da nuvem: não tentar de novo (cada tentativa gasta crédito)


@router.post("/{pedido_id}/falhar", dependencies=[Depends(_agente)])
def falhar(pedido_id: int, corpo: Falha, db: Session = Depends(get_db)):
    try:
        p = fila_render.falhar(db, pedido_id, corpo.erro, corpo.definitivo)
    except fila_render.ErroRender as e:
        raise _conflito(e)
    return {"ok": True, "status": p.status, "tentativas": p.tentativas}
