"""Os fluxos de ponta a ponta: conta, canais, sistemas e a conversa."""
import database
from database import SessionLocal

TG = {"x-telegram-bot-api-secret-token": "tg-secreto"}


def _tg(cliente, texto, chat=777, uid=[0]):
    uid[0] += 1
    return cliente.post("/api/telegram/webhook", headers=TG, json={
        "update_id": uid[0], "message": {"chat": {"id": chat, "type": "private"},
                                         "from": {"username": "jeff"}, "text": texto}})


def _toque(cliente, dados, chat=777, uid=[1000]):
    uid[0] += 1
    return cliente.post("/api/telegram/webhook", headers=TG, json={
        "update_id": uid[0], "callback_query": {"id": "cb", "data": dados,
                                                "message": {"chat": {"id": chat}}}})


def _wa(cliente, texto, jid="5561988887777@s.whatsapp.net", mid=[0]):
    mid[0] += 1
    return cliente.post("/api/whatsapp/webhook/wa-secreto", json={
        "event": "messages.upsert", "data": {"key": {"remoteJid": jid, "id": f"m{mid[0]}", "fromMe": False},
                                             "pushName": "Jeff", "message": {"conversation": texto}}})


def _ligar_telegram(c):
    codigo = c.post("/api/conta/canais/telegram/codigo").json()["codigo"]
    _tg(c, f"/start {codigo}")


# ── conta ─────────────────────────────────────────────────────────
def test_cadastro_entrar_e_senha_errada(cliente):
    assert cliente.post("/api/auth/cadastro", json={"nome": "A", "usuario": "aa", "email": "x@y.z", "senha": "12345678"}).status_code == 422
    r = cliente.post("/api/auth/cadastro", json={"nome": "Ana", "usuario": "Ana_1", "email": "Ana@Solo.dev", "senha": "12345678"})
    assert r.status_code == 200 and r.json()["email"] == "ana@solo.dev"
    assert cliente.post("/api/auth/cadastro", json={"nome": "Ana", "usuario": "outra", "email": "ana@solo.dev", "senha": "12345678"}).status_code == 409
    cliente.post("/api/auth/sair")
    cliente.cookies.clear()
    assert cliente.get("/api/auth/eu").status_code == 401
    assert cliente.post("/api/auth/entrar", json={"email": "ana@solo.dev", "senha": "errada00"}).status_code == 401
    assert cliente.post("/api/auth/entrar", json={"email": "ana@solo.dev", "senha": "12345678"}).status_code == 200
    assert cliente.get("/api/auth/eu").json()["nome"] == "Ana"


def test_admin_pelo_email(cliente):
    r = cliente.post("/api/auth/cadastro", json={"nome": "Arq", "usuario": "arq", "email": "arquiteto@solo.dev", "senha": "12345678"})
    assert r.json()["admin"] is True


def test_admin_bloqueado_para_comum(logado):
    assert logado.get("/api/admin/status").status_code == 403


# ── canais ────────────────────────────────────────────────────────
def test_telegram_deep_link_vincula(logado, caixa):
    r = logado.post("/api/conta/canais/telegram/codigo").json()
    assert r["link"].startswith("https://t.me/SoloBot?start=")
    _tg(logado, f"/start {r['codigo']}")
    assert "agora é da sua Conta Solo" in caixa[-1][2]
    canais = logado.get("/api/conta").json()["canais"]
    assert canais[0]["conectado"] and canais[0]["rotulo"] == "@jeff"
    # uso único
    _tg(logado, f"/start {r['codigo']}", chat=888)
    assert "não vale mais" in caixa[-1][2]


def test_whatsapp_mensagem_pronta_vincula(logado, caixa):
    r = logado.post("/api/conta/canais/whatsapp/codigo").json()
    assert r["mensagem"].startswith("SOLO ") and "wa.me/5561999990000" in r["link"]
    _wa(logado, r["mensagem"].lower())
    assert "agora é da sua Conta Solo" in caixa[-1][2]


def test_castigo_apos_cinco_erros(logado, caixa):
    for _ in range(5):
        _wa(logado, "SOLO 000000", jid="5500@s.whatsapp.net")
    r = logado.post("/api/conta/canais/whatsapp/codigo").json()
    _wa(logado, r["mensagem"], jid="5500@s.whatsapp.net")
    assert "Muitas tentativas" in caixa[-1][2]


