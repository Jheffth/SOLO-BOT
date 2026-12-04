# -*- coding: utf-8 -*-
"""Solo Camarim (o app de desktop): Estúdio e Galeria do Solo Render, e as vozes do VoiceStudio.

Só traduz a tela para as funções que já existem (nucleo/fila_render.py, nucleo/voicestudio.py e o /clonarvoz
do roteador, as mesmas dos comandos do chat):
nenhuma regra nova mora aqui. Todas as rotas pedem a chave do app (X-Bella-Chave) e a conta administradora.
Uploads chegam em corpo binário (o vídeo pode ter 50 MB; JSON com base64 não cabe no cliente).
"""
import base64
import io
import logging
from datetime import datetime, timedelta
import re
import time
import wave
from typing import Literal, Optional
from urllib.parse import unquote

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy import func
from sqlalchemy.orm import Session

import config
from canais import midia
from database import Conta, RenderPedido, get_db
from nucleo import acoes_render, continuar_partes, fila_render, progresso_render
from routers.atalho import _sem_marcacao
from routers.bella import _autenticar

router = APIRouter(prefix="/api/bella", tags=["solo camarim"])
log = logging.getLogger("solobot.camarim")

ACOES = ("animafoto", "estender", "continuar", "corte", "fotoedit")
COM_DURACAO = ("animafoto", "estender", "continuar", "corte")
FORA_DA_GALERIA = ("upload", "models")          # fotos e vídeos enviados ou copiados do Solo Models: não são resultados
_MIMES = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp", ".mp4": "video/mp4"}
_JANELAS = {}
# Onde o pedido roda: o ComfyUI do PC ("local") ou a GPU da nuvem ("nuvem"). Sem o campo, vale o padrão da conta.
Destino = Optional[Literal["local", "nuvem"]]


def _onde(destino: Optional[str], texto: str) -> str:
    """O texto como o chat mandaria: o destino é a 1ª palavra ("nuvem 8s ela vira de costas")."""
    return f"{destino} {texto}".strip() if destino else texto


def admin_do_app(x_bella_chave: str = Header(""), db: Session = Depends(get_db)) -> Conta:
    """A conta dona da chave do app; o Estúdio é só do Arquiteto, como o Solo Render no chat."""
    conta = _autenticar(db, x_bella_chave)
    if not conta.admin:
        raise HTTPException(403, "Esta área é só da conta administradora, por enquanto.")
    return conta


def _limitar(conta: Conta) -> None:
    agora = time.monotonic()
    janela = [t for t in _JANELAS.get(conta.id, []) if agora - t < 60]
    if len(janela) >= 40:
        raise HTTPException(429, "Muitos pedidos. Espere um minuto.")
    _JANELAS[conta.id] = janela + [agora]


def _cabecalho(valor: str, limite: int) -> str:
    """Texto que veio num cabeçalho (codificado com %XX, para não aparecer na URL nem nos registros de acesso)."""
    try:
        texto = unquote(valor or "", errors="strict")
    except UnicodeDecodeError:
        raise HTTPException(422, "Texto inválido.") from None
    return re.sub(r"\s+", " ", texto).strip()[:limite]


async def _corpo(request: Request, _conta: Conta = Depends(admin_do_app)) -> bytes:
    """O corpo binário (só depois de conferir a chave), lido até o limite de vídeo do hub."""
    limite = midia.VIDEO_MAX
    declarado = request.headers.get("content-length", "")
    if declarado.isdigit() and int(declarado) > limite:
        raise HTTPException(413, f"O arquivo passa de {limite // 1048576} MB.")
    partes, total = [], 0
    async for parte in request.stream():
        total += len(parte)
        if total > limite:
            raise HTTPException(413, f"O arquivo passa de {limite // 1048576} MB.")
        partes.append(parte)
    if not total:
        raise HTTPException(422, "Faltou o arquivo.")
    return b"".join(partes)


def _mime(request: Request) -> str:
    return (request.headers.get("content-type") or "").split(";")[0].strip().lower().replace("image/jpg", "image/jpeg")


def _data(d) -> Optional[str]:
    return d.isoformat() + "Z" if d else None


def _item(p: Optional[RenderPedido]) -> Optional[dict]:
    if not p:
        return None
    return {"id": p.id, "comando": p.comando or "modelo", "tipo": p.tipo or "imagem", "status": p.status,
            "progresso": p.progresso or 0, "titulo": p.titulo or "", "duracao": p.duracao,
            "video_total": fila_render._total(p) or None, "modelo_id": p.modelo_id or None,
            # o erro da nuvem sem provedor, crédito ou conta: isso fica só na aba Admin (/api/bella/admin/nuvem)
            "erro": fila_render.erro_para_cliente(p.erro),
            "seed": p.seed, "segundos": p.segundos, "tem_arquivo": bool(fila_render.caminho(p)),
            "criado_em": _data(p.criado_em), "concluido_em": _data(p.concluido_em),
            "rascunho": p.canal == fila_render.RASCUNHO, "destino": fila_render._destino(p),
            "foto_id": p.base_id if p.comando in ("danca", "danca2") else None,        # a foto de quem dançou
            # trecho que nasceu em duas etapas (corte de câmera no editor): o id da 1ª etapa, que o editor acompanha
            "de": fila_render.origem_do_trecho(p),
            # /continuar em partes: (parte, total), para a fila mostrar "Parte 2 de 3"
            "parte": (continuar_partes.parte_de(p) or (None, None))[0], "partes": (continuar_partes.parte_de(p) or (None, None))[1],
            # só roda na nuvem (Dançar com Animate 2): "Refazer no PC" vira refazer com o Dançar comum (animate1)
            # (a Versão HD também só roda na nuvem, mas não tem o que refazer no PC: fica fora)
            "so_nuvem": fila_render.so_nuvem(p.workflow) and p.comando != fila_render.HD}


