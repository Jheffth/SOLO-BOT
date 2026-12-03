# video_ref_nuvem, video_ref_latente_nuvem e corte_nuvem

As variantes de **qualidade estúdio** dos vídeos, só para a GPU da nuvem (RTX PRO 6000, 96 GB). Entram ao lado de
`video_ref` e `video_ref_latente`, que não mudaram. Só rodam com `RENDER_NUVEM_ESTUDIO=1` no `.env` da VPS (desligada
por padrão). Regras de ligação e da corrente: `RENDER.md`, seção "Qualidade estúdio na nuvem".

| Pasta | Nasce de | Serve |
|---|---|---|
| `video_ref_nuvem` | `video_ref` | Animar, Estender, Continuar |
| `video_ref_latente_nuvem` | `video_ref_latente` | os mesmos, com continuação em latente |
| `corte_nuvem` | `video_ref_latente` | o trecho de vídeo do `/corte` |

## O que muda em relação ao workflow do PC

Mesmos nós, mesmas ligações e mesmo manifesto. Mudam só estas entradas (o teste
`test_variante_tem_a_mesma_estrutura_do_workflow_do_pc` garante):

| Nó | PC | Nuvem |
|---|---|---|
| 1 UNETLoader | `minimax_h3_ref2va_pruned_int8_convrot` (19,5 GiB) | `minimax_h3_ref2va_bf16` (61,7 GiB, o modelo completo) |
| 4 CLIPLoader | `qwen3vl_32b_minimax_h3_nvfp4_awq` (14,6 GiB) | `qwen3vl_32b_minimax_h3_int8_convrot` (25,3 GiB) |
| 5 VAELoader | `minimax_h3_video_vae_int8_convrot` (2,6 GiB) | `minimax_h3_video_vae_fp16` (4,9 GiB) |
| 8 e 9 | 512x896 | **736x1280** |
| 18 e 32 | prefixo do arquivo | prefixo com o nome da variante |

Iguais: LoRA turbo `minimax_h3_ref2v_turbo_4step_v0.1` (1.0, 4 passos), `MysticXXX_MMH3-V5-ref2va` (0.8), sampler
`res_multistep`, o texto fixo do nó 22, o `Add Guide`, o Motion Context (22 quadros) e o PNG do último quadro.

- **Por que 736 e não 720:** o H3 só aceita lados múltiplos de 32. Com 720x1280 o sampler falha (`shape ... is
  invalid`). 736x1280 é o mais próximo e quase a proporção 4:7 das fotos (0,575 contra 0,571); o `ImageScale` corta
  pelo centro, sem deformar.
- **Por que o codificador int8 e não o bf16:** o modelo completo (61,7 GiB) e o Qwen bf16 (48 GiB) não cabem juntos
  nos 96 GB. Com o int8, o pico de VRAM medido foi de 94,5 GB.
- **Modelos:** os três arquivos novos existem só no volume da Modal (`modelos_extras.json`, `so_nuvem`), baixados com
  `baixar_do_hf` de `Comfy-Org/MiniMax-H3`. Nada foi para o PC.
- **Latente:** cada trecho salva ~16 MB (no PC, ~8 MB). O latente da nuvem não serve ao PC nem o contrário (modelo e
  resolução diferentes); o de `corte_nuvem` serve a `video_ref_latente_nuvem` (`latente.aceita_de` no manifesto).

## Compatibilidade das LoRAs com o modelo completo

O Mystic V5-ref2va e o turbo ref2v de 4 passos foram treinados para o Ref2VA e carregam inteiros no bf16: o log do
ComfyUI mostra os mesmos 210 pesos alterados no modelo reduzido e no completo (128 do turbo + 82 do Mystic), sem
nenhum aviso de chave não carregada. O turbo `fl2v_turbo_8step_v1.0` (feito para o FL2V) também carrega no Ref2VA (210
pesos) e gera vídeo válido.

