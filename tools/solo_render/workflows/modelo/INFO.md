# Workflow `modelo` (`qwen21_modelo_realista_do_zero`)

Exportado para o **Solo Render** a partir de `C:\JEFFERSON\IA\ComfyUI\user\default\workflows\qwen21_modelo_realista_do_zero.json` e dos metadados `prompt` de `C:\JEFFERSON\IA\ComfyUI\output\modelo\modelo_base_00005_.png`.

## a) Nós do `workflow_api.json`

| ID | `class_type` | `_meta.title` | Entradas principais | Papel / Marcação |
| --- | --- | --- | --- | --- |
| `1` | `UNETLoader` | `1) Modelo Qwen-Image 2.1` | `unet_name`: `qwen_image_2.1_bf16.safetensors`, `weight_dtype`: `default` | Carrega modelo UNET/Diffusion |
| `2` | `LoraLoaderModelOnly` | `2) LoRA Unlocked (conteudo adulto) - peso 0.4 a 0.9` | `lora_name`: `Qwen_2.1_Unlocked_V1.safetensors`, `strength_model`: `0.7` | Aplica LoRA no modelo |
| `3` | `QwenImage21Cache` | `Qwen Image 2.1 Cache` | `device`: `auto`, `dtype`: `default` | Cache do Qwen-Image 2.1 |
| `4` | `CLIPLoader` | `Encoder de texto (Qwen3-VL 8B)` | `clip_name`: `qwen3vl_8b_int8_convrot.safetensors`, `type`: `qwen_image`, `device`: `default` | Carrega CLIP / Text Encoder |
| `5` | `VAELoader` | `VAE Qwen-Image 2.1` | `vae_name`: `qwen_image_2.1_vae_bf16.safetensors` | Carrega VAE |
| **`10`** | `TextEncodeQwenImage21` | `PROMPT (cole o seu aqui) + NEGATIVO (evite...)` | `prompt`: `"__POSITIVO__"`, `negative_prompt`: `"__NEGATIVO__"`, `resolution`: `1024` | **Nó do PROMPT POSITIVO e do PROMPT NEGATIVO** |
| **`11`** | `EmptyHunyuanImageLatent` | `TAMANHO = METADE do que digitar. 1536x2688 gera 768x1344 (9:16). batch = quantas variacoes` | `width`: `1536`, `height`: `2688`, `batch_size`: `1` | **Nó do TAMANHO (largura/altura) e `batch_size`** (gera metade: `768x1344`) |
| **`12`** | `KSampler` | `Amostragem (30 passos, CFG 3)` | `seed`: `349730803003173`, `steps`: `30`, `cfg`: `3.0`, `sampler_name`: `euler`, `scheduler`: `simple`, `denoise`: `1.0` | **Nó da SEED** e amostragem |
| `13` | `VAEDecode` | `VAE Decode` | `samples`: `["12", 0]`, `vae`: `["5", 0]` | Decodifica latente em imagem |
| **`14`** | `SaveImage` | `Resultado BASE (sem upscale)` | `filename_prefix`: `"modelo/modelo_base"` | **SaveImage BASE (sem upscale)** |
| `20` | `UpscaleModelLoader` | `Upscaler (4x-UltraSharp = nitido; RealESRGAN_x4plus = mais suave)` | `model_name`: `4x-UltraSharp.pth` | Carrega modelo de upscale |
| `21` | `ImageUpscaleWithModel` | `Ampliar 4x` | `upscale_model`: `["20", 0]`, `image`: `["13", 0]` | Aplica upscale 4x |
| `22` | `ImageScaleBy` | `Reduzir (0.5 = 2x final = 1536x2688; 1.0 = 4x)` | `upscale_method`: `lanczos`, `scale_by`: `0.5` | Reduz para escala final 2x (`1536x2688`) |
| **`23`** | `SaveImage` | `Resultado FINAL (com upscale)` | `filename_prefix`: `"modelo/modelo_upscale"` | **SaveImage FINAL (com upscale)** |

