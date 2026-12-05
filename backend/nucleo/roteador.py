# -*- coding: utf-8 -*-
"""
O ROTEADOR — o cérebro do hub.

Recebe o que chegou de um canal (texto ou toque) e devolve o que dizer.
Não fala com Telegram nem com Evolution: por isso dá para testar tudo sem
rede. Os canais só entregam.

A ordem das decisões é a ordem deste arquivo:

  1. vínculo de canal (/start <token> ou "SOLO 123456") — roda sem conta
  2. sem conta → boas-vindas com o link do painel
  3. comandos do hub (/menu, /sair, /conta, /ajuda, /fin, /rot…)
  4. modo ativo → o texto vai para o sistema
  5. hub → pergunta "para qual sistema?" (ou vai direto, se só houver um)
"""
import json
import logging
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import List, Optional

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

import config
from database import (Atividade, CanalVinculo, CodigoCanal, Conta, MensagemProcessada,
                      Sessao, TentativaCanal, VinculoSistema)
from nucleo import modulos, render

log = logging.getLogger("solobot.roteador")

CANAIS = ("telegram", "whatsapp")
SAUDACOES = {"oi", "ola", "olá", "menu", "inicio", "início", "hey", "bom dia", "boa tarde", "boa noite"}
RE_WHATS = re.compile(r"^\s*solo\s*[-:]?\s*(\d{6})\s*$", re.IGNORECASE)


@dataclass
class Resposta:
    mensagens: List[dict] = field(default_factory=list)   # [{texto, opcoes}]
    curta: Optional[str] = None                            # toast do Telegram

    def diz(self, texto: str, opcoes=None, audio=None, midia=None) -> "Resposta":
        m = {"texto": texto, "opcoes": opcoes or []}
        if getattr(texto,"voz_models",None):
            m["modelo_voz"] = texto.voz_models
        if audio:
            m["audio"] = audio                           # {base64, mime}: voz depois do texto
        if midia:
            m["midia"] = midia                           # {base64, mime, tipo, legenda, spoiler}: já validada
        self.mensagens.append(m)
        return self


