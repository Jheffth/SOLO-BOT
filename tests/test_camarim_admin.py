# -*- coding: utf-8 -*-
"""Aba Admin do Camarim: contas da Modal, servidores e a escolha manual da conta (routers/bella_admin.py,
nucleo/admin_nuvem.py e a parte do agente em tools/solo_render/contas_nuvem.py). RENDER.md, "Aba Admin"."""
import json
from datetime import datetime, timezone

import pytest

import test_nuvem_contas as nc
from test_bella_estudio import _conta, _pronto
from test_render_nuvem import CFG_NUVEM, PEDIDO_NUVEM

import agente  # noqa: E402
import config  # noqa: E402
import contas_nuvem  # noqa: E402
from database import Conta, RenderPedido, SessionLocal  # noqa: E402
from nucleo import admin_nuvem, fila_render, roteador  # noqa: E402
from routers import bella_estudio  # noqa: E402

ROTAS = (("get", "/api/bella/admin/nuvem", None),
         ("post", "/api/bella/admin/nuvem/escolha", {"escolha": "reserva"}),
         ("post", "/api/bella/admin/nuvem/disponivel", {"conta": "reserva", "confirmar": True}),
         ("post", "/api/bella/admin/nuvem/teto", {"conta": "reserva", "teto_usd": 10, "confirmar": True}))
AGENTE = {"X-Render-Token": "tok-render"}
AGORA = datetime.now(timezone.utc).timestamp()


@pytest.fixture(autouse=True)
def _ambiente(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "RENDER_TOKEN", "tok-render")
    monkeypatch.setattr(config, "RENDER_DIR", str(tmp_path / "render"))
    from nucleo import grok
    monkeypatch.setattr(grok, "gerar", lambda *a, **k: None)
    bella_estudio._JANELAS.clear()
    admin_nuvem.limpar_sinais()


@pytest.fixture()
def contas(cliente):
    """O dono (admin, por ADMIN_EMAILS) e um cliente com uma chave do app válida."""
    cid, h = _conta(cliente, "arquiteto@solo.dev", "arq")
    outra, h2 = _conta(cliente, "cliente@solo.dev", "cliente")
    return cliente, h, cid, h2


class BotDoServidor(nc.BotContas):
    """O agente da nuvem falando com o Solo Bot de verdade para a configuração e o resumo das contas."""

    def __init__(self, cliente, pedidos=()):
        super().__init__(pedidos)
        self.c = cliente

    def config_nuvem(self):
        r = self.c.get("/api/render/nuvem/config", headers=AGENTE)
        return r.status_code, r.json()

    def contas_nuvem(self, resumo):
        super().contas_nuvem(resumo)
        return self.c.post("/api/render/nuvem/contas", json=resumo, headers=AGENTE).status_code, {}


def _agente(tmp_path, ex, bot, p, r):
    return agente.Agente(nc._cfg(tmp_path, **nc.CFG_DUAS), bot, ex, dormir=nc._trabalhar(p, r))


# ── 1. Quem é admin ─────────────────────────────────────────────────
def test_rotas_admin_so_para_a_conta_administradora_mesmo_com_chave_valida(contas):
    c, h, cid, h2 = contas
    for metodo, rota, corpo in ROTAS:
        r = getattr(c, metodo)(rota, headers=h2, **({"json": corpo} if corpo else {}))
        assert r.status_code == 403, rota                   # chave válida, conta sem admin
        assert getattr(c, metodo)(rota, headers={"X-Bella-Chave": "inventada"}, **({"json": corpo} if corpo else {})).status_code in (401, 403)
        assert getattr(c, metodo)(rota, headers=h, **({"json": corpo} if corpo else {})).status_code == 200, rota
    # a checagem é pela conta: a mesma chave passa a valer quando a conta vira admin (e deixa de valer ao contrário)
    db = SessionLocal()
    try:
        db.query(Conta).filter(Conta.id == cid).one().admin = False
        db.commit()
    finally:
        db.close()
    assert c.get("/api/bella/admin/nuvem", headers=h).status_code == 403
    # confirmação obrigatória nos botões que mudam a conta
    assert c.post("/api/bella/admin/nuvem/teto", json={"conta": "reserva", "teto_usd": 5}, headers=h2).status_code == 403


