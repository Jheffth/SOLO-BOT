/* Solo Camarim — importar mídia de fora para a Galeria (arquivos do Higgsfield, do celular, do Instagram, do TikTok…).
   O C# copia o original para Imagens\Solo Camarim\Importados; aqui só se pedem as ações e se desenham os cartões,
   que entram na mesma grade da Galeria e no topo dos Resultados do Estúdio (sem página nem aba nova).

   tela → C#  {acao: "importar_listar" | "importar_escolher" | "importar_soltar" | "importar_link" (link do Instagram ou do TikTok)
                     | "importar_pasta" (nome) | "importar_base" (nome) | "importar_criar" (nome)}
   C# → tela  {tipo: "importados" (itens, novo) | "importando" (ativo, quantos)} */
(function () {
  "use strict";
  const C = window.camarim;
  if (!C || C.mini) return;
  const el = (tag, classe, texto) => { const e = document.createElement(tag); if (classe) e.className = classe; if (texto != null) e.textContent = texto; return e; };
  C.importados = [];

  const tamanho = b => b >= 1048576 ? (b / 1048576).toFixed(b >= 10485760 ? 0 : 1).replace(".", ",") + " MB" : Math.max(1, Math.round(b / 1024)) + " KB";
  function comoItem(i) {          // no formato que o visor e a miniatura entendem
    return { id: i.nome, importado: true, tipo: i.tipo, titulo: i.nome.replace(/^\d{8}-\d{6}-?/, "").replace(/\.[a-z0-9]+$/, "").replace(/-/g, " ") || "importado", tem_arquivo: true, quando: i.quando, comando: "importado" };
  }
  function acoes(i) {
    const lista = [];
    if (i.serve_de_base) lista.push({ texto: "Usar como base", pri: true, dica: i.tipo === "video" ? "Envia o vídeo e ele vira o vídeo base do Estúdio" : "Envia a foto e ela vira a foto base do Estúdio", acao: () => { C.toast("Enviando para o Estúdio…"); C.enviar("importar_base", { nome: i.nome }); } });
    if (i.tipo === "imagem" && i.serve_de_base) lista.push({ texto: "Modificar no Criar", dica: "Leva a foto para a aba Criar da Galeria", acao: () => { C.irPara("galeria"); const aba = document.querySelector('[data-gal-aba="criar"]'); if (aba) aba.click(); C.enviar("importar_criar", { nome: i.nome }); } });
    lista.push({ texto: "Abrir pasta", classe: "ic-pasta", dica: "Abrir pasta: mostra o arquivo em Imagens\\Solo Camarim\\Importados", acao: () => C.enviar("importar_pasta", { nome: i.nome }) });
    return lista;
  }
  C.cartaoImportado = i => {
    const item = comoItem(i), card = el("figure", "midia-card"); card.dataset.id = i.nome;
    const thumb = C.miniatura(item, i.url);
    const selo = thumb.querySelector(".midia-selo"); if (selo) { selo.textContent = "IMPORTADO"; selo.classList.add("fora"); }
    thumb.onclick = () => C.abrirVisor(item, i.url, acoes(i));
    const corpo = el("div"), info = el("figcaption", "midia-info");
    info.appendChild(el("b", null, item.titulo));
    info.appendChild(el("small", null, "Importado · " + i.quando + " · " + tamanho(i.tamanho) + (i.serve_de_base ? "" : i.tipo === "video" ? " · para ser base precisa ser .mp4 de até 50 MB" : "")));
    const barra = el("div", "midia-acoes");
    acoes(i).forEach(a => barra.appendChild(C.botao(a.texto, a.acao, a.pri ? "pri" : a.classe || null, a.dica)));
    corpo.append(info, barra); card.append(thumb, corpo);
    return card;
  };
  function redesenhar() { if (C.redesenharGaleria) C.redesenharGaleria(); if (C.redesenharResultados) C.redesenharResultados(); }

  C.receptores.importados = m => {
    C.importados = m.itens || [];
    redesenhar();
    if (m.novo) { const novo = document.querySelector('.pagina:not([hidden]) .midia-card[data-id="' + m.novo + '"]'); if (novo) novo.scrollIntoView({ block: "nearest", behavior: "smooth" }); }
  };
  C.receptores.importando = m => { document.querySelectorAll(".imp-arquivo").forEach(b => { b.disabled = !!m.ativo; b.textContent = m.ativo ? "Importando…" : b.dataset.rotulo || "Importar vídeo/foto"; }); };
  const respostaAntes = C.aoResponder;
  C.aoResponder = m => {
    if (respostaAntes) respostaAntes(m);
    if (String(m.pedido || "").startsWith("importar_")) { C.receptores.importando({ ativo: false }); C.toast(m.texto, true); }
  };

  document.querySelectorAll(".imp-arquivo").forEach(b => b.onclick = () => C.enviar("importar_escolher"));
  document.querySelectorAll(".imp-insta").forEach(f => f.onsubmit = e => {
    e.preventDefault();
    const campo = f.querySelector(".imp-link"), link = campo.value.trim();
    // Instagram abre o saveclip.app; TikTok (inclusive o link curto vm./vt.) abre o snaptik.fi
    if (!/^https:\/\/((www\.)?instagram\.com|instagr\.am|((www|m|vm|vt)\.)?tiktok\.com)\/.+/i.test(link)) { campo.focus(); return C.toast("Cole um link do Instagram ou do TikTok.", true); }
    campo.value = ""; C.enviar("importar_link", { link: link });
  });
  C.aoTrocar(nome => { if (nome === "estudio" || nome === "galeria") C.enviar("importar_listar"); });
  if (C.pagina() === "estudio" || C.pagina() === "galeria") C.enviar("importar_listar");
  if (!C.ponteReal && C.demoEstudio) setTimeout(() => C.receptores.importados({ itens: [
    { nome: "20261202-101500-saveclip-app-reel-do-insta.mp4", tipo: "video", url: C.demoEstudio.urls[41], quando: "02/12 10:15", tamanho: 18400000, serve_de_base: true },
    { nome: "20261202-093000-saveclip-app-outro-reel.mp4", tipo: "video", url: C.demoEstudio.urls[40], quando: "02/12 09:30", tamanho: 9400000, serve_de_base: true },
    { nome: "20261201-220300-foto-do-celular.jpg", tipo: "imagem", url: C.demoEstudio.urls[38], quando: "01/12 22:03", tamanho: 2400000, serve_de_base: true }] }), 50);
})();
