# -*- coding: utf-8 -*-
"""A porta de entrada do Solo Render na nuvem: uma fila por HTTP, protegida por chave.

    POST   /tarefas                  {"workflow": {...}, "entradas": {nome: base64}, "limite_s": 2000} → {"id"} na hora
    GET    /tarefas/{id}             {"estado": "fila" | "rodando" | "pronto" | "erro", "arquivos": [...], "tempos": {...}}
    GET    /tarefas/{id}/arquivos/n  os bytes de um arquivo pronto
    DELETE /tarefas/{id}             cancela (se ainda roda) e apaga os arquivos
    GET    /saude                    confere a chave sem acordar a GPU

Nenhuma conexão fica aberta esperando o vídeo: quem pede pergunta de tempos em tempos. Os arquivos prontos somem
quando quem pediu apaga a tarefa (o agente faz isso logo depois de baixar) ou depois de `validade_s`.

Este arquivo não importa a modal: `criar_api` recebe as funções que falam com ela (app.py), e os testes passam
funções de mentira.
"""
import base64
import binascii
import hmac
import shutil
import time
import uuid
from pathlib import Path
from typing import Dict, Optional

from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

VALIDADE_S = 6 * 3600
ENTRADAS_MAX = 400 * 1024 * 1024           # soma das entradas de um pedido, em bytes


class Tarefa(BaseModel):
    workflow: dict
    entradas: Dict[str, str] = Field(default_factory=dict)      # nome → base64
    limite_s: int = Field(default=3600, ge=30, le=6 * 3600)


