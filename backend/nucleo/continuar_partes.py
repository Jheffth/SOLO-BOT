# -*- coding: utf-8 -*-
"""O /continuar com a ideia de quem pede no comando, em até 3 partes.

A instrução do /continuar (`fila_render.INSTRUCAO_CONTINUAR`) faz a ideia do usuário mandar. Aqui fica o que vem em volta:

- o planejador: a IA diz se a ideia cabe num trecho ou pede 2 ou 3 (troca de posição + ato novo, ações em sequência,
  câmera somada à ação) e o que acontece em cada um;
- a verificação: depois de escrever cada prompt, a IA confere se ele cumpre tudo o que a parte pedia; se não, o prompt
  é refeito uma vez com o que faltou;
- o modo literal ("!" no começo): o texto só é traduzido, sem reescrita e sem plano;
- a cadeia: cada parte é um pedido `continuar` comum, na fila de sempre. A parte 2 continua do resultado da 1 e a 3 do
  da 2 pelo mesmo mecanismo que já encadeia os trechos na fila (o vídeo base e o latente do trecho anterior). Só a
  última parte vai para o chat: ela já é o vídeo inteiro, emendado pelo agente;
- falha e cancelamento: se uma parte falha de vez, as seguintes são canceladas e o que já ficou pronto é entregue com
  um aviso; cancelar uma parte cancela as que ainda estão abertas.

O que cada parte guarda (`render_pedidos.detalhes`, JSON): grupo (o id da 1ª parte), parte, total, ideia, acao,
mudanca, verificado, regenerou, falta, quadros_presos e o plano inteiro. O Camarim mostra isso em "Plano e prompts".
"""
import base64
import json
import logging
import re
import time
from typing import Optional

from sqlalchemy.orm import Session

from database import Conta, RenderPedido

log = logging.getLogger("solobot.render")

MAX_PARTES = 3
PENDENTE_VALE_S = 900          # a pergunta "vai sair em 3 partes, confirmar?" vale 15 minutos
# No modo literal o texto do usuário só é traduzido; isto vai junto, sempre igual, para o modelo não trocar a pessoa.
IDENTIDADE_FIXA = ("Same woman and same man as in the previous segment, same outfit and accessories, same place and "
                   "same light; one continuous shot that starts from the last frame.")

INSTRUCAO_PLANO = """You split the user's idea for the next moments of an adult image-to-video sequence into 1 to 3
segments. You receive the user's idea (Portuguese) and the duration of one segment. You do NOT write the scene and you
do NOT invent anything: you only decide how many segments the idea needs and which of ITS actions go in each one.
Answer with STRICT JSON only, no comments, no markdown:
{"partes": 1, "segmentos": [{"acao": "<Portuguese: what happens in this part>", "mudanca": true}]}
Rules:
- use ONLY what the idea says. Every "acao" is made of the user's own actions, positions and camera moves, in the
  user's words or very close to them. Never add an action, a position, a person or a detail that is not in the idea;
- never continue, repeat or mention what was happening before the idea: the first part already starts the first
  action the idea asks for;
- if the idea names a position or an act, keep exactly that one; never swap it for another;
- keep the user's order. Every action of the idea appears in exactly one part; nothing is dropped;
- 1 part when the idea fits one segment: one action, continuing the same act, or a small change;
- 2 or 3 parts when the idea has a change of position followed by a new act, several actions in sequence, or a camera
  move added to an action. Never more than 3. The last part ends in the final state the idea asks for;
- "mudanca" is true when that part changes the position, the act or the camera; false when it keeps them;
- "partes" equals the number of items in "segmentos". Adults only."""

INSTRUCAO_PLANO_FIEL = """You check a plan that splits a user's idea (Portuguese) into parts.
Is the PLAN faithful to the IDEA? It is faithful only if: every action, position and camera move of the idea is in the
plan, in the same order; and the plan adds no action, position or act that is not in the idea (no continuation of
something else, no different position). Answer YES or NO on the first line. If NO, say in one line what is wrong."""

