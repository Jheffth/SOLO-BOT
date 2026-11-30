"""Grok opcional: isolamento de provedores, texto, autenticação e voz separada."""
import json
from types import SimpleNamespace
import httpx
import pytest
from fastapi import HTTPException
from pydantic import ValidationError
import config
from nucleo import bella_conversa, grok, programas
from routers import bella
WORD = {"id": "a" * 32, "frase": "Faça {pedido}", "tipo": "word"}
def test_grok_transport(monkeypatch):
    recebidos = []
    class Cliente:
        def __init__(self, **kwargs):
            assert kwargs == {"timeout": 18, "follow_redirects": False}
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def post(self, url, **kwargs):
            recebidos.append((url, kwargs))
            return httpx.Response(200, request=httpx.Request("POST", url), json={
                "status": "completed", "output": [
                    {"type": "reasoning", "content": [{"type": "output_text", "text": "privado"}]},
                    {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "Um sorriso para você."}]}]})
    monkeypatch.setattr(config, "GROK_API_KEY", "chave-falsa")
    monkeypatch.setattr(grok.httpx, "Client", Cliente)
    assert grok.gerar("regra", "pedido") == "Um sorriso para você."
    url, k = recebidos[0]
    assert url == grok.API and k["headers"] == {"Authorization": "Bearer chave-falsa"}
    assert k["json"]["store"] is False and "tools" not in k["json"]
    assert k["json"]["input"] == [{"role": "system", "content": "regra"}, {"role": "user", "content": "pedido"}]
def test_sem_chave_nao_chama_rede(monkeypatch):
    monkeypatch.setattr(config, "GROK_API_KEY", "")
    monkeypatch.setattr(grok.httpx, "Client", lambda **k: pytest.fail("rede sem chave"))
    assert grok.gerar("regra", "pedido") is None
def test_falha_nao_vaza_chave(monkeypatch, caplog):
    monkeypatch.setattr(config, "GROK_API_KEY", "segredo-falso")
    def falhar(**k): raise RuntimeError("segredo-falso")
    monkeypatch.setattr(grok.httpx, "Client", falhar)
    assert grok.gerar("regra", "pedido") is None
    assert "segredo-falso" not in caplog.text
@pytest.mark.parametrize("modo,provedor", [("normal", "gemini"), ("safada", "grok")])
def test_word_provedor_explicito(monkeypatch, modo, provedor):
    calls = []
    def gerar(prompt, texto, **opcoes):
        calls.append((prompt, json.loads(texto)))
        return json.dumps({"comando_id": WORD["id"], "acao": "escrever", "texto": "Um sorriso só para você.", "confianca": .99})
    escolhido = getattr(programas, provedor)
    outro = programas.grok if provedor == "gemini" else programas.gemini
    monkeypatch.setattr(escolhido, "gerar", gerar)
    monkeypatch.setattr(outro, "gerar", lambda *a, **k: pytest.fail("provedor errado"))
    r = programas.interpretar("Crie uma mensagem", [WORD], modo=modo)
    assert r["acao"] == "escrever" and len(calls) == 1
def test_sem_fallback_gemini(monkeypatch):
    monkeypatch.setattr(grok, "gerar", lambda *a, **k: None)
    monkeypatch.setattr(programas.gemini, "gerar", lambda *a, **k: pytest.fail("fallback"))
    assert programas.interpretar("Crie uma mensagem", [WORD], modo="safada")["motivo"] == "indisponivel"
@pytest.mark.parametrize("resposta", [None, "", "a" * 2001, "texto\x00inválido"])
def test_conversa_rejeita_saida_invalida(monkeypatch, resposta):
    monkeypatch.setattr(grok, "gerar", lambda *a, **k: resposta)
    assert bella_conversa.responder("Fale comigo") is None
def autenticar(monkeypatch):
    conta = SimpleNamespace(id=123, bella_hash="hash-teste")
    monkeypatch.setattr(bella, "_autenticar", lambda db, chave: conta if chave == "teste" else (_ for _ in ()).throw(HTTPException(401)))
    monkeypatch.setattr(bella, "_JANELAS_CONVERSA", {})
    return conta
def test_rota_separa_texto_e_elevenlabs(monkeypatch):
    conta = autenticar(monkeypatch)
    monkeypatch.setattr(bella_conversa, "responder", lambda texto, *a, **k: "Um sorriso para você.")
    monkeypatch.setattr(bella.roteador, "atender_texto", lambda *a, **k: pytest.fail("conversa chamou sistemas"))
    capturado = []
    monkeypatch.setattr(bella, "_guardar_fala", lambda *a: capturado.append(a) or "id-voz")
    r = bella.conversa(bella.PedidoConversa(texto="Fale uma mensagem", modo="safada"), "teste", None)
    assert r == {"texto": "Um sorriso para você.", "falar": "Um sorriso para você.", "opcoes": [], "voz_id": "id-voz"}
    assert capturado[0][0] is conta and capturado[0][1][0]["falado"] == r["texto"]
def test_rota_exige_chave_e_falha_clara(monkeypatch):
    autenticar(monkeypatch)
    monkeypatch.setattr(bella_conversa, "responder", lambda texto, *a, **k: None)
    pedido = bella.PedidoConversa(texto="Fale comigo", modo="safada")
    with pytest.raises(HTTPException) as erro: bella.conversa(pedido, "errada", None)
    assert erro.value.status_code == 401
    with pytest.raises(HTTPException) as erro: bella.conversa(pedido, "teste", None)
    assert erro.value.status_code == 503
def test_contrato_modo_e_limites():
    assert bella.PedidoPrograma(texto="crie", comandos=[WORD]).modo == "normal"
    for dados in [{"texto": "oi", "modo": "livre"}, {"texto": "a" * 2001, "modo": "safada"}, {"texto": "oi", "modo": "safada", "chave_grok": "proibida"}]:
        with pytest.raises(ValidationError): bella.PedidoConversa(**dados)
@pytest.mark.parametrize("status", ["incomplete", "in_progress", "failed"])
def test_nao_entrega_resposta_incompleta(monkeypatch, status):
    class Cliente:
        def __init__(self, **kwargs): pass
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def post(self, url, **kwargs):
            return httpx.Response(200, request=httpx.Request("POST", url), json={"status": status, "output": []})
    monkeypatch.setattr(config, "GROK_API_KEY", "falsa")
    monkeypatch.setattr(grok.httpx, "Client", Cliente)
    assert grok.gerar("regra", "pedido") is None
def test_rota_word_transmite_opcao(monkeypatch):
    autenticar(monkeypatch)
    monkeypatch.setattr(bella, "_JANELAS_PROGRAMAS", {})
    calls = []
    monkeypatch.setattr(programas, "interpretar", lambda texto, comandos, modo: calls.append(modo) or {"texto": "teste"})
    for modo in ["normal", "safada"]:
        bella.programa(bella.PedidoPrograma(texto="Crie uma mensagem", comandos=[WORD], modo=modo), "teste", None)
    assert calls == ["normal", "safada"]
def test_conteudo_adulto_desligado_por_padrao(monkeypatch):
    monkeypatch.setattr(config, "BELLA_CONTEUDO_ADULTO", False)
    assert "Sem descrição sexual explícita" in bella_conversa.prompt()
def test_conteudo_adulto_ligado_mantem_limites_fixos(monkeypatch):
    monkeypatch.setattr(config, "BELLA_CONTEUDO_ADULTO", True)
    p = bella_conversa.prompt()
    assert "Sem descrição sexual explícita" not in p
    for limite in ("menores de 18 anos", "consentimento", "pessoas reais", "exclusividade", "pare"):
        assert limite in p
    assert programas.estilo() == bella_conversa.estilo()
@pytest.fixture
def memoria(monkeypatch):
    monkeypatch.setattr(bella_conversa, "_MEMORIA", {})
    monkeypatch.setattr(config, "BELLA_MEMORIA_TURNOS", 3)
    monkeypatch.setattr(config, "BELLA_MEMORIA_MINUTOS", 30)
    monkeypatch.setattr(config, "BELLA_CONVERSA_MAX_CHARS", 900)
def _grok_registra(monkeypatch, respostas):
    vistos = []
    fila = iter(respostas)
    def gerar(instrucao, texto, **opcoes):
        vistos.append((instrucao, texto, opcoes.get("historico")))
        return next(fila)
    monkeypatch.setattr(grok, "gerar", gerar)
    return vistos
def test_resposta_ate_900_aceita_e_acima_do_limite_rejeita(memoria, monkeypatch):
    _grok_registra(monkeypatch, ["a" * 900, "a" * 1008, "a" * 1009])
    assert bella_conversa.responder("oi") == "a" * 900
    assert bella_conversa.responder("oi") == "a" * 1008
    assert bella_conversa.responder("oi") is None
    assert "até 900 caracteres" in bella_conversa.prompt()
def test_memoria_envia_trocas_anteriores_na_ordem(memoria, monkeypatch):
    vistos = _grok_registra(monkeypatch, ["r1", "r2", "r3"])
    for fala in ("m1", "m2", "m3"):
        bella_conversa.responder(fala, conta_id=7)
    assert vistos[0][2] == [] and vistos[1][2] == [("user", "m1"), ("assistant", "r1")]
    assert vistos[2][2] == [("user", "m1"), ("assistant", "r1"), ("user", "m2"), ("assistant", "r2")]
