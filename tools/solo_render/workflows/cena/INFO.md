# Workflow `cena` (`/prompt` e `/promptcriativo`)

A mesma mulher numa cena nova: local, roupa, pose, luz e enquadramento mudam, o rosto fica. Ponto de partida: o
workflow `edicao` (Qwen-Image 2.1 Edit + LoRA Unlocked V1), **sem** o Consistency LoRA (aqui a cena precisa mudar de
verdade). `workflow.json` = formato da interface (também na lista do ComfyUI como `solo_render_cena.json`),
gerado pelo próprio frontend do ComfyUI a partir do formato API, com os nós 20–25 em bypass. `workflow_api.json` =
o que o agente roda, com `__IMAGEM__`, `__REF1__`, `__REF2__`, `__POSITIVO__` e `__NEGATIVO__`.

## Várias imagens no Qwen-Image 2.1 Edit

O nó `TextEncodeQwenImage21` (comfy-core 0.46.0) tem uma entrada que cresce sozinha (`COMFY_AUTOGROW_V3`):
`images.image_1`, `images.image_2` … `images.image_16`. Todas vão ao encoder de texto (Qwen3-VL) e entram na sequência
como latentes de referência pelo VAE. O latente vazio de saída tem o tamanho da **primeira** imagem.
No prompt elas se chamam "image 1", "image 2", "image 3" (o FVMtools usa `<image1>`, `<image2>`; os dois funcionam).

- `images.image_1` ← nó 15: a foto base redimensionada para **1152×2016** (9:16, corte central). Com `resolution` 0
  o encoder mantém cada imagem no tamanho que chega (múltiplo de 32), então a saída é sempre 1152×2016, a mesma do
  `edicao`, venha a base em 1536×2688, 1008×1792 ou 1152×2048.
- `images.image_2` ← nó 16 e `images.image_3` ← nó 17: ref1 e ref2 reduzidas a ~0,6 MP (múltiplos de 32), o suficiente
  para o rosto sem pesar no tempo.

O prompt (o servidor escreve com `INSTRUCAO_CENA`) deve citar **image 1** como a foto a recriar e **images 2 and 3**
só como referência de identidade, por exemplo: "Recreate the woman from image 1 in a new photo. Images 2 and 3 show
the same woman: use them only as reference for her face and identity. New scene: …".

## Nós do `workflow_api.json`

| ID | `class_type` | Entradas principais | Papel |
|---|---|---|---|
| 1 | UNETLoader | `qwen_image_2.1_bf16.safetensors` | modelo |
| 2 | LoraLoaderModelOnly | `Qwen_2.1_Unlocked_V1.safetensors`, 0.7 | LoRA de conteúdo adulto |
| 4 | QwenImage21Cache | auto / default | cache |
| 5 | CLIPLoader | `qwen3vl_8b_int8_convrot.safetensors`, `qwen_image` | encoder de texto |
| 6 | VAELoader | `qwen_image_2.1_vae_bf16.safetensors` | VAE |
| **7** | LoadImage | `image` = `__IMAGEM__` | **foto base** (campo `imagem`, image 1) |
| **13** | LoadImage | `image` = `__REF1__` | **ref1** (campo `ref1`, image 2, rosto da modelo) |
| **14** | LoadImage | `image` = `__REF2__` | **ref2** (campo `ref2`, image 3, rosto da modelo) |
| 15 | ImageScale | lanczos, 1152×2016, center | base no tamanho da saída |
| 16, 17 | ImageScaleToTotalPixels | lanczos, 0,6 MP, passo 32 | refs |
| **8** | TextEncodeQwenImage21 | `prompt` = `__POSITIVO__`, `negative_prompt` = `__NEGATIVO__`, `resolution` 0, `images.image_1/2/3` ← 15/16/17 | **cena** (`positivo`) e `negativo` |
| **9** | KSampler | `seed`, 25 passos, CFG 1.0, euler/simple, denoise 1.0 | **seed** |
| 10 | VAEDecode | | |
| **11** | SaveImage | `solo_render/cena` | **saída** |

