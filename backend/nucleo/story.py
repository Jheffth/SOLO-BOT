# -*- coding: utf-8 -*-
"""/Story: um vídeo longo montado sozinho, trecho por trecho, a partir da foto base (RENDER.md, seção "/Story").

Fase 1 (roteiro de quem pede, sem elenco):

- `/Story` sozinho, ou `/Story aleatório [tom]` (fase 4): a IA inventa a história com o arsenal de
  `story_arsenal.json` (situações, arcos, formatos, papéis aprovados, ganchos), combinando com a foto base e sem
  repetir as últimas 24 histórias da conta; sempre explícita, até um clímax, com 1 a 5 min de vídeo.
- `/Story [8s] [nuvem|local] <o que acontece>`: a IA vê a foto base e divide o texto em cenas; cada cena dura vários
  trechos (mínimo 2, 3 nos momentos principais; o número dado pelo usuário vale). Uma 2ª chamada confere se o roteiro
  só divide o texto (a mesma conferência do /continuar em partes). Sem aprovação do roteiro.
- O 1º trecho é um `animafoto` da foto base; os outros são `continuar` comuns, na fila de sempre (PC ou nuvem).
- Cada trecho é escrito SÓ quando o anterior fica pronto: a IA lê o último quadro, atualiza o **estado da cena**
  (roupa peça por peça, quem está em cena, posição, lugar) e escreve o próximo. 1º trecho de cada cena = a ação nova,
  com transição gradual e verificação; os seguintes = a mesma ação, com variações de ritmo, olhar e respiração.
- Entrega no fim de cada cena ("cena 2 de 4") e o vídeo inteiro no fim (decisão de 05/12/2026: entregar a cada
  trecho mandaria dezenas de vídeos crescentes e passaria de 50 MB no Telegram).
- Falha de vez num trecho (depois das tentativas da fila): o Story para e o que ficou pronto vai para o chat.
  `/story cancelar` (ou `/render cancelar N` num trecho) para tudo; o que saiu é o vídeo base, para seguir com
  `/continuar`. A IA não escreveu o próximo trecho: vale a frase fixa de continuidade, e o Story nunca fica parado.

Quem pede espera o trecho anterior: o agente só recebe o próximo depois que a IA o escreve, num fio à parte (a IA pode
levar mais que o prazo do /concluir do agente). Se o servidor reiniciar nesse meio, `/story retomar` refaz o passo.
"""
import base64
import json
import logging
import math
import os
import re
import threading
from datetime import datetime
from typing import Optional

from sqlalchemy.orm import Session

import config
from database import Conta, RenderPedido, SessionLocal, StoryRun

log = logging.getLogger("solobot.render")

MAX_CENAS = 10
TRECHOS_MIN, TRECHOS_MAX = 2, 8
MINUTOS_POR_TRECHO = 5           # 4 a 6 min por trecho no PC (RENDER.md)
ARSENAL = os.path.join(os.path.dirname(__file__), "story_arsenal.json")
MEMORIA = 24                     # o aleatório evita repetir as últimas 24 histórias da conta
ALEATORIO_MIN_S, ALEATORIO_MAX_S = 60, 300                # decisão de 30/11/2026: de 1 a 5 min de vídeo
_ALEATORIO = re.compile(r"^\s*(?:aleat[oó]ri[oa]|surpresa|surpreenda[- ]me|surpreende)\b[\s,:;\-–]*", re.I)
EM_SEGUNDO_PLANO = True          # os testes desligam: o próximo trecho é escrito na mesma chamada

INSTRUCAO_ROTEIRO = """You plan an adult image-to-video STORY that is generated as consecutive segments of a few
seconds each, all in one continuous shot that starts from the STARTING PHOTO (attached when available). You receive
the user's STORY (Portuguese) and the duration of one segment. You do NOT write prompts: you only split the story into
scenes and decide how many segments each scene lasts.
Answer with STRICT JSON only, no comments, no markdown:
{"cenas": [{"acao": "<Portuguese: what happens in this scene>", "trechos": 3, "mudanca": false}]}
Rules:
- use ONLY what the story says, in the user's order. Every action, position and camera move of the story appears in
  exactly one scene, in the user's words or very close to them. Never add an action, a position or a person that is
  not in the story; never swap a position or an act for another;
- scene 1 starts from the photo: it begins with what the photo shows and the first thing the story asks;
- "trechos" = how many segments the scene lasts: at least 2, 3 for the main moments of the story, at most 8. If the
  user gives a number of segments (for one scene or for all), use exactly that number;
- "mudanca" is true when the scene changes the position, the act or the camera compared with the scene before;
  always false for scene 1;
- at most 10 scenes. Adults only."""

