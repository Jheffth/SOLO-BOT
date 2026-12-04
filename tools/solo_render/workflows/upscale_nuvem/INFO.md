# upscale_nuvem (Versão HD)

O vídeo inteiro, já emendado, em 1080 de largura, com o SeedVR2. Só na nuvem (`"so_nuvem": true`). Comando `/hd`
(o vídeo base) ou `/hd N` (o vídeo do pedido N); no Camarim, o botão "Versão HD" (ação `wf:upscale_nuvem`).

## Velocidade: o que foi medido em 04/12/2026

Na conta reserva (RTX PRO 6000, 96 GB), sempre o mesmo corte de 10,08 s do `estudio_corrente.mp4` (242 quadros,
736x1280 → 1080x1878, 24 qps), uma variável por vez (cada linha soma a mudança às de cima):

| Rodada | Geração | Pico de VRAM | Custo estimado | Qualidade |
|---|---|---|---|---|
| a) como estava (lote 33, VAE em ladrilhos, `offload_device` cpu no nó 5) | 220,7 s | 17,9 GB | US$ 0,30 (GPU fria) | a referência |
| b) nó 5 `offload_device` none | 209,6 s | 18,0 GB | US$ 0,21 | igual |
| c) + `decode_tiled` false | 210,5 s | 45,1 GB | US$ 0,29 (GPU fria) | igual |
| c) + `encode_tiled` false | 204,8 s | 44,0 GB | US$ 0,29 (GPU fria) | igual |
| **d) + `batch_size` 65 (adotada)** | **192,0 s** | 45,9 GB | US$ 0,19 | igual |
| d) + `batch_size` 97 | 213,5 s | 45,2 GB | US$ 0,21 | igual |
| d) + `batch_size` 129 | 190,5 s | 52,3 GB | US$ 0,19 | igual |
| f) como a c), lote 33, + VAE compilado (`torch.compile`); não adotada | 388,1 s (~230 s são compilação) | 74,0 GB | US$ 0,47 (GPU fria) | igual |

**Onde o tempo vai (rodada adotada, por quadro calculado):** decodificar 0,385 s, codificar 0,17 s, ampliar (o modelo
3B) 0,11 s, montar (correção de cor e arquivo) 0,07 s. A decodificação é mais da metade do pedido.

**O que os números dizem.** O custo por quadro do VAE é o mesmo com ou sem ladrilhos e com qualquer tamanho de lote
(0,385 s por quadro decodificado em todas as rodadas): não havia economia de memória segurando a GPU, é a conta do
VAE em 1080x1878. O ganho que existe vem de tirar o vaivém para a CPU (b), de codificar sem ladrilhos (c) e de repetir
menos quadros entre os lotes (d: 3 de sobreposição a cada 65 em vez de a cada 33). Lote 97 saiu mais lento só porque
o último lote é preenchido até o tamanho cheio (291 quadros calculados para 242); em vídeo longo isso pesa pouco. Acima
de 65 não há ganho medido, e o lote de 65 desperdiça menos num vídeo curto: por isso ficou em 65, e não no maior que cabe.

**Qualidade.** Três quadros (início, meio e fim) de cada rodada contra a referência, mais duas medidas no vídeo
inteiro: a diferença média por quadro (1 a 2 em 255) e o salto entre quadros vizinhos (nenhum fora do padrão nos limites
de lote). Cor idêntica (desvio médio de 0,02 em 255), sem ladrilho aparente, sem emenda. A prancha fica fora do
repositório: `%LOCALAPPDATA%\Solo\Render\testes\hd_ajuste\prancha_hd.png` (e os `.mp4`, `.json` e `.log` de cada rodada).

**Depois da mudança:** ~0,79 s de GPU por quadro do vídeo (eram ~0,91), contando o preenchimento do último lote. Dá
~19 s de GPU por segundo de vídeo em 24 qps (eram ~22) e ~24 s em 30 qps (a danca2).

| Vídeo (24 qps) | Tempo de GPU | Espera total (com a GPU ligando e a entrega) | Custo estimado |
|---|---|---|---|
| 30 s | ~9,5 min | ~11,5 min | ~US$ 0,65 |
| 1 min | ~19 min | ~21 min | ~US$ 1,20 |
| 1 min 45 s | ~33 min (eram ~39) | ~35 min | ~US$ 2,05 |

O custo é o da Modal por segundo de contêiner ligado (GPU, CPU e memória: ~US$ 0,00098/s nas medidas), com 60 s de
GPU ligada depois do pedido e ~25 s de arranque frio. Fora da GPU o pedido gasta ~2 min: a GPU ligar, a nuvem
entregar o arquivo ao agente e o agente enviar ao Solo Bot. O manifesto prevê `tempo_fixo_s` 110 +
`tempo_por_segundo_video_s` 20 × a duração (um meio-termo: o servidor não sabe os qps do vídeo antes de começar).

## Teste real de ponta a ponta em 04/12/2026 (configuração nova)

