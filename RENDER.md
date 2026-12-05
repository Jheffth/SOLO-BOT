# Plano — Solo Render: foto automática do /promptmodelo pelo ComfyUI

Status: **Fases 1 e 2 implementadas (29/11/2026)** — fila no Solo Bot (`/autorender`, `/render`, `/api/render/*`) e agente
do PC em `tools/solo_render/` (como usar: [tools/solo_render/LEIA-ME.md](tools/solo_render/LEIA-ME.md)). Próximo: Fase 3 (acabamento).
**Validado em produção em 29/11/2026:** `/promptmodelo` → foto no WhatsApp e capa no Solo Prompts. O agente sobe com o
Windows pela tarefa agendada `Solo Render` (ao fazer logon, sem limite de tempo, sem instância duplicada).
Relacionado: [ESTUDIO.md](ESTUDIO.md) (Fase 5 — Solo Render). Este plano adianta essa fase para um caso só: o `/promptmodelo`.

## Objetivo

Quando um `/promptmodelo` for lançado (WhatsApp, Telegram ou Bella.exe):

1. a Bella cria o prompt, como hoje;
2. o prompt é salvo no Solo Prompts, como hoje;
3. **novo:** um pedido de render entra numa fila; o PC Uzumaki roda o workflow do ComfyUI que cria a modelo do zero;
4. **novo:** a foto gerada sobe para o mesmo prompt no Solo Prompts e ocupa o lugar da foto de exemplo (capa);
5. **novo (opcional):** a foto chega também no chat de onde veio o pedido.

## O que já existe (conferido no código)

| Peça | Onde | Situação |
|---|---|---|
| Criação do prompt | `roteador.py::_prompt_responder` (WhatsApp/Telegram) e `routers/bella.py` (~linha 425, Bella.exe) | pronto |
| Versão ComfyUI (inglês + `Negative prompt:`) | `nucleo/comfy.py::versao()` | pronto; filtro de termos de menor de idade incluído |
| Salvar no Solo Prompts | `nucleo/acervo_prompts.py::_enviar` → `POST /interno/bot/prompts` | pronto, **mas descarta o `id` da resposta** |
| Receber foto de um prompt | Solo Prompts `POST /interno/bot/prompts/{id}/imagem` (`usuario_id`, `base64`, `mime`) | pronto; até 8 imagens; a 1ª é a capa |
| Enviar imagem no chat | `Resposta.diz(midia=)`, `canais/midia.py` | pronto |
| ComfyUI | PC Uzumaki (RTX 5060 Ti 16 GB), `127.0.0.1:8188` | workflow de "criar modelo" já funciona à mão |

Ou seja: **o Solo Prompts não precisa mudar** para o básico funcionar.

## Decisão de arquitetura: o PC busca o trabalho (pull)

O backend roda na VPS; o ComfyUI roda no PC. Em vez de a VPS chamar o ComfyUI, um **agente no PC** pergunta à VPS
"tem render para mim?", roda localmente e devolve a foto.

```
WhatsApp / Telegram / Bella.exe
        │ /promptmodelo ruiva, biquíni
        ▼
Solo Bot (VPS) ── cria prompt ──► Solo Prompts  (POST /interno/bot/prompts → id)
        │ grava pedido na tabela render_pedidos (status=pendente)
        ▲                                   ▲
        │ HTTPS (só saída do PC)            │ POST /interno/bot/prompts/{id}/imagem
        │ /api/render/proximo               │ (o Solo Bot repassa)
        │ /api/render/{id}/concluir ────────┘
Agente Solo Render (PC Uzumaki)
        │ 127.0.0.1:8188
        ▼
ComfyUI  (workflow "modelo")
```

Por quê:
- O ComfyUI continua **só em 127.0.0.1** (mesma regra do ESTUDIO.md). Nada de porta aberta, nem no Tailscale.
- **PC desligado não perde pedido:** a fila espera; quando o PC liga, o agente pega o que ficou.
- O PC só faz conexões de saída para `solobot.duckdns.org`; não depende do Tailscale estar de pé.
- O mesmo agente vira o Solo Render completo depois (outros workflows, pedidos do chat, Estúdio).

## Workflow "modelo" (conferido em 29/11/2026)

Arquivos em `tools/solo_render/workflows/modelo/` (`workflow.json`, `workflow_api.json`, `INFO.md`, `manifesto.json`).

- Qwen-Image 2.1 (bf16) + LoRA `Qwen_2.1_Unlocked_V1` (0.7) + encoder Qwen3-VL 8B; só nós nativos (nenhum custom node).
- Nó 10 (`TextEncodeQwenImage21`) recebe **positivo e negativo no mesmo nó**; nó 12 = seed; nó 11 = tamanho (1536×2688 → gera 768×1344) e `batch_size`.
- Saída final: nó 23 (upscale 4x-UltraSharp → ×0,5 = 1536×2688); base sem upscale no nó 14.
- ~123 s por imagem no Uzumaki. ComfyUI sobe por `C:\JEFFERSON\IA\ComfyUI\iniciar_comfyui.bat` (`--listen 127.0.0.1 --port 8188 --reserve-vram 1.0 --cache-none`).
- **O encoder Qwen3-VL entende português** (o teste de 28/11 foi com prompt em português). Por isso o render usa o
  texto do prompt como foi salvo: **não precisa de `comfy.versao()`** nem de `/comfymode` ligado. Se o prompt veio no
  formato ComfyUI, o agente separa o `Negative prompt:`; senão usa o negativo padrão do manifesto.

## Peças a construir

### 1. Solo Bot — backend (VPS)

**Tabela `render_pedidos`** (`database.py`, com migração idempotente como as outras):
`id`, `conta_id`, `workflow` ("modelo"), `prompt_solo_id`, `usuario_solo_id` (do vínculo `prompts`), `positivo`, `negativo`,
`titulo`, `canal`, `origem` (para avisar no chat), `status` (`pendente` · `rodando` · `pronto` · `erro` · `cancelado`),
`tentativas`, `reservado_ate` (prazo de 15 min), `erro`, `seed`, `criado_em`, `concluido_em`.

**Ligar/desligar por conta:** coluna `contas.render_auto` + comando `/autorender [ligar|desligar|status]`
(mesmo molde de `comfy.alternar`). No começo, **só a conta Arquiteto** (`conta.admin`).

**Gancho na criação do prompt** (`acervo_prompts.py`):
- `_enviar` passa a ler a resposta `{id, titulo, criado}` do Solo Prompts.
- Se `categoria == "modelo"`, a conta tem `render_auto` e o envio deu certo → cria o pedido em `render_pedidos`.
- O texto para o ComfyUI: se o prompt já é a versão ComfyUI, separa positivo/negativo pelo `\n\nNegative prompt: `;
  se veio no formato normal, vai como está (o Qwen entende português) e o negativo vem do manifesto.
- Se `criado == false` (prompt repetido) e ele já tem foto, não enfileira.
- Nada disso pode atrasar ou derrubar a resposta da Bella (continua em segundo plano, como hoje).

**Rotas do agente** (`routers/solo_render.py`, em `/api/render/*` porque o Caddy já publica `/api` — `/interno` é só rede interna; cabeçalho `X-Render-Token` = `RENDER_TOKEN` do `.env`):

| Rota | O que faz |
|---|---|
| `POST /api/render/proximo` | entrega o pedido pendente mais antigo (ou um `rodando` com prazo vencido), marca `rodando`, `reservado_ate=+15min`; `204` se não há nada |
| `POST /api/render/{id}/progresso` | renova o prazo e guarda o progresso (0–100) e, se o agente tem, o progresso real: etapa, pedaço e passo (ver "Progresso real dos pedidos") |
| `POST /api/render/{id}/concluir` | recebe `{base64, mime, seed, segundos}` → repassa para o Solo Prompts → `pronto` → avisa no chat com a foto. `502` = Solo Prompts falhou: o pedido continua `rodando` e o agente reenvia a cópia que guardou; `422` = arquivo não é imagem |
| `POST /api/render/{id}/falhar` | guarda o erro; até 3 tentativas volta para `pendente`, depois `erro` |
| `GET /api/render/saude` | o agente confere se token e URL estão certos |

**Aviso no chat (opcional, decisão abaixo):** ao concluir, manda pelo canal/origem do pedido:
"📸 A foto de *<título>* ficou pronta e já está no Solo Prompts." com a imagem em `midia`.

**Comandos de apoio:** `/render` mostra a fila (pendentes, rodando, últimos erros); `/render cancelar <n>`.

**Testes** (`tests/test_render.py`, 17 testes): `/autorender` só do Arquiteto, gancho só no `/promptmodelo` com
`render_auto` e prompt novo (`criado`), recusa de termos de menor, separação do `Negative prompt:`, token (403/503),
fluxo completo até a foto no Solo Prompts e no chat de origem (Bella.exe avisa no WhatsApp), Solo Prompts fora do ar
(502, pedido continua `rodando`), imagem falsa (422), 3 falhas viram `erro` com aviso, reserva vencida volta à fila,
pedido com mais de 7 dias é descartado, `/render` e `/render cancelar`.

### 2. Agente Solo Render (PC Uzumaki)

Pasta: `tools/solo_render/` no repositório do Solo Bot (Python, sem servidor, só cliente). Roda com o Python do venv
do ComfyUI (biblioteca padrão + Pillow, que o venv já tem): nada para instalar. `agente.py --teste` confere tudo.

```
tools/solo_render/
  agente.py              ← laço principal
  comfy_cliente.py       ← /system_stats, /prompt, /history, /view, /interrupt
  config.exemplo.json    ← URL do Solo Bot, RENDER_TOKEN, porta do ComfyUI, pasta dos workflows
  workflows/modelo/
    workflow_api.json    ← exportado do ComfyUI com "Export (API)"
    manifesto.json       ← mesmo formato do ESTUDIO.md (positivo, negativo, seed, tamanho, saída)
  INICIAR_RENDER.bat     ← sobe o agente (e opcionalmente o ComfyUI)
```

Laço:
1. ComfyUI no ar? (`GET /system_stats`). Se não, espera 30 s e tenta de novo (não pede trabalho com ComfyUI fora).
2. `POST /api/render/proximo`. Nada → espera 10 s.
3. Carrega `workflow_api.json`, aplica positivo, negativo e seed aleatória nos nós do `manifesto.json`.
4. `POST /prompt`; acompanha por `/history/{prompt_id}` a cada 2 s e escuta o websocket para o progresso real
   (pedaço e passo; ver "Progresso real dos pedidos"); manda `progresso` quando o passo muda e, sem novidade, a cada
   minuto para renovar o prazo.
