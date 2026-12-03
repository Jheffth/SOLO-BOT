"""Solo Render na nuvem (Modal): executor genérico, fila por HTTP, destino local/nuvem, latente indo e voltando e o
workflow da dancinha. Tudo com uma Modal de mentira, sem rede: tools/solo_render/nuvem e executor_modal.py."""
import base64
import json
import sys
from datetime import datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ / "tools" / "solo_render"))
sys.path.insert(0, str(RAIZ / "tools" / "solo_render" / "nuvem"))

import agente  # noqa: E402
import config  # noqa: E402
import database  # noqa: E402
import executor_modal  # noqa: E402
import fila_api  # noqa: E402
import inventariar  # noqa: E402
import rodador  # noqa: E402
import sincronizar_modelos  # noqa: E402
from comfy_cliente import ErroComfy, Workflow  # noqa: E402
from database import CanalVinculo, Conta, RenderPedido, SessionLocal  # noqa: E402
from nucleo import fila_render, roteador  # noqa: E402

PASTA_WF = RAIZ / "tools" / "solo_render" / "workflows"
TOKEN, CHAVE = "tok-render", "chave-da-nuvem"
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 64
JPG = b"\xff\xd8\xff" + b"0" * 64
MP4 = b"\x00\x00\x00\x18ftypmp42" + b"0" * 64
LATENTE = b"latente-safetensors-" + b"1" * 200


# ══ 1. O executor genérico (rodador.py) com um ComfyUI de mentira ═══
class ComfyDeMentira:
    """Responde como o ComfyUI: /prompt grava os arquivos de saída na pasta e /history diz onde estão."""

    def __init__(self, pasta: Path, erro_validacao=None, erro_execucao=None, nunca_termina=False):
        self.pasta, self.erro_validacao, self.erro_execucao, self.nunca = pasta, erro_validacao, erro_execucao, nunca_termina
        self.prompts, self.interrompido, self.entradas_vistas, self.rotas = [], False, {}, []

    def __call__(self, metodo, rota, corpo=None, cru=False):
        self.rotas.append((metodo, rota.split("/history/")[0] or "/history", corpo if rota == "/free" else None))
        if rota == "/system_stats":
            return 200, {}
        if rota == "/free":
            return 200, {}
        if rota == "/interrupt":
            self.interrompido = True
            return 200, {}
        if rota == "/prompt":
            if self.erro_validacao:
                return 400, self.erro_validacao
            wf = corpo["prompt"]
            self.prompts.append(wf)
            # o que o ComfyUI enxerga em input/ e output/ na hora de rodar
            self.entradas_vistas = {p.relative_to(self.pasta).as_posix(): p.read_bytes()
                                    for p in self.pasta.rglob("*") if p.is_file()}
            (self.pasta / "output" / "solo_render").mkdir(parents=True, exist_ok=True)
            (self.pasta / "output" / "solo_render" / "video_00001_.mp4").write_bytes(MP4)
            (self.pasta / "output" / "solo_render" / "ultimo_00001_.png").write_bytes(PNG)
            (self.pasta / "temp").mkdir(exist_ok=True)
            (self.pasta / "temp" / "previa_00001_.png").write_bytes(PNG)
            salvar = next((n for n in wf.values() if n.get("class_type") == "MiniMaxH3MotionContextSaveLatent"), None)
            if salvar:                          # o nó que salva o latente não aparece no /history
                alvo = self.pasta / "output" / "solo_render_latente" / f"clip_{salvar['inputs']['clip_index']:05d}.safetensors"
                alvo.parent.mkdir(parents=True, exist_ok=True)
                alvo.write_bytes(LATENTE)
            return 200, {"prompt_id": "p1"}
        if rota.startswith("/history/"):
            if self.nunca:
                return 200, {}
            if self.erro_execucao:
                return 200, {"p1": {"status": {"status_str": "error", "messages": [["execution_error", {
                    "node_id": "14", "node_type": "SamplerCustomAdvanced", "exception_message": "Traceback\nCUDA out of memory"}]]}}}
            return 200, {"p1": {"status": {"status_str": "success"}, "outputs": {
                "18": {"images": [{"filename": "video_00001_.mp4", "subfolder": "solo_render", "type": "output"}], "animated": [True]},
                "32": {"images": [{"filename": "ultimo_00001_.png", "subfolder": "solo_render", "type": "output"}]},
                "99": {"images": [{"filename": "previa_00001_.png", "subfolder": "", "type": "temp"}]}}}}
        return 404, {}


def _rodador(tmp_path, **k):
    pasta = tmp_path / "comfy"
    (pasta / "output").mkdir(parents=True)
    comfy = ComfyDeMentira(pasta, **k)
    relogio = iter(range(0, 100000, 10))
    return rodador.Rodador(pasta, pedir=comfy, dormir=lambda s: None, relogio=lambda: next(relogio)), comfy, pasta


WF_LATENTE = {"7": {"class_type": "LoadImage", "inputs": {"image": "solo_render/base_7.png"}},
              "42": {"class_type": "MiniMaxH3MotionContextSaveLatent", "inputs": {"clip_index": 7}}}


def test_executor_grava_entradas_roda_e_devolve_todas_as_saidas(tmp_path):
    r, comfy, pasta = _rodador(tmp_path)
    estados = []
    res = r.rodar(dict(WF_LATENTE), {"solo_render/base_7.png": PNG,
                                     "output/solo_render_latente/clip_00006.safetensors": b"latente-anterior"},
                  ao_estado=estados.append)
    # as entradas chegaram onde o workflow espera: a foto em input/ e o latente anterior em output/
    assert comfy.entradas_vistas["input/solo_render/base_7.png"] == PNG
    assert comfy.entradas_vistas["output/solo_render_latente/clip_00006.safetensors"] == b"latente-anterior"
    nomes = {a["nome"]: a for a in res["arquivos"]}
    assert set(nomes) == {"output/solo_render/video_00001_.mp4", "output/solo_render/ultimo_00001_.png",
                          "temp/previa_00001_.png", "output/solo_render_latente/clip_00007.safetensors"}
    assert nomes["output/solo_render/video_00001_.mp4"]["bytes"] == MP4 and nomes["output/solo_render/video_00001_.mp4"]["no"] == "18"
    # o latente novo sai mesmo sem o /history citar; o latente que ENTROU não volta como saída
    assert nomes["output/solo_render_latente/clip_00007.safetensors"] == {
        "nome": "output/solo_render_latente/clip_00007.safetensors", "no": None, "chave": None, "bytes": LATENTE}
    assert estados == ["rodando"] and res["outputs"]["18"]["images"][0]["filename"] == "video_00001_.mp4"
    # nada do pedido fica no contêiner
    assert [p for p in pasta.rglob("*") if p.is_file()] == []
    # nem na memória do ComfyUI: o último pedido ao fim é o /free (modelos e cache), para o seguinte começar do zero
    assert comfy.rotas[-1] == ("POST", "/free", {"unload_models": True, "free_memory": True})


def test_executor_esvazia_o_comfyui_mesmo_quando_o_pedido_falha(tmp_path):
    livre = ("POST", "/free", {"unload_models": True, "free_memory": True})
    r, comfy, _ = _rodador(tmp_path, erro_execucao=True)
    with pytest.raises(rodador.ErroExecucao):
        r.rodar(dict(WF_LATENTE))
    assert comfy.rotas[-1] == livre
    r, comfy, _ = _rodador(tmp_path / "b", nunca_termina=True)
    with pytest.raises(rodador.ErroExecucao, match="tempo esgotado"):
        r.rodar(dict(WF_LATENTE), limite_s=60)
    assert [x[1] for x in comfy.rotas[-2:]] == ["/interrupt", "/free"]
    # um ComfyUI que não responde ao /free não estraga o resultado do pedido
    r, comfy, _ = _rodador(tmp_path / "c")
    original = comfy.__call__

    def sem_free(metodo, rota, corpo=None, cru=False):
        if rota == "/free":
            raise OSError("fora do ar")
        return original(metodo, rota, corpo, cru)

    r._pedir = sem_free
    assert r.rodar(dict(WF_LATENTE), {"solo_render/base_7.png": PNG})["arquivos"]


def test_o_comfyui_da_nuvem_sobe_com_cache_dentro_do_pedido():
    """Sem cache (--cache-none) o laço nativo refaz as voltas: 6 voltas da Dança V2 viravam 63 amostragens."""
    codigo = (RAIZ / "tools" / "solo_render" / "nuvem" / "app.py").read_text(encoding="utf-8")
    comando = codigo[codigo.index("subprocess.Popen(["):]
    comando = comando[:comando.index("cwd=COMFY")]
    assert '"--cache-classic"' in comando and "--cache-none" not in comando


def test_executor_recusa_caminho_fora_das_pastas(tmp_path):
    r, comfy, pasta = _rodador(tmp_path)
    for ruim in ("../segredo.txt", "/etc/passwd", "C:\\x.png", "output/../../x", "", "input"):
        with pytest.raises(rodador.ErroExecucao, match="inválido"):
            r.rodar(dict(WF_LATENTE), {ruim: b"x"})
    assert comfy.prompts == []
    assert rodador.caminho_seguro(pasta, "foto.png") == pasta / "input" / "foto.png"         # sem prefixo: input/
    assert rodador.caminho_seguro(pasta, "output\\lat\\c.safetensors") == pasta / "output" / "lat" / "c.safetensors"