def test_estado_do_estudio_so_diz_se_e_admin_e_nao_traz_custo_nem_conta(contas, tmp_path):
    c, h, cid, h2 = contas
    _pronto(cid)
    # há resumo de contas e configuração no servidor: nada disso pode vazar no estado
    ex, _, _ = nc._duas(tmp_path / "ag", relogio=nc.Relogio(AGORA))
    ex.livro.somar("principal", "principal:a", 12.5, 3000)
    c.post("/api/render/nuvem/contas", json=ex.resumo(), headers=AGENTE)
    admin_nuvem.escolher("reserva", "arq")
    estado = c.get("/api/bella/estudio/estado", headers=h).json()
    assert estado["admin"] is True
    texto = json.dumps(estado, ensure_ascii=False).lower()
    for proibido in ("us$", "12.5", "teto", "principal", "reserva", "modal", "crédito", "gasto", "custo"):
        assert proibido not in texto, proibido
    assert c.get("/api/bella/estudio/estado", headers=h2).status_code == 403          # quem não é admin: nada
    acoes = json.dumps(c.get("/api/bella/estudio/acoes", headers=h).json(), ensure_ascii=False).lower()
    assert "custo" not in acoes and "us$" not in acoes
    for destino in ("nuvem", "local"):                 # o aviso do seletor PC/Nuvem também não fala do provedor
        texto = c.post("/api/bella/estudio/destino", json={"destino": destino}, headers=h).json()["texto"].lower()
        assert "modal" not in texto and "crédito" not in texto


def test_erro_da_nuvem_sem_provedor_credito_nem_conta_para_o_cliente():
    for erro in ("a nuvem (Modal) recusou o pedido (HTTP 503): spend limit. Se o crédito do mês da Modal acabou...",
                 "as contas da nuvem (Modal) estão sem crédito este mês (a conta reserva recusou por crédito).",
                 "erro na nuvem: workspace billing cycle spend limit reached"):
        assert fila_render.erro_para_cliente(erro) == fila_render.ERRO_NUVEM_CLIENTE
    assert fila_render.erro_para_cliente("erro na execução: CUDA out of memory") == "erro na execução: CUDA out of memory"
    assert fila_render.erro_para_cliente(None) is None


# ── 2. O painel ─────────────────────────────────────────────────────
def test_painel_mostra_contas_servidores_e_fila_sem_acordar_gpu(contas, tmp_path):
    c, h, cid, h2 = contas
    painel = c.get("/api/bella/admin/nuvem", headers=h).json()
    assert painel["duas_contas"] is False and painel["contas"] == [] and painel["escolha"] == "auto"
    assert painel["servidores"]["pc"]["online"] is False and painel["servidores"]["nuvem"]["online"] is False
    # o agente do PC pede pedido (o ComfyUI estava no ar); o da nuvem manda o resumo das contas
    assert c.post("/api/render/proximo", json={"destino": "local"}, headers=AGENTE).status_code == 204
    ex, _, _ = nc._duas(tmp_path / "ag", relogio=nc.Relogio(AGORA))
    ex.livro.somar("principal", "principal:a", 3.25, 900, fim_gpu=AGORA - 60)
    ex.livro.esgotar("reserva", "a Modal recusou: spend limit")
    assert c.post("/api/render/nuvem/contas", json=ex.resumo(), headers=AGENTE).status_code == 200
    _pronto(cid)
    fila_render.pedir(SessionLocal(), SessionLocal().get(Conta, cid), "camarim", "fotoedit", "nuvem de óculos")
    painel = c.get("/api/bella/admin/nuvem", headers=h).json()
    principal, reserva = painel["contas"]
    assert (principal["nome"], principal["gasto_usd"], principal["teto_usd"], principal["pedidos"]) == ("principal", 3.25, 28.0, 1)
    assert principal["escolhida_agora"] and not principal["esgotada"] and principal["ultimo_uso"]
    assert reserva["esgotada"] and reserva["motivo"].startswith("a Modal recusou") and reserva["ate"]
    assert principal["painel"] is None                     # endereço de teste: sem link inventado
    assert painel["servidores"]["pc"] == {"online": True, "ultimo_contato": painel["servidores"]["pc"]["ultimo_contato"],
                                          "pedidos": [], "comfy": True}
    assert painel["servidores"]["nuvem"]["online"] is True and painel["fila"] == {"local": 0, "nuvem": 1}
    # o PC vivo com o ComfyUI fechado
    c.post("/api/render/sinal", json={"destino": "local", "comfy": False}, headers=AGENTE)
    assert c.get("/api/bella/admin/nuvem", headers=h).json()["servidores"]["pc"]["comfy"] is False
    assert c.post("/api/render/sinal", json={"destino": "local"}, headers={"X-Render-Token": "x"}).status_code == 403
    # pedido em andamento aparece no servidor de quem o pegou
    pego = c.post("/api/render/proximo", json={"destino": "nuvem"}, headers=AGENTE).json()
    nuvem = c.get("/api/bella/admin/nuvem", headers=h).json()["servidores"]["nuvem"]
    assert [p["id"] for p in nuvem["pedidos"]] == [pego["id"]]
    # o link do painel da Modal sai do endereço do endpoint (só o link)
    ex.contas["reserva"].url = "https://exemplo-ws--solo-render-nuvem.us-east.modal.run"
    assert ex.resumo()["contas"][1]["painel"] == "https://modal.com/settings/exemplo-ws/usage"


