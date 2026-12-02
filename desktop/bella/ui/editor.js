/* Solo Camarim — editor de vídeo de duas trilhas (imagem e som), DENTRO do visualizador que já existe.
   O botão "Editar" de um vídeo transforma a mesma janela no editor: player em cima, as duas trilhas embaixo e os
   botões Cortar, Mandar para a base e Exportar; "Voltar" retorna ao modo de visualização.
   Quem guarda o projeto, corta e renderiza é o C# (Editor.cs, com o FFmpeg). Aqui se desenha e se toca a prévia:
   um <video> mudo segue a trilha de imagem e um <audio> por clipe segue a trilha de som, presos ao mesmo relógio.

   tela → C#  {acao: "editor_abrir" (origem) | "editor_cortar" (a, b, imagem, som) | "editor_mover_som" (i, pos)
                     | "editor_som" (i, volume, mudo, apagar) | "editor_desfazer" | "editor_base" | "editor_exportar"}
   C# → tela  {tipo: "editor_projeto" | "editor_progresso" | "editor_resposta"} */
(function () {
  "use strict";
  const C = window.camarim;
  if (!C || C.mini) return;
  const $ = id => document.getElementById(id);
  const el = (tag, classe, texto) => { const e = document.createElement(tag); if (classe) e.className = classe; if (texto != null) e.textContent = texto; return e; };

  let p = null, urls = {}, durImagem = 0, dur = 0;
  let t = 0, tocando = false, relogio = 0, quadro = 0;
  let marcaA = null, marcaB = null, somEscolhido = -1, ocupado = false, arrasto = null;
  const sons = [];            // um <audio> por clipe de som

  const fmt = s => { s = Math.max(0, s); const m = Math.floor(s / 60); return m + ":" + (s - m * 60).toFixed(1).padStart(4, "0"); };
  const video = () => $("ed-video");
  function resposta(texto, classe) { const r = $("ed-resposta"); r.hidden = !texto; r.textContent = texto || ""; r.className = "est-resposta" + (classe ? " " + classe : ""); }

  // ── Prévia: o relógio manda; a imagem e os sons correm atrás dele ──
  function clipeDaImagem(tempo) {
    let s = 0;
    for (const c of p.imagem) { const len = c.fim - c.ini; if (tempo < s + len) return { c: c, dentro: c.ini + (tempo - s) }; s += len; }
    return null;
  }
  function sincronizar(forcar) {
    const v = video(), alvo = clipeDaImagem(Math.min(t, Math.max(0, durImagem - 0.02)));
    if (alvo) {
      if (v.dataset.arquivo !== alvo.c.arquivo) { v.dataset.arquivo = alvo.c.arquivo; v.src = urls[alvo.c.arquivo]; forcar = true; }
      if (forcar || Math.abs(v.currentTime - alvo.dentro) > (tocando ? 0.3 : 0.04)) { try { v.currentTime = alvo.dentro; } catch (e) { } }
      if (tocando && t < durImagem) { if (v.paused) v.play().catch(() => { }); } else if (!v.paused) v.pause();
    }
    v.classList.toggle("sem-imagem", t >= durImagem);
    p.som.forEach((s, i) => {
      const a = sons[i]; if (!a) return;
      const len = s.fim - s.ini, ativo = tocando && !s.mudo && t >= s.pos && t < s.pos + len;
      a.volume = Math.max(0, Math.min(1, s.volume));
      if (!ativo) { if (!a.paused) a.pause(); return; }
      const dentro = s.ini + (t - s.pos);
      if (a.paused || Math.abs(a.currentTime - dentro) > 0.3) { try { a.currentTime = dentro; } catch (e) { } }
      if (a.paused) a.play().catch(() => { });
    });
  }
  function passo() {
    if (!tocando) return;
    t = (performance.now() - relogio) / 1000;
    if (t >= dur) { t = dur; parar(); }
    sincronizar(false); agulha();
    if (tocando) quadro = requestAnimationFrame(passo);
  }
  function tocar() { if (!p || tocando) return; if (t >= dur - 0.05) t = 0; tocando = true; relogio = performance.now() - t * 1000; $("ed-tocar").textContent = "❚❚ Pausar"; passo(); }
  function parar() { tocando = false; cancelAnimationFrame(quadro); $("ed-tocar").textContent = "▶ Tocar"; if (p) sincronizar(false); }
  function irPara(tempo) { t = Math.max(0, Math.min(dur, tempo)); if (tocando) relogio = performance.now() - t * 1000; sincronizar(true); agulha(); }

  // ── Trilhas ──
  const pct = s => (dur > 0 ? Math.max(0, Math.min(100, s / dur * 100)) : 0) + "%";
  function agulha() {
    $("ed-agulha").style.left = pct(t);
    $("ed-tempo").textContent = fmt(t) + " / " + fmt(dur);
  }
  function marcas() {
    const m = $("ed-marca"), tem = marcaA != null && marcaB != null && Math.abs(marcaB - marcaA) > 0.03;
    const a = tem ? Math.min(marcaA, marcaB) : 0, b = tem ? Math.max(marcaA, marcaB) : 0;
    m.hidden = !tem; if (tem) { m.style.left = pct(a); m.style.width = (dur > 0 ? (b - a) / dur * 100 : 0) + "%"; }
    $("ed-marca-a").hidden = marcaA == null; if (marcaA != null) $("ed-marca-a").style.left = pct(marcaA);
    $("ed-marca-b").hidden = marcaB == null; if (marcaB != null) $("ed-marca-b").style.left = pct(marcaB);
    $("ed-marcas-texto").textContent = marcaA == null && marcaB == null ? "Sem marcas: pare no ponto e marque o início e o fim do corte."
      : "Início " + (marcaA == null ? "?" : fmt(marcaA)) + " · fim " + (marcaB == null ? "?" : fmt(marcaB)) + (tem ? " · " + (b - a).toFixed(1) + " s serão removidos" : "");
    botoes();
  }
  function botoes() {
    const tem = marcaA != null && marcaB != null && Math.abs(marcaB - marcaA) > 0.03, alvo = $("ed-alvo-imagem").checked || $("ed-alvo-som").checked;
    $("ed-cortar").disabled = ocupado || !tem || !alvo;
    $("ed-aparar-inicio").disabled = ocupado || !alvo || t < 0.05;
    $("ed-aparar-fim").disabled = ocupado || !alvo || t > dur - 0.05;
    $("ed-desfazer").disabled = ocupado || !(p && p._desfazer);
    $("ed-base").disabled = ocupado || !(p && p._ffmpeg);
    $("ed-exportar").disabled = ocupado || !(p && p._ffmpeg);
  }
  function desenhar() {
    const imagem = $("ed-imagem"), som = $("ed-som"); imagem.replaceChildren(); som.replaceChildren();
    let s = 0;
    p.imagem.forEach((c, i) => {
      const b = el("div", "ed-clipe imagem" + (c.arquivo !== p.imagem[0].arquivo ? " novo" : ""), (c.fim - c.ini).toFixed(1) + " s");
      b.style.left = pct(s); b.style.width = (dur > 0 ? (c.fim - c.ini) / dur * 100 : 0) + "%"; b.title = "Imagem · trecho " + (i + 1) + " · " + fmt(s) + " a " + fmt(s + c.fim - c.ini);
      imagem.appendChild(b); s += c.fim - c.ini;
    });
    while (sons.length > p.som.length) { const a = sons.pop(); a.pause(); a.removeAttribute("src"); }
    p.som.forEach((c, i) => {
      if (!sons[i]) { sons[i] = new Audio(); sons[i].preload = "auto"; }
      if (sons[i].dataset.arquivo !== c.arquivo) { sons[i].dataset.arquivo = c.arquivo; if (urls[c.arquivo]) sons[i].src = urls[c.arquivo]; }
      const b = el("div", "ed-clipe som" + (c.gerado ? " gerado" : "") + (c.mudo ? " mudo" : "") + (i === somEscolhido ? " escolhido" : ""), (c.gerado ? "som gerado · " : "") + (c.fim - c.ini).toFixed(1) + " s" + (c.mudo ? " · mudo" : c.volume !== 1 ? " · " + Math.round(c.volume * 100) + "%" : ""));
      b.style.left = pct(c.pos); b.style.width = (dur > 0 ? (c.fim - c.ini) / dur * 100 : 0) + "%"; b.dataset.i = i;
      b.title = "Som" + (c.gerado ? " gerado pela continuação" : " do projeto") + " · arraste para mover · clique para ajustar";
      b.addEventListener("pointerdown", e => {
        if (ocupado) return; e.stopPropagation(); b.setPointerCapture(e.pointerId);
        arrasto = { i: i, x: e.clientX, pos: c.pos, largura: som.clientWidth, moveu: false };
      });
      b.addEventListener("pointermove", e => {
        if (!arrasto || arrasto.i !== i) return;
        const d = (e.clientX - arrasto.x) / arrasto.largura * dur; if (Math.abs(e.clientX - arrasto.x) > 3) arrasto.moveu = true;
        arrasto.nova = Math.max(0, arrasto.pos + d); b.style.left = pct(arrasto.nova);
      });
      b.addEventListener("pointerup", () => {
        const a = arrasto; arrasto = null; if (!a) return;
        if (a.moveu && a.nova != null) { parar(); C.enviar("editor_mover_som", { i: i, pos: a.nova }); }
        else { somEscolhido = somEscolhido === i ? -1 : i; desenhar(); }
      });
      som.appendChild(b);
    });
    if (!p.som.length) som.appendChild(el("span", "ed-sem-som", "sem som"));
    const painel = $("ed-som-painel"), c = p.som[somEscolhido];
    painel.hidden = !c;
    if (c) {
      $("ed-som-nome").textContent = (c.gerado ? "Som gerado pela continuação" : "Som do projeto") + " · " + fmt(c.pos) + " a " + fmt(c.pos + c.fim - c.ini);
      $("ed-volume").value = Math.round(c.volume * 100); $("ed-volume-valor").textContent = Math.round(c.volume * 100) + "%";
      $("ed-mudo").textContent = c.mudo ? "Tirar o silêncio" : "Silenciar";
    }
    $("ed-resumo").textContent = "Imagem " + fmt(durImagem) + " · som " + fmt(p._durSom) + (p.na_base ? " · já foi para a base" : "") + " · projeto salvo neste computador";
    agulha(); marcas();
  }

  // ── Do C# ──
  C.receptores.editor_projeto = m => {
    ocupado = false;
    const novo = !p || p.id !== m.projeto.id;
    p = m.projeto; urls = m.urls || {}; durImagem = m.duracao_imagem || 0; dur = Math.max(m.duracao || 0, 0.1);
    p._desfazer = !!m.pode_desfazer; p._ffmpeg = !!m.ffmpeg; p.na_base = !!m.na_base;
    p._durSom = p.som.reduce((x, c) => Math.max(x, c.pos + c.fim - c.ini), 0);
    if (somEscolhido >= p.som.length) somEscolhido = -1;
    if (novo) { t = 0; somEscolhido = -1; video().removeAttribute("data-arquivo"); resposta(p._ffmpeg ? "" : "Falta o FFmpeg na pasta do Camarim: dá para cortar e ouvir a prévia, mas não para mandar para a base nem exportar.", p._ffmpeg ? "" : "erro"); }
    marcaA = marcaB = null;
    if (t > dur) t = dur;
    $("ed-progresso").hidden = true;
    mostrar(true); desenhar(); sincronizar(true);
  };
  C.receptores.editor_progresso = m => {
    const caixa = $("ed-progresso"); caixa.hidden = false;
    $("ed-progresso-texto").textContent = m.oque + (m.pct >= 0 ? " " + Math.round(m.pct * 100) + "%" : "");
    $("ed-progresso-barra").style.width = (m.pct >= 0 ? Math.round(m.pct * 100) : 100) + "%";
    $("ed-progresso-barra").classList.toggle("indefinido", !(m.pct >= 0));
  };
  C.receptores.editor_resposta = m => {
    ocupado = false; $("ed-progresso").hidden = true;
    if (!p) { mostrar(false); C.toast(m.texto, !m.ok); return; }
    resposta(m.texto, m.ok ? "" : "erro"); botoes();
  };

  // ── Da tela ──
  function mostrar(sim) {
    $("visor").classList.toggle("editando", sim);
    $("editor").hidden = !sim; $("visor-midia").hidden = sim; $("visor-acoes").hidden = sim;
    if (sim) { const v = $("visor-midia").querySelector("video"); if (v) v.pause(); }
  }
  function sair() {
    parar(); sons.forEach(a => { a.pause(); }); video().pause();
    p = null; mostrar(false);
  }
  C.abrirEditor = origem => {
    p = null; ocupado = false; resposta(""); mostrar(true);
    $("ed-imagem").replaceChildren(); $("ed-som").replaceChildren(); $("ed-som-painel").hidden = true; $("ed-resumo").textContent = "Abrindo…";
    C.enviar("editor_abrir", { origem: origem });
  };
  C.fecharEditor = () => { if (p || !$("editor").hidden) sair(); };
  const cortar = (a, b) => {
    if (ocupado || !p) return; parar(); resposta("");
    C.enviar("editor_cortar", { a: a, b: b, imagem: $("ed-alvo-imagem").checked, som: $("ed-alvo-som").checked });
  };
  $("ed-tocar").onclick = () => { if (tocando) parar(); else tocar(); };
  $("ed-marcar-a").onclick = () => { marcaA = t; marcas(); };
  $("ed-marcar-b").onclick = () => { marcaB = t; marcas(); };
  $("ed-limpar").onclick = () => { marcaA = marcaB = null; marcas(); };
  $("ed-cortar").onclick = () => cortar(Math.min(marcaA, marcaB), Math.max(marcaA, marcaB));
  $("ed-aparar-inicio").onclick = () => cortar(0, t);
  $("ed-aparar-fim").onclick = () => cortar(t, dur);
  $("ed-desfazer").onclick = () => { if (!ocupado) { parar(); C.enviar("editor_desfazer"); } };
  $("ed-alvo-imagem").onchange = botoes; $("ed-alvo-som").onchange = botoes;
  $("ed-voltar").onclick = sair;
  $("ed-base").onclick = () => { if (ocupado || !p) return; parar(); ocupado = true; botoes(); resposta(""); C.enviar("editor_base"); };
  $("ed-exportar").onclick = () => { if (ocupado || !p) return; parar(); ocupado = true; botoes(); resposta(""); C.enviar("editor_exportar"); };
  $("ed-volume").oninput = () => { $("ed-volume-valor").textContent = $("ed-volume").value + "%"; if (sons[somEscolhido]) sons[somEscolhido].volume = Math.min(1, $("ed-volume").value / 100); };
  $("ed-volume").onchange = () => { if (somEscolhido >= 0) C.enviar("editor_som", { i: somEscolhido, volume: $("ed-volume").value / 100 }); };
  $("ed-mudo").onclick = () => { if (somEscolhido >= 0) C.enviar("editor_som", { i: somEscolhido, mudo: !p.som[somEscolhido].mudo }); };
  $("ed-apagar-som").onclick = () => { if (somEscolhido >= 0) { const i = somEscolhido; somEscolhido = -1; C.enviar("editor_som", { i: i, apagar: true }); } };
  const trilhas = $("ed-trilhas");
  const buscar = e => { const faixa = $("ed-imagem").getBoundingClientRect(); irPara((e.clientX - faixa.left) / faixa.width * dur); botoes(); };
  let buscando = false;
  trilhas.addEventListener("pointerdown", e => { if (!p || e.target.closest(".ed-clipe.som")) return; buscando = true; trilhas.setPointerCapture(e.pointerId); buscar(e); });
  trilhas.addEventListener("pointermove", e => { if (buscando) buscar(e); });
  trilhas.addEventListener("pointerup", () => { buscando = false; });
  document.addEventListener("keydown", e => {
    if ($("editor").hidden || !p || /INPUT|TEXTAREA|SELECT/.test((e.target.tagName || ""))) return;
    if (e.key === " ") { e.preventDefault(); $("ed-tocar").click(); }
    else if (e.key === "ArrowLeft") { e.preventDefault(); irPara(t - (e.shiftKey ? 1 : 1 / (p.fps || 24))); botoes(); }
    else if (e.key === "ArrowRight") { e.preventDefault(); irPara(t + (e.shiftKey ? 1 : 1 / (p.fps || 24))); botoes(); }
    else if (e.key.toLowerCase() === "i") { marcaA = t; marcas(); } else if (e.key.toLowerCase() === "o") { marcaB = t; marcas(); }
  });

  if (!C.ponteReal && new URLSearchParams(location.search).get("aba") === "editor") setTimeout(() => {      // demonstração
    $("visor").hidden = false; $("visor-titulo").textContent = "ela olha por cima do ombro"; $("visor-detalhe").textContent = "#41 · Estender · 18 s";
    C.receptores.editor_projeto({ projeto: { id: "p1", nome: "00041-estender", fps: 24, imagem: [{ arquivo: "fonte1.mp4", ini: 0, fim: 7 }, { arquivo: "fonte1.mp4", ini: 9, fim: 18 }, { arquivo: "fonte2.mp4", ini: 16, fim: 22 }],
      som: [{ arquivo: "fonte1.mp4", ini: 0, fim: 18, pos: 0, volume: 1, mudo: false, gerado: false }, { arquivo: "fonte2.mp4", ini: 16, fim: 22, pos: 16, volume: 0.6, mudo: false, gerado: true }] },
      urls: {}, duracao_imagem: 22, duracao: 22, pode_desfazer: true, ffmpeg: true, na_base: true });
    marcaA = 3.2; marcaB = 5.6; t = 9.4; somEscolhido = 1; desenhar();
  }, 80);
})();