INSTRUCAO_VERIFICAR = """You check a prompt written for one segment of an adult image-to-video sequence.
You receive the ACTIONS assigned to this segment (Portuguese) and the PROMPT (English).
Does PROMPT fulfill every action assigned to this segment (every action, change of position, change of act and camera
move, in the order asked)? Answer YES or NO on the first line. If NO, list on the next lines, in English, what is
missing. Nothing else."""

INSTRUCAO_LITERAL = """Translate the user's text to English, literally: same actions, same order, same level of
explicitness, nothing added, nothing removed, nothing softened. If it is already in English, return it unchanged.
Adults only. Answer only with the translation, no quotes, no comments. If you cannot do it, answer only RECUSA."""

_PENDENTES = {}                # conta_id → o plano que espera a confirmação no bot


class TextoComOpcoes(str):
    """A resposta do comando com botões (Confirmar / Só 1 parte): o roteador lê `.opcoes`."""
    opcoes = None


def _limpo(saida) -> str:
    return re.sub(r"^```[a-z]*\s*|\s*```$", "", (saida or "").strip()).strip()


def _gerar(instrucao: str, texto: str, quadro: Optional[bytes] = None, **k) -> Optional[str]:
    from nucleo import grok
    imagens = [("image/jpeg", base64.b64encode(quadro).decode("ascii"))] if quadro else None
    try:
        return grok.gerar(instrucao, texto, imagens=imagens, **k)
    except Exception:  # noqa: BLE001
        log.exception("Continuar em partes: a IA de texto falhou")
        return None


# ── O planejador ─────────────────────────────────────────────────────
def ler_plano(saida) -> Optional[dict]:
    """O JSON do planejador, validado: de 1 a 3 segmentos, cada um com `acao` (texto) e `mudanca` (booleano), e
    `partes` igual ao número de segmentos. None se não serve."""
    texto = _limpo(saida)
    m = re.search(r"\{.*\}", texto, re.S)
    try:
        dados = json.loads(m.group(0)) if m else None
    except ValueError:
        return None
    if not isinstance(dados, dict) or not isinstance(dados.get("segmentos"), list):
        return None
    segmentos = []
    for s in dados["segmentos"]:
        if not isinstance(s, dict) or not isinstance(s.get("acao"), str) or not s["acao"].strip() \
                or not isinstance(s.get("mudanca"), bool):
            return None
        segmentos.append({"acao": s["acao"].strip()[:400], "mudanca": s["mudanca"]})
    if not 1 <= len(segmentos) <= MAX_PARTES or dados.get("partes") != len(segmentos):
        return None
    return {"partes": len(segmentos), "segmentos": segmentos}


def uma_parte(ideia: str, mudanca: bool = True) -> dict:
    return {"partes": 1, "segmentos": [{"acao": ideia, "mudanca": mudanca}]}


def plano_fiel(ideia: str, plano: dict) -> bool:
    """A IA confere se o plano só divide a ideia: tudo o que ela pede, na ordem, e nada que ela não pede. Sem resposta,
    vale como fiel."""
    partes = "\n".join(f"{n}. {s['acao']}" for n, s in enumerate(plano["segmentos"], 1))
    saida = _limpo(_gerar(INSTRUCAO_PLANO_FIEL, f"IDEA (Portuguese): {ideia}\n\nPLAN:\n{partes}",
                          max_tokens=120, temperatura=0, timeout=20))
    if re.match(r"^\W*NO\b", saida, re.I):
        log.info("Continuar: o plano não era fiel à ideia (%s)", re.sub(r"\s+", " ", saida)[:200])
        return False
    return True