def _estimativa(db: Session, conta: Conta, p: RenderPedido) -> Optional[int]:
    """Segundos previstos: a média dos pedidos prontos do mesmo comando e duração."""
    filtros = [RenderPedido.conta_id == conta.id, RenderPedido.status == "pronto", RenderPedido.comando == p.comando,
               RenderPedido.segundos.isnot(None), RenderPedido.segundos > 0]
    filtros.append(RenderPedido.duracao == p.duracao if p.duracao else RenderPedido.duracao.is_(None))
    media = db.query(func.avg(RenderPedido.segundos)).filter(*filtros).scalar()
    return int(round(media)) if media else None


def _na_fila(db: Session, conta: Conta, p: RenderPedido) -> dict:
    item = _item(p)
    item["plano"] = continuar_partes.resumo(db, p)       # "Plano e prompts": só no Camarim
    # a Versão HD leva o tempo do vídeo inteiro: vale a medida do manifesto pela duração, não a média de outros vídeos
    total = (progresso_render.estimativa_do_manifesto(p) if p.comando == fila_render.HD else None) or _estimativa(db, conta, p)
    item["estimado_s"] = total
    # o PC e a nuvem rodam ao mesmo tempo; `espera` é o pedido do outro destino de cujo resultado este parte (ou None)
    item["espera"] = fila_render.espera_por(db, p)
    item["restante_s"] = total
    # rodando: o andamento real (pedaço, passo, o que falta pela velocidade do pedido), ou a estimativa pelo tempo
    andamento = progresso_render.situacao(p, total)
    if andamento:
        item["andamento"] = andamento
        item["progresso"], item["restante_s"] = andamento["porcento"], andamento["restante_s"]
    return item


def _resultados(db: Session, conta: Conta):
    return db.query(RenderPedido).filter(RenderPedido.conta_id == conta.id, RenderPedido.status == "pronto",
                                         RenderPedido.comando.notin_(fila_render.INTERNOS),
                                         RenderPedido.workflow.notin_(FORA_DA_GALERIA))


def _modelo(conta: Conta, com_catalogo: bool) -> dict:
    """A modelo selecionada no Solo Models (a mesma seleção do /models) e, se pedido, as que dá para escolher."""
    from nucleo import models
    saida = {"id": None, "nome": "Bella (Legado)", "erro": None}
    try:
        ident = models.selecionado(conta.id)
        if ident:
            saida.update(id=ident, nome=(models.pacote(conta, ident).get("nome") or "modelo"))
        if com_catalogo:
            saida["catalogo"] = [{"id": m["id"], "nome": m["nome"]} for m in models.catalogo(conta)]
    except models.ErroModels as erro:
        saida["erro"] = str(erro)
        if com_catalogo:
            saida.setdefault("catalogo", [])
    return saida


def _novo_pedido(db: Session, conta: Conta, depois_de: int) -> Optional[RenderPedido]:
    return (db.query(RenderPedido).filter(RenderPedido.conta_id == conta.id, RenderPedido.id > depois_de)
            .order_by(RenderPedido.id.desc()).first())


def _ultimo_id(db: Session, conta: Conta) -> int:
    return db.query(func.max(RenderPedido.id)).filter(RenderPedido.conta_id == conta.id).scalar() or 0


def _resposta(db: Session, conta: Conta, aviso: str, antes: int) -> dict:
    """O aviso do fila_render (o mesmo texto do chat) e, se entrou algo novo, qual pedido."""
    novo = _novo_pedido(db, conta, antes)
    return {"ok": bool(novo), "texto": _sem_marcacao(aviso), "pedido": _item(novo)}


# ── Estado e resultados ─────────────────────────────────────────────
@router.get("/estudio/estado")
def estado(modelos: bool = Query(default=False), conta: Conta = Depends(admin_do_app), db: Session = Depends(get_db)):
    abertos = (db.query(RenderPedido).filter(RenderPedido.conta_id == conta.id,
                                             RenderPedido.status.in_(fila_render.ESTADOS_ABERTOS))
               .order_by(RenderPedido.criado_em, RenderPedido.id).all())
    video = fila_render.video_base_atual(db, conta)
    # os pedidos que deram erro há pouco: a tela mostra a mensagem e, nos da nuvem, o "Refazer no PC"
    erros = (db.query(RenderPedido).filter(RenderPedido.conta_id == conta.id, RenderPedido.status == "erro",
                                           RenderPedido.criado_em > datetime.utcnow() - timedelta(hours=24),
                                           RenderPedido.workflow.notin_(FORA_DA_GALERIA))
             .order_by(RenderPedido.id.desc()).limit(6).all())
    # `admin` só diz se a aba Admin aparece; os dados dela (custos, contas da Modal, servidores) vêm de /api/bella/admin/*
    return {"admin": bool(conta.admin), "base": _item(fila_render.base_atual(db, conta)), "video_base": _item(video),
            "destino": fila_render.destino_da_conta(conta), "erros": [_item(p) for p in erros],
            "autorender": fila_render.ligado(conta), "servidor_pronto": bool(config.RENDER_TOKEN),
            "modelo": _modelo(conta, modelos),
            "fila": [_na_fila(db, conta, p) for p in abertos],
            "linha_do_tempo": [{**_item(p), "base": bool(video and p.id == video.id)}
                               for p in fila_render.corrente_do_video(db, conta)],
            "resultados": [_item(p) for p in _resultados(db, conta).order_by(RenderPedido.id.desc()).limit(12)],
            "duracao": {"min": config.RENDER_VIDEO_MIN_S, "max": config.RENDER_VIDEO_MAX_S,
                        "padrao": config.RENDER_VIDEO_PADRAO_S}}


