/* Solo Camarim — Criar (aba da Galeria). Uma caixa de texto e o ComfyUI do PC, pelo Solo Render.
   Sem imagem, o prompt gera uma imagem. Clicando numa imagem abre o fio dela: a geração escolhida fica grande no meio,
   a cadeia de gerações (cada uma saiu da de cima) fica à direita, e uma caixa de texto embaixo gera uma imagem ou um
   vídeo a partir da imagem escolhida. O pedido novo vai para o meio enquanto é gerado.
   Nada daqui mexe na foto base nem no vídeo base do Estúdio.

   tela → C#  {acao: "criar_listar" (antes) | "criar_fio" (id) | "criar_gerar" (texto, origem, animar, duracao, reenviar)
                     | "criar_escolher" | "criar_soltar" (arquivo solto) | "criar_imagem" (dataUrl colada)}
   C# → tela  {tipo: "criar_itens" | "criar_fio" | "criar_resposta" | "criar_enviando"} */
(function () {
  "use strict";
  const C = window.camarim;
  if (!C || C.mini) return;
  const $ = id => document.getElementById(id);
  const el = (tag, classe, texto) => { const e = document.createElement(tag); if (classe) e.className = classe; if (texto != null) e.textContent = texto; return e; };

  let itens = [], abertos = [], arquivos = {}, temMais = false, carregando = false, enviando = false;
  let fioId = null, fio = [], pedindoFio = false, irPara = null;
  const rascunhos = {};          // o que foi digitado em cada caixa do fio (sobrevive ao redesenho)
  const modos = {};              // id → "animar" quando a seleção ao lado está em Animar
  let fila = {};                 // id → andamento, vindo da consulta do Estúdio

  const tempo = s => s == null ? "" : s < 90 ? "~" + Math.max(5, Math.round(s / 5) * 5) + " s" : "~" + Math.round(s / 60) + " min";
  function aviso(texto) { const a = $("criar-aviso"); a.hidden = !texto; a.textContent = texto || ""; }
  function resposta(texto, classe) { const r = $("criar-resposta"); r.hidden = !texto; r.textContent = texto || ""; r.className = "est-resposta" + (classe ? " " + classe : ""); }

  // ── Galeria do Criar ───────────────────────────────────────
  function andamento(p) {
    const vivo = fila[p.id] || p, anda = C.andamentoDe(vivo), caixa = el("div", "fila-item " + (vivo.status || "pendente") + C.classeDoAndamento(anda));
    const topo = el("div", "fila-topo");
    topo.appendChild(el("b", null, "#" + p.id + " · " + C.rotulo(p.comando) + (p.duracao ? " · " + p.duracao + " s" : "")));
    topo.appendChild(el("span", null, vivo.status === "rodando" ? (vivo.progresso || 0) + "%" : "na fila"));
    const barra = el("div", "fila-barra"), nivel = el("i"); nivel.style.width = (vivo.status === "rodando" ? vivo.progresso || 0 : 0) + "%"; barra.appendChild(nivel);
    const pe = el("div", "fila-pe");
    const texto = el("span", "fila-anda", anda ? anda.texto : vivo.status === "rodando" ? (vivo.restante_s != null ? "falta " + tempo(vivo.restante_s) : "gerando…") : (vivo.estimado_s != null ? "leva " + tempo(vivo.estimado_s) : "aguardando o PC"));
    texto.title = texto.textContent; pe.appendChild(texto);
    pe.appendChild(C.botao("Cancelar", () => C.enviar("estudio_cancelar", { id: p.id }), null, "Tira este pedido da fila"));
    caixa.append(topo, el("div", "fila-titulo", p.titulo || ""), barra, pe);
    return caixa;
  }
  // o andamento dos pedidos abertos muda a cada consulta; a grade de imagens, só quando a lista muda
  function desenharAbertos() {
    const fora = $("criar-abertos"); fora.replaceChildren();
    abertos.filter(p => !p.origem_id).forEach(p => fora.appendChild(andamento(p)));
  }
  function desenharGaleria() {
    desenharAbertos();
    const grade = $("criar-grade"); grade.replaceChildren();
    if (!itens.length) grade.appendChild(el("p", "est-nada", carregando ? "Carregando…" : "Nada criado ainda. Escreva um prompt acima, ou anexe uma foto sua para modificar."));
    itens.forEach(i => {
      const card = C.cartao(i, arquivos[i.id], []);
      const thumb = card.querySelector(".midia-thumb");
      if (i.tipo !== "video") { thumb.onclick = () => abrirFio(i.id); thumb.title = "Abrir para modificar ou animar"; thumb.classList.add("abre-fio"); }
      else card.querySelector(".midia-acoes").appendChild(C.botao("Ver de onde veio", () => abrirFio(i.id), null, "Abre a imagem que foi animada"));
      grade.appendChild(card);
    });
    $("criar-mais").hidden = !temMais; $("criar-mais").disabled = carregando;
  }
  function listar(continuar) {
    if (carregando) return;
    carregando = true; if (!continuar) desenharGaleria();
    C.enviar("criar_listar", { antes: continuar && itens.length ? itens[itens.length - 1].id : 0 });
    setTimeout(() => { if (carregando) { carregando = false; desenharGaleria(); } }, 30000);
  }

  // ── O fio de uma imagem: a geração escolhida grande no meio, a cadeia de gerações à direita (cada uma saiu da de cima)
  //    e uma caixa de texto só, embaixo, que gera uma imagem ou um vídeo a partir da imagem escolhida. ──
  let escolhido = null;          // id do item que está no meio
  let assinaturaCentro = "", assinaturaCadeia = "", origemDaCaixa = null;
  const doFio = id => fio.find(i => i.id === id);
  // A imagem de onde a caixa de texto parte: a escolhida, se for uma imagem pronta; senão, a imagem de onde ela veio.
  function origemDe(item) {
    for (let n = 0; item && n < 50; n++) {
      if (item.tipo !== "video" && item.status === "pronto") return item;
      item = item.origem_id ? doFio(item.origem_id) : null;
    }
    return null;
  }
  function esperaDe(item) {
    const vivo = fila[item.id] || item, anda = C.andamentoDe(vivo), caixa = el("div", "fio-espera" + C.classeDoAndamento(anda)), rodando = vivo.status === "rodando", pct = rodando ? vivo.progresso || 0 : 0;
    const anel = el("div", "fio-anel" + (rodando ? "" : " fila")); anel.style.setProperty("--p", pct);
    anel.append(el("i"), el("b", null, rodando ? pct + "%" : "fila"));
    const cancelar = el("button", "fio-cancelar", "Cancelar"); cancelar.type = "button"; cancelar.title = "Tira este pedido da fila";
    cancelar.onclick = () => C.enviar("estudio_cancelar", { id: item.id });
    caixa.append(anel, el("strong", null, item.tipo === "video" ? "Gerando o vídeo" : "Gerando a imagem"),
      el("small", null, "#" + item.id + (item.duracao ? " · " + item.duracao + " s" : "") + " · " + (anda ? anda.texto : rodando ? (vivo.restante_s != null ? "falta " + tempo(vivo.restante_s) : "o ComfyUI está trabalhando") : (vivo.estimado_s != null ? "leva " + tempo(vivo.estimado_s) : item.destino === "nuvem" ? "aguardando a nuvem" : "aguardando o PC")) + (item.destino === "nuvem" ? " · ☁ nuvem" : "")),
      cancelar);
    return caixa;
  }
  function desenharCentro(item) {
    const url = arquivos[item.id], vivo = fila[item.id] || item, aberto = item.status === "pendente" || item.status === "rodando";
    const assinatura = [item.id, item.status, url || "", aberto ? (vivo.status || "") + (vivo.progresso || 0) + (vivo.restante_s || "") + ((vivo.andamento || {}).texto || "") : ""].join("|");
    if (assinatura === assinaturaCentro) return;
    assinaturaCentro = assinatura;
    const midia = $("fio-midia"); midia.replaceChildren(); midia.classList.toggle("gerando", aberto);
    const capa = item.status === "pronto" && item.tipo !== "video" && url ? url : null;      // a própria imagem, desfocada, forra o palco
    if (capa) midia.style.setProperty("--capa", 'url("' + capa + '")'); else midia.style.removeProperty("--capa");
    if (item.status === "pronto") {
      if (!url) midia.appendChild(el("span", "est-vazio", item.tem_arquivo ? "Baixando…" : "O arquivo já saiu do servidor"));
      else if (item.tipo === "video") { const v = el("video"); v.controls = true; v.loop = true; v.autoplay = true; v.playsInline = true; v.src = url; midia.appendChild(v); }
      else { const img = el("img"); img.alt = item.titulo || "Imagem #" + item.id; img.src = url; img.onclick = () => C.abrirVisor(item, url, []); midia.appendChild(img); }
    } else if (item.status === "erro") {
      midia.appendChild(el("p", "est-resposta erro", "O ComfyUI não conseguiu: " + (item.erro || "erro desconhecido") + ". Escreva de novo na caixa abaixo."));
    } else {
      const de = origemDe(item.origem_id ? doFio(item.origem_id) : null);      // enquanto gera, a imagem de origem fica ao fundo
      if (de && arquivos[de.id]) { const img = el("img"); img.alt = ""; img.src = arquivos[de.id]; midia.appendChild(img); }
      midia.appendChild(esperaDe(item));
    }
    $("fio-nome").textContent = "#" + item.id + " · " + C.rotulo(item.comando) + (item.duracao ? " · " + item.duracao + " s" : "") + (item.destino === "nuvem" ? " · ☁ nuvem" : "");
    $("fio-quando").textContent = (item.origem_id ? "a partir da #" + item.origem_id + (item.concluido_em ? " · " : "") : "") + (item.concluido_em ? C.quando(item.concluido_em) : "");
    const prompt = $("fio-prompt"), temTexto = item.titulo && item.comando !== "imagem_foto";
    prompt.hidden = !temTexto; prompt.textContent = temTexto ? item.titulo : ""; prompt.title = temTexto ? item.titulo : "";
    const acoes = $("fio-acoes"); acoes.replaceChildren();
    if (item.status === "pronto" && url) {
      if (item.tipo === "video" && C.abrirVisor) acoes.appendChild(C.botao("Abrir", () => C.abrirVisor(item, url, []), null, "Abre o vídeo no visualizador (de lá dá para editar)"));
      acoes.appendChild(C.botao("Baixar", () => C.enviar("midia_salvar", { id: item.id })));
      acoes.appendChild(C.botao("Abrir pasta", () => C.enviar("midia_pasta", { id: item.id })));
    }
  }
  function desenharCadeia() {
    const assinatura = fio.map(i => [i.id, i.status, arquivos[i.id] ? 1 : 0].join(":")).join(",") + "|" + escolhido;
    const cadeia = $("fio-cadeia");
    if (assinatura !== assinaturaCadeia) {
      assinaturaCadeia = assinatura; cadeia.replaceChildren();
      fio.forEach(i => {
        const url = arquivos[i.id], b = el("button", "fio-elo " + (i.status || "pendente") + (i.id === escolhido ? " escolhido" : "")), dentro = el("span");
        b.type = "button"; b.dataset.id = i.id; b.setAttribute("role", "listitem");
        b.title = "#" + i.id + " · " + C.rotulo(i.comando) + (i.titulo && i.comando !== "imagem_foto" ? " · " + i.titulo : "");
        if (i.status === "pronto" && url) {
          if (i.tipo === "video") { const v = el("video"); v.muted = true; v.preload = "metadata"; v.playsInline = true; v.src = url + "#t=0.1"; dentro.appendChild(v); }
          else { const img = el("img"); img.alt = ""; img.loading = "lazy"; img.src = url; dentro.appendChild(img); }
        } else dentro.textContent = i.status === "erro" ? "não deu" : i.status === "pronto" ? "…" : i.tipo === "video" ? "vídeo" : "imagem";
        b.appendChild(dentro);
        b.appendChild(el("em", null, String(fio.indexOf(i) + 1) + (i.destino === "nuvem" ? " ☁" : "")));
        const selo = i.status === "erro" ? "erro" : i.status !== "pronto" ? "…" : i.tipo === "video" ? (i.duracao ? i.duracao + " s" : "vídeo") : "";
        if (selo) b.appendChild(el("i", null, selo));
        b.onclick = () => escolher(i.id);
        cadeia.appendChild(b);
      });
    }
    fio.forEach(i => {                                  // o andamento de quem ainda está na fila
      if (i.status === "pronto" || i.status === "erro") return;
      const vivo = fila[i.id] || i, selo = cadeia.querySelector('.fio-elo[data-id="' + i.id + '"] i');
      if (selo) selo.textContent = vivo.status === "rodando" ? (vivo.progresso || 0) + "%" : "fila";
    });
  }
  function ajustarCaixa() {
    const item = doFio(escolhido), de = origemDe(item), animar = de && modos[de.id] === "animar", texto = $("fio-texto");
    if ((de ? de.id : null) !== origemDaCaixa) {         // mudou a imagem de onde a caixa parte: cada uma guarda o seu texto
      origemDaCaixa = de ? de.id : null;
      texto.value = de ? rascunhos[de.id] || "" : "";
      const mini = $("fio-de-thumb"); mini.replaceChildren();
      if (de && arquivos[de.id]) { const img = el("img"); img.alt = ""; img.src = arquivos[de.id]; mini.appendChild(img); }
    }
    const semArquivo = de && !de.tem_arquivo && !arquivos[de.id];
    $("fio-de-texto").textContent = !de ? "Não há imagem pronta de onde partir." : semArquivo ? "O arquivo da imagem #" + de.id + " já saiu do servidor e não há cópia neste computador."
      : "A partir da #" + de.id + (item && item.id !== de.id ? ", de onde a geração escolhida veio" : "") + " · Enter envia";
    $("fio-modo").querySelectorAll("button").forEach(b => b.setAttribute("aria-checked", String((b.dataset.modo === "animar") === !!animar)));
    texto.placeholder = animar ? "O que acontece no vídeo? Ex.: ela sorri e vira de lado, a câmera não se move" : "O que mudar nesta imagem? Ex.: de vestido vermelho, na varanda";
    texto.disabled = !de || semArquivo;
    $("fio-dur").hidden = !animar; $("fio-enviar-texto").textContent = animar ? "Gerar vídeo" : "Gerar imagem";
    $("fio-enviar").disabled = enviando || !de || semArquivo || !texto.value.trim();
  }
  function escolher(id) { escolhido = id; desenharFio(); }
  function desenharFio() {
    if (!fio.length) return;
    if (!doFio(escolhido)) escolhido = doFio(fioId) ? fioId : fio[fio.length - 1].id;
    desenharCentro(doFio(escolhido)); desenharCadeia(); ajustarCaixa();
    $("criar-fio-conta").textContent = fio.length > 1 ? fio.length + " gerações nesta cadeia" : "";
  }
  function abrirFio(id) {
    fioId = id; fio = []; pedindoFio = true; escolhido = id; assinaturaCentro = assinaturaCadeia = ""; origemDaCaixa = null;
    $("criar-inicio").hidden = true; $("criar-fio").hidden = false;
    $("fio-midia").classList.remove("gerando"); $("fio-midia").style.removeProperty("--capa"); $("fio-midia").replaceChildren(el("span", "est-vazio", "Abrindo…")); $("fio-cadeia").replaceChildren();
    $("fio-nome").textContent = ""; $("fio-quando").textContent = ""; $("fio-prompt").hidden = true; $("fio-acoes").replaceChildren(); $("fio-texto").value = ""; $("fio-enviar").disabled = true;
    resposta(""); C.enviar("criar_fio", { id: id });
  }
  function fecharFio() { fioId = null; fio = []; escolhido = null; $("fio-midia").replaceChildren(); $("criar-fio").hidden = true; $("criar-inicio").hidden = false; resposta(""); listar(false); }
  function recarregar() { if (fioId) C.enviar("criar_fio", { id: fioId }); else listar(false); }

  // ── Do C# ──────────────────────────────────────────────────
  C.receptores.criar_itens = m => {
    carregando = false; aviso("");
    arquivos = Object.assign(arquivos, m.arquivos || {});
    abertos = m.abertos || [];
    const novos = m.itens || [];
    if (m.continua) { const tem = new Set(itens.map(i => i.id)); itens = itens.concat(novos.filter(i => !tem.has(i.id))); } else itens = novos;
    temMais = !!m.tem_mais;
    if (!fioId) desenharGaleria();
  };
  C.receptores.criar_fio = m => {
    pedindoFio = false;
    if (!fioId) return;
    arquivos = Object.assign(arquivos, m.arquivos || {});
    fio = m.itens || [];
    if (irPara && doFio(irPara)) { escolhido = irPara; irPara = null; }      // o pedido que acabou de entrar vai para o meio
    desenharFio();
    const alvo = $("fio-cadeia").querySelector(".fio-elo.escolhido");
    if (alvo) alvo.scrollIntoView({ block: "nearest", behavior: "smooth" });
  };
  C.receptores.criar_enviando = m => { if (m.ativo) resposta("Enviando a foto…", "espera"); };
  C.receptores.criar_resposta = m => {
    enviando = false;
    resposta(m.ok ? (m.foto ? "" : m.texto) : m.texto, m.ok ? "" : "erro");
    if (!m.ok) { if (fioId) desenharFio(); else atualizarNovo(); return; }
    if (m.foto && m.pedido) return abrirFio(m.pedido.id);
    if (m.origem && m.pedido) {                       // saiu de uma imagem: o pedido novo aparece abaixo dela
      delete rascunhos[m.origem]; if (!fioId) fioId = m.pedido.id;
      if (origemDaCaixa === m.origem) $("fio-texto").value = "";
      irPara = m.pedido.id;
      C.enviar("criar_fio", { id: fioId });
    } else { $("criar-texto").value = ""; atualizarNovo(); listar(false); }
  };
  const estadoAntes = C.aoEstado, midiaAntes = C.aoChegarMidia, bloqueioAntes = C.aoBloquear, respostaAntes = C.aoResponder;
  C.aoEstado = estado => {
    if (estadoAntes) estadoAntes(estado);
    const agora = {}; (estado.fila || []).forEach(p => { agora[p.id] = p; });
    const acompanhados = (fioId ? fio : abertos).filter(p => p.status === "pendente" || p.status === "rodando");
    const terminou = acompanhados.some(p => !agora[p.id]);
    fila = agora;
    if (C.pagina() !== "galeria") return;
    if (terminou && !pedindoFio && !carregando) return recarregar();
    if (acompanhados.length) { if (fioId) desenharFio(); else desenharAbertos(); }
  };
  C.aoChegarMidia = (id, url) => {
    if (midiaAntes) midiaAntes(id, url);
    arquivos[id] = url;
    const noFio = fioId && fio.find(i => i.id === id);
    if (noFio && noFio.status !== "pronto" && !pedindoFio) { pedindoFio = true; C.enviar("criar_fio", { id: fioId }); }      // chegou o arquivo de um pedido que a tela ainda mostrava na fila
    else if (noFio) desenharFio();
    else if (!fioId && (itens.some(i => i.id === id) || abertos.some(i => i.id === id))) { if (abertos.some(i => i.id === id)) listar(false); else desenharGaleria(); }
  };
  C.aoBloquear = texto => { if (bloqueioAntes) bloqueioAntes(texto); carregando = false; enviando = false; itens = []; abertos = []; desenharGaleria(); aviso(texto || "O Criar não está disponível para esta conta."); };
  C.aoResponder = m => {
    if (respostaAntes) respostaAntes(m);
    if (m.pedido === "cancelar" && C.pagina() === "galeria") recarregar();
    if (!String(m.pedido || "").startsWith("criar_")) return;
    enviando = false; carregando = false; pedindoFio = false;
    if (m.pedido === "criar_fio") { fecharFio(); aviso(m.texto); } else resposta(m.texto, "erro");
    if (fioId) desenharFio(); else { desenharGaleria(); atualizarNovo(); }
  };
  C.aoColar = arquivo => {                              // Ctrl + V na Galeria: a imagem colada entra no Criar
    if (!/^image\/(png|jpeg|webp)$/.test(arquivo.type)) return C.toast("Use uma imagem JPG, PNG ou WebP.", true);
    if (arquivo.size > 20 * 1024 * 1024) return C.toast("A foto passa de 20 MB.", true);
    mostrarAba("criar");
    const leitor = new FileReader();
    leitor.onload = () => C.enviar("criar_imagem", { dataUrl: leitor.result });
    leitor.readAsDataURL(arquivo);
  };

  // ── Da tela ────────────────────────────────────────────────
  for (let s = 3; s <= 15; s++) { const o = el("option", null, s + " s"); o.value = s; if (s === 6) o.selected = true; $("fio-dur").appendChild(o); }
  $("fio-modo").querySelectorAll("button").forEach(b => b.onclick = () => { if (origemDaCaixa) { modos[origemDaCaixa] = b.dataset.modo; ajustarCaixa(); $("fio-texto").focus(); } });
  $("fio-texto").addEventListener("input", () => { if (origemDaCaixa) rascunhos[origemDaCaixa] = $("fio-texto").value; ajustarCaixa(); });
  $("fio-texto").addEventListener("keydown", e => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); $("fio-caixa").requestSubmit(); } });
  $("fio-caixa").onsubmit = e => {
    e.preventDefault();
    const de = origemDe(doFio(escolhido)), t = $("fio-texto").value.trim(); if (!de || !t || enviando) return;
    const animar = modos[de.id] === "animar";
    enviando = true; ajustarCaixa();
    resposta(animar ? "Preparando a animação…" : "Preparando a edição… a IA lê o prompt antes de entrar na fila.", "espera");
    C.enviar("criar_gerar", { texto: t, origem: de.id, animar: animar, duracao: Number($("fio-dur").value), reenviar: !de.tem_arquivo, destino: C.onde ? C.onde.paraEnviar() : null });
  };
  function atualizarNovo() { $("criar-enviar").disabled = enviando || !$("criar-texto").value.trim(); }
  function mostrarAba(nome) {
    document.querySelectorAll("[data-gal-aba]").forEach(b => b.setAttribute("aria-checked", String(b.dataset.galAba === nome)));
    $("gal-aba-criar").hidden = nome !== "criar"; $("gal-aba-todos").hidden = nome !== "todos";
    try { localStorage.setItem("camarim.galeria", nome); } catch (e) { }
  }
  document.querySelectorAll("[data-gal-aba]").forEach(b => b.onclick = () => mostrarAba(b.dataset.galAba));
  $("criar-texto").addEventListener("input", atualizarNovo);
  $("criar-texto").addEventListener("keydown", e => { if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); $("criar-novo").requestSubmit(); } });
  $("criar-novo").onsubmit = e => {
    e.preventDefault();
    const t = $("criar-texto").value.trim(); if (!t || enviando) return;
    enviando = true; atualizarNovo(); resposta("Enviando para a fila…", "espera");
    C.enviar("criar_gerar", { texto: t, origem: 0, animar: false, destino: C.onde ? C.onde.paraEnviar() : null });
  };
  $("criar-anexar").onclick = () => C.enviar("criar_escolher");
  $("criar-mais").onclick = () => listar(true);
  $("criar-voltar").onclick = fecharFio;
  const zona = $("gal-aba-criar");
  ["dragenter", "dragover"].forEach(n => zona.addEventListener(n, e => { e.preventDefault(); zona.classList.add("sobre"); }));
  zona.addEventListener("dragleave", e => { if (e.target === zona) zona.classList.remove("sobre"); });
  zona.addEventListener("drop", e => {
    e.preventDefault(); e.stopPropagation(); zona.classList.remove("sobre");
    const f = e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files[0];
    if (!f) return;
    if (C.ponteReal && window.chrome.webview.postMessageWithAdditionalObjects) window.chrome.webview.postMessageWithAdditionalObjects({ acao: "criar_soltar" }, [f]);
    else C.toast("Use o botão Anexar foto.", true);
  });
  C.aoTrocar(nome => { if (nome === "galeria") recarregar(); });
  let aba = "criar"; try { aba = localStorage.getItem("camarim.galeria") === "todos" ? "todos" : "criar"; } catch (e) { }
  mostrarAba(aba); atualizarNovo();
  if (C.pagina() === "galeria") listar(false);

  if (!C.ponteReal && C.demoEstudio) {          // demonstração fora do aplicativo
    const d = C.demoEstudio, q = new URLSearchParams(location.search);
    const base = (id, comando, titulo, origem, extra) => Object.assign({ id: id, comando: comando, tipo: "imagem", status: "pronto", progresso: 100, titulo: titulo, tem_arquivo: true, origem_id: origem, concluido_em: new Date().toISOString() }, extra || {});
    const exemplo = [base(52, "imagem_edit", "de óculos escuros, na varanda", 51), base(51, "imagem_edit", "Vista a pessoa da imagem de referência com um vestido vermelho de seda…", 50), base(50, "imagem_foto", "foto enviada", null), base(48, "imagem", "Uma cidade futurista ao pôr do sol", null)];
    const urls = { 52: d.urls[38], 51: d.urls[35], 50: d.urls[36], 48: d.urls[41] };
    setTimeout(() => {
      C.receptores.criar_itens({ itens: exemplo, abertos: [], tem_mais: false, continua: false, arquivos: urls });
      if (q.get("aba") === "fio") {
        fioId = 51; $("criar-inicio").hidden = true; $("criar-fio").hidden = false;
        C.receptores.criar_fio({ id: 51, arquivos: urls, itens: [exemplo[2], exemplo[1], exemplo[0], Object.assign(base(53, "imagem_anima", "ela sorri e vira de lado", 52, { tipo: "video", duracao: 6 }), { status: "rodando", progresso: 40, restante_s: 70, estimado_s: 120 })] });
        if (q.get("sel")) escolher(Number(q.get("sel")));
      }
    }, 0);
  }
})();
