# -*- coding: utf-8 -*-
"""Duas contas da Modal no agente da nuvem (principal e reserva) e a trava de crédito: RENDER.md, "Conta reserva"."""
import json
from datetime import datetime, timezone

import pytest

import test_render_nuvem as base
from test_render_nuvem import (CFG_NUVEM, CHAVE, LATENTE, MP4, PASTA_WF, PEDIDO_NUVEM, BotNuvem, ModalDeMentira,  # noqa: F401
                               _cfg, _executor, _h, banco)

import agente  # noqa: E402

import contas_nuvem  # noqa: E402
import executor_modal  # noqa: E402
import publicar  # noqa: E402
import sincronizar_modelos  # noqa: E402
from comfy_cliente import ErroComfy, Workflow  # noqa: E402
from database import Conta  # noqa: E402
from nucleo import fila_render, roteador  # noqa: E402

DEZ = datetime(2026, 12, 15, 12, 0, tzinfo=timezone.utc).timestamp()
CFG_DUAS = dict(CFG_NUVEM, nuvem_url_2="https://reserva.exemplo", nuvem_chave_2="chave-da-reserva")


class BotContas(BotNuvem):
    """O Solo Bot visto pelo agente, guardando também o resumo das contas que o /nuvem mostra."""

    def __init__(self, pedidos=(), latente=None):
        super().__init__(pedidos, latente)
        self.resumos, self.devolvidos = [], []

    def contas_nuvem(self, resumo):
        self.resumos.append(resumo)
        return 200, {"ok": True}

    def devolver(self, pid):
        self.devolvidos.append(pid)
        return 200, {"ok": True}


class Relogio:
    def __init__(self, t=DEZ):
        self.t = t

    def __call__(self):
        return self.t


def _duas(tmp_path, teto=28.0, relogio=None, recusa_principal=None, recusa_reserva=None, ordem=("principal", "reserva")):
    """As duas contas, cada uma com a sua Modal de mentira, e o livro no disco."""
    p = ModalDeMentira(tmp_path / "principal", recusa=recusa_principal)
    r = ModalDeMentira(tmp_path / "reserva", recusa=recusa_reserva)
    livro = contas_nuvem.Livro(tmp_path / "contas_nuvem.json", agora=relogio or Relogio())
    ex = contas_nuvem.ExecutorNuvens({"principal": _executor(p, manter_ate_liberar=True),
                                      "reserva": _executor(r, manter_ate_liberar=True)}, list(ordem), livro, teto)
    return ex, p, r


def _trabalhar(*modais):
    def dormir(_s):
        for m in modais:
            if m.fila:
                m.trabalhar()
    return dormir


def _agente(tmp_path, ex, bot, *modais):
    return agente.Agente(_cfg(tmp_path, **CFG_DUAS), bot, ex, dormir=_trabalhar(*modais))


def _pedido(pid):
    return dict(PEDIDO_NUVEM, id=pid)


