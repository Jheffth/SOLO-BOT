# -*- coding: utf-8 -*-
"""Executor genérico: roda UM workflow de API no ComfyUI que está no mesmo contêiner e devolve tudo o que saiu.

Não conhece nenhum workflow: recebe o JSON já com os valores injetados (o manifesto é resolvido no agente) e os
arquivos de entrada. Não importa a modal, de propósito: os testes rodam este arquivo com um ComfyUI de mentira.

Entradas: {nome: bytes}. O nome é um caminho relativo à pasta do ComfyUI e só pode cair em `input/` ou `output/`;
sem prefixo, vale `input/`. Ex.: "solo_render/base_12.png" (o nó Load Image) e
"output/solo_render_latente/clip_00011.safetensors" (o latente do trecho anterior).

Saídas: todos os arquivos que o /history cita (vídeo, imagem, prévias) e todo arquivo novo ou alterado em `output/`
que o /history não cita (o latente .safetensors, por exemplo).
"""
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

PASTAS = ("input", "output")
TIPOS = ("output", "temp", "input")          # o "type" que o ComfyUI põe em cada arquivo do /history
CLIENTE = "solo-render-nuvem"                # o client_id do pedido: o ComfyUI manda o progresso só para ele
PROGRESSO_MUDOU_S, PROGRESSO_IGUAL_S = 3.0, 30.0     # de quanto em quanto tempo o progresso é repassado


class ErroExecucao(Exception):
    """Mensagem legível: vai para o chat de quem pediu."""


def caminho_seguro(raiz: Path, nome: str) -> Path:
    """O caminho de uma entrada dentro da pasta do ComfyUI. Recusa o que tenta sair de input/ e output/."""
    limpo = str(nome or "").replace("\\", "/")
    if limpo.startswith("/") or ":" in limpo:
        raise ErroExecucao(f"nome de entrada inválido: {nome!r}")
    partes = [p for p in limpo.split("/") if p not in ("", ".")]
    if not partes or ".." in partes:
        raise ErroExecucao(f"nome de entrada inválido: {nome!r}")
    if partes[0] not in PASTAS:
        partes.insert(0, "input")
    if len(partes) < 2:
        raise ErroExecucao(f"nome de entrada inválido: {nome!r}")
    return Path(raiz).joinpath(*partes)


def trocar_sage(workflow: dict) -> int:
    """Sem a SageAttention instalada: `attention_mode: sageattn` vira `sdpa` (mesma conta, só mais lenta).
    Regra geral de qualquer nó, não de um workflow. Devolve quantas entradas trocou."""
    trocas = 0
    for no in workflow.values():
        entradas = no.get("inputs") if isinstance(no, dict) else None
        if isinstance(entradas, dict) and entradas.get("attention_mode") == "sageattn":
            entradas["attention_mode"] = "sdpa"
            trocas += 1
    return trocas


def _resumo_validacao(detalhe) -> str:
    if not isinstance(detalhe, dict):
        return str(detalhe)[:400]
    partes = []
    erro = detalhe.get("error")
    if isinstance(erro, dict) and erro.get("message"):
        partes.append(str(erro["message"]))
    for no, info in (detalhe.get("node_errors") or {}).items():
        msgs = "; ".join(f"{e.get('message', '')} {e.get('details', '')}".strip() for e in info.get("errors", []))
        partes.append(f"nó {no} ({info.get('class_type', '?')}): {msgs}")
    return " | ".join(partes)[:400] or "motivo não informado"


def _resumo_execucao(status: dict) -> str:
    for tipo, dados in status.get("messages") or []:
        if tipo == "execution_error":
            linhas = (dados.get("exception_message") or "").strip().splitlines()
            return f"nó {dados.get('node_id')} ({dados.get('node_type')}): {linhas[-1] if linhas else 'sem mensagem'}"[:400]
    return "o ComfyUI marcou erro sem detalhes"