Manifesto: `imagem` → 7.image (obrigatório), `ref1` → 13.image e `ref2` → 14.image (opcionais, papel "rosto da
modelo"), `positivo` → 8.prompt, `negativo` → 8.negative_prompt, `seed` → 9.seed, saída 11.

**Referência que não vier:** pelo contrato, o agente repete a foto base em `ref1`/`ref2`. O workflow foi testado
assim e funciona igual (ver tabela). Atenção: o `comfy_cliente.py` de hoje pula campo opcional vazio e deixaria
`__REF1__` no Load Image (o ComfyUI recusaria o arquivo); a repetição da base é a parte do agente.

## Modelos

Os mesmos do `edicao` (todos em `C:\JEFFERSON\IA\ComfyUI\models`). Custom nodes: nenhum no formato API (tudo
`comfy-core` 0.46.0). O passe da cabeça (em bypass) usa o pacote **comfyui-FVMtools** (ping1979ping, commit
`c94c83c`, instalado em `custom_nodes`), `insightface` 2.1 (instalado com `--no-deps` para não trocar o
`onnxruntime-gpu` nem o `opencv-contrib` do venv), `checkpoints/sam3.1_multiplex_fp16.safetensors` (1,7 GB, Comfy-Org),
`facedetection/parsing_bisenet.pth` (facexlib) e `insightface/models/buffalo_l` (baixado sozinho no 1º uso).

## Teste de 30/11/2026 (RTX 5060 Ti 16 GB)

Base: a capa da modelo de cabelo prateado e óculos (1008×1792, fantasia de coelhinha no quarto). ref1/ref2: duas
outras fotos dela (vestido gótico e look tático). Três cenas: quarto à noite, praia de dia, bar com neon; cada uma com
ref1/ref2 de verdade e com ref1 = ref2 = base. Identidade medida com ArcFace (InsightFace buffalo_l, cosseno com a
base; acima de ~0,5 é a mesma pessoa; as fotos dela entre si dão 0,93). Fotos de teste fora do repositório.

| Cena | refs de verdade, sem passe | com passe (cabeça) | com passe (só rosto) | refs = base, sem passe | com passe (cabeça) | com passe (só rosto) |
|---|---|---|---|---|---|---|
| Quarto à noite | **0,895** | 0,708 | 0,714 | **0,885** | 0,784 | 0,608 |
| Praia de dia | 0,629 | **0,700** | 0,595 | **0,655** | 0,663 | 0,499 |
| Bar com neon | 0,865 | **0,896** | 0,665 | 0,828 | **0,863** | 0,597 |
| **Média** | **0,796** | 0,768 | 0,658 | **0,789** | 0,770 | 0,568 |

- As três cenas mudaram de verdade (lugar, roupa, pose, luz) e o rosto se manteve; a praia pontua menos porque o
  sorriso largo e os olhos apertados contra o sol mudam o rosto, não porque virou outra pessoa.
- ref1/ref2 de verdade ajudam pouco em relação à base repetida (0,796 contra 0,789): a base já carrega o rosto.

**Tempo e VRAM:** o `workflow_api.json` final rodou em **183 s** (praia, refs de verdade; ArcFace 0,649) e **180 s**
(bar, refs = base; ArcFace 0,889), pico de 14,7–15,1 GB, saída 1152×2016. Com o passe da cabeça ligado o pico foi
15,5–15,8 GB e o passe somou +90 s (só rosto) a +160 s (cabeça inteira: a máscara é grande porque o rosto ocupa boa
parte da selfie). `tempo_estimado_s` 190, `limite_s` 900 (com folga para fila, troca de modelo e o passe religado).

## Passe da cabeça (FVMtools) — instalado, testado e deixado em bypass

Nós 20–25 do `workflow.json`: `CheckpointLoaderSimple` (SAM3.1) → `PersonSelectorSAM3Native` ("Person Selector SAM3
(native)", acha a modelo pelo rosto do ref1) → `FVM_QwenPipe` → `ImageBatch` (ref1 + ref2) →
`FVM_QwenRefHeadDetailer` ("Qwen 2.1 Ref Head Detailer", denoise 1.0 como a documentação manda, 1 candidato) →
SaveImage. Coube nos 16 GB (pico 15,8 GB). **Não entrou no formato API porque piorou o resultado:**

1. **Identidade:** com a máscara da cabeça inteira a média caiu de 0,796 para 0,768 (melhorou bar e praia, piorou
   muito o quarto); só no rosto caiu para 0,568–0,658. O primeiro passe já recebe o rosto na image 1, e refazer a
   cabeça com denoise 1.0 a partir de recortes de 512 px perde detalhe.
2. **Acessórios das referências:** com `take_hairstyle` "yes" (padrão) o passe copiou a gargantilha do vestido gótico
   em todas as cenas e, com ref = base, trouxe de volta as orelhas de coelho e o laço rosa no bar. Com
   `mask_type` "face" + `take_hairstyle` "no" a gargantilha continuou aparecendo e a expressão mudou (o sorriso da
   praia virou boca aberta).

Quando valeria religar: base com outra pessoa ou rosto pequeno/de lado (o caso para que o nó foi feito), refs que
sejam só retratos limpos do rosto, e `candidates` 3 (o nó escolhe o melhor por ArcFace, ao custo de 3× o tempo).
