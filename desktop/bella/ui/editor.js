/* Solo Camarim — editor de vídeo com linha do tempo livre, DENTRO do visualizador que já existe.
   O botão "Editar" de um vídeo transforma a mesma janela no editor: player em cima, as linhas embaixo (Vídeo 2, que
   cobre o Vídeo 1, e duas de som) e os botões; "Voltar" retorna ao modo de visualização.
   Cada trecho fica onde for solto: pode haver espaço vazio entre dois trechos, e outros vídeos entram no projeto.
   Quem guarda o projeto, corta e renderiza é o C# (Editor.cs, com o FFmpeg). Aqui se desenha e se toca a prévia:
   um <video> mudo por linha de vídeo e um <audio> por clipe de som, presos ao mesmo relógio.

   tela → C#  {acao: "editor_abrir" (origem) | "editor_cortar" (a, b, imagem, som) | "editor_fatiar" (t, imagem, som)
                     | "editor_mover_imagem" (i, pos, trilha, ima) | "editor_mover_som" (i, pos, trilha)
                     | "editor_aparar" (trilha, i, ini, fim, pos) | "editor_fechar_espaco" (trilha, t, som) | "editor_importar"
                     | "editor_gerar" (trilha, a, texto, modo, duracao) | "editor_esquecer" (id)
                     | "editor_imagem_espaco" (trilha, a) | "editor_imagem_tirar" (trilha, a)
                     | "editor_importar" (t) | "editor_misturar" (i, opacidade)
                     | "editor_capturar" (t; com x, y, w, h de 0 a 1: só esse pedaço do quadro, a tesoura)
                     | "editor_captura_tirar" (i) | "editor_casal" (trilha, a, texto)
                     | "editor_som" (i, volume, mudo, apagar) | "editor_desfazer" | "editor_base" | "editor_exportar"}
   C# → tela  {tipo: "editor_projeto" | "editor_progresso" | "editor_resposta"} */