5. Baixa a saída (`/view`), converte para JPEG qualidade 92, lado maior até 2048 px (respeita o limite de upload do Solo Prompts).
6. `concluir` com a foto. Erro do ComfyUI (nó ausente, falta de VRAM) → `falhar` com a mensagem legível.
7. Uma geração por vez (16 GB de VRAM). Guarda cópia local em `resultados\AAAA-MM-DD\` com um `.json` de metadados.

Sobe com o Windows pelo Agendador de Tarefas ("ao fazer logon"), minimizado. Log em `%LOCALAPPDATA%\Solo\Render\render.log`.

Extras implementados: com `comfy_iniciar` no `config.json`, abre o ComfyUI sozinho se estiver fechado; pedido cancelado
com `/render cancelar` durante a geração interrompe o ComfyUI; se a entrega ao Solo Bot falha, só o envio é repetido
(30 s, 1, 2, 4 e 8 min), sem gerar de novo (ver "Reenvio sem refazer"); o manifesto é conferido contra o `workflow_api.json` (nó reexportado com outro ID vira erro claro).

Testes (`tests/test_solo_render_agente.py`, 13 testes): montagem do workflow `modelo` real, limites do manifesto, erros
legíveis do ComfyUI, laço com ComfyUI e Solo Bot falsos, clientes HTTP reais contra servidores locais e um ponta a ponta
agente → Solo Bot (TestClient) → Solo Prompts falso → foto no Telegram.

### 3. Solo Prompts (opcional, fase 3)

Funciona sem mudança. Melhoria opcional: campo `render_status` no prompt (`gerando`/`erro`) para o card mostrar
"🎨 gerando foto…" no lugar do espaço vazio até a foto chegar. Rota `PATCH /interno/bot/prompts/{id}/render`.

## Fases

**Fase 0 — preparação (Jefferson)** · ver "Sua parte" abaixo.

**Fase 1 — fila no Solo Bot**
Tabela, `/autorender`, gancho no `acervo_prompts`, rotas `/api/render/*`, `/render`, testes. Dá para testar
inteiro com `curl` fingindo ser o agente, antes do PC entrar.

**Fase 2 — agente no PC**
`tools/solo_render/`, manifesto do workflow "modelo" feito a partir do JSON exportado, testes com ComfyUI falso,
teste real ponta a ponta: `/promptmodelo` no Telegram → foto no Solo Prompts.

**Fase 3 — acabamento**
Aviso com a foto no chat, status "gerando" no Solo Prompts, `/render` com fila, várias fotos por prompt (se decidido).

**Fase 4 — fusão com o Estúdio**
O núcleo do agente (`comfy_cliente.py` + manifestos) passa a ser o mesmo usado pela aba Estúdio da Bella.exe;
outros comandos (`/promptroupa`, `/posehot`) ganham workflow próprio só acrescentando uma pasta em `workflows/`.

## Sessão de edição: /fotoedit e /animafoto (decidido em 29/11/2026)

O fluxo do Grok dentro do Solo Bot: gerar uma foto, editar com instruções curtas, animar.

```
/promptmodelo ruiva na cozinha   →  foto 1  ─┐  vira a BASE
/fotoedit sentada no balcão ...  →  foto 2  ─┤  edita a base; a foto 2 vira a nova base
/fotoedit topless                →  foto 3  ─┤  edita a foto 2; a foto 3 vira a base
/base voltar                     →  a base volta para a foto 2
/animafoto vira de costas ...    →  vídeo   ─┘  anima a base (6 s); a base não muda
```

| Comando | O que faz | Workflow |
|---|---|---|
| `/fotoedit <instrução>` | edita a foto base | `edicao` (a partir de `qwen21_editar_imagem`) |
| `/animafoto [8s] <instrução>` | anima a foto base; 6 s por padrão | `video_mystic` (a partir de `MiniMax H3 - imagem para video + Mystic XXX`) |
| `/base` | mostra a foto base atual | — |
| `/base voltar` | volta para a foto anterior (o servidor guarda as últimas 10) | — |
| foto com a legenda `/base` | usa essa foto como base | — |
| `/base limpar` | tira a base até a próxima foto pronta | — |

**Decisões:**
1. O texto de `/fotoedit` e `/animafoto` passa por uma conversão rápida para inglês, sem acrescentar nem suavizar nada
   (`!` no começo manda o texto cru). Mais tarde a IA pode aprimorar a instrução, como no Modo ComfyUI; primeiro o simples.
2. Edições e vídeos **não** vão para o Solo Prompts; só para o chat.
3. Vídeo explícito pode ir pelo WhatsApp também.
4. Mystic sempre ligado no `/animafoto`; se gerar explícito sem necessidade, ajustamos.
5. Vídeo de 6 s por padrão (como o Grok); `/animafoto 8s ...` muda, até 15 s.
6. O render do `/promptmodelo` usa sempre a versão ComfyUI do prompt (testado em 29/11: resolveu enquadramento, luz e
   expressão); o Solo Prompts continua recebendo o texto como foi pedido. Se a conversão falhar, vale o texto original.

**Regras da base:** a última **foto** pronta (do `/promptmodelo`, do `/fotoedit` ou enviada com `/base`) vira a base.
A base de cada pedido é escolhida quando o PC pega o pedido, então edições mandadas em sequência se encadeiam.
Sem base, o pedido vai para `erro` com aviso no chat. Arquivos ficam em `dados/render/<conta>/` (volume `render-fotos`):
as 10 fotos mais novas de cada conta e nada com mais de 7 dias (a base atual nunca é apagada).

**Contrato com o agente:** o `/api/render/proximo` passa a trazer `tipo` (`imagem` ou `video`), `comando`, `duracao`
(segundos) e `base` (`true` quando há foto base); o agente baixa a base em `GET /api/render/{id}/base`, faz
`POST /upload/image` no ComfyUI e grava o nome no campo `"tipo": "imagem"` do manifesto. Saída de vídeo: `.mp4` de até
50 MB, sem conversão.

**Fases desta etapa:**
- **A — servidor (feito em 29/11/2026):** decisão 6, base, `/fotoedit`, `/animafoto`, `/base`, arquivos, rota da base,
  vídeo na entrega, testes.
- **B — agente do PC (feito em 29/11/2026):** baixa a base (`GET /api/render/{id}/base`), sobe no ComfyUI
  (`/upload/image`, pasta `input/solo_render/`) e grava no campo `imagem`; campo `duracao` (segundos ou quadros com
  `fps`); saída `.mp4` de `gifs`/`videos`/`images`, recomprimida com ffmpeg acima de 48 MB; `limite_s` por workflow.
  Contrato completo do manifesto em `tools/solo_render/LEIA-ME.md`.
- **C — workflows `edicao` e `video_mystic`:** feitos pelo Claude Code numa conversa própria, a partir de prompts escritos aqui.
- **C — workflows (feito em 29/11/2026, pelo Claude Code):** `edicao` (Qwen-Image 2.1 Edit, ~2 min 50 s, saída
  1152×2016) e `video_mystic` (MiniMax H3 + Mystic XXX v5 a 0.8, 512×896, 24 fps; 6 s ≈ 4 min, 8 s ≈ 5 min 40 s,
  15 s ≈ 15 min; o vídeo sai com som). Detalhes no `INFO.md` de cada pasta.
- **E — `/estender` (feito em 29/11/2026):** ver a seção abaixo.
- **D — Bella.exe:** hoje ela não mostra nem recebe as fotos e vídeos gerados. Ela passa a mostrar cada resultado na
  conversa (foto e vídeo com player), a base atual e botões **Editar** e **Animar** debaixo de cada foto.

## Extensor de vídeo: /estender (29/11/2026)

```
/animafoto ela vira de costas ...      →  vídeo A (6 s)                 ← vira o vídeo base
/estender ela olha por cima do ombro   →  último quadro de A → clipe B (6 s) → entrega A + B (12 s)
/estender 8s ela se aproxima           →  último quadro de A+B → clipe C → entrega A + B + C (20 s)
```

- **Vídeo base:** o último vídeo pronto da conta (separado da foto base; vídeos não mexem na foto base).
- **Workflow:** o mesmo `video_mystic`; a imagem inicial é o último quadro do vídeo base.
- **Agente:** baixa o vídeo base (`GET /api/render/{id}/base`), tira o último quadro com o PyAV (já vem no venv do
  ComfyUI), roda o clipe e emenda vídeo base + clipe (imagem e som), sem o 1º quadro do clipe, que repete o último do
  anterior. O som acompanha a imagem: cortado ou completado com silêncio no fim de cada trecho.
- **Entrega:** o vídeo inteiro, com a duração total na mensagem; o resultado vira o novo vídeo base.
- **Limites:** cada trecho de 3 a 15 s (6 s padrão; `/estender 8s ...`); total sem limite desde 30/11/2026
  (`RENDER_VIDEO_TOTAL_MAX_S=0`; um número no .env volta a limitar, conferido no pedido e quando o PC pega o pedido).
  Acima de ~48 MB o agente comprime o vídeo para caber na entrega (servidor e Telegram aceitam até 50 MB).
- **Limitação conhecida:** cada trecho parte de um só quadro, então o ritmo do movimento pode mudar na emenda. O modelo
  `fl2va` aceita primeiro e último quadro: dá para melhorar depois.

- **Cor na emenda (30/11/2026):** o modelo de vídeo devolve o 1º quadro de cada trecho ~4,5 níveis mais escuro (o
  verde cai mais), e numa corrente isso acumulava (medido num vídeo de 41 s: de 72 para 53 de luz em 6 trechos). Agora
  a emenda acerta média e desvio de cada canal do trecho novo pelo último quadro do anterior (degrau de ~0,5 nível) e o
  `/animafoto` acerta o vídeo pela foto base. A emenda recodifica em CRF 16 (antes 18), para perder menos a cada trecho.

- **Emenda sem recodificar o anterior (01/12/2026):** recodificar o vídeo inteiro a cada `/estender` tirava ~4% da
  nitidez dos trechos antigos por emenda (corrente real #189–#193: o 1º trecho caiu de 65,1 para 55,4 em 4 emendas).
  Agora o `video_util.emendar` codifica só o trecho novo, com as opções de sempre, e copia a imagem do anterior pacote
  a pacote (o 1º trecho fica em 65,1 nas 4 emendas, idêntico bit a bit). Só copia quando o H.264 do anterior saiu do
  mesmo codificador (mesmos SPS/PPS); um vídeo de fora (`/base`, saída do ComfyUI sem correção de cor) é recodificado
  inteiro na 1ª emenda e daí em diante copia. O som continua recodificado inteiro, para seguir a imagem.

- **Escolher o vídeo base (30/11/2026):** `/video` lista os últimos 10 vídeos prontos (número, duração, data, ◀ base);
  `/video <n>` faz o vídeo n voltar a ser o vídeo base (`contas.render_video_id`), mesmo que o arquivo já tenha saído
  do servidor: o `/api/render/proximo` manda o `base_id` e o agente emenda a partir da cópia em qualidade cheia do PC
  (`resultados/<data>/render_<n>.mp4`). Cada vídeo pronto vira o vídeo base. O servidor passou a guardar os 40
  resultados mais novos por conta (antes 10, que sumiam rápido com os quadros e referências da entrada de pessoa).

## /continuar: a IA escreve a continuação (29/11/2026)

Mesmo motor do `/estender` (vídeo base, `video_mystic`, último quadro, emenda, sem limite de duração); muda quem escreve o
prompt. `/continuar` sozinho deixa a IA escolher a próxima ação; `/continuar ela se aproxima` dá a direção;
`/continuar 8s ...` muda a duração. A resposta mostra o prompt criado.

- **IA:** a de texto ativa no `/ia` (DeepSeek, o padrão; o `deepseek-flash` lê imagem desde 10/09/2026). Ela recebe a
  **história** (a cena da foto base do `/animafoto` e os prompts de cada trecho, em ordem — `fila_render.historia`;
  o servidor agora guarda o prompt de cada pedido depois de pronto) **e o último quadro** do vídeo base. Se a imagem
  e a história discordarem, vale a imagem.
- **Último quadro:** o agente manda junto de cada vídeo (`quadro_final`, JPEG até 1024 px) e o servidor guarda como
  `<id>_fim.jpg` ao lado do `.mp4` (apagado junto na limpeza). Sem quadro (vídeo ainda na fila, ou anterior a esta
  versão), ou se a chamada com imagem falhar, a IA escreve só pela história.
- **Regras da instrução:** continuidade em primeiro lugar (mesma mulher, roupa, lugar, luz e enquadramento; parte da pose
  em que o trecho anterior terminou), ação nova sem repetir, mesmo tom e mesmo nível de explicitude, sem suavizar nem
  escalar além da ideia do usuário, câmera fixa se a história usava.
- **Corrente:** começa no último `/animafoto` e inclui cada `/estender` e `/continuar` depois dele (prontos ou na fila);
  um `/animafoto` novo começa outra história. Dá para misturar `/estender` e `/continuar` na mesma corrente.
- **Falha da IA** (sem resposta, recusa ou erro): nada entra na fila; o chat sugere `/estender <o que acontece>`.

### Continuar: a ideia de quem pede manda, em até 3 partes (03/12/2026)

**O problema.** Nos pedidos #396 e #397 o usuário pediu uma troca de posição e o prompt gerado foi a continuação do
ato anterior, com "Static camera". O texto chegava certo à IA; quem o descartava era a instrução, que punha a
continuidade na frente ("same camera framing", "the image wins") e tratava a ideia como opcional.

**A causa de fundo (achada no teste real de 04/12/2026).** O texto enviado à IA era cortado em 9000 caracteres. Num
vídeo longo (o #396 tinha 114 s, 19 trechos) a história sozinha passava disso, e a linha `USER IDEA`, que vinha por
último, era cortada: a IA nunca via a ideia e continuava o ato anterior. Agora o fim do texto (duração, plano, ideia,
o que faltou) nunca é cortado; o que encolhe é a história, sempre pelos trechos mais velhos. Com ideia, a IA recebe só
a cena inicial e os 2 últimos trechos (`_TRECHOS_COM_IDEIA`): muitos prompts antigos com o mesmo molde ("continues from
the exact pose... Static camera") faziam ela repetir o molde.

**Hierarquia da instrução (`INSTRUCAO_CONTINUAR`, em `fila_render.py`).**
- Com USER IDEA, ela é obrigatória e é a ação principal: toda ação, troca de posição, troca de ato e movimento de
  câmera pedidos aparecem, na ordem pedida. O ato anterior é só onde o trecho começa.
- A continuidade vale só para a identidade: mesma mulher, mesmo homem, mesma roupa e acessórios, mesmo lugar, mesma luz.
- O trecho começa na pose do último quadro e descreve a transição física e contínua até a nova posição. Sem corte seco.
- "Static camera" só se a ideia não pedir movimento de câmera. A imagem mostra onde o trecho começa; não vence a ideia.
- Sem USER IDEA: o comportamento de antes (próxima ação natural, câmera estática, a imagem manda).

**Verificação.** Depois de escrever cada prompt, a IA responde se ele cumpre tudo o que a parte pedia (YES/NO e o que
falta). Se NO, o prompt é refeito uma vez com `MISSING (must include): ...` e conferido de novo; se ainda falhar, vale o
segundo, com aviso no log. No máximo duas verificações e uma regeneração por parte. Sem ideia não há verificação.

**Modo literal (`!`).** `/continuar !texto` (no Camarim, a caixa "Usar meu texto literal"): a IA só traduz para o
inglês, soma a frase fixa de identidade, roupa e lugar (`continuar_partes.IDENTIDADE_FIXA`) e gera 1 parte, sem plano,
sem reescrita e sem verificação. O filtro de menor vale igual.

**Divisão em partes (`backend/nucleo/continuar_partes.py`).** Antes de gerar, a IA devolve um JSON estrito
`{"partes": 1-3, "segmentos": [{"acao", "mudanca"}]}`: 1 parte se a ação cabe num trecho; 2 ou 3 quando há troca de
posição + ato novo, várias ações em sequência ou câmera somada a ação. JSON inválido: tenta mais uma vez; de novo
inválido, 1 parte com a ideia inteira. As partes que passariam do limite do vídeo se juntam na última.
O planejador recebe **só a ideia e a duração**: no primeiro teste real (pedido #409), com a história e o último quadro
na frente, ele continuou o ato anterior na parte 1 e trocou a posição pedida na parte 2. Por isso ele só divide o que a
ideia diz, e uma segunda chamada (`INSTRUCAO_PLANO_FIEL`) confere se o plano tem tudo o que a ideia pede, na ordem, e
nada que ela não pede; plano infiel é refeito uma vez e depois vira 1 parte. Com 1 parte, a ação é a ideia inteira, nas
palavras de quem pediu. A história e o último quadro vão para a IA que escreve o prompt de cada parte.
- Cada parte é um pedido `continuar` comum na fila de sempre: a parte 2 parte do resultado da 1 (vídeo base e latente),
  a 3 do da 2. Vale no PC e na nuvem (o destino do comando é o de todas as partes).
- O prompt de cada parte recebe a ação da parte como USER IDEA e a ideia inteira como `FULL PLAN`.
- Só a última parte vai para o chat: ela já é o vídeo inteiro, emendado pelo agente. As partes ficam em `resultados`.
- Uma parte falhou de vez: as seguintes são canceladas e o vídeo que já existe é entregue com aviso. Cancelar uma
  parte cancela as que ainda estão abertas.
- Progresso: "Parte 2 de 3" na frente do andamento real, no Camarim e no `/render`.

**Créditos.** Cada parte conta como uma geração. No bot, um plano com mais de 1 parte pergunta antes ("Essa cena vai
sair em 3 partes, usa 3 gerações. Confirmar?", botões Confirmar / Só 1 parte, ou `/continuar confirmar` e
`/continuar 1parte`). Se o saldo não cobre todas, é oferecida a quantidade que cabe. No Camarim não há pergunta. Hoje o
Solo Render é só do Arquiteto e não existe saldo de cliente: `continuar_partes.saldo_de_geracoes` devolve "sem
limite" e é o ponto onde o saldo entra quando existir. A aba Admin lista, por pedido, quantas partes ele usou e os
segundos de GPU somados no PC e na nuvem (o gasto em dólar segue sendo o do livro do agente, por conta e por mês).
Clientes não veem custo nem conta.

**Quadros presos.** O `video_ref_latente` carrega quadros do trecho anterior (`context_length` do nó
MiniMaxH3MotionContext), que só aceita **5, 22, 39 ou 56** — 12 e 6 não existem no nó. `QUADROS_PRESOS_NORMAL = 22` e
`QUADROS_PRESOS_MUDANCA = 22` ficam no topo do `fila_render.py` (a parte com `mudanca: true` usa o segundo). No teste
real de 04/12/2026 a cena saiu com 5 (pedidos #429 a #431) e a parte 1 foi refeita com 22, mesma seed e mesmo prompt;
comparando as duas, o Arquiteto escolheu 22 também para a parte que muda de posição. O que solta a pose nessa parte é
o prefixo do prompt, não o número de quadros. O valor vai
no pedido (`opcoes.contexto`) e entra no campo `contexto` do manifesto (`"do_pedido": true`). Na parte que muda, o
começo fixo do prompt (nó 22) também troca: em vez de "keeps its scene, people, pose, camera, framing", mantém pessoas,
roupa, lugar e luz e solta a pose, a ação e a câmera (campo `prefixo`, `"alternativas": {"mudanca": ...}`).

**Transparência.** No Camarim, o card da fila tem o bloco recolhível "Plano e prompts" (partes, prompt em inglês,
verificação, quadros presos). No `render.log` e no `render_<id>.json` de cada parte: ideia, parte/total, ação,
verificação, regenerações, quadros presos e o id do pedido-pai (`plano`).

### Âncora fixa de identidade (04/12/2026)

**O problema (caso real, corrente #437–#455, 19 trechos, 108 s).** Até ~1 min o rosto era o da foto do /promptmodelo
#436; da adega em diante virou outra mulher (maxilar marcado, sobrancelhas escuras, maquiagem, mais velha), quadril e
seios cresceram e a pele continuou "molhada" muito depois da piscina. Semelhança ArcFace do rosto com a foto: 0,6–0,8
na piscina, 0,48 no #447 e 0,04–0,29 do #448 até o fim, sem voltar.

**Diagnóstico.** A ref1 já era sempre a foto original (mesmo arquivo nos 19 trechos): a deriva não vinha dela. Vinha
de duas coisas: (1) a identidade que passa de trecho a trecho pelos quadros presos e pela `<Picture 2>`, que a ref1 a
0,8 não puxa de volta; (2) o texto: a IA do /continuar copiava a aparência da história, trocando o corpo da foto
("slender, medium breasts, soft hips") por "firm round buttocks", e todos os prompts de #438 a #455 falavam de gotas e
cabelo molhado ("droplets still glistening" até no sofá). O `video_ref_latente` **não tem negativo** (BasicGuider, CFG 1
no turbo de 4 passos): pôr um exigiria mudar o CFG, então o que seria o negativo foi para o positivo.

**O que a chave faz (`CONTINUIDADE_FIXA` no topo do `fila_render.py`; código em `nucleo/continuidade.py`).** Só no
/continuar e no /estender (o /corte e a entrada de pessoa seguem como antes):
- **Âncora:** a foto que começou a corrente fica gravada no pedido-pai (`detalhes["ancora"]` do /animafoto ou do vídeo
  enviado) e é a ref1 de todos os trechos. Uma base trocada de propósito com `/base` (foto enviada ou do Solo Models)
  depois disso vira a nova âncora; foto gerada por outro comando no meio (um /promptmodelo, por exemplo) não troca.
  A limpeza nunca apaga a foto da âncora do vídeo base.
- **Ficha:** na 1ª vez, a IA de texto (`grok.gerar`, a mesma do /continuar) escreve olhando a foto da âncora uma
  ficha curta em inglês que começa com "A young adult woman, adult features" (cabelo, olhos, rosto, sobrancelhas,
  pele, corpo e proporções, sem número de idade). Ficha com termo de menor ou recusa é descartada. O MESMO texto vai no
  fim de todos os positivos, junto da frase contra a deriva (`CONTRA_DERIVA`: o rosto da `<Picture 1>`, a mesma pessoa,
  a mesma idade adulta jovem, sem maquiagem pesada, maxilar suave, mesmas sobrancelhas, mesmas proporções, seios e
  quadril nunca maiores). Isso entra quando o agente pega o pedido; o positivo guardado (a história) fica sem a ficha.
- **Texto da IA:** com ficha, a instrução do /continuar ganha `REGRAS_DO_TEXTO`: não descrever a aparência (só ação,
  lugar, luz e câmera) e dizer que ela está molhada só na água ou logo na saída; depois, "her skin and hair are dry".
- Sem ficha (a IA não escreveu), a ref1 continua travada e o texto fica como antes. Quadros presos, latente, âncora de
  cor, Mystic, CFG e passos não mudam.

**A/B (local, 04/12/2026).** Refeitos os trechos #448–#455 a partir do latente e do PNG do #447, com as mesmas seeds e
ideias, pelo próprio `Agente.processar` (Solo Bot de mentira). A = os prompts originais (chave desligada); B = a chave
ligada (prompts escritos de novo pela IA, DeepSeek, com as regras e a ficha). Semelhança ArcFace (buffalo_l) com a foto
da âncora:

| | último quadro (média) | 3 quadros por trecho (média) | tempo por trecho | emenda: luz / cor (LAB) |
|---|---|---|---|---|
| entregue (O) | 0,240 | 0,172 | 197 s | −0,46 / 0,24 |
| A (hoje) | 0,240 | 0,172 | 189–204 s* | −0,46 / 0,24 |
| B (chave ligada) | **0,381** | **0,360** | 188–200 s | −0,48 / 0,13 |

\* O 1º trecho do A levou 569 s porque rodou junto com a suíte de testes; os outros, 186–204 s.

O A saiu idêntico ao vídeo entregue (o render é determinístico com seed, latente e texto iguais), então a diferença do
B vem só do texto. Por trecho, B ficou entre 0,23 e 0,43 nos 3 quadros contra 0,04–0,29 do A; no #448 o último quadro
é ela de costas (0,05). As três ideias pedidas (ir para outro cômodo, chegar à adega, abrir as pernas no sofá)
aconteceram em A e em B. Os trechos automáticos de B seguem outro caminho (o texto é outro), sem ideia a cumprir. Na
imagem, B mantém o rosto sem maquiagem, a pele seca fora da água e o corpo da foto. **Critério atingido (+0,14 e
+0,19, mínimo +0,05; nenhuma ação perdida): a chave foi ligada.**

**O que sobra.** A IA ainda copia da história "intense light blue eyes" e às vezes "round buttocks"; no #448 de B a
parte 1 adiantou a chegada à adega (a verificação aceitou). O rosto melhorou, mas não voltou ao da piscina (0,6–0,8):
a deriva pelos quadros presos continua. Próximos passos (PENDÊNCIAS 38): detector de deriva (ArcFace a cada trecho) e
reancoragem automática do quadro-semente quando a nota cair.
Prancha, vídeos e medidas do teste: fora do repositório, em `%LOCALAPPDATA%\Solo\Render\ab_continuidade\`.

## /promptroupa e a ligação com o Solo Models (29/11/2026)

O `/promptroupa` continua criando o prompt de roupa genérico (serve para qualquer modelo) e salvando no Solo Prompts.
Com `/autorender` ligado, a foto do card mostra a roupa vestida:

- **Workflow:** o mesmo `edicao` (Qwen-Image 2.1 Edit). Nada muda no PC nem no agente.
- **Texto:** o prompt NÃO passa pela "versão ComfyUI" (aquela é de geração do zero e redesenharia a cena). A IA de
  texto (`INSTRUCAO_ROUPA`) o converte numa instrução de edição em inglês: "Change only her outfit..." + cada peça +
  as travas de preservação. Se a IA falhar, vai o texto como veio (o Qwen lê português).
- **Peças da roupa anterior (ajuste de 29/11/2026):** a instrução manda trocar a roupa INTEIRA e remover o que não faz
  parte da nova (o 1º teste manteve as orelhas de coelho da roupa anterior). A IA recebe a foto base junto e nomeia
  cada peça a remover; sem a foto (base ainda sendo gerada, ou a chamada com imagem falhou) vale uma regra genérica.
  Ficam óculos, piercings, brincos pequenos e tatuagens, a não ser que a roupa nova traga os seus. Negativo próprio
  (`NEGATIVO_ROUPA`) contra olhos brilhando, reflexo forte nos óculos e acessórios que sobraram.
- **Quem é vestida (nesta ordem):** a foto base; senão a capa da modelo selecionada no Solo Models; senão outra foto
  de nível 0 da galeria dela; senão o prompt fica só salvo e o bot avisa.
- **A foto do Models é copiada na hora do pedido** (`workflow="models"`, `comando="base"`) e vira a base.
- **Resultado:** vai para o espaço da foto do prompt no Solo Prompts e vira a nova base.
- **Base por modelo:** `render_pedidos.modelo_id` guarda de quem é o rosto (vazio = de nenhuma modelo: /promptmodelo,
  /base enviada, fotos antigas). A foto com o rosto de outra modelo nunca serve de base para a selecionada. O
  pedido guarda a modelo selecionada ao entrar; ao reservar, passa a guardar a dona do rosto da base escolhida.
- **O mesmo plano B vale para /fotoedit e /animafoto:** sem base, usam a capa da modelo selecionada.
- **Depois:** salvar os resultados direto na galeria da modelo no Solo Models (precisa de endpoint de envio no Models
  e da decisão do nível de cada foto).

## /removeroupa (29/11/2026)

Atalho do `/fotoedit` (mesmo workflow `edicao`, mesma fila, resultado vira a nova base). `/removeroupa tudo` tira a
roupa inteira, mantendo óculos, piercings, brincos pequenos e tatuagens; `/removeroupa calcinha` (ou várias peças) tira
só o que foi pedido e mantém o resto. O texto passa pela mesma conversão para inglês do `/fotoedit`. Só o Arquiteto,
como toda a sessão de edição. O filtro de menor agora também lê português (`_MENORES_PT`: criança, menina, adolescente,
novinha, "15 anos" etc.) em todos os pedidos digitados.

## /cosplay (29/11/2026)

Prompt novo (`prompts_bella`, categoria `cosplay`; no Solo Prompts vai em "roupa" com a tag `cosplay`). Diferente do
`/promptroupa`, permite adereços. As caixas da Bella.exe (`[[extrair: ...]]`) escolhem o que vem da imagem: traje,
acessórios, **armas e adereços** (caixa nova), partes de criatura e efeitos, peruca (formato e/ou cor), lentes, maquiagem,
pintura, pose, expressão e cenário. **Bloqueados** (marcados, são ignorados): modelo, posição da câmera e tatuagens. Sem
nenhuma caixa (ou "extrair tudo"), com imagem vale tudo o que é permitido; sem imagem (`/cosplay Raiden Shogun`), o
traje completo da personagem, e pose, expressão e cenário só se o pedido falar deles. O que não foi escolhido fica
igual à foto original. Render: workflow `edicao`, como o `/promptroupa`, com instrução própria (`INSTRUCAO_COSPLAY`).
A Bella.exe precisa ser recompilada (`Compilar.ps1`) para ganhar o botão Cosplay e a caixa nova.

## /prompt e /promptcriativo na foto automática (29/11/2026)

O `/prompt` (realismo) e o `/promptcriativo` não precisam de imagem: criam uma cena nova (local, roupa, gesto, luz,
fundo). No Grok, o prompt vai junto da foto da modelo; aqui a "foto da modelo" é a base (ou a capa do Solo Models). O
render usava o workflow `edicao` e depois o `cena`; desde 04/12/2026 o `/prompt` usa o `prompt_hq` (seção abaixo) e o
`/promptcriativo` segue no `cena`, com a instrução `INSTRUCAO_CENA`. Sem a tag de vídeo do Grok (movimento, "Spicy
mode"). O resultado vira a capa do prompt e a nova base. Os óculos deixaram de ser fixos no modelo do `/prompt`: só
entram se o pedido pedir.

### /prompt em alta qualidade: `prompt_hq` (04/12/2026)

O `/prompt` existe para pôr a modelo de referência em poses e situações diferentes, então ele **sempre** precisa de uma
referência, e de **uma só**.

- **Workflow** `tools/solo_render/workflows/prompt_hq/` (Qwen-Image 2.1 Edit, os mesmos modelos do `cena`): a foto de
  referência entra só em `image_1`, reduzida a ~2,3 MP sem cortar; a saída tem latente próprio em retrato (1152×2016)
  e passa pelo 4x-UltraSharp a 0,5 (2304×4032). Valores do comparativo: 30 passos, CFG 2,5, `er_sde`, Unlocked 0,5.
  Tabelas, tempos e licença no `INFO.md` dele. O mesmo workflow roda no PC (~6 min) e na nuvem (~1 min, ~US$ 0,06).
- **Por que saiu do `cena`:** a mesma foto em image 1, 2 e 3; quando a IA recusava escrever a instrução, a recusa ia
  como prompt e saíam três mulheres iguais (#377, #381, #393). Com prompt de verdade o `cena` não duplicou no teste, mas
  copia a base e obedece menos à pose.
- **A recusa da IA não vira mais prompt** (vale para todas as edições que usam `traduzir_roupa`: roupa, cosplay,
  criativo e o `/prompt`): `parece_recusa` reconhece "I cannot…", "I'm sorry…", "RECUSA…" e afins; a IA tenta de novo
  só com o texto e, se recusar de novo, o `/prompt` manda a cena como veio entre a abertura fixa (`ABERTURA_PROMPT_HQ`)
  e as regras de manter rosto e corpo (`cena_sem_ia`).
- **Referência obrigatória:** com a foto automática ligada, `/prompt` sem foto base, sem foto a caminho e sem modelo
  selecionada no Solo Models não gera nada: o bot responde pedindo a foto (`/base` ou escolher a modelo) e o Camarim
  mostra o mesmo aviso (`fila_render.falta_referencia`, chamada em `roteador._prompt_responder` e em `/api/bella/conversa`).
  Uma foto mandada junto com `/prompt` continua sendo a referência de roupa da IA (15 min), não a da modelo.
- **O texto do usuário** passa pela IA como antes (extração seletiva, Modo ComfyUI, filtro de menor antes e depois); só
  a instrução de edição mudou (`INSTRUCAO_PROMPT_HQ`, uma imagem só e "nunca duplicar a mulher").
- **O `/promptcriativo` e os outros comandos do `cena` não mudaram.** O teste não mostrou duplicação com prompt de
  verdade; a causa dos casos ruins (a recusa) foi corrigida para todos.
- Testes: `tests/test_prompt_hq.py` (manifesto, uma imagem só, mesmos modelos, padrões = workflow),
  `tests/test_render.py` (recusa, referência obrigatória no bot e no Camarim, fila) e
  `tests/test_solo_render_agente.py::test_prompt_hq_manda_a_referencia_uma_vez_so`.

**Melhorar a qualidade (a fazer, no PC):** recriar a cena inteira é a edição em que o rosto mais desvia. Candidatos:
workflow "cena" com várias referências do rosto (Qwen-Image 2.1 Edit aceita image2..N: base + capa/galeria do Solo
Models); um segundo passe só na cabeça (nó "Qwen 2.1 Ref Head Detailer", com máscaras do SAM3) usando a capa como
referência; e, a longo prazo, um LoRA de identidade por modelo. Para `/fotoedit`, `/promptroupa` e `/removeroupa`
(edições no mesmo enquadramento), o "Qwen-Image 2.1 Consistency LoRA" (152 MB, sem nó extra) evita a imagem deslocar.

## Várias referências e /addperson (30/11/2026)

**Contrato:** campos de imagem extras no manifesto (`ref1`, `ref2`...; `"tipo": "imagem"`, `"obrigatorio": false`,
`"papel"`). O `/api/render/proximo` diz quantas vieram (`"refs": n`) e o agente baixa cada uma em
`GET /api/render/{id}/ref/{n}`; a que não veio recebe a própria foto base. As referências ficam em
`dados/render/<conta>/<id>_ref<n>.<ext>` e são apagadas quando o pedido termina.

**`/prompt` e `/promptcriativo`** passaram para o workflow `cena` (Claude Code, 30/11): ref1/ref2 = a base repetida.
No teste dele as fotos extras do rosto quase não mudaram a identidade (0,796 contra 0,789 com a base repetida), por
isso o servidor ainda não manda fotos do Solo Models nesses campos.

**`/addperson`:** foto da pessoa com a legenda `/addperson [onde fica e o que faz]` (WhatsApp, Telegram ou Bella.exe).
A IA de texto vê a foto base e a da pessoa e escreve a instrução ("Add the person from image 2 into image 1", a pessoa
descrita, posição e interação; sem pedido, ela escolhe uma posição natural). A foto da pessoa vai como `ref1` para o
workflow `adicionar` (a fazer pelo Claude Code). Uma pessoa por comando, até 3 adicionadas na corrente da base (4 na
foto); `/base voltar` desfaz. Não vai para o Solo Prompts; o resultado vira a base. Pessoa que pareça menor: recusa.
**Pessoa entrando no vídeo (30/11/2026):** foto da pessoa com a legenda `/estender [8s] <como ela entra>` ou
`/continuar` (sem texto: a IA põe a pessoa chegando de forma natural). Duas etapas: (1) `quadro_pessoa` no workflow
`adicionar`: o último quadro do vídeo base (guardado como pedido interno `quadro`, que nunca vira foto base) ganha a
pessoa na posição final; (2) quando fica pronto, entra sozinho o trecho `entrada` no `video_quadro_final`: do último
quadro real até o quadro com a pessoa, emendado no vídeo (correção de cor incluída). 8 s por padrão (no teste, 6 s
ficou corrido). Precisa do vídeo pronto (com o último quadro guardado) e nada de vídeo na fila; conta no limite de 3
pessoas adicionadas (as do `/addperson` na foto do `/animafoto` + as entradas).
**Âncora de rosto:** resolvida pelo `video_ref` (seção abaixo). A foto-chave pelo `adicionar` fica só como reserva.

## Rosto travado nos vídeos: video_ref (30/11/2026)

O Claude Code testou o **MiniMax H3 Ref2VA** (workflow `video_ref`, commit 9971ef6; tabela completa em
`tools/solo_render/workflows/video_ref/INFO.md`). Ele mantém o rosto da modelo onde o `video_mystic` perde:

| Teste | video_mystic | video_ref |
|---|---|---|
| A: rosto escondido → olha para trás | outro rosto, sem óculos (0,15–0,29) | mesmo rosto, cena contínua, parceiro fica (0,62–0,69) |
| B: 5 trechos encadeados | outra mulher (−0,05 e 0,01) | mesma modelo (0,80 e 0,57) |
| C: emenda (1º quadro × entrada) | 35–36,5 dB | 32,5–35,3 dB (natural; a correção de cor continua) |
| E: /animafoto | 0,69 | 0,69 |
| Tempo por trecho de 6 s | 211–223 s | 134–150 s |

Semelhança: ArcFace contra a foto base (a própria foto reduzida dá 0,98).

**Como funciona:** `<Picture 1>` é a foto do rosto (`ref1`, nó 20) e `<Picture 2>` o 1º quadro (`imagem`, nó 7, também
fixado no quadro 0 pelo Add Guide). Um texto fixo no workflow (nó 22) diz que a Picture 1 é só o rosto e que o vídeo
nunca corta para ela; sem ele o vídeo pula para a pose da foto. Turbo de 4 passos e Mystic V5 Ref2VA a 0.8.

**No servidor:** `/animafoto`, `/estender` e `/continuar` usam `config.RENDER_VIDEO_WORKFLOW` (padrão `video_ref`;
`RENDER_VIDEO_WORKFLOW=video_mystic` no `.env` volta ao anterior). Ao reservar um `/estender` ou `/continuar`, o servidor
segue a corrente do vídeo até a foto que o começou (`rosto_do_video`) e a copia como `ref1`. Sem essa foto, usa a foto
base atual da mesma modelo; sem nenhuma, o pedido vai pelo `video_mystic`. A limpeza nunca apaga a foto do rosto do
vídeo atual. No `/animafoto`, a `ref1` falta e o agente repete a própria base (ganho só de velocidade). A entrada de
pessoa (`entrada`) continua no `video_quadro_final`.

**Cuidado:** quando a ação pedida leva para perto da pose da foto base, o trecho pode terminar quase igual a ela.
Observar nos primeiros pedidos reais.

## Vídeo enviado como base (01/12/2026)

Um vídeo `.mp4` mandado no Telegram ou no WhatsApp (normal ou como documento/arquivo) com a legenda `/base` ou
`/base <o que acontece nele>` vira o **vídeo base** (`fila_render.video_de_upload`, comando `video_base`): o
`/estender` e o `/continuar` seguem a partir do último quadro dele, com emenda e correção de cor como sempre, e ele
aparece no `/video`. A duração sai do cabeçalho do mp4 (`_duracao_mp4`, sem ffmpeg no servidor).

- **Rosto (video_ref):** o vídeo não nasceu de uma foto nossa, então a `ref1` é a foto base da modelo selecionada;
  sem foto, o trecho vai pelo `video_mystic` e a resposta avisa.
- **/continuar:** a história começa no vídeo enviado, com a descrição da legenda (ou "use o último quadro"). O último
  quadro só existe a partir do primeiro trecho gerado; até lá a IA escreve pela descrição e pela ideia.