Pedido `#434` pelo mesmo caminho do `/hd` e do botão do Camarim (`fila_render.pedir_hd`), sobre a dancinha `#399`
(15 s, 30 qps, 720x1280 → 1080x1920), na conta reserva. Não havia vídeo de ~30 s com arquivo no servidor.

| Medida | Valor |
|---|---|
| Resposta ao pedir | "Versão HD `#434` do vídeo #399 (15 s) na fila, na nuvem. Deve levar cerca de 6 min." (com o manifesto de então; com o de agora diria ~7 min) |
| Do pedido à entrega | 8 min 6 s (30 s de fila e arranque, 25 s do ComfyUI subindo, 360 s de geração, ~1 min 40 s de entrega) |
| Geração | 360,3 s com a GPU fria: 7 lotes de 65 quadros, 0,80 s por quadro |
| Pico de VRAM | 48,6 GB |
| Custo estimado | ~US$ 0,45 (o Admin previa ~US$ 0,42) |
| Saída | 36,8 MB; pedido `#434` no Solo Bot; cópia cheia na VPS em `/dados/Solo/Render/resultados/2026-12-04/render_434.mp4` |

O andamento visto no servidor, sem buracos: `Lendo o vídeo 2/7` … `7/7`, `Ampliando 1/7` … `7/7`,
`Decodificando 1/7` … `7/7` (de 37% a 79%), `Montando o vídeo` (86%), `Enviando` (98%), sempre com "faltam ~N min" pela
velocidade real. No meio do pedido outra sessão fez push e a VPS recriou os contêineres: o agente voltou e retomou a
mesma tarefa da nuvem ("Retomo o pedido #434 … 38 s"), sem gerar de novo.

**VAE compilado (`torch.compile`): medido, pronto e DESLIGADO.** Com o nó `SeedVR2TorchCompileSettings` ligado ao VAE
(`torch_compile_args` do nó 4), a imagem sai idêntica à da configuração adotada (mesmas medidas quadro a quadro) e o
VAE fica ~30% mais rápido: 0,118 s por quadro para codificar (era 0,17) e 0,275 s para decodificar (era 0,385).

| Rodada (corte de 10 s, lote 65) | Geração | Compilação | Pico de VRAM | Custo estimado |
|---|---|---|---|---|
| sem compilar (a adotada) | 192,0 s | — | 45,9 GB | US$ 0,19 |
| compilando do zero (GPU fria) | 385,5 s e 476,6 s | ~230 a 300 s | 71,2 e 87,2 GB | US$ 0,46 e 0,57 |
| 2º pedido no mesmo contêiner | **150,2 s** | nenhuma | 40,7 GB | US$ 0,15 |
| contêiner novo, cache guardado no volume | 208,8 s | ~55 s | **95,0 GB** | US$ 0,29 |

- **O cache guardado funciona.** O app da Modal traz o cache de compilação do volume `solo-render-compilacao` ao subir
  e o guarda depois de cada pedido que compilou algo (`nuvem/cache_compilacao.py`: 7265 arquivos, 209 MB num `.tar`).
  Num contêiner novo a compilação cai de ~4 a 5 min para ~55 s.
- **Quanto renderia:** com a GPU fria e o cache guardado, compensa acima de ~13 s de vídeo: ~12% a menos em 30 s,
  ~17% em 1 min, ~19% em 1 min 45 s (~6 min a menos). Com a GPU ainda ligada do pedido anterior, ~22%.
- **Por que está desligado:** o pico de VRAM foi a 87 GB compilando e a 95 GB carregando o cache, de 96 GB. O teste
  foi em 1080x1878; a dancinha sai em 1080x1920 (2% mais pixels) e pode não caber. Faltar memória na nuvem é pedido
  perdido e pago. Além disso, o primeiro pedido de cada formato de vídeo novo paga a compilação inteira (+4 a 5 min),
  o cache vale por formato (resolução e tamanho do lote) e uma imagem nova da Modal (outro PyTorch) o invalida.
- **Para ligar com segurança** falta medir o pico com lote 33 (a rodada f, sem cache, ficou em 74 GB) e num vídeo de
  1080x1920. Ligar é acrescentar o nó 8 (`SeedVR2TorchCompileSettings`: inductor, default) e `"torch_compile_args":
  ["8", 0]` no nó 4; a infraestrutura já está publicada nas duas contas e não faz nada enquanto nenhum workflow compila.
- Rodada f (a primeira, lote 33, sem cache): 388,1 s, dos quais ~230 s de compilação; 6,1 → 3,9 s por lote na
  codificação e 12,7 → 9,1 s na decodificação.
**Gasto dos testes:** ~US$ 2,14 estimados nas 8 rodadas da tabela de cima (teto de US$ 3), ~US$ 0,45 do teste real de
ponta a ponta e ~US$ 1,47 nas 4 rodadas do VAE compilado (pedidas depois, à parte).

**Modelo 7B:** não testado (o teto de gasto dos testes ficou para as rodadas acima). Ele só muda a fase "ampliar", que
é 14% do tempo: deixaria o pedido mais lento; a comparação de qualidade fica para quando o dono quiser ver.

