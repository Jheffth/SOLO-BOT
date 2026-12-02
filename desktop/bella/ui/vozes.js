/* Solo Camarim — Vozes do VoiceStudio: usar, testar, apagar e clonar uma voz nova (gravando ou escolhendo um áudio).
   As regras são as do /clonarvoz: só a conta administradora, não duplica nome e, se a criação falhar, o servidor
   guarda a amostra por 30 minutos para "repetir".

   tela → C#  {acao: "vozes_listar" | "vozes_usar" | "vozes_testar" | "vozes_apagar" | "vozes_gravar" | "vozes_parar"
                     | "vozes_descartar" | "vozes_clonar" (nome, origem: "gravacao" | "arquivo") | "vozes_repetir"}
   C# → tela  {tipo: "vozes_lista" | "vozes_resposta" | "vozes_audio" | "vozes_gravacao" | "vozes_clonando"} */
(function () {
  "use strict";
  const C = window.camarim;
  if (!C || C.mini) return;
  const $ = id => document.getElementById(id);
  const el = (tag, classe, texto) => { const e = document.createElement(tag); if (classe) e.className = classe; if (texto != null) e.textContent = texto; return e; };
  const MIN = 10, IDEAL = 15, MAX = 60;
  let dados = null, gravando = false, temGravacao = false, clonando = false, testando = null, confirmando = null, timerConfirmar = null;

  const relogio = s => Math.floor(s / 60) + ":" + String(Math.floor(s % 60)).padStart(2, "0");
  function resposta(texto, classe) { const r = $("voz-resposta"); r.hidden = !texto; r.textContent = texto || ""; r.className = "est-resposta" + (classe ? " " + classe : ""); }
  function aviso(texto, info) { const a = $("voz-aviso"); a.hidden = !texto; a.textContent = texto || ""; a.classList.toggle("info", !!info); }

  function lista() {
    const caixa = $("voz-lista"); caixa.replaceChildren();
    const vozes = (dados && dados.vozes) || [];
    if (!dados) return caixa.appendChild(el("p", "est-nada", "Carregando…"));
    if (!dados.configurado) return caixa.appendChild(el("p", "est-nada", "O VoiceStudio não está configurado no servidor (VOICESTUDIO_URL)."));
    if (!vozes.length) return caixa.appendChild(el("p", "est-nada", "Nenhuma voz encontrada. O computador com o VoiceStudio está ligado? Clone uma ao lado."));
    vozes.forEach(v => {
      const linha = el("div", "voz-item" + (v.em_uso ? " em-uso" : ""));
      const nome = el("div", "voz-nome"); nome.appendChild(el("b", null, v.nome));
      if (v.em_uso) nome.appendChild(el("span", "voz-selo", "em uso"));
      const acoes = el("div", "voz-acoes");
      const usar = C.botao(v.em_uso ? "Em uso" : "Usar", () => C.enviar("vozes_usar", { id: v.voice_id }), v.em_uso ? "" : "pri", "Esta passa a ser a voz do VoiceStudio");
      usar.disabled = !!v.em_uso;
      const testar = C.botao(testando === v.voice_id ? "Gerando…" : "Testar", () => { testando = v.voice_id; lista(); C.enviar("vozes_testar", { id: v.voice_id }); }, null, "Toca uma frase com esta voz, sem trocar a que está em uso");
      testar.disabled = !!testando;
      const pedindo = confirmando === v.voice_id;
      const apagar = C.botao(pedindo ? "Apagar mesmo? Não tem volta" : "Apagar", () => {
        if (!pedindo) { confirmando = v.voice_id; clearTimeout(timerConfirmar); timerConfirmar = setTimeout(() => { confirmando = null; lista(); }, 5000); return lista(); }
        confirmando = null; clearTimeout(timerConfirmar); C.enviar("vozes_apagar", { id: v.voice_id });
      }, pedindo ? "perigo" : null, "Apaga a voz do VoiceStudio (pede confirmação)");
      acoes.append(usar, testar, apagar);
      linha.append(nome, acoes); caixa.appendChild(linha);
    });
  }
  function gravador(segundos, nivel) {
    $("voz-segundos").textContent = relogio(segundos);
    $("voz-progresso").style.width = Math.min(100, segundos / MAX * 100) + "%";
    $("voz-progresso").classList.toggle("bom", segundos >= MIN);
    // energia RMS do microfone (50…4000, logarítmica), como o medidor das Configurações
    const pct = Math.max(0, Math.min(100, 100 * Math.log(Math.max(nivel || 0, 50) / 50) / Math.log(80)));
    $("voz-nivel").style.width = (gravando ? pct : 0) + "%";
  }
  function botoes() {
    $("voz-gravar").textContent = gravando ? "Parar gravação" : temGravacao ? "Gravar de novo" : "Gravar pelo microfone";
    $("voz-gravar").classList.toggle("gravando", gravando);
    $("voz-gravar").disabled = clonando;
    $("voz-descartar").hidden = !temGravacao || gravando;
    const semNome = !$("voz-nome").value.trim();
    $("voz-clonar").disabled = clonando || gravando || !temGravacao || semNome;
    $("voz-arquivo").disabled = clonando || gravando || semNome;
    $("voz-clonar").title = semNome ? "Dê um nome para a voz" : !temGravacao ? "Grave a amostra antes" : "";
    $("voz-arquivo").title = semNome ? "Dê um nome para a voz" : "WAV, MP3, OGG, M4A, AAC ou WebM, de 10 a 60 segundos";
    $("voz-repetir").hidden = !(dados && dados.amostra_guardada);
    $("voz-repetir").disabled = clonando || gravando;
    if (dados && dados.amostra_guardada) $("voz-repetir").textContent = "Repetir “" + dados.amostra_guardada + "” com a amostra guardada";
  }

  // ── Do C# ──
  C.receptores.vozes_lista = m => {
    dados = m.dados || {};
    aviso("");
    $("voz-motor").textContent = !dados.configurado ? "" : dados.motor === "voicestudio" ? "O motor de voz está no VoiceStudio: a voz em uso é a que fala."
      : "O motor de voz está em “" + (dados.motor || "automático") + "”: o VoiceStudio só fala quando o motor for VoiceStudio (ou a ElevenLabs falhar).";
    lista(); botoes();
  };
  C.receptores.vozes_resposta = m => {
    if (m.pedido === "clonar") { resposta(m.texto, m.ok ? "" : "erro"); if (m.ok) { $("voz-nome").value = ""; temGravacao = false; gravador(0, 0); estado("Voz criada. Ela já aparece na lista ao lado."); } }
    else C.toast(m.texto || (m.ok ? "Feito." : "Não deu certo."), !m.ok);
    botoes();
  };
  C.receptores.vozes_audio = m => {
    testando = null; lista();
    if (!m.ok || !m.url) return C.toast(m.texto || "O VoiceStudio não gerou o áudio agora.", true);
    const a = $("voz-audio"); a.src = m.url; a.play().catch(() => C.toast("Não consegui tocar o áudio.", true));
  };
  function estado(texto) { $("voz-estado").textContent = texto; }
  C.receptores.vozes_gravacao = m => {
    if (m.estado === "gravando") {
      gravando = true; temGravacao = false; gravador(m.segundos || 0, m.nivel || 0);
      const s = m.segundos || 0;
      estado(s < MIN ? "Gravando… faltam " + Math.ceil(MIN - s) + " s para o mínimo." : s < IDEAL ? "Gravando… já serve. O ideal é de 10 a 15 segundos." : "Gravando… pode parar. (para sozinho em " + MAX + " s)");
    } else if (m.estado === "pronta") { gravando = false; temGravacao = true; gravador(m.segundos || 0, 0); estado("Amostra de " + Math.round(m.segundos) + " s pronta. Dê o nome e clique em Clonar."); }
    else if (m.estado === "curta") { gravando = false; temGravacao = false; gravador(0, 0); estado(m.texto || "Ficou curto: grave pelo menos 10 segundos."); }
    else if (m.estado === "erro") { gravando = false; temGravacao = false; gravador(0, 0); estado(m.texto || "O microfone parou."); }
    else { gravando = false; temGravacao = false; gravador(0, 0); estado("Grave de 10 a 15 segundos (mínimo 10, máximo 60), falando normalmente, num lugar silencioso."); }
    botoes();
  };
  C.receptores.vozes_clonando = m => {
    clonando = !!m.ativo;
    if (clonando) resposta("Criando a voz" + (m.nome ? " “" + m.nome + "”" : "") + "… pode levar 1 ou 2 minutos (o VoiceStudio transcreve a amostra).", "espera");
    botoes();
  };
  const antesResponder = C.aoResponder, antesBloquear = C.aoBloquear;
  C.aoResponder = m => {
    if (antesResponder) antesResponder(m);
    if (!String(m.pedido || "").startsWith("vozes_")) return;
    testando = null; clonando = false; gravando = m.pedido === "vozes_gravar" ? false : gravando;
    if (C.pagina() === "vozes") { if (m.pedido === "vozes_listar") aviso(m.texto); else resposta(m.texto, "erro"); }
    lista(); botoes();
  };
  C.aoBloquear = texto => { if (antesBloquear) antesBloquear(texto); dados = { configurado: true, vozes: [] }; lista(); botoes(); aviso(texto || "As vozes são só da conta administradora."); };

  // ── Da tela ──
  $("voz-atualizar").onclick = () => C.enviar("vozes_listar");
  $("voz-nome").addEventListener("input", botoes);
  $("voz-gravar").onclick = () => { resposta(""); C.enviar(gravando ? "vozes_parar" : "vozes_gravar"); };
  $("voz-descartar").onclick = () => C.enviar("vozes_descartar");
  $("voz-clonar").onclick = () => C.enviar("vozes_clonar", { nome: $("voz-nome").value.trim(), origem: "gravacao" });
  $("voz-arquivo").onclick = () => C.enviar("vozes_clonar", { nome: $("voz-nome").value.trim(), origem: "arquivo" });
  $("voz-repetir").onclick = () => C.enviar("vozes_repetir");
  C.aoTrocar(nome => { if (nome === "vozes") C.enviar("vozes_listar"); else { const a = $("voz-audio"); if (a && !a.paused) a.pause(); } });
  gravador(0, 0); botoes();
  if (C.pagina() === "vozes") C.enviar("vozes_listar");

  if (!C.ponteReal) C.receptores.vozes_lista({ dados: { configurado: true, motor: "voicestudio", em_uso: "a1", amostra_guardada: null,
    vozes: [{ voice_id: "a1", nome: "Bella Original", em_uso: true }, { voice_id: "b2", nome: "Bella Casa", em_uso: false }, { voice_id: "c3", nome: "Narradora", em_uso: false }] } });
})();