def test_desconhecido_nao_recebe_nada(cliente, caixa):
    """Quem não tem Conta Solo não arranca nem uma palavra do bot."""
    _tg(cliente, "oi", chat=12345)
    _tg(cliente, "/start", chat=12345)
    _wa(cliente, "oi", jid="5599@s.whatsapp.net")
    assert caixa == []


def test_desconhecido_com_codigo_ainda_e_atendido(logado, caixa):
    """O vínculo continua funcionando: quem manda código recebe resposta, certa ou errada."""
    _wa(logado, "SOLO 000000", jid="5598@s.whatsapp.net")
    assert caixa and "código" in caixa[-1][2].lower()


def test_boas_vindas_pode_voltar_pelo_env(cliente, caixa, monkeypatch):
    import config
    monkeypatch.setattr(config, "RESPONDER_DESCONHECIDOS", True)
    _tg(cliente, "oi", chat=12345)
    assert "Crie sua Conta Solo" in caixa[-1][2]


def test_webhooks_recusam_sem_segredo(cliente):
    assert cliente.post("/api/telegram/webhook", json={}).status_code == 403
    assert cliente.post("/api/whatsapp/webhook/errado", json={}).status_code == 403


# ── conectar sistemas (de dentro para fora) ───────────────────────
def test_conectar_sistema(logado, sistemas):
    assert logado.get("/api/conectar/fin").json()["nome"] == "Solo Finances"
    r = logado.post("/api/conectar", json={"app": "fin", "codigo": "CODFIN1"})
    assert r.status_code == 200, r.text
    assert r.json()["nome_remoto"] == "jefferson" and r.json()["retorno"] == "https://fin.example/bots"
    # código de uso único
    assert logado.post("/api/conectar", json={"app": "fin", "codigo": "CODFIN1"}).status_code == 400
    s = {x["chave"]: x for x in logado.get("/api/conta").json()["sistemas"]}
    assert s["fin"]["conectado"] and not s["rot"]["conectado"]


def test_conectar_exige_sessao(cliente, sistemas):
    assert cliente.post("/api/conectar", json={"app": "fin", "codigo": "CODFIN1"}).status_code == 401
    assert sistemas.codigos["fin"]  # nada foi consumido


def test_usuario_do_sistema_muda_de_conta(logado, sistemas):
    logado.post("/api/conectar", json={"app": "fin", "codigo": "CODFIN1"})
    logado.post("/api/auth/sair"); logado.cookies.clear()
    logado.post("/api/auth/cadastro", json={"nome": "Outra", "usuario": "outra", "email": "o@solo.dev", "senha": "12345678"})
    sistemas.codigos["fin"]["CODFIN2"] = ("4", "jefferson")
    r = logado.post("/api/conectar", json={"app": "fin", "codigo": "CODFIN2"}).json()
    assert r["trocou_de_conta"] is True
    db = SessionLocal()
    assert db.query(database.VinculoSistema).count() == 1
    db.close()


# ── a conversa ────────────────────────────────────────────────────
def test_hub_pergunta_e_encaminha_pendente(logado, sistemas, caixa):
    logado.post("/api/conectar", json={"app": "fin", "codigo": "CODFIN1"})
    logado.post("/api/conectar", json={"app": "rot", "codigo": "CODROT1"})
    _ligar_telegram(logado)

    _tg(logado, "comprei pão 8")
    assert "Para qual sistema" in caixa[-1][2]
    teclado = caixa[-1][3]["inline_keyboard"][0]
    assert [b["callback_data"] for b in teclado] == ["hub:app|fin", "hub:app|rot"]

    _toque(logado, "hub:app|fin")
    assert caixa[-1][2].startswith("💰 *Finances*") and "eco:comprei pão 8" in caixa[-1][2]
    assert sistemas.recebidos[-1][2]["usuario_id"] == "4"

    _tg(logado, "60 uber")                      # continua no modo Finances
    assert "eco:60 uber" in caixa[-1][2] and sistemas.recebidos[-1][0] == "fin"