@router.get("/estudio/resultados")
def resultados(tipo: Literal["", "imagem", "video"] = "", modelo: str = Query(default="", max_length=64),
               antes: int = Query(default=0, ge=0), limite: int = Query(default=30, ge=1, le=100),
               conta: Conta = Depends(admin_do_app), db: Session = Depends(get_db)):
    """Todos os resultados prontos da conta, do mais novo para o mais antigo. `antes` = id do último já mostrado.
    `modelo` filtra por modelo do Solo Models ("-" = fotos de nenhuma modelo)."""
    q = _resultados(db, conta)
    # rascunho de um projeto do editor não entra na Galeria: só o vídeo final, quando o projeto é finalizado
    q = q.filter((RenderPedido.canal.is_(None)) | (RenderPedido.canal != fila_render.RASCUNHO))
    if tipo == "video":
        q = q.filter(RenderPedido.tipo == "video")
    elif tipo == "imagem":
        q = q.filter((RenderPedido.tipo.is_(None)) | (RenderPedido.tipo != "video"))
    if modelo == "-":
        q = q.filter((RenderPedido.modelo_id.is_(None)) | (RenderPedido.modelo_id == ""))
    elif modelo:
        q = q.filter(RenderPedido.modelo_id == modelo)
    if antes:
        q = q.filter(RenderPedido.id < antes)
    itens = q.order_by(RenderPedido.id.desc()).limit(limite + 1).all()
    return {"itens": [_item(p) for p in itens[:limite]], "tem_mais": len(itens) > limite}


@router.get("/estudio/arquivo/{pedido_id}")
def arquivo(pedido_id: int, conta: Conta = Depends(admin_do_app), db: Session = Depends(get_db)):
    p = db.get(RenderPedido, pedido_id)
    if not p or p.conta_id != conta.id:
        raise HTTPException(404, "Não achei esse resultado.")
    alvo = fila_render.caminho(p)
    if not alvo:
        raise HTTPException(404, "O arquivo já saiu do servidor.")
    return FileResponse(alvo, media_type=_MIMES.get(alvo.suffix.lower(), "application/octet-stream"),
                        headers={"Cache-Control": "private, no-store"})


# ── Mídia base e ações ──────────────────────────────────────────────
@router.post("/estudio/base")
def base(request: Request, conteudo: bytes = Depends(_corpo), x_bella_descricao: str = Header(""),
         conta: Conta = Depends(admin_do_app), db: Session = Depends(get_db)):
    """Foto (JPG, PNG, WebP) vira a foto base; .mp4 vira o vídeo base (com a descrição opcional do que acontece nele)."""
    _limitar(conta)
    tipo, antes = _mime(request), _ultimo_id(db, conta)
    if tipo == "video/mp4":
        aviso = fila_render.video_de_upload(db, conta, conteudo, tipo, _cabecalho(x_bella_descricao, 1500))
    else:
        aviso = fila_render.base_de_upload(db, conta, conteudo, tipo)
    return _resposta(db, conta, aviso, antes)


@router.post("/estudio/quadro/{pedido_id}")
def quadro(pedido_id: int, conteudo: bytes = Depends(_corpo), qual: Literal["fim", "rosto"] = Query("fim"),
           conta: Conta = Depends(admin_do_app), db: Session = Depends(get_db)):
    """Um quadro (JPEG) de um vídeo base enviado; o Camarim manda os dois logo depois do vídeo. `fim` é o último quadro
    (a continuação descreve a cena de onde o vídeo parou); `rosto` é o primeiro (a pessoa dos trechos novos é a do
    vídeo, e não a da foto base da modelo selecionada)."""
    _limitar(conta)
    if len(conteudo) > midia.IMAGEM_MAX:
        raise HTTPException(413, "O quadro passa do tamanho de uma imagem.")
    return {"ok": fila_render.quadro_de_upload(db, conta, pedido_id, conteudo, rosto=qual == "rosto")}


@router.post("/estudio/final")
def final(request: Request, conteudo: bytes = Depends(_corpo), x_bella_descricao: str = Header(""),
          conta: Conta = Depends(admin_do_app), db: Session = Depends(get_db)):
    """O vídeo final de um projeto do editor (.mp4, imagem e som juntos): vira resultado, entra na Galeria e vai para o
    chat. Os trechos gerados no caminho eram rascunhos e não foram entregues."""
    _limitar(conta)
    antes = _ultimo_id(db, conta)
    aviso = fila_render.final_de_projeto(db, conta, conteudo, _mime(request), _cabecalho(x_bella_descricao, 120))
    return _resposta(db, conta, aviso, antes)


