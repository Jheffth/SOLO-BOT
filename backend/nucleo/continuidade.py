# -*- coding: utf-8 -*-
"""Âncora fixa de identidade nas correntes do /continuar e do /estender (RENDER.md, "Âncora fixa de identidade").

Tudo aqui só vale com `fila_render.CONTINUIDADE_FIXA` ligada; desligada, nenhuma função muda o pedido.

- **Âncora:** a foto de referência da corrente (a que começou o vídeo, ou a base trocada de propósito com `/base`
  depois disso). Fica no pedido-pai da corrente (o /animafoto ou o vídeo enviado), em `detalhes["ancora"]`, e é a
  ref1 de todos os trechos.
- **Ficha:** a aparência dela em inglês (cabelo, olhos, rosto, sobrancelhas, pele, corpo, "young adult woman, adult
  features"), escrita UMA vez pela IA de texto a partir da foto da âncora e somada sem mudança a todos os positivos.
- **Texto da IA:** com a ficha, a IA do /continuar não descreve a aparência dela (só ação, lugar, luz e câmera) e só
  diz que ela está molhada enquanto a cena é na água ou logo na saída.
- **Contra a deriva:** o workflow de vídeo não tem negativo (BasicGuider, CFG 1 no turbo de 4 passos), então o que
  seria o negativo entra no positivo, em frases afirmativas (`CONTRA_DERIVA`).
"""
import base64
import json
import logging
import re
from typing import Optional

from sqlalchemy.orm import Session

from database import Conta, RenderPedido

log = logging.getLogger("solobot.render")

COMANDOS = ("estender", "continuar")          # o /corte e a entrada de pessoa seguem como antes

INSTRUCAO_FICHA = """You describe the fixed physical appearance of the adult woman in the photo, for a video model
that must keep her identical in every shot. Write ONE short English paragraph (at most 90 words) that starts exactly
with "A young adult woman, adult features," and then gives, in this order: hair (color, length, texture), eyes (color,
shape), face shape, eyebrows (color, thickness), skin (tone, freckles, marks), body type and proportions (build, breast
size, waist, hips), in plain neutral words. Do not mention a number for her age, clothes, nudity, pose, expression,
makeup she is not wearing, wetness, water, place, light or camera. Adults only: if she could look under 18, answer
only RECUSA. Answer only with the paragraph, no quotes, no comments."""

# O que seria o negativo ("heavy makeup, older face, aged, different face, different person, sharp jawline, changed
# body proportions, enlarged breasts, enlarged hips"), dito como o que deve ficar igual.
CONTRA_DERIVA = ("Her face stays exactly the face of <Picture 1> for the whole video: the same person, the same youthful "
                 "adult age, a natural face without heavy makeup, a soft jawline, the same eyebrows; her body keeps "
                 "exactly the proportions above, breasts and hips the same size, never larger.")

REGRAS_DO_TEXTO = """

FIXED APPEARANCE (this sequence uses a fixed appearance sheet that is added to your prompt separately):
- never describe her appearance: no hair color or style, eye color, face, eyebrows, makeup, age, skin tone, body
  shape, breast or hip size. Refer to her only as "the woman" or "she". Write only action, place, light and camera;
- wetness: say her skin or hair is wet only while she is in the water or has just come out of it (this segment or the
  previous one). Once she is away from the water, write "her skin and hair are dry" and never mention droplets."""

_FICHA_MAX = 900


def _detalhes(p: Optional[RenderPedido]) -> dict:
    try:
        d = json.loads(p.detalhes) if p is not None and p.detalhes else {}
    except (TypeError, ValueError):
        return {}
    return d if isinstance(d, dict) else {}


def inicio_da_corrente(db: Session, video: Optional[RenderPedido]) -> Optional[RenderPedido]:
    """O pedido-pai: o /animafoto ou o vídeo enviado que começou a corrente deste vídeo."""
    from nucleo import fila_render
    p, passos = video, 0
    while p and p.comando in fila_render.CONTINUACOES and p.base_id and passos < 500:
        p = db.get(RenderPedido, p.base_id)
        passos += 1
    return p if p and p.comando in fila_render.INICIOS_DE_VIDEO else None


def ancora(db: Session, video: Optional[RenderPedido]) -> dict:
    """{"foto": id, "ficha": texto} guardada no pedido-pai da corrente de `video` ({} se não há)."""
    a = _detalhes(inicio_da_corrente(db, video)).get("ancora")
    return a if isinstance(a, dict) else {}


def _gravar(pai: RenderPedido, valor: dict) -> None:
    d = _detalhes(pai)
    d["ancora"] = valor
    pai.detalhes = json.dumps(d, ensure_ascii=False)


