# SOLO BOT — Arquitetura

Um bot só (Telegram + WhatsApp), com painel web próprio (cadastro, login,
canais, sistemas), atendendo vários projetos Solo na mesma VPS (Contabo).
Projetos iniciais: **Solo Finances** e **Solo Rotinas**. O aplicativo **Bella** para Windows
usa o mesmo hub como canal de conversa, com reconhecimento local da chamada e chave própria.

Como ele conversa e como as contas se ligam: **[INTERACAO.md](INTERACAO.md)**.

## Decisões

| Data | Decisão |
|---|---|
| 30/09/2026 | O SOLO BOT assume o **token do Telegram e a instância Evolution do Rotinas**. Os vínculos do Finances são refeitos. |
| 30/09/2026 | Roteamento por **prefixo + modo ativo** (`/fin`, `/rot`, expira em 30 min). |
| 30/09/2026 | **Conta Solo** é o hub. Os sistemas se ligam a ela **de dentro para fora**, num fluxo *authorization code* (ver INTERACAO.md). Nada de migrar usuários. |
| 30/09/2026 | Os canais (Telegram/WhatsApp) pertencem à Conta Solo, não aos sistemas. |

## Peças

```
Telegram ─┐                            ┌─► solo_finances  /interno/bot/{mensagem,acao,resgatar}
          ├─► solo_bot ────────────────┤
WhatsApp ─┘   conta · canais · vínculo └─► solo_routines  /interno/bot/{mensagem,acao,resgatar}
(Evolution)   sessão · modo · render
   ▲             ▲
   │             └── POST /interno/enviar  ◄── avisos dos sistemas
   └── painel web (cadastro, login, canais, sistemas, admin)
```

```
SOLO BOT/
├── backend/
│   ├── main.py            FastAPI + arquivos estáticos
│   ├── config.py          variáveis de ambiente
│   ├── database.py        modelos (SQLAlchemy)
│   ├── seguranca.py       senha, JWT, tokens, comparação em tempo constante
│   ├── nucleo/
│   │   ├── roteador.py    o cérebro do hub: modo ativo, comandos, pergunta pendente
│   │   ├── modulos.py     registro dos sistemas + cliente HTTP interno
│   │   └── render.py      opções neutras → teclado Telegram / lista WhatsApp
│   ├── canais/            telegram.py · evolution.py (só transporte)
│   └── routers/           auth · conta · conectar · webhooks · interno · admin · atalho (Siri)
├── frontend/              entrar/cadastro · painel · conectar · admin (HTML/CSS/JS, sem build)
├── desktop/bella/         aplicativo Windows portátil · modelo local · compilação e testes
├── tests/                 pytest: fluxos de ponta a ponta + adaptadores
├── integracao/            o que encaixa em cada sistema (ver integracao/LEIA-ME.md)
└── Dockerfile · docker-compose.yml · .env.example
```

## Contrato interno (Solo Bot → sistema)

Todos com cabeçalho `X-Solo-Token: <BOT_SERVICE_TOKEN do sistema>`, só na rede interna.

| Rota | Corpo | Resposta |
|---|---|---|
| `POST /interno/bot/resgatar` | `{codigo}` | `{usuario_id, nome}` ou 404 |
| `POST /interno/bot/mensagem` | `{usuario_id, canal, origem, texto, via_audio?}` ou, para quem declara `audio.recebe`, `{…, audio_base64, mime}` | `{mensagens: [{texto, opcoes, falado?, audio?: {base64, mime}}]}` — `falado` = versão para ouvir; a síntese é do Solo Bot |
| `POST /interno/bot/acao` | `{usuario_id, canal, origem, dados}` | `{mensagens: [...], curta}` |
| `POST /interno/bot/desvinculado` | `{usuario_id}` | `{ok}` (opcional) |
| `GET /interno/bot/manifesto` | — | o `bot_manifesto.json` do sistema |

E no sentido contrário (sistema → Solo Bot):