def planejar(ideia: str, duracao: int, itens: list, quadro: Optional[bytes] = None) -> dict:
    """Em quantas partes a ideia sai e o que acontece em cada uma. JSON inválido ou plano que não é fiel à ideia: tenta
    mais uma vez; de novo, uma parte só com a ideia inteira.
    O planejador recebe só a ideia e a duração, de propósito: com a história e o último quadro na frente ele passava a
    continuar a cena anterior e a trocar a posição pedida (visto no teste real de 03/12/2026). Quem vê a história e o
    quadro é a IA que escreve o prompt de cada parte."""
    texto = f"SEGMENT DURATION: {duracao} seconds\nUSER IDEA (Portuguese): {ideia}"[:3000]
    for tentativa in (1, 2):
        plano = ler_plano(_gerar(INSTRUCAO_PLANO, texto, max_tokens=500, temperatura=.1, timeout=30))
        if plano and plano["partes"] == 1:        # uma parte: a ação é a ideia inteira, nas palavras de quem pediu
            return uma_parte(ideia, plano["segmentos"][0]["mudanca"])
        if plano and plano_fiel(ideia, plano):
            return plano
        log.info("Continuar: o plano não serviu (tentativa %s de 2)", tentativa)
    return uma_parte(ideia)


def limitar(plano: dict, maximo: int) -> dict:
    """O plano em no máximo `maximo` partes: as que sobram se juntam na última, na ordem."""
    segmentos = plano["segmentos"]
    if maximo >= len(segmentos):
        return plano
    maximo = max(1, maximo)
    cabeca, resto = segmentos[:maximo - 1], segmentos[maximo - 1:]
    junto = {"acao": "; depois ".join(s["acao"].rstrip(" .;") for s in resto)[:900],
             "mudanca": any(s["mudanca"] for s in resto)}
    return {"partes": maximo, "segmentos": cabeca + [junto]}


# ── A verificação de cada prompt ─────────────────────────────────────
def verificar(prompt: str, acao: str) -> tuple:
    """(cumpre?, o que falta). Sem resposta da IA, vale como cumprido: a verificação nunca segura o pedido."""
    saida = _limpo(_gerar(INSTRUCAO_VERIFICAR, f"ACTIONS (Portuguese): {acao}\n\nPROMPT: {prompt}",
                          max_tokens=200, temperatura=0, timeout=20))
    if not re.match(r"^\W*NO\b", saida, re.I):
        return True, ""
    falta = re.sub(r"^\W*NO\b[\s.:,;-]*", "", saida, flags=re.I).strip()
    return False, re.sub(r"\s+", " ", falta)[:400] or "the actions assigned to this segment"


def escrever(itens: list, acao: str, duracao: int, quadro: Optional[bytes], ideia: str, parte: int, total: int,
             fixa: bool = False) -> tuple:
    """(prompt, {"verificado", "regenerou", "falta"}) de uma parte: escrito pela instrução do /continuar com a ação da
    parte como ideia e a ideia inteira como contexto; conferido; refeito uma vez se faltou algo. No máximo duas
    verificações e uma regeneração por parte. prompt None = a IA não escreveu."""
    from nucleo import fila_render
    extra = {"plano": ideia if total > 1 else None, "parte": (parte, total) if total > 1 else None}
    if fixa:                                   # CONTINUIDADE_FIXA: a IA não descreve a aparência (fila_render)
        extra["fixa"] = True
    prompt = fila_render.criar_continuacao(itens, acao, duracao, quadro=quadro, **extra)
    info = {"verificado": None, "regenerou": 0, "falta": ""}
    if not prompt:
        return None, info
    ok, falta = verificar(prompt, acao)
    info["verificado"] = ok
    if ok:
        return prompt, info
    novo = fila_render.criar_continuacao(itens, acao, duracao, quadro=quadro, falta=falta, **extra)
    info["regenerou"] = 1
    if not novo:                               # a regeneração não saiu: fica o primeiro, com o aviso
        info["falta"] = falta
        log.warning("Continuar: a parte %s de %s não cumpre tudo e não consegui refazer (falta: %s)", parte, total, falta)
        return prompt, info
    ok, falta = verificar(novo, acao)
    info["verificado"], info["falta"] = ok, "" if ok else falta
    if not ok:
        log.warning("Continuar: a parte %s de %s ainda não cumpre tudo depois de refeita (falta: %s)", parte, total, falta)
    return novo, info