## b) Modelos usados e verificação em `C:\JEFFERSON\IA\ComfyUI\models`

| Tipo | Arquivo | Existe? | Caminho encontrado |
| --- | --- | --- | --- |
| UNET / Diffusion | `qwen_image_2.1_bf16.safetensors` | Sim | `C:\JEFFERSON\IA\ComfyUI\models\diffusion_models\qwen_image_2.1_bf16.safetensors` |
| LoRA | `Qwen_2.1_Unlocked_V1.safetensors` | Sim | `C:\JEFFERSON\IA\ComfyUI\models\loras\Qwen_2.1_Unlocked_V1.safetensors` |
| CLIP / Text Encoder | `qwen3vl_8b_int8_convrot.safetensors` | Sim | `C:\JEFFERSON\IA\ComfyUI\models\text_encoders\qwen3vl_8b_int8_convrot.safetensors` |
| VAE | `qwen_image_2.1_vae_bf16.safetensors` | Sim | `C:\JEFFERSON\IA\ComfyUI\models\vae\qwen_image_2.1_vae_bf16.safetensors` |
| Upscaler | `4x-UltraSharp.pth` | Sim | `C:\JEFFERSON\IA\ComfyUI\models\upscale_models\4x-UltraSharp.pth` |

## c) Custom nodes

Todos os nós do `workflow_api.json` possuem `_meta.cnr_id = "comfy-core"` (`ver = "0.46.0"`). Portanto, **nenhuma pasta de `custom_nodes` é utilizada** por este workflow.

Pastas presentes em `C:\JEFFERSON\IA\ComfyUI\custom_nodes`:
- `ai-pose-gallery-zh` (não usado)
- `ComfyLiterals` (não usado)
- `ComfyMath` (não usado)
- `ComfyUI-GGUF` (não usado)
- `ComfyUI-Impact-Pack` (não usado)
- `ComfyUI-Inpaint-CropAndStitch` (não usado)
- `ComfyUI-KJNodes` (não usado)
- `ComfyUI-Manager` (não usado)
- `Comfyui-SecNodes` (não usado)
- `ComfyUI-SeedVR2_VideoUpscaler` (não usado)
- `ComfyUI-VideoHelperSuite` (não usado)
- `ComfyUI-WanAnimatePreprocess` (não usado)
- `ComfyUI-WanVideoWrapper` (não usado)
- `comfyui_controlnet_aux` (não usado)
- `ComfyUI_essentials` (não usado)
- `ComfyUI_IPAdapter_plus` (não usado)
- `ComfyUI_LayerStyle` (não usado)
- `jefferson_utils` (não usado)
- `rgthree-comfy` (não usado)
- *(além de `__pycache__`)*

## d) Como o ComfyUI sobe

- **Script:** `C:\JEFFERSON\IA\ComfyUI\iniciar_comfyui.bat`
- **Porta:** `8188` (`http://127.0.0.1:8188`)
- **Comando:**
  ```bat
  call venv\Scripts\activate.bat
  set FLAGS=--listen 127.0.0.1 --port 8188 --reserve-vram 1.0 --cache-none
  set PYTHONUTF8=1
  powershell -NoProfile -Command "& { python main.py %FLAGS% %* 2>&1 | Tee-Object -FilePath logs\comfyui.log }"
  ```
- **Parâmetros ativos:** `--listen 127.0.0.1`, `--port 8188`, `--reserve-vram 1.0`, `--cache-none`

## e) Tempo da última geração

Conforme `C:\JEFFERSON\IA\ComfyUI\logs\comfyui.log` e `C:\JEFFERSON\IA\ComfyUI\user\comfyui_8188.log` (referente à geração de `modelo_base_00005_.png` em `2026-11-28`):
- Início (`got prompt`): `2026-11-28 23:42:48.247`
- Fim (`Prompt executed`): `2026-11-28 23:44:51.753`
- **Duração total:** **`123.50 seconds`** (~2m03s, sendo 30 passos do `KSampler` em `01:35` / ~`3.18–3.21 s/it`, além de carga de modelos e upscale).
