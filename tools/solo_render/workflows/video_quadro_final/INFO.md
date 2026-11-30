# Workflow `video_quadro_final` (a pessoa entrando num vídeo que já existe)

Vídeo que vai de um primeiro quadro até um último quadro dados. Ponto de partida: o `video_mystic` atual (MiniMax H3
fl2va + Turbo 8 passos + Mystic XXX v5 a 0.8, 512×896, 24 fps, com áudio). O nó `MiniMaxH3ImageToVideo` tem as duas
entradas opcionais `first_frame` e `last_frame`; aqui as duas estão ligadas. `workflow.json` = formato da interface
(também na lista do ComfyUI como `solo_render_video_quadro_final.json`), gerado pelo frontend do ComfyUI a partir do
formato API. `workflow_api.json` = o que o agente roda, com `__IMAGEM__`, `__REF1__` e `__POSITIVO__`.

Uso previsto: o último quadro do vídeo anterior vai em `imagem`; o mesmo quadro já com a pessoa (saída do
`adicionar`) vai em `ref1`; o clipe novo leva de um ao outro e o agente emenda no vídeo anterior.

## Nós do `workflow_api.json`

Iguais ao `video_mystic` (1–18), mais dois:

| ID | `class_type` | Entradas principais | Papel |
|---|---|---|---|
| **7** | LoadImage | `image` = `__IMAGEM__` | **primeiro quadro** (campo `imagem`) |
| 8 | ImageScale | lanczos, 512×896, center | → `first_frame` |
| **20** | LoadImage | `image` = `__REF1__` | **último quadro** (campo `ref1`, papel "quadro final") |
| 21 | ImageScale | lanczos, 512×896, center | → `last_frame` |
| **9** | MiniMaxH3ImageToVideo | `prompt` = `__POSITIVO__`, 512×896, `length`, `first_frame` ← 8, `last_frame` ← 21 | **prompt** e **duração** |
| **10** | RandomNoise | `noise_seed` | **seed** |
| 3 | LoraLoaderModelOnly | `MysticXXX_MMH3-V5.safetensors`, 0.8 | LoRA Mystic (fixo) |
| 17 / **18** | CreateVideo 24 fps / SaveVideo `solo_render/video_quadro_final`, mp4 h264 | | **saída** |

Manifesto: `imagem` → 7.image, `ref1` → 20.image (opcional, papel "quadro final"), `positivo` → 9.prompt,
`duracao` → 9.length (padrão 6, fps 24, mais −8, min 3, max 15, como no `video_mystic`), `seed` → 10.noise_seed,
saída 18 (vídeo).

## Teste de 30/11/2026 (RTX 5060 Ti 16 GB)

Primeiro quadro: a modelo sozinha sentada na beira da cama, quarto à noite. Último quadro: o mesmo quadro com um homem
sentado ao lado dela (saída do `adicionar`). Prompt: "a man walks in from the left and stops next to her, she turns
to him". Arquivos de teste fora do repositório. PSNR = semelhança entre quadros (acima de ~30 dB é praticamente igual).

| Duração | Quadros | Tempo | 1º quadro × imagem inicial | Último × quadro final | Áudio |
|---|---|---|---|---|---|
| 6 s | 141 (5,88 s) | 243 s | 34,1 dB | 35,7 dB | AAC 32 kHz |
| 8 s | 192 (8,00 s) | 354 s | 34,3 dB | 35,9 dB | AAC 32 kHz |
| 6 s, `ref1` = base | 141 | 233 s | — | 40,3 dB entre o 1º e o último | AAC 32 kHz |

- **A entrada ficou natural:** o homem aparece pela esquerda, atravessa na frente da câmera, ela vira o rosto para
  ele e ele senta ao lado dela, terminando exatamente no quadro final. Sem corte: a maior diferença entre quadros
  seguidos foi ~7 (movimento rápido, um corte daria 30+). Em 6 s o "sentar" é rápido (uns 4 quadros); 8 s dá mais
  folga para a ação.
- **O primeiro quadro bate com a imagem inicial** (34 dB, a diferença é só a compressão), então a emenda com o vídeo
  anterior não pula. O último bate com o quadro final.
- **Som:** sai junto, como no `video_mystic` (o MiniMax gera o áudio).
- **`ref1` = base** (contrato): funciona normalmente; o vídeo começa e termina no mesmo quadro (ela sorri, inclina a
  cabeça e volta à pose).
- Pico de VRAM: 15,6 GB, com o offload parcial normal (modelo de 20 GB e encoder de 15 GB não cabem inteiros).

`tempo_estimado_s` 250 (6 s), `limite_s` 2000, como no `video_mystic`: o primeiro e o último quadro não mudaram o
tempo (6 s: 233–243 s contra 221–243 s do `video_mystic`).

## O que não funcionou / cuidados

- Os dois quadros precisam ser **o mesmo enquadramento**: o MiniMax inventa a transição entre eles, e um último quadro
  muito diferente (o `adicionar` recompõe a foto quando a pessoa fica colada na modelo, ver INFO.md dele) vira um
  movimento de câmera ou um "deslizar" da modelo no meio do vídeo. No teste a modelo se deslocou ~180 px entre o
  primeiro e o último quadro e o MiniMax resolveu isso com naturalidade (ela se ajeita na cama), mas quanto maior a
  diferença, maior o risco.
- A emenda de cor (correção feita pelo agente no `/estender`) continua necessária: o 1º quadro sai muito parecido,
  mas não idêntico (34 dB).