def literal(texto: str) -> Optional[str]:
    """Modo "!": o texto só traduzido para o inglês, com a descrição fixa de identidade, roupa e lugar."""
    saida = _limpo(_gerar(INSTRUCAO_LITERAL, texto[:1500], max_tokens=600, temperatura=0, timeout=20)).strip('"“”').strip()
    if not saida or len(saida) > 2000 or saida.upper().startswith("RECUSA"):
        saida = texto.strip()                  # sem tradução, vai como veio (o modelo de vídeo entende mal, mas entende)
    return f"{saida.rstrip('. ')}. {IDENTIDADE_FIXA}"


# ── O que cada parte guarda ──────────────────────────────────────────
def detalhes(p: Optional[RenderPedido]) -> dict:
    try:
        d = json.loads(p.detalhes) if p is not None and p.detalhes else {}
    except (TypeError, ValueError):
        return {}
    return d if isinstance(d, dict) else {}


def do_grupo(db: Session, p: RenderPedido) -> list:
    """As partes do mesmo /continuar, em ordem (só `p` se ele não tem partes)."""
    grupo = detalhes(p).get("grupo")
    if not grupo:
        return [p]
    ids = [x for x in (detalhes(p).get("ids") or []) if isinstance(x, int)]
    partes = db.query(RenderPedido).filter(RenderPedido.id.in_(ids), RenderPedido.conta_id == p.conta_id).all() if ids else [p]
    return sorted(partes, key=lambda x: detalhes(x).get("parte") or 0)


def parte_de(p: RenderPedido) -> Optional[tuple]:
    """(parte, total) de um pedido que é parte de um /continuar em mais de uma parte; senão None."""
    d = detalhes(p)
    return (int(d["parte"]), int(d["total"])) if isinstance(d.get("total"), int) and d["total"] > 1 and d.get("parte") else None


def quadros_presos(mudanca: bool) -> int:
    from nucleo import fila_render
    return fila_render.QUADROS_PRESOS_MUDANCA if mudanca else fila_render.QUADROS_PRESOS_NORMAL


def para_o_agente(p: RenderPedido) -> dict:
    """O que vai junto do pedido para o agente: as opções do workflow (quantos quadros do trecho anterior ficam presos
    e se a parte muda de posição) e o plano, que ele grava no render.log e no render_<id>.json."""
    d = detalhes(p)
    if not d:
        return {}
    opcoes = {}
    if d.get("quadros_presos"):
        opcoes["contexto"] = str(d["quadros_presos"])
    if d.get("mudanca"):
        opcoes["mudanca"] = True
    plano = {c: d.get(c) for c in ("ideia", "parte", "total", "acao", "mudanca", "verificado", "regenerou", "falta",
                                   "quadros_presos", "literal")}
    plano["pai"] = d.get("grupo")
    return {"opcoes": opcoes, "plano": plano}


def resumo(db: Session, p: RenderPedido) -> Optional[dict]:
    """"Plano e prompts" do Camarim: a ideia e, de cada parte, a ação, o prompt em inglês, se passou na verificação e
    os quadros presos. None para um pedido sem plano."""
    d = detalhes(p)
    if not d.get("acao") and not d.get("literal"):
        return None
    partes = []
    for x in do_grupo(db, p):
        dx = detalhes(x)
        partes.append({"id": x.id, "parte": dx.get("parte") or 1, "status": x.status, "acao": dx.get("acao") or "",
                       "positivo": x.positivo or "", "mudanca": bool(dx.get("mudanca")),
                       "verificado": dx.get("verificado"), "regenerou": int(dx.get("regenerou") or 0),
                       "falta": dx.get("falta") or "", "quadros_presos": dx.get("quadros_presos")})
    return {"ideia": d.get("ideia") or "", "literal": bool(d.get("literal")), "total": int(d.get("total") or 1),
            "parte": int(d.get("parte") or 1), "partes": partes}


