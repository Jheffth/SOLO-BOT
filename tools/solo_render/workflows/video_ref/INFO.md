# Workflow `video_ref` (rosto da modelo travado no vídeo)

Trecho de vídeo que parte de um quadro dado e mantém o **rosto da foto base** da modelo, mesmo depois de trechos em
que ela fica de costas. Modelo MiniMax H3 em modo de referência (**Ref2VA**), montado a partir do template oficial
"MiniMax H3: Multiframe Reference" e do `video_mystic` (mesma resolução 512×896, 24 fps, áudio gerado junto).
`workflow.json` = formato da interface (também na lista do ComfyUI como `solo_render_video_ref.json`), gerado pelo
frontend do ComfyUI a partir do formato API. `workflow_api.json` = o que o agente roda, com `__IMAGEM__`, `__REF1__` e
`__POSITIVO__`.

## Configuração escolhida

- `minimax_h3_ref2va_pruned_int8_convrot` (mesma variante int8 do FL2VA atual) + LoRA turbo
  `minimax_h3_ref2v_turbo_4step_v0.1` (1.0, **4 passos**) + **`MysticXXX_MMH3-V5-ref2va` a 0.8** (a versão do Mystic
  feita para o Ref2VA; já estava instalada). Encoder de texto e VAEs: os mesmos do `video_mystic`.
- **Duas imagens de referência:** `<Picture 1>` = a foto base (só o rosto) e `<Picture 2>` = o 1º quadro (a cena). O 1º
  quadro também é fixado no quadro 0 com **Add Guide**.
- **Texto fixo antes do prompt do servidor** (nó 22, `StringConcatenate`): "<Picture 1> shows the woman's face and
  identity only. <Picture 2> is the first frame: the whole video is one continuous shot that starts from <Picture 2>
  and keeps its scene, people, pose, camera, framing, lighting and background; never cut to <Picture 1> or copy its
  pose, body position, framing or background; only her face follows <Picture 1>." **É obrigatório** (ver testes).
- Sem áudio de referência (o relato da comunidade diz que quebra a identidade); o vídeo continua gerando som.

## Nós do `workflow_api.json`

| ID | `class_type` | Entradas principais | Papel |
|---|---|---|---|
| 1 | UNETLoader | `minimax_h3_ref2va_pruned_int8_convrot.safetensors` | modelo Ref2VA |
| 2 | LoraLoaderModelOnly | `minimax_h3_ref2v_turbo_4step_v0.1_comfyui_bf16.safetensors`, 1.0 | turbo 4 passos |
| 3 | LoraLoaderModelOnly | `MysticXXX_MMH3-V5-ref2va.safetensors`, 0.8 | LoRA Mystic (Ref2VA) |
| 4 / 5 / 6 | CLIPLoader / VAELoader ×2 | Qwen3-VL 32B, VAE de vídeo, VAE de áudio | iguais ao `video_mystic` |
| **7** | LoadImage | `image` = `__IMAGEM__` | **1º quadro** (campo `imagem`) |
| 8 | ImageScale | lanczos, 512×896, center | → Add Guide e `<Picture 2>` |
| **20** | LoadImage | `image` = `__REF1__` | **foto base da modelo** (campo `ref1`, `<Picture 1>`) |
| **22** | StringConcatenate | `string_a` = texto fixo, `string_b` = `__POSITIVO__`, separador " " | **prompt** |
| **9** | MiniMaxH3ReferenceToVideo | prompt ← 22, 512×896, `length`, `ref_image_size` match, `ref_image_0` ← 20, `ref_image_1` ← 8 | **duração** |
| 21 | MiniMaxH3AddGuide | `image` ← 8, `frame_idx` 0 | 1º quadro fixado no quadro 0 |
| **10** | RandomNoise | `noise_seed` | **seed** |
| 11–14 | BasicGuider (cond. ← 21) / KSamplerSelect res_multistep / BasicScheduler simple 4 passos / SamplerCustomAdvanced | | amostragem |
| 15 / 16 / 17 / **18** | VAEDecode / VAEDecodeAudio / CreateVideo 24 fps / SaveVideo `solo_render/video_ref`, mp4 h264 | | **saída** com som |
| 30 | Note (só no `workflow.json`) | | lembrete |

Manifesto: `imagem` → 7.image, `ref1` → 20.image (opcional, papel "rosto da modelo"; sem ela o agente repete a
`imagem`), `positivo` → 22.string_b, `duracao` → 9.length (padrão 6, fps 24, mais −8, min 3, max 15, como no
`video_mystic`), `seed` → 10.noise_seed, saída 18 (vídeo). Conferido com a classe `Workflow` do agente: 6 s → 136.