def test_prefixo_troca_modo_e_sair_volta(logado, sistemas, caixa):
    logado.post("/api/conectar", json={"app": "fin", "codigo": "CODFIN1"})
    logado.post("/api/conectar", json={"app": "rot", "codigo": "CODROT1"})
    _ligar_telegram(logado)
    _tg(logado, "/rot hoje")
    assert "eco:hoje" in caixa[-1][2] and caixa[-1][3]["inline_keyboard"][1][0]["callback_data"] == "rot:ok|r|12"
    _toque(logado, "rot:ok|r|12")
    assert ("toque", "cb", "ok!", None) in caixa
    assert sistemas.recebidos[-1][1:] == ("acao", {**sistemas.recebidos[-1][2], "dados": "ok|r|12"})
    _tg(logado, "/fin")
    assert "eco:/ajuda" in caixa[-1][2]
    _tg(logado, "/sair")
    assert "De volta ao hub" in caixa[-1][2]


def test_um_sistema_so_vai_direto(logado, sistemas, caixa):
    logado.post("/api/conectar", json={"app": "rot", "codigo": "CODROT1"})
    _ligar_telegram(logado)
    _tg(logado, "banho")
    assert "eco:banho" in caixa[-1][2]


def test_sistema_nao_conectado(logado, sistemas, caixa):
    _ligar_telegram(logado)
    _tg(logado, "/fin saldo")
    assert "ainda não conectou" in caixa[-1][2]


def test_whatsapp_lista_numerada(logado, sistemas, caixa):
    logado.post("/api/conectar", json={"app": "rot", "codigo": "CODROT1"})
    r = logado.post("/api/conta/canais/whatsapp/codigo").json()
    _wa(logado, r["mensagem"])
    _wa(logado, "/rot hoje")
    assert "*1.* ✅ — Banho" in caixa[-1][2]
    _wa(logado, "1")
    assert "feito:ok|r|12" in caixa[-1][2]
    _wa(logado, "1")                            # uso único: vira texto comum
    assert "eco:1" in caixa[-1][2]


def test_idempotencia(logado, caixa):
    _ligar_telegram(logado)
    n = len(caixa)
    corpo = {"update_id": 99999, "message": {"chat": {"id": 777, "type": "private"}, "text": "/conta"}}
    logado.post("/api/telegram/webhook", headers=TG, json=corpo)
    logado.post("/api/telegram/webhook", headers=TG, json=corpo)
    assert len(caixa) == n + 1


def test_atividade_nao_guarda_texto(logado, sistemas, caixa):
    logado.post("/api/conectar", json={"app": "fin", "codigo": "CODFIN1"})
    _ligar_telegram(logado)
    _tg(logado, "/fin gastei 4200 no cartão")
    _tg(logado, "salário 9000")
    resumos = [a["resumo"] for a in logado.get("/api/conta").json()["atividade"]]
    assert "/fin" in resumos and "mensagem" in resumos
    assert not any("9000" in r or "4200" in r for r in resumos)


# ── avisos (sistema → pessoa) ─────────────────────────────────────
def test_aviso_chega_e_ativa_modo(logado, sistemas, caixa):
    logado.post("/api/conectar", json={"app": "fin", "codigo": "CODFIN1"})
    logado.post("/api/conectar", json={"app": "rot", "codigo": "CODROT1"})
    _ligar_telegram(logado)
    r = logado.post("/interno/enviar", headers={"X-Solo-Token": "tok-rot"},
                    json={"usuario_id": "1", "texto": "☀️ Bom dia! 3 missões hoje."})
    assert r.json()["entregues"] == 1
    assert caixa[-1][2].startswith("⚔️ *Rotinas*")
    _tg(logado, "pendentes")                    # responder ao aviso cai no Rotinas
    assert sistemas.recebidos[-1][0] == "rot"


def test_aviso_token_errado(cliente):
    r = cliente.post("/interno/enviar", headers={"X-Solo-Token": "nada"}, json={"usuario_id": "1", "texto": "x"})
    assert r.status_code == 403