def test_executor_erros_do_comfyui_viram_texto_legivel(tmp_path):
    validacao = {"error": {"message": "Prompt outputs failed validation"},
                 "node_errors": {"1": {"class_type": "UNETLoader", "errors": [{"message": "Value not in list", "details": "unet_name: x.safetensors"}]}}}
    r, _, _ = _rodador(tmp_path, erro_validacao=validacao)
    with pytest.raises(rodador.ErroExecucao, match=r"nó 1 \(UNETLoader\).*x\.safetensors"):
        r.rodar(dict(WF_LATENTE), {"solo_render/base_7.png": PNG})
    assert not (tmp_path / "comfy" / "input" / "solo_render" / "base_7.png").exists()      # limpa mesmo com erro
    r, _, _ = _rodador(tmp_path / "b", erro_execucao=True)
    with pytest.raises(rodador.ErroExecucao, match="CUDA out of memory"):
        r.rodar(dict(WF_LATENTE))
    r, comfy, _ = _rodador(tmp_path / "c", nunca_termina=True)
    with pytest.raises(rodador.ErroExecucao, match="tempo esgotado"):
        r.rodar(dict(WF_LATENTE), limite_s=60)
    assert comfy.interrompido
    with pytest.raises(rodador.ErroExecucao, match="vazio"):
        r.rodar({})


def test_sem_sageattention_troca_por_sdpa_e_avisa(tmp_path):
    wf = {"365": {"class_type": "WanVideoModelLoader", "inputs": {"attention_mode": "sageattn", "model": "x.gguf"}},
          "1": {"class_type": "Outro", "inputs": {"attention_mode": "sdpa"}}}
    r, comfy, _ = _rodador(tmp_path)
    assert r.rodar(json.loads(json.dumps(wf)))["avisos"] == [] and comfy.prompts[0]["365"]["inputs"]["attention_mode"] == "sageattn"
    r, comfy, _ = _rodador(tmp_path / "b")
    r.sage = False
    res = r.rodar(json.loads(json.dumps(wf)))
    assert comfy.prompts[0]["365"]["inputs"]["attention_mode"] == "sdpa" and "sdpa" in res["avisos"][0]


# ══ 2. A fila por HTTP (fila_api.py) com uma Modal de mentira ═══════
class Estado(dict):
    def put(self, chave, valor):
        self[chave] = valor


class ModalDeMentira:
    """O que a Modal faz no app.py: `spawn` enfileira; `trabalhar` é o contêiner da GPU rodando a tarefa."""

    def __init__(self, tmp_path, recusa=None):
        self.estado, self.saidas, self.fila, self.cancelados = Estado(), tmp_path / "saidas", [], []
        self.rodador, self.comfy, self.pasta_comfy = _rodador(tmp_path)
        self.recusa, self.morta = recusa, None
        self.agora = 1000.0

    def enfileirar(self, tarefa, workflow, entradas, limite_s):
        if self.recusa:
            raise RuntimeError(self.recusa)
        self.fila.append((tarefa, workflow, entradas, limite_s))
        return f"fc-{tarefa}"

    def trabalhar(self):
        tarefa, workflow, entradas, limite_s = self.fila.pop(0)
        chave = f"t:{tarefa}"
        reg = self.estado.get(chave)
        if not reg:
            return
        self.estado.put(chave, {**reg, "estado": "rodando"})
        try:
            r = self.rodador.rodar(workflow, entradas, limite_s)
            lista = rodador.gravar_saidas(self.saidas / tarefa, r)
            fim = {"estado": "pronto", "arquivos": lista, "outputs": r["outputs"], "avisos": r["avisos"],
                   "tempos": {"fila_s": 40.0, "arranque_comfy_s": 25.0, "geracao_s": r["segundos"], "frio": True}}
        except rodador.ErroExecucao as e:
            fim = {"estado": "erro", "erro": str(e)}
        self.estado.put(chave, {**reg, **fim})

    def api(self, **k):
        return fila_api.criar_api(chave=CHAVE, enfileirar=self.enfileirar, estado=self.estado, pasta_saidas=self.saidas,
                                  consultar=lambda chamada: self.morta, cancelar=self.cancelados.append,
                                  agora=lambda: self.agora, **k)


H = {"X-Nuvem-Chave": CHAVE}


def _corpo(workflow=None, **entradas):
    return {"workflow": workflow or dict(WF_LATENTE),
            "entradas": {n: base64.b64encode(c).decode() for n, c in entradas.items()}, "limite_s": 600}


def test_fila_exige_a_chave(tmp_path):
    c = TestClient(ModalDeMentira(tmp_path).api())
    for metodo, rota in (("get", "/saude"), ("post", "/tarefas"), ("get", "/tarefas/abc"), ("delete", "/tarefas/abc"),
                         ("get", "/tarefas/abc/arquivos/0")):
        assert getattr(c, metodo)(rota).status_code == 401
        assert getattr(c, metodo)(rota, headers={"X-Nuvem-Chave": "errada"}).status_code == 401
    assert c.get("/saude", headers=H).json()["ok"] is True
    sem_chave = TestClient(fila_api.criar_api(chave="", enfileirar=None, estado=Estado(), pasta_saidas=tmp_path))
    assert sem_chave.get("/saude", headers=H).status_code == 503


def test_fila_devolve_id_na_hora_e_o_estado_anda(tmp_path):
    modal = ModalDeMentira(tmp_path)
    c = TestClient(modal.api())
    tid = c.post("/tarefas", headers=H, json=_corpo(**{"solo_render/base_7.png": PNG})).json()["id"]
    assert len(modal.fila) == 1 and modal.fila[0][2] == {"solo_render/base_7.png": PNG}     # nada rodou ainda
    assert c.get(f"/tarefas/{tid}", headers=H).json()["estado"] == "fila"
    assert c.get(f"/tarefas/{tid}/arquivos/0", headers=H).status_code == 409
    modal.trabalhar()
    pronto = c.get(f"/tarefas/{tid}", headers=H).json()
    assert pronto["estado"] == "pronto" and pronto["tempos"]["frio"] is True and "18" in pronto["outputs"]
    por_nome = {a["nome"]: a for a in pronto["arquivos"]}
    assert por_nome["output/solo_render/video_00001_.mp4"]["tamanho"] == len(MP4)
    n = por_nome["output/solo_render_latente/clip_00007.safetensors"]["n"]
    assert c.get(f"/tarefas/{tid}/arquivos/{n}", headers=H).content == LATENTE
    assert c.get(f"/tarefas/{tid}/arquivos/99", headers=H).status_code == 404
    # apagados depois de baixados: nada fica guardado na nuvem
    assert c.delete(f"/tarefas/{tid}", headers=H).json() == {"ok": True}
    assert c.get(f"/tarefas/{tid}", headers=H).status_code == 404 and not (modal.saidas / tid).exists()
    assert c.post("/tarefas", headers=H, json={"workflow": {"1": {}}, "entradas": {"x.png": "não é base64!"}}).status_code == 422


def test_fila_cancela_expira_e_mostra_falha_da_modal(tmp_path):
    modal = ModalDeMentira(tmp_path)
    c = TestClient(modal.api(validade_s=3600))
    a = c.post("/tarefas", headers=H, json=_corpo()).json()["id"]
    assert c.delete(f"/tarefas/{a}", headers=H).status_code == 200 and modal.cancelados == [f"fc-{a}"]
    modal.trabalhar()                                           # a GPU pega a tarefa cancelada e não faz nada
    assert modal.comfy.prompts == []
    b = c.post("/tarefas", headers=H, json=_corpo()).json()["id"]
    modal.morta = "a execução na Modal falhou: RemoteError: container exited"
    falha = c.get(f"/tarefas/{b}", headers=H).json()
    assert falha["estado"] == "erro" and "container exited" in falha["erro"]
    modal.morta = None
    velha = c.post("/tarefas", headers=H, json=_corpo()).json()["id"]
    modal.trabalhar()
    modal.trabalhar()
    assert (modal.saidas / velha).is_dir()
    modal.agora += 3 * 3600                                     # ninguém veio buscar: a próxima tarefa faz a faxina
    c.post("/tarefas", headers=H, json=_corpo())
    assert c.get(f"/tarefas/{velha}", headers=H).status_code == 404 and not (modal.saidas / velha).exists()


def test_falta_de_credito_na_modal_vira_recusa_clara(tmp_path):
    modal = ModalDeMentira(tmp_path, recusa="workspace spend limit reached")
    c = TestClient(modal.api())
    r = c.post("/tarefas", headers=H, json=_corpo())
    assert r.status_code == 503 and "spend limit" in r.json()["detail"]
    assert [k for k in modal.estado if k.startswith("t:")] == []      # a tarefa recusada não fica pendurada


# ══ 3. O executor "modal" do agente falando com a fila ══════════════
def _executor(modal, chave=CHAVE, **k):
    c = TestClient(modal.api())

    def pedir(metodo, rota, corpo=None, cru=False):
        r = c.request(metodo, rota, json=corpo, headers={"X-Nuvem-Chave": chave})
        if cru and r.status_code == 200:
            return 200, r.content
        try:
            return r.status_code, r.json()
        except ValueError:
            return r.status_code, None
    return executor_modal.ExecutorModal("https://nuvem.exemplo", chave, pedir=pedir, **k)