| Rota | Corpo |
|---|---|
| `POST /interno/enviar` | `{usuario_id, texto, opcoes?, falado?, voz?, valido_ate?, tom?}` (cabeçalho `X-Solo-Token` do sistema; o token diz o app) → `{entregues, adiados, descartados, vinculado}` |
| `POST /interno/avisar-numeros` | `{numeros, texto, referencia, persona?}` — números de WhatsApp sem Conta Solo (ex.: vendas da Ótica Elite); idempotente por referência → `{aceitos, repetidos, recusados, persona}` |
| `POST /interno/manifesto` | o `bot_manifesto.json` — o sistema empurra ao subir |

## Onde mora cada comando

**A lógica mora no sistema; a conversa mora no Solo Bot.** Se o comando lê ou grava
dados de um sistema (`/saldo`, `/ok`), ele é do sistema. Se é sobre a conversa
(`/menu`, `/sair`, `/conta`) ou junta sistemas (um futuro `/resumo`), é do Solo Bot.

### Manifestos: como o Solo Bot descobre comandos novos

Cada sistema tem um `bot_manifesto.json` ao lado do `solobot_ponte.py`:

```json
{
  "versao": "2026.10.02",
  "comandos": [{"comando": "/meta", "descricao": "Progresso das metas", "exemplo": "/fin meta"}],
  "exemplos": ["gastei 80 almoço nubank"],
  "novidades": ["Agora dá para ver suas metas."]
}
```

- **Empurrado:** o sistema manda o manifesto ao subir (`anunciar_manifesto_em_segundo_plano`).
- **Buscado:** o Solo Bot pede a cada sistema de 10 em 10 minutos (`MANIFESTO_MINUTOS`),
  ou na hora, pelo botão **Buscar manifestos** da Administração.
- **Usado em:** `/ajuda` do hub, cartão "Como falar comigo" do painel e coluna Manifesto do admin.
- **Novidades:** `versao` nova de um manifesto já conhecido vira mensagem para quem tem o
  sistema conectado (canais com avisos ligados), com as `novidades` e os comandos novos.
  O primeiro manifesto de um sistema não é anunciado.
- `"oculto": true` tira da vitrine um comando que existe, mas não faz sentido pelo Solo Bot.
- `"uso": "/somar <título> <valor>"` é a sintaxe exata, na ordem. A IA de intenção segue isso para
  transformar "some 25 na meta da noite" (texto ou áudio) em `/somar noite 25`.

**Comando novo num sistema:** escrever o comando no bot do sistema, pôr uma linha no
manifesto, trocar a `versao` (e, se quiser anunciar, escrever em `novidades`), deploy do
sistema. O teste de coerência de cada sistema falha se o manifesto e o bot se desencontrarem.

## Migração (sem derrubar nada)

1. Subir o `solo_bot` ao lado dos bots atuais (banco `solo_bot_db` no mesmo `solo_db`).
2. Encaixar `integracao/finances` e `integracao/rotinas` nos backends.
3. Apontar o webhook do Telegram do Rotinas e a Evolution do Rotinas para o `solo_bot`.
4. Cada usuário cria a Conta Solo, liga os canais e conecta os sistemas pela aba Bots.
5. Desligar o Telegram e a Evolution/Redis próprios do Finances e remover os webhooks antigos.

## Subir na VPS

```bash
# 1. banco próprio no Postgres que já existe
docker exec -it solo_db createdb -U admin solo_bot_db

# 2. código em /root/app/solo_bot, .env a partir do .env.example
cd /root/app/solo_bot && cp .env.example .env && nano .env

# 3. subir
docker compose up -d --build

# 4. Caddy (mesmo Caddyfile dos outros)
solobot.duckdns.org {
    reverse_proxy solo_bot:8000
}
```

Depois, crie a conta com o e-mail de `ADMIN_EMAILS` e abra **Administração**:
*Ligar webhook* (Telegram) e *Gerar QR / Reaplicar webhook* (WhatsApp).

## Testes