def test_desconectar_sistema_avisa(logado, sistemas):
    logado.post("/api/conectar", json={"app": "fin", "codigo": "CODFIN1"})
    assert logado.delete("/api/conta/sistemas/fin").status_code == 200
    assert sistemas.recebidos[-1][:2] == ("fin", "desvinculado")


def test_paginas_servidas(cliente):
    for p in ("/", "/painel", "/conectar", "/admin"):
        assert cliente.get(p).status_code == 200


def _wa_eu(cliente, texto, jid, mid=[5000]):
    mid[0] += 1
    return cliente.post("/api/whatsapp/webhook/wa-secreto", json={
        "event": "messages.upsert", "data": {"key": {"remoteJid": jid, "id": f"e{mid[0]}", "fromMe": True},
                                             "message": {"conversation": texto}}})


def test_eco_do_proprio_aparelho(logado, sistemas, caixa):
    dono = "5561999990000@s.whatsapp.net"
    r = logado.post("/api/conta/canais/whatsapp/codigo").json()
    _wa_eu(logado, r["mensagem"], dono)                 # código passa, mesmo fromMe
    assert "agora é da sua Conta Solo" in caixa[-1][2]
    n = len(caixa)
    _wa_eu(logado, "💰 Finances resposta do bot", dono)  # eco da resposta: ignora
    _wa_eu(logado, "oi amigo, tudo bem?", "5511888887777@s.whatsapp.net")  # conversa pessoal
    _wa_eu(logado, "/menu", "5511888887777@s.whatsapp.net")  # comando para um amigo não vinculado
    assert len(caixa) == n
    _wa_eu(logado, "/conta", dono)
    assert len(caixa) == n + 1


# ── modo Bella (conversa pessoal) ─────────────────────────────────
def test_modo_bella_conversa_e_sai(logado, sistemas, caixa, monkeypatch):
    from nucleo import bella_conversa, grok
    logado.post("/api/conectar", json={"app": "fin", "codigo": "CODFIN1"})
    logado.post("/api/conectar", json={"app": "rot", "codigo": "CODROT1"})
    _ligar_telegram(logado)
    chamadas = []
    monkeypatch.setattr(grok, "gerar", lambda instr, texto, **kw: chamadas.append((instr, texto, kw)) or f"bella:{texto}")
    bella_conversa._MEMORIA.clear()

    antes = len(sistemas.recebidos)
    _tg(logado, "/bella")
    assert "sou a Bella" in caixa[-1][2] and not chamadas
    _tg(logado, "oi gata")
    assert "bella:oi gata" in caixa[-1][2] and len(sistemas.recebidos) == antes
    _tg(logado, "e agora")
    assert chamadas[-1][2]["historico"] == [("user", "oi gata"), ("assistant", "bella:oi gata")]
    _tg(logado, "/esquecer")
    assert "esqueci" in caixa[-1][2]
    _tg(logado, "/sair")
    assert "De volta ao hub" in caixa[-1][2]
    _tg(logado, "comprei pão 8")
    assert "Para qual sistema" in caixa[-1][2]


def test_modo_bella_falha_do_grok_nao_quebra(logado, sistemas, caixa, monkeypatch):
    from nucleo import grok
    logado.post("/api/conectar", json={"app": "fin", "codigo": "CODFIN1"})
    _ligar_telegram(logado)
    monkeypatch.setattr(grok, "gerar", lambda *a, **k: None)
    _tg(logado, "/bella oi")
    assert "Não consegui responder" in caixa[-1][2]


def test_papo_livre_vai_para_a_bella_sem_comando(logado, sistemas, caixa, monkeypatch):
    from nucleo import bella_conversa, grok, intencao
    logado.post("/api/conectar", json={"app": "fin", "codigo": "CODFIN1"})
    logado.post("/api/conectar", json={"app": "rot", "codigo": "CODROT1"})
    _ligar_telegram(logado)
    bella_conversa._MEMORIA.clear()
    monkeypatch.setattr(intencao, "_ia", lambda *a, **k: None)
    monkeypatch.setattr(grok, "gerar", lambda instr, texto, **kw: f"bella:{texto}")
    antes = len(sistemas.recebidos)
    _tg(logado, "me conta uma fantasia sua")
    assert "bella:me conta uma fantasia sua" in caixa[-1][2] and len(sistemas.recebidos) == antes
    _tg(logado, "comprei pão 8")                 # com número e sem IA: continua perguntando o sistema
    assert "Para qual sistema" in caixa[-1][2]
    monkeypatch.setattr(grok, "gerar", lambda *a, **k: None)
    _tg(logado, "outra conversa qualquer")        # sem Grok: o hub pergunta como antes
    assert "Para qual sistema" in caixa[-1][2]