def cenas_recentes(db: Session, limite: int = 10) -> list:
    """Para a aba Admin: os últimos /continuar com plano, com quantas partes cada um usou (cada parte é uma geração) e
    os segundos de GPU somados em cada destino. O gasto em dólar da nuvem é o do livro do agente (por conta e por mês)."""
    from nucleo import fila_render
    vistos, cenas = set(), []
    for p in (db.query(RenderPedido).filter(RenderPedido.comando == "continuar", RenderPedido.detalhes.isnot(None))
              .order_by(RenderPedido.id.desc()).limit(80)):
        d = detalhes(p)
        pai = d.get("grupo") or p.id
        if pai in vistos or not d.get("acao"):
            continue
        vistos.add(pai)
        partes = do_grupo(db, p)
        cenas.append({"pai": pai, "partes": len(partes), "prontas": sum(1 for x in partes if x.status == "pronto"),
                      "falhou": any(x.status == "erro" for x in partes), "literal": bool(d.get("literal")),
                      "destino": fila_render._destino(partes[0]),
                      "segundos_pc": sum(int(x.segundos or 0) for x in partes if fila_render._destino(x) != "nuvem"),
                      "segundos_nuvem": sum(int(x.segundos or 0) for x in partes if fila_render._destino(x) == "nuvem"),
                      "em": partes[0].criado_em.isoformat() + "Z" if partes[0].criado_em else None})
        if len(cenas) >= limite:
            break
    return cenas


# ── Créditos ─────────────────────────────────────────────────────────
def saldo_de_geracoes(conta: Conta) -> Optional[int]:
    """Quantas gerações a conta ainda pode pedir; None = sem limite. Hoje o Solo Render é só do Arquiteto e não há
    saldo de cliente: quando houver, é aqui que ele entra (cada parte conta como uma geração)."""
    return None


# ── Criar as partes na fila ──────────────────────────────────────────
def criar(db: Session, conta: Conta, canal: Optional[str], ideia: str, duracao: int, plano: dict, itens: list,
          quadro: Optional[bytes], eh_literal: bool = False, fixa: bool = False) -> str:
    """Escreve o prompt de cada parte e põe todas na fila, encadeadas. Devolve o texto para o chat.
    `fixa`: a corrente tem ficha de aparência (fila_render.CONTINUIDADE_FIXA)."""
    fixo = {"fixa": True} if fixa else {}
    from nucleo import fila_render
    total = plano["partes"]
    historia, prontos = list(itens), []
    for n, seg in enumerate(plano["segmentos"], 1):
        if eh_literal:
            prompt, info = literal(seg["acao"]), {"verificado": None, "regenerou": 0, "falta": ""}
        elif not ideia:                         # sem ideia: o comportamento de sempre (a IA escolhe a próxima ação)
            prompt, info = fila_render.criar_continuacao(historia, "", duracao, quadro=quadro, **fixo), \
                {"verificado": None, "regenerou": 0, "falta": ""}
        else:                                   # só a 1ª parte parte de um quadro que já existe
            prompt, info = escrever(historia, seg["acao"], duracao, quadro if n == 1 else None, ideia, n, total, **fixo)
        if not prompt:
            if prontos:
                break                           # as partes que já saíram seguem; o resto a IA não escreveu
            return ("🤖 Não consegui criar a continuação agora (a IA não respondeu ou recusou). "
                    "Use `/estender <o que acontece>` para escrever você mesmo.")
        if fila_render._tem_termo_de_menor(prompt):
            return "🚫 A continuação criada tinha termos que sugerem menor de idade; não enviei. Use `/estender ...`."
        prontos.append((seg, prompt, info))
        historia.append((f"trecho de {duracao} s", seg["acao"], prompt[:fila_render._CAMPOS_HISTORIA]))
    total = len(prontos)
    workflow, tipo = fila_render.EDICOES["continuar"]
    pedidos = []
    for n, (seg, prompt, info) in enumerate(prontos, 1):
        titulo = (seg["acao"] if ideia else "continuação automática")[:120]
        p = RenderPedido(conta_id=conta.id, workflow=workflow, comando="continuar", tipo=tipo, prompt_solo_id="",
                         usuario_solo_id="", titulo=titulo, positivo=prompt, duracao=duracao,
                         canal=(canal or None) and canal[:16])
        db.add(p)
        pedidos.append((p, seg, info))
    db.flush()
    ids = [p.id for p, _s, _i in pedidos]
    for n, (p, seg, info) in enumerate(pedidos, 1):
        if not ideia:
            continue                            # sem ideia não há plano a guardar: é o pedido de sempre
        d = {"ideia": ideia[:1500], "parte": n, "total": total, "acao": seg["acao"], "mudanca": bool(seg["mudanca"]),
             "verificado": info["verificado"], "regenerou": info["regenerou"], "falta": info["falta"],
             "quadros_presos": quadros_presos(bool(seg["mudanca"])), "literal": eh_literal}
        if total > 1:
            d.update(grupo=ids[0], ids=ids)
        p.detalhes = json.dumps(d, ensure_ascii=False)
    db.commit()
    primeiro = pedidos[0][0]
    na_frente = db.query(RenderPedido).filter(RenderPedido.status.in_(fila_render.ESTADOS_ABERTOS),
                                             RenderPedido.id < primeiro.id).count()
    fila = f" ({na_frente} na frente)" if na_frente else ""
    if total == 1:
        return f"🤖 Continuação `#{primeiro.id}` de +{duracao} s na fila{fila}:\n_{primeiro.positivo}_"
    linhas = [f"🤖 Continuação `#{primeiro.id}` em {total} partes (+{duracao * total} s) na fila{fila}. "
              "O vídeo chega inteiro quando a última parte terminar."]
    linhas += [f"*Parte {n} de {total}* `#{p.id}`: {seg['acao']}" for n, (p, seg, _i) in enumerate(pedidos, 1)]
    return "\n".join(linhas)


