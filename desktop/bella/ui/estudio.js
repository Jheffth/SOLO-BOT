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
    imagem: "Imagem criada", imagem_edit: "Imagem modificada", imagem_anima: "Imagem animada", imagem_foto: "Foto enviada", projeto: "Projeto finalizado",
    danca: "Dancinha", danca2: "Dancinha (Animate 2)", trecho: "Trecho do editor", workflow: "Workflow"
  };
  const EXIGE_TEXTO = { animafoto: true, estender: true, fotoedit: true };      // Continuar e Corte aceitam vazio
  const SEM_DURACAO = { fotoedit: true };
  let estado = null, arquivos = {}, bloqueado = false, esperando = null, catalogo = [], temPessoa = false;
  let acoes = null, formAcao = null, refNome = null;      // as ações que o servidor leu dos manifestos; a que está com o formulário aberto

  // ── Onde gerar: o PC ou a nuvem. Um valor só para o Estúdio, o Criar e o editor; começa no padrão da conta. ──
  const onde = (() => {
    let escolhido = null, padrao = "local";
    const todos = () => document.querySelectorAll(".seg.onde");
    const valor = () => escolhido || padrao;
    const pintar = () => {
      todos().forEach(seg => seg.querySelectorAll("button").forEach(b => b.setAttribute("aria-checked", String(b.dataset.destino === valor()))));
      document.querySelectorAll("#est-destino button").forEach(b => b.setAttribute("aria-checked", String(b.dataset.destino === padrao)));
      const dica = $("est-onde-dica"); if (dica) dica.textContent = valor() === "nuvem" ? "GPU da nuvem: mais rápida." : "O ComfyUI deste PC.";
      ouvintes.forEach(f => f(valor()));
    };
    const ouvintes = [];
    todos().forEach(seg => seg.querySelectorAll("button").forEach(b => b.onclick = () => { escolhido = b.dataset.destino; pintar(); }));
    // o que vai no pedido: nada quando é o padrão da conta (o servidor já sabe; e um servidor antigo recusa o campo)
    return { valor: valor, padrao: () => padrao, paraEnviar: () => valor() === padrao ? null : valor(), aoMudar: f => ouvintes.push(f),
             doServidor: novo => { if (novo !== "local" && novo !== "nuvem") return; if (novo !== padrao) escolhido = null; padrao = novo; pintar(); } };
  })();
  C.onde = onde;
  const nuvem = item => item && item.destino === "nuvem";
  const marca = item => nuvem(item) ? " · ☁ nuvem" : "";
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
    info.appendChild(el("small", null, "#" + item.id + " · " + rotulo(item.comando) + (item.concluido_em ? " · " + quando(item.concluido_em) : "") + marca(item) + (item.foto_id ? " · foto #" + item.foto_id : "")));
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
  C.redesenharResultados = () => { if (estado) desenharResultados(); if (C.danca) C.danca.chegaram(); };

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
    const rodando = fila.find(p => p.status === "rodando"), ativos = fila.filter(p => p.status === "rodando");
    // o PC e a nuvem geram ao mesmo tempo: a espera total é a da fila mais demorada das duas, não a soma
    const soma = lado => fila.filter(p => nuvem(p) === lado).reduce((s, p) => s + (p.restante_s || 0), 0);
    const resta = Math.max(soma(true), soma(false)), semPrevisao = fila.some(p => p.restante_s == null);
    chip.classList.toggle("ativa", !!fila.length);
    if (!fila.length) chip.textContent = "Fila vazia";
    else chip.textContent = (ativos.some(nuvem) && ativos.some(p => !nuvem(p)) ? "Gerando no PC e na nuvem"
      : rodando ? "Gerando" + (nuvem(rodando) ? " na nuvem" : "") + (rodando.progresso ? " " + rodando.progresso + "%" : "") : fila.every(nuvem) ? "Aguardando a nuvem" : "Aguardando o PC") + " · " + fila.length + " na fila" + (resta && !semPrevisao ? " · " + tempo(resta) : "");
    onde.doServidor(estado.destino);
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
  // erros que o usuário descartou da fila: só some da tela deste PC (o servidor os mostra por 24 h)
  const DESCARTADOS = "camarim.erros_descartados";
  let descartados = [];
  try { descartados = JSON.parse(localStorage.getItem(DESCARTADOS) || "[]").filter(Number.isInteger); } catch (e) { }
  function descartarErro(id) {
    descartados = descartados.filter(x => x !== id).concat(id).slice(-50);
    try { localStorage.setItem(DESCARTADOS, JSON.stringify(descartados)); } catch (e) { }
    desenharFila();
  }
  function desenharFila() {
    const fila = estado.fila || [], erros = (estado.erros || []).filter(p => !descartados.includes(p.id));
    $("est-fila-conta").textContent = fila.length ? "(" + fila.length + ")" : "";
    if (!mudou("fila", [fila, erros])) return;
    const lista = $("est-fila"); lista.replaceChildren();
    if (!fila.length && !erros.length) { lista.appendChild(el("p", "est-nada", "Nada na fila.")); return; }
    // o que deu erro há pouco: a mensagem do servidor e, nos da nuvem, o caminho de volta para o PC (o /render local N)
    erros.forEach(p => {
      const item = el("div", "fila-item erro"), topo = el("div", "fila-topo");
      topo.appendChild(el("b", null, "#" + p.id + " · " + rotulo(p.comando) + (p.duracao ? " · " + p.duracao + " s" : "") + marca(p)));
      topo.appendChild(el("span", null, "erro"));
      const pe = el("div", "fila-pe"), acoesErro = el("div", "fila-acoes");
      pe.appendChild(el("span", "fila-nome", p.titulo || ""));
      // o Dançar (Animate 2) só roda na nuvem: no PC ele é refeito com o Dançar comum (Animate 1), mesma foto e mesmo vídeo
      if (p.so_nuvem) acoesErro.appendChild(botao("Refazer", () => C.enviar("estudio_refazer", { id: p.id, destino: "local", animate1: true }), "pri",
        "Refaz no PC com o Dançar comum: o Animate 2 roda só na nuvem, então o pedido volta para a fila do PC como um Dançar comum (Animate 1), com a mesma foto e o mesmo vídeo"));
      else acoesErro.appendChild(botao("Refazer", () => C.enviar("estudio_refazer", { id: p.id, destino: "local" }), "pri",
        nuvem(p) ? "Refaz no PC: o pedido volta para a fila do ComfyUI deste PC, com tudo o que ele tinha" : "O pedido volta para a fila"));
      acoesErro.appendChild(botao("Descartar", () => descartarErro(p.id), null, "Tira este erro da fila (só nesta tela)"));
      pe.appendChild(acoesErro);
      const msg = el("div", "fila-titulo", (nuvem(p) ? "A nuvem não conseguiu: " : "Não deu certo: ") + (p.erro || "erro desconhecido"));
      msg.title = msg.textContent;          // a mensagem inteira, quando o card corta em duas linhas
      item.append(topo, msg, pe);
      lista.appendChild(item);
    });
    fila.forEach((p, i) => {
      // o andamento real do pedido que está rodando: pedaço, passo e o que falta (o servidor monta o texto)
      const anda = C.andamentoDe(p);
      const item = el("div", "fila-item " + p.status + C.classeDoAndamento(anda));
      const topo = el("div", "fila-topo");
      // um Continuar que saiu em mais de uma parte: "parte 2/3" ao lado do nome
      topo.appendChild(el("b", null, "#" + p.id + " · " + rotulo(p.comando) + (p.partes > 1 ? " · parte " + p.parte + "/" + p.partes : "") + (p.duracao ? " · " + p.duracao + " s" : "") + marca(p)));
      // o PC e a nuvem trabalham ao mesmo tempo: a posição é dentro da fila do próprio destino. Quem parte do resultado
      // de um pedido do outro destino mostra de quem espera
      const antes = fila.slice(0, i).filter(q => nuvem(q) === nuvem(p)).length;
      const vez = el("span", null, p.status === "rodando" ? (p.progresso || 0) + "%" : p.espera ? "espera o #" + p.espera : antes === 0 ? "próximo" : (antes + 1) + "º");
      if (p.status !== "rodando") vez.title = p.espera ? "Parte do resultado do pedido #" + p.espera + ", que está " + (nuvem(p) ? "no PC" : "na nuvem") + ": roda quando ele terminar"
        : (antes === 0 ? "O próximo" : "O " + (antes + 1) + "º") + " da fila " + (nuvem(p) ? "da nuvem" : "do PC") + " (o PC e a nuvem geram ao mesmo tempo)";
      topo.appendChild(vez);
      const barra = el("div", "fila-barra"); const nivel = el("i"); nivel.style.width = (p.status === "rodando" ? p.progresso || 0 : 0) + "%"; barra.appendChild(nivel);
      const pe = el("div", "fila-pe");
      const texto = el("span", "fila-anda", anda ? anda.texto : p.status === "rodando" ? (p.restante_s != null ? "falta " + tempo(p.restante_s) : "gerando…") : (p.estimado_s != null ? "leva " + tempo(p.estimado_s) : "na fila"));
      texto.title = texto.textContent; pe.appendChild(texto);
      const acoes = el("div", "fila-acoes");
      // mais de 15 min sem notícia: dá para devolver o pedido à fila (ele começa de novo) em vez de só cancelar
      if (anda && anda.alerta === "parado") acoes.appendChild(botao("Refazer", () => C.enviar("estudio_refazer", { id: p.id, destino: p.destino || "local" }), "pri",
        "Devolve este pedido para a fila: ele começa de novo"));
      acoes.appendChild(botao("Cancelar", () => C.enviar("estudio_cancelar", { id: p.id }), null, "Tira este pedido da fila"));
      pe.appendChild(acoes);
      item.append(topo, el("div", "fila-titulo", p.titulo || ""), barra, pe);
      if (p.plano) item.appendChild(planoEPrompts(p));
      lista.appendChild(item);
    });
  }
  // "Plano e prompts": o que a IA planejou para o Continuar (as partes), o prompt em inglês de cada uma, se passou na
  // verificação e quantos quadros do trecho anterior ficaram presos. Recolhido; lembra se estava aberto entre as consultas.
  const planosAbertos = new Set();
  function planoEPrompts(p) {
    const plano = p.plano, caixa = el("details", "fila-plano"); caixa.open = planosAbertos.has(p.id);
    caixa.addEventListener("toggle", () => { if (caixa.open) planosAbertos.add(p.id); else planosAbertos.delete(p.id); });
    caixa.appendChild(el("summary", null, "Plano e prompts"));
    if (plano.ideia) caixa.appendChild(el("p", "fila-plano-ideia", (plano.literal ? "Texto literal: " : "Ideia: ") + plano.ideia));
    (plano.partes || []).forEach(x => {
      const bloco = el("div", "fila-plano-parte" + (x.id === p.id ? " esta" : ""));
      const verif = x.verificado === true ? "verificação: passou" : x.verificado === false ? "verificação: não passou" : "sem verificação";
      bloco.appendChild(el("b", null, (plano.total > 1 ? "Parte " + x.parte + " de " + plano.total + " · " : "") + "#" + x.id));
      bloco.appendChild(el("small", null, [verif + (x.regenerou ? " (refeito " + x.regenerou + "×)" : ""), x.quadros_presos ? x.quadros_presos + " quadros presos" : "", x.mudanca ? "muda de posição" : ""].filter(Boolean).join(" · ")));
      if (x.acao) bloco.appendChild(el("p", null, x.acao));
      bloco.appendChild(el("p", "fila-plano-prompt", x.positivo || ""));
      if (x.falta) bloco.appendChild(el("p", "fila-plano-falta", "Faltou: " + x.falta));
      caixa.appendChild(bloco);
    });
    return caixa;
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
      b.append(topo, el("span", "trecho-nome", rotulo(t.comando) + (t.base ? " · base" : t.status !== "pronto" ? " · na fila" : "") + (nuvem(t) ? " · ☁" : "")), el("span", "trecho-titulo", t.titulo || ""));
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
    atualizarForm();
  }
  // ── As ações vêm do servidor (lidas dos manifestos dos workflows): cada uma vira um botão; as que pedem um arquivo
  //    (o vídeo de referência do Dançar, ou o que um workflow novo pedir) abrem um formulário. ──
  const TRACOS = {
    animar: '<rect x="3" y="5" width="18" height="14" rx="2"/><path d="M10 9.5v5l4.5-2.5z"/>', estender: '<path d="M4 12h12M12 6l6 6-6 6M20 5v14"/>',
    continuar: '<path d="M12 3l1.8 4.6L18 9.4l-4.2 1.8L12 16l-1.8-4.8L6 9.4l4.2-1.8zM18.5 15.5l.8 2 2 .8-2 .8-.8 2-.8-2-2-.8 2-.8z"/>',
    camera: '<path d="M4 8h3l1.5-2h7L17 8h3v11H4z"/><circle cx="12" cy="13" r="3.2"/>', editar: '<path d="M4 20h4L19 9l-4-4L4 16v4zM13.5 6.5l4 4"/>',
    danca: '<circle cx="12" cy="4.5" r="2"/><path d="M12 7v6M7 9l5 1.5L17 8M12 13l-4 7M12 13l4 3.5-1 4"/>', acao: '<path d="M13 3L5 13h6l-1 8 8-10h-6z"/>'
  };
  function desenharAcoes() {
    if (!acoes) return;                              // servidor antigo: ficam os botões fixos da página
    const caixa = $("est-botoes"); caixa.replaceChildren();
    acoes.filter(a => a.como !== "pessoa").forEach((a, i) => {
      const b = el("button", "btn est-acao" + (i === 0 ? " pri" : "")); b.type = "button"; b.dataset.comando = a.id; b.title = a.descricao || a.nome;
      b.innerHTML = '<svg viewBox="0 0 24 24">' + (TRACOS[a.icone] || TRACOS.acao) + "</svg>"; b.appendChild(document.createTextNode(a.nome));
      caixa.appendChild(b);
      const direta = a.como === "acao";
      EXIGE_TEXTO[a.id] = direta && a.pede.texto === "obrigatorio"; SEM_DURACAO[a.id] = !a.pede.duracao;
      if (direta) ROTULOS[a.comando] = ROTULOS[a.comando] || a.nome;
    });
    const precisam = acoes.filter(a => a.como === "acao" && a.pede.texto === "obrigatorio").map(a => a.nome);
    const aceitam = acoes.filter(a => a.como === "acao" && a.pede.texto === "opcional").map(a => a.nome);
    $("est-dica").textContent = (precisam.length ? precisam.join(", ") + " precisam do texto. " : "") + (aceitam.length ? aceitam.join(" e ") + " aceitam o campo vazio: a IA decide." : "");
    if (formAcao) { formAcao = acoes.find(a => a.id === formAcao.id) || null; if (!formAcao) $("est-form").hidden = true; }
    atualizarBotoes();
  }
  function origens() {
    const video = !formAcao || formAcao.pede.video || !formAcao.pede.foto, lista = [];
    if (refNome) lista.push(["arquivo", "Do PC: " + refNome]);
    (C.importados || []).filter(i => (i.tipo === "video") === video && (!video || i.serve_de_base)).slice(0, 30).forEach(i => lista.push(["importado:" + i.nome, "Importado: " + i.nome]));
    ((estado && estado.resultados) || []).filter(r => (r.tipo === "video") === video && arquivos[r.id]).forEach(r => lista.push(["render:" + r.id, "#" + r.id + " · " + (r.titulo || rotulo(r.comando)).slice(0, 50)]));
    return lista;
  }
  function atualizarForm() {
    const a = formAcao, caixa = $("est-form"); if (!a || caixa.hidden) return;
    const precisaArquivo = !!(a.pede.video || a.pede.foto), sel = $("est-form-origem"), antes = sel.value, lista = origens();
    const chave = JSON.stringify(lista);
    if (sel.dataset.chave !== chave) {
      const tinha = new Set([...sel.options].map(o => o.value)); sel.dataset.chave = chave; sel.replaceChildren();
      const vazio = el("option", null, lista.length ? "Escolha da Galeria ou dos importados…" : "Nada na Galeria ainda: use “Do PC…” ou um link"); vazio.value = ""; sel.appendChild(vazio);
      lista.forEach(par => { const o = el("option", null, par[1]); o.value = par[0]; sel.appendChild(o); });
      const novo = lista.map(par => par[0]).find(v => v.indexOf("importado:") === 0 && tinha.size > 1 && !tinha.has(v));      // acabou de chegar pelo link
      sel.value = novo || (lista.some(par => par[0] === antes) ? antes : (refNome ? "arquivo" : ""));
    }
    $("est-form-ref").hidden = !precisaArquivo;
    $("est-form-ref-rotulo").textContent = a.pede.video ? "Vídeo de referência (.mp4)" : "Foto";
    const b = estado && estado.base, urlB = b && arquivos[b.id], img = $("est-form-foto");
    img.hidden = !urlB; if (urlB) img.src = urlB; else img.removeAttribute("src");
    $("est-form-modelo").textContent = "Modelo: " + ((estado && estado.modelo && estado.modelo.nome) || "Bella (Legado)");
    $("est-form-base").textContent = a.pede.base === "foto" ? (b ? "foto base #" + b.id : "sem foto base: o servidor usa a foto da modelo, se houver") : "";
    $("est-form-modelo").parentNode.parentNode.hidden = a.pede.base !== "foto";
    const d = a.duracao, r = $("est-form-dur");
    $("est-form-dur-caixa").hidden = !d;
    if (d && r.dataset.de !== a.id) { r.dataset.de = a.id; r.min = d.min; r.max = d.max; r.value = Math.min(d.max, Math.max(d.min, d.padrao)); }
    const s = Number(r.value); $("est-form-dur-valor").textContent = s + " s";
    r.style.setProperty("--p", ((s - r.min) / Math.max(1, r.max - r.min) * 100) + "%");
    const previsto = destino => { const p = a.por_segundo && a.por_segundo[destino]; return p ? p.fixo + p.cada * s : (a.estimado_s || {})[destino]; };
    const aqui = onde.valor(), la = aqui === "nuvem" ? "local" : "nuvem", nome = { local: "No PC", nuvem: "Na nuvem" };
    const frase = x => previsto(x) != null ? nome[x] + ", cerca de " + tempo(previsto(x)).replace("~", "") : "";
    $("est-form-tempo").textContent = [frase(aqui), frase(la) && frase(la).replace(/^N/, "n") ].filter(Boolean).join("; ") + (frase(aqui) ? "." : "")
      + (a.pede.video && d ? " Um vídeo de referência mais curto que a duração manda." : "");
    const texto = $("est-texto").value.trim(), falta = precisaArquivo && !sel.value ? "Escolha o arquivo" : a.pede.texto === "obrigatorio" && !texto ? "Escreva o que deve acontecer no campo acima" : "";
    const enviar = $("est-form-enviar"); enviar.textContent = a.nome + (aqui === "nuvem" ? " na nuvem" : " no PC");
    enviar.disabled = bloqueado || !!esperando || !!falta; enviar.title = falta || a.descricao || a.nome;
  }
  function abrirForm(a) {
    formAcao = a; $("est-form").hidden = false;
    $("est-form-nome").textContent = a.nome; $("est-form-descricao").textContent = a.descricao || "";
    $("est-form-origem").dataset.chave = ""; atualizarForm();
    $("est-form").scrollIntoView({ block: "nearest", behavior: "smooth" });
  }
  function desenhar() {
    if (!estado) return;
    $("pg-estudio").classList.toggle("est-bloqueado", bloqueado);
    desenharTopo(); desenharBase(); desenharFila(); desenharResultados(); desenharTempo(); atualizarBotoes(); danca.desenhar();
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

  // ── O modal do Dançar: a foto de quem dança, o vídeo do movimento e o Gerar ──
  const danca = (() => {
    let acao = null, enviando = false, mexeu = false, esperaDoPc = null, conhecidos = new Set(), dur = 0, somLigado = false;
    let trazidos = new Set();          // vídeos que entraram pelo próprio modal (Do PC, arrastar): aparecem junto dos do Instagram e do TikTok
    const doLink = i => /saveclip|tiktok/i.test(i.nome);      // o que o saveclip.app ou o snaptik.fi entregou (é assim que o importar os nomeia)
    const modal = $("danca-modal"), video = $("danca-video"), selFoto = $("danca-foto-origem"), selVideo = $("danca-video-origem");
    const caixaDoModal = modal.querySelector(".danca-caixa");
    const relogio = s => { s = Math.max(0, s); const m = Math.floor(s / 60); return m + ":" + String(Math.floor(s - m * 60)).padStart(2, "0"); };
    const importados = () => (C.importados || []);
    const limite = () => (acao && acao.duracao && acao.duracao.max) || 30;
    // Dançar (Animate 2): o fundo vem do texto, então o mesmo modal ganha o campo Cenário (criado aqui, sem tela nova);
    // e, como o modelo só roda na nuvem, o seletor PC/Nuvem fica travado em Nuvem, com a explicação ao lado.
    const cenario = (() => {
      const caixa = el("label", "danca-cenario"), campo = el("input", "imp-link");
      caixa.style.cssText = "display:none;flex-direction:column;gap:6px;margin:0 0 12px";
      campo.id = "danca-cenario"; campo.type = "text"; campo.maxLength = 300; campo.autocomplete = "off";
      campo.style.cssText = "background:rgba(0,0,0,.25);color:inherit;border:1px solid rgba(255,255,255,.16);border-radius:10px;padding:10px 12px;font:inherit;width:100%;box-sizing:border-box";
      campo.placeholder = "ex.: num estúdio com luz neon"; campo.setAttribute("aria-label", "Cenário (opcional)");
      campo.oninput = () => { mexeu = true; };
      caixa.append(el("span", null, "Cenário (opcional)"), campo,
        el("small", null, "O Animate 2 não copia o fundo da foto: o cenário vem deste texto. Vazio, a IA descreve o lugar da foto."));
      caixa.lastChild.style.opacity = ".7";
      const pe = modal.querySelector(".danca-pe"); if (pe) pe.parentNode.insertBefore(caixa, pe);
      return { caixa: caixa, campo: campo };
    })();
    const segOnde = modal.querySelector(".seg.onde");
    const soNuvem = () => !!(acao && acao.so_nuvem);
    function travar() {
      if (!segOnde) return;
      const sim = soNuvem(), dica = (acao && acao.so_nuvem_dica) || "Roda só na nuvem.";
      segOnde.querySelectorAll("button").forEach(b => {
        b.disabled = sim && b.dataset.destino !== "nuvem";
        if (sim) b.setAttribute("aria-checked", String(b.dataset.destino === "nuvem"));
      });
      let aviso = $("danca-onde-dica");
      if (!aviso) { aviso = el("small"); aviso.id = "danca-onde-dica"; segOnde.parentNode.appendChild(aviso); }
      aviso.textContent = sim ? dica + " O modelo dele não roda no PC." : ""; aviso.hidden = !sim;
      segOnde.title = sim ? dica : "";
    }
    // As fotos da galeria de uma modelo do catálogo (Solo Models; as fotos de todos os níveis, sem os vídeos dela) não ficam
    // neste computador: são pedidas ao servidor quando a modelo é escolhida. As miniaturas chegam uma a uma, e a foto
    // escolhida (de início, a capa) é baixada inteira para a prévia. Sem fotos, fica o motivo no lugar da prévia.
    const galerias = {};                 // id da modelo → { pedindo, texto, fotos: [{id, capa, nivel, mini, url, pedida}], escolhida }
    const NIVEIS_DE_FOTO = { 1: "sensual", 2: "lingerie", 3: "topless", 4: "nu" };      // os níveis de mídia do Solo Models acima do normal
    const escolhidaDe = g => (g && g.fotos && (g.fotos.find(x => x.id === g.escolhida) || g.fotos.find(x => x.capa) || g.fotos[0])) || null;
    function pedirGaleria(id) {
      if (galerias[id]) return;
      galerias[id] = { pedindo: true, fotos: [] };
      if (C.ponteReal) C.enviar("estudio_modelo_galeria", { modelo: id });
      else setTimeout(() => { const u = (window.camarim.demoEstudio || {}).urls || {}; chegouGaleria({ modelo: id, fotos: [35, 36, 38, 39, 40, 41].map((n, i) => ({ id: "demo-" + n, capa: i === 0, mini: u[n], url: null })) }); }, 400);      // demonstração
    }
    function pedirFoto(modelo, foto) {
      if (!foto || foto.url || foto.pedida) return;
      foto.pedida = true;
      if (C.ponteReal) C.enviar("estudio_modelo_foto", { modelo: modelo, id: foto.id });
      else setTimeout(() => chegouFoto({ modelo: modelo, id: foto.id, url: foto.mini }), 300);
    }
    function chegouGaleria(m) {
      if (!m || !m.modelo) return;
      const antes = galerias[m.modelo] || {};
      galerias[m.modelo] = { fotos: Array.isArray(m.fotos) ? m.fotos : [], texto: m.texto || "", escolhida: antes.escolhida };
      desenhar();
    }
    function chegouFoto(m) {
      const g = m && galerias[m.modelo], x = g && g.fotos.find(y => y.id === m.id);
      if (!x) return;
      if (m.mini) x.mini = m.mini;
      if (m.url) x.url = m.url; else if (!m.mini) x.pedida = false;      // a foto inteira falhou: a miniatura segue na prévia
      desenhar();
    }
    function tiraFotos(modelo) {
      const caixa = $("danca-foto-tira"), g = modelo ? galerias[modelo] : null, lista = (g && g.fotos) || [];
      caixa.hidden = !lista.length;
      const chave = lista.length ? modelo + ":" + lista.map(x => x.id).join(",") : "";
      if (caixa.dataset.chave !== chave) {
        caixa.dataset.chave = chave; caixa.replaceChildren();
        lista.forEach(x => {
          const nivel = NIVEIS_DE_FOTO[x.nivel] || "";             // o nível da foto no Solo Models (o 0, normal, não leva etiqueta)
          const b = el("button", "danca-mini"); b.type = "button"; b.dataset.foto = x.id; b.title = (x.capa ? "A capa dela" : "Foto da galeria dela") + (nivel ? " · " + nivel : ""); b.setAttribute("role", "option");
          const i = el("img"); i.alt = ""; i.decoding = "async"; b.appendChild(i);
          if (x.capa || nivel) b.appendChild(el("i", null, x.capa ? "capa" : nivel));
          b.onclick = () => { const atual = galerias[modelo]; if (!atual) return; atual.escolhida = x.id; mexeu = true; desenhar(); };
          caixa.appendChild(b);
        });
      }
      const atual = escolhidaDe(g);
      caixa.querySelectorAll(".danca-mini").forEach(b => {
        const x = lista.find(y => y.id === b.dataset.foto), i = b.querySelector("img"), sim = !!atual && x === atual;
        if (x && x.mini && i.dataset.de !== x.mini) { i.dataset.de = x.mini; i.src = x.mini; }
        b.classList.toggle("escolhido", sim); b.setAttribute("aria-selected", String(sim));
      });
    }
    // de onde cada coisa pode vir: [valor, rótulo, endereço para a prévia]
    function fotos() {
      const lista = [], b = estado && estado.base;
      if (b) lista.push(["", "Foto base atual · #" + b.id + (b.titulo ? " · " + b.titulo.slice(0, 40) : ""), arquivos[b.id] || null]);
      importados().filter(i => i.tipo !== "video").slice(0, 40).forEach(i => lista.push(["importado:" + i.nome, "Importada: " + i.nome, i.url]));
      ((estado && estado.resultados) || []).filter(r => r.tipo !== "video" && arquivos[r.id] && !(b && r.id === b.id)).forEach(r => lista.push(["render:" + r.id, "Galeria · #" + r.id + " · " + (r.titulo || rotulo(r.comando)).slice(0, 44), arquivos[r.id]]));
      (catalogo || []).forEach(m => { const e = escolhidaDe(galerias[m.id]); lista.push(["modelo:" + m.id, "Modelo do catálogo: " + m.nome + " (as fotos dela)", e ? (e.url || e.mini || null) : null]); });
      return lista;
    }
    function videos() {
      const lista = [];
      // só os que vieram do Instagram ou do TikTok (é de lá que vem o movimento), mais o que foi trazido agora pelo próprio modal
      importados().filter(i => i.tipo === "video" && /\.mp4$/i.test(i.nome) && (doLink(i) || trazidos.has(i.nome))).slice(0, 60)
        .forEach(i => lista.push(["importado:" + i.nome, i.nome, i.url, i.quando || ""]));
      return lista;
    }
    function encher(sel, lista, vazio) {
      const chave = JSON.stringify(lista.map(x => x[0] + x[1]));
      if (sel.dataset.chave === chave) return;
      const antes = sel.value; sel.dataset.chave = chave; sel.replaceChildren();
      if (vazio) { const o = el("option", null, vazio); o.value = "-"; sel.appendChild(o); }
      lista.forEach(x => { const o = el("option", null, x[1]); o.value = x[0]; sel.appendChild(o); });
      if ([...sel.options].some(o => o.value === antes)) sel.value = antes;
    }
    function tira(lista) {
      const caixa = $("danca-video-tira"), chave = JSON.stringify(lista.map(x => x[0]));
      if (caixa.dataset.chave !== chave) {
        caixa.dataset.chave = chave; caixa.replaceChildren();
        if (!lista.length) caixa.appendChild(el("p", "danca-tira-vazia", "Nenhum vídeo do Instagram ou do TikTok ainda. Cole um link abaixo ou use o botão Do PC."));
        lista.forEach(x => {
          const b = el("button", "danca-mini"); b.type = "button"; b.dataset.valor = x[0]; b.title = x[1]; b.setAttribute("role", "option");
          const v = el("video"); v.muted = true; v.preload = "metadata"; v.playsInline = true; v.src = x[2] + "#t=0.5"; b.appendChild(v);
          const hora = /(\d\d:\d\d)/.exec(x[3] || ""); if (hora) b.appendChild(el("i", null, hora[1]));
          b.onclick = () => { selVideo.value = x[0]; mexeu = true; desenhar(); };
          caixa.appendChild(b);
        });
      }
      caixa.querySelectorAll(".danca-mini").forEach(b => { const sim = b.dataset.valor === selVideo.value; b.classList.toggle("escolhido", sim); b.setAttribute("aria-selected", String(sim)); });
    }
    function recorte() {
      const max = limite(), ini = Number($("danca-ini").value), fim = Number($("danca-fim").value);
      // recorta quando o vídeo passa do limite ou quando a pessoa escolheu um trecho menor que ele
      const mexido = dur > 0 && (ini > 0.05 || fim < dur - 0.05);
      return dur > max + 0.05 || mexido ? { ini: ini, fim: fim, usa: Math.max(1, fim - ini), recortar: true } : { ini: 0, fim: dur, usa: dur, recortar: false };
    }
    function desenhar() {
      if (modal.hidden || !acao) return;
      versoes(); travar();
      const idModelo = selFoto.value.indexOf("modelo:") === 0 ? selFoto.value.slice(7) : "";
      if (idModelo) { pedirGaleria(idModelo); pedirFoto(idModelo, escolhidaDe(galerias[idModelo])); }
      tiraFotos(idModelo);
      const lf = fotos(), lv = videos();
      encher(selFoto, lf, lf.length && lf[0][0] === "" ? null : "Escolha a foto…");
      encher(selVideo, lv, "Escolha o vídeo…"); tira(lv);
      // a foto
      const f = lf.find(x => x[0] === selFoto.value), img = $("danca-foto-img"), eModelo = selFoto.value.indexOf("modelo:") === 0;
      const temFoto = !!f && selFoto.value !== "-";
      img.hidden = !(f && f[2]); if (f && f[2]) { if (img.dataset.de !== f[2]) { img.dataset.de = f[2]; img.src = f[2]; } } else { img.removeAttribute("src"); img.dataset.de = ""; }
      $("danca-foto-vazio").hidden = !!(f && f[2]);
      const dela = eModelo ? galerias[idModelo] : null;
      $("danca-foto-vazio").textContent = eModelo ? (dela && dela.texto ? dela.texto : dela && !dela.pedindo && !dela.fotos.length ? "Esta modelo não tem fotos liberadas no Solo Models." : "Buscando as fotos desta modelo no Solo Models…") : temFoto ? "Baixando a foto…" : "Escolha a foto, ou arraste para cá";
      $("danca-lado-foto").classList.toggle("pronto", temFoto);
      // o vídeo
      const v = lv.find(x => x[0] === selVideo.value), temVideo = !!v;
      if (v) { if (video.dataset.de !== v[2]) { video.dataset.de = v[2]; dur = 0; video.src = v[2]; video.muted = !somLigado; video.play().catch(() => { }); } }
      else if (video.dataset.de) { video.pause(); video.removeAttribute("src"); video.dataset.de = ""; video.load(); dur = 0; }
      video.hidden = !temVideo; $("danca-video-vazio").hidden = temVideo; $("danca-som").hidden = !temVideo;
      $("danca-som").textContent = somLigado ? "som ligado" : "som desligado";
      $("danca-lado-video").classList.toggle("pronto", temVideo);
      const max = limite(), longo = temVideo && dur > max + 0.05, r = recorte();
      const comTrecho = temVideo && dur > 1.5;              // dá para usar só um pedaço do vídeo, mesmo dentro do limite
      $("danca-recorte").hidden = !comTrecho;
      if (comTrecho) {
        ["danca-ini", "danca-fim"].forEach(id => { $(id).max = dur.toFixed(1); });
        $("danca-ini-valor").textContent = relogio(r.ini); $("danca-fim-valor").textContent = relogio(r.fim);
      }
      $("danca-video-info").textContent = !temVideo ? "Um vídeo .mp4 de até 50 MB. A dança vai até " + max + " s."
        : !dur ? "Lendo o vídeo…"
        : longo ? "O vídeo tem " + dur.toFixed(1).replace(".", ",") + " s e o limite é " + max + " s: serão usados " + r.usa.toFixed(1).replace(".", ",") + " s, de " + relogio(r.ini) + " a " + relogio(r.fim) + ". Ajuste o início e o fim abaixo."
        : r.recortar ? "O vídeo tem " + dur.toFixed(1).replace(".", ",") + " s: serão usados " + r.usa.toFixed(1).replace(".", ",") + " s, de " + relogio(r.ini) + " a " + relogio(r.fim) + "."
        : "Duração: " + dur.toFixed(1).replace(".", ",") + " s. Para usar só um pedaço, ajuste o início e o fim abaixo.";
      // o tempo previsto, pelo que o servidor informou (custo da nuvem só na aba Admin)
      const s = temVideo && dur ? r.usa : max / 2, onde2 = soNuvem() ? "nuvem" : onde.valor();
      const segundos = d => { const p = acao.por_segundo && acao.por_segundo[d]; return p ? p.fixo + p.cada * s : (acao.estimado_s || {})[d]; };
      const frase = d => segundos(d) != null ? (d === "nuvem" ? "Na nuvem" : "No PC") + ": cerca de " + tempo(segundos(d)).replace("~", "") : "";
      $("danca-tempo").textContent = (temVideo && dur ? "" : "Para um vídeo de " + Math.round(s) + " s. ") + frase(onde2) + ".";
      $("danca-tempo").title = soNuvem() ? "" : frase(onde2 === "nuvem" ? "local" : "nuvem");
      const falta = !temFoto ? "Falta a foto de quem dança." : !temVideo ? "Falta o vídeo do movimento." : !dur ? "Lendo o vídeo…" : "";
      $("danca-falta").textContent = enviando ? "Enviando… pode levar um minuto." : falta;
      const gerar = $("danca-gerar"); gerar.disabled = enviando || bloqueado || !!falta;
      gerar.textContent = enviando ? "Enviando…" : "Gerar " + (onde2 === "nuvem" ? "na nuvem" : "no PC");
    }
    function erro(texto) { const r = $("danca-resposta"); r.hidden = !texto; r.textContent = texto || ""; r.className = "est-resposta" + (texto ? " erro" : ""); }
    function fechar(forcar) {
      if (enviando) return;
      if (mexeu && !forcar) { $("danca-confirma").hidden = false; $("danca-confirma-nao").focus(); return; }
      video.pause(); video.removeAttribute("src"); video.dataset.de = ""; video.load();
      modal.hidden = true; acao = null; mexeu = false; $("danca-confirma").hidden = true; erro("");
    }
    // Dança V1 (Wan Animate, o Dançar de sempre) ou Dança V2 (Wan Animate 2): as duas ações do servidor abrem este mesmo
    // modal, e a escolha fica aqui dentro. Trocar de versão mantém a foto, o vídeo e o trecho já escolhidos.
    const VERSOES = { danca: ["Dança V1", "Wan Animate: mantém o fundo da foto. Roda no PC ou na nuvem."],
                      danca2: ["Dança V2", "Wan Animate 2: lê o movimento direto do vídeo; o cenário vem do texto. Só na nuvem."] };
    const dancas = () => (acoes || []).filter(x => x.como === "danca");
    function versoes() {
      const lista = dancas(), seg = $("danca-versao-seg"), chave = lista.map(x => x.id).join(",");
      $("danca-versao").hidden = lista.length < 2;
      if (seg.dataset.chave !== chave) {
        seg.dataset.chave = chave; seg.replaceChildren();
        lista.forEach((x, i) => {
          const v = VERSOES[x.id] || ["Dança V" + (i + 1), x.descricao || x.nome], b = el("button", null, v[0]);
          b.type = "button"; b.setAttribute("role", "radio"); b.dataset.versao = x.id; b.title = v[1];
          b.onclick = () => { const nova = dancas().find(y => y.id === x.id); if (!nova || enviando || (acao && nova.id === acao.id)) return; acao = nova; mexeu = true; aplicar(); desenhar(); };
          seg.appendChild(b);
        });
      }
      seg.querySelectorAll("button").forEach(b => { b.setAttribute("aria-checked", String(!!acao && b.dataset.versao === acao.id)); b.disabled = enviando; });
      const atual = acao && (VERSOES[acao.id] || [null, acao.descricao]); $("danca-versao-dica").textContent = (atual && atual[1]) || "";
    }
    // o que muda de uma versão para a outra: o título, o campo Cenário, a trava do seletor PC/Nuvem e o limite do trecho
    function aplicar() {
      const a = acao, comCenario = !!(a.pede && a.pede.cenario), sub = modal.querySelector(".danca-topo p");
      $("danca-titulo").textContent = a.nome || "Dançar";
      if (sub) sub.textContent = comCenario ? "A pessoa da foto repete o movimento do vídeo, lido direto pelo Wan Animate 2. O fundo vem do cenário escrito, não da foto."
        : "A pessoa da foto repete o movimento do vídeo.";
      cenario.caixa.style.display = comCenario ? "flex" : "none";
      if (segOnde) segOnde.querySelectorAll("button").forEach(b => b.setAttribute("aria-checked", String(b.dataset.destino === onde.valor())));
      const max = limite(), i = $("danca-ini"), f = $("danca-fim");              // o trecho já escolhido cabe no limite da versão nova
      if (dur > 0 && Number(f.value) - Number(i.value) > max) f.value = (Number(i.value) + max).toFixed(1);
    }
    function abrir(a) {
      acao = a; enviando = false; mexeu = false; esperaDoPc = null; dur = 0; somLigado = false; trazidos = new Set();
      caixaDoModal.style.removeProperty("--dx"); caixaDoModal.style.removeProperty("--dy"); $("danca-video-tira").dataset.chave = "";
      cenario.campo.value = ""; aplicar(); Object.keys(galerias).forEach(k => { if (!galerias[k].fotos.length) delete galerias[k]; });      // a galeria que não veio é pedida de novo
      selFoto.dataset.chave = selVideo.dataset.chave = ""; selFoto.replaceChildren(); selVideo.replaceChildren();
      $("danca-ini").value = 0; $("danca-fim").value = limite(); $("danca-confirma").hidden = true; erro("");
      conhecidos = new Set(importados().map(i => i.nome));
      modal.hidden = false; desenhar();
      if (estado && estado.base) selFoto.value = "";
      desenhar(); setTimeout(() => { const alvo = selFoto.value === "-" || !selFoto.options.length ? selFoto : ($("danca-video-tira").querySelector(".danca-mini") || $("danca-video-pc")); alvo.focus(); }, 0);
    }
    // um arquivo trazido do PC (ou do Instagram) entra pelos importados; quando ele aparece, é escolhido no espaço que pediu
    function chegaram() {
      if (modal.hidden) return;
      const novos = importados().filter(i => !conhecidos.has(i.nome)); conhecidos = new Set(importados().map(i => i.nome));
      selFoto.dataset.chave = selVideo.dataset.chave = ""; desenhar();
      novos.forEach(i => {
        const eVideo = i.tipo === "video";
        if (eVideo && esperaDoPc !== "foto" && /\.mp4$/i.test(i.nome)) { trazidos.add(i.nome); selVideo.dataset.chave = ""; desenhar(); selVideo.value = "importado:" + i.nome; mexeu = true; }
        if (!eVideo && esperaDoPc !== "video") { selFoto.value = "importado:" + i.nome; mexeu = true; }
      });
      if (novos.length) { esperaDoPc = null; erro(""); desenhar(); }
    }
    function soltar(lado, qual) {
      ["dragenter", "dragover"].forEach(n => lado.addEventListener(n, e => { e.preventDefault(); e.stopPropagation(); lado.classList.add("sobre"); }));
      lado.addEventListener("dragleave", e => { if (e.target === lado) lado.classList.remove("sobre"); });
      lado.addEventListener("drop", e => {
        e.preventDefault(); e.stopPropagation(); lado.classList.remove("sobre");
        const f = e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files[0]; if (!f) return;
        esperaDoPc = qual;
        if (C.ponteReal && window.chrome.webview.postMessageWithAdditionalObjects) window.chrome.webview.postMessageWithAdditionalObjects({ acao: "importar_soltar" }, [f]);
        else erro("Use o botão “Do PC…” para escolher o arquivo.");
      });
    }
    selFoto.onchange = () => { mexeu = true; desenhar(); }; selVideo.onchange = () => { mexeu = true; desenhar(); };
    $("danca-foto-pc").onclick = () => { esperaDoPc = "foto"; C.enviar("importar_escolher"); };
    $("danca-video-pc").onclick = () => { esperaDoPc = "video"; C.enviar("importar_escolher"); };
    $("danca-insta").addEventListener("submit", () => { esperaDoPc = "video"; });
    $("danca-som").onclick = () => { somLigado = !somLigado; video.muted = !somLigado; desenhar(); };
    video.addEventListener("loadedmetadata", () => { dur = isFinite(video.duration) ? video.duration : 0; $("danca-ini").value = 0; $("danca-fim").value = Math.min(dur, limite()); desenhar(); });
    video.addEventListener("timeupdate", () => { const r = recorte(); if (r.recortar && (video.currentTime < r.ini - 0.2 || video.currentTime > r.fim)) { try { video.currentTime = r.ini; } catch (e) { } } });
    const ajustar = qual => {                              // o trecho fica entre 1 s e o limite: mexer numa ponta arrasta a outra
      const max = limite(), i = $("danca-ini"), f = $("danca-fim"); let a = Number(i.value), b = Number(f.value);
      if (qual === "ini") { a = Math.min(a, dur - 1); if (b - a > max) b = a + max; if (b - a < 1) b = Math.min(dur, a + 1); }
      else { b = Math.max(b, 1); if (b - a > max) a = b - max; if (b - a < 1) a = Math.max(0, b - 1); }
      i.value = a.toFixed(1); f.value = b.toFixed(1); mexeu = true; try { video.currentTime = qual === "ini" ? a : Math.max(a, b - 1.5); } catch (e) { }
      desenhar();
    };
    $("danca-ini").addEventListener("input", () => ajustar("ini")); $("danca-fim").addEventListener("input", () => ajustar("fim"));
    soltar($("danca-lado-foto"), "foto"); soltar($("danca-lado-video"), "video");
    // a janela se move arrastando o cabeçalho (sem sair da tela), para dar para ver o que está atrás
    const topo = $("danca-topo"); let arraste = null;
    topo.addEventListener("pointerdown", e => {
      if (e.button !== 0 || e.target.closest("button")) return;
      const s = getComputedStyle(caixaDoModal);
      arraste = { x: e.clientX, y: e.clientY, dx: parseFloat(s.getPropertyValue("--dx")) || 0, dy: parseFloat(s.getPropertyValue("--dy")) || 0, r: caixaDoModal.getBoundingClientRect() };
      topo.setPointerCapture(e.pointerId); topo.classList.add("movendo"); e.preventDefault();
    });
    topo.addEventListener("pointermove", e => {
      if (!arraste) return;
      const a = arraste, mx = e.clientX - a.x, my = e.clientY - a.y;
      const x = Math.max(80 - a.r.right, Math.min(innerWidth - 80 - a.r.left, mx)), y = Math.max(-a.r.top, Math.min(innerHeight - 60 - a.r.top, my));
      caixaDoModal.style.setProperty("--dx", (a.dx + x) + "px"); caixaDoModal.style.setProperty("--dy", (a.dy + y) + "px");
    });
    const soltou = () => { arraste = null; topo.classList.remove("movendo"); };
    topo.addEventListener("pointerup", soltou); topo.addEventListener("pointercancel", soltou);
    $("danca-fechar").onclick = () => fechar(false);
    $("danca-confirma-sim").onclick = () => fechar(true);
    $("danca-confirma-nao").onclick = () => { $("danca-confirma").hidden = true; };
    modal.addEventListener("mousedown", e => { if (e.target === modal) fechar(false); });
    document.addEventListener("keydown", e => { if (e.key === "Escape" && !modal.hidden) { e.stopPropagation(); e.preventDefault(); fechar(false); } }, true);
    $("danca-gerar").onclick = () => {
      if (!acao || enviando || $("danca-gerar").disabled) return;
      const r = recorte(), f = selFoto.value, eModelo = f.indexOf("modelo:") === 0;
      enviando = true; erro(""); $("danca-confirma").hidden = true; desenhar();
      const daModelo = eModelo ? escolhidaDe(galerias[f.slice(7)]) : null;      // a foto escolhida na galeria dela (sem escolha, a capa)
      C.enviar("estudio_danca", { video: selVideo.value, foto: eModelo ? "" : f, modelo: eModelo ? f.slice(7) : "", midia: daModelo ? daModelo.id : "",
        recortar: r.recortar, ini: r.ini, fim: r.fim,
        duracao: Math.max(1, Math.min(limite(), Math.ceil(r.usa - 0.05))), destino: soNuvem() ? "nuvem" : onde.paraEnviar(),
        // "versao", e não "acao": esse é o nome da própria mensagem, e um campo igual a trocaria por "danca2" no caminho
        versao: acao.comando || "danca", cenario: acao.pede && acao.pede.cenario ? cenario.campo.value.trim() : "" });
    };
    onde.aoMudar(() => desenhar());
    return { abrir: abrir, aberto: () => !modal.hidden, desenhar: desenhar, chegaram: chegaram, galeria: chegouGaleria, foto: chegouFoto,
             respondeu: m => { enviando = false; if (m.ok) { mexeu = false; fechar(true); } else { erro(m.texto || "Não deu certo."); desenhar(); } } };
  })();
  C.danca = danca;

  // ── Do C# ──────────────────────────────────────────────────
  // O andamento de um pedido rodando, como o servidor mandou: {porcento, texto, alerta, atrasado, ...} (ou null).
  // `alerta`: "silencio" (mais de 3 min sem notícia) | "parado" (mais de 15: cancelar ou refazer).
  C.andamentoDe = p => (p && p.status === "rodando" && p.andamento) || null;
  C.classeDoAndamento = a => !a ? "" : (a.alerta ? " " + a.alerta : "") + (a.atrasado ? " atrasado" : "");
  C.filaAgora = {};                        // id → pedido da fila, da última consulta (o editor mostra o andamento dos trechos)
  C.receptores.estudio_estado = m => {
    estado = m.dados || {}; arquivos = Object.assign({}, arquivos, m.arquivos || {});
    if (bloqueado) { bloqueado = false; }
    C.filaAgora = {}; (estado.fila || []).forEach(p => { C.filaAgora[p.id] = p; });
    desenhar();
    if (C.aoAndamento) C.aoAndamento();
    if (C.aoEstado) C.aoEstado(estado);          // a Galeria aproveita a mesma consulta
  };
  C.receptores.estudio_modelo_galeria = m => danca.galeria(m);
  C.receptores.estudio_modelo_foto = m => danca.foto(m);
  C.receptores.estudio_acoes = m => { acoes = Array.isArray(m.acoes) && m.acoes.length ? m.acoes : null; if (m.destino) onde.doServidor(m.destino); desenharAcoes(); };
  C.receptores.estudio_ref = m => { refNome = m.nome || null; $("est-form-origem").dataset.chave = ""; atualizarForm(); $("est-form-origem").value = "arquivo"; atualizarForm(); };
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
    const daqui = ["acao", "pessoa", "base", "arquivo", "danca", "workflow", "destino", "refazer", "estudio_acao", "estudio_pessoa", "estudio_soltar", "estudio_escolher",
      "estudio_danca", "estudio_workflow", "estudio_ref_escolher", "estudio_destino", "estudio_refazer"].includes(m.pedido);
    if (["acao", "estudio_acao", "pessoa", "estudio_pessoa", "danca", "estudio_danca", "workflow", "estudio_workflow"].includes(m.pedido)) {
      const era = esperando; esperando = null;
      const doForm = m.pedido.indexOf("danca") >= 0 || m.pedido.indexOf("workflow") >= 0;
      if (m.ok && doForm) { $("est-form").hidden = true; formAcao = null; }
      if (m.ok && era && era !== "pessoa" && !doForm) $("est-texto").value = "";
      if (m.ok && era === "pessoa") $("est-pessoa-texto").value = "";
      atualizarBotoes();
    }
    if (danca.aberto() && (m.pedido === "danca" || m.pedido === "estudio_danca")) { danca.respondeu(m); if (!m.ok) { if (C.aoResponder) C.aoResponder(m); return; } }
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
      C.enviar("estudio_pessoa", { texto: $("est-pessoa-texto").value.trim(), destino: onde.paraEnviar() });
    };
    $("est-texto").addEventListener("input", atualizarBotoes);
    $("est-dur").addEventListener("input", duracao);
    document.querySelectorAll("#est-destino button").forEach(b => b.onclick = () => { if (b.dataset.destino !== onde.padrao()) C.enviar("estudio_destino", { destino: b.dataset.destino }); });
    onde.aoMudar(() => atualizarForm());
    $("est-form-fechar").onclick = () => { $("est-form").hidden = true; formAcao = null; };
    $("est-form-pc").onclick = () => C.enviar("estudio_ref_escolher", { tipo: formAcao && formAcao.pede.foto && !formAcao.pede.video ? "foto" : "video" });
    $("est-form-origem").onchange = atualizarForm; $("est-form-dur").addEventListener("input", atualizarForm);
    $("est-form-enviar").onclick = () => {
      const a = formAcao; if (!a || esperando || bloqueado) return;
      const msg = { origem: $("est-form-origem").value, texto: a.pede.texto === "nao" ? "" : $("est-texto").value.trim(), duracao: a.duracao ? Number($("est-form-dur").value) : null, destino: onde.paraEnviar() };
      esperando = a.id; atualizarBotoes(); resposta("Enviando o arquivo… pode levar um minuto.", "espera");
      if (a.como === "danca") C.enviar("estudio_danca", msg); else C.enviar("estudio_workflow", Object.assign(msg, { workflow: a.workflow }));
    };
    $("est-botoes").addEventListener("click", e => {
      const b = e.target.closest(".est-acao"); if (!b || b.disabled) return;
      const comando = b.dataset.comando, texto = $("est-texto").value.trim();
      if (esperando || bloqueado) return;
      const acao = acoes && acoes.find(a => a.id === comando);
      if (acao && acao.como === "danca") return danca.abrir(acao);
      if (acao && acao.como !== "acao") return abrirForm(acao);
      if (EXIGE_TEXTO[comando] && !texto) { $("est-texto").focus(); return resposta("Escreva o que deve acontecer. Ex.: " + (comando === "fotoedit" ? "sentada no balcão da cozinha" : "ela vira de costas, a câmera não se move"), "erro"); }
      esperando = comando; atualizarBotoes();
      resposta(comando === "continuar" || comando === "corte" ? "A IA está escrevendo o próximo trecho… pode levar até um minuto." : "Enviando para a fila…", "espera");
      // "Usar meu texto literal": no Continuar, o texto vai com "!" na frente (a IA só traduz)
      const literal = comando === "continuar" && $("est-literal").checked && texto && texto[0] !== "!";
      C.enviar("estudio_acao", { comando: comando, texto: (literal ? "!" : "") + texto, duracao: SEM_DURACAO[comando] ? null : Number($("est-dur").value), destino: onde.paraEnviar() });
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
    // ?anda=silencio | parado | atrasado mostra os avisos do andamento
    const anda = new URLSearchParams(location.search).get("anda");
    const andamentoDemo = anda === "parado" ? { porcento: 62, texto: "Sem notícias da GPU há 16 min · você pode cancelar ou refazer", alerta: "parado", atrasado: false }
      : anda === "silencio" ? { porcento: 62, texto: "Sem notícias da GPU há 4 min · Pedaço 5 de 8 · passo 4/6", alerta: "silencio", atrasado: false }
      : anda === "atrasado" ? { porcento: 93, texto: "Demorando mais que o previsto · ainda rodando · há 22 min", alerta: null, atrasado: true }
      : { porcento: 62, texto: "Pedaço 5 de 8 · passo 4/6 · faltam ~6 min", alerta: null, atrasado: false };
    const item = (id, comando, tipo, titulo, extra) => Object.assign({ id: id, comando: comando, tipo: tipo, status: "pronto", progresso: 100, titulo: titulo, tem_arquivo: true, concluido_em: new Date(Date.now() - (60 - id) * 3600e3).toISOString() }, extra || {});
    const resultados = [item(41, "estender", "video", "ela olha por cima do ombro", { duracao: 6, video_total: 18 }), item(40, "continuar", "video", "continuação automática", { duracao: 6, video_total: 12 }),
      item(39, "animafoto", "video", "ela vira de costas, a câmera não se move", { duracao: 6, video_total: 6 }), item(38, "fotoedit", "imagem", "sentada no balcão da cozinha"), item(36, "cosplay", "imagem", "Cosplay de elfa da floresta"), item(35, "modelo", "imagem", "Ruiva na praia")];
    const urls = {}; [[41, "#5b4636", "#c98a60", "vídeo 18 s"], [40, "#4a3b33", "#b97b6a", "vídeo 12 s"], [39, "#3d342c", "#a8795a", "vídeo 6 s"], [38, "#6b4a3a", "#e8c27a", "foto"], [36, "#3f4a3a", "#9bb07a", "cosplay"], [35, "#7a4b4f", "#e58fa5", "modelo"]].forEach(x => urls[x[0]] = cor(x[1], x[2], x[3]));
    window.camarim.demoEstudio = { resultados: resultados, urls: urls };
    C.receptores.estudio_estado({ dados: {
      base: resultados[3], video_base: null, autorender: true, servidor_pronto: true, destino: "local",
      erros: new URLSearchParams(location.search).get("erro") ? [Object.assign(item(45, "continuar", "video", "continuação automática", { duracao: 6, destino: "nuvem" }), { status: "erro", erro: "a nuvem não conseguiu gerar este pedido agora" })] : [],
      modelo: { id: "m1", nome: "Bella", erro: null, catalogo: [{ id: "m1", nome: "Bella" }, { id: "m2", nome: "Kellen Iara" }, { id: "m3", nome: "Luna" }] },
      fila: [Object.assign(item(43, "corte", "video", "corte: close no rosto dela", { duracao: 8, destino: "nuvem" }), { status: "rodando", progresso: 62, estimado_s: 240, restante_s: 91, andamento: andamentoDemo, parte: 2, partes: 3, plano: new URLSearchParams(location.search).get("plano") ? { ideia: "ela se vira, apoia as mãos e os joelhos na cama, ele vai para trás dela, depois a câmera se afasta", literal: false, total: 3, parte: 2, partes: [
          { id: 42, parte: 1, status: "pronto", acao: "ela solta, se vira e apoia as mãos e os joelhos na cama", positivo: "She lets go, turns around and places her hands and knees on the bed.", mudanca: true, verificado: true, regenerou: 0, falta: "", quadros_presos: 5 },
          { id: 43, parte: 2, status: "rodando", acao: "ele se posiciona atrás dela", positivo: "He moves behind her and holds her waist, static camera.", mudanca: false, verificado: false, regenerou: 1, falta: "the hands on her waist", quadros_presos: 22 },
          { id: 44, parte: 3, status: "pendente", acao: "a câmera se afasta um pouco", positivo: "The camera slowly pulls back and shows both of them.", mudanca: true, verificado: true, regenerou: 0, falta: "", quadros_presos: 5 }] } : null }),
        Object.assign(item(44, "fotoedit", "imagem", "de vestido vermelho na varanda"), { status: "pendente", progresso: 0, estimado_s: 150, restante_s: 150 })],
      linha_do_tempo: [Object.assign({ base: false }, resultados[2]), Object.assign({ base: false }, resultados[1]), Object.assign({ base: true }, resultados[0]),
        Object.assign(item(43, "corte", "video", "corte: close no rosto dela", { duracao: 8 }), { status: "rodando", base: false })],
      resultados: resultados, duracao: { min: 3, max: 15, padrao: 6 } }, arquivos: urls });
    const pede = (base, texto, extra) => Object.assign({ base: base, video: false, foto: false, texto: texto, duracao: true }, extra || {});
    const acao = (id, nome, icone, p, extra) => Object.assign({ id: id, comando: id, workflow: "video_ref_latente", como: "acao", nome: nome, descricao: "", icone: icone, tipo: "video", pede: p, duracao: { min: 3, max: 15, padrao: 6 }, estimado_s: { local: 160, nuvem: 45 }, por_segundo: null }, extra || {});
    C.receptores.estudio_acoes({ destino: "local", acoes: [acao("animafoto", "Animar", "animar", pede("foto", "obrigatorio")), acao("estender", "Estender", "estender", pede("video", "obrigatorio")),
      acao("continuar", "Continuar", "continuar", pede("video", "opcional")), acao("corte", "Corte de câmera", "camera", pede("video", "opcional")),
      acao("fotoedit", "Editar foto", "editar", pede("foto", "obrigatorio", { duracao: false }), { duracao: null, tipo: "imagem" }),
      acao("danca", "Dançar", "danca", pede("foto", "nao", { video: true }), { como: "danca", workflow: "danca", descricao: "A modelo da foto base repete o movimento do vídeo de referência.", duracao: { min: 1, max: 30, padrao: 15 }, estimado_s: { local: 1200, nuvem: 150 }, por_segundo: { local: { fixo: 0, cada: 222 }, nuvem: { fixo: 60, cada: 25 } } })] });
    acoes.push(acao("danca2", "Dançar (Animate 2)", "danca", pede("foto", "nao", { video: true, cenario: true }), { como: "danca", workflow: "danca2", so_nuvem: true, so_nuvem_dica: "O Dançar com Animate 2 roda só na nuvem.",
      descricao: "A pessoa da foto repete o movimento do vídeo (Animate 2). O cenário vem do texto.", duracao: { min: 1, max: 30, padrao: 30 }, estimado_s: { local: null, nuvem: 300 }, por_segundo: { nuvem: { fixo: 60, cada: 90 } } }));
    desenharAcoes();
    if (new URLSearchParams(location.search).get("form") === "danca2") setTimeout(() => danca.abrir(acoes.find(a => a.id === "danca2")), 300);
    if (new URLSearchParams(location.search).get("form") === "danca") setTimeout(() => { onde.doServidor("nuvem"); danca.abrir(acoes.find(a => a.id === "danca")); }, 300);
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