INSTRUCAO_ESTADO = """You keep the STATE of an adult video scene between segments. You receive the PREVIOUS STATE
(JSON, may be empty) and an IMAGE: the starting photo or the last frame of the video so far. Answer with the CURRENT
STATE as STRICT JSON only, no comments, no markdown, values in Portuguese:
{"roupa": [{"peca": "<item>", "como": "<vestida | afastada | aberta | levantada | abaixada | tirada>", "quem": "<who>"}],
 "pessoas": ["<who is in the scene, short description>"], "posicao": "<pose and position of each person>",
 "lugar": "<place and light>"}
Rules: what the image shows wins. An item already in the PREVIOUS STATE never disappears: if it was taken off it stays
listed as "tirada"; it only changes when the image shows the change. A person only leaves the list if the image shows
they left. Adults only."""

INSTRUCAO_ALEATORIO = """You invent an adult image-to-video STORY that is generated as consecutive segments of a few
seconds each, in one continuous shot that starts from the STARTING PHOTO (attached). You receive the ARSENAL
(situations, arcs, formats, partner roles and visual hooks, in Portuguese), the RECENT STORIES of this account, an
optional TONE asked by the user, the duration of one segment and the allowed total number of segments.
Answer with STRICT JSON only, no comments, no markdown, texts in Portuguese:
{"titulo": "<short title that creates curiosity>", "situacao": "<one situation of the arsenal>",
 "formato": "<one format of the arsenal>", "papel": "<one partner role of the arsenal, or empty when she is alone>",
 "gancho": "<one visual hook of the arsenal>",
 "cenas": [{"acao": "<what happens in this scene>", "trechos": 3, "mudanca": false}]}
Rules:
- pick the situation, format and hook that fit her outfit and the place in the photo, and never repeat the
  situation + format + hook of a RECENT STORY;
- every decision is yours, including adding a partner or not. A partner is an adult man in ONE of the listed roles,
  described by you; never a family member, never a real or famous person; nobody else enters the story;
- the story follows one of the arcs: it starts from what the photo shows, is always explicit, escalates step by step
  and reaches a climax near the end, then a short final scene. Follow the TONE when there is one;
- the sum of "trechos" is within the allowed total; each scene lasts 2 to 8 segments (3 or more for the main
  moments); at most 10 scenes; "mudanca" is true when a scene changes the position, the act or the camera, and false
  for scene 1;
- adults only."""

INSTRUCAO_MESMA_ACAO = ("continuar a mesma ação desta cena ({acao}), sem ação nova nem troca de posição: só "
                        "variações naturais de ritmo, olhar, respiração e expressão")


class _Avancar(Exception):
    pass


# ── Leitura das respostas da IA ──────────────────────────────────────
def _limpo(saida) -> str:
    return re.sub(r"^```[a-z]*\s*|\s*```$", "", (saida or "").strip()).strip()


def _json(saida) -> Optional[dict]:
    m = re.search(r"\{.*\}", _limpo(saida), re.S)
    try:
        dados = json.loads(m.group(0)) if m else None
    except ValueError:
        return None
    return dados if isinstance(dados, dict) else None


def _gerar(instrucao: str, texto: str, imagem: Optional[bytes] = None, **k) -> Optional[str]:
    from nucleo import grok
    imagens = [("image/jpeg", base64.b64encode(imagem).decode("ascii"))] if imagem else None
    try:
        return grok.gerar(instrucao, texto, imagens=imagens, **k)
    except Exception:  # noqa: BLE001
        log.exception("Story: a IA de texto falhou")
        return None


def ler_roteiro(saida) -> Optional[dict]:
    """O JSON do roteiro, validado: de 1 a MAX_CENAS cenas, cada uma com `acao`, `trechos` (inteiro) e `mudanca`."""
    dados = _json(saida)
    if not dados or not isinstance(dados.get("cenas"), list) or not 1 <= len(dados["cenas"]) <= MAX_CENAS:
        return None
    cenas = []
    for n, c in enumerate(dados["cenas"], 1):
        if not isinstance(c, dict) or not isinstance(c.get("acao"), str) or not c["acao"].strip():
            return None
        trechos = c.get("trechos")
        if isinstance(trechos, bool) or not isinstance(trechos, int):
            return None
        cenas.append({"acao": c["acao"].strip()[:500], "trechos": max(TRECHOS_MIN, min(TRECHOS_MAX, trechos)),
                      "mudanca": bool(c.get("mudanca")) and n > 1})
    return {"cenas": cenas}


