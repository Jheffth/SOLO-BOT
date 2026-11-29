"""/prompt e /promptmodelo: nudez adulta explícita liberada; "Sem sensualização" e travas de idade continuam."""
import pytest


def _criar(monkeypatch, pedido, categoria, **extra):
    from nucleo import grok, prompts_bella as pb
    pb._REFERENCIAS.clear()
    vistos = []
    nova = pb.MODELO_NOVA.replace("[SEXO E IDADE: mulher de 25 anos]", "mulher de 25 anos")
    monkeypatch.setattr(grok, "gerar", lambda instr, texto, **kw: vistos.append(instr) or nova)
    try:
        pb.criar(pedido, "nudez1", categoria, **extra)
    except pb.Recusa:
        pass
    return vistos[0]


def test_promptmodelo_libera_nudez_explicita(monkeypatch):
    from nucleo import prompts_nudez
    instr = _criar(monkeypatch, "loira 18 anos, pernas abertas, boceta exposta", "modelo")
    assert prompts_nudez.REGRA_NUDEZ_ADULTA in instr
    assert "NÃO são motivo de recusa" in instr and "SEMPRE adulta (18+)" in instr


def test_prompt_realismo_tambem_libera(monkeypatch):
    from nucleo import prompts_nudez
    assert prompts_nudez.REGRA_NUDEZ_ADULTA in _criar(monkeypatch, "nua na cozinha", "realismo")


def test_sem_sensualizacao_nao_libera(monkeypatch):
    from nucleo import prompts_nudez
    assert prompts_nudez.REGRA_NUDEZ_ADULTA not in _criar(monkeypatch, "na praia", "modelo", suave=True)


def test_regra_so_para_prompt_e_promptmodelo():
    from nucleo import prompts_nudez
    for cat in ("roupa", "pose", "ficha", "estilo", "criativo"):
        assert prompts_nudez.regra(cat, False) == ""
    assert prompts_nudez.regra("modelo", True) == ""


def test_menor_continua_recusado(monkeypatch):
    from nucleo import grok, prompts_bella as pb
    monkeypatch.setattr(grok, "gerar", lambda *a, **k: "RECUSA: menor de idade")
    with pytest.raises(pb.Recusa):
        pb.criar("uma adolescente nua", "nudez2", "modelo")
