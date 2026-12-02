# Plano — Solo Lipsync: sincronização labial rápida na Bella.exe (MuseTalk 1.5)

Status: planejamento (25/11/2026). O MuseTalk ainda não foi implementado.

> **Atualização de 01/12/2026.** A Bella.exe virou o **Solo Camarim** (`Camarim.exe`); onde este plano diz Bella.exe,
> leia Camarim. O Estúdio já existe (pelo Solo Render, não como estava no `ESTUDIO.md`). O Camarim já ficou pronto
> para o lipsync, sem o motor:
> - **Palco:** na página Conversa, o vídeo base da modelo toca em loop entre as falas (`.avatar-loop`), por baixo do
>   vídeo da fala (`.avatar-video`); o palco muda de círculo para um quadro 3:4 quando há vídeo base.
> - **Por modelo:** `%LOCALAPPDATA%\Solo\Bella\lipsync\avatares\<id da modelo ou legado>\base.mp4` (`AvatarBase.cs`),
>   exibido pela pasta virtual `https://avatar.camarim.local/`. O palco acompanha a modelo selecionada; sem
>   `base.mp4`, mostra a foto parada.
> - **Configurações → Aparência:** escolha do motor (SadTalker ativo; MuseTalk 1.5 desativado, “em breve”) e o botão
>   que abre a pasta do vídeo base da modelo.
> - O SadTalker continua igual (`AvatarAnimado.cs`, `avatar/gerar.py`).
>
> Falta o que está nas fases abaixo: o serviço `solo-lipsync`, o `Lipsync.cs`, o clipe da fala por URL (hoje vai em
> base64) e a sincronia com o áudio. Tarefa 40 no `PENDENCIAS.json`.

## Objetivo

Trocar o avatar animado atual (SadTalker, cerca de 1 minuto por fala) por uma sincronização labial quase em tempo real,
aproveitando a RTX 5060 Ti 16 GB do PC novo.

Metas:
- Fase 3: o vídeo fica pronto em menos tempo que a própria fala.
- Fase 4: a Bella começa a falar mexendo a boca em até ~1,5 s depois de o áudio chegar.
- Entre as falas, a Bella fica "viva" (vídeo base em loop, piscando e respirando), em vez de uma foto parada.

## Como é hoje (o que muda)

- `AvatarAnimado.cs` abre um processo Python novo a cada fala (`avatar/gerar.py` → SadTalker `inference.py`, tamanho 256, `--still`)
  e espera até 5 minutos. Os modelos são recarregados na GPU toda vez.
- O MP4 final vai para a tela inteiro em base64 pela ponte (`avatar_video`, limite de ~23 MB) e já contém a trilha de voz.
- Cache de 5 vídeos em `%LOCALAPPDATA%\Solo\Bella\avatar-cache`.
- Nada roda com a opção desmarcada. **Esse princípio continua.**

## Decisões

- **Motor:** MuseTalk 1.5. Ele mexe só na boca de um vídeo existente (região do rosto 256 x 256) e roda em tempo real porque,
  depois do preparo, cada quadro usa só a UNet e o decodificador VAE. Já foi rodado numa RTX 5060 Ti com PyTorch cu128.
- **Vídeo base por modelo:** um loop curto da Bella parada, gerado uma vez. O preparo (detecção do rosto, máscaras, latentes)
  fica em cache por modelo.
- **Serviço residente local:** um processo Python (`solo-lipsync`) fica ligado só enquanto o avatar animado estiver marcado.
  A Bella.exe o inicia, encerra junto ao fechar e fala com ele em `127.0.0.1`, com uma chave gerada a cada início.
- **SadTalker fica como reserva** até o MuseTalk estar validado. Depois sai do código.
- **Sem servidor:** nada vai para a VPS. Uso pessoal por enquanto; antes de qualquer uso comercial (soDeles), conferir as licenças
  dos pesos e dos componentes (whisper, dwpose, face-parsing, VAE).

## Arquitetura

```
Bella.exe
  Lipsync.cs ── inicia/encerra o processo, confere saúde, manda pedidos (HTTP em 127.0.0.1:<porta>, chave por sessão)
      │
      ▼
solo-lipsync (Python, lipsync-env, PyTorch cu128, MuseTalk 1.5 carregado uma vez)
      │  avatares preparados em cache
      ▼
%LOCALAPPDATA%\Solo\Bella\lipsync\
  avatares\<modelo>\base.mp4      ← vídeo base em loop
  avatares\<modelo>\preparo\      ← latentes, máscaras e coordenadas do rosto (cache do MuseTalk)
  falas\                          ← clipes gerados (cache curto, como hoje)
```

Endpoints do serviço (todos só em loopback, com `Authorization: Bearer <chave da sessão>`):

| Endpoint | Função |
|---|---|
| `GET /saude` | pronto?, GPU, VRAM, avatares preparados |
| `POST /avatares/preparar` | `{modelo, video}` → prepara e guarda em cache (uma vez por vídeo base) |
| `POST /falar` | `{modelo, audio}` → fase 3: devolve o caminho do clipe pronto; fase 4: abre o fluxo de quadros |
| `GET /falar/{id}/quadros` | fase 4: quadros JPEG em fluxo, com número do quadro |
| `POST /cancelar/{id}` | interrompe uma fala (o botão ■ da Bella) |

