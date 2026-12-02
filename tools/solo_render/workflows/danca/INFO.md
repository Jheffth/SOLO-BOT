# danca

A modelo da foto repete o movimento de um vídeo de referência (Wan 2.2 Animate). Comando do bot: o usuário manda o
vídeo com a legenda `/danca` (ou `/danca nuvem`); a foto é a base atual ou a capa da modelo selecionada.

## Origem

`C:\JEFFERSON\IA\ComfyUI\user\default\workflows\DANCINHAS WANN.json`, convertido para o formato de API pela própria
tela do ComfyUI 0.46.0 (`app.graphToPrompt()`), em 02/12/2026. **Nenhum parâmetro foi alterado.** Só mudou:

| O quê | Como ficou |
|---|---|
| Nó 391 `LoadImage` | `image` ← campo `imagem` (a foto da modelo) |
| Nó 392 `VHS_LoadVideo` | `video` ← campo `video_entrada` (o vídeo de referência, com o som) |
| Nó 341 `Int` "DURAÇÃO DO VÍDEO" | campo `duracao`, padrão 15 s (o valor do original) |
| Nó 335 `WanVideoSampler` | `seed` ← campo `seed`; "aleatoria" equivale ao `randomize` da tela |
| Nós 376, 377 e 380 `VHS_VideoCombine` | **removidos**: eram as prévias de depuração (pose, máscara e rosto), com `save_output` desligado |

Os nós que estavam em bypass na tela (315, 328, 329, 334) já não entram no formato de API.

## Como funciona

- 392 carrega o vídeo a 30 fps (nó 349) e no máximo `duracao × 30 + 1` quadros (nó 330). Um vídeo mais curto que a
  duração manda: o resultado tem o tamanho dele.
- 379 reduz o vídeo para 960 no lado maior; 384/385 tiram a pose e o rosto (ViTPose + YOLO, em ONNX); 373/390 (SeC)
  segmentam a pessoa e 367/369/370 pintam a máscara.
- 331 ajusta a foto para 544x960; 383 monta os embeds do Animate; 335 gera em 3 passos (LoRA lightx2v + relight).
- 326 salva o `.mp4` final com o som do vídeo de referência (`save_output` ligado). É o nó de saída.

## Modelos (31,6 GB)

`diffusion_models/Wan2.2-Animate-14B-Q5_K_M.gguf`, `text_encoders/umt5-xxl-enc-fp8_e4m3fn.safetensors`,
`vae/wan_2.1_vae.safetensors`, `clip_vision/clip_vision_h.safetensors`, `sams/SeC-4B-fp16.safetensors`,
`loras/WanAnimate_relight_lora_fp16.safetensors`, `loras/lightx2v_I2V_14B_480p_cfg_step_distill_rank64_bf16.safetensors`,
`detection/vitpose_h_wholebody_model.onnx` (+ `vitpose_h_wholebody_data.bin`, que o nó carrega sozinho) e
`detection/yolov10m.onnx`.

## Nós personalizados

ComfyUI-WanVideoWrapper, ComfyUI-WanAnimatePreprocess, Comfyui-SecNodes, ComfyUI-VideoHelperSuite, ComfyUI-KJNodes,
ComfyUI_LayerStyle, ComfyUI_essentials, ComfyLiterals e ComfyMath.

## Diferenças para os outros workflows de vídeo

- O campo `video_entrada` é a referência 1 do pedido (`/api/render/{id}/ref/1`, em `.mp4`).
- `"acertar_cor": false`: o vídeo não começa na foto, então o agente não acerta a cor pela foto base.
- O modelo usa `attention_mode: sageattn`. Na nuvem, a imagem instala a SageAttention; sem ela o nó falha (ver
  `RENDER.md`, seção "Nuvem (Modal)").
- Sem latente e sem PNG do último quadro: o resultado vira o vídeo base e o `/estender` continua pelo último quadro.