# ── sem as variáveis _2: exatamente como antes ──────────────────────
def test_sem_a_conta_reserva_tudo_segue_como_antes(tmp_path, monkeypatch):
    ex = agente.criar_executor(_cfg(tmp_path, **CFG_NUVEM))
    assert type(ex) is executor_modal.ExecutorModal and ex.manter_ate_liberar is True
    assert not hasattr(ex, "relatar") and not hasattr(ex, "ao_trocar")
    modal = ModalDeMentira(tmp_path / "m")
    bot = BotContas([_pedido(7)])
    a = agente.Agente(_cfg(tmp_path, **CFG_NUVEM), bot, _executor(modal, manter_ate_liberar=True), dormir=_trabalhar(modal))
    assert a.uma_volta() == 0 and bot.chamadas[-1] == ("concluir", 7, "video/mp4")
    assert bot.resumos == [] and not (tmp_path / "contas_nuvem.json").exists()        # sem livro nem teto
    # as variáveis novas só valem com as duas _2
    arq = tmp_path / "config.json"
    arq.write_text(json.dumps({"render_token": "t", "pasta_resultados": str(tmp_path / "res")}), encoding="utf-8")
    for k, v in (("SOLO_RENDER_EXECUTOR", "modal"), ("SOLO_RENDER_NUVEM_URL", "https://p.exemplo"),
                 ("SOLO_RENDER_NUVEM_CHAVE", CHAVE), ("SOLO_RENDER_NUVEM_URL_2", "https://r.exemplo")):
        monkeypatch.setenv(k, v)
    assert type(agente.criar_executor(agente.carregar_config(arq))) is executor_modal.ExecutorModal
    monkeypatch.setenv("SOLO_RENDER_NUVEM_CHAVE_2", "chave-r")
    monkeypatch.setenv("SOLO_RENDER_NUVEM_ORDEM", "reserva, principal")
    monkeypatch.setenv("SOLO_RENDER_NUVEM_TETO_USD", "12,5")
    duas = agente.criar_executor(agente.carregar_config(arq))
    assert isinstance(duas, contas_nuvem.ExecutorNuvens)
    assert duas.ordem == ["reserva", "principal"] and duas.teto == 12.5
    assert duas.contas["principal"].url == "https://p.exemplo" and duas.contas["reserva"].url == "https://r.exemplo"
    assert duas.livro.caminho == tmp_path / "contas_nuvem.json"                       # no volume, ao lado da anotação


# ── o teto ──────────────────────────────────────────────────────────
def test_custo_estimado_pela_gpu_fria_quente_e_pelo_que_o_app_mediu():
    fria, gpu = contas_nuvem.custo_estimado({"fila_s": 30, "geracao_s": 100, "frio": True}, parede_s=140)
    assert gpu == 250                                        # arranque + geração + os 120 s antes de desligar
    assert fria == pytest.approx(250 * contas_nuvem.PRECO_GPU_S * 1.5 + 140 * 0.125 * contas_nuvem.PRECO_CPU_S)
    quente, gpu = contas_nuvem.custo_estimado({"fila_s": 1, "geracao_s": 100, "frio": False}, parede_s=105, ociosa_s=40)
    assert gpu == 140                                        # a geração + a GPU parada desde o pedido anterior
    assert contas_nuvem.custo_estimado({"geracao_s": 100, "frio": False}, ociosa_s=9999)[1] == 220   # no máximo 120 s
    # o app novo informa a espera dele (60 s); o deploy antigo (sem o campo) esperava 120 s
    assert contas_nuvem.custo_estimado({"fila_s": 30, "geracao_s": 100, "frio": True, "espera_s": 60})[1] == 190
    assert contas_nuvem.custo_estimado({"geracao_s": 100, "frio": False, "espera_s": 60}, ociosa_s=9999)[1] == 160
    assert "ESPERA_FECHAR_S = 60" in (base.RAIZ / "tools" / "solo_render" / "nuvem" / "app.py").read_text(encoding="utf-8")
    medido, _ = contas_nuvem.custo_estimado({"fila_s": 0, "geracao_s": 100, "frio": False, "cpu_s": 0, "ram_gib_s": 0})
    assert medido == pytest.approx(100 * contas_nuvem.PRECO_GPU_S + 100 * 0.125 * contas_nuvem.PRECO_CPU_S)
    erro, gpu = contas_nuvem.custo_estimado(None, parede_s=300)                    # erro ou cancelado: o pior caso
    assert gpu == 420 and erro > 0
    assert contas_nuvem.custo_estimado(None, None) == (0.0, 0.0)


