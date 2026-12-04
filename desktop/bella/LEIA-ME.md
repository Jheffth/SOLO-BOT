# Solo Camarim — o estúdio das modelos do Solo para Windows

Aplicativo portátil para Windows 10/11 de 64 bits, .NET Framework 4.8 e Microsoft Edge WebView2.
O computador precisa de um microfone padrão e conexão ao Solo Bot para executar pedidos.

O app se chamava **Bella.exe**. Como ele passou a servir várias modelos (Solo Models), virou o **Solo Camarim**
(`Camarim.exe`). A **Bella continua sendo a personagem** da Conversa: o nome, a voz, o “Olá Bella” e o modo Safada
não mudaram. Neste documento, “Bella” é sempre a personagem; o aplicativo é o Camarim.

## Solo Camarim

### O que mudou de nome e o que não mudou

| Mudou | Não mudou |
|---|---|
| Título da janela, ícone perto do relógio, balões e mensagens | Rotas `/api/bella/*` e o cabeçalho `X-Bella-Chave` |
| `Camarim.exe`, `dist\Camarim`, `Camarim-Windows.zip` | A pasta do código (`desktop/bella`) e o namespace `Bella` |
| O caminho do “iniciar com o Windows” (corrigido no primeiro início) | A pasta de dados `%LOCALAPPDATA%\Solo\Bella` (chave, preferências, WebView2) |
| Ícone: um espelho de camarim com lâmpadas | Os nomes internos do mutex e do registro (`SoloBella`) |

**Vindo da Bella.exe:** saia da Bella pelo ícone perto do relógio, extraia o `Camarim-Windows.zip` (pode ser na
mesma pasta) e abra o `Camarim.exe`. Nada se perde: a chave, as preferências, a foto e os comandos estão na pasta
de dados, que é a mesma. Se o `Bella.exe` antigo estiver na pasta, o Camarim pergunta **uma vez** se pode
removê-lo e só apaga com o **Sim**. Não há atualização automática: a troca é sempre manual, pelo ZIP.

### As páginas (navegação lateral)

| Página | O que tem |
|---|---|
| **Conversa** | O palco, a conversa e o compositor de sempre. |
| **Estúdio** | Fotos e vídeos pelo Solo Render (abaixo). |
| **Prompts** | O antigo painel “Ferramentas”: referência, frames de vídeo, criativo, atalhos e montar pedido. |
| **Galeria** | **Criar** (gerar e modificar imagens com prompts) e todos os resultados do Solo Render da conta. |
| **Vozes** | As vozes do VoiceStudio: usar, testar, apagar e clonar. |
| **Comandos** | As automações (a antiga aba Comandos da gaveta). |
| **Configurações** | Aparência, conversa, escuta, conexão e arquivos (a antiga gaveta). |

A janela abre em 1280×800 (mínimo 1000×680) e lembra tamanho, posição e se estava maximizada.
A mini janela e o ícone perto do relógio funcionam como antes.

### Estúdio

Tudo passa pelo **Solo Render** (a fila fica no servidor e o agente do PC gera no ComfyUI; ver `RENDER.md`).
O Camarim não fala com o ComfyUI: cada botão faz o mesmo que o comando do chat, com as mesmas regras.
Por enquanto é só para a conta administradora, como o Solo Render no chat.

- **Topo:** a modelo selecionada (dá para trocar; é a mesma escolha do `/models`), a chave do `/autorender` e o
  estado da fila.
- **Mídia base:** arraste ou escolha uma foto (vira a foto base, como mandar com `/base`) ou um `.mp4` (vira o
  vídeo base; a descrição do que acontece nele é opcional). Vídeo de até 50 MB.
- **Ações:** Animar (`/animafoto`), Estender (`/estender`), Continuar (`/continuar`), Corte de câmera (`/corte`) e
  Editar foto (`/fotoedit`), com a duração de 3 a 15 s (padrão 6). **Animar, Estender e Editar foto exigem texto**;
  Continuar e Corte aceitam o campo vazio (a IA decide). **Adicionar pessoa** (`/addperson`) pede a foto dela.
- **Fila:** andamento em %, tempo estimado (a média dos pedidos parecidos já feitos) e Cancelar. O pedido que está
  rodando mostra o andamento real, vindo do ComfyUI: `Pedaço 5 de 8 · passo 4/6 · faltam ~6 min` (o que falta é pela
  velocidade do próprio pedido). Sem notícia há mais de 3 min o texto fica âmbar (`Sem notícias da GPU há X min`); há
  mais de 15 min fica vermelho e aparece o **Refazer**, que devolve o pedido à fila. Se o pedido passa do previsto e
  não há progresso real, a barra não trava: `Demorando mais que o previsto · ainda rodando`. O mesmo texto aparece na
  espera do Criar e, no editor, no trecho que está sendo gerado (`gerando #12 · 54%`, com o detalhe na dica).
- **Continuar:** o texto que você escreve é a ação principal do trecho (troca de posição, de ato, movimento de
  câmera). Se a ação não cabe num trecho, a IA divide em até 3 partes, que entram na fila encadeadas (`parte 2/3`); o
  vídeo chega inteiro no fim. "Usar meu texto literal" faz a IA só traduzir o texto, sem reescrever nem dividir (o
  mesmo que começar com `!`). O card da fila tem "Plano e prompts": as partes, o prompt em inglês de cada uma, se passou
  na verificação e quantos quadros do trecho anterior ficaram presos.
- **Resultados:** player, Baixar (salva uma cópia onde você quiser) e Abrir pasta.
- **Linha do tempo:** os trechos do vídeo atual; clicar num trecho pronto faz dele o vídeo base (igual ao `/video`).
- **Story:** o painel já existe (roteiro ou aleatório, duração total, elenco com fotos), mas o botão Iniciar está
  desativado: o `/Story` ainda não existe no servidor.

### Galeria

**PC ou nuvem** — cada pedido roda no ComfyUI deste PC ou na GPU da nuvem (Modal), que é mais rápida e gasta crédito.
- O **padrão** da conta muda no topo do Estúdio (o mesmo que o `/destino` do chat).
- O seletor **Gerar em: PC / Nuvem** aparece no Estúdio, no Criar e na caixinha do espaço vazio do editor. É um valor
  só para os três e começa no padrão.
- A marca ☁ aparece nos pedidos da fila, nos resultados, na cadeia do Criar e nos trechos do editor feitos na nuvem.
- Se a nuvem falhar (por exemplo, o crédito do mês acabou), o pedido aparece na Fila com a mensagem do servidor e o
  botão **Refazer**, que o devolve à fila do ComfyUI deste computador (um Dançar com Animate 2 volta como Dançar
  comum). O **Descartar** ao lado tira o card da Fila só nesta tela (fica guardado no PC; o servidor mostra erros por 24 h).

**Dançar** — no Estúdio, o botão Dançar abre um modal com dois espaços e o Gerar. Fecha no X, no Esc ou clicando
fora (pede confirmação se algo já foi escolhido). A janela se move arrastando o cabeçalho, e o fundo não é desfocado.
- **Versão:** no alto do modal, **Dança V1** (Wan Animate: mantém o fundo da foto, roda no PC ou na nuvem) ou
  **Dança V2** (Wan Animate 2: o cenário vem do texto, só na nuvem). Trocar de versão mantém a foto, o vídeo e o
  trecho. O botão "Dançar (Animate 2)" do Estúdio abre o mesmo modal já na V2.