## Teste real de 02/12/2026 (configuração antiga)

O vídeo da corrente de teste (`estudio_corrente.mp4`: 23,6 s, 566 quadros, 736x1280, com som), pelo
`nuvem/teste_estudio.py hd` contra um app temporário:

| Medida | Valor |
|---|---|
| Saída | 1080x1878, 566 quadros, 24 qps, com o som; 40,5 MB |
| ComfyUI subir (GPU fria) | 22 s |
| Geração | 515 s (~22 s por segundo de vídeo; 30 s de vídeo ≈ 11 min) |
| Pico de VRAM | 17,9 GB |
| Custo | US$ 0,51 (30 s de vídeo ≈ US$ 0,65), mais ~US$ 0,11 de espera se for o único pedido |

- **Rosto:** continua o mesmo nos quatro trechos (sardas, óculos, sorriso, formato do rosto). A nitidez medida
  triplica (164 → 532 no 1º trecho, 100 → 316 no último); brilho, contraste e saturação ficam a ±2 do original.
- **Cuidado:** o SeedVR2 desenha os contornos com mais força (armação dos óculos, cílios, fios do cabelo). De perto,
  dá um leve aspecto de imagem "afiada demais". Vale olhar o arquivo antes de adotar para tudo.
- **Sobra GPU:** o pico de 17,9 GB mostrava que os lotes de 33 quadros usavam pouco dos 96 GB. Os lotes maiores foram
  testados em 04/12/2026 (seção acima).
- Arquivos: `%LOCALAPPDATA%\Solo\Render\testes\estudio_hd_estudio_corrente.mp4` e o `.json` ao lado.
- O pedido de ponta a ponta foi feito em 04/12/2026 (seção acima).

## Origem

`upscale_seedvr2_video.json` da lista de workflows do ComfyUI do PC (nós do `ComfyUI-SeedVR2_VideoUpscaler`, no mesmo
commit do PC), convertido para o formato de API. Mudou só o que economizava memória:

### PC x Nuvem

| Nó | PC | Nuvem |
|---|---|---|
| 3 SeedVR2LoadDiTModel | `blocks_to_swap` 32, `offload_device` cpu | 0 e `none` (o modelo fica inteiro na GPU) |
| 4 SeedVR2LoadVAEModel | `offload_device` cpu | `none` |
| 4 SeedVR2LoadVAEModel | `encode_tiled` e `decode_tiled` true (ladrilhos de 1024 e 768) | os dois false (desde 04/12/2026: o quadro inteiro cabe; pico de ~46 GB) |
| 5 SeedVR2VideoUpscaler | `batch_size` 33 | 65 (desde 04/12/2026) |
| 5 SeedVR2VideoUpscaler | `offload_device` cpu | `none` (desde 04/12/2026) |

Iguais: `seedvr2_ema_3b_fp8_e4m3fn` (3,2 GiB) e `ema_vae_fp16` (0,5 GiB), enviados do PC para o volume;
`resolution` 1080 (o lado menor, a largura no vídeo vertical), 3 quadros de sobreposição entre os lotes
(`uniform_batch_size` ligado), correção de cor `lab`, seed 42. O som e o fps saem do próprio vídeo
(`GetVideoComponents` → `CreateVideo`).

## Progresso e previsão

- O SeedVR2 faz tudo num nó só (codifica, amplia, decodifica e monta, cada fase em lotes) e a barra dele não separa as
  fases: o pedido parecia parado no fim. O agente (PC e nuvem) lê do terminal do ComfyUI as linhas
  `Encoding batch N/M`, `Upscaling batch N/M` e `Decoding batch N/M` e o Camarim e o `/render` mostram
  `Lendo o vídeo 3/8`, `Ampliando 5/8`, `Decodificando 41/85`, `Montando o vídeo`, `Enviando`.
- A barra anda pelos pesos medidos, no bloco `"progresso": {"fases": {...}}` do manifesto.
- Antes de começar, o `/hd` e o botão do Camarim dizem quanto deve levar: `tempo_fixo_s` +
  `tempo_por_segundo_video_s` × a duração do vídeo (manifesto). O custo previsto aparece só na aba Admin.

## Como o pedido anda

- O campo `video` é do tipo `video_base`: o agente manda o vídeo base inteiro (a cópia local em qualidade cheia, ou a
  do Solo Bot) para o nó `LoadVideo`.
- O resultado é um vídeo **avulso**: não vira o vídeo base. O `/continuar` e o `/estender` seguem do original, porque
  um trecho novo emendado num vídeo de 1080 seria ampliado e perderia a nitidez.
- `/hd local` e `/render local N` são recusados. Se a nuvem falhar, o aviso manda tentar de novo com `/hd N`; o vídeo
  original não muda.
- Vídeo final acima de 50 MB é recomprimido pelo agente para a entrega; a cópia cheia fica na pasta de resultados.
