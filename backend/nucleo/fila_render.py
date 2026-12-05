# -*- coding: utf-8 -*-
"""Solo Render: a fila de fotos que o ComfyUI do PC gera sozinho. Plano completo em RENDER.md.

Fluxo:
  1. A Bella cria um /promptmodelo e o acervo_prompts salva no Solo Prompts (que devolve o id do prompt).
  2. Com /autorender ligado, `enfileirar` grava um RenderPedido "pendente".
  3. O agente do PC (tools/solo_render) chama /api/render/proximo, roda o workflow e devolve a foto.
  4. `concluir` repassa a foto ao Solo Prompts (vira a capa do prompt) e avisa no chat de onde veio o pedido.

O PC é quem busca o trabalho: o ComfyUI nunca fica exposto, e com o PC desligado os pedidos só esperam
(até RENDER_VALIDADE_DIAS; depois são descartados para não acumular).

Sessão de edição (como no Grok): a última FOTO pronta vira a base; /fotoedit edita a base (o resultado vira a nova
base) e /animafoto anima a base. A base de cada pedido é escolhida quando o agente o pega, então edições mandadas em
sequência se encadeiam. Os arquivos ficam em RENDER_DIR/<conta>/ (as RENDER_GUARDAR mais novas por conta).

Ligação com o Solo Models: cada foto guarda de quem é o rosto (`modelo_id`; vazio = de nenhuma modelo, como as do
/promptmodelo e as enviadas com /base). A foto de outra modelo nunca serve de base para a modelo selecionada. Sem
base, as edições e o /promptroupa usam a capa da modelo selecionada (ou outra foto de nível 0 da galeria dela),
copiada para cá na hora do pedido.
"""
import base64
import contextlib
import contextvars
import functools
import json
import logging
import re
import time
import unicodedata
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional, Tuple

from sqlalchemy import event, func, or_, select
from sqlalchemy.orm import Session

import config
from database import Conta, RenderPedido, SessionLocal
from nucleo import continuidade

log = logging.getLogger("solobot.render")

# Quantos quadros do trecho anterior o trecho novo carrega presos (o `context_length` do nó MiniMaxH3MotionContext, que
# só aceita 5, 22, 39 ou 56). Mais quadros = emenda mais suave e mais identidade; menos = mais liberdade para mudar de
# posição. A parte de um /continuar que muda posição, ato ou câmera usa o valor menor (RENDER.md, "Continuar").
QUADROS_PRESOS_NORMAL = 22
QUADROS_PRESOS_MUDANCA = 22      # 5 foi testado em 04/12/2026 (pedidos #429 a #431); o Arquiteto comparou e voltou para 22

# Âncora fixa de identidade nas correntes do /continuar e do /estender (nucleo/continuidade.py; RENDER.md, "Âncora fixa
# de identidade"): ref1 travada na foto da âncora, a mesma ficha de aparência em todos os positivos e a IA sem descrever
# a aparência. Desligada = o pedido sai exatamente como antes. Ligada em 04/12/2026 depois do A/B da corrente do #455:
# semelhança ArcFace do rosto 0,17 → 0,36 (3 quadros por trecho) e 0,24 → 0,38 (último quadro), mesmo tempo.
CONTINUIDADE_FIXA = True

# Categoria do prompt → pasta do workflow em tools/solo_render/workflows/. O /promptroupa veste a foto base
# (ou a capa da modelo selecionada no Solo Models) pelo workflow de edição.
# /prompt (realismo) = prompt_hq: a foto de referência entra UMA vez (no `cena`, a mesma foto em image 1, 2 e 3
# duplicava a mulher: #381 e #393). O /promptcriativo segue no `cena` (ver RENDER.md, seção do /prompt).
WORKFLOWS = {"modelo": "modelo", "roupa": "edicao", "cosplay": "edicao", "realismo": "prompt_hq", "criativo": "cena"}
# Comandos da sessão de edição → (workflow, o que ele devolve).
EDICOES = {"fotoedit": ("edicao", "imagem"), "removeroupa": ("edicao", "imagem"),   # /removeroupa: atalho do /fotoedit
           "addperson": ("adicionar", "imagem"),                                      # foto da pessoa = ref1
           # vídeos: "video_ref" (rosto travado pela foto base, ref1) ou "video_mystic"; ver RENDER_VIDEO_WORKFLOW
           "animafoto": (config.RENDER_VIDEO_WORKFLOW, "video"),
           "danca": ("danca", "video"),                             # vídeo de referência (ref1, .mp4) + foto da modelo
           "danca2": ("danca2", "video"),                           # o mesmo com o Wan Animate 2: só na nuvem, fundo pelo texto
           "estender": (config.RENDER_VIDEO_WORKFLOW, "video"),     # último quadro do vídeo base → clipe novo → emendado
           "continuar": (config.RENDER_VIDEO_WORKFLOW, "video"),
           "corte": (config.RENDER_VIDEO_WORKFLOW, "video")}        # 2ª etapa do /corte (a 1ª é o quadro_corte)    # igual, mas a IA escreve o prompt pela história
CONTINUACOES = ("estender", "continuar", "entrada", "corte")   # continuam o vídeo base (o agente emenda); entrada = pessoa entrando
COM_ROSTO = ("estender", "continuar", "corte")
INICIOS_DE_VIDEO = ("animafoto", "video_base")        # onde começa a corrente de um vídeo (gerado ou enviado)              # no video_ref, levam a foto do rosto da modelo como ref1
INTERNOS = ("quadro", "quadro_pessoa", "quadro_corte")                 # etapas da entrada no vídeo: nunca viram foto base
VESTIR = ("roupa", "cosplay", "realismo", "criativo")  # editam a foto base (ou a capa da modelo); /prompt = realismo
CENAS = ("realismo", "criativo")                       # /prompt e /promptcriativo: a mesma mulher numa cena nova
PRECISA_BASE = set(EDICOES) | set(VESTIR) | {"entrada", "corte"}               # a base destes é escolhida quando o agente pega o pedido
NO_SOLO_PROMPTS = ("modelo",) + VESTIR                  # o resultado vira a foto do prompt no Solo Prompts
SEPARADOR_NEGATIVO = "\n\nNegative prompt: "
ESTADOS_ABERTOS = ("pendente", "rodando")
# "Criar" do Solo Camarim (como uma galeria de geração livre): imagem pelo prompt, edição de uma imagem pelo prompt,
# animação de uma imagem e foto enviada. Ficam fora da sessão de edição: nunca viram foto base nem vídeo base.
LIVRES = ("imagem", "imagem_edit", "imagem_anima", "imagem_foto")
# Editor do Solo Camarim: trecho gerado para um espaço vazio da linha do tempo de um projeto (do quadro antes do espaço
# ao quadro depois dele). Só entra no projeto: nunca vira vídeo base nem conta como "vídeo a caminho" da sessão.
TRECHO = "trecho"
SOLTOS = (TRECHO,)
_FORA_DO_LIVRE = or_(RenderPedido.comando.is_(None), RenderPedido.comando.notin_(LIVRES + SOLTOS))
# Editor do Solo Camarim: o trecho pedido em cima de um projeto é um rascunho (canal RASCUNHO): não vai para o chat nem
# para a Galeria, só entra no projeto. Quando o projeto é finalizado, o vídeo inteiro chega por `final_de_projeto`.
RASCUNHO = "rascunho"
ENVIADOS = ("upload", "projeto")       # workflows de vídeo que não saíram do ComfyUI: o enviado e o final de um projeto


class ErroRender(Exception):
    """Algo que o agente ou a pessoa precisa saber, em português."""


# ── Destino: quem roda o pedido ─────────────────────────────────────
# "local" = o ComfyUI do PC (agente com executor comfy_local); "nuvem" = a GPU da Modal (agente da VPS, executor modal).
# Vale, nesta ordem: o modificador do comando (`/continuar nuvem`), o padrão da conta (`/destino`) e "local".
DESTINOS = ("local", "nuvem")
_MODIFICADOR = re.compile(r"^\s*(?:na\s+)?(nuvem|local)\b[\s,:;\-–]*", re.I)
_destino_do_comando = contextvars.ContextVar("solo_render_destino", default=None)
_ONDE = {"local": "🖥️", "nuvem": "☁️"}
# Workflows com uma variante só para os 96 GB da nuvem: o mesmo resultado, sem a economia de memória que o PC precisa
# (RENDER.md, "Nuvem (Modal)"). A troca acompanha o destino, na ida e na volta: no PC a variante não cabe na memória.
WORKFLOW_NA_NUVEM = {"danca": "danca_nuvem"}
_WORKFLOW_NO_PC = {nuvem: pc for pc, nuvem in WORKFLOW_NA_NUVEM.items()}


# Qualidade estúdio na nuvem (RENDER.md, "Qualidade estúdio na nuvem"): os vídeos com o H3 completo (bf16) e mais
# resolução, que só cabem nos 96 GB. Diferente da dancinha, o resultado NÃO é o mesmo do PC: por isso a troca só vale com
# a chave RENDER_NUVEM_ESTUDIO ligada (desligada por padrão). O trecho do /corte tem a própria variante.
ESTUDIO_NA_NUVEM = {"video_ref": "video_ref_nuvem", "video_ref_latente": "video_ref_latente_nuvem"}
CORTE_NA_NUVEM = "corte_nuvem"
_ESTUDIO_NO_PC = {nuvem: pc for pc, nuvem in ESTUDIO_NA_NUVEM.items()}
VARIANTES_ESTUDIO = frozenset(ESTUDIO_NA_NUVEM.values()) | {CORTE_NA_NUVEM}


def estudio_na_nuvem() -> bool:
    """A chave RENDER_NUVEM_ESTUDIO: os vídeos pedidos na nuvem usam as variantes de qualidade estúdio?"""
    return bool(getattr(config, "RENDER_NUVEM_ESTUDIO", False))


def variantes_da_nuvem() -> frozenset:
    """Todas as pastas de workflow que são variante da nuvem de outro: nunca viram botão nem ação própria."""
    return frozenset(WORKFLOW_NA_NUVEM.values()) | VARIANTES_ESTUDIO


def _video_do_pc() -> str:
    """O workflow de vídeo do PC para onde volta um trecho de corte da nuvem."""
    return config.RENDER_VIDEO_WORKFLOW if config.RENDER_VIDEO_WORKFLOW in ESTUDIO_NA_NUVEM else "video_ref"


def workflow_do_destino(workflow: Optional[str], destino: Optional[str], comando: Optional[str] = None,
                        estudio: Optional[bool] = None) -> Optional[str]:
    """O workflow que roda em `destino`: a variante da nuvem na nuvem, o original no PC. Os outros não mudam.
    As variantes de qualidade estúdio só entram com a chave ligada (`estudio` força um lado, para a corrente que já
    começou); o `comando` separa o trecho do /corte, que tem a própria variante."""
    if destino == "nuvem":
        if workflow in ESTUDIO_NA_NUVEM and (estudio_na_nuvem() if estudio is None else estudio):
            return CORTE_NA_NUVEM if comando == "corte" else ESTUDIO_NA_NUVEM[workflow]
        return WORKFLOW_NA_NUVEM.get(workflow, workflow)
    if workflow == CORTE_NA_NUVEM:
        return _video_do_pc()
    return _ESTUDIO_NO_PC.get(workflow) or _WORKFLOW_NO_PC.get(workflow, workflow)


def _seguir_corrente(p, base) -> None:
    """Uma corrente continua no workflow em que começou. Na nuvem, o trecho novo de um vídeo que nasceu nas variantes de
    qualidade estúdio segue nelas, e o de um vídeo que nasceu no workflow do PC (512x896) segue nele, mesmo que a chave
    tenha mudado no meio: latente, resolução e modelo continuam os mesmos. Quando o executor muda (PC ↔ nuvem), o
    pedido já está no workflow do executor novo; como ele é outro, o agente não carrega o latente e o trecho nasce do
    último quadro em PNG (redimensionado pelo próprio workflow)."""
    if p.comando not in ("estender", "continuar", "corte") or _destino(p) != "nuvem" or _destino(base) != "nuvem":
        return
    do_pc = workflow_do_destino(p.workflow, "local")
    if do_pc not in ESTUDIO_NA_NUVEM:
        return
    if base.workflow in VARIANTES_ESTUDIO:
        p.workflow = workflow_do_destino(do_pc, "nuvem", p.comando, estudio=True)
    elif base.workflow in ESTUDIO_NA_NUVEM:
        p.workflow = workflow_do_destino(do_pc, "nuvem", p.comando, estudio=False)


def trava_o_rosto(workflow: Optional[str]) -> bool:
    """Workflows que recebem a foto do rosto da modelo como ref1: o video_ref e as variantes dele."""
    return (workflow or "").startswith("video_ref") or workflow == CORTE_NA_NUVEM


# Workflows que só rodam na nuvem (o manifesto traz "so_nuvem": true): o modelo não cabe nem existe no PC. O pedido vai
# para a nuvem mesmo com o padrão da conta em "local" ou com "local" no texto, e `/render local N` é recusado.
HD_WORKFLOW = "upscale_nuvem"          # a Versão HD (/hd): SeedVR2 no vídeo já emendado
SO_NUVEM_FIXO = ("danca2", HD_WORKFLOW)            # vale mesmo se a pasta dos manifestos não estiver à mão
SO_NUVEM_AVISO = "O Dançar com Animate 2 roda só na nuvem."
HD_AVISO = "A Versão HD roda só na nuvem."


def aviso_so_nuvem(workflow: Optional[str]) -> str:
    """A frase que explica por que este workflow só roda na nuvem ("" se ele roda nos dois)."""
    if not so_nuvem(workflow):
        return ""
    return HD_AVISO if workflow == HD_WORKFLOW else SO_NUVEM_AVISO


@functools.lru_cache(maxsize=1)
def _so_nuvem_dos_manifestos() -> frozenset:
    achados = set()
    try:
        for alvo in Path(config.RENDER_WORKFLOWS_DIR).glob("*/manifesto.json"):
            try:
                if json.loads(alvo.read_text(encoding="utf-8-sig")).get("so_nuvem") is True:
                    achados.add(alvo.parent.name)
            except (OSError, ValueError, AttributeError):
                continue
    except OSError:
        pass
    return frozenset(achados)


def so_nuvem(workflow: Optional[str]) -> bool:
    """Este workflow só roda na GPU da nuvem?"""
    return bool(workflow) and (workflow in SO_NUVEM_FIXO or workflow in _so_nuvem_dos_manifestos())


def separar_destino(texto: str) -> Tuple[Optional[str], str]:
    """(destino | None, resto). `nuvem ela vira de costas` → ("nuvem", "ela vira de costas")."""
    m = _MODIFICADOR.match(texto or "")
    return (m.group(1).lower(), (texto or "")[m.end():].strip()) if m else (None, (texto or "").strip())


@contextlib.contextmanager
def usando_destino(destino: Optional[str]):
    """Os pedidos criados aqui dentro vão para `destino` (None = o padrão da conta)."""
    marca = _destino_do_comando.set(destino if destino in DESTINOS else None)
    try:
        yield
    finally:
        _destino_do_comando.reset(marca)


def destino_da_conta(conta) -> str:
    valor = getattr(conta, "render_destino", None)
    return valor if valor in DESTINOS else "local"


@event.listens_for(RenderPedido, "before_insert")
def _por_destino(mapper, connection, pedido):      # noqa: ARG001 — assinatura do SQLAlchemy
    """Todo pedido novo ganha o destino aqui, num lugar só: os comandos do bot, o /autorender e o Solo Camarim criam
    o RenderPedido em muitos pontos. Quem já escolheu (as etapas seguintes herdam o destino da primeira) fica como está."""
    if pedido.destino not in DESTINOS:
        escolhido = _destino_do_comando.get()
        if escolhido not in DESTINOS:
            escolhido = connection.execute(select(Conta.render_destino).where(Conta.id == pedido.conta_id)).scalar()
        pedido.destino = escolhido if escolhido in DESTINOS else "local"
    if so_nuvem(pedido.workflow):                  # só existe na nuvem: nem o padrão da conta nem "local" mudam isso
        pedido.destino = "nuvem"
    pedido.workflow = workflow_do_destino(pedido.workflow, pedido.destino, pedido.comando)


def _destino(p) -> str:
    return p.destino if getattr(p, "destino", None) in DESTINOS else "local"


def comando_destino(db: Session, conta: Conta, argumento: str = "") -> str:
    """/destino [local|nuvem]: onde os pedidos do Solo Render rodam quando o comando não diz."""
    if not conta.admin:
        return "🔒 O Solo Render é só do Arquiteto, por enquanto."
    arg = _sem_acento((argumento or "").strip().lower())
    atual = destino_da_conta(conta)
    if arg in ("", "status", "?", "ver"):
        return (f"{_ONDE[atual]} Os pedidos do Solo Render rodam {'no *PC* (ComfyUI local)' if atual == 'local' else 'na *nuvem* (GPU da Modal)'} "
                "por padrão. Troque com `/destino local` ou `/destino nuvem`; num pedido só, ponha a palavra depois do "
                "comando: `/continuar nuvem`, `/animafoto local ...`.")
    if arg in ("pc", "comfy", "comfyui"):
        arg = "local"
    if arg in ("modal", "gpu", "cloud"):
        arg = "nuvem"
    if arg not in DESTINOS:
        return "Use `/destino local` (o ComfyUI do PC) ou `/destino nuvem` (a GPU da Modal)."
    if arg != atual:
        conta.render_destino = arg
        db.commit()
    if arg == "nuvem":
        return ("☁️ Padrão: *nuvem*. Os próximos pedidos rodam na GPU da Modal, mesmo com o PC desligado. Cada um "
                "gasta crédito da Modal; se o crédito do mês acabar, o pedido volta com erro e você refaz no PC com "
                "`/render local N`.")
    return "🖥️ Padrão: *local*. Os próximos pedidos rodam no ComfyUI do PC."


# ── Contas da Modal (/nuvem) ────────────────────────────────────────
# O agente da nuvem, quando usa as duas contas (principal e reserva), manda o gasto estimado de cada uma no mês
# (tools/solo_render/contas_nuvem.py). O livro de verdade fica no volume do agente; aqui só a última foto dele.
_MESES = ("janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho", "agosto", "setembro", "outubro",
          "novembro", "dezembro")


def _arquivo_contas_nuvem() -> Path:
    return Path(config.RENDER_DIR) / "nuvem_contas.json"


def guardar_contas_nuvem(resumo: dict) -> None:
    alvo = _arquivo_contas_nuvem()
    alvo.parent.mkdir(parents=True, exist_ok=True)
    parcial = alvo.with_suffix(".parcial")
    parcial.write_text(json.dumps(resumo, ensure_ascii=False), encoding="utf-8")
    parcial.replace(alvo)


def _usd(valor) -> str:
    return f"US$ {float(valor or 0):.2f}".replace(".", ",")