# ── A confirmação no bot ─────────────────────────────────────────────
def perguntar(conta: Conta, canal: Optional[str], ideia: str, duracao: int, plano: dict, destino: Optional[str]) -> str:
    """Mais de uma parte no bot: cada parte é uma geração, então pergunta antes. Guarda o plano à espera da resposta."""
    total, saldo = plano["partes"], saldo_de_geracoes(conta)
    cabem = total if saldo is None else max(0, min(total, int(saldo)))
    _PENDENTES[conta.id] = {"canal": canal, "ideia": ideia, "duracao": duracao, "plano": plano, "destino": destino,
                            "cabem": max(1, cabem), "em": time.time()}
    if cabem <= 0:
        _PENDENTES.pop(conta.id, None)
        return "🎬 Você não tem gerações disponíveis para continuar o vídeo agora."
    if cabem < total:
        texto = (f"🎬 Essa cena sairia em {total} partes ({total} gerações), mas você tem {cabem} "
                 f"{'geração' if cabem == 1 else 'gerações'}.")
        if cabem == 1:
            _PENDENTES[conta.id]["cabem"] = 1
            texto += " Posso fazer em 1 parte só. Confirmar?"
            opcoes = [{"rotulo": "Fazer em 1 parte", "dados": "hub:partes|uma"}, {"rotulo": "Cancelar", "dados": "hub:partes|nao"}]
        else:
            texto += f" Posso fazer em {cabem} partes. Confirmar?"
            opcoes = [{"rotulo": f"Confirmar {cabem} partes", "dados": "hub:partes|todas"},
                      {"rotulo": "Só 1 parte", "dados": "hub:partes|uma"}]
    else:
        texto = f"🎬 Essa cena vai sair em {total} partes, usa {total} gerações. Confirmar?"
        opcoes = [{"rotulo": "Confirmar", "dados": "hub:partes|todas"}, {"rotulo": "Só 1 parte", "dados": "hub:partes|uma"}]
    texto += "\n" + "\n".join(f"*Parte {n}*: {s['acao']}" for n, s in enumerate(plano["segmentos"], 1))
    texto += "\n_Responda `/continuar confirmar` ou `/continuar 1parte`._"
    resposta = TextoComOpcoes(texto)
    resposta.opcoes = opcoes
    return resposta