- **Limites:** só `.mp4` (`.mov` do iPhone precisa ser convertido); o Telegram só deixa o bot baixar até 20 MB; para
  manter a qualidade, mande como documento/arquivo (o WhatsApp comprime o vídeo normal). Só o Arquiteto (admin).
- Sem a legenda `/base`, o bot só explica como usar. A Bella.exe ainda não recebe vídeo.

## Desvio acumulado nas emendas: âncora de cor (01/12/2026)

Num vídeo de 72 s (12 trechos) a qualidade caiu aos poucos: nitidez de ~90 para ~60 (−35%), contraste de 37 para 47,
saturação 0,45 → 0,50 e brilho estourando nos últimos 8 s (aspecto de "HDR forçado", halo em volta dos corpos). Cada
trecho nasce do último quadro do anterior e o modelo reforça os defeitos que recebe; a correção de cor só alinhava com o
trecho anterior, então guardava o desvio.

**Feito:** a correção do trecho novo virou uma rampa (`video_util.correcao_ancorada` / `_rampa`): o 1º quadro bate
com o último do anterior (emenda invisível, como antes) e o último é puxado `ANCORA_PESO` (0,35) do caminho de volta
para as cores do 1º quadro do vídeo inteiro. Teste com 8 trechos que ganham 12% de contraste cada: sem âncora o
contraste fica ×2,27 e o brilho +42; com 0,35, ×1,24 e +6,7; com 0,5, ×1,12 e +2,8.

**Feito (tarefa 37): quadro-semente sem perda.** O `video_ref` e o `video_mystic` salvam também o último quadro em
PNG direto da decodificação (nó 31 `ImageFromBatch` com índice −1 → nó 32 `SaveImage`; o manifesto aponta em
`saida.ultimo_quadro`). O agente baixa esse PNG, acerta as cores dele com as do último quadro do vídeo final
(`video_util.alinhar_quadro`: a emenda corrige a cor do trecho, o PNG cru não) e guarda `render_<id>_ultimo.png` ao
lado de `render_<id>.mp4`. No `/estender`/`/continuar`, se a base tem cópia local com esse PNG, o trecho novo parte
dele; sem o PNG (vídeo antigo, `/base` enviado, cópia só no servidor), tira o quadro do mp4 como antes.

Medido (01/12/2026, corrente de 6 trechos do `video_ref` de 6 s, mesmas seeds e prompts, 1º trecho igual; nitidez =
variância do Laplaciano, média dos quadros de cada trecho no vídeo final):

| | 1º trecho | 6º trecho | perda | 1º s do 6º trecho | sementes 2–6 |
|---|---|---|---|---|---|
| quadro do mp4 (antes) | 53,5 | 33,5 | −37% | 39,4 (−52%) | 45, 37, 18, 46, 52 |
| PNG do workflow | 53,5 | 41,2 | −23% | 53,8 (−35%) | 57, 57, 29, 67, 74 |

Cada trecho cru também saiu mais nítido (36–70 contra 27–55). Freia a perda, não zera: o próprio modelo amacia a
imagem a cada trecho. Tempo e VRAM não mudam (~145 s por trecho, pico 15,5 GB).

**Continuação em latente (01/12/2026, tarefa 39; lado do agente e do servidor prontos):** o PNG freia a perda, mas o
último quadro ainda é recodificado no VAE a cada trecho, que é a causa que a comunidade do MiniMax H3 aponta. Com a
continuação em latente (ex.: pacote ComfyUI-H3-Motion-Context, que funciona no modo de referência do Ref2VA), cada
trecho salva o próprio latente e o seguinte continua dele, sem recodificar. Contrato do manifesto (`comfy_cliente.py`):
campo `latente_salvar` (o agente grava o número do pedido, p. ex. no `clip_index` do "H3 Motion Context Save Latent"),
campo `latente_carregar` (o número do pedido base, ou 0 sem latente) e `"latente": {"repete_primeiro_quadro": false,
"arquivo": "clip_{:05d}.safetensors"}`. O agente só carrega o latente se a cópia local do base registrar
`valores.latente` com o mesmo workflow (e, com `pasta_saida_comfy` no config.json, se o arquivo ainda existir); senão
manda 0 e o trecho nasce do PNG/último quadro, como hoje. Limpeza: com `pasta_saida_comfy`, depois de cada pedido que salva latente o agente apaga os mais
antigos da pasta e deixa os `latentes_manter` mais novos (padrão 20, ~160 MB; cada um tem ~8 MB). Estender um vídeo
mais velho que isso continua pelo último quadro. Com latente, a emenda mantém todos os quadros (o workflow já
cortou a cabeça repetida). `RENDER_VIDEO_WORKFLOW` aceita qualquer nome de pasta (ex.: `video_ref_latente`) e as
variantes `video_ref*` também recebem a foto do rosto. Falta o Claude Code montar o workflow e medir.

**A fazer:** reancoragem a cada 3–4 trechos (tarefa 38): passar o quadro-semente pelo Qwen para "refrescar" pele e
nitidez, se a âncora de cor e o PNG não bastarem.

## Cortes de câmera estilo novela: `/corte` (01/12/2026; servidor e agente prontos, falta o workflow)

`/corte [8s] [ideia]` (admin, `/autorender` ligado, vídeo base com último quadro guardado). A mesma IA do `/continuar`
(`fila_render.criar_corte`, `INSTRUCAO_CORTE`) vê o último quadro e a história e devolve JSON: a câmera num menu fixo
que o LoRA QMA do Qwen-Image 2.1 entende — `<qma> {azimute} {elevação} {distância}` (8 × 4 × 3; `CORTE_AZIMUTES`,
`CORTE_ELEVACOES`, `CORTE_DISTANCIAS`; o que vier fora do menu cai no padrão) — e o prompt do trecho visto dessa
câmera. Regras de direção: ângulo claramente diferente, close para emoção, eixo de 180°, nunca trazer gente nova.

- **Etapa 1 (`quadro_corte`, workflow `corte_quadro`):** base = o último quadro do vídeo; `positivo` = o prompt `<qma>`.
  Interno: nunca vira foto base.
- **Etapa 2 (`corte`, o workflow de vídeo atual):** criada quando a 1 termina; a ref2 é o quadro do ângulo novo e a ref1
  a foto do rosto (como no `/estender`). O agente usa a ref2 como imagem inicial, não carrega latente e junta como corte
  (`emendar(..., repete_primeiro=False, corrigir_cor=False)`). Aparece na história do `/continuar` como qualquer trecho.
