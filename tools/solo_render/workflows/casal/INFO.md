# casal (Juntar casal)

Duas pessoas, cada uma de uma foto (ou de um quadro tirado de um vídeo), numa foto nova com as duas juntas. É o
`qwen21_casal_2_pessoas.json` da lista de workflows do ComfyUI convertido para o formato de API, sem mudar a lógica.
Como o pedido chega (Estúdio, chat e editor do Camarim) e como a IA escreve o prompt: `RENDER.md`, seção "Juntar casal
e corte de câmera no editor".

## Nós do `workflow_api.json`

| ID | `class_type` | Entradas principais | Papel |
|---|---|---|---|
| 1 | UNETLoader | `qwen_image_2.1_bf16.safetensors` | modelo |
| 4 | QwenImage21Cache | auto / default, modelo ← 1 | cache |
| 5 | CLIPLoader | `qwen3vl_8b_int8_convrot.safetensors`, `qwen_image` | encoder de texto |
| 6 | VAELoader | `qwen_image_2.1_vae_bf16.safetensors` | VAE |
| **7** | LoadImage | `image` = `__IMAGEM__` | **pessoa 1** (campo `imagem`, Picture 1) |
| **8** | LoadImage | `image` = `__REF1__` | **pessoa 2** (campo `ref1`, Picture 2) |
| **9** | TextEncodeQwenImage21 | `prompt` = `__POSITIVO__`, `negative_prompt` = `__NEGATIVO__`, `resolution` 1024, `image_1` ← 7, `image_2` ← 8 | **prompt** |
| 13 | EmptyHunyuanImageLatent | 1536x2688 (o nó gera a metade: 768x1344) | formato da foto (não existe no original) |
| **10** | KSampler | `seed`, 25 passos, CFG 1.0, euler / simple, latente ← 13 | **seed** |
| 11 / **12** | VAEDecode / SaveImage `solo_render/casal` | | **saída** |

- **Sem LoRA**, como no original: lá a Unlocked e a Turbo estão desligadas "para preservar os rostos". A nota do
  workflow sugere ligar a Unlocked a 0,4–0,7 quando a cena pedir; isso não foi feito aqui.
- **Tamanho da foto: sempre 768x1344 (4:7).** No original, a foto nasce no formato da Picture 1 (o latente que o nó 9
  devolve). Com a tesoura do editor a Picture 1 pode ser um recorte estreito de uma pessoa (256x832, por exemplo), e a
  foto do casal saía numa tira de 576x1856, ruim para animar. O nó 13 fixa o formato; é a única diferença de lógica em
  relação ao workflow do ComfyUI.
- **Negativo padrão:** o do original ("lowres, blurry, deformed, bad anatomy, extra fingers, merged faces, text,
  watermark").
- Modelos: os mesmos do `edicao` e do `adicionar`; nada novo no volume da nuvem.

## Prompt

O formato que funciona é o do original: "Picture 1 is ... Picture 2 is ... Create one photorealistic photo of the two of
them together, ... Keep the exact same face, hair and body of each person from their reference. Sharp focus, natural
skin texture." No servidor quem escreve isso é a IA (`INSTRUCAO_CASAL`), vendo as duas fotos e a ideia da pessoa. Se
uma foto mostra mais de uma pessoa, a IA diz qual usar ("the man on the left of Picture 2").

## Teste de 03/12/2026 (RTX 5060 Ti 16 GB)

Uma rodada no ComfyUI do PC com `nuvem/teste_real.py --onde local --workflow casal` (seed 3737): Picture 1 = a capa da
modelo (1008x1792), Picture 2 = uma foto com um homem e uma mulher, e o prompt pedindo "the bald man with a goatee on
the left" ao lado da modelo, com o braço na cintura dela, numa sala. Rodou sem erro em **167 s** e saiu em 768x1376. O
homem e a modelo ficaram reconhecíveis e o braço na cintura apareceu. Como a Picture 2 já trazia um casal no mesmo
enquadramento, a foto nova ficou muito parecida com ela: para avaliar a mistura de verdade, use duas fotos com uma
pessoa cada. Não foi medido: semelhança de rosto (ArcFace), a nuvem e o caminho inteiro pelo editor do Camarim.

`tempo_estimado_s` 150, `limite_s` 900.