def test_memoria_limita_turnos_e_isola_contas(memoria, monkeypatch):
    vistos = _grok_registra(monkeypatch, ["r"] * 6)
    for i in range(4):
        bella_conversa.responder(f"m{i}", conta_id=1)
    assert [h[1] for h in vistos[3][2] if h[0] == "user"] == ["m0", "m1", "m2"]
    bella_conversa.responder("outra", conta_id=2)
    assert vistos[4][2] == []
    bella_conversa.responder("m4", conta_id=1)
    assert [h[1] for h in vistos[5][2] if h[0] == "user"] == ["m1", "m2", "m3"]
def test_memoria_expira_e_pode_ser_apagada(memoria, monkeypatch):
    vistos = _grok_registra(monkeypatch, ["r", "r", "r"])
    agora = [1000.0]
    monkeypatch.setattr(bella_conversa.time, "monotonic", lambda: agora[0])
    bella_conversa.responder("a", conta_id=1)
    agora[0] += 29 * 60
    bella_conversa.responder("b", conta_id=1)
    assert vistos[1][2] == [("user", "a"), ("assistant", "r")]
    agora[0] += 31 * 60
    bella_conversa.responder("c", conta_id=1)
    assert vistos[2][2] == []
    bella_conversa.esquecer(1)
    assert bella_conversa._historico(1) == []
def test_memoria_desligada_ou_sem_conta_nao_guarda(memoria, monkeypatch):
    vistos = _grok_registra(monkeypatch, ["r", "r", "r"])
    bella_conversa.responder("a")
    bella_conversa.responder("b")
    assert vistos[1][2] == [] and bella_conversa._MEMORIA == {}
    monkeypatch.setattr(config, "BELLA_MEMORIA_TURNOS", 0)
    bella_conversa.responder("c", conta_id=1)
    assert bella_conversa._MEMORIA == {}
def test_resposta_invalida_nao_entra_na_memoria(memoria, monkeypatch):
    _grok_registra(monkeypatch, [None, "texto\x00ruim"])
    assert bella_conversa.responder("a", conta_id=1) is None
    assert bella_conversa.responder("b", conta_id=1) is None
    assert bella_conversa._MEMORIA == {}
def test_grok_envia_historico_entre_regra_e_pedido(monkeypatch):
    corpos = []
    class Cliente:
        def __init__(self, **kwargs): pass
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def post(self, url, **kwargs):
            corpos.append(kwargs["json"])
            return httpx.Response(200, request=httpx.Request("POST", url), json={"status": "completed", "output": [
                {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "ok"}]}]})
    monkeypatch.setattr(config, "GROK_API_KEY", "falsa")
    monkeypatch.setattr(grok.httpx, "Client", Cliente)
    assert grok.gerar("regra", "agora", historico=[("user", "antes"), ("assistant", "resposta")]) == "ok"
    assert [m["role"] for m in corpos[0]["input"]] == ["system", "user", "assistant", "user"]
    assert corpos[0]["input"][-1]["content"] == "agora"
def test_rota_apaga_memoria_da_conta(memoria, monkeypatch):
    conta = autenticar(monkeypatch)
    bella_conversa._lembrar(conta.id, "a", "b")
    assert bella.esquecer_conversa("teste", None) == {"ok": True}
    assert bella_conversa._historico(conta.id) == []
class _ClienteSaldo:
    resposta = None
    chamadas = []
    def __init__(self, **kwargs): pass
    def __enter__(self): return self
    def __exit__(self, *args): pass
    def get(self, url, **kwargs):
        type(self).chamadas.append((url, kwargs.get("headers")))
        return type(self).resposta
def _saldo_cenario(monkeypatch, resposta):
    _ClienteSaldo.resposta = resposta
    _ClienteSaldo.chamadas = []
    monkeypatch.setattr(config, "XAI_MANAGEMENT_KEY", "chave-gestao-falsa")
    monkeypatch.setattr(config, "XAI_TEAM_ID", "time-1")
    monkeypatch.setattr(grok, "_SALDO", {"quando": 0.0, "valor": None})
    monkeypatch.setattr(grok.httpx, "Client", _ClienteSaldo)
def test_saldo_grok_converte_centavos_e_usa_chave_de_gerenciamento(monkeypatch):
    req = httpx.Request("GET", "https://x")
    _saldo_cenario(monkeypatch, httpx.Response(200, request=req, json={"changes": [], "total": {"val": "-1050"}}))
    assert grok.saldo() == {"saldo_usd": 10.5}
    url, cab = _ClienteSaldo.chamadas[0]
    assert url == "https://management-api.x.ai/v1/billing/teams/time-1/prepaid/balance"
    assert cab == {"Authorization": "Bearer chave-gestao-falsa"}
    grok.saldo()
    assert len(_ClienteSaldo.chamadas) == 1
    grok.saldo(forcar=True)
    assert len(_ClienteSaldo.chamadas) == 2
@pytest.mark.parametrize("status,trecho", [(401, "recusou"), (403, "recusou"), (404, "time"), (500, "Não consegui")])
def test_saldo_grok_erros_claros_sem_vazar_chave(monkeypatch, caplog, status, trecho):
    _saldo_cenario(monkeypatch, httpx.Response(status, request=httpx.Request("GET", "https://x")))
    r = grok.saldo()
    assert trecho in r["erro"] and "chave-gestao-falsa" not in str(r) and "chave-gestao-falsa" not in caplog.text
def test_saldo_grok_desligado_sem_chaves(monkeypatch):
    monkeypatch.setattr(config, "XAI_MANAGEMENT_KEY", "")
    monkeypatch.setattr(grok.httpx, "Client", lambda **k: pytest.fail("rede sem chave"))
    assert grok.saldo_disponivel() is False and "erro" in grok.saldo()
def test_rota_admin_grok(monkeypatch):
    from routers import admin
    monkeypatch.setattr(config, "XAI_MANAGEMENT_KEY", "")
    assert admin.painel_grok(None) == {"disponivel": False}
    monkeypatch.setattr(config, "XAI_MANAGEMENT_KEY", "k")
    monkeypatch.setattr(config, "XAI_TEAM_ID", "t")
    chamadas = []
    monkeypatch.setattr(grok, "saldo", lambda forcar=False: chamadas.append(forcar) or {"saldo_usd": 3.0})
    assert admin.painel_grok(None, atualizar=True) == {"disponivel": True, "saldo_usd": 3.0} and chamadas == [True]
# ── Bella cria prompts (realismo sensual) ─────────────────────────
def _prompt_valido(extra=""):
    from nucleo import prompts_bella
    return prompts_bella.MODELO_REALISMO.replace("[CENÁRIO E GESTO: onde está, o que a mão faz, ombros soltos]", "de pé na cozinha " + extra)
def test_pedido_de_prompt_e_reconhecido():
    from nucleo import prompts_bella as pb
    assert pb.pedido_de("/prompt cozinha, cosplay") == "cozinha, cosplay"
    assert pb.pedido_de("Bella, crie um prompt de odalisca na cobertura") == "de odalisca na cobertura"
    assert pb.pedido_de("gera outro prompt: bar à noite") == "bar à noite"
    assert pb.pedido_de("/prompt") == "" and pb.pedido_de("crie um prompt aleatório") == ""
    assert pb.pedido_de("como está o tempo") is None and pb.pedido_de("o prompt do sistema") is None
    assert pb.pedido_de("próximo aleatório", "x") is None
    pb._lembrar("x")
    assert pb.pedido_de("próximo aleatório", "x") == ""
def test_criar_prompt_usa_grok_e_valida(monkeypatch):
    from nucleo import grok, prompts_bella as pb
    vistos = []
    monkeypatch.setattr(grok, "gerar", lambda instr, texto, **kw: vistos.append((instr, texto, kw)) or _prompt_valido())
    texto = pb.criar("cozinha com cosplay", "c1")
    assert texto and "cozinha" in texto
    assert texto.endswith("não cruzar as pernas.\n" + pb.TAG_FINAL) and texto.count("Spicy mode") == 1
    instr, entrada, kw = vistos[0]
    assert entrada == "Pedido: cozinha com cosplay" and "MODELO:" in instr and "18+" in instr and kw["max_tokens"] >= 2048
    pb.criar("", "c1")
    assert "aleatório" in vistos[1][1]
    monkeypatch.setattr(grok, "gerar", lambda *a, **k: "curto demais")
    assert pb.criar("x") is None
    monkeypatch.setattr(grok, "gerar", lambda *a, **k: None)
    assert pb.criar("x") is None
    monkeypatch.setattr(grok, "gerar", lambda *a, **k: "```text\n" + _prompt_valido() + "\n```")
    assert not pb.criar("x").startswith("```")
    monkeypatch.setattr(grok, "gerar", lambda *a, **k: _prompt_valido() + "\n" + pb.TAG_FINAL)
    assert pb.criar("x").count("Spicy mode") == 1
def test_rota_conversa_cria_prompt_e_fala_curto(monkeypatch):
    from nucleo import prompts_bella as pb
    monkeypatch.setattr(pb, "criar", lambda pedido, chave=None, categoria="realismo", **k: "PROMPT:" + pedido)
    conta = SimpleNamespace(id=7)
    monkeypatch.setattr(bella, "_autenticar", lambda db, chave: conta)
    monkeypatch.setattr(bella, "_limitar", lambda *a: None)
    guardado = {}
    monkeypatch.setattr(bella, "_guardar_fala", lambda c, mensagens, falar, x: guardado.update(m=mensagens, f=falar) or "vid")
    r = bella.conversa(bella.PedidoConversa(texto="crie um prompt de bar", modo="safada"), "k", None)
    assert r["texto"] == pb.MARCA_PROMPT + "\nPROMPT:de bar" and r["falar"] == pb.FALADO and guardado["f"] == pb.FALADO
