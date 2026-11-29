# Workflow `video_mystic` (`/animafoto`)

Cópia de `C:\JEFFERSON\IA\ComfyUI\user\default\workflows\MiniMax H3 - imagem para video + Mystic XXX.json`
(o original não foi tocado). `workflow.json` = formato da interface (também na lista do ComfyUI como
`solo_render_video_mystic.json`). `workflow_api.json` = extraído do `/history` da execução feita pela interface em
29/11/2026, com `__IMAGEM__` e `__POSITIVO__`. Este workflow não tem negativo.

## Mudanças em relação ao original

- Tamanho 512×768 → **512×896** (nós 8 e 9): é a proporção 4:7 da base 1536×2688, então nada é cortado.
- Save Video: `filename_prefix` `solo_render/video`, formato `mp4`, codec `h264`.
- LoRA Mystic XXX v5 continua **sempre ligado**, com a mesma força 0.8. LoRA Turbo 8 passos também ligado (1.0).

## Nós do `workflow_api.json`

| ID | `class_type` | Entradas principais | Papel |
|---|---|---|---|
| 1 | UNETLoader | `minimax_h3_fl2va_pruned_int8_convrot.safetensors` | modelo |
| 2 | LoraLoaderModelOnly | `minimax_h3_fl2v_turbo_8step_v1.0_comfyui_bf16.safetensors`, 1.0 | Turbo 8 passos |
| **3** | LoraLoaderModelOnly | **`MysticXXX_MMH3-V5.safetensors`, 0.8** | **LoRA Mystic (fixo)** |
| 4 | CLIPLoader | `qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors`, `minimax` | encoder de texto |
| 5 | VAELoader | `minimax_h3_video_vae_int8_convrot.safetensors` | VAE de vídeo |
| 6 | VAELoader | `minimax_h3_audio_vae_fp32.safetensors` | VAE de áudio |
| **7** | LoadImage | `image` = `__IMAGEM__` | **foto base** (campo `imagem`) |
| 8 | ImageScale | lanczos, 512×896, center | ajusta ao tamanho do vídeo |
| **9** | MiniMaxH3ImageToVideo | `prompt` = `__POSITIVO__`, 512×896, `length` | **prompt** (`positivo`) e **duração** (`length`) |
| **10** | RandomNoise | `noise_seed` | **seed** |
| 11–14 | BasicGuider / KSamplerSelect (res_multistep) / BasicScheduler (simple, 8 passos) / SamplerCustomAdvanced | | amostragem |
| 15 | VAEDecode | | quadros |
| 16 | VAEDecodeAudio | | áudio (o modelo gera áudio junto) |
| 17 | CreateVideo | fps 24 | |
| **18** | SaveVideo | `solo_render/video`, mp4 / h264 | **saída** `.mp4` (vem em `images` do histórico) |

## Modelos (todos presentes em `C:\JEFFERSON\IA\ComfyUI\models`)

| Tipo | Arquivo |
|---|---|
| diffusion_models | `minimax_h3_fl2va_pruned_int8_convrot.safetensors` (20 GB) |
| loras | `minimax_h3_fl2v_turbo_8step_v1.0_comfyui_bf16.safetensors` |
| loras | `MysticXXX_MMH3-V5.safetensors` |
| text_encoders | `qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors` (15 GB) |
| vae | `minimax_h3_video_vae_int8_convrot.safetensors`, `minimax_h3_audio_vae_fp32.safetensors` |

Custom nodes: nenhum (todos `comfy-core` 0.46.0).

## Regra de quadros e o campo `duracao`

`comfy_extras/nodes_minimax_h3.py`: `FPS = 24` e `align_frame_count` arredonda `length` **para cima** até o próximo
valor 17k+5 (… 124, 141, 158, 175, 192 … 362). O treino vai de ~124 a ~362 quadros (~5 a 15 s).
O CreateVideo usa 24 fps, o mesmo da geração, então quadros / 24 = duração do arquivo.

Manifesto: `"fps": 24, "mais": -8`. O agente manda `round(s × 24) − 8`; somado ao arredondamento para cima do nó,
isso cai no ponto da grade **mais próximo** de `s × 24` (a grade tem passo 17, então ±8 cobre o meio do caminho):

| Pedido | `length` enviado | Quadros | Duração do .mp4 |
|---|---|---|---|
| 3 s (min) | 64 | 73 | 3,04 s |
| 6 s (padrão) | 136 | 141 | 5,875 s |
| 8 s | 184 | 192 | 8,0 s |
| 12 s | 280 | 294 | 12,25 s |
| 15 s (max) | 352 | 362 | 15,08 s |

Com `"mais": 0` o pedido de 6 s daria 158 quadros (6,58 s).

## Tempo e VRAM (RTX 5060 Ti 16 GB, 32 GB RAM)

| Duração | Tempo | Pico VRAM (nvidia-smi) |
|---|---|---|
| 6 s | 223–243 s | 15,5 GB |
| 8 s | 326–345 s | 15,9 GB |
| 12 s | 652 s | 15,7 GB |
| 15 s | 897 s | 15,6 GB |

Modelo (20 GB) e encoder (15 GB) não cabem inteiros na placa: o ComfyUI faz offload parcial para a RAM e todas as
durações rodaram sem erro de memória. `max` = 15 (fim da faixa treinada e maior valor testado),
`limite_s` = 2000 (> 2 × 897 s), `tempo_estimado_s` = 250 (6 s).

## Observações

- O MiniMax H3 também gera áudio; ele vai junto no .mp4. Dá para descrever o som no prompt.
- Licença do MiniMax H3: não se aplica a UE, Reino Unido, Coreia do Sul e EUA (nota do workflow original).