A Bella é compilada com `desktop/bella/Compilar.ps1`. A execução inclui testes locais sem microfone
e gera um ZIP portátil. O workflow `Bella para Windows` publica esse ZIP como artefato do GitHub.
O backend usa `/api/bella/mensagem` e o painel gera/revoga sua chave em `/api/conta/bella`.
As chaves de provedor continuam exclusivamente no servidor.
As saudações usam `/api/bella/saudacoes` e `/api/bella/saudacao`, catálogo com 20 frases
personalizadas pelo login e cache por voz em `nucleo/saudacoes.py` e `nucleo/audio_cache.py`.
O volume `bella-audios` preserva os MP3 entre deploys; o cliente também guarda cópias locais.
O mesmo cache persistente guarda os Ecos (`tom: sussurro`), por texto, voz, modelo,
ajustes e formato do canal. `fala.sintetizar` ativa a gravação automaticamente para esse
tom; o perfil de reserva do Sistema é separado do perfil das saudações da Bella.
Os testes de Ecos verificam repetição pela ponte, reinício, concorrência e troca de voz.
Os testes internos verificam saudação antes da captura, ausência de repetição no ciclo,
reutilização do cache, troca de perfil e bloqueio após revogação da chave.
`Arquivos.cs` executa operações locais somente nas pastas escolhidas pelo usuário Windows;
`PedidosWindows.cs` separa comandos locais dos sistemas, depois da transcrição em
`/api/bella/transcrever`. Os testes internos de arquivos usam dados temporários e verificam
confirmações e isolamento das opções. `/api/bella/voz-local` recebe só códigos de respostas
fixas reutilizáveis, preservando os nomes e resultados dos arquivos no computador.
`/api/bella/interpretar-comando` usa `nucleo/comandos_locais.py` para reconhecer paráfrases
dos comandos locais pelo Gemini, somente por frase/ID, sem caminhos cadastrados.
`Navegador.cs` abre sites e resultados de buscas no navegador padrão; a configuração
guarda os tipos e destinos no Windows. A interpretação também recebe tipo e devolve
assunto para uma pesquisa variável, sem receber os destinos. Os testes locais simulam
a abertura e verificam codificação, protocolos, escolhas e compatibilidade dos cadastros.
`Programas.cs` executa os cadastros de tipo `word` ou `programa`, antes dos arquivos e
do roteamento aos sistemas. Ditado e abertura reconhecíveis são locais; pedidos livres
usam `/api/bella/programa` e `nucleo/programas.py`, que recebem somente frase, ID e tipo.
Uma resposta de IA contém apenas ID, ação permitida e texto; nunca escolhe executável.
`Word.cs` reutiliza o Word por COM e pelo modelo nativo da janela, inserindo texto sem
substituir a seleção. `--word-self-test` verifica a integração em um documento isolado
quando não houver Word aberto. A compilação normal usa um editor simulado, sem Office.

```bash
pip install -r requirements.txt pytest
python -m pytest -q tests
```

## Pendência de segurança

`01 - SOLO ROTINAS/webapp/docker-compose.yml` (serviço `whatsapp`, `DATABASE_CONNECTION_URI`)
ainda carrega a senha do Postgres em texto puro num arquivo versionado. Mover para `.env` e trocar a senha.

## Motor secundario de voz

A sintese em `backend/nucleo/fala.py` tenta primeiro a cadeia ElevenLabs existente.
Somente depois de falhar usa `backend/nucleo/voicestudio.py`, se configurado.
A reserva preserva os formatos dos canais e o cache de saudacoes e Ecos, sem
alterar a preferencia do principal. Configuracao: [VOICESTUDIO.md](VOICESTUDIO.md).

O painel Administração > Voz do bot permite escolher o motor global: Automático,
ElevenLabs ou VoiceStudio. A seleção manual usa exclusivamente o provedor escolhido
e fica persistida em `Configuracao.motor_voz`; o padrão continua Automático.
A Bella recebe o perfil do motor selecionado para separar o cache das saudações.

## Envio manual de áudio

