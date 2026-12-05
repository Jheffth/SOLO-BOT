# -*- coding: utf-8 -*-
"""
Os modelos do Solo Bot.

A Conta Solo é o hub. Tudo o mais pendura nela: os canais pelos quais a
pessoa fala e os sistemas a que ela se ligou.
"""
from datetime import datetime

from sqlalchemy import (Boolean, Column, DateTime, ForeignKey, Integer, String,
                        Text, UniqueConstraint, create_engine)
from sqlalchemy.orm import declarative_base, relationship, sessionmaker

import config

_args = {"check_same_thread": False} if config.DATABASE_URL.startswith("sqlite") else {}
engine = create_engine(config.DATABASE_URL, connect_args=_args, pool_pre_ping=True)
SessionLocal = sessionmaker(bind=engine, autocommit=False, autoflush=False)
Base = declarative_base()


class Conta(Base):
    __tablename__ = "contas"

    id = Column(Integer, primary_key=True)
    nome = Column(String(100), nullable=False)
    usuario = Column(String(50), nullable=True, unique=True, index=True)   # o login do dia a dia
    email = Column(String(200), nullable=True, unique=True, index=True)    # opcional
    voz = Column(String(10), nullable=True)            # audio (padrão) | sempre | nunca — ver nucleo/fala.py
    prompt_suave = Column(Boolean, default=False, nullable=True)   # "Sem sensualização": prompts de imagem neutros (Bella, WhatsApp, Telegram)
    prompt_comfy = Column(Boolean, default=False, nullable=True)   # Modo ComfyUI: prompts de imagem em inglês para o ComfyUI (/comfymode)
    render_auto = Column(Boolean, default=False, nullable=True)    # Solo Render: o /promptmodelo gera a foto no ComfyUI do PC (/autorender)
    render_base_id = Column(Integer, nullable=True)               # Solo Render: a foto base (RenderPedido.id); 0 = limpa; vazio = a última pronta
    render_video_id = Column(Integer, nullable=True)              # Solo Render: o vídeo base escolhido com /video <n>; vazio = o último pronto
    render_destino = Column(String(8), nullable=True)             # Solo Render: onde os pedidos rodam por padrão (/destino): local | nuvem; vazio = local
    avisos_silencio_de = Column(String(5), nullable=True)    # "22:00" — ver nucleo/avisos.py
    avisos_silencio_ate = Column(String(5), nullable=True)   # "07:00"
    avisos_voz = Column(String(10), nullable=True)           # sistema (padrão) | sempre | nunca
    atalho_hash = Column(String(64), nullable=True, index=True)   # sha256 da chave da Siri — ver routers/atalho.py
    atalho_criado_em = Column(DateTime, nullable=True)
    atalho_usado_em = Column(DateTime, nullable=True)
    bella_hash = Column(String(64), nullable=True, index=True)
    bella_criado_em = Column(DateTime, nullable=True)
    bella_usado_em = Column(DateTime, nullable=True)
    senha_hash = Column(String(200), nullable=False)
    admin = Column(Boolean, default=False, nullable=False)
    ativo = Column(Boolean, default=True, nullable=False)
    criado_em = Column(DateTime, default=datetime.utcnow)
    ultimo_acesso = Column(DateTime, nullable=True)

    canais = relationship("CanalVinculo", back_populates="conta", cascade="all, delete-orphan")
    sistemas = relationship("VinculoSistema", back_populates="conta", cascade="all, delete-orphan")


class CanalVinculo(Base):
    """Um chat do Telegram ou um número de WhatsApp provado como desta conta."""
    __tablename__ = "canais"
    __table_args__ = (
        UniqueConstraint("canal", "origem", name="uq_canal_origem"),
        UniqueConstraint("conta_id", "canal", name="uq_conta_canal"),
    )

    id = Column(Integer, primary_key=True)
    conta_id = Column(Integer, ForeignKey("contas.id", ondelete="CASCADE"), nullable=False, index=True)
    canal = Column(String(16), nullable=False)      # telegram | whatsapp
    origem = Column(String(80), nullable=False)     # chat_id | JID
    rotulo = Column(String(80), nullable=True)      # @usuario ou nome do contato
    avisos = Column(Boolean, default=True, nullable=False)
    vinculado_em = Column(DateTime, default=datetime.utcnow)

    conta = relationship("Conta", back_populates="canais")


