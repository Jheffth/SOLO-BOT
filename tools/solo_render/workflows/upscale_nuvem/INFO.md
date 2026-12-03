# upscale_nuvem (Versão HD)

O vídeo inteiro, já emendado, em 1080 de largura, com o SeedVR2. Só na nuvem (`"so_nuvem": true`). Comando `/hd`
(o vídeo base) ou `/hd N` (o vídeo do pedido N); no Camarim, o botão "Versão HD" (ação `wf:upscale_nuvem`).

## Teste real de 02/12/2026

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
- **Sobra GPU:** o pico de 17,9 GB mostra que os lotes de 33 quadros usam pouco dos 96 GB. Lotes maiores (ou o
  modelo 7B) são o próximo teste; não mexi para manter o workflow igual ao do PC.
- Arquivos: `%LOCALAPPDATA%\Solo\Render\testes\estudio_hd_estudio_corrente.mp4` e o `.json` ao lado.
- Falta um pedido de ponta a ponta pelo bot (`/hd`) e pelo botão do Camarim.

## Origem

`upscale_seedvr2_video.json` da lista de workflows do ComfyUI do PC (nós do `ComfyUI-SeedVR2_VideoUpscaler`, no mesmo
commit do PC), convertido para o formato de API. Mudou só o que economizava memória:

| Nó | PC | Nuvem |
|---|---|---|
| 3 SeedVR2LoadDiTModel | `blocks_to_swap` 32, `offload_device` cpu | 0 e `none` (o modelo fica inteiro na GPU) |
| 4 SeedVR2LoadVAEModel | `offload_device` cpu | `none` |

Iguais: `seedvr2_ema_3b_fp8_e4m3fn` (3,2 GiB) e `ema_vae_fp16` (0,5 GiB), enviados do PC para o volume;
`resolution` 1080 (o lado menor, a largura no vídeo vertical), lotes de 33 quadros com 3 de sobreposição, correção de
cor `lab`, VAE em ladrilhos, seed 42. O som e o fps saem do próprio vídeo (`GetVideoComponents` → `CreateVideo`).

## Como o pedido anda

- O campo `video` é do tipo `video_base`: o agente manda o vídeo base inteiro (a cópia local em qualidade cheia, ou a
  do Solo Bot) para o nó `LoadVideo`.
- O resultado é um vídeo **avulso**: não vira o vídeo base. O `/continuar` e o `/estender` seguem do original, porque
  um trecho novo emendado num vídeo de 1080 seria ampliado e perderia a nitidez.
- `/hd local` e `/render local N` são recusados. Se a nuvem falhar, o aviso manda tentar de novo com `/hd N`; o vídeo
  original não muda.
- Vídeo final acima de 50 MB é recomprimido pelo agente para a entrega; a cópia cheia fica na pasta de resultados.
