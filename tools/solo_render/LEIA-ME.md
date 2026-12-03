# Solo Render — agente do PC

Busca no Solo Bot os pedidos de foto (hoje: `/promptmodelo` com `/autorender` ligado), roda o workflow no ComfyUI
deste PC e devolve a foto. O Solo Bot põe a foto como capa do prompt no Solo Prompts e avisa no chat.
Plano e contrato completos: [RENDER.md](../../RENDER.md).

Só conexões de **saída**: para `https://solobot.duckdns.org/api/render/*` e para o ComfyUI em `127.0.0.1:8188`.

## Primeira vez

1. Copie `config.exemplo.json` para `config.json` (fica só no PC, não vai ao git) e cole em `render_token`
   o mesmo valor do `RENDER_TOKEN` do `.env` do Solo Bot na VPS.
2. Teste: `INICIAR_RENDER.bat --teste`. Precisa sair:
   ```
   ✔ Solo Bot ok (https://solobot.duckdns.org) · pendentes: 0
   ✔ ComfyUI ok (http://127.0.0.1:8188) · VRAM livre: ... GB
   ✔ workflow modelo
   ```
3. Rode `INICIAR_RENDER.bat` e deixe a janela aberta (ou use o Agendador de Tarefas, abaixo).

## Subir com o Windows

Agendador de Tarefas → **Criar Tarefa**:
- Geral: nome `Solo Render`, "Executar somente quando o usuário estiver conectado".
- Disparadores: **Ao fazer logon**.
- Ações: Iniciar um programa → `C:\JEFFERSON\PROJETOS\SOLO BOT\tools\solo_render\INICIAR_RENDER.bat`.
- Condições: desmarque "Iniciar a tarefa somente se o computador estiver ligado à rede elétrica".

Com `comfy_iniciar` preenchido no `config.json`, o agente abre o ComfyUI sozinho (uma vez) se ele estiver fechado.

## Onde ficam as coisas