(function () {
  "use strict";
  const C = window.camarim;
  if (!C || C.mini) return;
  const $ = id => document.getElementById(id);
  const el = (tag, classe, texto) => { const e = document.createElement(tag); if (classe) e.className = classe; if (texto != null) e.textContent = texto; return e; };

  let p = null, urls = {}, durImagem = 0, dur = 0;
  let escala = 1;             // segundos que cabem na largura das linhas: um pouco além do fim, para ter onde soltar um trecho
  let t = 0, tocando = false, relogio = 0, quadro = 0;
  let marcaA = null, marcaB = null, somEscolhido = -1, imagemEscolhida = -1, ocupado = false, arrasto = null;
  let espaco = null;          // o espaço vazio escolhido: {trilha, a, b, fim} (fim: depois do último trecho da linha)
  const faixaV = k => $(k ? "ed-imagem-1" : "ed-imagem"), faixaS = k => $(k ? "ed-som-1" : "ed-som");
  const vid = k => $(k ? "ed-video-1" : "ed-video");
  const sons = [];            // um <audio> por clipe de som

  const fmt = s => { s = Math.max(0, s); const m = Math.floor(s / 60); return m + ":" + (s - m * 60).toFixed(1).padStart(4, "0"); };
  const video = () => $("ed-video");
  function resposta(texto, classe) { const r = $("ed-resposta"); r.hidden = !texto; r.textContent = texto || ""; r.className = "est-resposta" + (classe ? " " + classe : ""); }

  // ── Prévia: o relógio manda; a imagem e os sons correm atrás dele ──
  function clipeEm(k, tempo) {
    for (const c of p.imagem) { if ((c.trilha ? 1 : 0) === k && tempo >= c.pos && tempo < c.pos + (c.fim - c.ini)) return { c: c, dentro: c.ini + (tempo - c.pos) }; }
    return null;
  }
  // Os espaços vazios de uma linha de vídeo: na de baixo, também o que fica antes do primeiro trecho e, depois do
  // último, o "fim da linha" (um espaço aberto, onde dá para continuar o vídeo).
  function espacos(k) {
    const r = []; let s = 0, primeiro = true;
    p.imagem.filter(c => (c.trilha ? 1 : 0) === k).sort((x, y) => x.pos - y.pos).forEach(c => {
      if (c.pos - s >= 0.04 && !(k && primeiro)) r.push({ trilha: k, a: s, b: c.pos });
      s = Math.max(s, c.pos + (c.fim - c.ini)); primeiro = false;
    });
    if (!primeiro && escala - s > 0.3) r.push({ trilha: k, a: s, b: escala, fim: true });
    return r;
  }
  const imagemDe = (k, a) => (p.imagens || []).find(x => x.trilha === k && Math.abs(x.a - a) < 0.05);
  // O trecho que está sendo gerado para o espaço que começa em `a` da linha `k` (ou undefined).
  const pedidoDe = (k, a) => (p.pendentes || []).find(x => x.trilha === k && Math.abs(x.a - a) < 0.05);
  const vizinhos = v => ({ antes: p.imagem.some(c => (c.trilha ? 1 : 0) === v.trilha && Math.abs(c.pos + c.fim - c.ini - v.a) < 0.05), depois: p.imagem.some(c => (c.trilha ? 1 : 0) === v.trilha && Math.abs(c.pos - v.b) < 0.05) });
  function sincronizar(forcar) {
    const tempo = t >= durImagem && t - durImagem < 0.03 ? Math.max(0, durImagem - 0.02) : t;      // no fim exato, o último quadro; depois dele, preto
    for (let k = 0; k < 2; k++) {
      const v = vid(k), alvo = clipeEm(k, tempo), url = alvo && urls[alvo.c.arquivo];
      if (alvo && url) {
        let pular = forcar;
        if (v.dataset.arquivo !== url) { v.dataset.arquivo = url; v.src = url; pular = true; }
        if (pular || Math.abs(v.currentTime - alvo.dentro) > (tocando ? 0.3 : 0.04)) { try { v.currentTime = alvo.dentro; } catch (e) { } }
        if (tocando && t < durImagem) { if (v.paused) v.play().catch(() => { }); } else if (!v.paused) v.pause();
      } else if (!v.paused) v.pause();
      if (k && alvo) v.style.opacity = alvo.c.opacidade > 0 && alvo.c.opacidade < 1 ? alvo.c.opacidade : 1;      // a mistura do trecho de cima
      if (k) v.hidden = !alvo; else v.classList.toggle("vazio", !alvo);      // a linha de cima cobre a de baixo; espaço vazio é preto
    }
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
  const pct = s => (escala > 0 ? Math.max(0, Math.min(100, s / escala * 100)) : 0) + "%";
  function agulha() {
    $("ed-agulha").style.left = pct(t);
    $("ed-tempo").textContent = fmt(t) + " / " + fmt(dur);
  }
  function marcas() {
    const m = $("ed-marca"), tem = marcaA != null && marcaB != null && Math.abs(marcaB - marcaA) > 0.03;
    const a = tem ? Math.min(marcaA, marcaB) : 0, b = tem ? Math.max(marcaA, marcaB) : 0;
    m.hidden = !tem; if (tem) { m.style.left = pct(a); m.style.width = (escala > 0 ? (b - a) / escala * 100 : 0) + "%"; }
    $("ed-marca-a").hidden = marcaA == null; if (marcaA != null) $("ed-marca-a").style.left = pct(marcaA);
    $("ed-marca-b").hidden = marcaB == null; if (marcaB != null) $("ed-marca-b").style.left = pct(marcaB);
    $("ed-marcas-texto").textContent = marcaA == null && marcaB == null ? "Com a mão: arraste as bordas de um trecho para encurtar ou esticar, e o meio para mudar de lugar ou de linha (ele fica onde for solto). Fatiar divide no ponto atual; Cortar tira o que está entre as marcas e encosta o resto."
      : "Início " + (marcaA == null ? "?" : fmt(marcaA)) + " · fim " + (marcaB == null ? "?" : fmt(marcaB)) + (tem ? " · " + (b - a).toFixed(1) + " s serão removidos" : "");
    botoes();
  }
  function botoes() {
    const tem = marcaA != null && marcaB != null && Math.abs(marcaB - marcaA) > 0.03, alvo = $("ed-alvo-imagem").checked || $("ed-alvo-som").checked;
    $("ed-cortar").disabled = ocupado || !tem || !alvo;
    $("ed-fatiar").disabled = ocupado || !alvo || !p;
    $("ed-importar").disabled = ocupado || !(p && p._ffmpeg);
    $("ed-capturar").disabled = ocupado || !(p && p._ffmpeg) || ((p && p.capturas) || []).length >= 2;
    $("ed-recortar").disabled = $("ed-capturar").disabled;
    $("ed-aparar-inicio").disabled = ocupado || !alvo || t < 0.05;
    $("ed-aparar-fim").disabled = ocupado || !alvo || t > dur - 0.05;
    $("ed-desfazer").disabled = ocupado || !(p && p._desfazer);
    $("ed-base").disabled = ocupado || !(p && p._ffmpeg);
    $("ed-exportar").disabled = ocupado || !(p && p._ffmpeg);
    $("ed-finalizar").disabled = ocupado || !(p && p._ffmpeg);
    $("ed-rascunhos-abrir").disabled = ocupado;
  }
  // Um trecho numa linha. Com a mão: as bordas encurtam ou esticam (até onde o vídeo original vai) e o meio muda de
  // lugar ou de linha. O trecho fica onde for solto; na mesma linha de vídeo, dois trechos não se sobrepõem.
  const larg = seg => (escala > 0 ? Math.max(0, seg) / escala * 100 : 0) + "%";
  function bloco(trilha, c, i) {
    const eSom = trilha === "som", len = c.fim - c.ini, linha = c.trilha ? 1 : 0, inicio = c.pos;
    const linhas = eSom ? [faixaS(0), faixaS(1)] : [faixaV(0), faixaV(1)], faixa = linhas[linha];
    const escolhido = eSom ? i === somEscolhido : i === imagemEscolhida;
    const rotulo = eSom ? (c.gerado ? "som gerado · " : "") + len.toFixed(1) + " s" + (c.mudo ? " · mudo" : c.volume !== 1 ? " · " + Math.round(c.volume * 100) + "%" : "") : (c.nuvem ? "☁ " : "") + len.toFixed(1) + " s";
    const b = el("div", "ed-clipe " + trilha + (eSom ? (c.gerado ? " gerado" : "") + (c.mudo ? " mudo" : "") : (linha ? " cima" : c.arquivo !== "fonte1.mp4" ? " novo" : "")) + (escolhido ? " escolhido" : ""));
    const texto = el("span", "ed-rotulo", rotulo), esq = el("i", "ed-alca esq"), dir = el("i", "ed-alca dir");
    esq.title = "Arraste para encurtar ou esticar o começo"; dir.title = "Arraste para encurtar ou esticar o fim";
    b.append(esq, texto, dir);
    b.style.left = pct(inicio); b.style.width = larg(len); b.dataset.i = i;
    b.title = (eSom ? "Som" + (c.gerado ? " gerado pela continuação" : " do projeto") : "Vídeo " + (linha + 1)) + " · " + fmt(inicio) + " a " + fmt(inicio + len) + " · arraste as bordas para encurtar, o meio para mover";
    const fonte = (p.fontes && p.fontes[c.arquivo] && p.fontes[c.arquivo].duracao) || c.fim;
    const soltar = () => linhas.forEach(f => f.classList.remove("alvo"));
    b.addEventListener("pointerdown", e => {
      if (ocupado || !p) return; e.stopPropagation(); e.preventDefault(); e.target.setPointerCapture(e.pointerId); parar();
      arrasto = { trilha: trilha, i: i, modo: e.target === esq ? "esq" : e.target === dir ? "dir" : "corpo", x: e.clientX, largura: faixa.clientWidth, ini: c.ini, fim: c.fim, pos: inicio, linha: linha, moveu: false };
    });
    b.addEventListener("pointermove", e => {
      const a = arrasto; if (!a || a.i !== i || a.trilha !== trilha) return;
      const d = (e.clientX - a.x) / a.largura * escala; if (Math.abs(e.clientX - a.x) > 3) a.moveu = true;
      if (a.modo === "corpo") {                         // de que linha o ponteiro está em cima
        linhas.forEach((f, k) => { const r = f.getBoundingClientRect(); if (e.clientY >= r.top - 3 && e.clientY <= r.bottom + 3) a.linha = k; });
        if (a.linha !== linha) a.moveu = true;
        linhas.forEach((f, k) => f.classList.toggle("alvo", a.moveu && k === a.linha && k !== linha));
      }
      if (!a.moveu) return;
      if (a.modo === "esq") {
        a.novoIni = Math.max(0, Math.min(a.fim - 0.1, a.ini + d)); a.novoPos = Math.max(0, a.pos + (a.novoIni - a.ini));
        b.style.left = pct(a.novoPos); b.style.width = larg(a.fim - a.novoIni); texto.textContent = (a.fim - a.novoIni).toFixed(1) + " s";
      } else if (a.modo === "dir") {
        a.novoFim = Math.max(a.ini + 0.1, Math.min(fonte, a.fim + d)); b.style.width = larg(a.novoFim - a.ini); texto.textContent = (a.novoFim - a.ini).toFixed(1) + " s";
      } else { a.novaPos = Math.max(0, a.pos + d); b.style.left = pct(a.novaPos); b.classList.add("arrastando"); }
    });
    b.addEventListener("pointerup", e => {
      const a = arrasto; arrasto = null; b.classList.remove("arrastando"); soltar(); if (!a) return;
      if (!a.moveu) {                                  // foi só um clique: escolhe o trecho (e, na imagem, leva a agulha até ali)
        if (a.modo !== "corpo") return;
        espaco = null;
        if (eSom) { somEscolhido = somEscolhido === i ? -1 : i; imagemEscolhida = -1; }
        else { imagemEscolhida = imagemEscolhida === i ? -1 : i; somEscolhido = -1; const r = faixa.getBoundingClientRect(); t = Math.max(0, Math.min(dur, (e.clientX - r.left) / r.width * escala)); sincronizar(true); }
        return desenhar();
      }
      if (a.modo === "corpo") {
        const pos = a.novaPos != null ? a.novaPos : a.pos;
        imagemEscolhida = -1; somEscolhido = -1; espaco = null;      // a ordem dos trechos pode mudar: a escolha não vale mais
        if (eSom) return C.enviar("editor_mover_som", { i: i, pos: pos, trilha: a.linha });
        return C.enviar("editor_mover_imagem", { i: i, pos: pos, trilha: a.linha, ima: 8 / a.largura * escala });
      }
      C.enviar("editor_aparar", { trilha: trilha, i: i, ini: a.novoIni != null ? a.novoIni : a.ini, fim: a.novoFim != null ? a.novoFim : a.fim, pos: a.novoPos != null ? a.novoPos : a.pos });
    });
    b.addEventListener("pointercancel", () => { arrasto = null; soltar(); desenhar(); });
    return b;
  }
  // O trecho que está sendo gerado mostra o andamento real (a fila do Estúdio traz pedaço, passo e o que falta).
  const andamentoDoPedido = pedido => C.andamentoDe && C.andamentoDe((C.filaAgora || {})[pedido.id]);
  function rotuloDoPedido(pedido) {
    const a = andamentoDoPedido(pedido);
    return (pedido.destino === "nuvem" ? "☁ " : "") + (pedido.modo === "casal" ? "juntando o casal #" : "gerando #") + pedido.id + (a ? " · " + a.porcento + "%" : "…");
  }
  const dicaDoPedido = pedido => { const a = andamentoDoPedido(pedido); return a ? " · " + a.texto : ""; };
  function marcarAndamento(e, pedido) {
    const a = andamentoDoPedido(pedido);
    e.classList.toggle("silencio", !!a && a.alerta === "silencio"); e.classList.toggle("parado", !!a && a.alerta === "parado");
  }
  // a cada consulta da fila: só o texto dos trechos em geração muda (nada é redesenhado, o arrasto não é interrompido)
  C.aoAndamento = () => {
    if (!p) return;
    document.querySelectorAll(".ed-espaco.gerando[data-pedido]").forEach(e => {
      const pedido = (p.pendentes || []).find(x => String(x.id) === e.dataset.pedido);
      if (!pedido) return;
      const texto = rotuloDoPedido(pedido);
      if (e.textContent !== texto) e.textContent = texto;
      e.title = (e.dataset.dica || "") + " · o trecho #" + pedido.id + " está sendo gerado" + dicaDoPedido(pedido);
      marcarAndamento(e, pedido);
    });
  };
  function desenhar() {
    for (let k = 0; k < 2; k++) { faixaV(k).replaceChildren(); faixaS(k).replaceChildren(); }
    p.imagem.forEach((c, i) => faixaV(c.trilha ? 1 : 0).appendChild(bloco("imagem", c, i)));
    for (let k = 0; k < 2; k++) espacos(k).forEach(v => {
      const pedido = pedidoDe(k, v.a), foto = imagemDe(k, v.a), marcado = espaco && espaco.trilha === k && Math.abs(espaco.a - v.a) < 0.02;
      if (v.fim && !pedido && !marcado && k) return;                 // o fim da linha de cima só aparece se estiver em uso
      const e = el("div", "ed-espaco" + (v.fim ? " fim" : "") + (pedido ? " gerando" : "") + (foto && urls[foto.arquivo] ? " com-imagem" : "") + (marcado ? " escolhido" : ""),
        pedido ? rotuloDoPedido(pedido) : v.fim ? "+ continuar daqui" : (v.b - v.a).toFixed(1) + " s vazio");
      if (pedido) { e.dataset.pedido = pedido.id; marcarAndamento(e, pedido); }
      const fimVisto = pedido && v.fim ? Math.min(escala, pedido.b) : v.b;
      e.style.left = pct(v.a); e.style.width = larg(fimVisto - v.a);
      if (foto && urls[foto.arquivo] && !pedido) e.style.backgroundImage = 'linear-gradient(rgba(0,0,0,.45), rgba(0,0,0,.45)), url("' + urls[foto.arquivo] + '")';
      e.title = (v.fim ? "Fim da linha" : "Espaço vazio · " + fmt(v.a) + " a " + fmt(v.b)) + (pedido ? " · o trecho #" + pedido.id + " está sendo gerado" + dicaDoPedido(pedido) : " · clique para gerar um trecho aqui");
      e.dataset.dica = v.fim ? "Fim da linha" : "Espaço vazio · " + fmt(v.a) + " a " + fmt(v.b);
      e.onclick = () => { espaco = marcado ? null : v; imagemEscolhida = -1; somEscolhido = -1; desenhar(); if (espaco) setTimeout(() => $("ed-gerar-texto").focus(), 0); };
      faixaV(k).appendChild(e);
    });
    if (espaco && !espacos(espaco.trilha).some(v => Math.abs(v.a - espaco.a) < 0.02 && (v.fim ? espaco.fim : Math.abs(v.b - espaco.b) < 0.02))) espaco = null;
    while (sons.length > p.som.length) { const a = sons.pop(); a.pause(); a.removeAttribute("src"); }
    p.som.forEach((c, i) => {
      if (!sons[i]) { sons[i] = new Audio(); sons[i].preload = "auto"; }
      // a chave é o endereço inteiro (com o projeto): todo projeto tem um "fonte1.mp4", e o som de um não pode ficar no outro
      if (sons[i].dataset.arquivo !== urls[c.arquivo]) { sons[i].pause(); sons[i].dataset.arquivo = urls[c.arquivo] || ""; if (urls[c.arquivo]) sons[i].src = urls[c.arquivo]; else sons[i].removeAttribute("src"); }
      faixaS(c.trilha ? 1 : 0).appendChild(bloco("som", c, i));
    });
    if (!p.som.length) faixaS(0).appendChild(el("span", "ed-sem-som", "sem som"));
    if (imagemEscolhida >= p.imagem.length) imagemEscolhida = -1;
    const trecho = p.imagem[imagemEscolhida];
    $("ed-img-painel").hidden = !trecho;
    if (trecho) { $("ed-img-nome").textContent = "Trecho do Vídeo " + (trecho.trilha ? 2 : 1) + " · " + fmt(trecho.pos) + " a " + fmt(trecho.pos + trecho.fim - trecho.ini) + " · " + (trecho.fim - trecho.ini).toFixed(1) + " s"; $("ed-apagar-img").disabled = p.imagem.length < 2;
      const mistura = trecho.opacidade > 0 && trecho.opacidade < 1 ? Math.round(trecho.opacidade * 100) : 100;
      $("ed-mistura-caixa").hidden = !trecho.trilha; $("ed-mistura").value = mistura; $("ed-mistura-valor").textContent = mistura + "%"; }
    desenharCapturas();
    painelDoEspaco();
    const painel = $("ed-som-painel"), c = p.som[somEscolhido];
    painel.hidden = !c;
    if (c) {
      $("ed-som-nome").textContent = (c.gerado ? "Som gerado pela continuação" : "Som do projeto") + " · " + fmt(c.pos) + " a " + fmt(c.pos + c.fim - c.ini);
      $("ed-volume").value = Math.round(c.volume * 100); $("ed-volume-valor").textContent = Math.round(c.volume * 100) + "%";
      $("ed-mudo").textContent = c.mudo ? "Tirar o silêncio" : "Silenciar";
    }
    $("ed-resumo").textContent = "Imagem até " + fmt(durImagem) + " · som até " + fmt(p._durSom) + ((p.pendentes || []).length ? " · " + p.pendentes.length + (p.pendentes.length === 1 ? " trecho sendo gerado" : " trechos sendo gerados") : "") + (p.na_base ? " · já foi para a base" : "") + (p.finalizado ? " · finalizado (#" + p.finalizado + ")" : "") + " · rascunho salvo neste computador";
    agulha(); marcas();
  }

  // ── Quadros capturados (até dois: uma pessoa em cada). Com os dois, o "Juntar casal" aparece na caixinha do espaço ──
  function desenharCapturas() {
    const lista = (p && p.capturas) || [], caixa = $("ed-capturas"), alvo = $("ed-capturas-lista");
    caixa.hidden = !lista.length; alvo.replaceChildren();
    lista.forEach((arquivo, i) => {
      const q = el("span", "ed-captura"), tirar = el("button", null, "×");
      if (urls[arquivo]) q.style.backgroundImage = 'url("' + urls[arquivo] + '")';
      q.title = "Pessoa " + (i + 1) + " do casal (Picture " + (i + 1) + ")";
      tirar.type = "button"; tirar.title = "Tirar este quadro"; tirar.setAttribute("aria-label", "Tirar o quadro da pessoa " + (i + 1));
      tirar.onclick = () => { if (!ocupado && p) C.enviar("editor_captura_tirar", { i: i }); };
      q.append(el("span", null, "Pessoa " + (i + 1)), tirar); alvo.appendChild(q);
    });
    $("ed-capturas-dica").textContent = lista.length < 2 ? "Leve a agulha até a outra pessoa e capture mais um quadro."
      : "Escolha um espaço vazio (ou o fim da linha), escreva a ideia e clique em Juntar casal: a foto dos dois entra no espaço, pronta para Animar.";
  }

  // ── Do C# ──
  C.receptores.editor_projeto = m => {
    ocupado = false;
    const novo = !p || p.id !== m.projeto.id;
    p = m.projeto; urls = m.urls || {}; durImagem = m.duracao_imagem || 0; dur = Math.max(m.duracao || 0, 0.1); escala = dur * 1.1 + 0.5;
    p.imagem.forEach(c => { c.pos = c.pos || 0; c.trilha = c.trilha || 0; });
    if (espaco && espaco.fim) espaco = espacos(espaco.trilha).find(v => v.fim && Math.abs(v.a - espaco.a) < 0.02) || null;
    p._desfazer = !!m.pode_desfazer; p._ffmpeg = !!m.ffmpeg; p.na_base = !!m.na_base;
    p._durSom = p.som.reduce((x, c) => Math.max(x, c.pos + c.fim - c.ini), 0);
    if (somEscolhido >= p.som.length) somEscolhido = -1;
    if (novo) { t = 0; somEscolhido = -1; imagemEscolhida = -1; espaco = null; video().removeAttribute("data-arquivo"); vid(1).removeAttribute("data-arquivo"); vid(1).hidden = true; sons.forEach(a => { a.pause(); a.removeAttribute("src"); a.removeAttribute("data-arquivo"); }); resposta(p._ffmpeg ? "" : "Falta o FFmpeg na pasta do Camarim: dá para cortar e ouvir a prévia, mas não para mandar para a base nem exportar.", p._ffmpeg ? "" : "erro"); }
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
    resposta(m.texto, m.ok ? "" : "erro");
    if (!m.ok) desenhar(); else botoes();       // o que foi arrastado e recusado volta para o lugar
  };

  // ── Da tela ──
  function mostrar(sim) {
    $("visor").classList.toggle("editando", sim);
    $("editor").hidden = !sim; $("visor-midia").hidden = sim; $("visor-acoes").hidden = sim;
    if (sim) { const v = $("visor-midia").querySelector("video"); if (v) v.pause(); }
  }
  function sair() {
    parar(); sons.forEach(a => { a.pause(); }); video().pause(); vid(1).pause();
    p = null; listar(false); confirmar(null); recortar(false); mostrar(false);
  }
  // ── Área de rascunhos: os projetos guardados, cada um separado; abre-se qualquer um a qualquer hora ──
  function listar(sim) { $("editor").classList.toggle("listando", sim); $("ed-rascunhos").hidden = !sim; }
  function confirmar(texto) { $("ed-confirma").hidden = !texto; $("ed-confirma-texto").textContent = texto || ""; }
  function pedirRascunhos() { parar(); listar(true); $("ed-rasc-lista").replaceChildren(el("p", "est-nada", "Procurando os rascunhos…")); C.enviar("editor_rascunhos"); }
  C.abrirRascunhos = () => {                              // pelo Estúdio, sem nenhum vídeo aberto
    $("visor-titulo").textContent = "Rascunhos do editor"; $("visor-detalhe").textContent = ""; $("visor-midia").replaceChildren(); $("visor-acoes").replaceChildren();
    $("visor").hidden = false; p = null; ocupado = false; resposta(""); mostrar(true); pedirRascunhos();
  };
  const dia = s => { const m = /^(\d{4})-(\d\d)-(\d\d)T(\d\d):(\d\d)/.exec(s || ""); return m ? m[3] + "/" + m[2] + " " + m[4] + ":" + m[5] : ""; };
  // a miniatura de cada rascunho é um quadro do primeiro trecho: o vídeo só carrega quando a linha aparece na rolagem
  let olhoCapas = null;
  function capaRascunho(r) {
    const caixa = el("div", "ed-rasc-capa");
    if (!r.capa) { caixa.classList.add("sem"); return caixa; }
    const v = el("video"); v.muted = true; v.preload = "metadata"; v.playsInline = true; v.tabIndex = -1;
    v.dataset.src = r.capa + "#t=" + Math.max(0.05, Number(r.capa_t || 0) + 0.1).toFixed(2);
    v.onerror = () => { v.remove(); caixa.classList.add("sem"); };
    caixa.appendChild(v); olhoCapas.observe(v);
    return caixa;
  }
  C.receptores.editor_rascunhos = m => {
    const lista = $("ed-rasc-lista"); lista.replaceChildren();
    if (olhoCapas) olhoCapas.disconnect();
    olhoCapas = new IntersectionObserver(vistos => vistos.forEach(e => {
      if (!e.isIntersecting) return;
      olhoCapas.unobserve(e.target); e.target.src = e.target.dataset.src;
    }), { root: lista, rootMargin: "200px 0px" });
    if (!(m.itens || []).length) { lista.appendChild(el("p", "est-nada", "Nenhum rascunho ainda. Abra um vídeo no editor e corte, mande para a base ou mexa no som: ele passa a aparecer aqui.")); return; }
    m.itens.forEach(r => {
      const linha = el("div", "ed-rasc" + (r.aberto ? " aberto" : "")), texto = el("div", "ed-rasc-texto"), botoesLinha = el("div", "ed-rasc-botoes");
      const nome = el("b", null, r.nome || "projeto");
      if (r.finalizado) nome.appendChild(el("i", "ed-rasc-selo final", "finalizado #" + r.finalizado));
      else nome.appendChild(el("i", "ed-rasc-selo", "rascunho"));
      texto.append(nome, el("small", null, "Imagem " + fmt(r.imagem_s) + " em " + r.trechos + (r.trechos === 1 ? " trecho" : " trechos")
        + (r.sobra_s > 0.2 ? " · " + r.sobra_s.toFixed(1).replace(".", ",") + " s de som esperando imagem" : "") + (r.base ? " · base #" + r.base : "") + (r.alterado ? " · mexido em " + dia(r.alterado) : "")));
      const abrir = el("button", "btn mini pri", r.aberto ? "Voltar a ele" : "Abrir"); abrir.type = "button";
      abrir.onclick = () => { $("visor-titulo").textContent = r.nome || "Projeto"; $("visor-detalhe").textContent = "Rascunho do editor"; listar(false); if (r.aberto && p) return; p = null; $("ed-resumo").textContent = "Abrindo…"; C.enviar("editor_abrir_projeto", { id: r.id }); };
      const apagar = el("button", "btn mini perigo", "Apagar"); apagar.type = "button"; apagar.title = "Apaga o rascunho deste computador. Os vídeos que já foram para o servidor continuam lá.";
      apagar.onclick = () => {
        if (apagar.dataset.certo !== "1") { apagar.dataset.certo = "1"; apagar.textContent = "Apagar mesmo?"; setTimeout(() => { apagar.dataset.certo = ""; apagar.textContent = "Apagar"; }, 4000); return; }
        if (r.aberto) { parar(); sons.forEach(a => { a.pause(); a.removeAttribute("src"); a.removeAttribute("data-arquivo"); }); [video(), vid(1)].forEach(v => { v.pause(); v.removeAttribute("src"); v.removeAttribute("data-arquivo"); v.load(); }); p = null; }
        lista.replaceChildren(el("p", "est-nada", "Apagando…")); C.enviar("editor_apagar", { id: r.id });
      };
      botoesLinha.append(abrir, apagar); const capa = capaRascunho(r); capa.title = "Abrir este rascunho"; capa.onclick = () => abrir.click();
      linha.append(capa, texto, botoesLinha); lista.appendChild(linha);
    });
  };
  C.receptores.editor_confirmar_final = m => {
    ocupado = false; $("ed-progresso").hidden = true; botoes();
    confirmar("Ainda há " + Number(m.sobra).toFixed(1).replace(".", ",") + " s de som sem imagem. Dá para gerar mais um trecho com o Continuar e usar esse som, ou finalizar agora: o vídeo termina onde a imagem termina e esse pedaço de som fica de fora.");
  };
  C.abrirEditor = origem => {
    p = null; ocupado = false; resposta(""); mostrar(true);
    for (let k = 0; k < 2; k++) { faixaV(k).replaceChildren(); faixaS(k).replaceChildren(); }
    $("ed-som-painel").hidden = true; $("ed-img-painel").hidden = true; $("ed-espaco-painel").hidden = true; $("ed-resumo").textContent = "Abrindo…";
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
  $("ed-fatiar").onclick = () => { if (ocupado || !p) return; parar(); resposta(""); C.enviar("editor_fatiar", { t: t, imagem: $("ed-alvo-imagem").checked, som: $("ed-alvo-som").checked }); };
  $("ed-importar").onclick = () => { if (ocupado || !p) return; parar(); resposta(""); C.enviar("editor_importar", { t: t }); };
  $("ed-mistura").oninput = () => { $("ed-mistura-valor").textContent = $("ed-mistura").value + "%"; vid(1).style.opacity = $("ed-mistura").value / 100; };
  $("ed-mistura").onchange = () => { if (imagemEscolhida >= 0 && !ocupado) C.enviar("editor_misturar", { i: imagemEscolhida, opacidade: $("ed-mistura").value / 100 }); };
  // ── A caixinha do espaço vazio: o texto e os comandos, flutuando em cima do espaço escolhido ──
  for (let s = 3; s <= 15; s++) { const o = el("option", null, s + " s"); o.value = s; if (s === 6) o.selected = true; $("ed-gerar-dur").appendChild(o); }
  function painelDoEspaco() {
    const caixa = $("ed-espaco-painel"); caixa.hidden = !espaco;
    if (!espaco) return;
    const tam = espaco.b - espaco.a, pedido = pedidoDe(espaco.trilha, espaco.a), v = vizinhos(espaco), foto = imagemDe(espaco.trilha, espaco.a);
    const cabe = espaco.fim || (tam >= 2.95 && tam <= 15.5), segundos = espaco.fim ? Number($("ed-gerar-dur").value) : Math.max(3, Math.min(15, Math.round(tam)));
    const texto = $("ed-gerar-texto").value.trim(), livre = !pedido && cabe && !ocupado && p._ffmpeg;
    $("ed-espaco-nome").textContent = espaco.fim ? "Fim do Vídeo " + (espaco.trilha + 1) + " · a partir de " + fmt(espaco.a)
      : "Espaço no Vídeo " + (espaco.trilha + 1) + " · " + fmt(espaco.a) + " a " + fmt(espaco.b) + " · trecho de " + segundos + " s";
    const dica = pedido ? "O trecho #" + pedido.id + " está sendo gerado " + (pedido.destino === "nuvem" ? "na nuvem " : "") + "para este espaço e entra sozinho quando ficar pronto."
      : !cabe ? "O gerador faz trechos de 3 a 15 s: arraste um dos trechos para ajustar este espaço." : "";
    $("ed-espaco-dica").hidden = !dica; $("ed-espaco-dica").textContent = dica;
    $("ed-espaco-campo").hidden = !!dica; $("ed-espaco-comandos").hidden = !!dica;
    const img = $("ed-espaco-imagem"), url = foto && urls[foto.arquivo];
    img.classList.toggle("tem", !!url); img.style.backgroundImage = url ? 'url("' + url + '")' : ""; img.textContent = url ? "" : "+ imagem";
    img.title = url ? "Trocar a imagem deste espaço" : "Carregar uma imagem neste espaço, para animar";
    $("ed-gerar-dur").hidden = !espaco.fim;
    const por = (id, rotulo, pode, porque) => { const b = $(id); b.textContent = rotulo; b.disabled = !livre || !pode; b.title = pode ? porque[0] : porque[1]; };
    por("ed-gerar-continuar", "Continuar", v.antes, ["Segue do último quadro do trecho de antes; a IA decide o que acontece (o texto é só uma ideia)", "Precisa de um trecho antes, nesta linha"]);
    por("ed-gerar-estender", "Estender", v.antes && !!texto, ["Segue do último quadro do trecho de antes e faz o que o texto diz", v.antes ? "Escreva o que acontece" : "Precisa de um trecho antes, nesta linha"]);
    por("ed-gerar-corte", "Corte", v.antes, ["Corte de câmera: a mesma cena do último quadro do trecho de antes, vista de outro ângulo; a IA escolhe a câmera (o texto é só uma ideia). São duas etapas: a câmera nova e o trecho", "Precisa de um trecho antes, nesta linha"]);
    // Juntar casal: os dois quadros capturados viram uma foto só, que entra neste espaço para ser animada
    const casal = $("ed-gerar-casal"), dois = (p.capturas || []).length >= 2;
    casal.hidden = !dois; casal.disabled = !dois || !!pedido || ocupado || !p._ffmpeg;
    casal.title = "Junta as pessoas dos dois quadros capturados numa foto nova, que entra neste espaço para animar. O texto é a ideia: a IA monta o prompt";
    por("ed-gerar-animar", "Animar", !!foto && !!texto, ["Anima a imagem carregada, fazendo o que o texto diz", foto ? "Escreva o que acontece" : "Carregue antes uma imagem (o quadro “+ imagem”)"]);
    por("ed-gerar", "Ligar", !espaco.fim && v.antes && v.depois, ["Gera o vídeo que vai do último quadro do trecho de antes ao primeiro do de depois", "Precisa de um trecho antes e outro depois, nesta linha"]);
    $("ed-gerar").hidden = !!espaco.fim;
    $("ed-esquecer").hidden = !pedido; $("ed-imagem-tirar").hidden = !foto || !!pedido; $("ed-fechar-espaco").hidden = !!espaco.fim;
    // em cima do espaço escolhido, sem sair da área das linhas
    const tr = $("ed-trilhas"), faixa = faixaV(espaco.trilha), fimVisto = espaco.fim ? escala : espaco.b;
    const centro = faixa.offsetLeft + ((espaco.a + fimVisto) / 2) / escala * faixa.clientWidth, largura = caixa.offsetWidth || 430;
    const esquerda = Math.max(4, Math.min(tr.clientWidth - largura - 4, centro - largura / 2));
    caixa.style.left = esquerda + "px"; caixa.style.bottom = (tr.clientHeight - faixa.offsetTop + 10) + "px";
    caixa.style.setProperty("--seta", Math.max(18, Math.min(largura - 18, centro - esquerda)) + "px");
  }
  const gerar = modo => {
    if (ocupado || !p || !espaco) return; parar(); ocupado = true; botoes(); resposta("");
    C.enviar("editor_gerar", { trilha: espaco.trilha, a: espaco.a, texto: $("ed-gerar-texto").value, modo: modo, duracao: Number($("ed-gerar-dur").value), destino: C.onde ? C.onde.paraEnviar() : null, lugar: C.onde ? C.onde.valor() : null });
    $("ed-gerar-texto").value = ""; painelDoEspaco();
  };
  $("ed-gerar").onclick = () => gerar("ligar");
  $("ed-gerar-continuar").onclick = () => gerar("continuar");
  $("ed-gerar-estender").onclick = () => gerar("estender");
  $("ed-gerar-animar").onclick = () => gerar("animar");
  $("ed-gerar-corte").onclick = () => gerar("corte");
  $("ed-gerar-casal").onclick = () => {
    if (ocupado || !p || !espaco) return; parar(); ocupado = true; botoes(); resposta("");
    C.enviar("editor_casal", { trilha: espaco.trilha, a: espaco.a, texto: $("ed-gerar-texto").value, destino: C.onde ? C.onde.paraEnviar() : null, lugar: C.onde ? C.onde.valor() : null });
    $("ed-gerar-texto").value = ""; painelDoEspaco();
  };
  $("ed-capturar").onclick = () => { if (ocupado || !p) return; recortar(false); parar(); resposta(""); C.enviar("editor_capturar", { t: t }); };
  // ── A tesoura: recorta só um personagem do quadro que está na tela. Arrasta-se um retângulo em cima do vídeo; o C#
  //    tira o pedaço do próprio arquivo do vídeo, na resolução original (não é um print da tela) ──
  let arrastoRecorte = null;
  const palco = $("ed-recorte").parentNode;
  const videoVisivel = () => { const cima = vid(1); return !cima.hidden && cima.videoWidth ? cima : video(); };
  function areaDoVideo() {            // o retângulo que a imagem ocupa dentro do palco (o vídeo é ajustado sem deformar)
    const v = videoVisivel(), fora = palco.getBoundingClientRect(), r = v.getBoundingClientRect();
    if (!v.videoWidth || !v.videoHeight || !r.width || v.classList.contains("vazio")) return null;
    const k = Math.min(r.width / v.videoWidth, r.height / v.videoHeight), w = v.videoWidth * k, h = v.videoHeight * k;
    return { x: r.left - fora.left + (r.width - w) / 2, y: r.top - fora.top + (r.height - h) / 2, w: w, h: h };
  }
  function recortar(sim) {
    arrastoRecorte = null; $("ed-recorte-area").hidden = true;
    $("ed-recorte").hidden = !sim; $("ed-recortar").classList.toggle("ativo", !!sim);
  }
  const noVideo = (e, area) => {      // o ponteiro, preso dentro da imagem do vídeo, em px do palco
    const fora = palco.getBoundingClientRect();
    return { x: Math.max(area.x, Math.min(area.x + area.w, e.clientX - fora.left)), y: Math.max(area.y, Math.min(area.y + area.h, e.clientY - fora.top)) };
  };
  $("ed-recortar").onclick = () => {
    if (ocupado || !p) return;
    if (!$("ed-recorte").hidden) return recortar(false);
    parar(); resposta("");
    if (!areaDoVideo()) return resposta("Leve a agulha para dentro de um trecho de vídeo antes de recortar.", "erro");
    recortar(true);
  };
  $("ed-recorte").addEventListener("pointerdown", e => {
    const area = areaDoVideo(); if (!area) return recortar(false);
    e.preventDefault(); $("ed-recorte").setPointerCapture(e.pointerId);
    arrastoRecorte = { area: area, a: noVideo(e, area) };
  });
  $("ed-recorte").addEventListener("pointermove", e => {
    const r = arrastoRecorte; if (!r) return;
    const b = noVideo(e, r.area), marca = $("ed-recorte-area");
    marca.hidden = false;
    marca.style.left = Math.min(r.a.x, b.x) + "px"; marca.style.top = Math.min(r.a.y, b.y) + "px";
    marca.style.width = Math.abs(b.x - r.a.x) + "px"; marca.style.height = Math.abs(b.y - r.a.y) + "px";
  });
  $("ed-recorte").addEventListener("pointerup", e => {
    const r = arrastoRecorte; if (!r) return;
    const b = noVideo(e, r.area), area = r.area;
    const x = (Math.min(r.a.x, b.x) - area.x) / area.w, y = (Math.min(r.a.y, b.y) - area.y) / area.h;
    const w = Math.abs(b.x - r.a.x) / area.w, h = Math.abs(b.y - r.a.y) / area.h;
    recortar(false);
    if (w < 0.04 || h < 0.04) return resposta("Arraste um retângulo maior em volta do personagem.", "erro");
    C.enviar("editor_capturar", { t: t, x: x, y: y, w: w, h: h });
  });
  $("ed-recorte").addEventListener("pointercancel", () => recortar(false));
  $("ed-gerar-texto").addEventListener("input", painelDoEspaco);
  $("ed-gerar-dur").addEventListener("change", painelDoEspaco);
  $("ed-gerar-texto").addEventListener("keydown", e => {         // Enter: Estender se há texto; em branco, Continuar
    if (e.key !== "Enter" || e.shiftKey) return; e.preventDefault();
    const alvo = $("ed-gerar-texto").value.trim() ? $("ed-gerar-estender") : $("ed-gerar-continuar"); if (!alvo.disabled) alvo.click();
  });
  $("ed-espaco-fechar").onclick = () => { espaco = null; desenhar(); };
  $("ed-espaco-imagem").onclick = () => { if (ocupado || !p || !espaco) return; C.enviar("editor_imagem_espaco", { trilha: espaco.trilha, a: espaco.a }); };
  $("ed-imagem-tirar").onclick = () => { if (ocupado || !p || !espaco) return; C.enviar("editor_imagem_tirar", { trilha: espaco.trilha, a: espaco.a }); };
  $("ed-esquecer").onclick = () => { if (ocupado || !p || !espaco) return; const pedido = pedidoDe(espaco.trilha, espaco.a); if (pedido) C.enviar("editor_esquecer", { id: pedido.id }); };
  $("ed-fechar-espaco").onclick = () => { if (ocupado || !p || !espaco) return; const v = espaco; espaco = null; parar(); C.enviar("editor_fechar_espaco", { trilha: v.trilha, t: (v.a + v.b) / 2, som: $("ed-alvo-som").checked }); };
  $("ed-alvo-imagem").onchange = botoes; $("ed-alvo-som").onchange = botoes;
  $("ed-voltar").onclick = sair;
  $("ed-rascunhos-abrir").onclick = () => { if (!ocupado) pedirRascunhos(); };
  $("ed-rasc-fechar").onclick = () => { if (p) listar(false); else { sair(); $("visor").hidden = true; } };
  const finalizar = descartar => { if (ocupado || !p) return; parar(); confirmar(null); ocupado = true; botoes(); resposta(""); C.enviar("editor_finalizar", { descartar: descartar }); };
  $("ed-finalizar").onclick = () => finalizar(false);
  $("ed-confirma-sim").onclick = () => finalizar(true);
  $("ed-confirma-nao").onclick = () => confirmar(null);
  $("ed-base").onclick = () => { if (ocupado || !p) return; parar(); ocupado = true; botoes(); resposta(""); C.enviar("editor_base"); };
  $("ed-exportar").onclick = () => { if (ocupado || !p) return; parar(); ocupado = true; botoes(); resposta(""); C.enviar("editor_exportar"); };
  $("ed-volume").oninput = () => { $("ed-volume-valor").textContent = $("ed-volume").value + "%"; if (sons[somEscolhido]) sons[somEscolhido].volume = Math.min(1, $("ed-volume").value / 100); };
  $("ed-volume").onchange = () => { if (somEscolhido >= 0) C.enviar("editor_som", { i: somEscolhido, volume: $("ed-volume").value / 100 }); };
  $("ed-mudo").onclick = () => { if (somEscolhido >= 0) C.enviar("editor_som", { i: somEscolhido, mudo: !p.som[somEscolhido].mudo }); };
  $("ed-apagar-img").onclick = () => { if (imagemEscolhida >= 0 && !ocupado) { const i = imagemEscolhida; imagemEscolhida = -1; parar(); C.enviar("editor_apagar_imagem", { i: i }); } };
  $("ed-apagar-som").onclick = () => { if (somEscolhido >= 0) { const i = somEscolhido; somEscolhido = -1; C.enviar("editor_som", { i: i, apagar: true }); } };
  const trilhas = $("ed-trilhas");
  const buscar = e => { const faixa = $("ed-imagem").getBoundingClientRect(); irPara((e.clientX - faixa.left) / faixa.width * escala); botoes(); };
  let buscando = false;
  trilhas.addEventListener("pointerdown", e => {
    if (!p || e.target.closest(".ed-clipe") || e.target.closest(".ed-flutua")) return;
    // num espaço vazio a agulha vai até o ponto, mas o ponteiro não é capturado: com a captura, o clique iria para a
    // área das linhas e o espaço nunca seria escolhido
    if (e.target.closest(".ed-espaco")) return buscar(e);
    buscando = true; trilhas.setPointerCapture(e.pointerId); buscar(e);
  });
  trilhas.addEventListener("pointermove", e => { if (buscando) buscar(e); });
  trilhas.addEventListener("pointerup", () => { buscando = false; });
  document.addEventListener("keydown", e => {
    if (e.key === "Escape" && !$("editor").hidden && !$("ed-recorte").hidden) { e.preventDefault(); e.stopPropagation(); recortar(false); return; }
    if ($("editor").hidden || !p || /INPUT|TEXTAREA|SELECT/.test((e.target.tagName || ""))) return;
    if ((e.ctrlKey || e.metaKey) && !e.shiftKey && e.key.toLowerCase() === "z") { e.preventDefault(); if (!$("ed-desfazer").disabled) $("ed-desfazer").click(); return; }      // Ctrl + Z desfaz
    if (e.ctrlKey || e.metaKey || e.altKey) return;
    if (e.key === " ") { e.preventDefault(); $("ed-tocar").click(); }
    else if (e.key === "ArrowLeft") { e.preventDefault(); irPara(t - (e.shiftKey ? 1 : 1 / (p.fps || 24))); botoes(); }
    else if (e.key === "ArrowRight") { e.preventDefault(); irPara(t + (e.shiftKey ? 1 : 1 / (p.fps || 24))); botoes(); }
    else if (e.key.toLowerCase() === "i") { marcaA = t; marcas(); } else if (e.key.toLowerCase() === "o") { marcaB = t; marcas(); }
    else if (e.key.toLowerCase() === "s") { if (!$("ed-fatiar").disabled) $("ed-fatiar").click(); }
    else if (e.key === "Delete") { if (imagemEscolhida >= 0 && !$("ed-apagar-img").disabled) $("ed-apagar-img").click(); else if (somEscolhido >= 0) $("ed-apagar-som").click(); }
  });

  if (!C.ponteReal && new URLSearchParams(location.search).get("aba") === "editor") setTimeout(() => {      // demonstração
    $("visor").hidden = false; $("visor-titulo").textContent = "ela olha por cima do ombro"; $("visor-detalhe").textContent = "#41 · Estender · 18 s";
    C.receptores.editor_projeto({ projeto: { id: "p1", nome: "00041-estender", fps: 24, imagem: [{ arquivo: "fonte1.mp4", ini: 0, fim: 7, pos: 0, trilha: 0 }, { arquivo: "fonte1.mp4", ini: 9, fim: 16, pos: 10, trilha: 0 }, { arquivo: "fonte2.mp4", ini: 16, fim: 22, pos: 17, trilha: 0 }, { arquivo: "fonte3.mp4", ini: 0, fim: 4, pos: 4.5, trilha: 1 }],
      som: [{ arquivo: "fonte1.mp4", ini: 0, fim: 18, pos: 0, volume: 1, mudo: false, gerado: false }, { arquivo: "fonte2.mp4", ini: 16, fim: 22, pos: 17, volume: 0.6, mudo: false, gerado: true, trilha: 1 }],
      fontes: { "fonte1.mp4": { duracao: 18 }, "fonte2.mp4": { duracao: 22 }, "fonte3.mp4": { duracao: 4 } } },
      urls: {}, duracao_imagem: 23, duracao: 23, pode_desfazer: true, ffmpeg: true, na_base: true });
    p.pendentes = new URLSearchParams(location.search).get("gerando") ? [{ id: 301, trilha: 0, a: 7, b: 10 }] : [];
    p.capturas = new URLSearchParams(location.search).get("casal") ? ["imagem1.jpg", "imagem2.jpg"] : [];
    marcaA = 3.2; marcaB = 5.6; t = 12.4; espaco = { trilha: 0, a: 7, b: 10 }; desenhar();
  }, 80);
})();