- **Quem dança (foto):** já vem com a foto base atual, se houver. Dá para trocar por uma imagem da Galeria, um
  importado, um arquivo do PC (botão ou arrastar e soltar) ou uma modelo do catálogo. Escolhida a modelo, aparecem embaixo
  **todas as fotos da galeria dela** no Solo Models (de todos os níveis, com o nível escrito nas que passam do
  normal; os vídeos dela não entram): clicar numa escolhe quem dança, e de início vale a capa. Corpo inteiro, rosto e mãos bem visíveis. A foto escolhida vale **só para aquela dança**: a foto base e o
  vídeo base do Estúdio não mudam. Sem trocar a foto, vale a foto base e a dancinha vira o vídeo base, como no chat.
- **Movimento (vídeo):** os vídeos importados do Instagram e do TikTok aparecem em miniaturas (clicar escolhe); também
  dá para trazer um do PC (botão ou arrastar e soltar) ou colar um link do Instagram ou do TikTok. Os outros importados
  e os vídeos gerados não entram na lista.
  A prévia toca sem som (o botão no canto liga o som) e mostra a duração. O que vem do PC ou do link entra antes nos
  Importados e é escolhido sozinho.
- **Trecho do vídeo:** dois controles, início e fim, escolhem o pedaço que será usado (por exemplo, só os primeiros
  5 s). Se o vídeo passa do limite de 30 s, o modal avisa e o trecho já vem limitado. O Camarim recorta com o FFmpeg
  antes de enviar.
- **PC / Nuvem** dentro do modal, começando no padrão da conta, com o tempo previsto e, na nuvem, o custo estimado
  (segundos de GPU pelo preço do `RENDER.md`, mais a espera antes de a GPU desligar).
- **Gerar** só habilita com os dois espaços prontos. Depois do clique mostra "Enviando…"; quando o servidor aceita,
  o modal fecha e o pedido aparece na Fila (com ☁ se for na nuvem). Se der erro, o modal fica aberto com a mensagem e
  com o que estava escolhido.
- O resultado cai na Galeria (o cartão diz qual foto dançou) e abre no editor como qualquer vídeo.

**Ações do Estúdio** — os botões (Animar, Estender, Continuar, Corte de câmera, Editar foto, Dançar…) vêm do
servidor, lidos dos manifestos dos workflows. Um workflow novo aparece como botão, com o formulário do que ele pede,
sem tela nova. Com um servidor antigo (sem essa lista), ficam os botões fixos.

**Aba Criar** — uma caixa de texto e o ComfyUI do seu PC (pelo Solo Render); não há API de imagem de terceiros.

- **Sem imagem**, o prompt é de geração: escreva (ou cole) o prompt, clique em **Criar imagem** e a imagem aparece na
  galeria quando o PC terminar.
- **Com uma foto sua:** **Anexar foto** (ou arraste, ou cole com Ctrl + V). A foto entra na galeria e abre com a
  caixa de texto dela: escreva o que mudar, ou cole um prompt de roupa, de cosplay ou de cena.
- **Clicar numa imagem** abre a cadeia dela: a geração escolhida fica grande no meio; à direita, uma embaixo da
  outra, ficam todas as gerações que saíram daquela imagem (a inicial foi gerada ou anexada); embaixo, uma caixa de
  texto só, com a escolha **Imagem** ou **Vídeo** (e a duração). O pedido novo vai para o meio enquanto é gerado, com
  o andamento. Clicar em qualquer geração da cadeia a traz para o meio, e a caixa passa a partir dela (se for um
  vídeo, parte da imagem de onde ele veio). Enter envia; Shift + Enter quebra a linha.
- **Animar:** na seleção ao lado da caixa, troque **Modificar** por **Animar**, escolha a duração (3 a 15 s) e
  descreva o movimento. Entram os workflows de vídeo.
- Nada do Criar mexe na **foto base** nem no **vídeo base** do Estúdio, e os resultados não são enviados ao chat.
- O `/imagem <descrição>` da Conversa (ou “Bella, gere uma imagem de…”) entra na mesma fila.
- Um prompt nosso é reconhecido pelo começo (“Vista a pessoa…”, “Recrie a pessoa…”, “Use a imagem da nova
  modelo…”) e convertido como no autorender; qualquer outro texto vai como uma edição simples. Começar com `!`
  manda o texto exatamente como está.
- No servidor: `backend/routers/bella_criar.py` e, no `fila_render.py`, `livre_criar`, `livre_foto` e `livre_fio`.

A aba **Todos os resultados** mostra **todos** os resultados prontos do Solo Render da conta (prompts com o autorender,
edições, cosplay, pessoa adicionada e vídeos), do mais novo para o mais antigo, com filtro de foto/vídeo e de modelo.
Em cada um: ver, Baixar, Abrir pasta, **Usar como base** (foto) ou **Continuar este vídeo** (vídeo).

Tudo o que chega é copiado para `%USERPROFILE%\Pictures\Solo Camarim\AAAA-MM-DD`, porque o servidor apaga os
resultados antigos. Com o app em segundo plano, o Windows avisa quando um resultado fica pronto. A entrega no
Telegram e no WhatsApp continua igual.

### Importar mídia de fora

- **Importar vídeo/foto** (no topo dos Resultados do Estúdio e na barra da Galeria): copia o original (arquivo do
  Higgsfield, do celular etc.) para `%USERPROFILE%\Pictures\Solo Camarim\Importados` e o mostra na Galeria e no topo
  dos Resultados, com o selo IMPORTADO. Dali dá para **Usar como base** (foto, ou vídeo `.mp4` de até 50 MB),
  **Modificar no Criar** (foto) e **Editar** (vídeo `.mp4`). Nada sobe ao servidor até você pedir.
- **Colar link do Instagram ou do TikTok** (o mesmo campo no Estúdio, no Dançar e nos Importados da Galeria; o
  Camarim escolhe o site pelo domínio do link):
  - **Instagram** (`instagram.com`, `instagr.am`) abre o **saveclip.app**;
  - **TikTok** (`tiktok.com`, `www.`, `m.` e os links curtos de compartilhar `vm.tiktok.com` e `vt.tiktok.com`) abre o
    **snaptik.fi** (`https://snaptik.fi/pt`).

  A janela é do Camarim, com perfil separado do aplicativo (DevTools, senhas, preenchimento automático e permissões
  desligados; só https). O link vai para a área de
  transferência e o Camarim preenche o campo do site com ele; você baixa no site como sempre, e o que chegar de foto ou
  vídeo entra sozinho nos Importados, com a mesma conferência de tipo e tamanho dos outros. O que o site abriria em
  outra aba abre na mesma janela, menos o anúncio que o snaptik abre junto com o download no mesmo clique: a janela
  nova espera um instante e é descartada se a própria página já foi para o download. Se um anúncio tomar a janela,
  **Alt + ←** volta ao site, e o campo é preenchido de novo com o link. O snaptik oferece vários
  botões: use **sem marca d'água** (ou HD); o **MP3** é recusado (o rodapé da janela avisa). O que vem do snaptik leva
  `tiktok` no nome, e é assim que o Dançar o reconhece como vídeo de movimento, como faz com o `saveclip` do
  Instagram. O Camarim não lê nem raspa o Instagram nem o TikTok: só abre o site e recebe o arquivo que ele entrega.
  Nada sobe ao servidor na importação.