@router.post("/estudio/trecho/quadro")
def trecho_quadro(request: Request, conteudo: bytes = Depends(_corpo), destino: Destino = Query(None),
                  conta: Conta = Depends(admin_do_app), db: Session = Depends(get_db)):
    """O quadro do FIM de um espaço vazio do editor (o primeiro quadro do trecho que vem depois). Devolve o id dele,
    que vai no pedido do trecho."""
    _limitar(conta)
    if len(conteudo) > midia.IMAGEM_MAX:
        raise HTTPException(413, "O quadro passa do tamanho de uma imagem.")
    with fila_render.usando_destino(destino):
        p = fila_render.quadro_de_trecho(db, conta, conteudo, _mime(request))
    return {"ok": bool(p), "id": p.id if p else 0}


@router.post("/estudio/trecho")
def trecho(request: Request, conteudo: bytes = Depends(_corpo), fim: int = Query(default=0, ge=0),
           duracao: int = Query(default=6, ge=1, le=60),
           modo: Literal["ligar", "continuar", "estender", "animar", "corte"] = Query("ligar"), destino: Destino = Query(None),
           x_bella_descricao: str = Header(""),
           conta: Conta = Depends(admin_do_app), db: Session = Depends(get_db)):
    """Gerar num espaço vazio do editor: o corpo é o quadro do COMEÇO do espaço (o último do trecho que vem antes) e
    `fim` é o id do quadro do fim. No modo `ligar` o trecho vai de um ao outro; em `continuar` e `estender` ele só parte
    do quadro do começo; em `animar` o corpo é a imagem carregada no espaço. É rascunho: só entra no projeto.
    No modo `corte` (a mesma cena de outra câmera) o pedido devolvido é a 1ª etapa, a câmera nova (`quadro_corte`); o
    trecho que entra no projeto vem depois e traz `de` = o id dessa 1ª etapa."""
    _limitar(conta)
    if len(conteudo) > midia.IMAGEM_MAX:
        raise HTTPException(413, "O quadro passa do tamanho de uma imagem.")
    antes = _ultimo_id(db, conta)
    with fila_render.usando_destino(destino):
        aviso = fila_render.trecho_do_editor(db, conta, conteudo, _mime(request), fim, _cabecalho(x_bella_descricao, 1500),
                                             duracao, modo)
    r = _resposta(db, conta, aviso, antes)
    r["ok"] = bool(r["pedido"] and r["pedido"]["comando"] == ("quadro_corte" if modo == "corte" else fila_render.TRECHO))
    return r


@router.post("/estudio/casal")
def casal(request: Request, conteudo: bytes = Depends(_corpo), pessoa2: int = Query(ge=1), destino: Destino = Query(None),
          x_bella_descricao: str = Header(""), conta: Conta = Depends(admin_do_app), db: Session = Depends(get_db)):
    """Juntar casal pelo editor: o corpo é o quadro da PRIMEIRA pessoa e `pessoa2` é o id do quadro da segunda, enviado
    antes por `/estudio/trecho/quadro` (um corpo binário por pedido). A descrição é a ideia; a IA monta o prompt. É
    rascunho: a foto pronta só volta para o projeto (não vira a foto base) e o editor a põe no espaço, para animar."""
    _limitar(conta)
    if len(conteudo) > midia.IMAGEM_MAX:
        raise HTTPException(413, "O quadro passa do tamanho de uma imagem.")
    outro = db.get(RenderPedido, pessoa2)
    alvo = fila_render.caminho(outro) if (outro and outro.conta_id == conta.id and outro.comando == "quadro"
                                          and outro.workflow == "upload") else None
    if not alvo:
        raise HTTPException(404, "Não achei o quadro da segunda pessoa. Tente de novo.")
    antes = _ultimo_id(db, conta)
    aviso = fila_render.juntar_casal(db, conta, fila_render.RASCUNHO, alvo.read_bytes(),
                                     _MIMES.get(alvo.suffix.lower(), "image/jpeg"), _cabecalho(x_bella_descricao, 1500),
                                     pessoa1=conteudo, mime1=_mime(request), destino=destino)
    r = _resposta(db, conta, aviso, antes)
    r["ok"] = bool(r["pedido"] and r["pedido"]["comando"] == fila_render.CASAL)
    return r


class Acao(BaseModel):
    model_config = {"extra": "forbid"}
    comando: Literal["animafoto", "estender", "continuar", "corte", "fotoedit"]
    texto: str = Field(default="", max_length=1500)
    duracao: Optional[int] = Field(default=None, ge=1, le=60)
    rascunho: bool = False      # o vídeo base saiu de um projeto do editor: o trecho novo não vai para o chat nem para a Galeria
    destino: Destino = None


@router.post("/estudio/acao")
def acao(p: Acao, conta: Conta = Depends(admin_do_app), db: Session = Depends(get_db)):
    """O mesmo que digitar o comando no chat: o texto é montado como o roteador recebe ("8s ela vira de costas")."""
    _limitar(conta)
    texto = p.texto.strip()
    if p.comando in COM_DURACAO and p.duracao:
        texto = f"{p.duracao}s {texto}".strip()
    antes = _ultimo_id(db, conta)
    canal = fila_render.RASCUNHO if p.rascunho and p.comando in fila_render.CONTINUACOES else "bella"
    return _resposta(db, conta, fila_render.pedir(db, conta, canal, p.comando, _onde(p.destino, texto)), antes)