def _base_manual(db: Session, conta: Conta, video: RenderPedido, depois_de: int) -> Optional[RenderPedido]:
    """A foto base trocada de propósito (`/base` com foto, ou a foto do Solo Models) depois de `depois_de`."""
    from nucleo import fila_render
    base = fila_render.base_atual(db, conta, video.modelo_id)
    return base if base and base.comando == "base" and base.id > depois_de else None


def ficha_de(foto: bytes, mime: str = "image/jpeg", espera: float = 40) -> Optional[str]:
    """A ficha de aparência escrita pela IA de texto (a mesma do /continuar) olhando a foto. None se não saiu."""
    from nucleo import fila_render, grok
    try:
        saida = grok.gerar(INSTRUCAO_FICHA, "Describe the woman in the attached photo.", max_tokens=300,
                           temperatura=0, timeout=espera, imagens=[(mime, base64.b64encode(foto).decode("ascii"))])
    except Exception:  # noqa: BLE001
        log.exception("Âncora: falha ao escrever a ficha de aparência")
        return None
    saida = re.sub(r"\s+", " ", re.sub(r"^```[a-z]*\s*|\s*```$", "", (saida or "").strip())).strip().strip('"“”').strip()
    if not saida or len(saida) > _FICHA_MAX or fila_render.parece_recusa(saida) or saida.upper().startswith("RECUSA"):
        return None
    if fila_render._tem_termo_de_menor(saida):
        log.warning("Âncora: a ficha tinha termos que sugerem menor de idade; descartada")
        return None
    if not saida.lower().startswith("a young adult woman, adult features"):
        saida = "A young adult woman, adult features. " + saida
    return saida if saida.endswith(".") else saida + "."


def preparar(db: Session, conta: Conta, video: Optional[RenderPedido]) -> dict:
    """Antes de um /continuar ou /estender (com a chave ligada): garante a âncora no pedido-pai da corrente e devolve
    {"foto", "ficha"} ({} sem corrente ou sem foto). A ficha é escrita uma vez; muda só se a base for trocada com
    `/base` depois que a âncora foi gravada."""
    from nucleo import fila_render
    pai = inicio_da_corrente(db, video)
    if not pai:
        return {}
    atual = ancora(db, video)
    manual = _base_manual(db, conta, video, max(pai.id, atual.get("foto") or 0))
    if atual.get("ficha") and not manual:
        return atual
    foto = manual or (db.get(RenderPedido, atual["foto"]) if atual.get("foto") else None) or fila_render.rosto_do_video(db, video)
    envio = None if manual or (atual.get("foto") and not atual.get("envio")) else fila_render._rosto_do_envio(db, video)
    alvo = envio or (fila_render.caminho(foto) if foto else None)
    if not alvo or not foto:
        return atual
    ficha = ficha_de(alvo.read_bytes(), fila_render._MIME_EXT.get(alvo.suffix.lower(), "image/jpeg"))
    novo = {"foto": foto.id, "ficha": ficha or ""}
    if envio:
        novo["envio"] = True                 # a corrente começou num vídeo enviado: a ref1 é o quadro dele
    _gravar(pai, novo)
    db.commit()
    log.info("Âncora da corrente #%s: foto #%s%s", pai.id, foto.id, "" if ficha else " (sem ficha: a IA não escreveu)")
    return novo


def foto_da_ancora(db: Session, video: Optional[RenderPedido]):
    """O arquivo da ref1 travada (Path) ou None (vale o de sempre)."""
    from nucleo import fila_render
    a = ancora(db, video)
    if not a.get("foto"):
        return None
    if a.get("envio"):
        return fila_render._rosto_do_envio(db, video)
    foto = db.get(RenderPedido, a["foto"])
    return fila_render.caminho(foto) if foto else None


def positivo(db: Session, p: RenderPedido) -> str:
    """O positivo que vai para o agente: o do pedido e, num trecho da corrente com ficha, a ficha e a frase contra a
    deriva, sempre o mesmo texto. Com a chave desligada (ou sem ficha), o do pedido, sem mudar nada."""
    from nucleo import fila_render
    if not fila_render.CONTINUIDADE_FIXA or p.comando not in COMANDOS or not p.base_id:
        return p.positivo
    ficha = ancora(db, db.get(RenderPedido, p.base_id)).get("ficha")
    if not ficha:
        return p.positivo
    return f"{p.positivo.strip()} Her fixed appearance: {ficha} {CONTRA_DERIVA}"


def ids_protegidos(db: Session, video: Optional[RenderPedido]) -> set:
    """A foto da âncora não pode sumir na limpeza enquanto a corrente é o vídeo base."""
    foto = ancora(db, video).get("foto")
    return {foto} if foto else set()