class CodigoCanal(Base):
    """O token que vai no link t.me/…?start= ou na mensagem pronta do wa.me."""
    __tablename__ = "codigos_canal"

    id = Column(Integer, primary_key=True)
    conta_id = Column(Integer, ForeignKey("contas.id", ondelete="CASCADE"), nullable=False, index=True)
    canal = Column(String(16), nullable=False)
    codigo = Column(String(64), nullable=False, unique=True, index=True)
    expira_em = Column(DateTime, nullable=False)
    usado_em = Column(DateTime, nullable=True)


class TentativaCanal(Base):
    """Limite de erros por origem. Mora no banco: o deploy não zera o castigo."""
    __tablename__ = "tentativas_canal"
    __table_args__ = (UniqueConstraint("canal", "origem", name="uq_tentativa"),)

    id = Column(Integer, primary_key=True)
    canal = Column(String(16), nullable=False)
    origem = Column(String(80), nullable=False)
    erros = Column(Integer, default=0, nullable=False)
    bloqueado_ate = Column(DateTime, nullable=True)


class VinculoSistema(Base):
    """Esta Conta Solo é o usuário `usuario_id` do sistema `app`."""
    __tablename__ = "vinculos_sistema"
    __table_args__ = (
        UniqueConstraint("conta_id", "app", name="uq_conta_app"),
        UniqueConstraint("app", "usuario_id", name="uq_app_usuario"),
    )

    id = Column(Integer, primary_key=True)
    conta_id = Column(Integer, ForeignKey("contas.id", ondelete="CASCADE"), nullable=False, index=True)
    app = Column(String(16), nullable=False)
    usuario_id = Column(String(64), nullable=False)
    nome_remoto = Column(String(120), nullable=True)
    vinculado_em = Column(DateTime, default=datetime.utcnow)

    conta = relationship("Conta", back_populates="sistemas")


class Sessao(Base):
    """O estado da conversa: modo ativo, pergunta pendente, lista numerada."""
    __tablename__ = "sessoes"
    __table_args__ = (UniqueConstraint("canal", "origem", name="uq_sessao"),)

    id = Column(Integer, primary_key=True)
    canal = Column(String(16), nullable=False)
    origem = Column(String(80), nullable=False)
    modo = Column(String(16), nullable=True)
    modo_em = Column(DateTime, nullable=True)
    pendente = Column(Text, nullable=True)          # texto à espera de "para qual sistema?"
    escolhas = Column(Text, nullable=True)          # JSON da lista numerada (WhatsApp)
    escolhas_em = Column(DateTime, nullable=True)


class MensagemProcessada(Base):
    """Idempotência: Telegram e Evolution reentregam. Só um insert passa."""
    __tablename__ = "mensagens_processadas"
    __table_args__ = (UniqueConstraint("canal", "id_externo", name="uq_msg"),)

    id = Column(Integer, primary_key=True)
    canal = Column(String(16), nullable=False)
    id_externo = Column(String(120), nullable=False)
    criado_em = Column(DateTime, default=datetime.utcnow)


class Atividade(Base):
    """
    O painel mostra "o que passou pelo bot". Guarda o COMANDO, nunca o texto:
    mensagem sobre dinheiro não deve ficar em mais um lugar.
    """
    __tablename__ = "atividades"

    id = Column(Integer, primary_key=True)
    conta_id = Column(Integer, ForeignKey("contas.id", ondelete="CASCADE"), nullable=False, index=True)
    canal = Column(String(16), nullable=True)
    app = Column(String(16), nullable=True)
    tipo = Column(String(24), nullable=False)       # comando | aviso | vinculo | canal
    resumo = Column(String(120), nullable=False)
    criado_em = Column(DateTime, default=datetime.utcnow, index=True)


