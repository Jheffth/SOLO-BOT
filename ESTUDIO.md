# Plano — Estúdio: workflows do ComfyUI dentro da Bella.exe

> **SUBSTITUÍDO em 01/12/2026.** Este plano (o aplicativo falando direto com o ComfyUI em 127.0.0.1) não foi
> implementado. O Estúdio foi feito de outro jeito no **Solo Camarim** (o novo nome da Bella.exe): tudo passa pelo
> **Solo Render**, com a fila na VPS e o agente no PC. O que vale hoje está em
> [desktop/bella/LEIA-ME.md](desktop/bella/LEIA-ME.md) (seção “Solo Camarim”) e em [RENDER.md](RENDER.md).
> Ideias daqui que foram aproveitadas: a galeria por data (pasta `AAAA-MM-DD`) e o estado da fila à vista.
> Ficaram para depois: “repetir igual” e “variação (nova seed)”.

Status: substituído (era planejamento de 25/11/2026; nada deste desenho foi implementado).

## Objetivo

Uma aba **Estúdio** na Bella.exe para rodar os workflows do ComfyUI do PC sem abrir o grafo de nós:
escolher o workflow, preencher só os campos que importam, acompanhar a fila e ver os resultados numa galeria.
O núcleo que fala com o ComfyUI deve ser reaproveitável depois como **Solo Render** (geração pedida pelo chat).

## Decisões

- **Lugar:** Bella.exe primeiro (mesmo PC do ComfyUI, sem Tailscale e sem servidor). Página web no painel do Solo Bot fica para depois.
- **Quem fala com o ComfyUI é o C#, não o JavaScript.** Evita bloqueio de CORS, dá acesso a arquivos locais e não expõe nada à página.
  A tela conversa com o C# pela ponte que já existe (`chrome.webview.postMessage` ↔ `switch` em `Janela.cs`).
- **Só `127.0.0.1`.** O Estúdio nunca abre porta nem aceita conexão de fora. A porta padrão é 8188, configurável.
- **Só workflows do dono**, numa pasta local. Nada sobe para o servidor nas fases 1 a 3.
- **Aba visível só para a conta Arquiteto.**

## Arquitetura

```
ui/estudio.html + ui/estudio.js  (aba Estúdio, mesmo visual da Bella)
        │ postMessage: estudio_listar, estudio_gerar, estudio_cancelar, estudio_status, estudio_resultados…
        ▼
Janela.cs → Estudio.cs  (HttpClient + ClientWebSocket)
        │ HTTP/WS em 127.0.0.1:8188
        ▼
ComfyUI
```

### API do ComfyUI usada

| Ação | Chamada |
|---|---|
| ComfyUI está no ar? VRAM | `GET /system_stats` |
| Enviar imagem de referência | `POST /upload/image` (multipart, `overwrite=true`) |
| Enfileirar | `POST /prompt` com `{ "prompt": <workflow API>, "client_id": <id da Bella> }` → `prompt_id` |
| Progresso ao vivo | `WS /ws?clientId=<id>`: mensagens `execution_start`, `executing`, `progress`, `executed`, `execution_error` |
| Fila | `GET /queue` |
| Cancelar o que está rodando | `POST /interrupt` |
| Tirar da fila | `POST /queue` com `{ "delete": [prompt_id] }` |
| Resultado | `GET /history/{prompt_id}` → arquivos de saída → `GET /view?filename=…&subfolder=…&type=output` |

## Workflows: pasta e manifesto

```
%LOCALAPPDATA%\Solo\Bella\estudio\
  workflows\<id>\
    workflow_api.json     ← exportado no ComfyUI com "Save (API)" (obrigatório)
    workflow.json         ← arquivo normal, só para consulta (opcional)
    manifesto.json        ← o que vira campo na tela
    miniatura.jpg         ← opcional
  referencias\            ← fotos das modelos usadas como referência
  resultados\AAAA-MM-DD\  ← saídas + um .json de metadados por geração
```

Exemplo de `manifesto.json`:

```json
{
  "nome": "Explícito LoRA (vídeo)",
  "tipo": "video",
  "gerador_prompt": "/posehotex",
  "campos": [
    { "id": "prompt", "rotulo": "Prompt", "tipo": "texto", "no": "6", "entrada": "text" },
    { "id": "ref", "rotulo": "Modelo (foto)", "tipo": "imagem", "no": "52", "entrada": "image" },
    { "id": "lora", "rotulo": "Força do LoRA", "tipo": "numero", "no": "40", "entrada": "strength_model", "padrao": 0.85, "min": 0, "max": 1.5, "passo": 0.05 },
    { "id": "seed", "rotulo": "Seed", "tipo": "seed", "no": "3", "entrada": "seed" },
    { "id": "frames", "rotulo": "Duração (frames)", "tipo": "lista", "no": "55", "entrada": "length", "opcoes": [49, 81, 121], "padrao": 81 }
  ],
  "saida": { "no": "60", "tipo": "video" }
}
```

