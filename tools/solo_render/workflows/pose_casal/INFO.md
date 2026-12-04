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
| **3** | LoraLoaderModelOnly | `NSFW Qwen by TheseAlpacas V2.safetensors` (o LoRA a), força 0,9, modelo ← 2 | **LoRA da posição** (campo `lora_forca`; 0 = desligado) |
| 4 | QwenImage21Cache | modelo ← 3 | cache |
| 5 / 6 | CLIPLoader / VAELoader | Qwen3-VL 8B int8, VAE do Qwen-Image 2.1 | iguais ao `casal` |
| **7** | LoadImage | `__IMAGEM__` | **image 1**: a foto do casal (lugar, luz, roupa e formato) |
| **13** → 16 | LoadImage → ImageScaleToTotalPixels 0,6 MP | `__REF1__` | **image 2**: o rosto dela (obrigatório) |
| **14** → 17 | LoadImage → ImageScaleToTotalPixels 0,6 MP | `__REF2__` | **image 3**: o rosto dele (opcional) |
| **8** | TextEncodeQwenImage21 | `prompt`, `negative_prompt`, `resolution` 0, image 1 ← 7, image 2 ← 16, image 3 ← 17 | **prompt** |
| **9** | KSampler | `seed`, 30 passos, CFG 4.0, **er_sde / beta**, latente ← 8 | amostragem |
| 10 / **11** | VAEDecode / SaveImage `solo_render/pose_casal` | | **saída** |

- **Sem o LoRA Consistency.** Ele prende o enquadramento e impede a mudança de pose.
- **er_sde / beta, não euler.** O euler muda o rosto; o autor do LoRA A recomenda o mesmo par.
- **Saída do tamanho da image 1.** Com `resolution` 0, o nó 8 mantém cada imagem no próprio tamanho (arredondado
  para múltiplos de 32) e devolve o latente no tamanho da primeira. A foto do `casal` (768x1344) sai em 768x1344.
- **Nunca a mesma imagem em duas entradas** (duplica a pessoa). Por isso o `ref2` tem `se_faltar` no manifesto: sem o
  rosto dele, a entrada `image_3` e os nós 14 e 17 saem do grafo (`Workflow._tirar`, em `comfy_cliente.py`), em vez de o
  agente repetir a foto do casal, que é o que ele faz com as outras referências opcionais.
- **KSampler, sem trocar por SamplerCustomAdvanced.** Com o LoRA c a 0,9 o log do ComfyUI mostra "QwenImage21 ... 192
  patches attached" e nenhum aviso de "lora key not loaded". Com o LoRA a (seis rodadas em 04/12/2026) o log
  `user\comfyui_8188.log` também não tem nenhum aviso de chave não carregada.
- **LoRA desligado sai do caminho.** Com força 0 o `LoraLoaderModelOnly` devolve o modelo sem ler o arquivo; no
  `comparar.py` o nó é retirado do grafo, para a rodada "puro" não depender de o arquivo existir.

Manifesto: `imagem` → 7, `ref1` → 13 (obrigatório), `ref2` → 14 (opcional, com `se_faltar`), `positivo` e `negativo` →
8, `seed` → 9, `lora_forca` → 3.strength_model (0 a 1,5, padrão 0,9), `unlocked_forca` → 2.strength_model (0 a 1,5,
padrão 0), `cfg` → 9.cfg (1 a 8, padrão 4) e `passos` → 9.steps (8 a 50, padrão 30). Os padrões vêm do teste de troca
de pose de 04/12/2026 (abaixo), feito com poses **não sexuais**: são provisórios até o comparativo das posições.

## LoRAs

| | Nome | Fonte | Arquivo e tamanho | Hash | Estado |
|---|---|---|---|---|---|
| a | NSFW LORA \| Qwen Image 2.1 v2.0 (TheseAlpacas) | Civitai, modelo 2958918, versão 3357315 | `NSFW Qwen by TheseAlpacas V2.safetensors`, 79.744.352 bytes (77.875 KB) | SHA256 `83ABA822AD8EE10A1E836828F5088259D93BCE7B5F3419B46DBC0258C2BE46A9` | **baixado em 04/12/2026** com o `CIVITAI_TOKEN` do `.env`; tamanho e SHA256 conferem com a ficha; é o LoRA do nó 3 |
| b | Qwen-Image-2.1 NSFW Image Edit (大圣Ai自习室) | RunningHub, modelo público 2102563359999770625 | `Qwen-Image-2.1 NSFW Image Edit.safetensors`, tamanho não publicado | MD5 `144b9912dbdb86103539e1a4f62935d6` (confere com a referência) | **fora do teste** (decisão de 04/12/2026): não foi baixado |
| c | Qwen-Image-2.1 Uncensored Omni LoRA v0.1 (chatrlabs) | Hugging Face `chatrlabs/Qwen-Image-2.1-Uncensored-Omni-LoRA-v0.1` | `chatrlabs-omni-lora-v0.1-bf16.safetensors`, 671.151.136 bytes | SHA256 `5991a9845bc5251240febf944f653505a00966515b77073f2c639c4dfcba672a` | **baixado em 03/12/2026**, tamanho e SHA256 conferidos; saiu do nó 3 em 04/12/2026 (ver o teste de troca de pose) |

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
do homem feito no editor como rosto dele. **Essas entradas não são mais usadas:** a partir de 04/12/2026 os testes só
usam o casal fictício gerado na própria tarefa (ver o teste de troca de pose).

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