class ManifestoModulo(Base):
    """
    O que cada sistema declarou saber fazer pelo bot (o `bot_manifesto.json`
    dele). Uma linha por sistema: a versão atual é o que importa.
    """
    __tablename__ = "manifestos"

    app = Column(String(16), primary_key=True)
    versao = Column(String(40), nullable=False)
    dados = Column(Text, nullable=False)             # JSON validado
    recebido_em = Column(DateTime, default=datetime.utcnow)
    origem = Column(String(16), nullable=True)       # empurrado | buscado


class AvisoPendente(Base):
    """Aviso que chegou no horário de silêncio e espera para sair."""
    __tablename__ = "avisos_pendentes"

    id = Column(Integer, primary_key=True)
    conta_id = Column(Integer, ForeignKey("contas.id", ondelete="CASCADE"), nullable=False, index=True)
    canal = Column(String(16), nullable=False)
    origem = Column(String(80), nullable=False)
    app = Column(String(16), nullable=False)
    mensagens = Column(Text, nullable=False)          # JSON [{texto, opcoes, falado?}]
    voz = Column(Boolean, default=False, nullable=False)
    valido_ate = Column(DateTime, nullable=True)      # UTC; passou disso na fila → descartado
    criado_em = Column(DateTime, default=datetime.utcnow)


class ContatoAudio(Base):
    __tablename__ = "contatos_audio"
    __table_args__ = (UniqueConstraint("conta_id", "numero", name="uq_contato_audio_numero"),)
    id = Column(Integer, primary_key=True)
    conta_id = Column(Integer, ForeignKey("contas.id", ondelete="CASCADE"), nullable=False, index=True)
    nome = Column(String(80), nullable=False)
    numero = Column(String(15), nullable=False)
    criado_em = Column(DateTime, default=datetime.utcnow, nullable=False)


class EnvioAudio(Base):
    __tablename__ = "envios_audio"
    __table_args__ = (UniqueConstraint("conta_id", "pedido_id", name="uq_envio_audio_pedido"),)
    id = Column(Integer, primary_key=True)
    conta_id = Column(Integer, ForeignKey("contas.id", ondelete="CASCADE"), nullable=False, index=True)
    pedido_id = Column(String(36), nullable=False)
    contato_id = Column(Integer, nullable=False)
    nome = Column(String(80), nullable=False)
    numero = Column(String(15), nullable=False)
    texto_hash = Column(String(64), nullable=False)
    estado = Column(String(16), nullable=False, default="gerando")
    detalhe = Column(String(300), nullable=True)
    mensagem_id = Column(String(160), nullable=True)
    criado_em = Column(DateTime, default=datetime.utcnow, nullable=False)
    atualizado_em = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)


class AvisoNumero(Base):
    """Um aviso de sistema para um número de WhatsApp avulso (ex.: venda da Ótica Elite). Ver nucleo/avisos_numeros.py.

    A chave (app, referencia, numero) torna a entrega idempotente: o sistema pode repetir o pedido sem duplicar a mensagem.
    """
    __tablename__ = "avisos_numeros"
    __table_args__ = (UniqueConstraint("app", "referencia", "numero", name="uq_aviso_numero_ref"),)
    id = Column(Integer, primary_key=True)
    app = Column(String(30), nullable=False, index=True)
    referencia = Column(String(160), nullable=False)
    numero = Column(String(15), nullable=False)
    estado = Column(String(16), nullable=False, default="pendente")   # pendente | enviado | incerto | falhou
    detalhe = Column(String(300), nullable=True)
    mensagem_id = Column(String(160), nullable=True)
    criado_em = Column(DateTime, default=datetime.utcnow, nullable=False, index=True)
    atualizado_em = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)