def _esperar(ex, modal, tarefa, limite=600):
    """O agente pergunta; entre uma pergunta e outra, a GPU de mentira trabalha."""
    def dormir(_s):
        if modal.fila:
            modal.trabalhar()
    relogio = iter(range(0, 100000, 5))
    return ex.esperar(tarefa, limite, relogio=lambda: next(relogio), dormir=dormir)


def test_executor_modal_tem_o_contrato_do_comfy(tmp_path):
    modal = ModalDeMentira(tmp_path)
    ex = _executor(modal)
    assert ex.no_ar() and ex.destino == "nuvem"
    assert ex.enviar_imagem(PNG, "base_7.png") == "solo_render/base_7.png"        # o nome que o nó Load Image usa
    ex.por_arquivo("output/solo_render_latente/clip_00006.safetensors", b"latente-anterior")
    ex.limite_s = 2000
    tarefa = ex.enfileirar(dict(WF_LATENTE))
    assert modal.fila[0][3] == 2000 and set(modal.fila[0][2]) == {"input/solo_render/base_7.png",
                                                                 "output/solo_render_latente/clip_00006.safetensors"}
    hist = _esperar(ex, modal, tarefa)
    wf = Workflow(PASTA_WF / "video_ref_latente")
    assert ex.baixar(wf.arquivo_de_saida(hist)) == MP4                              # o manifesto lê como lê o /history
    assert ex.baixar(wf.arquivo_ultimo_quadro(hist)) == PNG
    assert ex.ler_arquivo("output/solo_render_latente/clip_00007.safetensors") == LATENTE
    assert ex.ler_arquivo("output/solo_render_latente/clip_00099.safetensors") is None
    assert ex.ultimos_tempos["frio"] is True
    assert [k for k in modal.estado if k.startswith("t:")] == [] and not (modal.saidas / tarefa).exists()   # apagou da nuvem
    with pytest.raises(ErroComfy, match="não devolveu"):
        ex.baixar({"filename": "outro.mp4", "subfolder": "", "type": "output"})


def test_executor_modal_recusas_viram_mensagem_para_o_usuario(tmp_path):
    with pytest.raises(ErroComfy, match="nuvem_url"):
        executor_modal.ExecutorModal("", "")
    ex = _executor(ModalDeMentira(tmp_path, recusa="workspace spend limit reached"))
    with pytest.raises(ErroComfy) as e:
        ex.enfileirar(dict(WF_LATENTE))
    assert "recusou" in str(e.value) and "spend limit" in str(e.value) and "crédito do mês" in str(e.value)
    errada = _executor(ModalDeMentira(tmp_path / "b"), chave="errada")
    assert not errada.no_ar()
    with pytest.raises(ErroComfy, match="recusou a chave"):
        errada.enfileirar(dict(WF_LATENTE))
    # erro na execução lá em cima chega como erro do pedido
    modal = ModalDeMentira(tmp_path / "c")
    modal.comfy.erro_execucao = True
    ex = _executor(modal)
    with pytest.raises(ErroComfy, match="erro na nuvem.*CUDA out of memory"):
        _esperar(ex, modal, ex.enfileirar(dict(WF_LATENTE)))
    # a fila some (endpoint fora): desiste com mensagem, sem ficar preso
    fora = executor_modal.ExecutorModal("https://nuvem.exemplo", CHAVE, pedir=lambda *a, **k: (0, None))
    with pytest.raises(ErroComfy, match="sem conexão"):
        fora.esperar("abc", 600, relogio=iter(range(0, 9999, 5)).__next__, dormir=lambda s: None)
    # passou do prazo (limite do manifesto + folga do arranque): cancela a tarefa na nuvem
    lenta = ModalDeMentira(tmp_path / "d")
    ex = _executor(lenta, folga_arranque_s=100)
    tarefa = ex.enfileirar(dict(WF_LATENTE))
    with pytest.raises(ErroComfy, match="tempo esgotado"):
        ex.esperar(tarefa, 50, relogio=iter(range(0, 9999, 60)).__next__, dormir=lambda s: None)
    assert lenta.cancelados == [f"fc-{tarefa}"]


# ══ 4. O agente com o executor da nuvem ═════════════════════════════
class BotNuvem:
    def __init__(self, pedidos=(), latente=None):
        self.pedidos, self.chamadas, self.latente, self.latentes_guardados = list(pedidos), [], latente, {}

    def proximo(self):
        return (200, self.pedidos.pop(0)) if self.pedidos else (204, None)

    def baixar_base(self, pid):
        return 200, PNG

    def baixar_ref(self, pid, n):
        self.chamadas.append(("ref", pid, n))
        return 200, MP4 if n == 1 and self.pedidos_video else JPG

    pedidos_video = False

    def baixar_latente(self, pid):
        self.chamadas.append(("baixar_latente", pid))
        return (200, self.latente) if self.latente else (404, None)

    def enviar_latente(self, pid, conteudo):
        self.latentes_guardados[pid] = conteudo
        return 200, None

    def progresso(self, pid, valor):
        return 200, {}

    def concluir(self, pid, b64, mime, seed=None, segundos=None, **k):
        self.chamadas.append(("concluir", pid, mime))
        return 200, {"ok": True}

    def falhar(self, pid, erro):
        self.chamadas.append(("falhar", pid, erro))
        return 200, {}


def _cfg(tmp_path, **extra):
    cfg = dict(agente.PADROES, render_token="t", pasta_resultados=str(tmp_path / "res"), pasta_workflows=str(PASTA_WF))
    cfg.update(extra)
    return cfg


CFG_NUVEM = dict(executor="modal", nuvem_url="https://nuvem.exemplo", nuvem_chave=CHAVE)


def test_config_escolhe_o_executor(tmp_path, monkeypatch):
    arq = tmp_path / "config.json"
    arq.write_text(json.dumps({"render_token": "t"}), encoding="utf-8")
    cfg = agente.carregar_config(arq)
    assert cfg["executor"] == "comfy_local" and type(agente.criar_executor(cfg)).__name__ == "Comfy"
    monkeypatch.setenv("SOLO_RENDER_EXECUTOR", "modal")
    with pytest.raises(agente.ErroAgente, match="nuvem_url e nuvem_chave"):
        agente.carregar_config(arq)
    monkeypatch.setenv("SOLO_RENDER_NUVEM_URL", "https://nuvem.exemplo")
    monkeypatch.setenv("SOLO_RENDER_NUVEM_CHAVE", CHAVE)
    monkeypatch.setenv("SOLO_RENDER_SOLO_BOT_URL", "http://solo_bot:8000")
    cfg = agente.carregar_config(arq)
    ex = agente.criar_executor(cfg)
    assert isinstance(ex, executor_modal.ExecutorModal) and cfg["solo_bot_url"] == "http://solo_bot:8000"
    a = agente.Agente(cfg, comfy=ex)
    assert a.na_nuvem and a.bot.destino == "nuvem" and a.bot.definitivo is True
    monkeypatch.setenv("SOLO_RENDER_EXECUTOR", "outro")
    with pytest.raises(agente.ErroAgente, match="executor desconhecido"):
        agente.carregar_config(arq)


def test_agente_do_pc_e_da_nuvem_pedem_filas_diferentes():
    vistos = []

    def espiao(bot):
        bot._pedir = lambda metodo, rota, corpo=None: vistos.append((rota, corpo)) or (204, None)
        return bot
    local = espiao(agente.SoloBot("http://x", "t"))
    nuvem = espiao(agente.SoloBot("http://x", "t", destino="nuvem", definitivo=True))
    local.proximo()
    nuvem.proximo()
    local.falhar(3, "CUDA out of memory")
    nuvem.falhar(4, "a nuvem recusou")
    assert vistos == [("/proximo", {"destino": "local"}), ("/proximo", {"destino": "nuvem"}),
                      ("/3/falhar", {"erro": "CUDA out of memory"}),                       # no PC, tenta de novo
                      ("/4/falhar", {"erro": "a nuvem recusou", "definitivo": True})]      # na nuvem, não gasta outra vez


def test_agente_na_nuvem_gera_entrega_e_manda_o_latente(tmp_path):
    modal = ModalDeMentira(tmp_path)
    ex = _executor(modal)
    bot = BotNuvem([{"id": 7, "workflow": "video_ref_latente", "comando": "animafoto", "positivo": "ela acena",
                     "titulo": "acena", "duracao": 6, "refs": 0, "tentativa": 1}])

    def dormir(_s):
        if modal.fila:
            modal.trabalhar()
    a = agente.Agente(_cfg(tmp_path, **CFG_NUVEM), bot, ex, dormir=dormir)
    assert a.uma_volta() == 0
    wf = modal.comfy.prompts[0]
    assert wf["22"]["inputs"]["string_b"] == "ela acena" and wf["42"]["inputs"]["clip_index"] == 7 and wf["40"]["inputs"]["clip_index"] == 0
    assert wf["7"]["inputs"]["image"] == "solo_render/base_7.png" and wf["20"]["inputs"]["image"] == "solo_render/base_7.png"
    assert modal.comfy.entradas_vistas["input/solo_render/base_7.png"] == PNG          # a foto viajou com o pedido
    assert bot.chamadas[-1] == ("concluir", 7, "video/mp4")
    assert bot.latentes_guardados == {7: LATENTE}                                       # o próximo trecho pode ser no PC
    meta = json.loads(next((tmp_path / "res").rglob("render_7.json")).read_text(encoding="utf-8"))
    assert meta["executor"] == "modal" and meta["nuvem"]["frio"] is True and meta["valores"]["latente"] == 7
    assert next((tmp_path / "res").rglob("render_7.mp4")).read_bytes() == MP4