- **Falta (Claude Code):** o workflow `corte_quadro` a partir do `qwen21_multicamera` do ComfyUI: Qwen-Image 2.1 + LoRA
  `qwen-image-2.1-qma-camera-angles` + Unlocked V1 + Consistency, entrada = imagem, prompt = campo `positivo`, saída no
  MESMO tamanho/proporção do quadro de entrada (o trecho é escalado para 512×896).

Lições do Arquiteto: pessoa por foto no meio do vídeo fica ruim; entrar pelo prompt ou estar junto desde a foto inicial
fica ótimo; corte com cara de colagem não vai para produção.

## /Story (plano de 30/11/2026, ainda não implementado)

Vídeo longo automático a partir da foto base: `/Story <o que acontece>` (pode trazer o nº de trechos de cada parte).
Sem aprovação do roteiro; os trechos chegam no chat conforme ficam prontos; duração sem limite fixo.

- **Roteiro em cenas e trechos:** a IA divide o pedido em cenas; cada cena dura vários trechos de 6–8 s (mínimo 2,
  3 nos momentos principais; o número dado pelo usuário vale). 1º trecho da cena = instrução da ação nova, com
  transição gradual; os seguintes = "continuar sem instrução" (mesma ação, variações de ritmo, olhar, respiração),
  como no teste manual que ficou natural. Câmera fixa por padrão.
- **Visão:** a IA lê a foto inicial antes do roteiro e o último quadro antes de cada trecho. Com isso ela sabe a roupa
  e decide ações coerentes (calcinha de lado, saia sem calcinha, tira o short, sobe a blusa). O servidor guarda o
  **estado da cena** entre trechos (peças tiradas, afastadas ou mantidas, quem está em cena, posição) para nada voltar
  ou sumir sem motivo.
- **Elenco aberto:** personagem principal = a modelo da foto base; parceiros = sem foto (a IA descreve e varia), com
  foto anexa (entrada pelo `video_quadro_final`) e, no futuro, escolhidos no Solo Models (o perfil do Jefferson e as
  modelos como personagens, com foto de referência e descrição de lá).
- **Trechos guardados separados:** o agente gera a partir do último quadro, sem baixar o vídeo inteiro; correção de
  cor por trecho; cada trecho vai ao chat ("cena 3 · trecho 2/3"); o vídeo final é montado uma vez só no fim. Se
  passar do limite do canal (Telegram 50 MB; WhatsApp conforme a integração), vai um link privado da VPS com prazo.
- **Elenco:** foto com a legenda `/elenco <nome ou papel>` (uma por mensagem, até 3, guardado por 1 h para o próximo
  `/Story`; `/elenco` lista, `/elenco limpar` zera). Quem está na foto base começa em cena; quem está só no elenco
  entra na cena em que o texto o cita pela 1ª vez, num trecho de entrada (`video_quadro_final`). Para começar junto:
  `/addperson` antes. Citado sem foto: a IA cria. Foto que o texto nunca cita: avisado no roteiro.
- **Sem roteiro (`/Story` sozinho ou só com o tom):** a IA usa um arsenal próprio, como a biblioteca do `/prompt`:
  situações (chegando em casa, banho, provador, acordando, live para a câmera...), arcos (provocação → exposição →
  toque → ponto alto → final), formatos (sozinha, com parceiro do elenco ou criado) e ganchos visuais; combina com a
  roupa e o lugar da foto base e evita repetir as últimas histórias (memória das últimas 24, por conta).
- **Decisões do aleatório (30/11/2026):** sempre explícito, evoluindo até um clímax; tudo é decisão da IA (inclusive pôr
  ou não um parceiro criado por ela); duração de vídeo de 1 a 5 min (≈ 8 a 40 trechos), escolhida pela IA conforme a
  história, que é planejada para chegar naturalmente ao clímax dentro desse tempo. Geração: ~45 min a ~3h30.
- **Controles:** `/story status`, `/render cancelar` (o que saiu vira o vídeo base), 3 tentativas por trecho,
  retomada com `/continuar`. Reancoragem do rosto a cada 3–4 trechos como opção (desligada no começo).
- **Tempo:** 4–6 min por trecho; 15 trechos ≈ 1h–1h30.

## Nuvem (Modal) (02/12/2026)

O mesmo pipeline do PC roda também numa GPU alugada por segundo na Modal (RTX PRO 6000 Blackwell, 96 GB). Cada
pedido tem um **destino**: `local` (o ComfyUI do PC, como sempre) ou `nuvem`. Um workflow novo exige só "subir os
modelos + o JSON": não há código específico de workflow na nuvem.

### Arquitetura

```
bot / Camarim ──▶ Solo Bot (VPS): RenderPedido.destino = local | nuvem
                       │
        ┌──────────────┴───────────────┐
 agente do PC (executor comfy_local)   agente da VPS (executor modal, contêiner solo_render_nuvem)
 POST /proximo {"destino":"local"}     POST /proximo {"destino":"nuvem"}
        │                               │  POST /tarefas (workflow pronto + entradas) ─▶ endpoint da Modal (CPU)
 ComfyUI 127.0.0.1:8188                 │  GET /tarefas/{id} de 5 em 5 s                    │ spawn
                                        │  GET .../arquivos/n, DELETE /tarefas/{id}         ▼
                                        │                                   Executor (GPU): ComfyUI 0.46.0 headless
        └── emenda, âncora de cor, latente e PNG do último quadro: iguais nos dois (video_util.py) ──┘
```

- **Executor plugável** (`tools/solo_render/agente.py`): `"executor": "comfy_local"` (padrão) ou `"modal"`. O
  `ExecutorModal` (`executor_modal.py`) tem o mesmo contrato do `Comfy`: `no_ar`, `enviar_imagem`, `enfileirar`,
  `esperar`, `baixar`, `interromper`. O manifesto continua decidindo o que entra onde. Todo o pós-processo fica no
  agente e não muda.
- **Agente da VPS:** serviço `solo-render-nuvem` do `docker-compose.yml` (perfil `nuvem`), com `Dockerfile.nuvem`
  próprio: ffmpeg + PyAV 19.0.2 + numpy 2.5.4 + Pillow 13.0.0, as mesmas versões do PC. A VPS não tinha ffmpeg nem
  essas bibliotecas (conferido em 02/12/2026), por isso vão dentro do contêiner. A nuvem funciona com o PC desligado.