def responder(db: Session, conta: Conta, escolha: str) -> str:
    """A resposta à pergunta das partes: "todas" (as que cabem), "uma" ou "nao"."""
    from nucleo import fila_render
    pendente = _PENDENTES.pop(conta.id, None)
    if not pendente or time.time() - pendente["em"] > PENDENTE_VALE_S:
        return "🎬 Não há continuação esperando confirmação. Peça de novo com `/continuar <o que acontece>`."
    if escolha == "nao":
        return "🎬 Continuação cancelada: nada entrou na fila."
    plano = limitar(pendente["plano"], 1 if escolha == "uma" else pendente["cabem"])
    if escolha == "uma":
        plano = uma_parte(pendente["ideia"], any(s["mudanca"] for s in pendente["plano"]["segmentos"]))
    with fila_render.usando_destino(pendente["destino"]):
        return fila_render._com_destino(db, conta, pendente["destino"], fila_render._continuar(
            db, conta, pendente["canal"], pendente["ideia"], pendente["duracao"], plano=plano))


def esquecer_pendentes() -> None:
    """Para os testes."""
    _PENDENTES.clear()


# ── Entrega, falha e cancelamento ────────────────────────────────────
def entrega_suspensa(db: Session, p: RenderPedido) -> bool:
    """Uma parte que não é a última, com a seguinte ainda por rodar: o vídeo dela não vai para o chat (a última parte
    entrega o vídeo inteiro)."""
    par = parte_de(p)
    if not par or par[0] >= par[1]:
        return False
    from nucleo import fila_render
    return any(x.id != p.id and (detalhes(x).get("parte") or 0) > par[0] and x.status in fila_render.ESTADOS_ABERTOS
               for x in do_grupo(db, p))


def _fechar_as_seguintes(db: Session, p: RenderPedido, motivo: str) -> list:
    from nucleo import fila_render
    fechadas = []
    for x in do_grupo(db, p):
        if x.id != p.id and x.status in fila_render.ESTADOS_ABERTOS:
            x.status, x.erro, x.reservado_ate = "cancelado", motivo[:300], None
            fechadas.append(x)
    if fechadas:
        db.commit()
    return fechadas


def _entregar_o_que_existe(db: Session, p: RenderPedido, motivo: str) -> bool:
    """O vídeo da última parte que ficou pronta (já emendado ao que havia antes) vai para o chat, com o aviso."""
    from nucleo import fila_render
    par = parte_de(p)
    prontas = [x for x in do_grupo(db, p) if x.status == "pronto" and (detalhes(x).get("parte") or 0) < (par[0] if par else 0)]
    if not prontas:
        return False
    ultima = prontas[-1]
    midia = fila_render._como_midia(ultima)
    feitas, total = detalhes(ultima).get("parte"), par[1]
    texto = (f"🎬 {motivo} Segue o vídeo com o que ficou pronto ({feitas} de {total} "
             f"{'parte' if total == 1 else 'partes'}, {fila_render._total(ultima)} s). Siga com `/continuar` quando quiser.")
    return fila_render._avisar_conta(db, ultima.conta_id, ultima.canal, texto, midia)


def ao_falhar(db: Session, p: RenderPedido) -> None:
    """Uma parte falhou de vez: a cadeia para aí e o que já existe é entregue."""
    par = parte_de(p)
    if not par:
        return
    fechadas = _fechar_as_seguintes(db, p, f"a parte {par[0]} de {par[1]} (#{p.id}) falhou")
    log.info("Continuar em partes: a parte %s de %s (#%s) falhou; %s parte(s) seguinte(s) cancelada(s)",
             par[0], par[1], p.id, len(fechadas))
    _entregar_o_que_existe(db, p, f"A parte {par[0]} de {par[1]} não saiu, então parei por aí.")


def ao_cancelar(db: Session, p: RenderPedido) -> int:
    """Cancelar uma parte cancela as que ainda estão abertas. Devolve quantas."""
    par = parte_de(p)
    if not par:
        return 0
    fechadas = _fechar_as_seguintes(db, p, f"cancelado junto com a parte {par[0]} (#{p.id})")
    _entregar_o_que_existe(db, p, "O resto da cena foi cancelado.")
    return len(fechadas)