def test_agente_na_nuvem_sem_credito_falha_com_mensagem_e_nao_some(tmp_path):
    ex = _executor(ModalDeMentira(tmp_path, recusa="workspace spend limit reached"))
    bot = BotNuvem([{"id": 8, "workflow": "modelo", "positivo": "Mulher ruiva", "titulo": "Ruiva", "tentativa": 1}])
    agente.Agente(_cfg(tmp_path, **CFG_NUVEM), bot, ex, dormir=lambda s: None).uma_volta()
    tipo, pid, erro = bot.chamadas[-1]
    assert (tipo, pid) == ("falhar", 8) and "Modal" in erro and "crédito do mês" in erro


# ── O agente da nuvem reiniciado no meio de um pedido (deploy na VPS): a tarefa segue na Modal e é retomada ──
PEDIDO_NUVEM = {"id": 7, "workflow": "video_ref_latente", "comando": "animafoto", "positivo": "ela acena",
                "titulo": "acena", "duracao": 6, "refs": 0, "tentativa": 1}


class BotQueReinicia(BotNuvem):
    """O Solo Bot visto pelo agente, com o que um deploy faz: fica fora do ar, ou já não tem o pedido rodando."""

    def __init__(self, pedidos=()):
        super().__init__(pedidos)
        self.progressos, self.st_progresso, self.st_concluir, self.devolvidos = [], 200, 200, []

    def progresso(self, pid, valor):
        self.progressos.append((pid, valor))
        return self.st_progresso, {}

    def concluir(self, pid, b64, mime, seed=None, segundos=None, **k):
        self.chamadas.append(("concluir", pid, mime, seed))
        return self.st_concluir, ({"ok": True} if self.st_concluir == 200 else None)

    def devolver(self, pid):
        self.devolvidos.append(pid)
        return 200, {"ok": True}


def _agente_nuvem(tmp_path, modal, bot, dormir=None, **cfg):
    """Um agente "recém-subido": executor novo (como um processo novo), a mesma pasta de dados (o volume da VPS)."""
    ex = _executor(modal, manter_ate_liberar=True)

    def trabalhar(_s):
        if modal.fila:
            modal.trabalhar()
    return agente.Agente(_cfg(tmp_path, **CFG_NUVEM, **cfg), bot, ex, dormir=dormir or trabalhar), ex


def _morrer(_s):
    raise KeyboardInterrupt                # o SIGTERM do docker stop chega enquanto o agente espera a GPU


def _tarefas(modal):
    return [k for k in modal.estado if k.startswith("t:")]


def test_agente_da_nuvem_reiniciado_no_meio_retoma_a_mesma_tarefa(tmp_path):
    """Um deploy na VPS recria o contêiner do agente (docker stop = SIGTERM). A geração paga não se perde: a tarefa
    segue na Modal, o pedido fica anotado em disco e o agente novo volta a esperar a MESMA tarefa."""
    modal, bot = ModalDeMentira(tmp_path), BotQueReinicia([dict(PEDIDO_NUVEM)])
    anotacao = tmp_path / "em_andamento.json"
    velho, _ = _agente_nuvem(tmp_path, modal, bot, dormir=_morrer)
    with pytest.raises(KeyboardInterrupt):
        velho.uma_volta()
    assert velho.ao_parar() is False                                   # nada é desfeito
    assert modal.cancelados == [] and len(_tarefas(modal)) == 1 and bot.devolvidos == []
    nota = json.loads(anotacao.read_text(encoding="utf-8"))
    assert nota["pedido"]["id"] == 7 and f"t:{nota['tarefa']}" in modal.estado and isinstance(nota["usados"]["seed"], int)
    # o agente novo: antes de pegar outro pedido, retoma o que já está na nuvem
    bot.pedidos.append({**PEDIDO_NUVEM, "id": 8})
    novo, _ = _agente_nuvem(tmp_path, modal, bot)
    assert novo.uma_volta() == 0
    assert len(modal.comfy.prompts) == 1                               # uma geração só: nada foi enviado de novo
    assert [c for c in bot.chamadas if c[0] == "concluir"] == [("concluir", 7, "video/mp4", nota["usados"]["seed"])]
    assert bot.progressos[0][0] == 7 and len(bot.pedidos) == 1         # avisou o Solo Bot e ainda não pegou o #8
    assert not anotacao.exists() and _tarefas(modal) == []             # entregue: some a anotação e a tarefa da nuvem
    meta = json.loads(next((tmp_path / "res").rglob("render_7.json")).read_text(encoding="utf-8"))
    assert meta["valores"]["seed"] == nota["usados"]["seed"]           # a seed registrada é a que a nuvem usou
    assert next((tmp_path / "res").rglob("render_7.mp4")).read_bytes() == MP4
    assert novo.uma_volta() == 0 and len(modal.comfy.prompts) == 2     # agora sim, o pedido seguinte


def test_agente_da_nuvem_morto_depois_de_a_gpu_terminar_ainda_entrega(tmp_path):
    """O reinício cai entre o fim da geração e a entrega: o resultado continua guardado na nuvem até o Solo Bot receber."""
    modal, bot = ModalDeMentira(tmp_path), BotQueReinicia([dict(PEDIDO_NUVEM)])
    velho, _ = _agente_nuvem(tmp_path, modal, bot)
    bot.concluir = lambda *a, **k: _morrer(0)                          # morre na hora de entregar
    with pytest.raises(KeyboardInterrupt):
        velho.uma_volta()
    assert velho.ao_parar() is False and len(_tarefas(modal)) == 1     # baixou, mas a nuvem ainda guarda
    del bot.concluir
    novo, _ = _agente_nuvem(tmp_path, modal, bot)
    assert novo.uma_volta() == 0
    assert [c[:3] for c in bot.chamadas if c[0] == "concluir"] == [("concluir", 7, "video/mp4")]
    assert len(modal.comfy.prompts) == 1 and _tarefas(modal) == [] and not (tmp_path / "em_andamento.json").exists()


def test_retomada_descarta_o_pedido_que_nao_esta_mais_rodando_e_espera_o_solo_bot_voltar(tmp_path):
    modal, bot = ModalDeMentira(tmp_path), BotQueReinicia([dict(PEDIDO_NUVEM)])
    anotacao = tmp_path / "em_andamento.json"
    velho, _ = _agente_nuvem(tmp_path, modal, bot, dormir=_morrer)
    with pytest.raises(KeyboardInterrupt):
        velho.uma_volta()
    # o Solo Bot reinicia junto no deploy: sem resposta, o agente espera e não mexe em nada
    bot.st_progresso = 0
    novo, _ = _agente_nuvem(tmp_path, modal, bot)
    assert novo.uma_volta() == novo.cfg["espera_solo_bot_fora_s"]
    assert anotacao.exists() and len(_tarefas(modal)) == 1 and modal.cancelados == []
    # o pedido foi cancelado (ou já concluído) enquanto o agente esteve fora: a tarefa sai da nuvem, nada é entregue
    bot.st_progresso = 409
    assert novo.uma_volta() == 0
    assert len(modal.cancelados) == 1 and _tarefas(modal) == [] and not anotacao.exists()
    assert not [c for c in bot.chamadas if c[0] in ("concluir", "falhar")]
    # uma anotação ilegível não prende o agente
    anotacao.write_text("{quebrado", encoding="utf-8")
    assert novo.uma_volta() == novo.cfg["espera_fila_vazia_s"] and not anotacao.exists()


def test_solo_bot_fora_na_hora_da_entrega_nao_perde_o_resultado_da_nuvem(tmp_path):
    """O Solo Bot reiniciando bem na entrega: no agente da nuvem o pedido não vira erro; a entrega é refeita."""
    modal, bot = ModalDeMentira(tmp_path), BotQueReinicia([dict(PEDIDO_NUVEM)])
    a, _ = _agente_nuvem(tmp_path, modal, bot, envio_tentativas=2, envio_espera_s=0)
    bot.st_concluir = 0
    assert a.uma_volta() == 0
    assert len([c for c in bot.chamadas if c[0] == "concluir"]) == 2 and not [c for c in bot.chamadas if c[0] == "falhar"]
    assert (tmp_path / "em_andamento.json").exists() and len(_tarefas(modal)) == 1
    bot.st_concluir = 200                                              # voltou
    assert a.uma_volta() == 0
    assert bot.chamadas[-1][:3] == ("concluir", 7, "video/mp4") and len(modal.comfy.prompts) == 1
    assert not (tmp_path / "em_andamento.json").exists() and _tarefas(modal) == []
    # um erro de verdade do Solo Bot (a mídia recusada) continua virando erro do pedido, sem ficar em laço
    modal2, bot2 = ModalDeMentira(tmp_path / "b"), BotQueReinicia([dict(PEDIDO_NUVEM)])
    b, _ = _agente_nuvem(tmp_path / "b", modal2, bot2, envio_tentativas=2, envio_espera_s=0)
    bot2.st_concluir = 422
    assert b.uma_volta() == 0
    assert bot2.chamadas[-1][0] == "falhar" and not (tmp_path / "b" / "em_andamento.json").exists() and _tarefas(modal2) == []