### Editor de vídeo (linha do tempo livre)

Mora **dentro do visualizador**: ao abrir um vídeo (nos Resultados ou na Galeria), o botão **Editar**, ao lado de
“Continuar este vídeo”, transforma a mesma janela no editor; **Voltar** retorna à visualização. O **vídeo base atual**
do Estúdio também tem o seu botão **Editar**, ao lado do título “Vídeo base”.

- **Projeto local e reabrível:** abrir um vídeo cria um projeto em `%LOCALAPPDATA%\Solo\Bella\editor`, com uma cópia
  do vídeo e quatro linhas: **Vídeo 2**, **Vídeo 1**, **Som 1** e **Som 2**. Cortar não altera arquivos: só a lista
  de trechos do projeto.
- **Linha do tempo livre:** cada trecho fica onde for solto. Pode haver **espaço vazio** entre dois trechos (no vídeo
  final, o espaço vazio do Vídeo 1 sai preto), e o **Vídeo 2 cobre o Vídeo 1** enquanto o trecho dele dura. Na mesma
  linha de vídeo dois trechos não se sobrepõem: solto em cima de outro, o trecho vai para a borda livre mais perto, e
  perto da borda de um vizinho ele gruda nela. As duas linhas de som tocam juntas.
- **Fatiar** (tecla S): divide em dois, no ponto atual, os trechos que passam por ali (Imagem, Som ou os dois), sem
  tirar nada do lugar. Cada pedaço passa a ser movido, aparado ou apagado sozinho.
- **Espaço vazio:** clicar nele o escolhe; **Fechar espaço** faz o que vem depois naquela linha encostar (com “Som”
  marcado, o som acompanha). Apagar um trecho (Delete) deixa o lugar dele vazio.
- **Gerar no espaço vazio:** clicar num espaço vazio abre uma caixinha flutuante em cima dele, com o texto e os
  comandos. O espaço precisa ter de 3 a 15 s. As outras linhas não contam, e o vídeo base do Estúdio não é usado nem
  trocado.
  - **Continuar:** parte do último quadro do trecho de antes; a IA vê o quadro e decide o que acontece (o texto, se
    houver, é só uma ideia). Enter com o campo em branco faz isso.
  - **Estender:** parte do último quadro do trecho de antes e faz o que o texto diz. Enter com texto faz isso.
  - **Animar:** o quadro **+ imagem** carrega uma foto do computador naquele espaço; o Animar faz dela um vídeo que
    segue o texto.
  - **Ligar:** gera o vídeo que vai do último quadro do trecho de antes ao primeiro do de depois (workflow
    `video_quadro_final`).
  - **Corte:** corte de câmera, como o `/corte`. O último quadro do trecho de antes vira a mesma cena vista de outro
    ângulo (a IA escolhe a câmera; o texto é só uma ideia) e o trecho segue dali. São duas etapas na fila: a câmera
    nova e o trecho.
  - **Juntar casal:** aparece quando há dois quadros capturados (ver abaixo). A foto dos dois entra neste espaço, como
    a do **+ imagem**, e o Animar faz dela um vídeo.
  - **Fim da linha:** depois do último trecho há o espaço “+ continuar daqui”, com Continuar, Estender, Corte e Animar
    e a escolha da duração.
  O espaço fica marcado como “gerando” e o trecho entra nele sozinho quando ficar pronto. Como o trecho raramente sai
  com o tamanho exato do espaço, o que vem depois naquela linha (e o som que começa depois) acompanha. O trecho é um
  rascunho: não vai para o chat nem para a Galeria. Se a geração falhar, **Esquecer o pedido** libera o espaço.
- **Capturar quadro e Juntar casal:** o botão **Capturar quadro** guarda o quadro que está na tela (o da agulha). Dá
  para guardar dois, um de cada pessoa, do mesmo vídeo ou de vídeos diferentes do projeto; eles aparecem em “Quadros
  capturados”, com a miniatura de cada um (o × tira um). A tesoura **Recortar personagem** guarda só um pedaço do
  quadro: arraste um retângulo em volta do personagem, em cima do vídeo (Esc cancela). O recorte sai do arquivo do
  vídeo na resolução original, não da tela; assim dá para separar o homem e a mulher do mesmo quadro. Com os dois, escolha um espaço vazio (ou o fim da linha), escreva a ideia do casal (pode
  ficar em branco) e clique em **Juntar casal**: a IA monta o prompt e o workflow `casal` gera uma foto com as duas
  pessoas, que entra naquele espaço pronta para o **Animar**. No Estúdio o mesmo existe como o botão **Juntar casal**
  (a foto base + a foto da outra pessoa), e lá a foto pronta vira a foto base.
- **Trazer vídeo ou música:** copia para dentro do projeto outro .mp4 ou um arquivo de áudio (mp3, wav, m4a, aac,
  ogg, flac), no ponto em que a agulha está. O vídeo entra no Vídeo 1 se ali estiver livre; senão, no Vídeo 2; o som
  dele vem num clipe separado. A música entra numa linha de som livre. Um vídeo de outra proporção ganha faixas
  pretas, sem deformar.
- **Mistura:** um trecho do Vídeo 2 cobre o Vídeo 1; clicando nele, o controle **Mistura** deixa o trecho meio
  transparente (por exemplo 50%), e os dois vídeos aparecem um sobre o outro, na prévia e no vídeo final.
- **Cortar:** pare no ponto, **Marcar início** e **Marcar fim** (teclas I e O), escolha Imagem, Som ou os dois e
  **Cortar**. **Aparar início** e **Aparar fim** removem o que vem antes ou depois do ponto atual. **Desfazer** volta.
- **Com a mão:** cada trecho, da imagem e do som, tem uma alça em cada borda: arrastar encurta ou estica de volta (até
  onde o vídeo original vai e até encostar no vizinho). Arrastar o meio muda o trecho de lugar ou de linha; clicar
  num trecho o escolhe, e ele pode ser apagado. **Ctrl + Z** desfaz.
- **Exemplo (a música continua):** num vídeo de dança com música, puxe a borda direita da imagem até o ponto do
  corte (o som fica inteiro), use Mandar para a base e peça o Continuar com a cena nova. O vídeo base vai com a música
  até o corte; o trecho novo entra depois do corte e recebe os segundos seguintes da música (um trecho de 6 s ganha os
  próximos 6 s dela), e o vídeo base do Estúdio é trocado sozinho pelo vídeo inteiro com a música.
- **Som:** arraste um clipe de som para movê-lo na linha do tempo; clique nele para mudar o volume, silenciar ou apagar.
- **Prévia:** Tocar (Espaço) toca todas as linhas juntas; as setas andam quadro a quadro (com Shift, 1 s).
- **Vídeo enviado como base (pelo Estúdio ou pelo editor):** o Camarim manda junto dois quadros do vídeo. Pelo
  **último**, a continuação descreve a cena de onde o vídeo parou. O **primeiro** é a trava de rosto: os trechos novos
  mantêm **a pessoa do vídeo** mesmo quando ele termina de costas ou com o rosto coberto, e a foto base da modelo
  selecionada não entra nesses trechos. Se o primeiro quadro não mostra o rosto, corte o começo no editor até um
  ponto em que ele apareça.