def test_troca_para_a_reserva_ao_chegar_no_teto(tmp_path):
    ex, p, r = _duas(tmp_path, teto=0.20)
    bot = BotContas([_pedido(7), _pedido(8)])
    a = _agente(tmp_path, ex, bot, p, r)
    assert ex.relatar == bot.contas_nuvem                    # o agente liga o resumo do /nuvem
    assert a.uma_volta() == 0
    assert len(p.comfy.prompts) == 1 and r.comfy.prompts == []
    principal = ex.livro.conta("principal")
    assert principal["pedidos"] == 1 and principal["usd"] >= 0.20 and principal["esgotada"]   # ~US$ 0,23 com a GPU fria
    assert principal["motivo"] == "teto" and bot.resumos[-1]["proxima"] == "reserva"
    meta = json.loads(next((tmp_path / "res").rglob("render_7.json")).read_text(encoding="utf-8"))
    assert meta["nuvem"]["conta"] == "principal"
    assert a.uma_volta() == 0                                # o pedido seguinte vai para a reserva
    assert len(p.comfy.prompts) == 1 and len(r.comfy.prompts) == 1
    assert [c[:2] for c in bot.chamadas if c[0] == "concluir"] == [("concluir", 7), ("concluir", 8)]
    resumo = bot.resumos[-1]
    assert [(c["nome"], c["esgotada"]) for c in resumo["contas"]] == [("principal", True), ("reserva", True)]
    assert resumo["proxima"] is None and resumo["contas"][0]["ate"] == "2027-01-01"
    # o livro está em disco: um agente novo (deploy) continua sabendo
    novo = contas_nuvem.Livro(tmp_path / "contas_nuvem.json", agora=Relogio())
    assert novo.conta("principal")["esgotada"] and novo.conta("reserva")["pedidos"] == 1


def test_mesma_conta_em_sequencia_e_tarefa_somada_uma_vez(tmp_path):
    ex, p, r = _duas(tmp_path)
    bot = BotContas([_pedido(7), _pedido(8), _pedido(9)])
    a = _agente(tmp_path, ex, bot, p, r)
    for _ in range(3):
        assert a.uma_volta() == 0
    assert len(p.comfy.prompts) == 3 and r.comfy.prompts == []      # a GPU ligada da principal serve os três
    assert ex.livro.conta("principal")["pedidos"] == 3
    assert ex.livro.somar("principal", ex.livro._ler()["tarefas"][0], 9.0, 1.0) is False   # retomada não soma de novo


# ── a Modal recusa por crédito antes do teto ────────────────────────
def test_troca_quando_a_modal_recusa_por_credito(tmp_path):
    ex, p, r = _duas(tmp_path, recusa_principal="workspace spend limit reached")
    bot = BotContas([_pedido(7)])
    a = _agente(tmp_path, ex, bot, p, r)
    assert a.uma_volta() == 0
    assert p.fila == [] and len(r.comfy.prompts) == 1        # o MESMO pedido foi para a reserva, uma vez só
    assert bot.chamadas[-1] == ("concluir", 7, "video/mp4") and not [c for c in bot.chamadas if c[0] == "falhar"]
    principal = ex.livro.conta("principal")
    assert principal["esgotada"] and "spend limit" in principal["motivo"] and principal["usd"] == 0
    assert "input/solo_render/base_7.png" in r.comfy.entradas_vistas                   # as entradas foram junto
    # recusa que não é de crédito (GPU indisponível, por exemplo) não troca de conta nem esgota nada
    ex2, p2, r2 = _duas(tmp_path / "b", recusa_principal="no GPU available in region")
    with pytest.raises(ErroComfy, match="recusou"):
        ex2.enfileirar(dict(base.WF_LATENTE))
    assert r2.fila == [] and not ex2.livro.conta("principal")["esgotada"]


def test_credito_acaba_no_meio_do_pedido_e_ele_segue_na_reserva_com_a_anotacao_certa(tmp_path):
    ex, p, r = _duas(tmp_path)
    bot = BotContas([_pedido(7)])
    anotacao = tmp_path / "em_andamento.json"
    vistas = []

    def dormir(_s):
        vistas.append(json.loads(anotacao.read_text(encoding="utf-8"))["tarefa"])
        if p.fila:                                           # a principal morre por crédito antes de rodar
            p.fila.pop(0)
            p.morta = "a execução na Modal falhou: Error: workspace billing cycle spend limit reached"
        elif r.fila:
            r.trabalhar()
    a = agente.Agente(_cfg(tmp_path, **CFG_DUAS), bot, ex, dormir=dormir)
    assert a.uma_volta() == 0
    assert vistas[0].startswith("principal:") and vistas[-1].startswith("reserva:")   # reanotada na troca
    assert bot.chamadas[-1] == ("concluir", 7, "video/mp4") and len(r.comfy.prompts) == 1
    assert ex.livro.conta("principal")["esgotada"] and not anotacao.exists()
    assert [k for k in p.estado if k.startswith("t:")] == []                          # nada ficou pendurado lá