`backend/routers/disparos.py` fornece `/api/admin/audios` somente ao administrador:
contatos por conta, geração pela voz configurada e envio único via Evolution.
`ContatoAudio` e `EnvioAudio` em `database.py` persistem contatos e idempotência.
`evolution.enviar_audio_confirmado` informa aceitação, recusa ou resultado incerto,
sem repetir a chamada. A interface fica em `admin.html`, `static/disparos.js` e
`static/admin.css`. Abrir a página ou consultar um envio nunca gera nem envia áudio.

## Diagnóstico de latência de voz

`fala.py` e `voicestudio.py` registram duração de cada tentativa de síntese;
`routers/bella.py` mede separadamente o preparo do texto falado. VoiceStudio usa
`VOICESTUDIO_STEPS` (16 por padrão, 1–128), incluído na identidade do cache.
`GreetingLibrary.Warm` evita o lote de pré-geração quando o perfil é VoiceStudio,
conservando geração sob demanda e cache. Consulte `VOICESTUDIO.md`.

## Avatar local opcional

O Bella.exe consulta `GET /api/bella/perfil` com sua própria chave para obter a
foto da modelo selecionada no Models. A rota valida a seleção, a classificação
permitida e a capa de nível 0 pertencente àquela modelo, e retorna somente nome,
identificadores e miniatura (até 2 MiB), sem persona, memória ou credencial de serviço.
O cliente consulta ao abrir, depois das mensagens e a cada 15 segundos; o identificador
da foto evita baixar novamente uma capa inalterada. Trocar o acesso descarta o retrato
anterior. Uma modelo sem capa usa o orbe; voltar ao Legado restaura a foto local,
que nunca é sobrescrita pela integração. O avatar animado usa o retrato exibido.

Settings.AvatarAnimado (false por padrao) e AvatarMotor sao preferencias locais
cifradas. Nucleo.Dizer passa pelo audio normal quando a opcao esta desligada.
AvatarAnimado.cs inicia um processo Python descartavel, guarda ate cinco videos
e cancela o processo pelo token de voz. avatar/gerar.py adapta o SadTalker
local sem servidor HTTP, com limites de duracao e resolucao. Janela/Vista enviam
o MP4 a ui/avatar.js, que confirma inicio/fim por identificador e espelha
o video mudo na Mini-Bella. Nao ha alteracao na API ou no provedor de voz.
Validacao: AvatarTestes, tests/test_bella_avatar_ui.cjs, geracao real via C#
e reproducao real no WebView2 com o som do teste silenciado.

## Latência dos comandos no WhatsApp

A entrega de texto e listas do WhatsApp acontece antes do resumo e da síntese
opcional de voz. As escolhas numéricas são registradas antes da síntese, permitindo
responder à lista enquanto o áudio é preparado. Mensagens com formato exclusivo
de áudio continuam sem texto quando a voz é entregue; falhas preservam o texto
de reserva. O comando do sistema nunca é repetido por falha na voz.

No hub com um único sistema conectado, a interpretação já calculada é reutilizada,
inclusive quando a IA não responde. Pedidos de texto que não exigem voz não
consultam a configuração dos motores de síntese.

Os logs INFO registram duração em segundos para fila do webhook, download de
áudio/imagem, roteamento, envio de texto, preparação da voz e processamento total.
Chamadas à Evolution e tentativas do Gemini também registram sua duração, sem
incluir conteúdo das mensagens, números, áudio ou credenciais nesses registros
de tempo. Os tempos de síntese ElevenLabs e VoiceStudio já existentes continuam.
Isso permite separar lentidão do provedor, do sistema conectado e do transporte.
Não há medição de tempo real da VPS nos testes locais.


## Prints do Strava: corrida e exercícios

Imagens recebidas por WhatsApp, Telegram e Bella.exe são encaminhadas ao Rotinas para identificação antes de entrar como referências de prompts. Pedidos explícitos de prompt preservam seu fluxo. Prints do Strava completos registram a corrida automaticamente na conta vinculada; imagens incompletas e falhas de leitura não viram referências. A data usa o dia do envio para Hoje/Ontem e pode ser substituída na legenda. Contrato e limites: [INTEGRACAO_TREINOS.md](INTEGRACAO_TREINOS.md).