- **Rascunho e Finalizar projeto:** enquanto o projeto está em andamento, nada dele é entregue. O trecho pedido no
  Estúdio em cima de um vídeo base que saiu do editor é um **rascunho**: entra no projeto, aparece nos Resultados do
  Estúdio com o selo RASCUNHO e não vai para o chat nem para a Galeria. **Finalizar projeto** renderiza o vídeo inteiro
  (imagem e som) e entrega: ele entra na Galeria e vai para o chat. Se ainda houver som sem imagem, o editor avisa e
  pergunta: gerar mais um trecho para usar esse som, ou finalizar deixando a sobra de fora (ela segue guardada no
  projeto). Depois de finalizado, o projeto continua editável e pode ser finalizado de novo.
- **Rascunhos:** o botão Rascunhos (no editor e ao lado de “Vídeo base”, no Estúdio) lista os projetos guardados neste
  computador, cada um separado, com a duração, o som que ainda espera imagem e se já foi finalizado. Abra qualquer
  um, a qualquer hora, ou apague o que não serve mais (os vídeos que já foram para o servidor continuam lá).
- **Um projeto, vários vídeos:** a base que o editor manda e cada continuação que ele encaixa são vídeos do mesmo
  projeto. Clicar em **Editar** em qualquer um deles (no vídeo base do Estúdio, nos Resultados ou na Galeria) abre o
  projeto inteiro: a imagem original e a gerada, o som original e o que dele ainda sobra à espera de imagem.
- **Mandar para a base:** renderiza a imagem editada com o som do projeto, até onde a imagem vai, e envia como vídeo
  base do Estúdio. O som que passa do fim da imagem fica guardado no projeto, intocado. Clipe silenciado não vai.
- **Continuação:** quando o `/continuar` (ou o `/estender`) ficar pronto, o vídeo que volta é o anterior mais o trecho
  novo; o editor encaixa só o trecho novo no fim da imagem, e o som gerado dele vira um clipe separado, que dá para
  apagar, silenciar ou baixar. Se o som do projeto já toca nesse trecho (a música que ficou guardada), é ele que
  continua: o som gerado entra silenciado e o editor manda o vídeo inteiro, com esse som, como o novo vídeo base, para
  a próxima continuação partir dele. Com pedido na fila, essa troca não é feita: use Mandar para a base depois.
- **Exportar:** salva uma cópia, sem entregar: junta a imagem e o som do projeto num `.mp4` na pasta `Importados` (aparece na Galeria). Se a imagem
  não foi cortada, ela é copiada sem recodificar; se foi, é recodificada em H.264 com taxa bem acima da original.
- Usa o **FFmpeg** que vai no pacote (`ffmpegfmpeg.exe`, build LGPL; ver `TERCEIROS.md`). Tudo local, sem GPU e sem
  servidor: o servidor só recebe a base. Por enquanto abre vídeos `.mp4`.

### Vozes

Lista as vozes do VoiceStudio e mostra a que está em uso. **Usar** troca a voz, **Testar** toca uma frase (sem
trocar a voz em uso) e **Apagar** pede confirmação. **Clonar voz nova:** dê o nome e grave pelo microfone
(mínimo 10 s, ideal de 10 a 15 s, para sozinha em 60 s) ou escolha um arquivo de áudio. Use só uma voz que é sua
ou que você tem permissão para clonar. As regras são as do `/clonarvoz`: só a conta administradora, o nome não se
repete e, se a criação falhar, o servidor guarda a amostra por 30 minutos para **Repetir**.

### Por dentro

- A tela não tem a chave. Ela pede pela ponte (`postMessage`) e quem fala com o Solo Bot é o `Estudio.cs`, com a
  chave só no cabeçalho. Fotos, vídeos e áudios sobem em corpo binário; os textos que os acompanham vão em
  cabeçalhos codificados (não aparecem na URL nem nos registros de acesso).
- A mídia é baixada com a chave no cabeçalho e exibida por uma pasta virtual do WebView2
  (`https://midia.camarim.local/`), que só serve `<img>` e `<video>`.
- No servidor: `backend/routers/bella_estudio.py` (rotas `/api/bella/estudio/*` e `/api/bella/vozes/*`), que só
  chama as funções que já existiam em `nucleo/fila_render.py`, `nucleo/voicestudio.py` e no `/clonarvoz`.
- Consulta a cada 4 s com pedido aberto e o Estúdio ou a Galeria à vista; mais devagar em segundo plano.
- Testes: `tests/test_bella_estudio.py`, `tests/test_bella_vozes.py` e, no `--self-test`, `CamarimTestes` e
  `EstudioTestes`.

## Arquivos no Windows

### Word e programas instalados

Na aba **Comandos**, escolha **Microsoft Word — abrir, ditar ou criar texto** e
cadastre uma frase. Os modelos **Word: abrir ou retomar**, **Word: ditado direto**,
**Word: criar conteúdo** e **Word: pedido livre** já preenchem os campos; clique em
**Salvar comando** para habilitar cada um. Exemplos:

- `Abrir Word`: abre ou reutiliza o Word instalado, com um documento disponível.
- `Escreva {pedido}`: diga “Escreva o amor é lindo”. O ditado literal é inserido
  diretamente, sem chamada de interpretação ao Gemini.
- `Faça {pedido}`: diga “Faça uma rima com amor”. Uma chamada ao Gemini interpreta
  e gera o conteúdo antes de inseri-lo. Não precisa cadastrar cada assunto.
- `No Word {pedido}`: permite pedidos mais livres, como “No Word, crie uma carta”.

Um cadastro do tipo Word também habilita abertura e ditados claros por esse aplicativo.
A escrita ocorre no ponto de edição do documento ativo; se houver uma seleção, o texto
novo entra depois dela, sem apagá-la. Sem documento aberto, cria um novo. Documentos
protegidos ou somente para leitura exigem liberar a edição no próprio Word. Esta versão
usa o Microsoft Word para Windows instalado; não automatiza Word na web ou outros editores.
O documento fica aberto, sem salvar ou fechar automaticamente. Confira o documento
antes de repetir uma ação que apresentou erro. O conteúdo existente nunca é enviado à IA.

Para outros aplicativos, escolha **Abrir outro programa instalado** e **Escolher programa**.
São aceitos executáveis `.exe` locais, sem argumentos, atalhos ou scripts. O Camarim tenta
trazer a janela existente para a frente antes de iniciar outra instância. O tipo genérico
apenas abre o aplicativo; escrita automática está disponível no tipo Word.

### Tempo de resposta

**Configurações → Escuta → Ativação rápida** pula a saudação falada e libera o pedido
após a frase de ativação. É opcional e não muda o modo apertar para falar. A mesma seção
mostra os tempos recentes de chamada, transcrição, interpretação, aplicativo, sistemas
e busca de voz na rede, sem armazenar o conteúdo dos pedidos em um log de desempenho.
As confirmações dos comandos de aplicativo usam a voz do Windows para evitar outra
espera por síntese na rede. Ditados por texto e abertura direta dispensam Gemini;
pedidos por voz ainda precisam de transcrição, e criação de conteúdo precisa da IA.

### Frases de ativação

