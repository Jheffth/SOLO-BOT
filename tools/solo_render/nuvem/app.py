# -*- coding: utf-8 -*-
"""Solo Render na nuvem (Modal): o mesmo ComfyUI do PC numa GPU RTX PRO 6000, com fila por HTTP.

    modal deploy tools/solo_render/nuvem/app.py          (publica; rode com o Python do venv-nuvem)
    modal run tools/solo_render/nuvem/app.py::diagnostico (confere a imagem: SageAttention, nós, GPU)
    modal run tools/solo_render/nuvem/app.py::baixar_do_hf --repo dono/repo --arquivo x.safetensors --pasta loras

A imagem é montada a partir do inventario.json (inventariar.py): ComfyUI e cada nó personalizado no MESMO commit do
PC, e os pacotes nas mesmas versões (constraints.txt). Os modelos ficam no volume `solo-render-modelos`
(sincronizar_modelos.py), montado em /models, que é a pasta models/ do ComfyUI por um link.

Nada aqui conhece um workflow: `Executor.executar` recebe o JSON de API pronto e os arquivos de entrada (rodador.py).
Segredos: Secret `solo-render-nuvem` (SOLO_RENDER_NUVEM_CHAVE, a chave do endpoint) e `solo-render-hf` (HF_TOKEN).
Plano, custos e o que fazer quando o crédito acaba: RENDER.md, seção "Nuvem (Modal)".
"""
import json
import os
import subprocess
import threading
import time
from pathlib import Path

import modal

AQUI = Path(__file__).resolve().parent
APP = "solo-render-nuvem"
GPU = "RTX-PRO-6000"
# Onde a GPU liga: None = a Modal escolhe onde houver vaga (o arranque mais rápido e sem acréscimo de preço). Decisão do
# Arquiteto em 02/12/2026. Fixar região custa 1,15x a 1,75x; no teste desse dia a RTX PRO 6000 subiu em "jp" e "au".
REGIAO = None
COMFY = "/opt/ComfyUI"
PASTA_SAIDAS = "/saidas"
DICIONARIO = "solo-render-tarefas"
# O que o PyTorch compilou (torch.compile do VAE da Versão HD) atravessa os contêineres: a pasta local é guardada num
# arquivo só no volume `solo-render-compilacao` (cache_compilacao.py). Sem isso, cada GPU fria compilava de novo (~4 min).
PASTA_COMPILACAO = "/compilacao"
CACHE_LOCAL = "/opt/solo/compilacao"
ARQUIVO_DO_CACHE = PASTA_COMPILACAO + "/cache.tar"
# A GPU desliga depois de 1 min sem pedido (era 2 min até 03/12/2026). Pedidos em fila chegam antes disso; no uso pelo
# Camarim, em que se vê o vídeo antes do próximo, o intervalo passa de 2 min e a espera era paga à toa (RENDER.md,
# "Propostas de economia").
ESPERA_FECHAR_S = 60
LIMITE_PEDIDO_S = 4 * 3600                 # um vídeo longo cabe com folga
# Nós do PC que não vão para a nuvem: o Manager fala com a internet ao subir e pode trocar pacotes sozinho.
FORA_DA_NUVEM = {"ComfyUI-Manager"}
COMFY_COMMIT_PADRAO = "a277b5bf213e8a44fa34817b7770b54f86ef4cea"
PIP = "python -m pip install --no-cache-dir"
# O debian_slim da Modal é o Debian 13: o repositório da NVIDIA para o Debian 12 é recusado (assinatura). No do
# Debian 13 o CUDA começa na 13.1; serve para compilar contra o PyTorch cu130 (mesma série 13 do libcudart).
CUDA_REPO = "https://developer.download.nvidia.com/compute/cuda/repos/debian13/x86_64/cuda-keyring_1.1-1_all.deb"
CUDA_PACOTES = ("cuda-minimal-build-13-1", "cuda-nvcc-13-1 cuda-cudart-dev-13-1")
SAGE_REPO = "https://github.com/woct0rdho/SageAttention"
SAGE_TAG = "v2.2.0-windows.post6"          # o wheel do PC é sageattention 2.2.0 ...post6 deste fork