def caber(roteiro: dict, maximo: int) -> dict:
    """O roteiro em no máximo `maximo` trechos: tira um trecho da cena mais longa, sem descer de 2 por cena; se ainda
    não couber, as últimas cenas se juntam."""
    cenas = [dict(c) for c in roteiro["cenas"]]
    extra = {k: v for k, v in roteiro.items() if k != "cenas"}
    while sum(c["trechos"] for c in cenas) > maximo:
        maior = max(cenas, key=lambda c: c["trechos"])
        if maior["trechos"] > TRECHOS_MIN:
            maior["trechos"] -= 1
        elif len(cenas) > 1:
            ultima = cenas.pop()
            cenas[-1]["acao"] = f"{cenas[-1]['acao'].rstrip(' .;')}; depois {ultima['acao']}"[:900]
        else:
            break
    return {**extra, "cenas": cenas}


# ── Modo aleatório (fase 4) ──────────────────────────────────────────
def arsenal() -> dict:
    with open(ARSENAL, encoding="utf-8") as f:
        return json.load(f)


def recentes(db: Session, conta: Conta) -> list:
    """O que as últimas MEMORIA histórias aleatórias da conta usaram: [{situacao, formato, papel, gancho}]."""
    usados = []
    for s in (db.query(StoryRun).filter(StoryRun.conta_id == conta.id).order_by(StoryRun.id.desc()).limit(MEMORIA * 3)):
        sorteio = roteiro_de(s).get("sorteio")
        if isinstance(sorteio, dict):
            usados.append(sorteio)
            if len(usados) >= MEMORIA:
                break
    return usados