@router.post("/estudio/pessoa")
def pessoa(request: Request, conteudo: bytes = Depends(_corpo), x_bella_texto: str = Header(""),
           destino: Destino = Query(None), conta: Conta = Depends(admin_do_app), db: Session = Depends(get_db)):
    """/addperson: a pessoa da foto entra na foto base."""
    _limitar(conta)
    antes = _ultimo_id(db, conta)
    aviso = fila_render.adicionar_pessoa(db, conta, "bella", conteudo, _mime(request),
                                         _onde(destino, _cabecalho(x_bella_texto, 1500)))
    return _resposta(db, conta, aviso, antes)


class Alvo(BaseModel):
    model_config = {"extra": "forbid"}
    id: int = Field(ge=1)


# ── Destino (PC ou nuvem), dançar e as ações lidas dos manifestos ───
class Padrao(BaseModel):
    model_config = {"extra": "forbid"}
    destino: Literal["local", "nuvem"]


@router.post("/estudio/destino")
def destino_padrao(p: Padrao, conta: Conta = Depends(admin_do_app), db: Session = Depends(get_db)):
    """O mesmo que o /destino do chat: onde os pedidos rodam quando a tela não diz."""
    _limitar(conta)
    fila_render.comando_destino(db, conta, p.destino)
    atual = fila_render.destino_da_conta(conta)
    # o texto do chat fala do provedor e do crédito da nuvem; no Camarim isso é só da aba Admin
    texto = ("Padrão: nuvem. Os próximos pedidos rodam na GPU da nuvem, mesmo com o PC desligado." if atual == "nuvem"
             else "Padrão: PC. Os próximos pedidos rodam no ComfyUI deste PC.")
    return {"ok": atual == p.destino, "destino": atual, "texto": texto}


class Refazer(BaseModel):
    model_config = {"extra": "forbid"}
    id: int = Field(ge=1)
    destino: Literal["local", "nuvem"] = "local"
    animate1: bool = False               # um Dançar com Animate 2 refeito no PC com o Dançar comum (`/render danca N`)


@router.post("/estudio/refazer")
def refazer(p: Refazer, conta: Conta = Depends(admin_do_app), db: Session = Depends(get_db)):
    """O mesmo que `/render local N` (ou `nuvem N`): o pedido da fila, ou que deu erro, vai para o outro executor.
    Um Dançar com Animate 2 só roda na nuvem: `local` é recusado com a explicação, e `animate1: true` o refaz no PC
    como um Dançar comum (Animate 1), com a mesma foto e o mesmo vídeo.
    Um pedido "rodando" sem notícia há mais de 15 min (o aviso "parado" do andamento) também pode ser refeito: ele
    volta para a fila antes."""
    _limitar(conta)
    progresso_render.soltar_parado(db, conta, p.id)
    aviso = (fila_render.refazer_com_animate1(db, conta, str(p.id)) if p.animate1 and p.destino == "local"
             else fila_render.mudar_destino(db, conta, p.destino, str(p.id)))
    alvo = db.get(RenderPedido, p.id)
    feito = bool(alvo and alvo.conta_id == conta.id and alvo.status == "pendente" and fila_render._destino(alvo) == p.destino)
    return {"ok": feito, "texto": _sem_marcacao(aviso), "pedido": _item(alvo) if feito else None}


# ── A galeria de uma modelo do Solo Models, para o modal do Dançar escolher quem dança ──
_ID_MODELO = re.compile(r"[A-Za-z0-9-]{1,36}")
_ID_MIDIA = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


def _da_modelo(modelo_id: str, midia_id: Optional[str] = None) -> None:
    if not _ID_MODELO.fullmatch(modelo_id) or (midia_id is not None and not _ID_MIDIA.fullmatch(midia_id)):
        raise HTTPException(404, "Não conheço essa foto.")


@router.get("/estudio/modelo/{modelo_id}/galeria")
def galeria_da_modelo(modelo_id: str, conta: Conta = Depends(admin_do_app)):
    """As fotos da galeria de uma modelo, de todos os níveis (os vídeos dela não entram), a capa primeiro e depois
    por nível: `{id, capa, nivel}` de cada. Só leitura. A tela mostra todas para escolher quem dança."""
    _da_modelo(modelo_id)
    _limitar(conta)
    galeria = fila_render.galeria_da_modelo(conta, modelo_id, fresca=True)
    if galeria is None:
        return {"ok": False, "nome": "", "fotos": [], "texto": "Não consegui a galeria desta modelo no Solo Models agora."}
    return {"ok": True, "nome": galeria["nome"],
            "fotos": [{"id": i, "capa": i == galeria["capa"], "nivel": galeria["niveis"].get(i, 0)} for i in galeria["fotos"]],
            "texto": "" if galeria["fotos"] else "Esta modelo não tem fotos na galeria do Solo Models."}


@router.get("/estudio/modelo/{modelo_id}/foto/{midia_id}")
def foto_da_modelo(modelo_id: str, midia_id: str, miniatura: bool = Query(default=False),
                   conta: Conta = Depends(admin_do_app)):
    """Uma foto da galeria da modelo (`?miniatura=true` para a tira do modal). Só as que estão na galeria dela.
    Sem limite por minuto: a tela pede uma miniatura por foto."""
    _da_modelo(modelo_id, midia_id)
    foto = fila_render.midia_da_modelo(conta, modelo_id, midia_id, miniatura)
    if not foto:
        raise HTTPException(404, "Não consegui essa foto no Solo Models agora.")
    return Response(content=base64.b64decode(foto["base64"]), media_type=foto["mime"],
                    headers={"Cache-Control": "private, no-store"})