def test_prompt_pelo_whatsapp_e_telegram(logado, sistemas, caixa, monkeypatch):
    from nucleo import prompts_bella
    logado.post("/api/conectar", json={"app": "fin", "codigo": "CODFIN1"})
    logado.post("/api/conectar", json={"app": "rot", "codigo": "CODROT1"})
    _ligar_telegram(logado)
    pedidos = []
    monkeypatch.setattr(prompts_bella, "criar", lambda pedido, chave=None, categoria="realismo", **k: pedidos.append(pedido) or "PROMPT-PRONTO:" + pedido)
    antes = len(sistemas.recebidos)
    _tg(logado, "/prompt cozinha com cosplay")
    assert "PROMPT-PRONTO:cozinha com cosplay" in caixa[-1][2]
    _tg(logado, "crie um prompt de odalisca na cobertura")
    assert "PROMPT-PRONTO:de odalisca na cobertura" in caixa[-1][2]
    _tg(logado, "/bella")
    _tg(logado, "gere um prompt aleatório")
    assert pedidos[-1] == "" and len(sistemas.recebidos) == antes
    monkeypatch.setattr(prompts_bella, "criar", lambda *a, **k: None)
    _tg(logado, "/prompt bar")
    assert "Não consegui criar o prompt" in caixa[-1][2]


def test_imagem_de_referencia_no_telegram(logado, sistemas, caixa, monkeypatch):
    from canais import telegram
    from nucleo import prompts_bella
    logado.post("/api/conectar", json={"app": "fin", "codigo": "CODFIN1"})
    _ligar_telegram(logado)
    prompts_bella._REFERENCIAS.clear()
    monkeypatch.setattr(telegram, "baixar", lambda f: b"\xff\xd8JPEGDATA")
    pedidos = []
    monkeypatch.setattr(prompts_bella, "criar", lambda pedido, chave=None, categoria="realismo", **k: pedidos.append(pedido) or "PROMPT:" + pedido)

    def foto(legenda=None, uid=[90000]):
        uid[0] += 1
        msg = {"chat": {"id": 777, "type": "private"}, "from": {"username": "jeff"}, "photo": [{"file_id": "a"}, {"file_id": "b"}]}
        if legenda:
            msg["caption"] = legenda
        return logado.post("/api/telegram/webhook", headers=TG, json={"update_id": uid[0], "message": msg})

    foto()
    assert "Recebi a referência" in caixa[-1][2] and pedidos == []
    assert prompts_bella.referencia("telegram:" + str(next(iter(k for k in prompts_bella._REFERENCIAS)).split(":")[1]))
    foto("bar à noite, use o penteado")
    assert pedidos == ["bar à noite, use o penteado"] and "PROMPT:bar à noite" in caixa[-1][2]


def test_imagem_de_referencia_no_whatsapp(logado, sistemas, caixa, monkeypatch):
    import base64
    from nucleo import prompts_bella
    logado.post("/api/conectar", json={"app": "fin", "codigo": "CODFIN1"})
    prompts_bella._REFERENCIAS.clear()
    pedidos = []
    monkeypatch.setattr(prompts_bella, "criar", lambda pedido, chave=None, categoria="realismo", **k: pedidos.append(pedido) or "PROMPT:" + pedido)
    jid = "5561988887777@s.whatsapp.net"
    codigo = logado.post("/api/conta/canais/whatsapp/codigo").json()["codigo"]
    _wa(logado, f"SOLO {codigo}", jid)

    def imagem(legenda, mid=[7000]):
        mid[0] += 1
        return logado.post("/api/whatsapp/webhook/wa-secreto", json={
            "event": "messages.upsert", "data": {"key": {"remoteJid": jid, "id": f"img{mid[0]}", "fromMe": False},
                                                 "pushName": "Jeff", "message": {
                "imageMessage": {"mimetype": "image/jpeg", "caption": legenda},
                "base64": base64.b64encode(b"\xff\xd8DADOS").decode()}}})

    imagem("")
    assert len(prompts_bella._REFERENCIAS) == 1 and pedidos == []
    imagem("cozinha à noite")
    assert pedidos == ["cozinha à noite"]