def test_agente_encerrado_antes_de_ir_para_a_nuvem_devolve_o_pedido_e_o_do_pc_nao_anota(tmp_path):
    modal, bot = ModalDeMentira(tmp_path), BotQueReinicia()
    a, ex = _agente_nuvem(tmp_path, modal, bot)
    assert a.ao_parar() is False and bot.devolvidos == []                 # parado sem pedido: nada a fazer
    a._pedido_atual = 7                                                   # ainda preparando: nada foi para a nuvem
    assert a.ao_parar() is True and bot.devolvidos == [7] and modal.cancelados == []
    bot.devolver = lambda pid: (0, None)                                  # o Solo Bot caiu junto: a reserva vence e ele volta
    assert a.ao_parar() is False
    # no PC o agente não anota nem desfaz nada: o ComfyUI termina o que começou
    local = agente.Agente(_cfg(tmp_path / "pc"), bot, ex)
    local._anotar(dict(PEDIDO_NUVEM), "abc", {"seed": 1}, 120)
    local._pedido_atual = 7
    assert local.ao_parar() is False and not (tmp_path / "pc" / "em_andamento.json").exists()
    vistos = []
    solo = agente.SoloBot("http://x", "t")
    solo._pedir = lambda metodo, rota, corpo=None: vistos.append((metodo, rota)) or (200, {})
    solo.devolver(7)
    assert vistos == [("POST", "/7/devolver")]
    # o executor do agente guarda a tarefa até a entrega; o dos testes avulsos apaga ao baixar, como sempre
    assert agente.criar_executor(_cfg(tmp_path, **CFG_NUVEM)).manter_ate_liberar is True
    assert executor_modal.ExecutorModal("https://nuvem.exemplo", CHAVE).manter_ate_liberar is False

def test_pedido_devolvido_volta_para_a_fila_sem_contar_tentativa(cliente, banco):
    db, conta = banco
    _pronto(db, conta)
    fila_render.pedir(db, conta, "telegram", "fotoedit", "nuvem de óculos")
    pid = _ultimo(db).id
    pego = cliente.post("/api/render/proximo", headers=_h(), json={"destino": "nuvem"}).json()
    assert pego["id"] == pid
    assert cliente.post(f"/api/render/{pid}/devolver", headers={"X-Render-Token": "errado"}).status_code == 403
    assert cliente.post(f"/api/render/{pid}/devolver", headers=_h()).json() == {"ok": True, "status": "pendente"}
    db.expire_all()
    p = db.get(RenderPedido, pid)
    assert (p.status, p.tentativas, p.base_id, p.reservado_ate) == ("pendente", 0, pego["base_id"], None)
    assert cliente.post(f"/api/render/{pid}/devolver", headers=_h()).status_code == 409    # só quem está rodando devolve
    de_novo = cliente.post("/api/render/proximo", headers=_h(), json={"destino": "nuvem"}).json()
    assert (de_novo["id"], de_novo["tentativa"]) == (pid, 1)                                 # pega de novo na hora


PEDIDO_CONTINUA = {"id": 9, "base_id": 7, "workflow": "video_ref_latente", "base_workflow": "video_ref_latente",
                   "base_latente": True, "comando": "estender"}


def test_latente_volta_da_nuvem_para_o_pc(tmp_path):
    """O trecho #7 rodou na nuvem; o #9 roda no PC: o agente busca o latente no Solo Bot e põe na pasta do ComfyUI."""
    saida = tmp_path / "comfy_output"
    bot = BotNuvem(latente=LATENTE)
    wf = Workflow(PASTA_WF / "video_ref_latente")
    a = agente.Agente(_cfg(tmp_path, pasta_saida_comfy=str(saida)), bot, object())
    assert not a.na_nuvem and a._latente_de(7, "video_ref_latente", wf, PEDIDO_CONTINUA) == 7
    assert (saida / "solo_render_latente" / "clip_00007.safetensors").read_bytes() == LATENTE
    assert bot.chamadas == [("baixar_latente", 9)]
    # sem a pasta do ComfyUI no config, ou com a base de outro workflow, o trecho nasce do último quadro (como antes)
    sem_pasta = agente.Agente(_cfg(tmp_path), bot, object())
    assert sem_pasta._latente_de(7, "video_ref_latente", wf, PEDIDO_CONTINUA) == 0
    assert a._latente_de(7, "video_ref_latente", wf, dict(PEDIDO_CONTINUA, base_workflow="video_ref")) == 0
    assert a._latente_de(7, "video_ref_latente", wf, dict(PEDIDO_CONTINUA, base_latente=False)) == 0
    assert agente.Agente(_cfg(tmp_path, pasta_saida_comfy=str(saida)), BotNuvem(), object())._latente_de(
        7, "video_ref_latente", wf, PEDIDO_CONTINUA) == 0                              # o servidor não tem (404)


def test_latente_vai_do_pc_para_a_nuvem(tmp_path):
    """O trecho #7 rodou no PC e o agente mandou o latente; o #9 roda na nuvem e o recebe junto com o pedido."""
    saida = tmp_path / "comfy_output"
    (saida / "solo_render_latente").mkdir(parents=True)
    (saida / "solo_render_latente" / "clip_00007.safetensors").write_bytes(LATENTE)
    wf = Workflow(PASTA_WF / "video_ref_latente")
    bot = BotNuvem()
    local = agente.Agente(_cfg(tmp_path, pasta_saida_comfy=str(saida)), bot, object())
    assert local._enviar_latente(7, wf) is True and bot.latentes_guardados == {7: LATENTE}
    assert agente.Agente(_cfg(tmp_path, pasta_saida_comfy=str(saida), latente_enviar=False), bot, object())._enviar_latente(7, wf) is False
    modal = ModalDeMentira(tmp_path)
    ex = _executor(modal)
    nuvem = agente.Agente(_cfg(tmp_path, **CFG_NUVEM), BotNuvem(latente=LATENTE), ex)
    assert nuvem._latente_de(7, "video_ref_latente", wf, PEDIDO_CONTINUA) == 7
    ex.enfileirar({"40": {"class_type": "MiniMaxH3MotionContextLoadLatent", "inputs": {"clip_index": 7}}})
    assert modal.fila[0][2] == {"output/solo_render_latente/clip_00007.safetensors": LATENTE}


# ══ 5. Destino no Solo Bot: banco, fila, comandos ═══════════════════
@pytest.fixture()
def banco(monkeypatch, tmp_path):
    """O banco limpo com a conta do Arquiteto. Nos testes que usam a API, peça `cliente` ANTES (ele recria as tabelas)."""
    database.Base.metadata.drop_all(bind=database.engine)
    database.Base.metadata.create_all(bind=database.engine)
    monkeypatch.setattr(config, "RENDER_TOKEN", TOKEN)
    monkeypatch.setattr(config, "RENDER_DIR", str(tmp_path / "render"))
    monkeypatch.setattr(config, "RENDER_TENTATIVAS", 3)
    from nucleo import grok
    monkeypatch.setattr(grok, "gerar", lambda *a, **k: None)
    db = SessionLocal()
    conta = Conta(nome="Arquiteto", usuario=f"u{datetime.utcnow().timestamp()}", senha_hash="x", admin=True, render_auto=True)
    db.add(conta)
    db.commit()
    db.add(CanalVinculo(conta_id=conta.id, canal="telegram", origem=f"telegram-{conta.id}-0"))
    db.commit()
    yield db, conta
    db.close()


def _pronto(db, conta, tipo="imagem", conteudo=JPG, **k):
    """Um resultado pronto no servidor: a foto base, ou o vídeo base."""
    p = RenderPedido(conta_id=conta.id, workflow=k.pop("workflow", "modelo"), comando=k.pop("comando", "modelo"), tipo=tipo,
                     prompt_solo_id="", usuario_solo_id="", positivo="x", titulo="base", status="pronto", **k)
    db.add(p)
    db.flush()
    fila_render._guardar(p, conteudo, "video/mp4" if tipo == "video" else "image/jpeg")
    if tipo == "video":
        conta.render_video_id = p.id
    else:
        conta.render_base_id = p.id
    db.commit()
    return p


def _h():
    return {"X-Render-Token": TOKEN}


def _ultimo(db):
    return db.query(RenderPedido).order_by(RenderPedido.id.desc()).first()


def test_destino_padrao_da_conta_e_modificador_do_comando(banco):
    db, conta = banco
    _pronto(db, conta)
    assert fila_render.separar_destino("nuvem 8s ela dança") == ("nuvem", "8s ela dança")
    assert fila_render.separar_destino("Na nuvem: ela dança") == ("nuvem", "ela dança")
    assert fila_render.separar_destino("nuvens passando no céu") == (None, "nuvens passando no céu")
    r = fila_render.pedir(db, conta, "telegram", "animafoto", "ela acena")
    assert _ultimo(db).destino == "local" and "☁️" not in r and "ComfyUI terminar" in r
    r = fila_render.pedir(db, conta, "telegram", "animafoto", "nuvem 8s ela dança")
    p = _ultimo(db)
    assert (p.destino, p.duracao, p.positivo) == ("nuvem", 8, "ela dança")
    # as duas animações partem da mesma foto e uma não depende da outra: o PC e a nuvem geram ao mesmo tempo, sem aviso de espera
    assert r.startswith("☁️") and "GPU da nuvem terminar" in r and "⏳" not in r
    assert "nuvem" in fila_render.comando_destino(db, conta, "") and conta.render_destino is None
    assert "nuvem*" in fila_render.comando_destino(db, conta, "nuvem") and conta.render_destino == "nuvem"
    fila_render.pedir(db, conta, "telegram", "fotoedit", "de óculos")
    assert _ultimo(db).destino == "nuvem"                                 # sem modificador, vale o padrão da conta
    fila_render.pedir(db, conta, "telegram", "fotoedit", "local de chapéu")
    assert (_ultimo(db).destino, _ultimo(db).positivo) == ("local", "de chapéu")
    assert "local*" in fila_render.comando_destino(db, conta, "PC") and conta.render_destino == "local"
    assert "Use `/destino local`" in fila_render.comando_destino(db, conta, "lua")
    comum = Conta(nome="Comum", usuario="comum", senha_hash="x")
    assert "🔒" in fila_render.comando_destino(db, comum, "nuvem")
    assert "nuvem" in roteador.atender_texto(db, "telegram", f"telegram-{conta.id}-0", "/destino nuvem").mensagens[0]["texto"]


