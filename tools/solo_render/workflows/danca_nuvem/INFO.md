# danca_nuvem

A `danca` (Wan 2.2 Animate) sem a economia de memória, para a RTX PRO 6000 de 96 GB da nuvem. O resultado é o mesmo
vídeo da `danca`, byte a byte; só o tempo muda. **Não rode no PC:** sem a troca de blocos o modelo não cabe em 16 GB
(o pico na amostragem é de 26,8 GB).

Ainda **não está ligada a nenhum comando**: o `/danca` continua usando a `danca` nos dois destinos. Ver "Como ligar".

## Origem

`tools/solo_render/workflows/danca/workflow_api.json`, em 02/12/2026. Passos, seed, sampler, LoRAs, resoluções,
prompts, campos do manifesto e nó de saída são os mesmos. Só mudou o que poupa memória:

| O quê | Na `danca` | Aqui |
|---|---|---|
| Nós 350 `WanVideoBlockSwap` e 387 `WanVideoSetBlockSwap` (30 dos 40 blocos iam e voltavam da RAM) | presentes | **removidos**; o sampler 335 recebe o modelo direto do 351 |
| Nós 338, 339, 352 e 353 `LayerUtility: PurgeVRAM` | presentes | **removidos** |
| Nó 366 `LayerUtility: PurgeVRAM V2` (entre a máscara do SeC e o 367) | presente | **removido**; `367.mask` ← 390 |
| Nó 365 `WanVideoModelLoader`, `load_device` | `offload_device` | `main_device` |
| Nó 335 `WanVideoSampler`, `force_offload` | `true` | `false` |
| Nó 320 `WanVideoClipVisionEncode`, `force_offload` | `true` | `false` |
| Nó 316 `WanVideoVAELoader`, `use_cpu_cache` | `true` | `false` |
| Nó 390 `SeCVideoSegmentation`, `auto_unload_model` | `true` | `false` |

O teste `test_workflow_danca_nuvem_e_a_danca_sem_a_economia_de_memoria` trava essa lista: qualquer outra diferença
entre as duas pastas faz o teste falhar.

Duas observações sobre o que essas trocas fazem de fato:

- Com GGUF e LoRA sem merge, o `WanVideoModelLoader` ignora o `load_device` e os pesos só vão para a GPU no sampler.
  O valor fica `main_device` para o caso de o modelo mudar.
- **O SeC deixa de rodar.** Na `danca`, a máscara dele (373, 390, 367, 369, 370) só alimentava a prévia de depuração
  377, removida na conversão; o `WanVideoAnimateEmbeds` (383) não recebe máscara nem fundo. A cadeia só executava
  porque o `PurgeVRAM V2` (366) é nó de saída. Sem ele, o ComfyUI pula esses nós. Eles continuam no JSON, sem efeito.

## Medidas (02/12/2026)

A mesma foto, o mesmo vídeo de 5 s (149 quadros, 544x960, 30 fps) e a seed 42, na nuvem, depois do conserto do
ONNX (ver `RENDER.md`, seção "Nuvem (Modal)"). Tempo de geração, sem a fila e sem o envio:

| | `danca` | `danca_nuvem` | Ganho |
|---|---|---|---|
| GPU quente | 125,7 s | 86,5 s (e 86,2 s numa segunda rodada) | 31% |
| GPU fria (uma rodada de cada) | 166,8 s (+ 21,0 s para o ComfyUI subir) | 151,4 s (+ 24,0 s) | 9% |
| Pico de VRAM na amostragem | 11,8 GB | 26,8 GB | |
| Vídeo | | idêntico ao da `danca` (diferença 0, mesmo SHA-256) | |

A medida com a GPU fria é ruidosa: carregar o T5 do volume e codificar o texto levou 44 s na rodada da variante e
13 s na da `danca`. Depois dessa etapa foram 97 s contra 147 s.

Por etapa, com a GPU quente: a amostragem cai de 89 s para 67 s (7,7 s para 6,7 s por passo, mais o VAE de cada
janela sem o cache na CPU), o SeC deixa de gastar ~15 s (carga e segmentação) e o resto é igual.

## Modelos e nós

Os mesmos da `danca` (31,6 GB, já no volume da nuvem). O `sams/SeC-4B-fp16.safetensors` segue no inventário porque o
nome está no JSON, embora o nó não execute. Nós personalizados: os da `danca`, menos o que era só do `PurgeVRAM`
(o ComfyUI_LayerStyle continua em uso pelo nó 379).

## Como ligar

Em `backend/nucleo/fila_render.py`, `EDICOES["danca"]` é `("danca", "video")` e o `_dancar` grava esse nome em
`RenderPedido.workflow`. O destino só é decidido depois, em dois lugares. Para usar a variante só na nuvem:

1. Criar um mapa, por exemplo `WORKFLOW_NA_NUVEM = {"danca": "danca_nuvem"}`.
2. Em `_por_destino` (o `before_insert` que dá o destino a todo pedido novo): com o destino `nuvem`, trocar
   `pedido.workflow` pelo do mapa.
3. Em `mudar_destino` (`/render local N` e `/render nuvem N`): trocar junto, nos dois sentidos. No PC a variante não
   cabe na memória, então um pedido que volta para `local` precisa voltar para `danca`.
4. O resto do código decide pelo `comando` (`"danca"`), não pelo nome do workflow, e não muda. O teste
   `test_comando_danca_no_bot` espera `workflow == "danca"` num pedido da nuvem e precisa acompanhar.
5. Commit e push: o agente da VPS é reconstruído com a pasta nova. Não precisa de deploy na Modal nem de enviar
   modelos.
