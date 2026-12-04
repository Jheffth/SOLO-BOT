"""O cache de compilação do PyTorch (torch.compile do VAE da Versão HD) guardado num volume da Modal entre um contêiner
e outro: a pasta local vira um arquivo só e volta ao subir. Sem Modal e sem torch: só arquivos."""
import sys
import tarfile
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ / "tools" / "solo_render" / "nuvem"))

import cache_compilacao  # noqa: E402


def _compilar(pasta: Path, nome: str, conteudo: bytes = b"kernel") -> None:
    alvo = pasta / nome
    alvo.parent.mkdir(parents=True, exist_ok=True)
    alvo.write_bytes(conteudo)


def test_ambiente_aponta_o_pytorch_e_o_triton_para_a_pasta_local(tmp_path):
    env = cache_compilacao.ambiente(tmp_path / "c")
    assert env == {"TORCHINDUCTOR_CACHE_DIR": str(tmp_path / "c" / "inductor"), "TRITON_CACHE_DIR": str(tmp_path / "c" / "triton")}


def test_guarda_so_quando_mudou_e_um_conteiner_novo_recebe_tudo(tmp_path):
    local, volume = tmp_path / "local", tmp_path / "volume" / "cache.tar"
    # contêiner novo, volume vazio: nada a trazer, nada a guardar
    visto = cache_compilacao.trazer(volume, local)
    assert visto == (0, 0, 0) and local.is_dir() and cache_compilacao.guardar(local, volume, visto) is None
    assert not volume.exists()
    # o pedido compilou: o cache vai para o volume
    _compilar(local, "inductor/ab/c1.py", b"x" * 100)
    _compilar(local, "triton/k1/kernel.ptx", b"y" * 50)
    visto = cache_compilacao.guardar(local, volume, visto)
    assert visto[:2] == (2, 150) and volume.is_file() and not volume.with_name("cache.tar.parcial").exists()
    # pedido seguinte sem nada novo: não regrava
    assert cache_compilacao.guardar(local, volume, visto) is None
    # outro formato de vídeo: mais um arquivo, grava de novo
    _compilar(local, "inductor/zz/c2.py", b"z" * 10)
    assert cache_compilacao.guardar(local, volume, visto)[:2] == (3, 160)
    # um contêiner novo (disco vazio) recebe os três
    novo = tmp_path / "novo"
    assert cache_compilacao.trazer(volume, novo)[:2] == (3, 160)
    assert (novo / "inductor" / "ab" / "c1.py").read_bytes() == b"x" * 100
    assert (novo / "triton" / "k1" / "kernel.ptx").read_bytes() == b"y" * 50
    assert cache_compilacao.guardar(novo, volume, cache_compilacao.assinatura(novo)) is None


def test_arquivo_estragado_ou_malicioso_nao_derruba_nem_escapa_da_pasta(tmp_path):
    local, volume = tmp_path / "local", tmp_path / "cache.tar"
    volume.write_bytes(b"isto nao e um tar")
    assert cache_compilacao.trazer(volume, local) == (0, 0, 0)          # segue sem cache: o PyTorch compila de novo
    # um .tar com caminho para fora da pasta é recusado (filtro "data")
    fora = tmp_path / "fora.txt"
    fonte = tmp_path / "f.bin"
    fonte.write_bytes(b"1")
    with tarfile.open(volume, "w") as tar:
        tar.add(fonte, arcname="../fora.txt")
    cache_compilacao.trazer(volume, local)
    assert not fora.exists()


def test_cache_grande_demais_recomeca_do_zero(tmp_path):
    local, volume = tmp_path / "local", tmp_path / "cache.tar"
    _compilar(local, "inductor/a.py", b"x" * 100)
    cache_compilacao.guardar(local, volume)
    assert volume.is_file()
    _compilar(local, "inductor/b.py", b"x" * 500)
    assert cache_compilacao.guardar(local, volume, None, limite_bytes=300) == (0, 0, 0)
    assert not volume.exists() and not list(local.rglob("*.py"))


def test_app_da_modal_traz_o_cache_ao_subir_e_guarda_depois_do_pedido():
    fonte = (RAIZ / "tools" / "solo_render" / "nuvem" / "app.py").read_text(encoding="utf-8")
    assert 'modal.Volume.from_name("solo-render-compilacao"' in fonte and "PASTA_COMPILACAO: compilacao" in fonte
    assert "cache_compilacao.trazer(ARQUIVO_DO_CACHE, CACHE_LOCAL)" in fonte
    assert "cache_compilacao.ambiente(CACHE_LOCAL)" in fonte            # o ComfyUI sobe com as variáveis do cache
    assert '"cache_compilacao.py")' in fonte                            # o módulo vai para dentro do contêiner
    # guarda depois de o resultado já estar disponível, para não atrasar a entrega
    tarefa = fonte[fonte.index("def executar_tarefa"):fonte.index("def conferir")]
    assert tarefa.index("estado.put(chave, {**reg, **fim})") < tarefa.index("self._guardar_cache()")