def test_promptmodelo_no_hub(logado, sistemas, caixa, monkeypatch):
    from nucleo import prompts_bella
    logado.post("/api/conectar", json={"app": "fin", "codigo": "CODFIN1"})
    _ligar_telegram(logado)
    visto = []
    monkeypatch.setattr(prompts_bella, "criar", lambda pedido, chave=None, categoria="realismo", **k: visto.append((pedido, categoria)) or "PROMPT:" + categoria)
    _tg(logado, "/promptmodelo cabelo ruivo")
    assert visto[-1] == ("cabelo ruivo", "modelo") and "PROMPT:modelo" in caixa[-1][2]
    _tg(logado, "/promptmodelo")
    assert visto[-1] == ("", "modelo")
    _tg(logado, "/prompt bar")
    assert visto[-1] == ("bar", "realismo")


def test_video_com_legenda_base_no_telegram_e_no_whatsapp(logado, sistemas, caixa, monkeypatch):
    import base64
    from canais import telegram
    from nucleo import fila_render
    logado.post("/api/conectar", json={"app": "fin", "codigo": "CODFIN1"})
    _ligar_telegram(logado)
    recebidos = []
    monkeypatch.setattr(fila_render, "video_de_upload",
                        lambda db, conta, conteudo, mime, descricao="": recebidos.append((conteudo[:4], mime, descricao)) or "VIDEO-BASE-OK")
    monkeypatch.setattr(telegram, "baixar", lambda f: b"MP4!" + f.encode())

    def tg(msg, uid=[91000]):
        uid[0] += 1
        return logado.post("/api/telegram/webhook", headers=TG, json={"update_id": uid[0], "message": {
            "chat": {"id": 777, "type": "private"}, "from": {"username": "jeff"}, **msg}})

    tg({"video": {"file_id": "v1", "mime_type": "video/mp4", "file_size": 1000}, "caption": "/base ela dança"})
    assert recebidos[-1] == (b"MP4!", "video/mp4", "ela dança") and "VIDEO-BASE-OK" in caixa[-1][2]
    tg({"document": {"file_id": "v2", "mime_type": "video/mp4", "file_size": 1000}, "caption": "/base"})   # como arquivo
    assert recebidos[-1] == (b"MP4!", "video/mp4", "")
    tg({"video": {"file_id": "v3", "mime_type": "video/mp4", "file_size": 30 * 1024 * 1024}, "caption": "/base"})
    assert len(recebidos) == 2 and "20 MB" in caixa[-1][2]                     # grande demais para o bot baixar
    tg({"video": {"file_id": "v4", "mime_type": "video/mp4", "file_size": 1000}})
    assert len(recebidos) == 2 and "legenda `/base`" in caixa[-1][2]           # sem legenda: só explica

    jid = "5561988887777@s.whatsapp.net"
    codigo = logado.post("/api/conta/canais/whatsapp/codigo").json()["codigo"]
    _wa(logado, f"SOLO {codigo}", jid)

    def wa(mensagem, mid=[8000]):
        mid[0] += 1
        return logado.post("/api/whatsapp/webhook/wa-secreto", json={
            "event": "messages.upsert", "data": {"key": {"remoteJid": jid, "id": f"vid{mid[0]}", "fromMe": False},
                                                 "pushName": "Jeff", "message": {
                **mensagem, "base64": base64.b64encode(b"WAMP4").decode()}}})

    wa({"videoMessage": {"mimetype": "video/mp4", "caption": "/base no sofá"}})
    assert recebidos[-1] == (b"WAMP", "video/mp4", "no sofá")
    wa({"documentMessage": {"mimetype": "video/mp4", "caption": "/base"}})                     # vídeo como documento
    assert recebidos[-1] == (b"WAMP", "video/mp4", "")