Em **Configurações → Escuta**, edite até três frases e clique em **Salvar frases**.
Os padrões são **Olá Bella**, **Oi Bella** e **E aí Bella**. Mantenha pelo menos uma;
deixe os outros campos vazios se quiser menos opções. A mudança vale na hora e fica
salva neste usuário do Windows. Acentos, caixa e pontuação não mudam a chamada.

Diga a frase completa, faça uma pausa e aguarde a saudação antes do pedido. O Camarim
ignora resultados parciais, palavras extras e falas com baixa confiança. O detector
usa as frases cadastradas junto de uma saída para falas desconhecidas.
O modelo local verifica as palavras ao salvar e avisa se alguma não é reconhecida.
Prefira duas ou mais palavras para reduzir ativações acidentais. Reconhecimento de
voz pode errar em ambientes barulhentos; use **Apertar para falar** para ativação por tecla.

### Apertar para falar

Em **Configurações → Escuta**, marque **Apertar para falar**. Por padrão, segure **F8
por 5 segundos**, até aparecer **Pode falar**. Fale mantendo a tecla pressionada e
solte para enviar. **Trocar tecla** aceita outra tecla e combinações com Ctrl, Alt
ou Shift; o tempo pode variar de 1 a 30 segundos. As preferências ficam salvas.

Nesse modo, o microfone fica fechado durante a espera e as frases não ativam a gravação.
Soltar cedo ou sem falar não envia nada. Funciona em segundo plano; você também pode
pausar pelo botão de escuta. O texto continua disponível. Desmarcar a opção restaura
a chamada por voz e o atalho Ctrl+Alt+B. A gravação tem limite de 29 segundos.

### Comandos e automações

Clique em **Comandos**, no topo da janela, ou na aba **Comandos** das configurações.
Escolha **Tipo de ação**: pasta, site, Google, YouTube ou Maps. Os **Modelos prontos**
preenchem o formulário; ajuste e salve para criar seu comando. Há exemplos de escrita
criativa, pesquisa livre, vídeos, lugares, Gmail, agenda, WhatsApp Web, Downloads e Documentos.

As pesquisas básicas já funcionam sem cadastro:

- “Pesquisar sobre escrita criativa” abre os resultados no Google.
- “Pesquisar no YouTube sobre técnicas de escrita” abre a busca de vídeos.
- “Pesquisar no Maps sobre cafeterias em São Paulo” abre a busca no mapa.

Para **abrir uma pasta**, basta dizer "Abra a pasta Solo Bot" ou informar seu caminho completo.
Não é preciso cadastrar cada diretório. Se quiser um atalho com uma frase personalizada, preencha **Frase do comando** (por exemplo, `Abrir minha pasta de Projetos`) e **Caminho
da pasta** (`C:\JEFFERSON\PROJETOS`), ou use **Escolher pasta**, e clique em **Salvar comando**.
Diga a frase ou escreva na conversa: o Camarim abre o caminho cadastrado diretamente.
“Abra” e “abrir”, letras maiúsculas, acentos e pontuação são equivalentes.
Também pode dizer “Quero que abra a minha pasta de projetos” ou “Gostaria de abrir…”.
Para frases mais livres, o Camarim consulta o Gemini para escolher entre os comandos
cadastrados. A interpretação recebe somente o pedido, as frases e seus identificadores;
os caminhos cadastrados continuam no computador. Só abre automaticamente uma pasta
quando há uma correspondência segura. Na dúvida ou sem interpretação disponível,
mostra as opções para você escolher, sem enviar esse pedido ao Finanças.

