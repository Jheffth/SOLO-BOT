# pose_casal (foto de cena)

A partir de uma foto do casal, gera uma foto nova com as **mesmas duas pessoas adultas**, no mesmo lugar e na mesma
luz, em outra posição. Vai servir de "foto de cena" no Story (troca de posição entre cenas). É etapa interna
(`"interno": true` no manifesto): não vira botão no Camarim e ainda **não está ligado** ao `fila_render`.

**Estado em 03/12/2026:** o workflow, o manifesto, o roteiro do comparativo (`comparar.py`) e o protótipo da
conferência (`conferir.py`) estão prontos e testados sem conteúdo explícito. O teste comparativo das posições e a
escolha dos valores vencedores **não foram feitos** (ver "O que falta").

## Nós do `workflow_api.json`

Base: o `casal` (Qwen-Image 2.1 Edit), com três imagens e dois encaixes de LoRA entre o modelo e o sampler.

| ID | `class_type` | Entradas principais | Papel |
|---|---|---|---|
| 1 | UNETLoader | `qwen_image_2.1_bf16.safetensors` | modelo |
| **2** | LoraLoaderModelOnly | `Qwen_2.1_Unlocked_V1.safetensors`, força 0 | **LoRA Unlocked** (campo `unlocked_forca`; 0 = desligado, que é o padrão) |
| **3** | LoraLoaderModelOnly | `chatrlabs-omni-lora-v0.1-bf16.safetensors` (o LoRA c, o único baixado até aqui), força 1,0, modelo ← 2 | **LoRA da posição** (campo `lora_forca`; 0 = desligado) |
| 4 | QwenImage21Cache | modelo ← 3 | cache |
| 5 / 6 | CLIPLoader / VAELoader | Qwen3-VL 8B int8, VAE do Qwen-Image 2.1 | iguais ao `casal` |
| **7** | LoadImage | `__IMAGEM__` | **image 1**: a foto do casal (lugar, luz, roupa e formato) |
| **13** → 16 | LoadImage → ImageScaleToTotalPixels 0,6 MP | `__REF1__` | **image 2**: o rosto dela (obrigatório) |
| **14** → 17 | LoadImage → ImageScaleToTotalPixels 0,6 MP | `__REF2__` | **image 3**: o rosto dele (opcional) |
| **8** | TextEncodeQwenImage21 | `prompt`, `negative_prompt`, `resolution` 0, image 1 ← 7, image 2 ← 16, image 3 ← 17 | **prompt** |
| **9** | KSampler | `seed`, 35 passos, CFG 5.0 (os valores do cartão do LoRA c), **er_sde / beta**, latente ← 8 | amostragem |
| 10 / **11** | VAEDecode / SaveImage `solo_render/pose_casal` | | **saída** |

- **Sem o LoRA Consistency.** Ele prende o enquadramento e impede a mudança de pose.
- **er_sde / beta, não euler.** O euler muda o rosto; o autor do LoRA A recomenda o mesmo par.
- **Saída do tamanho da image 1.** Com `resolution` 0, o nó 8 mantém cada imagem no próprio tamanho (arredondado
  para múltiplos de 32) e devolve o latente no tamanho da primeira. A foto do `casal` (768x1344) sai em 768x1344.
- **Nunca a mesma imagem em duas entradas** (duplica a pessoa). Por isso o `ref2` tem `se_faltar` no manifesto: sem o
  rosto dele, a entrada `image_3` e os nós 14 e 17 saem do grafo (`Workflow._tirar`, em `comfy_cliente.py`), em vez de o
  agente repetir a foto do casal, que é o que ele faz com as outras referências opcionais.
- **KSampler, sem trocar por SamplerCustomAdvanced.** Com o LoRA c a 0,9 o log do ComfyUI mostra "QwenImage21 ... 192
  patches attached" e nenhum aviso de "lora key not loaded". Falta repetir a conferência com o LoRA a, quando ele
  for baixado (`com_loras` do `comparar.py` troca o arquivo sem mexer no workflow).
- **LoRA desligado sai do caminho.** Com força 0 o `LoraLoaderModelOnly` devolve o modelo sem ler o arquivo; no
  `comparar.py` o nó é retirado do grafo, para a rodada "puro" não depender de o arquivo existir.