def test_referencia_vai_ao_grok_so_para_roupa(monkeypatch):
    from nucleo import grok, prompts_bella as pb
    pb._REFERENCIAS.clear()
    assert "JPG" in pb.guardar_referencia("c", "image/gif", b"x")
    assert pb.guardar_referencia("c", "image/jpg", b"\xff\xd8abc") is None
    vistos = []
    monkeypatch.setattr(grok, "gerar", lambda instr, texto, **kw: vistos.append((instr, texto, kw)) or _prompt_valido())
    assert pb.criar("bar à noite", "c")
    instr, entrada, kw = vistos[0]
    assert "SOMENTE a roupa" in instr and kw["imagens"][0][0] == "image/jpeg" and entrada == "Pedido: bar à noite"
    assert pb.criar("", "c") and "roupa da imagem" in vistos[1][1]
    assert pb.criar("sem referência cozinha", "c") and vistos[2][2]["imagens"] is None and "SOMENTE a roupa" not in vistos[2][0]
    assert pb.referencia("c") is None
    assert pb.criar("outro", "c") and vistos[3][2]["imagens"] is None
def test_referencia_expira_e_recusa(monkeypatch):
    from nucleo import grok, prompts_bella as pb
    pb._REFERENCIAS.clear()
    pb.guardar_referencia("c", "image/png", b"abc")
    monkeypatch.setattr(pb, "_REFERENCIA_MIN", 0)
    assert pb.referencia("c") is None
    monkeypatch.setattr(pb, "_REFERENCIA_MIN", 15)
    pb.guardar_referencia("c", "image/png", b"abc")
    monkeypatch.setattr(grok, "gerar", lambda *a, **k: "RECUSA: a pessoa parece menor de idade")
    with pytest.raises(pb.Recusa):
        pb.criar("x", "c")
    assert pb.pedido_da_legenda("bar à noite") == "bar à noite" and pb.pedido_da_legenda("crie um prompt bar") == "bar"
def test_grok_envia_imagem(monkeypatch):
    enviados = []
    class Cliente:
        def __init__(self, **kw): pass
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def post(self, url, **kw):
            enviados.append(kw["json"])
            return httpx.Response(200, request=httpx.Request("POST", url), json={"status": "completed", "output": [
                {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "ok"}]}]})
    monkeypatch.setattr(config, "GROK_API_KEY", "k")
    monkeypatch.setattr(grok.httpx, "Client", Cliente)
    assert grok.gerar("regra", "veja", imagens=[("image/png", "QUJD")], modelo="grok-visao") == "ok"
    corpo = enviados[0]
    assert corpo["model"] == "grok-visao"
    assert corpo["input"][-1]["content"] == [{"type": "input_text", "text": "veja"},
                                             {"type": "input_image", "image_url": "data:image/png;base64,QUJD"}]
def test_solicitacao_modelo_nova_e_categoria_do_proximo():
    from nucleo import prompts_bella as pb
    assert pb.solicitacao("/promptmodelo cabelo ruivo, pele morena") == ("modelo", "cabelo ruivo, pele morena")
    assert pb.solicitacao("/promptmodelo") == ("modelo", "")
    assert pb.solicitacao("crie um prompt de modelo nova aleatória") == ("modelo", "")
    assert pb.solicitacao("/prompt bar") == ("realismo", "bar")
    pb._lembrar("m1", "modelo")
    assert pb.solicitacao("próximo aleatório", "m1") == ("modelo", "")
    pb._lembrar("m1", "realismo")
    assert pb.solicitacao("próximo aleatório", "m1") == ("realismo", "")
def test_criar_modelo_nova_usa_instrucao_propria(monkeypatch):
    from nucleo import grok, prompts_bella as pb
    pb._REFERENCIAS.clear()
    pb.guardar_referencia("m2", "image/png", b"abc")
    vistos = []
    nova = pb.MODELO_NOVA.replace("[SEXO E IDADE: mulher de 25 anos]", "mulher de 25 anos")
    monkeypatch.setattr(grok, "gerar", lambda instr, texto, **kw: vistos.append((instr, texto, kw)) or nova)
    texto = pb.criar("cabelo ruivo", "m2", "modelo")
    instr, entrada, kw = vistos[0]
    assert "mulher (sexo feminino) de 25 anos" in instr and "SOMENTE a roupa" not in instr
    assert kw["imagens"] == [("image/png", "YWJj")] and entrada == "Pedido: cabelo ruivo"
    assert "guia da modelo nova" in instr
    assert texto.endswith(pb.TAG_FINAL) and pb._recente("m2") == "modelo"
    pb.criar("", "m2", "modelo")
    assert "características da imagem" in vistos[1][1]
    pb.criar("sem referência", "m2", "modelo")
    assert vistos[2][2]["imagens"] is None and "guia da modelo nova" not in vistos[2][0] and "tudo aleatório" in vistos[2][1]
    monkeypatch.setattr(grok, "gerar", lambda *a, **k: "RECUSA: pedido de menor de idade")
    with pytest.raises(pb.Recusa):
        pb.criar("uma adolescente", "m2", "modelo")
def test_promptroupa_reconhece_pedido_e_nao_confunde_com_prompt():
    from nucleo import prompts_bella as pb
    assert pb.solicitacao("/promptroupa lingerie preta") == ("roupa", "lingerie preta")
    assert pb.solicitacao("/promptroupa") == ("roupa", "")
    assert pb.solicitacao("crie um prompt de roupa de enfermeira") == ("roupa", "de enfermeira")
    assert pb.solicitacao("/prompt cozinha") == ("realismo", "cozinha")
    assert pb.solicitacao("crie um prompt de modelo ruiva")[0] == "modelo"
def test_criar_roupa_sem_9x16_sem_tag_e_com_referencia(monkeypatch):
    from nucleo import grok, prompts_bella as pb
    pb._REFERENCIAS.clear()
    pb.guardar_referencia("r1", "image/png", b"abc")
    vistos = []
    roupa = pb.MODELO_ROUPA.replace("[DESCRIÇÃO COMPLETA PEÇA POR PEÇA: tipo de cada peça, cor exata, comprimento, decote, mangas, cintura, corte e caimento]",
                                    "um conjunto de lingerie preta de renda com sutiã e calcinha")
    monkeypatch.setattr(grok, "gerar", lambda instr, texto, **kw: vistos.append((instr, texto, kw)) or roupa)
    texto = pb.criar("", "r1", "roupa")
    instr, entrada, kw = vistos[0]
    assert texto == roupa and "Spicy mode" not in texto and "9:16" not in texto
    assert kw["imagens"] == [("image/png", "YWJj")] and "TODA a roupa" in instr and "copie fielmente" in entrada
    assert pb._recente("r1") == "roupa"
    pb.criar("sem referência vestido vermelho", "r1", "roupa")
    assert vistos[1][2]["imagens"] is None and "TODA a roupa" not in vistos[1][0]
    monkeypatch.setattr(grok, "gerar", lambda *a, **k: "texto qualquer que não começa pelo modelo " * 30)
    assert pb.criar("x", "r1", "roupa") is None
    monkeypatch.setattr(grok, "gerar", lambda *a, **k: "RECUSA: uniforme escolar")
    with pytest.raises(pb.Recusa):
        pb.criar("uniforme escolar", "r1", "roupa")
def test_posehot_reconhece_pedido_e_cria_pose(monkeypatch):
    from nucleo import grok, prompts_bella as pb
    assert pb.solicitacao("/posehot de bruços") == ("pose", "de bruços")
    assert pb.solicitacao("/posehot") == ("pose", "")
    assert pb.solicitacao("crie um prompt de pose sentada") == ("pose", "sentada")
    assert pb.solicitacao("/prompt cozinha")[0] == "realismo"
    pb._REFERENCIAS.clear()
    pb.guardar_referencia("p1", "image/png", b"abc")
    vistos = []
    pose = pb.MODELO_POSE.replace("[POSE: postura geral do corpo (em pé, sentada, deitada, de joelhos, apoiada), inclinação do tronco e arqueamento das costas, posição dos quadris e dos ombros, peso do corpo]", "deitada de bruços com as costas arqueadas")
    monkeypatch.setattr(grok, "gerar", lambda instr, texto, **kw: vistos.append((instr, texto, kw)) or pose)
    texto = pb.criar("", "p1", "pose")
    instr, entrada, kw = vistos[0]
    assert texto == pose
    assert kw["imagens"] == [("image/png", "YWJj")]
    assert "SOMENTE a pose" in instr
    assert "copie fielmente a pose" in entrada
    assert pb._recente("p1") == "pose"
    # Pedido com parceiro no novo padrão (tall handsome muscular man with black hair)
    monkeypatch.setattr(grok, "gerar", lambda *a, **k: pose)
    texto2 = pb.criar("missionary with the tall handsome muscular man with black hair", "p1", "pose")
    assert texto2 == pose
def test_todo_prompt_sai_marcado_para_a_caixa_de_copiar(monkeypatch):
    """Regra: toda categoria de prompt (inclusive as futuras) é marcada, para o Bella.exe abrir a caixa de copiar."""
    from nucleo import prompts_bella as pb, roteador
    comandos = {"realismo": "/prompt x", "modelo": "/promptmodelo x", "roupa": "/promptroupa x", "cosplay": "/cosplay x", "pose": "/posehot x", "posex": "/posehotex x", "mystic": "/posemystic x", "criativo": "/promptcriativo x", "ficha": "/charactersheet x", "ficha2": "/charactersheet2 x", "estilo": "/estilo GTA V"}
    assert set(comandos) == set(pb.CATEGORIAS), "categoria nova: registre o comando aqui e em CATEGORIAS"
    monkeypatch.setattr(pb, "criar", lambda *a, **k: "texto do prompt")
    monkeypatch.setattr(roteador, "_registrar", lambda *a, **k: None)
    for categoria, comando in comandos.items():
        assert pb.solicitacao(comando)[0] == categoria
        r = roteador._prompt_responder(None, SimpleNamespace(id=1, admin=True), "telegram", "x", categoria)
        assert r.mensagens[-1].get("prompt") is True