# ── 3. A escolha manual ─────────────────────────────────────────────
def test_escolha_manual_principal_reserva_e_automatico(contas, tmp_path):
    c, h, cid, h2 = contas
    ex, p, r = nc._duas(tmp_path, relogio=nc.Relogio(AGORA))
    bot = BotDoServidor(c, [dict(PEDIDO_NUVEM, id=7), dict(PEDIDO_NUVEM, id=8), dict(PEDIDO_NUVEM, id=9)])
    a = _agente(tmp_path, ex, bot, p, r)
    feito = c.post("/api/bella/admin/nuvem/escolha", json={"escolha": "reserva"}, headers=h).json()
    assert feito["ok"] and feito["aviso"] is None
    assert a.uma_volta() == 0 and len(r.comfy.prompts) == 1 and p.comfy.prompts == []   # foi para a reserva
    assert bot.resumos[-1]["escolha"] == "reserva" and bot.resumos[-1]["proxima"] == "reserva"
    c.post("/api/bella/admin/nuvem/escolha", json={"escolha": "principal"}, headers=h)
    assert a.uma_volta() == 0 and len(p.comfy.prompts) == 1
    c.post("/api/bella/admin/nuvem/escolha", json={"escolha": "auto"}, headers=h)
    assert a.uma_volta() == 0 and len(p.comfy.prompts) == 2                            # a primeira da ordem
    assert c.post("/api/bella/admin/nuvem/escolha", json={"escolha": "outra"}, headers=h).status_code == 422
    historico = c.get("/api/bella/admin/nuvem", headers=h).json()["historico"]
    assert [(x["de"], x["para"], x["motivo"], x["quem"]) for x in historico[:3]] == [
        ("principal", "auto", "escolha manual", "arq"), ("reserva", "principal", "escolha manual", "arq"),
        ("auto", "reserva", "escolha manual", "arq")]


def test_forcar_conta_esgotada_avisa_e_os_pedidos_seguem_a_regra_de_sempre(contas, tmp_path):
    c, h, cid, h2 = contas
    ex, p, r = nc._duas(tmp_path, relogio=nc.Relogio(AGORA))
    ex.livro.esgotar("reserva", "teto")
    bot = BotDoServidor(c, [dict(PEDIDO_NUVEM, id=7)])
    a = _agente(tmp_path, ex, bot, p, r)
    ex.informar = lambda: bot.contas_nuvem(ex.resumo())
    ex.informar()
    feito = c.post("/api/bella/admin/nuvem/escolha", json={"escolha": "reserva"}, headers=h).json()
    assert "esgotada" in feito["aviso"]
    assert a.uma_volta() == 0 and len(p.comfy.prompts) == 1 and r.comfy.prompts == []


def test_pedido_em_andamento_nao_muda_de_conta_e_a_escolha_sobrevive_ao_reinicio(contas, tmp_path):
    c, h, cid, h2 = contas
    ex, p, r = nc._duas(tmp_path, relogio=nc.Relogio(AGORA))
    bot = BotDoServidor(c, [dict(PEDIDO_NUVEM, id=7)])

    def dormir(_s):                                     # no meio da espera, o dono troca para a reserva
        c.post("/api/bella/admin/nuvem/escolha", json={"escolha": "reserva"}, headers=h)
        ex.aplicar(admin_nuvem.config_para_agente())   # mesmo que o agente leia agora, a tarefa não muda
        nc._trabalhar(p, r)(_s)
    a = agente.Agente(nc._cfg(tmp_path, **nc.CFG_DUAS), bot, ex, dormir=dormir)
    assert a.uma_volta() == 0
    assert len(p.comfy.prompts) == 1 and r.comfy.prompts == [] and bot.chamadas[-1][:2] == ("concluir", 7)
    # o agente reinicia (deploy): a escolha vem do servidor de novo
    novo_ex = contas_nuvem.ExecutorNuvens(ex.contas, ["principal", "reserva"], ex.livro)
    assert novo_ex.escolha == "auto"
    bot.pedidos.append(dict(PEDIDO_NUVEM, id=8))
    novo = _agente(tmp_path, novo_ex, bot, p, r)
    assert novo.uma_volta() == 0 and novo_ex.escolha == "reserva" and len(r.comfy.prompts) == 1