def limites_aleatorio(duracao: int) -> tuple:
    """(mínimo, máximo) de trechos para 1 a 5 min de vídeo, dentro do teto do Story."""
    maximo = max(TRECHOS_MIN, min(config.STORY_MAX_TRECHOS, ALEATORIO_MAX_S // max(1, duracao)))
    return min(maximo, math.ceil(ALEATORIO_MIN_S / max(1, duracao))), maximo


def esticar(roteiro: dict, minimo: int) -> dict:
    """Ao menos `minimo` trechos: soma trechos às cenas, da última (o clímax) para trás, até 8 por cena."""
    cenas = [dict(c) for c in roteiro["cenas"]]
    while sum(c["trechos"] for c in cenas) < minimo:
        cabe = [c for c in reversed(cenas) if c["trechos"] < TRECHOS_MAX]
        if not cabe:
            break
        min(cabe, key=lambda c: c["trechos"])["trechos"] += 1
    return {**roteiro, "cenas": cenas}


def ler_aleatorio(saida, banco: dict) -> Optional[dict]:
    """O roteiro inventado, validado: as cenas como no roteiro comum e o que foi escolhido do arsenal. Papel fora da
    lista aprovada: não serve."""
    dados = _json(saida)
    roteiro = ler_roteiro(saida)
    if not dados or not roteiro:
        return None
    papel = str(dados.get("papel") or "").strip()
    if papel and papel.lower() not in {x.lower() for x in banco["papeis"]}:
        return None
    sorteio = {c: str(dados.get(c) or "").strip()[:200] for c in ("situacao", "formato", "gancho")}
    sorteio["papel"] = papel
    titulo = re.sub(r"\s+", " ", str(dados.get("titulo") or "")).strip()[:120]
    return {**roteiro, "titulo": titulo, "sorteio": sorteio}


def inventar(tom: str, duracao: int, foto: Optional[bytes], usados: list) -> Optional[dict]:
    """O roteiro do /Story aleatório, ou None se a IA não deu um que sirva em duas tentativas."""
    banco = arsenal()
    minimo, maximo = limites_aleatorio(duracao)
    recentes_txt = "\n".join(f"- {u.get('situacao')} · {u.get('formato')} {u.get('papel') or ''} · {u.get('gancho')}"
                              for u in usados) or "(none)"
    texto = (f"ARSENAL: {json.dumps({k: banco[k] for k in ('situacoes', 'arcos', 'formatos', 'papeis', 'ganchos')}, ensure_ascii=False)}\n"
             f"RECENT STORIES (do not repeat):\n{recentes_txt}\n"
             f"TONE (Portuguese): {tom or 'none, you choose'}\n"
             f"SEGMENT DURATION: {duracao} seconds\nALLOWED TOTAL SEGMENTS: between {minimo} and {maximo}")
    if foto:
        texto += "\nSTARTING PHOTO: attached image"
    for tentativa in (1, 2):
        roteiro = ler_aleatorio(_gerar(INSTRUCAO_ALEATORIO, texto[:9000], foto, max_tokens=2000, temperatura=.9,
                                       timeout=60), banco)
        if roteiro:
            return caber(esticar(roteiro, minimo), maximo)
        log.info("Story aleatório: o roteiro não serviu (tentativa %s de 2)", tentativa)
    return None


def roteiro_fiel(pedido: str, roteiro: dict) -> bool:
    from nucleo import continuar_partes
    return continuar_partes.plano_fiel(pedido, {"segmentos": [{"acao": c["acao"]} for c in roteiro["cenas"]]})


def planejar(pedido: str, duracao: int, foto: Optional[bytes]) -> dict:
    """O roteiro em cenas. JSON inválido ou infiel ao texto: tenta mais uma vez; de novo, uma cena só com o texto
    inteiro em 3 trechos."""
    texto = f"SEGMENT DURATION: {duracao} seconds\nSTORY (Portuguese): {pedido}"[:5000]
    if foto:
        texto += "\nSTARTING PHOTO: attached image"
    for tentativa in (1, 2):
        roteiro = ler_roteiro(_gerar(INSTRUCAO_ROTEIRO, texto, foto, max_tokens=1500, temperatura=.2, timeout=60))
        if roteiro and (len(roteiro["cenas"]) == 1 or roteiro_fiel(pedido, roteiro)):
            return caber(roteiro, config.STORY_MAX_TRECHOS)
        log.info("Story: o roteiro não serviu (tentativa %s de 2)", tentativa)
    return {"cenas": [{"acao": pedido[:900], "trechos": 3, "mudanca": False}]}


def ler_estado(imagem: Optional[bytes], anterior: Optional[dict]) -> Optional[dict]:
    """O estado da cena visto na imagem; None se não deu (aí fica o anterior)."""
    if not imagem:
        return None
    texto = "PREVIOUS STATE: " + json.dumps(anterior or {}, ensure_ascii=False)[:2000] + "\nIMAGE: attached"
    estado = _json(_gerar(INSTRUCAO_ESTADO, texto, imagem, max_tokens=600, temperatura=0, timeout=40))
    if not estado or len(json.dumps(estado, ensure_ascii=False)) > 3000:
        return None
    return estado


def _contexto(estado: Optional[dict], roteiro: dict, cena: int) -> Optional[str]:
    linhas = []
    if estado:
        linhas.append("SCENE STATE (keep it consistent: nothing comes back or disappears without a reason): "
                      + json.dumps(estado, ensure_ascii=False)[:1800])
    seguinte = roteiro["cenas"][cena]["acao"] if cena < len(roteiro["cenas"]) else None
    if seguinte:
        linhas.append(f"NEXT SCENE OF THE STORY (Portuguese, do NOT start it yet): {seguinte[:300]}")
    return "\n".join(linhas) or None


# ── Registro ─────────────────────────────────────────────────────────
def _detalhes(p: Optional[RenderPedido]) -> dict:
    from nucleo import continuar_partes
    return continuar_partes.detalhes(p)


def do_pedido(db: Session, p: Optional[RenderPedido]) -> Optional[StoryRun]:
    sid = _detalhes(p).get("story")
    if not isinstance(sid, int):
        return None
    s = db.get(StoryRun, sid)
    return s if s and s.conta_id == p.conta_id else None


def roteiro_de(s: StoryRun) -> dict:
    try:
        return json.loads(s.roteiro)
    except (TypeError, ValueError):
        return {"cenas": []}


def estado_de(s: StoryRun) -> Optional[dict]:
    try:
        return json.loads(s.estado) if s.estado else None
    except ValueError:
        return None


def ativo(db: Session, conta: Conta) -> Optional[StoryRun]:
    return (db.query(StoryRun).filter(StoryRun.conta_id == conta.id, StoryRun.status == "rodando")
            .order_by(StoryRun.id.desc()).first())


def trechos_abertos(db: Session, s: StoryRun) -> list:
    from nucleo import fila_render
    abertos = db.query(RenderPedido).filter(RenderPedido.conta_id == s.conta_id,
                                            RenderPedido.status.in_(fila_render.ESTADOS_ABERTOS),
                                            RenderPedido.detalhes.isnot(None)).all()
    return [p for p in abertos if _detalhes(p).get("story") == s.id]


def _por_na_fila(db: Session, s: StoryRun, conta: Conta, cena: int, trecho: int, prompt: str) -> RenderPedido:
    from nucleo import continuar_partes, fila_render
    roteiro = roteiro_de(s)
    c = roteiro["cenas"][cena - 1]
    primeiro = cena == 1 and trecho == 1
    comando = "animafoto" if primeiro else "continuar"
    workflow, tipo = fila_render.EDICOES[comando]
    mudanca = bool(c["mudanca"]) and trecho == 1
    p = RenderPedido(conta_id=s.conta_id, workflow=workflow, comando=comando, tipo=tipo, prompt_solo_id="",
                     usuario_solo_id="", titulo=f"Story · cena {cena} · trecho {trecho}/{c['trechos']}"[:120],
                     positivo=prompt, duracao=s.duracao, video_total=s.duracao if primeiro else None,
                     canal=s.canal, destino=s.destino,
                     modelo_id=fila_render._selecionado(conta) if primeiro else None)
    d = {"story": s.id, "cena": cena, "cenas": len(roteiro["cenas"]), "trecho": trecho, "trechos": c["trechos"],
         "acao": c["acao"], "mudanca": mudanca}
    if not primeiro:
        d["quadros_presos"] = continuar_partes.quadros_presos(mudanca)
    p.detalhes = json.dumps(d, ensure_ascii=False)
    db.add(p)
    db.flush()
    s.cena, s.trecho, s.ultimo_pedido_id = cena, trecho, p.id
    db.commit()
    return p


# ── Começar ──────────────────────────────────────────────────────────
def iniciar(db: Session, conta: Conta, canal: Optional[str], texto: str) -> str:
    """/Story [8s] [nuvem|local] <o que acontece>."""
    from nucleo import fila_render
    destino, texto = fila_render.separar_destino(texto or "")
    duracao = config.RENDER_VIDEO_PADRAO_S
    m = fila_render._DURACAO.match(texto)
    if m:
        duracao = max(config.RENDER_VIDEO_MIN_S, min(config.RENDER_VIDEO_MAX_S, int(m.group(1))))
        texto = texto[m.end():]
    if not destino:                              # a duração pode vir antes do destino
        destino, texto = fila_render.separar_destino(texto)
    texto = texto.strip()
    m = _ALEATORIO.match(texto)
    aleatorio = not texto or bool(m)
    tom = texto[m.end():].strip() if m else ""
    if fila_render._tem_termo_de_menor(texto):
        return "🚫 Não faço isso: o pedido tem termos que sugerem menor de idade."
    atual = ativo(db, conta)
    if atual:
        return (f"🎬 Já há um Story em andamento (`S{atual.id}`, {atual.feitos} de {atual.total} trechos). "
                "Veja com `/story status` ou pare com `/story cancelar`.")
    modelo = fila_render._selecionado(conta)
    base = fila_render.base_atual(db, conta, modelo) or fila_render.base_da_modelo(db, conta, modelo)
    alvo = fila_render.caminho(base) if base else None
    if not alvo:
        return ("🖼️ O Story começa da foto base, e não há uma pronta. Gere com `/promptmodelo`, mande uma foto com a "
                "legenda `/base` ou escolha uma modelo no Solo Models.")
    foto = alvo.read_bytes()
    if aleatorio:
        roteiro = inventar(tom, duracao, foto, recentes(db, conta))
        if not roteiro:
            return ("🎬 A IA não conseguiu inventar a história agora. Tente de novo com `/Story` ou conte você mesmo: "
                    "`/Story ela chega em casa, tira o casaco e deita no sofá; depois ...`.")
        texto = f"(aleatório) {tom}".strip()
    else:
        roteiro = planejar(texto, duracao, foto)
    if any(fila_render._tem_termo_de_menor(c["acao"]) for c in roteiro["cenas"]):
        return "🚫 Não faço isso: o roteiro criado tinha termos que sugerem menor de idade."
    primeira = roteiro["cenas"][0]["acao"]
    prompt = fila_render.traduzir(primeira, "animafoto") or primeira
    if fila_render._tem_termo_de_menor(prompt):
        return "🚫 Não faço isso: o primeiro trecho criado tinha termos que sugerem menor de idade."
    estado = ler_estado(foto, None)
    destino = destino or fila_render.destino_da_conta(conta)
    total = sum(c["trechos"] for c in roteiro["cenas"])
    s = StoryRun(conta_id=conta.id, canal=(canal or None) and canal[:16], destino=destino, status="rodando",
                 pedido=texto[:4000], duracao=duracao, roteiro=json.dumps(roteiro, ensure_ascii=False),
                 estado=json.dumps(estado, ensure_ascii=False) if estado else None, total=total)
    db.add(s)
    db.flush()
    p = _por_na_fila(db, s, conta, 1, 1, prompt)
    minutos = total * duracao
    titulo = f"*{roteiro['titulo']}* · " if roteiro.get("titulo") else ""
    linhas = [f"🎬 Story `S{s.id}` {'aleatório ' if aleatorio else ''}começou: {titulo}{len(roteiro['cenas'])} "
              f"{'cena' if len(roteiro['cenas']) == 1 else 'cenas'}, {total} trechos de {duracao} s "
              f"(cerca de {minutos // 60} min {minutos % 60:02d} s de vídeo, ~{total * MINUTOS_POR_TRECHO} min de geração). "
              f"O 1º trecho `#{p.id}` está na fila{' ☁️ da nuvem' if destino == 'nuvem' else ''}. "
              "O vídeo chega no fim de cada cena."]
    linhas += [f"*Cena {n}* ({c['trechos']} trechos): {c['acao']}" for n, c in enumerate(roteiro["cenas"], 1)]
    linhas.append("_`/story status` · `/story cancelar`_")
    return "\n".join(linhas)


# ── Cada trecho pronto ───────────────────────────────────────────────
def ao_concluir(db: Session, p: RenderPedido, midia: Optional[dict]) -> bool:
    """Chamado quando um pedido fica pronto. True se ele é trecho de um Story (o Story cuida do aviso)."""
    s = do_pedido(db, p)
    if not s:
        return False
    d = _detalhes(p)
    if s.status != "rodando":
        return True                                  # cancelado: o trecho que terminou fica como vídeo base, sem aviso
    s.feitos = min(s.total, (s.feitos or 0) + 1)
    fim_da_cena = d.get("trecho", 1) >= d.get("trechos", 1)
    ultimo = fim_da_cena and d.get("cena", 1) >= d.get("cenas", 1)
    if ultimo:
        s.status, s.concluido_em = "pronto", datetime.utcnow()
    db.commit()
    from nucleo import fila_render
    if ultimo:
        texto = (f"🎬 Story `S{s.id}` pronto: {s.total} trechos, {fila_render._total(p)} s. Ele é o vídeo base: siga "
                 "com `/continuar` ou `/estender ...`.")
    elif fim_da_cena:
        texto = (f"🎬 Story `S{s.id}` · cena {d['cena']} de {d['cenas']} pronta ({fila_render._total(p)} s até aqui, "
                 f"{s.feitos} de {s.total} trechos). A próxima cena já está a caminho.")
    else:
        texto = None
    if texto:
        if fila_render._destino(p) == "nuvem":
            texto += " ☁️ _Feito na nuvem._"
        fila_render._entregar(db, p, texto, {**midia, "legenda": f"Story S{s.id}"} if midia else None)
    if not ultimo:
        agendar(s.id, p.id)
    return True


def agendar(story_id: int, pedido_id: int) -> None:
    if EM_SEGUNDO_PLANO:
        threading.Thread(target=avancar, args=(story_id, pedido_id), daemon=True, name=f"story-{story_id}").start()
    else:
        avancar(story_id, pedido_id)


def _proximo(roteiro: dict, cena: int, trecho: int) -> Optional[tuple]:
    if trecho < roteiro["cenas"][cena - 1]["trechos"]:
        return cena, trecho + 1
    if cena < len(roteiro["cenas"]):
        return cena + 1, 1
    return None


def escrever_trecho(db: Session, s: StoryRun, conta: Conta, cena: int, trecho: int, quadro: Optional[bytes]) -> tuple:
    """(prompt, info) do trecho. 1º trecho da cena: a ação nova manda, com verificação. Os outros: a mesma ação.
    A IA não escreveu: a frase fixa de continuidade, para o Story não parar."""
    from nucleo import continuar_partes, fila_render
    roteiro, estado = roteiro_de(s), estado_de(s)
    acao = roteiro["cenas"][cena - 1]["acao"]
    itens = fila_render.historia(db, conta)
    contexto = _contexto(estado, roteiro, cena)
    if trecho == 1:
        prompt, info = continuar_partes.escrever(itens, acao, s.duracao, quadro, acao, 1, 1, contexto=contexto)
    else:
        ideia = INSTRUCAO_MESMA_ACAO.format(acao=acao[:300])
        prompt = fila_render.criar_continuacao(itens, ideia, s.duracao, quadro=quadro, contexto=contexto)
        info = {"verificado": None, "regenerou": 0, "falta": ""}
    if not prompt:
        log.warning("Story S%s: a IA não escreveu a cena %s trecho %s; vai a frase fixa", s.id, cena, trecho)
        prompt, info = fila_render.TRECHO_SEGUE + ", the same action continues", {"verificado": None, "regenerou": 0,
                                                                                  "falta": "fixo"}
    return prompt, info


def avancar(story_id: int, pedido_id: int) -> Optional[int]:
    """Escreve e põe na fila o trecho depois de `pedido_id`. Roda num fio à parte, com a própria sessão.
    Devolve o id do pedido novo (None se nada entrou)."""
    db = SessionLocal()
    try:
        return _avancar(db, story_id, pedido_id)
    except Exception as erro:  # noqa: BLE001
        log.exception("Story S%s: não consegui pôr o próximo trecho na fila", story_id)
        db.rollback()
        s = db.get(StoryRun, story_id)
        if s and s.status == "rodando":
            _parar(db, s, f"erro ao preparar o próximo trecho: {erro}"[:300], "Não consegui preparar o próximo trecho.")
        return None
    finally:
        db.close()


def _avancar(db: Session, story_id: int, pedido_id: int) -> Optional[int]:
    from nucleo import fila_render
    s = db.get(StoryRun, story_id)
    anterior = db.get(RenderPedido, pedido_id)
    if not s or s.status != "rodando" or s.ultimo_pedido_id != pedido_id or not anterior or anterior.status != "pronto":
        return None
    conta = db.get(Conta, s.conta_id)
    roteiro = roteiro_de(s)
    seguinte = _proximo(roteiro, s.cena, s.trecho)
    if not seguinte or not conta:
        return None
    q = fila_render.quadro_final(anterior)
    quadro = q.read_bytes() if q else None
    novo_estado = ler_estado(quadro, estado_de(s))
    if novo_estado:
        s.estado = json.dumps(novo_estado, ensure_ascii=False)
        db.commit()
    cena, trecho = seguinte
    prompt, info = escrever_trecho(db, s, conta, cena, trecho, quadro)
    if fila_render._tem_termo_de_menor(prompt):
        _parar(db, s, "o trecho criado tinha termos que sugerem menor de idade",
               "O trecho seguinte tinha termos que sugerem menor de idade, então parei.")
        return None
    p = _por_na_fila(db, s, conta, cena, trecho, prompt)
    d = _detalhes(p)
    d.update(verificado=info["verificado"], regenerou=info["regenerou"], falta=info["falta"])
    p.detalhes = json.dumps(d, ensure_ascii=False)
    db.commit()
    log.info("Story S%s: cena %s trecho %s na fila (#%s)", s.id, cena, trecho, p.id)
    return p.id


# ── Parar ────────────────────────────────────────────────────────────
def _entregar_o_que_existe(db: Session, s: StoryRun, aviso: str) -> bool:
    from nucleo import fila_render
    ultimo = None
    for p in (db.query(RenderPedido).filter(RenderPedido.conta_id == s.conta_id, RenderPedido.status == "pronto",
                                            RenderPedido.detalhes.isnot(None))
              .order_by(RenderPedido.id.desc()).limit(200)):
        if _detalhes(p).get("story") == s.id:
            ultimo = p
            break
    if not ultimo:
        return fila_render._avisar_conta(db, s.conta_id, s.canal, f"🎬 Story `S{s.id}`: {aviso} Nenhum trecho ficou pronto.")
    texto = (f"🎬 Story `S{s.id}`: {aviso} Segue o que ficou pronto ({s.feitos} de {s.total} trechos, "
             f"{fila_render._total(ultimo)} s). Ele é o vídeo base: siga com `/continuar` quando quiser.")
    return fila_render._avisar_conta(db, s.conta_id, s.canal, texto, fila_render._como_midia(ultimo))


def _parar(db: Session, s: StoryRun, erro: str, aviso: str) -> None:
    s.status, s.erro, s.concluido_em = "erro", erro[:300], datetime.utcnow()
    for x in trechos_abertos(db, s):
        x.status, x.erro, x.reservado_ate = "cancelado", f"o Story S{s.id} parou", None
    db.commit()
    _entregar_o_que_existe(db, s, aviso)


def ao_falhar(db: Session, p: RenderPedido) -> None:
    """Um trecho falhou de vez: o Story para e o que já existe é entregue."""
    s = do_pedido(db, p)
    if not s or s.status != "rodando":
        return
    d = _detalhes(p)
    _parar(db, s, f"o trecho #{p.id} (cena {d.get('cena')}, trecho {d.get('trecho')}) falhou",
           f"o trecho {d.get('trecho')} da cena {d.get('cena')} não saiu, então parei por aí.")


def cancelar(db: Session, s: StoryRun) -> int:
    """Para o Story; devolve quantos trechos abertos saíram da fila."""
    abertos = trechos_abertos(db, s)
    for x in abertos:
        x.status, x.erro, x.reservado_ate = "cancelado", f"o Story S{s.id} foi cancelado", None
    s.status, s.concluido_em = "cancelado", datetime.utcnow()
    db.commit()
    return len(abertos)


def ao_cancelar(db: Session, p: RenderPedido) -> bool:
    """/render cancelar N num trecho de Story: o Story inteiro para. True se era um."""
    s = do_pedido(db, p)
    if not s or s.status != "rodando":
        return False
    cancelar(db, s)
    return True


# ── /story ───────────────────────────────────────────────────────────
def _status(db: Session, s: StoryRun) -> str:
    roteiro = roteiro_de(s)
    rotulo = {"rodando": "em andamento", "pronto": "pronto", "cancelado": "cancelado", "erro": "parado"}.get(s.status, s.status)
    titulo = f" *{roteiro['titulo']}*" if roteiro.get("titulo") else ""
    linhas = [f"🎬 Story `S{s.id}`{titulo} — {rotulo}: {s.feitos} de {s.total} trechos prontos "
              f"({s.duracao} s cada{', ☁️ nuvem' if s.destino == 'nuvem' else ''})."]
    for n, c in enumerate(roteiro["cenas"], 1):
        marca = "▶️" if s.status == "rodando" and n == s.cena else ("✅" if n < s.cena or s.status == "pronto" else "▫️")
        linhas.append(f"{marca} *Cena {n}* ({c['trechos']} trechos): {c['acao']}")
    if s.status == "rodando":
        abertos = trechos_abertos(db, s)
        if abertos:
            from nucleo import fila_render
            linhas.append("Agora: " + "; ".join(fila_render._linha(x) for x in abertos))
        else:
            linhas.append("Agora: a IA está escrevendo o próximo trecho (se demorar, `/story retomar`).")
        linhas.append("_`/story cancelar` para parar; o que saiu fica como vídeo base._")
    elif s.erro:
        linhas.append(f"Motivo: {s.erro}")
    return "\n".join(linhas)


def comando(db: Session, conta: Conta, canal: Optional[str], argumento: str = "") -> str:
    """/story <texto> começa; /story status | cancelar | retomar."""
    if not conta.admin:
        return "🔒 O Story usa o ComfyUI, que é só do Arquiteto, por enquanto."
    from nucleo import fila_render
    palavra = fila_render._sem_acento((argumento or "").strip().lower())
    if palavra in ("status", "estado", "como esta"):
        s = ativo(db, conta) or (db.query(StoryRun).filter(StoryRun.conta_id == conta.id)
                                 .order_by(StoryRun.id.desc()).first())
        return _status(db, s) if s else "🎬 Nenhum Story ainda. Comece com `/Story <o que acontece>`."
    if palavra in ("cancelar", "cancela", "parar", "para"):
        s = ativo(db, conta)
        if not s:
            return "🎬 Não há Story em andamento."
        n = cancelar(db, s)
        return (f"🚫 Story `S{s.id}` cancelado ({s.feitos} de {s.total} trechos prontos"
                f"{f', {n} tirado(s) da fila' if n else ''}). O que saiu é o vídeo base: siga com `/continuar`.")
    if palavra in ("retomar", "continuar", "seguir"):
        s = ativo(db, conta)
        if not s:
            return "🎬 Não há Story em andamento."
        if trechos_abertos(db, s):
            return "🎬 O Story já tem um trecho na fila; não há nada a retomar."
        ultimo = db.get(RenderPedido, s.ultimo_pedido_id) if s.ultimo_pedido_id else None
        if not ultimo or ultimo.status != "pronto":
            return "🎬 O último trecho não ficou pronto. Pare com `/story cancelar` e siga com `/continuar`."
        novo = avancar(s.id, ultimo.id)
        return f"🎬 Story retomado: trecho `#{novo}` na fila." if novo else "🎬 Não consegui retomar; veja `/story status`."
    with fila_render.usando_destino(None):
        return iniciar(db, conta, canal, argumento)
