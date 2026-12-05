# Workflow `prompt_hq` (`/prompt` em alta qualidade)

A modelo da foto de referência numa pose ou situação nova. Substitui o `cena` no `/prompt` (família realismo,
`WORKFLOWS["realismo"]` em `backend/nucleo/fila_render.py`) desde 04/12/2026. Mesmos modelos do `cena` (Qwen-Image 2.1
Edit), com **uma imagem só**: a referência da modelo entra em `image_1` e em nenhuma outra entrada.

## Por que saiu do `cena`

O `cena` recebe três imagens e o agente põe a mesma foto base nas três (ref1 e ref2 vazias repetem a base). Nos
pedidos #377, #381 e #393 a IA que escreve a instrução recusou ("I cannot fulfill this request...") e essa recusa foi
como prompt: sem cena para seguir, o Qwen desenhou as três "imagens" e saíram três mulheres iguais. Com prompt de
verdade o `cena` não duplicou nos testes abaixo, mas copia a foto base demais (ArcFace 0,92–0,93, quase a mesma
foto) e obedece menos à pose. O servidor agora reconhece a recusa (`fila_render.parece_recusa`) e, sem instrução da IA,
manda a cena com a abertura fixa (`cena_sem_ia`).

## Nós do `workflow_api.json`

| ID | `class_type` | Valores | Papel |
|---|---|---|---|
| 1 | UNETLoader | `qwen_image_2.1_bf16.safetensors` | modelo |
| 2 | LoraLoaderModelOnly | `Qwen_2.1_Unlocked_V1.safetensors`, **0,5** (campo `unlocked_forca`) | LoRA de conteúdo adulto |
| 4 | QwenImage21Cache | auto / default | cache |
| 5 | CLIPLoader | `qwen3vl_8b_int8_convrot.safetensors`, `qwen_image` | encoder de texto |
| 6 | VAELoader | `qwen_image_2.1_vae_bf16.safetensors` | VAE |
| **7** | LoadImage | `__IMAGEM__` (campo `imagem`, obrigatório) | **a referência da modelo** |
| 15 | ImageScaleToTotalPixels | lanczos, **2,3 MP**, passo 32 | referência no tamanho da saída, **sem cortar** |
| **8** | TextEncodeQwenImage21 | `__POSITIVO__`, `__NEGATIVO__`, `resolution` 0, só `images.image_1` ← 15 | cena e negativo |
| 18 | EmptyHunyuanImageLatent | 2304×4032 (este nó gera a **metade**: 1152×2016) | saída em retrato, independente da foto |
| **9** | KSampler | seed, **30 passos, CFG 2,5, `er_sde` / simple** (campos `passos` e `cfg`) | amostragem |
| 10 | VAEDecode | | |
| 11 | SaveImage | `solo_render/prompt_hq` (1152×2016) | saída reserva |
| 20–22 | UpscaleModelLoader + ImageUpscaleWithModel + ImageScaleBy | `4x-UltraSharp.pth`, ×0,5 | 2× no total, como no `modelo` |
| **23** | SaveImage | `solo_render/prompt_hq_upscale` (**2304×4032**) | **saída** |

Manifesto: `imagem` → 7.image (o único campo de imagem; `referencias()` é vazio, então o agente nunca repete a foto),
`positivo`/`negativo` → 8, `seed` → 9, `unlocked_forca` → 2, `cfg` e `passos` → 9; saída 23, reserva 11. O envio pelo
chat continua em JPEG com lado maior 2048; a cópia local fica com a saída inteira.

## Teste comparativo (04/12/2026)

`comparar.py` (nesta pasta) roda o `cena` como o servidor manda hoje e o `prompt_hq` em várias configurações, com a
mesma seed (3737), e mede cada imagem pelo InsightFace (buffalo_l): rostos na imagem (mais de um = mulher duplicada),
ArcFace do maior rosto contra a referência e nitidez do rosto (variância do Laplaciano no recorte 256×256). Prompts
reais do `/prompt`: #364 (blazer aberto na academia, explícito), #366 (corset na oficina) e #375 (moletom no jardim,
com a base ruiva que deu a mulher triplicada nos #381/#393). Na nuvem (RTX PRO 6000) e, nas últimas linhas, no PC
(RTX 5060 Ti 16 GB). Pranchas e imagens fora do repositório, em `%LOCALAPPDATA%\Solo\Render\testes\prompt_hq`.