# ── 4. Marcar disponível e ajustar o teto ───────────────────────────
def test_marcar_disponivel_e_ajustar_teto_com_historico(contas, tmp_path):
    c, h, cid, h2 = contas
    ex, p, r = nc._duas(tmp_path, teto=0.20, relogio=nc.Relogio(AGORA))
    bot = BotDoServidor(c, [dict(PEDIDO_NUVEM, id=7), dict(PEDIDO_NUVEM, id=8)])
    a = _agente(tmp_path, ex, bot, p, r)
    ex.informar()                                        # como no arranque do agente: o servidor já conhece a vez
    assert a.uma_volta() == 0 and ex.livro.conta("principal")["esgotada"]              # chegou no teto
    gasto = ex.livro.conta("principal")["usd"]
    historico = c.get("/api/bella/admin/nuvem", headers=h).json()["historico"]
    assert (historico[0]["de"], historico[0]["para"], historico[0]["motivo"], historico[0]["quem"]) == (
        "principal", "reserva", "teto", "automático")
    # sem confirmar, nada muda
    assert c.post("/api/bella/admin/nuvem/disponivel", json={"conta": "principal"}, headers=h).status_code == 409
    assert c.post("/api/bella/admin/nuvem/disponivel", json={"conta": "principal", "confirmar": True}, headers=h).json()["ok"]
    a._ultima_config = None
    assert ex.aplicar(admin_nuvem.config_para_agente()) is True
    c_principal = ex.livro.conta("principal")
    assert not c_principal["esgotada"] and c_principal["usd"] == gasto and c_principal["base_usd"] == gasto
    assert ex.disponiveis() == ["principal", "reserva"]          # o teto conta de novo a partir de agora
    assert ex.aplicar(admin_nuvem.config_para_agente()) is False  # cada "disponível" vale uma vez só
    # o teto do mês da reserva, sem mexer no .env
    assert c.post("/api/bella/admin/nuvem/teto", json={"conta": "reserva", "teto_usd": 0}, headers=h).status_code == 422
    assert c.post("/api/bella/admin/nuvem/teto", json={"conta": "reserva", "teto_usd": 5.5, "confirmar": True},
                  headers=h).json()["ok"]
    assert ex.aplicar(admin_nuvem.config_para_agente()) is True and ex.teto_de("reserva") == 5.5 and ex.teto_de("principal") == 0.2
    assert ex.resumo()["contas"][1]["teto_usd"] == 5.5
    historico = c.get("/api/bella/admin/nuvem", headers=h).json()["historico"]
    assert [(x["para"], x["motivo"][:20], x["quem"]) for x in historico[:2]] == [
        ("reserva", "teto do mês ajustado", "arq"), ("principal", "marcada como disponí", "arq")]


# ── 5. Bot ──────────────────────────────────────────────────────────
def test_nuvem_no_bot_mostra_e_troca_a_escolha(contas, tmp_path):
    c, h, cid, h2 = contas
    db = SessionLocal()
    try:
        dono = db.get(Conta, cid)
        ex, _, _ = nc._duas(tmp_path / "ag", relogio=nc.Relogio(AGORA))
        c.post("/api/render/nuvem/contas", json=ex.resumo(), headers=AGENTE)
        assert "Escolha: *automática*" in fila_render.comando_nuvem(db, dono)
        assert "*reserva* nos próximos pedidos" in fila_render.comando_nuvem(db, dono, "reserva")
        texto = fila_render.comando_nuvem(db, dono)
        assert "Escolha manual: *reserva*" in texto and "vão para a conta *reserva*" in texto
        assert "automática" in fila_render.comando_nuvem(db, dono, "auto") and admin_nuvem.escolha() == "auto"
        assert "Use `/nuvem`" in fila_render.comando_nuvem(db, dono, "marte")
        cliente = db.query(Conta).filter(Conta.usuario == "cliente").one()
        assert "🔒" in fila_render.comando_nuvem(db, cliente, "reserva") and admin_nuvem.escolha() == "auto"
    finally:
        db.close()