Manifesto: `imagem` → 7, `ref1` → 13 (obrigatório), `ref2` → 14 (opcional, com `se_faltar`), `positivo` e `negativo` →
8, `seed` → 9, `lora_forca` → 3.strength_model (0 a 1,5, padrão 1,0), `unlocked_forca` → 2.strength_model (0 a 1,5,
padrão 0), `cfg` → 9.cfg (1 a 8, padrão 5) e `passos` → 9.steps (8 a 50, padrão 35). Os padrões são os valores do
cartão do LoRA c, que é o que está no nó 3 hoje, **não** valores vencedores: nenhuma posição foi testada.

## LoRAs

| | Nome | Fonte | Arquivo e tamanho | Hash | Estado |
|---|---|---|---|---|---|
| a | NSFW LORA \| Qwen Image 2.1 v2.0 (TheseAlpacas) | Civitai, modelo 2958918, versão 3357315 | `NSFW Qwen by TheseAlpacas V2.safetensors`, 77.875 KB | SHA256 `83ABA822AD8EE10A1E836828F5088259D93BCE7B5F3419B46DBC0258C2BE46A9` | **não baixado**: o Civitai exige login e não há `CIVITAI_TOKEN` no `.env` |
| b | Qwen-Image-2.1 NSFW Image Edit (大圣Ai自习室) | RunningHub, modelo público 2102563359999770625 | `Qwen-Image-2.1 NSFW Image Edit.safetensors`, tamanho não publicado | MD5 `144b9912dbdb86103539e1a4f62935d6` (confere com a referência) | **fora do teste** (decisão de 04/12/2026): não foi baixado |
| c | Qwen-Image-2.1 Uncensored Omni LoRA v0.1 (chatrlabs) | Hugging Face `chatrlabs/Qwen-Image-2.1-Uncensored-Omni-LoRA-v0.1` | `chatrlabs-omni-lora-v0.1-bf16.safetensors`, 671.151.136 bytes | SHA256 `5991a9845bc5251240febf944f653505a00966515b77073f2c639c4dfcba672a` | **baixado em 03/12/2026**, tamanho e SHA256 conferidos; é o LoRA do nó 3 por enquanto |

O **LoRA Unlocked** (`Qwen_2.1_Unlocked_V1.safetensors`, nó 2) já estava no PC: é o mesmo que o `edicao`, o `cena` e o
`adicionar` usam.

- **a:** o autor indica força 0,8 a 1, 25 passos ou mais, CFG 3 a 6, `er_sde` com `beta`. Sem palavras de ativação.
- **b: pulado.** Só existe no RunningHub, sem download direto; pela descrição dele, não cobre uma das três posições do
  teste (a de quatro) e exige o prompt em chinês. Por isso saiu do `comparar.py`.
- **b (detalhes):** espera instruções curtas em chinês (em inglês "quase não foi treinado") e lista quatro categorias. No Civitai
  há uma versão posterior e maior, que é **outro arquivo** (modelo 3043346, `Qwen-Image-2.1 NSFW Image EditV3.safetensors`,
  245.817 KB, SHA256 `23BB64E12FFF7FF6D219BA2D2C68B983BADDE6CB92239FE2224628EAD17E656F`).
- **c:** o cartão indica 35 passos, CFG 5 e força 1,0. A cópia no Civitai (modelo 2999120) é um arquivo diferente.
  Entrou como reserva porque o a depende do token e o b não tem download direto. A rodada de conferência das chaves
  (prompt neutro, 8 passos, CFG 1, força 0,9) levou 104 s; a imagem dela não foi avaliada.