class RenderPedido(Base):
    """Um pedido de foto para o ComfyUI do PC (Solo Render). Ver nucleo/fila_render.py e RENDER.md.

    O agente do PC busca o mais antigo, roda o workflow e devolve a foto; o Solo Bot repassa ao Solo Prompts.
    Guarda o texto do prompt só enquanto o pedido existe na fila; a foto não fica aqui.
    """
    __tablename__ = "render_pedidos"

    id = Column(Integer, primary_key=True)
    conta_id = Column(Integer, ForeignKey("contas.id", ondelete="CASCADE"), nullable=False, index=True)
    workflow = Column(String(40), nullable=False)               # pasta em tools/solo_render/workflows/
    comando = Column(String(16), nullable=True, default="modelo")  # modelo | fotoedit | animafoto | base (foto enviada com /base)
    tipo = Column(String(8), nullable=True, default="imagem")     # imagem | video: o que o workflow devolve
    destino = Column(String(8), nullable=True, default="local")  # quem roda: local (ComfyUI do PC) | nuvem (GPU da Modal); vazio = local
    base_id = Column(Integer, nullable=True)                    # a foto base usada (outro RenderPedido), escolhida ao reservar
    duracao = Column(Integer, nullable=True)                    # vídeo: segundos do clipe gerado
    video_total = Column(Integer, nullable=True)                # vídeo: segundos do arquivo entregue (/estender soma ao anterior)
    modelo_id = Column(String(64), nullable=True)               # Solo Models: de quem é o rosto (vazio = de nenhuma modelo)
    seguinte = Column(Text, nullable=True)                      # pedido em 2 etapas: o que entra na fila quando este ficar pronto (JSON)
    arquivo = Column(String(200), nullable=True)                # resultado guardado em RENDER_DIR (relativo)
    prompt_solo_id = Column(String(64), nullable=False)         # id do prompt no Solo Prompts
    usuario_solo_id = Column(String(64), nullable=False)        # o usuário dono no Solo Prompts (vínculo `prompts`)
    titulo = Column(String(120), nullable=True)
    positivo = Column(Text, nullable=False)
    negativo = Column(Text, nullable=True)                      # vazio: vale o negativo padrão do manifesto
    canal = Column(String(16), nullable=True)                   # telegram | whatsapp | bella: onde avisar quando ficar pronto
    status = Column(String(16), nullable=False, default="pendente", index=True)   # pendente | rodando | pronto | erro | cancelado
    tentativas = Column(Integer, default=0, nullable=False)
    progresso = Column(Integer, default=0, nullable=False)      # 0-100, informado pelo agente
    detalhes = Column(Text, nullable=True)                      # /continuar em partes: plano, parte, verificação, quadros presos (JSON); ver nucleo/continuar_partes.py
    progresso_info = Column(Text, nullable=True)                # o último progresso real (JSON: etapa, pedaço, passo); ver nucleo/progresso_render.py
    sinal_em = Column(DateTime, nullable=True)                  # UTC; a última notícia do ComfyUI (ou do agente, sem progresso real)
    iniciado_em = Column(DateTime, nullable=True)               # UTC; quando o agente pegou o pedido
    reservado_ate = Column(DateTime, nullable=True)             # UTC; vencido, o pedido volta para a fila
    erro = Column(String(300), nullable=True)
    seed = Column(String(30), nullable=True)
    segundos = Column(Integer, nullable=True)
    criado_em = Column(DateTime, default=datetime.utcnow, nullable=False, index=True)
    concluido_em = Column(DateTime, nullable=True)