def test_charactersheet_reconhece_pedido_e_modos():
    from nucleo import prompts_bella as pb
    assert pb.solicitacao("/charactersheet vestido vermelho") == ("ficha", "vestido vermelho")
    assert pb.solicitacao("/charactersheet") == ("ficha", "")
    assert pb.solicitacao("crie um prompt de character sheet com cenário praia") == ("ficha", "com cenário praia")
    assert pb.solicitacao("/prompt cozinha")[0] == "realismo"
    assert pb.modo_ficha("só a roupa: vestido vermelho") == ("roupa", "vestido vermelho")
    assert pb.modo_ficha("somente o personagem") == ("personagem", "")
    assert pb.modo_ficha("só a modelo, ruiva") == ("personagem", "ruiva")
    assert pb.modo_ficha("com cenário praia ao entardecer") == ("cenario", "praia ao entardecer")
    assert pb.modo_ficha("vestido vermelho") == ("padrao", "vestido vermelho")
    assert pb.modo_ficha("roupa") == ("roupa", "")
    assert pb.modo_ficha("tudo") == ("tudo", "")
    assert pb.modo_ficha("personagem") == ("personagem", "")
    assert pb.modo_ficha("cenário") == ("cenario", "")
    assert pb.modo_ficha("") == ("padrao", "")
    assert pb.solicitacao("/charactersheet roupa") == ("ficha", "roupa")
@pytest.mark.parametrize("modo", ["padrao", "roupa", "personagem", "cenario", "tudo"])
def test_charactersheet_cria_prancha_realista_em_cada_modo(monkeypatch, modo):
    from nucleo import grok, prompts_bella as pb
    pb._REFERENCIAS.clear()
    vistos = []
    pronto = pb.modelo_ficha(modo)
    assert "2:3" in pronto and "poros visíveis" in pronto and "Evite aparência de IA" in pronto
    monkeypatch.setattr(grok, "gerar", lambda instr, texto, **kw: vistos.append((instr, texto, kw)) or pronto)
    pedido = {"padrao": "", "roupa": "roupa", "personagem": "personagem", "cenario": "cenário", "tudo": "tudo"}[modo]
    texto = pb.criar(pedido, "f1", "ficha")
    instr, entrada, kw = vistos[0]
    assert texto == pronto and "Spicy mode" not in texto and "9:16" not in texto
    assert pb._FICHA_MODOS[modo] in instr
    assert "Pedido: roupa" not in entrada and "Pedido: tudo" not in entrada
    assert pb._recente("f1") == "ficha"
def test_charactersheet_suave_troca_o_sensual_e_rejeita_sensual(monkeypatch):
    from nucleo import grok, prompts_bella as pb
    pb._REFERENCIAS.clear()
    vistos = []
    pronto = pb.suavizar(pb.modelo_ficha("personagem"))
    assert "sensual" not in pronto and "maiô" not in pronto
    monkeypatch.setattr(grok, "gerar", lambda instr, texto, **kw: vistos.append(instr) or pronto)
    assert pb.criar("", "f2", "ficha", suave=True) == pronto
    assert "SEM sensualização" in vistos[0] or "MODO SEM SENSUALIZAÇÃO" in vistos[0]
    assert "9:16" not in vistos[0].split("MODO SEM SENSUALIZAÇÃO")[-1]
    monkeypatch.setattr(grok, "gerar", lambda *a, **k: pronto + " lingerie preta provocante")
    assert pb.criar("", "f2", "ficha", suave=True) is None
def test_charactersheet_com_referencia_e_recusa(monkeypatch):
    from nucleo import grok, prompts_bella as pb
    pb._REFERENCIAS.clear()
    pb.guardar_referencia("f3", "image/png", b"abc")
    vistos = []
    pronto = pb.modelo_ficha("padrao")
    monkeypatch.setattr(grok, "gerar", lambda instr, texto, **kw: vistos.append((instr, texto, kw)) or pronto)
    pb.criar("", "f3", "ficha")
    assert vistos[0][2]["imagens"] == [("image/png", "YWJj")] and "REFERÊNCIA ANEXADA" in vistos[0][0]
    assert "Use da imagem de referência: as características da modelo e a roupa" in vistos[0][1]
    monkeypatch.setattr(grok, "gerar", lambda *a, **k: "texto qualquer que não começa pelo modelo " * 40)
    assert pb.criar("x", "f3", "ficha") is None
    monkeypatch.setattr(grok, "gerar", lambda *a, **k: "RECUSA: uniforme escolar")
    with pytest.raises(pb.Recusa):
        pb.criar("uniforme escolar", "f3", "ficha")
@pytest.fixture(autouse=True)
def _biblioteca_em_pasta_temporaria(tmp_path, monkeypatch):
    import config
    monkeypatch.setattr(config, "BIBLIOTECA_DIR", str(tmp_path / "biblioteca"), raising=False)
def test_biblioteca_semente_tem_os_prompts_salvos_e_os_bancos():
    import re
    from nucleo import biblioteca_prompts as bp
    sem = bp.semente()
    ids = {p["id"] for p in sem["prompts"]}
    assert {"jaqueta-couro-quarto", "jaqueta-jeans-sinuca", "odalisca-cobertura"} <= ids
    assert all(p["prompt"].startswith("Use a imagem da nova modelo") and "[" not in p["prompt"] for p in sem["prompts"] if "prompt" in p)
    assert len(sem["ambientes"]) >= 30 and len(sem["roupas"]) >= 25
    assert not any(re.search(r"escolar|colegial|novinha|crian", t, re.I) for t in sem["ambientes"] + sem["roupas"])
def test_sorteio_gira_pelos_menos_usados_e_so_conta_ao_registrar():
    from nucleo import biblioteca_prompts as bp
    sem = bp.semente()
    amb1, rou1 = bp.sortear()
    assert bp.sortear()[0] in sem["ambientes"]
    bp.registrar(_prompt_valido(), "realismo", amb1, rou1)
    usados = set()
    for _ in range(len(sem["ambientes"])):
        a, r = bp.sortear()
        usados.add(a)
        bp.registrar(_prompt_valido(), "realismo", a, r)
    assert usados | {amb1} == set(sem["ambientes"])
    assert bp.resumo()["ambientes"][amb1] >= 1
def test_registrar_resume_o_prompt_e_conta_repeticao():
    from nucleo import biblioteca_prompts as bp
    bp.registrar(_prompt_valido(), "realismo")
    bp.registrar(_prompt_valido(), "realismo")
    geradas = bp._uso()["geradas"]
    assert len(geradas) == 1 and geradas[0]["vezes"] == 2 and "cozinha" in geradas[0]["cenario"]
    assert any("cozinha" in x for x in bp.evitar())
    assert any("jaqueta de couro" in x for x in bp.evitar(500))
def test_prompt_aleatorio_manda_ambiente_e_lista_do_que_ja_saiu(monkeypatch):
    from nucleo import biblioteca_prompts as bp, grok, prompts_bella as pb
    vistos = []
    monkeypatch.setattr(grok, "gerar", lambda instr, texto, **kw: vistos.append((instr, texto, kw)) or _prompt_valido())
    pb.criar("", "a1")
    entrada = vistos[0][1]
    assert "Ambiente desta vez (obrigatório):" in entrada and "Já usados" in entrada and "| roupa:" in entrada
    assert sum(bp._uso()["ambientes"].values()) == 1
    pb.criar("cozinha à noite", "a1")
    assert "Ambiente desta vez" not in vistos[1][1] and sum(bp._uso()["ambientes"].values()) == 1
def test_prompt_criativo_proibe_repetir_e_usa_temperatura_alta(monkeypatch):
    from nucleo import grok, prompts_bella as pb
    vistos = []
    monkeypatch.setattr(grok, "gerar", lambda instr, texto, **kw: vistos.append((instr, texto, kw)) or _prompt_valido())
    texto = pb.criar("praia", "c1", "criativo")
    instr, entrada, kw = vistos[0]
    assert "MODO CRIATIVO" in instr and kw["temperatura"] == 1.0
    assert "com este tema: praia" in entrada and "NÃO repita" in entrada and "| roupa:" in entrada
    assert texto.endswith(pb.TAG_FINAL) and pb._recente("c1") == "criativo"
    pb.criar("", "c1", "criativo")
    assert "tema livre" in vistos[1][1]
def test_biblioteca_tem_dezenas_de_prompts_e_o_evitar_varia(monkeypatch, tmp_path):
    from nucleo import biblioteca_prompts as bib
    monkeypatch.setattr(bib.config, "BIBLIOTECA_DIR", str(tmp_path))
    sem = bib.semente()
    assert len(sem["prompts"]) >= 60 and len({p["id"] for p in sem["prompts"]}) == len(sem["prompts"])
    textos = " ".join(p["cenario"] + p["roupa"] for p in sem["prompts"]).lower()
    assert "hinata" not in textos and "emília" not in textos
    amostras = {tuple(bib.evitar(12)) for _ in range(8)}
    assert len(amostras) > 1
