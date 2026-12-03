/* Solo Camarim — Galeria: todos os resultados prontos do Solo Render da conta (não só os do Estúdio), do mais novo
   para o mais antigo. É a aba "Todos os resultados"; a aba "Criar" fica no criar.js.

   tela → C#  {acao: "galeria_listar" (tipo, modelo, antes) | "galeria_base" (id, midia) | "midia_pasta" | "midia_salvar"}
   C# → tela  {tipo: "galeria_itens"}  (e "estudio_midia" quando um arquivo termina de baixar)
   Tudo que aparece aqui é copiado para Imagens\Solo Camarim\AAAA-MM-DD, porque o servidor apaga os antigos. */
(function () {
  "use strict";
  const C = window.camarim;
  if (!C || C.mini) return;
  const $ = id => document.getElementById(id);
  const el = (tag, classe, texto) => { const e = document.createElement(tag); if (classe) e.className = classe; if (texto != null) e.textContent = texto; return e; };

  let itens = [], arquivos = {}, temMais = false, carregando = false, pedida = false;
  let pedidaPor = 0;          // o resultado novo que já fez a lista se atualizar sozinha (uma vez por resultado, nunca em laço)
  const filtro = { tipo: "", modelo: "" };
  const nomes = {};          // id da modelo → nome (vem do Estúdio)

  function extras(item) {
    if (item.tipo === "video")
      return [{ texto: "Continuar este vídeo", pri: true, dica: "Vira o vídeo base: as próximas ações do Estúdio continuam dele", acao: () => C.enviar("galeria_base", { id: item.id, midia: "video" }) }];
    return [{ texto: "Usar como base", pri: true, dica: "Vira a foto base do Estúdio (editar, animar, adicionar pessoa)", acao: () => C.enviar("galeria_base", { id: item.id, midia: "imagem" }) }];
  }
  C.redesenharGaleria = () => desenhar();
  C.acoesDoVisor = item => item.importado ? [] : (C.pagina() === "galeria" || arquivos[item.id]) && item.status === "pronto" ? extras(item).filter(x => item.tipo === "video" || arquivos[item.id]) : [];

  function cartao(item) {
    const url = arquivos[item.id];
    const botoes = extras(item).filter(() => item.tipo === "video" || url).map(x => C.botao(x.texto, x.acao, "pri", x.dica));
    const card = C.cartao(item, url, botoes);
    if (item.modelo_id && nomes[item.modelo_id]) card.querySelector(".midia-info small").textContent += " · " + nomes[item.modelo_id];
    return card;
  }
  // Cada cartão tem uma chave com tudo o que muda o desenho dele. Redesenhar só troca o que mudou: um cartão igual fica
  // onde está, com o vídeo dele carregado (recriar tudo a cada consulta fazia os vídeos piscarem e o clique se perder).
  const chaveDe = i => ["r", i.id, arquivos[i.id] || "", i.status, i.titulo || "", i.tem_arquivo ? 1 : 0, i.rascunho ? 1 : 0, i.destino || "", i.foto_id || "", (i.modelo_id && nomes[i.modelo_id]) || ""].join("|");
  const chaveDeFora = i => ["f", i.nome, i.url || "", i.tamanho || 0, i.serve_de_base ? 1 : 0].join("|");
  function desenhar() {
    const grade = $("gal-grade");
    // o que foi importado de fora entra na mesma grade, no começo (some com o filtro de modelo, que é só do Solo Render)
    const de_fora = filtro.modelo ? [] : (C.importados || []).filter(i => !filtro.tipo || i.tipo === filtro.tipo);
    const querido = de_fora.map(i => [chaveDeFora(i), () => C.cartaoImportado(i)]).concat(itens.map(i => [chaveDe(i), () => cartao(i)]));
    if (!querido.length) querido.push(["vazio|" + (carregando ? "c" : filtro.tipo || filtro.modelo ? "f" : "n"), () => el("p", "est-nada", carregando ? "Carregando…" : filtro.tipo || filtro.modelo ? "Nada com esse filtro." : "Ainda não há resultados. Crie um prompt com o autorender ligado ou use o Estúdio.")]);
    const atuais = Array.from(grade.children), mesmos = atuais.length === querido.length && atuais.every((n, k) => n.dataset.chave === querido[k][0]);
    if (!mesmos) {
      const guardados = new Map(); atuais.forEach(n => { if (n.dataset.chave) guardados.set(n.dataset.chave, n); });
      const nos = querido.map(par => { let n = guardados.get(par[0]); if (n) guardados.delete(par[0]); else { n = par[1](); n.dataset.chave = par[0]; } return n; });
      // só mexe do primeiro cartão diferente em diante: os de cima nem saem do lugar
      let k = 0; while (k < atuais.length && k < nos.length && atuais[k] === nos[k]) k++;
      atuais.slice(k).forEach(n => { if (nos.indexOf(n) < 0) n.remove(); });
      for (let j = k; j < nos.length; j++) { if (grade.children[j] !== nos[j]) grade.insertBefore(nos[j], grade.children[j] || null); }
      while (grade.children.length > nos.length) grade.lastChild.remove();
    }
    $("gal-mais").hidden = !temMais; $("gal-mais").disabled = carregando;
    $("gal-conta").textContent = itens.length ? itens.length + (temMais ? "+" : "") + " na tela · tudo é guardado em Imagens\\Solo Camarim" : "fotos e vídeos prontos da sua conta";
    document.querySelectorAll("#gal-tipo button").forEach(b => b.setAttribute("aria-checked", String(b.dataset.tipo === filtro.tipo)));
  }
  // `manter`: a lista se atualiza sozinha (chegou resultado novo) sem esvaziar a tela enquanto a resposta não vem
  function listar(continuar, manter) {
    if (carregando) return;
    carregando = true; pedida = true;
    if (!continuar && !manter) { itens = []; temMais = false; }
    desenhar();
    C.enviar("galeria_listar", { tipo: filtro.tipo, modelo: filtro.modelo, antes: continuar && itens.length ? itens[itens.length - 1].id : 0 });
    setTimeout(() => { if (carregando) { carregando = false; desenhar(); } }, 30000);      // a rede caiu: destrava o botão
  }
  function aviso(texto) { const a = $("gal-aviso"); a.hidden = !texto; a.textContent = texto || ""; }
  function modelos(lista) {
    const sel = $("gal-modelo"), atual = sel.value;
    (lista || []).forEach(m => { nomes[m.id] = m.nome; });
    const chave = JSON.stringify(lista || []); if (sel.dataset.chave === chave) return; sel.dataset.chave = chave;
    sel.replaceChildren();
    [["", "Todas as modelos"], ["-", "Sem modelo (prompts e fotos enviadas)"]].concat((lista || []).map(m => [m.id, m.nome])).forEach(par => {
      const o = el("option", null, par[1]); o.value = par[0]; sel.appendChild(o);
    });
    sel.value = Array.from(sel.options).some(o => o.value === atual) ? atual : "";
  }

  // ── Do C# ──
  C.receptores.galeria_itens = m => {
    carregando = false; aviso("");
    if ((m.filtro_tipo || "") !== filtro.tipo || (m.filtro_modelo || "") !== filtro.modelo) return;      // resposta de um filtro antigo
    arquivos = Object.assign(arquivos, m.arquivos || {});
    const novos = m.itens || [];
    if (m.continua) { const tem = new Set(itens.map(i => i.id)); itens = itens.concat(novos.filter(i => !tem.has(i.id))); }
    else itens = novos;
    temMais = !!m.tem_mais;
    desenhar();
  };
  C.aoChegarMidia = (id, url) => {
    arquivos[id] = url;
    if (itens.some(i => i.id === id)) desenhar();          // só o cartão dele muda de chave e é trocado
  };
  C.aoEstado = estado => {
    modelos((estado.modelo || {}).catalogo || null);
    // um resultado novo ficou pronto com a Galeria aberta: a lista se atualiza sozinha
    // Os rascunhos do editor aparecem no Estúdio mas não na Galeria: não contam (com eles a comparação nunca fechava
    // e a Galeria se recarregava inteira a cada consulta). E cada resultado novo só dispara a atualização uma vez.
    const topo = (estado.resultados || []).find(r => !r.rascunho);
    if (topo && C.pagina() === "galeria" && !carregando && !filtro.modelo && !filtro.tipo && topo.id !== pedidaPor && (!itens.length || topo.id > itens[0].id)) {
      pedidaPor = topo.id; listar(false, true);
    }
  };
  C.aoBloquear = texto => { carregando = false; itens = []; temMais = false; desenhar(); aviso(texto || "A Galeria do Solo Render não está disponível para esta conta."); };
  C.aoResponder = m => {
    if (C.pagina() !== "galeria") return;
    if (m.pedido === "galeria_listar") { carregando = false; desenhar(); aviso(m.texto); }
    if ((m.pedido === "base" || m.pedido === "video_base") && m.ok) C.irPara("estudio");      // a base nova já aparece lá
  };

  // ── Da tela ──
  document.querySelectorAll("#gal-tipo button").forEach(b => b.onclick = () => { filtro.tipo = b.dataset.tipo; listar(false); });
  $("gal-modelo").onchange = e => { filtro.modelo = e.target.value; listar(false); };
  $("gal-atualizar").onclick = () => listar(false);
  $("gal-mais").onclick = () => listar(true);
  $("gal-pasta").onclick = () => C.enviar("midia_pasta", {});
  C.aoTrocar(nome => { if (nome === "galeria") { C.enviar("estudio_abrir"); listar(false); } });
  if (C.pagina() === "galeria") { C.enviar("estudio_abrir"); listar(false); }

  if (!C.ponteReal && C.demoEstudio) {          // demonstração fora do aplicativo
    modelos([{ id: "m1", nome: "Bella" }, { id: "m2", nome: "Kellen Iara" }]);
    const d = C.demoEstudio; d.resultados.forEach((r, i) => { r.modelo_id = i % 2 ? "m1" : null; });
    setTimeout(() => C.receptores.galeria_itens({ itens: d.resultados, tem_mais: true, continua: false, arquivos: d.urls, filtro_tipo: "", filtro_modelo: "" }), 0);
  }
})();