@router.post("/estudio/modelo/{modelo_id}/foto/{midia_id}")
def usar_foto_da_modelo(modelo_id: str, midia_id: str, conta: Conta = Depends(admin_do_app), db: Session = Depends(get_db)):
    """A foto escolhida na galeria da modelo vira imagem interna e devolve o id, para ir em
    `POST /estudio/danca?foto=<id>` (como a foto do PC em /estudio/danca/foto). Não vira a foto base."""
    _da_modelo(modelo_id, midia_id)
    _limitar(conta)
    p = fila_render.foto_da_modelo(db, conta, modelo_id, midia_id)
    return {"ok": bool(p), "id": p.id if p else 0,
            "texto": "" if p else "Não consegui pegar essa foto da modelo no Solo Models. Escolha outra."}

@router.post("/estudio/danca/foto")
def danca_foto(request: Request, conteudo: bytes = Depends(_corpo), conta: Conta = Depends(admin_do_app),
               db: Session = Depends(get_db)):
    """A foto de "quem dança", enviada antes do vídeo (um corpo binário por pedido: é o que a ponte do app já faz).
    Devolve o id para ir em `POST /estudio/danca?foto=<id>`. Fica como imagem interna: não vira a foto base."""
    _limitar(conta)
    if len(conteudo) > midia.IMAGEM_MAX:
        raise HTTPException(413, f"A foto passa de {midia.IMAGEM_MAX // 1048576} MB.")
    p = fila_render.foto_avulsa(db, conta, conteudo, _mime(request))
    return {"ok": bool(p), "id": p.id if p else 0, "texto": "" if p else "A foto precisa ser JPG, PNG ou WebP."}


@router.post("/estudio/danca")
def danca(request: Request, conteudo: bytes = Depends(_corpo), destino: Destino = Query(None),
          duracao: Optional[int] = Query(default=None, ge=1, le=fila_render.DANCA_MAX_S),
          foto: Optional[int] = Query(default=None, ge=1),
          modelo: Optional[str] = Query(default=None, max_length=36, pattern=r"^[A-Za-z0-9-]+$"),
          acao: Literal["danca", "danca2"] = Query("danca"),
          x_bella_descricao: str = Header(""), conta: Conta = Depends(admin_do_app), db: Session = Depends(get_db)):
    """O /danca do chat: o corpo é o vídeo de referência (.mp4) e a modelo da foto repete o movimento. Na nuvem o
    Solo Bot troca sozinho para a variante `danca_nuvem`.
    A foto: `foto` é o id de uma imagem pronta da conta (da Galeria, ou a enviada por /estudio/danca/foto) e `modelo` é
    uma modelo do Solo Models (vale a capa dela). Com um dos dois, a foto vale só para esta dança: nem a foto base nem
    o vídeo base da conta mudam. Sem nenhum, vale a foto base atual, como no chat."""
    _limitar(conta)
    texto = _cabecalho(x_bella_descricao, 1500)
    if duracao:
        texto = f"{duracao}s {texto}".strip()
    antes = _ultimo_id(db, conta)
    # acao=danca2: o Dançar com Animate 2 (só na nuvem); a descrição é o cenário, e a IA monta o texto do modelo
    pedir = fila_render.dancar2 if acao == "danca2" else fila_render.dancar
    aviso = pedir(db, conta, "bella", conteudo, _mime(request), _onde(destino, texto),
                  foto_id=foto, modelo=None if foto else modelo)
    r = _resposta(db, conta, aviso, antes)
    r["ok"] = bool(r["pedido"] and r["pedido"]["comando"] == acao)
    return r


@router.get("/estudio/acoes")
def acoes(conta: Conta = Depends(admin_do_app), db: Session = Depends(get_db)):
    """As ações do Estúdio, lidas dos manifestos dos workflows (o que cada uma pede e quanto costuma levar)."""
    return {"acoes": acoes_render.listar(db, conta), "destino": fila_render.destino_da_conta(conta)}


@router.post("/estudio/workflow/{workflow}")
async def workflow_livre(workflow: str, request: Request, destino: Destino = Query(None),
                         duracao: Optional[int] = Query(default=None, ge=1, le=60), x_bella_descricao: str = Header(""),
                         conta: Conta = Depends(admin_do_app), db: Session = Depends(get_db)):
    """Um workflow que só existe como manifesto (sem comando próprio no Solo Bot): o corpo, se houver, é o arquivo que
    ele pede (foto ou vídeo de referência). A foto base entra sozinha quando o workflow tem o campo `imagem`."""
    _limitar(conta)
    acao = acoes_render.do_workflow(workflow) if re.fullmatch(r"[a-z0-9_]{1,40}", workflow) else None
    if not acao:
        raise HTTPException(404, "Não achei esse workflow entre as ações do Estúdio.")
    partes, total = [], 0
    async for parte in request.stream():
        total += len(parte)
        if total > midia.VIDEO_MAX:
            raise HTTPException(413, f"O arquivo passa de {midia.VIDEO_MAX // 1048576} MB.")
        partes.append(parte)
    anexo = b"".join(partes) or None
    if (acao["pede"].get("video") or acao["pede"].get("foto")) and not anexo:
        raise HTTPException(422, "Faltou o arquivo que este workflow pede.")
    texto = _cabecalho(x_bella_descricao, 1500)
    if acao["pede"].get("texto") == "obrigatorio" and not texto:
        raise HTTPException(422, "Escreva o que deve acontecer.")
    antes = _ultimo_id(db, conta)
    aviso = fila_render.pedir_workflow(db, conta, "bella", workflow, acao["tipo"], texto, duracao, anexo, _mime(request),
                                       com_base=bool(acao["pede"].get("base")), destino=destino)
    r = _resposta(db, conta, aviso, antes)
    r["ok"] = bool(r["pedido"] and r["pedido"]["comando"] in (fila_render.WORKFLOW_LIVRE, fila_render.HD, fila_render.CASAL))
    return r


