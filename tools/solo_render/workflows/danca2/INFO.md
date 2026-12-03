# danca2 — Dançar com o Wan Animate 2 (só na nuvem)

A pessoa da foto repete o movimento de um vídeo de referência com o **Wan Animate 2**. Diferente do Animate 1 (`danca`
no PC, `danca_nuvem` na Modal), ele lê o vídeo direto, sem transformar a dançarina em esqueleto de pose, e o **fundo vem
do texto**, não da foto. Comando do bot: vídeo com a legenda `/danca2 [8s] [cenário]`. No Camarim: "Dançar (Animate 2)".

**Só roda na nuvem** (`"so_nuvem": true` no manifesto): o modelo bf16 tem 30,5 GB e não existe no PC. O Solo Bot manda
todo pedido para a nuvem, recusa `/render local N` e, se a nuvem falhar, oferece refazer com o `/danca` (Animate 1) no
PC (`/render danca N`). Nada deste workflow foi instalado ou testado no PC.

## Origem

Template oficial `video_wan_animate2.json` do ComfyUI 0.46.0 (versão **base**, a que emenda vídeos longos sozinha com o
loop), convertido para o formato de API pela tela do ComfyUI (`app.graphToPrompt()`) em 02/12/2026. O que mudou:

| O quê | Template | Aqui |
|---|---|---|
| Modelo (`672:578`) | `wan_animate_2_int8_convrot` (15,5 GB) | `wan_animate_2_bf16` (30,5 GB) |
| Cache do Animate 2 (`672:594`) | `gpu` / `int8` | `gpu` / `default` (sem economia de memória) |
| Resolução (`672:600`) | 482x854 | **720x1280** vertical (o vídeo é ajustado e cortado no centro) |
| Foto (`189`), vídeo (`240`), texto (`672:582`) | arquivos de exemplo | campos `imagem`, `video_entrada`, `positivo` |
| Limite de duração | não tinha | nó `700` Trim Video (nativo): campo `duracao`, padrão e máximo 30 s (`DANCA_MAX_S`) |
| Prévia lado a lado (subgrafo `291`, Save Video `292`) | salva | **removida**: só o vídeo final (`246`) é salvo |
| Texto do movimento (`672:585`) | "A girl doing energetic street dance…" | "A person dancing with rhythmic steps…" (não assume quem dança) |

Igual ao template: LoRA `lightx2v_I2V_14B_480p_cfg_step_distill_rank64_bf16` (força 1), `umt5_xxl_fp8_e4m3fn_scaled`,
`clip_vision_h`, `Wan2_1_VAE_bf16`, 6 passos, sampler `lcm`, scheduler `simple`, shift 5, cfg 1, trechos de 81 quadros,
janelas de contexto desligadas, negativo original e o loop (`StartLoop`/`EndLoop`): a conta do loop gera exatamente o
número de quadros do vídeo de referência, emendando os trechos com 1 quadro de sobreposição.

O vídeo final sai nos quadros por segundo do vídeo de referência e com o **som dele** (`672:245` ← `672:288`).

## O texto (campo `positivo`)

Duas linhas, em inglês:

```
Character Description: <como é a pessoa da foto: aparência, roupa>
Background description: <o cenário>
```

Quem escreve é a IA do Solo Bot (`fila_render.criar_texto_danca2`), vendo a foto: o cenário pedido pelo usuário ou, sem
pedido, o lugar da própria foto. Sem palavras de movimento. Com `!` na frente, o texto já vem pronto.

## Modelos (38 GB, só no volume da Modal)

| Arquivo | GB | De onde |
|---|---|---|
| `diffusion_models/wan_animate_2_bf16.safetensors` | 30,54 | Hugging Face, `Comfy-Org/Wan-Animate-2` (02/12/2026) |
| `text_encoders/umt5_xxl_fp8_e4m3fn_scaled.safetensors` | 6,27 | idem |
| `vae/Wan2_1_VAE_bf16.safetensors` | 0,24 | idem |
| `loras/lightx2v_I2V_14B_480p_cfg_step_distill_rank64_bf16.safetensors` | 0,69 | já estava no volume (enviado do PC) |
| `clip_vision/clip_vision_h.safetensors` | 1,18 | já estava no volume (enviado do PC) |

Os três primeiros foram baixados com `baixar_do_hf` direto para o volume e estão em `nuvem/modelos_extras.json`
(`so_nuvem`): o inventário os conhece e o `sincronizar_modelos.py` nunca os envia do PC. O `umt5` que já estava no
volume (`umt5-xxl-enc-fp8_e4m3fn`) é outro arquivo, do formato do Animate 1, e não serve aqui.

**Licença:** Apache 2.0 (página `Comfy-Org/Wan-Animate-2` no Hugging Face, conferida em 02/12/2026; repositório aberto).
O bf16 coube nos 96 GB junto com o resto, com o cache na GPU em precisão cheia; não precisei da int8.

## Medidas (02/12/2026, RTX PRO 6000, 720x1280)

Mesma foto, mesmo vídeo de 5 s (24 qps, 120 quadros = 2 trechos) e seed 42:

| | Arranque (fila + ComfyUI) | Geração | Custo |
|---|---|---|---|
| `danca2`, GPU fria | 26,4 s | 472,4 s | ~US$ 0,47 |
| `danca2`, GPU quente | 1,8 s | 449,4 s | ~US$ 0,42 |
| `danca_nuvem` (Animate 1, 544x960), GPU quente | 1,6 s | 90,4 s | ~US$ 0,09 |

São uns 90 s de geração por segundo de vídeo: uma dança de 30 s leva perto de 45 min e custa uns US$ 2,60. A avaliação
de qualidade e o lado a lado estão no `RENDER.md`, seção "Dançar com Animate 2".

## Cuidados

- **Enquadramento:** o Animate 2 mantém o enquadramento da foto. Com uma foto da cintura para cima, as pernas não
  aparecem, mesmo que o vídeo de referência seja de corpo inteiro. Use foto e vídeo no mesmo enquadramento.
- **Fundo:** no teste o fundo da foto não sumiu por completo com o cenário pedido (ver `RENDER.md`).
- Sem latente e sem PNG do último quadro: o resultado vira o vídeo base e o `/estender` continua pelo último quadro.
- `"acertar_cor": false`: o vídeo não começa na foto.
