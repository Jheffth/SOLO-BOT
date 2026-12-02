/* Solo Camarim — Estúdio. A tela não tem a chave: pede pela ponte e o C# (Estudio.cs) fala com o Solo Bot.

   tela → C#  {acao: "estudio_abrir" | "estudio_acao" | "estudio_escolher" | "estudio_soltar" | "estudio_pessoa"
                     | "estudio_pessoa_tirar" | "estudio_video_base" | "estudio_cancelar" | "estudio_autorender"
                     | "estudio_modelo" | "midia_pasta" | "midia_salvar"}
   C# → tela  {tipo: "estudio_estado" | "estudio_midia" | "estudio_resposta" | "estudio_bloqueado" | "estudio_erro"
                     | "estudio_enviando" | "estudio_pessoa_foto"}
   A mídia chega por https://midia.camarim.local/ (a pasta Imagens\Solo Camarim), nunca com a chave na URL. */
(function () {
  "use strict";
  const C = window.camarim;
  if (!C || C.mini) return;
  const $ = id => document.getElementById(id);
  const el = (tag, classe, texto) => { const e = document.createElement(tag); if (classe) e.className = classe; if (texto != null) e.textContent = texto; return e; };

  const ROTULOS = {
    animafoto: "Animar", estender: "Estender", continuar: "Continuar", corte: "Corte de câmera", fotoedit: "Editar foto",
    removeroupa: "Edição", addperson: "Pessoa na foto", entrada: "Pessoa no vídeo", modelo: "Modelo nova", roupa: "Roupa",
    cosplay: "Cosplay", realismo: "Cena", criativo: "Cena criativa", base: "Foto enviada", video_base: "Vídeo enviado",
    quadro_pessoa: "Preparando a pessoa", quadro_corte: "Preparando a câmera", quadro: "Quadro",
    imagem: "Imagem criada", imagem_edit: "Imagem modificada", imagem_anima: "Imagem animada", imagem_foto: "Foto enviada", projeto: "Projeto finalizado"
  };
  const EXIGE_TEXTO = { animafoto: true, estender: true, fotoedit: true };      // Continuar e Corte aceitam vazio
  let estado = null, arquivos = {}, bloqueado = false, esperando = null, catalogo = [], temPessoa = false;
  const desenhado = {};          // o que já está na tela, para não redesenhar (nem reiniciar o vídeo) a cada consulta

  const rotulo = c => ROTULOS[c] || c || "Resultado";
  function tempo(s) {
    if (s == null) return "";
    if (s < 90) return "~" + Math.max(5, Math.round(s / 5) * 5) + " s";
    return "~" + Math.round(s / 60) + " min";
  }
  function quando(iso) {
    if (!iso) return "";
    const d = new Date(iso); if (isNaN(d)) return "";
    return d.toLocaleDateString("pt-BR", { day: "2-digit", month: "2-digit" }) + " " + d.toLocaleTimeString("pt-BR", { hour: "2-digit", minute: "2-digit" });
  }
  function mudou(chave, valor) {
    const s = JSON.stringify(valor);
    if (desenhado[chave] === s) return false;
    desenhado[chave] = s; return true;
  }

  // ── Cartão de mídia e visor (a Galeria usa os mesmos) ──────
  function miniatura(item, url) {
    const caixa = el("div", "midia-thumb");
    if (!url) {
      caixa.classList.add("sem");
      caixa.appendChild(el("span", "est-vazio", item.tem_arquivo ? "Baixando…" : "O arquivo já saiu do servidor"));
      return caixa;
    }
    let midia;
    if (item.tipo === "video") { midia = el("video"); midia.muted = true; midia.preload = "metadata"; midia.playsInline = true; midia.src = url + "#t=0.1"; }
    else { midia = el("img"); midia.loading = "lazy"; midia.decoding = "async"; midia.alt = item.titulo || rotulo(item.comando); midia.src = url; }
    caixa.appendChild(midia);
    caixa.appendChild(el("span", "midia-selo" + (item.tipo === "video" ? " video" : ""), item.tipo === "video" ? "VÍDEO" + (item.video_total ? " · " + item.video_total + " s" : "") : "FOTO"));
    caixa.onclick = () => abrirVisor(item, url);
    return caixa;
  }
  // Botões que, na coluna estreita dos Resultados, aparecem só como ícone (o texto fica no title e no aria-label)
  const ICONES = { "ic-baixar": "M12 4v11m0 0l-4-4m4 4l4-4M5 20h14", "ic-pasta": "M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z" };
  function botao(texto, acao, classe, dica) {
    const b = el("button", "btn mini" + (classe ? " " + classe : "")); b.type = "button"; b.title = dica || texto; b.onclick = acao;
    const icone = (classe || "").split(" ").find(c => ICONES[c]);
    if (icone) {
      const NS = "http://www.w3.org/2000/svg", svg = document.createElementNS(NS, "svg"), traco = document.createElementNS(NS, "path");
      svg.setAttribute("viewBox", "0 0 24 24"); svg.setAttribute("aria-hidden", "true"); traco.setAttribute("d", ICONES[icone]); svg.appendChild(traco);
      b.appendChild(svg); b.setAttribute("aria-label", texto);
    }
    b.appendChild(el("span", null, texto));
    return b;
  }
  function cartao(item, url, extras) {
    const card = el("figure", "midia-card"); card.dataset.id = item.id;
    card.appendChild(miniatura(item, url));
    // trecho de um projeto do editor: ainda não foi entregue (nem chat nem Galeria); a entrega é no Finalizar projeto
    if (item.rascunho) { const selo = card.querySelector(".midia-selo"); if (selo) { selo.textContent = "RASCUNHO"; selo.classList.add("rascunho"); selo.title = "Trecho de um projeto do editor: só é entregue quando o projeto for finalizado"; } }
    const corpo = el("div");
    const info = el("figcaption", "midia-info");
    info.appendChild(el("b", null, item.titulo || rotulo(item.comando)));
    info.appendChild(el("small", null, "#" + item.id + " · " + rotulo(item.comando) + (item.concluido_em ? " · " + quando(item.concluido_em) : "")));
    const acoes = el("div", "midia-acoes");
    if (url) {
      acoes.appendChild(botao("Baixar", () => C.enviar("midia_salvar", { id: item.id }), "ic-baixar", "Baixar: salvar uma cópia em outro lugar"));
      acoes.appendChild(botao("Abrir pasta", () => C.enviar("midia_pasta", { id: item.id }), "ic-pasta", "Abrir pasta: mostra o arquivo em Imagens\\Solo Camarim"));
    }
    (extras || []).forEach(b => acoes.appendChild(b));
    corpo.append(info, acoes); card.appendChild(corpo);
    return card;
  }
  function abrirVisor(item, url, extras) {
    const caixa = $("visor-midia"); caixa.replaceChildren();
    let midia;
    if (item.tipo === "video") { midia = el("video"); midia.controls = true; midia.autoplay = true; midia.loop = true; midia.playsInline = true; midia.src = url; }
    else { midia = el("img"); midia.alt = item.titulo || ""; midia.src = url; }
    caixa.appendChild(midia);
    $("visor-titulo").textContent = item.titulo || rotulo(item.comando);
    $("visor-detalhe").textContent = "#" + item.id + " · " + rotulo(item.comando) + (item.video_total ? " · " + item.video_total + " s" : "") + (item.concluido_em ? " · " + quando(item.concluido_em) : "");
    const acoes = $("visor-acoes"); acoes.replaceChildren();
    const grande = (texto, acao, pri) => { const b = el("button", "btn" + (pri ? " pri" : ""), texto); b.type = "button"; b.onclick = acao; acoes.appendChild(b); };
    if (item.importado) $("visor-detalhe").textContent = "Importado · " + (item.quando || "");
    else {
      grande("Baixar", () => C.enviar("midia_salvar", { id: item.id }));
      grande("Abrir pasta", () => C.enviar("midia_pasta", { id: item.id }));
    }
    (extras || window.camarim.acoesDoVisor && window.camarim.acoesDoVisor(item) || []).forEach(x => grande(x.texto, () => { fecharVisor(); x.acao(); }, x.pri));
    // Vídeos ganham o "Editar": a mesma janela vira o editor de duas trilhas (editor.js)
    if (item.tipo === "video" && C.abrirEditor) grande("Editar", () => C.abrirEditor(item.importado ? "importado:" + item.id : "render:" + item.id));
    if (C.fecharEditor) C.fecharEditor();
    $("visor").hidden = false;
  }
  function fecharVisor() { if ($("visor").hidden) return; if (C.fecharEditor) C.fecharEditor(); $("visor").hidden = true; $("visor-midia").replaceChildren(); }
  C.cartao = cartao; C.abrirVisor = abrirVisor; C.rotulo = rotulo; C.quando = quando; C.botao = botao; C.miniatura = miniatura;
  C.redesenharResultados = () => { if (estado) desenharResultados(); };

  // ── Desenho ────────────────────────────────────────────────
  function avisar(texto, info) {
    const a = $("est-aviso"); a.hidden = !texto; a.textContent = texto || ""; a.classList.toggle("info", !!info);
  }
  function desenharTopo() {
    const m = estado.modelo || {};
    if (m.catalogo) catalogo = m.catalogo;
    if (mudou("modelo", [catalogo, m.id, m.nome])) {
      const sel = $("est-modelo"); sel.replaceChildren();
      const legado = el("option", null, "Bella (Legado)"); legado.value = ""; sel.appendChild(legado);
      let achou = !m.id;
      catalogo.forEach(x => { const o = el("option", null, x.nome); o.value = x.id; sel.appendChild(o); if (x.id === m.id) achou = true; });
      if (!achou) { const o = el("option", null, m.nome || "Modelo"); o.value = m.id; sel.appendChild(o); }
      sel.value = m.id || "";
    }
    $("est-autorender").checked = !!estado.autorender;
    const fila = estado.fila || [], chip = $("est-fila-estado");
    const rodando = fila.find(p => p.status === "rodando");
    const resta = fila.reduce((s, p) => s + (p.restante_s || 0), 0), semPrevisao = fila.some(p => p.restante_s == null);
    chip.classList.toggle("ativa", !!fila.length);
    if (!fila.length) chip.textContent = "Fila vazia";
    else chip.textContent = (rodando ? "Gerando" + (rodando.progresso ? " " + rodando.progresso + "%" : "") : "Aguardando o PC") + " · " + fila.length + " na fila" + (resta && !semPrevisao ? " · " + tempo(resta) : "");
    if (m.erro) avisar(m.erro, true);
    else if (!estado.servidor_pronto) avisar("O servidor está sem RENDER_TOKEN: os pedidos ficam na fila até ele existir.", true);
    else if (!estado.autorender) avisar("O autorender está desligado: ligue a chave ao lado para as ações entrarem na fila.", true);
    else avisar("");
  }
  function desenharBase() {
    const b = estado.base, urlB = b && arquivos[b.id];
    if (mudou("base", [b && b.id, urlB])) {
      const img = $("est-base-img");
      img.hidden = !urlB; if (urlB) img.src = urlB; else img.removeAttribute("src");
      $("est-base-vazio").hidden = !!urlB;
      $("est-base-vazio").textContent = b ? "Baixando a foto…" : "Nenhuma foto base";
      $("est-base-id").textContent = b ? "#" + b.id + " · " + (b.titulo || rotulo(b.comando)) : "";
      img.onclick = () => abrirVisor(b, urlB);
    }
    const v = estado.video_base, urlV = v && arquivos[v.id];
    if (mudou("video", [v && v.id, urlV])) {
      const video = $("est-video");
      video.hidden = !urlV; if (urlV) video.src = urlV; else { video.removeAttribute("src"); video.load(); }
      $("est-video-vazio").hidden = !!urlV;
      $("est-video-vazio").textContent = v ? (v.tem_arquivo ? "Baixando o vídeo…" : "O arquivo saiu do servidor; o PC continua pela cópia dele.") : "Nenhum vídeo base";
      $("est-video-id").textContent = v ? "#" + v.id + (v.video_total ? " · " + v.video_total + " s" : "") : "";
      // o vídeo base atual também abre no editor (a mesma janela do visualizador)
      $("est-rascunhos").onclick = () => { video.pause(); if (C.abrirRascunhos) C.abrirRascunhos(); };
      const editar = $("est-video-editar");
      editar.disabled = !urlV;
      editar.title = !v ? "Não há vídeo base" : urlV ? "Abre o vídeo base no editor de duas trilhas (imagem e som)" : "O vídeo base ainda não está neste computador";
      editar.onclick = () => { if (!urlV) return; video.pause(); abrirVisor(v, urlV); if (C.abrirEditor) C.abrirEditor("render:" + v.id); };
    }
  }
  function desenharFila() {
    const fila = estado.fila || [];
    $("est-fila-conta").textContent = fila.length ? "(" + fila.length + ")" : "";
    if (!mudou("fila", fila)) return;
    const lista = $("est-fila"); lista.replaceChildren();
    if (!fila.length) { lista.appendChild(el("p", "est-nada", "Nada na fila.")); return; }
    fila.forEach((p, i) => {
      const item = el("div", "fila-item " + p.status);
      const topo = el("div", "fila-topo");
      topo.appendChild(el("b", null, "#" + p.id + " · " + rotulo(p.comando) + (p.duracao ? " · " + p.duracao + " s" : "")));
      topo.appendChild(el("span", null, p.status === "rodando" ? (p.progresso || 0) + "%" : i === 0 ? "próximo" : (i + 1) + "º"));
      const barra = el("div", "fila-barra"); const nivel = el("i"); nivel.style.width = (p.status === "rodando" ? p.progresso || 0 : 0) + "%"; barra.appendChild(nivel);
      const pe = el("div", "fila-pe");
      pe.appendChild(el("span", null, p.status === "rodando" ? (p.restante_s != null ? "falta " + tempo(p.restante_s) : "gerando…") : (p.estimado_s != null ? "leva " + tempo(p.estimado_s) : "na fila")));
      pe.appendChild(botao("Cancelar", () => C.enviar("estudio_cancelar", { id: p.id }), null, "Tira este pedido da fila"));
      item.append(topo, el("div", "fila-titulo", p.titulo || ""), barra, pe);
      lista.appendChild(item);
    });
  }
  function desenharResultados() {
    const itens = estado.resultados || [];
    const de_fora = (C.importados || []).slice(0, 6);          // o que foi importado de fora aparece no topo
    if (!mudou("resultados", [itens.map(r => [r.id, arquivos[r.id], r.tem_arquivo]), de_fora.map(i => i.nome)])) return;
    const lista = $("est-resultados"); lista.replaceChildren();
    if (!itens.length && !de_fora.length) { lista.appendChild(el("p", "est-nada", "Os resultados aparecem aqui.")); return; }
    de_fora.forEach(i => lista.appendChild(C.cartaoImportado(i)));
    itens.forEach(r => lista.appendChild(cartao(r, arquivos[r.id])));
  }
  function desenharTempo() {
    const linha = estado.linha_do_tempo || [];
    const pronto = linha.filter(t => t.status === "pronto"), ultimo = pronto[pronto.length - 1];
    $("est-tempo-total").textContent = ultimo && ultimo.video_total ? "o vídeo tem " + ultimo.video_total + " s" + (linha.length > 1 ? " em " + linha.length + " trechos" : "") + " · clique num trecho para continuar dele" : "";
    if (!mudou("tempo", linha)) return;
    const caixa = $("est-trechos"); caixa.replaceChildren();
    if (!linha.length) { caixa.appendChild(el("span", "est-nada", "Sem vídeo base. Anime uma foto para começar.")); return; }
    linha.forEach(t => {
      const b = el("button", "trecho" + (t.base ? " base" : "") + (t.status !== "pronto" ? " aberto" : "")); b.type = "button";
      const topo = el("div", "trecho-topo");
      topo.appendChild(el("b", null, "#" + t.id)); topo.appendChild(el("span", null, (t.duracao ? "+" + t.duracao + " s" : "") + (t.video_total && t.status === "pronto" ? " → " + t.video_total + " s" : "")));
      b.append(topo, el("span", "trecho-nome", rotulo(t.comando) + (t.base ? " · base" : t.status !== "pronto" ? " · na fila" : "")), el("span", "trecho-titulo", t.titulo || ""));
      b.title = t.base ? "Este é o vídeo base: as próximas ações continuam dele" : t.status !== "pronto" ? "Ainda na fila" : "Continuar a partir deste trecho (vira o vídeo base)";
      b.disabled = t.base || t.status !== "pronto";
      b.onclick = () => C.enviar("estudio_video_base", { id: t.id });
      caixa.appendChild(b);
    });
    const marcado = caixa.querySelector(".trecho.base"); if (marcado) marcado.scrollIntoView({ block: "nearest", inline: "nearest" });
  }
  function atualizarBotoes() {
    const vazio = !$("est-texto").value.trim();
    document.querySelectorAll(".est-acao").forEach(b => {
      b.disabled = bloqueado || !!esperando || (EXIGE_TEXTO[b.dataset.comando] && vazio);
      b.classList.toggle("esperando", esperando === b.dataset.comando);
    });
    $("est-pessoa-enviar").disabled = bloqueado || !!esperando || !temPessoa;
  }
  function desenhar() {
    if (!estado) return;
    $("pg-estudio").classList.toggle("est-bloqueado", bloqueado);
    desenharTopo(); desenharBase(); desenharFila(); desenharResultados(); desenharTempo(); atualizarBotoes();
    const d = estado.duracao || { min: 3, max: 15, padrao: 6 }, r = $("est-dur");
    if (mudou("duracao", d)) { r.min = Math.max(3, d.min); r.max = Math.min(15, d.max); r.value = Math.min(r.max, Math.max(r.min, 6)); duracao(); }
  }
  function duracao() {
    const r = $("est-dur"); $("est-dur-valor").textContent = r.value + " s";
    r.style.setProperty("--p", ((r.value - r.min) / (r.max - r.min) * 100) + "%");
  }
  function resposta(texto, classe) {
    const r = $("est-resposta"); r.hidden = !texto; r.textContent = texto || ""; r.className = "est-resposta" + (classe ? " " + classe : "");
  }

  // ── Do C# ──────────────────────────────────────────────────
  C.receptores.estudio_estado = m => {
    estado = m.dados || {}; arquivos = Object.assign({}, arquivos, m.arquivos || {});
    if (bloqueado) { bloqueado = false; }
    desenhar();
    if (C.aoEstado) C.aoEstado(estado);          // a Galeria aproveita a mesma consulta
  };
  C.receptores.estudio_midia = m => {
    arquivos[m.id] = m.url; desenhar();
    if (C.aoChegarMidia) C.aoChegarMidia(m.id, m.url);
  };
  C.receptores.estudio_bloqueado = m => {
    bloqueado = true; estado = estado || {};
    $("pg-estudio").classList.add("est-bloqueado"); $("est-fila-estado").textContent = "Indisponível"; $("est-fila-estado").classList.remove("ativa");
    avisar(m.texto || "O Estúdio não está disponível para esta conta."); atualizarBotoes();
    if (C.aoBloquear) C.aoBloquear(m.texto);
  };
  C.receptores.estudio_erro = m => { if (C.pagina() === "estudio") avisar(m.texto || "Não consegui falar com o Solo Bot."); };
  C.receptores.estudio_enviando = m => { $("est-enviando").hidden = !m.ativo; $("est-enviando").textContent = m.video ? "Enviando o vídeo… (pode levar um minuto)" : "Enviando a foto…"; };
  C.receptores.estudio_pessoa_foto = m => {
    temPessoa = !!m.nome;
    const img = $("est-pessoa-img"); img.hidden = !m.previa; if (m.previa) img.src = m.previa; else img.removeAttribute("src");
    $("est-pessoa-vazio").hidden = !!m.previa;
    $("est-pessoa-nome").textContent = m.nome ? "Foto: " + m.nome : "Arraste a foto da pessoa para o quadro, ou escolha o arquivo.";
    $("est-pessoa-tirar").hidden = !temPessoa; atualizarBotoes();
  };
  C.receptores.estudio_resposta = m => {
    const daqui = ["acao", "pessoa", "base", "arquivo", "estudio_acao", "estudio_pessoa", "estudio_soltar", "estudio_escolher"].includes(m.pedido);
    if (m.pedido === "acao" || m.pedido === "estudio_acao" || m.pedido === "pessoa" || m.pedido === "estudio_pessoa") {
      const era = esperando; esperando = null;
      if (m.ok && era && era !== "pessoa") $("est-texto").value = "";
      if (m.ok && era === "pessoa") $("est-pessoa-texto").value = "";
      atualizarBotoes();
    }
    if (C.pagina() === "estudio" && daqui) resposta(m.texto, m.ok ? "" : "erro");
    else C.toast(m.texto, !m.ok);
    if (C.aoResponder) C.aoResponder(m);
  };

  // ── Da tela ────────────────────────────────────────────────
  function soltar(zona, alvo, descricao) {
    ["dragenter", "dragover"].forEach(n => zona.addEventListener(n, e => { e.preventDefault(); e.stopPropagation(); zona.classList.add("sobre"); }));
    zona.addEventListener("dragleave", () => zona.classList.remove("sobre"));
    zona.addEventListener("drop", e => {
      e.preventDefault(); e.stopPropagation(); zona.classList.remove("sobre");
      const f = e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files[0];
      if (!f) return;
      if (bloqueado) return C.toast("O Estúdio não está disponível para esta conta.", true);
      const msg = { acao: "estudio_soltar", alvo: alvo, descricao: descricao ? descricao() : "" };
      // o caminho do arquivo vai como objeto do WebView2 (a página não enxerga caminhos do disco)
      if (C.ponteReal && window.chrome.webview.postMessageWithAdditionalObjects) window.chrome.webview.postMessageWithAdditionalObjects(msg, [f]);
      else C.toast("Use o botão Escolher para enviar o arquivo.", true);
    });
    zona.addEventListener("keydown", e => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); zona.click(); } });
  }
  function ligar() {
    $("est-modelo").onchange = e => C.enviar("estudio_modelo", { id: e.target.value || null });
    $("est-autorender").onchange = e => C.enviar("estudio_autorender", { ligado: e.target.checked });
    $("est-soltar").onclick = () => C.enviar("estudio_escolher", { alvo: "base", descricao: $("est-descricao").value.trim() });
    soltar($("est-soltar"), "base", () => $("est-descricao").value.trim());
    $("est-pessoa-soltar").onclick = () => C.enviar("estudio_escolher", { alvo: "pessoa" });
    $("est-pessoa-escolher").onclick = () => C.enviar("estudio_escolher", { alvo: "pessoa" });
    soltar($("est-pessoa-soltar"), "pessoa");
    $("est-pessoa-tirar").onclick = () => C.enviar("estudio_pessoa_tirar");
    $("est-pessoa-enviar").onclick = () => {
      if (!temPessoa || esperando) return;
      esperando = "pessoa"; atualizarBotoes(); resposta("Preparando a pessoa… a IA descreve a foto antes de entrar na fila.", "espera");
      C.enviar("estudio_pessoa", { texto: $("est-pessoa-texto").value.trim() });
    };
    $("est-texto").addEventListener("input", atualizarBotoes);
    $("est-dur").addEventListener("input", duracao);
    document.querySelectorAll(".est-acao").forEach(b => b.onclick = () => {
      const comando = b.dataset.comando, texto = $("est-texto").value.trim();
      if (esperando || bloqueado) return;
      if (EXIGE_TEXTO[comando] && !texto) { $("est-texto").focus(); return resposta("Escreva o que deve acontecer. Ex.: " + (comando === "fotoedit" ? "sentada no balcão da cozinha" : "ela vira de costas, a câmera não se move"), "erro"); }
      esperando = comando; atualizarBotoes();
      resposta(comando === "continuar" || comando === "corte" ? "A IA está escrevendo o próximo trecho… pode levar até um minuto." : "Enviando para a fila…", "espera");
      C.enviar("estudio_acao", { comando: comando, texto: texto, duracao: comando === "fotoedit" ? null : Number($("est-dur").value) });
    });
    $("est-pasta").onclick = () => C.enviar("midia_pasta", {});
    document.querySelectorAll("[data-est-aba]").forEach(b => b.onclick = () => {
      document.querySelectorAll("[data-est-aba]").forEach(x => x.setAttribute("aria-selected", String(x === b)));
      $("est-aba-acoes").hidden = b.dataset.estAba !== "acoes"; $("est-aba-story").hidden = b.dataset.estAba !== "story";
    });
    $("visor-fechar").onclick = fecharVisor;
    $("visor").addEventListener("click", e => { if (e.target === $("visor") && $("editor").hidden) fecharVisor(); });      // editando, um clique fora não joga o trabalho fora da tela
    document.addEventListener("keydown", e => { if (e.key === "Escape") { if (!$("editor").hidden && C.fecharEditor) C.fecharEditor(); else fecharVisor(); } });
    duracao(); atualizarBotoes();
    C.aoTrocar((nome, anterior) => {
      if (nome === "estudio") C.enviar("estudio_abrir");
      if (anterior === "estudio" && nome !== "estudio") { const v = $("est-video"); if (v && !v.paused) v.pause(); }
    });
    if (C.pagina() === "estudio") C.enviar("estudio_abrir");
  }

  // ── Demonstração (fora do aplicativo): dados de mentira para ver a tela ──
  function demo() {
    const cor = (a, b, t) => "data:image/svg+xml;utf8," + encodeURIComponent('<svg xmlns="http://www.w3.org/2000/svg" width="360" height="480"><defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="' + a + '"/><stop offset="1" stop-color="' + b + '"/></linearGradient></defs><rect width="360" height="480" fill="url(#g)"/><text x="180" y="250" font-family="Segoe UI" font-size="26" fill="rgba(255,255,255,.75)" text-anchor="middle">' + t + '</text></svg>');
    const item = (id, comando, tipo, titulo, extra) => Object.assign({ id: id, comando: comando, tipo: tipo, status: "pronto", progresso: 100, titulo: titulo, tem_arquivo: true, concluido_em: new Date(Date.now() - (60 - id) * 3600e3).toISOString() }, extra || {});
    const resultados = [item(41, "estender", "video", "ela olha por cima do ombro", { duracao: 6, video_total: 18 }), item(40, "continuar", "video", "continuação automática", { duracao: 6, video_total: 12 }),
      item(39, "animafoto", "video", "ela vira de costas, a câmera não se move", { duracao: 6, video_total: 6 }), item(38, "fotoedit", "imagem", "sentada no balcão da cozinha"), item(36, "cosplay", "imagem", "Cosplay de elfa da floresta"), item(35, "modelo", "imagem", "Ruiva na praia")];
    const urls = {}; [[41, "#5b4636", "#c98a60", "vídeo 18 s"], [40, "#4a3b33", "#b97b6a", "vídeo 12 s"], [39, "#3d342c", "#a8795a", "vídeo 6 s"], [38, "#6b4a3a", "#e8c27a", "foto"], [36, "#3f4a3a", "#9bb07a", "cosplay"], [35, "#7a4b4f", "#e58fa5", "modelo"]].forEach(x => urls[x[0]] = cor(x[1], x[2], x[3]));
    window.camarim.demoEstudio = { resultados: resultados, urls: urls };
    C.receptores.estudio_estado({ dados: {
      base: resultados[3], video_base: null, autorender: true, servidor_pronto: true,
      modelo: { id: "m1", nome: "Bella", erro: null, catalogo: [{ id: "m1", nome: "Bella" }, { id: "m2", nome: "Kellen Iara" }, { id: "m3", nome: "Luna" }] },
      fila: [Object.assign(item(43, "corte", "video", "corte: close no rosto dela", { duracao: 8 }), { status: "rodando", progresso: 62, estimado_s: 240, restante_s: 91 }),
        Object.assign(item(44, "fotoedit", "imagem", "de vestido vermelho na varanda"), { status: "pendente", progresso: 0, estimado_s: 150, restante_s: 150 })],
      linha_do_tempo: [Object.assign({ base: false }, resultados[2]), Object.assign({ base: false }, resultados[1]), Object.assign({ base: true }, resultados[0]),
        Object.assign(item(43, "corte", "video", "corte: close no rosto dela", { duracao: 8 }), { status: "rodando", base: false })],
      resultados: resultados, duracao: { min: 3, max: 15, padrao: 6 } }, arquivos: urls });
  }

  // ── Story: só a tela. O /Story ainda não existe no servidor, então nada daqui é enviado. ──
  function story() {
    const elenco = [];          // {nome, foto (data URL, fica só na tela)}
    const duracao = () => {
      const r = $("story-dur"), s = Number(r.value);
      $("story-dur-valor").textContent = s < 60 ? s + " s" : (s % 60 ? Math.floor(s / 60) + " min " + (s % 60) + " s" : (s / 60) + " min");
      $("story-trechos").textContent = "cerca de " + Math.ceil(s / 6) + " trechos de 6 s";
      r.style.setProperty("--p", ((s - r.min) / (r.max - r.min) * 100) + "%");
    };
    const desenharElenco = () => {
      const caixa = $("story-elenco"); caixa.replaceChildren();
      const protagonista = el("div", "elenco");
      const foto = el("div", "elenco-foto"); const url = estado && estado.base && arquivos[estado.base.id];
      if (url) { const img = el("img"); img.alt = "Foto base"; img.src = url; foto.appendChild(img); } else foto.textContent = "sem foto base";
      protagonista.append(foto, el("b", null, (estado && estado.modelo && estado.modelo.nome) || "Modelo"), el("small", null, "protagonista · foto base"));
      caixa.appendChild(protagonista);
      elenco.forEach((p, i) => {
        const card = el("div", "elenco"), f = el("div", "elenco-foto"), img = el("img"); img.alt = "Foto de " + (p.nome || "pessoa"); img.src = p.foto;
        const x = el("button", "elenco-x", "×"); x.type = "button"; x.title = "Tirar do elenco"; x.onclick = () => { elenco.splice(i, 1); desenharElenco(); };
        f.append(img, x);
        const nome = el("input"); nome.maxLength = 40; nome.placeholder = "Nome ou papel"; nome.value = p.nome; nome.setAttribute("aria-label", "Nome ou papel da pessoa " + (i + 1)); nome.oninput = () => { p.nome = nome.value; };
        card.append(f, nome); caixa.appendChild(card);
      });
      if (elenco.length < 3) {
        const novo = el("button", "elenco novo", "+ Adicionar pessoa com foto"); novo.type = "button"; novo.onclick = () => $("story-foto").click();
        caixa.appendChild(novo);
      }
    };
    $("story-foto").onchange = e => {
      const f = e.target.files[0]; e.target.value = "";
      if (!f || !/^image\/(png|jpeg|webp)$/.test(f.type)) return C.toast("Use uma foto JPG, PNG ou WebP.", true);
      if (f.size > 20 * 1024 * 1024) return C.toast("A foto passa de 20 MB.", true);
      const leitor = new FileReader();
      leitor.onload = () => { elenco.push({ nome: "", foto: leitor.result }); desenharElenco(); };
      leitor.readAsDataURL(f);
    };
    document.querySelectorAll("#story-modo button").forEach(b => b.onclick = () => {
      document.querySelectorAll("#story-modo button").forEach(x => x.setAttribute("aria-checked", String(x === b)));
      const aleatorio = b.dataset.modo === "aleatorio";
      $("story-roteiro").disabled = aleatorio; $("story-dica-aleatorio").hidden = !aleatorio;
    });
    $("story-dur").addEventListener("input", duracao);
    duracao(); desenharElenco();
    return desenharElenco;
  }

  ligar();
  const redesenharElenco = story();
  const estadoAntes = C.receptores.estudio_estado;
  C.receptores.estudio_estado = m => { estadoAntes(m); redesenharElenco(); };
  if (!C.ponteReal) { demo(); if (new URLSearchParams(location.search).get("aba") === "story") document.querySelector('[data-est-aba="story"]').click(); }
})();
