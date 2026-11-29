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

## Workflow novo

Crie `workflows\<nome>\` com o `workflow_api.json` (prompt positivo e negativo trocados por `__POSITIVO__` e
`__NEGATIVO__`) e um `manifesto.json` como o do `modelo`. Depois ligue a categoria a ele em
`backend/nucleo/fila_render.py` (`WORKFLOWS`). `--teste` confere se o manifesto aponta para nós que existem.