Tipos de campo: `texto`, `numero`, `seed` (fixa ou aleatória), `imagem` (faz o upload e grava o nome no nó), `lista`, `booleano`.
O restante do workflow fica exatamente como foi exportado.

## Fluxo de uma geração

1. Carrega `workflow_api.json` e aplica os valores dos campos nos nós indicados pelo manifesto.
2. Seed aleatória quando o campo estiver em "aleatória"; o valor usado é guardado.
3. Imagem de referência: `POST /upload/image` e o nome devolvido vai para o nó.
4. `POST /prompt` e acompanha pelo WebSocket (barra de progresso por nó e por passo).
5. Ao terminar: `GET /history`, baixa as saídas com `GET /view` e salva em `resultados\` com um `.json` (workflow, campos, seed, prompt, tempo).
6. Erro (`execution_error`, nó ausente, falta de VRAM): mensagem legível com o nome do nó, e a fila segue.

## Tela

- **Workflows:** cartões com nome, tipo (imagem/vídeo) e miniatura.
- **Pedido:** campos do manifesto. Botão **Gerar prompt pela Bella** quando `gerador_prompt` existir: manda o comando
  (`/posehotex …` ou `/posemystic …`) com a foto escolhida pelo caminho que a Bella.exe já usa, e o texto volta para o campo
  em vez de aparecer no chat.
- **Referência:** escolher da pasta `referencias\`, arrastar da pasta de saída do ComfyUI ou colar.
- **Quantidade:** gera N vezes com seeds diferentes.
- **Fila:** item rodando com progresso e tempo, próximos itens, botões cancelar e tirar da fila.
- **Resultados:** galeria por data com prévia de imagem e vídeo (pasta `resultados` mapeada como host virtual no WebView2).
  Ações: repetir igual, variação (nova seed), copiar prompt, abrir pasta e, na fase 4, enviar para o Models.
- **Status do ComfyUI:** ligado/desligado e VRAM livre; botão **Abrir ComfyUI** (caminho configurado nas preferências).

## Fases

**Fase 0 — preparação (Jefferson)**
- Exportar cada workflow com **Save (API)** (Configurações do ComfyUI → ativar modo desenvolvedor) e mandar também o arquivo normal.
- Para cada workflow, dizer quais ajustes muda com frequência.
- Confirmar a porta e a pasta do ComfyUI.

**Fase 1 — núcleo**
- `Estudio.cs`: status, leitura dos manifestos, montagem do workflow, upload, enfileirar, WebSocket, download e metadados.
- Aba básica: escolher workflow, preencher campos, gerar e ver o último resultado.
- `EstudioTestes.cs` com um ComfyUI falso (HTTP local) e o teste incluído no `--self-test` do `Compilar.ps1`.
- Manifestos dos primeiros workflows escritos à mão a partir dos JSONs enviados.

**Fase 2 — tela completa**
- Fila com cancelar, galeria de resultados, repetir e variação, quantidade, gerar prompt pela Bella, arrastar e colar imagem.

**Fase 3 — importar workflow sem editar JSON**
- Assistente que lê o `workflow_api.json`, lista os nós e entradas e deixa marcar o que vira campo (rótulo, limites, padrão).
  Gera o `manifesto.json` sozinho.

**Fase 4 — integração com o Solo Models**
- Enviar um resultado para a galeria da modelo, escolhendo o nível. Precisa de um endpoint de envio de mídia no Solo Models
  (conferir se já existe).
- Referências puxadas das fotos que já estão na galeria da modelo.

**Fase 5 — Solo Render (futuro, ligação com o chat)**
- Separar o núcleo do `Estudio.cs` para atender pedidos do backend pelo Tailscale, com fila por usuário, limite por plano,
  entrega posterior e plano B quando o PC estiver desligado. Detalhes na conversa de 25/11: vídeo explícito só por Telegram/app,
  referência só de fotos do Models.

## Riscos e cuidados

- **ComfyUI fechado ou travado:** status visível e botão para abrir; pedidos ficam na fila local até ele responder.
- **VRAM de 16 GB:** uma geração por vez; avisar antes de enfileirar workflow pesado se a VRAM livre estiver baixa.
- **Custom nodes ausentes:** o ComfyUI devolve erro na validação; mostrar quais nós faltam.
- **Workflow alterado no ComfyUI:** o manifesto referencia IDs de nó; se um ID não existir mais, avisar e pedir nova importação.
- **Vídeos grandes:** prévia pelo host virtual, sem carregar o arquivo inteiro na memória da página.
- **Privacidade:** tudo fica no PC; nada vai ao servidor até a fase 4, e só quando o dono mandar.

## Regras do projeto

- Cada mudança vira um commit no repositório do Solo Bot; o push é do Jefferson.
- Código em português, no mesmo estilo de `desktop/bella` (WinForms + WebView2, .NET Framework 4.8, `csc` do `Compilar.ps1`).