| O quê | Onde |
|---|---|
| Log | `%LOCALAPPDATA%\Solo\Render\render.log` |
| Cópia de cada foto + `.json` (prompt, seed, tempo) | `%LOCALAPPDATA%\Solo\Render\resultados\AAAA-MM-DD\` |
| Workflows | `workflows\<nome>\` com `workflow_api.json` e `manifesto.json` |

## Como ele se comporta

- ComfyUI fechado: espera 30 s e tenta de novo; não pega pedido sem ComfyUI.
- Fila vazia: pergunta de novo a cada 10 s.
- Durante a geração, dá notícia a cada minuto (o pedido não volta para a fila). Pedido cancelado com `/render cancelar`
  no meio interrompe o ComfyUI.
- Erro do ComfyUI (nó ausente, falta de VRAM, tempo esgotado em 15 min): avisa o Solo Bot, que tenta de novo até 3 vezes
  e depois manda o aviso no chat.
- Solo Prompts fora do ar na hora da entrega: tenta 5 vezes, com 30 s entre elas; a cópia fica no PC de qualquer jeito.

## /estender

Pedidos `estender` usam o workflow `video_mystic`: o agente baixa o vídeo base, tira o último quadro, usa como foto
de entrada e emenda o vídeo base com o clipe novo (`video_util.py`, com o PyAV que o ComfyUI já instala). Rodando com
outro Python sem o pacote `av`, o pedido falha com aviso no chat.

## Workflow novo (contrato do manifesto)

Cada workflow é uma pasta `workflows\<nome>\` com dois arquivos:

- `workflow_api.json` — exportado com **Workflow → Export (API)**, com os textos de exemplo trocados por
  `__POSITIVO__` / `__NEGATIVO__` e a imagem do Load Image por `__IMAGEM__` (nada de foto pessoal no git).
- `manifesto.json` — diz ao agente onde pôr cada valor:

```json
{
  "id": "video_mystic",
  "nome": "Anima a foto base (MiniMax + Mystic)",
  "tempo_estimado_s": 300,
  "limite_s": 1800,
  "campos": [
    { "id": "imagem",   "tipo": "imagem",  "no": "1",  "entrada": "image",  "obrigatorio": true },
    { "id": "positivo", "tipo": "texto",   "no": "2",  "entrada": "text",   "obrigatorio": true },
    { "id": "duracao",  "tipo": "duracao", "no": "4",  "entrada": "length", "padrao": 6, "fps": 24, "mais": 1, "min": 2, "max": 15 },
    { "id": "seed",     "tipo": "seed",    "no": "4",  "entrada": "seed",   "padrao": "aleatoria" }
  ],
  "saida": { "no": "9", "tipo": "video" }
}
```

| `id` do campo | O que o agente põe |
|---|---|
| `positivo` | o texto do pedido (já em inglês) |
| `negativo` | o negative prompt do pedido, ou o `padrao` do manifesto |
| `imagem` | a foto base: o agente baixa do Solo Bot, sobe para o ComfyUI e grava o nome no nó Load Image |
| `duracao` | segundos do `/animafoto`; com `fps`, vira quadros: `round(segundos × fps) + mais` |
| `seed` | sorteada a cada geração (`"padrao": "aleatoria"`) |

| `tipo` | Regras |
|---|---|
| `texto` | vai como está |
| `seed` | inteiro; `aleatoria` sorteia |
| `numero` | aceita `min` e `max` |
| `imagem` | o workflow passa a exigir foto base |
| `duracao` | aceita `fps`, `mais`, `min`, `max` |

**Saída:** `"tipo": "imagem"` lê `images` do nó (convertida para JPEG até `envio.lado_maior`); `"tipo": "video"` procura
o primeiro `.mp4` em `gifs`, `videos` ou `images` do nó (Video Combine / Save Video) e envia sem converter. Acima de
48 MB o agente recomprime com o ffmpeg (do PATH ou do `imageio-ffmpeg` do ComfyUI). `"reserva"` é um segundo nó de saída.
`limite_s` troca os 15 minutos padrão de tempo máximo por geração.

Depois ligue o comando ao workflow no servidor: `/promptmodelo` → `WORKFLOWS`, `/fotoedit` e `/animafoto` → `EDICOES`
em `backend/nucleo/fila_render.py`. `INICIAR_RENDER.bat --teste` confere se o manifesto aponta para nós que existem.

## Referências extras (30/11/2026)

Campos de imagem além de `imagem` (`ref1`, `ref2`...) com `"obrigatorio": false`. O pedido traz `"refs": n`; o agente
baixa as `n` primeiras em `GET /api/render/{id}/ref/{n}` e sobe para o ComfyUI como `ref<n>_<id>.<ext>`. Campo sem
referência recebe a mesma foto base. Ex.: workflow `cena` (ref1/ref2 = rosto) e `adicionar` (ref1 = a pessoa nova).

Um campo de tipo `video_entrada` (workflow `danca`) também é uma referência do pedido, em `.mp4`: o agente sobe o vídeo
para o ComfyUI e grava o nome no nó `VHS_LoadVideo`. Sem o vídeo, o pedido falha com aviso. `"acertar_cor": false` no
manifesto diz que o vídeo não começa na foto base (o agente não acerta a cor por ela).

## Executor: PC ou nuvem (02/12/2026)

O agente tem um executor plugável (`"executor"` no `config.json` ou `SOLO_RENDER_EXECUTOR`):

| Executor | Onde roda | Que pedidos pega |
|---|---|---|
| `comfy_local` (padrão) | o ComfyUI deste PC | destino `local` |
| `modal` | a GPU da Modal (`nuvem/app.py`), pelo endpoint em `nuvem_url` com a chave `nuvem_chave` | destino `nuvem` |

O agente com o executor `modal` roda na VPS (serviço `solo-render-nuvem` do `docker-compose.yml`, `Dockerfile.nuvem`),
configurado só por variáveis de ambiente. Uma falha na nuvem não volta para a fila: o pedido fica em erro e o chat
oferece `/render local N`. Tudo o mais (manifesto, emenda, âncora de cor, último quadro) é o mesmo código.

Um workflow com `"so_nuvem": true` no manifesto (hoje, o `danca2`, do Wan Animate 2) só roda na nuvem: o Solo Bot manda
os pedidos dele sempre para lá, o agente do PC nunca os recebe e os modelos ficam só no volume da Modal (declarados em
`nuvem/modelos_extras.json`, bloco `so_nuvem`; o `sincronizar_modelos.py` não os envia do PC).

Para a continuação em latente funcionar entre PC e nuvem, ponha `"pasta_saida_comfy"` (a pasta `output` do ComfyUI) no
`config.json` do PC: o agente manda o latente de cada trecho ao Solo Bot e busca o do trecho anterior quando ele foi
feito na nuvem. `"latente_enviar": false` desliga o envio.

A pasta `nuvem/` tem o que publica e mantém a nuvem; rode com o Python de `%LOCALAPPDATA%\Solo\Render\venv-nuvem`:

| Arquivo | Para quê |
|---|---|
| `inventariar.py` | lista modelos, nós e pacotes que os workflows usam (`inventario.json`, `constraints.txt`) |
| `sincronizar_modelos.py` | envia ao volume da Modal só o que falta (`--enviar`) |
| `app.py` | a imagem, o executor e o endpoint (`modal deploy`); `::diagnostico` confere a imagem |
| `rodador.py`, `fila_api.py` | o executor genérico e a fila por HTTP (sem código de workflow) |
| `teste_real.py` | roda um workflow no PC ou na nuvem com a mesma seed, mede e compara |

Operação, custos e o que fazer quando o crédito acaba: [RENDER.md](../../RENDER.md), seção "Nuvem (Modal)".