- Os arquivos ficam em `C:\JEFFERSON\IA\ComfyUI\models\loras\` e não entram no git.

## Teste feito: só a conferência do grafo (03/12/2026, RTX 5060 Ti 16 GB)

`comparar.py` com o `prompts.exemplo.json` (pose neutra: os dois sentados no sofá, de mãos dadas), **sem LoRA**, seed
3737, 30 passos. Entradas: a foto do casal que o workflow `casal` gerou no teste de 03/12
(`%LOCALAPPDATA%\Solo\Render\testes\casal_local_seed3737.png`, 768x1344), a capa da modelo como rosto dela e o recorte
do homem feito no editor como rosto dele.

| Rodada | Tempo | Pico de VRAM | Resultado |
|---|---|---|---|
| sem LoRA, CFG 1 | 96 s | 15,2 GB | as mesmas duas pessoas, na mesma sala e luz, sentadas no sofá de mãos dadas; 768x1344 |
| sem LoRA, CFG 4 | 300 s | 15,2 GB | o mesmo, com o enquadramento um pouco mais aberto; 768x1344 |

- O grafo roda como está: três imagens, `er_sde`/`beta`, saída do tamanho da image 1, exatamente duas pessoas, a roupa
  da foto de entrada mantida. Com CFG 4 cada passo faz duas passadas, e o tempo triplica (300 s contra 96 s).
- A prancha saiu em `%LOCALAPPDATA%\Solo\Render\testes\pose_casal\neutro\prancha_sofa.png`, com o tempo e a VRAM de
  cada rodada no rótulo.

**Rodadas com LoRA, só para medir e conferir que o grafo roda (04/12/2026).** Mesma pose neutra, mesma seed, pelo
`comparar.py` (as duas rodadas sem LoRA foram reaproveitadas da pasta, como a prancha cumulativa prevê). As imagens
destas três rodadas **não foram abertas nem avaliadas**:

| Configuração | Nós 2 e 3 | CFG e passos | Tempo | Pico de VRAM |
|---|---|---|---|---|
| `unlocked` | Unlocked 0,5 | 4 · 30 | 181 s | 15,4 GB |
| `omni` | Omni (c) 1,0 | 5 · 35 | 343 s | 15,3 GB |
| `omni_unlocked` | Unlocked 0,5 + Omni (c) 1,0 | 5 · 35 | 206 s | 15,3 GB |
| `lora_a` | LoRA (a) 0,9 | 4 · 30 | pulada: "falta o LoRA" | |

- Todas rodaram sem erro e sem estourar a memória (a placa tem 16 GB; o pico fica em ~15,3 GB com ou sem LoRA).
- Os tempos variam com o que mais está usando a placa na hora: a mesma conta (CFG acima de 1, 30 a 35 passos) deu de
  181 s a 343 s. Para planejar, conte com 3 a 6 minutos por foto no PC.
- `tempo_estimado_s` 420 e `limite_s` 1500.

## O que falta

1. **Baixar o LoRA a:** pôr `CIVITAI_TOKEN=<token da API>` no `.env` e baixar o arquivo da tabela; conferir o SHA256.
   Se ele vencer o comparativo, trocar o `lora_name` do nó 3 e rodar o `inventariar.py`.
2. **Rodar o comparativo das posições.** O roteiro está pronto:
   `python comparar.py --casal ... --rosto-dela ... --rosto-dele ... --prompts prompts.json`. Ele roda, com a mesma
   seed em cada posição: Qwen puro com CFG 1 e CFG 4; só o Unlocked a 0,5; o Omni (c) a 1,0 com 35 passos e CFG 5,
   sem e com o Unlocked a 0,5; e o LoRA (a) a 0,9, sem e com o Unlocked a 0,5. Mede tempo e VRAM de cada rodada e
   monta uma prancha com rótulos por posição em `%LOCALAPPDATA%\Solo\Render\testes\pose_casal`. Os prompts das
   posições vão num `prompts.json` no formato do `prompts.exemplo.json`; quem escreve os prompts e avalia as pranchas
   é o Arquiteto.
   **A prancha é cumulativa:** o que já existe na pasta é reaproveitado e as rodadas novas entram na mesma prancha.
   Enquanto o (a) não chega, as duas linhas dele saem como "falta o LoRA"; depois, basta
   `--so lora_a,lora_a_unlocked` para elas entrarem ao lado das outras.
3. **Conferir se o LoRA a carrega no KSampler** (aviso "lora key not loaded" no log do ComfyUI) e, se preciso, trocar
   por SamplerCustomAdvanced. Com o c já foi conferido: carrega.
4. **Escolher a combinação vencedora** e gravar os valores nos padrões do manifesto.
5. **Rodar a conferência nas pranchas:** `python conferir.py --resultados resultados.json --entrada casal.png --prompts
   prompts.json` grava `conferencia.json` ao lado; comparar com a avaliação manual antes de ligar ao `fila_render`.

## Conferência automática (`conferir.py`)

Protótipo isolado. Manda ao DeepSeek (`nucleo/llm_provedores.deepseek`, o mesmo cliente de texto e visão do Solo Bot)
a foto gerada, a foto do casal que entrou e a posição pedida, e recebe
`{"pessoas": n, "posicao_ok": bool, "rosto_ok": bool, "problemas": [...]}`. `aprovada` = exatamente duas pessoas,
posição certa, rostos certos e nenhum problema. A instrução manda recusar se alguém parecer menor de idade.

Rodada de conferência (03/12/2026, na foto do teste neutro, DeepSeek `deepseek-flash`):

| Pedido informado | Resposta | Confere com o que se vê? |
|---|---|---|
| "os dois sentados lado a lado no sofá, de mãos dadas" (o que foi pedido) | 2 pessoas, posição certa, rostos certos, sem problemas: aprovada | Sim |
| "os dois em pé numa cozinha, cozinhando" (pedido trocado de propósito) | 2 pessoas, posição errada, rostos certos; problemas: posição, lugar e roupa: reprovada | Sim na posição e no lugar; a nota de "roupa diferente" é falsa (a roupa é a mesma, só muda o que aparece dela) |

Ainda não foi comparada com uma avaliação manual das fotos das posições.

## Licença

**Qwen-Image 2.1 não pode ser usado comercialmente.** A licença é a "Qwen RESEARCH LICENSE AGREEMENT", de 20/09/2026
(`https://huggingface.co/Qwen/Qwen-Image-2.1/raw/main/LICENSE`; o repositório do ComfyUI, `Comfy-Org/Qwen-Image-2.1`,
tem a mesma marca `qwen-research`). Ela concede uso para pesquisa e avaliação e proíbe o modelo "for any commercial
purpose without obtaining a separate commercial license", pedida à Alibaba por e-mail
(model-business@notice.qwencloud.com). Não há limite de usuários nem de receita que libere o uso: é só pesquisa. Modelos
treinados ou melhorados com ele precisam mostrar "Built with Qwen" ou "Improved using Qwen". As versões anteriores
(Qwen-Image-Edit 2509 e 2511) são Apache-2.0; a 2.1 mudou. O encoder Qwen3-VL 8B avulso é Apache-2.0, mas a cópia usada
aqui vem dentro do repositório de licença de pesquisa, e não achei declaração separada para ela nem para o VAE.