def _inventario() -> dict:
    """Só existe no PC (na hora do deploy). Dentro do contêiner a imagem já está pronta e isto volta vazio."""
    arq = AQUI / "inventario.json"
    if modal.is_local() and arq.exists():
        return json.loads(arq.read_text(encoding="utf-8"))
    return {}


INV = _inventario()


def _versao(pacote: str, padrao: str) -> str:
    return str((INV.get("pacotes") or {}).get(pacote) or padrao).split("+")[0]


def _imagem_comfy() -> modal.Image:
    comfy = INV.get("comfyui") or {}
    url = comfy.get("url") or "https://github.com/Comfy-Org/ComfyUI"
    commit = comfy.get("commit") or COMFY_COMMIT_PADRAO
    torch, visao, audio = _versao("torch", "2.14.1"), _versao("torchvision", "0.29.1"), _versao("torchaudio", "2.11.0")
    com_c = "-c /opt/solo/constraints.txt"
    img = (
        modal.Image.debian_slim(python_version="3.12")
        .apt_install("git", "ffmpeg", "wget", "ca-certificates", "gnupg", "build-essential", "libgl1",
                     "libglib2.0-0", "libsm6", "libxext6")
        .run_commands("mkdir -p /opt/solo && touch /opt/solo/avisos.txt")
        # PyTorch cu130, como no PC: é o build que conhece a Blackwell (sm_120) da RTX PRO 6000
        .run_commands(
            f"{PIP} torch=={torch} torchvision=={visao} --index-url https://download.pytorch.org/whl/cu130",
            f"{PIP} --no-deps torchaudio=={audio} --index-url https://download.pytorch.org/whl/cu130",
        )
    )
    constraints = AQUI / "constraints.txt"
    if modal.is_local() and constraints.exists():
        img = img.add_local_file(constraints, "/opt/solo/constraints.txt", copy=True)
    else:
        img = img.run_commands("touch /opt/solo/constraints.txt")
    img = img.run_commands(
        f"git clone {url} {COMFY} && cd {COMFY} && git checkout {commit}",
        # as versões do PC primeiro; se alguma não existir para Linux, instala sem travar e anota
        f"cd {COMFY} && ({PIP} -r requirements.txt {com_c} || "
        f"({PIP} -r requirements.txt && echo 'REQ_SEM_VERSOES ComfyUI' >> /opt/solo/avisos.txt))",
    )
    for no in INV.get("nos") or []:
        pasta = no["pasta"]
        if pasta in FORA_DA_NUVEM or no.get("sem_git") or not no.get("url") or not no.get("commit"):
            continue
        destino = f"{COMFY}/custom_nodes/{pasta}"
        comandos = [f"git clone {no['url']} {destino} && cd {destino} && git checkout {no['commit']} && "
                    "(git submodule update --init --recursive || true)"]
        if no.get("requirements"):
            comandos.append(
                f"cd {destino} && ({PIP} -r requirements.txt {com_c} || "
                f"({PIP} -r requirements.txt && echo 'REQ_SEM_VERSOES {pasta}' >> /opt/solo/avisos.txt) || "
                f"echo 'REQ_FALHOU {pasta}' >> /opt/solo/avisos.txt)")
        img = img.run_commands(*comandos)
    # os nós podem ter trocado o build do PyTorch: volta ao cu130 fixado
    img = img.run_commands(
        f"{PIP} torch=={torch} torchvision=={visao} --index-url https://download.pytorch.org/whl/cu130",
        f"{PIP} --no-deps torchaudio=={audio} --index-url https://download.pytorch.org/whl/cu130",
    )
    # SageAttention: no Linux só existe compilando (precisa do nvcc). Usa o MESMO código do PC: o fork do woctordho na
    # versão do wheel instalado lá (SAGE_TAG). O código original (thu-ml) não compila com o PyTorch 2.14 (pede C++20).
    # TORCH_CUDA_ARCH_LIST=12.0 é a Blackwell (sm_120): assim a compilação não precisa de GPU.
    # Se não compilar, a imagem sai assim mesmo e o executor troca sageattn por sdpa (ver rodador.trocar_sage).
    img = img.run_commands(
        f"(wget -q {CUDA_REPO} -O /tmp/cuda-keyring.deb && dpkg -i /tmp/cuda-keyring.deb && apt-get update && "
        f"(apt-get install -y --no-install-recommends {CUDA_PACOTES[0]} || "
        f"apt-get install -y --no-install-recommends {CUDA_PACOTES[1]})) || "
        "echo 'CUDA_TOOLKIT_FALHOU' >> /opt/solo/avisos.txt",
    ).run_commands(
        f"({PIP} triton && git clone --branch {SAGE_TAG} --depth 1 {SAGE_REPO} /opt/SageAttention && "
        "cd /opt/SageAttention && git rev-parse HEAD > /opt/solo/sage_commit.txt && "
        "export CUDA_HOME=$(ls -d /usr/local/cuda-13* | head -1) && export PATH=$CUDA_HOME/bin:$PATH && "
        # -DUSE_CUDA=1: o setup.py do fork só passa isto no Windows; sem ele o cabeçalho do PyTorch esconde a função
        # aoti_torch_get_current_cuda_stream e a compilação para
        "export NVCC_APPEND_FLAGS=-DUSE_CUDA=1 CXX_APPEND_FLAGS=-DUSE_CUDA=1 && "
        f"TORCH_CUDA_ARCH_LIST=12.0 EXT_PARALLEL=4 MAX_JOBS=8 {PIP} . --no-build-isolation && "
        "cd / && python -c 'import sageattention') || echo 'SAGE_FALHOU' >> /opt/solo/avisos.txt",
    )
    # onnxruntime: o insightface (no Linux vem do pip) pede o pacote de CPU, que cai por cima do onnxruntime-gpu e some
    # com o CUDAExecutionProvider. A pose da dancinha (YOLO + ViTPose) rodava na CPU: ~205 s por pedido (02/12/2026).
    # Tira os dois e deixa só o de GPU, na versão do PC. Fica depois de todos os nós, de propósito.
    img = img.run_commands(
        f"(python -m pip uninstall -y onnxruntime onnxruntime-gpu && "
        f"{PIP} --no-deps onnxruntime-gpu=={_versao('onnxruntime-gpu', '1.32.0')} && "
        "python -c \"import onnxruntime as o; assert 'CUDAExecutionProvider' in o.get_available_providers()\") || "
        "echo 'ONNX_GPU_FALHOU' >> /opt/solo/avisos.txt",
    )
    img = img.run_commands(
        f"rm -rf {COMFY}/models && ln -s /models {COMFY}/models",
        f"mkdir -p {COMFY}/input {COMFY}/output {COMFY}/temp",
    )
    for no in INV.get("nos") or []:           # nós sem git (feitos em casa): copiados do PC
        origem = Path(INV.get("comfyui", {}).get("pasta", "")) / "custom_nodes" / no["pasta"]
        if no.get("sem_git") and no["pasta"] not in FORA_DA_NUVEM and modal.is_local() and origem.is_dir():
            img = img.add_local_dir(origem, f"{COMFY}/custom_nodes/{no['pasta']}", copy=True,
                                    ignore=["**/__pycache__/**", "**/*.pyc"])
    img = _com_arquivo(_com_arquivo(img, "rodador.py"), "cache_compilacao.py")
    # o progresso real (lê o websocket do ComfyUI): o mesmo arquivo que o agente do PC usa, na pasta de cima
    return img.add_local_file(AQUI.parent / "progresso_comfy.py", "/root/progresso_comfy.py") if modal.is_local() else img