@router.post("/estudio/video-base")
def video_base(p: Alvo, conta: Conta = Depends(admin_do_app), db: Session = Depends(get_db)):
    """/video <n>: este vídeo volta a ser o vídeo base."""
    _limitar(conta)
    aviso, _ = fila_render.comando_video(db, conta, str(p.id))
    return {"ok": conta.render_video_id == p.id, "texto": _sem_marcacao(aviso)}


@router.post("/estudio/cancelar")
def cancelar(p: Alvo, conta: Conta = Depends(admin_do_app), db: Session = Depends(get_db)):
    _limitar(conta)
    aviso = fila_render.comando(db, conta, f"cancelar {p.id}")
    alvo = db.get(RenderPedido, p.id)
    return {"ok": bool(alvo and alvo.conta_id == conta.id and alvo.status == "cancelado"), "texto": _sem_marcacao(aviso)}


class Chave(BaseModel):
    model_config = {"extra": "forbid"}
    ligado: Optional[bool] = None            # vazio: alterna


@router.post("/estudio/autorender")
def autorender(p: Chave, conta: Conta = Depends(admin_do_app), db: Session = Depends(get_db)):
    _limitar(conta)
    aviso = fila_render.alternar(db, conta, "" if p.ligado is None else "ligar" if p.ligado else "desligar")
    return {"ok": True, "ligado": fila_render.ligado(conta), "texto": _sem_marcacao(aviso)}


class Modelo(BaseModel):
    model_config = {"extra": "forbid"}
    id: Optional[str] = Field(default=None, max_length=36, pattern=r"^[A-Za-z0-9-]+$")    # vazio: Bella (Legado)
    destino: Destino = None     # aceito por igualdade com as outras rotas: trocar de modelo não gera pedido


@router.post("/estudio/modelo")
def modelo(p: Modelo, conta: Conta = Depends(admin_do_app), db: Session = Depends(get_db)):
    """Troca a modelo selecionada: a mesma escolha do /models (vale para a conversa e para o Solo Render)."""
    _limitar(conta)
    from nucleo import models
    try:
        models.escolher(db, conta, p.id)
    except models.ErroModels as erro:
        raise HTTPException(503, str(erro)) from None
    return {"ok": True, "modelo": _modelo(conta, False)}


# ── Vozes (VoiceStudio) ─────────────────────────────────────────────
AMOSTRA_MAX = 20 * 1024 * 1024
FRASE_TESTE = "Oi, aqui é a Bella. Se você está me ouvindo, a minha voz está funcionando."


def _chave_voz(conta: Conta) -> tuple:
    return ("bella", str(conta.id))          # onde a amostra fica guardada 30 min se a criação falhar


def _vozes():
    from nucleo import voicestudio
    if not voicestudio.disponivel_servidor():
        raise HTTPException(503, "O VoiceStudio não está configurado no servidor (VOICESTUDIO_URL).")
    return voicestudio.listar_vozes(forcar=True)


def _voz_da_lista(voice_id: str) -> dict:
    achada = next((v for v in _vozes() if v["voice_id"] == voice_id), None)
    if not achada:
        raise HTTPException(404, "Não achei essa voz no VoiceStudio. Atualize a lista.")
    return achada


@router.get("/vozes")
def vozes(conta: Conta = Depends(admin_do_app)):
    from nucleo import fala, roteador, voicestudio
    configurado = voicestudio.disponivel_servidor()
    itens = voicestudio.listar_vozes(forcar=True) if configurado else []
    atual = voicestudio.voz_id()
    guardada = roteador.amostra_guardada(_chave_voz(conta))
    return {"configurado": configurado, "em_uso": atual or None, "motor": fala.motor_escolhido(),
            "vozes": [{"voice_id": v["voice_id"], "nome": v["nome"], "em_uso": v["voice_id"] == atual} for v in itens],
            "amostra_guardada": guardada[0] if guardada else None,
            "minimo_s": roteador.CLONAR_MIN_SEGUNDOS}


class Voz(BaseModel):
    model_config = {"extra": "forbid"}
    voice_id: str = Field(min_length=1, max_length=120)


@router.post("/vozes/usar")
def usar_voz(p: Voz, conta: Conta = Depends(admin_do_app), db: Session = Depends(get_db)):
    """O mesmo que o /usarvoz: esta passa a ser a voz do VoiceStudio."""
    _limitar(conta)
    from database import gravar_config
    from nucleo import voicestudio
    achada = _voz_da_lista(p.voice_id)
    gravar_config(db, voicestudio.CHAVE_VOZ, achada["voice_id"])
    return {"ok": True, "texto": f"Voz {achada['nome']} escolhida.", "em_uso": achada["voice_id"]}


class Teste(BaseModel):
    model_config = {"extra": "forbid"}
    voice_id: Optional[str] = Field(default=None, min_length=1, max_length=120)   # vazio: a voz em uso
    frase: str = Field(default="", max_length=200)