**Workflows do projeto que usam o Qwen-Image 2.1 hoje:** `modelo`, `edicao`, `cena`, `adicionar`, `casal`,
`corte_quadro` e este `pose_casal`. Todos ficam sob a mesma restrição.

**LoRAs:**

| LoRA | Uso comercial | Observação |
|---|---|---|
| a (TheseAlpacas, Civitai) | A ficha do Civitai libera: imagens, aluguel e venda (`Image, RentCivit, Rent, SellMerge, Sell`), sem crédito obrigatório | Um LoRA não muda a licença do modelo base: rodando sobre o Qwen-Image 2.1, vale a restrição dele |
| b (RunningHub) | Não informado na página | Sem termos de licença publicados |
| c (chatrlabs, Hugging Face) | Não: `qwen-research`, só pesquisa | A cópia no Civitai marca uso comercial liberado, o que contradiz o cartão original |

**Alternativas com licença comercial clara** (só levantadas, nada instalado):

| Modelo | Licença | Edição com várias referências | Em 16 GB | LoRA de conteúdo adulto |
|---|---|---|---|---|
| FLUX.2 klein 4B (destilado e base) | Apache-2.0: uso comercial livre | Sim | ~13 GB, pelo cartão do modelo | Existe no Civitai (ex.: modelo 2482439; a ficha libera imagens) |
| Qwen-Image-Edit-2511 | Apache-2.0 | Sim | Não confirmado (só fontes secundárias, com GGUF Q4 de ~13 GB) | Existe para a família Qwen-Image anterior (ex.: Civitai 1851673); não conferi se serve ao 2511 |
| FLUX.2 klein 9B e FLUX.2 dev | FLUX Non-Commercial: rodar o modelo num produto pago exige licença da BFL | Sim | Não (~29 GB o 9B) | Existe para o 9B (Civitai 2319552) |
| OmniGen2 | Apache-2.0 | Sim | ~17 GB nativo, menos com descarga para a CPU | Não achei |

Na licença não comercial da BFL as imagens geradas podem ser usadas comercialmente, mas o modelo não pode rodar dentro
de um produto pago sem licença, e ela exige filtro de conteúdo. Os planos pagos estão em `https://bfl.ai/licensing`
(sem preço publicado). O texto da licença da BFL foi lido num espelho (`ModelsLab/FLUX.2-klein-9B`), porque o arquivo
original pediu login.

## Limitações

- O modelo base tem licença só de pesquisa (acima).
- Os valores do manifesto são de partida; nenhuma posição foi testada.
- A foto do casal entra no próprio tamanho: uma foto de 1152x2016 leva bem mais tempo e memória que a de 768x1344.
- Com três imagens de referência e CFG de verdade (duas passadas por passo), cada foto é lenta no PC (ver o teste).
