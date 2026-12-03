# upscale_nuvem (Versão HD)

O vídeo inteiro, já emendado, em 1080 de largura, com o SeedVR2. Só na nuvem (`"so_nuvem": true`). Comando `/hd`
(o vídeo base) ou `/hd N` (o vídeo do pedido N); no Camarim, o botão "Versão HD" (ação `wf:upscale_nuvem`).

**Ainda não rodou de verdade.** O workflow, o comando, o botão e os testes automatizados estão prontos, e os modelos
estão no volume; o teste real (tempo, custo, rosto) ficou para depois do ok de custo.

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