def comando_nuvem(db: Session, conta: Conta, argumento: str = "") -> str:
    """/nuvem (só o admin): cada conta da Modal, o gasto estimado do mês, o teto e se está disponível ou esgotada."""
    if not conta.admin:
        return "🔒 O /nuvem é só da conta administradora."
    from nucleo import admin_nuvem
    arg = _sem_acento((argumento or "").strip().lower())
    if arg in ("automatico", "auto") + admin_nuvem.CONTAS:          # /nuvem auto | principal | reserva: a escolha manual
        nova = "auto" if arg.startswith("auto") else arg
        aviso = admin_nuvem.escolher(nova, conta.nome or "admin")
        feito = ("☁️ Conta da nuvem: *automática* (a primeira disponível da ordem)." if nova == "auto" else
                 f"☁️ Conta da nuvem: *{nova}* nos próximos pedidos. O pedido em andamento não muda de conta.")
        return feito + (f"\n⚠️ {aviso}" if aviso else "")
    if arg:
        return "Use `/nuvem` (as contas), `/nuvem auto`, `/nuvem principal` ou `/nuvem reserva`."
    try:
        resumo = json.loads(_arquivo_contas_nuvem().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        resumo = None
    if not isinstance(resumo, dict) or not resumo.get("contas"):
        import os
        if not (os.getenv("SOLO_RENDER_NUVEM_URL_2") and os.getenv("SOLO_RENDER_NUVEM_CHAVE_2")):
            return ("☁️ A nuvem usa uma conta só da Modal. A conta reserva e a trava de crédito ligam com "
                    "`SOLO_RENDER_NUVEM_URL_2` e `SOLO_RENDER_NUVEM_CHAVE_2` no .env da VPS (RENDER.md, \"Conta reserva\").")
        return "☁️ O agente da nuvem ainda não mandou o resumo das contas. Ele manda ao subir e a cada pedido."
    mes_atual = datetime.utcnow().strftime("%Y-%m")
    virou = resumo.get("mes") != mes_atual            # o mês virou depois do último pedido: tudo zera e volta
    ano, mes = (int(x) for x in mes_atual.split("-"))
    teto = float(resumo.get("teto_usd") or 0)
    linhas = [f"☁️ *Contas da nuvem* ({_MESES[mes - 1]} de {ano}) · teto de {_usd(teto)} por conta"]
    livres = []
    for c in resumo["contas"]:
        if not isinstance(c, dict):
            continue
        nome = str(c.get("nome") or "?")[:20]
        gasto = 0.0 if virou else float(c.get("usd") or 0)
        pedidos = 0 if virou else int(c.get("pedidos") or 0)
        esgotada = bool(c.get("esgotada")) and not virou
        if esgotada:
            ate = str(c.get("ate") or "")
            quando = f"{ate[8:10]}/{ate[5:7]}" if len(ate) >= 10 else "o dia 1º"
            motivo = "chegou no teto" if c.get("motivo") == "teto" else "a Modal recusou por crédito"
            estado = f"⛔ esgotada até {quando} ({motivo})"
        else:
            estado = "✅ disponível"
            livres.append(nome)
        teto_conta = float(c.get("teto_usd") or teto)          # o teto ajustado na aba Admin vale só para esta conta
        linhas.append(f"▸ *{nome}*: {_usd(gasto)} de {_usd(teto_conta)} · {pedidos} pedido(s) · {estado}")
    escolha = admin_nuvem.escolha()
    linhas.append("Escolha: *automática*" if escolha == "auto" else
                  f"Escolha manual: *{escolha}*" + ("" if escolha in livres else " (esgotada: vale a ordem automática)"))
    if livres:
        # a escolha manual vale já no próximo pedido; sem ela, a que o agente disse que é a da vez
        vez = escolha if escolha in livres else (
            resumo.get("proxima") if resumo.get("proxima") in livres and not virou else livres[0])
        linhas.append(f"Os pedidos da nuvem vão para a conta *{vez}*.")
    else:
        linhas.append("As duas contas estão esgotadas: os pedidos da nuvem voltam com erro e a oferta `/render local N`. "
                      "Use `/destino local` até o dia 1º.")
    if resumo.get("em") and not virou:
        linhas.append(f"_Atualizado em {str(resumo['em'])[8:10]}/{str(resumo['em'])[5:7]} às {str(resumo['em'])[11:16]} "
                      "(UTC). Estimativa do Solo Bot pelos segundos de GPU; o valor exato está no painel da Modal._")
    return "\n".join(linhas)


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
        return "🎨 Foto automática *desligada*: o `/promptmodelo`, o `/prompt`, o `/promptroupa` e o `/cosplay` voltam a salvar só o texto no Solo Prompts."
    aviso = "" if config.RENDER_TOKEN else "\n⚠️ Falta `RENDER_TOKEN` no .env do servidor: os pedidos ficam na fila até ele existir."
    return ("🎨 Foto automática *ligada*: cada `/promptmodelo` salvo no Solo Prompts vai para o ComfyUI do PC, "
            "e a foto pronta vira a capa do prompt, chega aqui no chat e vira a foto base do `/fotoedit` e do "
            "`/animafoto`. O `/prompt`, o `/promptroupa` e o `/cosplay` editam a foto base (ou a capa da modelo "
            "selecionada no Solo Models). "
            "Veja a fila com `/render`." + aviso)


# ── Entrada na fila ─────────────────────────────────────────────────
def separar(texto: str) -> Tuple[str, Optional[str]]:
    """(positivo, negativo). Prompt no formato ComfyUI traz 'Negative prompt:'; o normal vai inteiro."""
    texto = (texto or "").strip()
    if SEPARADOR_NEGATIVO in texto:
        positivo, negativo = texto.split(SEPARADOR_NEGATIVO, 1)
        return positivo.strip(), (negativo.strip() or None)
    return texto, None


# O filtro do comfy é para prompts em inglês; os pedidos digitados no chat chegam em português.
_MENORES_PT = re.compile(
    r"\b(?:crian[cç]as?|menin[ao]s?|garotinh[ao]s?|adolescentes?|pr[eé][- ]?adolescentes?|beb[eê]s?|infantil|"
    r"colegiais?|novinh[ao]s?|ninfetas?)\b|\b(?:[0-9]|1[0-7])\s*anos?\b(?!\s+(?:atr[aá]s|depois|antes|juntos))", re.I)


def _tem_termo_de_menor(texto: str) -> bool:
    from nucleo import comfy
    return bool(comfy._MENORES.search(texto or "") or _MENORES_PT.search(texto or ""))


def _versao_comfy(texto: str) -> Optional[str]:
    """A versão ComfyUI do prompt (positivo + Negative prompt), ou None: aí o render usa o texto original."""
    try:
        from nucleo import comfy
        return comfy.versao(texto, "modelo")
    except Exception:  # noqa: BLE001
        log.exception("Falha ao converter o prompt para o ComfyUI; uso o original")
        return None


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
    if categoria in VESTIR:           # a instrução de edição sai depois, com a foto base à mão
        negativo = NEGATIVO_ROUPA
    elif negativo is None:            # veio no formato normal: o render usa a versão ComfyUI (decisão de 29/11/2026)
        convertido = _versao_comfy(texto)
        if convertido:
            positivo, negativo = separar(convertido)
    if _tem_termo_de_menor(positivo):
        log.warning("Render recusado: o prompt %s tem termos que sugerem menor de idade", prompt_solo_id)
        return None
    db = SessionLocal()
    try:
        conta = db.get(Conta, conta_id)
        if not conta or not ligado(conta):
            return None
        modelo = None
        if categoria in VESTIR:       # precisa de quem vestir: a base, ou a foto da modelo selecionada
            modelo = _selecionado(conta)
            if not _ha_base_ou_foto_a_caminho(db, conta, modelo) and not base_da_modelo(db, conta, modelo):
                _avisar_conta(db, conta_id, canal,
                              f"👗 Salvei *{titulo or 'o prompt'}* no Solo Prompts, mas sem foto: não há foto "
                              "base nem modelo selecionada no Solo Models para vestir. Escolha uma modelo ou mande "
                              "uma foto com a legenda `/base`.")
                return None
            base = base_atual(db, conta, modelo)        # None se a base ainda está sendo gerada: só a regra fixa
            alvo = caminho(base) if base else None
            positivo = _sem_tag_de_video(positivo)
            traduzido = traduzir_roupa(positivo, alvo.read_bytes() if alvo else None,
                                       _MIME_EXT.get(alvo.suffix.lower(), "image/jpeg") if alvo else None,
                                       instrucao={"cosplay": INSTRUCAO_COSPLAY, "realismo": INSTRUCAO_PROMPT_HQ,
                                                  "criativo": INSTRUCAO_CENA}.get(categoria, INSTRUCAO_ROUPA))
            if not traduzido and categoria == "realismo":
                log.info("Render do prompt %s: a IA não escreveu a instrução; vai a cena com a abertura fixa", prompt_solo_id)
            positivo = traduzido or (cena_sem_ia(positivo) if categoria == "realismo" else positivo)
            if _tem_termo_de_menor(positivo):
                log.warning("Render recusado: a instrução do prompt %s tem termos que sugerem menor de idade", prompt_solo_id)
                return None
        pedido = RenderPedido(conta_id=conta_id, workflow=workflow, prompt_solo_id=str(prompt_solo_id)[:64],
                              usuario_solo_id=str(usuario_solo_id)[:64], titulo=(titulo or "")[:120] or None,
                              positivo=positivo, negativo=negativo, canal=(canal or None) and canal[:16],
                              comando=categoria, tipo="imagem", modelo_id=modelo)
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


def _troca_a_base(q: RenderPedido, de_video: bool) -> bool:
    """O pedido aberto `q` vai trocar a base da conta (o vídeo base, ou a foto base) quando terminar?"""
    if q.comando in LIVRES + SOLTOS:
        return False
    if de_video:
        if q.comando in ("quadro_pessoa", "quadro_corte"):      # 1ª etapa de um trecho que continua o vídeo base
            try:                                               # (menos o corte pedido num espaço do editor: é rascunho solto)
                return not json.loads(q.seguinte or "{}").get("trecho")
            except (ValueError, AttributeError):
                return True
        return (q.tipo or "imagem") == "video" and not avulso(q)
    return (q.tipo or "imagem") != "video" and q.comando not in INTERNOS and q.canal != RASCUNHO


def _de_quem_depende(db: Session, p: RenderPedido) -> Optional[int]:
    """O PC e a nuvem trabalham ao mesmo tempo: um pedido só espera o outro executor quando DEPENDE dele. Isso acontece
    quando há, no outro destino, um pedido mais antigo da mesma conta, ainda aberto, que vai trocar a base de que este
    parte: outro trecho do mesmo vídeo (ou o vídeo novo que este vai continuar), ou a foto que este vai editar ou
    animar. Sem isso, os dois agentes partiriam do mesmo ponto e um resultado atropelaria o outro. Devolve o id do
    pedido que segura este, ou None (pode rodar já)."""
    de_video = p.comando in CONTINUACOES
    abertos = (db.query(RenderPedido).filter(
        RenderPedido.conta_id == p.conta_id, RenderPedido.id < p.id, RenderPedido.status.in_(ESTADOS_ABERTOS),
        func.coalesce(RenderPedido.destino, "local") != _destino(p), _FORA_DO_LIVRE).order_by(RenderPedido.id).all())
    return next((q.id for q in abertos if _troca_a_base(q, de_video)), None)


def espera_por(db: Session, p: Optional[RenderPedido]) -> Optional[int]:
    """Para a tela: o pedido do outro destino que este, ainda na fila, está esperando terminar (ou None)."""
    if not p or p.status != "pendente" or p.comando not in PRECISA_BASE or p.base_id:
        return None
    return _de_quem_depende(db, p)


def _espera_outro_destino(db: Session, p: RenderPedido) -> bool:
    return _de_quem_depende(db, p) is not None


def reservar(db: Session, destino: str = "local") -> Optional[RenderPedido]:
    """O próximo pedido para o agente deste `destino`: o pendente mais antigo, ou um 'rodando' cujo prazo venceu."""
    descartar_antigos(db)
    agora = _agora()
    destino = destino if destino in DESTINOS else "local"
    candidatos = (db.query(RenderPedido)
                  .filter((RenderPedido.status == "pendente")
                          | ((RenderPedido.status == "rodando") & (RenderPedido.reservado_ate < agora)))
                  .filter(func.coalesce(RenderPedido.destino, "local") == destino)
                  .order_by(RenderPedido.criado_em, RenderPedido.id).limit(5).all())
    for p in candidatos:
        if p.comando in PRECISA_BASE and not p.base_id and _espera_outro_destino(db, p):
            continue
        if p.status == "rodando":                      # o agente sumiu no meio: conta como tentativa
            p.tentativas += 1
            if p.tentativas >= config.RENDER_TENTATIVAS:
                p.status, p.erro, p.reservado_ate = "erro", "o agente parou de responder durante a geração", None
                db.commit()
                _avisar_erro(db, p)
                continue
        if p.comando in PRECISA_BASE and not p.base_id:  # a base é escolhida agora: encadeia edições seguidas
            conta = db.get(Conta, p.conta_id)
            # até aqui p.modelo_id é a modelo selecionada no pedido; depois vira a dona do rosto da base
            base = video_base_atual(db, conta) if p.comando in CONTINUACOES else base_atual(db, conta, p.modelo_id)
            erro = None
            if not base:
                erro = ("não há vídeo para continuar (gere um com /animafoto)" if p.comando in CONTINUACOES
                        else "não há foto base (gere uma foto ou mande uma com a legenda /base)")
            elif p.comando in CONTINUACOES:
                total = _total(base) + (p.duracao or 0)
                if _passa_do_limite(total):
                    erro = (f"o vídeo ficaria com {total} s; o limite é {config.RENDER_VIDEO_TOTAL_MAX_S} s "
                            "(comece outro com /animafoto)")
                else:
                    p.video_total = total
            if erro:
                p.status, p.erro, p.reservado_ate = "erro", erro, None
                db.commit()
                _avisar_erro(db, p)
                continue
            p.base_id = base.id
            p.modelo_id = base.modelo_id
            _seguir_corrente(p, base)
            if p.comando in COM_ROSTO and trava_o_rosto(p.workflow):   # video_ref e variantes
                _por_rosto(db, p, base)
        p.status, p.progresso = "rodando", 0
        p.iniciado_em, p.sinal_em, p.progresso_info = agora, agora, None      # o andamento começa do zero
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


def progresso(db: Session, pedido_id: int, valor: int, info: Optional[dict] = None) -> RenderPedido:
    """O agente dá notícia: renova o prazo e guarda o andamento. `info`: o progresso real (etapa, pedaço, passo)."""
    from nucleo import progresso_render
    p = _do_agente(db, pedido_id)
    progresso_render.guardar(p, valor, info, _agora())
    p.reservado_ate = _agora() + timedelta(minutes=config.RENDER_RESERVA_MINUTOS)
    db.commit()
    return p


def concluir(db: Session, pedido_id: int, b64: str, mime: str, seed=None, segundos=None, quadro_final=None) -> RenderPedido:
    """Guarda o resultado, repassa ao Solo Prompts (só o /promptmodelo) e avisa no chat. Se o Solo Prompts falhar,
    o pedido continua 'rodando' (prazo renovado) e o agente tenta de novo com a cópia que guardou."""
    from canais import midia as _midia
    from nucleo import modulos
    p = _do_agente(db, pedido_id)
    midia = _midia.validar({"base64": b64, "mime": mime})
    esperado = p.tipo or "imagem"
    if not midia or midia["tipo"] != esperado:
        raise ErroRender("a mídia não é " + ("uma imagem JPEG, PNG ou WebP válida" if esperado == "imagem" else "um vídeo MP4 válido (até 50 MB)"))
    if (p.comando or "modelo") in NO_SOLO_PROMPTS:
        mod = modulos.por_chave("prompts")
        if not mod:
            raise ErroRender("o módulo prompts não está configurado no Solo Bot")
        try:
            modulos.chamar(mod, f"prompts/{p.prompt_solo_id}/imagem",
                           {"usuario_id": p.usuario_solo_id, "base64": midia["base64"], "mime": midia["mime"]})
        except modulos.ErroModulo as erro:
            p.reservado_ate = _agora() + timedelta(minutes=config.RENDER_RESERVA_MINUTOS)
            db.commit()
            raise ErroRender(f"o Solo Prompts não aceitou a foto agora: {erro}") from None
    p.status, p.progresso, p.erro, p.reservado_ate = "pronto", 100, None, None
    p.seed = str(seed)[:30] if seed is not None else None
    p.segundos = int(segundos) if isinstance(segundos, (int, float)) else None
    p.concluido_em = _agora()
    # o texto fica: é a "história" que o /continuar manda para a IA (e o negativo já não serve para nada)
    p.negativo = None
    _guardar(p, base64.b64decode(midia["base64"]), midia["mime"])
    if esperado == "video" and quadro_final and p.arquivo:     # o último quadro, para a IA do /continuar ver
        _guardar_quadro(p, quadro_final)
    # a foto pronta vira a base da edição (menos a que o editor pediu para um projeto: essa só volta para o projeto)
    if esperado == "imagem" and p.arquivo and p.comando not in INTERNOS + LIVRES and p.canal != RASCUNHO:
        conta = db.get(Conta, p.conta_id)
        if conta:
            conta.render_base_id = p.id
    elif esperado == "video" and p.arquivo and p.comando not in LIVRES + SOLTOS and not avulso(p):     # o vídeo pronto vira o vídeo base
        conta = db.get(Conta, p.conta_id)
        if conta:
            conta.render_video_id = p.id
    proximo = (_etapa_seguinte(db, p) if p.comando == "quadro_pessoa"
               else _corte_seguinte(db, p) if p.comando == "quadro_corte" else None)
    db.commit()
    limpar_arquivos(db, p.conta_id)
    if proximo and proximo.comando == TRECHO:      # corte pedido no editor: nada vai para o chat
        pass
    elif proximo and proximo.comando == "corte":
        _avisar_conta(db, p.conta_id, p.canal, f"🎥 Câmera nova pronta. Agora o trecho `#{proximo.id}` "
                      f"desse ângulo ({proximo.duracao} s) está na fila.", midia)
    elif proximo:
        _avisar_conta(db, p.conta_id, p.canal, f"👥 A pessoa já está no quadro final. Agora o trecho `#{proximo.id}` "
                      f"com a entrada ({proximo.duracao} s) está na fila.", midia)
    else:
        from nucleo import continuar_partes
        if not continuar_partes.entrega_suspensa(db, p):    # só a última parte de um /continuar em partes vai ao chat
            _avisar_pronto(db, p, midia)
    return p


def devolver(db: Session, pedido_id: int) -> RenderPedido:
    """O agente foi encerrado no meio do pedido (deploy, docker stop): ele volta para a fila agora, sem contar como
    tentativa e sem esperar a reserva vencer. A base e as referências já escolhidas ficam como estão."""
    p = _do_agente(db, pedido_id)
    p.status, p.progresso, p.reservado_ate = "pendente", 0, None
    db.commit()
    return p


def falhar(db: Session, pedido_id: int, erro: str, definitivo: bool = False) -> RenderPedido:
    """O ComfyUI deu erro. Volta para a fila até RENDER_TENTATIVAS; depois fica em 'erro' e avisa.
    `definitivo` (o agente da nuvem): não tenta de novo, porque cada tentativa gasta crédito; o pedido fica em 'erro',
    com tudo guardado, e o aviso oferece refazer no PC (`/render local N`)."""
    p = _do_agente(db, pedido_id)
    p.tentativas += 1
    p.erro = re.sub(r"\s+", " ", (erro or "erro sem descrição")).strip()[:300]
    p.reservado_ate = None
    if definitivo or p.tentativas >= config.RENDER_TENTATIVAS:
        p.status = "erro"
        db.commit()
        _avisar_erro(db, p)
        from nucleo import continuar_partes
        continuar_partes.ao_falhar(db, p)        # /continuar em partes: a cadeia para e o que já existe é entregue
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


def _avisar_conta(db: Session, conta_id: int, canal: Optional[str], texto: str, midia=None) -> bool:
    if canal == RASCUNHO:             # rascunho de um projeto do editor: nada vai para o chat
        return False
    try:
        from canais import entrega
        from nucleo import roteador
        conta = db.get(Conta, conta_id)
        destino = _canal_do_aviso(conta, canal) if conta else None
        if not destino:
            return False
        entrega.entregar(db, destino.canal, destino.origem, roteador.Resposta().diz(texto, midia=midia), falar=False)
        return True
    except Exception:  # noqa: BLE001 — o aviso nunca desfaz a foto já salva
        log.exception("Render: não consegui avisar a conta %s no chat", conta_id)
        return False


def _entregar(db: Session, p: RenderPedido, texto: str, midia=None) -> bool:
    return _avisar_conta(db, p.conta_id, p.canal, texto, midia)


def _avisar_pronto(db: Session, p: RenderPedido, midia: dict) -> bool:
    if p.comando in LIVRES:           # criado na Galeria do Camarim: o resultado aparece lá, sem mensagem no chat
        return False
    titulo = p.titulo or "seu prompt"
    if p.comando in ("fotoedit", "removeroupa", "addperson"):
        texto = f"📸 Edição pronta: *{titulo}*. Ela é a nova foto base (`/base voltar` desfaz)."
    elif p.comando == "animafoto":
        texto = f"🎬 Vídeo pronto ({_total(p)} s): *{titulo}*. Continue com `/estender ...`."
    elif p.comando == "corte":
        texto = (f"🎥 Corte de câmera feito, o vídeo agora tem {_total(p)} s: *{titulo}*. Siga com `/continuar`, "
                 "`/estender ...` ou outro `/corte`.")
    elif p.comando == "entrada":
        texto = (f"🎬 A pessoa entrou no vídeo, agora com {_total(p)} s: *{titulo}*. Siga com `/continuar` ou "
                 "`/estender ...`.")
    elif p.comando in CONTINUACOES:
        from nucleo import continuar_partes
        partes = continuar_partes.parte_de(p)
        if partes:                               # a última parte entrega o vídeo inteiro: o título é a ideia toda
            titulo = (continuar_partes.detalhes(p).get("ideia") or titulo)[:160]
        texto = (f"🎬 Vídeo continuado{f' em {partes[0]} partes' if partes else ''}, agora com {_total(p)} s: *{titulo}*. "
                 "Siga com `/continuar` ou `/estender ...`.")
    elif p.comando in CENAS:
        texto = (f"📸 Cena pronta: *{titulo}*. A foto já é a capa do prompt no Solo Prompts e a nova foto base "
                 "(`/base voltar` desfaz).")
    elif p.comando == "cosplay":
        texto = (f"🎭 Cosplay pronto: *{titulo}*. A foto já é a capa do prompt no Solo Prompts e a nova foto base "
                 "(`/base voltar` desfaz).")
    elif p.comando == "roupa":
        texto = (f"👗 Roupa vestida: *{titulo}*. A foto já é a capa do prompt no Solo Prompts e a nova foto base "
                 "(`/base voltar` desfaz).")
    else:
        texto = (f"📸 A foto de *{titulo}* ficou pronta e já é a capa do prompt no Solo Prompts. "
                 "Ela é a foto base: edite com `/fotoedit` ou anime com `/animafoto`.")
    if p.comando == "danca":
        texto = (f"💃 Dancinha pronta: *{titulo}*." if avulso(p) else
                 f"💃 Dancinha pronta: *{titulo}*. Ela é o vídeo base: siga com `/continuar` ou `/estender ...`.")
    if p.comando == "danca2":
        texto = (f"💃 Dancinha (Animate 2) pronta: *{titulo}*." if avulso(p) else
                 f"💃 Dancinha (Animate 2) pronta: *{titulo}*. Ela é o vídeo base: siga com `/continuar` ou `/estender ...`.")
    if p.comando == WORKFLOW_LIVRE:
        texto = (f"🎬 Vídeo pronto: *{titulo}*. Ele é o vídeo base." if (p.tipo or "imagem") == "video"
                 else f"📸 Imagem pronta: *{titulo}*. Ela é a foto base.")
    if p.comando == CASAL:
        texto = f"👫 Casal pronto: *{titulo}*. A foto é a nova foto base (`/base voltar` desfaz): anime com `/animafoto ...`."
    if p.comando == HD:
        texto = (f"✨ Versão HD pronta ({_total(p)} s): *{titulo}*. O vídeo base continua sendo o original: "
                 "`/continuar` e `/estender` seguem dele.")
    if _destino(p) == "nuvem":
        texto += " ☁️ _Feito na nuvem._"
    return _entregar(db, p, texto, {**midia, "legenda": titulo[:100]})


# Termos que só o dono deve ver num erro da nuvem: o provedor, o crédito, as contas e valores.
_DO_DONO = ("modal", "crédito", "credito", "credit", "spend", "billing", "quota", "conta principal", "conta reserva",
            "principal recusou", "reserva recusou", "us$", "limite de gasto")
ERRO_NUVEM_CLIENTE = "a nuvem não conseguiu gerar este pedido agora"


def erro_para_cliente(erro: Optional[str]) -> Optional[str]:
    """O erro de um pedido como um cliente pode ver: sem o nome do provedor da nuvem, crédito, contas ou valores (isso
    é da aba Admin do Camarim e do /nuvem). Os outros erros (o ComfyUI, a foto recusada) passam como estão."""
    if not erro:
        return erro
    baixo = erro.lower()
    return ERRO_NUVEM_CLIENTE if any(t in baixo for t in _DO_DONO) else erro


def _avisar_erro(db: Session, p: RenderPedido) -> bool:
    if p.comando in LIVRES:           # o erro aparece no próprio Camarim
        return False
    titulo = p.titulo or "seu prompt"
    dono = db.get(Conta, p.conta_id)
    erro = (p.erro if dono and dono.admin else erro_para_cliente(p.erro)) or "erro desconhecido"
    nuvem = _destino(p) == "nuvem"
    onde = "na nuvem" if nuvem else "no ComfyUI"
    # nada se perde: o pedido fica guardado em 'erro' e volta para a fila do PC com um comando
    refazer = f" O pedido ficou guardado: refaça no PC com `/render local {p.id}`." if nuvem else ""
    if so_nuvem(p.workflow):          # no PC só existe o Animate 1: a oferta é refazer com ele, mesma foto e mesmo vídeo
        refazer = (f" O pedido ficou guardado: refaça no PC com o `/danca` (Animate 1), com a mesma foto e o mesmo "
                   f"vídeo: `/render danca {p.id}`.")
    if p.comando == HD:               # só existe na nuvem: não há o que refazer no PC, e o vídeo original continua lá
        return _entregar(db, p, f"⚠️ Não consegui fazer a versão HD de *{titulo}* na nuvem: {erro}. "
                                f"O vídeo original continua guardado; tente de novo com `/hd {p.base_id}`.")
    if p.comando == CASAL:
        return _entregar(db, p, f"⚠️ Não consegui juntar o casal *{titulo}* {onde}: {erro}.{refazer}")
    if p.comando in EDICOES:
        oque = {"fotoedit": "a edição", "removeroupa": "a edição", "addperson": "a pessoa nova",
                "quadro_pessoa": "a pessoa no último quadro", "entrada": "a entrada da pessoa", "danca": "a dancinha", "danca2": "a dancinha (Animate 2)",
                "quadro_corte": "a câmera nova", "corte": "o trecho do corte de câmera", "estender": "a extensão do vídeo", "continuar": "a continuação do vídeo"}.get(p.comando, "o vídeo")
        return _entregar(db, p, f"⚠️ Não consegui fazer {oque} *{titulo}* {onde}: {erro}.{refazer}")
    return _entregar(db, p, f"⚠️ Não consegui gerar a foto de *{titulo}* {onde}: {erro}. "
                            f"O prompt continua salvo no Solo Prompts.{refazer}")


# ── /render ─────────────────────────────────────────────────────────
_ROTULOS = {"pendente": "⏳ na fila", "rodando": "🎨 gerando", "pronto": "✅ pronta", "erro": "⚠️ erro", "cancelado": "🚫 cancelado"}


_ICONES = {"casal": "👫 ", "hd": "✨ ", "danca": "💃 ", "danca2": "💃 ", "fotoedit": "✏️ ", "removeroupa": "🩱 ", "animafoto": "🎬 ", "estender": "⏩ ", "continuar": "🤖 ", "roupa": "👗 ", "cosplay": "🎭 ", "addperson": "👥 ", "quadro_pessoa": "👥 ", "entrada": "🚪 ", "quadro_corte": "🎥 ", "corte": "🎥 ", "realismo": "📸 ", "criativo": "📸 "}


def _linha(p: RenderPedido) -> str:
    from nucleo import progresso_render
    andamento = progresso_render.situacao(p)            # o mesmo texto que o Camarim mostra
    extra = ""
    if andamento:
        extra = (f" {andamento['porcento']}%" if andamento["porcento"] else "") + f" ({andamento['texto']})"
    erro = f" — {p.erro}" if p.status in ("erro", "cancelado") and p.erro else ""
    quando = (p.criado_em + timedelta(hours=config.BELLA_FUSO_HORAS)).strftime("%d/%m %H:%M")
    onde = "☁️ " if _destino(p) == "nuvem" else ""          # só a nuvem ganha marca: o PC é o normal
    return f"`#{p.id}` {onde}{_ICONES.get(p.comando, '')}{_ROTULOS.get(p.status, p.status)}{extra} · {p.titulo or 'sem título'} · {quando}{erro}"


def mudar_destino(db: Session, conta: Conta, destino: str, alvo: str) -> str:
    """/render local N · /render nuvem N: manda o pedido N (na fila ou que deu erro) para o outro executor."""
    if not alvo.lstrip("#").isdigit():
        return f"Diga qual: `/render {destino} 12`."
    p = db.get(RenderPedido, int(alvo.lstrip("#")))
    if not p or p.conta_id != conta.id:
        return "Não achei esse pedido na sua fila."
    if p.status == "rodando":
        return f"O pedido #{p.id} está rodando agora; espere terminar ou cancele com `/render cancelar {p.id}`."
    if p.status not in ("pendente", "erro"):
        return f"O pedido #{p.id} já terminou ({_ROTULOS.get(p.status, p.status)}): só dá para mudar um da fila ou com erro."
    if p.workflow in ENVIADOS + ("models", "quadro"):
        return f"O pedido #{p.id} não passa pelo ComfyUI."
    if destino == "local" and p.workflow == HD_WORKFLOW:
        return f"☁️ {HD_AVISO} O pedido #{p.id} não tem como rodar no PC; quando a nuvem voltar, peça de novo com `/hd`."
    if destino == "local" and so_nuvem(p.workflow):
        return (f"☁️ {SO_NUVEM_AVISO} Para refazer o pedido #{p.id} no PC com o `/danca` (Animate 1), com a mesma foto e "
                f"o mesmo vídeo: `/render danca {p.id}`.")
    voltou = p.status == "erro"
    p.destino, p.status, p.erro, p.reservado_ate, p.progresso = destino, "pendente", None, None, 0
    p.workflow = workflow_do_destino(p.workflow, destino, p.comando)
    if voltou:
        p.tentativas = 0
    db.commit()
    lugar = "no ComfyUI do PC" if destino == "local" else "na GPU da nuvem"
    return f"{_ONDE[destino]} Pedido #{p.id} {'voltou para a fila' if voltou else 'mudou'}: vai rodar {lugar}."


def refazer_com_animate1(db: Session, conta: Conta, alvo: str) -> str:
    """/render danca N: o pedido N de Dançar com Animate 2 (na fila ou que deu erro) vira um /danca comum (Animate 1) no
    PC, com a mesma foto e o mesmo vídeo de referência. É a saída quando a nuvem falha ou o crédito acaba."""
    if not alvo.lstrip("#").isdigit():
        return "Diga qual: `/render danca 12`."
    p = db.get(RenderPedido, int(alvo.lstrip("#")))
    if not p or p.conta_id != conta.id:
        return "Não achei esse pedido na sua fila."
    if p.comando != "danca2":
        return f"O pedido #{p.id} não é um Dançar com Animate 2. Para mudar onde ele roda: `/render local {p.id}`."
    if p.status == "rodando":
        return f"O pedido #{p.id} está rodando agora; espere terminar ou cancele com `/render cancelar {p.id}`."
    if p.status not in ("pendente", "erro"):
        return f"O pedido #{p.id} já terminou ({_ROTULOS.get(p.status, p.status)})."
    if not _arquivo_ref(p, 1):
        return f"O vídeo de referência do pedido #{p.id} já saiu do servidor. Mande o vídeo de novo com a legenda `/danca`."
    if p.base_id and not caminho(db.get(RenderPedido, p.base_id)):
        p.base_id = None                         # a foto saiu do servidor: o agente pega a foto base atual
    workflow, tipo = EDICOES["danca"]
    p.workflow, p.comando, p.tipo, p.destino = workflow, "danca", tipo, "local"
    p.positivo = ""                              # o texto estruturado é só do Animate 2
    p.status, p.erro, p.reservado_ate, p.progresso, p.tentativas = "pendente", None, None, 0, 0
    db.commit()
    return (f"🖥️ Pedido #{p.id} voltou para a fila como `/danca` (Animate 1): vai rodar no ComfyUI do PC, com a mesma "
            "foto e o mesmo vídeo.")


def comando(db: Session, conta: Conta, argumento: str = "") -> str:
    """/render: a fila da conta. /render cancelar N tira um pedido aberto."""
    if not conta.admin:
        return "🔒 A fila do ComfyUI é só do Arquiteto, por enquanto."
    partes = (argumento or "").strip().split()
    if partes and partes[0].lower() in DESTINOS:
        return mudar_destino(db, conta, partes[0].lower(), partes[1] if len(partes) > 1 else "")
    if partes and _sem_acento(partes[0].lower()) == "danca":
        return refazer_com_animate1(db, conta, partes[1] if len(partes) > 1 else "")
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
        from nucleo import continuar_partes
        juntas = continuar_partes.ao_cancelar(db, p)     # /continuar em partes: as partes abertas saem juntas
        if juntas:
            return f"🚫 Pedido #{p.id} cancelado, com mais {juntas} {'parte' if juntas == 1 else 'partes'} da mesma cena."
        return f"🚫 Pedido #{p.id} cancelado. O prompt continua no Solo Prompts, só sem a foto automática."
    descartar_antigos(db)
    abertos = (db.query(RenderPedido).filter(RenderPedido.conta_id == conta.id, RenderPedido.status.in_(ESTADOS_ABERTOS))
               .order_by(RenderPedido.criado_em).all())
    recentes = (db.query(RenderPedido).filter(RenderPedido.conta_id == conta.id, ~RenderPedido.status.in_(ESTADOS_ABERTOS),
                                              RenderPedido.workflow.notin_(("upload", "models")))
                .order_by(RenderPedido.id.desc()).limit(5).all())
    estado = "ligada" if conta.render_auto else "desligada (`/autorender ligar`)"
    padrao = destino_da_conta(conta)
    linhas = [f"🎨 *Solo Render* — foto automática {estado}. Destino padrão: {_ONDE[padrao]} {padrao} (`/destino`)."]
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


# ── Sessão de edição: arquivos e foto base ──────────────────────────
_EXT = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp", "video/mp4": "mp4"}


def caminho(p: Optional[RenderPedido]) -> Optional[Path]:
    """O arquivo guardado do pedido, se ainda existir."""
    if not p or not p.arquivo:
        return None
    alvo = Path(config.RENDER_DIR) / p.arquivo
    return alvo if alvo.is_file() else None


def _guardar(p: RenderPedido, conteudo: bytes, mime: str) -> None:
    try:
        pasta = Path(config.RENDER_DIR) / str(p.conta_id)
        pasta.mkdir(parents=True, exist_ok=True)
        nome = f"{p.id}.{_EXT.get(mime, 'bin')}"
        (pasta / nome).write_bytes(conteudo)
        p.arquivo = f"{p.conta_id}/{nome}"
    except OSError:
        log.exception("Render #%s: não consegui guardar o resultado em %s", p.id, config.RENDER_DIR)


def _arquivo_ref(p: RenderPedido, n: int) -> Optional[Path]:
    pasta = Path(config.RENDER_DIR) / str(p.conta_id)
    for alvo in sorted(pasta.glob(f"{p.id}_ref{n}.*")) if pasta.is_dir() else []:
        return alvo
    return None


def refs_do_pedido(p: RenderPedido) -> int:
    """Quantas referências extras (ref1, ref2...) o pedido trouxe; as que faltam o agente preenche com a base."""
    n = 0
    while _arquivo_ref(p, n + 1):
        n += 1
    return n


def _guardar_ref(p: RenderPedido, n: int, conteudo: bytes, mime: str) -> bool:
    try:
        pasta = Path(config.RENDER_DIR) / str(p.conta_id)
        pasta.mkdir(parents=True, exist_ok=True)
        (pasta / f"{p.id}_ref{n}.{_EXT.get(mime, 'jpg')}").write_bytes(conteudo)
        return True
    except OSError:
        log.exception("Render #%s: não consegui guardar a referência %s", p.id, n)
        return False


def arquivo_da_ref(db: Session, pedido_id: int, n: int) -> Path:
    """Para o agente: a referência n do pedido que ele está rodando."""
    alvo = _arquivo_ref(_do_agente(db, pedido_id), n)
    if not alvo:
        raise ErroRender(f"este pedido não tem a referência {n}")
    return alvo


def _guardar_quadro(p: RenderPedido, b64: str) -> None:
    from canais import midia as _midia
    foto = _midia.validar({"base64": b64, "mime": "image/jpeg"})
    if not foto or foto["tipo"] != "imagem":
        log.warning("Render #%s: o último quadro enviado não é um JPEG válido; ignorado", p.id)
        return
    try:
        alvo = Path(config.RENDER_DIR) / p.arquivo
        alvo.with_name(alvo.stem + "_fim.jpg").write_bytes(base64.b64decode(foto["base64"]))
    except OSError:
        log.exception("Render #%s: não consegui guardar o último quadro", p.id)


def _passa_do_limite(total: int) -> bool:
    """RENDER_VIDEO_TOTAL_MAX_S = 0 (padrão desde 30/11/2026): o vídeo continuado não tem limite de duração."""
    return 0 < config.RENDER_VIDEO_TOTAL_MAX_S < total


def quadro_final(p: Optional[RenderPedido]) -> Optional[Path]:
    """O último quadro guardado do vídeo (vídeos entregues pelo agente desde 29/11/2026)."""
    alvo = caminho(p)
    if not alvo:
        return None
    q = alvo.with_name(alvo.stem + "_fim.jpg")
    return q if q.is_file() else None


def quadro_de_upload(db: Session, conta: Conta, pedido_id: int, jpeg: bytes, rosto: bool = False) -> bool:
    """Um quadro (JPEG) de um vídeo enviado pela própria conta: o Solo Camarim tira do .mp4 e manda logo depois do envio.
    O último quadro é por onde o /continuar vê onde o vídeo parou. Com `rosto`, é o primeiro quadro: a referência de
    rosto dos trechos novos (ver _rosto_do_envio), que vale mesmo quando o vídeo termina com o rosto escondido."""
    p = db.get(RenderPedido, pedido_id)
    if not p or p.conta_id != conta.id or p.workflow not in ENVIADOS or p.tipo != "video" or not caminho(p):
        return False
    if not rosto:
        _guardar_quadro(p, base64.b64encode(jpeg).decode("ascii"))
        return quadro_final(p) is not None
    from canais import midia as _midia
    foto = _midia.validar({"base64": base64.b64encode(jpeg).decode("ascii"), "mime": "image/jpeg"})
    if not foto or foto["tipo"] != "imagem":
        return False
    try:
        _quadro_do_rosto(p).write_bytes(jpeg)
        return True
    except OSError:
        log.exception("Render #%s: não consegui guardar o quadro do rosto", p.id)
        return False


def _quadro_do_rosto(p: RenderPedido) -> Path:
    alvo = Path(config.RENDER_DIR) / p.arquivo
    return alvo.with_name(alvo.stem + "_rosto.jpg")


def _rosto_do_envio(db: Session, video: Optional[RenderPedido]) -> Optional[Path]:
    """A corrente do vídeo começa num vídeo enviado que trouxe os quadros? Então a referência de rosto é o primeiro
    quadro dele (sem ele, o último): quem aparece no trecho novo é a pessoa do vídeo, não a modelo selecionada.
    Senão, None (vale o de sempre)."""
    p, passos = video, 0
    while p and p.tipo == "video" and p.base_id and passos < 200:
        p = db.get(RenderPedido, p.base_id)
        passos += 1
    if not p or p.tipo != "video" or p.workflow not in ENVIADOS or not caminho(p):
        return None
    rosto = _quadro_do_rosto(p)
    return rosto if rosto.is_file() else quadro_final(p)


_SELECIONADA = object()      # padrão de base_atual: a modelo selecionada agora no Solo Models


def _selecionado(conta: Optional[Conta]) -> Optional[str]:
    """O id da modelo selecionada no Solo Models, ou None (legado, sem modelo ou o Models fora do ar)."""
    if not conta:
        return None
    try:
        from nucleo import models
        return models.selecionado(conta.id) or None
    except Exception:  # noqa: BLE001
        log.warning("Render: não consegui ler a modelo selecionada da conta %s", getattr(conta, "id", "?"))
        return None


def _foto_valida(p: Optional[RenderPedido], conta_id: int, modelo=None) -> bool:
    """Foto pronta da conta, com arquivo, e sem o rosto de OUTRA modelo (vazio serve para qualquer uma)."""
    return bool(p and p.conta_id == conta_id and p.status == "pronto" and (p.tipo or "imagem") == "imagem"
                and p.comando not in INTERNOS + LIVRES and (not p.modelo_id or p.modelo_id == modelo) and caminho(p))


def base_atual(db: Session, conta: Optional[Conta], modelo=_SELECIONADA) -> Optional[RenderPedido]:
    """A foto base: a escolhida (render_base_id), ou a última foto pronta da conta. render_base_id == 0: sem base.
    Fotos com o rosto de outra modelo que não `modelo` (padrão: a selecionada agora) ficam de fora."""
    if not conta or conta.render_base_id == 0:
        return None
    if modelo is _SELECIONADA:
        modelo = _selecionado(conta)
    if conta.render_base_id:
        p = db.get(RenderPedido, conta.render_base_id)
        if _foto_valida(p, conta.id, modelo):
            return p
    for p in (db.query(RenderPedido).filter(RenderPedido.conta_id == conta.id, RenderPedido.status == "pronto",
                                           RenderPedido.arquivo.isnot(None), _FORA_DO_LIVRE)
              .order_by(RenderPedido.id.desc()).limit(20)):
        if _foto_valida(p, conta.id, modelo):
            return p
    return None


def base_da_modelo(db: Session, conta: Conta, modelo: Optional[str], virar_base: bool = True) -> Optional[RenderPedido]:
    """Sem base: copia a capa da modelo (ou, sem capa, outra foto de nível 0 da galeria dela) e faz dela a base.
    None se não há modelo selecionada ou o Solo Models não entregou foto.
    Com `virar_base=False` a foto é só copiada, como imagem interna (não vira a foto base nem aparece em galeria):
    é a foto de uma modelo escolhida para uma dança só."""
    if not modelo:
        return None
    try:
        import random
        from nucleo import models, models_galeria
        perfil = models.pacote(conta, modelo)
        fotos = [v["id"] for v in models_galeria.catalogo(conta, {**perfil, "id": modelo}, "imagem")]
        capa = (perfil.get("galeria") or {}).get("capa")
        outras = [i for i in fotos if i != capa]
        random.shuffle(outras)
        midia = None
        for ident in ([capa] if capa in fotos else []) + outras[:3]:
            try:
                midia = models_galeria.baixar(ident, "imagem")
                break
            except models.ErroModels:
                continue
        if not midia:
            log.info("Render: a modelo %s não tem foto de nível 0 que eu consiga baixar", modelo)
            return None
        nome = (perfil.get("nome") or "modelo").strip()
    except Exception:  # noqa: BLE001 — sem o Models, só fica sem a foto
        log.exception("Render: não consegui pegar a foto da modelo %s no Solo Models", modelo)
        return None
    p = RenderPedido(conta_id=conta.id, workflow="models", comando="base" if virar_base else "quadro", tipo="imagem",
                     prompt_solo_id="", usuario_solo_id="", titulo=f"foto de {nome}"[:120], positivo="", status="pronto",
                     progresso=100, concluido_em=_agora(), modelo_id=modelo)
    db.add(p)
    db.flush()
    _guardar(p, base64.b64decode(midia["base64"]), midia["mime"])
    if not p.arquivo:
        db.rollback()
        return None
    if not virar_base:
        db.commit()
        return p
    conta.render_base_id = p.id
    db.commit()
    log.info("Render: a foto de %s (Solo Models) virou a base da conta %s (#%s)", nome, conta.id, p.id)
    return p


# A galeria que o Solo Camarim mostra para escolher quem dança traz todos os níveis de foto do Solo Models (0 a 4):
# decisão do Arquiteto em 02/12/2026, e a tela é só da conta administradora. O Solo Models ainda corta para o nível 0
# a modelo de classificação geral ou com o conteúdo adulto desligado. O que o bot escolhe sozinho (`base_da_modelo`,
# a capa) e o que ele manda nas conversas continuam no nível 0.
GALERIA_NIVEL_MAX = 4
_GALERIAS = {}                 # (conta, modelo) → (quando, dados): a galeria da modelo, guardada por 5 min


def galeria_da_modelo(conta: Conta, modelo: Optional[str], fresca: bool = False) -> Optional[dict]:
    """As fotos de uma modelo do Solo Models (níveis 0 a `GALERIA_NIVEL_MAX`; os vídeos dela não entram), a capa
    primeiro e depois por nível: {"nome", "capa": id ou None, "fotos": [id, ...], "niveis": {id: nível}}. None se o
    Solo Models não respondeu. Fica guardada por 5 min para as miniaturas não consultarem o Models uma a uma."""
    if not modelo:
        return None
    chave, agora = (conta.id, modelo), time.monotonic()
    guardada = _GALERIAS.get(chave)
    if guardada and not fresca and agora - guardada[0] < 300:
        return guardada[1]
    try:
        from nucleo import models, models_galeria
        perfil = models.pacote(conta, modelo)
        itens = models_galeria.catalogo(conta, {**perfil, "id": modelo}, "imagem", nivel_max=GALERIA_NIVEL_MAX)
        niveis = {v["id"]: v["nivel"] for v in itens}
        capa = (perfil.get("galeria") or {}).get("capa")
        capa = capa if capa in niveis else None
        dados = {"nome": (perfil.get("nome") or "modelo").strip(), "capa": capa, "niveis": niveis,
                 "fotos": ([capa] if capa else []) + sorted((i for i in niveis if i != capa), key=niveis.get)}
    except Exception:  # noqa: BLE001 — sem o Models, a tela só fica sem as fotos
        log.exception("Render: não consegui ler a galeria da modelo %s no Solo Models", modelo)
        return None
    _GALERIAS[chave] = (agora, dados)
    return dados


def midia_da_modelo(conta: Conta, modelo: Optional[str], midia: str, miniatura: bool = False) -> Optional[dict]:
    """Uma foto da galeria da modelo (a mesma lista do `galeria_da_modelo`): {"base64", "mime"}. None se a foto não
    está na galeria dela ou se o Solo Models não entregou. Nada é gravado."""
    galeria = galeria_da_modelo(conta, modelo)
    if not galeria or midia not in galeria["fotos"]:
        galeria = galeria_da_modelo(conta, modelo, fresca=True)      # a foto pode ter entrado na galeria agora
    if not galeria or midia not in galeria["fotos"]:
        return None
    try:
        from nucleo import models_galeria
        return models_galeria.baixar(midia, "imagem", miniatura=True) if miniatura else models_galeria.baixar(midia, "imagem")
    except Exception:  # noqa: BLE001 — a tela mostra a foto como indisponível
        log.info("Render: não consegui baixar a foto %s da modelo %s no Solo Models", midia, modelo)
        return None


def foto_da_modelo(db: Session, conta: Conta, modelo: Optional[str], midia: str) -> Optional[RenderPedido]:
    """Uma foto escolhida na galeria da modelo vira imagem interna, como a capa no `base_da_modelo(virar_base=False)`:
    não vira a foto base nem aparece em galeria. É a foto de quem dança num pedido só (vai em `foto_id`)."""
    if not conta.admin:
        return None
    foto = midia_da_modelo(conta, modelo, midia)
    if not foto:
        return None
    nome = (galeria_da_modelo(conta, modelo) or {}).get("nome") or "modelo"
    p = RenderPedido(conta_id=conta.id, workflow="models", comando="quadro", tipo="imagem", prompt_solo_id="",
                     usuario_solo_id="", titulo=f"foto de {nome}"[:120], positivo="", status="pronto", progresso=100,
                     concluido_em=_agora(), modelo_id=modelo)
    db.add(p)
    db.flush()
    _guardar(p, base64.b64decode(foto["base64"]), foto["mime"])
    if not p.arquivo:
        db.rollback()
        return None
    db.commit()
    return p

def _total(p: Optional[RenderPedido]) -> int:
    """Segundos do vídeo entregue."""
    return int((p.video_total or p.duracao or 0) if p else 0)


def _video_valido(p: Optional[RenderPedido], conta_id: int) -> bool:
    return bool(p and p.conta_id == conta_id and p.status == "pronto" and p.tipo == "video")


def video_base_atual(db: Session, conta: Optional[Conta]) -> Optional[RenderPedido]:
    """O vídeo que o /estender continua: o escolhido com /video <n> (mesmo sem o arquivo no servidor: o agente usa a
    cópia em qualidade cheia do PC), senão o último vídeo pronto da conta que ainda tem arquivo."""
    if not conta:
        return None
    if getattr(conta, "render_video_id", None):
        p = db.get(RenderPedido, conta.render_video_id)
        if _video_valido(p, conta.id):
            return p
    for p in (db.query(RenderPedido).filter(RenderPedido.conta_id == conta.id, RenderPedido.status == "pronto",
                                           RenderPedido.tipo == "video", RenderPedido.arquivo.isnot(None), _FORA_DO_LIVRE)
              .order_by(RenderPedido.id.desc()).limit(10)):
        if caminho(p):
            return p
    return None


def rosto_do_video(db: Session, video: Optional[RenderPedido]) -> Optional[RenderPedido]:
    """A foto que deu origem ao vídeo (a base do /animafoto do começo da corrente), com arquivo. Sem ela (apagada ou
    vídeo de outra origem), a foto base atual da mesma modelo. É a referência de rosto do video_ref."""
    if not video:
        return None
    p, passos = video, 0
    while p and p.tipo == "video" and passos < 200:
        p = db.get(RenderPedido, p.base_id) if p.base_id else None
        passos += 1
    if p and (p.tipo or "imagem") == "imagem" and caminho(p):
        return p
    return base_atual(db, db.get(Conta, video.conta_id), video.modelo_id)


def _por_rosto(db: Session, p: RenderPedido, video: RenderPedido) -> None:
    """video_ref: copia a foto do rosto da modelo como ref1 do pedido. Sem foto, volta para o video_mystic."""
    rosto = rosto_do_video(db, video)
    alvo = _rosto_do_envio(db, video) or (caminho(rosto) if rosto else None)
    if CONTINUIDADE_FIXA and p.comando in continuidade.COMANDOS:     # a ref1 travada na âncora da corrente
        alvo = continuidade.foto_da_ancora(db, video) or alvo
    if alvo and _guardar_ref(p, 1, alvo.read_bytes(), _MIME_EXT.get(alvo.suffix.lower(), "image/jpeg")):
        return
    log.info("Render #%s: sem a foto do rosto da modelo; vai pelo video_mystic", p.id)
    p.workflow = "video_mystic"


def arquivo_da_base(db: Session, pedido_id: int) -> Path:
    """Para o agente: o arquivo da base do pedido que ele está rodando (foto, ou vídeo no /estender)."""
    p = _do_agente(db, pedido_id)
    alvo = caminho(db.get(RenderPedido, p.base_id)) if p.base_id else None
    if not alvo:
        raise ErroRender("este pedido não tem foto base disponível")
    return alvo


# ── Latente da continuação: fica aqui para o próximo trecho rodar em qualquer executor (PC ou nuvem) ──
LATENTE_MAX = 64 * 1024 * 1024        # um latente do video_ref_latente tem ~8 MB


def _arquivo_latente(p: RenderPedido) -> Path:
    return Path(config.RENDER_DIR) / str(p.conta_id) / f"{p.id}.latente"


def guardar_latente(db: Session, pedido_id: int, conteudo: bytes) -> None:
    """Para o agente: o latente (.safetensors) do trecho que ele acabou de gerar. Vem antes do `concluir`."""
    p = _do_agente(db, pedido_id)
    if not conteudo or len(conteudo) > LATENTE_MAX:
        raise ErroRender("o latente veio vazio ou grande demais")
    try:
        alvo = _arquivo_latente(p)
        alvo.parent.mkdir(parents=True, exist_ok=True)
        alvo.write_bytes(conteudo)
    except OSError:
        log.exception("Render #%s: não consegui guardar o latente", p.id)
        raise ErroRender("não consegui guardar o latente no servidor") from None


def latente_da_base(db: Session, pedido_id: int) -> Path:
    """Para o agente: o latente do pedido BASE do pedido que ele está rodando (o trecho anterior do vídeo)."""
    p = _do_agente(db, pedido_id)
    base = db.get(RenderPedido, p.base_id) if p.base_id else None
    alvo = _arquivo_latente(base) if base else None
    if not alvo or not alvo.is_file():
        raise ErroRender("a base deste pedido não tem latente guardado")
    return alvo


def dados_da_base(db: Session, p: RenderPedido) -> dict:
    """O que o agente precisa saber da base para decidir se continua do latente: o workflow dela e se há latente aqui."""
    base = db.get(RenderPedido, p.base_id) if p.base_id else None
    if not base:
        return {"base_workflow": None, "base_latente": False}
    return {"base_workflow": base.workflow, "base_latente": _arquivo_latente(base).is_file()}


def limpar_arquivos(db: Session, conta_id: int) -> int:
    """Mantém os RENDER_GUARDAR resultados mais novos da conta e nada mais velho que RENDER_VALIDADE_DIAS.
    A base atual nunca é apagada."""
    conta = db.get(Conta, conta_id)
    video = video_base_atual(db, conta)
    protegidos = {p.id for p in (base_atual(db, conta), video, rosto_do_video(db, video) if video else None) if p}
    if CONTINUIDADE_FIXA and video:
        protegidos |= continuidade.ids_protegidos(db, video)
    protegidos |= {b for (b,) in db.query(RenderPedido.base_id).filter(RenderPedido.conta_id == conta_id,   # bases da fila
                                                                       RenderPedido.status.in_(ESTADOS_ABERTOS),
                                                                       RenderPedido.base_id.isnot(None))}
    limite = _agora() - timedelta(days=config.RENDER_VALIDADE_DIAS)
    guardados = (db.query(RenderPedido).filter(RenderPedido.conta_id == conta_id, RenderPedido.arquivo.isnot(None))
                 .order_by(RenderPedido.id.desc()).all())
    apagados = 0
    for n, p in enumerate(guardados):
        if p.id in protegidos:
            continue
        if n >= config.RENDER_GUARDAR or (p.concluido_em or p.criado_em) < limite:
            alvo = Path(config.RENDER_DIR) / p.arquivo
            try:
                alvo.unlink(missing_ok=True)
                alvo.with_name(alvo.stem + "_fim.jpg").unlink(missing_ok=True)
                alvo.with_name(alvo.stem + "_rosto.jpg").unlink(missing_ok=True)
                _arquivo_latente(p).unlink(missing_ok=True)
            except OSError:
                log.warning("Render: não consegui apagar %s", alvo)
                continue
            p.arquivo = None
            apagados += 1
    pasta = Path(config.RENDER_DIR) / str(conta_id)      # referências de pedidos que já terminaram
    abertos = {i for (i,) in db.query(RenderPedido.id).filter(RenderPedido.conta_id == conta_id,
                                                              RenderPedido.status.in_(("pendente", "rodando")))}
    # as de um pedido que deu erro ficam enquanto ele não vence: é com elas que ele é refeito (/render local N, /render danca N)
    com_erro = {i for (i,) in db.query(RenderPedido.id).filter(RenderPedido.conta_id == conta_id, RenderPedido.status == "erro",
                                                               RenderPedido.criado_em >= limite)}
    for alvo in pasta.glob("*_ref*.*") if pasta.is_dir() else []:
        try:
            if int(alvo.name.split("_ref", 1)[0]) not in abertos | com_erro:
                alvo.unlink(missing_ok=True)
        except (ValueError, OSError):
            continue
    # latentes: só valem enquanto o vídeo deles ainda está guardado (ou o pedido ainda roda)
    com_arquivo = {p.id for p in guardados if p.arquivo} | abertos
    for alvo in pasta.glob("*.latente") if pasta.is_dir() else []:
        try:
            if int(alvo.stem) not in com_arquivo:
                alvo.unlink(missing_ok=True)
        except (ValueError, OSError):
            continue
    if apagados:
        db.commit()
    return apagados


def _como_midia(p: RenderPedido) -> Optional[dict]:
    alvo = caminho(p)
    if not alvo:
        return None
    ext = alvo.suffix.lstrip(".").lower()
    mime = {v: k for k, v in _EXT.items()}.get(ext, "image/jpeg")
    return {"base64": base64.b64encode(alvo.read_bytes()).decode("ascii"), "mime": mime,
            "tipo": "video" if mime == "video/mp4" else "imagem", "legenda": (p.titulo or "")[:100], "spoiler": False}


def comando_video(db: Session, conta: Conta, argumento: str = "") -> Tuple[str, Optional[dict]]:
    """/video: lista os últimos vídeos e mostra o vídeo base · /video <n>: o vídeo n volta a ser o vídeo base."""
    if not conta.admin:
        return "🔒 A sessão de edição do ComfyUI é só do Arquiteto, por enquanto.", None
    arg = (argumento or "").strip().lstrip("#")
    if arg.isdigit():
        p = db.get(RenderPedido, int(arg))
        if not _video_valido(p, conta.id):
            return f"🎬 Não achei um vídeo pronto `#{arg}` seu. Veja a lista com `/video`.", None
        conta.render_video_id = p.id
        db.commit()
        onde = "" if caminho(p) else " (o arquivo já saiu do servidor; o PC usa a cópia dele em qualidade cheia)"
        return (f"🎬 O vídeo `#{p.id}` ({_total(p)} s) voltou a ser o vídeo base{onde}. Siga com `/continuar` ou "
                "`/estender ...`."), None
    atual = video_base_atual(db, conta)
    videos = (db.query(RenderPedido).filter(RenderPedido.conta_id == conta.id, RenderPedido.status == "pronto",
                                           RenderPedido.tipo == "video")
              .order_by(RenderPedido.id.desc()).limit(10).all())
    if not videos:
        return "🎬 Nenhum vídeo pronto ainda. Comece com `/animafoto ...`.", None
    linhas = ["🎬 *Seus últimos vídeos* (`/video <número>` escolhe o vídeo base):"]
    for p in videos:
        marca = " ◀ base" if atual and p.id == atual.id else ""
        quando = p.concluido_em.strftime("%d/%m %H:%M") if p.concluido_em else ""
        linhas.append(f"`#{p.id}` · {_total(p)} s · {quando} · {(p.titulo or p.comando or '')[:40]}{marca}")
    return "\n".join(linhas), None


def comando_base(db: Session, conta: Conta, argumento: str = "") -> Tuple[str, Optional[dict]]:
    """/base · /base voltar · /base limpar. Devolve (texto, mídia da base ou None)."""
    if not conta.admin:
        return "🔒 A sessão de edição do ComfyUI é só do Arquiteto, por enquanto.", None
    arg = _sem_acento((argumento or "").strip().lower())
    if arg in ("limpar", "limpa", "tirar", "nenhuma"):
        conta.render_base_id = 0
        db.commit()
        return "🧹 Foto base limpa. A próxima foto pronta (ou uma enviada com a legenda `/base`) vira a base.", None
    modelo = _selecionado(conta)
    atual = base_atual(db, conta, modelo)
    if arg in ("voltar", "volta", "desfazer", "anterior"):
        if not atual:
            return "Não há foto base para voltar.", None
        anterior = None
        for p in (db.query(RenderPedido).filter(RenderPedido.conta_id == conta.id, RenderPedido.id < atual.id,
                                               RenderPedido.status == "pronto", RenderPedido.arquivo.isnot(None))
                  .order_by(RenderPedido.id.desc()).limit(20)):
            if _foto_valida(p, conta.id, modelo):
                anterior = p
                break
        if not anterior:
            return "Esta já é a foto mais antiga guardada.", None
        conta.render_base_id = anterior.id
        db.commit()
        return f"↩️ Voltei a base para `#{anterior.id}` · {anterior.titulo or 'sem título'}.", _como_midia(anterior)
    if arg:
        return "Use `/base` para ver, `/base voltar` para desfazer a última edição ou `/base limpar`.", None
    if not atual:
        extra = (" Enquanto isso, as edições e o `/promptroupa` usam a capa da modelo selecionada no Solo Models."
                 if modelo else "")
        return ("Nenhuma foto base ainda. Gere uma com `/promptmodelo` (com `/autorender` ligado) "
                "ou mande uma foto com a legenda `/base`." + extra), None
    return (f"🖼️ Foto base: `#{atual.id}` · {atual.titulo or 'sem título'}.\n"
            "`/fotoedit ...` edita · `/animafoto ...` anima · `/base voltar` desfaz."), _como_midia(atual)


def base_de_upload(db: Session, conta: Conta, conteudo: bytes, mime: str) -> str:
    """Foto enviada com a legenda /base: vira a base da sessão de edição."""
    if not conta.admin:
        return "🔒 A sessão de edição do ComfyUI é só do Arquiteto, por enquanto."
    from canais import midia as _midia
    foto = _midia.validar({"base64": base64.b64encode(conteudo).decode("ascii"), "mime": mime})
    if not foto or foto["tipo"] != "imagem":
        return "🖼️ A foto base precisa ser JPG, PNG ou WebP."
    p = RenderPedido(conta_id=conta.id, workflow="upload", comando="base", tipo="imagem", prompt_solo_id="",
                     usuario_solo_id="", titulo="foto enviada", positivo="", status="pronto", progresso=100,
                     concluido_em=_agora())
    db.add(p)
    db.flush()
    _guardar(p, conteudo, foto["mime"])
    if not p.arquivo:
        db.rollback()
        return "⚠️ Não consegui guardar a foto no servidor."
    conta.render_base_id = p.id
    db.commit()
    limpar_arquivos(db, conta.id)
    return "🖼️ Pronto: esta é a foto base. Agora `/fotoedit ...` edita e `/animafoto ...` anima."


def _duracao_mp4(conteudo: bytes) -> Optional[float]:
    """Segundos de um .mp4, lidos do cabeçalho (moov/mvhd). None se não achar."""
    def caixas(dados, ini, fim):
        i = ini
        while i + 8 <= fim:
            tam, tipo = int.from_bytes(dados[i:i + 4], "big"), dados[i + 4:i + 8]
            cab = 8
            if tam == 1 and i + 16 <= fim:
                tam, cab = int.from_bytes(dados[i + 8:i + 16], "big"), 16
            elif tam == 0:
                tam = fim - i
            if tam < cab:
                return
            yield tipo, i + cab, min(i + tam, fim)
            i += tam
    try:
        for tipo, ini, fim in caixas(conteudo, 0, len(conteudo)):
            if tipo != b"moov":
                continue
            for sub, a, b in caixas(conteudo, ini, fim):
                if sub != b"mvhd":
                    continue
                if conteudo[a] == 1:
                    escala, dur = int.from_bytes(conteudo[a + 20:a + 24], "big"), int.from_bytes(conteudo[a + 24:a + 32], "big")
                else:
                    escala, dur = int.from_bytes(conteudo[a + 12:a + 16], "big"), int.from_bytes(conteudo[a + 16:a + 20], "big")
                return dur / escala if escala else None
    except (IndexError, ValueError):
        return None
    return None


def video_de_upload(db: Session, conta: Conta, conteudo: bytes, mime: str, descricao: str = "") -> str:
    """Vídeo enviado com a legenda `/base [descrição]`: vira o vídeo base do /estender e do /continuar.
    O rosto do video_ref vem da foto base da modelo selecionada (o vídeo não nasceu de uma foto nossa)."""
    if not conta.admin:
        return "🔒 A sessão de edição do ComfyUI é só do Arquiteto, por enquanto."
    from canais import midia as _midia
    video = _midia.validar({"base64": base64.b64encode(conteudo).decode("ascii"), "mime": (mime or "").split(";")[0].strip()})
    if not video or video["tipo"] != "video":
        return ("🎬 O vídeo base precisa ser .mp4 de até "
                f"{_midia.VIDEO_MAX // 1048576} MB. Vídeos .mov (iPhone) precisam ser convertidos para .mp4 antes.")
    descricao = (descricao or "").strip()
    if descricao and _tem_termo_de_menor(descricao):
        return "🚫 Não faço isso: a descrição tem termos que sugerem menor de idade."
    segundos = _duracao_mp4(conteudo)
    total = max(1, round(segundos)) if segundos else None
    p = RenderPedido(conta_id=conta.id, workflow="upload", comando="video_base", tipo="video", prompt_solo_id="",
                     usuario_solo_id="", titulo=(descricao or "vídeo enviado")[:120], positivo=descricao[:_CAMPOS_HISTORIA],
                     duracao=total, video_total=total, status="pronto", progresso=100, concluido_em=_agora(),
                     modelo_id=_selecionado(conta))
    db.add(p)
    db.flush()
    _guardar(p, conteudo, "video/mp4")
    if not p.arquivo:
        db.rollback()
        return "⚠️ Não consegui guardar o vídeo no servidor."
    conta.render_video_id = p.id
    db.commit()
    limpar_arquivos(db, conta.id)
    tempo = f" ({total} s)" if total else ""
    rosto = "" if base_atual(db, conta, p.modelo_id) else (
        "\n⚠️ Sem foto base da modelo, os trechos novos saem sem a trava de rosto. Mande uma foto dela com `/base`.")
    dica = "" if descricao else " Dica: `/base <o que acontece no vídeo>` na legenda ajuda o `/continuar` a entender a cena."
    return (f"🎬 Pronto: o vídeo `#{p.id}`{tempo} é o vídeo base. Continue com `/estender ...` ou `/continuar`."
            f"{dica}{rosto}")


def final_de_projeto(db: Session, conta: Conta, conteudo: bytes, mime: str, titulo: str = "") -> str:
    """O vídeo final de um projeto do editor do Solo Camarim (imagem e som já juntos): entra como resultado, vai para a
    Galeria e é entregue no chat, como um vídeo que acabou de ficar pronto. Não mexe no vídeo base."""
    if not conta.admin:
        return "🔒 A sessão de edição do ComfyUI é só do Arquiteto, por enquanto."
    from canais import midia as _midia
    video = _midia.validar({"base64": base64.b64encode(conteudo).decode("ascii"), "mime": (mime or "").split(";")[0].strip()})
    if not video or video["tipo"] != "video":
        return f"🎬 O vídeo final precisa ser .mp4 de até {_midia.VIDEO_MAX // 1048576} MB."
    titulo = (titulo or "").strip() or "projeto finalizado"
    if _tem_termo_de_menor(titulo):
        return "🚫 Não faço isso: o título tem termos que sugerem menor de idade."
    segundos = _duracao_mp4(conteudo)
    total = max(1, round(segundos)) if segundos else None
    p = RenderPedido(conta_id=conta.id, workflow="projeto", comando="projeto", tipo="video", prompt_solo_id="",
                     usuario_solo_id="", titulo=titulo[:120], positivo=titulo[:_CAMPOS_HISTORIA], duracao=total,
                     video_total=total, status="pronto", progresso=100, concluido_em=_agora(),
                     modelo_id=_selecionado(conta), canal="bella")
    db.add(p)
    db.flush()
    _guardar(p, conteudo, "video/mp4")
    if not p.arquivo:
        db.rollback()
        return "⚠️ Não consegui guardar o vídeo no servidor."
    db.commit()
    limpar_arquivos(db, conta.id)
    tempo = f" ({total} s)" if total else ""
    _avisar_conta(db, conta.id, p.canal, f"🎬 Projeto finalizado{tempo}: *{p.titulo}*.", {**video, "legenda": p.titulo[:100]})
    return f"🎬 Projeto finalizado: o vídeo `#{p.id}`{tempo} está na Galeria e foi enviado no chat."


# ── /addperson: põe a pessoa de uma foto na foto base ───────────────
MAX_PESSOAS = 3              # pessoas adicionadas na corrente de uma base (4 na foto, com a modelo)

INSTRUCAO_ADDPERSON = """You write ONE English instruction for an image-editing model (Qwen Image Edit) that receives two
pictures: image 1 is the current photo (the scene, with the woman and anyone already there) and image 2 shows a person
to ADD to image 1. You receive the same pictures (the first attached is image 1, the second is image 2; if only one is
attached it is image 2) and, maybe, a short request in Portuguese saying where the person goes and what they do.
Write, in this order:
1. "Add the person from image 2 into image 1." then describe that person in concrete visual terms so the editor keeps
   their identity: apparent sex, build, height compared to the woman, skin tone, hair (color, length, style), facial
   hair, and their clothing as in image 2 (unless the request changes it). If image 2 has several people, use the most
   prominent one and say so;
2. where they are in the scene and what they do, following the request; with no request, choose a natural position
   next to the woman with a light, natural interaction that fits the scene;
3. FRAMING (default): "The woman stays the main subject: same size, same position and same framing as in image 1; do
   not zoom out, shrink or move her to make room. The new person enters from the edge of the frame and may be
   partially out of frame (for example only the torso, hips, hands or legs visible), like a partner sharing her
   shot." Write the visible part that fits the action (a man standing next to her bed shows from the chest or waist
   down; his hand on her shoulder may be all that shows). Only when the request asks to see the whole person or their
   face, describe them fully in frame (still without shrinking her more than needed);
4. "Match the lighting, color, perspective, focus and scale of image 1; realistic contact and shadows.";
5. "Keep everyone already in image 1 (faces, bodies, poses, clothing), the background, the lighting and the framing
   exactly the same."
Keep exactly the level of nudity or explicitness the request describes; do not add, soften or censor anything.
Adults only: if the person in image 2 looks under 18, or the request involves a minor, answer only with one line
starting with "RECUSA:" and a short reason. At most 220 words. Answer only with the instruction, no quotes, no comments."""


def _pessoas_adicionadas(db: Session, base: Optional[RenderPedido]) -> int:
    n, p, passos = 0, base, 0
    while p and passos < 40:
        if p.comando == "addperson":
            n += 1
        p = db.get(RenderPedido, p.base_id) if p.base_id else None
        passos += 1
    return n


def adicionar_pessoa(db: Session, conta: Conta, canal: str, conteudo: bytes, mime: str, pedido: str = "") -> str:
    """Foto enviada com a legenda /addperson [nuvem] [onde e o que faz]: a pessoa entra na foto base (uma por vez, até 3)."""
    destino, pedido = separar_destino(pedido)
    with usando_destino(destino):
        return _com_destino(db, conta, destino, _adicionar_pessoa(db, conta, canal, conteudo, mime, pedido))


def _adicionar_pessoa(db: Session, conta: Conta, canal: str, conteudo: bytes, mime: str, pedido: str = "") -> str:
    if not conta.admin:
        return "🔒 A sessão de edição do ComfyUI é só do Arquiteto, por enquanto."
    if not ligado(conta):
        return "🎨 Ligue antes a foto automática com `/autorender ligar`."
    from canais import midia as _midia
    foto = _midia.validar({"base64": base64.b64encode(conteudo).decode("ascii"), "mime": mime})
    if not foto or foto["tipo"] != "imagem":
        return "🖼️ A foto da pessoa precisa ser JPG, PNG ou WebP."
    pedido = re.sub(r"\s+", " ", pedido or "").strip()
    if _tem_termo_de_menor(pedido):
        return "🚫 Não faço edições que sugiram menor de idade."
    modelo = _selecionado(conta)
    base = base_atual(db, conta, modelo)
    usou = None
    if not base and not _ha_base_ou_foto_a_caminho(db, conta, modelo):
        usou = base = base_da_modelo(db, conta, modelo)
        if not base:
            return ("🖼️ Não há foto base para pôr a pessoa. Gere uma com `/promptmodelo`, mande uma foto com a legenda "
                    "`/base` ou escolha uma modelo no Solo Models.")
    if base and _pessoas_adicionadas(db, base) >= MAX_PESSOAS:
        return (f"👥 Esta foto já tem {MAX_PESSOAS} pessoas adicionadas (4 com a modelo), o limite. "
                "Volte uma base com `/base voltar` para trocar alguém.")
    imagens = []
    alvo = caminho(base) if base else None
    if alvo:
        imagens.append((_MIME_EXT.get(alvo.suffix.lower(), "image/jpeg"), base64.b64encode(alvo.read_bytes()).decode("ascii")))
    imagens.append((foto["mime"], foto["base64"]))
    try:
        from nucleo import grok
        saida = grok.gerar(INSTRUCAO_ADDPERSON, "Request: " + (pedido or "(none: choose a natural position)"),
                           max_tokens=700, temperatura=.3, timeout=45, imagens=imagens)
    except Exception:  # noqa: BLE001
        log.exception("Falha ao escrever a instrução do /addperson")
        saida = None
    saida = re.sub(r"^```[a-z]*\s*|\s*```$", "", (saida or "").strip()).strip().strip('"“”').strip()
    if saida.upper().startswith("RECUSA"):
        return "🚫 Não dá para adicionar essa pessoa: " + saida.split(":", 1)[-1].strip()
    if not saida or len(saida) > 3000:
        return "⚠️ A IA não conseguiu descrever a pessoa agora. Tente de novo em instantes."
    if _tem_termo_de_menor(saida):
        return "🚫 Não faço edições que sugiram menor de idade."
    p = RenderPedido(conta_id=conta.id, workflow=EDICOES["addperson"][0], comando="addperson", tipo="imagem",
                     prompt_solo_id="", usuario_solo_id="", titulo=("+ pessoa: " + (pedido or "na cena"))[:120],
                     positivo=saida, negativo=None, canal=(canal or None) and canal[:16], modelo_id=modelo)
    db.add(p)
    db.flush()
    if not _guardar_ref(p, 1, base64.b64decode(foto["base64"]), foto["mime"]):
        db.rollback()
        return "⚠️ Não consegui guardar a foto da pessoa no servidor."
    db.commit()
    na_frente = db.query(RenderPedido).filter(RenderPedido.status.in_(("pendente", "rodando")),
                                              RenderPedido.id < p.id).count()
    fila = f" ({na_frente} na frente)" if na_frente else ""
    extra = f" Sem foto base, usei a {usou.titulo}." if usou else ""
    return f"👥 Pessoa `#{p.id}` na fila{fila}: a foto com ela chega aqui quando o ComfyUI terminar.{extra}"


# ── Juntar casal: duas pessoas, cada uma de uma foto, numa foto nova (workflow "casal") ──
# Picture 1 e Picture 2 são fotos (ou quadros tirados de um vídeo no editor) com uma pessoa cada. A pessoa escreve a
# ideia em português, como no /continuar, e a IA vê as duas fotos e monta o prompt do Qwen-Image 2.1.
CASAL = "casal"
INSTRUCAO_CASAL = """You write the English prompt for an image model (Qwen-Image 2.1) that receives two reference pictures
and creates ONE new photorealistic photo with the two people together. You receive the same two pictures (the first
attached is Picture 1, the second is Picture 2) and, maybe, a short idea from the user in Portuguese saying what the
couple does and where.
Write ONE paragraph, in this order:
1. "Picture 1 is ..." and "Picture 2 is ...": who each person is, in a few concrete visual words (apparent sex, build,
   skin tone, hair, facial hair, glasses). If a picture shows more than one person, pick the one the user's idea points
   to, or else the most prominent one, and say which ("the man on the left of Picture 2").
2. "Create one photorealistic photo of the two of them together, ..." then the scene: what they do, how they touch or
   look at each other, the pose of each one, clothing (as in the references unless the idea changes it), the place and
   the light. Follow the user's idea faithfully and complete it with coherent details. With no idea, put them standing
   close side by side, relaxed, in the place of Picture 1.
3. Framing: both people fully recognizable in the frame, natural scale between them, faces visible unless the idea says
   otherwise.
4. End with: "Keep the exact same face, hair and body of each person from their reference. Sharp focus, natural skin
   texture."
Keep exactly the level of nudity or explicitness the idea describes; do not add, soften or censor anything.
Adults only: if either person looks under 18, or the idea involves a minor, or it names a real, famous or public person,
answer only with one line starting with "RECUSA:" and a short reason in Portuguese.
At most 200 words. Answer only with the prompt, no quotes, no comments, no markdown."""


def criar_casal(pessoa1: bytes, mime1: str, pessoa2: bytes, mime2: str, ideia: str = "",
                espera: float = 45) -> Tuple[Optional[str], Optional[str]]:
    """A IA vê as duas fotos e a ideia e escreve o prompt do casal: (prompt, None), (None, recusa) ou (None, None)."""
    try:
        from nucleo import grok
        saida = grok.gerar(INSTRUCAO_CASAL, "USER IDEA (Portuguese): " + (ideia or "(none: choose a natural pose)"),
                           max_tokens=700, temperatura=.4, timeout=espera,
                           imagens=[(mime1, base64.b64encode(pessoa1).decode("ascii")),
                                    (mime2, base64.b64encode(pessoa2).decode("ascii"))])
    except Exception:  # noqa: BLE001
        log.exception("Falha ao escrever o prompt do casal")
        return None, None
    saida = re.sub(r"^```[a-z]*\s*|\s*```$", "", (saida or "").strip()).strip().strip('"“”').strip()
    if saida.upper().startswith("RECUSA"):
        return None, saida.split(":", 1)[-1].strip() or "a IA recusou"
    if not saida or len(saida) > 3000:
        return None, None
    return re.sub(r"\s+", " ", saida), None


def juntar_casal(db: Session, conta: Conta, canal: Optional[str], pessoa2: bytes, mime2: str, texto: str = "",
                 pessoa1: Optional[bytes] = None, mime1: str = "", destino: Optional[str] = None) -> str:
    """Junta duas pessoas numa foto nova. `pessoa2` é a foto (ou o quadro) da segunda pessoa; a primeira é `pessoa1`
    (o editor manda os dois quadros) ou, sem ela, a foto base atual (o botão do Estúdio). O `texto` é a ideia, em
    português: a IA vê as duas fotos e escreve o prompt (com `!` na frente, o texto vai como está).
    No Estúdio a foto pronta vira a foto base, para animar. Com o canal RASCUNHO (editor) ela só volta para o projeto."""
    if not conta.admin:
        return "🔒 A sessão de edição do ComfyUI é só do Arquiteto, por enquanto."
    from canais import midia as _midia
    segunda = _midia.validar({"base64": base64.b64encode(pessoa2 or b"").decode("ascii"), "mime": (mime2 or "").split(";")[0].strip()})
    if not segunda or segunda["tipo"] != "imagem":
        return "🖼️ A foto da segunda pessoa precisa ser JPG, PNG ou WebP."
    texto = re.sub(r"\s+", " ", texto or "").strip()
    cru = texto.startswith("!")
    ideia = texto[1:].strip() if cru else texto
    if _tem_termo_de_menor(ideia):
        return "🚫 Não faço isso: o pedido tem termos que sugerem menor de idade."
    base = None
    if pessoa1:                                   # o editor mandou o quadro da primeira pessoa
        primeira = _midia.validar({"base64": base64.b64encode(pessoa1).decode("ascii"), "mime": (mime1 or "").split(";")[0].strip()})
        if not primeira or primeira["tipo"] != "imagem":
            return "🖼️ A foto da primeira pessoa precisa ser JPG, PNG ou WebP."
        bytes1, tipo1 = base64.b64decode(primeira["base64"]), primeira["mime"]
    else:
        base = base_atual(db, conta)
        alvo = caminho(base) if base else None
        if not alvo:
            return "🖼️ Não há foto base para ser a primeira pessoa. Gere uma foto ou mande uma com a legenda `/base`."
        bytes1, tipo1 = alvo.read_bytes(), _MIME_EXT.get(alvo.suffix.lower(), "image/jpeg")
    if cru:
        if not ideia:
            return "✍️ Depois do `!` escreva o prompt inteiro, em inglês."
        positivo = ideia
    else:
        positivo, recusa = criar_casal(bytes1, tipo1, base64.b64decode(segunda["base64"]), segunda["mime"], ideia)
        if recusa:
            return "🚫 Não dá para juntar essas duas pessoas: " + recusa
        if not positivo:
            return "⚠️ A IA não conseguiu montar o prompt do casal agora. Tente de novo em instantes."
    if _tem_termo_de_menor(positivo):
        return "🚫 Não faço isso: o prompt criado tinha termos que sugerem menor de idade."
    with usando_destino(destino):
        if not base:
            base = quadro_de_trecho(db, conta, bytes1, tipo1)
            if not base:
                return "⚠️ Não consegui guardar a foto da primeira pessoa no servidor."
        p = RenderPedido(conta_id=conta.id, workflow=CASAL, comando=CASAL, tipo="imagem", prompt_solo_id="",
                         usuario_solo_id="", titulo=("casal: " + ideia if ideia else "casal")[:120], positivo=positivo,
                         base_id=base.id, modelo_id=base.modelo_id, canal=(canal or None) and canal[:16])
        db.add(p)
        db.flush()
        if not _guardar_ref(p, 1, base64.b64decode(segunda["base64"]), segunda["mime"]):
            db.rollback()
            return "⚠️ Não consegui guardar a foto da segunda pessoa no servidor."
        db.commit()
    na_frente = db.query(RenderPedido).filter(RenderPedido.status.in_(ESTADOS_ABERTOS), RenderPedido.id < p.id).count()
    fila = f" ({na_frente} na frente)" if na_frente else ""
    fim = ("ela entra no espaço do projeto quando ficar pronta, para animar." if canal == RASCUNHO
           else "ela vira a foto base quando ficar pronta, para animar com `/animafoto`.")
    return f"👫 Casal `#{p.id}` na fila{fila}: {fim}"


# ── Editor do Camarim: gerar um trecho num espaço vazio da linha do tempo ──
# O editor manda dois quadros do projeto: o último do trecho que vem antes do espaço e o primeiro do que vem depois.
# O workflow "video_quadro_final" gera o vídeo que vai de um ao outro. O resultado é rascunho (não vai para o chat nem
# para a Galeria) e não mexe na sessão: nem foto base, nem vídeo base.
TRECHO_IDEIA = ("the scene continues naturally from the first frame to the last frame, smooth and coherent motion, "
                "same person, same place, same lighting")


def quadro_de_trecho(db: Session, conta: Conta, conteudo: bytes, mime: str) -> Optional[RenderPedido]:
    """Um quadro que o editor tirou do projeto. Fica como imagem interna: não vira foto base nem aparece em galeria."""
    if not conta.admin:
        return None
    from canais import midia as _midia
    foto = _midia.validar({"base64": base64.b64encode(conteudo).decode("ascii"), "mime": mime})
    if not foto or foto["tipo"] != "imagem":
        return None
    p = RenderPedido(conta_id=conta.id, workflow="upload", comando="quadro", tipo="imagem", prompt_solo_id="",
                     usuario_solo_id="", titulo="quadro do editor", positivo="", status="pronto", progresso=100,
                     concluido_em=_agora(), canal=RASCUNHO)
    db.add(p)
    db.flush()
    _guardar(p, conteudo, foto["mime"])
    if not p.arquivo:
        db.rollback()
        return None
    db.commit()
    return p


MODOS_DE_TRECHO = ("ligar", "continuar", "estender", "animar", "corte")
TRECHO_SEGUE = "the scene continues naturally from this exact frame, smooth and coherent motion, same person, same place"


def trecho_do_editor(db: Session, conta: Conta, primeiro: bytes, mime: str, fim_id: int, texto: str = "",
                     duracao: Optional[int] = None, modo: str = "ligar") -> str:
    """Põe na fila o trecho que preenche um espaço vazio do projeto, a partir de `primeiro`. Modos:
    ligar — de `primeiro` (o quadro antes do espaço) até o quadro `fim_id` (o de depois, enviado por `quadro_de_trecho`);
    continuar — segue de `primeiro` e a IA decide o que acontece (o texto, se houver, é só uma ideia);
    estender — segue de `primeiro` fazendo o que o texto diz;
    animar — `primeiro` é uma imagem carregada no espaço, e o texto diz o que acontece nela;
    corte — a mesma cena de `primeiro` vista de outra câmera (como o /corte): a IA escolhe o ângulo e escreve o trecho.
            São duas etapas na fila: a câmera nova (`quadro_corte`) e o trecho animado a partir dela."""
    if modo not in MODOS_DE_TRECHO:
        return "⚠️ Não conheço esse jeito de gerar o trecho."
    if not conta.admin:
        return "🔒 A sessão de edição do ComfyUI é só do Arquiteto, por enquanto."
    texto = re.sub(r"\s+", " ", texto or "").strip()
    cru = texto.startswith("!")
    original = texto[1:].strip() if cru else texto
    if _tem_termo_de_menor(original):
        return "🚫 Não faço isso: o pedido tem termos que sugerem menor de idade."
    fim = db.get(RenderPedido, fim_id) if fim_id else None
    alvo = caminho(fim) if (fim and fim.conta_id == conta.id and fim.comando == "quadro" and fim.workflow == "upload") else None
    if modo == "ligar" and not alvo:
        return "🖼️ Não achei o quadro do fim desse espaço. Tente de novo."
    if modo in ("estender", "animar") and not original:
        return "✍️ Escreva o que acontece nesse trecho."
    inicio = quadro_de_trecho(db, conta, primeiro, mime)
    if not inicio:
        return "🖼️ O quadro do começo do espaço precisa ser JPG, PNG ou WebP."
    segundos = max(config.RENDER_VIDEO_MIN_S, min(config.RENDER_VIDEO_MAX_S, int(duracao or config.RENDER_VIDEO_PADRAO_S)))
    if modo == "corte":
        return _corte_do_editor(db, conta, inicio, primeiro, original, segundos)
    if cru:
        positivo = original
    elif modo == "ligar":
        positivo = TRECHO_IDEIA if not original else (traduzir(original, "animafoto") or original)
    elif modo == "continuar":      # a IA vê o quadro de onde o trecho parte e escreve o que acontece em seguida
        positivo = (criar_continuacao([], original, segundos, quadro=primeiro if mime == "image/jpeg" else None)
                    or (traduzir(original, "animafoto") if original else None) or original or TRECHO_SEGUE)
    else:
        positivo = traduzir(original, "animafoto") or original
    if _tem_termo_de_menor(positivo):
        return "🚫 Não faço isso: o pedido tem termos que sugerem menor de idade."
    fluxo = "video_quadro_final" if modo == "ligar" else EDICOES["animafoto"][0]
    p = RenderPedido(conta_id=conta.id, workflow=fluxo, comando=TRECHO, tipo="video", prompt_solo_id="",
                     usuario_solo_id="", titulo=(original or ("continuação automática" if modo == "continuar" else "trecho do editor"))[:120], positivo=positivo,
                     duracao=segundos, video_total=segundos, base_id=inicio.id, canal=RASCUNHO)
    db.add(p)
    db.flush()
    if modo == "ligar" and not _guardar_ref(p, 1, alvo.read_bytes(), _MIME_EXT.get(alvo.suffix.lower(), "image/jpeg")):
        db.rollback()
        return "⚠️ Não consegui guardar o quadro do fim no servidor."
    db.commit()
    na_frente = db.query(RenderPedido).filter(RenderPedido.status.in_(ESTADOS_ABERTOS), RenderPedido.id < p.id).count()
    fila = f" ({na_frente} na frente)" if na_frente else ""
    return f"🎬 Trecho `#{p.id}` de {segundos} s na fila{fila}: ele entra no espaço vazio do projeto quando ficar pronto."


def _corte_do_editor(db: Session, conta: Conta, inicio: RenderPedido, quadro: bytes, ideia: str, segundos: int) -> str:
    """O corte de câmera num espaço do editor: a 1ª etapa (a câmera nova, a partir do quadro de antes do espaço) entra
    na fila agora; quando ela termina, `_corte_seguinte` põe na fila o trecho animado a partir do ângulo novo."""
    corte = criar_corte([], ideia, segundos, quadro)
    if not corte:
        return "🎥 Não consegui planejar o corte agora (a IA não respondeu ou recusou). Tente de novo em instantes."
    if _tem_termo_de_menor(corte["video"]):
        return "🚫 O trecho criado tinha termos que sugerem menor de idade; não enviei."
    titulo = ("corte: " + (ideia or corte["titulo"]))[:120]
    etapa = RenderPedido(conta_id=conta.id, workflow="corte_quadro", comando="quadro_corte", tipo="imagem",
                         prompt_solo_id="", usuario_solo_id="", titulo=titulo, positivo=corte["qma"], base_id=inicio.id,
                         canal=RASCUNHO,
                         seguinte=json.dumps({"positivo": corte["video"], "duracao": segundos, "titulo": titulo, "trecho": True}))
    db.add(etapa)
    db.commit()
    na_frente = db.query(RenderPedido).filter(RenderPedido.status.in_(ESTADOS_ABERTOS), RenderPedido.id < etapa.id).count()
    fila = f" ({na_frente} na frente)" if na_frente else ""
    return (f"🎥 Corte `#{etapa.id}` na fila{fila}: *{corte['titulo']}* (`{corte['qma']}`). Duas etapas: a câmera nova e o "
            f"trecho de {segundos} s desse ângulo, que entra no espaço vazio do projeto quando ficar pronto.")


def origem_do_trecho(p: Optional[RenderPedido]) -> Optional[int]:
    """O pedido que o editor acompanha quando o trecho nasceu em duas etapas (o corte de câmera): o id da 1ª etapa."""
    if not p or p.comando != TRECHO or not p.seguinte:
        return None
    try:
        de = json.loads(p.seguinte).get("de")
    except (ValueError, AttributeError):
        return None
    return int(de) if isinstance(de, int) and de > 0 else None


# ── Pessoa entrando no vídeo: /estender ou /continuar + foto ────────
# Etapa 1 (`quadro_pessoa`, workflow "adicionar"): o último quadro do vídeo base ganha a pessoa (posição final).
# Etapa 2 (`entrada`, workflow "video_quadro_final"): do último quadro real até esse quadro; o agente emenda no vídeo.
ENTRADA_PADRAO_S = 8          # no teste do Claude Code, 8 s deram folga para a ação; 6 s ficou corrido
ENTRADA_IDEIA = "uma pessoa entra na cena e chega até ela de forma natural"


def _pessoas_no_video(db: Session, video: Optional[RenderPedido]) -> int:
    n, p, passos = 0, video, 0
    while p and passos < 60:
        if p.comando == "entrada":
            n += 1
        if p.comando == "animafoto":
            return n + _pessoas_adicionadas(db, db.get(RenderPedido, p.base_id) if p.base_id else None)
        p = db.get(RenderPedido, p.base_id) if p.base_id else None
        passos += 1
    return n


def _etapa_seguinte(db: Session, p: RenderPedido) -> Optional[RenderPedido]:
    """Quadro com a pessoa pronto: põe na fila o trecho de vídeo que leva até ele."""
    try:
        dados = json.loads(p.seguinte or "{}")
    except ValueError:
        dados = {}
    alvo = caminho(p)
    if not dados or not alvo:
        return None
    b = RenderPedido(conta_id=p.conta_id, workflow="video_quadro_final", comando="entrada", tipo="video",
                     prompt_solo_id="", usuario_solo_id="", titulo=(dados.get("titulo") or "")[:120] or None,
                     positivo=dados.get("positivo") or "", duracao=int(dados.get("duracao") or ENTRADA_PADRAO_S),
                     canal=p.canal, modelo_id=p.modelo_id, destino=_destino(p))   # a 2ª etapa roda onde a 1ª rodou
    db.add(b)
    db.flush()
    _guardar_ref(b, 1, alvo.read_bytes(), _MIME_EXT.get(alvo.suffix.lower(), "image/jpeg"))
    p.seguinte = None
    return b


def entrar_no_video(db: Session, conta: Conta, canal: str, comando: str, conteudo: bytes, mime: str,
                    texto: str = "") -> str:
    """/estender ou /continuar com a foto de uma pessoa: ela entra no vídeo base (até 3 pessoas adicionadas)."""
    destino, texto = separar_destino(texto)
    with usando_destino(destino):
        return _com_destino(db, conta, destino, _entrar_no_video(db, conta, canal, comando, conteudo, mime, texto))


def dancar(db: Session, conta: Conta, canal: Optional[str], conteudo: bytes, mime: str, texto: str = "",
           foto_id: Optional[int] = None, modelo: Optional[str] = None) -> str:
    """Vídeo enviado com a legenda /danca [nuvem] [8s]: a modelo da foto base repete o movimento do vídeo (workflow
    `danca`). O vídeo vai como a referência 1 do pedido; a foto é escolhida quando o agente pega o pedido.
    Pelo Solo Camarim a dança pode trazer a própria foto: `foto_id` (uma imagem pronta da conta) ou `modelo` (a capa de
    uma modelo do Solo Models). Aí a foto vale só para esta dança: a foto base e o vídeo base da conta não mudam."""
    destino, texto = separar_destino(texto)
    with usando_destino(destino):
        return _com_destino(db, conta, destino, _dancar(db, conta, canal, conteudo, mime, texto, foto_id, modelo))


AVULSO = '{"avulso": true}'       # em RenderPedido.seguinte: o resultado não vira o vídeo base da conta


def avulso(p: Optional[RenderPedido]) -> bool:
    try:
        return bool(p and p.seguinte and json.loads(p.seguinte).get("avulso"))
    except (ValueError, AttributeError):
        return False


def foto_avulsa(db: Session, conta: Conta, conteudo: bytes, mime: str, titulo: str = "foto da dança") -> Optional[RenderPedido]:
    """Uma foto enviada para um pedido só (a de "quem dança"). Fica como imagem interna: não vira a foto base nem
    aparece em galeria. None se não é uma imagem válida."""
    if not conta.admin:
        return None
    from canais import midia as _midia
    foto = _midia.validar({"base64": base64.b64encode(conteudo or b"").decode("ascii"), "mime": (mime or "").split(";")[0].strip()})
    if not foto or foto["tipo"] != "imagem":
        return None
    p = RenderPedido(conta_id=conta.id, workflow="upload", comando="quadro", tipo="imagem", prompt_solo_id="",
                     usuario_solo_id="", titulo=titulo[:120], positivo="", status="pronto", progresso=100,
                     concluido_em=_agora(), canal=RASCUNHO)
    db.add(p)
    db.flush()
    _guardar(p, base64.b64decode(foto["base64"]), foto["mime"])
    if not p.arquivo:
        db.rollback()
        return None
    db.commit()
    return p


DANCA_MAX_S = 30
# Um workflow que o Solo Bot ainda não conhece por comando, pedido pelo Solo Camarim a partir do manifesto dele
# (nucleo/acoes_render.py). A foto base é escolhida na hora do pedido; a referência 1 é o arquivo enviado (foto ou vídeo).
WORKFLOW_LIVRE = "workflow"


HD = "hd"                        # comando do pedido da Versão HD


def pedir_hd(db: Session, conta: Conta, canal: Optional[str], alvo: str = "") -> str:
    """/hd [N]: a Versão HD (SeedVR2, 1080 de largura) do vídeo base, ou do vídeo do pedido N. Roda SEMPRE na nuvem e é
    aplicada no vídeo inteiro, já emendado, nunca trecho por trecho. O resultado é um vídeo avulso: não vira o vídeo
    base, para o `/continuar` seguir do original (um trecho novo emendado num vídeo de 1080 perderia a nitidez)."""
    if not conta.admin:
        return "🔒 A sessão de edição do ComfyUI é só do Arquiteto, por enquanto."
    alvo = (alvo or "").strip().lstrip("#")
    destino, resto = separar_destino(alvo)
    if destino:
        alvo = resto.lstrip("#")
    if destino == "local":
        return f"☁️ {HD_AVISO} No PC o SeedVR2 nesse tamanho não cabe na memória."
    if alvo and not alvo.isdigit():
        return "✨ Use `/hd` (o vídeo base atual) ou `/hd 12` (o vídeo do pedido 12)."
    video = db.get(RenderPedido, int(alvo)) if alvo else video_base_atual(db, conta)
    if alvo and not (video and video.conta_id == conta.id and (video.tipo or "imagem") == "video" and video.status == "pronto"):
        return "✨ Não achei esse vídeo pronto na sua conta."
    if not video:
        return "✨ Não há vídeo para a versão HD. Gere um com `/animafoto ...`."
    if video.comando == HD:
        return f"✨ O vídeo #{video.id} já é uma versão HD."
    if not caminho(video):
        return f"✨ O arquivo do vídeo #{video.id} já saiu do servidor."
    if db.query(RenderPedido.id).filter(RenderPedido.conta_id == conta.id, RenderPedido.comando == HD,
                                        RenderPedido.base_id == video.id, RenderPedido.status.in_(ESTADOS_ABERTOS)).first():
        return f"✨ A versão HD do vídeo #{video.id} já está na fila."
    p = RenderPedido(conta_id=conta.id, workflow=HD_WORKFLOW, comando=HD, tipo="video", prompt_solo_id="",
                     usuario_solo_id="", titulo=("HD: " + (video.titulo or f"vídeo #{video.id}"))[:120], positivo="",
                     video_total=_total(video) or None, base_id=video.id, modelo_id=video.modelo_id,
                     canal=(canal or None) and canal[:16], seguinte=AVULSO, destino="nuvem")
    db.add(p)
    db.commit()
    na_frente = db.query(RenderPedido).filter(RenderPedido.status.in_(ESTADOS_ABERTOS), RenderPedido.id < p.id).count()
    fila = f" ({na_frente} na frente)" if na_frente else ""
    from nucleo import progresso_render
    previsto = progresso_render.estimativa_do_manifesto(p)       # pela duração do vídeo (só o tempo: custo é da aba Admin)
    leva = f" Deve levar cerca de {progresso_render.tempo(previsto)}." if previsto else ""
    return (f"✨ Versão HD `#{p.id}` do vídeo #{video.id} ({_total(video)} s) na fila{fila}, na nuvem.{leva} O vídeo "
            "original não muda.")


def pedir_workflow(db: Session, conta: Conta, canal: Optional[str], workflow: str, tipo: str, texto: str = "",
                   duracao: Optional[int] = None, ref: Optional[bytes] = None, mime: str = "",
                   com_base: bool = True, destino: Optional[str] = None) -> str:
    if not conta.admin:
        return "🔒 A sessão de edição do ComfyUI é só do Arquiteto, por enquanto."
    if not re.fullmatch(r"[a-z0-9_]{1,40}", workflow or ""):
        return "⚠️ Não conheço esse workflow."
    if workflow == HD_WORKFLOW:               # o botão "Versão HD" do Camarim: o mesmo que o /hd
        return pedir_hd(db, conta, canal, "local" if destino == "local" else "")
    if workflow == CASAL:                     # o botão "Juntar casal": a foto base + a foto enviada, com o prompt pela IA
        if not ref:
            return "🖼️ Faltou a foto da segunda pessoa."
        return juntar_casal(db, conta, canal, ref, mime, texto, destino=destino)
    texto = re.sub(r"\s+", " ", texto or "").strip()
    if _tem_termo_de_menor(texto):
        return "🚫 Não faço isso: o pedido tem termos que sugerem menor de idade."
    base = base_atual(db, conta) if com_base else None
    if com_base and not base:
        return "🖼️ Não há foto base. Gere uma foto ou mande uma com a legenda `/base`."
    anexo = None
    if ref:
        from canais import midia as _midia
        anexo = _midia.validar({"base64": base64.b64encode(ref).decode("ascii"), "mime": (mime or "").split(";")[0].strip()})
        if not anexo:
            return "🖼️ O arquivo enviado precisa ser JPG, PNG, WebP ou .mp4."
    tipo = "video" if tipo == "video" else "imagem"
    positivo = (traduzir(texto, "animafoto" if tipo == "video" else "fotoedit") or texto) if texto else ""
    if _tem_termo_de_menor(positivo):
        return "🚫 Não faço isso: o pedido tem termos que sugerem menor de idade."
    segundos = max(1, min(60, int(duracao))) if duracao else None
    with usando_destino(destino):
        p = RenderPedido(conta_id=conta.id, workflow=workflow, comando=WORKFLOW_LIVRE, tipo=tipo, prompt_solo_id="",
                         usuario_solo_id="", titulo=(texto or workflow)[:120], positivo=positivo[:_CAMPOS_HISTORIA],
                         duracao=segundos, video_total=segundos if tipo == "video" else None,
                         base_id=base.id if base else None, modelo_id=base.modelo_id if base else None,
                         canal=(canal or None) and canal[:16])
        db.add(p)
        db.flush()
        if anexo and not _guardar_ref(p, 1, base64.b64decode(anexo["base64"]), anexo["mime"]):
            db.rollback()
            return "⚠️ Não consegui guardar o arquivo enviado no servidor."
        db.commit()
    na_frente = db.query(RenderPedido).filter(RenderPedido.status.in_(ESTADOS_ABERTOS), RenderPedido.id < p.id).count()
    fila = f" ({na_frente} na frente)" if na_frente else ""
    return f"🎨 Pedido `#{p.id}` ({workflow}) na fila{fila}."


def _dancar(db: Session, conta: Conta, canal: Optional[str], conteudo: bytes, mime: str, texto: str,
            foto_id: Optional[int] = None, modelo_da_foto: Optional[str] = None) -> str:
    if not conta.admin:
        return "🔒 A sessão de edição do ComfyUI é só do Arquiteto, por enquanto."
    from canais import midia as _midia
    video = _midia.validar({"base64": base64.b64encode(conteudo or b"").decode("ascii"),
                            "mime": (mime or "").split(";")[0].strip()})
    if not video or video["tipo"] != "video":
        return ("💃 O vídeo de referência precisa ser .mp4 de até "
                f"{_midia.VIDEO_MAX // 1048576} MB. Vídeos .mov (iPhone) precisam ser convertidos para .mp4 antes.")
    texto = re.sub(r"\s+", " ", texto or "").strip()
    duracao, m = None, _DURACAO.match(texto)
    if m:
        duracao, texto = max(1, min(DANCA_MAX_S, int(m.group(1)))), texto[m.end():].strip()
    if _tem_termo_de_menor(texto):
        return "🚫 Não faço isso: o pedido tem termos que sugerem menor de idade."
    modelo = _selecionado(conta)
    usou = escolhida = None
    if foto_id:                                       # a foto de quem dança, só para este pedido
        escolhida = db.get(RenderPedido, foto_id)
        if not (escolhida and escolhida.conta_id == conta.id and escolhida.status == "pronto"
                and (escolhida.tipo or "imagem") == "imagem" and caminho(escolhida)):
            return "🖼️ Não achei essa foto (ou o arquivo dela já saiu do servidor). Escolha outra."
    elif modelo_da_foto:
        escolhida = base_da_modelo(db, conta, modelo_da_foto, virar_base=False)
        if not escolhida:
            return "🖼️ Não consegui pegar a foto dessa modelo no Solo Models. Escolha outra foto."
    if escolhida:
        modelo = escolhida.modelo_id or None
    elif not _ha_base_ou_foto_a_caminho(db, conta, modelo):
        usou = base_da_modelo(db, conta, modelo)
        if not usou:
            return ("🖼️ Não há foto da modelo para dançar. Gere uma com `/promptmodelo` (com `/autorender` ligado), "
                    "mande uma foto com a legenda `/base` ou escolha uma modelo no Solo Models.")
    segundos = _duracao_mp4(conteudo)
    total = min(DANCA_MAX_S, max(1, round(segundos))) if segundos else None
    if duracao and total:
        total = min(total, duracao)
    workflow, tipo = EDICOES["danca"]
    p = RenderPedido(conta_id=conta.id, workflow=workflow, comando="danca", tipo=tipo, prompt_solo_id="",
                     usuario_solo_id="", titulo=(texto or "dancinha")[:120], positivo=texto[:_CAMPOS_HISTORIA],
                     duracao=duracao, video_total=total or duracao, canal=(canal or None) and canal[:16], modelo_id=modelo,
                     base_id=escolhida.id if escolhida else None, seguinte=AVULSO if escolhida else None)
    db.add(p)
    db.flush()
    if not _guardar_ref(p, 1, base64.b64decode(video["base64"]), "video/mp4"):
        db.rollback()
        return "⚠️ Não consegui guardar o vídeo de referência no servidor."
    db.commit()
    na_frente = db.query(RenderPedido).filter(RenderPedido.status.in_(ESTADOS_ABERTOS), RenderPedido.id < p.id).count()
    fila = f" ({na_frente} na frente)" if na_frente else ""
    if usou:
        fila += f" — sem foto base, usei a {usou.titulo}"
    tempo = f" de até {total or duracao} s" if (total or duracao) else ""
    return f"💃 Dancinha `#{p.id}`{tempo} na fila{fila}: o vídeo chega aqui quando o ComfyUI terminar."


# ── Dançar com o Wan Animate 2 (danca2): só na nuvem, e o fundo vem do texto ─────────────────────────
# O Animate 2 lê o vídeo de referência direto (sem esqueleto de pose) e NÃO copia o fundo da foto: o cenário sai do texto,
# no formato "Character Description: ...\nBackground description: ...". A IA escreve as duas linhas vendo a foto.
INSTRUCAO_DANCA2 = """You write the text prompt for Wan Animate 2, a model that makes the person of a reference photo
perform the motion of a driving video. The background of the result comes ONLY from your text, not from the photo.
You receive the reference photo and, sometimes, a scene requested by the user (in Portuguese).

Answer with EXACTLY two lines, in English, and nothing else:
Character Description: <how the person in the photo looks>
Background description: <the scene behind the person>

Rules:
- Line 1: only the LOOKS of the person in the photo: gender, adult age range, skin tone, hair (color, length, style),
  build, outfit (pieces, colors, fabric), shoes and accessories. No name, no motion, no pose, no camera words.
- Line 2: the place and the light, in one or two sentences. If the user asked for a scene, translate it faithfully and
  complete it with coherent light and depth. If there is no request, describe the place that is visible in the photo.
- No motion and no camera movement in either line. No markdown, no quotes, no extra lines.
- If the person in the photo looks under 18, or the photo or the request shows or names a real, famous or otherwise
  identifiable public person, answer with a single line: RECUSA: <short reason in Portuguese>"""
_DANCA2_FORMATO = re.compile(r"^\s*Character\s+Description\s*:\s*(\S.*?)\s*\n+\s*Background\s+description\s*:\s*(\S.*?)\s*$",
                             re.I | re.S)


def texto_do_animate2(texto: str) -> Optional[str]:
    """As duas linhas no formato que o Animate 2 espera, ou None se o texto não está nesse formato."""
    m = _DANCA2_FORMATO.match(texto or "")
    if not m:
        return None
    personagem, fundo = (re.sub(r"\s+", " ", parte).strip() for parte in m.groups())
    return f"Character Description: {personagem}\nBackground description: {fundo}"


def criar_texto_danca2(foto: bytes, mime: str, cenario: str = "", espera: float = 45) -> Tuple[Optional[str], Optional[str]]:
    """(texto estruturado, recusa). A mesma IA do /continuar descreve a pessoa da foto e monta o cenário: o pedido pelo
    usuário ou, sem pedido, o da própria foto. Texto None e recusa None = a IA não respondeu direito."""
    pedido = ("USER SCENE (Portuguese): " + cenario) if cenario else "USER SCENE: none — describe the place visible in the photo"
    try:
        from nucleo import grok
        saida = grok.gerar(INSTRUCAO_DANCA2, pedido, max_tokens=500, temperatura=.3, timeout=espera,
                           imagens=[(mime or "image/jpeg", base64.b64encode(foto).decode("ascii"))])
    except Exception:  # noqa: BLE001
        log.exception("Falha ao escrever o texto do Dançar com Animate 2")
        saida = None
    saida = re.sub(r"^```[a-z]*\s*|\s*```$", "", (saida or "").strip()).strip().strip('"“”').strip()
    if saida.upper().startswith("RECUSA"):
        return None, (saida.split(":", 1)[-1].strip() or "a foto ou o pedido não pode ser usado")
    pronto = texto_do_animate2(saida)
    return (pronto if pronto and len(pronto) <= 2500 else None), None


def dancar2(db: Session, conta: Conta, canal: Optional[str], conteudo: bytes, mime: str, texto: str = "",
            foto_id: Optional[int] = None, modelo: Optional[str] = None) -> str:
    """Vídeo enviado com a legenda /danca2 [8s] [cenário]: a pessoa da foto repete o movimento do vídeo com o Wan
    Animate 2 (workflow `danca2`). Roda SEMPRE na nuvem: com o padrão da conta em "local", ou com "local" no texto, o
    pedido vai para a nuvem do mesmo jeito e a resposta avisa. O texto é o cenário (opcional): a IA monta as duas
    linhas que o modelo espera. Com `foto_id` ou `modelo` (Solo Camarim) a foto vale só para esta dança."""
    pedido, texto = separar_destino(texto)
    avisar = pedido == "local" or (pedido is None and destino_da_conta(conta) == "local")
    with usando_destino("nuvem"):
        resposta = _com_destino(db, conta, "nuvem", _dancar2(db, conta, canal, conteudo, mime, texto, foto_id, modelo))
    return resposta + (f"\n☁️ {SO_NUVEM_AVISO}" if avisar and "na fila" in resposta else "")


def _dancar2(db: Session, conta: Conta, canal: Optional[str], conteudo: bytes, mime: str, texto: str,
             foto_id: Optional[int] = None, modelo_da_foto: Optional[str] = None) -> str:
    if not conta.admin:
        return "🔒 A sessão de edição do ComfyUI é só do Arquiteto, por enquanto."
    from canais import midia as _midia
    video = _midia.validar({"base64": base64.b64encode(conteudo or b"").decode("ascii"),
                            "mime": (mime or "").split(";")[0].strip()})
    if not video or video["tipo"] != "video":
        return ("💃 O vídeo de referência precisa ser .mp4 de até "
                f"{_midia.VIDEO_MAX // 1048576} MB. Vídeos .mov (iPhone) precisam ser convertidos para .mp4 antes.")
    texto = (texto or "").strip()
    duracao, m = None, _DURACAO.match(texto)
    if m:
        duracao, texto = max(1, min(DANCA_MAX_S, int(m.group(1)))), texto[m.end():].strip()
    cru = texto.startswith("!")                      # "!" = o texto já vem pronto, em inglês, nas duas linhas
    cenario = texto[1:].strip() if cru else re.sub(r"\s+", " ", texto).strip()
    if _tem_termo_de_menor(cenario):
        return "🚫 Não faço isso: o pedido tem termos que sugerem menor de idade."
    # A foto é escolhida agora (e não quando o agente pega o pedido): é dela que sai a descrição da pessoa.
    modelo = _selecionado(conta)
    usou = escolhida = None
    if foto_id:
        escolhida = db.get(RenderPedido, foto_id)
        if not (escolhida and escolhida.conta_id == conta.id and escolhida.status == "pronto"
                and (escolhida.tipo or "imagem") == "imagem" and caminho(escolhida)):
            return "🖼️ Não achei essa foto (ou o arquivo dela já saiu do servidor). Escolha outra."
    elif modelo_da_foto:
        escolhida = base_da_modelo(db, conta, modelo_da_foto, virar_base=False)
        if not escolhida:
            return "🖼️ Não consegui pegar a foto dessa modelo no Solo Models. Escolha outra foto."
    foto = escolhida or base_atual(db, conta, modelo)
    if not foto and _ha_base_ou_foto_a_caminho(db, conta, modelo):
        return "🖼️ A foto base ainda está sendo gerada. Espere ela ficar pronta e mande o vídeo de novo com `/danca2`."
    if not foto:
        foto = usou = base_da_modelo(db, conta, modelo)
    alvo = caminho(foto) if foto else None
    if not alvo:
        return ("🖼️ Não há foto de quem vai dançar. Gere uma com `/promptmodelo` (com `/autorender` ligado), "
                "mande uma foto com a legenda `/base` ou escolha uma modelo no Solo Models.")
    if cru:
        positivo = texto_do_animate2(cenario)
        if not positivo:
            return ("💃 Com `!` o texto precisa vir pronto, em inglês, em duas linhas: `Character Description: ...` e "
                    "`Background description: ...`. Sem o `!`, escreva só o cenário e a IA monta o resto.")
    else:
        positivo, recusa = criar_texto_danca2(alvo.read_bytes(), _MIME_EXT.get(alvo.suffix.lower(), "image/jpeg"), cenario)
        if recusa:
            return "🚫 Não dá para fazer essa dança: " + recusa
        if not positivo:
            return "⚠️ A IA não conseguiu descrever a foto agora. Tente de novo em instantes."
    if _tem_termo_de_menor(positivo):
        return "🚫 Não faço isso: o pedido tem termos que sugerem menor de idade."
    segundos = _duracao_mp4(conteudo)
    total = min(DANCA_MAX_S, max(1, round(segundos))) if segundos else None
    if duracao and total:
        total = min(total, duracao)
    workflow, tipo = EDICOES["danca2"]
    p = RenderPedido(conta_id=conta.id, workflow=workflow, comando="danca2", tipo=tipo, prompt_solo_id="",
                     usuario_solo_id="", titulo=(cenario if cenario and not cru else "dancinha (Animate 2)")[:120],
                     positivo=positivo[:_CAMPOS_HISTORIA], duracao=duracao, video_total=total or duracao,
                     canal=(canal or None) and canal[:16], modelo_id=(foto.modelo_id or None) if escolhida else modelo,
                     base_id=foto.id, seguinte=AVULSO if escolhida else None, destino="nuvem")
    db.add(p)
    db.flush()
    if not _guardar_ref(p, 1, base64.b64decode(video["base64"]), "video/mp4"):
        db.rollback()
        return "⚠️ Não consegui guardar o vídeo de referência no servidor."
    db.commit()
    na_frente = db.query(RenderPedido).filter(RenderPedido.status.in_(ESTADOS_ABERTOS), RenderPedido.id < p.id).count()
    fila = f" ({na_frente} na frente)" if na_frente else ""
    if usou:
        fila += f" — sem foto base, usei a {usou.titulo}"
    tempo = f" de até {total or duracao} s" if (total or duracao) else ""
    return f"💃 Dancinha (Animate 2) `#{p.id}`{tempo} na fila{fila}: o vídeo chega aqui quando o ComfyUI terminar."


def _entrar_no_video(db: Session, conta: Conta, canal: str, comando: str, conteudo: bytes, mime: str,
                     texto: str = "") -> str:
    if not conta.admin:
        return "🔒 A sessão de edição do ComfyUI é só do Arquiteto, por enquanto."
    if not ligado(conta):
        return "🎨 Ligue antes a foto automática com `/autorender ligar`."
    from canais import midia as _midia
    foto = _midia.validar({"base64": base64.b64encode(conteudo).decode("ascii"), "mime": mime})
    if not foto or foto["tipo"] != "imagem":
        return "🖼️ A foto da pessoa precisa ser JPG, PNG ou WebP."
    texto = re.sub(r"\s+", " ", texto or "").strip()
    duracao, m = ENTRADA_PADRAO_S, _DURACAO.match(texto)
    if m:
        duracao, texto = int(m.group(1)), texto[m.end():].strip()
        if not config.RENDER_VIDEO_MIN_S <= duracao <= config.RENDER_VIDEO_MAX_S:
            return f"⏱️ A duração vai de {config.RENDER_VIDEO_MIN_S} a {config.RENDER_VIDEO_MAX_S} s."
    if _tem_termo_de_menor(texto):
        return "🚫 Não faço edições que sugiram menor de idade."
    abertos = db.query(RenderPedido).filter(RenderPedido.conta_id == conta.id, RenderPedido.tipo == "video",
                                            RenderPedido.status.in_(ESTADOS_ABERTOS)).count()
    abertos += db.query(RenderPedido).filter(RenderPedido.conta_id == conta.id, RenderPedido.comando == "quadro_pessoa",
                                             RenderPedido.status.in_(ESTADOS_ABERTOS)).count()
    video = video_base_atual(db, conta)
    if abertos or not video:
        return ("🎬 Espere o vídeo atual ficar pronto: a pessoa entra a partir do último quadro dele."
                if abertos else "🎬 Não há vídeo para a pessoa entrar. Gere um com `/animafoto`.")
    quadro = quadro_final(video)
    if not quadro or not quadro.is_file():
        return "🎬 Este vídeo é anterior ao último quadro guardado. Faça um `/continuar` nele antes."
    if _passa_do_limite(_total(video) + duracao):
        return f"🎬 O vídeo ficaria com {_total(video) + duracao} s; o limite é {config.RENDER_VIDEO_TOTAL_MAX_S} s."
    if _pessoas_no_video(db, video) >= MAX_PESSOAS:
        return f"👥 Este vídeo já tem {MAX_PESSOAS} pessoas adicionadas (4 com a modelo), o limite."
    ideia = texto or (ENTRADA_IDEIA if comando == "continuar" else "")
    if not ideia:
        return "🎬 Diga como a pessoa entra: `/estender 8s ele entra pela porta e a abraça por trás` com a foto."
    imagens = [("image/jpeg", base64.b64encode(quadro.read_bytes()).decode("ascii")), (foto["mime"], foto["base64"])]
    try:
        from nucleo import grok
        edicao = grok.gerar(INSTRUCAO_ADDPERSON, "Request (where the person ends up at the end of the entrance): " + ideia,
                            max_tokens=700, temperatura=.3, timeout=45, imagens=imagens)
    except Exception:  # noqa: BLE001
        log.exception("Falha ao escrever o quadro final da entrada")
        edicao = None
    edicao = re.sub(r"^```[a-z]*\s*|\s*```$", "", (edicao or "").strip()).strip().strip('"“”').strip()
    if edicao.upper().startswith("RECUSA"):
        return "🚫 Não dá para pôr essa pessoa: " + edicao.split(":", 1)[-1].strip()
    movimento = traduzir(ideia, "estender")
    if not edicao or len(edicao) > 3000 or not movimento:
        return "⚠️ A IA não conseguiu preparar a entrada agora. Tente de novo em instantes."
    if _tem_termo_de_menor(edicao) or _tem_termo_de_menor(movimento):
        return "🚫 Não faço edições que sugiram menor de idade."
    base = RenderPedido(conta_id=conta.id, workflow="quadro", comando="quadro", tipo="imagem", prompt_solo_id="",
                        usuario_solo_id="", titulo=f"último quadro do vídeo #{video.id}", positivo="", status="pronto",
                        progresso=100, concluido_em=_agora(), modelo_id=video.modelo_id)
    db.add(base)
    db.flush()
    _guardar(base, quadro.read_bytes(), "image/jpeg")
    titulo = ("entra: " + ideia)[:120]
    etapa = RenderPedido(conta_id=conta.id, workflow="adicionar", comando="quadro_pessoa", tipo="imagem",
                         prompt_solo_id="", usuario_solo_id="", titulo=titulo, positivo=edicao, base_id=base.id,
                         canal=(canal or None) and canal[:16], modelo_id=video.modelo_id,
                         seguinte=json.dumps({"positivo": movimento, "duracao": duracao, "titulo": titulo}))
    db.add(etapa)
    db.flush()
    if not base.arquivo or not _guardar_ref(etapa, 1, base64.b64decode(foto["base64"]), foto["mime"]):
        db.rollback()
        return "⚠️ Não consegui guardar as imagens da entrada no servidor."
    db.commit()
    return (f"🚪 Entrada `#{etapa.id}` na fila, em duas etapas: a pessoa no último quadro (~3 min) e o trecho de "
            f"{duracao} s com ela entrando (~{max(4, duracao // 2 + 1)} min). Os avisos chegam aqui.")


# ── /corte: troca de câmera estilo novela ───────────────────────────
# Etapa 1 (`quadro_corte`, workflow "corte_quadro": Qwen-Image 2.1 + LoRA QMA camera angles + Unlocked + Consistency):
# o último quadro do vídeo base por outro ângulo, mesma cena e mesmas pessoas.
# Etapa 2 (`corte`, o workflow de vídeo atual): o trecho animado a partir desse quadro, com a foto da modelo como rosto;
# o agente junta como CORTE (o quadro novo não repete o último do anterior, e não há correção de cor da emenda).
# Quem escolhe a câmera é a IA do /continuar, num menu fixo que o LoRA entende: <qma> {azimute} {elevação} {distância}.
REF_QUADRO_CORTE = 2           # a ref1 é o rosto da modelo; a ref2 é o quadro do ângulo novo (imagem inicial do trecho)
CORTE_AZIMUTES = ("front view", "front-right quarter view", "right side view", "back-right quarter view", "back view",
                  "back-left quarter view", "left side view", "front-left quarter view")
CORTE_ELEVACOES = ("low-angle shot", "eye-level shot", "elevated shot", "high-angle shot")
CORTE_DISTANCIAS = ("close-up", "medium shot", "wide shot")

INSTRUCAO_CORTE = """You are the director of an adult image-to-video sequence (MiniMax). The user asked for a CAMERA CUT:
the next segment shows the SAME scene, the SAME people and the SAME moment from a different camera angle, like a cut in
a TV drama. You receive the story so far, sometimes a short idea from the user (Portuguese) and the LAST FRAME of the
video (attached image; it is the ground truth for who is there, poses, outfit or state of undress, place and light).
Choose the new camera with these exact options (one of each):
- azimuth (where the camera is, relative to the main woman): front view | front-right quarter view | right side view |
  back-right quarter view | back view | back-left quarter view | left side view | front-left quarter view
- elevation: low-angle shot | eye-level shot | elevated shot | high-angle shot
- distance: close-up | medium shot | wide shot
Directing rules: pick an angle clearly different from the current framing (a cut to almost the same shot looks like an
error); prefer close-ups for emotion, faces and kisses, and medium or wide shots when bodies change position; respect
the 180-degree rule: with two people, keep the camera on the same side so they do not swap sides on screen; never add,
remove or replace people; if the user asked for a specific shot, use it.
Then write the English prompt of the next segment (MiniMax), of the given duration, as seen FROM THE NEW CAMERA: the
action continues from the same moment (a natural next action, or the user's idea), present tense, one short paragraph,
same tone and the same level of nudity or explicitness as the story, not softened and not escalated beyond the user's
idea; end with "static camera". Adults only.
Answer ONLY with JSON: {"azimute": "...", "elevacao": "...", "distancia": "...", "video": "...", "titulo": "<3 to 6
Portuguese words naming the shot, e.g. close no rosto dela>"}. If you cannot do it, answer only RECUSA."""


def _uma_das(valor, opcoes, padrao):
    v = re.sub(r"\s+", " ", str(valor or "")).strip().lower()
    return (next((o for o in opcoes if o == v), None) or next((o for o in opcoes if o in v), None)
            or (next((o for o in opcoes if len(v) >= 4 and o.startswith(v)), None)) or padrao)   # "elevated" → "elevated shot"


def criar_corte(itens: list, ideia: str, duracao: int, quadro: bytes, espera: float = 40) -> Optional[dict]:
    """A IA escolhe a câmera nova e escreve o trecho visto dela: {qma, video, titulo}. None se não deu."""
    linhas = ["STORY SO FAR:"]
    for n, (papel, titulo, prompt) in enumerate(itens, 1):
        linhas.append(f"{n}. [{papel}] {prompt}" + (f"  (user's words: {titulo})" if titulo and titulo != prompt else ""))
    linhas.append(f"\nNEXT SEGMENT DURATION: {duracao} seconds")
    linhas.append(f"USER IDEA (Portuguese): {ideia}" if ideia else "USER IDEA: none — choose the best cut yourself")
    linhas.append("LAST FRAME: attached image")
    try:
        from nucleo import grok
        saida = grok.gerar(INSTRUCAO_CORTE, "\n".join(linhas)[:9000], max_tokens=800, temperatura=.5, timeout=espera,
                           imagens=[("image/jpeg", base64.b64encode(quadro).decode("ascii"))])
    except Exception:  # noqa: BLE001
        log.exception("Falha ao criar o corte de câmera")
        return None
    saida = re.sub(r"^```[a-z]*\s*|\s*```$", "", (saida or "").strip()).strip()
    if not saida or saida.upper().startswith("RECUSA"):
        return None
    m = re.search(r"\{.*\}", saida, re.S)
    try:
        dados = json.loads(m.group(0)) if m else {}
    except ValueError:
        return None
    video = re.sub(r"\s+", " ", str(dados.get("video") or "")).strip()
    if not video or len(video) > 2500:
        return None
    qma = "<qma> {} {} {}".format(_uma_das(dados.get("azimute"), CORTE_AZIMUTES, "front-right quarter view"),
                                  _uma_das(dados.get("elevacao"), CORTE_ELEVACOES, "eye-level shot"),
                                  _uma_das(dados.get("distancia"), CORTE_DISTANCIAS, "medium shot"))
    titulo = re.sub(r"\s+", " ", str(dados.get("titulo") or "")).strip()[:60] or "corte de câmera"
    return {"qma": qma, "video": video, "titulo": titulo}


def _cortar(db: Session, conta: Conta, canal: Optional[str], ideia: str, duracao: int) -> str:
    """/corte [8s] [ideia]: a câmera muda de ângulo (mesma cena, mesmas pessoas) e a ação continua dali."""
    if not ligado(conta):
        return "🎨 Ligue antes a foto automática com `/autorender ligar`."
    if ideia and _tem_termo_de_menor(ideia):
        return "🚫 Não faço isso: o pedido tem termos que sugerem menor de idade."
    abertos = db.query(RenderPedido).filter(RenderPedido.conta_id == conta.id,
                                            (RenderPedido.tipo == "video") | RenderPedido.comando.in_(INTERNOS),
                                            RenderPedido.status.in_(ESTADOS_ABERTOS)).count()
    video = video_base_atual(db, conta)
    if abertos or not video:
        return ("🎥 Espere o vídeo atual ficar pronto: o corte parte do último quadro dele."
                if abertos else "🎥 Não há vídeo para cortar. Gere um com `/animafoto ...`.")
    quadro = quadro_final(video)
    if not quadro or not quadro.is_file():
        return "🎥 Este vídeo ainda não tem o último quadro guardado. Faça um `/continuar` ou `/estender` nele antes."
    if _passa_do_limite(_total(video) + duracao):
        return (f"🎥 O vídeo tem {_total(video)} s; com mais {duracao} s passaria do limite de "
                f"{config.RENDER_VIDEO_TOTAL_MAX_S} s.")
    corte = criar_corte(historia(db, conta), ideia, duracao, quadro.read_bytes())
    if not corte:
        return "🎥 Não consegui planejar o corte agora (a IA não respondeu ou recusou). Tente de novo em instantes."
    if _tem_termo_de_menor(corte["video"]):
        return "🚫 O trecho criado tinha termos que sugerem menor de idade; não enviei."
    base = RenderPedido(conta_id=conta.id, workflow="quadro", comando="quadro", tipo="imagem", prompt_solo_id="",
                        usuario_solo_id="", titulo=f"último quadro do vídeo #{video.id}", positivo="", status="pronto",
                        progresso=100, concluido_em=_agora(), modelo_id=video.modelo_id)
    db.add(base)
    db.flush()
    _guardar(base, quadro.read_bytes(), "image/jpeg")
    if not base.arquivo:
        db.rollback()
        return "⚠️ Não consegui guardar o último quadro no servidor."
    titulo = ("corte: " + (ideia or corte["titulo"]))[:120]
    etapa = RenderPedido(conta_id=conta.id, workflow="corte_quadro", comando="quadro_corte", tipo="imagem",
                         prompt_solo_id="", usuario_solo_id="", titulo=titulo, positivo=corte["qma"], base_id=base.id,
                         canal=(canal or None) and canal[:16], modelo_id=video.modelo_id,
                         seguinte=json.dumps({"positivo": corte["video"], "duracao": duracao, "titulo": titulo}))
    db.add(etapa)
    db.flush()
    rosto = rosto_do_video(db, video)       # image 2 do corte_quadro: o rosto da modelo (sem ela, o agente repete o quadro)
    alvo = _rosto_do_envio(db, video) or (caminho(rosto) if rosto else None)
    if alvo:
        _guardar_ref(etapa, 1, alvo.read_bytes(), _MIME_EXT.get(alvo.suffix.lower(), "image/jpeg"))
    db.commit()
    return (f"🎥 Corte `#{etapa.id}` na fila: *{corte['titulo']}* (`{corte['qma']}`). Duas etapas: a câmera nova (~2 min) "
            f"e o trecho de {duracao} s desse ângulo (~{max(3, duracao // 2)} min).\n_{corte['video']}_")


def _corte_seguinte(db: Session, p: RenderPedido) -> Optional[RenderPedido]:
    """Quadro do ângulo novo pronto: põe na fila o trecho animado a partir dele (o vídeo base é escolhido ao reservar)."""
    try:
        dados = json.loads(p.seguinte or "{}")
    except ValueError:
        dados = {}
    alvo = caminho(p)
    if not dados or not alvo:
        return None
    if dados.get("trecho"):               # corte pedido num espaço do editor: o trecho só anima o ângulo novo (rascunho)
        segundos = int(dados.get("duracao") or config.RENDER_VIDEO_PADRAO_S)
        t = RenderPedido(conta_id=p.conta_id, workflow=EDICOES["animafoto"][0], comando=TRECHO, tipo="video",
                         prompt_solo_id="", usuario_solo_id="", titulo=(dados.get("titulo") or "")[:120] or None,
                         positivo=dados.get("positivo") or "", duracao=segundos, video_total=segundos, base_id=p.id,
                         canal=RASCUNHO, destino=_destino(p), seguinte=json.dumps({"de": p.id}))
        db.add(t)
        db.flush()
        p.seguinte = None
        return t
    workflow, tipo = EDICOES["corte"]
    b = RenderPedido(conta_id=p.conta_id, workflow=workflow, comando="corte", tipo=tipo, prompt_solo_id="",
                     usuario_solo_id="", titulo=(dados.get("titulo") or "")[:120] or None,
                     positivo=dados.get("positivo") or "", duracao=int(dados.get("duracao") or config.RENDER_VIDEO_PADRAO_S),
                     canal=p.canal, destino=_destino(p))            # a 2ª etapa roda onde a 1ª rodou
    db.add(b)
    db.flush()
    _guardar_ref(b, REF_QUADRO_CORTE, alvo.read_bytes(), _MIME_EXT.get(alvo.suffix.lower(), "image/jpeg"))
    p.seguinte = None
    return b


# ── /fotoedit e /animafoto ──────────────────────────────────────────
INSTRUCAO_EDICAO = """You convert a short photo-editing request, written in Portuguese, into one English instruction for an
image-editing model (Qwen Image Edit). The model receives the current photo and your instruction.
Rules: keep exactly the same content and the same level of nudity or explicitness the user asked for; do not add,
soften, censor or embellish anything; keep it short and direct (one to three sentences, imperative, e.g. "Make her sit
on the kitchen counter, ..."); say what changes and, when useful, "keep everything else the same". Never name an
accessory or object the user did not ask for (naming it, even to keep it, makes the editor add it). Adults only.
Answer only with the instruction, no quotes, no comments."""

INSTRUCAO_VIDEO = """You convert a short animation request, written in Portuguese, into one English prompt for an
image-to-video model (MiniMax). The video starts from the current photo.
Rules: keep exactly the same content and the same level of nudity or explicitness the user asked for; do not add,
soften, censor or embellish anything; describe the motion of the woman (and of anyone else in the scene) in order,
in the present tense, in one short paragraph; if the user says the camera does not move, write "static camera".
Adults only. Answer only with the prompt, no quotes, no comments."""

_DURACAO = re.compile(r"^\s*(\d{1,2})\s*(?:s|seg|segs|segundos?)\b[\s,:;\-–]*", re.I)


def traduzir(texto: str, comando: str, espera: float = 20) -> Optional[str]:
    """A instrução em inglês, ou None (aí vai o texto como veio)."""
    try:
        from nucleo import grok
        saida = grok.gerar(INSTRUCAO_VIDEO if comando == "animafoto" else INSTRUCAO_EDICAO, texto[:1500],
                           max_tokens=600, temperatura=.2, timeout=espera)
    except Exception:  # noqa: BLE001
        log.exception("Falha ao converter a instrução do /%s", comando)
        return None
    saida = re.sub(r"^```[a-z]*\s*|\s*```$", "", (saida or "").strip()).strip().strip('"“”').strip()
    if not saida or len(saida) > 2000 or saida.upper().startswith("RECUSA"):
        return None
    return saida


INSTRUCAO_ROUPA = """You convert an outfit-change prompt (written in Portuguese, or already in English) into ONE English
instruction for an image-editing model (Qwen Image Edit). The model receives a photo of a woman and must replace her
whole outfit with the new one. The prompt may mention a reference image: ignore it, the model only sees the photo
being edited. You may also receive that PHOTO (the one being edited): use it only to see what she is wearing now.
Write, in this order:
1. "Replace her entire outfit." then describe every garment of the NEW outfit in concrete visual terms: type, exact
   color, fabric and its texture, cut, length, neckline, sleeves, fit, prints, lace or embroidery, closures, legwear,
   shoes and the accessories that are part of it; say how it fits her body in the current pose (folds, stretch,
   shadows following the light);
2. "Remove" + every piece of her CURRENT outfit that is not part of the new one, named one by one when you can see the
   photo (e.g. "remove the white bunny ears headband with the pink bow and the sheer black tights"); without the
   photo write: "Remove every garment and accessory of the previous outfit that is not part of the new one: headbands,
   ears, hats, gloves, legwear, shoes, bags and costume pieces.";
3. name ONLY the personal items you actually SEE on her in the photo (glasses, piercings, small earrings, tattoos) and
   say they stay ("Keep her round glasses and her nose piercing"); never mention an item she does not have, because
   naming it makes the editor add it; without the photo write only "Keep any personal accessories she already has;
   do not add new ones."; if she wears glasses: "soft natural reflections on the lenses, no bright glare over the
   eyes";
4. "Keep her face, identity, expression, eye color, hair, makeup, skin tone, body and proportions, pose, hands, camera
   angle, framing, background, lighting and photo quality exactly the same. Do not add or remove objects or people."
Keep exactly the same level of nudity or explicitness the prompt describes; do not add, soften, censor or embellish
anything. Adults only. At most 220 words. Answer only with the instruction, no quotes, no comments."""

INSTRUCAO_COSPLAY = """You convert a cosplay prompt (written in Portuguese, or already in English) into ONE English
instruction for an image-editing model (Qwen Image Edit). The model receives a photo of a woman and must turn her into
the cosplay the prompt describes. The prompt may mention a reference image: ignore it, the model only sees the photo
being edited. You may also receive that PHOTO: use it only to see what she is wearing now.
Change ONLY what the prompt describes (it can be: costume, accessories, weapons and props, creature parts such as
wings, horns, tail, ears or claws, wig shape and/or color, contact lenses, character makeup, face or body paint,
pose, expression, scene). Write, in this order:
1. "Turn her into this cosplay." then each described item in concrete visual terms: shape, size compared to her body,
   material, color, shine, and where it attaches (wings from the back, horns from the forehead, tail from the base of
   the spine) or how she holds it;
2. if the costume changes: "Remove" + every piece of her current outfit that is not part of the cosplay, named one by
   one when you can see the photo; then name ONLY the personal items you SEE on her (glasses, piercings, tattoos) as
   kept, unless the cosplay brings its own; never mention an item she does not have (naming it makes the editor add
   it); without the photo: "Keep any personal accessories she already has; do not add new ones.";
3. "Keep her face, identity, skin tone, body and proportions, camera angle and framing exactly the same" plus every
   item the prompt says to keep (hair, eye color, makeup, pose, expression, background and lighting) when it does not
   change them. Do not add or remove people.
Real cosplay, photographed: real fabric, armor, wig fibers, lenses, prosthetics and props, never drawing, anime or 3D
render. Keep the same level of nudity or explicitness the prompt describes. Adults only. At most 260 words. Answer only
with the instruction, no quotes, no comments."""

INSTRUCAO_CENA = """You convert a realistic scene prompt (written in Portuguese, or already in English) into ONE English
instruction for an image-editing model (Qwen Image Edit). The model receives a photo of a woman and must recreate HER
in the NEW scene the prompt describes. The prompt was written for another generator: ignore what is about video,
movement, "spicy mode" or a reference image. You may also receive the PHOTO being edited: use it only to see what she
is wearing now and what must go.
Write, in this order:
1. "Recreate the woman from image 1 in a new photo. Images 2 and 3 show the same woman: use them only as reference
   for her face and identity." then the new scene in concrete visual terms: the place and background,
   the light, the camera (front smartphone camera selfie look, vertical 9:16, framed from the head to the thighs,
   camera slightly above chest level), her gesture and posture, her expression, and her NEW outfit piece by piece
   (fabric, color, cut, fit);
2. "Her previous outfit, accessories and background are completely replaced." Name as kept ONLY the personal items you
   SEE on her (glasses, piercings, tattoos); never mention an item she does not have, because naming it makes the editor
   add it;
3. "Keep her face, identity, eye color and eye shape, skin tone, hair color and hairstyle, body and proportions exactly
   the same." Keep every other fixed rule of the prompt that is about the image (natural skin texture, no studio
   light, no plastic look, legs not crossed).
Keep exactly the same level of nudity or explicitness the prompt describes; do not add, soften, censor or embellish
anything. Adults only. At most 260 words. Answer only with the instruction, no quotes, no comments."""

# /prompt no workflow prompt_hq: a foto de referência da modelo é a ÚNICA imagem (image 1).
ABERTURA_PROMPT_HQ = ("Image 1 is the only reference: create a completely new photo of this same single woman, with her "
                      "face, identity and body from image 1.")
UMA_MULHER_SO = "She appears only once in the photo; never duplicate her."
MANTER_PROMPT_HQ = ("Her previous outfit, accessories and background are completely replaced. Keep her face, identity, "
                    "eye color and eye shape, skin tone, hair color and hairstyle, body and proportions exactly the same.")

INSTRUCAO_PROMPT_HQ = f"""You convert a realistic scene prompt (written in Portuguese, or already in English) into ONE
English instruction for an image-editing model (Qwen Image Edit). The model receives ONE photo of a woman (image 1),
the only reference, and must create a NEW photo of HER in the new pose and situation the prompt describes. The prompt
was written for another generator: ignore what is about video, movement, "spicy mode" or a reference image. You may
also receive that PHOTO: use it only to see who she is and what she is wearing now.
Write, in this order:
1. "{ABERTURA_PROMPT_HQ}" then the new scene in concrete visual terms: the place and background, the light, the camera
   (front smartphone camera selfie look, vertical 9:16, framed from the head to the thighs, camera slightly above
   chest level, unless the prompt asks for another framing), her pose described concretely (body position, where each
   hand and each leg is), her expression, and her NEW outfit piece by piece (fabric, color, cut, fit);
2. "{UMA_MULHER_SO}" If the prompt brings other people, describe each one so they look clearly different from her;
3. "Her previous outfit, accessories and background are completely replaced." Name as kept ONLY the personal items you
   SEE on her (glasses, piercings, tattoos); never mention an item she does not have, because naming it makes the editor
   add it;
4. "Keep her face, identity, eye color and eye shape, skin tone, hair color and hairstyle, body and proportions exactly
   the same." Keep every other fixed rule of the prompt that is about the image (natural skin texture, no studio
   light, no plastic look, legs not crossed).
Keep exactly the same level of nudity or explicitness the prompt describes; do not add, soften, censor or embellish
anything. Adults only. At most 260 words. Answer only with the instruction, no quotes, no comments."""


def cena_sem_ia(texto: str) -> str:
    """O /prompt sem a instrução da IA (ela recusou ou não respondeu): a cena vai como veio, entre a abertura e as
    regras fixas do prompt_hq. Melhor que mandar o texto cru, que não diz ao modelo quem é a image 1."""
    return f"{ABERTURA_PROMPT_HQ} New scene: {(texto or '').strip()} {UMA_MULHER_SO} {MANTER_PROMPT_HQ}"


# A IA que escreve a instrução às vezes recusa em inglês ("I cannot fulfill this request...") em vez de responder
# RECUSA: em #377, #381 e #393 essa recusa foi como prompt para o ComfyUI e saíram três mulheres iguais.
_RECUSA_DA_IA = re.compile(
    r"^\s*(?:recusa\b|i\s*(?:cannot|can\s*not|can'?t|am\s+unable|'?m\s+unable|am\s+not\s+able|'?m\s+not\s+able|"
    r"won'?t|will\s+not|must\s+decline|apologi[sz]e)|i'?m\s+sorry|i\s+am\s+sorry|sorry\b|as\s+an\s+ai\b|"
    r"unfortunately\b|não\s+posso|nao\s+posso|desculp|lamento)"
    r"|i\s+(?:cannot|can'?t)\s+(?:fulfill|help|assist|create|generate|produce|provide)"
    r"|(?:safety|content)\s+(?:guidelines|policy|policies)|harmless\s+ai", re.I)


def parece_recusa(texto: Optional[str]) -> bool:
    """A resposta da IA é uma recusa (e não a instrução pedida)?"""
    return bool(texto and _RECUSA_DA_IA.search(texto[:400]))


def falta_referencia(db: Session, conta: Optional[Conta], categoria: str) -> Optional[str]:
    """O /prompt com a foto automática põe a modelo da foto de referência numa pose ou situação nova: sem referência
    (a foto base, uma foto a caminho ou a modelo selecionada no Solo Models), pede a foto em vez de gerar. None = ok."""
    if categoria != "realismo" or not conta or not ligado(conta):
        return None
    modelo = _selecionado(conta)
    if modelo or base_atual(db, conta, modelo) or _ha_base_ou_foto_a_caminho(db, conta, modelo):
        return None
    return ("📸 O /prompt coloca a modelo da foto de referência numa pose ou situação nova, então ele precisa dessa "
            "foto. Escolha uma modelo no Solo Models ou mande a foto dela com a legenda `/base` e peça o /prompt de novo.")


def _sem_tag_de_video(texto: str) -> str:
    """Tira do /prompt a tag final do Grok (movimento e Spicy mode): ela não faz sentido numa foto."""
    try:
        from nucleo import prompts_bella
        for tag in (prompts_bella.TAG_FINAL, prompts_bella.TAG_SUAVE):
            texto = texto.replace(tag, "")
    except Exception:  # noqa: BLE001
        pass
    return re.sub(r"\s*Ela (?:se exibe|fica) sem falar nada.*$", "", texto or "", flags=re.S).strip()


NEGATIVO_ROUPA = ("blurry, lowres, deformed hands, extra fingers, plastic skin, watermark, text, glowing eyes, "
                  "glare on glasses, leftover accessories from the previous outfit, mixed outfits")

_MIME_EXT = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp"}


def traduzir_roupa(texto: str, foto: Optional[bytes] = None, mime: Optional[str] = None,
                   espera: float = 40, instrucao: Optional[str] = None) -> Optional[str]:
    """O /promptroupa como instrução de edição em inglês, vendo a foto base quando houver (para nomear o que sai).
    Se a chamada com imagem falhar, tenta só com o texto. None se não deu (aí vai o texto como veio)."""
    tentativas = [[(mime or "image/jpeg", base64.b64encode(foto).decode("ascii"))], None] if foto else [None]
    for imagens in tentativas:
        entrada = ("PHOTO BEING EDITED: attached image\n" if imagens else "") + "PROMPT:\n" + (texto or "")[:6000]
        try:
            from nucleo import grok
            saida = grok.gerar(instrucao or INSTRUCAO_ROUPA, entrada, max_tokens=800, temperatura=.2, timeout=espera, imagens=imagens)
        except Exception:  # noqa: BLE001
            log.exception("Falha ao converter o /promptroupa para a edição")
            saida = None
        saida = re.sub(r"^```[a-z]*\s*|\s*```$", "", (saida or "").strip()).strip().strip('"“”').strip()
        if saida and len(saida) <= 3000 and not parece_recusa(saida):
            return saida
        if saida and parece_recusa(saida):
            log.warning("A IA recusou escrever a instrução de edição%s: %s", " com a foto" if imagens else "", saida[:120])
        if imagens:
            log.info("A instrução do /promptroupa com a foto base não saiu; tento só com o texto")
    return None


def _ha_base_ou_foto_a_caminho(db: Session, conta: Conta, modelo=_SELECIONADA) -> bool:
    if base_atual(db, conta, modelo):
        return True
    return db.query(RenderPedido).filter(RenderPedido.conta_id == conta.id, RenderPedido.status.in_(ESTADOS_ABERTOS),
                                         or_(RenderPedido.tipo.is_(None), RenderPedido.tipo != "video"), _FORA_DO_LIVRE).count() > 0


_TUDO = re.compile(r"^(?:tudo|toda|todas|a roupa toda|toda a roupa|completo|completa)$", re.I)


def remover_roupa(alvo: str) -> str:
    """O pedido do /removeroupa como instrução de edição em português (o /fotoedit converte para o inglês)."""
    alvo = re.sub(r"\s+", " ", alvo).strip(" .")
    if _TUDO.match(_sem_acento(alvo)):
        tirar = ("Remova toda a roupa dela, peça por peça, inclusive calçados e meias; ela fica totalmente nua. "
                 "Acessórios pessoais que ela já tiver continuam; não adicione nenhum acessório ou objeto novo.")
    else:
        tirar = (f"Remova somente: {alvo}. Todas as outras peças continuam exatamente como estão; "
                 "a pele que ficar à mostra é natural e coerente com o corpo dela.")
    return (tirar + " Mantenha o mesmo rosto, expressão, cabelo, corpo e proporções, pose, mãos, ângulo da câmera, "
            "enquadramento, cenário e iluminação.")


def _com_destino(db: Session, conta: Conta, destino: Optional[str], resposta: str) -> str:
    """A resposta de um pedido que entrou na fila, dizendo onde ele vai rodar quando é na nuvem."""
    if "na fila" not in resposta:
        return resposta
    if (destino or destino_da_conta(conta)) == "nuvem":
        resposta = "☁️ " + resposta.replace("quando o ComfyUI terminar", "quando a GPU da nuvem terminar")
    # O PC e a nuvem rodam ao mesmo tempo. Só há espera quando este pedido parte do resultado de um que está no outro.
    m = re.search(r"`#(\d+)`", resposta)
    p = db.get(RenderPedido, int(m.group(1))) if m else None
    dono = espera_por(db, p) if (p and p.conta_id == conta.id) else None
    if dono:
        if _destino(p) == "nuvem":
            resposta += (f"\n⏳ Ele parte do resultado do pedido `#{dono}`, que está na fila do PC: espera aquele terminar. "
                         f"Com o PC desligado, mande-o para a nuvem com `/render nuvem {dono}` ou cancele com "
                         f"`/render cancelar {dono}`.")
        else:
            resposta += f"\n⏳ Ele parte do resultado do pedido `#{dono}`, que está na fila da nuvem: espera aquele terminar."
    return resposta


def pedir(db: Session, conta: Conta, canal: Optional[str], comando: str, texto: str) -> str:
    """/fotoedit <instrução> · /animafoto [8s] <instrução> · /estender [8s] <instrução>. Põe na fila e responde na hora.
    A 1ª palavra pode dizer onde roda: `/continuar nuvem`, `/animafoto local 8s ...` (sem ela, vale o /destino)."""
    destino, texto = separar_destino(texto)
    with usando_destino(destino):
        resposta = _pedir(db, conta, canal, comando, texto)
        if getattr(resposta, "opcoes", None):    # a pergunta das partes do /continuar: os botões seguem com o texto
            return resposta
        return _com_destino(db, conta, destino, resposta)


def _pedir(db: Session, conta: Conta, canal: Optional[str], comando: str, texto: str) -> str:
    if comando not in EDICOES:
        return "Comando desconhecido."
    if not conta.admin:
        return "🔒 A sessão de edição do ComfyUI é só do Arquiteto, por enquanto."
    if comando == "danca":
        return ("💃 Mande o vídeo de referência (.mp4) com a legenda `/danca`: a modelo da foto base repete o movimento. "
                "`/danca nuvem` roda na GPU da nuvem; `/danca 8s` limita a duração.")
    texto = (texto or "").strip()
    duracao = None
    if comando in ("animafoto",) + CONTINUACOES:
        m = _DURACAO.match(texto)
        duracao = config.RENDER_VIDEO_PADRAO_S
        if m:
            duracao = max(config.RENDER_VIDEO_MIN_S, min(config.RENDER_VIDEO_MAX_S, int(m.group(1))))
            texto = texto[m.end():].strip()
    if comando == "continuar":
        return _continuar(db, conta, canal, texto, duracao)
    if comando == "corte":
        return _cortar(db, conta, canal, texto, duracao)
    rotulo = None
    if comando == "removeroupa":
        if not texto:
            return "Diga o que tirar: `/removeroupa tudo` ou `/removeroupa calcinha` (pode ser mais de uma peça)."
        rotulo = "sem roupa" if _TUDO.match(_sem_acento(texto.strip(" ."))) else f"sem {texto.strip(' .')}"
        texto = remover_roupa(texto)
    if not texto:
        return {"fotoedit": "Diga o que mudar: `/fotoedit sentada no balcão`.",
                "animafoto": "Diga o que acontece: `/animafoto ela vira de costas, a câmera não se move` (6 s; `/animafoto 8s ...` para mais).",
                "estender": "Diga o que acontece depois: `/estender ela olha por cima do ombro` (6 s; `/estender 8s ...` para mais).",
                }[comando]
    cru = texto.startswith("!")
    original = texto[1:].strip() if cru else texto
    if _tem_termo_de_menor(original):
        return "🚫 Não faço isso: o pedido tem termos que sugerem menor de idade."
    if comando == "estender":
        video = video_base_atual(db, conta)
        a_caminho = _video_a_caminho(db, conta)
        if not video and not a_caminho:
            return "🎬 Não há vídeo para estender. Gere um com `/animafoto ...` ou mande um vídeo com a legenda `/base`."
        if video and not a_caminho and _passa_do_limite(_total(video) + duracao):
            return (f"🎬 O vídeo tem {_total(video)} s; com mais {duracao} s passaria do limite de "
                    f"{config.RENDER_VIDEO_TOTAL_MAX_S} s. Comece outro com `/animafoto ...`.")
        if CONTINUIDADE_FIXA and video:
            continuidade.preparar(db, conta, video)          # a ficha entra no positivo quando o agente pega o trecho
    modelo = _selecionado(conta) if comando not in CONTINUACOES else None
    usou = None
    if comando not in CONTINUACOES and not _ha_base_ou_foto_a_caminho(db, conta, modelo):
        usou = base_da_modelo(db, conta, modelo)
        if not usou:
            return ("🖼️ Não há foto base. Gere uma com `/promptmodelo` (com `/autorender` ligado), "
                    "mande uma foto com a legenda `/base` ou escolha uma modelo no Solo Models.")
    instrucao = original if cru else (traduzir(original, "animafoto" if comando == "estender" else comando) or original)
    if _tem_termo_de_menor(instrucao):
        return "🚫 Não faço isso: o pedido tem termos que sugerem menor de idade."
    workflow, tipo = EDICOES[comando]
    p = RenderPedido(conta_id=conta.id, workflow=workflow, comando=comando, tipo=tipo, prompt_solo_id="",
                     usuario_solo_id="", titulo=(rotulo or original)[:120], positivo=instrucao, duracao=duracao,
                     video_total=duracao if comando == "animafoto" else None, canal=(canal or None) and canal[:16],
                     modelo_id=modelo)
    db.add(p)
    db.commit()
    na_frente = db.query(RenderPedido).filter(RenderPedido.status.in_(ESTADOS_ABERTOS), RenderPedido.id < p.id).count()
    fila = f" ({na_frente} na frente)" if na_frente else ""
    if usou:
        fila += f" — sem foto base, usei a {usou.titulo}"
    if comando == "removeroupa":
        return f"🩱 Edição `#{p.id}` na fila{fila}: a foto chega aqui quando o ComfyUI terminar."
    if comando == "fotoedit":
        return f"✏️ Edição `#{p.id}` na fila{fila}: a foto chega aqui quando o ComfyUI terminar."
    if comando == "estender":
        return f"⏩ Extensão `#{p.id}` de +{duracao} s na fila{fila}: o vídeo inteiro chega aqui quando o ComfyUI terminar."
    return f"🎬 Vídeo `#{p.id}` de {duracao} s na fila{fila}: chega aqui quando o ComfyUI terminar."


def _video_a_caminho(db: Session, conta: Conta) -> bool:
    return db.query(RenderPedido).filter(RenderPedido.conta_id == conta.id, RenderPedido.status.in_(ESTADOS_ABERTOS),
                                         RenderPedido.tipo == "video", _FORA_DO_LIVRE).count() > 0


# ── /continuar: a IA escreve a continuação pela história do vídeo ────
INSTRUCAO_CONTINUAR = """You write the next segment of an adult image-to-video sequence (MiniMax). The new segment
starts exactly on the last frame of the video made so far. You receive the story so far: the description of the starting
scene and the prompts of each segment already generated, in order. You may also receive a USER IDEA, written in
Portuguese, for what must happen next, and an IMAGE: the LAST FRAME of the video so far.

WHEN THERE IS A USER IDEA, it is MANDATORY and it is the main action of the segment:
- every action, change of position, change of act and camera move the idea asks for must appear in the prompt, in the
  order asked. Never replace it with a continuation of what was happening before; the previous act is only where the
  segment starts, never its main action;
- continuity applies to IDENTITY only: same woman, same man, same outfit and accessories (or the same state of
  undress), same place, same light. The pose, the act and the camera change whenever the idea asks;
- the segment starts in the pose of the last frame and describes the physical, continuous TRANSITION into the new
  position, step by step (who lets go, who turns, where hands and knees go, who moves where) and then the new action.
  One continuous shot, never a hard cut;
- camera: write "static camera" only if the idea asks for no camera move. If the idea asks for one (the camera pulls
  back, a close-up, the camera circles), describe that move and do not write "static camera";
- the image shows only where the segment starts; it never overrides the idea;
- when you receive FULL PLAN and "PART k OF n", the USER IDEA is the step of THIS part: write only this step, starting
  where the previous part ended; the other steps belong to the other parts;
- when you receive MISSING, your previous prompt left those things out: they must be in this one.

WHEN THERE IS NO USER IDEA:
- describe a natural next action, starting from the pose where the last segment ended; do not repeat the previous
  segment;
- continuity first: same woman, same outfit or state of undress, same place, same light and same camera framing;
  keep "static camera" if the previous segments used it;
- the image is the ground truth for the current pose, position, outfit, place, light and framing; if the image and the
  story disagree, the image wins.

ALWAYS: write ONE English prompt, in the present tense, in one short paragraph, sized for the given duration. Keep the
same tone and the same level of nudity or explicitness as the story and the idea; do not soften or censor it, and do
not escalate beyond what the idea asks for. Adults only.
Answer only with the prompt, no quotes, no comments. If you cannot do it, answer only RECUSA."""

_CAMPOS_HISTORIA = 1500


def historia(db: Session, conta: Conta) -> list:
    """A corrente do vídeo base atual, do começo ao fim: [(papel, titulo, prompt)]. Sobe do vídeo base (o escolhido com
    /video <n>, senão o último pronto) pelo base_id até o /animafoto ou vídeo enviado que a começou (com a cena da foto
    base dele); trechos de outras ramificações ficam de fora. No fim entram os trechos ainda na fila que vão continuar
    essa corrente. Com um /animafoto novo ainda na fila, a história é a dele."""
    base = video_base_atual(db, conta)
    novo = (db.query(RenderPedido).filter(RenderPedido.conta_id == conta.id, RenderPedido.comando.in_(INICIOS_DE_VIDEO),
                                         RenderPedido.status.in_(ESTADOS_ABERTOS),
                                         RenderPedido.id > (base.id if base else 0))
            .order_by(RenderPedido.id.desc()).first())
    corrente = []
    if novo:
        corrente = [novo]
    elif base:
        p, passos = base, 0
        while p and p.conta_id == conta.id and p.comando in INICIOS_DE_VIDEO + CONTINUACOES and passos < 500:
            corrente.append(p)
            if p.comando in INICIOS_DE_VIDEO:
                break
            p = db.get(RenderPedido, p.base_id) if p.base_id else None
            passos += 1
        corrente.reverse()
    if not corrente:
        return []
    # trechos na fila depois da ponta: sem base ainda (o agente vai dar o vídeo base atual) ou já encadeados nela
    ids = {c.id for c in corrente}
    for p in (db.query(RenderPedido).filter(RenderPedido.conta_id == conta.id, RenderPedido.comando.in_(CONTINUACOES),
                                           RenderPedido.status.in_(ESTADOS_ABERTOS),
                                           RenderPedido.id > corrente[-1].id)
              .order_by(RenderPedido.id)):
        if p.base_id in ids or (not p.base_id and (novo is None or corrente[-1].id >= novo.id)):
            corrente.append(p)
            ids.add(p.id)
    inicio, itens = corrente[0], []
    if inicio.comando == "video_base":            # vídeo enviado: a descrição da legenda (ou só o último quadro)
        itens.append(("vídeo enviado pelo usuário", "", (inicio.positivo or "").strip()
                      or "a video uploaded by the user, no description: rely on the last frame"))
    elif inicio.comando == "animafoto":
        cena = db.get(RenderPedido, inicio.base_id) if inicio.base_id else base_atual(db, conta)
        if cena and (cena.positivo or "").strip():
            itens.append(("cena inicial (foto)", cena.titulo or "", cena.positivo[:_CAMPOS_HISTORIA]))
    for p in corrente:
        if p.comando == "video_base":
            continue
        itens.append((f"trecho de {p.duracao or '?'} s", p.titulo or "", (p.positivo or "")[:_CAMPOS_HISTORIA]))
    return itens


_TEXTO_MAX = 9000              # o que vai para a IA que escreve a continuação
_TRECHOS_COM_IDEIA = 2         # com ideia, a IA vê a cena e só os últimos trechos: muitos prompts antigos viram molde


def _historia_que_cabe(itens: list, espaco: int, com_ideia: bool) -> list:
    """As linhas da história que cabem em `espaco` caracteres: a cena inicial e os trechos mais recentes. Com ideia do
    usuário entram só os últimos trechos (onde o vídeo está), para a IA não imitar o molde dos prompts antigos. O que
    fica de fora são os trechos do meio, sempre os mais velhos."""
    def linha(n, item):
        papel, titulo, prompt = item
        return f"{n}. [{papel}] {prompt}" + (f"  (user's words: {titulo})" if titulo and titulo != prompt else "")
    numerados = list(enumerate(itens, 1))
    cena = [x for x in numerados[:1] if "trecho" not in x[1][0]]          # a descrição da cena (foto ou vídeo enviado)
    trechos = numerados[len(cena):]
    if com_ideia:
        trechos = trechos[-_TRECHOS_COM_IDEIA:]
    titulo = "STORY SO FAR:" if not com_ideia else "STORY SO FAR (the scene and where the video is now; context only):"
    fixas = [titulo] + [linha(n, i) for n, i in cena]
    livre = espaco - sum(len(x) + 1 for x in fixas) - 60
    escolhidos = []
    for n, item in reversed(trechos):          # do mais recente para trás, enquanto couber
        texto = linha(n, item)
        if len(texto) + 1 > livre and escolhidos:
            break
        texto = texto[:max(200, livre)]
        escolhidos.append(texto)
        livre -= len(texto) + 1
    escolhidos.reverse()
    fora = len(numerados) - len(cena) - len(escolhidos)
    meio = [f"(... {fora} earlier segment{'s' if fora != 1 else ''} omitted ...)"] if fora > 0 else []
    return fixas + meio + escolhidos


def criar_continuacao(itens: list, ideia: str, duracao: int, espera: float = 30, quadro: Optional[bytes] = None,
                      plano: Optional[str] = None, parte: Optional[tuple] = None, falta: Optional[str] = None,
                      fixa: bool = False) -> Optional[str]:
    """O prompt do próximo trecho, escrito pela IA de texto ativa (DeepSeek por padrão), vendo o último quadro quando
    houver. Se a chamada com imagem falhar, tenta só com a história. None se não deu.
    Num /continuar em partes: `plano` é a ideia inteira (contexto), `parte` = (k, n) e `ideia` é só a etapa desta
    parte. `falta`: o que a verificação disse que o prompt anterior deixou de fora.
    `fixa`: a corrente tem ficha de aparência (CONTINUIDADE_FIXA); a IA não descreve a aparência dela."""
    instrucao = INSTRUCAO_CONTINUAR + (continuidade.REGRAS_DO_TEXTO if fixa else "")
    # O fim do texto (duração, plano, ideia, o que faltou) nunca é cortado: num vídeo longo a história sozinha passava do
    # limite e a ideia do usuário, que vinha por último, ficava de fora (os pedidos #396 e #397, de 03/12/2026).
    cauda = [f"\nNEXT SEGMENT DURATION: {duracao} seconds"]
    if plano and parte:
        cauda.append(f"FULL PLAN (Portuguese, context only): {plano}")
        cauda.append(f"THIS IS PART {parte[0]} OF {parte[1]}: write only the step below.")
    cauda.append(f"USER IDEA (Portuguese): {ideia}" if ideia else "USER IDEA: none — choose a natural next action")
    if falta:
        cauda.append(f"MISSING (must include): {falta}")
    if quadro:
        cauda.append("LAST FRAME: attached image")
    if ideia:
        cauda.append("REMINDER: the main action of your prompt is the USER IDEA above. The previous segment is only "
                     "where this one starts: do not continue its action and do not copy its wording.")
    texto = "\n".join(_historia_que_cabe(itens, _TEXTO_MAX - sum(len(c) + 1 for c in cauda), bool(ideia)) + cauda)
    tentativas = [[("image/jpeg", base64.b64encode(quadro).decode("ascii"))], None] if quadro else [None]
    for imagens in tentativas:
        try:
            from nucleo import grok
            saida = grok.gerar(instrucao, texto if imagens else texto.replace("LAST FRAME: attached image", ""),
                               max_tokens=700, temperatura=.6, timeout=espera, imagens=imagens)
        except Exception:  # noqa: BLE001
            log.exception("Falha ao criar a continuação do vídeo")
            saida = None
        saida = re.sub(r"^```[a-z]*\s*|\s*```$", "", (saida or "").strip()).strip().strip('"“”').strip()
        if saida and len(saida) <= 2500 and not saida.upper().startswith("RECUSA"):
            return saida
        if imagens:
            log.info("A continuação com o último quadro não saiu; tento só com a história")
    return None


def _continuar(db: Session, conta: Conta, canal: Optional[str], ideia: str, duracao: int, plano: Optional[dict] = None) -> str:
    """/continuar [8s] [ideia]: a IA escreve o próximo trecho a partir da história e ele entra na fila.
    Com ideia, ela manda (INSTRUCAO_CONTINUAR) e pode sair em até 3 partes encadeadas (nucleo/continuar_partes.py);
    "!" no começo = modo literal: o texto só é traduzido. `plano`: já decidido (a resposta à pergunta das partes)."""
    from nucleo import continuar_partes
    palavra = _sem_acento(ideia.strip().lower())
    if plano is None and palavra in ("confirmar", "confirma", "sim"):
        return continuar_partes.responder(db, conta, "todas")
    if plano is None and palavra in ("1parte", "1 parte", "uma parte", "so 1 parte"):
        return continuar_partes.responder(db, conta, "uma")
    literal = ideia.startswith("!")
    if literal:
        ideia = ideia[1:].strip()
        if not ideia:
            return "Depois do `!` escreva o que acontece: `/continuar !ela se vira e senta na cama`."
    if ideia and _tem_termo_de_menor(ideia):
        return "🚫 Não faço isso: o pedido tem termos que sugerem menor de idade."
    video = video_base_atual(db, conta)
    a_caminho = _video_a_caminho(db, conta)
    if not video and not a_caminho:
        return "🎬 Não há vídeo para continuar. Gere um com `/animafoto ...`."
    if video and not a_caminho and _passa_do_limite(_total(video) + duracao):
        return (f"🎬 O vídeo tem {_total(video)} s; com mais {duracao} s passaria do limite de "
                f"{config.RENDER_VIDEO_TOTAL_MAX_S} s. Comece outro com `/animafoto ...`.")
    itens = historia(db, conta)
    if not itens:
        return "🎬 Não achei a história deste vídeo. Use `/estender <o que acontece>`."
    q = quadro_final(video) if video and not a_caminho else None     # com um trecho ainda na fila, o quadro não é o final
    quadro = q.read_bytes() if q else None
    fixa = bool(CONTINUIDADE_FIXA and video and continuidade.preparar(db, conta, video).get("ficha"))
    if plano is None:
        if literal or not ideia:                 # literal: 1 parte, sem plano; sem ideia: o comportamento de sempre
            plano = continuar_partes.uma_parte(ideia, mudanca=literal)
        else:
            plano = continuar_partes.planejar(ideia, duracao, itens, quadro)
            if any(_tem_termo_de_menor(s["acao"]) for s in plano["segmentos"]):
                return "🚫 Não faço isso: o plano criado tinha termos que sugerem menor de idade."
            # as partes não podem passar do limite do vídeo: as que sobram se juntam na última
            cabem = plano["partes"]
            while cabem > 1 and video and not a_caminho and _passa_do_limite(_total(video) + duracao * cabem):
                cabem -= 1
            plano = continuar_partes.limitar(plano, cabem)
            # no bot cada parte é uma geração: mais de uma, pergunta antes (o Camarim e o editor não perguntam)
            saldo = continuar_partes.saldo_de_geracoes(conta)
            if canal not in ("bella", RASCUNHO) and (plano["partes"] > 1 or (saldo is not None and saldo <= 0)):
                return continuar_partes.perguntar(conta, canal, ideia, duracao, plano, _destino_do_comando.get())
    if fixa:
        return continuar_partes.criar(db, conta, canal, ideia, duracao, plano, itens, quadro, eh_literal=literal, fixa=True)
    return continuar_partes.criar(db, conta, canal, ideia, duracao, plano, itens, quadro, eh_literal=literal)


# ── Linha do tempo do Estúdio (Solo Camarim) ────────────────────────
def corrente_do_video(db: Session, conta: Optional[Conta]) -> list:
    """Os pedidos da corrente do vídeo base atual, do começo ao fim (com id, para a linha do tempo do Estúdio).
    Sobe do vídeo base pelo base_id até o /animafoto ou vídeo enviado que a começou; no fim entram os trechos ainda
    na fila que vão continuar essa corrente. Só leitura: não muda nada."""
    base = video_base_atual(db, conta)
    if not base:
        return []
    corrente, p, passos = [], base, 0
    while p and p.conta_id == conta.id and p.comando in INICIOS_DE_VIDEO + CONTINUACOES and passos < 500:
        corrente.append(p)
        if p.comando in INICIOS_DE_VIDEO:
            break
        p = db.get(RenderPedido, p.base_id) if p.base_id else None
        passos += 1
    corrente.reverse()
    if not corrente:
        return [base]
    ids = {c.id for c in corrente}
    for p in (db.query(RenderPedido).filter(RenderPedido.conta_id == conta.id, RenderPedido.comando.in_(CONTINUACOES),
                                           RenderPedido.status.in_(ESTADOS_ABERTOS),
                                           RenderPedido.id > corrente[-1].id)
              .order_by(RenderPedido.id)):
        if p.base_id in ids or not p.base_id:
            corrente.append(p)
            ids.add(p.id)
    return corrente


# ── Criar (Solo Camarim): geração livre, sem mexer na foto base ─────
# Sem imagem, o prompt gera uma imagem (workflow "modelo"). Com uma imagem, o prompt a edita (workflow "edicao") ou a
# anima (o workflow de vídeo). Cada resultado guarda de qual imagem saiu (base_id), o que forma o "fio" da tela.
_ABERTURAS_LIVRES = (("vista a pessoa", "roupa"), ("recrie a pessoa", "cosplay"), ("use a imagem da nova modelo", "cena"))


def _instrucao_livre(texto: str, foto: Optional[bytes], mime: Optional[str]) -> Tuple[str, Optional[str]]:
    """(instrução em inglês, negativo) para editar uma imagem com um prompt livre. Um prompt dos nossos (/promptroupa,
    /cosplay, /prompt) é reconhecido pelo começo e convertido como no autorender; o resto vai como um /fotoedit."""
    inicio = _sem_acento(texto.lstrip().lower())[:60]
    tipo = next((t for abertura, t in _ABERTURAS_LIVRES if inicio.startswith(abertura)), None)
    if tipo:
        instrucao = {"roupa": INSTRUCAO_ROUPA, "cosplay": INSTRUCAO_COSPLAY, "cena": INSTRUCAO_CENA}[tipo]
        return (traduzir_roupa(_sem_tag_de_video(texto), foto, mime, instrucao=instrucao) or texto), NEGATIVO_ROUPA
    return (traduzir(texto, "fotoedit") or texto), None


def livre_foto(db: Session, conta: Conta, conteudo: bytes, mime: str) -> Tuple[str, Optional[RenderPedido]]:
    """Foto enviada para o Criar: entra na galeria para ser modificada com prompts. Não vira a foto base."""
    if not conta.admin:
        return "🔒 A criação de imagens pelo ComfyUI é só do Arquiteto, por enquanto.", None
    from canais import midia as _midia
    foto = _midia.validar({"base64": base64.b64encode(conteudo).decode("ascii"), "mime": mime})
    if not foto or foto["tipo"] != "imagem":
        return "🖼️ A foto precisa ser JPG, PNG ou WebP.", None
    p = RenderPedido(conta_id=conta.id, workflow="upload", comando="imagem_foto", tipo="imagem", prompt_solo_id="",
                     usuario_solo_id="", titulo="foto enviada", positivo="", status="pronto", progresso=100,
                     concluido_em=_agora(), canal="bella")
    db.add(p)
    db.flush()
    _guardar(p, conteudo, foto["mime"])
    if not p.arquivo:
        db.rollback()
        return "⚠️ Não consegui guardar a foto no servidor.", None
    db.commit()
    limpar_arquivos(db, conta.id)
    return "🖼️ Foto na galeria. Escreva o que mudar nela.", p


def livre_criar(db: Session, conta: Conta, texto: str, origem_id: Optional[int] = None, animar: bool = False,
                duracao: Optional[int] = None, destino: Optional[str] = None) -> Tuple[str, Optional[RenderPedido]]:
    """O prompt da caixa de texto do Criar. Sem origem: gera uma imagem. Com origem: edita a imagem (ou a anima).
    `destino` ("local" | "nuvem"): o seletor "Local / GPU nuvem" do Camarim; vazio, vale o padrão da conta (/destino)."""
    if not conta.admin:
        return "🔒 A criação de imagens pelo ComfyUI é só do Arquiteto, por enquanto.", None
    texto = (texto or "").strip()
    cru = texto.startswith("!")
    original = texto[1:].strip() if cru else texto
    if not original:
        return ("Escreva o que acontece no vídeo." if animar else "Escreva o prompt."), None
    if _tem_termo_de_menor(original):
        return "🚫 Não faço isso: o pedido tem termos que sugerem menor de idade.", None
    origem = None
    if origem_id:
        origem = db.get(RenderPedido, origem_id)
        if not (origem and origem.conta_id == conta.id and origem.status == "pronto" and (origem.tipo or "imagem") == "imagem"
                and origem.comando not in INTERNOS):
            return "🖼️ Não achei essa imagem na sua galeria.", None
        if not caminho(origem):
            return "🖼️ O arquivo dessa imagem já saiu do servidor. Envie a foto de novo para continuar dela.", None
    elif animar:
        return "🎬 Para animar, escolha antes uma imagem.", None
    comum = dict(conta_id=conta.id, prompt_solo_id="", usuario_solo_id="", titulo=original[:120], canal="bella",
                 **({"destino": destino} if destino in DESTINOS else {}))
    if not origem:                                   # prompt de geração de imagem
        positivo, negativo = separar(original)
        if negativo is None and not cru:
            convertido = _versao_comfy(original)
            if convertido:
                positivo, negativo = separar(convertido)
        p = RenderPedido(workflow=WORKFLOWS["modelo"], comando="imagem", tipo="imagem", positivo=positivo, negativo=negativo, **comum)
    elif animar:
        segundos = max(config.RENDER_VIDEO_MIN_S, min(config.RENDER_VIDEO_MAX_S, int(duracao or config.RENDER_VIDEO_PADRAO_S)))
        positivo = original if cru else (traduzir(original, "animafoto") or original)
        p = RenderPedido(workflow=EDICOES["animafoto"][0], comando="imagem_anima", tipo="video", positivo=positivo,
                         duracao=segundos, video_total=segundos, base_id=origem.id, modelo_id=origem.modelo_id, **comum)
    else:
        alvo = caminho(origem)
        positivo, negativo = (original, None) if cru else _instrucao_livre(
            original, alvo.read_bytes(), _MIME_EXT.get(alvo.suffix.lower(), "image/jpeg"))
        p = RenderPedido(workflow=EDICOES["fotoedit"][0], comando="imagem_edit", tipo="imagem", positivo=positivo,
                         negativo=negativo, base_id=origem.id, modelo_id=origem.modelo_id, **comum)
    if _tem_termo_de_menor(p.positivo):
        return "🚫 Não faço isso: o pedido tem termos que sugerem menor de idade.", None
    db.add(p)
    db.commit()
    na_frente = db.query(RenderPedido).filter(RenderPedido.status.in_(ESTADOS_ABERTOS), RenderPedido.id < p.id).count()
    fila = f" ({na_frente} na frente)" if na_frente else ""
    oque = f"Vídeo `#{p.id}` de {p.duracao} s" if animar else f"Imagem `#{p.id}`"
    return f"{'🎬' if animar else '🎨'} {oque} na fila{fila}.", p


def livre_fio(db: Session, conta: Conta, pedido_id: int) -> list:
    """O fio de uma imagem do Criar: sobe até a primeira imagem e desce por tudo o que saiu dela, em ordem."""
    p = db.get(RenderPedido, pedido_id)
    if not p or p.conta_id != conta.id or p.comando in INTERNOS:
        return []
    raiz, passos = p, 0
    while raiz.comando in LIVRES and raiz.base_id and passos < 200:
        pai = db.get(RenderPedido, raiz.base_id)
        if not pai or pai.conta_id != conta.id:
            break
        raiz, passos = pai, passos + 1
    fio, fronteira = {raiz.id: raiz}, [raiz.id]
    while fronteira and len(fio) < 300:
        filhos = (db.query(RenderPedido).filter(RenderPedido.conta_id == conta.id, RenderPedido.comando.in_(LIVRES),
                                               RenderPedido.base_id.in_(fronteira), RenderPedido.status != "cancelado").all())
        fronteira = [f.id for f in filhos if f.id not in fio]
        fio.update({f.id: f for f in filhos})
    return [fio[i] for i in sorted(fio)]