class StoryRun(Base):
    """Um /Story: vídeo longo montado sozinho, trecho por trecho, a partir da foto base. Ver nucleo/story.py e RENDER.md.

    Cada trecho é um RenderPedido comum (o 1º é um `animafoto`, os outros `continuar`) com `{"story": id, ...}` em
    `detalhes`. Aqui fica o que atravessa os trechos: o roteiro em cenas, o estado da cena e onde o Story está.
    """
    __tablename__ = "story_runs"

    id = Column(Integer, primary_key=True)
    conta_id = Column(Integer, ForeignKey("contas.id", ondelete="CASCADE"), nullable=False, index=True)
    canal = Column(String(16), nullable=True)                   # onde avisar (como no RenderPedido)
    destino = Column(String(8), nullable=True)                  # local | nuvem: todos os trechos rodam no mesmo lugar
    status = Column(String(16), nullable=False, default="rodando", index=True)   # rodando | pronto | cancelado | erro
    pedido = Column(Text, nullable=False)                       # o texto do /Story, como veio
    duracao = Column(Integer, nullable=False)                   # segundos de cada trecho
    roteiro = Column(Text, nullable=False)                      # JSON: {"cenas": [{"acao", "trechos", "mudanca"}]}
    estado = Column(Text, nullable=True)                        # JSON: o estado da cena (roupa, quem está, posição, lugar)
    cena = Column(Integer, default=1, nullable=False)           # a cena do último trecho posto na fila (1..n)
    trecho = Column(Integer, default=1, nullable=False)         # o trecho dentro da cena (1..trechos)
    feitos = Column(Integer, default=0, nullable=False)         # trechos prontos
    total = Column(Integer, nullable=False)                     # trechos no roteiro inteiro
    ultimo_pedido_id = Column(Integer, nullable=True)           # o RenderPedido do trecho mais recente
    erro = Column(String(300), nullable=True)
    criado_em = Column(DateTime, default=datetime.utcnow, nullable=False)
    concluido_em = Column(DateTime, nullable=True)


class Configuracao(Base):
    """Chave/valor do que se ajusta na tela de Administração (voz, modelo)."""
    __tablename__ = "configuracoes"

    chave = Column(String(60), primary_key=True)
    valor = Column(Text, nullable=True)
    atualizado_em = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


def ler_config(chave: str):
    db = SessionLocal()
    try:
        c = db.get(Configuracao, chave)
        return c.valor if c else None
    except Exception:  # noqa: BLE001 — tabela ainda não criada, banco fora: vale o padrão
        return None
    finally:
        db.close()


def gravar_config(db, chave: str, valor):
    c = db.get(Configuracao, chave) or Configuracao(chave=chave)
    c.valor = valor
    db.merge(c)
    db.commit()


class BellaMemoria(Base):
    """Uma lembrança que a pessoa pediu para a Bella guardar (`/lembrar`). Por Conta Solo."""
    __tablename__ = "bella_memorias"

    id = Column(Integer, primary_key=True)
    conta_id = Column(Integer, ForeignKey("contas.id", ondelete="CASCADE"), nullable=False, index=True)
    texto = Column(String(300), nullable=False)
    dia = Column(String(10), nullable=True, index=True)        # AAAA-MM-DD se o Grok tirou a lembrança desse dia; vazio se foi /lembrar
    criado_em = Column(DateTime, default=datetime.utcnow, nullable=False)


class BellaLore(Base):
    """Uma história do passado da Bella, desenvolvida pelo Grok a partir da ideia do dono (`/memoria ...`).
    Fica sob o nome do personagem (Ricardo) para ver, editar ou apagar de uma vez (nucleo/bella_lore.py)."""
    __tablename__ = "bella_lores"

    id = Column(Integer, primary_key=True)
    conta_id = Column(Integer, ForeignKey("contas.id", ondelete="CASCADE"), nullable=False, index=True)
    nome = Column(String(40), nullable=False)
    semente = Column(String(700), nullable=True)        # a ideia original
    texto = Column(Text, nullable=False)                 # a história desenvolvida
    criado_em = Column(DateTime, default=datetime.utcnow, nullable=False)


class BellaArquivo(Base):
    """Toda troca com a Bella, sem prazo, na pasta do dia (nucleo/bella_historia.py)."""
    __tablename__ = "bella_arquivo"

    id = Column(Integer, primary_key=True)
    conta_id = Column(Integer, ForeignKey("contas.id", ondelete="CASCADE"), nullable=False, index=True)
    dia = Column(String(10), nullable=False, index=True)       # AAAA-MM-DD no fuso de Brasília
    usuario = Column(Text, nullable=False)
    bella = Column(Text, nullable=False)
    criado_em = Column(DateTime, default=datetime.utcnow, nullable=False)