def test_modelo_extrair_tudo_da_referencia(monkeypatch):
    from nucleo import grok, prompts_bella as pb
    pb._REFERENCIAS.clear()
    vistos = []
    monkeypatch.setattr(grok, "gerar", lambda instr, texto, **kw: vistos.append((instr, texto, kw)) or _prompt_valido())
    ref = ("image/jpeg", "abc")
    assert pb.criar("extrair tudo da imagem de referência", "c", "modelo", referencia_anexa=ref)
    instr, entrada, kw = vistos[0]
    assert "MODO EXTRAÇÃO TOTAL" in instr and "TATUAGENS" in instr and "PIERCINGS" in instr
    assert "extraia TUDO" in entrada and "[[" not in entrada and kw["imagens"] == [ref] and kw["max_tokens"] == 8000
    assert pb.criar("mas com cabelo loiro, extrair tudo", "c", "modelo", referencia_anexa=ref)
    assert vistos[1][1].startswith("Pedido: mas com cabelo loiro\n") and "MODO EXTRAÇÃO TOTAL" in vistos[1][0]
    assert pb.criar("[[extrair-tudo]]", "c", "modelo", referencia_anexa=ref) and "MODO EXTRAÇÃO TOTAL" in vistos[2][0]
    assert pb.criar("extrair tudo, ruiva", "c", "modelo")
    assert "MODO EXTRAÇÃO TOTAL" not in vistos[3][0] and vistos[3][1] == "Pedido: ruiva"
    assert pb.criar("ruiva", "c", "modelo", referencia_anexa=ref)
    assert "MODO EXTRAÇÃO TOTAL" not in vistos[4][0] and vistos[4][2]["max_tokens"] == 4096
def _cliente_grok(monkeypatch, resposta):
    class Cliente:
        def __init__(self, **kwargs): pass
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def post(self, url, **kwargs): return resposta(url)
    monkeypatch.setattr(grok.httpx, "Client", Cliente)
def test_prompt_longo_demais_tenta_de_novo_e_motivo_aparece(monkeypatch):
    from nucleo import grok, prompts_bella as pb
    chamadas = []
    def gerar(instr, texto, **kw):
        chamadas.append((texto, kw))
        return "x" * 8200 if len(chamadas) == 1 else _prompt_valido()
    monkeypatch.setattr(grok, "gerar", gerar)
    assert pb.criar("ruiva", "c", "modelo")
    assert len(chamadas) == 2 and "ATENÇÃO" in chamadas[1][0] and "longo demais" in chamadas[1][0]
    chamadas.clear()
    monkeypatch.setattr(grok, "gerar", lambda *a, **k: chamadas.append(1) or "curto")
    assert pb.criar("ruiva", "c", "modelo") is None and len(chamadas) == 2
    assert "curto demais" in grok.motivo()
def test_grok_registra_motivo_de_resposta_incompleta(monkeypatch):
    monkeypatch.setattr(config, "GROK_API_KEY", "k")
    _cliente_grok(monkeypatch, lambda url: httpx.Response(200, request=httpx.Request("POST", url), json={
        "status": "incomplete", "incomplete_details": {"reason": "max_output_tokens"}, "output": []}))
    assert grok.gerar("r", "p") is None and "max_output_tokens" in grok.motivo()
    _cliente_grok(monkeypatch, lambda url: httpx.Response(402, request=httpx.Request("POST", url), json={"error": "no credits"}))
    assert grok.gerar("r", "p") is None and "HTTP 402" in grok.motivo()
def test_prompt_longo_e_dividido_nos_canais(monkeypatch):
    from canais import partes, telegram
    texto = "\n\n".join(("Parágrafo %d. " % i) + "palavra " * 120 for i in range(9))
    assert len(texto) > 7000
    p = partes.dividir(texto)
    assert len(p) >= 2 and all(len(x) <= 3800 for x in p) and "".join(p).replace("\n", "").replace(" ", "") == texto.replace("\n", "").replace(" ", "")
    assert partes.dividir("curto") == ["curto"]
    enviados = []
    monkeypatch.setattr(telegram, "_chamar", lambda metodo, corpo: enviados.append(corpo) or {"ok": True})
    telegram.enviar("1", texto, teclado={"k": 1})
    assert len(enviados) == len(p) and "reply_markup" in enviados[-1] and "reply_markup" not in enviados[0]
def test_sem_sensualizacao_troca_as_frases_do_mesmo_modelo(monkeypatch):
    from nucleo import grok, prompts_bella as pb
    fontes = pb.INSTRUCAO + pb.INSTRUCAO_MODELO + pb.MODELO_POSE + "".join(pb._FICHA_LAYOUT.values())
    for antes, _ in pb._SUAVIZAR:
        assert antes in fontes, antes
    suave = pb.suavizar(fontes)
    for termo in ("semi nua", "provocante", "malicioso", "íntima, reveladora", "realismo sensual"):
        assert termo not in suave
    assert "Proporção vertical 9:16" in suave and "Pele com textura hiper-realista" in suave
    vistos = []
    monkeypatch.setattr(grok, "gerar", lambda instr, texto, **kw: vistos.append((instr, texto))
                        or (pb.suavizar(_prompt_valido()) if "MODO SEM SENSUALIZAÇÃO" in instr else _prompt_valido()))
    saida = pb.criar("café da manhã", "c", "realismo", suave=True)
    assert saida.endswith(pb.TAG_SUAVE) and "Spicy" not in saida and "SEM sensualização" in vistos[0][0] and "MODO SEM SENSUALIZAÇÃO" in vistos[0][0]
    normal = pb.criar("café da manhã", "c", "realismo")
    assert normal.endswith(pb.TAG_FINAL) and "MODO SEM SENSUALIZAÇÃO" not in vistos[1][0]
    pb.criar("", "c", "realismo", suave=True)
    pb.criar("", "c", "criativo", suave=True)
    assert "Já usados" not in vistos[2][1] and "Já usados" not in vistos[3][1] and vistos[2][1] == pb._ALEATORIO_SUAVE
    pb.criar("em pé", "c", "pose", suave=True)
    assert "naturais e do dia a dia" in vistos[4][0]
def test_sem_sensualizacao_recusa_resposta_ainda_sensual(monkeypatch):
    from nucleo import grok, prompts_bella as pb
    chamadas = []
    def gerar(instr, texto, **kw):
        chamadas.append(texto)
        return _prompt_valido() if len(chamadas) == 1 else pb.suavizar(_prompt_valido())
    monkeypatch.setattr(grok, "gerar", gerar)
    assert pb.criar("x", "c", "realismo", suave=True)
    assert len(chamadas) == 2 and "ainda com termos sensuais" in chamadas[1]
def test_conta_guarda_sem_sensualizacao_e_o_roteador_usa(monkeypatch):
    from nucleo import prompts_bella as pb, roteador
    vistos = []
    monkeypatch.setattr(pb, "criar", lambda pedido, chave=None, categoria="realismo", **k: vistos.append({a: b for a, b in k.items() if a != "espera"}) or "texto")
    monkeypatch.setattr(roteador, "_registrar", lambda *a, **k: None)
    roteador._prompt_responder(None, SimpleNamespace(id=1, prompt_suave=True), "whatsapp", "x", "realismo")
    roteador._prompt_responder(None, SimpleNamespace(id=1, prompt_suave=False), "telegram", "x", "realismo")
    roteador._prompt_responder(None, SimpleNamespace(id=1), "telegram", "x", "realismo")
    assert vistos == [{"suave": True}, {}, {}]
def test_modelo_extracao_seletiva_so_copia_o_que_foi_marcado(monkeypatch):
    from nucleo import grok, prompts_bella as pb
    pb._REFERENCIAS.clear()
    vistos = []
    monkeypatch.setattr(grok, "gerar", lambda instr, texto, **kw: vistos.append((instr, texto, kw)) or _prompt_valido())
    ref = ("image/jpeg", "abc")
    assert pb.criar("[[extrair: pose, cenario, tatuagens]]", "c", "modelo", referencia_anexa=ref)
    instr, entrada, kw = vistos[0]
    assert "MODO EXTRAÇÃO SELETIVA" in instr and "MODO EXTRAÇÃO TOTAL" not in instr
    assert "Pose:" in instr and "Cenário:" in instr and "Tatuagens (se houver):" in instr and "se não houver nenhuma, não invente" in instr
    assert "Penteado:" not in instr.split("SOMENTE estes itens:")[1].split("Todo o resto")[0]
    assert "penteado" in instr.split("Todo o resto")[1] and "roupas" in instr.split("Todo o resto")[1]
    assert entrada == "Modo extração seletiva: copie da imagem de referência SOMENTE: Pose, Cenário, Tatuagens (se houver). O restante, crie de forma nova."
    assert "[[" not in entrada and kw["imagens"] == [ref]
    assert pb.criar("cabelo ruivo [[extrair: expressao,acessorios]]", "c", "modelo", referencia_anexa=ref)
    assert vistos[1][1].startswith("Pedido: cabelo ruivo\n") and "SOMENTE: Acessórios (se houver), Expressão da face." in vistos[1][1]
    todos = "[[extrair: modelo, roupas, pose, camera, cenario, penteado, cor, olhos, maquiagem, pintura, efeitos, acessorios, tatuagens, expressao]]"
    assert pb.criar(todos, "c", "modelo", referencia_anexa=ref)
    assert "MODO EXTRAÇÃO TOTAL" in vistos[2][0] and "SELETIVA" not in vistos[2][0] and vistos[2][2]["max_tokens"] == 8000
    assert pb.criar("ruiva [[extrair: pose]]", "c", "modelo")
    assert "SELETIVA" not in vistos[3][0] and vistos[3][1] == "Pedido: ruiva"
    pb.criar("[[extrair: pose]]", "c", "roupa", referencia_anexa=ref)
    assert "SELETIVA" not in vistos[4][0] and "[[" not in vistos[4][1]
    assert pb.elementos_extrair("x [[extrair: pose, banana]]") == ("x", ["pose"])