## Vídeo base (o que gerar para cada modelo)

- 5 a 10 s, 25 fps, 512 a 720 px de altura, rosto de frente ocupando boa parte do quadro.
- Boca fechada ou levemente aberta e parada; piscadas e respiração naturais; cabeça quase parada.
- Sem mãos, cabelo ou objetos passando na frente da boca; luz estável.
- Gerar no Grok ou no ComfyUI a partir da foto da modelo. Depois, transformar em loop sem emenda com FFmpeg
  (vai e volta, ou corte no ponto em que a pose se repete).
- Começar pela Bella. Depois, um vídeo base por modelo do Models.

## Fases

**Fase 0 — instalação e prova (Jefferson / Antigravity)**
- Criar `lipsync-env` (Python 3.10 ou 3.11) com PyTorch 2.7+ cu128 (necessário para Blackwell, sm_120).
- Instalar o MuseTalk 1.5 e baixar os pesos (UNet v1.5, VAE ft-mse, whisper tiny, dwpose, face-parsing).
- Ponto de atenção: o preparo usa dwpose/mmpose/mmcv, que costuma dar trabalho no Windows com Blackwell. Se travar:
  procurar wheels prontas de mmcv para cu128 ou trocar a detecção do preparo por `face_alignment` (só roda no preparo).
- Rodar o `realtime_inference` do próprio MuseTalk com um vídeo de teste e medir o fps na 5060 Ti.
- **Critério para seguir:** 25 fps ou mais na geração, depois do preparo.

**Fase 1 — vídeo base da Bella**
- Gerar e ajustar o loop da Bella seguindo as regras acima. Testar o preparo com ele.

**Fase 2 — serviço `solo-lipsync`**
- Script Python em `desktop/bella/lipsync/` (como a pasta `avatar/` de hoje), que carrega os modelos uma vez e atende os endpoints.
- Áudio: MP3 da voz → WAV 16 kHz mono (FFmpeg), limite de 30 s como hoje.
- Fase 3 gera o clipe inteiro sem áudio (a voz toca pela Bella, como agora).
- Saída de progresso por etapa e erros sem texto de conversa nem caminhos nos logs (mesma regra do `gerar.py`).
- Testes do serviço com um modelo falso (sem GPU) para rodar na compilação.

**Fase 3 — integração na Bella.exe**
- `Lipsync.cs`: inicia o serviço quando o avatar animado é marcado (ou na abertura, se já estiver marcado), espera `/saude`,
  encerra ao desmarcar e ao sair. Escolha de motor nas preferências: MuseTalk (padrão) ou SadTalker (reserva).
- O clipe pronto deixa de ir em base64: a pasta `lipsync\falas` é mapeada como host virtual no WebView2 e a tela recebe só a URL.
- Voz e vídeo sincronizados pelo relógio do áudio. A Mini-Bella continua com cópia muda.
- Entre falas: o vídeo base toca em loop, mudo.
- `--lipsync-self-test` no `Compilar.ps1`: desligado por padrão, inicia/encerra, chave, limites, cancelamento e caminhos.

**Fase 4 — tempo real**
- `/falar` passa a soltar quadros conforme gera. A tela desenha os quadros num `<canvas>` presos ao `currentTime` do áudio,
  com um pequeno buffer (~0,5 s) antes de começar. Se a geração atrasar, segura o quadro atual sem travar a voz.
- Respostas longas: o áudio pode vir em partes e cada parte já começa a ser animada.

**Fase 5 — várias modelos**
- Vídeo base e preparo por modelo; troca automática quando a seleção do Models muda (a Bella.exe já acompanha a modelo selecionada).
- Modelo sem vídeo base: usa a foto parada e só o áudio, com aviso nas configurações.
- Bella Legado continua usando o vídeo base local da Bella.

## Riscos

- **mmcv/dwpose no Windows com Blackwell** (fase 0): é o maior risco. As alternativas estão descritas acima.
- **VRAM dividida** com ComfyUI e VoiceStudio: o MuseTalk usa pouco, mas o serviço deve liberar a GPU quando o avatar for desmarcado,
  e o Estúdio (quando existir) avisa se o lipsync estiver ligado durante uma geração pesada.
- **Tremida e resolução:** o MuseTalk gera quadro a quadro e só refaz a área da boca (256 x 256). Na janela da Bella isso pouco aparece;
  se incomodar, testar uma suavização leve entre quadros.
- **Vídeo base ruim** (boca coberta, rosto girando) estraga o resultado: seguir as regras do vídeo base.

## Regras do projeto

- Cada mudança vira um commit no repositório do Solo Bot; o push é do Jefferson.
- Código em português, no estilo de `desktop/bella` (.NET Framework 4.8, WebView2, `csc` do `Compilar.ps1`), sem instalar serviços do Windows.