## Testes de 30/11/2026 (RTX 5060 Ti 16 GB)

Material: a corrente real 100→108 da modelo loira de orelhas de coelho e óculos (`resultados` do PC) e a foto base
dela (fotos e vídeos fora do repositório). Semelhança = ArcFace (InsightFace buffalo_l) do rosto dela com a foto base;
na resolução do vídeo a própria foto base reduzida dá 0,98, e o parceiro dá ~0. "1º quadro × entrada" = PSNR (acima
de ~30 dB é praticamente igual). Tempo = execução no histórico do ComfyUI. Sempre comparado ao `video_mystic` com a
mesma seed e o mesmo prompt.

**Template oficial** (4 imagens, 864×480, 5 s, 20 passos sem turbo): rodou como está, 468 s, pico de 15,9 GB.

### A. Rosto escondido → ela olha para trás

Entrada: último quadro do vídeo 104 (de quatro, rosto escondido, parceiro atrás). Prompt: "she turns her head and
looks back over her shoulder at the camera".

| Versão | Seed | Rosto (último / máx. nos 2 s finais) | O que aconteceu |
|---|---|---|---|
| `video_mystic` | 4242 | 0,16 / 0,29 | ação certa, cena contínua, **outro rosto** (sem óculos) |
| `video_mystic` | 777 | 0,15 / 0,20 | idem |
| Ref2VA, só a foto base como referência (com ou sem texto) | 4242 | 0,81–0,83 / 0,84 | rosto certo, mas **corta para a pose e o quadro da foto base** (o parceiro some) |
| idem, sem o Mystic | 4242 | 0,76 / 0,76 | rosto certo, ela olha para trás, mas o parceiro some e a câmera muda |
| recorte só do rosto como referência | 4242 | 0,92 / 0,92 | vira um close-up do rosto: perde a cena |
| metade de cima da foto (recorte fixo no workflow) | 4242 | 0,49 / 0,57 | pior identidade; descartado |
| 2 imagens (rosto + 1º quadro) **sem** texto | 4242 | 0,84 / 0,85 | volta a pular para a pose da foto base |
| 2 imagens, ordem invertida (1º quadro = `<Picture 1>`) | 4242 | 0,80 / 0,82 | pula para a pose da foto base |
| 2 imagens + texto curto | 4242 / 777 | 0,71 / 0,73 · 0,78 | 4242 contínuo; **777 pula no último segundo** |
| **2 imagens + texto final (escolhido)** | 4242 | **0,69 / 0,69** | cena contínua, parceiro fica, ela olha para trás de óculos |
| **2 imagens + texto final (escolhido)** | 777 | **0,62 / 0,64** | idem, sem pulo |
| 2 imagens + texto, sem o Mystic | 4242 | 0,69 / 0,72 | igual: o Mystic não muda a identidade |

### B. Desvio lento: 5 trechos de 6 s encadeados

Começa na foto base; cada trecho parte do último quadro do anterior. Trechos: (1) sorri e mexe no cabelo, (2) vira
de costas e ajoelha, (3) deita de bruços com o rosto no travesseiro, (4) rola, senta e tira o cabelo do rosto,
(5) olha para a câmera e manda um beijo. Semelhança no último quadro de cada trecho:

| Trecho | 1 | 2 | 3 | 4 | 5 |
|---|---|---|---|---|---|
| `video_ref` | 0,68 | de costas | rosto escondido | **0,80** | **0,57** (máx. 0,62, sorrindo) |
| `video_mystic` | 0,73 | de costas | rosto escondido | **−0,05** | **0,01** |

Depois dos dois trechos sem rosto o `video_mystic` devolve **outra mulher** (morena, sem as orelhas, outro corpo); o
`video_ref` devolve a mesma modelo, de óculos e orelhas. Tempo por trecho: `video_ref` 139–150 s, `video_mystic`
211–223 s.

### C. Emenda (1º quadro × imagem de entrada)

`video_ref` 32,5–35,3 dB nas continuações (`video_mystic` 35,0–36,5 dB); no `/animafoto` 28,3 contra 28,9 dB (a foto
de 1152×2016 reduzida). O 1º quadro sai praticamente igual à entrada, um pouco menos fiel que o FL2VA (~1–2 dB): a
correção de cor da emenda do agente continua necessária, como hoje.