def test_as_duas_esgotadas_o_pedido_falha_com_a_oferta_do_pc(tmp_path):
    ex, p, r = _duas(tmp_path, recusa_principal="spend limit reached", recusa_reserva="spend limit reached")
    bot = BotContas([_pedido(7)])
    a = _agente(tmp_path, ex, bot, p, r)
    assert a.uma_volta() == 0
    tipo, pid, erro = bot.chamadas[-1]
    assert (tipo, pid) == ("falhar", 7) and "sem crédito este mês" in erro
    assert ex.livro.conta("principal")["esgotada"] and ex.livro.conta("reserva")["esgotada"]
    # já esgotadas: nem tenta a Modal, e o agente não fica parado esperando a nuvem "voltar"
    assert ex.no_ar() is True
    with pytest.raises(ErroComfy, match="sem crédito este mês"):
        ex.enfileirar(dict(base.WF_LATENTE))
    assert p.fila == [] and r.fila == []


def test_virada_do_mes_libera_as_contas(tmp_path):
    relogio = Relogio(datetime(2026, 12, 31, 23, 59, tzinfo=timezone.utc).timestamp())
    ex, p, r = _duas(tmp_path, teto=0.20, relogio=relogio)
    ex.livro.esgotar("principal", "teto")
    ex.livro.somar("reserva", "reserva:abc", 0.25, 200)
    assert ex.disponiveis() == [] and ex.resumo()["contas"][0]["ate"] == "2027-01-01"
    relogio.t = datetime(2027, 1, 1, 0, 0, tzinfo=timezone.utc).timestamp()           # dia 1º, 00:00 UTC
    assert ex.disponiveis() == ["principal", "reserva"]
    assert ex.livro.conta("principal") == {"usd": 0.0, "pedidos": 0, "gpu_s": 0.0, "esgotada": False, "motivo": "",
                                                 "base_usd": 0.0}
    assert ex.resumo()["mes"] == "2027-01" and ex.resumo()["contas"][0]["ate"] == "2027-02-01"
    ex.livro.somar("principal", "principal:x", 0.01, 1)
    assert set(json.loads((tmp_path / "contas_nuvem.json").read_text(encoding="utf-8"))["meses"]) == {"2026-12", "2027-01"}


# ── um pedido nunca roda nas duas; a corrente pode mudar de conta ────
def test_pedido_em_andamento_nao_e_duplicado_na_outra_conta(tmp_path):
    ex, p, r = _duas(tmp_path)
    tarefa = ex.enfileirar(dict(base.WF_LATENTE))
    assert tarefa.startswith("principal:")
    ex.contas["principal"]._pedir = lambda *a, **k: (0, None)          # a principal some do ar no meio da espera
    with pytest.raises(ErroComfy, match="sem conexão"):
        ex.esperar(tarefa, 600, relogio=iter(range(0, 9999, 5)).__next__, dormir=lambda s: None)
    assert r.fila == [] and not ex.livro.conta("principal")["esgotada"]  # não manda de novo para a reserva


def test_retomada_espera_a_tarefa_na_conta_em_que_ela_esta(tmp_path):
    ex, p, r = _duas(tmp_path)
    bot = BotContas([_pedido(7)])
    ex.livro.esgotar("principal", "teto")                    # o pedido vai para a reserva
    velho = agente.Agente(_cfg(tmp_path, **CFG_DUAS), bot, ex, dormir=base._morrer)
    with pytest.raises(KeyboardInterrupt):
        velho.uma_volta()
    nota = json.loads((tmp_path / "em_andamento.json").read_text(encoding="utf-8"))
    assert nota["tarefa"].startswith("reserva:")
    # o agente novo: outro executor e a mesma anotação. Mesmo com a principal livre de novo (um livro zerado, como no
    # mês seguinte), a tarefa é esperada na reserva, onde está
    novo_ex = contas_nuvem.ExecutorNuvens(ex.contas, ["principal", "reserva"],
                                          contas_nuvem.Livro(tmp_path / "outro_mes.json", agora=Relogio()))
    assert novo_ex.disponiveis() == ["principal", "reserva"]
    novo = agente.Agente(_cfg(tmp_path, **CFG_DUAS), bot, novo_ex, dormir=_trabalhar(p, r))
    assert novo.uma_volta() == 0
    assert p.comfy.prompts == [] and len(r.comfy.prompts) == 1 and bot.chamadas[-1][:2] == ("concluir", 7)
    # anotação de antes das duas contas (id sem conta) = a principal
    assert contas_nuvem.ExecutorNuvens.separar("abc123") == ("principal", "abc123")
    assert contas_nuvem.ExecutorNuvens.separar("reserva:abc123") == ("reserva", "abc123")