ArcFace e nitidez na saída nativa (1152×2016). Nenhuma imagem teve mais de um rosto.

| Configuração | #364 | #366 | #375 | Tempo na nuvem (geração) |
|---|---|---|---|---|
| `cena` (3 imagens, CFG 1, 25 p, euler, Unlocked 0,7) | 0,93 / 172 | 0,93 / 188 | 0,92 / 104 | 30–48 s |
| CFG 1, 25 p, euler, ref 1 MP | 0,74 / 175 | 0,89 / 207 | 0,92 / 106 | 28 s |
| CFG 2,5, 25 p, euler, ref 1 MP | 0,87 / 506 | 0,85 / 365 | 0,90 / 138 | 43 s |
| CFG 4, 25 p, euler, ref 1 MP | 0,88 / 877 | 0,75 / 375 | 0,86 / 152 | 42 s |
| CFG 2,5, 30 p, euler, ref 1 MP | 0,89 / 409 | 0,84 / 371 | 0,88 / 173 | 49 s |
| CFG 2,5, 30 p, er_sde, ref 1 MP | 0,80 / 432 | 0,91 / 381 | 0,87 / 255 | 49 s |
| o mesmo, sem o Unlocked | 0,87 / 460 | 0,91 / 395 | 0,85 / 224 | 49 s |

No PC, só o #375 (CFG 2,5, 30 p, er_sde):

| Referência | ArcFace / nitidez | Tempo no PC |
|---|---|---|
| 1 MP, sem cortar | 0,78 / 254 | 315 s |
| cortada em 1152×2016 (como o `cena`; o latente vem dela) | 0,90 / 279 | 411 s |
| **2,3 MP, sem cortar (vencedor)** | **0,90 / 279** | **364 s** |

O que se vê nas pranchas:

- **CFG 1** (o do `cena`) obedece pouco: a pose fica perto da foto base. **CFG 2,5** obedece à pose e ao lugar do prompt
  (sentada na beirada do banco, inclinada para a frente) e é bem mais nítido. **CFG 4** entorta a anatomia (braço e
  pernas no #375) e o rosto começa a desviar (0,75 no #366).
- **25 contra 30 passos** com euler: quase a mesma imagem. **er_sde** dá luz e fundo mais realistas (o poste aceso, as
  ferramentas, o pneu) e rosto mais nítido, com o ArcFace médio empatado (0,86 contra 0,87).
- **Unlocked 0,5 contra 0:** nesses prompts saíram parecidos; fica a 0,5 porque o `/prompt` é quase sempre sensual e o
  `cena` já usava o LoRA (a 0,7).
- **Referência:** a 1 MP o rosto perde fidelidade (0,78 no PC); no tamanho da saída (2,3 MP) volta a 0,90, igual à
  cortada, sem cortar a foto (uma foto anexada em paisagem perderia a cabeça no corte) e 47 s mais rápido.
- **4x-UltraSharp a 0,5:** mesmo ArcFace, rosto ~3× mais nítido pela medida e 2304×4032 de saída. Fica.
- **Mesma seed no PC e na nuvem** dá imagens diferentes (outra placa), como nos outros workflows.

Custo na nuvem: 21 imagens do comparativo saíram por US$ 1,27 no relatório da Modal (~US$ 0,06 cada, com o arranque).

## Rodar

```
C:\JEFFERSON\IA\ComfyUI\venv\Scripts\python.exe comparar.py --prompts prompts.json --onde nuvem --so cena,hq_30p_ersde
```

Local e nuvem usam o mesmo workflow (o ganho de uma variante só para a nuvem não apareceu: não há `prompt_hq_nuvem`).

## Licença

**Qwen-Image 2.1 não pode ser usado comercialmente** sem uma licença comercial à parte: é a "Qwen RESEARCH LICENSE
AGREEMENT" (pesquisa e avaliação), a mesma do `cena` e do `pose_casal` (detalhes e contato da Alibaba em
`pose_casal/INFO.md`, seção Licença). Vale para tudo o que o `/prompt` gera com este workflow. LoRA Unlocked: o mesmo
arquivo do `cena`. 4x-UltraSharp: o mesmo do workflow `modelo`.