def test_cada_agente_so_pega_os_pedidos_do_seu_destino(cliente, banco):
    db, conta = banco
    local = RenderPedido(conta_id=conta.id, workflow="modelo", comando="modelo", prompt_solo_id="p1", usuario_solo_id="7", positivo="a")
    nuvem = RenderPedido(conta_id=conta.id, workflow="modelo", comando="modelo", prompt_solo_id="p2", usuario_solo_id="7",
                         positivo="b", destino="nuvem")
    antigo = RenderPedido(conta_id=conta.id, workflow="modelo", comando="modelo", prompt_solo_id="p3", usuario_solo_id="7", positivo="c")
    db.add_all([local, nuvem, antigo])
    db.commit()
    db.execute(RenderPedido.__table__.update().where(RenderPedido.id == antigo.id).values(destino=None))   # pedido de antes da migração
    db.commit()
    r = cliente.post("/api/render/proximo", headers=_h(), json={"destino": "nuvem"}).json()
    assert (r["id"], r["destino"]) == (nuvem.id, "nuvem")
    assert cliente.post("/api/render/proximo", headers=_h(), json={"destino": "nuvem"}).status_code == 204
    assert cliente.post("/api/render/proximo", headers=_h(), json={}).json()["id"] == local.id       # o agente antigo do PC
    assert cliente.post("/api/render/proximo", headers=_h()).json()["id"] == antigo.id               # sem corpo; destino vazio = local
    assert cliente.post("/api/render/proximo", headers=_h(), json={"destino": "marte"}).status_code == 204


def test_corrente_que_mistura_destinos_nao_se_parte(banco):
    db, conta = banco
    _pronto(db, conta)
    _pronto(db, conta, tipo="video", conteudo=MP4, workflow="video_ref", comando="animafoto", duracao=6, video_total=6)
    fila_render.pedir(db, conta, "telegram", "estender", "!ela vira")
    do_pc = _ultimo(db)
    fila_render.pedir(db, conta, "telegram", "estender", "nuvem !ela senta")
    da_nuvem = _ultimo(db)
    assert (do_pc.destino, da_nuvem.destino) == ("local", "nuvem")
    assert fila_render.reservar(db, "nuvem") is None            # a base dele é o resultado do pedido do PC: espera
    assert fila_render.reservar(db, "local").id == do_pc.id
    assert fila_render.reservar(db, "nuvem") is None            # ainda rodando no PC
    fila_render.concluir(db, do_pc.id, base64.b64encode(MP4).decode(), "video/mp4")
    pego = fila_render.reservar(db, "nuvem")
    assert pego.id == da_nuvem.id and pego.base_id == do_pc.id  # continua do vídeo que o PC acabou de fazer


def test_pc_e_nuvem_geram_ao_mesmo_tempo_quando_um_nao_depende_do_outro(cliente, banco):
    """O PC e a nuvem não disputam a fila: um pedido só espera o outro executor quando parte do resultado dele."""
    db, conta = banco
    foto = _pronto(db, conta)
    video = _pronto(db, conta, tipo="video", conteudo=MP4, workflow="video_ref", comando="animafoto", duracao=6, video_total=6)
    # uma dancinha avulsa na nuvem (não vira o vídeo base) e um Continuar no PC: os dois rodam juntos
    danca = RenderPedido(conta_id=conta.id, workflow="danca2", comando="danca2", tipo="video", prompt_solo_id="", usuario_solo_id="",
                         positivo="x", titulo="dancinha", base_id=foto.id, seguinte=fila_render.AVULSO, destino="nuvem")
    db.add(danca)
    db.commit()
    r = fila_render.pedir(db, conta, "telegram", "estender", "local !ela levanta")
    continuar = _ultimo(db)
    assert "⏳" not in r and fila_render.espera_por(db, continuar) is None
    assert fila_render.reservar(db, "nuvem").id == danca.id
    pego = fila_render.reservar(db, "local")                    # com a nuvem ocupada, o PC já pega o dele
    assert pego.id == continuar.id and pego.base_id == video.id
    # uma edição de foto na nuvem enquanto o PC faz o vídeo: também não se esperam (um mexe na foto, o outro no vídeo)
    r = fila_render.pedir(db, conta, "telegram", "fotoedit", "nuvem de óculos")
    edicao = _ultimo(db)
    assert "⏳" not in r and fila_render.espera_por(db, edicao) is None
    # uma animação no PC DEPOIS dessa edição parte da foto que a nuvem ainda está fazendo: aí espera, e diz de quem
    r = fila_render.pedir(db, conta, "telegram", "animafoto", "local !ela acena")
    animar = _ultimo(db)
    assert fila_render.espera_por(db, animar) == edicao.id
    assert f"`#{edicao.id}`" in r and "fila da nuvem" in r and "espera aquele terminar" in r
    # e outro trecho do MESMO vídeo, pedido na nuvem, espera o trecho do PC (senão os dois partiriam do mesmo ponto)
    r = fila_render.pedir(db, conta, "telegram", "estender", "nuvem !ela senta")
    outro = _ultimo(db)
    assert fila_render.espera_por(db, outro) == continuar.id
    assert f"`#{continuar.id}`" in r and "fila do PC" in r and f"/render nuvem {continuar.id}" in r
    # a tela recebe de quem cada um espera (o campo `espera` de cada item da fila)
    from routers import bella_estudio
    assert bella_estudio._na_fila(db, conta, outro)["espera"] == continuar.id
    assert bella_estudio._na_fila(db, conta, edicao)["espera"] is None
    # o corte pedido num espaço do editor é rascunho solto: a 1ª etapa dele não segura os trechos do vídeo base
    fila_render.concluir(db, continuar.id, base64.b64encode(MP4).decode(), "video/mp4")
    solto = RenderPedido(conta_id=conta.id, workflow="corte_quadro", comando="quadro_corte", tipo="imagem", prompt_solo_id="",
                         usuario_solo_id="", positivo="<qma> x", titulo="corte", canal=fila_render.RASCUNHO, destino="local",
                         seguinte=json.dumps({"positivo": "x", "duracao": 6, "trecho": True}))
    db.add(solto)
    db.commit()
    fila_render.pedir(db, conta, "telegram", "estender", "nuvem !ela anda")
    novo = _ultimo(db)
    assert fila_render.espera_por(db, novo) == animar.id       # quem segura é a animação do PC (um vídeo novo), não o corte solto
    animar.status = "cancelado"
    db.commit()
    assert fila_render.espera_por(db, novo) is None
    assert not fila_render._troca_a_base(solto, True) and not fila_render._troca_a_base(danca, True)
    assert fila_render._troca_a_base(edicao, False) and not fila_render._troca_a_base(edicao, True)


def test_falha_na_nuvem_nao_perde_o_pedido_e_oferece_o_pc(cliente, banco, caixa):
    db, conta = banco
    _pronto(db, conta)
    fila_render.pedir(db, conta, "telegram", "fotoedit", "nuvem de óculos")
    pid = _ultimo(db).id
    assert cliente.post("/api/render/proximo", headers=_h(), json={"destino": "nuvem"}).json()["id"] == pid
    erro = "a nuvem (Modal) recusou o pedido (HTTP 503): spend limit. Se o crédito do mês da Modal acabou..."
    r = cliente.post(f"/api/render/{pid}/falhar", headers=_h(), json={"erro": erro, "definitivo": True}).json()
    assert (r["status"], r["tentativas"]) == ("erro", 1)                   # uma tentativa só: cada uma gasta crédito
    aviso = [e[2] for e in caixa if e[0] == "telegram"][-1]
    assert "na nuvem" in aviso and "spend limit" in aviso and f"/render local {pid}" in aviso
    db.expire_all()
    fila = fila_render.comando(db, conta, "")
    assert "☁️" in fila and "Destino padrão: 🖥️ local" in fila
    assert "voltou para a fila" in fila_render.comando(db, conta, f"local {pid}")
    p = db.get(RenderPedido, pid)
    assert (p.destino, p.status, p.tentativas, p.erro) == ("local", "pendente", 0, None)
    assert cliente.post("/api/render/proximo", headers=_h(), json={}).json()["id"] == pid      # agora quem pega é o PC
    db.expire_all()
    assert "rodando agora" in fila_render.comando(db, conta, f"nuvem {pid}")
    assert "Diga qual" in fila_render.comando(db, conta, "nuvem")
    assert "Não achei" in fila_render.comando(db, conta, "nuvem 9999")
    # no PC a falha continua voltando para a fila (até RENDER_TENTATIVAS)
    assert cliente.post(f"/api/render/{pid}/falhar", headers=_h(), json={"erro": "CUDA out of memory"}).json()["status"] == "pendente"
    db.expire_all()
    assert "mudou" in fila_render.comando(db, conta, f"nuvem {pid}") and db.get(RenderPedido, pid).destino == "nuvem"