- **App da Modal** (`tools/solo_render/nuvem/app.py`, app `solo-render-nuvem`):
  - Imagem Debian 13 + Python 3.12 + PyTorch 2.14.1+cu130 (o mesmo build do PC). ComfyUI no commit `a277b5b` e os 20
    nós personalizados no mesmo commit do PC (`inventario.json`), com os pacotes travados nas versões do PC
    (`constraints.txt`). O `ComfyUI-Manager` fica de fora (fala com a internet ao subir e troca pacotes sozinho). O
    `jefferson_utils`, que não tem git, é copiado do PC no deploy.
  - **SageAttention 2.2.0** compilada na imagem a partir do mesmo fork e da mesma versão do wheel do PC
    (`woct0rdho/SageAttention`, tag `v2.2.0-windows.post6`), para a sm_120. Conferida na GPU: erro médio de 0,0011
    contra o sdpa (no PC, 0,0008). Se um dia não compilar, a imagem sobe mesmo assim e o executor troca
    `attention_mode: sageattn` por `sdpa` (mesmo resultado, mais lento) e avisa no log.
  - **`onnxruntime-gpu` sozinho.** O `insightface` pede o `onnxruntime` de CPU; no Linux os dois pacotes ficavam
    instalados, o de CPU por cima, e o `CUDAExecutionProvider` sumia: o YOLO e o ViTPose da dancinha rodavam na CPU
    (~205 s por pedido). A última camada dos pacotes tira os dois e reinstala só o de GPU, na versão do PC. O
    `diagnostico` mostra em `onnx` a lista de providers e abre uma sessão de verdade na GPU; se a troca falhar, a
    imagem sobe assim mesmo com o aviso `ONNX_GPU_FALHOU`.
  - `Executor` (GPU `RTX-PRO-6000`, um pedido por vez, desliga depois de 60 s parado (120 s até 03/12/2026), até 4 h por pedido): sobe o
    ComfyUI com `--cache-classic` e chama `rodador.py`, que grava as entradas, envia ao `/prompt`, espera e devolve
    **todas** as saídas (vídeo, imagem, prévias e o latente `.safetensors`). Ao fim de cada pedido o rodador manda
    `POST /free` (modelos e cache): o pedido seguinte começa do zero, sem nada guardado do anterior.
  - **Por que não `--cache-none` (03/12/2026):** sem cache nenhum, o laço nativo do ComfyUI (`StartLoop`/`EndLoop`)
    com um "Alternar" preguiçoso no corpo refaz todas as voltas anteriores a cada volta nova: N voltas viram 2^N − 1
    execuções do corpo. Na Dança V2 (`danca2`), um vídeo de 15,5 s pede 6 voltas e fazia 63 amostragens (~3 h 20 min);
    o pedido estourava os 90 min do limite (#349 e #355) e o Camarim ficava em 95%. Reproduzido num ComfyUI de
    teste só de CPU com a mesma forma do laço: 2, 3, 4 e 6 voltas deram 3, 7, 15 e 63 execuções sem cache, e 2, 3, 4
    e 6 com `--cache-classic`, `--cache-lru` ou o cache padrão. O teste de 5 s do Animate 2 (2 voltas) fez 3
    amostragens em vez de 2. O ComfyUI do PC também sobe com `--cache-none`: qualquer workflow com esse laço sofre lá.
    Conferido no executor publicado na Modal em 03/12/2026: o mesmo laço de teste, com 6 voltas, executou o corpo 6
    vezes (um `SaveImage` no lugar do sampler gravou 6 arquivos). E a Dança V2 de verdade, pelo Camarim (#362, o
    mesmo vídeo de 15,5 s, 463 quadros, 720x1280): 6 amostragens de ~3 min, geração de 1096,6 s com a GPU fria
    (18 min 15 s no ComfyUI), 1168 s do pedido ao vídeo pronto, perto de US$ 1,03 de geração (~US$ 1,20 com o
    arranque e a espera da GPU).
  - `web` (só CPU): a fila por HTTP (`fila_api.py`), protegida pelo cabeçalho `X-Nuvem-Chave`. `POST /tarefas` devolve
    o id na hora; ninguém fica com conexão aberta esperando o vídeo. As saídas ficam num volume (`solo-render-saidas`)
    só até o agente baixar e apagar (ou 6 h, o que vier antes).
- **Modelos:** volume `solo-render-modelos`, com a mesma estrutura de `models/`; é a pasta `models/` do ComfyUI da
  nuvem (link para `/models`).

### Deploy na VPS e pedidos em andamento

- O deploy (`.github/workflows/deploy.yml`) roda `BUILDX_NO_DEFAULT_ATTESTATIONS=1 docker compose up -d --build`.
  Sem essa variável, cada build ganhava um identificador novo (o atestado de proveniência muda a cada vez), mesmo
  com tudo em cache, e o compose recriava o bot e o agente da nuvem em **todo** push, até num push só do Camarim.
  No teste de 02/12/2026 isso matou um `/animafoto nuvem` no meio. Agora só reinicia o contêiner cuja imagem mudou.
- O serviço `solo-render-nuvem` não tem `depends_on`: recriar o bot não recria o agente. Com o Solo Bot fora do ar
  por alguns segundos, o agente espera e tenta de novo.
- **Quando o agente da nuvem é mesmo encerrado no meio de um pedido** (mudou algo em `tools/solo_render`), a geração
  **não se perde** (desde 03/12/2026). Antes ele cancelava a tarefa na Modal e o pedido recomeçava do zero: no #349
  isso jogou fora 18 min de GPU. Agora:
  - Ao mandar a tarefa para a nuvem, o agente anota o pedido em disco (`em_andamento.json`, ao lado da pasta de
    resultados; na VPS, no volume `render-nuvem`): o pedido, o id da tarefa, a seed usada e a hora.
  - Ao ser encerrado (`SIGTERM`, ou morto de vez), **não cancela nada**: a tarefa segue rodando na Modal.
  - Ao subir, antes de pegar outro pedido, ele lê a anotação, avisa o Solo Bot (`/progresso`, que renova a reserva) e
    volta a esperar a **mesma** tarefa (`retomar_pendente`). Refaz só a preparação (base e referências); nada é
    enviado de novo à nuvem.
  - A tarefa pronta fica guardada na nuvem até o Solo Bot receber o resultado (`manter_ate_liberar` no executor do
    agente). Um reinício entre o fim da geração e a entrega também não perde nada: o agente baixa de novo e entrega.
  - Se o Solo Bot estiver fora na hora da entrega (ele reinicia no mesmo deploy), o pedido da nuvem não vira erro: a
    anotação fica e a entrega é refeita quando ele voltar.
  - Se o pedido foi cancelado ou concluído enquanto o agente esteve fora (`/progresso` devolve 409), a tarefa sai da
    nuvem e nada é entregue. A fila da nuvem guarda uma tarefa por até 6 h; depois disso não há o que retomar.
  - Encerrado ainda na preparação (nada foi para a nuvem), o agente devolve o pedido com
    `POST /api/render/{id}/devolver`, como antes; sem resposta do Solo Bot, ele volta quando a reserva vencer
    (`RENDER_RESERVA_MINUTOS`).
  - No PC nada muda: o ComfyUI local termina o que começou, e o pedido volta à fila quando a reserva vence.

### Destino: como escolher

- `/destino local` · `/destino nuvem`: o padrão da conta (`contas.render_destino`; vazio = local).
- Num pedido só, a palavra vem logo depois do comando: `/continuar nuvem`, `/corte nuvem`, `/animafoto nuvem 8s ...`,
  `/estender local ...`, `/fotoedit nuvem ...`, `/danca nuvem` (na legenda do vídeo).
- `/render` marca com ☁️ os pedidos da nuvem. `/render local N` e `/render nuvem N` mandam um pedido da fila (ou que
  deu erro) para o outro executor.
- As etapas de um pedido em duas partes (`/corte`, pessoa entrando no vídeo) rodam onde a primeira rodou.
- O `/danca` na nuvem roda o workflow `danca_nuvem` (a `danca` sem a economia de memória, mesmo vídeo, mais rápida);
  no PC, a `danca`. O bot troca sozinho, também quando o pedido muda de executor.
- **O PC e a nuvem geram ao mesmo tempo** (03/12/2026). Um pedido só espera o outro executor quando **depende** dele:
  quando há, no outro destino, um pedido mais antigo da mesma conta, ainda aberto, que vai trocar a base de que este
  parte (`fila_render._de_quem_depende`). É o caso de outro trecho do mesmo vídeo, de um vídeo novo que este vai
  continuar, ou da foto que este vai editar ou animar. Sem dependência, cada agente pega o seu na hora: uma dancinha
  avulsa na nuvem e um Continuar no PC, uma edição de foto num e um trecho de vídeo no outro, duas animações da
  mesma foto. Rascunhos soltos do editor (trecho, casal, corte num espaço) e a Versão HD nunca seguram ninguém.
  Quando há espera, o bot diz de qual pedido (`⏳ Ele parte do resultado do pedido #N…`) e a Fila do Camarim mostra
  "espera o #N" (campo `espera` de cada item de `/estudio/estado`); a posição na Fila é contada dentro de cada destino.
- **Camarim (seletor "PC / Nuvem", feito em 02/12/2026):** o campo é `destino`, com os valores `"local"` ou `"nuvem"`;
  sem o campo, vale o padrão da conta.
  - Aceitam o campo: `POST /api/bella/estudio/acao` e `/estudio/modelo` (no corpo), `/estudio/pessoa`,
    `/estudio/trecho`, `/estudio/trecho/quadro`, `/estudio/danca` e `/estudio/workflow/{id}` (na consulta,
    `?destino=nuvem`), `POST /api/bella/criar/gerar` (no corpo) e `/criar/foto` (na consulta). Valor fora dos dois: 422.
  - `GET /estudio/estado` traz `destino` (o padrão da conta, de `fila_render.destino_da_conta`) e `erros` (os pedidos
    que deram erro nas últimas 24 h); cada pedido de `/estado`, `/resultados` e do Criar traz `destino`.
  - `POST /estudio/destino {destino}` muda o padrão da conta (o mesmo que `/destino`).
    `POST /estudio/refazer {id, destino}` é o `/render local N` (ou `nuvem N`): é o botão "Refazer no PC" que aparece
    junto do erro da nuvem (crédito acabou, a Modal falhou).
  - `POST /estudio/danca` (corpo = o vídeo de referência .mp4; `?duracao=` até 30 s; `?destino=`) cria o mesmo pedido
    do `/danca`, com a troca para `danca_nuvem` na nuvem.
  - **A foto de quem dança (modal do Camarim):** `?foto=<id>` é uma imagem pronta da conta (da Galeria, ou a que
    acabou de subir) e `?modelo=<id>` é uma modelo do Solo Models (vale a capa). O formato é o mais simples para a
    ponte do app, que manda um corpo binário por pedido: a foto que só existe no PC sobe antes por
    `POST /estudio/danca/foto` (corpo = JPG, PNG ou WebP; devolve `{ok, id}`) e o id vai na consulta do vídeo. Não há
    multipart. Com foto ou modelo, o pedido nasce com `base_id` (a foto) e `seguinte = {"avulso": true}`: a foto fica
    como imagem interna (`comando = "quadro"`), **não vira a foto base**, e a dancinha pronta **não vira o vídeo
    base**. Sem os dois, tudo segue como no chat. Cada pedido de dança traz `foto_id` em `/estado` e `/resultados`.
    Um vídeo maior que `DANCA_MAX_S` é usado só até o limite; o Camarim recorta o trecho escolhido antes de enviar.
  - **A galeria da modelo no modal:** `GET /estudio/modelo/{id}/galeria` lista as fotos da modelo no Solo Models, a
    capa primeiro e depois por nível (`{id, capa, nivel}`; os vídeos dela não entram). `GET
    /estudio/modelo/{id}/foto/{midia}` devolve uma delas (`?miniatura=true` para a tira do modal). `POST
    /estudio/modelo/{id}/foto/{midia}` copia a foto escolhida como imagem interna e devolve `{ok, id}`, que vai em
    `?foto=<id>` da dança: o pedido fica com a modelo e com aquela foto, sem mexer na foto base. Só passam as fotos
    que estão na galeria dela. O Camarim guarda as miniaturas e a foto escolhida em
    `Imagens\Solo Camarim\Modelos\<modelo>`.
  - **Níveis:** essa galeria traz **todos os níveis** de foto do Solo Models, 0 a 4 (`GALERIA_NIVEL_MAX` em
    `fila_render.py`; decisão do Arquiteto em 02/12/2026, tela só da conta administradora). O Solo Models ainda corta
    para o nível 0 a modelo de classificação geral ou com o conteúdo adulto desligado, e registra o acesso às fotos de
    nível 2 em diante. O que o bot escolhe sozinho (a capa, o `base_da_modelo`) e o que ele manda nas conversas
    continuam no nível 0: `models_galeria.catalogo` só passa do 0 para quem pede `nivel_max`.
  - Na tela: o padrão muda no topo do Estúdio; o seletor "Gerar em PC / Nuvem" do Estúdio, do Criar e da caixinha do
    editor é um valor só, que começa no padrão. A marca ☁ aparece na fila, nos resultados, na cadeia do Criar e nos
    trechos do editor.
  - Por dentro: as rotas que passam por `fila_render.pedir`, `adicionar_pessoa` e `dancar` mandam o destino como a 1ª
    palavra do texto (essas funções abrem o próprio `usando_destino`); as outras envolvem a chamada em
    `with fila_render.usando_destino(destino):`; o Criar usa `livre_criar(..., destino=...)`.
- **Ações lidas dos manifestos (02/12/2026):** `GET /api/bella/estudio/acoes` devolve as ações do Estúdio, montadas por
  `backend/nucleo/acoes_render.py` a partir dos `manifesto.json` (a pasta `tools/solo_render/workflows` vai para dentro
  da imagem do bot pelo `Dockerfile`; `RENDER_WORKFLOWS_DIR` muda o lugar). Cada ação diz o nome, o ícone, o que pede
  (`base`: foto ou vídeo base; `video` e `foto`: arquivo enviado; `texto`: obrigatorio, opcional ou nao; `duracao`),
  os limites da duração e o tempo previsto em cada destino (a média do que a conta já gerou ali; sem histórico, o
  `tempo_estimado_s` do manifesto). O Camarim monta os botões e o formulário por essa lista.
  - O bloco opcional `"acoes"` do manifesto dá nome, ícone e o que cada comando pede (o workflow de vídeo serve Animar,
    Estender, Continuar e Corte). Sem o bloco, a ação sai dos `campos` (`imagem`, `video_entrada`, `texto`, `duracao`):
    é o caso da `danca`, cujo manifesto não foi tocado.
  - **Workflow novo sem comando no bot:** basta a pasta com o manifesto. Ele aparece como ação `wf:<id>` e roda por
    `POST /estudio/workflow/<id>` (`fila_render.pedir_workflow`): a foto base entra pelo campo `imagem`, o arquivo
    enviado vira a referência 1 e o texto vai para `positivo`. Ficam de fora os que já têm comando, as variantes da
    nuvem e as etapas internas (`corte_quadro`, `video_quadro_final`).

### Latente na corrente que mistura PC e nuvem

O latente de cada trecho (`video_ref_latente`, ~8 MB) passa a ficar **também** no Solo Bot:

1. Quem gera o trecho manda o latente: `POST /api/render/{id}/latente` (corpo = os bytes), antes do `/concluir`. O PC
   lê de `pasta_saida_comfy`; na nuvem ele volta junto com as saídas. Fica em `RENDER_DIR/<conta>/<id>.latente` e sai
   junto com o vídeo dele na limpeza.
2. O `/proximo` informa `base_workflow` e `base_latente`. Quem roda o trecho seguinte usa o latente que já tem (o PC,
   na pasta do ComfyUI); se não tem, busca com `GET /api/render/{id}/latente` e entrega ao executor: o PC grava em
   `pasta_saida_comfy`; a nuvem recebe como entrada `output/solo_render_latente/clip_NNNNN.safetensors`.
3. Sem latente disponível (workflow diferente, arquivo apagado, `pasta_saida_comfy` não configurada no PC), o trecho
   nasce do último quadro, como antes.

Para o PC participar disso, o `config.json` dele precisa de `"pasta_saida_comfy"` (a pasta `output` do ComfyUI). O
vídeo base em qualidade cheia continua sendo a cópia de quem gerou; o outro executor baixa a do Solo Bot.

### Sincronizar os modelos

```
%LOCALAPPDATA%\Solo\Render\venv-nuvem\Scripts\python.exe tools\solo_render\nuvem\inventariar.py
%LOCALAPPDATA%\Solo\Render\venv-nuvem\Scripts\python.exe tools\solo_render\nuvem\sincronizar_modelos.py
%LOCALAPPDATA%\Solo\Render\venv-nuvem\Scripts\python.exe tools\solo_render\nuvem\sincronizar_modelos.py --enviar
```

- `inventariar.py` lê os workflows, a pasta `models/`, o git de cada nó e os pacotes do venv, e grava
  `inventario.json` e `constraints.txt`. Hoje: 26 arquivos, 115,65 GB.
- `sincronizar_modelos.py` sem `--enviar` só mostra o que falta. Com `--enviar`, sobe o que falta; pula o que já está
  no volume com o mesmo tamanho. `--workflow video_ref` limita aos modelos de um workflow.
- Modelo que não está no PC: `modal run tools/solo_render/nuvem/app.py::baixar_do_hf --repo dono/repo --arquivo
  x.safetensors --pasta loras` baixa direto do Hugging Face para o volume (só CPU). Repositório fechado: ponha o
  token no Secret `solo-render-hf` (`HF_TOKEN`).
- Modelo que o nó carrega sem o nome aparecer no workflow: declare em `modelos_extras.json`.
- O executor recarrega o volume antes de cada pedido: modelo enviado com a GPU ligada aparece no pedido seguinte.
- O `constraints.txt` fica sempre em LF (`nuvem/.gitattributes`). Ele entra na imagem por cópia; com CRLF o conteúdo
  muda e a Modal reconstrói a imagem inteira (8 min) em vez de usar o cache (16 s).

### Adicionar um workflow novo

1. Crie a pasta em `tools/solo_render/workflows/<nome>/` (`workflow_api.json`, `manifesto.json`, `INFO.md`), como
   sempre. Vídeo de entrada: campo de tipo `video_entrada`.
2. `inventariar.py` (o teste `test_inventario_do_repositorio_cobre_todos_os_workflows` lembra se esquecer).
3. `sincronizar_modelos.py --enviar` para os modelos novos.
4. Se o workflow usa um nó personalizado novo: `modal deploy tools/solo_render/nuvem/app.py` (reconstrói só a camada
   do nó). Sem nó novo, não precisa de deploy.
5. Commit e push: a VPS reconstrói o agente da nuvem com a pasta nova.

### Variáveis e segredos (só os nomes)

| Onde | Nome | Para quê |
|---|---|---|
| `.env` da VPS | `COMPOSE_PROFILES=nuvem` | liga o serviço `solo-render-nuvem` no `docker compose up` |
| `.env` da VPS | `SOLO_RENDER_NUVEM_URL` | endereço do endpoint da Modal |
| `.env` da VPS | `SOLO_RENDER_NUVEM_CHAVE` | a mesma chave do Secret `solo-render-nuvem` |
| `.env` da VPS | `SOLO_RENDER_RESULTADOS_DIAS` | opcional (padrão 14): dias que o agente da VPS guarda as cópias |
| `.env` da VPS | `RENDER_TOKEN` | já existe; o agente da VPS usa o mesmo |
| `.env` da VPS | `RENDER_NUVEM_ESTUDIO` | `1` liga as variantes de qualidade estúdio nos vídeos da nuvem (padrão: desligada) |
| `.env` da VPS | `SOLO_RENDER_NUVEM_URL_2`, `SOLO_RENDER_NUVEM_CHAVE_2` | a conta reserva da Modal (ver "Conta reserva"); sem elas, só a principal |
| `.env` da VPS | `SOLO_RENDER_NUVEM_ORDEM`, `SOLO_RENDER_NUVEM_TETO_USD` | opcionais: a ordem das contas (`principal,reserva`) e o teto estimado por conta no mês (`28`) |
| Modal Secret `solo-render-nuvem` | `SOLO_RENDER_NUVEM_CHAVE` | a chave que o endpoint exige |
| Modal Secret `solo-render-hf` | `HF_TOKEN` | downloads do Hugging Face (opcional) |
| `config.json` do PC | `pasta_saida_comfy` | latente indo e voltando entre PC e nuvem |
| `config.json` do PC | `executor`, `nuvem_url`, `nuvem_chave` | só para rodar o agente do PC contra a nuvem (testes) |
| PC, `~/.modal.toml` | (token da Modal) | deploy e sincronização; nunca copiar nem comitar |

A chave gerada no deploy está em `%LOCALAPPDATA%\Solo\Render\nuvem.json`, fora do repositório; a da conta reserva, em
`nuvem_reserva.json`, na mesma pasta. O token de cada conta fica num perfil do `~/.modal.toml` (`reserva` para a
reserva).

### Custos

Preços da Modal em 02/12/2026: RTX PRO 6000 a US$ 0,000942/s (US$ 3,39/h); CPU a US$ 0,0000131 por núcleo/s; volume
a US$ 0,09/GiB/mês com 1 TiB grátis (os 116 GB de modelos não custam). O plano Starter dá US$ 30/mês de crédito,
perto de 8 h 50 min de GPU. A GPU cobra do instante em que liga até 60 s depois do último pedido (120 s até 03/12/2026; a conta principal
segue com 120 s até o próximo deploy dela).

| Medida | Valor |
|---|---|
| ComfyUI subir no contêiner (20 nós) | 22 a 25 s |
| Diagnóstico completo (ligar a GPU, subir, conferir, desligar) | 49 a 58 s, ~US$ 0,05 |
| Pedido mínimo pelo endpoint, GPU fria (workflow sem modelo: carrega e salva uma imagem) | 47 s do pedido ao arquivo: 32 s até o ComfyUI estar pronto, 1 s de geração |
| Custo fixo de um pedido isolado | ~US$ 0,08 com a espera de 60 s (era ~US$ 0,14 com 120 s): os ~30 s do arranque mais a espera antes de desligar |
| Envio dos modelos do PC para o volume | 115,65 GB a ~40 a 50 MB/s |

Pedidos em sequência dividem o custo fixo: a GPU só desliga 60 s depois do último.

**CPU e memória também cobram** (relatório de uso da principal, `modal billing report --show-resources`, 02 e 03/12/2026):
de US$ 27,05 no mês, US$ 19,64 foram de GPU, **US$ 6,85 de memória** e US$ 0,50 de CPU. A memória (US$ 0,008 por
GiB-hora) pesou nas variantes grandes e na Dança V2: no dia 03 ela foi 47% do valor da GPU, e numa hora da Dança V2
chegou a 80%. Por isso a trava de crédito soma CPU e memória por cima da GPU (o app passou a medir as duas em cada
pedido: `tempos.cpu_s` e `tempos.ram_gib_s`; sem a medida, +50%). Nas horas sem pedido a conta gastava US$ 0,0069/h:
era o contêiner da fila acordado pelo agente (consertado; ver "Conta reserva").

**Testes reais de 02/12/2026** (`nuvem/teste_real.py`: a mesma foto, o mesmo prompt e a mesma seed nos dois lados; os
vídeos ficaram em `%LOCALAPPDATA%\Solo\Render\testes`). O custo é a conta dos segundos de GPU pelo preço acima; o
relatório de uso da Modal fecha por hora e confirma o total depois.

| Teste | PC (RTX 5060 Ti 16 GB) | Nuvem, GPU fria | Nuvem, GPU quente |
|---|---|---|---|
| `video_ref`, 6 s, seed 3737 — total | 163,6 s | 113,9 s (com 35 s de envio das fotos, que disputava a banda com o upload dos modelos) | — |
| — arranque (fila + ComfyUI) | 0 | 24,3 s | 0,8 s |
| — geração | ~163 s | 47,5 s (lê os modelos do volume) | 25,6 s |
| — custo | energia do PC | ~US$ 0,07 (+ US$ 0,11 se for o único pedido) | ~US$ 0,024 |
| `danca`, 5 s, seed 42, **com o ONNX na CPU** (até as 17:09) — total | 1110,5 s | 453,2 s | 387,5 s (com 52 s de envio, idem) |
| — arranque (fila + ComfyUI) | 0 | 28,5 s | 0,7 s |
| — geração | ~1110 s | 379,1 s | 322,9 s |
| — custo | energia do PC | ~US$ 0,38 (+ US$ 0,11 se for o único pedido) | ~US$ 0,30 |
| `danca`, 5 s, seed 42, **com o ONNX na GPU** — total | 1110,5 s | 206,3 s | 153,6 s |
| — arranque (fila + ComfyUI) | 0 | 26,2 s | 1,8 s |
| — geração | ~1110 s | 166,8 s | 125,7 s |
| — custo | energia do PC | ~US$ 0,18 (+ US$ 0,11 se for o único pedido) | ~US$ 0,12 |
| `danca_nuvem` (variante para 96 GB), 5 s, seed 42 — total | não roda em 16 GB | 212,8 s | 106,5 s |
| — arranque (fila + ComfyUI) | — | 33,1 s | 1,8 s |
| — geração | — | 151,4 s (44 s só no T5, lido do volume) | 86,5 s |
| — custo | — | ~US$ 0,17 (+ US$ 0,11 se for o único pedido) | ~US$ 0,08 |
| `modelo` (foto Qwen), seed 3737 — geração | ~125 s (o estimado do manifesto; não rodei no PC) | 43,1 s | — |

**Em produção, pelo bot (02/12/2026, agente da VPS → Modal):** `/animafoto nuvem 6s` (#312, `video_ref_latente`): 42,3 s de
geração, 211 s no total porque a GPU estava ocupada com outro pedido (130 s de fila); o latente de 8,2 MB ficou
guardado no Solo Bot. `/danca nuvem 5s` (#313): 136,7 s de geração com a GPU fria, 193 s no total. Os dois vídeos
chegaram no WhatsApp com a marca "Feito na nuvem". Gasto da conta até aqui: US$ 2,81 pelo relatório da Modal
(builds, diagnósticos e todos os testes do dia até as 20h UTC).

**Em produção, pelo Solo Camarim (02/12/2026, seletor "Gerar em: Nuvem" com o padrão da conta em local):**
Continuar de 3 s (#335, `video_ref_latente`): 31,4 s de fila e arranque, 40,8 s de geração com a GPU fria e 226 s no
total; o resto foi a emenda no vídeo base de 47 s (720x1280) e o envio de 22 MB, que rodam no agente da VPS e não
gastam GPU. Dançar de 5 s (#336, trocado sozinho para `danca_nuvem`): 28,5 s de fila e arranque, 104,5 s de geração
com a GPU fria e 157 s no total. Pelos segundos de GPU: ~US$ 0,07 e ~US$ 0,13, mais ~US$ 0,11 de espera antes de
desligar em cada um (a GPU desligou entre os dois). Os dois chegaram ao Camarim com a marca ☁ e viraram o vídeo base.
No #335 o agente avisou no log que o PNG do último quadro (512x896) não bate com o vídeo base enviado (720x1280) e
seguiu sem ele: o trecho seguinte parte do quadro tirado do .mp4.
Pelo modal do Dançar (#338, a foto base e 5 s do vídeo, `danca_nuvem`): 31,2 s de fila e arranque, 103,0 s de geração
com a GPU fria e 160 s no total, ~US$ 0,13 de GPU mais ~US$ 0,11 de espera.

**O resultado bateu?**

- Na nuvem, duas rodadas com a mesma seed saem **idênticas** (diferença 0 nos dois workflows).
- `video_ref`, PC contra nuvem: mesmo número de quadros (141), 512x896, 24 fps. É o mesmo vídeo com um desvio pequeno
  que cresce ao longo do trecho: diferença média de 3,1 em 255 pixel a pixel (1,2 no 1º quadro, 6,7 no último) e 1,5
  em blocos de 16 px, o tamanho do movimento entre dois quadros vizinhos (1,4). Não é igual bit a bit: GPUs diferentes
  arredondam diferente e o desvio se soma a cada passo.
- `danca`, PC contra nuvem: mesmo formato (153 quadros, 544x960, 30 fps, com o som), mas bate menos: 7,4 pixel a pixel
  e 5,7 em blocos de 16 px, mais que o dobro do movimento entre quadros vizinhos (2,5). O sampler `dpm++_sde` e a
  SageAttention (contas em 8 bits) ampliam a diferença entre GPUs. Vale conferir os dois arquivos a olho antes de
  usar a nuvem para conteúdo final de dancinha. Esses números são de quando o ONNX da nuvem rodava na CPU; com ele na
  GPU, como no PC, a diferença pixel a pixel caiu para 5,6 (4,7 no 1º quadro, 5,9 no último).
- A dancinha ganhava menos com a nuvem (3,4x contra 6,4x do `video_ref`) e o motivo **não** era a economia de memória
  do workflow: era a pose em ONNX rodando na CPU. Consertado na imagem, a `danca` passou a 8,8x o PC e a variante
  `danca_nuvem` a 12,8x (GPU quente). Detalhes abaixo.

**Onde ia o tempo da dancinha na nuvem** (02/12/2026, pelo log do contêiner: `modal app logs solo-render-nuvem
--timestamps --since ...`; a mesma foto, o mesmo vídeo de 5 s e a seed 42, sempre com a GPU quente).

| Etapa | `danca`, ONNX na CPU (322,9 s) | `danca`, ONNX na GPU (125,7 s) | `danca_nuvem`, ONNX na GPU (86,5 s) |
|---|---|---|---|
| Texto (T5), vídeo de entrada, carga do SeC e das sessões ONNX | 11 s | 12 s | 8 s (o SeC nem carrega) |
| YOLO, a caixa da pessoa em 149 quadros | 39 s | 1 s | 1 s |
| ViTPose, os pontos do corpo em 149 quadros | 166 s | 2 s | 2 s |
| SeC, a segmentação da pessoa | 10 s | 10 s | 0 (não roda) |
| CLIP vision, VAE da foto, LoRAs e modelo na GPU | 5 s | 7 s | 8 s |
| Amostragem: 2 janelas de 77 quadros, 3 passos cada, com o VAE de cada janela | 88 s (7,6 s por passo) | 89 s (7,7 s por passo) | 67 s (6,7 s por passo) |
| Juntar e salvar o `.mp4` | 4 s | 4 s | 1 s |

- **O ONNX estava na CPU.** O log avisava a cada pedido: `Specified provider 'CUDAExecutionProvider' is not in
  available provider names. Available providers: 'AzureExecutionProvider, CPUExecutionProvider'`. Dentro da imagem
  havia `onnxruntime` 1.32.0 (CPU) e `onnxruntime-gpu` 1.32.0 juntos; o de CPU vinha do `insightface` e ficava por
  cima. YOLO + ViTPose somavam ~205 s, 63% do pedido. Com só o `onnxruntime-gpu` (ver "Arquitetura"), a sessão abre
  com `CUDAExecutionProvider` e as duas etapas somam 3 s. Deploy feito em 02/12/2026 às 17:09.
- **O vídeo da `danca` na nuvem mudou com o conserto.** A pose calculada na GPU difere em casas decimais da calculada
  na CPU e o sampler amplia: diferença média de 5,7 em 255 entre a `danca` de antes e a de depois, com a mesma seed.
  Depois do conserto, três rodadas da `danca` e três da variante deram o mesmo arquivo, byte a byte.
- **Variante `danca_nuvem`** (`tools/solo_render/workflows/danca_nuvem/`, ver o `INFO.md` de lá): a `danca` sem a
  troca de blocos, sem os `PurgeVRAM`, sem `force_offload`, com o VAE sem cache na CPU. Passos, seed, sampler, LoRAs,
  resoluções e prompts iguais; o vídeo sai **idêntico** ao da `danca`. Com a GPU quente: 86,5 s e 86,2 s contra
  125,7 s, **31% mais rápida**. Com a GPU fria a medida é ruidosa: 151,4 s contra 166,8 s (9%, uma rodada de cada),
  mas carregar o T5 do volume e codificar o texto levou 44 s na rodada da variante e 13 s na da `danca` (só a carga,
  em três arranques do dia: 3, 7 e 35 s); depois dessa etapa, 97 s contra 147 s. O pico de VRAM na amostragem sobe de
  11,8 para 26,8 GB, por isso ela só serve para a nuvem. Dos ~39 s ganhos com a GPU quente, 22 s são da amostragem (a
  troca de blocos custa ~1 s por passo nesta máquina; o resto é o VAE) e ~15 s são do SeC, que deixa de rodar.
  Antes do conserto do ONNX a mesma variante ganhava só 11,6% (285,5 s contra 322,9 s). **Ligada ao `/danca`:** o
  pedido que vai para a nuvem usa `danca_nuvem` e o que vai para o PC usa `danca` (`WORKFLOW_NA_NUVEM` em
  `fila_render.py`); `/render local N` e `/render nuvem N` trocam junto.
- **O SeC roda à toa na `danca`.** A máscara dele (nós 373, 390, 366, 367, 369 e 370) só alimentava a prévia de
  depuração 377, removida na conversão; o `WanVideoAnimateEmbeds` (383) não recebe máscara nem fundo. Ele só executa
  porque o `PurgeVRAM V2` (366) é nó de saída. São ~15 s com a GPU quente e ~35 s com ela fria, também no PC. O
  workflow `danca` não foi alterado.

### Dançar com Animate 2 (`danca2`, só na nuvem) (02/12/2026)

O `/danca` usa o Wan Animate 1, que transforma a dançarina do vídeo em esqueleto de pose. O **Wan Animate 2** lê o
vídeo de referência direto e tem suporte nativo no ComfyUI 0.46.0 (nós `WanAnimate2ToVideo` e `WanAnimate2Cache`). Ele
entra **ao lado** do `/danca`: nada mudou em `danca`, `danca_nuvem` nem no comando atual. Detalhes do workflow, dos
modelos e da licença (Apache 2.0): `tools/solo_render/workflows/danca2/INFO.md`.

- **Só na nuvem.** O manifesto traz `"so_nuvem": true` (`fila_render.so_nuvem`). Todo pedido de `danca2` vai para a
  nuvem, mesmo com o padrão da conta em `local` ou com `local` no texto; nesse caso a resposta avisa: "O Dançar com
  Animate 2 roda só na nuvem." O modelo (30,5 GB, bf16) só existe no volume da Modal: nada dele foi para o PC.
- **Bot:** vídeo com a legenda `/danca2 [8s] [cenário]`. A foto é a base atual (ou a capa da modelo selecionada).
- **O fundo vem do texto**, no formato `Character Description: ...` + `Background description: ...`. A IA do
  `/continuar` escreve as duas linhas vendo a foto (`fila_render.criar_texto_danca2`): o cenário pedido ou, sem
  pedido, o lugar da própria foto. O filtro de sempre vale antes de enfileirar (termos de menor no pedido e no texto
  da IA; a IA responde `RECUSA:` se a foto mostra um menor ou uma pessoa real ou famosa). Por isso a foto é escolhida
  **na hora do pedido**, e não quando o agente o pega.
- **`/render local N`** num `danca2` é recusado, com a oferta: **`/render danca N`** refaz o mesmo pedido com o
  `/danca` (Animate 1) no PC, com a mesma foto e o mesmo vídeo. É também o que o aviso de erro oferece quando o
  crédito acaba ou a Modal falha (o pedido fica guardado em `erro`; as referências de um pedido com erro deixaram de
  ser apagadas pela faxina enquanto ele não vence).
- **Camarim:** a ação "Dançar (Animate 2)" vem de `GET /estudio/acoes` (bloco `acoes` do manifesto) e abre o mesmo
  modal do Dançar, com o campo opcional "Cenário" (`pede.cenario`) e o seletor PC/Nuvem travado em Nuvem
  (`so_nuvem` e `so_nuvem_dica` na ação). A tela manda `POST /estudio/danca?acao=danca2` com o cenário em
  `X-Bella-Descricao`. Num pedido com erro, o botão Refazer refaz no PC com o Dançar comum
  (`POST /estudio/refazer` com `animate1: true`); cada item traz `so_nuvem`.

**Teste comparativo na nuvem** (mesma foto, a capa da modelo selecionada; mesmo vídeo de 5 s; seed 42). Os vídeos
estão em `%LOCALAPPDATA%\Solo\Render\testes`: `comparativo_a_animate1.mp4`, `comparativo_b_animate2.mp4` e
`comparativo_lado_a_lado.mp4` (a | b, com o som), mais a folha de quadros `comparativo_folha.jpg`.

| | a) `danca_nuvem` (Animate 1) | b) `danca2` (Animate 2) |
|---|---|---|
| Saída | 544x960, 30 qps, 153 quadros | 720x1280, 24 qps (os do vídeo), 120 quadros |
| Arranque (fila + ComfyUI) | 1,6 s (GPU já ligada) | 26,4 s com a GPU fria; 1,8 s quente |
| Geração | 90,4 s | 472,4 s fria; 449,4 s quente |
| Custo (segundos de GPU × US$ 0,000942) | ~US$ 0,09 | ~US$ 0,47 fria; ~US$ 0,42 quente |
| Por segundo de vídeo | ~18 s | ~90 s: 30 s de dança levam uns 45 min e ~US$ 2,60 |

O que se vê nos quadros (a foto é da cintura para cima; o vídeo de referência é de corpo inteiro, numa rua de néon):

- **Rosto e roupa:** o Animate 2 é muito melhor. Rosto, óculos, cabelo e os detalhes da roupa ficam nítidos e iguais
  aos da foto do começo ao fim. No Animate 1 a pessoa sai pequena e o rosto fica borrado, sem identidade.
- **Enquadramento:** o Animate 2 **manteve o enquadramento da foto** (cintura para cima), então as pernas não
  aparecem e a coreografia só se lê nos braços e no tronco. O Animate 1 recriou o corpo inteiro e segue a coreografia
  completa (abertura de braços, passo lateral), com borrão de movimento. O template pede foto e vídeo no mesmo
  enquadramento; com uma foto de corpo inteiro a comparação seria mais justa para o Animate 2 (não testado).
- **Mãos e giros:** no Animate 2 o giro de lado sai limpo; as mãos quase não aparecem nesse enquadramento (uma delas
  sai borrada na borda). No Animate 1 mãos e pés existem, mas pequenos e pouco definidos.
- **Fundo:** pedi "estúdio com luz neon". O Animate 2 **não trocou o cenário**: o quarto da foto continuou, só com um
  néon rosa acrescentado na parede. O fundo seguiu o texto pela metade. O Animate 1 mantém o quarto da foto, como
  sempre.
- **Mesma seed:** duas rodadas do Animate 2 não saem idênticas (diferença média de 2,9 em 255); no Animate 1 saem.

### Qualidade estúdio na nuvem (02/12/2026)

Até aqui a nuvem rodava os mesmos workflows do PC: o ganho era só de velocidade. As variantes `video_ref_nuvem`,
`video_ref_latente_nuvem` e `corte_nuvem` usam os 96 GB para gerar melhor: o **MiniMax H3 Ref2VA completo (bf16)** em
**736x1280**, com o Qwen3-VL int8 e o VAE fp16. Mesmos nós e mesmo manifesto dos workflows do PC, que não mudaram.
Detalhes, tabela do teste e compatibilidade das LoRAs: `tools/solo_render/workflows/video_ref_nuvem/INFO.md`.

- **Chave:** `RENDER_NUVEM_ESTUDIO=1` no `.env` da VPS. **Desligada por padrão**: sem ela, tudo segue como antes. Com
  ela, um pedido de vídeo que vai para a nuvem troca `video_ref` → `video_ref_nuvem`, `video_ref_latente` →
  `video_ref_latente_nuvem` e o trecho do `/corte` → `corte_nuvem` (`ESTUDIO_NA_NUVEM` e `workflow_do_destino` em
  `fila_render.py`). No PC nada muda; `/render local N` e `/render nuvem N` trocam junto. As variantes não viram botão
  no Camarim (`fila_render.variantes_da_nuvem()`).
- **A corrente continua no workflow em que começou** (`_seguir_corrente`, ao escolher a base): na nuvem, o trecho novo
  de um vídeo que nasceu nas variantes segue nelas, e o de um vídeo que nasceu no workflow de 512x896 segue nele,
  mesmo que a chave tenha mudado no meio. Assim o latente, a resolução e o modelo não mudam dentro da corrente.
- **Mudou de executor (PC ↔ nuvem):** o workflow do trecho novo é outro, então o agente **não** carrega o latente
  (`_mesmo_latente`: só o do mesmo workflow, ou o que o manifesto declara em `latente.aceita_de`) e o trecho nasce do
  último quadro em PNG. O `ImageScale` do workflow leva esse quadro à resolução dele, e a emenda leva o trecho novo
  ao tamanho do vídeo base (`video_util.emendar`). Um vídeo que começou em 512x896 continua em 512x896 mesmo com
  trechos da variante: para ter 736x1280, comece o vídeo na nuvem com a chave ligada.
- **PNG do último quadro de outro tamanho:** `video_util.alinhar_quadro` agora redimensiona o PNG para o tamanho do
  vídeo final em vez de descartá-lo (era o aviso do pedido #335, com o PNG de 512x896 e o vídeo base de 720x1280).
- **Âncora de cor e texto fixo do nó 22:** iguais. Na corrente de teste a cor não desviou.
- **Modelos:** `minimax_h3_ref2va_bf16` (61,7 GiB), `qwen3vl_32b_minimax_h3_int8_convrot` (25,3 GiB) e
  `minimax_h3_video_vae_fp16` (4,9 GiB), 91,9 GiB só no volume da Modal (`modelos_extras.json`). O inventário passou
  a 16 workflows, 34 modelos e 248,2 GiB, dos quais ~129 GiB só existem no volume.

**Teste real** (mesma foto, mesmo prompt, seed 3737, 6 s):

| | Configuração | Geração | Pico de VRAM | Custo |
|---|---|---|---|---|
| a | `video_ref` de hoje (int8, 512x896, turbo 4) | 71,5 s com a GPU fria (~26 s quente) | 38,7 GB | ~US$ 0,09 fria |
| b | bf16, 512x896, turbo 4 | 103,9 s | 93,7 GB | ~US$ 0,10 |
| c | bf16, 736x1280, turbo 4 (**o padrão das variantes**) | 92 a 101 s | 94,5 GB | ~US$ 0,09 a 0,11 |
| d | bf16, 736x1280, turbo de 8 passos | 127,8 s | 94,5 GB | ~US$ 0,12 |
| d2 | bf16, 736x1280, 20 passos sem turbo | 282,9 s | 94,0 GB | ~US$ 0,27 |

- O bf16 em 512x896 (b) quase não muda o vídeo; o ganho visível vem da resolução (c). Com 8 ou 20 passos a modelo
  mexe menos e não segue tão bem o prompt, por mais tempo e custo.
- **O custo por trecho sobe ~4x** em relação ao int8 com a GPU quente (~100 s contra ~26 s): o ComfyUI da nuvem relê
  os ~92 GiB de modelos a cada pedido (nada fica guardado de um pedido para o outro: era o `--cache-none`, hoje é o
  `/free` ao fim de cada pedido). Manter os modelos em memória entre pedidos é o próximo ganho.
- Corrente de 4 trechos em latente (23,6 s de vídeo): mesmo rosto e cor estável, ~100 s por trecho, US$ 0,37.
- **Resolução:** o H3 só aceita lados múltiplos de 32; 720x1280 falha no sampler. Por isso 736x1280.

**Região e licença do H3.** A MiniMax H3 Community License (02/08/2026) concede o uso "worldwide, excluding" a União
Europeia, o Reino Unido, a Coreia do Sul e os EUA; a restrição fala de onde o modelo é usado, sem dizer se conta o
lugar da pessoa ou o do servidor. A Modal deixa fixar região (`region=` na função; acréscimo de 1,15x a 1,75x) e a
RTX PRO 6000 subiu em `jp` (4 s) e `au` (5 s); em `ca` não veio GPU em 2 min. **Decisão do Arquiteto em 02/12/2026:
não fixar região** (`REGIAO = None` no `app.py`): a Modal escolhe onde houver vaga, em geral `us-east`.

**Testar o `app.py` sem publicar:** `modal run tools/solo_render/nuvem/app.py::servir_pasta --pasta <fila>` sobe um
app temporário e atende os pedidos que o `nuvem/teste_estudio.py --pasta-direta <fila>` grava na pasta. O app de
produção não muda. O `app.py` também passou a medir o pico de VRAM de cada pedido (`tempos.vram_pico_gb`); em
produção isso só aparece depois de um `modal deploy`, que é opcional (não há nó novo na imagem).

### Versão HD: `/hd` (02/12/2026)

`/hd` (o vídeo base) ou `/hd N` (o vídeo do pedido N) pede o workflow `upscale_nuvem`: SeedVR2 para 1080 de largura,
aplicado no vídeo inteiro já emendado, nunca trecho por trecho. **Só na nuvem** (`so_nuvem` no manifesto): `/hd local`
e `/render local N` são recusados. O resultado é um vídeo avulso e **não vira o vídeo base**; o `/continuar` segue do
original. No Camarim, o botão "Versão HD" vem da lista de ações (`wf:upscale_nuvem`) e roda por
`POST /estudio/workflow/upscale_nuvem`, que cai no mesmo `fila_render.pedir_hd`. Detalhes:
`tools/solo_render/workflows/upscale_nuvem/INFO.md`.

Teste real de 02/12 (vídeo de 23,6 s, 736x1280 → 1080x1878): 515 s de geração, pico de 17,9 GB de VRAM, US$ 0,51. O
rosto continua o mesmo e a nitidez medida triplica; os contornos (óculos, cílios) saem um pouco marcados demais.

**Configuração desde 04/12/2026.** Medida na conta reserva com o mesmo corte de 10 s, uma variável por vez (tabela,
prancha e números por fase no `INFO.md`): nó 5 com `offload_device` none e `batch_size` 65 (eram cpu e 33), VAE sem
ladrilhos (`encode_tiled` e `decode_tiled` false). Modelo, resolução, cor, seed e os 3 quadros de sobreposição não
mudaram, e a saída é visualmente igual à de antes. O pico de VRAM passa de 18 para ~46 GB (de 96). O ganho é de ~13 a
16%, não mais: o tempo é do VAE em 1080x1878 (decodificar custa 0,385 s por quadro com qualquer lote ou ladrilho).

| Vídeo (24 qps) | Tempo de GPU | Espera total | Custo estimado |
|---|---|---|---|
| 30 s | ~9,5 min | ~11,5 min | ~US$ 0,65 |
| 1 min | ~19 min | ~21 min | ~US$ 1,20 |
| 1 min 45 s | ~33 min (eram ~39) | ~35 min | ~US$ 2,05 |

São ~0,79 s de GPU por quadro (eram ~0,91): ~19 s por segundo de vídeo em 24 qps (eram ~22) e ~24 s em 30 qps. O
manifesto traz `tempo_fixo_s` (110) e `tempo_por_segundo_video_s` (20, um meio-termo entre 24 e 30 qps): antes de começar, a resposta do `/hd` e o botão do Camarim dizem "Deve levar cerca de N min" pela duração do
vídeo (`progresso_render.previsao`). O custo previsto (segundos × ~US$ 0,001, com a janela de 60 s da GPU ligada)
aparece só na aba Admin, em "Gerando agora" e "Aguardando" do agente da nuvem (`admin_nuvem.custo_previsto`): nenhuma
rota do Estúdio nem mensagem do bot traz custo ou conta.

O andamento mostra a fase e o lote (`Lendo o vídeo 3/8`, `Ampliando 5/8`, `Decodificando 41/85`, `Montando o vídeo`,
`Enviando`): ver "Fases em lotes" em "Progresso real dos pedidos". **VAE compilado: pronto e desligado.** Compilar o VAE (`torch.compile`) deixa o VAE ~30% mais rápido com a imagem
idêntica, mas compilar do zero custa ~4 a 5 min. O app da Modal agora guarda o cache de compilação no volume
`solo-render-compilacao` (`nuvem/cache_compilacao.py`: traz ao subir o contêiner, guarda depois do pedido que compilou
algo); com ele, um contêiner novo compila em ~55 s e o pedido fica 12 a 19% mais rápido (22% com a GPU ainda ligada).
Não foi ligado no workflow porque o pico de VRAM chegou a 95 de 96 GB no teste: falta medir uma variante que caiba com
folga (números e o que falta no `INFO.md`). Enquanto nenhum workflow compila, o cache não faz nada.

**Teste de ponta a ponta (04/12/2026).** Pedido `#434` pelo `pedir_hd` (o mesmo do `/hd` e do botão), sobre uma dancinha de
15 s em 30 qps, na conta reserva: 8 min 6 s do pedido à entrega (360 s de geração com a GPU fria, pico de 48,6 GB),
~US$ 0,45, saída de 36,8 MB. O andamento passou por `Lendo o vídeo N/7`, `Ampliando N/7`, `Decodificando N/7`,
`Montando o vídeo` e `Enviando` sem ficar parado. No meio dele a VPS foi reimplantada por outro push e o agente retomou
a mesma tarefa da nuvem, sem gerar de novo. Não havia vídeo de ~30 s com arquivo no servidor para o teste.

### Juntar casal e corte de câmera no editor (03/12/2026)

**Juntar casal (workflow `casal`).** Duas pessoas, cada uma de uma foto, viram uma foto nova com as duas juntas. É o
`qwen21_casal_2_pessoas` da lista do ComfyUI convertido para o formato de API (Qwen-Image 2.1, 25 passos, sem LoRA,
como no original). A Picture 1 define o formato da foto. Detalhes: `tools/solo_render/workflows/casal/INFO.md`.

- **O prompt é da IA**, como no `/continuar`: a pessoa escreve a ideia em português (ou nada) e a IA, vendo as duas
  fotos, escreve o prompt em inglês (`fila_render.criar_casal`, `INSTRUCAO_CASAL`). Com `!` na frente, o texto vai como
  está. A IA recusa (`RECUSA:`) se alguém parece menor de idade ou se o pedido cita uma pessoa real ou famosa; o filtro
  de termos de menor roda antes e depois dela.
- **Estúdio:** o botão "Juntar casal" vem da lista de ações (`wf:casal`). A primeira pessoa é a da foto base; a segunda
  é a foto enviada no formulário. Roda por `POST /estudio/workflow/casal`, que cai em `fila_render.juntar_casal`. A
  foto pronta vira a **foto base**, para animar com o Animar.
- **Chat:** foto com a legenda `/casal [nuvem] [ideia]` faz o mesmo.
- **Editor:** "Capturar quadro" guarda o quadro que está na agulha (até dois, uma pessoa em cada; ficam no projeto,
  em `capturas`). A tesoura "Recortar personagem" guarda só o retângulo arrastado em cima do vídeo, cortado do
  arquivo na resolução original (`Ffmpeg.FiltroDeRecorte`): serve para separar duas pessoas do mesmo quadro. Com dois quadros, a caixinha do espaço vazio mostra "Juntar casal": os quadros vão por
  `POST /estudio/trecho/quadro` (a segunda pessoa) e `POST /estudio/casal?pessoa2=<id>` (a primeira, no corpo). O pedido
  é rascunho: a foto **não** vira a foto base; quando fica pronta, o Camarim a baixa e a põe naquele espaço (como o
  "+ imagem"), e o Animar faz o trecho.

**Corte de câmera no editor.** A caixinha do espaço vazio ganhou o botão "Corte": o último quadro do trecho de antes
vira a mesma cena vista de outra câmera e o trecho segue desse ângulo. `POST /estudio/trecho?modo=corte` cria a 1ª
etapa (`quadro_corte`, workflow `corte_quadro`, com o `<qma>` escolhido pela IA do `/corte`); quando ela termina, o
servidor põe na fila o trecho (`comando = trecho`, rascunho) que anima o ângulo novo. O item do trecho traz `de` = o id
da 1ª etapa, que é o que o projeto guardou; o Camarim troca um pelo outro e encaixa o trecho no espaço. Diferente dos
outros modos, nada do começo do trecho é descartado: o primeiro quadro já é o ângulo novo.

### Conta reserva (03/12/2026)

Uma segunda conta da Modal (plano Starter, US$ 30/mês de crédito, limite de gasto US$ 0 no painel) com a mesma
estrutura da principal: o app `solo-render-nuvem` (mesmo nome, outro workspace), o volume `solo-render-modelos`, o
volume `solo-render-saidas` e os Secrets `solo-render-nuvem` (com uma chave **diferente** da principal) e
`solo-render-hf`. Quando uma conta esgota o crédito, os pedidos vão para a outra sozinhos.

**No PC: um perfil por conta.** O perfil ativo continua sendo o da principal; tudo da reserva leva o perfil
explicitamente.

```
python -m modal token new --profile reserva --no-activate     (autoriza no navegador, com a conta NOVA)
python -m modal profile list                                  (o reserva aponta para outro workspace)
tools\solo_render\nuvem\publicar.py --perfil reserva --conferir   (só confere: LF, inventário, Secrets)
tools\solo_render\nuvem\publicar.py --perfil reserva              (deploy na reserva)
tools\solo_render\nuvem\sincronizar_modelos.py --perfil reserva --enviar      (os modelos do PC)
tools\solo_render\nuvem\sincronizar_modelos.py --perfil reserva --baixar-hf   (os "só na nuvem", do Hugging Face)
tools\solo_render\nuvem\sincronizar_modelos.py --perfil reserva               (tem que mostrar zero faltando)
python -m modal run tools\solo_render\nuvem\app.py::imagem_ok      (com MODAL_PROFILE=reserva: confere a imagem só em CPU)
tools\solo_render\nuvem\teste_real.py --onde nuvem --conta reserva --minimo   (um pedido sem modelo pelo endpoint)
```

(Tudo com o Python do `venv-nuvem`. Sem `--perfil`, vale o perfil ativo, como antes.)

- `publicar.py` recusa o deploy se o `constraints.txt` estiver em CRLF (a Modal refaria a imagem inteira, ~8 min) ou
  se faltar um dos Secrets na conta, e diz para qual workspace vai. Cada conta tem o próprio cache de imagem: o
  primeiro deploy numa conta nova sempre monta tudo do zero.
- `sincronizar_modelos.py --baixar-hf` chama o `baixar_do_hf` do app já publicado na conta, todos os arquivos de uma
  vez (`spawn`, um contêiner só de CPU para cada): custa o mesmo que um por vez e termina antes.
- `app.py::imagem_ok` (função `conferir_imagem`, sem GPU) mostra os avisos da montagem da imagem, a SageAttention e os
  providers do ONNX: confere uma conta nova sem acordar a GPU.
- A URL e a chave da reserva ficam em `%LOCALAPPDATA%\Solo\Render\nuvem_reserva.json`, fora do repositório (a da
  principal continua em `nuvem.json`). `teste_real.py --conta reserva` só lê esse arquivo.

**Montagem da reserva (03/12/2026, workspace `jefferson-jcs-santos`, endpoint em `nuvem_reserva.json`):**

| Passo | Tempo | Resultado |
|---|---|---|
| Secrets `solo-render-nuvem` (chave nova) e `solo-render-hf` (`HF_TOKEN` = `vazio`: os dois repositórios são públicos) | — | criados |
| Deploy (um só, a imagem montada do zero) | 650 s | `imagem_ok` sem GPU: nenhum aviso, SageAttention no commit `93128b9`, ONNX com CUDA, os 20 nós |
| Envio do PC (28 arquivos) | ~37 min, ~56 MB/s | 119,28 GiB |
| Hugging Face (6 "só na nuvem", em paralelo, só CPU) | ~4 min | 128,90 GiB, todos com o tamanho do inventário |
| `sincronizar_modelos.py --perfil reserva` | — | zero faltando: 34 arquivos, 248,2 GiB (266,5 GB) |
| Pedido mínimo pelo endpoint (`teste_real.py --minimo`) | 38,5 s (27,7 s de fila e arranque, 23 s do ComfyUI, 1 s de geração), `us-central` | PNG de volta; o contêiner da GPU foi parado à mão logo depois (`modal container stop -y`), sem os 120 s de espera |

Gasto pelo relatório da Modal logo depois (`modal billing summary --profile reserva`): US$ 0,22 medidos (app
publicado US$ 0,12, a conferência da imagem US$ 0,03, tráfego US$ 0,08 coberto pela franquia), US$ 0,14 tirados do
crédito, nada cobrado. A hora em curso ainda podia não estar fechada no relatório.

**Na VPS: as duas contas no agente da nuvem** (`tools/solo_render/contas_nuvem.py`).

| `.env` da VPS | Para quê |
|---|---|
| `SOLO_RENDER_NUVEM_URL`, `SOLO_RENDER_NUVEM_CHAVE` | a conta principal (como sempre) |
| `SOLO_RENDER_NUVEM_URL_2`, `SOLO_RENDER_NUVEM_CHAVE_2` | a conta reserva; sem as duas, tudo funciona exatamente como antes (sem livro nem teto) |
| `SOLO_RENDER_NUVEM_ORDEM` | opcional (padrão `principal,reserva`): a ordem em que as contas são usadas |
| `SOLO_RENDER_NUVEM_TETO_USD` | opcional (padrão `28`): gasto estimado por conta e por mês que a deixa esgotada |

- **Qual conta:** a primeira disponível da ORDEM. Os pedidos vão em sequência para a mesma conta, aproveitando a GPU
  que já está ligada; a outra só entra quando a primeira esgota.
- **A trava de crédito** (além do limite de gasto do painel): a cada pedido o agente soma o custo estimado na conta em
  que ele rodou, no livro `contas_nuvem.json` do volume `render-nuvem` (ao lado do `em_andamento.json`; sobrevive ao
  deploy). A conta: segundos de GPU (a geração; com a GPU fria, mais o arranque e a espera antes de
  desligar, que o app informa em `tempos.espera_s` (60 s; sem o campo, um deploy antigo, 120 s); com ela quente, o tempo parada desde o pedido anterior) × US$ 3,39/h, mais CPU e memória do contêiner (o
  que o app mediu no pedido; sem a medida, +50%), mais a fila (0,125 núcleo). Erro ou cancelamento: o pior caso, o
  tempo de parede inteiro com a GPU ligada. Os preços estão em `contas_nuvem.py`.
- **Ao chegar no teto**, a conta fica "esgotada" até o dia 1º do mês seguinte (UTC) e os pedidos novos vão para a
  próxima. O mês do livro vira sozinho: nada a zerar à mão.
- **Se a Modal recusar por falta de crédito antes do teto** (o texto da recusa fala em spend limit, billing, credit,
  quota... ou HTTP 402), a conta fica esgotada na hora e o MESMO pedido vai para a próxima conta, uma vez só. Vale
  tanto para a recusa ao enviar quanto para a tarefa que morre na fila por crédito; nesse caso a anotação de retomada
  passa a apontar para a tarefa nova. Uma recusa que não é de crédito (GPU indisponível, por exemplo) não troca de
  conta: o pedido falha como antes.
- **As duas esgotadas:** o comportamento de sempre, erro definitivo e a oferta `/render local N`. O agente nem chama a
  Modal.
- **Um pedido nunca roda nas duas.** O id da tarefa leva a conta na frente (`reserva:abc123`): a retomada depois de um
  deploy espera a tarefa na conta em que ela está, mesmo que a ordem ou o livro tenham mudado. Sem resposta da conta
  no meio da espera, o pedido falha; ele não é mandado de novo para a outra. Anotação de antes desta mudança (id sem
  conta) = principal.
- **A corrente pode mudar de conta.** O latente de cada trecho já passa pelo Solo Bot (ver "Latente na corrente que
  mistura PC e nuvem") e viaja junto com o pedido: o trecho seguinte continua do latente em qualquer uma das contas.
- **`/nuvem`** (só o admin): cada conta, o gasto estimado do mês, o teto, quantos pedidos e se está disponível ou
  esgotada (e até quando). O agente manda esse resumo ao Solo Bot ao subir e a cada pedido
  (`POST /api/render/nuvem/contas`, com o `RENDER_TOKEN`); o Solo Bot guarda a última foto em
  `RENDER_DIR/nuvem_contas.json`. Se o mês virou depois do último resumo, o `/nuvem` já mostra as contas zeradas.
  Mostra também a escolha manual (ver "Aba Admin"); `/nuvem auto`, `/nuvem principal` e `/nuvem reserva` trocam.
- O `--teste` do agente confere as duas contas.

**A fila da Modal não fica mais acordada sem pedido.** O agente da VPS chamava `/saude` a cada volta do laço (10 s
com a fila vazia) e isso mantinha o contêiner `web` ligado o dia inteiro: no relatório de uso da principal, toda hora
sem pedido custou US$ 0,0069 (0,125 núcleo de CPU e a memória), ~US$ 0,17/dia, ~US$ 5/mês por conta. Agora o agente
da nuvem só fala com a Modal quando há pedido (ou uma retomada); se a nuvem não responde, o pedido volta à fila sem
contar tentativa (`/devolver`). No PC nada muda.

**Propostas de economia (03/12/2026).** A 1 foi aplicada no mesmo dia (ok do Arquiteto); as outras esperam. Valores
antes dela, nas duas contas: nenhum `min_containers` nem `buffer_containers` (0, o padrão), `Executor` com
`scaledown_window` de 120 s, `web` com
300 s (só CPU, 0,125 núcleo e a memória padrão), `baixar_do_hf` e `conferir_imagem` com o padrão da Modal (60 s).

1. **Aplicada: `scaledown_window` do Executor de 120 s para 60 s** (`ESPERA_FECHAR_S` no `app.py`; publicada na
   reserva em 03/12/2026, a principal muda no próximo deploy dela). Cada sessão de GPU termina com essa espera: 120 s custam
   ~US$ 0,115 (GPU + memória parada). O arranque frio custa a mais 45 s (`video_ref`), 65 s (`danca`), 96 s
   (`danca_nuvem`) ou 48 s (`danca2`) de GPU, US$ 0,04 a 0,09, e ~25 a 35 s de espera. Com 60 s: economiza ~US$ 0,057
   em todo pedido isolado (o uso pelo Camarim, em que se vê o vídeo antes de pedir o próximo, quase sempre passa de
   120 s entre um e outro); pedidos em fila (menos de 60 s entre eles) seguem com a GPU quente; só a faixa de 60 a
   120 s troca a espera por um arranque, que custa mais ou menos o mesmo. Com ~100 pedidos isolados no mês: ~US$ 5,70.
2. **Melhor, depois:** a GPU desliga logo depois do pedido quando a fila da nuvem está vazia
   (`modal.experimental.stop_fetching_inputs()` no executor, pedido pelo agente quando o Solo Bot diz que não há outro
   pedido de nuvem esperando) e fica ligada quando há. Economiza os ~US$ 0,115 inteiros por pedido isolado sem perder
   o agrupamento.
3. **`web`:** já é só CPU e o menor contêiner da Modal; com o agente consertado ele só fica ligado enquanto há pedido.
   Baixar de 300 s para 60 s economizaria ~US$ 0,0005 por pedido: não vale mexer.
4. **Modelos guardados entre pedidos do mesmo contêiner.** Hoje o `rodador` manda `POST /free` (descarrega modelos e o
   cache) ao fim de **todo** pedido; por isso a variante estúdio quente (91,6 a 100,7 s) quase não ganha da fria
   (97,8 s): relê os ~92 GiB do volume a cada trecho. Proposta: o `rodador` guarda a "assinatura" dos modelos do
   pedido (os nós de carregar e os arquivos) e só manda o `/free` **antes** de um pedido que usa outros modelos; com
   os mesmos, o `--cache-classic` reaproveita as saídas dos nós de carregar e o ComfyUI mantém os pesos na GPU. O
   resultado não muda (mesmos pesos, mesma seed). Estimativa: a amostragem em 736x1280 leva ~35 a 45 s (o int8 em
   512x896 quente leva 26 s com leitura do cache do disco), então o trecho quente cai de ~100 s para ~40 a 50 s:
   ~US$ 0,05 a 0,06 a menos por trecho (de ~US$ 0,10 para ~US$ 0,045). A corrente de 4 trechos medida (US$ 0,37)
   ficaria em ~US$ 0,21. Só vale quando os pedidos chegam com a GPU ainda ligada, por isso combina com o item 2. Custo
   extra: o que ficar na memória do contêiner na espera final (~25 GiB do codificador de texto fora da GPU por 60 a
   120 s: menos de US$ 0,01). Risco a conferir no teste: um pedido de outro workflow logo depois de uma variante de
   94,5 GB de pico (o `/free` antes dele cobre).

### Aba Admin do Camarim (03/12/2026)

O Camarim vai ser vendido: custos, créditos e contas da Modal e o estado dos servidores são **só do dono**. Nenhum
cliente vê isso, nem pela tela nem chamando a API.

**Quem é admin (no servidor).** O campo `contas.admin`, o mesmo do `/nuvem` e do Solo Render no chat. Ele liga no
cadastro e no login quando o e-mail ou o usuário está em `ADMIN_EMAILS` no `.env` do servidor (`seguranca.eh_admin`);
nada disso mora no app desktop. As rotas novas ficam em `/api/bella/admin/*` (`routers/bella_admin.py`) e passam pela
mesma dependência do Estúdio (`admin_do_app`): acha a **conta** dona da `X-Bella-Chave` e responde 403 se ela não for
admin. Uma chave válida de outra conta recebe 403. Quando vier o login por usuário, troca-se só essa dependência.

| Rota | O quê |
|---|---|
| `GET /api/bella/admin/nuvem` | o painel: contas, escolha, servidores, fila, histórico e os erros recentes da nuvem com o texto inteiro |
| `POST /api/bella/admin/nuvem/escolha` `{escolha: auto\|principal\|reserva}` | a conta dos próximos pedidos de nuvem |
| `POST /api/bella/admin/nuvem/disponivel` `{conta, confirmar: true}` | marcar uma conta esgotada como disponível |
| `POST /api/bella/admin/nuvem/teto` `{conta, teto_usd, confirmar: true}` | o teto do mês daquela conta, sem mexer no .env |

Sem `confirmar: true` os dois últimos respondem 409 (a tela pede a confirmação antes).

**O que saiu de fora da aba Admin** (para todos, inclusive o dono):

- `GET /estudio/acoes` não traz mais o `custo` da nuvem, e o modal do Dançar mostra só o tempo previsto (antes, "cerca
  de US$ 0,20 (com a espera da GPU)").
- O seletor PC/Nuvem dizia "GPU da nuvem: mais rápida, gasta crédito da Modal." (dica do Estúdio) e "A GPU da nuvem
  (Modal): mais rápida, gasta crédito" (dica dos cinco seletores); agora "GPU da nuvem: mais rápida".
- `POST /estudio/destino` devolvia o texto do `/destino` do chat ("rodam na GPU da Modal... gasta crédito da Modal");
  agora um texto próprio, sem provedor nem crédito.
- O erro dos pedidos da nuvem no Estúdio (`erros`, `fila`, resultados) passa por `fila_render.erro_para_cliente`: se
  fala do provedor, de crédito, de conta (principal/reserva) ou de valores, vira "a nuvem não conseguiu gerar este
  pedido agora". O mesmo no aviso do chat para quem não é admin.
- `GET /estudio/estado` ganhou só `admin: true|false` (a aba aparece com `true`); nenhum valor de custo ou de conta.
  O Estúdio continua só da conta administradora (403 para as outras), como antes.
- A marca ☁️ de "rodou na nuvem" continua para todos.

**A aba** (`desktop/bella/ui/admin.js`, `admin.css`; a ponte em `Estudio.cs`, ações `admin_*`):

- **Contas da nuvem:** para cada conta, o gasto estimado do mês, o teto, quantos pedidos, disponível ou esgotada (e até
  quando, e por quê), o último uso e qual recebe os pedidos agora. Botões: **Marcar como disponível** (só na esgotada,
  com confirmação), **Ajustar teto** (com confirmação) e **Painel de uso ↗**, que abre no navegador o painel daquela
  conta na Modal (só o link, `https://modal.com/settings/<workspace>/usage`, tirado do endereço do endpoint; a ponte só
  abre https no `modal.com`).
- **Escolha manual:** Automático (padrão) / Principal / Reserva. Fica no servidor (`RENDER_DIR/nuvem_admin.json`) e o
  agente da nuvem lê antes de cada pedido novo (`GET /api/render/nuvem/config`) e, parado, a cada minuto. Um pedido em
  andamento nunca muda de conta. Forçar uma conta esgotada: a tela avisa e os pedidos seguem a ordem automática.
- **Marcar como disponível:** o agente tira a marca de esgotada e o teto volta a contar a partir do gasto daquele
  momento (`base_usd` no livro); cada clique vale uma vez. O cálculo de custo e a trava não mudaram.
- **Servidores:** agente do PC (online pelo último contato, o que está gerando e se o ComfyUI local respondeu), agente
  da nuvem (online e o que está gerando) e a fila por destino. Vem do que o servidor já sabe: o último `/proximo`,
  `/progresso` ou `/nuvem/*` de cada agente (online = contato nos últimos 150 s) e os pedidos `rodando` no banco. O
  agente do PC com o ComfyUI fechado manda `POST /api/render/sinal {comfy: false}`. Nada acorda GPU. O último contato
  fica na memória do servidor: logo depois de um reinício dele, os agentes aparecem offline até o próximo contato
  (10 s).
- **Histórico:** as últimas trocas de conta, com data, motivo (teto, recusa por crédito, escolha manual, marcada como
  disponível, teto ajustado) e quem fez. As automáticas o servidor vê no resumo que o agente manda (a conta da vez mudou
  porque a anterior esgotou).
- A tela consulta a cada 20 s só com a aba à vista. Modo demonstração: `index.html?demo=admin`.

### Fotos de cena (pose_casal) (03/12/2026; falta o teste das posições)

O workflow `pose_casal` gera, a partir de uma foto do casal, uma foto nova com as mesmas duas pessoas adultas, no
mesmo lugar e na mesma luz, em outra posição: é a "foto de cena" que o Story vai usar na troca de posição entre cenas.
Base no `casal` (Qwen-Image 2.1 Edit), com três imagens (o casal, o rosto dela e, opcional, o rosto dele), dois encaixes
de LoRA entre o modelo e o sampler (nó 2 = Unlocked, nó 3 = o LoRA da posição), `er_sde`/`beta` e a saída no tamanho da
foto de entrada. É etapa interna (`"interno": true` no
manifesto: não vira botão no Camarim) e ainda não está ligado ao `fila_render`.

- **Referência opcional que sai do grafo:** um campo com `se_faltar` no manifesto não é mais preenchido com a foto base
  quando falta; a entrada e os nós dela são retirados (`Workflow._tirar`). No Qwen, a mesma foto em duas entradas
  duplica a pessoa.
- **O que existe:** workflow e manifesto, `comparar.py` (roda as configurações do plano de teste com a mesma seed, mede
  tempo e VRAM e monta uma prancha cumulativa por posição: rodadas novas entram na mesma prancha) e `conferir.py`
  (protótipo da conferência pelo DeepSeek). No PC, cada foto leva de 1,5 a 6 minutos (96 s em CFG 1; 180 a 345 s nas demais) e ~15,3 GB de VRAM.
- **Teste de troca de pose (04/12/2026):** com um casal fictício gerado na tarefa e três poses não sexuais, a pose
  mudou nas 18 imagens, com os dois rostos, a roupa e o quarto mantidos, com ou sem LoRA (2,5 a 3,3 min por foto). O
  nó 3 ficou com o LoRA (a) a 0,9, CFG 4, 30 passos. O Omni (c) saiu do padrão: troca a roupa e deixa a mulher com
  aparência mais nova. A foto de rosto tem de ser só o rosto (acessório vaza para a saída). Detalhes no INFO.
- **O que falta:** rodar o comparativo das posições e confirmar os valores. O LoRA (b) ficou fora do teste (só no
  RunningHub, prompt em chinês).
- **Licença:** o Qwen-Image 2.1 é só para pesquisa, sem uso comercial. Isso vale para todos os workflows que o usam
  (`modelo`, `edicao`, `cena`, `adicionar`, `casal`, `corte_quadro`). As alternativas com licença comercial estão
  levantadas no INFO.

Tudo em `tools/solo_render/workflows/pose_casal/INFO.md`.

### Quando o crédito acaba (ou a Modal falha)

O limite de gasto de cada conta é US$ 0: acabou o crédito, a Modal para de aceitar carga. O pedido **não se perde**:

- **Com a conta reserva configurada**, o pedido vai para a outra conta sozinho (ver "Conta reserva"); o agente também
  deixa uma conta de lado quando o gasto estimado dela chega no teto, antes de a Modal recusar. `/nuvem` e a aba Admin
  do Camarim mostram qual está disponível. Pôs crédito numa conta esgotada? **Marcar como disponível** na aba Admin
  (ou suba o teto dela ali, sem mexer no .env).
- **Sem conta disponível** (ou sem a reserva): o endpoint devolve erro, ou a tarefa morre; o agente da VPS marca o
  pedido com `definitivo: true` (uma tentativa só, porque cada tentativa custaria crédito) e o texto do erro vai para o
  chat com a oferta: `/render local N`.
- O cliente não vê o motivo: no Camarim (e no chat de quem não é admin) o erro sai como "a nuvem não conseguiu gerar
  este pedido agora", sem provedor, crédito nem conta. O texto inteiro fica na aba Admin (erros recentes da nuvem).
- `/render local N` devolve o pedido à fila do PC, com tudo o que ele tinha (prompt, base, referências).
- `/destino local` faz os próximos pedidos irem para o PC até o crédito voltar (dia 1º) ou até você aumentar o
  limite de gasto no painel da Modal.

## Progresso real dos pedidos (03/12/2026)

Antes, a barra era só tempo decorrido sobre o `tempo_estimado_s` do manifesto, travada em 95%: um pedido que demorava
mais que o previsto parecia parado. Agora o andamento vem do que o ComfyUI já informa pelo websocket (`/ws`): `executing`
(o nó em execução) e `progress` (o passo do amostrador, `value`/`max`). É só leitura: nada roda a mais na GPU.

**Pedaços.** Um workflow com laço (a danca2 gera a dança em blocos de 81 quadros, com 1 de sobreposição) roda o
amostrador várias vezes; cada volta é um "pedaço". O total sai da conta que o próprio workflow faz: os quadros do vídeo
de referência (cortado na duração pedida), no bloco `"progresso": {"quadros_por_pedaco": 81, "sobreposicao": 1}` do
manifesto. 5 s a 30 fps = 2 pedaços; 30 s = 12. Workflow sem laço (os trechos de vídeo) é um pedaço só: os amostradores
em fila (ruído alto e baixo) viram passos seguidos. A porcentagem é pedaço + passo, com peso pequeno para as etapas
fixas (5% para carregar modelos, 10% para decodificar, emendar e enviar).

**Caminho.**

| Onde | O que faz |
|---|---|
| `tools/solo_render/progresso_comfy.py` | só biblioteca padrão: cliente mínimo de websocket (`Ouvinte`), contagem de pedaço e passo (`Acompanhamento`) e a conta do que falta pela velocidade real (`completar`). Usado pelo agente do PC, pelo da VPS e dentro do contêiner da Modal |
| `comfy_cliente.Comfy.esperar` | PC: escuta o `/ws` enquanto consulta o `/history`; deixa o resumo em `ultimo_progresso`. Sem websocket, o pedido segue igual |
| `nuvem/rodador.py` + `nuvem/app.py` | nuvem: o executor escuta o ComfyUI do contêiner e grava só o último valor no `modal.Dict` (chave `p:{tarefa}`), a cada 3 s quando muda e a cada 30 s parado |
| `nuvem/fila_api.py` | o `GET /tarefas/{id}` que o agente já faz a cada 5 s devolve também `progresso`: nenhuma chamada nova, e a GPU não é acordada (a consulta roda no contêiner web) |
| `agente.py` | manda ao Solo Bot quando o passo muda (a cada 5 s no máximo, `aviso_progresso_real_s`); sem progresso real, a estimativa por tempo a cada minuto, como antes. Depois da geração avisa as etapas `emendando` e `enviando` |
| `POST /api/render/{id}/progresso` | campos opcionais `etapa`, `pedaco`, `pedacos`, `passo`, `passos`, `decorrido_s`, `restante_s`, `sem_sinal_s`. Guarda só o último valor (`render_pedidos.progresso_info`, `sinal_em`, `iniciado_em`) |
| `backend/nucleo/progresso_render.py` | o texto único do andamento, usado pelo Camarim (`andamento` em cada item da fila) e pelo `/render` do bot |

**O que aparece.** `Pedaço 5 de 8 · passo 4/6 · faltam ~6 min`. O tempo que falta vem da velocidade real do pedido e
desconta o tempo desde o último aviso. Mais de 3 min sem notícia com o pedido rodando: `Sem notícias da GPU há X min`
(`alerta: "silencio"`); mais de 15 min: `… · você pode cancelar ou refazer` (`alerta: "parado"`). Pedido antigo ou agente
sem progresso real: estimativa por tempo que não para em 95% — passou do previsto, `Demorando mais que o previsto · ainda
rodando · há N min`, e a barra segue andando cada vez mais devagar. O bot não manda mensagem por pedaço: o texto aparece
no `/render`. Nada disso cita conta da nuvem, GPU usada ou custo (isso é só da aba Admin).

**Estimativa sem progresso real.** A média da conta para o mesmo comando e duração; sem histórico, o manifesto:
`tempo_fixo_s` + `tempo_por_segundo_video_s` × duração (campos opcionais, para workflows cujo tempo cresce com o
vídeo: danca2 = 90, danca_nuvem = 18, upscale_nuvem = 110 + 20) ou, sem eles, `tempo_estimado_s`. Na Versão HD a
duração é a do vídeo inteiro, e a previsão do manifesto vale antes da média (cada vídeo tem um tamanho).

**Fases em lotes (04/12/2026).** O progresso do websocket só conta o passo do amostrador. Um nó que faz tudo sozinho
(o SeedVR2 da Versão HD) manda uma barra só, e os decodificadores comuns não mandam nenhuma: a barra chegava perto do
fim e parava na decodificação (na HD de 03/12, 85 lotes de ~15 s sem notícia). Agora:

- o `Ouvinte` assina as linhas do terminal do ComfyUI (`PATCH /internal/logs/subscribe`; chegam pelo mesmo websocket,
  mensagem `logs`) e o `Acompanhamento` reconhece `Encoding batch N/M`, `Upscaling batch N/M`, `Decoding batch N/M` e
  o início da montagem (`progresso_comfy.fase_da_linha`). Um ComfyUI sem essa rota segue como antes;
- o nó que decodifica (`VAEDecode`, `VAEDecodeTiled`, `WanVideoDecode`...) e o que monta o vídeo (`VHS_VideoCombine`,
  `CreateVideo`, `SaveVideo`) são reconhecidos pela classe: depois do último passo o pedido mostra `Decodificando`
  (com o ladrilho, se o nó tiver barra) e `Montando o vídeo`. Num laço (danca2), entre um pedaço e outro aparece
  `Pedaço 3 de 6 · decodificando`, e a barra continua na parte da geração;
- com `"progresso": {"fases": {"preparando": 1, "codificando": 23, ...}}` no manifesto (os pesos medidos; vale a
  proporção), a barra soma as fases prontas e a parte feita da atual, até 95%; o resto é buscar e enviar. O que falta
  sai da velocidade real desde a primeira fase. Sem o bloco, valem pesos padrão (`FASES_PADRAO`);
- o resumo e o `POST /api/render/{id}/progresso` ganharam `lote` e `lotes`; as etapas novas são `codificando`
  ("Lendo o vídeo"), `ampliando`, `decodificando`, `montando` e `reenviando` ("Enviando de novo").

Vale para o PC e para a nuvem (o mesmo `progresso_comfy.py`). Na nuvem precisa do deploy do app da Modal.

### Reenvio sem refazer (04/12/2026)

Quando o ComfyUI terminou e só a entrega ao Solo Bot falha (tempo esgotado, 502, conexão caída), **nada é gerado de
novo**. Em `agente.py`:

- o resultado é guardado em `resultados/<dia>/render_<id>.*` antes do envio e anotado em
  `envio_pendente/<id>.json` (ao lado da pasta de resultados);
- o envio é repetido até 5 vezes, com espera crescente (`envio_esperas_s`: 30 s, 1, 2, 4 e 8 min) e tempo-limite
  proporcional ao arquivo (`envio_s_por_mb`, mínimo de 60 s). Durante a espera o agente dá notícia a cada 30 s
  (etapa `reenviando`), para a reserva do pedido não vencer. 409, 422, 401, 403, 404 e 413 não são repetidos;
- esgotadas as tentativas, o pedido vira **falha de envio**: `POST /falhar` com `definitivo` (não volta para a fila),
  erro "falha de envio: ... O arquivo está guardado (render_N.mp4)", e tudo fica no `render.log`. O arquivo e a
  anotação continuam em disco;
- quando o pedido volta (o dono pede para refazer, a reserva venceu com o Solo Bot fora, ou o agente reiniciou no
  meio da entrega), o agente acha a anotação e **só envia**: o ComfyUI não é chamado. Entregue, a anotação some. Ela
  não vale se o arquivo sumiu ou se o pedido virou outro workflow;
- **nuvem:** a tarefa pronta fica no volume `solo-render-saidas` até o Solo Bot receber. Se as tentativas não passam,
  a anotação de retomada fica e a entrega recomeça da saída guardada (até `envio_rodadas_nuvem` = 3 rodadas), sem
  rodar o workflow de novo; depois disso, falha de envio, com a cópia em `resultados` na VPS.

O `envio_tentativas` dos `config.json` antigos não é mais lido.

**Deploy.** O progresso na nuvem precisa de UM deploy do app da Modal (o `rodador.py` novo e o `progresso_comfy.py` vão
montados na imagem; não há rebuild). Sem esse deploy tudo funciona como antes: o `GET` não traz `progresso` e o agente
da VPS cai na estimativa por tempo.

## Riscos e cuidados

- **Idioma do prompt:** o workflow "modelo" (Qwen) aceita português. Um workflow futuro baseado em SDXL/Flux precisa
  de inglês: o manifesto ganha `"idioma": "en"` e só então o backend chama `comfy.versao()` antes de enfileirar.
- **Segurança de conteúdo:** o filtro de `comfy._motivo` (termos de menor de idade) é aplicado de novo antes de
  enfileirar; prompt barrado não vira pedido.
- **Workflow alterado no ComfyUI:** o manifesto aponta IDs de nó; ID que sumiu → erro claro e pedido de nova exportação.
- **PC desligado por dias:** pedidos com mais de 7 dias viram `cancelado` (configurável).
- **Token:** `RENDER_TOKEN` só no `.env` da VPS e no `config.json` local do agente; nenhum dos dois entra no git.
- **Concorrência com uso manual do ComfyUI:** a fila do próprio ComfyUI organiza; o agente só espera mais.

## Regras do projeto

- Cada mudança vira um commit no Solo Bot (`python -m pytest -q tests` antes; `git add` nomeado; nunca `.env`).
- Mudou contrato com o Solo Prompts (fase 3)? Anotar em `integracao/LEIA-ME.md` e no `INTEGRACAO_SOLO_BOT.md` de lá.

---

## Sua parte (Jefferson)

### Antes de o agente começar (Fase 0)

1. **Exportar o workflow em formato API**
   - No ComfyUI: ⚙️ Configurações → ativar **Dev mode** (modo desenvolvedor).
   - Abra o workflow que cria a modelo do zero e confirme que ele gera uma imagem boa com um prompt de teste.
   - Menu **Workflow → Export (API)** → salve como `workflow_api.json`.
   - Salve também o arquivo normal (**Save** / **Export**) como `workflow.json`.
   - Coloque os dois em `C:\JEFFERSON\PROJETOS\SOLO BOT\tools\solo_render\workflows\modelo\` (crie as pastas).

2. **Me diga sobre o workflow** (pode ser uma linha cada):
   - qual nó recebe o prompt positivo e qual o negativo (título ou número do nó);
   - se usa LoRA (e se a força muda de uma modelo para outra);
   - tamanho/proporção da imagem que você quer (ex.: 832×1216 retrato);
   - quanto tempo leva uma geração no Uzumaki;
   - quais custom nodes ele usa (o agente confere se estão instalados).

3. **ComfyUI no PC**
   - Caminho da instalação e como você abre (portable `.bat`, Desktop app ou `python main.py`).
   - Confirme a porta (padrão `8188`).

4. **Criar o token do render** (não cole no chat):
   ```powershell
   python -c "import secrets; print(secrets.token_urlsafe(32))"
   ```
   Guarde o valor. Ele vai em dois lugares na hora do deploy: `RENDER_TOKEN=` no `.env` do Solo Bot na VPS e no
   `config.json` do agente no PC.

5. **Conferir o Solo Prompts ligado** — já está, porque os prompts da Bella já aparecem lá. Só confirme que os do
   `/promptmodelo` aparecem.

### Decisões (fechadas em 29/11/2026)

- **2. Aviso no chat:** sim — a foto chega no chat de onde veio o pedido quando ficar pronta.
- **3. Fotos por prompt:** 1 (padrão; sem resposta, fica a sugestão). `quantidade` no manifesto permite subir depois.
- **4. Quem usa:** só o Arquiteto no começo (padrão; sem resposta, fica a sugestão).
- **5. Pedidos antigos:** descartar com mais de 7 dias, para não acumular.

### Decisões que preciso de você (histórico)

| # | Pergunta | Minha sugestão |
|---|---|---|
| 1 | ~~Versão ComfyUI obrigatória?~~ Resolvida: o Qwen entende português, o render usa o prompt como foi salvo | — |
| 2 | A foto também chega no chat (WhatsApp/Telegram/Bella.exe) quando ficar pronta? | Sim, com uma linha curta e a foto |
| 3 | Quantas fotos por prompt? | 1 no começo; depois opção de 2–4 seeds |
| 4 | Só para você ou para outros usuários também? | Só Arquiteto até a fila provar estável |
| 5 | Prazo para descartar pedido com o PC desligado | 7 dias |

### Depois que o agente implementar (deploy e teste)

1. `git push` do Solo Bot (como sempre, o push é seu).
2. Na VPS: acrescente `RENDER_TOKEN=...` no `.env` do Solo Bot e confira que a variável está no `environment:` do
   `docker-compose.yml`; depois `docker compose up -d --build`.
3. No PC: copie `config.exemplo.json` para `config.json`, preencha o token, rode `INICIAR_RENDER.bat` uma vez e veja
   "conectado ao Solo Bot · ComfyUI ok" no log.
4. No chat: `/autorender ligar` e depois `/promptmodelo ruiva, biquíni`.
5. Confira: prompt no Solo Prompts → card com "sem foto" → em alguns minutos a foto aparece como capa → `/render` mostra `pronto`.
6. Teste de resiliência: feche o ComfyUI, mande outro `/promptmodelo`, abra o ComfyUI de novo — o pedido deve sair sozinho.
7. Deixe o agente no Agendador de Tarefas para subir com o Windows.