def test_corrente_que_comeca_numa_conta_continua_na_outra_pelo_latente(tmp_path):
    """O trecho #7 roda na principal e manda o latente ao Solo Bot; a principal esgota; o #9 continua na reserva e
    recebe o latente junto com o pedido (ele passa pela VPS, como entre o PC e a nuvem)."""
    ex, p, r = _duas(tmp_path, teto=0.20)
    bot = BotContas([_pedido(7)])
    a = _agente(tmp_path, ex, bot, p, r)
    assert a.uma_volta() == 0 and bot.latentes_guardados == {7: LATENTE}
    assert ex.livro.conta("principal")["esgotada"]
    continua = agente.Agente(_cfg(tmp_path, **CFG_DUAS), BotContas(latente=bot.latentes_guardados[7]), ex)
    wf = Workflow(PASTA_WF / "video_ref_latente")
    assert continua._latente_de(7, "video_ref_latente", wf, base.PEDIDO_CONTINUA) == 7
    tarefa = ex.enfileirar({"40": {"class_type": "MiniMaxH3MotionContextLoadLatent", "inputs": {"clip_index": 7}}})
    assert tarefa.startswith("reserva:")
    assert r.fila[0][2] == {"output/solo_render_latente/clip_00007.safetensors": LATENTE}


# ── o agente não deixa a fila da Modal acordada à toa ───────────────
def test_agente_da_nuvem_so_consulta_a_modal_quando_ha_pedido(tmp_path):
    modal = ModalDeMentira(tmp_path / "m")
    ex = _executor(modal, manter_ate_liberar=True)
    consultas = []
    original = ex.no_ar
    ex.no_ar = lambda: consultas.append(1) or original()
    bot = BotContas()
    a = agente.Agente(_cfg(tmp_path, **CFG_NUVEM), bot, ex, dormir=_trabalhar(modal))
    for _ in range(5):
        assert a.uma_volta() == a.cfg["espera_fila_vazia_s"]
    assert consultas == []                                   # fila vazia: o contêiner da fila dorme
    bot.pedidos.append(_pedido(7))
    ex.no_ar = lambda: consultas.append(1) or False          # chegou pedido e a nuvem está fora: ele volta à fila
    assert a.uma_volta() == a.cfg["espera_comfy_fora_s"] and bot.devolvidos == [7] and modal.fila == []
    ex.no_ar = original
    bot.pedidos.append(_pedido(7))
    assert a.uma_volta() == 0 and bot.chamadas[-1] == ("concluir", 7, "video/mp4")


