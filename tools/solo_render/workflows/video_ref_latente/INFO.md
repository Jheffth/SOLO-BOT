# video_ref_latente

O `video_ref` com continuação em latente (tarefa 39). Cada trecho salva o próprio latente (vídeo + som). O
`/estender` e o `/continuar` seguinte continuam desse latente, sem decodificar o último quadro e codificar de novo no
VAE. Para ativar no servidor: `RENDER_VIDEO_WORKFLOW=video_ref_latente` no `.env` da VPS.

## Pacote

ComfyUI-H3-Motion-Context **v0.8.0** (NikoDemon80), em `ComfyUI/custom_nodes/ComfyUI-H3-Motion-Context`. Exige
ComfyUI 0.34.0+ (o PC tem 0.46.0; a 0.3.1 do pacote é só para ComfyUI até 0.33.4). Licença **GPL-3.0**: uso interno,
sem redistribuir o pacote. Não tem dependências próprias, não faz chamadas de rede e não altera o ComfyUI. Ele só
registra nós; o `layout_contract.py` confere a matemática do layout do H3 na 1ª execução e recusa rodar se uma
atualização do ComfyUI quebrar algo.

## O que muda em relação ao video_ref

| Nó | O que faz |
|---|---|
| 40 Load Latent | `clip_index` ← campo `latente_carregar` (o pedido base); 0 = 1º trecho, sem contexto (não lê arquivo) |
| 41 H3 Motion Context | depois do Ref2VA + Add Guide; `context_length` 22, `audio_context_length` 18, hold `pinned`, Geiru drop desligado |
| 11 / 14 | o guider recebe o condicionamento do 41; o sampler recebe o latente do 41 (com hold `pinned` é o vazio, sem mudança) |
| 42 Save Latent | `clip_index` ← campo `latente_salvar` (este pedido) → `output/solo_render_latente/clip_<n>.safetensors` (~8 MB) |
| 43 Trim | tira os 22 quadros carregados (imagem e som), `level_first_frame` e `match_tail` ligados |
| 31 / 32 | o PNG do último quadro continua (sai depois do Trim) |

- **Duração:** o manifesto usa `mais` +14. 6 s viram 158 quadros. Num trecho continuado, o Trim tira os 22
  carregados e sobram 136 entregues (5,7 s). O 1º trecho, sem contexto, entrega os 158 (6,6 s).
- **Manifesto:** `"latente": {"repete_primeiro_quadro": false, ...}`. A emenda do agente mantém todos os quadros do
  trecho novo, porque o Trim já tirou a cabeça repetida.
- **Sem latente, como antes:** quando não há latente (base de outro workflow, vídeo enviado com `/base`, cópia local
  apagada, arquivo fora de `pasta_saida_comfy`), o agente manda 0 e o trecho nasce do PNG.
- **Spectrum:** desligado (não está instalado).

**Add Guide e `<Picture 2>` com a cabeça de contexto.** Com latente carregado, o próprio Motion Context descarta o
Add Guide do quadro 0. O log diz "dropped 1 keyframe anchor(s) at frame(s) [0]: the pinned head already decides
frames 0..21". Quem decide o início é a cabeça carregada. Por isso o nó 21 ficou no grafo: no 1º trecho (Load 0)
ele fixa a foto no quadro 0, como no `video_ref`. A `<Picture 2>` (o PNG do último quadro) segue como referência de
cena do trecho inteiro, e o rosto vem da `<Picture 1>` (ref1, a foto base). Nos testes isso não causou corte nem
pulo de pose.

## Medidas (01/12/2026)

Corrente de 6 trechos de 6 s com as mesmas seeds (3737+i) e os mesmos prompts. A partida é a foto base (base_99).
As medidas foram feitas no vídeo emendado pelo `video_util` do agente:
- **Nitidez:** variância do Laplaciano, média dos quadros do trecho.
- **ArcFace:** média contra a foto base (o 3º trecho tem o rosto escondido).
- **Emenda:** diferença média absoluta (0–255) entre o último quadro de um trecho e o 1º do seguinte.
- **Tempo:** execução no ComfyUI. Pico de VRAM pelo nvidia-smi.

| Corrente | Nitidez 1º → 6º | ArcFace médio (6º) | Emendas (normal entre quadros) | Tempo/trecho | VRAM |
|---|---|---|---|---|---|
| `video_ref` + PNG (hoje) | 53,7 → 41,4 (**−23%**) | 0,604 (0,583) | 2,0–2,6 (2,5) | **145 s** | 15,6 GB |
| latente, turbo 4 passos | 54,1 → 76,5 (**+41%**) | 0,606 (0,599) | 2,0–3,1, uma de 7,6 (2,7) | 183 s | 15,6 GB |
| latente, turbo + Join Match | 54,1 → 74,9 (+38%) | 0,608 (0,626) | 2,0–3,1, uma de 6,8 (2,8) | 178 s | 15,6 GB |
| latente, 20 passos sem turbo | 45,0 → 53,5 (+19%) | 0,600 (0,654) | 1,5–3,0 (2,1) | **680 s** | 15,6 GB |

Notas:
- **Nitidez:** com o latente a nitidez deixa de cair ao longo da corrente; com o PNG ela cai 23%. A emenda de 7,6
  no turbo coincide com movimento (ela se inclina para a câmera). Olhando os quadros, é a mesma pose, sem corte.
- **Join Match:** no modo `auto`, leu todas as cenas como "em movimento" e deixou quase todas as emendas como
  estavam; corrigiu o brilho de uma só. Muda pouco nestas cenas, e por isso não entrou no workflow. O teste com 20
  passos + Join Match foi interrompido para não atrasar os pedidos reais (cada trecho leva 11 min).
- **Turbo × 20 passos:** sem turbo a pele fica com textura mais fina e cores mais naturais no fim da corrente. As
  emendas também ficam mais suaves, mas cada trecho custa 3,7× mais (680 s contra 183 s). No turbo, a vermelhidão
  (a\*) e a saturação do rosto no fim da corrente ficaram no mesmo nível do começo, sem acumular.
- **Som:** o README do pacote diz que o turbo deixa o som mais abafado na corrente. Não foi medido aqui.

## Pendências

- **Limpeza:** os latentes ficam em `ComfyUI/output/solo_render_latente/` (~8 MB por pedido) e o agente ainda não
  apaga os antigos.
- **Resolução:** um latente não muda de resolução. Se um dia o vídeo mudar de 512x896, a corrente recomeça do PNG.