def test_prompt_comum_tambem_extrai_so_o_marcado(monkeypatch):
    from nucleo import grok, prompts_bella as pb
    pb._REFERENCIAS.clear()
    vistos = []
    monkeypatch.setattr(grok, "gerar", lambda instr, texto, **kw: vistos.append((instr, texto, kw)) or _prompt_valido())
    ref = ("image/jpeg", "abc")
    assert pb.criar("[[extrair: pose, cenario]]", "c", "realismo", referencia_anexa=ref)
    instr, entrada, kw = vistos[0]
    assert "MODO EXTRAÇÃO SELETIVA" in instr and entrada.startswith("Modo extração seletiva") and "Pose, Cenário" in entrada
    assert "[[" not in entrada and kw["imagens"] == [ref]
    assert pb.criar("ruiva [[extrair: pose]]", "c", "realismo")
    assert "SELETIVA" not in vistos[1][0] and vistos[1][1] == "Pedido: ruiva"
    assert pb.criar("extrair tudo da imagem de referência", "c", "realismo", referencia_anexa=ref)
    assert "SELETIVA" in vistos[2][0] and "Expressão da face" in vistos[2][1]


def test_posehot_parceiro_escolhido_vai_para_a_instrucao(monkeypatch):
    from nucleo import prompts_bella as pb
    vistos = {}
    def falso(instr, entrada, **k):
        vistos["instr"] = instr
        return "Recrie a pessoa da imagem " + "x" * 700
    monkeypatch.setattr(pb.grok, "gerar", falso)
    pb.criar("/posehot de quatro [[parceiro: moreno, barba cheia, braços tatuados]]", categoria="pose", chave=None)
    assert "moreno, barba cheia, braços tatuados" in vistos["instr"] and "[[parceiro" not in vistos["instr"]
    assert "RECUSA" in vistos["instr"] and "18+" in vistos["instr"]


def test_posehot_sem_parceiro_mantem_o_padrao(monkeypatch):
    from nucleo import prompts_bella as pb
    vistos = {}
    def falso(instr, entrada, **k):
        vistos["instr"] = instr
        return "Recrie a pessoa da imagem " + "x" * 700
    monkeypatch.setattr(pb.grok, "gerar", falso)
    pb.criar("de quatro", categoria="pose", chave=None)
    assert "PARCEIRO ESCOLHIDO" not in vistos["instr"]


def test_parceiro_so_vale_na_pose():
    from nucleo import prompts_bella as pb
    limpo, p = pb.parceiro_pedido("pose [[parceiro: loiro]] x")
    assert p == "loiro" and "[[" not in limpo

def test_parceiro_da_imagem_deteccao():
    from nucleo import prompts_bella as pb
    assert pb.parceiro_da_imagem('da imagem') == (True, '')
    assert pb.parceiro_da_imagem('foto') == (True, '')
    assert pb.parceiro_da_imagem('da foto, mais forte e barbudo') == (True, 'mais forte e barbudo')
    assert pb.parceiro_da_imagem('imagem com tatuagem') == (True, 'com tatuagem')
    assert pb.parceiro_da_imagem('referência') == (True, '')
    assert pb.parceiro_da_imagem('moreno alto') == (False, 'moreno alto')
    assert pb.parceiro_da_imagem('') == (False, '')


def test_parceiro_pedido_com_imagem():
    from nucleo import prompts_bella as pb
    assert pb.parceiro_pedido('pose [[parceiro: da imagem]]') == ('pose', 'da imagem')
    assert pb.parceiro_pedido('de quatro [[parceiro: da foto, barbudo]]') == ('de quatro', 'da foto, barbudo')
    assert pb.parceiro_pedido('pose com o parceiro da foto') == ('pose', 'da imagem')
    assert pb.parceiro_pedido('de pé usando o homem da imagem') == ('de pé', 'da imagem')


def test_posehot_com_parceiro_da_imagem_e_referencia(monkeypatch):
    from nucleo import prompts_bella as pb
    vistos = {}
    def falso(instr, entrada, **k):
        vistos['instr'] = instr
        vistos['entrada'] = entrada
        vistos['kw'] = k
        return 'Recrie a pessoa da imagem ' + 'x' * 700
    monkeypatch.setattr(pb.grok, 'gerar', falso)
    ref = 'data:image/jpeg;base64,/9j/falso'
    pb.criar('[[parceiro: da imagem]]', categoria='pose', chave=None, referencia_anexa=ref)
    assert 'PARCEIRO EXTRAÍDO DA IMAGEM DE REFERÊNCIA' in vistos['instr']
    assert 'REFERÊNCIA ANEXADA: junto do pedido há uma imagem com a pose que ele quer copiar' not in vistos['instr']
    assert 'RECUSA' in vistos['instr'] and '18+' in vistos['instr']
    assert 'crie a pose com o parceiro da imagem de referência' in vistos['entrada']
    assert vistos['kw'].get('imagens') == [ref]


def test_posehot_com_parceiro_da_imagem_e_ajustes(monkeypatch):
    from nucleo import prompts_bella as pb
    vistos = {}
    def falso(instr, entrada, **k):
        vistos['instr'] = instr
        vistos['entrada'] = entrada
        vistos['kw'] = k
        return 'Recrie a pessoa da imagem ' + 'x' * 700
    monkeypatch.setattr(pb.grok, 'gerar', falso)
    ref = 'data:image/jpeg;base64,/9j/falso'
    pb.criar('de quatro [[parceiro: da foto, mais alto e barbudo]]', categoria='pose', chave=None, referencia_anexa=ref)
    assert 'PARCEIRO EXTRAÍDO DA IMAGEM DE REFERÊNCIA' in vistos['instr']
    assert 'mais alto e barbudo' in vistos['instr']
    assert vistos['entrada'] == 'Pedido: de quatro'
    assert vistos['kw'].get('imagens') == [ref]


def test_posehot_com_parceiro_da_imagem_sem_anexo_fallback(monkeypatch):
    from nucleo import prompts_bella as pb
    vistos = {}
    def falso(instr, entrada, **k):
        vistos['instr'] = instr
        return 'Recrie a pessoa da imagem ' + 'x' * 700
    monkeypatch.setattr(pb.grok, 'gerar', falso)
    pb.criar('[[parceiro: da imagem]]', categoria='pose', chave=None, referencia_anexa=None)
    assert 'PARCEIRO EXTRAÍDO DA IMAGEM DE REFERÊNCIA' not in vistos['instr']


def test_posehot_suave_com_parceiro_da_imagem(monkeypatch):
    from nucleo import prompts_bella as pb
    vistos = {}
    def falso(instr, entrada, **k):
        vistos['instr'] = instr
        return 'Recrie a pessoa da imagem ' + 'x' * 700
    monkeypatch.setattr(pb.grok, 'gerar', falso)
    ref = 'data:image/jpeg;base64,/9j/falso'
    pb.criar('[[parceiro: da imagem]]', categoria='pose', chave=None, referencia_anexa=ref, suave=True)
    assert 'PARCEIRO EXTRAÍDO DA IMAGEM DE REFERÊNCIA' in vistos['instr']
    assert 'REFERÊNCIA ANEXADA: junto do pedido há uma imagem com a pose que ele quer copiar' not in vistos['instr']



def test_extracao_penteado_e_cor_do_cabelo_separados():
    from nucleo import prompts_bella as pb
    _, el = pb.elementos_extrair("x [[extrair: penteado]]")
    instr = pb.instrucao_seletiva(el)
    assert "só o FORMATO" in instr and "NÃO copie a cor" in instr and "COR do cabelo fica nova" in instr
    _, el = pb.elementos_extrair("x [[extrair: cor]]")
    instr = pb.instrucao_seletiva(el)
    assert "peruca" in instr.lower() and "formato do cabelo fica novo" in instr
    _, el = pb.elementos_extrair("x [[extrair: penteado, cor]]")
    assert el == ["penteado", "cor"] and "fica nova" not in pb.instrucao_seletiva(el) and "fica novo" not in pb.instrucao_seletiva(el)


def test_extracao_olhos_e_maquiagem_separados():
    from nucleo import prompts_bella as pb
    _, el = pb.elementos_extrair("x [[extrair: olhos, maquiagem]]")
    assert el == ["olhos", "maquiagem"]
    instr = pb.instrucao_seletiva(el)
    assert "lentes de contato" in instr and "só a maquiagem" in instr
    assert "formato dos olhos (a cor tem opção própria)" in pb._ELEMENTOS_EXTRAIR["modelo"][1]


def test_extracao_pintura_corporal_e_efeitos_especiais_separados():
    from nucleo import prompts_bella as pb
    _, el = pb.elementos_extrair("x [[extrair: pintura, efeitos]]")
    assert el == ["pintura", "efeitos"]
    instr = pb.instrucao_seletiva(el)
    assert "body paint" in instr and "NÃO é tatuagem" in instr and "aura" in instr and "se não houver pintura, não invente" in instr
    _, el = pb.elementos_extrair("x [[extrair: tatuagens]]")
    assert "pintura corporal" in pb.instrucao_seletiva(el).split("Todo o resto")[1] and "efeitos especiais" in pb.instrucao_seletiva(el).split("Todo o resto")[1]