class Rodador:
    def __init__(self, pasta_comfy, url: str = "http://127.0.0.1:8188", sage: bool = True, pedir=None,
                 dormir=time.sleep, relogio=time.monotonic, ouvir=None):
        self.pasta = Path(pasta_comfy)
        self.url = url.rstrip("/")
        self.sage = sage
        self._pedir = pedir or self._http
        self.dormir, self.relogio = dormir, relogio
        # quem acompanha o progresso: (workflow, prompt_id) → (acompanhamento, ouvinte). Com o `pedir` trocado (os
        # testes), não há ComfyUI de verdade para escutar.
        self._ouvir = ouvir if ouvir is not None else (self._escutar_ws if pedir is None else None)

    def _escutar_ws(self, workflow: dict, prompt_id: str):
        """Escuta o websocket do ComfyUI do contêiner (o passo do amostrador e, pelas linhas do terminal, as fases em
        lotes: "Decoding batch 41/85"). É só leitura do que ele já informa: nada roda a mais na GPU."""
        import progresso_comfy
        acomp = progresso_comfy.Acompanhamento(workflow, prompt_id)
        ouvinte = progresso_comfy.Ouvinte(self.url, CLIENTE, acomp.receber)
        ouvinte.start()
        return acomp, ouvinte

    # (status, json|bytes). Falha de rede vira status 0.
    def _http(self, metodo: str, rota: str, corpo=None, cru: bool = False):
        dados = json.dumps(corpo).encode("utf-8") if corpo is not None else None
        req = urllib.request.Request(self.url + rota, data=dados, method=metodo,
                                     headers={"Content-Type": "application/json"} if dados else {})
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                conteudo = r.read()
                return r.status, (conteudo if cru else (json.loads(conteudo) if conteudo else {}))
        except urllib.error.HTTPError as e:
            texto = e.read().decode("utf-8", "replace")
            try:
                return e.code, json.loads(texto)
            except ValueError:
                return e.code, {"error": {"message": texto[:300]}}
        except (urllib.error.URLError, OSError):
            return 0, {}

    def no_ar(self) -> bool:
        return self._pedir("GET", "/system_stats")[0] == 200

    def esperar_no_ar(self, limite_s: float = 600, vivo=lambda: True) -> float:
        """Espera o ComfyUI responder. Devolve os segundos que levou. `vivo()` falso = o processo morreu."""
        inicio = self.relogio()
        while not self.no_ar():
            if not vivo():
                raise ErroExecucao("o ComfyUI da nuvem fechou ao subir (veja o log do contêiner)")
            if self.relogio() - inicio > limite_s:
                raise ErroExecucao(f"o ComfyUI da nuvem não subiu em {int(limite_s)} s")
            self.dormir(1.0)
        return round(self.relogio() - inicio, 1)

    def _foto_da_saida(self) -> dict:
        saida = self.pasta / "output"
        if not saida.is_dir():
            return {}
        return {p: (p.stat().st_mtime_ns, p.stat().st_size) for p in saida.rglob("*") if p.is_file()}

    def rodar(self, workflow: dict, entradas: dict = None, limite_s: float = 3600, ao_estado=None,
              ao_progresso=None) -> dict:
        """{"arquivos": [{"nome", "no", "chave", "bytes"}], "outputs": {...}, "segundos": n, "avisos": [...]}.
        `ao_progresso(resumo)` recebe onde o pedido está (pedaço e passo), no máximo a cada poucos segundos."""
        if not isinstance(workflow, dict) or not workflow:
            raise ErroExecucao("o workflow veio vazio")
        avisos, gravados = [], []
        if not self.sage and trocar_sage(workflow):
            avisos.append("SageAttention indisponível na nuvem: usei sdpa no lugar de sageattn")
        antes = self._foto_da_saida()
        inicio = self.relogio()
        acomp = ouvinte = None
        contado = [None, inicio]             # o último progresso repassado e quando
        try:
            for nome, conteudo in (entradas or {}).items():
                alvo = caminho_seguro(self.pasta, nome)
                alvo.parent.mkdir(parents=True, exist_ok=True)
                alvo.write_bytes(conteudo)
                gravados.append(alvo)
            # uma entrada posta em output/ (o latente anterior) não é saída deste pedido, a não ser que o workflow a reescreva
            entregues = {p: (p.stat().st_mtime_ns, p.stat().st_size) for p in gravados}
            st, resp = self._pedir("POST", "/prompt", {"prompt": workflow, "client_id": CLIENTE})
            if st != 200 or resp.get("node_errors"):
                raise ErroExecucao("o ComfyUI recusou o workflow: " + _resumo_validacao(resp))
            prompt_id = resp.get("prompt_id")
            if not prompt_id:
                raise ErroExecucao("o ComfyUI não devolveu o prompt_id")
            if ao_estado:
                ao_estado("rodando")
            if ao_progresso and self._ouvir:
                try:
                    acomp, ouvinte = self._ouvir(workflow, prompt_id)
                except Exception:  # noqa: BLE001 — o progresso nunca derruba o pedido
                    acomp = ouvinte = None
            while True:
                st, hist = self._pedir("GET", f"/history/{prompt_id}")
                item = hist.get(prompt_id) if st == 200 and isinstance(hist, dict) else None
                if item:
                    status = item.get("status") or {}
                    if status.get("status_str") == "error":
                        raise ErroExecucao("erro na execução: " + _resumo_execucao(status))
                    break
                if self.relogio() - inicio > limite_s:
                    self._pedir("POST", "/interrupt", {})
                    raise ErroExecucao(f"tempo esgotado ({int(limite_s)} s) esperando o ComfyUI da nuvem")
                if acomp:
                    self._repassar(acomp, ao_progresso, contado)
                self.dormir(1.0)
            arquivos = self._colher(item.get("outputs") or {}, {**antes, **entregues})
            return {"arquivos": arquivos, "outputs": item.get("outputs") or {},
                    "segundos": round(self.relogio() - inicio, 1), "avisos": avisos}
        finally:
            if ouvinte:
                try:
                    ouvinte.parar()
                except Exception:  # noqa: BLE001
                    pass
            self._limpar(gravados, antes)
            self._esvaziar()

    def _repassar(self, acomp, ao_progresso, contado: list) -> None:
        """Repassa o progresso quando ele mudou (a cada 3 s, no máximo) ou, parado, a cada 30 s (o silêncio conta)."""
        try:
            resumo = acomp.resumo()
            if not resumo:
                return
            chave, agora = (resumo["etapa"], resumo["pedaco"], resumo["passo"], resumo.get("lote")), self.relogio()
            parado = agora - contado[1]
            if (chave != contado[0] and parado >= PROGRESSO_MUDOU_S) or parado >= PROGRESSO_IGUAL_S or contado[0] is None:
                contado[0], contado[1] = chave, agora
                ao_progresso(resumo)
        except Exception:  # noqa: BLE001 — o progresso nunca derruba o pedido
            pass

    def _esvaziar(self) -> None:
        """Ao fim do pedido, o ComfyUI solta os modelos e o cache de execução: o pedido seguinte começa do zero, sem
        nada guardado do anterior. O cache fica ligado só dentro de um pedido (ver o --cache-classic no app.py: sem
        ele, o laço nativo refaz as voltas). Falhar aqui não muda o resultado do pedido."""
        try:
            self._pedir("POST", "/free", {"unload_models": True, "free_memory": True})
        except Exception:  # noqa: BLE001
            pass

    def _colher(self, outputs: dict, antes: dict) -> list:
        arquivos, vistos = [], set()
        for no, dados in outputs.items():
            for chave, itens in (dados or {}).items():
                for item in itens if isinstance(itens, list) else []:
                    if not isinstance(item, dict) or not item.get("filename"):
                        continue
                    tipo = item.get("type") if item.get("type") in TIPOS else "output"
                    rel = "/".join(p for p in (tipo, item.get("subfolder") or "", item["filename"]) if p)
                    caminho = self.pasta.joinpath(*rel.replace("\\", "/").split("/"))
                    if caminho in vistos or not caminho.is_file():
                        continue
                    vistos.add(caminho)
                    arquivos.append({"nome": rel.replace("\\", "/"), "no": str(no), "chave": chave,
                                     "bytes": caminho.read_bytes()})
        for caminho, marca in sorted(self._foto_da_saida().items()):     # o que saiu sem o /history citar (latente)
            if caminho not in vistos and antes.get(caminho) != marca:
                vistos.add(caminho)
                arquivos.append({"nome": caminho.relative_to(self.pasta).as_posix(), "no": None, "chave": None,
                                 "bytes": caminho.read_bytes()})
        return arquivos

    def _limpar(self, gravados: list, antes: dict) -> None:
        """Nada do pedido fica no contêiner: entradas, saídas novas e a pasta temp."""
        novos = [p for p in self._foto_da_saida() if p not in antes]
        temp = [p for p in (self.pasta / "temp").rglob("*") if p.is_file()] if (self.pasta / "temp").is_dir() else []
        for caminho in list(gravados) + novos + temp:
            try:
                caminho.unlink()
            except OSError:
                pass


def gravar_saidas(pasta: Path, resultado: dict) -> list:
    """Grava os arquivos de um resultado em `pasta` (0.bin, 1.bin...) e devolve a lista sem os bytes."""
    pasta = Path(pasta)
    pasta.mkdir(parents=True, exist_ok=True)
    lista = []
    for n, arq in enumerate(resultado.get("arquivos") or []):
        (pasta / f"{n}.bin").write_bytes(arq["bytes"])
        lista.append({"n": n, "nome": arq["nome"], "no": arq.get("no"), "chave": arq.get("chave"),
                      "tamanho": len(arq["bytes"])})
    return lista