def _com_arquivo(img: modal.Image, nome: str) -> modal.Image:
    """Um .py desta pasta em /root (onde o contêiner importa). Dentro do contêiner o arquivo já está lá."""
    return img.add_local_file(AQUI / nome, f"/root/{nome}") if modal.is_local() else img


imagem = _imagem_comfy()
imagem_web = _com_arquivo(modal.Image.debian_slim(python_version="3.12").pip_install("fastapi[standard]==0.115.6"),
                          "fila_api.py")
imagem_hf = modal.Image.debian_slim(python_version="3.12").pip_install("huggingface_hub")

app = modal.App(APP)
modelos = modal.Volume.from_name("solo-render-modelos", create_if_missing=True, version=2)
saidas = modal.Volume.from_name("solo-render-saidas", create_if_missing=True, version=2)
compilacao = modal.Volume.from_name("solo-render-compilacao", create_if_missing=True, version=2)


def _avisos_da_imagem() -> list:
    try:
        return [l.strip() for l in Path("/opt/solo/avisos.txt").read_text().splitlines() if l.strip()]
    except OSError:
        return []


@app.cls(image=imagem, gpu=GPU, region=REGIAO, volumes={"/models": modelos, PASTA_SAIDAS: saidas, PASTA_COMPILACAO: compilacao},
         scaledown_window=ESPERA_FECHAR_S, timeout=LIMITE_PEDIDO_S, startup_timeout=1200, max_containers=1)