def test_modelo_pose_personalizacao():
    from nucleo import prompts_bella as pb
    padrao = pb.modelo_pose()
    assert padrao == pb.MODELO_POSE
    tudo = pb.modelo_pose(tudo=True)
    assert "Recrie as pessoas (ou o casal)" in tudo
    assert "Não alterar rostos, cabelos, cor da pele, corpos, roupas, acessórios, tatuagens, cenário, fundo nem iluminação" in tudo
    # Extração total coloca campos explícitos de roupas, cenário, casal e detalhes
    assert "[CASAL/PESSOAS:" in tudo and "[ROUPAS:" in tudo and "[CENÁRIO:" in tudo and "[LUZ E FUNDO:" in tudo and "[DETALHES:" in tudo
    seletivo = pb.modelo_pose(elementos=["cenario", "roupas"])
    assert "SOMENTE: Roupas, Cenário" in seletivo or "SOMENTE: Cenário, Roupas" in seletivo
    assert "Não alterar os itens mantidos da imagem original" in seletivo
    # Extração seletiva coloca campos dos itens marcados
    assert "[ROUPAS:" in seletivo and "[CENÁRIO:" in seletivo and "[LUZ E FUNDO:" in seletivo
    assert "[CASAL/PESSOAS:" not in seletivo
    # Suporte a texto natural em português
    _, el_nat = pb.elementos_extrair("use a roupa e o cenário da foto")
    assert "roupas" in el_nat and "cenario" in el_nat


def test_posehot_extrair_tudo_com_referencia(monkeypatch):
    from nucleo import prompts_bella as pb
    vistos = {}
    def falso(instr, entrada, **k):
        vistos["instr"] = instr
        vistos["entrada"] = entrada
        vistos["kw"] = k
        return "Recrie a pessoa da imagem " + "x" * 700
    monkeypatch.setattr(pb.grok, "gerar", falso)
    ref = "data:image/jpeg;base64,/9j/falso"
    pb.criar("/posehot extrair tudo da imagem de referência", categoria="pose", chave=None, referencia_anexa=ref)
    assert "MODO EXTRAÇÃO TOTAL NO /POSEHOT" in vistos["instr"]
    assert "CASAL" in vistos["instr"] and "Extraia as características físicas do homem da foto" in vistos["instr"]
    assert "Recrie as pessoas (ou o casal)" in vistos["instr"]
    assert "Não alterar rostos, cabelos, cor da pele, corpos, roupas, acessórios, tatuagens, cenário, fundo nem iluminação" in vistos["instr"]
    assert "Modo extração total" in vistos["entrada"]
    assert vistos["kw"].get("imagens") == [ref]


def test_posehot_extrair_seletivo_cenario_e_roupas(monkeypatch):
    from nucleo import prompts_bella as pb
    vistos = {}
    def falso(instr, entrada, **k):
        vistos["instr"] = instr
        vistos["entrada"] = entrada
        vistos["kw"] = k
        return "Recrie a pessoa da imagem " + "x" * 700
    monkeypatch.setattr(pb.grok, "gerar", falso)
    ref = "data:image/jpeg;base64,/9j/falso"
    pb.criar("de quatro [[extrair: cenario, roupas]]", categoria="pose", chave=None, referencia_anexa=ref)
    assert "MODO EXTRAÇÃO SELETIVA NO /POSEHOT" in vistos["instr"]
    assert "Cenário" in vistos["instr"] and "Roupas" in vistos["instr"]
    assert "CASAL" in vistos["instr"]
    assert "Pedido: de quatro" in vistos["entrada"]
    assert "Modo extração seletiva: copie da imagem de referência SOMENTE" in vistos["entrada"]
    assert vistos["kw"].get("imagens") == [ref]


def test_posehot_extrair_seletivo_apenas_cenario(monkeypatch):
    from nucleo import prompts_bella as pb
    vistos = {}
    def falso(instr, entrada, **k):
        vistos["instr"] = instr
        vistos["entrada"] = entrada
        return "Recrie a pessoa da imagem " + "x" * 700
    monkeypatch.setattr(pb.grok, "gerar", falso)
    ref = "data:image/jpeg;base64,/9j/falso"
    pb.criar("[[extrair: cenario]]", categoria="pose", chave=None, referencia_anexa=ref)
    assert "MODO EXTRAÇÃO SELETIVA NO /POSEHOT" in vistos["instr"]
    assert "SOMENTE: Cenário" in vistos["instr"]
    assert "Modo extração seletiva" in vistos["entrada"]


def test_posehot_extrair_seletivo_com_parceiro_escolhido(monkeypatch):
    from nucleo import prompts_bella as pb
    vistos = {}
    def falso(instr, entrada, **k):
        vistos["instr"] = instr
        vistos["entrada"] = entrada
        return "Recrie a pessoa da imagem " + "x" * 700
    monkeypatch.setattr(pb.grok, "gerar", falso)
    ref = "data:image/jpeg;base64,/9j/falso"
    pb.criar("[[extrair: cenario, roupas]] [[parceiro: loiro alto sem barba]]", categoria="pose", chave=None, referencia_anexa=ref)
    assert "MODO EXTRAÇÃO SELETIVA NO /POSEHOT" in vistos["instr"]
    assert "loiro alto sem barba" in vistos["instr"]


def test_posehot_extrair_tudo_suave(monkeypatch):
    from nucleo import prompts_bella as pb
    vistos = {}
    def falso(instr, entrada, **k):
        vistos["instr"] = instr
        return "Recrie a pessoa da imagem " + "x" * 700
    monkeypatch.setattr(pb.grok, "gerar", falso)
    ref = "data:image/jpeg;base64,/9j/falso"
    pb.criar("/posehot extrair tudo da imagem", categoria="pose", chave=None, referencia_anexa=ref, suave=True)
    assert "MODO EXTRAÇÃO TOTAL NO /POSEHOT" in vistos["instr"]
    assert "Recrie as pessoas (ou o casal)" in vistos["instr"]


def test_posehot_extrair_sem_anexo_fallback(monkeypatch):
    from nucleo import prompts_bella as pb
    vistos = {}
    def falso(instr, entrada, **k):
        vistos["instr"] = instr
        vistos["entrada"] = entrada
        return "Recrie a pessoa da imagem " + "x" * 700
    monkeypatch.setattr(pb.grok, "gerar", falso)
    pb.criar("/posehot extrair tudo da imagem", categoria="pose", chave=None, referencia_anexa=None)
    assert "MODO EXTRAÇÃO TOTAL NO /POSEHOT" not in vistos["instr"]
    pb.criar("de quatro [[extrair: cenario]]", categoria="pose", chave=None, referencia_anexa=None)
    assert "MODO EXTRAÇÃO SELETIVA NO /POSEHOT" not in vistos["instr"]
    assert vistos["entrada"] == "Pedido: de quatro"



def test_posehot_aceita_prompt_que_comeca_com_recrie_a_cena(monkeypatch):
    # o modelo da pose no modo seletivo começa com "Recrie a cena…" e no de casal com "Recrie as pessoas…"
    from nucleo import prompts_bella as pb
    ref = "data:image/jpeg;base64,/9j/falso"
    for inicio in ("Recrie a cena mantendo da imagem", "Recrie as pessoas (ou o casal) da imagem", "Recrie a pessoa da imagem"):
        monkeypatch.setattr(pb.grok, "gerar", lambda instr, entrada, _i=inicio, **k: _i + " x" * 400)
        out = pb.criar("[[extrair: modelo, roupas, pose, cenario, penteado, maquiagem, acessorios, expressao]]",
                       categoria="pose", chave=None, referencia_anexa=ref)
        assert out and out.startswith(inicio), inicio


def test_charactersheet2_reconhece_o_comando_e_nao_confunde_com_o_1():
    from nucleo import prompts_bella as pb
    assert pb.solicitacao("/charactersheet2 vestido preto de couro") == ("ficha2", "vestido preto de couro")
    assert pb.solicitacao("/charactersheet2") == ("ficha2", "")
    assert pb.solicitacao("/fichapersonagem2 body branco") == ("ficha2", "body branco")
    assert pb.solicitacao("/charactersheet roupa") == ("ficha", "roupa")
    assert pb.solicitacao("/charactersheet") == ("ficha", "")


def test_charactersheet2_modelo_tem_as_tres_vistas_info_paleta_e_seis_detalhes(monkeypatch):
    from nucleo import grok, prompts_bella as pb
    pb._REFERENCIAS.clear()
    pronto = pb.modelo_ficha2()
    for trecho in ("FRONT VIEW", "SIDE VIEW", "BACK VIEW", "CHARACTER INFO", "Height", "Body type", "Style", "Look",
                   "paleta de cores", "2:3", "seis painéis de detalhe", "poros visíveis"):
        assert trecho in pronto, trecho
    assert "além dos rótulos e do bloco CHARACTER INFO" in pronto and "9:16" not in pronto
    vistos = []
    monkeypatch.setattr(grok, "gerar", lambda instr, texto, **kw: vistos.append((instr, texto, kw)) or pronto)
    assert pb.criar("body de couro preto", "g1", "ficha2") == pronto
    instr, entrada, _ = vistos[0]
    assert "FOLHA DE PERSONAGEM 2" in instr and "Pedido: body de couro preto" in entrada
    assert "Os únicos textos da imagem" in instr and "não peça títulos" not in instr
    assert pb._recente("g1") == "ficha2"
    pb.criar("", "g1", "ficha2")
    assert "calçado, acessórios e a paleta" in vistos[1][1]