## Teste de troca de pose (04/12/2026, RTX 5060 Ti 16 GB)

**A pergunta:** o `pose_casal` consegue pôr o mesmo casal numa posição de corpo diferente da foto de entrada, mantendo
os dois rostos? **Sim: a pose mudou nas 18 imagens** (3 poses × 6 configurações). O teste usou poses **não sexuais**;
as posições explícitas não foram rodadas aqui (ver "O que falta").

**Entradas, todas de personagens fictícios gerados por IA** (as fotos de homem dos testes anteriores não entram mais):

- **Parceiro 1:** workflow `modelo`, seed 4103 (de 4101 a 4104). Ficha em
  `%LOCALAPPDATA%\Solo\Render\testes\parceiro\parceiro.md`.
- **Foto do casal (image 1):** workflow `casal`, seed 5201 (de 5201 e 5202; 213 s e 247 s), os dois sentados na cama,
  abraçados, ela de lingerie e ele sem camisa, luz de abajur. `...\testes\pose_casal\entrada\casal_seed5201.png`.
- **Rosto dela (image 2):** recorte de cabeça e ombros da `ref1_424.jpg` (`entrada\bella_rosto.jpg`); a foto inteira
  não foi usada. **Rosto dele (image 3):** `parceiro1.png`.

Poses pedidas: `ajoelhados` (os dois de joelhos na cama, de frente um para o outro, de mãos dadas), `deitada_sentado`
(ela de bruços apoiada nos cotovelos, ele sentado na beira da cama) e `em_pe` (em pé ao lado da cama, ele atrás dela
com os braços na cintura). Seed 3737 em todas. Pranchas em `...\testes\pose_casal\troca_de_pose\`
(`prancha_<pose>.png`, com as seis configurações) e `grade_lora_a.png`.

| Configuração | Tempo por foto | Pico de VRAM | Pose mudou | Posição correta | Rosto dela | Rosto dele | Roupa, ambiente e luz |
|---|---|---|---|---|---|---|---|
| `puro_cfg4` (sem LoRA, CFG 4, 30 p) | 152 s (655 s na primeira, com a carga do modelo) | 15,2 GB | 3 de 3 | 2 certas; `em_pe` parcial (ele ao lado, ela de lado) | fiel | fiel | mantidos |
| `unlocked` (Unlocked 0,5, CFG 4, 30 p) | 158 s | 15,2 GB | 3 de 3 | igual ao puro | fiel | fiel | mantidos |
| `lora_a` (a 0,9, CFG 4, 30 p) | 164 s | 15,3 GB | 3 de 3 | igual ao puro | fiel | fiel | mantidos |
| `lora_a_unlocked` (a 0,9 + Unlocked 0,5) | 171 s | 15,3 GB | 3 de 3 | igual ao puro | fiel | fiel | mantidos |
| `omni` (c 1,0, CFG 5, 35 p) | 189 s | 15,2 GB | 3 de 3 | `em_pe` certa; as outras duas parciais | parcial; em `em_pe` não | fiel a parcial | quarto mais escuro, enquadramento muda; em `deitada_sentado` ela perde parte da lingerie |
| `omni_unlocked` (c 1,0 + Unlocked 0,5) | 195 s | 15,2 GB | 3 de 3 | igual ao `omni` | parcial; em `em_pe` não | fiel a parcial | o mesmo; em `deitada_sentado` ela sai sem a lingerie |

Em todas: exatamente duas pessoas, anatomia sem defeito visível (mãos e pés certos), saída em 768x1344. Na pose
`ajoelhados` os dois estão de perfil, então a fidelidade do rosto ali vale menos como prova.

O que o teste mostra:

- **A troca de pose funciona no grafo como está, com ou sem LoRA.** O resultado de 03/12 (pose igual à entrada com
  Qwen + Unlocked) não é limite do workflow: com um pedido que o modelo sabe desenhar, a pose muda sempre.
- **O LoRA (a) e o Unlocked não atrapalham a identidade nem a roupa:** as quatro primeiras linhas são quase iguais.
  Por isso o nó 3 ficou com o (a) a 0,9, CFG 4, 30 passos, e o Unlocked desligado por padrão.
- **O Omni (c) não serve de padrão:** troca a roupa sem ser pedido, escurece o quarto, muda o enquadramento e, na pose
  em pé, desenha a mulher **mais nova e mais miúda** que a referência. Para um workflow só de adultos esse desvio é o
  mais sério dos três; se o Omni voltar a ser testado, conferir a idade aparente em toda imagem.
- **Acessório da foto de rosto vaza para a saída.** A tiara de orelhas da referência dela apareceu em 13 das 18
  imagens. Refeito com o rosto recortado sem a tiara (`entrada\bella_rosto_sem_tiara.jpg`, pasta
  `troca_de_pose\sem_tiara\`, `unlocked` e `lora_a`, 160 s e 166 s): a tiara some e o rosto continua fiel. **A foto de
  rosto deve ser só o rosto, sem acessório e sem o corpo.**
- **Tempo:** 2,5 a 3,3 minutos por foto com CFG acima de 1; a primeira rodada depois de trocar de modelo leva ~11 min.

## O que falta

1. **Rodar o comparativo das posições explícitas** (o Arquiteto escreve os prompts, roda e avalia; não foi feito aqui).
   Se ali a pose voltar a não mudar, o que este teste indica é o prompt ou o que o modelo sabe desenhar, não o grafo:
   testar o reforço no prompt e um `"negativo"` próprio por posição (o `prompts.json` aceita o campo).
2. **O roteiro está pronto:**
   `python comparar.py --casal ... --rosto-dela ... --rosto-dele ... --prompts prompts.json`. Ele roda, com a mesma
   seed em cada posição: Qwen puro com CFG 1 e CFG 4; só o Unlocked a 0,5; o Omni (c) a 1,0 com 35 passos e CFG 5,
   sem e com o Unlocked a 0,5; e o LoRA (a) a 0,9, sem e com o Unlocked a 0,5. Mede tempo e VRAM de cada rodada e
   monta uma prancha com rótulos por posição em `%LOCALAPPDATA%\Solo\Render\testes\pose_casal`. Os prompts das
   posições vão num `prompts.json` no formato do `prompts.exemplo.json`; quem escreve os prompts e avalia as pranchas
   é o Arquiteto.
   **A prancha é cumulativa:** o que já existe na pasta é reaproveitado e as rodadas novas entram na mesma prancha
   (`--so lora_a,lora_a_unlocked` roda só essas linhas, por exemplo). Use o Python do venv do ComfyUI (tem o Pillow).
3. **Confirmar a combinação vencedora** nas posições e, se for outra, trocar os padrões do manifesto e o nó 3 (hoje:
   LoRA a 0,9, Unlocked 0, CFG 4, 30 passos, do teste de troca de pose).
4. **Rodar a conferência nas pranchas:** `python conferir.py --resultados resultados.json --entrada casal.png --prompts
   prompts.json` grava `conferencia.json` ao lado; comparar com a avaliação manual antes de ligar ao `fila_render`.

## Transição entre cenas (para o Story)

A foto de cena é o **último quadro** de uma transição: o vídeo sai do último quadro da cena anterior e chega nesta
foto. No PC há dois LoRAs de primeiro-e-último quadro para o H3, em `models\loras` (conferido em 04/12/2026):

- `minimax_h3_fl2v_turbo_8step_v1.0_comfyui_bf16.safetensors` (1,82 GB). **Já tem workflow:** o `video_quadro_final`
  ("Vídeo do primeiro ao último quadro", MiniMax H3 fl2va + Mystic XXX v5, comando `/estender`) recebe o primeiro
  quadro em `imagem` e o último em `ref1` (papel "quadro final"). É o caminho natural para o modo "transição": não é
  preciso criar um workflow `transicao` para começar, basta passar a foto de cena como `ref1`.
- `pika_h3_flex_fl2va_v1_bf16.safetensors` (1,82 GB). Nenhum workflow do repositório usa; fica como alternativa a
  comparar se a transição do `video_quadro_final` não servir.

O outro modo é o **corte**: a cena nova começa direto da foto de cena, sem vídeo de passagem. Nenhum dos dois modos
está ligado ao `fila_render`, e a transição com uma foto do `pose_casal` como quadro final ainda não foi testada.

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
- Os valores do manifesto vêm de um teste com poses não sexuais (3 poses, 1 seed); as posições explícitas não foram
  testadas aqui.
- A foto de rosto precisa ser só o rosto: acessório e roupa da referência vazam para a foto nova.
- O pedido "ele atrás dela" saiu como "ele ao lado, abraçando" sem o Omni: a posição relativa fina nem sempre é obedecida.
- O Omni (c) muda a roupa e a aparência dela (mais nova): não usar sem conferir cada imagem.
- A foto do casal entra no próprio tamanho: uma foto de 1152x2016 leva bem mais tempo e memória que a de 768x1344.
- Com três imagens de referência e CFG de verdade (duas passadas por passo), cada foto é lenta no PC (ver o teste).
