# Workflow `corte_quadro` (1ª etapa do `/corte`)

Câmera nova do `/corte`: o último quadro do vídeo visto de outro ângulo, mesma cena e mesmas pessoas. Base: o `edicao`
(Qwen-Image 2.1 + Unlocked + Consistency) com o LoRA de câmera do `qwen21_multicamera` (`qwen-image-2.1-qma-camera-angles`,
força 1.0) e os ajustes dele (30 passos, CFG 3, resolution 1024). Testado na GPU em 02/12/2026 (Claude Code).

| ID | Nó | Valor | Por quê |
|---|---|---|---|
| 1 | UNETLoader | qwen_image_2.1_bf16 | modelo |
| 2 | LoRA Unlocked V1 | 0.7 | nudez; 1.0 deu o mesmo resultado |
| 15 | LoRA QMA Camera Angles | 1.0 | a câmera nova (gramática `<qma>`) |
| 14 | LoRA Consistency | 0.0 | 0 / 0.3 / 0.5 deram saídas praticamente iguais com a mesma seed: sem efeito aqui |
| 4 | QwenImage21Cache | | |
| 7 | LoadImage | campo `imagem` | o último quadro do vídeo (image 1) |
| 17 → 18 | LoadImage → ImageScaleToTotalPixels 0.6 MP | campo `ref1` (opcional) | a foto base da modelo (image 2): só o rosto. Sem `ref1` o agente manda o próprio quadro, e a frase continua valendo |
| 16 | StringConcatenate | campo `positivo` em `string_a` | o servidor manda só `<qma> {azimute} {elevação} {distância}`; a frase fixa vem em `string_b` |
| 8 | TextEncodeQwenImage21 | negativo, resolution 1024 | ~768×1344 num quadro 9:16 |
| 9 | KSampler | 30 passos, CFG 3, euler/simple, campo `seed` | |
| 11 | SaveImage | `solo_render/corte` | saída |

Frase fixa (nó 16): *same two people, same outfit, same room; keep everyone's exact pose, body direction and position
from image 1; image 2 is only a reference for the woman's facial features where her face is visible, never copy its
pose, outfit, framing or background*.

## Testes (02/12/2026, quadros reais de casal #164, #193, #202, #210; nada disso vai para o git)

- **Tempo:** 136–145 s sozinho na GPU (~330 s se o agente roda outro pedido junto); com a foto como image 2, ~170 s.
- **Turbo do Qwen 2.1** (LoRA `turbo_lora_avg_rank_178`, CFG 1): 8 passos = 42 s, 12 passos = 50 s, mas com fantasmas,
  cara de colagem e rabiscos no chão. Recusado.
- **Ângulos** (3/4 frente, 3/4 costas, perfil, costas, de baixo, de cima, close, aberto): os 15 do lote 2 mantiveram
  a cena, as duas pessoas, a roupa/nudez e o quarto. O azimute é relativo a ela (210, já de costas, em "back view"
  continua de costas). O único que a perdeu (193 3/4 costas) voltou com a frase "same two people, same outfit, same room".
- **ArcFace dela contra a foto base** (insightface buffalo_l). O vídeo já se afastou da foto (no quadro original fica
  em 0.0–0.15), então a comparação é antes × depois na mesma pose:

| Quadro / ângulo | sem foto | foto + frase curta ("face comes from image 2") | foto + frase fixa atual |
|---|---|---|---|
| 193 close 3/4 | 0.10 | 0.51 | 0.28 |
| 193 3/4 médio | 0.13 | 0.26 | 0.28 |
| 193 de baixo | 0.11 | 0.19 | — |
| 164 close | −0.03 | 0.57 (virou retrato dela, o homem sai) | rosto coberto, como no original |
| 164 de baixo | 0.44 | 0.58 | — |
| 210 (ela de costas) close | — | 0.79 (virou de frente, com a roupa da foto) | 0.76 (ainda vira de frente) |
| 210 3/4 médio | — | 0.74 (virou de frente) | de costas, como no original |
| 210 de baixo | — | 0.43 (virou o rosto) | de costas |

  A frase curta puxa mais o rosto, mas copia a pose e a roupa da foto ("pulo para a foto"). A frase fixa segura a pose
  e ainda dobra o ArcFace onde o rosto aparece. Falha que sobra: close de quem está de costas tende a virar de frente
  (a IA do `/corte` pode evitar close quando ela está de costas).
- **2ª etapa (video_ref_latente):** tirar o Add Guide do quadro 0 (variante "video_ref_corte") é pior: o vídeo começa
  ~1 s na foto base (<Picture 1>) e corta. Fica o workflow atual. Com o quadro feito com a foto, o rosto se mantém no
  trecho todo (ArcFace médio 0.49–0.53 em 6 s, contra 0.10–0.17 sem a foto).
- **`/corte` real pelo bot** (vídeo #223, 38 s, piscina): #228 quadro em 268 s (GPU dividida), a IA escolheu
  `<qma> front-left quarter view eye-level shot close-up`; #229 trecho de 6 s em 191 s. A emenda é um corte limpo
  para um plano mais fechado da mesma cena: o 1º quadro do trecho é o #228, as mesmas pessoas e a mesma pose. ArcFace
  contra o rosto dela no último 1 s antes do corte: 0.74 logo depois, 0.39 no pior momento (cabeça para trás, aos 3 s)
  e 0.72 no fim; ele de 0.62 a 0.71. Esse pedido ainda saiu sem a foto em `ref1` (o servidor não manda).

## Servidor

Para a foto chegar como image 2, `fila_render._cortar` precisa guardar a foto do rosto como `ref1` da etapa
`quadro_corte` (a mesma que o `_por_rosto` usa: `rosto_do_video(db, video)`). Enquanto não manda, o agente repete o
quadro em `ref1` e o resultado é o da coluna "sem foto" com a frase fixa.

## Depois de mudar

Rode uma vez pela interface, salve o `workflow.json` e extraia o formato API (`workflow_api.json`, com `__IMAGEM__`,
`__REF1__` e `__POSITIVO__` nos nós 7, 17 e 16). Cópia na lista do ComfyUI: `solo_render_corte_quadro.json`.