## Teste real de 02/12/2026

Mesma foto (a capa da modelo, uma mulher adulta), mesmo prompt ("she smiles softly and slowly turns her head to look
over her shoulder, the camera does not move"), seed 3737, 6 s (141 quadros). Rodado com `nuvem/teste_estudio.py`
contra um app temporário (`modal run app.py::servir_pasta`), sem publicar. Custo = segundos de GPU x US$ 0,000942.

| | Modelo e resolução | Passos | Geração | Pico de VRAM | Custo |
|---|---|---|---|---|---|
| a | int8 reduzido, 512x896 (o `video_ref` de hoje) | turbo 4 | 71,5 s (GPU fria, +23 s do ComfyUI) | 38,7 GB | US$ 0,089 |
| b | bf16, 512x896 | turbo 4 | 103,9 s (1ª carga do bf16) | 93,7 GB | US$ 0,098 |
| c | bf16, 736x1280 | turbo 4 | 97,8 s (GPU fria, +22 s do ComfyUI); 91,6 a 100,7 s quente | 94,5 GB | US$ 0,09 a 0,11 |
| d | bf16, 736x1280 | turbo 8 (`fl2v_turbo_8step`) | 127,8 s | 94,5 GB | US$ 0,120 |
| d2 | bf16, 736x1280 | 20, sem turbo | 282,9 s | 94,0 GB | US$ 0,267 |

- **Onde vai o tempo:** o ComfyUI da nuvem roda com `--cache-none` e relê os modelos a cada pedido. Com o bf16 são
  ~92 GiB por trecho, e por isso a GPU quente quase não ganha da fria (91 a 100 s contra 98 s). Com o int8, um trecho
  quente leva ~26 s (medido antes, no `RENDER.md`). A variante custa perto de 4x mais por trecho quente.
- **O que se vê:** o rosto é o mesmo nas cinco. `a` e `b` são quase o mesmo vídeo (mesmo movimento; o bf16 em 512x896
  muda pouco). `c` segue o prompt (ela vira e olha por cima do ombro) com sardas, óculos e renda bem mais definidos.
  `d` e `d2` mexem menos: ela inclina a cabeça e quase não vira; o `d2` sai um pouco mais escuro e macio.
- **Corrente de 4 trechos** (`video_ref_latente_nuvem`, seeds 3737 a 3740, latente de um para o outro, emenda e âncora
  de cor do agente): 566 quadros, 23,6 s. Mesmo rosto, óculos e roupa do começo ao fim, sem corte visível. Brilho
  58,5 → 56,3, contraste 47,6 → 44,2, saturação 0,42 → 0,47: a cor não desvia. A nitidez medida cai de 164 para 100,
  mas o enquadramento muda (ela senta e se aproxima), então o número mistura conteúdo e perda; a olho, o último
  trecho segue nítido. 91,6 a 100,7 s por trecho, US$ 0,37 no total.
- **Arquivos** (fora do repositório, em `%LOCALAPPDATA%\Solo\Render\testes`): `estudio_a.mp4`, `estudio_b.mp4`,
  `estudio_c.mp4`, `estudio_d_turbo8.mp4`, `estudio_d_20passos.mp4`, `estudio_lado_a_lado.mp4` (a | b | c | d),
  `estudio_folha.jpg`, `estudio_corrente.mp4` e os `.json` com os tempos.

**Escolhido como padrão da variante:** `c` (bf16, 736x1280, turbo 4). A âncora de cor (`ANCORA_PESO` 0,35) ficou
como está: a corrente não mostrou desvio de cor diferente.

## Pendências

- O `Save Latent` do Motion Context aceita `clip_index` até 9999. O agente grava ali o número do pedido; quando os
  pedidos passarem de 9999 o nó vai recusar (vale também para o `video_ref_latente` do PC).
- Durações acima de 6 s e duas pessoas em quadro não foram testadas em 736x1280.