def test_latente_guardado_no_servidor_serve_ao_outro_executor(cliente, banco, monkeypatch):
    db, conta = banco
    monkeypatch.setitem(fila_render.EDICOES, "animafoto", ("video_ref_latente", "video"))
    monkeypatch.setitem(fila_render.EDICOES, "estender", ("video_ref_latente", "video"))
    _pronto(db, conta)
    fila_render.pedir(db, conta, "telegram", "animafoto", "nuvem !ela acena")
    a = cliente.post("/api/render/proximo", headers=_h(), json={"destino": "nuvem"}).json()
    assert a["base_workflow"] == "modelo" and a["base_latente"] is False
    assert cliente.get(f"/api/render/{a['id']}/latente", headers=_h()).status_code == 404
    assert cliente.post(f"/api/render/{a['id']}/latente", headers={"X-Render-Token": "errado"}, content=LATENTE).status_code == 403
    assert cliente.post(f"/api/render/{a['id']}/latente", headers=_h(), content=b"").status_code == 422
    assert cliente.post(f"/api/render/{a['id']}/latente", headers=_h(), content=LATENTE).json() == {"ok": True, "bytes": len(LATENTE)}
    assert cliente.post(f"/api/render/{a['id']}/concluir", headers=_h(),
                        json={"base64": base64.b64encode(MP4).decode(), "mime": "video/mp4"}).status_code == 200
    assert cliente.post(f"/api/render/{a['id']}/latente", headers=_h(), content=LATENTE).status_code == 409   # já terminou
    fila_render.pedir(db, conta, "telegram", "estender", "local !ela vira")
    b = cliente.post("/api/render/proximo", headers=_h(), json={"destino": "local"}).json()
    assert (b["base_id"], b["base_workflow"], b["base_latente"]) == (a["id"], "video_ref_latente", True)
    assert cliente.get(f"/api/render/{b['id']}/latente", headers=_h()).content == LATENTE     # o PC continua do latente da nuvem
    # o latente sai junto com o vídeo dele quando a conta passa do que guarda
    monkeypatch.setattr(config, "RENDER_GUARDAR", 2)
    cliente.post(f"/api/render/{b['id']}/concluir", headers=_h(), json={"base64": base64.b64encode(MP4).decode(), "mime": "video/mp4"})
    for _ in range(3):
        _pronto(db, conta, tipo="video", conteudo=MP4, workflow="video_ref", comando="animafoto")
    fila_render.limpar_arquivos(db, conta.id)
    assert not (Path(config.RENDER_DIR) / str(conta.id) / f"{a['id']}.latente").exists()


def test_migracao_cria_as_colunas_de_destino(tmp_path, monkeypatch):
    """Um banco de antes desta tarefa (sem as colunas) ganha `destino` e `render_destino` ao subir, e só uma vez."""
    from sqlalchemy import create_engine, inspect, text
    motor = create_engine(f"sqlite:///{tmp_path / 'antigo.db'}")
    database.Base.metadata.create_all(bind=motor)
    with motor.begin() as con:
        con.execute(text("ALTER TABLE render_pedidos DROP COLUMN destino"))
        con.execute(text("ALTER TABLE contas DROP COLUMN render_destino"))
    assert "destino" not in {c["name"] for c in inspect(motor).get_columns("render_pedidos")}
    monkeypatch.setattr(database, "engine", motor)
    database._migrar()
    database._migrar()                                           # idempotente
    assert "destino" in {c["name"] for c in inspect(motor).get_columns("render_pedidos")}
    assert "render_destino" in {c["name"] for c in inspect(motor).get_columns("contas")}
    motor.dispose()


def test_camarim_pode_escolher_o_destino_no_criar(banco):
    db, conta = banco
    _, p = fila_render.livre_criar(db, conta, "!mulher ruiva na praia", destino="nuvem")
    assert p.destino == "nuvem"
    _, p = fila_render.livre_criar(db, conta, "!mulher loira na praia")
    assert p.destino == "local"
    conta.render_destino = "nuvem"
    db.commit()
    _, p = fila_render.livre_criar(db, conta, "!mulher morena na praia", destino="marte")
    assert p.destino == "nuvem"                                  # valor desconhecido: o padrão da conta


# ══ 6. A dancinha ═══════════════════════════════════════════════════
def test_workflow_danca_sem_saidas_de_depuracao_e_com_video_de_entrada():
    wf = Workflow(PASTA_WF / "danca")
    assert wf.referencias() == ["video_entrada"] and wf.precisa_de_base() and wf.tipo_saida == "video"
    assert not {"376", "377", "380"} & set(wf.api)                # as prévias de pose, máscara e rosto saíram
    combinar = [n for n, d in wf.api.items() if d["class_type"] == "VHS_VideoCombine"]
    assert combinar == ["326"] and wf.api["326"]["inputs"]["save_output"] is True
    pronto, usados = wf.montar({"imagem": "solo_render/base_9.png", "video_entrada": "solo_render/ref1_9.mp4"})
    assert pronto["391"]["inputs"]["image"] == "solo_render/base_9.png"
    assert pronto["392"]["inputs"]["video"] == "solo_render/ref1_9.mp4"
    assert pronto["341"]["inputs"]["Number"] == 15 and usados["duracao"] == 15     # os parâmetros do original
    assert pronto["335"]["inputs"]["steps"] == 3 and pronto["365"]["inputs"]["attention_mode"] == "sageattn"
    assert isinstance(pronto["335"]["inputs"]["seed"], int)
    assert wf.montar({"imagem": "a", "video_entrada": "b", "duracao": 5, "seed": "42"})[0]["341"]["inputs"]["Number"] == 5
    with pytest.raises(ErroComfy, match="obrigatório"):
        wf.montar({"imagem": "solo_render/base_9.png"})


def test_workflow_danca_nuvem_e_a_danca_sem_a_economia_de_memoria():
    """A variante para os 96 GB da nuvem só pode diferir da danca no que poupa memória (RENDER.md, "Nuvem (Modal)")."""
    pc, nuvem = Workflow(PASTA_WF / "danca"), Workflow(PASTA_WF / "danca_nuvem")
    assert nuvem.manifesto["campos"] == pc.manifesto["campos"] and nuvem.manifesto["saida"] == pc.manifesto["saida"]
    assert nuvem.manifesto["acertar_cor"] is False and nuvem.referencias() == ["video_entrada"]
    fora = set(pc.api) - set(nuvem.api)
    assert fora == {"350", "387", "338", "339", "352", "353", "366"} and not set(nuvem.api) - set(pc.api)
    assert {pc.api[n]["class_type"] for n in fora} == {"WanVideoBlockSwap", "WanVideoSetBlockSwap",
                                                      "LayerUtility: PurgeVRAM", "LayerUtility: PurgeVRAM V2"}
    mudou = {(n, e): v for n, d in nuvem.api.items() for e, v in d["inputs"].items() if pc.api[n]["inputs"][e] != v}
    assert mudou == {("335", "model"): ["351", 0], ("367", "mask"): ["390", 0], ("365", "load_device"): "main_device",
                     ("335", "force_offload"): False, ("320", "force_offload"): False,
                     ("316", "use_cpu_cache"): False, ("390", "auto_unload_model"): False}
    for no, dados in nuvem.api.items():                         # nenhuma ligação aponta para um nó que saiu
        assert set(dados["inputs"]) == set(pc.api[no]["inputs"]) and dados["class_type"] == pc.api[no]["class_type"]
        assert not [v for v in dados["inputs"].values() if isinstance(v, list) and v and v[0] in fora]
    pronto, _ = nuvem.montar({"imagem": "a", "video_entrada": "b", "duracao": 5, "seed": "42"})
    assert (pronto["335"]["inputs"]["seed"], pronto["341"]["inputs"]["Number"]) == (42, 5)


class ComfyDanca:
    def __init__(self):
        self.enviados, self.enfileirados = {}, []

    def no_ar(self):
        return True

    def enviar_imagem(self, conteudo, nome):
        self.enviados[nome] = conteudo
        return f"solo_render/{nome}"

    def enfileirar(self, wf):
        self.enfileirados.append(wf)
        return "p1"

    def esperar(self, prompt_id, limite, ao_progredir=None, relogio=None, dormir=None):
        self.limite = limite
        return {"outputs": {"326": {"gifs": [{"filename": "jiebujie_00001-audio.mp4", "subfolder": "", "type": "output"}]}}}

    def baixar(self, item):
        return MP4

    def interromper(self):
        pass


