/* Solo Camarim — Criar (aba da Galeria). Uma caixa de texto e o ComfyUI do PC, pelo Solo Render.
   Sem imagem, o prompt gera uma imagem. Clicando numa imagem abre o fio dela: cada imagem tem a sua caixa de texto
   (Modificar ou Animar) e o resultado aparece logo abaixo, com outra caixa, e assim por diante.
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
  let fioId = null, fio = [], pedindoFio = false;
  const rascunhos = {};          // o que foi digitado em cada caixa do fio (sobrevive ao redesenho)
  const modos = {};              // id → "animar" quando a seleção ao lado está em Animar
  let fila = {};                 // id → andamento, vindo da consulta do Estúdio

  const tempo = s => s == null ? "" : s < 90 ? "~" + Math.max(5, Math.round(s / 5) * 5) + " s" : "~" + Math.round(s / 60) + " min";
  function aviso(texto) { const a = $("criar-aviso"); a.hidden = !texto; a.textContent = texto || ""; }
  function resposta(texto, classe) { const r = $("criar-resposta"); r.hidden = !texto; r.textContent = texto || ""; r.className = "est-resposta" + (classe ? " " + classe : ""); }

  // ── Galeria do Criar ───────────────────────────────────────
  function andamento(p) {
    const vivo = fila[p.id] || p, caixa = el("div", "fila-item " + (vivo.status || "pendente"));
    const topo = el("div", "fila-topo");
    topo.appendChild(el("b", null, "#" + p.id + " · " + C.rotulo(p.comando) + (p.duracao ? " · " + p.duracao + " s" : "")));
    topo.appendChild(el("span", null, vivo.status === "rodando" ? (vivo.progresso || 0) + "%" : "na fila"));
    const barra = el("div", "fila-barra"), nivel = el("i"); nivel.style.width = (vivo.status === "rodando" ? vivo.progresso || 0 : 0) + "%"; barra.appendChild(nivel);
    const pe = el("div", "fila-pe");
    pe.appendChild(el("span", null, vivo.status === "rodando" ? (vivo.restante_s != null ? "falta " + tempo(vivo.restante_s) : "gerando…") : (vivo.estimado_s != null ? "leva " + tempo(vivo.estimado_s) : "aguardando o PC")));
    pe.appendChild(C.botao("Cancelar", () => C.enviar("estudio_cancelar", { id: p.id }), null, "Tira este pedido da fila"));
    caixa.append(topo, el("div", "fila-titulo", p.titulo || ""), barra, pe);
    return caixa;
  }
  function desenharGaleria() {
    const fora = $("criar-abertos"); fora.replaceChildren();
    abertos.filter(p => !p.origem_id).forEach(p => fora.appendChild(andamento(p)));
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

  // ── O fio de uma imagem ────────────────────────────────────
  function caixaDeTexto(item) {
    const url = arquivos[item.id], bloco = el("div", "fio-caixa");
    if (!item.tem_arquivo && !url) { bloco.appendChild(el("p", "est-dica", "O arquivo desta imagem já saiu do servidor e não há cópia neste computador: não dá para continuar dela.")); return bloco; }
    const seg = el("span", "seg"); seg.setAttribute("role", "radiogroup"); seg.setAttribute("aria-label", "O que fazer com esta imagem");
    const texto = el("textarea"); texto.rows = 3; texto.maxLength = 8000; texto.value = rascunhos[item.id] || "";
    texto.setAttribute("aria-label", "Prompt para a imagem #" + item.id);
    const duracao = el("select", "fio-dur"); duracao.setAttribute("aria-label", "Duração do vídeo");
    for (let s = 3; s <= 15; s++) { const o = el("option", null, s + " s"); o.value = s; if (s === 6) o.selected = true; duracao.appendChild(o); }
    const enviar = el("button", "btn pri", "Modificar"); enviar.type = "button";
    const ajustar = () => {
      const animar = modos[item.id] === "animar";
      seg.querySelectorAll("button").forEach(b => b.setAttribute("aria-checked", String((b.dataset.modo === "animar") === animar)));
      texto.placeholder = animar ? "O que acontece no vídeo? Ex.: ela sorri e vira de lado, a câmera não se move" : "O que mudar nesta imagem? Cole um prompt de roupa, de cosplay, de cena… ou escreva: de vestido vermelho";
      duracao.hidden = !animar; enviar.textContent = animar ? "Animar" : "Modificar";
      enviar.disabled = enviando || !texto.value.trim();
    };
    [["modificar", "Modificar"], ["animar", "Animar"]].forEach(par => {
      const b = el("button", null, par[1]); b.type = "button"; b.dataset.modo = par[0]; b.setAttribute("role", "radio");
      b.onclick = () => { modos[item.id] = par[0]; ajustar(); texto.focus(); };
      seg.appendChild(b);
    });
    texto.oninput = () => { rascunhos[item.id] = texto.value; ajustar(); };
    texto.onkeydown = e => { if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); enviar.click(); } };
    enviar.onclick = () => {
      const t = texto.value.trim(); if (!t || enviando) return;
      enviando = true; desenharFio();
      resposta(modos[item.id] === "animar" ? "Preparando a animação…" : "Preparando a edição… a IA lê o prompt antes de entrar na fila.", "espera");
      C.enviar("criar_gerar", { texto: t, origem: item.id, animar: modos[item.id] === "animar", duracao: Number(duracao.value), reenviar: !item.tem_arquivo });
    };
    const linha = el("div", "fio-linha"); linha.append(seg, duracao, enviar);
    bloco.append(texto, linha); ajustar();
    return bloco;
  }
  function blocoDoFio(item) {
    const url = arquivos[item.id], bloco = el("article", "fio-item" + (item.id === fioId ? " escolhida" : "")); bloco.dataset.id = item.id;
    const midia = el("div", "fio-midia"), lado = el("div", "fio-lado");
    const titulo = el("header");
    titulo.appendChild(el("b", null, "#" + item.id + " · " + C.rotulo(item.comando)));
    titulo.appendChild(el("small", null, (item.origem_id ? "a partir da #" + item.origem_id + " · " : "") + (item.concluido_em ? C.quando(item.concluido_em) : "")));
    lado.appendChild(titulo);
    if (item.titulo && item.comando !== "imagem_foto") lado.appendChild(el("p", "fio-prompt", item.titulo));
    if (item.status === "pronto") {
      if (!url) midia.appendChild(el("span", "est-vazio", item.tem_arquivo ? "Baixando…" : "O arquivo já saiu do servidor"));
      else if (item.tipo === "video") { const v = el("video"); v.controls = true; v.loop = true; v.playsInline = true; v.preload = "metadata"; v.src = url; midia.appendChild(v); }
      else { const img = el("img"); img.alt = item.titulo || "Imagem #" + item.id; img.src = url; img.onclick = () => C.abrirVisor(item, url, []); midia.appendChild(img); }
      if (item.tipo !== "video") lado.appendChild(caixaDeTexto(item));
      if (url) {
        const acoes = el("div", "midia-acoes");
        acoes.appendChild(C.botao("Baixar", () => C.enviar("midia_salvar", { id: item.id })));
        acoes.appendChild(C.botao("Abrir pasta", () => C.enviar("midia_pasta", { id: item.id })));
        lado.appendChild(acoes);
      }
    } else if (item.status === "erro") {
      midia.appendChild(el("span", "est-vazio", "Não deu certo"));
      lado.appendChild(el("p", "est-resposta erro", "O ComfyUI não conseguiu: " + (item.erro || "erro desconhecido") + ". Envie o prompt de novo na imagem de cima."));
    } else {
      midia.appendChild(el("span", "est-vazio", item.tipo === "video" ? "Vídeo a caminho…" : "Imagem a caminho…"));
      lado.appendChild(andamento(item));
    }
    bloco.append(midia, lado);
    return bloco;
  }
  function desenharFio() {
    const lista = $("criar-fio-lista");
    const foco = document.activeElement && document.activeElement.tagName === "TEXTAREA" && document.activeElement.closest(".fio-item");
    const focoId = foco ? Number(foco.dataset.id) : null, cursor = foco ? document.activeElement.selectionStart : 0;
    lista.replaceChildren();
    fio.forEach(i => lista.appendChild(blocoDoFio(i)));
    $("criar-fio-conta").textContent = fio.length > 1 ? fio.length + " itens neste fio" : "";
    if (focoId) { const t = lista.querySelector('.fio-item[data-id="' + focoId + '"] textarea'); if (t) { t.focus(); t.setSelectionRange(cursor, cursor); } }
  }
  function abrirFio(id) {
    fioId = id; fio = []; pedindoFio = true;
    $("criar-inicio").hidden = true; $("criar-fio").hidden = false;
    $("criar-fio-lista").replaceChildren(el("p", "est-nada", "Abrindo…"));
    resposta(""); C.enviar("criar_fio", { id: id });
  }
  function fecharFio() { fioId = null; fio = []; $("criar-fio").hidden = true; $("criar-inicio").hidden = false; resposta(""); listar(false); }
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
    const novo = fio.length && !$("criar-fio-lista").querySelector(".fio-item");
    desenharFio();
    const alvo = $("criar-fio-lista").querySelector(novo ? ".fio-item.escolhida" : ".fio-item:last-child");
    if (alvo && (novo || m.rolar)) alvo.scrollIntoView({ block: novo ? "start" : "nearest", behavior: "smooth" });
  };
  C.receptores.criar_enviando = m => { if (m.ativo) resposta("Enviando a foto…", "espera"); };
  C.receptores.criar_resposta = m => {
    enviando = false;
    resposta(m.ok ? (m.foto ? "" : m.texto) : m.texto, m.ok ? "" : "erro");
    if (!m.ok) { if (fioId) desenharFio(); else atualizarNovo(); return; }
    if (m.foto && m.pedido) return abrirFio(m.pedido.id);
    if (m.origem && m.pedido) {                       // saiu de uma imagem: o pedido novo aparece abaixo dela
      delete rascunhos[m.origem]; if (!fioId) fioId = m.pedido.id;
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
    if (acompanhados.length) { if (fioId) desenharFio(); else desenharGaleria(); }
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
    C.enviar("criar_gerar", { texto: t, origem: 0, animar: false });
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
      }
    }, 0);
  }
})();
