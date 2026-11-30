# Workflow `adicionar` (`/addperson`)

Põe uma pessoa nova na foto base. Ponto de partida: o `edicao` atual (Qwen-Image 2.1 Edit + LoRA Unlocked V1 +
Consistency LoRA 1.0), com uma segunda imagem no encoder, como no `cena`. `workflow.json` = formato da interface
(também na lista do ComfyUI como `solo_render_adicionar.json`), gerado pelo frontend do ComfyUI a partir do formato
API. `workflow_api.json` = o que o agente roda, com `__IMAGEM__`, `__REF1__`, `__POSITIVO__` e `__NEGATIVO__`.

## Nós do `workflow_api.json`

| ID | `class_type` | Entradas principais | Papel |
|---|---|---|---|
| 1 | UNETLoader | `qwen_image_2.1_bf16.safetensors` | modelo |
| 2 | LoraLoaderModelOnly | `Qwen_2.1_Unlocked_V1.safetensors`, 0.7 | LoRA de conteúdo adulto |
| **14** | LoraLoaderModelOnly | `qwen-image-2.1-consistency.safetensors`, **1.0** | Consistency LoRA |
| 4 | QwenImage21Cache | auto / default | cache |
| 5 | CLIPLoader | `qwen3vl_8b_int8_convrot.safetensors`, `qwen_image` | encoder de texto |
| 6 | VAELoader | `qwen_image_2.1_vae_bf16.safetensors` | VAE |
| **7** | LoadImage | `image` = `__IMAGEM__` | **foto base** (campo `imagem`, image 1) |
| **13** | LoadImage | `image` = `__REF1__` | **pessoa a adicionar** (campo `ref1`, image 2) |
| 15 | ImageScale | lanczos, 1152×2016, center | base no tamanho da saída |
| 16 | ImageScaleToTotalPixels | lanczos, 0,8 MP, passo 32 | pessoa |
| **8** | TextEncodeQwenImage21 | `prompt` = `__POSITIVO__`, `negative_prompt` = `__NEGATIVO__`, `resolution` 0, `images.image_1` ← 15, `images.image_2` ← 16 | **instrução** (`positivo`) e `negativo` |
| **9** | KSampler | `seed`, 25 passos, CFG 1.0, euler/simple | **seed** |
| 10 | VAEDecode | | |
| **11** | SaveImage | `solo_render/adicionar` | **saída** (1152×2016) |

Manifesto: `imagem` → 7.image, `ref1` → 13.image (opcional, papel "pessoa a adicionar"), `positivo` → 8.prompt,
`negativo` → 8.negative_prompt, `seed` → 9.seed, saída 11. Os IDs seguem o `edicao` (12 é a nota lá; aqui a nota é 30).

## Teste de 30/11/2026 (RTX 5060 Ti 16 GB)