def criar_api(*, chave: str, enfileirar, estado, pasta_saidas, consultar=None, cancelar=None,
              recarregar=lambda: None, confirmar=lambda: None, agora=time.time, validade_s: int = VALIDADE_S) -> FastAPI:
    """`enfileirar(id, workflow, entradas: {nome: bytes}, limite_s)` → id da chamada na Modal (levanta se recusar).
    `estado`: get/put/pop (modal.Dict). `consultar(chamada)` → texto do erro se a chamada morreu, senão None.
    `cancelar(chamada)`. `recarregar()` / `confirmar()`: o volume das saídas (reload / commit)."""
    api = FastAPI(title="Solo Render na nuvem", docs_url=None, redoc_url=None, openapi_url=None)
    pasta_saidas = Path(pasta_saidas)

    def _autorizado(x_nuvem_chave: str = Header("")):
        if not chave:
            raise HTTPException(503, "a nuvem está sem chave: crie o Secret solo-render-nuvem na Modal")
        if not hmac.compare_digest((x_nuvem_chave or "").encode(), chave.encode()):
            raise HTTPException(401, "chave da nuvem inválida")

    def _apagar(tid: str) -> None:
        estado.pop(f"t:{tid}", None)
        estado.pop(f"c:{tid}", None)
        estado.pop(f"p:{tid}", None)
        pasta = pasta_saidas / tid
        if pasta.is_dir():
            shutil.rmtree(pasta, ignore_errors=True)
            confirmar()

    def _faxina() -> None:
        """Tarefas mais velhas que a validade: quem pediu nunca veio buscar."""
        try:
            indice = estado.get("indice", None) or {}
            vencidas = [tid for tid, criado in indice.items() if agora() - criado > validade_s]
            if not vencidas:
                return
            recarregar()
            for tid in vencidas:
                _apagar(tid)
                indice.pop(tid, None)
            estado.put("indice", indice)
        except Exception:  # noqa: BLE001 — a faxina nunca derruba um pedido
            pass

    def _registro(tid: str) -> dict:
        if not tid.isalnum() or len(tid) > 40:
            raise HTTPException(404, "tarefa não existe")
        reg = estado.get(f"t:{tid}", None)
        if not reg:
            raise HTTPException(404, "tarefa não existe (ou já foi apagada)")
        return reg

    @api.get("/saude", dependencies=[Depends(_autorizado)])
    def saude():
        return {"ok": True, "servico": "solo-render-nuvem"}

    @api.post("/tarefas", dependencies=[Depends(_autorizado)])
    def criar(corpo: Tarefa):
        try:
            entradas = {nome: base64.b64decode(b64, validate=True) for nome, b64 in corpo.entradas.items()}
        except (binascii.Error, ValueError):
            raise HTTPException(422, "entrada com base64 inválido") from None
        if sum(len(v) for v in entradas.values()) > ENTRADAS_MAX:
            raise HTTPException(413, "as entradas passam de 400 MB")
        _faxina()
        tid = uuid.uuid4().hex
        estado.put(f"t:{tid}", {"estado": "fila", "criado": agora()})
        try:
            chamada = enfileirar(tid, corpo.workflow, entradas, corpo.limite_s)
        except Exception as e:  # noqa: BLE001 — a Modal recusou (crédito, limite, GPU indisponível)
            estado.pop(f"t:{tid}", None)
            raise HTTPException(503, f"a Modal recusou a tarefa: {type(e).__name__}: {e}"[:400]) from None
        estado.put(f"c:{tid}", chamada)
        indice = estado.get("indice", None) or {}
        indice[tid] = agora()
        estado.put("indice", indice)
        return {"id": tid, "estado": "fila"}

    @api.get("/tarefas/{tid}", dependencies=[Depends(_autorizado)])
    def ver(tid: str):
        reg = _registro(tid)
        if reg.get("estado") in ("fila", "rodando") and consultar:
            chamada = estado.get(f"c:{tid}", None)
            erro = consultar(chamada) if chamada else None
            if erro:
                reg = estado.get(f"t:{tid}", None) or reg          # o executor pode ter gravado o fim nesse meio-tempo
                if reg.get("estado") in ("fila", "rodando"):
                    reg = {**reg, "estado": "erro", "erro": erro}
                    estado.put(f"t:{tid}", reg)
        saida = {"id": tid, "estado": reg.get("estado"), "tempos": reg.get("tempos") or {},
                 "avisos": reg.get("avisos") or []}
        if reg.get("estado") == "rodando":       # onde o pedido está (pedaço e passo), se o executor já contou
            progresso = estado.get(f"p:{tid}", None)
            if progresso:
                saida["progresso"] = progresso
        if reg.get("estado") == "pronto":
            saida["arquivos"] = reg.get("arquivos") or []
            saida["outputs"] = reg.get("outputs") or {}
        if reg.get("estado") == "erro":
            saida["erro"] = reg.get("erro") or "erro sem descrição"
        return saida

    @api.get("/tarefas/{tid}/arquivos/{n}", dependencies=[Depends(_autorizado)])
    def arquivo(tid: str, n: int):
        reg = _registro(tid)
        if reg.get("estado") != "pronto":
            raise HTTPException(409, "a tarefa ainda não terminou")
        if not any(a.get("n") == n for a in reg.get("arquivos") or []):
            raise HTTPException(404, "arquivo não existe")
        recarregar()
        alvo = pasta_saidas / tid / f"{n}.bin"
        if not alvo.is_file():
            raise HTTPException(404, "o arquivo já foi apagado")
        return FileResponse(alvo, media_type="application/octet-stream")

    @api.delete("/tarefas/{tid}", dependencies=[Depends(_autorizado)])
    def apagar(tid: str):
        reg = _registro(tid)
        chamada: Optional[str] = estado.get(f"c:{tid}", None)
        if reg.get("estado") in ("fila", "rodando") and chamada and cancelar:
            try:
                cancelar(chamada)
            except Exception:  # noqa: BLE001 — já terminou ou a Modal não achou: apaga do mesmo jeito
                pass
        recarregar()
        _apagar(tid)
        indice = estado.get("indice", None) or {}
        if indice.pop(tid, None) is not None:
            estado.put("indice", indice)
        return {"ok": True}

    return api
