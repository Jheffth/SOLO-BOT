"""Solo Camarim: as vozes do VoiceStudio pelo app de desktop (mesmas regras do /clonarvoz, /usarvoz e /apagarvoz)."""
import io
import wave
from urllib.parse import quote

import pytest

import config
from database import ler_config
from nucleo import roteador, voicestudio
from routers import bella_estudio
from test_bella_estudio import _conta

VOZES = [{"voice_id": "a1", "nome": "Bella Original"}, {"voice_id": "b2", "nome": "Jefferson"}]


def _wav(segundos):
    saida = io.BytesIO()
    with wave.open(saida, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(b"\0\0" * int(16000 * segundos))
    return saida.getvalue()


@pytest.fixture()
def estudio(cliente, monkeypatch):
    """(cliente, cabeçalhos do admin, criar, apagar, perfis criados, vozes apagadas) com um VoiceStudio de mentira."""
    _, h = _conta(cliente, "arquiteto@solo.dev", "arq")
    criados, apagados, lista = [], [], [dict(v) for v in VOZES]
    monkeypatch.setattr(config, "VOICESTUDIO_URL", "https://voice.internal")
    monkeypatch.setattr(voicestudio, "listar_vozes", lambda forcar=False: list(lista))

    def criar(nome, conteudo, mime):
        criados.append((nome, conteudo, mime))
        return criar.resultado or {"ok": True, "id": "novo1", "nome": nome}
    criar.resultado = None

    def apagar(voice_id):
        apagados.append(voice_id)
        return apagar.resultado
    apagar.resultado = {"ok": True}
    monkeypatch.setattr(voicestudio, "criar_perfil", criar)
    monkeypatch.setattr(voicestudio, "apagar_perfil", apagar)
    roteador._AMOSTRAS.clear()
    bella_estudio._JANELAS.clear()
    return cliente, h, criar, apagar, criados, apagados


def _clonar(c, h, nome, conteudo, mime="audio/wav"):
    return c.post("/api/bella/vozes/clonar", content=conteudo, headers={**h, "Content-Type": mime, "X-Bella-Nome": quote(nome)})


ROTAS = [("get", "/api/bella/vozes", None), ("post", "/api/bella/vozes/usar", {"voice_id": "a1"}),
         ("post", "/api/bella/vozes/testar", {}), ("post", "/api/bella/vozes/apagar", {"voice_id": "a1"}),
         ("post", "/api/bella/vozes/clonar", "audio"), ("post", "/api/bella/vozes/repetir", {})]


@pytest.mark.parametrize("metodo,rota,corpo", ROTAS)
def test_vozes_exigem_chave_valida_e_conta_admin(estudio, metodo, rota, corpo):
    c, _, _, _, criados, apagados = estudio

    def chamar(h):
        if metodo == "get":
            return c.get(rota, headers=h)
        if corpo == "audio":
            return _clonar(c, h, "Intrusa", _wav(12))
        return c.post(rota, json=corpo, headers=h)
    assert chamar({}).status_code == 401
    assert chamar({"X-Bella-Chave": "bella_" + "x" * 43}).status_code == 401
    _, comum = _conta(c, "comum@solo.dev", "comum")
    assert chamar(comum).status_code == 403
    assert criados == [] and apagados == [] and not ler_config(voicestudio.CHAVE_VOZ)


def test_lista_marca_a_voz_em_uso_e_usar_troca(estudio):
    c, h, *_ = estudio
    r = c.get("/api/bella/vozes", headers=h).json()
    assert r["configurado"] and r["em_uso"] is None and r["amostra_guardada"] is None
    assert [(v["nome"], v["em_uso"]) for v in r["vozes"]] == [("Bella Original", False), ("Jefferson", False)]
    usar = c.post("/api/bella/vozes/usar", json={"voice_id": "b2"}, headers=h).json()
    assert usar["ok"] and "Jefferson" in usar["texto"] and ler_config(voicestudio.CHAVE_VOZ) == "b2"
    r = c.get("/api/bella/vozes", headers=h).json()
    assert r["em_uso"] == "b2" and [v["em_uso"] for v in r["vozes"]] == [False, True]
    assert c.post("/api/bella/vozes/usar", json={"voice_id": "zz"}, headers=h).status_code == 404
    assert ler_config(voicestudio.CHAVE_VOZ) == "b2"


def test_sem_voicestudio_configurado(estudio, monkeypatch):
    c, h, *_ = estudio
    monkeypatch.setattr(config, "VOICESTUDIO_URL", "")
    r = c.get("/api/bella/vozes", headers=h).json()
    assert r["configurado"] is False and r["vozes"] == []
    for rota, corpo in (("usar", {"voice_id": "a1"}), ("apagar", {"voice_id": "a1"}), ("repetir", {})):
        assert c.post("/api/bella/vozes/" + rota, json=corpo, headers=h).status_code == 503
    assert _clonar(c, h, "Nova", _wav(12)).status_code == 503


def test_testar_toca_a_voz_pedida_sem_trocar_a_em_uso(estudio, monkeypatch):
    c, h, *_ = estudio
    vistos = []
    assert c.post("/api/bella/vozes/testar", json={}, headers=h).json()["ok"] is False      # nenhuma voz em uso
    c.post("/api/bella/vozes/usar", json={"voice_id": "a1"}, headers=h)

    def sintetizar(texto, canal, tom=None, guardar=False, id_voz=None):
        vistos.append((texto, canal, id_voz))
        return sintetizar.audio
    sintetizar.audio = {"base64": "QUJD", "mime": "audio/mpeg"}
    monkeypatch.setattr(voicestudio, "sintetizar", sintetizar)
    r = c.post("/api/bella/vozes/testar", json={"voice_id": "b2", "frase": "Teste de voz."}, headers=h).json()
    assert r["ok"] and r["audio_base64"] == "QUJD" and r["mime"] == "audio/mpeg"
    c.post("/api/bella/vozes/testar", json={}, headers=h)
    assert vistos == [("Teste de voz.", "whatsapp", "b2"), (bella_estudio.FRASE_TESTE, "whatsapp", None)]
    assert ler_config(voicestudio.CHAVE_VOZ) == "a1"
    sintetizar.audio = None
    falha = c.post("/api/bella/vozes/testar", json={}, headers=h).json()
    assert falha["ok"] is False and "não gerou" in falha["texto"]
    assert c.post("/api/bella/vozes/testar", json={"voice_id": "zz"}, headers=h).status_code == 404


def test_apagar_e_se_era_a_em_uso_limpa_a_escolha(estudio):
    c, h, _, apagar, _, apagados = estudio
    c.post("/api/bella/vozes/usar", json={"voice_id": "b2"}, headers=h)
    r = c.post("/api/bella/vozes/apagar", json={"voice_id": "a1"}, headers=h).json()
    assert r["ok"] and "Bella Original" in r["texto"] and ler_config(voicestudio.CHAVE_VOZ) == "b2"
    apagar.resultado = {"ok": True, "aviso": "o perfil foi apagado, mas restaram arquivos de áudio no computador"}
    r = c.post("/api/bella/vozes/apagar", json={"voice_id": "b2"}, headers=h).json()
    assert r["ok"] and "Era a voz em uso" in r["texto"] and "restaram arquivos" in r["texto"]
    assert not ler_config(voicestudio.CHAVE_VOZ) and apagados == ["a1", "b2"]
    apagar.resultado = {"ok": False, "erro": "essa voz não existe mais"}
    r = c.post("/api/bella/vozes/apagar", json={"voice_id": "a1"}, headers=h).json()
    assert r["ok"] is False and "não existe mais" in r["texto"]
    assert c.post("/api/bella/vozes/apagar", json={"voice_id": "zz"}, headers=h).status_code == 404
    assert apagados == ["a1", "b2", "a1"]


def test_clonar_cria_a_voz_com_a_amostra(estudio):
    c, h, _, _, criados, _ = estudio
    amostra = _wav(12)
    r = _clonar(c, h, "Bella Casa", amostra)
    assert r.status_code == 200 and r.json() == {"ok": True, "estado": "criada", "nome": "Bella Casa",
                                                  "pode_repetir": False, "texto": "Voz Bella Casa criada."}
    assert criados == [("Bella Casa", amostra, "audio/wav")]
    assert _clonar(c, h, "Em MP3", b"ID3" + b"0" * 2000, "audio/mpeg").json()["ok"] is True     # arquivo escolhido


def test_clonar_recusa_nome_vazio_formato_e_amostra_curta(estudio):
    c, h, _, _, criados, _ = estudio
    assert _clonar(c, h, "  ", _wav(12)).status_code == 422
    assert _clonar(c, h, "Nova", b"\xff\xd8\xff" + b"0" * 64, "image/jpeg").status_code == 422
    curta = _clonar(c, h, "Nova", _wav(3))
    assert curta.status_code == 422 and "curto" in curta.json()["detail"]
    assert c.post("/api/bella/vozes/clonar", content=b"", headers={**h, "Content-Type": "audio/wav",
                                                                   "X-Bella-Nome": "Nova"}).status_code == 422
    assert criados == []


def test_nao_duplica_nome_mesmo_com_espacos_e_maiusculas(estudio):
    c, h, _, _, criados, _ = estudio
    r = _clonar(c, h, "  BELLA   original ", _wav(12)).json()
    assert r["ok"] is False and r["estado"] == "existe" and "Bella Original" in r["texto"] and criados == []


def test_falha_guarda_a_amostra_e_repetir_tenta_de_novo(estudio):
    c, h, criar, _, criados, _ = estudio
    vazio = c.post("/api/bella/vozes/repetir", headers=h).json()
    assert vazio["ok"] is False and vazio["estado"] == "sem_amostra"
    criar.resultado = {"ok": False, "erro": "não consegui falar com o VoiceStudio (computador desligado ou sem conexão?)"}
    amostra = _wav(12)
    r = _clonar(c, h, "Bella Casa", amostra).json()
    assert r["ok"] is False and r["estado"] == "falhou" and r["pode_repetir"] and "30 minutos" in r["texto"]
    assert c.get("/api/bella/vozes", headers=h).json()["amostra_guardada"] == "Bella Casa"
    criar.resultado = None
    r = c.post("/api/bella/vozes/repetir", headers=h).json()
    assert r["ok"] and r["nome"] == "Bella Casa" and criados == [("Bella Casa", amostra, "audio/wav")] * 2
    assert c.get("/api/bella/vozes", headers=h).json()["amostra_guardada"] is None
    assert c.post("/api/bella/vozes/repetir", headers=h).json()["estado"] == "sem_amostra"


def test_amostra_guardada_vence_e_nao_vaza_para_o_chat(estudio):
    c, h, criar, *_ = estudio
    criar.resultado = {"ok": False, "erro": "o VoiceStudio demorou demais"}
    _clonar(c, h, "Bella Casa", _wav(12))
    chave = next(iter(roteador._AMOSTRAS))
    assert chave[0] == "bella" and roteador.amostra_guardada(("telegram", chave[1])) is None
    roteador._AMOSTRAS[chave] = (0.0,) + roteador._AMOSTRAS[chave][1:]          # venceu
    assert c.post("/api/bella/vozes/repetir", headers=h).json()["estado"] == "sem_amostra"
    assert roteador._AMOSTRAS == {}
