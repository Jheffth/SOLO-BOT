# Workflow `edicao` (`/fotoedit`)

Cópia de `C:\JEFFERSON\IA\ComfyUI\user\default\workflows\qwen21_editar_imagem.json` (o original não foi tocado).
`workflow.json` = formato da interface (também copiado para a lista do ComfyUI como `solo_render_edicao.json`).
`workflow_api.json` = extraído do `/history` da execução feita pela interface em 29/11/2026, com `__IMAGEM__`,
`__POSITIVO__` e `__NEGATIVO__` no lugar dos valores de exemplo.

## Mudanças em relação ao original

- Removido o Load Image "Referencia extra" (nó 13): o contrato aceita uma única foto base.
- `resolution` do encoder: 1024 → **1536** (ver tamanho abaixo).
- Save Image: `filename_prefix` `solo_render/edicao`.
- LoRA Turbo (nó 3) continua em bypass, como no original (não entra no formato API).

## Nós do `workflow_api.json`

| ID | `class_type` | Entradas principais | Papel |
|---|---|---|---|
| 1 | UNETLoader | `qwen_image_2.1_bf16.safetensors` | modelo |
| 2 | LoraLoaderModelOnly | `Qwen_2.1_Unlocked_V1.safetensors`, 0.7 | LoRA de conteúdo adulto |
| 4 | QwenImage21Cache | auto / default | cache |
| 5 | CLIPLoader | `qwen3vl_8b_int8_convrot.safetensors`, `qwen_image` | encoder de texto |
| 6 | VAELoader | `qwen_image_2.1_vae_bf16.safetensors` | VAE |
| **7** | LoadImage | `image` = `__IMAGEM__` | **foto base** (campo `imagem`) |
| **8** | TextEncodeQwenImage21 | `prompt` = `__POSITIVO__`, `negative_prompt` = `__NEGATIVO__`, `resolution` 1536, `images.image_1` ← 7 | **instrução** (`positivo`) e `negativo`; também gera o latente vazio no tamanho da foto |
| **9** | KSampler | `seed`, 25 passos, CFG 1.0, euler/simple | **seed** |
| 10 | VAEDecode | | |
| **11** | SaveImage | `solo_render/edicao` | **saída** |

## Modelos (todos presentes em `C:\JEFFERSON\IA\ComfyUI\models`)

| Tipo | Arquivo |
|---|---|
| diffusion_models | `qwen_image_2.1_bf16.safetensors` (14 GB) |
| loras | `Qwen_2.1_Unlocked_V1.safetensors` |
| loras (bypass) | `qwen_image_2.1_turbo_lora_avg_rank_178_bf16.safetensors` |
| text_encoders | `qwen3vl_8b_int8_convrot.safetensors` |
| vae | `qwen_image_2.1_vae_bf16.safetensors` |

Custom nodes: nenhum (todos `comfy-core` 0.46.0).

## Tamanho de saída

O `TextEncodeQwenImage21` redimensiona a referência para cerca de `resolution × resolution` pixels, preservando a
proporção (múltiplos de 32), e o latente sai no tamanho dela. Não é preciso `ImageScaleToTotalPixels`.
Medido com a base 1536×2688:

| `resolution` | Saída | Tempo | Pico VRAM (nvidia-smi) |
|---|---|---|---|
| 1024 | 768×1344 | 74 s | 15,4 GB |
| **1536 (escolhida)** | **1152×2016** | **162–168 s** | 15,3 GB |
| 2048 | 1536×2720 (proporção levemente diferente) | 369 s | 14,8 GB |

Escolhi 1536: o envio já reduz para 2048 no lado maior, então o nativo 2048 custaria o dobro do tempo sem ganho visível
no chat. Tudo cabe em 16 GB, com offload parcial normal do ComfyUI (o nvidia-smi fica perto do topo por isso).

## Observações

- A instrução vai como está (o agente não acrescenta "Edit Picture 1."). Instruções curtas em inglês funcionaram
  bem no teste ("Make her sit on the kitchen counter, keep everything else the same").
- CFG 1.0 é o padrão oficial do modelo; com CFG 1 o negativo praticamente não pesa. Ficou no manifesto porque o
  contrato o prevê e porque basta subir o CFG para ele valer.
- `tempo_estimado_s` 170, `limite_s` 900.