Base: a modelo de cabelo prateado e óculos sentada na beira da cama, quarto à noite (saída do `cena`). Pessoas: três
adultos sintéticos gerados no workflow `modelo` (fotos fora do repositório): um homem de corpo inteiro (camiseta
cinza), um homem só de rosto e ombros (moletom azul, cabelo cacheado) e uma mulher de corpo inteiro (vestido vermelho).
Prompts no formato do servidor ("Add the person from image 2 into image 1." + pessoa + posição + interação + "keep
… exactly the same"), mesma seed. Medidas com ArcFace (InsightFace buffalo_l): semelhança da modelo com ela mesma na
base, da pessoa nova com a foto da image 2; deslocamento do rosto da modelo; "pontos no lugar" = pontos SIFT da base
que ficaram exatamente onde estavam (a base sozinha dá 492).

| Pessoa e posição | LoRA | Modelo (sim.) | Desloc. da modelo | Pessoa (sim.) | Pontos no lugar |
|---|---|---|---|---|---|
| Homem corpo inteiro, sentado ao lado na cama | **1.0** | 0,922 | 179 px, 0,74× | 0,728 | 58 |
| | 0.7 | 0,913 | 184 px, 0,80× | 0,719 | 50 |
| | sem | 0,914 | 187 px, 0,77× | 0,729 | 51 |
| Homem rosto/busto, atrás abraçando | **1.0** | 0,896 | 304 px, 0,95× | 0,791 | 50 |
| | 0.7 | 0,909 | 345 px, 0,91× | 0,797 | 47 |
| | sem | 0,915 | 323 px, 0,99× | 0,835 | 10 |
| Mulher, em pé ao fundo perto da janela | **1.0** | 0,946 | 1 px, 1,01× | 0,511 | **218** |
| | 0.7 | 0,948 | 1 px, 1,01× | 0,533 | 212 |
| | sem | 0,931 | 3 px, 1,01× | 0,594 | 109 |

- **A pessoa aparece em todas as versões, inclusive com o LoRA a 1.0**: o Consistency LoRA não a impede de entrar
  nem de ganhar espaço. **Força escolhida: 1.0.**
- **Parecença:** os dois homens ficaram claramente as pessoas da image 2 (0,72–0,84; até o de rosto/busto ganhou um
  corpo coerente). A mulher ao fundo fica pequena (rosto de ~60 px) e pontua 0,51–0,59: reconhecível, menos fiel.
- **A modelo continua ela** (0,90–0,95) em todos os casos.
- **Quando a pessoa precisa de espaço colado à modelo (ao lado, atrás abraçando), o Qwen recompõe a foto** com ou sem
  LoRA: a modelo anda 180–345 px e encolhe até 0,74× para caber os dois no quadro, e o fundo se refaz. Escala e luz
  ficaram coerentes (mesma luz quente do abajur, tamanhos de adulto compatíveis). Quando há espaço livre (pessoa ao
  fundo), o LoRA 1.0 segura o resto da foto: o dobro de pontos no lugar em relação a sem LoRA (218 contra 109).
- **ref1 = base** (contrato, pessoa não veio): não duplica a modelo; o Qwen inventa uma pessoa pela descrição do
  prompt. Funciona, mas não é a pessoa pedida (o servidor sempre manda a foto no `/addperson`).

### Acúmulo (a saída de uma adição como base da próxima)

| Pessoas na foto | Modelo | Homem 1 | Mulher | Homem 2 | Pontos no lugar |
|---|---|---|---|---|---|
| 2 (+ homem ao lado) | 0,922 | 0,728 | | | 58 |
| 3 (+ mulher ao fundo) | 0,909 | 0,723 | 0,567 | | 35 |
| 4 (+ homem ao fundo, à esquerda) | 0,888 | 0,705 | 0,560 | 0,689 | 10 |

- Até **3 pessoas** a foto continua limpa e todo mundo se mantém.
- Com **4** ainda funciona e todos são reconhecíveis, mas é onde a qualidade cai: o quarto fica apertado, o abajur
  some atrás do 4º homem, ele sai maior do que deveria para quem "está ao fundo" e quase nada da foto original fica no
  lugar. O limite do servidor (3 adicionadas, 4 na foto) é o limite prático; passar disso não vale a pena.
- A cada passo a modelo perde um pouco (0,922 → 0,909 → 0,888): é a edição repetida, como nas edições em corrente.

**Tempo e VRAM:** 173–189 s por adição (execução medida no histórico do ComfyUI; 175–177 s sem o LoRA), pico de
14,9–15,8 GB com o offload parcial normal. `tempo_estimado_s` 185, `limite_s` 900.

## Dicas para o prompt (`INSTRUCAO` do servidor)

- Dizer o lado em relação à foto ("on her left side of the picture"), a distância ("in the background, smaller
  because he is farther") e a luz ("lit by the same warm lamp light") ajuda a escala e a luz.
- Pessoa ao fundo preserva a foto; pessoa colada na modelo faz o Qwen recompor o quadro (normal, não é erro).