class Executor:
    """Um ComfyUI por contêiner, um pedido por vez. Sem pedido por 2 min, a GPU desliga e para de cobrar."""

    @modal.enter()
    def subir(self):
        import rodador
        try:
            import sageattention  # noqa: F401
            self.sage = True
        except Exception:  # noqa: BLE001
            self.sage = False
        # --cache-classic, e não --cache-none: sem cache nenhum, o laço nativo do ComfyUI (StartLoop/EndLoop) com um
        # "Alternar" preguiçoso no corpo refaz todas as voltas anteriores a cada volta nova (2^N - 1 amostragens para N
        # voltas). Foi o que prendeu a Dança V2 em 03/12/2026: 6 voltas viravam 63 e o pedido estourava os 90 min.
        # O cache vale só DENTRO do pedido: o rodador pede /free ao fim de cada um, e o seguinte começa do zero.
        # o cache de compilação guardado no volume volta para o disco local antes de o ComfyUI subir
        import cache_compilacao
        self.cache_visto = cache_compilacao.trazer(ARQUIVO_DO_CACHE, CACHE_LOCAL)
        self.proc = subprocess.Popen(["python", "main.py", "--listen", "127.0.0.1", "--port", "8188", "--cache-classic",
                                      "--disable-auto-launch"], cwd=COMFY,
                                     env={**os.environ, **cache_compilacao.ambiente(CACHE_LOCAL)})
        self.rodador = rodador.Rodador(COMFY, sage=self.sage)
        self.arranque_s = self.rodador.esperar_no_ar(900, vivo=lambda: self.proc.poll() is None)
        self.frio = True

    def _rodar(self, workflow_api: dict, entradas: dict, limite_s: int, ao_estado=None, ao_progresso=None) -> dict:
        if self.proc.poll() is not None:       # o ComfyUI caiu no pedido anterior: sobe de novo
            self.subir()
        try:                                   # modelo enviado com a GPU ainda ligada: sem isto, só apareceria no
            modelos.reload()                   # próximo arranque (visto em 02/12/2026, no teste do workflow modelo)
        except Exception:  # noqa: BLE001 — com arquivo aberto o reload é recusado; vale a visão que já existe
            pass
        frio, self.frio = self.frio, False
        pico, parar = [0], threading.Event()
        # CPU e memória do ComfyUI no pedido: a Modal cobra os dois por cima da GPU (no relatório de 03/12/2026 a
        # memória chegou a 47% do valor da GPU). O agente da VPS usa isto para estimar o gasto de cada conta.
        uso = {"ram_gib_s": 0.0, "ram_pico": 0, "cpu_s": None}

        def medir():                           # pico de VRAM do pedido (o ComfyUI é outro processo: vale o nvidia-smi)
            try:
                import psutil
                comfy = psutil.Process(self.proc.pid)
                cpu0, antes = sum(comfy.cpu_times()[:2]), time.monotonic()
            except Exception:  # noqa: BLE001 — sem psutil, o agente usa a estimativa fixa
                comfy = None
            while not parar.is_set():
                try:
                    usado = subprocess.run(["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
                                           capture_output=True, text=True, timeout=10).stdout.split()
                    pico[0] = max(pico[0], int(usado[0]))
                except Exception:  # noqa: BLE001 — a medida nunca atrapalha o pedido
                    pass
                if comfy:
                    try:
                        agora, rss = time.monotonic(), comfy.memory_info().rss
                        uso["ram_gib_s"] += rss / 1024 ** 3 * (agora - antes)
                        uso["ram_pico"], antes = max(uso["ram_pico"], rss), agora
                        uso["cpu_s"] = sum(comfy.cpu_times()[:2]) - cpu0
                    except Exception:  # noqa: BLE001
                        pass
                parar.wait(1.0)

        medidor = threading.Thread(target=medir, daemon=True)
        medidor.start()
        try:
            r = self.rodador.rodar(workflow_api, entradas or {}, limite_s, ao_estado, ao_progresso)
        finally:
            parar.set()
        r["tempos"] = {"arranque_comfy_s": self.arranque_s if frio else 0, "geracao_s": r.pop("segundos"), "frio": frio,
                       "vram_pico_gb": round(pico[0] / 1024, 1), "regiao": os.environ.get("MODAL_REGION", ""),
                       "espera_s": ESPERA_FECHAR_S}      # quanto a GPU fica ligada depois (a estimativa de gasto usa)
        if uso["cpu_s"] is not None:
            r["tempos"].update(cpu_s=round(uso["cpu_s"], 1), ram_gib_s=round(uso["ram_gib_s"], 1),
                               ram_pico_gb=round(uso["ram_pico"] / 1024 ** 3, 1))
        return r

    def _guardar_cache(self) -> None:
        """Depois do pedido: se o PyTorch compilou algo novo, o cache local vai para o volume (um .tar só). O próximo
        contêiner frio já sobe com ele. Nunca derruba o pedido."""
        try:
            import cache_compilacao
            nova = cache_compilacao.guardar(CACHE_LOCAL, ARQUIVO_DO_CACHE, getattr(self, "cache_visto", None))
            if nova:
                self.cache_visto = nova
                compilacao.commit()
                print(f"Cache de compilação guardado: {nova[0]} arquivos, {nova[1] / 1024 ** 2:.0f} MB")
        except Exception as e:  # noqa: BLE001
            print(f"Não consegui guardar o cache de compilação: {type(e).__name__}: {e}")

    @modal.method()
    def executar(self, workflow_api: dict, entradas: dict = None, limite_s: int = 3600) -> dict:
        """Roda o workflow e devolve TODAS as saídas com nome e bytes (vídeo, imagem, latente .safetensors)."""
        r = self._rodar(workflow_api, entradas, limite_s)
        self._guardar_cache()
        return {"saidas": r["arquivos"], "outputs": r["outputs"], "tempos": r["tempos"], "avisos": r["avisos"]}

    @modal.method()
    def executar_tarefa(self, tarefa: str, workflow_api: dict, entradas: dict = None, limite_s: int = 3600) -> dict:
        """O mesmo, para a fila do endpoint: as saídas vão para o volume e o estado para o dicionário."""
        import rodador
        estado = modal.Dict.from_name(DICIONARIO, create_if_missing=True)
        chave = f"t:{tarefa}"
        reg = estado.get(chave, None)
        if not reg:                            # apagada (cancelada) enquanto esperava a GPU
            return {"estado": "cancelada"}
        inicio = time.time()
        fila_s = round(inicio - float(reg.get("criado") or inicio), 1)
        estado.put(chave, {**reg, "estado": "rodando", "inicio": inicio})

        def ao_progresso(resumo: dict) -> None:
            # só o último valor, numa chave à parte: o GET /tarefas/{id} devolve junto, sem chamada nova nem GPU
            estado.put(f"p:{tarefa}", {**resumo, "em": time.time()})

        try:
            r = self._rodar(workflow_api, entradas, limite_s, ao_progresso=ao_progresso)
            lista = rodador.gravar_saidas(Path(PASTA_SAIDAS) / tarefa, r)
            saidas.commit()
            fim = {"estado": "pronto", "arquivos": lista, "outputs": r["outputs"],
                   "tempos": {**r["tempos"], "fila_s": fila_s}, "avisos": r["avisos"]}
        except rodador.ErroExecucao as e:
            fim = {"estado": "erro", "erro": str(e), "tempos": {"fila_s": fila_s}}
        except Exception as e:  # noqa: BLE001 — o estado fica gravado para quem pediu saber o que houve
            fim = {"estado": "erro", "erro": f"erro inesperado na nuvem: {type(e).__name__}: {e}"[:400],
                   "tempos": {"fila_s": fila_s}}
        if estado.get(chave, None):            # se apagaram no meio, não ressuscita a tarefa
            estado.put(chave, {**reg, **fim})
        self._guardar_cache()                  # depois de o resultado estar disponível: não atrasa a entrega
        return {"estado": fim["estado"]}

    @modal.method()
    def conferir(self) -> dict:
        """O que há na imagem: versões, SageAttention, nós que carregaram e nós que falharam ao importar."""
        import torch
        st, info = self.rodador._pedir("GET", "/object_info")
        st2, stats = self.rodador._pedir("GET", "/system_stats")
        modulos = {}
        for dados in (info or {}).values() if st == 200 else []:
            m = dados.get("python_module") or ""
            if m.startswith("custom_nodes."):
                pasta = m.split(".", 1)[1].split(".")[0]
                modulos[pasta] = modulos.get(pasta, 0) + 1
        pastas = sorted(p.name for p in Path(COMFY, "custom_nodes").iterdir() if p.is_dir() and not p.name.startswith("__"))
        sage_commit = ""
        try:
            sage_commit = Path("/opt/solo/sage_commit.txt").read_text().strip()
        except OSError:
            pass
        sage_erro = None                       # a mesma conferência do teste_sage.py do PC: erro médio contra o sdpa
        if self.sage:
            try:
                import torch.nn.functional as F
                from sageattention import sageattn
                torch.manual_seed(0)
                q, k, v = (torch.randn(1, 8, 2048, 64, device="cuda", dtype=torch.float16) for _ in range(3))
                sage_erro = round(float((sageattn(q, k, v, tensor_layout="HND", is_causal=False).float()
                                         - F.scaled_dot_product_attention(q, k, v).float()).abs().mean()), 5)
            except Exception as e:  # noqa: BLE001
                sage_erro = f"falhou: {type(e).__name__}: {e}"[:200]
        onnx = {}                              # o ONNX na GPU: o pacote certo E uma sessão de verdade com o CUDA
        try:
            import onnxruntime as ort
            onnx = {"versao": str(ort.__version__), "providers": list(ort.get_available_providers())}
            menor = min(Path("/models").rglob("*.onnx"), key=lambda p: p.stat().st_size, default=None)
            if menor:
                sessao = ort.InferenceSession(str(menor), providers=["CUDAExecutionProvider"])
                onnx["sessao"] = {"modelo": str(menor.relative_to("/models")), "providers": list(sessao.get_providers())}
        except Exception as e:  # noqa: BLE001
            onnx["erro"] = f"{type(e).__name__}: {e}"[:300]
        # só tipos simples: o torch.__version__ é uma classe do torch e o PC (sem torch) não conseguiria ler a resposta
        return {"torch": str(torch.__version__), "cuda": str(torch.version.cuda), "gpu": str(torch.cuda.get_device_name(0)),
                "vram_gb": round(torch.cuda.get_device_properties(0).total_memory / 1024 ** 3, 1),
                "capacidade": list(torch.cuda.get_device_capability(0)), "sage": self.sage, "sage_commit": sage_commit, "sage_erro_contra_sdpa": sage_erro,
                "onnx": onnx, "avisos_da_imagem": _avisos_da_imagem(), "arranque_comfy_s": self.arranque_s,
                "comfyui": ((stats or {}).get("system") or {}).get("comfyui_version"),
                "nos_carregados": modulos, "nos_sem_nenhum_no": [p for p in pastas if p not in modulos],
                "classes": len(info or {}) if st == 200 else 0,
                "modelos_no_volume": sorted(str(p.relative_to("/models")) for p in Path("/models").rglob("*") if p.is_file())[:200]}

    @modal.exit()
    def fechar(self):
        try:
            self.proc.terminate()
        except Exception:  # noqa: BLE001
            pass


@app.function(image=imagem_web, volumes={PASTA_SAIDAS: saidas}, secrets=[modal.Secret.from_name("solo-render-nuvem")],
              scaledown_window=300, timeout=600)
@modal.concurrent(max_inputs=20)
@modal.asgi_app(label=APP)
def web():
    """A fila por HTTP (fila_api.py). Roda só em CPU; a GPU acorda quando a tarefa é enfileirada."""
    import fila_api
    estado = modal.Dict.from_name(DICIONARIO, create_if_missing=True)

    def enfileirar(tarefa, workflow, entradas, limite_s):
        return Executor().executar_tarefa.spawn(tarefa, workflow, entradas, limite_s).object_id

    def consultar(chamada):
        try:
            modal.FunctionCall.from_id(chamada).get(timeout=0)
            return None
        except modal.exception.OutputExpiredError:
            return "o resultado expirou na Modal"
        except modal.exception.FunctionTimeoutError:
            return "a execução passou do tempo máximo na Modal"
        except TimeoutError:                   # ainda na fila ou rodando
            return None
        except Exception as e:  # noqa: BLE001 — contêiner morreu, GPU negada, crédito esgotado...
            return f"a execução na Modal falhou: {type(e).__name__}: {e}"[:400]

    def cancelar(chamada):
        modal.FunctionCall.from_id(chamada).cancel()

    return fila_api.criar_api(chave=os.environ.get("SOLO_RENDER_NUVEM_CHAVE", ""), enfileirar=enfileirar, estado=estado,
                         pasta_saidas=PASTA_SAIDAS, consultar=consultar, cancelar=cancelar,
                         recarregar=saidas.reload, confirmar=saidas.commit)


@app.function(image=imagem_hf, volumes={"/models": modelos}, secrets=[modal.Secret.from_name("solo-render-hf")],
              timeout=4 * 3600)
def baixar_do_hf(repo: str, arquivo: str, pasta: str, nome: str = "") -> dict:
    """Baixa um modelo do Hugging Face direto para o volume (só CPU). `pasta` é relativa a models/ (ex.: loras)."""
    import shutil

    from huggingface_hub import hf_hub_download
    if ".." in pasta or pasta.startswith("/"):
        raise ValueError("pasta inválida")
    token = os.environ.get("HF_TOKEN") or None
    if token in ("vazio", "-"):
        token = None
    baixado = hf_hub_download(repo_id=repo, filename=arquivo, token=token, local_dir="/tmp/hf")
    destino = Path("/models") / pasta / (nome or Path(arquivo).name)
    destino.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(baixado, destino)
    modelos.commit()
    return {"arquivo": str(destino.relative_to("/models")), "bytes": destino.stat().st_size}


@app.local_entrypoint()
def servir_pasta(pasta: str):
    """modal run app.py::servir_pasta --pasta C:\\...\\fila — testa ESTE app.py sem publicar (o app de produção não muda).
    Atende os pedidos que o teste_estudio.py (--pasta-direta) grava na pasta: `<nome>.pedido.json` com o workflow e as
    entradas; a resposta sai em `<nome>.resposta.json` e os arquivos em `<nome>/`. Termina quando aparece o arquivo `fim`.
    A GPU fica ligada entre um pedido e outro (até ESPERA_FECHAR_S parada), como em produção."""
    raiz = Path(pasta)
    raiz.mkdir(parents=True, exist_ok=True)
    executor = Executor()
    print(f"servindo {raiz} (crie o arquivo 'fim' para parar)")
    while not (raiz / "fim").exists():
        for arq in sorted(raiz.glob("*.pedido.json")):
            nome = arq.name[:-len(".pedido.json")]
            try:
                pedido = json.loads(arq.read_text(encoding="utf-8"))
                entradas = {n: (raiz / f).read_bytes() for n, f in (pedido.get("entradas") or {}).items()}
                r = executor.executar.remote(pedido["workflow"], entradas, int(pedido.get("limite_s") or 3600))
                (raiz / nome).mkdir(exist_ok=True)
                arquivos = {}
                for n, saida in enumerate(r["saidas"]):
                    (raiz / nome / f"{n}.bin").write_bytes(saida["bytes"])
                    arquivos[saida["nome"]] = f"{nome}/{n}.bin"
                resposta = {"estado": "pronto", "arquivos": arquivos, "outputs": r["outputs"], "tempos": r["tempos"],
                            "avisos": r["avisos"]}
            except Exception as e:  # noqa: BLE001 — o teste lê o motivo na resposta
                resposta = {"estado": "erro", "erro": f"{type(e).__name__}: {e}"[:1500]}
            (raiz / f"{nome}.resposta.tmp").write_text(json.dumps(resposta, ensure_ascii=False), encoding="utf-8")
            (raiz / f"{nome}.resposta.tmp").replace(raiz / f"{nome}.resposta.json")
            arq.unlink()
            print(nome, resposta["estado"], resposta.get("tempos") or resposta.get("erro"))
        time.sleep(1)


@app.function(image=imagem, timeout=300)
def conferir_imagem() -> dict:
    """Só CPU, sem GPU (custa frações de centavo): o que a montagem da imagem anotou e se a SageAttention e o ONNX de
    GPU ficaram instalados. Serve para conferir uma conta nova (ou um deploy) antes de gastar GPU."""
    saida = {"avisos_da_imagem": _avisos_da_imagem()}
    try:
        import sageattention  # noqa: F401
        saida["sage"] = True
    except Exception as e:  # noqa: BLE001
        saida["sage"] = f"{type(e).__name__}: {e}"[:200]
    try:
        saida["sage_commit"] = Path("/opt/solo/sage_commit.txt").read_text().strip()
    except OSError:
        saida["sage_commit"] = ""
    try:
        import onnxruntime as ort
        saida["onnx"] = {"versao": str(ort.__version__), "providers": list(ort.get_available_providers())}
    except Exception as e:  # noqa: BLE001
        saida["onnx"] = f"{type(e).__name__}: {e}"[:200]
    try:
        import torch
        saida["torch"] = str(torch.__version__)
    except Exception as e:  # noqa: BLE001
        saida["torch"] = f"{type(e).__name__}: {e}"[:200]
    saida["nos"] = sorted(p.name for p in Path(COMFY, "custom_nodes").iterdir() if p.is_dir() and not p.name.startswith("__"))
    return saida


@app.local_entrypoint()
def imagem_ok():
    """modal run app.py::imagem_ok — confere a imagem só em CPU (ver conferir_imagem)."""
    print(json.dumps(conferir_imagem.remote(), ensure_ascii=False, indent=2))


@app.local_entrypoint()
def diagnostico():
    """modal run app.py::diagnostico — acorda a GPU uma vez (custa alguns centavos) e mostra o que há na imagem."""
    print(json.dumps(Executor().conferir.remote(), ensure_ascii=False, indent=2))
