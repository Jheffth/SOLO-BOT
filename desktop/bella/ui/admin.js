/* Solo Camarim — Admin: só a conta dona. Créditos das contas da nuvem, estado dos servidores e a conta que recebe os
   pedidos. A aba só aparece quando o servidor diz `admin: true` no estado do Estúdio; os dados vêm de
   /api/bella/admin/nuvem, que responde 403 para qualquer outra conta (a checagem é no servidor, não aqui).
   Nada aqui liga GPU: o servidor responde com o que os agentes já informaram.

   tela → C#  {acao: "admin_consultar" | "admin_escolha" (escolha) | "admin_disponivel" (conta)
                     | "admin_teto" (conta, teto) | "admin_painel" (conta)}
   C# → tela  {tipo: "admin_estado" (dados) | "admin_resposta" (ok, texto, aviso) | "admin_negado" (texto)} */
(function () {
  "use strict";
  const C = window.camarim;
  if (!C || C.mini) return;
  const $ = id => document.getElementById(id);
  const el = (tag, classe, texto) => { const e = document.createElement(tag); if (classe) e.className = classe; if (texto != null) e.textContent = texto; return e; };
  const NOMES = { principal: "Principal", reserva: "Reserva", auto: "Automático" };
  let dados = null, admin = false, confirmando = null, editandoTeto = null, timer = null, ocupado = false;

  const usd = v => "US$ " + Number(v || 0).toFixed(2).replace(".", ",");
  const data = iso => { if (!iso) return null; const d = new Date(/Z$|[+-]\d\d:\d\d$/.test(iso) ? iso : iso + "Z"); return isNaN(d) ? null : d; };
  const hora = iso => { const d = data(iso); return d ? d.toLocaleDateString("pt-BR", { day: "2-digit", month: "2-digit" }) + " " + d.toLocaleTimeString("pt-BR", { hour: "2-digit", minute: "2-digit" }) : "—"; };
  function ha(iso) {
    const d = data(iso); if (!d) return "nunca";
    const s = Math.max(0, (Date.now() - d.getTime()) / 1000);
    return s < 60 ? "agora há pouco" : s < 3600 ? "há " + Math.round(s / 60) + " min" : s < 86400 ? "há " + Math.round(s / 3600) + " h" : hora(iso);
  }
  function resposta(texto, classe) { const r = $("adm-resposta"); r.hidden = !texto; r.textContent = texto || ""; r.className = "est-resposta" + (classe ? " " + classe : ""); }
  function aviso(texto, info) { const a = $("adm-aviso"); a.hidden = !texto; a.textContent = texto || ""; a.classList.toggle("info", !!info); }

  // ── A aba só existe para a conta dona ──────────────────────
  function mostrarAba(sim) {
    admin = !!sim;
    $("nav-admin").hidden = !admin;
    if (!admin && C.pagina() === "admin") C.irPara("conversa");
    if (!admin) { dados = null; parar(); }
  }
  function consultar() { if (admin && C.ponteReal) C.enviar("admin_consultar", {}); }
  function parar() { if (timer) { clearInterval(timer); timer = null; } }
  function acompanhar() {
    parar();
    if (!admin || C.pagina() !== "admin") return;
    consultar();
    timer = setInterval(() => { if (!document.hidden && C.pagina() === "admin") consultar(); }, 20000);
  }

  // ── Desenho ────────────────────────────────────────────────
  function desenharEscolha() {
    const atual = (dados && dados.escolha) || "auto", ativo = !!(dados && dados.duas_contas);
    $("adm-escolha").querySelectorAll("button").forEach(b => { b.setAttribute("aria-checked", String(b.dataset.escolha === atual)); b.disabled = !ativo || ocupado; });
    const forcada = ativo && atual !== "auto" ? (dados.contas || []).find(c => c.nome === atual) : null;
    $("adm-escolha-dica").textContent = forcada && forcada.esgotada
      ? "A conta " + NOMES[atual] + " está esgotada: enquanto estiver, os pedidos seguem a ordem automática."
      : "Vale para os próximos pedidos. O que já está gerando não muda de conta.";
    $("adm-escolha-dica").classList.toggle("adm-alerta", !!(forcada && forcada.esgotada));
  }

  function cartaoConta(c) {
    const cartao = el("article", "adm-conta" + (c.escolhida_agora ? " vez" : "") + (c.esgotada ? " esgotada" : ""));
    const topo = el("div", "adm-conta-topo");
    topo.appendChild(el("b", null, NOMES[c.nome] || c.nome));
    if (c.escolhida_agora) topo.appendChild(el("span", "adm-selo vez", "recebe os pedidos"));
    const ate = c.ate ? c.ate.slice(8, 10) + "/" + c.ate.slice(5, 7) : "o dia 1º";
    topo.appendChild(el("span", "adm-selo " + (c.esgotada ? "nao" : "sim"), c.esgotada ? "esgotada até " + ate : "disponível"));
    cartao.appendChild(topo);
    const pct = c.teto_usd > 0 ? Math.min(100, c.gasto_usd / c.teto_usd * 100) : 0;
    const valores = el("div", "adm-valores");
    valores.appendChild(el("span", "adm-gasto", usd(c.gasto_usd)));
    valores.appendChild(el("span", "adm-de", "de " + usd(c.teto_usd) + " no mês"));
    cartao.appendChild(valores);
    const barra = el("div", "adm-barra"); const i = el("i"); i.style.width = pct.toFixed(1) + "%"; barra.appendChild(i);
    barra.classList.toggle("cheia", pct >= 90); cartao.appendChild(barra);
    const linhas = el("dl", "adm-dados");
    const par = (rotulo, valor) => { linhas.appendChild(el("dt", null, rotulo)); linhas.appendChild(el("dd", null, valor)); };
    par("Pedidos no mês", String(c.pedidos || 0));
    par("Último uso", ha(c.ultimo_uso));
    if (c.esgotada) par("Motivo", c.motivo === "teto" ? "chegou no teto" : "a nuvem recusou por crédito");
    cartao.appendChild(linhas);

    const acoes = el("div", "botoes");
    if (confirmando === c.nome) {
      cartao.appendChild(el("p", "adm-confirma", "Marcar a conta " + (NOMES[c.nome] || c.nome) + " como disponível? Faça isso só depois de pôr crédito ou quando o painel da nuvem mostrar saldo. O teto volta a contar a partir de agora."));
      acoes.appendChild(botao("Sim, marcar", "pri", () => { confirmando = null; enviar("admin_disponivel", { conta: c.nome }, "Marcando…"); }));
      acoes.appendChild(botao("Cancelar", null, () => { confirmando = null; desenhar(); }));
    } else if (editandoTeto === c.nome) {
      const campo = el("label", "campo adm-teto"); campo.appendChild(el("span", null, "Teto do mês (US$)"));
      const entrada = el("input"); entrada.type = "number"; entrada.min = "1"; entrada.max = "1000"; entrada.step = "0.5"; entrada.value = String(c.teto_usd || 28);
      campo.appendChild(entrada); cartao.appendChild(campo);
      acoes.appendChild(botao("Confirmar teto", "pri", () => {
        const v = parseFloat(String(entrada.value).replace(",", "."));
        if (!(v > 0 && v <= 1000)) return resposta("O teto vai de US$ 0,01 a US$ 1000.", "erro");
        editandoTeto = null; enviar("admin_teto", { conta: c.nome, teto: v }, "Ajustando o teto…");
      }));
      acoes.appendChild(botao("Cancelar", null, () => { editandoTeto = null; desenhar(); }));
    } else {
      if (c.esgotada) acoes.appendChild(botao("Marcar como disponível", "pri", () => { confirmando = c.nome; editandoTeto = null; desenhar(); }));
      acoes.appendChild(botao("Ajustar teto", null, () => { editandoTeto = c.nome; confirmando = null; desenhar(); }));
      if (c.painel) acoes.appendChild(botao("Painel de uso ↗", "link", () => C.enviar("admin_painel", { conta: c.nome }), "Abre o painel de uso desta conta no navegador"));
    }
    cartao.appendChild(acoes);
    return cartao;
  }
  function botao(texto, classe, acao, dica) { const b = el("button", "btn mini" + (classe ? " " + classe : ""), texto); b.type = "button"; b.disabled = ocupado; if (dica) b.title = dica; b.onclick = acao; return b; }

  function servidor(titulo, s, extra) {
    const caixa = el("div", "adm-servidor");
    const topo = el("div", "adm-conta-topo");
    topo.appendChild(el("i", "adm-ponto " + (s && s.online ? "on" : "off")));
    topo.appendChild(el("b", null, titulo));
    topo.appendChild(el("span", "adm-selo " + (s && s.online ? "sim" : "nao"), s && s.online ? "online" : "offline"));
    caixa.appendChild(topo);
    const linhas = el("dl", "adm-dados");
    const par = (rotulo, valor) => { linhas.appendChild(el("dt", null, rotulo)); linhas.appendChild(el("dd", null, valor)); };
    par("Último contato", s && s.ultimo_contato ? ha(s.ultimo_contato) : "nenhum desde que o servidor subiu");
    if (extra) extra(par);
    const pedidos = (s && s.pedidos) || [];
    // o tempo e o custo previstos de cada pedido da nuvem: só aqui, na aba do dono
    const previsto = p => p.custo_usd != null ? " · previsto ~" + (p.estimado_s < 90 ? p.estimado_s + " s" : Math.round(p.estimado_s / 60) + " min") + ", ~" + usd(p.custo_usd) : "";
    par("Gerando agora", pedidos.length ? pedidos.map(p => "#" + p.id + " " + (p.comando || "") + (p.progresso ? " (" + p.progresso + "%)" : "") + previsto(p)).join(", ") : "nada");
    const espera = (s && s.na_fila) || [];
    if (espera.length) par("Aguardando", espera.map(p => "#" + p.id + " " + (p.comando || "") + previsto(p)).join(", "));
    caixa.appendChild(linhas);
    return caixa;
  }

  function desenhar() {
    if (!dados) return;
    desenharEscolha();
    $("adm-resumo-em").textContent = dados.resumo_em ? "Atualizado " + ha(dados.resumo_em) : "";
    const contas = $("adm-contas"); contas.replaceChildren();
    if (!dados.duas_contas) contas.appendChild(el("p", "est-nada", "A conta reserva não está ligada na VPS (SOLO_RENDER_NUVEM_URL_2 e _CHAVE_2), ou o agente da nuvem ainda não mandou o resumo. Com uma conta só, não há troca nem teto."));
    (dados.contas || []).forEach(c => contas.appendChild(cartaoConta(c)));

    const srv = $("adm-servidores"); srv.replaceChildren();
    const sv = dados.servidores || {};
    srv.appendChild(servidor("Agente do PC", sv.pc, par => par("ComfyUI local", sv.pc && sv.pc.comfy === true ? "respondeu" : sv.pc && sv.pc.comfy === false ? "não respondeu" : "sem notícia")));
    srv.appendChild(servidor("Agente da nuvem (VPS)", sv.nuvem));
    const fila = el("div", "adm-fila"); const f = dados.fila || {};
    fila.appendChild(el("span", null, "Na fila"));
    fila.appendChild(el("b", null, "PC " + (f.local || 0)));
    fila.appendChild(el("b", null, "☁️ Nuvem " + (f.nuvem || 0)));
    srv.appendChild(fila);

    // cada parte de um Continuar é uma geração: quantas cada pedido usou e o tempo de GPU somado
    const cenas = $("adm-cenas"); cenas.replaceChildren();
    (dados.cenas || []).forEach(c => {
      const li = el("li");
      li.appendChild(el("time", null, hora(c.em)));
      const gpu = [c.segundos_pc ? c.segundos_pc + " s no PC" : "", c.segundos_nuvem ? c.segundos_nuvem + " s de GPU na nuvem" : ""].filter(Boolean).join(" · ");
      li.appendChild(el("span", null, "#" + c.pai + " · " + c.partes + (c.partes === 1 ? " parte" : " partes") + " (" + c.prontas + " pronta" + (c.prontas === 1 ? "" : "s") + ")" + (c.falhou ? " · parou numa falha" : "") + (c.literal ? " · literal" : "") + (gpu ? " · " + gpu : "")));
      cenas.appendChild(li);
    });
    if (!(dados.cenas || []).length) cenas.appendChild(el("li", null, "Nenhum ainda."));
    const hist = $("adm-historico"); hist.replaceChildren();
    const MOTIVOS = { teto: "chegou no teto", "recusa por crédito": "recusa por crédito", "escolha manual": "escolha manual" };
    (dados.historico || []).forEach(h => {
      const li = el("li");
      li.appendChild(el("time", null, hora(h.em)));
      const quem = h.quem === "automático" ? "automático" : "por " + h.quem;
      const oque = h.de ? (NOMES[h.de] || h.de) + " → " + (NOMES[h.para] || h.para) : (NOMES[h.para] || h.para || "");
      li.appendChild(el("span", null, oque + " · " + (MOTIVOS[h.motivo] || h.motivo) + " · " + quem));
      hist.appendChild(li);
    });
    if (!hist.children.length) hist.appendChild(el("li", "est-nada", "Nenhuma troca ainda."));
    const erros = $("adm-erros"); erros.replaceChildren();
    (dados.erros_nuvem || []).forEach(e => { const li = el("li"); li.appendChild(el("time", null, hora(e.em))); li.appendChild(el("span", null, "#" + e.id + " " + (e.comando || "") + ": " + (e.erro || ""))); erros.appendChild(li); });
    if (!erros.children.length) erros.appendChild(el("li", "est-nada", "Nenhum nas últimas 48 h."));
  }

  function enviar(acao, corpo, espera) {
    if (ocupado) return;
    ocupado = true; resposta(espera, "espera"); desenhar();
    C.enviar(acao, corpo);
  }

  // ── Da tela ────────────────────────────────────────────────
  $("adm-escolha").addEventListener("click", e => {
    const b = e.target.closest("button[data-escolha]"); if (!b || b.disabled || !dados) return;
    if (b.dataset.escolha === dados.escolha) return;
    enviar("admin_escolha", { escolha: b.dataset.escolha }, "Trocando…");
  });
  $("adm-atualizar").onclick = () => { resposta(""); consultar(); };
  C.aoTrocar(() => acompanhar());
  document.addEventListener("visibilitychange", () => { if (!document.hidden && C.pagina() === "admin") consultar(); });

  // ── Do C# ──────────────────────────────────────────────────
  const estadoAntes = C.receptores.estudio_estado;
  C.receptores.estudio_estado = m => { if (estadoAntes) estadoAntes(m); const antes = admin; mostrarAba((m.dados || {}).admin === true); if (admin && !antes) acompanhar(); };
  const bloqueadoAntes = C.receptores.estudio_bloqueado;
  C.receptores.estudio_bloqueado = m => { if (bloqueadoAntes) bloqueadoAntes(m); mostrarAba(false); };
  C.receptores.admin_estado = m => { dados = m.dados || null; aviso(""); desenhar(); };
  C.receptores.admin_resposta = m => {
    ocupado = false;
    if (m.dados) dados = m.dados;
    resposta([m.texto, m.aviso].filter(Boolean).join("\n"), m.ok ? (m.aviso ? "espera" : null) : "erro");
    desenhar();
    if (!m.dados) consultar();
  };
  C.receptores.admin_negado = m => { ocupado = false; aviso(m.texto || "Esta área é só da conta administradora."); mostrarAba(false); };

  // ── Modo demonstração (fora do aplicativo): ?demo=admin ────
  if (!C.ponteReal && new URLSearchParams(location.search).get("demo") === "admin") {
    const agora = Date.now(), iso = s => new Date(agora - s * 1000).toISOString();
    mostrarAba(true);
    C.receptores.admin_estado({ dados: {
      duas_contas: true, escolha: "auto", resumo_em: iso(40), mes: "2026-12",
      contas: [
        { nome: "principal", gasto_usd: 28.05, teto_usd: 28, pedidos: 61, esgotada: true, motivo: "teto", ate: "2027-01-01", ultimo_uso: iso(5400), painel: "https://modal.com/settings/exemplo/usage", escolhida_agora: false },
        { nome: "reserva", gasto_usd: 3.4, teto_usd: 28, pedidos: 9, esgotada: false, motivo: "", ate: "2027-01-01", ultimo_uso: iso(300), painel: "https://modal.com/settings/exemplo2/usage", escolhida_agora: true }],
      servidores: { pc: { online: true, ultimo_contato: iso(8), comfy: false, pedidos: [] },
                    nuvem: { online: true, ultimo_contato: iso(4), pedidos: [{ id: 412, comando: "continuar", progresso: 62 }], na_fila: [{ id: 413, comando: "hd", estimado_s: 320, custo_usd: 0.38 }] } },
      fila: { local: 1, nuvem: 2 },
      historico: [{ em: iso(5400), de: "principal", para: "reserva", motivo: "teto", quem: "automático" },
                  { em: iso(90000), de: "auto", para: "principal", motivo: "escolha manual", quem: "Jefferson" }],
      erros_nuvem: [{ id: 398, comando: "danca2", em: iso(7200), erro: "a nuvem (Modal) recusou o pedido (HTTP 503): spend limit reached" }] } });
  }
})();
