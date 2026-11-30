"""/cosplay: prompt com caixas próprias (modelo, câmera e tatuagens bloqueados) e foto pelo Solo Render."""
import pytest

from nucleo import grok, prompts_bella as pb

COSPLAY_PRONTO = ("Transforme a pessoa da imagem de referência em cosplay da personagem descrita abaixo. "
                  + "O traje é um quimono roxo curto com obi dourado, armadura leve nos ombros. " * 12).strip()


def test_reconhece_o_comando_e_os_pedidos():
    assert pb.solicitacao("/cosplay Raiden Shogun") == ("cosplay", "Raiden Shogun")
    assert pb.solicitacao("/cosplay") == ("cosplay", "")
    assert pb.solicitacao("crie um prompt de cosplay de elfa") == ("cosplay", "de elfa")
    assert pb.solicitacao("/promptroupa lingerie")[0] == "roupa"


def test_bloqueados_sao_ignorados_e_sem_marcacao_vale_tudo():
    pedido, itens = pb.cosplay_itens("[[extrair: modelo, camera, tatuagens, roupas, aderecos]] versão sexy", True)
    assert pedido == "versão sexy" and itens == ["roupas", "aderecos"]
    assert pb.cosplay_itens("[[extrair: modelo, tatuagens]]", True)[1] == list(pb.COSPLAY_ITENS)
    assert pb.cosplay_itens("extrair tudo da imagem de referência", True) == ("", list(pb.COSPLAY_ITENS))
    sem_img = pb.cosplay_itens("Raiden Shogun", False)[1]
    assert "pose" not in sem_img and "cenario" not in sem_img and "aderecos" in sem_img
    assert "cenario" in pb.cosplay_itens("Raiden Shogun com cenário", False)[1]
    assert not set(pb.COSPLAY_BLOQUEADOS) & set(pb.COSPLAY_ITENS)


def test_modelo_mantem_o_que_nao_foi_escolhido():
    m = pb.modelo_cosplay(["roupas", "cor"])
    assert m.startswith("Transforme a pessoa") and "o formato do cabelo" in m and "a pose" in m and "o cenário" in m
    assert "Peruca, cor" in m and "Armas e adereços" not in m and "roupa anterior" in m
    assert "a cor do cabelo" not in m.split("Só muda")[0]
    assert "roupa anterior" not in pb.modelo_cosplay(["aderecos"])


def test_criar_com_referencia_usa_so_os_itens_e_valida(monkeypatch):
    pb._REFERENCIAS.clear()
    pb.guardar_referencia("c1", "image/png", b"abc")
    vistos = []
    monkeypatch.setattr(grok, "gerar", lambda instr, texto, **kw: vistos.append((instr, texto, kw)) or COSPLAY_PRONTO)
    assert pb.criar("[[extrair: modelo, roupas, efeitos, pose]]", "c1", "cosplay") == COSPLAY_PRONTO
    instr, entrada, kw = vistos[0]
    assert "Pose performática" in instr and "Partes de personagem" in instr and "Lentes de contato" not in instr
    assert "nunca copie a posição da câmera" in instr and kw["imagens"] and "itens do modelo" in entrada
    assert "9:16" not in COSPLAY_PRONTO       # sem a tag de movimento nem o 9:16 dos prompts de selfie


def test_criar_recusa_e_formato_errado(monkeypatch):
    pb._REFERENCIAS.clear()
    monkeypatch.setattr(grok, "gerar", lambda *a, **k: "RECUSA: personagem adolescente")
    with pytest.raises(pb.Recusa):
        pb.criar("personagem colegial", "c2", "cosplay")
    monkeypatch.setattr(grok, "gerar", lambda *a, **k: "Vista a pessoa " + "x" * 900)
    assert pb.criar("elfa", "c2", "cosplay") is None