class BellaDia(Base):
    """O resumo de um dia da história com a Bella."""
    __tablename__ = "bella_dias"

    id = Column(Integer, primary_key=True)
    conta_id = Column(Integer, ForeignKey("contas.id", ondelete="CASCADE"), nullable=False, index=True)
    dia = Column(String(10), nullable=False, index=True)
    resumo = Column(Text, nullable=False, default="")
    turnos = Column(Integer, default=0, nullable=False)        # quantas trocas o resumo cobre
    atualizado_em = Column(DateTime, default=datetime.utcnow, nullable=False)


class BellaTurno(Base):
    """Uma troca da conversa com a Bella, guardada por poucos dias para sobreviver a reinícios."""
    __tablename__ = "bella_turnos"

    id = Column(Integer, primary_key=True)
    chave = Column(String(40), nullable=False, index=True)      # "whatsapp:3", "telegram:3" ou o id da conta (Bella.exe)
    usuario = Column(Text, nullable=False)
    bella = Column(Text, nullable=False)
    criado_em = Column(DateTime, default=datetime.utcnow, nullable=False, index=True)


class BellaEstado(Base):
    """O que a Bella sente por esta conta e a temperatura da conversa (nucleo/bella_estado.py)."""
    __tablename__ = "bella_estados"

    conta_id = Column(Integer, ForeignKey("contas.id", ondelete="CASCADE"), primary_key=True)
    interacoes = Column(Integer, default=0, nullable=False)
    ultimo_contato = Column(DateTime, nullable=True)
    nivel = Column(Integer, default=0, nullable=False)          # 0 Normal … 5 Explícita Agressiva (Consensual)
    calmas = Column(Integer, default=0, nullable=False)         # mensagens seguidas mais calmas que o nível
    modo = Column(String(8), default="auto", nullable=False)    # auto | fixa
    fixa = Column(Integer, nullable=True)
    emocao = Column(String(12), default="alegre", nullable=False)     # ver nucleo/bella_emocoes.py
    emocao_ate = Column(DateTime, nullable=True)                      # quando esta emoção esfria sozinha
    insistencias = Column(Integer, default=0, nullable=False)         # vezes que ela pediu para ficar
    agrado = Column(Integer, default=20, nullable=False)              # 0-100: o quanto ela está agradada (libera fotos e vídeos)


def criar_tabelas():
    Base.metadata.create_all(bind=engine)
    _migrar()