def test_agente_manda_o_video_de_referencia_da_danca(tmp_path, monkeypatch):
    def nao_acerta(*a, **k):
        raise AssertionError("a dancinha não começa na foto: não se acerta a cor por ela")
    monkeypatch.setattr(agente.Agente, "_acertar_cor", staticmethod(nao_acerta))
    pedido = {"id": 9, "workflow": "danca", "comando": "danca", "positivo": "", "titulo": "dancinha", "duracao": 8,
              "refs": 1, "tentativa": 1}
    bot, comfy = BotNuvem([dict(pedido)]), ComfyDanca()
    bot.pedidos_video = True
    agente.Agente(_cfg(tmp_path), bot, comfy, dormir=lambda s: None).uma_volta()
    assert comfy.enviados == {"base_9.png": PNG, "ref1_9.mp4": MP4}
    wf = comfy.enfileirados[0]
    assert wf["391"]["inputs"]["image"] == "solo_render/base_9.png" and wf["392"]["inputs"]["video"] == "solo_render/ref1_9.mp4"
    assert wf["341"]["inputs"]["Number"] == 8 and comfy.limite == 5400
    assert bot.chamadas[-1] == ("concluir", 9, "video/mp4")
    sem_video = BotNuvem([dict(pedido, refs=0)])
    agente.Agente(_cfg(tmp_path), sem_video, ComfyDanca(), dormir=lambda s: None).uma_volta()
    assert sem_video.chamadas[-1][0] == "falhar" and "vídeo de referência" in sem_video.chamadas[-1][2]


def test_comando_danca_no_bot(cliente, banco):
    db, conta = banco
    origem = f"telegram-{conta.id}-0"
    assert "legenda `/danca`" in roteador.atender_texto(db, "telegram", origem, "/danca").mensagens[0]["texto"]
    sem_foto = roteador.atender_video(db, "telegram", origem, MP4, "video/mp4", legenda="/danca")
    assert "Não há foto da modelo" in sem_foto.mensagens[0]["texto"]
    foto = _pronto(db, conta)
    assert ".mp4" in fila_render.dancar(db, conta, "telegram", JPG, "image/jpeg")
    r = roteador.atender_video(db, "telegram", origem, MP4, "video/mp4", legenda="/danca nuvem 8s").mensagens[0]["texto"]
    p = _ultimo(db)
    assert r.startswith("☁️ 💃 Dancinha") and "GPU da nuvem" in r
    assert (p.workflow, p.comando, p.tipo, p.destino, p.duracao) == ("danca_nuvem", "danca", "video", "nuvem", 8)
    pego = cliente.post("/api/render/proximo", headers=_h(), json={"destino": "nuvem"}).json()
    assert (pego["id"], pego["workflow"], pego["refs"], pego["base_id"]) == (p.id, "danca_nuvem", 1, foto.id)
    ref = cliente.get(f"/api/render/{p.id}/ref/1", headers=_h())
    assert ref.headers["content-type"] == "video/mp4" and ref.content == MP4            # o vídeo de referência
    assert cliente.get(f"/api/render/{p.id}/base", headers=_h()).content == JPG         # a foto da modelo
    assert cliente.post(f"/api/render/{p.id}/concluir", headers=_h(),
                        json={"base64": base64.b64encode(MP4).decode(), "mime": "video/mp4"}).status_code == 200
    db.expire_all()
    assert db.get(Conta, conta.id).render_video_id == p.id                              # vira o vídeo base
    r = roteador.atender_video(db, "telegram", origem, MP4, "video/mp4", legenda="/dança").mensagens[0]["texto"]
    local = _ultimo(db)
    assert r.startswith("💃 Dancinha") and (local.destino, local.workflow) == ("local", "danca")
    # a variante dos 96 GB acompanha o destino, na ida e na volta: no PC ela não cabe na memória
    assert "na GPU da nuvem" in fila_render.mudar_destino(db, conta, "nuvem", str(local.id))
    db.refresh(local)
    assert (local.destino, local.workflow) == ("nuvem", "danca_nuvem")
    assert "no ComfyUI do PC" in fila_render.mudar_destino(db, conta, "local", str(local.id))
    db.refresh(local)
    assert (local.destino, local.workflow) == ("local", "danca")
    assert fila_render.workflow_do_destino("video_ref", "nuvem") == "video_ref"         # os outros não mudam
    assert set(fila_render.WORKFLOW_NA_NUVEM.values()) <= {p.parent.name for p in PASTA_WF.glob("*/manifesto.json")}
    assert "`/danca`" in roteador.atender_video(db, "telegram", origem, MP4, "video/mp4", legenda="").mensagens[0]["texto"]


def test_ajuda_mostra_os_comandos_novos_e_cabe_no_telegram(banco):
    db, conta = banco
    mensagens = [m["texto"] for m in roteador._ajuda_hub(db, conta).mensagens]
    ajuda = "\n".join(mensagens)
    for trecho in ("/destino local|nuvem", "/danca", "`local N`", "/continuar", "/corte"):
        assert trecho in ajuda, trecho
    assert all(len(m) < 4096 for m in mensagens)
    comum = Conta(nome="Comum", usuario="c2", senha_hash="x")
    assert "/destino" not in "\n".join(m["texto"] for m in roteador._ajuda_hub(db, comum).mensagens)


# ══ 7. Inventário e sincronização dos modelos ═══════════════════════
def test_inventario_le_os_modelos_dos_workflows(tmp_path):
    lido = inventariar.ler_workflow(PASTA_WF / "danca" / "workflow_api.json")
    assert {"Wan2.2-Animate-14B-Q5_K_M.gguf", "SeC-4B-fp16.safetensors", "vitpose_h_wholebody_model.onnx"} <= lido["arquivos"]
    assert "OnnxDetectionModelLoader" in lido["classes"]
    tela = tmp_path / "tela.json"
    tela.write_text(json.dumps({"nodes": [
        {"type": "UNETLoader", "mode": 0, "widgets_values": ["solo\\modelo.safetensors", "default"]},
        {"type": "LoraLoader", "mode": 4, "widgets_values": ["desligado.safetensors"]},
        {"type": "Note", "mode": 0, "widgets_values": ["baixe em https://x/y.safetensors"]}]}), encoding="utf-8")
    assert inventariar.ler_workflow(tela) == {"classes": {"UNETLoader"}, "arquivos": {"solo/modelo.safetensors"}}
    assert inventariar.achar("solo/modelo.safetensors", {"diffusion_models/solo/modelo.safetensors": ("diffusion_models/solo/modelo.safetensors", 5)}) == [
        "diffusion_models/solo/modelo.safetensors"]
    travas = inventariar.constraints({"torch": "2.14.1+cu130", "numpy": "2.5.4", "triton-windows": "3.9", "win32_setctime": "1.2"})
    assert "torch==2.14.1\n" in travas and "numpy==2.5.4" in travas and "triton" not in travas and "win32" not in travas


def test_inventario_do_repositorio_cobre_todos_os_workflows():
    inv = json.loads((RAIZ / "tools" / "solo_render" / "nuvem" / "inventario.json").read_text(encoding="utf-8"))
    pastas = {p.parent.name for p in PASTA_WF.glob("*/workflow_api.json")}
    assert pastas == set(inv["workflows"]) and inv["faltando"] == {}      # workflow novo: rode o inventariar.py
    assert abs(sum(m["bytes"] for m in inv["modelos"]) - inv["total_bytes"]) == 0
    assert "detection/vitpose_h_wholebody_data.bin" in {m["caminho"] for m in inv["modelos"]}   # o que o nó carrega sozinho


class VolumeDeMentira:
    def __init__(self, arquivos):
        self.arquivos, self.enviados = dict(arquivos), []

    def listdir(self, caminho, recursive=False):
        return [type("E", (), {"path": p, "size": t})() for p, t in self.arquivos.items()]

    def batch_upload(self, force=False):
        volume = self

        class Lote:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def put_file(self, local, remoto):
                volume.enviados.append(remoto)
                volume.arquivos[remoto.lstrip("/")] = Path(local).stat().st_size
        return Lote()


def test_sincronizar_so_envia_o_que_falta_e_pode_repetir(tmp_path):
    modelos = tmp_path / "models"
    for rel, n in (("loras/a.safetensors", 10), ("vae/b.safetensors", 20), ("unet/c.safetensors", 30)):
        (modelos / rel).parent.mkdir(parents=True, exist_ok=True)
        (modelos / rel).write_bytes(b"0" * n)
    inv = {"modelos": [{"caminho": "loras/a.safetensors", "bytes": 10, "usado_por": ["video_ref"]},
                       {"caminho": "vae/b.safetensors", "bytes": 20, "usado_por": ["video_ref", "danca"]},
                       {"caminho": "unet/c.safetensors", "bytes": 30, "usado_por": ["danca"]}]}
    volume = VolumeDeMentira({"loras/a.safetensors": 10, "vae/b.safetensors": 7})         # um igual, um pela metade
    falas = []
    r = sincronizar_modelos.sincronizar(inv, volume, modelos, enviar=False, dizer=falas.append)
    assert (r["faltavam"], r["bytes_faltando"], r["bytes_enviados"]) == (2, 50, 0) and volume.enviados == []   # sem --enviar, só mostra
    assert any("tamanho diferente" in f for f in falas)
    r = sincronizar_modelos.sincronizar(inv, volume, modelos, workflows=["video_ref"], enviar=True, dizer=falas.append)
    assert volume.enviados == ["/vae/b.safetensors"] and r["bytes_enviados"] == 20        # só o grupo pedido
    r = sincronizar_modelos.sincronizar(inv, volume, modelos, enviar=True, dizer=falas.append)
    assert volume.enviados == ["/vae/b.safetensors", "/unet/c.safetensors"]
    r = sincronizar_modelos.sincronizar(inv, volume, modelos, enviar=True, dizer=falas.append)
    assert (r["faltavam"], r["prontos"]) == (0, 3) and len(volume.enviados) == 2          # de novo: nada duplica