# ── o Solo Bot: o resumo e o /nuvem ─────────────────────────────────
def test_nuvem_no_bot_mostra_as_contas_so_para_o_admin(cliente, banco, monkeypatch, tmp_path):
    db, conta = banco
    monkeypatch.delenv("SOLO_RENDER_NUVEM_URL_2", raising=False)
    assert "conta só" in fila_render.comando_nuvem(db, conta)
    monkeypatch.setenv("SOLO_RENDER_NUVEM_URL_2", "https://r.exemplo")
    monkeypatch.setenv("SOLO_RENDER_NUVEM_CHAVE_2", "x")
    assert "ainda não mandou" in fila_render.comando_nuvem(db, conta)
    ex, _, _ = _duas(tmp_path / "agente", relogio=Relogio(datetime.now(timezone.utc).timestamp()))
    ex.livro.somar("principal", "principal:a", 27.95, 9000)
    ex.livro.somar("principal", "principal:b", 0.10, 60)
    ex.livro.esgotar("principal", "teto")
    resumo = ex.resumo()
    assert cliente.post("/api/render/nuvem/contas", json=resumo, headers={"X-Render-Token": "errado"}).status_code == 403
    assert cliente.post("/api/render/nuvem/contas", json=resumo, headers=_h()).json() == {"ok": True}
    texto = fila_render.comando_nuvem(db, conta)
    assert "*principal*: US$ 28,05 de US$ 28,00 · 2 pedido(s) · ⛔ esgotada até 01/" in texto
    assert "(chegou no teto)" in texto and "*reserva*: US$ 0,00 de US$ 28,00" in texto and "✅ disponível" in texto
    assert "vão para a conta *reserva*" in texto and "painel da Modal" in texto
    comum = Conta(nome="Comum", usuario="c3", senha_hash="x")
    assert "🔒" in fila_render.comando_nuvem(db, comum)
    # o mês virou depois do último resumo: zera e libera na tela, até o agente mandar o novo
    velho = dict(resumo, mes="2020-01")
    cliente.post("/api/render/nuvem/contas", json=velho, headers=_h())
    texto = fila_render.comando_nuvem(db, conta)
    assert "esgotada" not in texto and "US$ 0,00 de US$ 28,00 · 0 pedido(s) · ✅ disponível" in texto
    # as duas esgotadas: diz o que fazer
    cliente.post("/api/render/nuvem/contas", headers=_h(), json=dict(resumo, proxima=None, contas=[
        dict(c, esgotada=True, motivo="a Modal recusou: spend limit") for c in resumo["contas"]]))
    texto = fila_render.comando_nuvem(db, conta)
    assert "recusou por crédito" in texto and "/destino local" in texto
    assert "/nuvem" in "\n".join(m["texto"] for m in roteador._ajuda_hub(db, conta).mensagens)


# ── as ferramentas do PC: perfil, downloads do Hugging Face e deploy ─
def test_baixar_do_hf_so_os_que_faltam_em_paralelo():
    inventario = {"modelos": [
        {"caminho": "vae/a.safetensors", "bytes": 10, "so_nuvem": True, "hf": {"repo": "o/r", "arquivo": "vae/a.safetensors"}},
        {"caminho": "loras/b.safetensors", "bytes": 20, "so_nuvem": True, "hf": {"repo": "o/r", "arquivo": "b.safetensors"}},
        {"caminho": "loras/c.safetensors", "bytes": 30, "usado_por": ["x"]}]}
    pedidos = []

    class Chamada:
        def __init__(self, k):
            self.k = k

        def get(self):
            return {"bytes": 20 if self.k["nome"] == "b.safetensors" else 99}

    class Funcao:
        def spawn(self, **k):
            pedidos.append(k)
            return Chamada(k)
    r = sincronizar_modelos.baixar_faltando(inventario, {"vae/a.safetensors": 1}, Funcao(), dizer=lambda s: None)
    assert pedidos == [{"repo": "o/r", "arquivo": "vae/a.safetensors", "pasta": "vae", "nome": "a.safetensors"},
                       {"repo": "o/r", "arquivo": "b.safetensors", "pasta": "loras", "nome": "b.safetensors"}]
    assert r == {"faltavam": 2, "bytes_baixados": 20, "erros": ["vae/a.safetensors"]}     # tamanho errado é erro


def test_publicar_recusa_constraints_em_crlf(tmp_path):
    (tmp_path / "inventario.json").write_text("{}", encoding="utf-8")
    (tmp_path / "constraints.txt").write_bytes(b"torch==2.14.1\r\nnumpy==2.5.4\r\n")
    assert any("CRLF" in e for e in publicar.problemas_locais(tmp_path))
    (tmp_path / "constraints.txt").write_bytes(b"torch==2.14.1\nnumpy==2.5.4\n")
    assert publicar.problemas_locais(tmp_path) == []
    assert b"\r\n" not in (publicar.AQUI / "constraints.txt").read_bytes()             # o do repositório está em LF