def _migrar():
    """
    Ajustes em tabelas que JÁ existem — o create_all só cria o que falta, não
    altera. Idempotente: roda em todo startup e só age se precisar.

      · contas.usuario  — login por usuário (antes era só e-mail)
      · contas.email    — deixa de ser obrigatório
      · contas.voz      — preferência de resposta falada
      · contas.avisos_* — silêncio e voz dos avisos
      · avisos_pendentes.valido_ate — validade do aviso guardado
      · contas.atalho_*  — a chave da Siri / Atalhos
      · contas.prompt_suave — "Sem sensualização" nos prompts de imagem
      · contas.prompt_comfy — Modo ComfyUI nos prompts de imagem
      · contas.render_auto — Solo Render: foto automática do /promptmodelo
      · contas.render_base_id e render_pedidos.{comando, tipo, base_id, duracao, arquivo, modelo_id} — sessão de edição
      · contas.render_destino e render_pedidos.destino — Solo Render na nuvem (local | nuvem)
    """
    from sqlalchemy import inspect, text
    insp = inspect(engine)
    if "contas" not in insp.get_table_names():
        return
    colunas = {c["name"]: c for c in insp.get_columns("contas")}
    with engine.begin() as con:
        if "usuario" not in colunas:
            con.execute(text("ALTER TABLE contas ADD COLUMN usuario VARCHAR(50)"))
            con.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS ix_contas_usuario ON contas (usuario)"))
        data = "TIMESTAMP" if engine.dialect.name == "postgresql" else "DATETIME"
        for nome, tipo in (("voz", "VARCHAR(10)"), ("avisos_silencio_de", "VARCHAR(5)"),
                           ("avisos_silencio_ate", "VARCHAR(5)"), ("avisos_voz", "VARCHAR(10)"),
                           ("atalho_hash", "VARCHAR(64)"), ("atalho_criado_em", data),
                           ("atalho_usado_em", data), ("bella_hash", "VARCHAR(64)"),
                           ("bella_criado_em", data), ("bella_usado_em", data)):
            if nome not in colunas:
                con.execute(text(f"ALTER TABLE contas ADD COLUMN {nome} {tipo}"))
        for nome in ("prompt_suave", "prompt_comfy", "render_auto"):
            if nome not in colunas:
                con.execute(text(f"ALTER TABLE contas ADD COLUMN {nome} BOOLEAN DEFAULT "
                                 + ("FALSE" if engine.dialect.name == "postgresql" else "0")))
        if "render_base_id" not in colunas:
            con.execute(text("ALTER TABLE contas ADD COLUMN render_base_id INTEGER"))
        if "render_video_id" not in colunas:
            con.execute(text("ALTER TABLE contas ADD COLUMN render_video_id INTEGER"))
        if "render_destino" not in colunas:                      # Solo Render na nuvem: /destino local|nuvem
            con.execute(text("ALTER TABLE contas ADD COLUMN render_destino VARCHAR(8)"))
        if "render_pedidos" in insp.get_table_names():          # Solo Render: sessão de edição (/fotoedit, /animafoto)
            rp = {c["name"] for c in insp.get_columns("render_pedidos")}
            for nome, tipo in (("comando", "VARCHAR(16)"), ("tipo", "VARCHAR(8)"), ("base_id", "INTEGER"),
                               ("duracao", "INTEGER"), ("arquivo", "VARCHAR(200)"), ("video_total", "INTEGER"),
                               ("modelo_id", "VARCHAR(64)"), ("seguinte", "TEXT"),
                               ("destino", "VARCHAR(8)"),        # local | nuvem (vazio nos pedidos antigos = local)
                               ("progresso_info", "TEXT"),       # o progresso real do pedido (pedaço e passo)
                               ("detalhes", "TEXT"),             # o plano do /continuar em partes
                               ("sinal_em", "TIMESTAMP" if engine.dialect.name == "postgresql" else "DATETIME"),
                               ("iniciado_em", "TIMESTAMP" if engine.dialect.name == "postgresql" else "DATETIME")):
                if nome not in rp:
                    con.execute(text(f"ALTER TABLE render_pedidos ADD COLUMN {nome} {tipo}"))
        if engine.dialect.name == "postgresql" and not colunas.get("email", {}).get("nullable", True):
            con.execute(text("ALTER TABLE contas ALTER COLUMN email DROP NOT NULL"))
        if "bella_estados" in insp.get_table_names():
            est = {c["name"] for c in insp.get_columns("bella_estados")}
            tipo = "TIMESTAMP" if engine.dialect.name == "postgresql" else "DATETIME"
            for nome, ddl in (("emocao", "VARCHAR(12) DEFAULT 'alegre' NOT NULL"), ("emocao_ate", tipo),
                              ("insistencias", "INTEGER DEFAULT 0 NOT NULL"),
                              ("agrado", "INTEGER DEFAULT 20 NOT NULL")):
                if nome not in est:
                    con.execute(text(f"ALTER TABLE bella_estados ADD COLUMN {nome} {ddl}"))
        if "bella_memorias" in insp.get_table_names():
            mem = {c["name"] for c in insp.get_columns("bella_memorias")}
            if "dia" not in mem:
                con.execute(text("ALTER TABLE bella_memorias ADD COLUMN dia VARCHAR(10)"))
        if "avisos_pendentes" in insp.get_table_names():
            pend = {c["name"] for c in insp.get_columns("avisos_pendentes")}
            if "valido_ate" not in pend:
                tipo = "TIMESTAMP" if engine.dialect.name == "postgresql" else "DATETIME"
                con.execute(text(f"ALTER TABLE avisos_pendentes ADD COLUMN valido_ate {tipo}"))


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