@router.post("/vozes/testar")
def testar_voz(p: Teste, conta: Conta = Depends(admin_do_app)):
    """O mesmo que o /testarvoz, podendo ouvir uma voz da lista sem trocar a que está em uso."""
    _limitar(conta)
    from nucleo import voicestudio
    alvo = _voz_da_lista(p.voice_id) if p.voice_id else None
    if not voicestudio.disponivel():
        return {"ok": False, "texto": "Escolha primeiro uma voz do VoiceStudio (botão Usar)."}
    inicio = time.monotonic()
    audio = voicestudio.sintetizar(p.frase.strip() or FRASE_TESTE, "whatsapp", id_voz=alvo["voice_id"] if alvo else None)
    if not audio:
        return {"ok": False, "texto": "O VoiceStudio não gerou o áudio agora (computador desligado, ocupado ou voz com "
                                      "problema). Tente de novo em instantes."}
    return {"ok": True, "texto": f"Gerada em {time.monotonic() - inicio:.1f} s.", "audio_base64": audio["base64"],
            "mime": audio["mime"]}


@router.post("/vozes/apagar")
def apagar_voz(p: Voz, conta: Conta = Depends(admin_do_app), db: Session = Depends(get_db)):
    """O mesmo que o /apagarvoz (a confirmação é da tela). Se era a voz em uso, a escolha é limpa."""
    _limitar(conta)
    from database import gravar_config
    from nucleo import voicestudio
    alvo = _voz_da_lista(p.voice_id)
    r = voicestudio.apagar_perfil(alvo["voice_id"])
    if not r["ok"]:
        return {"ok": False, "texto": f"Não consegui apagar {alvo['nome']}: {r['erro']}."}
    extra = ""
    if voicestudio.voz_id() == alvo["voice_id"]:
        gravar_config(db, voicestudio.CHAVE_VOZ, "")
        extra = " Era a voz em uso: escolha outra."
    if r.get("aviso"):
        extra += f" Atenção: {r['aviso']}."
    return {"ok": True, "texto": f"Voz {alvo['nome']} apagada do VoiceStudio.{extra}"}


def _segundos_wav(conteudo: bytes) -> Optional[float]:
    try:
        with wave.open(io.BytesIO(conteudo), "rb") as wav:
            return wav.getnframes() / wav.getframerate()
    except (wave.Error, EOFError, ZeroDivisionError):
        return None


def _resultado_da_clonagem(r: dict) -> dict:
    if r["estado"] == "existe":
        return {"ok": False, "estado": "existe", "nome": r["nome"], "pode_repetir": False,
                "texto": f"Já existe uma voz chamada {r['nome']}. Escolha outro nome."}
    if r["estado"] == "falhou":
        return {"ok": False, "estado": "falhou", "nome": r["nome"], "pode_repetir": True,
                "texto": f"Não consegui criar a voz: {r['erro']}. Guardei a amostra por 30 minutos: use Repetir "
                         "para tentar de novo sem gravar outra vez."}
    return {"ok": True, "estado": "criada", "nome": r["nome"], "pode_repetir": False, "texto": f"Voz {r['nome']} criada."}


@router.post("/vozes/clonar")
def clonar_voz(request: Request, conteudo: bytes = Depends(_corpo), x_bella_nome: str = Header(""),
               conta: Conta = Depends(admin_do_app)):
    """O mesmo que o /clonarvoz: a amostra (gravada no app ou um arquivo de áudio) vira uma voz clonada."""
    _limitar(conta)
    from nucleo import roteador, voicestudio
    if not voicestudio.disponivel_servidor():
        raise HTTPException(503, "O VoiceStudio não está configurado no servidor (VOICESTUDIO_URL).")
    nome = _cabecalho(x_bella_nome, 60)
    if not nome:
        raise HTTPException(422, "Diga o nome da voz.")
    tipo = _mime(request)
    if tipo not in voicestudio._EXTENSOES:
        raise HTTPException(422, "A amostra precisa ser um áudio (WAV, MP3, OGG, M4A, AAC ou WebM).")
    if len(conteudo) > AMOSTRA_MAX:
        raise HTTPException(413, f"A amostra passa de {AMOSTRA_MAX // 1048576} MB.")
    segundos = _segundos_wav(conteudo) if tipo in ("audio/wav", "audio/x-wav") else None
    if segundos is not None and segundos < roteador.CLONAR_MIN_SEGUNDOS:
        raise HTTPException(422, "Esse áudio ficou curto. Grave pelo menos 10 segundos, falando normalmente.")
    return _resultado_da_clonagem(roteador.criar_voz_clonada(_chave_voz(conta), nome, conteudo, tipo))


@router.post("/vozes/repetir")
def repetir_voz(conta: Conta = Depends(admin_do_app)):
    """O mesmo que o /clonarvoz repetir: tenta de novo com a amostra guardada (30 min)."""
    _limitar(conta)
    from nucleo import roteador, voicestudio
    if not voicestudio.disponivel_servidor():
        raise HTTPException(503, "O VoiceStudio não está configurado no servidor (VOICESTUDIO_URL).")
    guardada = roteador.amostra_guardada(_chave_voz(conta))
    if not guardada:
        return {"ok": False, "estado": "sem_amostra", "nome": None, "pode_repetir": False,
                "texto": "Não há amostra guardada para repetir. Grave ou escolha o áudio de novo."}
    return _resultado_da_clonagem(roteador.criar_voz_clonada(_chave_voz(conta), *guardada))
