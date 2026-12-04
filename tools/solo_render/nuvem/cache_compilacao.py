# -*- coding: utf-8 -*-
"""O cache de compilação do PyTorch (torch.compile) guardado entre um contêiner e outro.

A Versão HD compila o VAE do SeedVR2: o VAE fica ~30% mais rápido, mas compilar do zero custa ~4 min. O PyTorch guarda
o que compilou em disco (TORCHINDUCTOR_CACHE_DIR, e o Triton em TRITON_CACHE_DIR); num contêiner novo esse disco nasce
vazio. Aqui o cache local vira um arquivo só (.tar, sem compressão) num volume da Modal:

  trazer(arquivo, pasta)            ao subir o contêiner: abre o .tar do volume na pasta local
  guardar(pasta, arquivo, antes)    depois de cada pedido: se a pasta mudou, grava o .tar de novo

Um arquivo só, e não a pasta montada direto no volume: são milhares de arquivos pequenos e o PyTorch usa trava de
arquivo neles, o que um volume de rede não garante. Não importa a modal nem o torch: os testes rodam isto como está.
Falhar aqui nunca derruba o pedido: sem o cache, o PyTorch só compila de novo.
"""
import os
import tarfile
from pathlib import Path

VARIAVEIS = {"TORCHINDUCTOR_CACHE_DIR": "inductor", "TRITON_CACHE_DIR": "triton"}
LIMITE_BYTES = 8 * 1024 ** 3           # passou disto, o cache é jogado fora e recomeça (formatos de vídeo demais)


def ambiente(pasta) -> dict:
    """As variáveis que mandam o PyTorch e o Triton guardarem a compilação dentro de `pasta`."""
    return {variavel: str(Path(pasta) / sub) for variavel, sub in VARIAVEIS.items()}


def assinatura(pasta) -> tuple:
    """(quantos arquivos, bytes ao todo, a alteração mais recente): muda quando algo novo foi compilado."""
    quantos = total = recente = 0
    raiz = Path(pasta)
    if raiz.is_dir():
        for arq in raiz.rglob("*"):
            try:
                if arq.is_file():
                    st = arq.stat()
                    quantos, total, recente = quantos + 1, total + st.st_size, max(recente, st.st_mtime_ns)
            except OSError:
                continue
    return quantos, total, recente


def trazer(arquivo, pasta) -> tuple:
    """Abre o .tar guardado em `pasta`. Devolve a assinatura da pasta depois disso ((0, 0, 0) se não havia nada)."""
    arquivo, pasta = Path(arquivo), Path(pasta)
    try:
        pasta.mkdir(parents=True, exist_ok=True)
        if arquivo.is_file() and arquivo.stat().st_size > 0:
            with tarfile.open(arquivo, "r") as tar:
                tar.extractall(pasta, filter="data")       # só arquivos e pastas comuns, sem sair da pasta
    except (OSError, tarfile.TarError, ValueError):
        pass
    return assinatura(pasta)


def guardar(pasta, arquivo, antes: tuple = None, limite_bytes: int = LIMITE_BYTES):
    """Grava `pasta` em `arquivo` se ela mudou desde `antes`. Devolve a assinatura nova se gravou, ou None se não
    havia o que gravar. Grava num arquivo ao lado e troca no fim: um contêiner morto no meio não estraga o cache."""
    pasta, arquivo = Path(pasta), Path(arquivo)
    agora = assinatura(pasta)
    if not agora[0] or agora == tuple(antes or ()):
        return None
    try:
        if agora[1] > limite_bytes:                         # cresceu demais: esvazia a pasta local e o volume
            for arq in sorted(pasta.rglob("*"), reverse=True):
                arq.unlink() if arq.is_file() else arq.rmdir()
            arquivo.unlink(missing_ok=True)
            return assinatura(pasta)
        arquivo.parent.mkdir(parents=True, exist_ok=True)
        parcial = arquivo.with_name(arquivo.name + ".parcial")
        with tarfile.open(parcial, "w") as tar:
            for nome in sorted(os.listdir(pasta)):
                tar.add(pasta / nome, arcname=nome)
        os.replace(parcial, arquivo)
    except (OSError, tarfile.TarError):
        return None
    return agora