Para **abrir um site**, cadastre uma frase e o endereço HTTP/HTTPS. O site abre no
navegador padrão do Windows. Para **pesquisar**, escolha um assunto fixo ou marque
**Usar o assunto que eu disser** e coloque `{assunto}` na frase, como `Pesquisar sobre
{assunto}`. Você pode dizer “Pesquisar sobre escrita criativa” e depois “Pesquisar
sobre criação de personagens”, usando o mesmo comando. **Testar** pergunta o assunto
se ele for variável. A resposta fica pendente por cinco minutos; “cancelar” cancela.
As páginas abrem diretamente com os resultados, usando o assunto codificado no endereço.
Google, YouTube e Maps não precisam de uma nova chave de serviço para essa navegação.
O Maps usa o [formato oficial de URLs](https://developers.google.com/maps/documentation/urls/get-started).

Cada cadastro tem **Testar**, **Editar** e **Remover**. Remover apaga apenas o comando.
As associações, tipos e assuntos fixos ficam cifrados junto das preferências e continuam disponíveis depois de
reiniciar. Frases duplicadas e caminhos inexistentes são recusados. É possível cadastrar
até 50 comandos pessoais, além das três pesquisas básicas. Um comando de pasta permite apenas abrir aquela pasta; buscar e alterar seus
arquivos continuam dependendo do acesso concedido abaixo. A pasta é conferida novamente
a cada abertura. Sites aceitam somente endereços HTTP/HTTPS sem credenciais.
Na interpretação por IA vão só frases, identificadores e tipos; caminhos, endereços
cadastrados e assuntos fixos não são enviados. O Gemini pode devolver um assunto para
uma pesquisa variável; o Windows monta o endereço apenas no motor definido pelo comando.
Comandos de pastas das versões anteriores continuam disponíveis como tipo Pasta.

### Buscar e cuidar dos arquivos

Além da busca automática de pastas, o Camarim busca, lista e abre arquivos, cria pastas e pode mover, renomear ou excluir
itens **depois de você confirmar**. Em **Configurações → Arquivos deste computador**, escolha
as pastas de acesso. Documentos, Downloads e Área de Trabalho são as escolhas iniciais.
**Remover acesso** tira a pasta da lista, sem apagar nada. Adicione suas pastas de projetos
quando quiser trabalhar nelas. Não é necessário executar o Camarim como administrador.

Exemplos por voz ou texto:

- “listar downloads”
- “buscar arquivo relatório em documentos”
- “abrir pasta documentos”
- “abra meus downloads”
- “abra minha pasta de projetos” (adicione a pasta Projetos nas configurações)
- “criar uma pasta chamada Estudos em documentos”
- “mover arquivo relatório.pdf dos downloads para documentos”
- “renomear arquivo relatório.pdf para relatório-final.pdf”
- “excluir arquivo rascunho.txt”
- `/arquivos ajuda` mostra exemplos na conversa.

Se houver vários itens, escolha pelo número ou botão. Mover, renomear e excluir mostram
o caminho exato e o destino; “sim” confirma e “não” ou “cancelar” cancela. A confirmação
vale cinco minutos e só se usa uma vez. Se o arquivo mudar ou o acesso à pasta for removido,
é preciso fazer um novo pedido. Arquivos no destino nunca são substituídos automaticamente.
Excluir usa a Lixeira e pode abrir a confirmação nativa do Windows. A pasta principal de
acesso não pode ser movida, renomeada ou excluída por esses comandos.

Downloads, Documentos e Área de Trabalho e caminhos completos são abertos diretamente.
Para outros nomes, o Camarim consulta um índice local de diretórios do perfil do usuário e
dos discos locais fixos, respeitando as permissões do Windows. Ao pedir para abrir, um único resultado abre diretamente, inclusive com a busca ainda
parcial ou um nome aproximado. Vários resultados mostram caminhos para escolher; as
escolhas expiram em cinco minutos. Pedidos de pesquisa apenas mostram os resultados.
O caminho é conferido novamente ao abrir. Não segue links ou junctions. Para nomes com
"em" ou "para", use aspas. Pastas fora do índice ainda podem ser abertas pelo caminho completo.

A busca automática concede somente descoberta e abertura de pastas. Abrir arquivos,
listar conteúdo, criar, mover, renomear e excluir continuam limitados às pastas escolhidas
nas configurações; o índice nunca altera essa lista. Pastas protegidas ou indisponíveis
podem não ser encontradas. Windows, Lixeira, dados internos de volume e diretórios de
cache/dependências (node_modules, .git, .venv, venv, __pycache__, .cache, .nuget) ficam fora
da varredura automática. Pastas de nuvem marcadas como reparse point também ficam fora
por precaução; as regras anteriores dos arquivos locais do OneDrive continuam valendo.

O índice só começa no primeiro pedido que precisa dele. Usa um único trabalhador em
segundo plano, com prioridade reduzida, pausas entre lotes e no máximo 60 mil diretórios
ou 90 segundos por varredura. Não lê conteúdo de arquivos, não instala serviços, não
cria observadores por pasta e não varre continuamente. Novos pedidos reutilizam o índice
em memória; depois de 15 minutos, uma nova consulta inicia a atualização. Não há gravação
do índice em disco. Fechar o Camarim cancela as próximas etapas da varredura.
O pedido fica ativo enquanto a busca necessária está em andamento. A conversa e a mini janela
mostram uma contagem real das pastas consultadas, sem porcentagem estimada. O botão
**Cancelar busca** interrompe a solicitação sem esperar uma leitura de disco bloqueada.
Os resultados aparecem automaticamente; não é preciso repetir o pedido. Ao encontrar
candidatos, mostra as opções mesmo que o índice geral ainda esteja incompleto. Se atingir
os limites sem resultado, explica que não conseguiu concluir e permite refinar pelo caminho.
A pasta da instalação e seus ancestrais entram primeiro no índice. Variações de transcrição
como "Solobote" podem encontrar "Solo Bot"; se houver um único resultado, ele abre diretamente.

As respostas de pasta usam a voz configurada da ElevenLabs pela rota de voz local, que já
reutiliza os áudios no servidor. Só um código fixo é enviado, sem caminhos. A procura não
consulta IA para interpretar esses pedidos claros. Se a voz configurada falhar, a resposta
permanece na tela e há um aviso; não troca silenciosamente para a voz do Windows.
O contador da busca é visual, sem falas repetidas durante a varredura. Por voz, permanece a
transcrição no servidor. O tempo em Arquivos locais aparece nas medições já existentes.

Nomes e resultados ficam no computador. O pedido ativado por voz é transcrito no servidor
antes de escolher entre arquivos e os sistemas Solo; o servidor não executa operações locais.
Para responder com a voz atual, recebe somente um código de uma frase fixa, cujo áudio é
salvo e reutilizado por voz. Sem conexão para a síntese, o Camarim usa a voz do Windows.
Pedidos locais por texto funcionam sem conexão; pedidos por voz precisam da transcrição.

A busca de arquivos usa nomes (sem ler o conteúdo), nas pastas escolhidas e subpastas, até 10 mil itens
ou cinco segundos. Mostra até dez resultados e avisa se a consulta foi parcial. Informe uma
pasta mais específica para refinar. Abertura aceita documentos, planilhas, imagens e mídia;
não executa programas ou scripts. Caminhos de rede e links de pasta não entram nesta versão.
Arquivos locais do OneDrive são aceitos; sua abertura pode precisar de download pelo Windows.
Para nomes com “para” ou “em”, use aspas por texto, como `abrir arquivo "C:\Minha pasta\Relatório.pdf"`.

## Usar

1. Extraia **todo** o `Camarim-Windows.zip` numa pasta permanente. Abra `Camarim/Camarim.exe`.
2. Na primeira vez, o Camarim mostra três passos. No painel da Conta Solo, seção **Solo Camarim no computador**,
   gere uma chave, cole no campo e clique em **Começar**. Ela já começa a ouvir.
3. Diga **Olá Bella** (ou outra frase cadastrada) e aguarde a saudação falada com seu login. Quando ela terminar, fale o pedido.
   A pausa no fim da frase envia o pedido.
4. Exemplos: “rotinas hoje”, “recebi 92,60 na conta Uber”, “terminei o treino”. Também dá para
   escrever no campo de baixo, inclusive comandos exatos como `/fin saldo`.
5. Quando a resposta trouxer uma lista, as opções aparecem como **botões**: clique, ou chame a
   Bella e diga “dois”. Para uma confirmação, diga “sim”. O modo do sistema fica ativo por até 30 minutos.

### A tela

- **No centro, a modelo**: a foto dela (ou o orbe colorido) com um **anel vivo** que mostra o estado:
  apagado com a escuta pausada, girando devagar esperando o nome, **ciano e reagindo à sua voz**
  enquanto ouve, girando rápido enquanto pensa, pulsando enquanto fala.
- **O selo no alto** (“Esperando chamada”) liga e pausa a escuta. Pausada, o microfone fica livre.
- **A conversa** vem em balões, com o sistema que respondeu (💰 Finances, ⚔️ Rotinas) e, em cinza,
  o que a Bella entendeu (“🧭 Entendi: …”).
- **🎤** (ou **Ctrl + Alt + B**) chama a Bella sem dizer o nome. **■** interrompe a voz.
- **⚙ Configurações** (na navegação lateral): foto da Bella, iniciar com o Windows, mini janela, sensibilidade do
  microfone (com um medidor ao vivo: fale normalmente, a barra deve passar da marca amarela) e a chave.
- Fechar a janela mantém o Camarim perto do relógio. O ícone muda de cor com o estado; o menu dele
  oferece abrir, falar, pausar e sair.

### A foto da Bella

Em **⚙ → Aparência**, clique em **Escolher foto** ou arraste uma imagem (JPG, PNG ou WEBP) para a
área tracejada. Ajuste o recorte arrastando e aproximando, e clique em **Usar esta foto**.
A foto aparece no centro, ao lado de cada resposta e na mini janela. **Recortar** reabre o ajuste
com a imagem original; **Remover** volta ao orbe; **Só orbe** esconde a foto sem apagá-la.
A foto fica **só neste computador** (`%LOCALAPPDATA%\Solo\Bella\foto.jpg`) e nunca vai ao servidor.

### Mini janela

Com a janela fechada, quando você chama a Bella aparece uma pílula pequena acima da barra de
tarefas, com a foto, o que ela ouviu e a resposta. Ela não rouba o foco de quem está digitando e
some sozinha alguns segundos depois. Um clique abre a janela. Dá para desligar nas configurações.

### Requisito: WebView2

A tela é desenhada pelo **Microsoft Edge WebView2**, que já vem no Windows 11 e na maioria dos
Windows 10 atualizados. Se faltar, o Camarim avisa e abre a página oficial de download da Microsoft.

## Áudio e acesso

- As frases cadastradas são reconhecidas localmente pelo Vosk com o modelo português. A grafia fonética no modelo é “bela”; isso não altera o nome do aplicativo.
- O áudio ambiente de espera não é enviado. Só o pedido ativado é enviado como WAV ao Solo Bot para transcrição. A gravação termina após pausa, com limite de 30 segundos. Sem fala, volta à espera sem enviar.
- Durante processamento e resposta falada, o detector ignora o áudio para não ouvir a própria resposta. Não há envio automático de um segundo pedido.
- ElevenLabs gera a resposta na voz configurada no Solo Bot. Se o servidor não enviar áudio, o aplicativo informa a falha na tela, sem substituir pela voz do Windows.
- A chamada tem **20 saudações diferentes**, com o login da Conta Solo (nome cadastrado para contas antigas sem login). As frases são fixas e não usam Gemini. São sorteadas sem repetição até completar o ciclo.
- Na ativação, o Camarim prepara os áudios que faltam em segundo plano. A ElevenLabs cobra a **primeira geração** de cada frase/login/voz/modelo; as reutilizações leem arquivos, sem pedir nova síntese. Chamadas simultâneas à mesma frase compartilham a geração.
- Os MP3 ficam no volume persistente do servidor e em `%LOCALAPPDATA%\Solo\Bella\saudacoes` no computador. O aplicativo consulta a voz atual em cada chamada. Trocar voz, modelo ou login seleciona outro conjunto; voltar a uma voz anterior reaproveita seus arquivos. A troca automática para a conta secundária acompanha a voz que realmente respondeu. Sem conexão, usa o último catálogo conhecido deste acesso; chave recusada bloqueia o cache.
- Durante a saudação, o microfone ignora o áudio. Só depois começa a gravação, inclusive pelo atalho. Pausar durante a saudação mantém o microfone desligado.
- A chave fica cifrada para o usuário atual do Windows usando DPAPI. O aplicativo não guarda a senha Solo nem as chaves de Gemini ou ElevenLabs.
- A chave pode ser revogada ou trocada no painel, independentemente da Siri e dos outros canais. HTTPS é obrigatório, exceto em testes locais.
- Mensagens ficam apenas na janela e não são gravadas em histórico no computador. O áudio de respostas a pedidos é temporário e apagado após reprodução; as saudações são preservadas para reutilização. O servidor mantém seu registro habitual de comandos, sem guardar o conteúdo do pedido, exceto as últimas trocas da conversa pessoal, mantidas só na RAM por até 30 minutos.
- Falha de conexão **não** reenvia o pedido automaticamente. Confira o resultado no sistema antes de repetir uma operação financeira.

O reconhecimento da chamada depende do microfone, pronúncia e ruído. Se não ativar,
use o atalho. Se captar ruído como fala, leve a **Sensibilidade** para “ambiente barulhento”;
se encerrar antes de você falar, para “silencioso”. O medidor ao vivo ajuda a achar o ponto. A versão inicial mantém o modo de cada sistema,
mas ainda não oferece memória geral de conversa, identificação de pessoa pela voz ou
controle geral de aplicativos do Windows. O controle inicial de arquivos está descrito acima.

## Compilar

No PowerShell, dentro desta pasta:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\Compilar.ps1
```

O script usa o compilador que acompanha o .NET Framework, baixa as bibliotecas oficiais
para `.cache`, confere o SHA256 do Vosk e a assinatura digital da Microsoft nas DLLs do WebView2,
copia a tela (`ui/`) e produz `dist/Camarim` (com o `Camarim.exe`) e `dist/Camarim-Windows.zip`. O ícone do
`.exe` é desenhado pelo próprio programa: o script compila, pede o ícone (`Camarim.exe --icone`) e compila de novo com ele.
Não instala Python, pacotes globais ou serviços. Os testes internos carregam o modelo real,
verificam que silêncio não ativa, testam o ciclo de gravação, pausas e bloqueio de duplicação.
Conferem também que a tela e as DLLs do WebView2 estão no pacote e que a foto só aceita imagem de verdade.
Não abrem o microfone e não fazem operações financeiras.
Os testes de arquivos usam uma pasta temporária, abertura simulada e um provedor simulado
de Lixeira. Conferem confirmação, cancelamento, limites de acesso, colisões, expiração e
roteamento de voz; nenhum arquivo pessoal é alterado e nenhuma janela de documento é aberta.

Com o Camarim aberto, use `-PrepararAtualizacao` para gerar o pacote em `dist/atualizacao/Camarim`, sem alterar o aplicativo em uso. Para aplicar, escolha **Sair** pelo ícone perto do relógio, extraia o ZIP na pasta permanente do Camarim e abra novamente. O acesso salvo e a preferência de iniciar com Windows continuam no mesmo usuário.

Para obter o pacote já compilado pelo GitHub, abra a execução de **Solo Camarim para Windows**
em [Actions](https://github.com/Jheffth/SOLO-BOT/actions/workflows/bella-windows.yml) e
baixe o artefato `Camarim-Windows`. Esse download exige acesso ao GitHub.

Fontes: [API Vosk](https://github.com/alphacep/vosk-api),
[modelo português](https://alphacephei.com/vosk/models),
[proteção DPAPI](https://learn.microsoft.com/en-us/dotnet/standard/security/how-to-use-data-protection).
## Respostas sem esperar o áudio

A resposta aparece na conversa assim que a operação termina. O Camarim busca a voz
em seguida, sem repetir a ação. Se o serviço de voz demorar ou falhar, ela avisa na tela, sem voz do Windows; as pesquisas e os resultados dos sistemas continuam disponíveis.

Pedidos como “Abra o Word e escreva uma mensagem sua para mim” geram texto criativo
em primeira pessoa como Bella e o inserem uma vez no Word. “Escreva” seguido de
texto literal continua como ditado; pedidos de mensagem, carta ou poema usam criação.
Respostas de aplicativos também solicitam a voz ElevenLabs por código fixo, com
confirmação genérica “Abri o item” compatível com o servidor atual. O documento
não é enviado à síntese. Saudações, erros e respostas dos sistemas nunca usam
a voz do Windows; sem áudio, a resposta e o aviso permanecem na tela.

## Conversa pessoal opcional

Em Configurações → Conversa, o Modo Safada ativa a IA de texto para mensagens livres e
criação no Word, com flerte, sensualidade e duplo sentido. Por padrão a IA evita descrições
sexuais explícitas. Com `BELLA_CONTEUDO_ADULTO=1` no servidor, o modo passa a permitir conversa
sensual e explícita entre adultos que consentem, como fantasia. Os limites nunca mudam: nada com
menores de 18 anos, sem consentimento, com pessoas reais identificáveis ou que incentive violência
ou crime, e a Bella não pressiona nem alega exclusividade. O modo começa desligado e fica salvo
nas preferências cifradas do Camarim.
A voz continua na ElevenLabs; não há reserva de voz Windows nem troca de provedor
quando a IA falha. Ditado literal e aberturas diretas continuam locais.
Com o modo ativo, use /fin e /rot para os sistemas ou desligue o modo para usar suas
frases livres. Pastas e comandos locais mantêm prioridade. A conversa tem memória curta: o servidor guarda as últimas trocas (padrão 6, por 30 minutos) só na RAM, por conta, e apaga ao reiniciar; `DELETE /api/bella/conversa` esquece na hora. A resposta vai até 900 caracteres (`BELLA_CONVERSA_MAX_CHARS`); `BELLA_MEMORIA_TURNOS=0` desliga a memória. Sem ferramentas e sem acesso a documentos ou sistemas.
A chave GROK_API_KEY fica no servidor. Para ver o saldo pré-pago do Grok em Administração → Saldo do Grok, defina XAI_MANAGEMENT_KEY (chave de gerenciamento, criada em console.x.ai → Settings → Management Keys; não é a chave normal) e XAI_TEAM_ID. GROK_TEXT_MODEL configura o modelo de texto
(padrão grok-4.7). A geração usa a Responses API oficial, com store=false e timeout.
A rota autenticada /api/bella/conversa separa a geração da síntese existente por voz_id.
O backend atualizado precisa estar publicado antes de usar esse modo no Camarim.

## Imagens

As imagens são geradas e modificadas na **Galeria → Criar**, pelo ComfyUI do PC (ver a seção Solo Camarim, no
começo). O painel antigo de imagens e a geração por API de terceiros saíram do aplicativo. As imagens que ele tinha
guardado continuam em `%LocalAppData%/Solo/Bella/imagens`.

## Voz ElevenLabs e VoiceStudio

A escolha é feita no painel do Solo Bot, em Administração > Voz do bot > Motor de voz.
O Camarim recebe o MP3 do motor selecionado. Texto e comandos locais continuam aparecendo
antes da síntese; áudio pronto é reproduzido imediatamente. Somente o limite máximo de
espera pela voz passa a 145 segundos para acomodar a geração local e a reserva.
Interromper voz cancela também a espera pelo áudio, sem repetir o comando e sem tocar
uma resposta atrasada. Pausar ou sair também cancela essa espera. Os prazos da
transcrição, interpretação, conversa, imagens e consulta do catálogo permanecem iguais.

## Avatar animado

Marque Configuracoes > Aparencia > Avatar animado para sincronizar a foto com
a voz. Por padrao fica desmarcado. A primeira geracao pode demorar cerca de um
minuto; falas repetidas reutilizam um cache de ate cinco videos. O texto aparece
antes, com progresso da geracao. Interromper voz cancela a geracao/reproducao.
Falas acima de 30 segundos ou falhas do motor seguem como audio com aviso.

Necessita SadTalker local, modelos 256, FFmpeg e Python com CUDA, instalado
num ambiente sadtalker-env ao lado da pasta do motor. A instalacao de teste
em .cache/sadtalker-test e descoberta automaticamente neste computador;
Selecione instalacao permite apontar outro caminho. A pasta avatar deve ficar
ao lado de Camarim.exe. Modelos e ambiente Python nao sao incluidos no ZIP.
Nao inicia Python ou CUDA quando desmarcado, nem mantem motor residente.
O MP4 toca uma unica trilha; a mini janela mostra uma copia muda.

--avatar-self-test testa padrao desligado, compatibilidade de preferencias,
cache, limites, cancelamento e argumentos. A compilacao normal tambem inclui
esses testes. node tests/test_bella_avatar_ui.cjs valida a ponte da interface.

## Imagem de referência no compositor

O clipe, Ctrl+V no campo de mensagem e arrastar para a janela aceitam JPG, PNG e
WebP de até 25 MiB. A prévia pode ser removida pelo ×. Antes do envio, a imagem
vira JPEG com lado máximo de 1280 px e qualidade 85%. Sem texto, o aplicativo
pede um prompt usando a referência. Com anexo, o pedido vai direto para prompts,
sem executar comandos de arquivos ou aplicativos. O resultado usa a caixa de copiar.

O servidor aceita até 6 MiB e usa o anexo apenas nesse pedido, inclusive em caso
de falha. A referência avulsa não entra no cache de referências da conversa.
Essa garantia exige publicar o backend atualizado. --anexo-self-test valida o
roteamento, serialização acima de 2 MB, descarte e falha de rede sem usar provedores.

## Recorte de tela (Ctrl + Alt + S)

A “Ferramenta de Captura” do Camarim, pensada para virar prompt. Chame por **Ctrl + Alt + S**, pelo
botão ✂️ no campo de mensagem, por **✂️ Recortar tela** em Ferramentas → Imagem de referência, pelo
menu do ícone perto do relógio ou pedindo: “Bella, recorta a tela”, “tira um print”.

- A janela e a mini janela somem, todos os monitores são **congelados** e escurecidos.
- **Arraste** para recortar (a seleção pode atravessar monitores; o tamanho em pixels acompanha o mouse).
  **Clique** numa janela para pegar só ela; na área de trabalho, o clique pega o monitor.
  **Enter** pega o monitor do mouse, **Shift + Enter** todos. **Esc** ou o botão direito cancela.
- O Camarim volta com a prévia: **✨ Criar prompt** (com um pedido opcional, como “só a roupa” ou
  “estilo anime”), **Anexar ao chat**, **Copiar** e **Salvar…** (em tamanho real, PNG ou JPEG) e **Novo recorte**.

**Monitores com escalas diferentes.** O recorte roda numa linha de execução própria em modo “DPI por
monitor” (Windows 10 1703 ou mais novo): cada monitor é lido em pixels reais, sem deslocamento nem
borrão, mesmo com 100%, 125% e 150% lado a lado. O resto do aplicativo não muda de modo.

**Privacidade.** O recorte fica só na memória deste computador. Vai ao Solo Bot apenas quando você toca
em Criar prompt ou envia o anexo no chat, e então segue o mesmo caminho do anexo (JPEG de até 1280 px).
Copiar e Salvar usam a imagem em tamanho real e não passam pelo servidor. Fechar a prévia descarta o recorte.

Limites: conteúdo protegido (vídeos com DRM, alguns apps de banco) aparece preto, como na ferramenta
do Windows. Em monitores HDR as cores podem sair mais claras. Se outro programa já usa Ctrl + Alt + S,
o Camarim avisa e os demais caminhos continuam funcionando.


## Foto da modelo selecionada no Models

O nome abaixo da foto acompanha o cadastro da modelo selecionada no Models. Ao voltar para o Legado, o título passa a ser “Bella Legado”.

Com uma modelo Models selecionada no Solo Bot, a foto de perfil dela aparece no
centro do Camarim.exe, nos avatares da conversa e na mini janela. A atualização ocorre
ao abrir a janela, após mensagens e a cada 15 segundos. Trocar a capa no Models
também atualiza o aplicativo. O enquadramento das fotos do Models prioriza o topo da imagem para manter o rosto visível nos avatares circulares. A opção “Só orbe” continua sendo respeitada.

Troque a foto no perfil da modelo no Solo Models. Modelos sem foto usam o orbe;
elas não herdam a foto de outra personagem. Ao voltar para Bella Legado, o aplicativo
restaura a foto local, preservada neste computador. O avatar animado, se habilitado,
usa a foto da personagem selecionada. Esta integração exige o backend atualizado
e esta nova versão do Camarim.exe; não altera a seleção da conta.

## Prints de corrida do Strava

Anexe ou cole o print no chat e envie. O Camarim identifica o Strava e registra automaticamente a corrida na conta conectada do Rotinas, com as métricas do dia. Você recebe a confirmação com data, distância e tempo. Use `/rot treino DD/MM/AAAA` na legenda para informar outra data ou acrescente caminhada/ciclismo para mudar a modalidade. Corrida é o padrão.

O botão Criar prompt e pedidos como `/prompt roupa azul` continuam no fluxo de prompts. Prints reconhecidos do Strava não são usados como referências nem enviados ao acervo de prompts. Essa integração exige os backends Solo Bot e Solo Rotinas atualizados; a imagem do Rotinas precisa incluir o OCR.