As 5 correntes do teste B emendadas com o `video_util` do agente: diferença média absoluta (0–255) / PSNR entre o
último quadro de um trecho e o primeiro do seguinte. Entre quadros seguidos dentro de um trecho, a mediana é 1,8
(`video_ref`) e 1,5 (`video_mystic`).

| Emenda | foto→1 | 1→2 | 2→3 | 3→4 | 4→5 |
|---|---|---|---|---|---|
| `video_ref` sem correção de cor | 6,4 / 28,5 | 3,4 / 35,3 | 3,5 / 35,4 | 3,2 / 36,2 | 4,6 / 33,3 |
| `video_ref` com correção | 4,5 / 29,7 | 2,2 / 37,9 | 2,2 / 38,6 | 2,0 / 39,6 | 2,2 / 37,8 |
| `video_mystic` sem correção | 6,0 / 29,0 | 3,4 / 35,8 | 3,0 / 37,0 | 2,9 / 37,1 | 3,4 / 36,0 |
| `video_mystic` com correção | 4,3 / 29,8 | 2,0 / 38,9 | 1,7 / 40,8 | 1,8 / 40,7 | 1,8 / 40,1 |

A correção de cor funciona igual nos dois e deixa as emendas no nível de dois quadros seguidos. As emendas não estão
entre os maiores saltos do vídeo: o maior salto (~24) fica no meio do trecho 2, quando ela gira para ficar de costas
(borrão de movimento, sem corte), e aparece igual no `video_mystic`.

### D. Artefatos

- **Manchas vermelhas nas bochechas: não apareceram.** Vermelhidão bochecha − testa (a* do Lab): foto base +2,8;
  `video_ref` +0,3 a +4,2; `video_mystic` +1,4 a +5,3.
- Pele plástica: não vista. Tom de cor igual ao do `video_mystic` (a*/b* médios do Lab a ±2 nas mesmas cenas;
  o brilho só muda com o que está em quadro).
- Solas dos pés avermelhadas no trecho de bruços, **nos dois** workflows (não é do Ref2VA).

### E. `/animafoto` (`imagem` = `ref1` = foto base)

Prompt "She smiles, tilts her head and slowly runs her fingers through her hair, looking at the camera." Semelhança
média: `video_ref` 0,69, `video_mystic` 0,69 (último quadro 0,68 × 0,73). Os dois ficam bons e parecidos: com o rosto
sempre à vista não há o que corrigir. O `video_ref` é mais rápido (141 s × 215 s).

**Tempo e VRAM:** 134–150 s por trecho de 6 s (contra 211–223 s do `video_mystic`: 4 passos em vez de 8), pico de
15,5–15,8 GB com o offload parcial normal. `tempo_estimado_s` 160, `limite_s` 2000. Durações maiores que 6 s não
foram testadas (a grade 17k+5 e o limite de 15 s são os mesmos do `video_mystic`).

## Conclusão

**O `video_ref` substitui o `video_mystic` no `/estender` e no `/continuar`.** É onde o rosto se perde hoje, e foi
onde ele resolveu: depois de 2 trechos sem rosto a modelo volta a ser ela (0,80 contra −0,05), e quando ela vira a
cabeça aparece o rosto da foto base (0,62–0,69 contra 0,15–0,29). Ainda sai mais rápido. No **`/animafoto`** fica
igual em qualidade e é ~35% mais rápido, então pode trocar também, mas lá não há ganho de identidade.

Para o servidor: mandar a foto base da modelo (ou a capa do Solo Models) em `ref1` nos pedidos de vídeo. Sem `ref1`
o agente repete o 1º quadro e o workflow vira um I2V comum, sem trava de rosto.

## Cuidados

- **O texto fixo do nó 22 não pode sair.** Sem ele o Ref2VA trata a foto base como um quadro a alcançar: corta para a
  pose e o enquadramento dela no meio do trecho, e o parceiro some.
- Ainda há uma tendência a terminar perto da pose da foto base quando a ação pedida leva para lá (ex.: "senta de
  frente para a câmera" termina quase idêntico à foto). É coerente, mas vale olhar nos primeiros pedidos reais.
- A identidade fica em 0,6–0,8 (não 0,9) porque o rosto é pequeno no vídeo e muda de expressão; o ganho é sobre o
  `video_mystic`, que cai a ~0 depois de um trecho sem rosto.
- O 1º quadro é um pouco menos fiel que no FL2VA (32–35 dB): manter a correção de cor da emenda.