## TV LG de casa (ponte local)

`nucleo/tv_lg.py` entende pedidos de TV em português e guarda a fila de comandos; só a conta
administradora usa, em qualquer modo, antes do roteamento aos sistemas. A ponte
(`ponte_tv/ponte.py`, no notebook de casa) faz long-poll autenticado em `routers/ponte_tv.py`
com `PONTE_TV_TOKEN`; o bot nunca abre conexão para a casa. A fila é em memória (um processo
uvicorn). Ações, segurança e pareamento: [ponte_tv/LEIA-ME.md](ponte_tv/LEIA-ME.md).


## Cópia privada das memórias para o Models

A seleção entre Bella (Legado) e o canal Models está documentada em [MODELS.md](MODELS.md).
O padrão permanece no legado; as novas conversas do canal Models são persistidas
no serviço Models, isoladas por dono e modelo, sem alterar a memória legada.

GET /interno/bella/memorias exporta somente histórias (/eternizar, /narrador e passado), lembranças, arquivo de conversas e resumos da própria conta administradora. Exige o token do módulo models e X-Solo-Contexto HS256 com MODELS_CONTEXTO_KEY, emissor solo-models, destinatário solo-bot-memorias, dono solo-bot:conta:ID, modelo, emissão e expiração em até 120 segundos. O Models resolve o dono pelo mapeamento importado; a rota recusa contas comuns e outros serviços. A chave coincide com CONTEXTO_SERVICE_KEY do Models.

O Models mantém o arquivo consultável em Minhas memórias, agrupado por ano, mês e dia, com cópia JSON no volume privado e sincronização opcional a cada minuto. O Bot continua gravando e recuperando essas memórias para a conversa normalmente; a sincronização não chama IA nem altera os comandos de memória. Nenhum conteúdo de memória ou credencial é registrado nos logs dessa exportação.


## Seleção no portal Models

O catálogo do Solo Models oferece uma chave no card e na prévia da modelo. O portal usa a sessão da própria Conta Solo e aplica a seleção nos canais e no Bella.exe pelo Bot; o painel do Solo Bot mantém somente a Bella Legado e um link para o Models. Cenas e suas memórias continuam persistidas no Models. A seleção técnica da anfitriã no Bot permanece por conta, para o roteamento dos canais.

`GET/PUT /interno/models/portal/selecao` exige o token do módulo Models e uma afirmação HS256 assinada com `MODELS_CONTEXTO_KEY`, com dono `solo-bot:conta:N`, método, rota, emissor `solo-models`, audiência `solo-bot-selecao` e validade de até 90 segundos. O navegador não recebe esse token nem escolhe o dono. O servidor busca a conta ativa e suas permissões reais. Até três participantes para o Arquiteto; contas comuns selecionam individualmente. A revisão da seleção recusa gravações de abas antigas. O retorno não inclui memórias, persona ou conteúdo da cena. Erros de leitura não viram seleção vazia. Nenhuma fala ou síntese de voz é disparada ao marcar as chaves.

## Solo Render: foto automática do /promptmodelo

Com `/autorender` ligado (só o Arquiteto), cada `/promptmodelo` salvo no Solo Prompts entra na fila `render_pedidos`
(`nucleo/fila_render.py`). O agente do PC busca os pedidos em `/api/render/*` com `X-Render-Token` (`RENDER_TOKEN`),
roda o workflow do ComfyUI local e devolve a foto; o Solo Bot a repassa ao Solo Prompts
(`POST /interno/bot/prompts/{id}/imagem`, vira a capa) e avisa no chat de onde veio o pedido (Bella.exe: primeiro
canal com avisos, WhatsApp antes). `/render` mostra a fila e cancela pedidos. Plano e contrato: [RENDER.md](RENDER.md).