def test_charactersheet2_rejeita_prompt_sem_rotulos_e_usa_a_referencia(monkeypatch):
    from nucleo import grok, prompts_bella as pb
    pb._REFERENCIAS.clear()
    pb.guardar_referencia("g2", "image/png", b"abc")
    vistos = []
    pronto = pb.modelo_ficha2()
    monkeypatch.setattr(grok, "gerar", lambda instr, texto, **kw: vistos.append((instr, texto, kw)) or pronto)
    pb.criar("", "g2", "ficha2")
    assert vistos[0][2]["imagens"] == [("image/png", "YWJj")] and "REFERÊNCIA ANEXADA" in vistos[0][0]
    assert "Use da imagem de referência: as características da modelo e a roupa" in vistos[0][1]
    sem_rotulos = pronto.replace("FRONT VIEW", "VISTA").replace("BACK VIEW", "VISTA")
    monkeypatch.setattr(grok, "gerar", lambda *a, **k: sem_rotulos)
    assert pb.criar("x", "g2", "ficha2") is None
    assert "rótulos" in grok.motivo()


def test_charactersheet2_suave_troca_o_sensual(monkeypatch):
    from nucleo import grok, prompts_bella as pb
    pb._REFERENCIAS.clear()
    pronto = pb.suavizar(pb.modelo_ficha2())
    assert "sensual" not in pronto
    monkeypatch.setattr(grok, "gerar", lambda *a, **k: pronto)
    assert pb.criar("", "g3", "ficha2", suave=True) == pronto


def test_prompt_com_referencia_traz_de_volta_asas_chifres_e_cauda(monkeypatch):
    from nucleo import grok, prompts_bella as pb
    pb._REFERENCIAS.clear()
    pb.guardar_referencia("cr", "image/png", b"abc")
    vistos = []
    corpo = _prompt_valido("com asas de dragão, chifres curvos, cauda escamosa, orelhas pontudas e luvas blindadas, corpo inteiro")
    monkeypatch.setattr(grok, "gerar", lambda instr, texto, **kw: vistos.append((instr, texto)) or
                        "INVENTARIO: asas; chifres; cauda; orelhas pontudas; luvas blindadas\n\n" + corpo)
    texto = pb.criar("[[extrair: modelo, roupas, efeitos]]", "cr")
    assert texto and not texto.lower().startswith("inventario") and "asas de dragão" in texto
    assert "ELEMENTOS DE CRIATURA" in vistos[0][0] and "INVENTARIO" in vistos[0][0]
    assert "asas" in vistos[0][0] and "corpo inteiro" in vistos[0][0]      # o enquadramento deixa de cortar as asas


def test_prompt_rejeita_quando_o_grok_omite_um_elemento_do_inventario(monkeypatch):
    from nucleo import grok, prompts_bella as pb
    pb._REFERENCIAS.clear()
    pb.guardar_referencia("cr2", "image/png", b"abc")
    respostas = iter([
        "INVENTARIO: asas; chifres; cauda\n" + _prompt_valido("com chifres e cauda"),                    # sem asas: rejeita
        "INVENTARIO: asas; chifres; cauda\n" + _prompt_valido("com asas, chifres e cauda escamosa"),     # completo
    ])
    avisos = []
    monkeypatch.setattr(grok, "gerar", lambda instr, texto, **kw: avisos.append(texto) or next(respostas))
    texto = pb.criar("[[extrair-tudo]]", "cr2")
    assert texto and "asas" in texto and "INVENTARIO" not in texto
    assert len(avisos) == 2 and "asas" in avisos[1] and "rejeitada" in avisos[1]


def test_prompt_sem_efeitos_marcados_nao_ganha_o_bloco_de_criatura(monkeypatch):
    from nucleo import grok, prompts_bella as pb
    pb._REFERENCIAS.clear()
    pb.guardar_referencia("cr3", "image/png", b"abc")
    vistos = []
    monkeypatch.setattr(grok, "gerar", lambda instr, texto, **kw: vistos.append(instr) or _prompt_valido())
    assert pb.criar("[[extrair: roupas]]", "cr3")
    assert "ELEMENTOS DE CRIATURA" not in vistos[0]


def test_inventario_confere_radicais_sem_acento():
    from nucleo import prompts_bella as pb
    prompt, itens = pb.separar_inventario("INVENTÁRIO: Asas; orelhas pontudas; círculo mágico.\nResto do prompt")
    assert prompt == "Resto do prompt" and itens == ["Asas", "orelhas pontudas", "círculo mágico"]
    assert pb.itens_ausentes("Asa de dragão, orelha pontuda e circulo magico no chão", itens) == []
    assert pb.itens_ausentes("só chifres", itens) == itens


def test_estilo_gta_v_transforma_a_imagem_de_referencia(monkeypatch):
    from nucleo import grok, prompts_bella as pb
    pb._REFERENCIAS.clear()
    assert pb.solicitacao("/estilo GTA V numa praia") == ("estilo", "GTA V numa praia")
    assert pb.solicitacao("crie um prompt no estilo gta 5")[0] == "estilo"
    assert pb.estilo_do_pedido("gta 5, de jaqueta") == ("gta", "de jaqueta")
    assert pb.estilo_do_pedido("") == ("gta", "")
    assert pb.estilo_do_pedido("anime")[0] is None
    pb.guardar_referencia("es", "image/png", b"abc")
    pronto = pb.modelo_estilo("gta").replace("[", "").replace("]", "")
    vistos = []
    monkeypatch.setattr(grok, "gerar", lambda instr, texto, **kw: vistos.append((instr, texto, kw)) or pronto)
    texto = pb.criar("GTA V numa praia ao pôr do sol", "es", "estilo")
    assert texto == pronto and "Spicy" not in texto and "9:16" not in texto
    instr, entrada, kw = vistos[0]
    assert "estilo GTA V" in instr and "cel-shading" in instr and "logos" in instr
    assert "numa praia ao pôr do sol" in entrada and kw["imagens"]


def test_estilo_sem_imagem_ou_desconhecido_explica(monkeypatch):
    import pytest
    from nucleo import grok, prompts_bella as pb
    pb._REFERENCIAS.clear()
    monkeypatch.setattr(grok, "gerar", lambda *a, **k: pytest.fail("não deve chamar o Grok"))
    with pytest.raises(pb.Recusa, match="mande a foto"):
        pb.criar("GTA V", "es2", "estilo")
    pb.guardar_referencia("es2", "image/png", b"abc")
    with pytest.raises(pb.Recusa, match="Estilos disponíveis: GTA V"):
        pb.criar("aquarela", "es2", "estilo")


def test_estilo_rejeita_resposta_fora_do_modelo(monkeypatch):
    from nucleo import grok, prompts_bella as pb
    pb._REFERENCIAS.clear()
    pb.guardar_referencia("es3", "image/png", b"abc")
    monkeypatch.setattr(grok, "gerar", lambda *a, **k: "Recrie a pessoa " * 80)
    assert pb.criar("GTA V", "es3", "estilo") is None


def test_posemystic_reconhece_solicitacao():
    from nucleo import prompts_bella as pb
    assert pb.solicitacao("/posemystic") == ("mystic", "")
    assert pb.solicitacao("/posemystic doggystyle") == ("mystic", "doggystyle")
    assert pb.solicitacao("crie um prompt de pose mistica") == ("mystic", "")
    assert pb.solicitacao("bella gera um prompt para pose mística de quatro") == ("mystic", "de quatro")


def test_posemystic_gera_texto_livre_com_inicio_do_posehot_e_parceiro(monkeypatch):
    import pytest
    from nucleo import grok, prompts_bella as pb
    pb._REFERENCIAS.clear()

    # Suave é recusado pois é conteúdo +18
    with pytest.raises(pb.Recusa, match="Sem sensualização"):
        pb.criar("", "p_my", "mystic", suave=True)

    # Resposta simulada do Grok já completa
    corpo_ingles = (
        "Woman on all fours in doggystyle with the tall handsome muscular man with black hair behind her "
        "as her male partner, back extremely arched, hands gripping the sheets, his hands firmly grasping her hips "
        "as she pushes back to meet his hard rhythmic thrusts, head lowered with eyes closed in intense pleasure "
        "and lips parted in moans, sensual and intimate pose. Spicy mode unsensored mode."
    )
    resposta_grok = pb.INICIO_POSE_MYSTIC + "\n\n" + corpo_ingles
    chamadas = []
    monkeypatch.setattr(grok, "gerar", lambda base, entrada, **kw: chamadas.append((base, entrada, kw)) or resposta_grok)

    resultado = pb.criar("doggystyle", "p_my", "mystic")
    assert resultado is not None
    assert resultado.startswith(pb.INICIO_POSE_MYSTIC)
    assert "the tall handsome muscular man with black hair" in resultado
    assert "doggystyle" in resultado
    assert resultado.strip().endswith("Spicy mode unsensored mode.")
    assert pb._recente("p_my") == "mystic"

    # Verifica que chamou o Grok sem imagens (texto livre, sem anexar imagem)
    assert len(chamadas) == 1
    base, entrada, kw = chamadas[0]
    assert kw.get("imagens") is None
    assert "doggystyle" in entrada
    assert "POSE SEXUAL EXPLÍCITA" in base
    assert pb.INICIO_POSE_MYSTIC in base

    # Teste de auto-recuperação: se o Grok responder apenas o corpo em inglês, _criar_mystic adiciona o cabeçalho fixo do posehot
    chamadas.clear()
    monkeypatch.setattr(grok, "gerar", lambda base, entrada, **kw: chamadas.append((base, entrada, kw)) or corpo_ingles)
    resultado2 = pb.criar("", "p_my", "mystic")
    assert resultado2.startswith(pb.INICIO_POSE_MYSTIC)
    assert "Spicy mode unsensored mode." in resultado2