# ══════════════════════════════════════════════════════════════════════
# UTILIDADES
# ══════════════════════════════════════════════════════════════════════
def _sem_acento(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", s) if unicodedata.category(c) != "Mn")


def ja_processada(db: Session, canal: str, id_externo: Optional[str]) -> bool:
    if not id_externo:
        return False
    db.add(MensagemProcessada(canal=canal, id_externo=str(id_externo)[:120]))
    try:
        db.commit()
        return False
    except IntegrityError:
        db.rollback()
        return True


def sessao_de(db: Session, canal: str, origem: str) -> Sessao:
    s = db.query(Sessao).filter(Sessao.canal == canal, Sessao.origem == str(origem)).first()
    if not s:
        s = Sessao(canal=canal, origem=str(origem))
        db.add(s)
        db.commit()
    return s


def conta_de(db: Session, canal: str, origem: str) -> Optional[Conta]:
    if canal in ("siri", "bella"):
        # Os canais diretos autenticam suas chaves antes de construir a
        # origem "<canal>:<conta>" em routers/atalho.py e routers/bella.py.
        try:
            c = db.get(Conta, int(str(origem).split(":", 1)[1]))
        except (IndexError, ValueError):
            return None
        return c if c and c.ativo else None
    v = db.query(CanalVinculo).filter(CanalVinculo.canal == canal,
                                      CanalVinculo.origem == str(origem)).first()
    return v.conta if v and v.conta.ativo else None


def _registrar(db: Session, conta: Conta, canal: str, app: Optional[str], tipo: str, resumo: str):
    db.add(Atividade(conta_id=conta.id, canal=canal, app=app, tipo=tipo, resumo=resumo[:120]))
    db.commit()


def _resumo_comando(texto: str) -> str:
    """Só a cabeça do comando. Texto livre vira 'mensagem' — nunca o conteúdo."""
    t = (texto or "").strip()
    if t.startswith("/"):
        return t.split()[0][:40]
    return "mensagem"


def _modo_valido(s: Sessao) -> Optional[str]:
    if not s.modo or not s.modo_em:
        return None
    if datetime.utcnow() - s.modo_em > timedelta(minutes=config.MODO_MINUTOS):
        return None
    return s.modo


def _entrar_modo(db: Session, s: Sessao, app: Optional[str]):
    s.modo = app
    s.modo_em = datetime.utcnow() if app else None
    db.commit()


def _sistemas_da_conta(db: Session, conta: Conta) -> list:
    """Os módulos a que esta conta está ligada, na ordem do registro."""
    ligados = {v.app for v in conta.sistemas}
    return [m for m in modulos.todos() if m.chave in ligados]


# O Models fornece as modelos e o contexto delas: só atende comandos com barra (/catalogo). Frase solta que cita
# "Models" ("convidar ela pro Models") é conversa com a modelo, nunca pedido a ele, e ele nunca vira o modo da conversa.
SEM_TEXTO_LIVRE = {"models"}


def _sistemas_de_texto_livre(db: Session, conta: Conta) -> list:
    return [m for m in _sistemas_da_conta(db, conta) if m.chave not in SEM_TEXTO_LIVRE]


_REACAO = re.compile(r"^\s*(?:k{2,}|(?:ha){2,}h?|(?:he){2,}|(?:hi){2,}|(?:rs)+s?|kkk+[a-z]*|aff+|ui+|hum+|hmm+|oxe|eita|nossa|"
                     r"aham|uhum|aw+n?|[\W_]+)[\s!?.…]*$", re.I)


def _reacao(txt: str) -> bool:
    """Risada, interjeição ou só emoji ("Kkkk", "haha", "rs", "😏"): é conversa, não resposta a um sistema."""
    return bool(txt) and not any(c.isdigit() for c in txt) and bool(_REACAO.match(txt))


def _primeiro_nome(conta: Conta) -> str:
    return (conta.nome or "").split()[0] if conta.nome else ""


def _comando_de_modulo(cmd: str) -> Optional[modulos.Modulo]:
    """`/fin`, `/rot`, e também `/finances`, `/rotinas`, `/routines`."""
    nome = cmd.lstrip("/").lower()
    m = modulos.por_chave(nome)
    if m:
        return m
    for mod in modulos.todos():
        apelidos = {_sem_acento(mod.nome.lower().replace("solo ", ""))}
        if mod.chave == "rot":
            apelidos |= {"rotina", "rotinas", "routines"}
        if mod.chave == "fin":
            apelidos |= {"financas", "finances", "financeiro"}
        if _sem_acento(nome) in apelidos:
            return mod
    return None


# ══════════════════════════════════════════════════════════════════════
# 1. VÍNCULO DE CANAL
# ══════════════════════════════════════════════════════════════════════
def gerar_codigo(db: Session, conta: Conta, canal: str) -> CodigoCanal:
    from seguranca import token_curto, token_longo
    if canal not in CANAIS:
        raise ValueError("canal inválido")
    db.query(CodigoCanal).filter(CodigoCanal.conta_id == conta.id, CodigoCanal.canal == canal,
                                 CodigoCanal.usado_em.is_(None)).delete()
    for _ in range(8):
        codigo = token_longo() if canal == "telegram" else token_curto()
        if not db.query(CodigoCanal).filter(CodigoCanal.codigo == codigo).first():
            break
    c = CodigoCanal(conta_id=conta.id, canal=canal, codigo=codigo,
                    expira_em=datetime.utcnow() + timedelta(minutes=config.CODIGO_MINUTOS))
    db.add(c)
    db.commit()
    return c


def _bloqueado(db: Session, canal: str, origem: str) -> bool:
    t = db.query(TentativaCanal).filter(TentativaCanal.canal == canal,
                                        TentativaCanal.origem == origem).first()
    return bool(t and t.bloqueado_ate and t.bloqueado_ate > datetime.utcnow())


def _anotar_erro(db: Session, canal: str, origem: str):
    t = db.query(TentativaCanal).filter(TentativaCanal.canal == canal,
                                        TentativaCanal.origem == origem).first()
    if not t:
        t = TentativaCanal(canal=canal, origem=origem, erros=0)
        db.add(t)
    t.erros = (t.erros or 0) + 1
    if t.erros >= config.TENTATIVAS_MAX:
        t.bloqueado_ate = datetime.utcnow() + timedelta(minutes=config.CASTIGO_MINUTOS)
        t.erros = 0
    db.commit()


def vincular_canal(db: Session, canal: str, origem: str, codigo: str,
                   rotulo: Optional[str] = None) -> Resposta:
    r = Resposta()
    origem = str(origem)
    if _bloqueado(db, canal, origem):
        return r.diz("⏳ Muitas tentativas erradas. Espere alguns minutos e gere um código novo no painel.")

    c = db.query(CodigoCanal).filter(CodigoCanal.codigo == codigo.strip(),
                                     CodigoCanal.canal == canal).first()
    if not c or c.usado_em or c.expira_em < datetime.utcnow():
        _anotar_erro(db, canal, origem)
        return r.diz("❌ Esse código não vale mais. Gere outro no painel do Solo Bot.")

    conta = db.get(Conta, c.conta_id)
    c.usado_em = datetime.utcnow()
    # Esta origem pode estar em outra conta; esta conta pode ter outra origem.
    db.query(CanalVinculo).filter(CanalVinculo.canal == canal, CanalVinculo.origem == origem).delete()
    db.query(CanalVinculo).filter(CanalVinculo.conta_id == conta.id, CanalVinculo.canal == canal).delete()
    db.add(CanalVinculo(conta_id=conta.id, canal=canal, origem=origem, rotulo=(rotulo or "")[:80]))
    db.commit()
    _registrar(db, conta, canal, None, "canal", f"{canal.capitalize()} conectado")
    return menu(db, conta, prefixo=f"✅ Pronto, {_primeiro_nome(conta) or 'tudo certo'}! "
                                   f"Este {'chat' if canal == 'telegram' else 'número'} agora é da sua Conta Solo.\n\n")


# ══════════════════════════════════════════════════════════════════════
# 3. O HUB
# ══════════════════════════════════════════════════════════════════════
def _boas_vindas() -> Resposta:
    """Para quem não tem conta. Por padrão, NADA: o bot não existe para estranhos
    (config.RESPONDER_DESCONHECIDOS). Código de vínculo continua respondendo."""
    if not config.RESPONDER_DESCONHECIDOS:
        return Resposta()
    return Resposta().diz(
        "👋 Olá! Eu sou o *Solo Bot*.\n\n"
        "Falo por todos os seus sistemas Solo num lugar só. Para começar:\n\n"
        f"1. Crie sua Conta Solo em {config.URL_PUBLICA}\n"
        "2. No painel, toque em *Conectar* neste aplicativo\n\n"
        "_Leva menos de um minuto._"
    )


def menu(db: Session, conta: Conta, prefixo: str = "") -> Resposta:
    ligados = [m for m in _sistemas_da_conta(db, conta) if m.chave != 'models']
    faltam = [m for m in modulos.todos() if m not in ligados and m.chave != 'models']
    nome = _primeiro_nome(conta)
    corpo = prefixo or f"👋 Olá{', ' + nome if nome else ''}!\n\n"

    if ligados:
        corpo += "Com qual sistema vamos falar?\n"
        opcoes = [{"titulo": "", "acoes": [{"rotulo": f"{m.emoji} {m.nome.replace('Solo ', '')}",
                                            "dados": f"hub:app|{m.chave}"} for m in ligados]}]
        atalhos = " · ".join(f"`/{m.chave}`" for m in ligados)
        corpo += f"\n_Atalhos: {atalhos} · `/bella` conversa · `/sair` volta aqui._"
    else:
        opcoes = []
        corpo += ("Você ainda não conectou nenhum sistema.\n\n"
                  "Abra o *Solo Finances* ou o *Solo Rotinas*, vá em *Bots* e toque em "
                  "*Conectar ao Solo Bot*.")
    if ligados and faltam:
        corpo += "\n\nAinda não conectados: " + ", ".join(m.nome for m in faltam) + "."
    opcoes.append({"titulo":"Conversar","acoes":[
        {"rotulo":"Bella (Legado)","dados":"hub:bella_legado"},
        {"rotulo":"Models","dados":"hub:models"}]})
    return Resposta().diz(corpo, opcoes)


def _ajuda_hub(db: Session, conta: Conta) -> Resposta:
    """A lista de comandos em blocos, cada um com o seu título, para achar o que se quer de relance."""
    from nucleo import manifestos
    ligados = _sistemas_da_conta(db, conta)
    linhas = ["🧭 *Solo Bot — comandos*"]

    def bloco(titulo: str, itens: List[str]):
        linhas.extend(["", f"━━ {titulo} ━━", *itens])

    for m in ligados:
        itens = [f"▸ `/{m.chave}` — entra no {m.nome} (as mensagens seguintes vão para ele)"]
        # O que o sistema declarou no manifesto dele: a ajuda do hub não
        # precisa ser reescrita a cada comando novo lá.
        cmds = [c for c in manifestos.comandos_visiveis(db, m.chave) if c["comando"] != "/ajuda"]
        for c in cmds[:8]:
            itens.append(f"    `/{m.chave} {c['comando'].lstrip('/')}` — {c['descricao']}")
        if len(cmds) > 8:
            itens.append(f"    _…e mais {len(cmds) - 8}: `/{m.chave} ajuda`_")
        bloco(f"{m.emoji} {m.nome.upper()}", itens)

    bloco("💋 BELLA · MODO SAFADA", [
        "▸ `/bella` (ou `/safada`) — conversa com a Bella: flerte, humor e, se estiver liberado, conteúdo adulto. "
        "Fica nesse modo até você mandar `/sair`",
        "▸ `/lembrar` — a Bella guarda uma lembrança para sempre: `/lembrar gosto de café sem açúcar`",
        "▸ `/sincronizarmemorias` — (Arquiteto) sincroniza memórias entre Bella Legado e Bella Models",
        "▸ `/memoria` — lembranças e histórias; `/eternizar Título` guarda; `/narrador Título: fato` cria episódio",
        "▸ `/temperatura` — erotismo da conversa (automático/fixo). `/sentimentos` mostra carinho",
        "▸ `/galeria` — (Arquiteto) fotos e vídeos · `/iniciativa bomdia` — bom dia automático às 08:00",
        "▸ `/perfil` (ou `/bio`) — perfil pessoal: `add Campo: valor`, `definir`, `apagar N`",
        "▸ `/construtivo` — (Arquiteto, Models) consulta o cartão vivo; `ligar`, `desligar` ou `aprovacao`",
        "▸ `/addmodel Nome` · `/removemodel Nome` · `/modelos` — (Arquiteto) cena com outra modelo",
        "▸ `/iniciativa` — a Bella puxa assunto sozinha: `ligar`, `desligar`, `max N`, `janela 09:00 22:00`",
        "▸ `/historia` — histórias por dia · `/esquecer hoje`, `ontem`, `dia 25/10` ou `ultimos 3 dias`",
        "▸ `/emocoes` — sentimentos da Bella. `/emocao <nome>` (Arquiteto) define na hora",
        "▸ `/esquecer` — apaga a conversa atual · `/esquecer N` apaga a lembrança N · `/esquecer tudo` apaga tudo",
    ])
    bloco("🖼️ BELLA · PROMPTS DE IMAGEM", [
        "▸ `/prompt` — realismo sensual: `/prompt cozinha, cosplay de odalisca`",
        "▸ `/promptmodelo` — modelo adulta: `/promptmodelo ruiva, biquíni`. Com foto: *extrair tudo* ou `[[extrair: pose, cenario]]`",
        "▸ `/promptroupa` — roupa (da foto ou pedido): `/promptroupa lingerie preta`",
        "▸ `/cosplay` — cosplay: `/cosplay Raiden Shogun`",
        "▸ `/posehot` — pose sensual: `/posehot de bruços`. Com foto: *extrair tudo*, `[[extrair: cenario, roupas]]` ou `[[parceiro: da imagem]]`",
        "▸ `/posehotex` — (Arquiteto) vídeo para LoRA do ComfyUI com a modelo anexa: `/posehotex de quatro, ele por trás`",
        "▸ `/posemystic` — pose sexual explícita com parceiro (para editar foto): `/posemystic`",
        "▸ `/promptcriativo` — a Bella inventa um prompt fora da biblioteca: `/promptcriativo praia`",
        "▸ `/charactersheet` — prancha em foto real da imagem anexa: `roupa`, `personagem`, `cenario` ou `tudo`",
        "▸ `/charactersheet2` — frente, lado e costas, informações e detalhes",
        "▸ `/estilo GTA V` — a foto anexa vira arte nesse estilo (mesma pessoa, roupa e pose)",
        "▸ `/comfymode` — Modo ComfyUI: prompts em inglês com negative prompt (`ligar`, `desligar`, `status`)",
        *(["▸ `/autorender` — `/promptmodelo` gera a foto · `/render` (`cancelar N`, `local N`) · `/destino local|nuvem` · `/nuvem`",
           "▸ `/fotoedit` · `/removeroupa` · `/animafoto [8s]` · `/estender [8s]` · `/continuar` · `/corte` · `/danca[2]` · `/hd` · `/base` (`voltar`, `limpar`, vídeo) · `/video`"] if conta.admin else []),
        "    _A opção *Sem sensualização* (prompts neutros) fica no painel do Solo Bot._",
    ])
    bloco("🔊 VOZ DAS RESPOSTAS", [
        "▸ `/voz` — mostra como respondo; `/voz audio` (falo quando você manda áudio), `/voz sempre` ou `/voz nunca`",
        "▸ `/persona ligar` ou `desligar` — os sistemas falam na voz da sua modelo",
        "▸ `/noticias` — notícias do dia; `/noticias prf` filtra",
    ])
    if conta.admin:
        bloco("🎙️ CLONAGEM E VOZES (administrador)", [
            "▸ `/clonarvoz Nome` — cria voz clonada no VoiceStudio com o próximo áudio (10 a 15 s)",
            "▸ `/clonarvoz repetir` — tenta de novo com a amostra guardada (30 min), sem reenviar o áudio",
            "▸ `/clonarvoz cancelar` — desiste da clonagem em andamento",
            "▸ `/vozes` — lista as vozes do VoiceStudio e mostra a que está em uso",
            "▸ `/usarvoz Nome` (ou o número) — escolhe a voz do bot",
            "▸ `/testarvoz [frase]` — gera uma frase com a voz atual e manda o áudio",
            "▸ `/apagarvoz` — lista as vozes; o número que você responder é apagado do VoiceStudio",
        ])
        bloco("📇 CONTATOS DO ENVIO DE ÁUDIO (administrador)", [
            "▸ `/salvarcontato` — depois mande um contato (📎 → Contato) para o painel",
            "▸ `/salvarcontato Nome +55 11 99999-9999` — salva direto, sem compartilhar o contato",
        ])
    bloco("🧭 NAVEGAÇÃO", [
        "▸ `/menu` — o cartão inicial",
        "▸ `/conta` — canais e sistemas ligados",
        "▸ `/sair` — volta ao hub",
        "▸ `/ajuda` — esta lista (dentro de um sistema, mostra os comandos dele)",
    ])
    linhas += ["", f"_O modo dura {config.MODO_MINUTOS} min sem mensagem._"]
    return Resposta().diz("\n".join(linhas))


VOZ_ROTULO = {"audio": "falo quando você manda áudio", "sempre": "falo sempre",
              "nunca": "respondo só por escrito"}
VOZ_APELIDO = {"on": "audio", "ligar": "audio", "audio": "audio", "áudio": "audio", "sempre": "sempre",
               "off": "nunca", "desligar": "nunca", "nunca": "nunca", "texto": "nunca"}


def _cmd_voz(db: Session, conta: Conta, arg: str) -> Resposta:
    from nucleo import fala
    atual = conta.voz if conta.voz in VOZ_ROTULO else "audio"
    if not arg:
        extra = "" if fala.disponivel() else "\n\n⚠️ A voz ainda não está configurada no servidor."
        return Resposta().diz(
            f"🔊 *Voz:* {VOZ_ROTULO[atual]}.\n\n"
            "▸ `/voz audio` — falo quando você manda áudio\n"
            "▸ `/voz sempre` — falo sempre\n"
            "▸ `/voz nunca` — só por escrito" + extra)
    novo = VOZ_APELIDO.get(arg)
    if not novo:
        return Resposta().diz("Use `/voz audio`, `/voz sempre` ou `/voz nunca`.")
    conta.voz = novo
    db.commit()
    _registrar(db, conta, None, None, "conta", f"Voz: {VOZ_ROTULO[novo]}")
    return Resposta().diz(f"🔊 Pronto: {VOZ_ROTULO[novo]}.")


def _conta_resumo(db: Session, conta: Conta) -> Resposta:
    canais = {c.canal: c for c in conta.canais}
    linhas = [f"👤 *{conta.nome}*", f"_{conta.usuario or conta.email}_", "", "*Canais*"]
    for canal, rotulo in (("telegram", "Telegram"), ("whatsapp", "WhatsApp")):
        linhas.append(f"{'🟢' if canal in canais else '⚪'} {rotulo}")
    linhas += ["", "*Sistemas*"]
    ligados = {v.app: v for v in conta.sistemas}
    for m in modulos.todos():
        v = ligados.get(m.chave)
        linhas.append(f"{'🟢' if v else '⚪'} {m.emoji} {m.nome}" + (f" — {v.nome_remoto}" if v and v.nome_remoto else ""))
    linhas += ["", f"Painel: {config.URL_PUBLICA}/painel"]
    return Resposta().diz("\n".join(linhas))


# ══════════════════════════════════════════════════════════════════════
# 4. O SISTEMA
# ══════════════════════════════════════════════════════════════════════
def _vinculo(conta: Conta, app: str) -> Optional[VinculoSistema]:
    return next((v for v in conta.sistemas if v.app == app), None)


def _nao_conectado(mod: modulos.Modulo) -> Resposta:
    return Resposta().diz(
        f"{mod.emoji} Você ainda não conectou o *{mod.nome}*.\n\n"
        f"Abra o {mod.nome}, vá em *Bots* e toque em *Conectar ao Solo Bot*."
    )


def _traduzir(mod: modulos.Modulo, dados: dict, r: Resposta) -> Resposta:
    msgs = dados.get("mensagens") or []
    for i, m in enumerate(msgs):
        texto = (m.get("texto") or "").strip()
        if i == 0:
            texto = f"{mod.selo}\n{texto}" if texto else mod.selo
        audio = m.get("audio") if isinstance(m.get("audio"), dict) else None
        from canais import midia as _midia
        r.diz(texto, render.prefixar(m.get("opcoes"), mod.chave), audio, _midia.validar(m.get("midia")))
        if m.get("falado"):
            r.mensagens[-1]["falado"] = str(m["falado"])[:900]   # a versão para ouvir, feita pelo sistema
    if dados.get("curta"):
        r.curta = str(dados["curta"])[:190]
    return r


def _desvinculado_la(db: Session, conta: Conta, mod: modulos.Modulo, dados: dict) -> bool:
    """O sistema avisou que aquele usuário não existe mais: o vínculo cai aqui também."""
    if not dados.get("desvinculado"):
        return False
    v = _vinculo(conta, mod.chave)
    if v:
        db.delete(v)
        db.commit()
    return True


def para_sistema(db: Session, conta: Conta, canal: str, origem: str, mod: modulos.Modulo,
                 texto: Optional[str] = None, dados: Optional[str] = None,
                 resumo: Optional[str] = None, via_audio: bool = False,
                 audio: Optional[tuple] = None, chamada: Optional[str] = None) -> Resposta:
    v = _vinculo(conta, mod.chave)
    if not v:
        return _nao_conectado(mod)
    corpo = {"usuario_id": v.usuario_id, "canal": canal, "origem": f"solo:{conta.id}:{canal}",
             "nome": conta.nome}
    if dados is not None:
        rota, corpo["dados"] = "acao", dados
    elif audio is not None:
        # O sistema entende áudio (manifesto): vão os bytes, e a inteligência é dele.
        import base64
        rota = "mensagem"
        corpo["audio_base64"] = base64.b64encode(audio[0]).decode("ascii")
        corpo["mime"] = audio[1]
    else:
        rota, corpo["texto"] = "mensagem", texto or "/ajuda"
        if via_audio:
            corpo["via_audio"] = True                    # o texto veio de uma transcrição
    try:
        resp = modulos.chamar(mod, rota, corpo)
    except modulos.ErroModulo as e:
        return Resposta(curta=str(e)[:190]).diz(f"⚠️ {e}")
    if _desvinculado_la(db, conta, mod, resp):
        return _nao_conectado(mod)
    _registrar(db, conta, canal, mod.chave, "comando",
               resumo or ("toque" if dados is not None else "áudio" if audio is not None
                          else _resumo_comando(texto or "")))
    r = _traduzir(mod, resp, Resposta())
    from nucleo import models_persona
    if models_persona.ativa(db, conta):
        # A modelo entrega a resposta do sistema na voz dela (ver nucleo/models_persona.py).
        nome = mod.nome.replace("Solo ", "")
        dito = texto if (texto and dados is None and audio is None) else f"[{'áudio' if audio is not None else 'toque'} no {nome}]"
        r.mensagens = models_persona.aplicar(conta, nome, mod.selo, r.mensagens,
                                             usuario=(f"{chamada}, {dito}" if chamada else dito), chamada=chamada)
    return r


def _pede_noticia(txt: str) -> bool:
    """Pedido de notícia ("quais as notícias de hoje?", "saiu edital da PRF?"): é conversa com a modelo, que recebe a
    busca real (nucleo/noticias.py); nunca vai para um sistema."""
    from nucleo import noticias
    return bool(noticias.pedido(txt))


def _intimo(txt: str) -> bool:
    """Frase íntima ou sexual (grau 2+ na escala da temperatura), sem número nem comando: é conversa com a modelo,
    nunca pedido a um sistema — mesmo com verbo no imperativo ("Bella, chupa…", "tira a roupa")."""
    from nucleo import bella_estado
    if not txt or txt.startswith("/") or any(c.isdigit() for c in txt):
        return False
    return bella_estado.classificar(txt) >= 2


def _pedido_de_secretaria(db, conta: Conta, canal: str, origem: str, s, txt: str, via_audio: bool) -> Optional[Resposta]:
    """"Júlia transfira 380 reais da Uber Conta para o Mercado Pago": chamou a modelo pelo nome e pediu algo de um
    sistema. O pedido (sem o nome) vai ao sistema, que executa; a modelo responde com o resultado e, se o nome estiver
    errado, corrige. Vale em qualquer modo. Sem sistema para o pedido, segue o caminho normal (conversa com ela)."""
    from nucleo import intencao, models_persona
    if txt.startswith("/") or not models_persona.ativa(db, conta):
        return None
    nome, pedido = models_persona.vocativo(txt, conta)
    if not nome or not pedido or _intimo(pedido) or _pede_noticia(pedido):
        return None
    ligados = _sistemas_de_texto_livre(db, conta)
    if not ligados:
        return None
    literal = intencao.comando_literal(db, pedido, ligados)
    if not (literal.app or models_persona.parece_pedido(pedido) or intencao.eh_consulta(pedido)
            or any(intencao.por_palavras(db, pedido, ligados).values())):
        return None                              # "Bella, te amo": conversa, sem gastar a IA de roteamento
    it = literal if literal.app else intencao.interpretar(db, pedido, ligados)
    if not it.app or it.confianca < intencao.CONFIANCA_MINIMA:
        return None
    alvo = modulos.por_chave(it.app)
    if not alvo or not _vinculo(conta, alvo.chave):
        return None
    _entrar_modo(db, s, alvo.chave)              # "sim" para confirmar, ou a escolha da conta, cai no sistema
    texto = pedido if _frase_para_o_sistema(db, pedido, alvo, ligados) else (it.mensagem or pedido)
    return para_sistema(db, conta, canal, origem, alvo, texto=texto, via_audio=via_audio, chamada=nome)


def _frase_para_o_sistema(db, txt: str, alvo, ligados: list) -> bool:
    """Registro em linguagem natural para um sistema que entende frases soltas: vai a frase original."""
    from nucleo import intencao
    if txt.startswith("/") or not intencao.aceita_texto_livre(db, alvo.chave) or intencao.eh_consulta(txt):
        return False
    return not intencao.comando_literal(db, txt, ligados).app


def _papo_com_a_modelo(db, conta: Conta, txt: str, ligados: list) -> bool:
    """Num modo de sistema, com a persona ativa: frase de conversa (sem número, sem comando, sem palavra de
    nenhum sistema e com pelo menos 4 palavras) volta para a modelo. Respostas curtas seguem no sistema."""
    from nucleo import intencao, models_persona
    if _intimo(txt) or _reacao(txt) or _pede_noticia(txt):
        return models_persona.ativa(db, conta)
    if txt.startswith("/") or any(c.isdigit() for c in txt) or len(txt.split()) < 4:
        return False
    if not models_persona.ativa(db, conta):
        return False
    if intencao.comando_literal(db, txt, ligados).app or intencao.eh_consulta(txt):
        return False
    return not any(intencao.por_palavras(db, txt, ligados).values())


def _cmd_persona(db, conta: Conta, arg: str) -> Resposta:
    from nucleo import models, models_persona
    if arg in ("ligar", "liga", "on", "sim"):
        models_persona.definir(db, conta.id, True)
    elif arg in ("desligar", "desliga", "off", "nao", "não"):
        models_persona.definir(db, conta.id, False)
    elif arg:
        return Resposta().diz("Use `/persona ligar` ou `/persona desligar`.")
    ligada = models_persona.ligada(db, conta.id)
    try:
        tem_modelo = bool(models.selecionado(conta.id))
    except Exception:  # noqa: BLE001
        tem_modelo = False
    estado = ("🎭 Avisos e respostas dos sistemas vêm na voz da sua modelo." if ligada and tem_modelo
              else "🎭 Ligado, mas falta escolher uma modelo em /models: até lá, os sistemas falam por si." if ligada
              else "📟 Os sistemas falam por si, no formato padrão.")
    return Resposta().diz(estado + ("\n`/persona desligar` volta ao formato padrão." if ligada else "\n`/persona ligar` passa para a voz da modelo."))


# ══════════════════════════════════════════════════════════════════════
# A ENTRADA — texto
# ══════════════════════════════════════════════════════════════════════
def _pedido_com_prefixo(db: Session, mod: modulos.Modulo, texto: str) -> str:
    """/fin saldo -> /saldo; frases livres e argumentos continuam intactos."""
    from nucleo import manifestos
    texto = texto.strip()
    if not texto:
        return "/ajuda"
    palavra = texto.split(maxsplit=1)[0]
    if palavra.startswith("/"):
        return texto
    comando = "/" + palavra.lower()
    anunciados = {c["comando"] for c in (manifestos.de(db, mod.chave) or {}).get("comandos", [])}
    if comando in anunciados or comando in {"/ajuda", "/help"}:
        return comando + texto[len(palavra):]
    return texto


def _resposta_colada(texto: str) -> bool:
    """Reconhece respostas copiadas, sem bloquear lançamentos com várias linhas."""
    if "\n" not in texto:
        return False
    linhas = [_sem_acento(l.lower()).strip(" *_`⚠️❌✅💰⚔️") for l in texto.splitlines()]
    selos = {_sem_acento(m.nome.replace("Solo ", "").lower()) for m in modulos.todos()}
    return any(l in selos or l.startswith(("nao identifiquei o valor", "registrado com sucesso",
                                           "errou? mande /desfazer"))
               or l.startswith("nao consegui conectar ao solo ")
               or (l.startswith("solo ") and any(e in l for e in ("nao respondeu", "demorou para responder")))
               for l in linhas)


def atender_texto(db: Session, canal: str, origem: str, texto: str,
                  rotulo: Optional[str] = None, via_audio: bool = False) -> Resposta:
    origem = str(origem)
    txt = (texto or "").strip()
    s = sessao_de(db, canal, origem)

    # 1. vínculo — antes de tudo, porque roda sem conta
    if canal == "telegram" and txt.lower().startswith("/start "):
        return vincular_canal(db, canal, origem, txt.split(maxsplit=1)[1], rotulo)
    m = RE_WHATS.match(txt)
    if m and canal == "whatsapp":
        return vincular_canal(db, canal, origem, m.group(1), rotulo)

    # 2. sem conta
    conta = conta_de(db, canal, origem)
    if not conta:
        return _boas_vindas()

    if _resposta_colada(txt):
        return Resposta().diz("📋 Isso parece uma resposta do bot copiada. "
                              "Envie somente o seu comando ou lançamento, sem os exemplos da resposta, "
                              "para evitar registros indevidos.")

    pendente = _apagar_pendente(db, conta, canal, origem, txt)
    if pendente is not None:
        return pendente

    # WhatsApp: um número responde à última lista
    if canal in ("whatsapp", "siri", "bella") and txt.isdigit() and s.escolhas:
        escolhido = _resgatar_escolha(db, s, int(txt))
        if escolhido:
            return atender_toque(db, canal, origem, escolhido["dados"])

    # 3. comandos do hub
    cabeca, _, resto = txt.partition(" ")
    cmd = cabeca.lower().split("@")[0]
    if cmd == "/memória":
        cmd = "/memoria"          # com acento também
    simples = _sem_acento(txt.lower()).strip("!.?")

    cumprimentos={_sem_acento(x) for x in SAUDACOES-{'menu','inicio','início'}}
    if simples in cumprimentos and _modo_valido(s)==MODO_BELLA:
        from nucleo import models
        try:em_models=bool(models.selecionado(conta.id))
        except models.ErroModels as e:return Resposta().diz(str(e))
        if em_models:
            _entrar_modo(db,s,MODO_BELLA)
            return _bella_responder(db,conta,canal,txt)
    if cmd in ("/start", "/menu") or simples in {_sem_acento(x) for x in SAUDACOES}:
        _entrar_modo(db, s, None)
        return menu(db, conta)
    if cmd == "/sair":
        _entrar_modo(db, s, None)
        return menu(db, conta, prefixo="↩️ De volta ao hub.\n\n")
    if cmd == "/conta":
        return _conta_resumo(db, conta)
    if cmd in ("/sincronizarmemorias", "/sincronizar_memorias") or (cmd == "/sincronizar" and _sem_acento(resto.strip().lower()) == "memorias"):
        from nucleo.models_memorias import sincronizar
        return Resposta().diz(sincronizar(conta))
    if cmd == "/voz":
        return _cmd_voz(db, conta, resto.strip().lower())
    if cmd == "/noticias":
        _entrar_modo(db, s, None)
        return _bella_responder(db, conta, canal, "me conta as notícias de hoje" + (f" sobre {resto.strip()}" if resto.strip() else ""))
    if cmd == "/persona":
        return _cmd_persona(db, conta, _sem_acento(resto.strip().lower()))
    if cmd == "/ia":
        return _cmd_ia(db, conta, resto.strip().lower())
    if cmd in ("/comfymode", "/comfy"):
        from nucleo import comfy
        return Resposta().diz(comfy.alternar(db, conta, resto))
    if cmd == "/autorender":
        from nucleo import fila_render
        return Resposta().diz(fila_render.alternar(db, conta, resto))
    if cmd == "/render":
        from nucleo import fila_render
        return Resposta().diz(fila_render.comando(db, conta, resto))
    if cmd in ("/fotoedit", "/animafoto", "/estender", "/continuar", "/corte", "/removeroupa", "/danca"):
        from nucleo import fila_render
        texto = fila_render.pedir(db, conta, canal, cmd[1:], resto)
        return Resposta().diz(texto, opcoes=getattr(texto, "opcoes", None))     # o /continuar em partes pergunta com botões
    if cmd == "/danca2":
        return Resposta().diz("💃 Mande o vídeo de referência (.mp4) com a legenda `/danca2`: a pessoa da foto base repete o "
                              "movimento com o Wan Animate 2, que lê o vídeo direto. O fundo vem do texto: escreva o "
                              "cenário depois do comando (`/danca2 num estúdio com luz neon`) ou deixe vazio para manter "
                              "o da foto. Roda só na nuvem; `/danca2 8s ...` limita a duração.")
    if cmd == "/hd":
        from nucleo import fila_render
        return Resposta().diz(fila_render.pedir_hd(db, conta, canal, resto))
    if cmd == "/destino":
        from nucleo import fila_render
        return Resposta().diz(fila_render.comando_destino(db, conta, resto))
    if cmd == "/nuvem":
        from nucleo import fila_render
        return Resposta().diz(fila_render.comando_nuvem(db, conta, resto))
    if cmd == "/casal":
        return Resposta().diz("👫 Mande a foto da segunda pessoa com a legenda `/casal` e, se quiser, a ideia: `/casal "
                              "abraçados na praia ao pôr do sol`. A primeira pessoa é a da foto base; a IA monta o "
                              "prompt e a foto do casal vira a nova foto base, para animar.")
    if cmd == "/addperson":
        return Resposta().diz("👥 Mande a foto da pessoa com a legenda `/addperson` e, se quiser, onde ela fica e o que "
                              "faz: `/addperson sentado ao lado dela no sofá`. Uma pessoa por vez, até 3.")
    if cmd == "/video":
        from nucleo import fila_render
        texto_video, midia_video = fila_render.comando_video(db, conta, resto)
        return Resposta().diz(texto_video, midia=midia_video)
    if cmd == "/base":
        from nucleo import fila_render
        texto_base, midia_base = fila_render.comando_base(db, conta, resto)
        return Resposta().diz(texto_base, midia=midia_base)
    if cmd in ("/prompt", "/promptmodelo", "/promptroupa", "/cosplay", "/posehot", "/posehotex", "/posemystic", "/promptcriativo", "/charactersheet", "/fichapersonagem", "/charactersheet2", "/fichapersonagem2", "/estilo", "/style"):
        padrao = {"/estilo": "estilo", "/style": "estilo", "/promptmodelo": "modelo", "/promptroupa": "roupa", "/cosplay": "cosplay", "/posehot": "pose", "/posehotex": "posex", "/posemystic": "mystic", "/promptcriativo": "criativo",
                  "/charactersheet": "ficha", "/fichapersonagem": "ficha", "/charactersheet2": "ficha2", "/fichapersonagem2": "ficha2"}.get(cmd, "realismo")
        pedido = prompts_bella_pedido(txt, canal, conta) or (padrao, "")
        return _prompt_responder(db, conta, canal, pedido[1], pedido[0])
    if cmd in ("/bella", "/safada"):
        primeira=resto.strip()
        argumentos=primeira.split(maxsplit=1)
        if argumentos and argumentos[0].casefold() == 'legado':
            from nucleo import models
            models.escolher(db,conta,None)
            primeira=argumentos[1] if len(argumentos)>1 else ''
        _entrar_modo(db, s, MODO_BELLA)
        return _bella_entrar(canal, conta, primeira)
    if cmd == "/models":
        return _menu_models(conta)
    if cmd in ("/bio", "/perfil"):
        from nucleo import models
        try:return _cmd_bio(conta, resto)
        except models.ErroModels as e:return Resposta().diz(str(e))
    from nucleo import models
    try:selecao_models=models.selecionado(conta.id)
    except models.ErroModels as e:return Resposta().diz(str(e))
    cmd = APELIDOS_CENA.get(cmd, cmd)
    if cmd=='/construtivo' and not selecao_models:
        return Resposta().diz('Escolha uma modelo em Models para usar o cartão vivo com /construtivo.')
    if cmd in ('/addmodel','/removemodel','/modelos','/quem') and not selecao_models:
        return Resposta().diz('Escolha uma modelo em Models para chamar outra para a conversa com /addmodel Nome.')
    if selecao_models and cmd in ("/memoria","/lembrar","/eternizar","/permanente",
            "/narrador","/esquecer","/eliminarmemo","/eliminarmemoria","/eliminarmemória","/historia",
            "/temperatura","/sentimentos","/emocoes","/emocao","/construtivo",
            "/addmodel","/removemodel","/modelos","/quem"):
        return resposta_models(models.comando(conta,cmd,resto.strip()))
    if cmd == "/clonarvoz":
        return _cmd_clonarvoz(conta, canal, origem, resto.strip())
    if cmd == "/apagarvoz":
        return _cmd_apagarvoz(db, conta, canal, origem, resto.strip())
    if cmd in ("/salvarcontato", "/salvarcontatos"):
        return _cmd_salvarcontato(db, conta, canal, origem, resto.strip())
    if cmd in ("/vozes", "/usarvoz", "/testarvoz"):
        return _cmd_vozes(db, conta, cmd, resto.strip(), canal)
    if cmd == "/esquecer":
        return _cmd_esquecer(conta, canal, resto.strip())
    if cmd == "/memoria":
        return _cmd_memoria(conta, resto.strip())
    if cmd in ("/eternizar", "/permanente"):
        return _cmd_eternizar(conta, canal, resto.strip())
    if cmd in ("/eliminarmemo", "/eliminarmemoria", "/eliminarmemória"):
        return _cmd_eliminarmemo(conta, resto.strip())
    if cmd == "/narrador":
        return _cmd_narrador(conta, resto.strip())
    if cmd == "/lembrar":
        return _cmd_lembrar(conta, resto.strip())
    if cmd == "/galeria":
        return _cmd_galeria(conta, resto.strip())
    if cmd == "/iniciativa":
        return _cmd_iniciativa(db, conta, resto.strip())
    if cmd == "/historia":
        return _cmd_historia(conta, resto.strip())
    if cmd == "/temperatura":
        return _cmd_temperatura(conta, resto.strip())
    if cmd == "/sentimentos":
        return _cmd_sentimentos(conta)
    if cmd == "/emocoes":
        from nucleo import bella_emocoes
        return Resposta().diz(bella_emocoes.galeria())
    if cmd == "/emocao":
        return _cmd_emocao(conta, resto.strip())

    # TV de casa: só a conta administradora, em qualquer modo (a ponte fica no notebook dela)
    from nucleo import tv_lg
    if cmd == "/tv" and not conta.admin:
        return Resposta().diz("🔒 O controle da TV é só da conta administradora.")
    if conta.admin and (cmd == "/tv" or tv_lg.ativo()):
        if cmd == "/tv":
            resposta_tv = tv_lg.atender(txt)
            if resposta_tv:
                return Resposta().diz(resposta_tv)
        else:
            # No papo (sem modo ativo ou com a Bella), a IA entende pedidos soltos e a própria modelo responde.
            conversa = _modo_valido(s) in (None, MODO_BELLA)
            pedido_tv = tv_lg.entender(txt, ia=conversa)
            if pedido_tv:
                return _tv_responder(db, conta, canal, txt, pedido_tv, conversa)

    if cmd.startswith("/"):
        mod = _comando_de_modulo(cmd)
        if mod:
            if not _vinculo(conta, mod.chave):
                return _nao_conectado(mod)
            _entrar_modo(db, s, mod.chave)
            return para_sistema(db, conta, canal, origem, mod, texto=_pedido_com_prefixo(db, mod, resto),
                                resumo=f"/{mod.chave}", via_audio=via_audio)

    modo = _modo_valido(s)

    if modo in (None, MODO_BELLA):
        pedido_prompt = prompts_bella_pedido(txt, canal, conta)
        if pedido_prompt is not None:
            return _prompt_responder(db, conta, canal, pedido_prompt[1], pedido_prompt[0])

    secretaria = _pedido_de_secretaria(db, conta, canal, origem, s, txt, via_audio)
    if secretaria is not None:
        return secretaria

    if modo == MODO_BELLA:
        _entrar_modo(db, s, MODO_BELLA)          # renova a validade
        return _bella_responder(db, conta, canal, txt)

    if cmd in ("/ajuda", "/help", "ajuda") and not modo:
        return _ajuda_hub(db, conta)

    ligados = _sistemas_da_conta(db, conta)
    if modo in SEM_TEXTO_LIVRE and not txt.startswith("/"):
        _entrar_modo(db, s, None)                # o Models só responde a comandos: a conversa volta a ser livre
        modo = None

    from nucleo import intencao
    candidatos = [modulos.por_chave(modo)] if modo else ligados
    sugestao = (intencao.Intencao() if intencao.comando_literal(db, txt, ligados, modo).app else
                intencao.sugerir_literal(db, txt, [m for m in candidatos if m]))
    if sugestao.mensagem:
        nome = sugestao.mensagem.lstrip("/")
        verbo = "diga" if via_audio or canal == "bella" else "envie"
        return Resposta().diz(f"🤔 Você quis dizer “{nome}”? Se for isso, {verbo} “{nome}”.")

    # 4. modo ativo
    if modo:
        mod = modulos.por_chave(modo)
        if mod:
            if _papo_com_a_modelo(db, conta, txt, [m for m in ligados if m.chave not in SEM_TEXTO_LIVRE]):
                papo = _bella_responder(db, conta, canal, txt, so_se_responder=True)
                if papo:
                    _entrar_modo(db, s, None)    # a conversa volta a ser livre, com a modelo
                    return papo
            _entrar_modo(db, s, modo)            # renova a validade
            return _com_intencao(db, conta, canal, origem, txt, ligados, via_audio, mod)

    # 5. hub com texto livre (o Models não entra: só comandos com barra chegam a ele)
    ligados = [m for m in ligados if m.chave not in SEM_TEXTO_LIVRE]
    if _intimo(txt) or _reacao(txt) or _pede_noticia(txt):
        papo = _bella_responder(db, conta, canal, txt, so_se_responder=True)
        if papo:
            return papo
    it = intencao.interpretar(db, txt, ligados) if ligados else intencao.Intencao()

    # Papo livre: se não é de nenhum sistema, quem responde é a Bella.
    # Com a persona ativa, nem número tira a frase da conversa ("acho que tem uns 18"): só um sistema reconhecido.
    from nucleo import models_persona
    if ((not it.app or it.confianca < intencao.CONFIANCA_MINIMA) and not txt.startswith("/")
            and (not (ligados and any(c.isdigit() for c in txt)) or models_persona.ativa(db, conta))):
        papo = _bella_responder(db, conta, canal, txt, so_se_responder=True)
        if papo:
            return papo

    if not ligados:
        return menu(db, conta)
    if len(ligados) == 1:
        _entrar_modo(db, s, ligados[0].chave)
        return _com_intencao(db, conta, canal, origem, txt, ligados, via_audio, ligados[0], intencao_previa=it)

    # Entender pelo que foi dito, antes de perguntar.
    alvo = modulos.por_chave(it.app) if it.app else None
    if alvo and it.mensagem:
        _entrar_modo(db, s, alvo.chave)
        if _frase_para_o_sistema(db, txt, alvo, ligados):
            # O sistema entende frases soltas (Finances): vai a frase original, não a tradução da IA,
            # como acontece dentro do modo dele.
            return para_sistema(db, conta, canal, origem, alvo, texto=txt, via_audio=via_audio)
        return _entregar_intencao(db, conta, canal, origem, alvo, txt, it, via_audio)

    s.pendente = txt[:1000]
    db.commit()
    opcoes = [{"titulo": "", "acoes": [{"rotulo": f"{m.emoji} {m.nome.replace('Solo ', '')}",
                                        "dados": f"hub:app|{m.chave}"} for m in ligados]}]
    return Resposta().diz("🤔 Para qual sistema é isso?", opcoes)


# ── Modo Bella: conversa pessoal (a mesma do Bella.exe), sem sistemas ──
MODO_BELLA = "bella"


def _chave_bella(canal: str, conta: Conta) -> str:
    return f"{canal}:{conta.id}"          # memória própria deste canal, separada do Bella.exe


def prompts_bella_pedido(txt: str, canal: str, conta: Conta):
    """(categoria, pedido) se a mensagem pede um prompt; senão None."""
    from nucleo import prompts_bella
    return prompts_bella.solicitacao(txt, _chave_bella(canal, conta))


def _prompt_responder(db, conta: Conta, canal: str, pedido: str, categoria: str = "realismo") -> Resposta:
    """A Bella cria um prompt de imagem (realismo sensual). A voz diz só que está pronto."""
    from nucleo import prompts_bella
    if categoria == "realismo":                # com a foto automática, o /prompt precisa da foto de referência
        from nucleo import fila_render
        sem_referencia = fila_render.falta_referencia(db, conta, categoria)
        if sem_referencia:
            return Resposta().diz(sem_referencia)
    try:
        extra = {"suave": True} if getattr(conta, "prompt_suave", False) else {}      # "Sem sensualização" da conta
        extra["espera"] = 130          # Telegram, WhatsApp e Bella.exe (que espera 145 s) aguentam um Grok lento
        from nucleo import comfy
        em_comfy = comfy.ligado(conta) and categoria in comfy.CATEGORIAS
        if em_comfy:
            extra["espera"] = 100      # sobra tempo para a conversão ComfyUI
        if categoria == "posex":
            if not conta.admin:
                raise prompts_bella.Recusa("o /posehotex é exclusivo do Arquiteto")
            extra["referencia_models"] = prompts_bella.referencia(_chave_bella(canal, conta))
        texto = prompts_bella.criar(pedido, _chave_bella(canal, conta), categoria, **extra)
    except prompts_bella.Recusa as erro:
        return Resposta().diz(f"🖼️ Não criei o prompt: {erro}.")
    if not texto:
        from nucleo import grok as _grok
        motivo = _grok.motivo()
        return Resposta().diz("😶 Não consegui criar o prompt agora" + (f": {motivo}." if motivo else ".") + " Tente de novo em instantes.")
    modo, nota = "normal", None
    if em_comfy:
        convertido = comfy.versao(texto, categoria, espera=40)
        if convertido:
            texto, modo = convertido, "comfy"
        else:
            nota = "🧩 Não consegui a versão ComfyUI agora; segue o prompt no formato normal."
    _registrar(db, conta, canal, None, "bella", "prompt")
    from nucleo import acervo_prompts
    acervo_prompts.salvar_em_segundo_plano(conta, categoria, pedido, texto, canal=canal, **({"modo": modo} if modo != "normal" else {}))     # guarda no Solo Prompts (e, com /autorender, gera a foto)
    r = Resposta()
    if nota:
        r.diz(nota)
    r.diz(texto)
    r.mensagens[-1]["falado"] = prompts_bella.FALADO
    r.mensagens[-1]["prompt"] = True        # o Bella.exe mostra numa caixa de texto para copiar
    return r


# ── Memória de longo prazo da Bella: /lembrar, /memoria, /esquecer ──
def _lista_memoria(fatos: list) -> str:
    return "\n".join(f"{i}. {f}" for i, f in enumerate(fatos, 1))


def _cmd_lembrar(conta: Conta, texto: str) -> Resposta:
    from nucleo import bella_memoria
    try:
        ok, msg = bella_memoria.adicionar(conta.id, texto)
    except Exception:  # noqa: BLE001
        log.exception("Falha ao guardar lembrança")
        return Resposta().diz("😶 Não consegui guardar agora. Tente de novo em instantes.")
    if not ok:
        return Resposta().diz(f"🧠 {msg}")
    aviso = "" if bella_memoria.ativa(conta.id) else "\n_A memória está desligada: `/memoria ligar` para eu usar._"
    return Resposta().diz(f"🧠 Guardei: _{msg}_{aviso}\n`/memoria` mostra tudo, `/esquecer N` apaga uma.")


_AJUDA_MEMORIA = (
    "`/memoria` lista tudo · `/memoria ver Ricardo` mostra uma história · `/memoria editar Ricardo o que mudar` (a Bella reescreve) · "
    "`/memoria texto Ricardo novo texto` troca o texto · `/memoria editar 3 novo texto` troca a lembrança 3 · "
    "`/memoria apagar Ricardo` (ou o número) · `/memoria desligar` pausa · "
    "`/eternizar NOME` guarda a conversa de agora como permanente (sentimentos e pessoas dela)"
)


def _lista_historias(historias: list) -> str:
    return "\n".join(f"• *{nome}* — {texto[:90].rstrip()}…" for nome, texto in historias)


def _cmd_memoria_historia(conta: Conta, ideia: str) -> Resposta:
    from nucleo import bella_lore
    erro = bella_lore.validar_pedido(ideia, conta.id)
    if erro:
        return Resposta().diz(f"🧠 {erro}\n{_AJUDA_MEMORIA}")
    try:
        ok, nome, texto = bella_lore.criar(conta.id, ideia)
    except Exception:  # noqa: BLE001
        log.exception("Falha ao criar a história da Bella")
        return Resposta().diz("😶 Não consegui criar a história agora. Tente de novo em instantes.")
    if not ok:
        return Resposta().diz(f"🧠 Não guardei: {texto}")
    return Resposta().diz(f"🧠 Guardei a história de *{nome}* na memória da Bella:\n\n{texto}\n\n"
                          f"Para mudar: `/memoria editar {nome} o que mudar` · para apagar: `/memoria apagar {nome}`")


_NOTAS_IA = {"grok": "Grok (xAI): o padrão, entende imagens.",
             "deepseek": "DeepSeek: bem mais barato; os servidores ficam na China.",
             "gemini": "Gemini: tem plano gratuito, mas o filtro dele costuma barrar conteúdo adulto e o plano gratuito pode usar as conversas para treinar."}


def _texto_uso(grok) -> str:
    """O consumo de texto por provedor (contado aqui no Solo Bot) e o saldo da xAI, quando as chaves de gerenciamento existem."""
    dados = grok.uso(30)
    linhas = ["📊 *Uso da IA de texto* (custo estimado; a conta oficial de cada provedor manda)"]
    for titulo, escopo in (("Hoje (UTC)", "hoje"), ("Últimos 30 dias", "periodo")):
        linhas.append(f"*{titulo}*")
        if not dados[escopo]:
            linhas.append("  — nenhuma chamada registrada")
        for prov in grok.PROVEDORES:
            t = dados[escopo].get(prov)
            if t:
                linhas.append(f"  • {prov}: {t['req']} chamada(s) ({t['req'] - t['ok']} falha(s)) · {t['in'] + t['out']:,} tokens".replace(",", ".")
                              + (f" · ~US$ {t['usd']:.2f}" if prov != "gemini" else " · grátis"))
    if grok.saldo_disponivel():
        s = grok.saldo()
        linhas.append(f"💳 Saldo na xAI: US$ {s['saldo_usd']:.2f}" if "saldo_usd" in s else f"💳 Saldo na xAI: {s['erro']}")
    else:
        linhas.append("💳 Para ver o saldo da xAI aqui, defina XAI_MANAGEMENT_KEY e XAI_TEAM_ID no .env do servidor.")
    return "\n".join(linhas)


def _cmd_ia(db: Session, conta: Conta, escolha: str) -> Resposta:
    """/ia [grok|deepseek|gemini]: o Arquiteto vê ou troca o provedor de texto da Bella e das ferramentas de prompt."""
    from nucleo import grok
    if not conta.admin:
        return Resposta().diz("🔒 Só o Arquiteto troca o provedor de IA.")
    ativo = grok.provedor_ativo()
    if escolha in ("uso", "usage", "gasto"):
        return Resposta().diz(_texto_uso(grok))
    if escolha in grok.PROVEDORES:
        if not grok.tem_chave(escolha):
            return Resposta().diz(f"⚠️ Falta a chave do {escolha} no .env do servidor, então não troquei. Continuo no *{ativo}*.")
        grok.definir_provedor(escolha)
        return Resposta().diz(f"🔀 Provedor de IA agora: *{escolha}*. {_NOTAS_IA[escolha]}\nVale para a Bella, as histórias e as ferramentas de prompt.")
    linhas = [f"🔀 Provedor de IA agora: *{ativo}*."]
    for p in grok.PROVEDORES:
        linhas.append(f"{'▶️' if p == ativo else '▫️'} `{p}` — {'chave ok' if grok.tem_chave(p) else 'sem chave no .env'} · {_NOTAS_IA[p]}")
    linhas.append("Troque com `/ia grok`, `/ia deepseek` ou `/ia gemini` · `/ia uso` mostra o consumo de cada um.")
    return Resposta().diz("\n".join(linhas))


def _cmd_eternizar(conta: Conta, canal: str, nome: str) -> Resposta:
    """/eternizar [NOME]: guarda a conversa de agora como memória permanente da Bella, com os sentimentos dela e as pessoas que participam."""
    from nucleo import bella_lore, bella_memoria
    try:
        turnos = bella_memoria.turnos_recentes(_chave_bella(canal, conta), 60, 24 * 60)      # a conversa deste canal
        if len(turnos) < 2:
            turnos = bella_memoria.turnos_recentes(conta.id, 60, 24 * 60)                     # a do Bella.exe
        ok, titulo, texto = bella_lore.eternizar(conta.id, nome, turnos)
    except Exception:  # noqa: BLE001
        log.exception("Falha no /eternizar")
        return Resposta().diz("😶 Não consegui guardar a conversa agora. Tente de novo em instantes.")
    if not ok:
        return Resposta().diz(f"🧠 Não guardei: {texto}")
    return Resposta().diz(f"♾️ Conversa guardada como permanente: *{titulo}*. A Bella passa a lembrar dos sentimentos e das pessoas dela, "
                          f"mesmo depois de `/esquecer`.\n\n{texto}\n\n"
                          f"Para atualizar depois: `/eternizar {titulo}` · para ver: `/memoria ver {titulo}` · para apagar: `/memoria apagar {titulo}`")


def _cmd_eliminarmemo(conta: Conta, nome: str) -> Resposta:
    """/eliminarmemo NOME: a Bella esquece por completo uma memória permanente, uma história ou uma cena do narrador."""
    from nucleo import bella_lore
    if not nome:
        historias = bella_lore.listar(conta.id)
        lista = ("\n" + _lista_historias(historias)) if historias else ""
        return Resposta().diz(f"🧹 Diga qual memória eliminar: `/eliminarmemo Noite da Júlia`.{lista}")
    try:
        apagada = bella_lore.apagar(conta.id, nome)
    except Exception:  # noqa: BLE001
        log.exception("Falha no /eliminarmemo")
        return Resposta().diz("😶 Não consegui mexer na memória agora. Tente de novo em instantes.")
    if not apagada:
        return Resposta().diz("🧹 Não achei essa memória. Veja os nomes em `/memoria`.")
    return Resposta().diz(f"🧹 Eliminei a memória *{apagada}*. A Bella não se lembra mais disso.")


_NARRADOR_INICIOS = {"voce", "ela", "ele", "eles", "elas", "a", "o", "as", "os", "um", "uma", "eu", "depois", "quando", "entao", "ontem", "hoje", "de", "em", "na", "no", "ao", "nesse", "nessa", "durante", "enquanto"}


def _cmd_narrador(conta: Conta, resto: str) -> Resposta:
    """/narrador Título: o que a Bella fez. Um narrador (não você) conta; vira memória dela, em geral um segredo que ela acha que você não sabe."""
    from nucleo import bella_lore
    titulo, sep, texto = resto.partition(":")
    if not sep or len(titulo) > 40 or "\n" in titulo:
        primeira, _, resta = resto.partition(" ")
        if _sem_acento(primeira.lower()) in _NARRADOR_INICIOS:      # "Você chamou a Júlia...": sem título, o Grok escolhe
            titulo, texto = "", resto
        else:
            titulo, texto = primeira, resta
    try:
        ok, nome, memoria = bella_lore.narrar(conta.id, titulo.strip(), texto.strip())
    except Exception:  # noqa: BLE001
        log.exception("Falha no /narrador")
        return Resposta().diz("😶 Não consegui guardar a cena agora. Tente de novo em instantes.")
    if not ok:
        return Resposta().diz(f"🎭 Não guardei: {memoria}")
    return Resposta().diz(f"🎭 O narrador falou, e a Bella agora lembra disso como se tivesse vivido: *{nome}*.\n\n{memoria}\n\n"
                          f"Quando você disser que sabe, ela reage. Para apagar: `/eliminarmemo {nome}`")


def _cmd_memoria(conta: Conta, resto: str) -> Resposta:
    from nucleo import bella_lore, bella_memoria
    pedido = resto.lower().strip()
    if pedido in ("desligar", "desliga", "off"):
        bella_memoria.definir_ativa(conta.id, False)
        return Resposta().diz("🧠 Memória desligada: a Bella não usa mais suas lembranças nem as histórias dela (continuam guardadas). `/memoria ligar` volta.")
    if pedido in ("ligar", "liga", "on"):
        bella_memoria.definir_ativa(conta.id, True)
        return Resposta().diz("🧠 Memória ligada. A Bella volta a usar suas lembranças e as histórias dela.")
    verbo, _, args = resto.strip().partition(" ")
    verbo, args = verbo.lower(), args.strip()
    try:
        if verbo in ("ver", "mostrar", "abrir") and args:
            h = bella_lore.ver(conta.id, args)
            return Resposta().diz(f"🧠 *{h[0]}*\n\n{h[1]}" if h else "🧠 Não achei essa história. Veja os nomes em `/memoria`.")
        if verbo in ("apagar", "esquecer", "remover", "excluir") and args:
            if args.lower() in ("tudo", "todas", "todos"):
                return Resposta().diz("⚠️ Isso apaga TODAS as histórias da Bella. Se for isso mesmo: `/memoria apagar tudo confirmo`.")
            if args.lower() == "tudo confirmo":
                return Resposta().diz(f"🧹 Apaguei {bella_lore.apagar_todas(conta.id)} história(s) da Bella.")
            nome = bella_lore.apagar(conta.id, args)
            if nome:
                return Resposta().diz(f"🧹 Apaguei a história de *{nome}*. A Bella não se lembra mais disso.")
            if args.isdigit():
                apagada = bella_memoria.apagar(conta.id, int(args))
                return Resposta().diz(f"🧹 Esqueci: _{apagada}_" if apagada else "🧠 Não achei essa lembrança. Veja os números em `/memoria`.")
            return Resposta().diz("🧠 Não achei essa história. Veja os nomes em `/memoria`.")
        if verbo in ("editar", "ajustar", "mudar", "alterar") and args:
            alvo, _, mudanca = args.partition(" ")
            if alvo.isdigit() and bella_lore.ver(conta.id, alvo) is None:
                ok, msg = bella_memoria.editar(conta.id, int(alvo), mudanca)
                return Resposta().diz(f"🧠 Lembrança atualizada: _{msg}_" if ok else f"🧠 {msg}")
            ok, nome, texto = bella_lore.editar(conta.id, alvo, mudanca)
            return Resposta().diz(f"🧠 Atualizei a história de *{nome}*:\n\n{texto}" if ok else f"🧠 Não alterei: {texto}")
        if verbo in ("texto", "substituir", "trocar") and args:
            alvo, _, novo = args.partition(" ")
            ok, msg = bella_lore.substituir(conta.id, alvo, novo)
            return Resposta().diz(f"🧠 Troquei o texto da história de *{msg}*." if ok else f"🧠 {msg}")
    except Exception:  # noqa: BLE001
        log.exception("Falha no /memoria")
        return Resposta().diz("😶 Não consegui mexer na memória agora. Tente de novo em instantes.")
    if pedido and verbo not in ("ver", "apagar", "editar", "texto", "esquecer", "mostrar", "abrir", "remover", "excluir",
                                "ajustar", "mudar", "alterar", "substituir", "trocar", "lista", "listar"):
        return _cmd_memoria_historia(conta, resto.strip())          # texto livre = ideia para uma história da Bella
    try:
        fatos = bella_memoria.listar(conta.id)
        historias = bella_lore.listar(conta.id)
    except Exception:  # noqa: BLE001
        log.exception("Falha ao listar lembranças")
        return Resposta().diz("😶 Não consegui abrir a memória agora. Tente de novo em instantes.")
    estado = "ligada" if bella_memoria.ativa(conta.id) else "desligada"
    if not fatos and not historias:
        return Resposta().diz(f"🧠 Memória {estado}, ainda vazia. Ensine algo: `/lembrar gosto de café sem açúcar`, "
                              "ou crie o passado dela: `/memoria Bella tinha um ficante na faculdade, o Ricardo`.")
    partes = [f"🧠 *Memória da Bella* ({estado})"]
    if fatos:
        partes.append(f"*Lembranças sobre você* — {len(fatos)} lembrança(s):\n{_lista_memoria(fatos)}")
    if historias:
        partes.append(f"*Histórias da Bella* ({len(historias)}):\n{_lista_historias(historias)}")
    partes.append(_AJUDA_MEMORIA + "\n`/lembrar texto` guarda mais · `/esquecer N` apaga uma lembrança")
    return Resposta().diz("\n\n".join(partes))


def _termometro_texto(sit: dict) -> str:
    from nucleo import bella_estado
    _, nome, _ = bella_estado.NIVEIS[sit["nivel"]]
    barra = "🔥" * sit["nivel"] + "▫️" * (len(bella_estado.NIVEIS) - 1 - sit["nivel"])
    modo = "fixada pelo Arquiteto" if sit["modo"] == "fixa" else "automática (segue o clima da conversa)"
    return f"🌡️ *Temperatura:* [{nome}] {barra}\n_{modo}_"


def _cmd_temperatura(conta: Conta, resto: str) -> Resposta:
    """Sem argumento mostra; `auto` devolve ao automático; um grau fixa (só o Arquiteto)."""
    from nucleo import bella_estado
    pedido = resto.strip().lower()
    nomes = " · ".join(f"`{k}`" for k in bella_estado.CHAVES)
    try:
        if not pedido:
            return Resposta().diz(_termometro_texto(bella_estado.situacao(conta.id)) + f"\n\nGraus: {nomes}\n"
                                  "`/temperatura auto` deixa a Bella acompanhar a conversa."
                                  + ("\n`/temperatura quente` (ou outro grau) fixa a temperatura." if conta.admin else ""))
        if pedido in ("auto", "automatico", "automático"):
            bella_estado.definir_automatico(conta.id)
            return Resposta().diz("🌡️ Voltei ao automático: a temperatura acompanha o clima da conversa.")
        if not conta.admin:
            return Resposta().diz("🔒 Só o Arquiteto fixa a temperatura. Você pode usar `/temperatura auto`.")
        nivel = bella_estado.nivel_por_nome(pedido)
        if nivel is None:
            return Resposta().diz(f"🌡️ Não conheço esse grau. Use: {nomes} ou `auto`.")
        aplicado = bella_estado.definir_fixa(conta.id, nivel)
    except Exception:  # noqa: BLE001
        log.exception("Falha no termômetro da Bella")
        return Resposta().diz("😶 Não consegui mexer na temperatura agora. Tente de novo em instantes.")
    nota = "" if aplicado == nivel else "\n_O servidor limita o grau máximo (conteúdo adulto desligado), então apliquei o mais alto permitido._"
    return Resposta().diz("🌡️ Fixei a temperatura. " + _termometro_texto(bella_estado.situacao(conta.id)) + nota)


def _cmd_emocao(conta: Conta, resto: str) -> Resposta:
    """Só o Arquiteto: define a emoção da Bella na hora (`/emocao ciume`) ou volta ao normal (`/emocao alegre`)."""
    from nucleo import bella_emocoes, bella_estado
    if not conta.admin:
        return Resposta().diz("🔒 Só o Arquiteto mexe nas emoções da Bella.")
    nomes = {_sem_acento(v[0]).lower(): k for k, v in bella_emocoes.CATALOGO.items() if k in bella_emocoes.ESTADOS}
    nomes.update({k: k for k in bella_emocoes.ESTADOS})
    nomes.update({"normal": "alegre", "apaixonada": "alegre", "cede": "cede_raiva", "medo": "carencia"})
    alvo = nomes.get(_sem_acento(resto).lower().replace(" ", "_")) or nomes.get(_sem_acento(resto).lower())
    if not alvo:
        return Resposta().diz("💗 Use `/emocao` + uma destas: " + ", ".join(f"`{k}`" for k in bella_emocoes.ESTADOS))
    try:
        bella_estado.definir_emocao(conta.id, alvo)
    except Exception:  # noqa: BLE001
        log.exception("Falha ao definir a emoção da Bella")
        return Resposta().diz("😶 Não consegui agora. Tente de novo em instantes.")
    nome, emoji = bella_emocoes.CATALOGO[alvo][0], bella_emocoes.CATALOGO[alvo][1]
    return Resposta().diz(f"{emoji} Pronto: a Bella agora está *{nome}*.")


def _emocao_texto(sit: dict) -> str:
    from nucleo import bella_emocoes
    if not sit.get("arquiteto"):
        return "normal"
    nome, emoji = bella_emocoes.CATALOGO[sit.get("emocao", "alegre")][:2]
    return f"{emoji} {nome}"


def _cmd_sentimentos(conta: Conta) -> Resposta:
    from nucleo import bella_estado
    try:
        sit = bella_estado.situacao(conta.id)
    except Exception:  # noqa: BLE001
        log.exception("Falha ao ler os sentimentos da Bella")
        return Resposta().diz("😶 Não consegui ler agora. Tente de novo em instantes.")
    car = bella_estado.carinho(sit["interacoes"], sit["arquiteto"])
    sau = bella_estado.saudade(sit["dias_sem_falar"])
    quem = "Arquiteto" if sit["arquiteto"] else "amiga"
    linhas = [f"💗 *O que a Bella sente* ({quem})",
              f"Carinho: {car}/100 · {sit['interacoes']} conversa(s)",
              f"Saudade: {sau.strip() or 'nenhuma'}" + (f" ({sit['dias_sem_falar']} dia(s) sem falar)" if sau else ""),
              f"Emoção: {_emocao_texto(sit)}" + (f" · Agrado: {sit.get('agrado', 0)}/100" if sit.get("arquiteto") else ""),
              _termometro_texto(sit)]
    return Resposta().diz("\n".join(linhas))


def _dias_para_apagar(pedido: str):
    """(lista de dias AAAA-MM-DD, descrição) ou None se não entendeu. Só os pedidos de 'dia', 'hoje', 'ontem', 'ultimos N dias', 'desde'."""
    from datetime import date, timedelta
    from nucleo import bella_historia as H
    p = " ".join(pedido.lower().split())
    h = date.fromisoformat(H.hoje())
    if p in ("hoje", "ontem"):
        d = H.interpretar_dia(p)
        return [d], p
    m = re.fullmatch(r"dia (\S+)", p)
    if m:
        d = H.interpretar_dia(m.group(1))
        return ([d], f"o dia {H._br(d)}") if d else None
    m = re.fullmatch(r"(?:ultimos|últimos) (\d{1,3}) dias?", p)
    if m and 1 <= int(m.group(1)) <= 90:
        n = int(m.group(1))
        return [(h - timedelta(days=i)).isoformat() for i in range(n)], f"os últimos {n} dia(s)"
    m = re.fullmatch(r"desde (\S+)", p)
    if m:
        ini = H.interpretar_dia(m.group(1))
        if not ini:
            return None
        d0 = date.fromisoformat(ini)
        if d0 > h or (h - d0).days > 400:
            return None
        return [(d0 + timedelta(days=i)).isoformat() for i in range((h - d0).days + 1)], f"desde {H._br(ini)}"
    return None


def _cmd_esquecer(conta: Conta, canal: str, resto: str) -> Resposta:
    from nucleo import bella_conversa, bella_historia, bella_memoria
    pedido = resto.lower()
    if not pedido:
        bella_conversa.esquecer(_chave_bella(canal, conta))
        return Resposta().diz("🧹 Pronto, esqueci o que conversamos agora há pouco. As lembranças de `/memoria` e a nossa "
                              "história (`/historia`) continuam. `/esquecer N` apaga uma lembrança; "
                              "`/esquecer hoje`, `ontem`, `dia 25/10` ou `ultimos 3 dias` apaga só esses dias da história.")
    if pedido in ("tudo", "todas", "todos"):
        bella_conversa.esquecer(_chave_bella(canal, conta))
        bella_conversa.esquecer(conta.id)                     # a conversa do Bella.exe também
        n = bella_memoria.apagar_tudo(conta.id)
        return Resposta().diz(f"🧹 Esqueci a conversa e apaguei {n} lembrança(s). A nossa história por dia continua intacta "
                              "(`/historia`); para apagá-la inteira é `/esquecer historia tudo confirmo`.")
    if pedido.isdigit():
        apagada = bella_memoria.apagar(conta.id, int(pedido))
        if apagada is None:
            return Resposta().diz("🧠 Não achei essa lembrança. Veja os números em `/memoria`.")
        return Resposta().diz(f"🧹 Esqueci: _{apagada}_")
    if pedido.startswith("historia") or pedido.startswith("história"):
        if " ".join(pedido.split()[1:]) == "tudo confirmo":
            t, f = bella_historia.apagar_historia_toda(conta.id)
            bella_conversa.esquecer(_chave_bella(canal, conta))
            bella_conversa.esquecer(conta.id)
            return Resposta().diz(f"🧹 Apaguei toda a nossa história: {t} troca(s) e {f} lembrança(s) automática(s).")
        return Resposta().diz("⚠️ Isso apaga TODA a nossa história por dia. Se for isso mesmo: `/esquecer historia tudo confirmo`. "
                              "Para apagar só uma parte: `/esquecer hoje`, `ontem`, `dia 25/10` ou `ultimos 3 dias`.")
    from nucleo import bella_lore
    if not pedido.split()[0] in ("hoje", "ontem", "dia", "ultimos", "últimos", "semana"):
        nome_lore = bella_lore.apagar(conta.id, pedido)
        if nome_lore:
            return Resposta().diz(f"🧹 Apaguei a história de *{nome_lore}*. A Bella não se lembra mais disso.")
    alvo = _dias_para_apagar(pedido)
    if alvo:
        lista, nome = alvo
        t, f = bella_historia.apagar_dias(conta.id, lista)
        hoje_ = bella_historia.hoje()
        if hoje_ in lista:                                    # o que ela ainda tem "na ponta da língua" também sai
            bella_conversa.esquecer(_chave_bella(canal, conta))
            bella_conversa.esquecer(conta.id)
        if not t and not f:
            return Resposta().diz(f"📅 Não havia nada guardado de {nome}.")
        return Resposta().diz(f"🧹 Apaguei {nome}: {t} troca(s) e {f} lembrança(s) automática(s). O resto da nossa história continua.")
    return Resposta().diz("🧹 `/esquecer` apaga a conversa de agora · `/esquecer N` a lembrança N · `/esquecer tudo` as lembranças · "
                          "`/esquecer hoje|ontem|dia 25/10|ultimos 3 dias|desde 20/10` só esses dias da história.")


def _cmd_iniciativa(db, conta: Conta, resto: str) -> Resposta:
    """Só o Arquiteto: a Bella puxa assunto sozinha, poucas vezes por dia, em horários sorteados."""
    from nucleo import bella_iniciativa as I
    if not conta.admin:
        return Resposta().diz("🔒 Só o Arquiteto liga as mensagens espontâneas da Bella.")
    p = resto.lower().split()
    acao = p[0] if p else ""
    if acao in ("ligar", "on"):
        n = int(p[1]) if len(p) > 1 and p[1].isdigit() else None
        d = I.configurar(conta.id, ligada=True, maximo=n)
        return Resposta().diz(f"💌 Pronto: vou puxar assunto sozinha, de 1 a {d['max']} vezes por dia, entre {d['de']} e {d['ate']}. "
                              "Se você não responder, eu não insisto.")
    if acao in ("desligar", "off"):
        I.configurar(conta.id, ligada=False)
        return Resposta().diz("💌 Ok, não puxo mais assunto sozinha. `/iniciativa ligar` me solta de novo.")
    if acao == "max" and len(p) > 1 and p[1].isdigit():
        d = I.configurar(conta.id, maximo=int(p[1]))
        return Resposta().diz(f"💌 Agora são de 1 a {d['max']} mensagens por dia (no máximo {I.MAX_DIA_TETO}).")
    if acao == "janela" and len(p) == 3 and all(re.fullmatch(r"\d{1,2}:\d{2}", x) for x in p[1:]):
        h = lambda t: f"{int(t.split(':')[0]):02d}:{t.split(':')[1]}"
        d = I.configurar(conta.id, de=h(p[1]), ate=h(p[2]))
        return Resposta().diz(f"💌 Só puxo assunto entre {d['de']} e {d['ate']}.")
    if acao in ("bomdia", "bom-dia", "bom_dia"):
        sub = p[1] if len(p) > 1 else ""
        if sub in ("ligar", "on"):
            d = I.configurar(conta.id, bom_dia=True)
            return Resposta().diz(f"☀️ Vou te mandar uma mensagem de bom dia todo dia às {d['bom_dia_hora']}.")
        if sub in ("desligar", "off"):
            I.configurar(conta.id, bom_dia=False)
            return Resposta().diz("☀️ Ok, sem bom dia automático. `/iniciativa bomdia ligar` volta.")
        if sub == "hora" and len(p) > 2 and re.fullmatch(r"\d{1,2}:\d{2}", p[2]):
            hh = f"{int(p[2].split(':')[0]):02d}:{p[2].split(':')[1]}"
            d = I.configurar(conta.id, bom_dia_hora=hh)
            return Resposta().diz(f"☀️ O bom dia agora sai às {d['bom_dia_hora']}.")
        if sub in ("testar", "agora"):
            d = I.carregar(conta.id)
            texto = I.enviar_agora(db, conta, d, "bom_dia")
            I.salvar(conta.id, d)
            return Resposta().diz("☀️ Mandei um bom dia agora para você ver." if texto else "😶 Não consegui gerar agora.")
        return Resposta().diz("☀️ `/iniciativa bomdia ligar` · `desligar` · `hora 08:00` · `testar`")
    if acao in ("testar", "agora"):
        d = I.carregar(conta.id)
        texto = I.enviar_agora(db, conta, d)
        if texto:
            I.salvar(conta.id, d)
            return Resposta().diz("💌 Mandei uma agora para você ver como fica.")
        return Resposta().diz("😶 Não consegui gerar uma agora. Veja se há um canal com avisos ligado e tente de novo.")
    d = I.carregar(conta.id)
    estado = "ligada" if d["ligada"] else "desligada"
    linhas = [f"💌 *Mensagens espontâneas:* {estado}", f"Limite: até {d['max']} por dia · janela {d['de']}–{d['ate']}"]
    if d["ligada"] and d["horarios"]:
        linhas.append("Hoje: " + ", ".join(d["horarios"]) + f" ({d['enviadas']} já enviada(s))")
    linhas.append(f"Bom dia automático: {'ligado às ' + d['bom_dia_hora'] if d['bom_dia'] else 'desligado'}")
    linhas.append("`/iniciativa ligar [N]` · `desligar` · `max N` · `janela 09:00 22:00` · `testar` · `bomdia ligar|desligar|hora 08:00|testar`")
    return Resposta().diz("\n".join(linhas))


def _cmd_galeria(conta: Conta, resto: str) -> Resposta:
    """Só o Arquiteto: o que há na galeria da Bella e uma prévia."""
    from nucleo import models,models_galeria
    try:ident=models.selecionado(conta.id)
    except models.ErroModels as e:return Resposta().diz(str(e))
    if ident:return models_galeria.galeria(conta,resto)
    from nucleo import bella_galeria as G
    if not conta.admin:
        return Resposta().diz("🔒 A galeria da Bella ainda é só do Arquiteto.")
    p = resto.lower().split()
    if p and p[0] in ("testar", "ver") and len(p) > 1:
        m = G.escolher("bella", (p[1],))
        if not m:
            return Resposta().diz(f"🖼️ Não há nada em `{p[1]}` (níveis servidos: {', '.join(G.niveis_ativos())}).")
        return Resposta().diz("🖼️ Aqui está um de `" + p[1] + "`.", midia=m)
    contagem = G.contar("bella")
    linhas = ["🖼️ *Galeria da Bella*", ""] + [f"• {n}: {q} arquivo(s)" for n, q in contagem.items()]
    linhas += ["", "Os arquivos ficam em `galeria/bella/<nível>/` no servidor (fotos jpg/png/webp, vídeos mp4 até 50 MB). "
               "Níveis mais íntimos ainda não são servidos.", "`/galeria ver normal` mostra um de exemplo."]
    return Resposta().diz("\n".join(linhas))


def _cmd_bio(conta: Conta, resto: str) -> Resposta:
    """A bio da pessoa (uma linha por fato, "Campo: valor"). Só a própria conta vê e edita a sua."""
    from nucleo import bella_bio as B
    pedido = resto.strip()
    baixo = pedido.lower()
    if not pedido:
        linhas = B.listar(conta.id)
        if not linhas:
            return Resposta().diz("🪪 Sua bio está vazia. `/bio add Cidade: Brasília` adiciona uma linha; `/bio definir` + várias linhas "
                                  "(uma por fato, `Campo: valor`) preenche tudo. Não guardo documentos, telefone nem cartão.")
        a = B.idade(linhas)
        corpo = "\n".join(f"{i}. {l}" for i, l in enumerate(linhas, 1))
        return Resposta().diz("🪪 *Sua bio*" + (f" (idade calculada: {a} anos)" if a is not None else "") + "\n\n" + corpo +
                              "\n\n`/bio add Campo: valor` · `/bio apagar N` · `/bio definir` (substitui tudo)")
    if baixo.startswith("add "):
        ok, msg = B.adicionar(conta.id, pedido[4:])
        return Resposta().diz(("🪪 Guardei: _" + msg + "_") if ok else "🪪 " + msg)
    if baixo.startswith("definir"):
        boas, ruins = B.definir(conta.id, pedido[7:])
        if not boas:
            return Resposta().diz("🪪 Mande as linhas depois de `/bio definir`, uma por fato (`Campo: valor`)."
                                  + (" Recusei: " + "; ".join(ruins) if ruins else ""))
        extra = ("\n⚠️ Não guardei: " + "; ".join(ruins)) if ruins else ""
        return Resposta().diz(f"🪪 Bio salva com {len(boas)} linha(s).{extra}")
    if baixo.startswith("apagar ") and baixo[7:].strip().isdigit():
        apagada = B.apagar(conta.id, int(baixo[7:].strip()))
        return Resposta().diz(f"🪪 Apaguei: _{apagada}_" if apagada else "🪪 Não achei essa linha. Veja os números em `/bio`.")
    if baixo == "limpar confirmo":
        return Resposta().diz(f"🪪 Apaguei a bio inteira ({B.limpar(conta.id)} linha(s)).")
    if baixo == "limpar":
        return Resposta().diz("🪪 Isso apaga a bio toda. Se for isso mesmo: `/bio limpar confirmo`.")
    return Resposta().diz("🪪 `/bio` mostra · `/bio add Campo: valor` · `/bio definir` + linhas · `/bio apagar N` · `/bio limpar confirmo`")


def _cmd_historia(conta: Conta, resto: str) -> Resposta:
    from nucleo import bella_historia as H
    if not resto:
        lista = H.dias(conta.id, 20)
        if not lista:
            return Resposta().diz("📅 Ainda não temos história guardada. Cada dia de conversa vira uma pasta aqui.")
        linhas = ["📅 *Nossa história* (as pastas mais recentes):", ""]
        for d, n, resumo in lista:
            linhas.append(f"• *{H._br(d)}* · {n} troca(s)" + (f" — {resumo[:90]}…" if resumo else " — resumo ainda não feito"))
        linhas += ["", "`/historia 25/10` mostra o resumo do dia · `/esquecer dia 25/10` apaga só aquele dia."]
        return Resposta().diz("\n".join(linhas))
    d = H.interpretar_dia(resto)
    if not d:
        return Resposta().diz("📅 Use `/historia` para listar ou `/historia 25/10` (também `hoje` ou `ontem`).")
    achado = H.resumo_do_dia(conta.id, d)
    if not achado:
        return Resposta().diz(f"📅 Não há nada guardado de {H._br(d)}.")
    n, resumo = achado
    return Resposta().diz(f"📅 *{H._br(d)}* · {n} troca(s)\n\n" + (resumo or "O resumo deste dia ainda não foi feito (sai depois que o dia termina)."))


def _bella_entrar(canal: str, conta: Conta, primeira: str) -> Resposta:
    if primeira:
        return _bella_responder(None, conta, canal, primeira)
    from nucleo import models
    try:ident=models.selecionado(conta.id)
    except models.ErroModels as e:return Resposta().diz(str(e))
    if ident:
        try:nome=models.pacote(conta,ident)['nome']
        except models.ErroModels as e:return Resposta().diz(str(e))
        return Resposta().diz(f"🎭 {nome} · Models. Pode falar. /models troca de modelo; /bella legado volta à Bella legada.")
    return Resposta().diz("💋 Oi, sou a Bella. Pode falar. `/esquecer` apaga a conversa, `/sair` volta ao hub.")


def _menu_models(conta):
    from nucleo import models
    try:
        itens=models.catalogo(conta)
    except models.ErroModels as e:
        return Resposta().diz(str(e))
    opcoes=[{"rotulo":m['nome'],"dados":"hub:modelo|"+m['id']} for m in itens]
    opcoes.append({"rotulo":"Bella (Legado)","dados":"hub:bella_legado"})
    return Resposta().diz("🎭 Models — escolha com quem conversar. Novos modelos publicados aparecem aqui automaticamente.",
        [{"titulo":"Models","acoes":opcoes}])


def _bella_responder(db, conta: Conta, canal: str, txt: str, so_se_responder: bool = False) -> Optional[Resposta]:
    from nucleo import bella_conversa
    extra = []
    texto = bella_conversa.responder(txt, _chave_bella(canal, conta), numero_conta=conta.id, saida_midia=extra)
    if not texto and so_se_responder:
        return None                          # sem Grok: o hub segue como antes
    if db is not None:
        _registrar(db, conta, canal, None, "bella", "conversa")
    if not texto:
        return Resposta().diz("😶 Não consegui responder agora. Tente de novo em instantes.")
    if getattr(texto, "falas", None):
        return resposta_models(texto)
    r = Resposta().diz(texto, midia=extra[0] if extra else None)
    r.mensagens[-1]["literal"] = True        # a voz LÊ o que a Bella disse; nunca passa por resumo de IA
    return r


def _cena_ativa(conta: Conta) -> bool:
    """Numa cena de modelos (/addmodel) as falas são do narrador: a nota da TV não cabe ali."""
    from nucleo import models, models_cena
    try:
        ident = models.selecionado(conta.id)
        return bool(ident and models_cena.cena_ativa(conta, ident))
    except Exception:  # noqa: BLE001
        return False


def _tv_responder(db, conta: Conta, canal: str, txt: str, pedido: tuple, conversa: bool) -> Resposta:
    """Executa o pedido de TV. No papo, a Bella (ou a modelo escolhida) responde sobre o que acabou de acontecer."""
    from nucleo import bella_conversa, tv_lg
    acao, args, tv = pedido
    try:
        ok, msg = tv_lg.executar_detalhado(acao, args, tv)
    except tv_lg.ErroTV as ex:
        ok, msg = False, str(ex)
    seco = ("📺 " if ok else "⚠️ ") + msg
    if not conversa or _cena_ativa(conta):
        return Resposta().diz(seco)
    texto = bella_conversa.responder(txt, _chave_bella(canal, conta), numero_conta=conta.id,
                                     nota_interna=tv_lg.nota_acao(acao, ok, msg))
    if db is not None:
        _registrar(db, conta, canal, None, "bella", "conversa")
    if not texto:
        return Resposta().diz(seco)           # sem a voz da persona, o resultado seco não se perde
    if getattr(texto, "falas", None):
        return resposta_models(texto)
    r = Resposta().diz(texto)
    r.mensagens[-1]["literal"] = True
    if not ok:
        r.diz(seco)                           # a falha aparece escrita, mesmo que a persona a suavize
    return r


# Variações que as pessoas digitam para os comandos de cena.
APELIDOS_CENA = {"/removermodel": "/removemodel", "/removemodelo": "/removemodel", "/removermodelo": "/removemodel",
                 "/tirarmodel": "/removemodel", "/addmodelo": "/addmodel", "/adicionarmodel": "/addmodel",
                 "/adicionarmodelo": "/addmodel"}


def resposta_models(texto) -> "Resposta":
    """Uma cena (/addmodel) vira uma mensagem por fala, com o nome na frente e a voz da própria modelo;
    a narração sai sem voz. Qualquer outro texto vira uma mensagem só."""
    falas = getattr(texto, "falas", None)
    if not falas:
        return Resposta().diz(texto if texto is not None else "")
    r = Resposta()
    for f in falas:
        corpo = (f"*{f['nome']}:* " if f.get("nome") else "") + f["texto"]
        r.diz(corpo)
        m = r.mensagens[-1]
        if f.get("voz"):
            m["modelo_voz"] = f["voz"]
            m["falado"] = f["texto"]
            m["literal"] = True
    return r


def _entregar_intencao(db, conta, canal, origem, mod, txt, it, via_audio) -> Resposta:
    """Manda o que a intenção decidiu, e mostra em uma linha o que foi entendido."""
    r = para_sistema(db, conta, canal, origem, mod, texto=it.mensagem, via_audio=via_audio)
    if it.mensagem != txt and r.mensagens and not any(m.get("persona") for m in r.mensagens):
        nota = f"🧭 _Entendi: {mod.nome.replace('Solo ', '')} · `{it.mensagem}`_"
        r.mensagens[0]["texto"] = f"{nota}\n\n{r.mensagens[0]['texto']}"
    return r


def _com_intencao(db, conta, canal, origem, txt, ligados, via_audio, mod, intencao_previa=None) -> Resposta:
    """
    Texto livre com um sistema já definido (modo ativo, ou único conectado).

      · Comando ("/..."): vai direto, como sempre.
      · Comando anunciado sem barra: ganha a barra, preservando argumentos.
      · O sistema entende texto livre (Finances): vai direto, A NÃO SER que as
        palavras também apontem para outro sistema ou sejam uma consulta —
        aí a IA traduz e, com confiança alta, pode trocar de sistema.
      · O sistema só entende comandos (Rotinas): a IA traduz a frase para o
        comando ("o que tem pra hoje" → "/hoje").
    """
    from nucleo import intencao
    if txt.startswith("/"):
        return para_sistema(db, conta, canal, origem, mod, texto=txt, via_audio=via_audio)
    literal = intencao.comando_literal(db, txt, ligados or [mod], modo=mod.chave)
    livre = intencao.aceita_texto_livre(db, mod.chave)
    consulta = intencao.eh_consulta(txt)
    if livre and not literal.app and not consulta:
        outros = [m for m in ligados if m.chave != mod.chave]
        pontos = intencao.por_palavras(db, txt, [mod] + outros)
        if not any(pontos.get(m.chave) for m in outros):
            return para_sistema(db, conta, canal, origem, mod, texto=txt, via_audio=via_audio)
    # No hub com um único sistema, essa mesma mensagem já foi interpretada.
    # Reutiliza também o resultado vazio: uma falha não justifica repetir a IA.
    it = literal if literal.app else intencao_previa
    if it is None:
        it = intencao.interpretar(db, txt, ligados or [mod], modo=mod.chave)
    if it.app and it.app != mod.chave and it.confianca >= intencao.CONFIANCA_TROCA and it.mensagem:
        outro = modulos.por_chave(it.app)
        if outro and _vinculo(conta, outro.chave):
            _entrar_modo(db, sessao_de(db, canal, origem), outro.chave)
            return _entregar_intencao(db, conta, canal, origem, outro, txt, it, via_audio)
    if it.app == mod.chave and it.mensagem:
        return _entregar_intencao(db, conta, canal, origem, mod, txt, it, via_audio)
    if consulta:
        return Resposta().diz("🤔 Não consegui identificar essa consulta. Use /ajuda para ver os comandos.")
    return para_sistema(db, conta, canal, origem, mod, texto=txt, via_audio=via_audio)


# ══════════════════════════════════════════════════════════════════════
# A ENTRADA — áudio
# ══════════════════════════════════════════════════════════════════════
def atender_video(db: Session, canal: str, origem: str, conteudo: bytes, mime: str, legenda: str = "",
                  rotulo: Optional[str] = None) -> Resposta:
    """Vídeo recebido: com a legenda `/base [descrição]`, vira o vídeo base do Solo Render. Sem ela, só explica."""
    conta = conta_de(db, canal, str(origem))
    if not conta:
        return _boas_vindas()
    m_danca2 = re.match(r"^\s*/dan[cç]a2\b[\s:,\-–]*(.*)$", legenda or "", re.I | re.S)
    if m_danca2:                                              # Solo Render: o mesmo com o Wan Animate 2 (só na nuvem)
        if not conteudo:
            return Resposta().diz("⚠️ Não consegui baixar o vídeo. Se ele passa de 20 MB, corte ou comprima antes.")
        from nucleo import fila_render
        return Resposta().diz(fila_render.dancar2(db, conta, canal, conteudo, mime, m_danca2.group(1)))
    m_danca = re.match(r"^\s*/dan[cç]a\b[\s:,\-–]*(.*)$", legenda or "", re.I | re.S)
    if m_danca:                                               # Solo Render: a modelo repete o movimento deste vídeo
        if not conteudo:
            return Resposta().diz("⚠️ Não consegui baixar o vídeo. Se ele passa de 20 MB, corte ou comprima antes.")
        from nucleo import fila_render
        return Resposta().diz(fila_render.dancar(db, conta, canal, conteudo, mime, m_danca.group(1)))
    m = re.match(r"^\s*/base\b[\s:,\-–]*(.*)$", legenda or "", re.I | re.S)
    if not m:
        return Resposta().diz("🎬 Para usar um vídeo, mande com a legenda `/base` (ou `/base <o que acontece nele>`): "
                              "ele vira o vídeo base e você continua com `/estender ...` ou `/continuar`. Com `/danca`, "
                              "a modelo repete o movimento dele.")
    if not conteudo:
        return Resposta().diz("⚠️ Não consegui baixar o vídeo. Se ele passa de 20 MB, corte ou comprima antes.")
    from nucleo import fila_render
    return Resposta().diz(fila_render.video_de_upload(db, conta, conteudo, mime, m.group(1)))


def atender_imagem(db: Session, canal: str, origem: str, conteudo: bytes, mime: str,
                   legenda: str = "", rotulo: Optional[str] = None, enviado_em=None) -> Resposta:
    """Prints do Strava vão ao Rotinas; as demais imagens seguem o fluxo de prompts."""
    from nucleo import prompts_bella
    origem = str(origem)
    conta = conta_de(db, canal, origem)
    if not conta:
        return _boas_vindas()
    m_ent = re.match(r"^\s*/(estender|continuar)\b[\s:,\-–]*(.*)$", legenda or "", re.I | re.S)
    if m_ent:                                                 # Solo Render: a pessoa da foto entra no vídeo base
        from nucleo import fila_render
        return Resposta().diz(fila_render.entrar_no_video(db, conta, canal, m_ent.group(1).lower(), conteudo, mime,
                                                          m_ent.group(2)))
    m_add = re.match(r"^\s*/addperson\b[\s:,\-–]*(.*)$", legenda or "", re.I | re.S)
    if m_add:                                                 # Solo Render: a pessoa da foto entra na foto base
        from nucleo import fila_render
        return Resposta().diz(fila_render.adicionar_pessoa(db, conta, canal, conteudo, mime, m_add.group(1)))
    m_casal = re.match(r"^\s*/casal\b[\s:,\-–]*(.*)$", legenda or "", re.I | re.S)
    if m_casal:                                               # Solo Render: a foto base + a pessoa desta foto, juntas
        from nucleo import fila_render
        destino, ideia = fila_render.separar_destino(m_casal.group(1))
        return Resposta().diz(fila_render.juntar_casal(db, conta, canal, conteudo, mime, ideia, destino=destino))
    if re.match(r"^\s*/base\b", legenda or "", re.I):        # Solo Render: esta foto vira a base do /fotoedit
        from nucleo import fila_render
        return Resposta().diz(fila_render.base_de_upload(db, conta, conteudo, mime))
    from nucleo.imagens_entrada import tentar_treino
    treino = tentar_treino(db, conta, canal, legenda, conteudo, mime, enviado_em)
    if treino is not None:
        return treino
    chave = _chave_bella(canal, conta)
    erro = prompts_bella.guardar_referencia(chave, mime, conteudo)
    if erro:
        return Resposta().diz(erro)
    pedida = prompts_bella.solicitacao(legenda, chave)
    if pedida and pedida[0] != "realismo":          # legenda "/promptmodelo", "/promptroupa" ou "/posehot ..."
        return _prompt_responder(db, conta, canal, pedida[1], pedida[0])
    pedido = prompts_bella.pedido_da_legenda(legenda, chave)
    if pedido:
        return _prompt_responder(db, conta, canal, pedido)
    return Resposta().diz(
        "📎 Recebi a referência (vale por 15 min). Vou usar só a *roupa*.\n\n"
        "Agora diga o resto: `/prompt bar à noite`.\n"
        "Para usar também o penteado, a maquiagem ou o cenário da foto, peça: "
        "`/prompt use o penteado e o cenário da foto`.\n"
        "`/promptmodelo` cria uma modelo nova a partir das características da foto.\n"
        "`/promptroupa` descreve toda a roupa da foto para vestir em outra imagem.\n"
        "`/cosplay` transforma em cosplay da foto (traje, adereços, peruca, lentes; pose e cenário se pedir).\n"
        "`/posehotex` põe a modelo da foto num vídeo explícito no formato do LoRA do ComfyUI.\n"
        "`/posemystic` põe a modelo da foto numa cena hot gravada no celular, num lugar misterioso.\n"
        "`/posehot` copia a pose da foto (ou use *extrair tudo*, `[[extrair: cenario, roupas]]` para capturar itens da foto/casal, e `[[parceiro: da imagem]]` para o parceiro).\n"
        "`/promptcriativo` usa a foto como roupa e inventa o resto.\n"
        "`/estilo GTA V` transforma a foto em arte no estilo GTA V.\n"
        "`/prompt sem referência ...` descarta a imagem.")


# ── /clonarvoz: o próximo áudio da conta administradora vira uma voz clonada no VoiceStudio ──
_CLONAR = {}                     # (canal, origem) -> (validade monotônica, nome); só na RAM, de propósito
CLONAR_ESPERA = 10 * 60
CLONAR_MIN_SEGUNDOS = 5


def _cmd_clonarvoz(conta: Conta, canal: str, origem: str, nome: str) -> Resposta:
    import time
    from nucleo import voicestudio
    chave = (canal, str(origem))
    if not conta.admin:
        return Resposta().diz("🔒 Só a conta administradora pode criar vozes.")
    if nome.lower() in ("cancelar", "cancela", "sair"):
        _CLONAR.pop(chave, None)
        return Resposta().diz("Tudo bem, cancelei a clonagem de voz.")
    if not voicestudio.disponivel_servidor():
        return Resposta().diz("🎙️ O VoiceStudio não está configurado no servidor (VOICESTUDIO_URL).")
    if nome.lower() in ("repetir", "tentar de novo"):
        guardada = _AMOSTRAS.get(chave)
        if not guardada or guardada[0] < time.monotonic():
            _AMOSTRAS.pop(chave, None)
            return Resposta().diz("🎙️ Não tenho nenhuma amostra guardada para repetir. Use `/clonarvoz Nome` e mande o áudio.")
        return _criar_voz(canal, origem, guardada[1], guardada[2], guardada[3])
    if not nome:
        return Resposta().diz("🎙️ Diga o nome da voz: `/clonarvoz Bella Casa`. Depois mande um áudio de 10 a 60 segundos (o ideal é de 10 a 15s).")
    _CLONAR[chave] = (time.monotonic() + CLONAR_ESPERA, nome[:60])
    return Resposta().diz(
        f"🎙️ Vou criar a voz *{nome[:60]}*. Agora mande UM áudio falando normalmente, de 10 a 60 segundos, "
        "num lugar silencioso e sem música. Use só uma voz que é sua ou que você tem permissão para clonar. "
        "O computador com o VoiceStudio precisa estar ligado. `/clonarvoz cancelar` desiste.")


def entrega_aviso(canal: str, origem: str, texto: str):
    from canais import evolution, telegram
    if canal == "telegram":
        telegram.enviar(str(origem), texto)
    elif canal == "whatsapp":
        evolution.enviar(str(origem), render.para_whatsapp(texto))


def _receber_amostra_de_voz(conta: Conta, canal: str, origem: str, conteudo: bytes, mime: str,
                            segundos: int) -> Optional[Resposta]:
    """Resposta se este áudio era a amostra pedida; None se não havia pedido (segue o fluxo normal)."""
    import time
    from nucleo import voicestudio
    chave = (canal, str(origem))
    pedido = _CLONAR.get(chave)
    if not pedido:
        return None
    if pedido[0] < time.monotonic() or not conta.admin:
        _CLONAR.pop(chave, None)
        return None
    if 0 < segundos < CLONAR_MIN_SEGUNDOS:
        return Resposta().diz("🎙️ Esse áudio ficou curto. Mande um de pelo menos 10 segundos, falando normalmente.")
    _CLONAR.pop(chave, None)
    return _criar_voz(canal, origem, pedido[1], conteudo, mime)


_AMOSTRAS = {}                   # (canal, origem) -> (validade, nome, bytes, mime): só se a criação falhou
AMOSTRA_GUARDADA = 30 * 60


def _chave_nome(nome: str) -> str:
    return re.sub(r"\s+", " ", _sem_acento(nome or "").lower()).strip()


def _voz_existente(nome: str):
    from nucleo import voicestudio
    alvo = _chave_nome(nome)
    return next((v for v in voicestudio.listar_vozes(forcar=True) if _chave_nome(v["nome"]) == alvo), None)


def criar_voz_clonada(chave: tuple, nome: str, conteudo: bytes, mime: str, avisar=None) -> dict:
    """Cria a voz clonada sem depender do canal (o chat e o Solo Camarim usam esta). Não duplica nome; se falhar,
    guarda a amostra 30 min em `chave` para repetir. {"estado": "existe" | "criada" | "falhou", "nome", "erro"}."""
    import time
    from nucleo import voicestudio
    existe = _voz_existente(nome)
    if existe:
        return {"estado": "existe", "nome": existe["nome"], "erro": None}
    if avisar:  # a criação leva de segundos a minutos (o VoiceStudio transcreve a amostra): avisa que chegou
        try:
            avisar()
        except Exception:  # noqa: BLE001
            pass
    r = voicestudio.criar_perfil(nome, conteudo, mime)
    if not r["ok"]:
        _AMOSTRAS[chave] = (time.monotonic() + AMOSTRA_GUARDADA, nome, conteudo, mime)
        return {"estado": "falhou", "nome": nome, "erro": r["erro"]}
    _AMOSTRAS.pop(chave, None)
    return {"estado": "criada", "nome": r["nome"], "erro": None}


def amostra_guardada(chave: tuple):
    """(nome, bytes, mime) da amostra que sobrou de uma criação que falhou, ou None (vencida some)."""
    import time
    guardada = _AMOSTRAS.get(chave)
    if not guardada or guardada[0] < time.monotonic():
        _AMOSTRAS.pop(chave, None)
        return None
    return guardada[1:]


def _criar_voz(canal: str, origem: str, nome: str, conteudo: bytes, mime: str) -> Resposta:
    """Cria a voz clonada. Não duplica nome; se falhar, guarda a amostra para `/clonarvoz repetir`."""
    r = criar_voz_clonada((canal, str(origem)), nome, conteudo, mime, avisar=lambda: entrega_aviso(
        canal, origem, f"🎙️ Recebi a amostra. Criando a voz *{nome}*… pode levar 1 ou 2 minutos."))
    if r["estado"] == "existe":
        return Resposta().diz(f"🎙️ Já existe uma voz chamada *{r['nome']}*. Para usá-la: `/usarvoz {r['nome']}`. "
                              "Para criar outra, escolha outro nome em `/clonarvoz`.")
    if r["estado"] == "falhou":
        return Resposta().diz(f"🎙️ Não consegui criar a voz: {r['erro']}. Guardei a amostra por 30 minutos: "
                              "mande `/clonarvoz repetir` para tentar de novo sem reenviar o áudio.")
    return Resposta().diz(f"✅ Voz *{r['nome']}* criada. Para usar: `/usarvoz {r['nome']}` (e `/testarvoz` para ouvir).")


_APAGAR = {}                     # (canal, origem) -> (validade, [vozes mostradas]); só na RAM
APAGAR_ESPERA = 3 * 60


def _cmd_apagarvoz(db: Session, conta: Conta, canal: str, origem: str, resto: str) -> Resposta:
    import time
    from nucleo import voicestudio
    chave = (canal, str(origem))
    if not conta.admin:
        return Resposta().diz("🔒 Só a conta administradora pode apagar vozes.")
    if resto.lower() in ("cancelar", "cancela", "sair"):
        _APAGAR.pop(chave, None)
        return Resposta().diz("Tudo bem, não apaguei nada.")
    if not voicestudio.disponivel_servidor():
        return Resposta().diz("🎙️ O VoiceStudio não está configurado no servidor (VOICESTUDIO_URL).")
    vozes = voicestudio.listar_vozes(forcar=True)
    if not vozes:
        return Resposta().diz("🎙️ Não achei nenhuma voz no VoiceStudio (computador desligado ou sem conexão?).")
    _APAGAR[chave] = (time.monotonic() + APAGAR_ESPERA, list(vozes))
    atual = voicestudio.voz_id()
    linhas = [f"{i}. {v['nome']}{'  (em uso)' if v['voice_id'] == atual else ''}" for i, v in enumerate(vozes, 1)]
    return Resposta().diz("🗑️ *Apagar voz do VoiceStudio*\n" + "\n".join(linhas)
                          + "\n\nResponda com o *número* da voz que quer apagar. Não tem volta. "
                          "Vale por 3 minutos; `/apagarvoz cancelar` desiste.")


def _apagar_pendente(db: Session, conta: Conta, canal: str, origem: str, txt: str) -> Optional[Resposta]:
    """Se há uma lista de `/apagarvoz` esperando, um número apaga; qualquer outra mensagem cancela."""
    import time
    from database import gravar_config
    from nucleo import voicestudio
    chave = (canal, str(origem))
    pedido = _APAGAR.get(chave)
    if not pedido:
        return None
    if pedido[0] < time.monotonic() or not conta.admin:
        _APAGAR.pop(chave, None)
        return None
    if not txt.isdigit():
        if txt.lower().split(" ")[0].split("@")[0] != "/apagarvoz":
            _APAGAR.pop(chave, None)            # falou de outra coisa: a lista perde a validade
        return None
    _APAGAR.pop(chave, None)
    n = int(txt)
    vozes = pedido[1]
    if not 1 <= n <= len(vozes):
        _APAGAR[chave] = pedido                  # número fora da lista: pode tentar de novo
        return Resposta().diz(f"🗑️ Escolha um número de 1 a {len(vozes)}, ou `/apagarvoz cancelar`.")
    voz = vozes[n - 1]
    r = voicestudio.apagar_perfil(voz["voice_id"])
    if not r["ok"]:
        return Resposta().diz(f"🗑️ Não consegui apagar *{voz['nome']}*: {r['erro']}.")
    extra = ""
    if voicestudio.voz_id() == voz["voice_id"]:
        gravar_config(db, voicestudio.CHAVE_VOZ, "")
        extra = " Era a voz em uso: escolha outra com `/usarvoz`."
    if r.get("aviso"):
        extra += f" Atenção: {r['aviso']}."
    return Resposta().diz(f"✅ Voz *{voz['nome']}* apagada do VoiceStudio.{extra}")


# ── /salvarcontato: o próximo contato compartilhado entra na lista de "Enviar áudio" ──
_SALVAR_CONTATO = {}             # (canal, origem) -> validade monotônica; só na RAM
SALVAR_CONTATO_ESPERA = 5 * 60
SALVAR_CONTATO_MAX = 10          # por mensagem (o WhatsApp deixa compartilhar vários de uma vez)
RE_CONTATO_DIRETO = re.compile(r"^(?:(.*?)\s+)??(\+?[0-9(][0-9() .-]{6,}[0-9])$")


def esperando_contato(canal: str, origem: str) -> bool:
    import time
    validade = _SALVAR_CONTATO.get((canal, str(origem)))
    return bool(validade and validade >= time.monotonic())


def _cmd_salvarcontato(db: Session, conta: Conta, canal: str, origem: str, resto: str) -> Resposta:
    import time
    chave = (canal, str(origem))
    if not conta.admin:
        return Resposta().diz("🔒 Só a conta administradora pode salvar contatos para o envio de áudio.")
    if resto.lower() in ("cancelar", "cancela", "sair"):
        _SALVAR_CONTATO.pop(chave, None)
        return Resposta().diz("Tudo bem, não vou salvar nenhum contato.")
    if resto:
        m = RE_CONTATO_DIRETO.match(resto)
        if not m:
            return Resposta().diz("📇 Use `/salvarcontato Nome +55 11 99999-9999`, ou só `/salvarcontato` e depois mande o contato.")
        return _salvar_contatos(db, conta, [(m.group(1) or "", m.group(2))])[0]
    _SALVAR_CONTATO[chave] = time.monotonic() + SALVAR_CONTATO_ESPERA
    como = ("toque no clipe (📎) → *Contato* e escolha a pessoa" if canal in ("whatsapp", "telegram")
            else "compartilhe o contato aqui")
    return Resposta().diz(
        f"📇 Me mande o contato: {como}. Pode escolher vários de uma vez. "
        "Guardo o nome e o número na lista de *Enviar áudio* do painel. "
        "Vale por 5 minutos; `/salvarcontato cancelar` desiste.")


def _salvar_contatos(db: Session, conta: Conta, contatos: list) -> tuple:
    """(resposta, se algum foi salvo ou já estava na lista)."""
    from nucleo import contatos_audio
    linhas, salvos, repetidos = [], 0, 0
    for nome_cru, numero_cru in contatos[:SALVAR_CONTATO_MAX]:
        try:
            numero = contatos_audio.numero_de_contato(numero_cru)
        except contatos_audio.NumeroInvalido:
            linhas.append(f"⚠️ *{(nome_cru or 'Contato sem nome').strip()[:80]}*: número inválido "
                          "(precisa de DDD, e de DDI se não for do Brasil: +55 11 99999-9999).")
            continue
        nome = contatos_audio.nome_valido(nome_cru) or f"+{numero}"
        estado, c = contatos_audio.salvar(db, conta.id, nome, numero)
        if estado == "salvo":
            salvos += 1
            linhas.append(f"✅ *{c.nome}* — +{c.numero}")
        elif estado == "repetido":
            repetidos += 1
            linhas.append(f"ℹ️ +{numero} já estava na lista" + (f" como *{c.nome}*." if c else "."))
        else:
            linhas.append(f"⚠️ A lista chegou ao limite de {contatos_audio.LIMITE} contatos. "
                          "Apague algum no painel para salvar outro.")
            break
    if len(contatos) > SALVAR_CONTATO_MAX:
        linhas.append(f"_Salvo no máximo {SALVAR_CONTATO_MAX} por vez; mande os outros com um novo `/salvarcontato`._")
    if salvos:
        titulo = "📇 Contato salvo para o envio de áudio:" if salvos == 1 else f"📇 {salvos} contatos salvos para o envio de áudio:"
        linhas.insert(0, titulo)
        linhas.append("\nJá aparece em *Administração → Enviar áudio*.")
    return Resposta().diz("\n".join(linhas)), bool(salvos or repetidos)


def atender_contato(db: Session, canal: str, origem: str, contatos: list,
                    rotulo: Optional[str] = None) -> Resposta:
    """Um contato compartilhado (cartão do WhatsApp ou contato do Telegram): [(nome, número), ...]."""
    import time
    origem = str(origem)
    conta = conta_de(db, canal, origem)
    if not conta:
        return _boas_vindas()
    chave = (canal, origem)
    validade = _SALVAR_CONTATO.pop(chave, None)
    if not validade or validade < time.monotonic() or not conta.admin:
        if conta.admin:
            return Resposta().diz("📇 Para guardar esse contato na lista de *Enviar áudio*, "
                                  "mande `/salvarcontato` e depois o contato de novo.")
        return Resposta().diz("Por enquanto eu leio texto, áudio e imagem de referência. 🙂")
    if not contatos:
        _SALVAR_CONTATO[chave] = validade
        return Resposta().diz("📇 Não achei nenhum contato nessa mensagem. Tente de novo, ou `/salvarcontato cancelar`.")
    r, aproveitou = _salvar_contatos(db, conta, contatos)
    if not aproveitou:
        _SALVAR_CONTATO[chave] = validade          # nada aproveitado: pode mandar outro no mesmo prazo
    return r


def _cmd_vozes(db: Session, conta: Conta, cmd: str, resto: str, canal: str) -> Resposta:
    import time
    from database import gravar_config
    from nucleo import fala, voicestudio
    if not conta.admin:
        return Resposta().diz("🔒 Só a conta administradora pode mexer nas vozes.")
    if not voicestudio.disponivel_servidor():
        return Resposta().diz("🎙️ O VoiceStudio não está configurado no servidor (VOICESTUDIO_URL).")
    vozes = voicestudio.listar_vozes(forcar=True)
    if not vozes:
        return Resposta().diz("🎙️ Não achei nenhuma voz no VoiceStudio (computador desligado ou sem conexão?). "
                              "`/clonarvoz Nome` cria uma.")
    atual = voicestudio.voz_id()
    motor = fala.motor_escolhido()
    if cmd == "/vozes":
        linhas = [f"{i}. {v['nome']}{'  ✅ em uso' if v['voice_id'] == atual else ''}" for i, v in enumerate(vozes, 1)]
        nota = "" if motor == "voicestudio" else f"\n_O motor de voz está em *{motor}*: o VoiceStudio só fala quando o motor for VoiceStudio (ou a ElevenLabs falhar)._"
        return Resposta().diz("🎙️ *Vozes do VoiceStudio*\n" + "\n".join(linhas) + "\n\n`/usarvoz Nome` escolhe · `/testarvoz` ouve" + nota)
    if cmd == "/usarvoz":
        if not resto:
            return Resposta().diz("🎙️ Diga qual: `/usarvoz Nome` ou `/usarvoz 2` (veja `/vozes`).")
        achada = None
        if resto.isdigit() and 1 <= int(resto) <= len(vozes):
            achada = vozes[int(resto) - 1]
        else:
            alvo = _chave_nome(resto)
            exatas = [v for v in vozes if _chave_nome(v["nome"]) == alvo]
            parecidas = exatas or [v for v in vozes if alvo and alvo in _chave_nome(v["nome"])]
            if len(parecidas) > 1:
                return Resposta().diz("🎙️ Mais de uma voz combina: " + ", ".join(f"*{v['nome']}*" for v in parecidas[:6])
                                      + ". Escreva o nome completo ou use o número de `/vozes`.")
            achada = parecidas[0] if parecidas else None
        if not achada:
            return Resposta().diz(f"🎙️ Não achei a voz “{resto[:40]}”. Veja `/vozes`.")
        gravar_config(db, voicestudio.CHAVE_VOZ, achada["voice_id"])
        nota = "" if motor == "voicestudio" else f" Atenção: o motor está em *{motor}*; ela só fala quando o motor for VoiceStudio."
        return Resposta().diz(f"✅ Voz *{achada['nome']}* escolhida.{nota} `/testarvoz` para ouvir.")
    # /testarvoz
    frase = (resto or "Oi, aqui é a Bella. Se você está me ouvindo, a minha voz está funcionando.")[:200]
    nome = next((v["nome"] for v in vozes if v["voice_id"] == atual), None)
    if not voicestudio.disponivel():
        return Resposta().diz("🎙️ Escolha primeiro uma voz do VoiceStudio: `/usarvoz Nome`.")
    inicio = time.monotonic()
    audio = voicestudio.sintetizar(frase, "telegram" if canal == "telegram" else "whatsapp")
    segundos = time.monotonic() - inicio
    if not audio:
        return Resposta().diz("🎙️ O VoiceStudio não gerou o áudio agora (computador desligado, ocupado ou voz com problema). "
                              "Tente de novo em instantes.")
    r = Resposta().diz(f"🎙️ Voz *{nome or atual}* · gerada em {segundos:.1f} s")
    r.mensagens[-1]["audio"] = {"base64": audio["base64"], "mime": audio["mime"]}
    return r


def atender_audio(db: Session, canal: str, origem: str, conteudo: bytes, mime: str,
                  rotulo: Optional[str] = None, segundos: int = 0) -> Resposta:
    """
    Com vários sistemas, transcreve antes de escolher o destino pelo texto.
    Com um único sistema que entende áudio, entrega os bytes diretamente.
    A transcrição aparece no topo da resposta para conferir o que foi ouvido.
    """
    from nucleo import manifestos, voz
    origem = str(origem)
    conta = conta_de(db, canal, origem)
    if not conta:
        return _boas_vindas()
    if segundos > voz.MAX_SEGUNDOS or len(conteudo or b"") > voz.MAX_BYTES:
        return Resposta().diz(f"🎤 Áudio longo demais. Mande até {voz.MAX_SEGUNDOS} segundos.")
    if not conteudo:
        return Resposta().diz("🎤 Não consegui baixar o áudio. Tente de novo, ou mande por escrito.")

    amostra = _receber_amostra_de_voz(conta, canal, origem, conteudo, mime, segundos)
    if amostra is not None:
        return amostra

    s = sessao_de(db, canal, origem)
    modo = _modo_valido(s)
    ligados = _sistemas_da_conta(db, conta)
    alvo = modulos.por_chave(modo) if modo else (ligados[0] if len(ligados) == 1 else None)
    if len(ligados) == 1 and alvo and _vinculo(conta, alvo.chave) and manifestos.recebe_audio(db, alvo.chave):
        _entrar_modo(db, s, alvo.chave)
        return para_sistema(db, conta, canal, origem, alvo, audio=(conteudo, voz._limpo(mime)))

    try:
        texto = voz.transcrever(conteudo, mime)
    except voz.SemVoz:
        return Resposta().diz("🎤 Ainda não entendo áudio: falta a chave de transcrição no servidor. "
                              "Mande por escrito.")
    except voz.FalhaVoz as erro:
        detalhe = f" Motivo: {erro}." if str(erro) else ""
        return Resposta().diz("🎤 Não consegui ouvir agora." + detalhe + " Mande por escrito ou tente mais tarde.")
    if not texto:
        return Resposta().diz("🎤 Não entendi o áudio. Pode repetir, ou mandar por escrito?")

    r = atender_texto(db, canal, origem, texto, rotulo, via_audio=True)
    eco = f"🎤 _“{texto}”_"
    if r.mensagens:
        r.mensagens[0]["texto"] = f"{eco}\n\n{r.mensagens[0]['texto']}"
    else:
        r.diz(eco)
    return r


# ══════════════════════════════════════════════════════════════════════
# A ENTRADA — toque (botão do Telegram ou número do WhatsApp)
# ══════════════════════════════════════════════════════════════════════
def atender_toque(db: Session, canal: str, origem: str, dados: str) -> Resposta:
    origem = str(origem)
    conta = conta_de(db, canal, origem)
    if not conta:
        return _boas_vindas()
    s = sessao_de(db, canal, origem)

    dono, _, resto = (dados or "").partition(":")
    if dono == "hub":
        if resto == "models":
            return _menu_models(conta)
        if resto == "bella_legado" or resto.startswith("modelo|"):
            from nucleo import models
            ident=resto.split('|',1)[1] if resto.startswith('modelo|') else None
            try:
                models.escolher(db,conta,ident)
                nome=models.pacote(conta,ident)['nome'] if ident else 'Bella (Legado)'
            except models.ErroModels as e:return Resposta().diz(str(e))
            _entrar_modo(db,s,MODO_BELLA)
            return Resposta().diz(f"Você está conversando com {nome}"+(' · Models.' if ident else '.')+
                " Pode falar. /models troca de modelo; /bella legado volta à Bella legada.")
        if resto == "nada":
            return Resposta()
        if resto.startswith("partes|"):          # a resposta à pergunta "vai sair em 3 partes, confirmar?"
            from nucleo import continuar_partes
            return Resposta().diz(continuar_partes.responder(db, conta, resto.split("|", 1)[1]))
        if resto == "menu":
            _entrar_modo(db, s, None)
            return menu(db, conta)
        if resto.startswith("app|"):
            mod = modulos.por_chave(resto.split("|", 1)[1])
            if not mod:
                return Resposta(curta="Sistema desconhecido.")
            if not _vinculo(conta, mod.chave):
                return _nao_conectado(mod)
            _entrar_modo(db, s, mod.chave)
            pendente, s.pendente = s.pendente, None
            db.commit()
            r = (_com_intencao(db, conta, canal, origem, pendente, [mod], False, mod) if pendente
                 else para_sistema(db, conta, canal, origem, mod, texto="/ajuda"))
            r.curta = r.curta or f"{mod.emoji} {mod.nome}"
            return r
        return Resposta(curta="Opção desconhecida.")

    mod = modulos.por_chave(dono)
    if not mod:
        return Resposta(curta="Essa opção não vale mais.")
    _entrar_modo(db, s, mod.chave)
    return para_sistema(db, conta, canal, origem, mod, dados=resto)


# ══════════════════════════════════════════════════════════════════════
# A LISTA NUMERADA (WhatsApp)
# ══════════════════════════════════════════════════════════════════════
def guardar_escolhas(db: Session, canal: str, origem: str, itens: list):
    s = sessao_de(db, canal, origem)
    s.escolhas = json.dumps(itens, ensure_ascii=False) if itens else None
    s.escolhas_em = datetime.utcnow() if itens else None
    db.commit()


def _resgatar_escolha(db: Session, s: Sessao, numero: int) -> Optional[dict]:
    """Uso único e validade curta: um '2' meia hora depois responde a outra pergunta."""
    try:
        itens = json.loads(s.escolhas or "[]")
    except ValueError:
        itens = []
    velho = not s.escolhas_em or datetime.utcnow() - s.escolhas_em > timedelta(minutes=config.ESCOLHA_MINUTOS)
    s.escolhas, s.escolhas_em = None, None
    db.commit()
    if velho or not (1 <= numero <= len(itens)):
        return None
    return itens[numero - 1]


# ══════════════════════════════════════════════════════════════════════
# AVISOS (sistema → pessoa)
# ══════════════════════════════════════════════════════════════════════
def aviso(db: Session, mod: modulos.Modulo, usuario_id: str, texto: str, opcoes=None) -> list:
    """
    Devolve [(canal, origem, Resposta)] para cada canal com avisos ligados.
    Responder a um aviso cai no sistema dele: o modo já fica ativo.
    """
    v = db.query(VinculoSistema).filter(VinculoSistema.app == mod.chave,
                                        VinculoSistema.usuario_id == str(usuario_id)).first()
    if not v:
        return []
    conta = v.conta
    saida = []
    for c in conta.canais:
        if not c.avisos:
            continue
        s = sessao_de(db, c.canal, c.origem)
        _entrar_modo(db, s, mod.chave)
        r = Resposta().diz(f"{mod.selo}\n{texto}", render.prefixar(opcoes, mod.chave))
        saida.append((c.canal, c.origem, r))
    _registrar(db, conta, None, mod.chave, "aviso", "Aviso recebido")
    return saida
