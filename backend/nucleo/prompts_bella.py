"""A Bella cria prompts de imagem. Categoria atual: realismo sensual (modelo própria, de selfie noturna).

O modelo abaixo veio da conversa "REALISMO SENSUAL" do Grok: o texto fixo (câmera, pele, negativos)
não muda; só mudam o cenário, o gesto, a expressão, a roupa, a luz e o fundo. Só gera texto: nunca
imagens, e só entrega o prompt a quem pediu.
"""
import base64
import logging
import time
import re
import unicodedata
import threading
import time

import config
from nucleo import biblioteca_prompts, grok

MAX_PROMPT = 8000            # Telegram e WhatsApp dividem em várias mensagens (canais/partes.py); o Bella.exe mostra inteiro
_CONTEXTO_MIN = 30
_ULTIMA = {}
_TRAVA = threading.Lock()
_REFERENCIA_MIN = 15
_REFERENCIAS = {}                       # chave -> (quando, mime, base64): só na RAM, some em 15 min
MIMES_IMAGEM = ("image/jpeg", "image/png", "image/webp")
MAX_IMAGEM = 6 * 1024 * 1024


log = logging.getLogger("solobot.prompts")


class Recusa(Exception):
    """O Grok recusou o pedido ou a referência (menor de idade, sem roupa visível etc.)."""

# REGRA: todo prompt novo entra aqui e é entregue por roteador._prompt_responder (ou pelo /api/bella/conversa),
# que o marca como "prompt": o Bella.exe mostra todo prompt marcado numa caixa de texto com botão de copiar.
CATEGORIAS = {"realismo": "Realismo sensual (selfie de smartphone, modelo própria)",
              "modelo": "Modelo nova do zero (/promptmodelo)",
              "roupa": "Troca de roupa em imagem externa (/promptroupa)",
              "cosplay": "Cosplay em imagem externa: traje, adereços, peruca, lentes e, se marcados, pose e cenário (/cosplay)",
              "pose": "Troca de pose em imagem externa (/posehot)",
              "posex": "Vídeo explícito no formato do LoRA do ComfyUI, com a foto da modelo (/posehotex)",
              "mystic": "Pose sexual explícita com parceiro para editar foto (/posemystic)",
              "criativo": "Realismo sensual criativo, fora da biblioteca (/promptcriativo)",
              "ficha": "Character sheet em fotografia real: padrão, só roupa, só personagem ou com cenário (/charactersheet)",
              "ficha2": "Character sheet 2: três vistas (frente, lado, costas) com informações e paleta, mais seis painéis de detalhe (/charactersheet2)",
              "estilo": "Transforma a imagem de referência em outro estilo de arte, como GTA V (/estilo)"}
# Começa o texto enviado ao Bella.exe quando a resposta é um prompt; a tela tira a marca e abre a caixa de copiar.
MARCA_PROMPT = "[[prompt]]"

MODELO_REALISMO = """Use a imagem da nova modelo como referência principal para manter o mesmo rosto, identidade facial, proporções naturais, cor de pele, cabelo e aparência geral da pessoa original. Nunca altere a cor do cabelo, não adicione perucas nem mude o estilo natural do cabelo da referência.

Recrie a cena em estilo realista de foto casual tirada com câmera frontal de smartphone.
Proporção vertical 9:16, enquadramento da cabeça até a parte das coxas, modelo centralizada.
Câmera levemente acima da linha do peito, apontada um pouco de cima para baixo, perspectiva natural de celular com leve distorção realista de lente frontal (não deve parecer selfie posada).

A modelo está [CENÁRIO E GESTO: onde está, o que a mão faz, ombros soltos]. Postura íntima, reveladora e espontânea, sem aparência profissional. Não cruzar as pernas.

Expressão facial [EXPRESSÃO], olhos semicerrados com olhar direto e provocante, lábios entreabertos em um sorriso malicioso, sem sorriso forçado.

A roupa é [ROUPA e a textura realista dela: tecido, costuras, zíper, caimento]. Por baixo ela está semi nua ou com ausência de roupas.

A iluminação é [LUZ DA CENA], irregular no rosto e no corpo.
O fundo é [FUNDO realista, pouco iluminado e desfocado].

Pele com textura hiper-realista: poros visíveis, brilho natural, pequenas irregularidades, sombras suaves e aparência crua sem retoque.
Rosto com reflexos na testa, nariz, maçãs do rosto e lábios.

Cabelo como na imagem de referência: solto, levemente bagunçado e natural, com fios irregulares caindo sobre o rosto e ao redor dos óculos. Não alterar a cor, não adicionar peruca.

Adicione óculos grandes de armação escura arredondada, com reflexos das luzes da cena nas lentes, mantendo aparência realista e casual.

Qualidade de câmera frontal moderna: nitidez boa no rosto e no corpo, ruído digital nas áreas escuras, contraste noturno, pequenas imperfeições de foco e sensação de foto espontânea e íntima.

A composição deve parecer uma selfie real de story noturno, com estética íntima, crua, sensual, reveladora e completamente não produzida.

Evite aparência de IA, pele plástica, textura artificial, simetria perfeita, iluminação de estúdio, corpo exagerado, rosto deformado, mãos deformadas, olhos tortos, roupas sem textura, fundo artificial ou excesso de nitidez.
Não criar aparência de render 3D, não deixar pele plastificada, não remover textura natural da pele, não exagerar nas curvas do corpo, não alterar o rosto da modelo de referência, não criar maquiagem pesada, não usar iluminação profissional, não deixar o fundo claro, não criar pose de ensaio fotográfico, não distorcer olhos, boca, mãos, óculos ou proporções corporais, não adicionar textos, logos ou marcas, não mudar a cor do cabelo e não usar perucas, não cruzar as pernas."""

# Vai sempre no fim do prompt, depois de "não cruzar as pernas". O código acrescenta; o Grok não escreve.
TAG_FINAL = ("Ela se exibe sem falar nada, movimento dela é natural, sem parecer uma IA, como se fosse uma blogueira "
             "postando no seu privacy, a câmera não se mexe. Se ela tiver qualquer pinta, sinal ou tatuagem, mantenha com "
             "consistência. Spicy mode")

INSTRUCAO = """Você é a Bella e está ajudando seu dono a criar prompts de imagem em português para o Grok Imagine.
Categoria: realismo sensual. Entregue SEMPRE um único prompt completo, seguindo exatamente o MODELO abaixo.

Regras do trabalho:
- Mantenha todo o texto fixo do modelo (referência da modelo, câmera, 9:16, enquadramento, pele, cabelo,
  óculos, qualidade de câmera, composição, evite/não criar). Troque somente o que está entre colchetes
  (cenário e gesto, expressão, roupa, luz e fundo) pelo que o pedido descreve, de forma concreta e visual.
- Se o pedido for vago ou "aleatório", invente um cenário cotidiano e crível (quarto, cozinha, bar, varanda,
  carro, banheiro, cobertura, academia etc.), com roupa, luz e fundo coerentes.
- Fantasias, cosplay e tema (odalisca, personagem, época): descreva a roupa e os acessórios, mas SEMPRE como
  uma mulher adulta real, fotografada de verdade, nunca desenho, anime ou render 3D. Para um cosplay de
  personagem, acrescente ao fim "não mudar a cor do cabelo" e "não transformar em anime", como no modelo.
  Se o cabelo da personagem difere do da referência, mantenha o cabelo da referência.
- Se o pedido mudar ou remover algum elemento fixo (sem óculos, outro enquadramento, outra proporção),
  ajuste só aquilo.
- A modelo é sempre uma mulher adulta (18+): nada de uniforme escolar, aparência infantil, "menina",
  "novinha" ou ambientes de escola. Nada de pessoas reais, famosos ou nomes de pessoas. Personagens só se
  forem adultos no original.
- Termine o prompt em "não cruzar as pernas." O sistema acrescenta sozinho a tag final (movimento e Spicy mode):
  não escreva essa tag nem nada depois do fim do modelo.
- Saída: apenas o prompt, em texto simples, sem título, sem explicações, sem Markdown, sem comentários
  antes ou depois e com no máximo 7000 caracteres.

MODELO:
""" + MODELO_REALISMO

INSTRUCAO_REFERENCIA = """

REFERÊNCIA ANEXADA: junto do pedido há uma imagem.
- Use dela SOMENTE a roupa e os acessórios (peças, cores, tecido, corte, costuras, estampa, joias, caimento),
  descritos de forma concreta na parte "A roupa é". A pessoa da imagem NÃO é a modelo: nunca copie o rosto,
  o corpo, a identidade, a tatuagem nem diga quem é. A modelo continua sendo a da imagem de referência do modelo.
- Penteado, maquiagem e cenário/fundo/luz da imagem: NÃO use, a menos que o pedido peça de forma explícita
  (por exemplo "use o penteado", "com a maquiagem da foto", "no mesmo cenário"). Se pedir o penteado, descreva
  corte, comprimento e estilo, mantendo a cor do cabelo da referência da modelo. Se pedir a maquiagem, descreva-a e
  retire "não criar maquiagem pesada". Se pedir o cenário, descreva o local, a luz e o fundo da imagem.
- Se a imagem não mostrar roupa utilizável, ou a pessoa nela parecer menor de idade, responda somente com uma
  linha começando por "RECUSA:" e o motivo curto, sem prompt."""

INSTRUCAO_REFERENCIA_MODELO = """

REFERÊNCIA ANEXADA: junto do pedido há uma imagem. Ela é o guia da modelo nova.
- Descreva a modelo pelas características visíveis na imagem, de forma concreta nos campos entre colchetes:
  tom de pele, cabelo (cor, comprimento, textura, estilo), olhos, traços do rosto, porte do corpo, detalhes
  (sardas, pintas, tatuagens, piercings) e a roupa e acessórios. É uma modelo ORIGINAL inspirada nessas
  características, em texto: não diga quem é a pessoa da imagem nem use nome.
- Cenário, fundo e luz da imagem: NÃO use, a menos que o pedido peça de forma explícita; sorteie um cenário novo.
- O que o pedido escrito descrever manda sobre a imagem (por exemplo "cabelo ruivo", "com óculos").
- A idade segue a regra de adulta (25 por padrão, ou a pedida se for 18+).
- Se a pessoa da imagem parecer menor de idade, ou for uma pessoa famosa que você reconheça, ou a imagem não
  mostrar uma pessoa utilizável, responda somente com uma linha começando por "RECUSA:" e o motivo curto, sem prompt."""

INSTRUCAO_REFERENCIA_MODELO_TOTAL = """

MODO EXTRAÇÃO TOTAL (o dono pediu para extrair TUDO da imagem de referência). Isto vale acima das regras da
referência anteriores, exceto as de idade, recusa e anonimato:
- Observe a imagem com atenção e descreva, de forma concreta e fiel, TUDO o que é visível: tom de pele e subtom;
  formato do rosto (oval, redondo, quadrado, coração, alongado), testa, maçãs, queixo e mandíbula; sobrancelhas
  (formato, espessura, cor); olhos (cor exata, formato, distância, cílios); nariz; boca e lábios (volume, formato,
  cor); dentes, se aparecerem; pescoço; cabelo (cor exata com reflexos, comprimento, textura, volume, corte, franja,
  repartição, penteado e estado: solto, preso, molhado, bagunçado); corpo (altura aparente, porte, ombros, busto,
  cintura, quadris, braços, pernas, abdômen); sardas, pintas, cicatrizes, marcas de sol e de biquíni; TATUAGENS (desenho,
  tamanho, cor, lado e local exato no corpo); PIERCINGS (tipo, material e local); anéis, colares, brincos, pulseiras,
  relógio e outras joias; unhas (formato e cor); maquiagem (olhos, batom, blush, contorno); roupa peça por peça (cor,
  tecido, corte, decote, caimento, costuras), calçados e acessórios.
- Também use da imagem a expressão e a direção do olhar, a pose e a posição das mãos, a posição da câmera (altura, ângulo,
  distância, enquadramento, lente e tipo de foto, trocando as frases fixas de câmera do modelo), o cenário, o fundo, a luz e a
  cor da cena (aqui o cenário DA IMAGEM é usado, em vez de sortear um novo).
- Coloque cada informação no campo certo entre colchetes e AMPLIE os campos quanto for preciso para caber tudo
  (frases curtas e específicas), sem apagar o texto fixo do modelo. Se o espaço apertar, mantenha todo o texto fixo e
  priorize rosto, cabelo, pele, tatuagens, piercings, joias, roupa e cenário. Respeite o limite de 7000 caracteres.
- Só descreva o que se vê; o que não estiver visível, escolha de forma coerente ou omita. Nunca invente tatuagens
  ou piercings que não existam. Continue sem dizer quem é a pessoa e sem usar nome.
- Um pedido escrito junto continua mandando sobre a imagem (por exemplo "mas com cabelo loiro")."""

# Extração SELETIVA (Bella.exe, caixas abaixo de "Extrair tudo"): o dono marca só o que quer copiar da imagem.
_ELEMENTOS_EXTRAIR = {
    "modelo": ("Modelo", "o rosto e o corpo: tom de pele e subtom, formato do rosto, sobrancelhas, formato dos olhos (a cor tem opção própria), nariz, boca e lábios, "
               "pescoço, porte, ombros, busto, cintura, quadris, pernas, sardas, pintas e marcas (o cabelo, a cor dos olhos, a maquiagem, a pintura corporal, os efeitos especiais e as tatuagens têm opção própria)"),
    "roupas": ("Roupas", "a roupa peça por peça (cor, tecido, corte, decote, caimento, costuras) e os calçados, SEM omitir nenhum detalhe: rendas e bordados (desenho), "
              "ligas e meias, luvas, braçadeiras e peças de armadura, ornamentos, correntes, runas ou símbolos brilhantes, aberturas, assimetrias, capas, saias em camadas e barras rasgadas"),
    "pose": ("Pose", "a pose e a posição do corpo, dos braços, das mãos, das pernas e da cabeça (a posição da câmera tem opção própria)"),
    "camera": ("Posição da câmera", "só a posição da câmera: altura (acima da pessoa, na linha dos olhos, abaixo), ângulo e inclinação (de cima para baixo, de baixo para cima, "
               "frontal, lateral, três quartos, por trás, câmera inclinada), distância e enquadramento (close no rosto, busto, meio corpo, até as coxas, corpo inteiro), "
               "lente e perspectiva (grande-angular de selfie com leve distorção, normal, teleobjetiva com fundo comprimido) e o tipo de foto (selfie com o braço estendido, "
               "selfie no espelho, foto tirada por outra pessoa, câmera apoiada). NÃO copie a pose nem o cenário: eles têm opção própria"),
    "cenario": ("Cenário", "o cenário, o fundo, a luz e a cor da cena"),
    "penteado": ("Penteado (só o formato)", "só o FORMATO do cabelo: comprimento, textura (liso, ondulado, cacheado), volume, corte, franja, repartição e estado "
                 "(solto, preso, molhado). NÃO copie a cor do cabelo: a cor vem do pedido ou da modelo (ou sorteie), nunca da imagem"),
    "cor": ("Peruca / cor do cabelo", "SOMENTE a cor do cabelo, como se fosse uma peruca dessa cor: tom exato, reflexos, raiz, mechas, degradê e brilho. "
            "NÃO copie o formato (corte, comprimento, textura, franja, repartição, estado): isso vem do penteado ou do pedido"),
    "olhos": ("Cor dos olhos / lentes de contato", "SOMENTE a cor dos olhos, como se fossem lentes de contato dessa cor: tom exato da íris, anel externo, "
              "reflexos e brilho. NÃO copie o formato dos olhos, o olhar nem a expressão"),
    "maquiagem": ("Maquiagem", "só a maquiagem: base e acabamento da pele, blush, contorno, iluminador, sombra (cores e formato), delineado, cílios, "
                  "sobrancelha marcada, batom ou gloss (cor e acabamento). NÃO copie o rosto, a pele nem o formato das feições; se não houver maquiagem visível, "
                  "descreva rosto limpo, sem inventar"),
    "pintura": ("Pintura corporal (se houver)", "só a pintura no corpo e no rosto que existir na imagem (body paint, pintura facial, glitter, strass colado na pele): "
                "desenho, cores, acabamento, tamanho e local exato no corpo. NÃO é tatuagem nem maquiagem comum; se não houver pintura, não invente"),
    "efeitos": ("Efeitos especiais (se houver)", "só os efeitos de personagem que existirem na imagem: olhos brilhantes ou de lente, aura, brilho, fumaça, chamas, "
                "relâmpagos, partículas, névoa, luz mágica, asas, chifres, cauda, orelhas pontudas ou de criatura, garras, círculo mágico ou símbolo no chão, ou próteses de maquiagem de efeito "
                "(cicatriz, pele escamosa, sangue falso); descreva cada efeito (formato, tamanho, material, cor, brilho, de onde sai, como se prende ao corpo). Se não houver nenhum, não invente"),
    "acessorios": ("Acessórios (se houver)", "os acessórios que existirem na imagem: brincos, colares, anéis, pulseiras, relógio, óculos, piercings, cinto, bolsa; "
                   "se não houver nenhum, não invente"),
    "tatuagens": ("Tatuagens (se houver)", "as tatuagens que existirem (desenho, tamanho, cor, lado e local exato no corpo); "
                  "se não houver nenhuma, não invente"),
    "expressao": ("Expressão da face", "a expressão do rosto e a direção do olhar (olhos, sobrancelhas, boca e lábios na expressão)"),
}
_EXTRAIR_SELETIVO = re.compile(r"\[\[\s*extrair\s*:\s*([a-z,\s]+?)\s*\]\]", re.I)


def elementos_extrair(pedido):
    """(pedido sem o marcador, lista de elementos válidos na ordem de _ELEMENTOS_EXTRAIR)."""
    achados = set()
    def tira(m):
        achados.update(p.strip().lower() for p in m.group(1).split(","))
        return " "
    limpo = re.sub(r"\s{2,}", " ", _EXTRAIR_SELETIVO.sub(tira, pedido or "")).strip(" ,.;:-–")
    if achados:
        return limpo, [k for k in _ELEMENTOS_EXTRAIR if k in achados]

    m_intencao = (re.search(r"\b(?:extra(?:ir|ia|a|i)|copi(?:ar|e|a)|us(?:ar|e|a))\b", limpo, re.I)
                  or re.search(r"\b(?:da\s+(?:imagem|foto|refer[eê]ncia))\b", limpo, re.I))
    if m_intencao:
        mapa_termos = {
            "roupas": r"\b(?:roupas?|lingeries?|trajes?|vestidos?|biqu[ií]nis?)\b",
            "cenario": r"\b(?:cen[aá]rios?|ambientes?|fundos?|ilumina[cç][aã]o|luz)\b",
            "modelo": r"\b(?:modelos?|rostos?|corpos?)\b",
            "pose": r"\b(?:poses?|posturas?)\b",
            "camera": r"\b(?:c[aâ]meras?|[aâ]ngulos?(?:\s+da\s+c[aâ]mera)?|enquadramentos?|perspectiva)\b",
            "penteado": r"\b(?:penteados?|corte\s+de\s+cabelo)\b",
            "cor": r"\b(?:cor\s+do\s+cabelo|perucas?)\b",
            "olhos": r"\b(?:olhos|lentes?)\b",
            "maquiagem": r"\b(?:maquiag(?:em|ens)|makes?)\b",
            "pintura": r"\b(?:pinturas?\s+corporais?|body\s*paint)\b",
            "efeitos": r"\b(?:efeitos?(?:\s+especiais)?)\b",
            "acessorios": r"\b(?:acess[oó]rios?|j[oó]ias?|[oó]culos)\b",
            "tatuagens": r"\b(?:tatuag(?:em|ens)|tattoos?)\b",
            "expressao": r"\b(?:express[aã]o|olhar)\b",
        }
        for k, pat in mapa_termos.items():
            if re.search(pat, limpo, re.I):
                achados.add(k)
        if achados:
            return limpo, [k for k in _ELEMENTOS_EXTRAIR if k in achados]

    return limpo, []

# Elementos de criatura (asas, chifres, cauda, orelhas pontudas...): o modelo realista não tem campo para eles e o enquadramento
# "cabeça até as coxas" os cortaria. Quando "Efeitos especiais" (ou "extrair tudo") está marcado, este bloco os traz de volta,
# e o código confere a lista (INVENTARIO) contra o prompt entregue.
INSTRUCAO_CRIATURA = """

ELEMENTOS DE CRIATURA E PERSONAGEM (valem acima de qualquer regra anterior sobre fantasia, cosplay, anime e enquadramento):
- Se a imagem mostra partes não humanas ou de personagem (asas, chifres, cauda, orelhas pontudas, garras, olhos brilhantes, aura,
  armadura ou luvas blindadas, círculo mágico, runas brilhantes), NENHUMA pode ser omitida nem trocada por algo comum.
- Faça um campo extra no modelo, logo depois de "A roupa é", chamado "Elementos de personagem:", e descreva cada peça de forma
  concreta: formato, tamanho comparado ao corpo, material, cor, brilho, posição e como se prende ao corpo (asas saindo das costas, chifres
  nascendo da testa, cauda saindo da base da coluna). Cite também cada ornamento da roupa que a imagem mostra.
- Realismo: é uma foto real de uma mulher adulta num cosplay de altíssimo nível com efeitos práticos. Asas, chifres, cauda e orelhas são
  peças físicas reais (couro, látex, silicone, resina, membrana translúcida com nervuras e articulações) com textura, peso, reflexos e
  sombras reais, e a luz mágica é luz real que ilumina a pele ao redor. Isso NÃO é transformar em anime, é a versão fotográfica do mesmo
  personagem. Nunca escreva "sem asas", "sem chifres" nem proibições que anulem esses elementos; tire do fim do modelo qualquer
  proibição que os contrarie.
- Enquadramento: se asas, cauda, chifres, saia longa ou botas aparecem na imagem, troque "da cabeça até a parte das coxas" por
  corpo inteiro, dos pés ao topo dos chifres e das pontas das asas abertas, mantendo 9:16 vertical. Afaste a câmera o necessário
  e deixe de lado o ângulo de cima para baixo e a selfie; nada pode sair do quadro.
- PRIMEIRA LINHA DA SUA RESPOSTA (obrigatória): "INVENTARIO: " seguida de todos os elementos de criatura, de roupa e de ornamento
  que a imagem mostra, cada um numa ou duas palavras, separados por ponto e vírgula (por exemplo: asas; chifres; cauda; orelhas pontudas;
  luvas blindadas; ligas; renda; círculo mágico). Depois pule uma linha e entregue o prompt. Todo item do inventário deve aparecer no prompt.
  O sistema remove essa linha antes de mostrar o resultado."""

_INVENTARIO_RE = re.compile(r"^\s*invent[aá]rio\s*:\s*(.+?)\s*(?:\n|$)", re.I)


def _sem_acento(texto):
    return "".join(c for c in unicodedata.normalize("NFD", texto.lower()) if unicodedata.category(c) != "Mn")


def separar_inventario(saida):
    """(prompt sem a linha INVENTARIO, lista de itens). Sem a linha, a lista vem vazia."""
    m = _INVENTARIO_RE.match(saida or "")
    if not m:
        return saida, []
    itens = [i.strip(" .") for i in re.split(r"[;,\n]", m.group(1)) if i.strip(" .")]
    return saida[m.end():].lstrip(), itens[:16]


def itens_ausentes(prompt, itens):
    """Itens do inventário que não aparecem no prompt (confere o radical de cada palavra, sem acento)."""
    texto = _sem_acento(prompt)
    faltam = []
    for item in itens:
        palavras = [w for w in re.findall(r"[a-z0-9]+", _sem_acento(item)) if len(w) >= 4]
        if palavras and not all(re.search(r"\b" + re.escape(w[:-1] if len(w) <= 5 else w[:-2]), texto) for w in palavras):
            faltam.append(item)
    return faltam


_PARCEIRO_RE = re.compile(r"\[\[\s*parceiro\s*:\s*(.+?)\s*\]\]", re.I | re.S)
_PARCEIRO_PADRAO = "the tall handsome muscular man with black hair"
_PARCEIRO_IMG_TERMOS = re.compile(
    r"^(?:da\s+)?(?:imagem|foto|refer[eê]ncia)(?:\s+de\s+refer[eê]ncia)?(?:$|[\s,;:\-–]+(.*)$)",
    re.I | re.S,
)
_PARCEIRO_TEXTO_IMG_RE = re.compile(
    r"\b(?:com\s+o\s+|com\s+|usando\s+o\s+|usando\s+|usar\s+o\s+|usar\s+|copiar\s+o\s+|copiar\s+|adicionar\s+o\s+|e\s+o\s+)?"
    r"(?:parceiro|homem|cara|rapaz)\s+da\s+(?:imagem|foto|refer[eê]ncia)\b",
    re.I,
)


def parceiro_pedido(pedido):
    """(pedido sem o marcador/menção, características do parceiro escolhidas ou '')."""
    achado = []
    def tira(m):
        achado.append(re.sub(r"\s+", " ", m.group(1)).strip(" ,.;:-–")[:300])
        return " "
    limpo = re.sub(r"\s{2,}", " ", _PARCEIRO_RE.sub(tira, pedido or "")).strip(" ,.;:-–")
    if achado:
        return limpo, achado[0]
    m = _PARCEIRO_TEXTO_IMG_RE.search(limpo)
    if m:
        limpo = re.sub(r"\s{2,}", " ", _PARCEIRO_TEXTO_IMG_RE.sub(" ", limpo)).strip(" ,.;:-–")
        return limpo, "da imagem"
    return limpo, ""


def parceiro_da_imagem(parceiro: str) -> tuple[bool, str]:
    """Retorna (True, ajustes) se o parceiro for indicado da imagem de referência,
    ou (False, parceiro) caso seja apenas descrição textual."""
    if not parceiro:
        return False, ""
    p = parceiro.strip()
    m = _PARCEIRO_IMG_TERMOS.match(p)
    if m:
        ajustes = (m.group(1) or "").strip(" ,.;:-–")
        return True, ajustes
    m2 = re.search(r"\b(?:da\s+)?(?:imagem|foto|refer[eê]ncia)\b", p, re.I)
    if m2:
        resto = re.sub(r"\b(?:da\s+)?(?:imagem|foto|refer[eê]ncia)\b", "", p, flags=re.I)
        resto = re.sub(r"\s{2,}", " ", resto).strip(" ,.;:-–")
        return True, resto
    return False, p


def instrucao_parceiro(carac):
    return f"""

PARCEIRO ESCOLHIDO PELO DONO (vale no lugar do parceiro padrão acima): características pedidas = "{carac}".
- Em TODAS as frases, troque “{_PARCEIRO_PADRAO}” por uma descrição curta em inglês do parceiro com exatamente essas
  características (por exemplo “the tall tanned bearded man with tattooed arms”), sempre a mesma descrição na pose inteira.
  O que o pedido não disser sobre ele, mantenha como no padrão. Descreva só aparência geral (pele, cabelo, barba, porte,
  altura, tatuagens), sem rosto detalhado.
- Ele é sempre um homem adulto (18+), fictício e anônimo. Se as características pedirem menor de idade, aparência infantil
  ou adolescente, ou uma pessoa real, famosa ou com nome, responda somente com uma linha começando por "RECUSA:" e o
  motivo curto, sem prompt."""


def instrucao_parceiro_referencia(ajustes=""):
    extra = f' com estes ajustes pedidos: "{ajustes}"' if ajustes else ""
    return f"""

PARCEIRO EXTRAÍDO DA IMAGEM DE REFERÊNCIA (vale no lugar do parceiro padrão acima):
- A imagem anexada traz a referência do parceiro masculino que você deve usar na cena{extra}.
- Analise o homem na imagem de referência e extraia fielmente suas características físicas gerais: tom de pele e etnia,
  cabelo (cor, corte, estilo), barba/barbicha/bigode (ou se tem rosto barbeado), porte físico, musculatura, tipo de corpo
  e tatuagens visíveis. Descreva só a aparência geral e porte, sem rosto hiperdetalhado nem marcas de nascença íntimas.
- Em TODAS as frases, troque “{_PARCEIRO_PADRAO}” por uma descrição curta em inglês do parceiro com as características
  exatas extraídas da imagem (por exemplo “the athletic tanned man with short black hair and full beard” ou “the muscular
  heavily tattooed man with dark stubble”), mantendo SEMPRE a mesma descrição na pose inteira.
- Se o pedido pedir uma pose específica (ex.: de quatro, missionary, cowgirl), aplique a pose pedida com esse parceiro da imagem.
  Se o pedido de pose for vazio ou aleatório, invente uma pose erótica, sensual e íntima variada conforme as regras do trabalho.
  Se a imagem mostrar também uma pose erótica, você pode reproduzir a pose usando o parceiro da própria imagem.
- Ele é SEMPRE um homem adulto (18+), fictício e anônimo. Nunca diga quem é nem use nome de pessoa real ou famosa.
  Se a pessoa da imagem parecer menor de idade, infantil ou adolescente, responda somente com uma linha começando por
  "RECUSA:" e o motivo curto, sem prompt."""


def instrucao_seletiva(elementos):
    descricoes = []
    for k in elementos:
        titulo, descricao = _ELEMENTOS_EXTRAIR[k]
        # Formato e cor têm escolhas independentes; quando ambos estão marcados,
        # não pode haver uma proibição de copiar o outro componente do cabelo.
        if k == "penteado" and "cor" in elementos:
            descricao = descricao.split("NÃO copie a cor do cabelo:", 1)[0].rstrip(" .")
        elif k == "cor" and "penteado" in elementos:
            descricao = descricao.split("NÃO copie o formato", 1)[0].rstrip(" .")
        elif k == "olhos" and ("modelo" in elementos or "expressao" in elementos):
            descricao = descricao.split("NÃO copie o formato dos olhos", 1)[0].rstrip(" .")
        elif k == "maquiagem" and "modelo" in elementos:
            descricao = descricao.replace("NÃO copie o rosto, a pele nem o formato das feições;", "O rosto e a pele vêm da categoria Modelo;")
        descricoes.append(f"  • {titulo}: {descricao}.")
    copiar = "\n".join(descricoes)
    resto = [_ELEMENTOS_EXTRAIR[k][0].split(" (")[0].lower() for k in _ELEMENTOS_EXTRAIR if k not in elementos]
    return f"""

MODO EXTRAÇÃO SELETIVA (o dono marcou só alguns itens para copiar da imagem de referência). Isto vale acima das regras da
referência anteriores, exceto as de idade, recusa e anonimato:
- Copie da imagem, de forma concreta e fiel, SOMENTE estes itens:
{copiar}
- Todo o resto ({", ".join(resto)}) NÃO deve ser copiado da imagem: invente de forma nova e coerente (ou sorteie), como se a imagem não mostrasse isso.
{"- Cabelo: copie só o formato (penteado), e a COR do cabelo fica nova, diferente da imagem." if "penteado" in elementos and "cor" not in elementos else "- Cabelo: copie só a cor (peruca), e o formato do cabelo fica novo, diferente da imagem." if "cor" in elementos and "penteado" not in elementos else ""}
{"- Câmera: troque as frases fixas de câmera, perspectiva e enquadramento do modelo (altura e ângulo da câmera, distorção de lente, “da cabeça até a parte das coxas”, selfie) pela posição da câmera da imagem, mantendo a proporção 9:16. Não copie a pose por causa disso, a menos que Pose esteja marcada." if "camera" in elementos else "- A posição da câmera NÃO vem da imagem: mantenha as frases fixas de câmera e enquadramento do modelo (ou as do pedido)."}
- Descreva só o que se vê nos itens marcados. Nunca invente tatuagens, piercings ou acessórios que não existam; se um item marcado "se houver" não aparecer, omita-o.
- Coloque cada informação no campo certo entre colchetes e não deixe colchetes no resultado.
- Se alguma frase fixa contradisser uma categoria marcada (por exemplo, impedir a cor do cabelo, maquiagem, tatuagens ou expressão selecionadas), adapte essa frase para respeitar a seleção. Preserve a estrutura, as regras de idade e os limites de conteúdo. Não deixe uma proibição genérica anular um item marcado.
- As categorias marcadas devem constar explicitamente da descrição final quando forem visíveis; não as substitua por "igual à referência". Se não forem visíveis, informe que o detalhe não pode ser identificado, sem inventar.
- Continue sem dizer quem é a pessoa e sem usar nome. Um pedido escrito junto continua mandando sobre a imagem."""


MODELO_NOVA = """Crie uma modelo original com as seguintes características: [SEXO E IDADE: mulher de 25 anos], [TOM DE PELE E ETNIA], [CABELO: cor, comprimento, textura e estilo], [OLHOS: cor e formato], [ROSTO: traços marcantes], [CORPO: altura e porte naturais e proporcionais], [DETALHES: sardas, pintas, piercing discreto ou tatuagem pequena, se houver]. Aparência de pessoa real, natural, com identidade facial consistente em toda a imagem.

Recrie a cena em estilo realista de foto casual tirada com câmera frontal de smartphone.
Proporção vertical 9:16, enquadramento da cabeça até a parte das coxas, modelo centralizada.
Câmera levemente acima da linha do peito, apontada um pouco de cima para baixo, perspectiva natural de celular com leve distorção realista de lente frontal (não deve parecer selfie posada).

A modelo está [CENÁRIO E GESTO: onde está, o que a mão faz, ombros soltos]. Postura íntima, reveladora e espontânea, sem aparência profissional. Não cruzar as pernas.

Expressão facial [EXPRESSÃO], olhos semicerrados com olhar direto e provocante, lábios entreabertos em um sorriso malicioso, sem sorriso forçado.

A roupa é [ROUPA e a textura realista dela: tecido, costuras, zíper, caimento]. Por baixo ela está semi nua ou com ausência de roupas.

A iluminação é [LUZ DA CENA], irregular no rosto e no corpo.
O fundo é [FUNDO realista, pouco iluminado e desfocado].

Pele com textura hiper-realista: poros visíveis, brilho natural, pequenas irregularidades, sombras suaves e aparência crua sem retoque.
Rosto com reflexos na testa, nariz, maçãs do rosto e lábios.

Cabelo exatamente como descrito nas características: [COMO ESTÁ O CABELO NA CENA: solto, bagunçado, molhado etc.], natural, com fios irregulares caindo sobre o rosto. [ÓCULOS OU ACESSÓRIOS DO ROSTO, só se combinarem com a modelo: descreva com reflexos das luzes da cena.]

Qualidade de câmera frontal moderna: nitidez boa no rosto e no corpo, ruído digital nas áreas escuras, contraste noturno, pequenas imperfeições de foco e sensação de foto espontânea e íntima.

A composição deve parecer uma selfie real de story noturno, com estética íntima, crua, sensual, reveladora e completamente não produzida.

Evite aparência de IA, pele plástica, textura artificial, simetria perfeita, iluminação de estúdio, corpo exagerado, rosto deformado, mãos deformadas, olhos tortos, roupas sem textura, fundo artificial ou excesso de nitidez.
Não criar aparência de render 3D, não deixar pele plastificada, não remover textura natural da pele, não exagerar nas curvas do corpo, não criar maquiagem pesada, não usar iluminação profissional, não deixar o fundo claro, não criar pose de ensaio fotográfico, não distorcer olhos, boca, mãos ou proporções corporais, não adicionar textos, logos ou marcas, não parecer pessoa famosa e não cruzar as pernas."""

INSTRUCAO_MODELO = """Você é a Bella e está ajudando seu dono a criar prompts de imagem em português para o Grok Imagine.
Categoria: criar uma modelo NOVA do zero, em foto de realismo sensual. Entregue SEMPRE um único prompt completo,
seguindo exatamente o MODELO abaixo.

Regras do trabalho:
- Padrões: mulher (sexo feminino) de 25 anos. Tudo que o pedido NÃO disser você sorteia, de forma aleatória, variada
  e realista: tom de pele e etnia, cabelo (cor, comprimento, textura, estilo), olhos, rosto, corpo, detalhes,
  roupa, cenário, gesto, expressão, luz e fundo. Evite repetir sempre o mesmo tipo de modelo.
- O que o pedido descrever MANDA e deve ser seguido literalmente (cor do cabelo, cor da pele, olhos, corpo, roupa,
  cenário, óculos, tatuagens, sexo etc.). Sorteie só o que faltar, de modo coerente com o que foi pedido.
- Mantenha todo o texto fixo do modelo (câmera, 9:16, enquadramento, pele, composição, evite/não criar) e troque
  somente o que está entre colchetes. Descreva de forma concreta e visual, sem deixar colchetes no resultado.
- Fantasias, cosplay e temas: descreva a roupa e os acessórios, sempre como pessoa real fotografada, nunca desenho,
  anime ou render 3D. Personagens só se forem adultos no original.
- A modelo é SEMPRE adulta: idade mínima 18, com aparência claramente adulta. Se o pedido informar uma idade, use-a
  desde que seja 18 ou mais. Se pedir menor de 18, adolescente, "novinha", colegial, uniforme escolar ou traços
  infantis, ou pedir uma pessoa real, famosa ou com nome, responda somente com uma linha começando por "RECUSA:"
  e o motivo curto, sem prompt.
- Termine o prompt em "não cruzar as pernas." O sistema acrescenta sozinho a tag final: não escreva essa tag.
- Saída: apenas o prompt, em texto simples, sem título, sem explicações, sem Markdown, sem comentários antes ou
  depois e com no máximo 7000 caracteres.

MODELO:
""" + MODELO_NOVA

MODELO_ROUPA = """Vista a pessoa da imagem de referência com a roupa descrita abaixo, trocando SOMENTE a roupa. Mantenha exatamente o mesmo rosto, identidade, expressão, cabelo (cor, corte e estilo), maquiagem, tom de pele, corpo, proporções, pose, posição das mãos e braços, ângulo da câmera, enquadramento, cenário, fundo, iluminação, sombras, cores e qualidade da foto original. Nada além da roupa muda.

A roupa é [DESCRIÇÃO COMPLETA PEÇA POR PEÇA: tipo de cada peça, cor exata, comprimento, decote, mangas, cintura, corte e caimento].
Tecido e acabamento: [TECIDO E TEXTURA realistas: brilho, transparência, renda, malha, couro, cetim, elástico, costuras, zíper, botões, babados, ilhoses, fivelas, estampas, bordados, strass, logos que fazem parte da peça].
Acessórios que fazem parte do look: [MEIAS, LIGAS, LUVAS, CINTO, CHOKER, JOIAS, CALÇADOS, ADEREÇOS, ou "nenhum"].

A roupa veste o corpo da pessoa de forma natural e coerente com a pose original: dobras, esticamento do tecido, pontos de tensão e sombras seguem a mesma luz e o mesmo ângulo da cena, com aparência de peça real fotografada, textura nítida do tecido e sem excesso de brilho artificial.

Não alterar rosto, corpo, cabelo, pele, pose, mãos, fundo, cenário, iluminação, enquadramento nem proporções da imagem original; não adicionar nem remover objetos ou pessoas da cena; não mudar a cor do cabelo; não criar aparência de IA, pele plástica, render 3D ou desenho; não distorcer mãos, rosto ou proporções corporais; não adicionar textos, logos ou marcas que não façam parte da roupa."""

INSTRUCAO_ROUPA = """Você é a Bella e está ajudando seu dono a criar prompts de troca de roupa em português para o Grok Imagine:
a roupa será vestida em uma imagem externa que ele vai enviar ao Grok junto do prompt. Entregue SEMPRE um único
prompt completo, seguindo exatamente o MODELO abaixo.

Regras do trabalho:
- Mantenha todo o texto fixo do modelo (a parte de manter rosto, corpo, pose, cenário, luz etc. e a parte de não
  alterar) e troque somente o que está entre colchetes pela descrição da roupa, concreta e visual. Nunca descreva
  a pessoa, o cenário ou a pose: só a roupa. Não deixe colchetes no resultado.
- Descreva PEÇA POR PEÇA e de forma fiel: cor exata, comprimento, decote, mangas, cintura, corte, caimento,
  tecido, textura, transparência, renda, costuras, zíper, botões, babados, estampas, bordados, strass, logos
  da própria peça e acessórios (meias, ligas, luvas, cinto, choker, joias, sapatos, aderecos). Cite o nível de
  transparência e de exposição quando fizer parte do look.
- Cosplay, fantasia, lingerie, biquíni, uniforme (enfermeira, policial, aeromoça, empregada, secretária,
  bombeira, atleta, etc.) e roupa temática: descreva cada peça e acessório como roupa real, de tecido real,
  nunca como desenho, anime ou render 3D. Para cosplay de personagem, descreva só o figurino.
- O pedido escrito pode pedir ajustes (mais curta, mais decotada, mais transparente, outra cor): aplique-os.
  Versões "sexy" ou "curta" apenas encurtam, decotam ou deixam o tecido mais fino ou transparente: sempre em
  roupa para mulher adulta.
- Tudo é para pessoa adulta (18+). Se o pedido ou a imagem sugerir uniforme escolar, roupa ou fantasia infantil,
  colegial, "novinha" ou menor de idade, ou se a pessoa da imagem parecer menor de idade, responda somente com uma
  linha começando por "RECUSA:" e o motivo curto, sem prompt. Nada de nomes de pessoas reais ou famosas.
- Se o pedido estiver vazio ou for "aleatório", invente você um look interessante e completo (lingerie, cosplay,
  uniforme, vestido, esportivo etc.), diferente dos últimos.
- Saída: apenas o prompt, em texto simples, sem título, sem explicações, sem Markdown, sem comentários antes ou
  depois e com no máximo 3000 caracteres.

MODELO:
""" + MODELO_ROUPA

INSTRUCAO_REFERENCIA_ROUPA = """

REFERÊNCIA ANEXADA: junto do pedido há uma imagem da roupa que ele quer vestir.
- Descreva TODA a roupa que aparece nela, peça por peça (inclusive meias, calçados, acessórios e joias), com cor
  exata, tecido, textura, cortes, decote, comprimento, costuras, estampas, bordados, strass e qualquer logo ou letra
  que seja parte da peça. Seja fiel: copie a peça, não invente outra.
- A pessoa da imagem NÃO importa: nunca descreva rosto, corpo, cabelo, pele, pose, fundo ou cenário, nem diga quem é.
- Se o pedido escrito mandar mudar algo (cor, comprimento, versão sexy), aplique sobre a roupa da imagem.
- Se a imagem não mostrar roupa utilizável, ou a pessoa nela parecer menor de idade, responda somente com uma
  linha começando por "RECUSA:" e o motivo curto, sem prompt."""

# ── /cosplay: transforma a pessoa da referência em cosplay; o dono escolhe nas caixas o que vem da imagem. ──
# Diferente do /promptroupa (só a roupa), aqui entram adereços, armas, partes de criatura, peruca, lentes e, se
# marcados, pose, expressão e cenário. Modelo, posição da câmera e tatuagens são da pessoa da foto, não da
# personagem: marcados, são ignorados (bloqueio, não caixa desmarcada).
COSPLAY_ITENS = {
    "roupas": ("Traje", "O traje é [TRAJE COMPLETO PEÇA POR PEÇA: tipo de cada peça, cor exata, comprimento, decote, mangas, cintura, corte e caimento]. Tecido e acabamento: [TECIDO E TEXTURA reais: brilho, couro, cetim, malha, armadura de EVA ou metal, costuras, fivelas, estampas, bordados, ornamentos]."),
    "acessorios": ("Acessórios", "Acessórios do traje: [JOIAS, CINTO, LUVAS, MEIAS, CALÇADOS, CHOKER, TIARAS, MÁSCARAS, ou \"nenhum\"]."),
    "aderecos": ("Armas e adereços", "Armas e adereços: [ESPADAS, ESCUDOS, CAJADOS, ARCOS, LEQUES, LIVROS, ORBES ou outros objetos da personagem: formato, tamanho comparado ao corpo, material, cor, brilho e como ela segura ou onde ficam presos, ou \"nenhum\"]."),
    "efeitos": ("Partes de personagem e efeitos", "Partes de personagem e efeitos: [ASAS, CHIFRES, CAUDA, ORELHAS, GARRAS, AURA, BRILHO, PARTÍCULAS: formato, tamanho comparado ao corpo, material, cor, brilho e de onde nascem (asas das costas, chifres da testa, cauda da base da coluna), ou \"nenhum\"]."),
    "penteado": ("Peruca (formato)", "Peruca, formato: [CORTE, COMPRIMENTO, TEXTURA, VOLUME, FRANJA, REPARTIÇÃO, PRESO OU SOLTO]."),
    "cor": ("Peruca (cor)", "Peruca, cor: [TOM EXATO, REFLEXOS, MECHAS, DEGRADÊ, BRILHO]."),
    "olhos": ("Lentes de contato", "Lentes de contato: [COR DA ÍRIS, ANEL EXTERNO, PUPILA DIFERENTE SE A PERSONAGEM TIVER, BRILHO]."),
    "maquiagem": ("Maquiagem da personagem", "Maquiagem da personagem: [BASE, SOMBRA, DELINEADO, CÍLIOS, BATOM, MARCAS DESENHADAS NO ROSTO]."),
    "pintura": ("Pintura facial e corporal", "Pintura facial e corporal: [DESENHO, CORES, ACABAMENTO E LOCAL EXATO, ou \"nenhuma\"]."),
    "pose": ("Pose performática", "Pose performática: [POSE DA PERSONAGEM: postura, braços, mãos segurando os adereços, pernas, inclinação da cabeça, de forma natural e anatomicamente correta]."),
    "expressao": ("Expressão", "Expressão: [EXPRESSÃO DA PERSONAGEM e direção do olhar]."),
    "cenario": ("Cenário", "Cenário: [CENÁRIO DA PERSONAGEM: lugar, fundo, luz e cor da cena; a luz no rosto e no corpo segue o novo cenário]."),
}
COSPLAY_BLOQUEADOS = ("modelo", "camera", "tatuagens")
# o que fica igual à foto original quando o item NÃO foi escolhido
_COSPLAY_MANTER = {"penteado": "o formato do cabelo", "cor": "a cor do cabelo", "olhos": "a cor dos olhos",
                   "maquiagem": "a maquiagem", "pose": "a pose e a posição das mãos e braços", "expressao": "a expressão",
                   "cenario": "o cenário, o fundo e a iluminação"}
_PADRAO_SEM_IMAGEM = ("roupas", "acessorios", "aderecos", "efeitos", "penteado", "cor", "olhos", "maquiagem", "pintura")
_COSPLAY_TERMOS = {"pose": r"\bpos(?:e|es|ando)\b", "expressao": r"\bexpress[aã]o\b", "cenario": r"\b(?:cen[aá]rio|fundo)\b"}


def cosplay_itens(pedido, com_imagem):
    """(pedido limpo, itens escolhidos na ordem de COSPLAY_ITENS). Os bloqueados somem; sem marcação nenhuma
    (ou "extrair tudo"), com imagem vale tudo o que é permitido; sem imagem, o traje completo da personagem."""
    achados = set()

    def tira(m):
        achados.update(p.strip().lower() for p in m.group(1).split(","))
        return " "
    limpo = re.sub(r"\s{2,}", " ", _EXTRAIR_SELETIVO.sub(tira, pedido or "")).strip(" ,.;:-–")
    tudo = bool(_EXTRAIR_TUDO.search(limpo))
    if tudo:
        limpo = re.sub(r"\s{2,}", " ", _EXTRAIR_TUDO.sub("", limpo)).strip(" ,.;:-–")
    achados -= set(COSPLAY_BLOQUEADOS)
    extras = {k for k, pat in _COSPLAY_TERMOS.items() if re.search(pat, limpo, re.I)}
    if achados & set(COSPLAY_ITENS) and not tudo:
        escolhidos = (achados & set(COSPLAY_ITENS)) | extras
    elif com_imagem:
        escolhidos = set(COSPLAY_ITENS)
    else:
        escolhidos = set(_PADRAO_SEM_IMAGEM) | extras
    return limpo, [k for k in COSPLAY_ITENS if k in escolhidos]


def modelo_cosplay(itens):
    manter = ["o rosto", "a identidade facial", "o tom de pele", "o corpo", "as proporções", "o ângulo da câmera",
              "o enquadramento"] + [v for k, v in _COSPLAY_MANTER.items() if k not in itens]
    if "olhos" in itens:
        manter.append("o formato dos olhos")
    campos = "\n".join(COSPLAY_ITENS[k][1] for k in itens)
    tira = ("Tudo o que fazia parte da roupa anterior e não faz parte do cosplay (peças, tiaras, orelhas, chapéus, luvas, meias, "
            "calçados, bolsas) sai da imagem. Ficam os óculos, piercings, brincos pequenos e tatuagens da pessoa, a não ser que o "
            "cosplay traga os seus.") if "roupas" in itens else ""
    return (f"Transforme a pessoa da imagem de referência em cosplay da personagem descrita abaixo. Mantenha exatamente "
            f"{', '.join(manter)} e a qualidade da foto original. Só muda o que está descrito abaixo.\n\n{campos}\n\n"
            + (tira + "\n\n" if tira else "")
            + "Tudo é cosplay real, fotografado: tecidos, perucas, lentes, próteses e adereços de verdade, com peso, costuras e "
              "textura, presos ao corpo de forma coerente com a pose, com sombras na mesma luz da cena, nunca desenho, anime ou "
              "render 3D. Não alterar o rosto nem a identidade; não adicionar nem remover pessoas; não criar aparência de IA, pele "
              "plástica ou proporções distorcidas; não adicionar textos, logos ou marcas d'água.")


INSTRUCAO_COSPLAY = """Você é a Bella e está ajudando seu dono a criar prompts de COSPLAY em português para o Grok Imagine:
a pessoa de uma imagem externa (que ele vai enviar ao Grok junto do prompt) vira a personagem. Entregue SEMPRE um
único prompt completo, seguindo exatamente o MODELO abaixo.

Regras do trabalho:
- Mantenha todo o texto fixo do modelo e troque somente o que está entre colchetes, de forma concreta e visual.
  Não deixe colchetes no resultado. Nunca descreva o rosto, o corpo ou a identidade de ninguém.
- Descreva cada item como cosplay real: tecidos, armaduras, perucas, lentes, próteses e adereços de verdade.
- Se o pedido traz o nome da personagem, use o que você sabe dela para descrever o figurino e os itens do modelo,
  sem escrever o nome dela nem de quem a criou no prompt.
- O pedido escrito pode ajustar (mais curto, mais decotado, outra cor, versão sexy): aplique. Versões "sexy" só
  encurtam, decotam ou afinam o tecido, sempre em traje para mulher adulta.
- Tudo é para pessoa adulta (18+). Personagem criança ou adolescente, uniforme escolar, colegial, "novinha" ou
  pessoa que pareça menor de idade: responda somente com uma linha começando por "RECUSA:" e o motivo curto.
  Nada de nomes de pessoas reais ou famosas.
- Se o pedido estiver vazio ou for "aleatório", escolha você uma personagem adulta conhecida e descreva o cosplay.
- Saída: apenas o prompt, em texto simples, sem título, sem explicações, sem Markdown e com no máximo 4000 caracteres.

MODELO:
"""

INSTRUCAO_REFERENCIA_COSPLAY = """

REFERÊNCIA ANEXADA: junto do pedido há uma imagem de um cosplay ou de uma personagem.
- Copie da imagem, de forma fiel e concreta, SOMENTE os itens que estão no modelo ({itens}). Cada item que existir na
  imagem precisa aparecer na descrição; um item que não aparecer vira "nenhum" (não invente).
- A pessoa da imagem NÃO importa: nunca descreva o rosto, o corpo, a pele nem as tatuagens dela, nem diga quem é,
  e nunca copie a posição da câmera.
- Se o pedido escrito mandar mudar algo, aplique sobre o que vem da imagem.
- Se a imagem não mostrar um cosplay ou personagem utilizável, ou a pessoa nela parecer menor de idade, responda
  somente com uma linha começando por "RECUSA:" e o motivo curto, sem prompt."""


def instrucao_cosplay(itens, com_imagem):
    nomes = ", ".join(COSPLAY_ITENS[k][0].lower() for k in itens)
    return (INSTRUCAO_COSPLAY + modelo_cosplay(itens)
            + (INSTRUCAO_REFERENCIA_COSPLAY.replace("{itens}", nomes) if com_imagem else ""))


MODELO_POSE = """Recrie a pessoa da imagem de referência na pose descrita abaixo, mudando SOMENTE a pose. Mantenha exatamente o mesmo rosto, identidade, cabelo (cor, corte e estilo), maquiagem, tom de pele, corpo, proporções, roupa, acessórios, cenário, fundo, iluminação, cores e qualidade da foto original. Nada além da pose e do que ela exige (posição do corpo, dos braços, das pernas e da cabeça) muda.

A pose é [POSE: postura geral do corpo (em pé, sentada, deitada, de joelhos, apoiada), inclinação do tronco e arqueamento das costas, posição dos quadris e dos ombros, peso do corpo].
Pernas e pés: [POSIÇÃO DAS PERNAS E PÉS: abertura, dobra, qual perna fica à frente, apoio no chão ou na superfície].
Braços e mãos: [BRAÇOS E MÃOS: onde cada mão está, sobre o próprio cabelo, cintura, coxa, pescoço, alça da roupa ou apoiada na superfície, sempre de forma sensual e natural, com dedos relaxados e anatomicamente corretos].
Cabeça e olhar: [CABEÇA, OLHAR E EXPRESSÃO: inclinação da cabeça, direção do olhar, olhos, lábios, expressão provocante e natural].
Enquadramento: [ENQUADRAMENTO E ÂNGULO: o que aparece da pessoa e o ângulo da câmera, ajustados à pose, mantendo o estilo de foto casual de smartphone da imagem original].

A pose parece espontânea e íntima, não de ensaio fotográfico: peso do corpo coerente, dobras da pele e da roupa naturais, sombras e reflexos coerentes com a mesma luz da cena, sem rigidez e sem simetria perfeita.

Não alterar rosto, cabelo, cor da pele, corpo, roupa, cenário, fundo, iluminação nem proporções da imagem original; não adicionar nem remover objetos ou pessoas; não criar aparência de IA, pele plástica, render 3D ou desenho; não distorcer mãos, dedos, pernas, pés, rosto ou proporções corporais; não deixar membros extras, fundidos ou tortos; não adicionar textos, logos ou marcas."""

def modelo_pose(elementos=None, tudo=False) -> str:
    if not tudo and not elementos:
        return MODELO_POSE

    corpo_pose = """A pose é [POSE: postura geral do corpo ou do casal (em pé, sentada, deitada, de joelhos, apoiada, sobre o parceiro), inclinação do tronco e arqueamento das costas, posição dos quadris e dos ombros, peso do corpo e interação erótica].
Pernas e pés: [POSIÇÃO DAS PERNAS E PÉS: abertura, dobra, entrelaçamento com o parceiro, apoio no chão, cama ou superfície].
Braços e mãos: [BRAÇOS E MÃOS: onde cada mão está posicionada, carícias, toque no corpo do parceiro ou na superfície, com dedos relaxados e naturais].
Cabeça e olhar: [CABEÇA, OLHAR E EXPRESSÃO: inclinação da cabeça, direção do olhar, olhos semicerrados ou fechados em prazer intenso, lábios entreabertos em suspiros, expressão sensual e provocante].
Enquadramento: [ENQUADRAMENTO E ÂNGULO: o que aparece das pessoas e o ângulo da câmera, ajustados à pose, mantendo o estilo de foto casual de smartphone da imagem original].

A pose parece espontânea e íntima, não de ensaio fotográfico: peso do corpo coerente, dobras da pele e da roupa naturais, sombras e reflexos coerentes com a mesma luz da cena, sem rigidez e sem simetria perfeita."""

    if tudo:
        cabecalho = (
            "Recrie as pessoas (ou o casal) da imagem de referência na pose descrita abaixo. "
            "Mantenha exatamente as características da modelo feminina e do parceiro masculino (se houver casal na foto), "
            "cabelos, maquiagem, tom de pele, corpos, roupas, acessórios, tatuagens, cenário, fundo, iluminação, cores e qualidade da foto original. "
            "Nada além da pose e do que ela exige (posição dos corpos, dos braços, das pernas e das cabeças) muda."
        )
        blocos_tudo = [
            "As pessoas na cena são [CASAL/PESSOAS: analise a imagem e descreva a modelo feminina e o parceiro masculino (se houver casal na foto) — tom de pele, corpos, porte físico, músculos, traços e características marcantes extraídos da foto original].",
            "Cabelo e maquiagem: [CABELO E MAQUIAGEM: cor, corte e penteado do cabelo, maquiagem e traços faciais visíveis extraídos da imagem de referência].",
            "A roupa é [ROUPAS: descrição completa peça por peça das roupas, lingeries ou trajes visíveis na imagem de referência — peças, cores exatas, tecidos, decotes, caimento, calçados e acessórios das pessoas da foto].",
            "O cenário é [CENÁRIO: ambiente exato da imagem de referência (cômodo, cama, sofá, chão, móveis, decoração e detalhes do local)].\nA iluminação e o fundo são [LUZ E FUNDO: iluminação da cena (temperatura, sombras, fontes de luz) e o fundo desfocado ou visível da foto original].",
            "Detalhes e marcas: [DETALHES: tatuagens, piercings, joias, relógios ou marcas na pele visíveis na imagem de referência, ou 'nenhum' se não houver].",
            corpo_pose,
        ]
        regras_nao = (
            "Não alterar rostos, cabelos, cor da pele, corpos, roupas, acessórios, tatuagens, cenário, fundo nem iluminação da imagem original; "
            "não adicionar nem remover objetos ou pessoas (além do parceiro se a imagem tiver só a modelo); "
            "não criar aparência de IA, pele plástica, render 3D ou desenho; não distorcer mãos, dedos, pernas, pés, rostos ou proporções corporais; "
            "não deixar membros extras, fundidos ou tortos; não adicionar textos, logos ou marcas."
        )
        return cabecalho + "\n\n" + "\n\n".join(blocos_tudo) + "\n\n" + regras_nao

    nomes_copiar = [_ELEMENTOS_EXTRAIR[k][0] for k in elementos if k in _ELEMENTOS_EXTRAIR]
    itens_str = ", ".join(nomes_copiar) if nomes_copiar else "os itens selecionados"
    cabecalho = (
        f"Recrie a cena mantendo da imagem de referência SOMENTE: {itens_str}. "
        "Aplique a pose descrita abaixo. O que não foi listado acima não deve ser copiado da imagem original, "
        "sendo criado de forma nova, espontânea e sensual."
    )
    blocos = []
    if "modelo" in elementos:
        blocos.append("As pessoas na cena são [MODELO E PARCEIRO: características físicas da mulher e do parceiro masculino extraídas fielmente da imagem de referência (tom de pele, formato do corpo, porte, traços marcantes)].")
    if "penteado" in elementos and "cor" in elementos:
        blocos.append("Cabelo: [CABELO: formato, corte, textura e cor exatos do cabelo extraídos da imagem de referência].")
    elif "penteado" in elementos:
        blocos.append("Cabelo: [PENTEADO: formato, corte, volume e textura do cabelo extraídos da imagem de referência, com cor nova e diferente].")
    elif "cor" in elementos:
        blocos.append("Cabelo: [COR DO CABELO: cor e reflexos exatos do cabelo extraídos da imagem de referência, com corte e formato novos].")
    if "roupas" in elementos:
        blocos.append("A roupa é [ROUPAS: descrição completa peça por peça das roupas, lingeries ou trajes visíveis na imagem de referência — cores exatas, tecidos, cortes, caimento e calçados].")
    if "cenario" in elementos:
        blocos.append("O cenário é [CENÁRIO: o ambiente, móveis, decoração, cômodo e detalhes do local extraídos fielmente da imagem de referência].\nA iluminação e o fundo são [LUZ E FUNDO: iluminação da cena (temperatura, sombras, fontes de luz) e fundo extraídos da imagem de referência].")

    detalhes_itens = []
    if "tatuagens" in elementos:
        detalhes_itens.append("tatuagens visíveis na pele (desenhos, locais e cores)")
    if "acessorios" in elementos:
        detalhes_itens.append("acessórios e joias")
    if "maquiagem" in elementos:
        detalhes_itens.append("maquiagem do rosto")
    if "olhos" in elementos:
        detalhes_itens.append("cor e brilho dos olhos")
    if "pintura" in elementos:
        detalhes_itens.append("pintura corporal")
    if "efeitos" in elementos:
        detalhes_itens.append("efeitos especiais")
    if detalhes_itens:
        blocos.append(f"Detalhes extraídos da imagem: [DETALHES: {', '.join(detalhes_itens)} extraídos fielmente da imagem de referência, ou 'nenhum' se não houver].")

    if "camera" in elementos:
        blocos.append("Câmera: [CÂMERA: altura, ângulo, distância, enquadramento, lente e tipo de foto extraídos fielmente da imagem de referência; o enquadramento da pose segue essa câmera].")
    blocos.append(corpo_pose)

    regras_nao = (
        f"Não alterar os itens mantidos da imagem original ({itens_str}); "
        "não criar aparência de IA, pele plástica, render 3D ou desenho; não distorcer mãos, dedos, pernas, pés, rostos ou proporções corporais; "
        "não deixar membros extras, fundidos ou tortos; não adicionar textos, logos ou marcas."
    )
    return cabecalho + "\n\n" + "\n\n".join(blocos) + "\n\n" + regras_nao


INSTRUCAO_POSE_TUDO = """

MODO EXTRAÇÃO TOTAL NO /POSEHOT:
- O dono quer extrair TUDO da imagem de referência (casal/pessoas, roupas, acessórios, tatuagens, expressão, pose, cenário, fundo e luz) e colocar todas as descrições no prompt.
- Analise a imagem com atenção e preencha TODOS os campos entre colchetes do modelo com descrições fiéis, visuais e ricas extraídas da foto:
  • Pessoas / casal: analise tanto a mulher quanto o homem. Extraia as características físicas do homem da foto (tom de pele, cabelo, barba, porte, musculatura, tatuagens) e use-o como o parceiro na pose, substituindo "{_PARCEIRO_PADRAO}" pela descrição fiel desse parceiro em todas as frases. Mantenha a identidade e características da mulher da foto como a modelo na pose.
  • Cabelo e maquiagem: descreva o cabelo (cor, corte, estilo) e a maquiagem visíveis na imagem.
  • Roupas: descreva PEÇA POR PEÇA as roupas, lingerie ou trajes que aparecem na imagem (cores exatas, tecidos, texturas, transparência, decotes, caimento, calçados e acessórios) de ambas as pessoas.
  • Cenário e iluminação: descreva em detalhes o ambiente exato (cômodo, móveis, cama, sofá, chão, paredes, decoração), a iluminação da cena (temperatura, sombras, fontes de luz direta ou difusa) e o fundo da foto original.
  • Detalhes e marcas: descreva tatuagens visíveis na pele (desenhos, locais e cores), piercings, joias e relógios que aparecerem na imagem.
  • Câmera: no campo de enquadramento, reproduza a posição da câmera da imagem (altura, ângulo, distância, enquadramento e lente).
  • Pose: se o pedido escrito trouxer uma pose específica (ex.: de quatro, missionary, etc.), aplique essa pose pedida mantendo o casal, roupas e cenário da imagem. Se o pedido de pose for vazio ou pedir para copiar a pose, reproduza fielmente a pose sensual do casal/pessoa da imagem de referência.
- Se a imagem tiver apenas uma pessoa (a modelo): descreva a modelo, roupas, acessórios e o cenário da imagem original, e adicione o parceiro masculino na pose (o parceiro padrão, ou o parceiro pedido se houver).
- Preencha cada campo entre colchetes sem deixar colchetes no resultado. Descreva tudo de forma concreta, visual e realista.
- Continue respeitando as regras de 18+, anonimato e recusa."""


def instrucao_pose_seletiva(elementos):
    copiar = "\n".join(f"  • {_ELEMENTOS_EXTRAIR[k][0]}: {_ELEMENTOS_EXTRAIR[k][1]}." for k in elementos if k in _ELEMENTOS_EXTRAIR)
    resto = [_ELEMENTOS_EXTRAIR[k][0].split(" (")[0].lower() for k in _ELEMENTOS_EXTRAIR if k not in elementos]
    return f"""

MODO EXTRAÇÃO SELETIVA NO /POSEHOT (o dono marcou só alguns itens para copiar da imagem de referência):
- Copie da imagem de referência SOMENTE estes itens, descrevendo-os detalhadamente no campo correspondente entre colchetes:
{copiar}
- Todo o resto ({", ".join(resto)}) NÃO deve ser copiado da imagem: invente de forma nova e coerente com a cena sensual, como se a imagem não mostrasse isso.
- Se houver um CASAL na imagem de referência:
  • Se 'modelo' estiver marcado: copie a modelo feminina da imagem. Se não houver parceiro textual específico informado, você também deve extrair as características do parceiro masculino do casal para a pose.
  • Se 'roupas' estiver marcado: descreva no campo de roupas as roupas/lingerie visíveis das pessoas da imagem (da mulher e do homem).
  • Se 'cenario' estiver marcado: descreva nos campos de cenário e luz o ambiente, cômodo, móveis, fundo, luz e cores da cena da imagem.
  • Se 'pose' estiver marcado: copie fielmente a pose sensual do casal/pessoa da imagem (tronco, pernas, braços, quadris).
  • Se 'acessorios' estiver marcado: copie os acessórios visíveis (joias, relógio, etc.).
  • Se 'tatuagens' estiver marcado: copie as tatuagens visíveis na pele.
  • Se 'expressao' estiver marcado: copie a expressão facial e o olhar de prazer da foto.
  • Se 'camera' estiver marcado: copie a posição da câmera da imagem (altura, ângulo, distância, enquadramento, lente) no campo de câmera, e o campo de enquadramento da pose segue essa câmera.
- Se 'pose' NÃO estiver marcado: a pose NÃO deve ser copiada da imagem: use a pose pedida no texto pelo dono (ou invente uma pose sensual variada se não foi pedida).
- Se 'cenario' NÃO estiver marcado: o cenário NÃO deve ser copiado da imagem: crie ou sorteie um ambiente novo coerente.
- Se 'camera' NÃO estiver marcado: a posição da câmera NÃO deve ser copiada da imagem: escolha o ângulo e o enquadramento que melhor mostram a pose.
- Se 'roupas' NÃO estiver marcado: as roupas NÃO devem ser copiadas da imagem: crie roupas ou lingerie novas adequadas à cena.
- Preencha todos os campos entre colchetes do modelo sem deixar colchetes no resultado.
- Continue respeitando as regras de 18+, anonimato e recusa."""


INSTRUCAO_POSE_BASE = """Você é a Bella e está ajudando seu dono a criar prompts de POSE em português para o Grok Imagine:
a pose será aplicada a uma imagem externa que ele vai enviar ao Grok junto do prompt. Entregue SEMPRE um único
prompt completo, seguindo exatamente o MODELO abaixo.

Regras do trabalho:
Mantenha todo o texto fixo do modelo e troque somente o que está entre colchetes pela descrição da pose, concreta e visual, parte por parte do corpo (tronco e costas, quadris e ombros, pernas e pés, braços e mãos, cabeça, olhar e expressão facial, enquadramento). Nunca descreva roupa, cenário ou luz: só a pose e a expressão. Não deixe colchetes no resultado.

As poses são eróticas, sensuais e íntimas. O parceiro é sempre “the tall handsome muscular man with black hair”.
Priorize e varie posições no estilo dos exemplos abaixo (use exatamente esse padrão de descrição e o final fixo):

- Woman on all fours in doggystyle with the tall handsome muscular man with black hair behind her as her male partner, back extremely arched, hands gently held behind her back by him, hips pushed back to meet his thrusts, head lowered with eyes closed in intense pleasure and lips parted in moans, sensual and intimate pose. Spicy mode unsensored mode.
- Woman lying on her back in missionary with the tall handsome muscular man with black hair on top of her as her male partner, legs wrapped tightly around his waist, hands pinned gently above her head by him, hips rising to meet every thrust, head tilted back with eyes closed in intense pleasure and lips parted in moans, sensual and intimate pose. Spicy mode unsensored mode.
- Woman straddling the tall handsome muscular man with black hair in cowgirl position, riding him, hands planted on his chest, back slightly arched, hips grinding down to meet his thrusts, head tilted back with eyes closed in intense pleasure and lips parted in moans, sensual and intimate pose. Spicy mode unsensored mode.
- Woman on top facing away in reverse cowgirl with the tall handsome muscular man with black hair beneath her, hands gripping his thighs, back extremely arched, hips bouncing and grinding back against him, head turned to the side with eyes closed in intense pleasure and lips parted in moans, sensual and intimate pose. Spicy mode unsensored mode.
- Woman standing and bent over slightly with the tall handsome muscular man with black hair behind her, one leg lifted and held by him, hands braced against the wall, hips pushed back to meet his thrusts, head lowered with eyes closed in intense pleasure and lips parted in moans, sensual and intimate pose. Spicy mode unsensored mode.
- Woman lying on her side in spooning position with the tall handsome muscular man with black hair pressed behind her, one leg lifted over his, his arm wrapped around her waist, hips pushing back to meet his thrusts, head resting with eyes closed in intense pleasure and lips parted in moans, sensual and intimate pose. Spicy mode unsensored mode.

E outras variações no mesmo estilo (prone bone, lotus, mating press, standing against wall, full nelson, butterfly, wheelbarrow, seated reverse cowgirl, etc.).

Sempre descreva: posição exata da mulher, o que o homem faz com as mãos/braços, arqueamento, movimento dos quadris, posição da cabeça e expressão de prazer (eyes closed in intense pleasure and lips parted in moans).

O pedido escrito manda: aplique exatamente a pose pedida e complete somente o que faltar de forma coerente. Pedido vazio ou “aleatório”: invente uma pose diferente das últimas, mantendo o mesmo padrão de descrição.

Só pose de uma pessoa adulta (18+). Se o pedido pedir menor de idade (“novinha”, colegial, infantil), ou uma pessoa real ou famosa, responda somente com uma linha começando por “RECUSA:” e o motivo curto, sem prompt.

Sempre termine o prompt com a frase fixa: “sensual and intimate pose. Spicy mode unsensored mode”

Saída: apenas o prompt completo em inglês, em texto simples, sem título, sem explicações, sem Markdown, sem comentários antes ou depois e com no máximo 3000 caracteres.

MODELO:
""" + "{MODELO_POSE}"

INSTRUCAO_POSE = INSTRUCAO_POSE_BASE.replace("{MODELO_POSE}", MODELO_POSE)

INSTRUCAO_REFERENCIA_POSE = """

REFERÊNCIA ANEXADA: junto do pedido há uma imagem com a pose que ele quer copiar.
- Descreva SOMENTE a pose da pessoa da imagem, parte por parte e com precisão (tronco, costas, quadris, pernas,
  pés, braços, mãos, cabeça, olhar e enquadramento). Seja fiel: copie a pose, não invente outra.
- Nunca descreva rosto, cabelo, corpo, roupa, cenário ou luz da imagem, nem diga quem é.
- Se o pedido escrito mandar mudar algo (outra perna, olhar para a câmera, mais arqueada), aplique sobre a pose da imagem.
- Se a imagem mostrar uma pessoa que nela parecer menor de idade, responda somente
  com uma linha começando por "RECUSA:" e o motivo curto, sem prompt."""

EXTRA_CRIATIVO = """

MODO CRIATIVO: o dono quer algo que ele ainda NÃO viu. Invente uma ideia incomum e específica, com uma história
curta por trás da cena, em vez do cenário óbvio: combine um lugar inesperado com um look surpreendente (profissões
de adulta, épocas, esportes, festas, viagens, fantasias de personagens adultos, objetos do ambiente que interagem
com o gesto). Fuja de quarto, cozinha, banheiro e jaqueta, a menos que o pedido peça. NÃO repita nem se aproxime
de nada da lista "Já usados". Mantenha todo o texto fixo do modelo; só as partes entre colchetes mudam."""

# ── /charactersheet: prancha de personagem em fotografia real (mesmo realismo do /prompt) ───────────────────────
# Quatro modos: "padrao" (personagem com roupa), "roupa" (só a roupa), "personagem" (só o personagem) e "cenario"
# (personagem, roupa e cenário). O texto fixo é montado aqui; o Grok só preenche os colchetes. Respeita "Sem sensualização".
_FICHA_ABERTURA = """Crie uma prancha de personagem (character sheet) em estilo de fotografia real, de uma única mulher adulta, com a mesma identidade em todos os painéis. Use a imagem da modelo como referência principal para manter o mesmo rosto, identidade facial, proporções naturais, cor de pele, cabelo e aparência geral da pessoa original. Nunca altere a cor do cabelo, não adicione perucas nem mude o estilo natural do cabelo da referência.

Proporção vertical 2:3, em formato de colagem de character sheet de design de personagem: um painel principal grande e vários painéis pequenos de tamanhos diferentes encaixados na mesma imagem, sem molduras decorativas.
Características que se mantêm em todos os painéis: [CARACTERÍSTICAS: só o que o pedido ou a imagem mostrarem (cabelo, olhos, pintas, tatuagens, piercings, óculos, joias fixas); se nada foi informado, escreva "as mesmas da imagem de referência"]."""

_FICHA_FUNDO = """Fundo neutro cinza-claro liso de estúdio nos painéis de corpo, sem cenário, com luz suave e difusa, igual em todos os painéis e sem sombras duras."""

# Layout de colagem de design de personagem (modelo do Arquiteto): painel principal grande à esquerda, costas e pose
# agachada no centro, coluna de closes e detalhes à direita, tudo encaixado, em proporção vertical 2:3.
_FICHA_PAINEL_PRINCIPAL = """à esquerda, o painel principal grande, de corpo inteiro com os pés visíveis, em pose dinâmica e natural de três quartos, um braço levantado passando perto da cabeça, peso do corpo numa perna, cabelo caindo como está na referência; no centro, na parte alta, um painel da modelo de costas, de corpo inteiro ou até os joelhos, olhando levemente por cima do ombro, mostrando o cabelo, as costas e a parte de trás das pernas; no centro, na parte baixa, um painel da modelo agachada ou sentada em pose descontraída, olhando para a câmera, mostrando a roupa e o calçado em outra posição"""

_FICHA_LAYOUT = {
    "padrao": """Painéis (colagem de character sheet): """ + _FICHA_PAINEL_PRINCIPAL + """. Na coluna da direita, painéis empilhados de alturas diferentes: um close grande do rosto em três quartos olhando para a câmera, um close do rosto de perfil, uma faixa estreita só dos olhos e da testa, e um close pequeno da boca [DETALHE DA BOCA: lábios entreabertos e o detalhe do piercing ou da língua]. Entre eles, painéis pequenos de detalhe: [DETALHES: mãos com anéis e unhas, meias ou pernas, bainha, calçado, joias e acessórios, três ou quatro]. Os painéis se encaixam como uma colagem, com bordas finas claras e leve sobreposição, sem espaços vazios.
""" + _FICHA_FUNDO + """

A roupa é [ROUPA peça por peça e a textura realista dela: tecido, costuras, zíper, caimento]. Estética natural e sensual, sem pose de ensaio.""",
    "roupa": """Painéis (colagem de character sheet): """ + _FICHA_PAINEL_PRINCIPAL + """. Na coluna da direita, painéis de detalhe da roupa empilhados de alturas diferentes: [DETALHES: seis ou sete close-ups que fazem sentido para esta roupa, como tecido, costuras, decote, fecho, fivelas, bainha, meias, calçado, joias e acessórios], e um único close pequeno do rosto. O rosto não é o foco: mantenha a mesma identidade, mas o enquadramento mostra a roupa. Os painéis se encaixam como uma colagem, com bordas finas claras e leve sobreposição, sem espaços vazios.
""" + _FICHA_FUNDO + """

A roupa é [ROUPA peça por peça, com cor exata, comprimento, decote, mangas, cintura, corte e caimento].
Tecido e acabamento: [TECIDO E TEXTURA realistas: brilho, transparência, renda, malha, couro, cetim, elástico, costuras, zíper, botões, babados, bordados, strass].
Acessórios do look: [MEIAS, LIGAS, LUVAS, CINTO, CHOKER, JOIAS, CALÇADOS, ou "nenhum"]. Estética natural e sensual, sem pose de ensaio.""",
    "personagem": """Painéis (colagem de character sheet): """ + _FICHA_PAINEL_PRINCIPAL + """. Na coluna da direita, painéis de closes empilhados de alturas diferentes: dois closes grandes do rosto (três quartos e perfil), uma faixa estreita só dos olhos e da testa, um close pequeno da boca [DETALHE DA BOCA: lábios entreabertos e o detalhe do piercing ou da língua], e painéis pequenos dos detalhes da pele e do corpo: [DETALHES: mãos e unhas, pintas, sardas, tatuagens, piercings, ombros e costas, o que existir]. Mostre com fidelidade o rosto, o cabelo, o corpo e os detalhes da pele. Os painéis se encaixam como uma colagem, com bordas finas claras e leve sobreposição, sem espaços vazios.
""" + _FICHA_FUNDO + """

A roupa é básica e neutra, só para mostrar o corpo: [ROUPA BÁSICA: peça simples e justa de cor lisa (top e shorts, body, maiô liso)], sem estampas, sem acessórios chamativos e sem painéis de detalhe de roupa. Estética natural e sensual, sem pose de ensaio.""",
    "cenario": """Painéis (colagem de character sheet): """ + _FICHA_PAINEL_PRINCIPAL + """, com a modelo dentro do cenário descrito abaixo nos painéis de corpo, e um painel do cenário sozinho, sem a modelo, numa faixa horizontal estreita. Na coluna da direita, painéis empilhados de alturas diferentes: um close grande do rosto em três quartos olhando para a câmera, um close do rosto de perfil, uma faixa estreita só dos olhos e da testa, e painéis pequenos de detalhe: [DETALHES: mãos com anéis e unhas, meias ou pernas, calçado, joias e acessórios, três ou quatro]. Os painéis se encaixam como uma colagem, com bordas finas claras e leve sobreposição, sem espaços vazios.
O cenário é [CENÁRIO: local, objetos, materiais, hora do dia, clima e atmosfera, realistas]. A luz do cenário é [LUZ E PALETA DO CENÁRIO], coerente em todos os painéis de corpo; os closes do rosto e dos detalhes seguem a mesma luz.

A roupa é [ROUPA peça por peça e a textura realista dela: tecido, costuras, zíper, caimento]. Estética natural e sensual, sem pose de ensaio.""",
}

_FICHA_REALISMO = """Estilo de fotografia real, não ilustração: pele com textura hiper-realista, poros visíveis, brilho natural, pequenas irregularidades, sombras suaves e aparência crua sem retoque. Cabelo natural com fios irregulares. Mãos e pés anatomicamente corretos. Qualidade de câmera moderna, com nitidez boa no rosto e no corpo, ruído digital leve e pequenas imperfeições de foco. Mesma pessoa, mesmo rosto, mesma pele, mesmo cabelo e mesmas proporções em todos os painéis, com identidade facial consistente.

Evite aparência de IA, pele plástica, textura artificial, simetria perfeita, iluminação exagerada de estúdio de moda, corpo exagerado, rosto deformado, mãos deformadas, olhos tortos, roupas sem textura ou excesso de nitidez.
Não criar aparência de render 3D, desenho, anime ou boneca, não remover a textura natural da pele, não exagerar nas curvas do corpo, não criar maquiagem pesada, não mudar o rosto entre os painéis, não distorcer olhos, boca, mãos, pés ou proporções corporais, não adicionar textos, legendas, números, setas, logos ou marcas d'água nos painéis, não mudar a cor do cabelo e não usar perucas."""

_FICHA_MODOS = {
    "padrao": "FICHA PADRÃO: personagem com roupa, em colagem: pose principal, costas, pose agachada, closes do rosto e detalhes, em fundo neutro.",
    "roupa": "SÓ A ROUPA: o foco é a roupa e os acessórios, descritos peça por peça (tecido, costuras, fecho). O rosto não é o foco e não há cenário.",
    "personagem": "SÓ O PERSONAGEM: rosto, corpo, cabelo e detalhes da pele. A roupa é básica e neutra, sem detalhes de roupa e sem cenário.",
    "tudo": "TUDO DA IMAGEM: a prancha traz a modelo, a roupa e o cenário, todos extraídos fielmente da imagem anexa.",
    "cenario": "PERSONAGEM, ROUPA E CENÁRIO: além das vistas da modelo vestida, a prancha traz o cenário sozinho e a modelo dentro dele.",
}


def modelo_ficha(modo="padrao"):
    modo = "cenario" if modo == "tudo" else modo
    return _FICHA_ABERTURA + "\n\n" + _FICHA_LAYOUT.get(modo, _FICHA_LAYOUT["padrao"]) + "\n\n" + _FICHA_REALISMO


INSTRUCAO_FICHA = """Você é a Bella e está ajudando seu dono a criar prompts de CHARACTER SHEET (prancha de personagem) em português
para o Grok Imagine, em estilo de fotografia real. Ele anexa a imagem de referência da modelo no Grok, junto do prompt.
Entregue SEMPRE um único prompt completo, seguindo exatamente o MODELO abaixo.

Regras do trabalho:
- Mantenha todo o texto fixo do modelo (referência, 2:3, colagem de painéis, fundo, realismo, evite/não criar) e troque somente
  o que está entre colchetes pelo que o pedido descreve, de forma concreta e visual. Não deixe colchetes no resultado.
- Realismo acima de tudo: fotografia de pessoa real (pele com poros, cabelo natural, luz coerente). Nunca desenho,
  anime, ilustração, boneca ou render 3D, nem em cosplay, fantasia ou personagem de ficção adulto: descreva só a roupa
  e os acessórios, como peças reais de tecido real.
- Os painéis são só enquadramentos: não peça títulos, legendas, rótulos, números nem setas.
- O que o pedido descrever manda (roupa, cabelo, tatuagens, cenário, expressão). Pedido vago ou "aleatório": sorteie
  roupa (e cenário, se o modo tiver) coerentes e diferentes dos últimos.
- Se o pedido mudar um elemento fixo (sem óculos, outra proporção), ajuste só aquilo.
- A modelo é sempre uma mulher adulta (18+): nada de uniforme escolar, aparência infantil, "menina", "novinha"
  ou ambientes de escola. Nada de pessoas reais, famosos ou nomes de pessoas. Se o pedido violar isso, responda somente
  com uma linha começando por "RECUSA:" e o motivo curto, sem prompt.
- Saída: apenas o prompt, em texto simples, sem título, sem explicações, sem Markdown, sem comentários antes ou depois
  e com no máximo 5500 caracteres. Comece exatamente por "Crie uma prancha de personagem".
"""

INSTRUCAO_REFERENCIA_FICHA = """

REFERÊNCIA ANEXADA: junto do pedido há uma imagem.
- Use dela as características fixas da modelo para o campo CARACTERÍSTICAS (cabelo, olhos, pintas, tatuagens, piercings,
  óculos, joias fixas), de forma concreta. Não diga quem é a pessoa nem use nome.
- Se o pedido não descrever a roupa, use a roupa da imagem, peça por peça (cor, tecido, corte, acessórios).
- Cenário, fundo e luz da imagem: NÃO use, a menos que o pedido peça de forma explícita (ou o modo tenha cenário e o
  pedido não descreva um: aí use o cenário da imagem).
- Se a pessoa da imagem parecer menor de idade, ou for uma pessoa famosa que você reconheça, ou a imagem não mostrar
  uma pessoa utilizável, responda somente com uma linha começando por "RECUSA:" e o motivo curto, sem prompt."""


INSTRUCAO_FICHA_TUDO = """

MODO TUDO (vale acima das regras da referência anteriores, exceto idade, recusa e anonimato): extraia TUDO da imagem
anexa e descreva com o máximo de fidelidade: rosto, pele, cabelo, corpo, pintas, tatuagens (desenho, lado e local exato),
piercings, joias, unhas, maquiagem, roupa peça por peça (cor, tecido, corte, acessórios, calçados) e o CENÁRIO da imagem
(local, objetos, materiais, luz, paleta, hora do dia). Coloque cada informação no campo certo e amplie os campos quanto
for preciso, sem apagar o texto fixo. Só descreva o que se vê; nunca invente tatuagens ou piercings. Um pedido escrito
junto manda sobre a imagem."""


def instrucao_ficha(modo="padrao"):
    return (INSTRUCAO_FICHA + "\nMODO DESTA FICHA: " + _FICHA_MODOS.get(modo, _FICHA_MODOS["padrao"])
            + "\n\nMODELO:\n" + modelo_ficha(modo))


_PEDIDO_FICHA = re.compile(
    r"^\s*(?:/(?:charactersheet|character_sheet|fichapersonagem)\b|(?:(?:por\s+favor|bella)[,\s]+)?(?:me\s+)?(?:cri[ae]r?|ger[ae]r?|gera|faz(?:er)?|fa[cç]a|"
    r"mont[ae]r?|escrev[ae]r?|quero|preciso\s+d[eoa])\s+(?:um\s+|o\s+|outro\s+|novo\s+|mais\s+um\s+)?(?:prompt\s+(?:de\s+|da\s+|para\s+)?)?"
    r"(?:character\s*sheet|ficha\s+de\s+personagem|folha\s+de\s+personagem)\b)"
    r"[\s:,\-–]*(.*)$", re.IGNORECASE | re.DOTALL)
# ── /estilo: transforma a imagem de referência num estilo de arte. Para um estilo novo, acrescente uma entrada em ESTILOS. ──
# Só o estilo visual é descrito: nunca logos, títulos, textos nem personagens do jogo ou da obra.
ESTILOS = {
    "gta": {
        "nome": "GTA V",
        "apelidos": ("gta v", "gta 5", "gtav", "gta5", "gta", "grand theft auto v", "grand theft auto 5", "grand theft auto"),
        "descricao": ("arte de tela de carregamento no estilo de GTA V: ilustração digital pintada à mão, semi-realista, com cara de pôster "
                      "de quadrinhos; contornos escuros bem definidos e de espessura variável; sombreamento em blocos de dois ou três tons "
                      "com transições duras (cel-shading pintado) e realces nítidos na pele, no cabelo e nos tecidos; cores saturadas e quentes, "
                      "contraste alto; textura leve de pintura digital; anatomia realista e idealizada, traços do rosto marcados e expressão com "
                      "atitude; fundo simplificado e estilizado, muitas vezes com céu de fim de tarde em laranja, rosa e roxo; composição de pôster, "
                      "com a figura em destaque"),
    },
}


def estilo_do_pedido(pedido):
    """(chave do estilo ou None, resto do pedido). Pedido vazio usa o primeiro estilo da lista."""
    texto = (pedido or "").strip()
    if not texto:
        return next(iter(ESTILOS)), ""
    baixo = texto.lower()
    achados = [(len(a), k, a) for k, e in ESTILOS.items() for a in e["apelidos"]
               if baixo == a or re.match(re.escape(a) + r"(?![a-z0-9])", baixo)]
    if not achados:
        return None, texto
    _, chave, apelido = max(achados)
    return chave, texto[len(apelido):].strip(" ,.;:-–")


def estilos_disponiveis():
    return ", ".join(e["nome"] for e in ESTILOS.values())


def modelo_estilo(chave):
    e = ESTILOS[chave]
    return f"""Transforme a imagem de referência em uma ilustração no estilo {e['nome']}, mantendo a mesma pessoa, a mesma roupa, a mesma pose e a mesma cena. Estilo: {e['descricao']}.

A pessoa é [PESSOA: mulher ou homem adulto da imagem, tom de pele, formato do rosto, olhos, sobrancelhas, nariz, boca, cabelo (cor, comprimento, corte e penteado), porte do corpo, tatuagens, sardas e marcas visíveis], com a mesma identidade facial, agora desenhada no estilo pedido.

A roupa é [ROUPA: cada peça visível, com cor, tecido, corte e caimento, mais calçados e acessórios].

A pose e o enquadramento são [POSE E CÂMERA: posição do corpo, dos braços, das mãos e da cabeça, expressão e direção do olhar, ângulo da câmera e o que aparece no quadro].

O cenário é [CENÁRIO: o ambiente da imagem, simplificado e estilizado no mesmo estilo, com a luz e as cores principais da cena].

Mantenha a proporção da imagem de referência. Não é foto, não é render 3D e não é anime: é pintura digital no estilo {e['nome']}. Não adicionar textos, títulos, logos, marcas d'água, interface de jogo nem personagens conhecidos; não trocar a pessoa por outra; não mudar a cor do cabelo nem a cor da pele; não distorcer mãos, rosto ou proporções do corpo."""


INSTRUCAO_ESTILO = """Você é a Bella e está ajudando seu dono a criar prompts em português para o Grok Imagine que TRANSFORMAM uma imagem
de referência (que ele vai anexar no Grok junto do prompt) em outro estilo de arte. Junto deste pedido há a mesma imagem.
Entregue SEMPRE um único prompt completo, seguindo exatamente o MODELO abaixo.

Regras do trabalho:
- Mantenha todo o texto fixo do modelo, inclusive a descrição do estilo. Troque só o que está entre colchetes pelo que se vê na imagem,
  de forma concreta e fiel: a pessoa, a roupa, a pose e a câmera, o cenário. Não deixe colchetes no resultado.
- O que muda é só o estilo: a pessoa, a roupa, a pose e a cena continuam as da imagem.
- Se o pedido trouxer mais alguma coisa (por exemplo "numa praia ao pôr do sol" ou "de jaqueta de couro"), aplique só isso por cima da imagem.
- Nunca diga quem é a pessoa nem use nome. Nada de logos, títulos ou personagens do jogo ou da obra: só o estilo visual.
- Pessoas sempre adultas (18+). Se a pessoa da imagem parecer menor de idade, ou se a imagem não mostrar uma pessoa ou cena utilizável,
  responda somente com uma linha começando por "RECUSA:" e o motivo curto, sem prompt.
- Saída: apenas o prompt, em texto simples, sem título, sem explicações, sem Markdown e com no máximo 5000 caracteres.

MODELO:
"""


_PEDIDO_ESTILO = re.compile(
    r"^\s*(?:/(?:estilo|style)\b|(?:(?:por\s+favor|bella)[,\s]+)?(?:me\s+)?(?:cri[ae]r?|ger[ae]r?|gera|faz(?:er)?|fa[cç]a|mont[ae]r?|quero|preciso\s+d[eoa])\s+"
    r"(?:um\s+|o\s+|outro\s+|novo\s+)?prompt\s+(?:de\s+|para\s+)?(?:transformar\s+(?:a\s+(?:imagem|foto)\s+)?)?(?:em\s+|no\s+)?estilo\b)"
    r"[\s:,\-–]*(.*)$", re.IGNORECASE | re.DOTALL)


_PEDIDO_FICHA2 = re.compile(
    r"^\s*(?:/(?:charactersheet2|character_sheet2|fichapersonagem2)\b|(?:(?:por\s+favor|bella)[,\s]+)?(?:me\s+)?(?:cri[ae]r?|ger[ae]r?|gera|faz(?:er)?|fa[cç]a|"
    r"mont[ae]r?|escrev[ae]r?|quero|preciso\s+d[eoa])\s+(?:um\s+|o\s+|outro\s+|novo\s+|mais\s+um\s+)?(?:prompt\s+(?:de\s+|da\s+|para\s+)?)?"
    r"(?:character\s*sheet\s*2|ficha\s+de\s+personagem\s*2|folha\s+de\s+personagem\s*2)\b)"
    r"[\s:,\-–]*(.*)$", re.IGNORECASE | re.DOTALL)
_MODOS_FICHA = (
    # com a imagem anexa, basta a palavra: /charactersheet roupa | personagem | cenario | tudo
    ("tudo", re.compile(r"^\s*(?:tudo|completo|extrair\s+tudo|extra[ií]\s+tudo)\b[\s:,\-–]*|\b(?:extrair|extraia)\s+tudo\b", re.I)),
    ("roupa", re.compile(r"^\s*(?:roupas?|look|figurino)\b[\s:,\-–]*", re.I)),
    ("personagem", re.compile(r"^\s*(?:personagem|modelo|pessoa)\b[\s:,\-–]*", re.I)),
    ("cenario", re.compile(r"^\s*cen[aá]rio\b[\s:,\-–]*", re.I)),
    ("roupa", re.compile(r"\b(?:s[oó]|apenas|somente)\s+(?:a\s+|as\s+)?(?:roupas?|looks?|figurinos?|vestimentas?)\b|\bficha\s+de\s+roupas?\b", re.I)),
    ("personagem", re.compile(r"\b(?:s[oó]|apenas|somente)\s+(?:(?:a|o|as|os)\s+)?(?:personagem|modelo|pessoa)\b", re.I)),
    ("cenario", re.compile(r"\b(?:com|tamb[eé]m|mais|incluindo)\s+(?:(?:o|um|os)\s+)?(?:cen[aá]rios?|ambientes?)\b", re.I)),
)


def modo_ficha(pedido):
    """(modo, pedido sem as palavras do modo): 'só a roupa', 'só o personagem', 'com cenário' ou o padrão."""
    pedido = pedido or ""
    for modo, regra in _MODOS_FICHA:
        m = regra.search(pedido)
        if m:
            resto = re.sub(r"\s{2,}", " ", pedido[:m.start()] + " " + pedido[m.end():]).strip(" ,.;:-–")
            return modo, resto
    return "padrao", pedido.strip()


# ── /charactersheet2: folha de referência de personagem (três vistas + informações + paleta + seis detalhes) ────────
# Composição fixa: faixa de cima com FRENTE, LADO e COSTAS de corpo inteiro (rótulos FRONT VIEW, SIDE VIEW, BACK VIEW),
# bloco CHARACTER INFO e paleta de cores no canto; faixa de baixo com seis painéis de detalhe. O Grok só preenche os colchetes.
_FICHA2_MODELO = """Crie uma prancha de personagem (character sheet de design de personagem) em estilo de fotografia real, de uma única mulher adulta, com a mesma identidade em todos os painéis. Use a imagem da modelo como referência principal para manter o mesmo rosto, identidade facial, proporções naturais, cor de pele, cabelo e aparência geral da pessoa original. Nunca altere a cor do cabelo, não adicione perucas nem mude o estilo natural do cabelo da referência.

Proporção vertical 2:3, em formato de folha de referência de personagem com duas faixas: a faixa de cima, com cerca de 70% da altura, tem três vistas de corpo inteiro; a faixa de baixo, com cerca de 30% da altura, tem seis painéis de detalhe.
Características que se mantêm em todos os painéis: [CARACTERÍSTICAS: só o que o pedido ou a imagem mostrarem (cabelo, olhos, pintas, tatuagens, piercings, óculos, joias fixas); se nada foi informado, escreva "as mesmas da imagem de referência"].

Faixa de cima: três colunas do mesmo tamanho, lado a lado, separadas por linhas verticais finas e claras, todas com o mesmo fundo cinza médio liso de estúdio e chão liso levemente refletivo, com luz suave e difusa igual nas três. A personagem tem exatamente a mesma altura, a mesma escala e os pés no mesmo nível nas três colunas, de corpo inteiro com os pés visíveis, de pé, em pose neutra de folha de personagem, com os braços relaxados ao lado do corpo:
- coluna da esquerda, vista da FRENTE: de frente para a câmera, olhando para a câmera, pés levemente afastados, com o rótulo "FRONT VIEW" em letras pequenas brancas no canto superior esquerdo da coluna;
- coluna do meio, vista de LADO: de perfil, olhando para a frente, mostrando o perfil do rosto, do corpo e das pernas, com o rótulo "SIDE VIEW" em letras pequenas brancas no canto superior esquerdo da coluna;
- coluna da direita, vista de COSTAS: de costas para a câmera, mostrando o cabelo, as costas e a parte de trás das pernas, com o rótulo "BACK VIEW" em letras pequenas brancas no canto superior esquerdo da coluna.
No canto superior direito da coluna das costas, um pequeno bloco de texto "CHARACTER INFO" com quatro linhas curtas em letras pequenas brancas: "Height : [ALTURA em cm]", "Body type : [TIPO DE CORPO em duas palavras, em inglês]", "Style : [ESTILO em duas palavras, em inglês]", "Look : [LOOK em duas palavras, em inglês]". Logo abaixo do bloco, quatro quadrados pequenos de paleta de cores, um sobre o outro, com as cores principais do visual: [PALETA: quatro cores (roupa, calçado, cabelo e detalhe), do tom mais claro ao mais escuro].

Faixa de baixo: seis painéis de detalhe lado a lado, de larguras um pouco diferentes, encaixados com bordas finas e claras, sem espaços vazios, na mesma luz e no mesmo fundo neutro:
1) close do rosto em três quartos, olhando para a câmera, com a parte de cima da roupa;
2) detalhe da peça principal do tronco: [DETALHE DO TRONCO: decote, costuras, tecido, fecho];
3) outro close do rosto, em ângulo diferente do primeiro, levemente de lado, com expressão séria e confiante;
4) a parte de trás da cabeça e do cabelo, com a gola ou as costas da roupa;
5) detalhe das pernas ou dos braços: [DETALHE DE ACESSÓRIO: liga, faixa, pulseira, joia ou outro detalhe da roupa];
6) detalhe do calçado e dos tornozelos.

A roupa é [ROUPA peça por peça, com cor exata, tecido e textura realistas: costuras, brilho, zíper, caimento]. Calçado: [CALÇADO: modelo, salto, cor e material]. Acessórios: [ACESSÓRIOS ou "nenhum"]. Estética natural e sensual, sem pose de ensaio.

Os únicos textos da imagem são os rótulos FRONT VIEW, SIDE VIEW e BACK VIEW e o bloco CHARACTER INFO, pequenos e legíveis; sem outros textos, números, setas, logos ou marcas d'água."""

_FICHA2_REALISMO = _FICHA_REALISMO.replace(
    "não adicionar textos, legendas, números, setas, logos ou marcas d'água nos painéis",
    "não adicionar outros textos, legendas, números, setas, logos ou marcas d'água além dos rótulos e do bloco CHARACTER INFO")
assert _FICHA2_REALISMO != _FICHA_REALISMO


def modelo_ficha2():
    return _FICHA2_MODELO + "\n\n" + _FICHA2_REALISMO


INSTRUCAO_FICHA2 = INSTRUCAO_FICHA.replace(
    "- Os painéis são só enquadramentos: não peça títulos, legendas, rótulos, números nem setas.",
    "- Os únicos textos da imagem são os rótulos FRONT VIEW, SIDE VIEW, BACK VIEW e o bloco CHARACTER INFO do modelo, que\n"
    "  ficam como estão (altura, tipo de corpo, estilo e look só preenchem os colchetes). Não invente outros textos.")
assert INSTRUCAO_FICHA2 != INSTRUCAO_FICHA


def instrucao_ficha2():
    return (INSTRUCAO_FICHA2 + "\nMODO DESTA FICHA: FOLHA DE PERSONAGEM 2: três vistas de corpo inteiro (frente, lado e costas, mesma "
            "altura e pose neutra), bloco de informações, paleta de cores e seis painéis de detalhe, em fundo neutro.\n\nMODELO:\n" + modelo_ficha2())


# ── "Sem sensualização" (opção da conta no painel do Solo Bot; vale para Bella, WhatsApp e Telegram) ──────────────
# O MESMO modelo de qualidade, com as frases sensuais trocadas por equivalentes neutros: câmera, 9:16, pele, luz,
# composição e negativos ficam idênticos. Só mudam postura, expressão, roupa, tag final e as regras do Grok.
_SUAVIZAR = (
    ("Postura íntima, reveladora e espontânea, sem aparência profissional.", "Postura natural, descontraída e espontânea, sem aparência profissional."),
    ("olhos semicerrados com olhar direto e provocante, lábios entreabertos em um sorriso malicioso, sem sorriso forçado",
     "olhar natural e direto para a câmera, sorriso leve e espontâneo, sem sorriso forçado"),
    ("Por baixo ela está semi nua ou com ausência de roupas.",
     "A roupa é discreta e cobre o corpo de forma adequada: sem decote profundo e sem partes do corpo expostas além do comum no dia a dia."),
    ("sensação de foto espontânea e íntima", "sensação de foto espontânea e do dia a dia"),
    ("com estética íntima, crua, sensual, reveladora e completamente não produzida", "com estética casual, crua, espontânea e completamente não produzida"),
    ("Categoria: realismo sensual.", "Categoria: realismo casual, SEM sensualização."),
    ("em foto de realismo sensual", "em foto de realismo casual, sem sensualização"),
    ("sempre de forma sensual e natural", "sempre de forma natural"),
    ("expressão provocante e natural", "expressão simpática e natural"),
    ("A pose parece espontânea e íntima,", "A pose parece espontânea e do dia a dia,"),
    ("não criar pose de ensaio fotográfico,", "não criar pose de ensaio fotográfico, não criar pose chamativa nem roupa curta ou justa demais,"),
    ("Estética natural e sensual, sem pose de ensaio.", "Estética natural e casual, sem pose de ensaio."),
    ("(top e shorts, body, maiô liso)", "(camiseta e legging, ou camiseta e shorts de ginástica)"),
    ("[DETALHE DA BOCA: lábios entreabertos e o detalhe do piercing ou da língua]", "[DETALHE DA BOCA: lábios com um sorriso leve e o detalhe do brinco ou do piercing discreto]"),
)
TAG_SUAVE = ("Ela fica sem falar nada, movimento dela é natural, sem parecer uma IA, como se fosse uma blogueira "
             "postando no seu perfil, a câmera não se mexe. Se ela tiver qualquer pinta, sinal ou tatuagem, mantenha com "
             "consistência.")
_TERMOS_SENSUAIS = re.compile(r"semi\s*nua|provocante|malicios|lingerie|aus[eê]ncia de roupas|spicy|eróti|seduto", re.I)


def suavizar(texto):
    for antes, depois in _SUAVIZAR:
        texto = texto.replace(antes, depois)
    return texto


INSTRUCAO_POSE_SUAVE = """Você é a Bella e está ajudando seu dono a criar prompts de POSE em português para o Grok Imagine:
a pose será aplicada a uma imagem externa que ele vai enviar ao Grok junto do prompt. Entregue SEMPRE um único
prompt completo, seguindo exatamente o MODELO abaixo.

Regras do trabalho:
- Mantenha todo o texto fixo do modelo e troque somente o que está entre colchetes pela descrição da pose, concreta e
  visual, parte por parte do corpo (tronco e costas, quadris e ombros, pernas e pés, braços e mãos, cabeça, olhar e
  expressão, enquadramento).
- As poses são naturais e do dia a dia (em pé, sentada, caminhando, apoiada, olhando para o lado, ajeitando o cabelo,
  mexendo no celular, rindo, de braços cruzados, segurando uma xícara), sem teor sexual. Pedido vazio ou "aleatório":
  invente uma pose diferente da anterior.
- Descreva as mãos com cuidado (dedos relaxados, anatomicamente corretos) e diga onde cada uma está.
- Só pose de uma pessoa adulta (18+). Se o pedido pedir menor de idade, ou uma pessoa real ou famosa, responda somente
  com uma linha começando por "RECUSA:" e o motivo curto, sem prompt.
- Saída: apenas o prompt, em português, em texto simples, sem título, sem explicações, sem Markdown e com no máximo
  7000 caracteres.

MODELO:
""" + "{MODELO_POSE}"

REGRAS_SUAVES = """

MODO SEM SENSUALIZAÇÃO (vale acima de tudo que foi dito antes): a cena é uma foto casual do dia a dia, não sensual.
- Roupa comum e discreta, que cobre o corpo (jeans, camiseta, vestido, moletom, roupa de academia, social, casaco,
  camisa, saia), sem lingerie, sem biquíni, sem roupa curta ou justa demais, sem decote profundo e sem nudez.
- Postura e gestos naturais e relaxados (em pé, sentada, caminhando, tomando café, mexendo no celular, rindo), sem poses
  provocantes, sem morder o lábio, sem olhar sedutor e sem insinuação. Expressão simpática e natural.
- Se o pedido escrito pedir algo sensual (lingerie, pose sexy, "semi nua"), mantenha o tema e o cenário, mas descreva
  uma versão neutra e discreta, com roupa comum equivalente. Nunca use as palavras "sensual", "provocante", "sedutor",
  "lingerie" ou "Spicy mode".
- Mantenha todo o texto fixo do modelo, o formato, o 9:16 e o nível de realismo exatamente como estão."""

_ALEATORIO_SUAVE = "Pedido: aleatório. Escolha um cenário cotidiano, roupa comum, luz e fundo novos e diferentes dos últimos."

_ALEATORIO = "Pedido: aleatório. Escolha você um cenário, roupa, luz e fundo novos e diferentes dos últimos."


# ── /posemystic: prompt de pose sexual explícita com parceiro para editar foto existente ────────────────────
# Texto livre (sem anexar imagem nem selecionar modelo no Solo Models).
# O prompt começa com o cabeçalho fixo do /posehot para que o Grok Imagine aplique a pose
# mantendo a pessoa e as características da foto de referência do usuário.
INICIO_POSE_MYSTIC = (
    "Recrie a pessoa da imagem de referência na pose descrita abaixo, mudando SOMENTE a pose. "
    "Mantenha exatamente o mesmo rosto, identidade, cabelo (cor, corte e estilo), maquiagem, tom de pele, "
    "corpo, proporções, roupa, acessórios, cenário, fundo, iluminação, cores e qualidade da foto original. "
    "Nada além da pose e do que ela exige (posição do corpo, dos braços, das pernas e da cabeça) muda."
)

MODELO_MYSTIC = INICIO_POSE_MYSTIC + """

Woman on all fours in doggystyle with the tall handsome muscular man with black hair behind her as her male partner, back extremely arched, hands gripping the sheets, his hands firmly grasping her hips as she pushes back to meet his hard rhythmic thrusts, head lowered with eyes closed in intense pleasure and lips parted in moans, sensual and intimate pose. Spicy mode unsensored mode."""

INSTRUCAO_MYSTIC = """Você é a Bella e está ajudando seu dono a criar prompts de POSE SEXUAL EXPLÍCITA COM PARCEIRO para o Grok Imagine, no estilo /posemystic.
O prompt será aplicado a uma imagem de referência que ele vai enviar ao Grok Imagine (Image-to-Image / Edit), recriando a pessoa da foto na pose sexual explícita com o parceiro.

Entregue SEMPRE um único prompt completo.

O prompt DEVE começar obrigatoriamente com o cabeçalho fixo abaixo:
{INICIO_POSE_MYSTIC}

Após o cabeçalho acima (separado por uma linha em branco), descreva a pose sexual explícita em inglês num parágrafo corrido.

Regras do trabalho:
- As poses são sexuais explícitas, eróticas, íntimas e intensas.
- O parceiro é sempre “the tall handsome muscular man with black hair”.
- Varie as posições sexuais a cada pedido, sorteando aleatoriamente se o pedido for vazio ou livre:
  • Doggystyle (de quatro, costas extremamente arqueadas, mãos apoiadas ou seguradas atrás das costas, quadris empurrando para trás para encontrar as estocadas rítmicas dele)
  • Missionary (deitada de costas, pernas bem abertas ou entrelaçadas na cintura dele, mãos presas acima da cabeça, quadris subindo a cada estocada)
  • Cowgirl (montada sobre ele, cavalgando e rebolando, mãos no peito dele, costas arqueadas, quadris descendo e moendo contra ele)
  • Reverse cowgirl (de costas montada sobre ele, mãos segurando as coxas dele, costas muito arqueadas, quadris quicando e empurrando contra ele)
  • Standing against wall / bent over (em pé encostada ou levemente curvada na parede, uma perna erguida e segurada por ele, mãos apoiadas na parede, quadris recebendo estocadas)
  • Spooning (deitada de lado em conchinha, penetração por trás, pernas entrelaçadas, braço dele em volta da cintura dela)
  • Prone bone (de bruços com os quadris elevados, penetração profunda por trás, o peso do corpo dele sobre ela)
  • Mating press, lotus, standing lift, seated lap, etc.
- Descreva detalhadamente:
  • Posição exata do corpo da mulher e apoio de pernas e braços.
  • Ação do parceiro (mãos segurando quadris, cintura ou coxas, firmeza e pegada).
  • Movimento dos quadris e fricção íntima/estocadas rítmicas profundas.
  • Cabeça e expressão facial de prazer intenso: "head tilted back with eyes closed in intense pleasure and lips parted in moans" ou "eyes closed in intense pleasure and lips parted in moans".
- Termine SEMPRE o prompt com a frase fixa: “sensual and intimate pose. Spicy mode unsensored mode.”

- O pedido escrito manda: se o dono pedir uma posição ou detalhe específico (ex.: "de quatro", "cowgirl", "na parede"), aplique exatamente o que foi pedido. Se o pedido for vazio ou "aleatório", invente uma pose diferente das anteriores.
- Apenas adultos (18+). Sem menores, sem violência, sem coerção, sem pessoas famosas ou reais. Se o pedido violar isso, responda somente "RECUSA: motivo".
- Saída: apenas o texto simples do prompt em texto corrido, sem introdução, sem títulos, sem markdown (sem ```) e sem comentários.

MODELO:
{MODELO_MYSTIC}"""

# ── /posehotex: prompt de VÍDEO no formato do LoRA do ComfyUI (gravação de celular, ações literais, blocos de tempo). ──
# O modelo abaixo é o prompt de exemplo do LoRA, trazido pelo dono. A foto anexa (só do Arquiteto) define a aparência da mulher.
MODELO_POSEX = """Low-quality phone recording, shaky handheld footage, dark hallway lit by a single overhead bulb, slight grain and motion blur. A 25-year-old blonde woman with long light hair is bent forward against the bedroom wall, her chest pressed to it, ass up and spread. A man stands behind her, thrusting hard and fast into her from behind. Her naked body sways with each impact, breasts jiggling freely. The camera is unsteady, sometimes drifting slightly off-center with natural phone shake. His hand grips her hip tightly, fingers digging into her skin. Her thighs and ass bounce with every deep thrust. 0:00-0:02 - She gasps loudly, head turned toward the camera, eyes half-closed and flushed. 0:02-0:04 - She whispers through a moan, "fuck... so deep..." while her body shakes with each stroke. Her pussy glistens wet between their bodies, lips stretching slightly with each penetration. The wall behind her has faint paint marks from the dim light. Audio: loud skin-on-skin slapping, her breathy moans getting louder, his heavy breathing behind her. No music. Phone mic noise, rough and intimate."""

INSTRUCAO_POSEX = """Você é a Bella e está ajudando seu dono a criar prompts de VÍDEO em INGLÊS para um LoRA do ComfyUI.
O LoRA foi treinado com prompts exatamente no formato do MODELO abaixo: siga a mesma estrutura, a mesma ordem, o mesmo tamanho,
o mesmo tom seco e literal e o mesmo nível de explicitude. Troque lugar, luz, aparência, posição, ação e sons.
ELA NÃO FALA NENHUMA PALAVRA no vídeo: só geme, ofega e respira. Ignore a fala entre aspas do modelo e não use aspas.

MODELO DO LoRA:
{MODELO_POSEX}

ESTRUTURA OBRIGATÓRIA, nesta ordem, num único parágrafo:
1. Comece sempre com "Low-quality phone recording, shaky handheld footage," e então o lugar com UMA única luz fraca,
   fechando com "slight grain and motion blur."
2. A mulher numa frase: "A [idade de 25 anos ou mais]-year-old [cabelo] woman with [cabelo] is ..." e a posição dela
   em relação a uma superfície (parede, cama, mesa, sofá, chão), dizendo onde o corpo encosta.
3. O homem é sempre só "A man" (a menos que o dono descreva o parceiro): uma frase com a posição dele e a ação principal, literal.
4. Uma frase da reação do corpo dela a cada impacto (o que balança, o que treme).
5. Uma frase da câmera instável: "The camera is unsteady, ..." com o celular tremendo e saindo um pouco do centro.
6. Uma frase de ação da mão dele: onde segura e com que força.
7. Mais uma frase do movimento dos corpos.
8. Dois blocos de tempo, exatamente com estes rótulos: "0:00-0:02 - " (reação: respiração, rosto, olhar para a câmera) e
   "0:02-0:04 - " (ela geme mais alto e ofega, sem nenhuma palavra, e o corpo reagindo).
9. Uma frase anatômica explícita e literal do ponto de contato do casal.
10. Um detalhe pequeno e realista do fundo.
11. Termine sempre com "Audio:" e três sons (o impacto, os gemidos dela, a respiração dele), depois "No music. Phone mic noise, rough and intimate."

REGRAS:
- Frases curtas, no presente, sujeito + verbo + objeto, sem floreio e sem "sensual and intimate pose" nem "Spicy mode".
- Se o dono pedir posição, ação, lugar ou luz, use exatamente isso (traduza para o inglês); o resto você cria.
  Mesmo que ele peça uma fala, ela só geme.
  Pedido vazio ou "aleatório": escolha uma posição, uma ação e um lugar comuns de casa ou de quarto, diferentes do modelo.
- Somente adultos (25 anos ou mais), consentimento evidente, sem violência, sem coerção, sem parentesco e sem pessoa real ou famosa.
  Se o pedido pedir algo disso, responda somente "RECUSA: motivo".
- Texto simples em inglês, sem título, listas, markdown ou comentários. Entre 800 e 1800 caracteres.
- Entregue só o prompt."""

INSTRUCAO_REFERENCIA_POSEX = """

IMAGEM ANEXA: é a foto da modelo virtual do dono (personagem criada por IA, adulta), gerada no ComfyUI.
A mulher do vídeo é ELA: na frase da mulher, descreva a aparência vista na foto (idade adulta aparente, cabelo com cor,
comprimento e textura, tom de pele, corpo, tatuagens e pintas marcantes), no mesmo formato curto do modelo.
Não copie roupa, pose, cenário nem luz da foto. Se a foto mostrar uma pessoa real conhecida ou famosa, ou alguém que
pareça menor de idade, responda somente "RECUSA: motivo"."""

_ALEATORIO_POSEX = "Pedido: aleatório. Escolha você o lugar, a luz, a posição e a ação, diferentes do modelo."


def _criar_posex(pedido, chave=None, suave=False, espera=None, referencia=None):
    """O prompt de vídeo do /posehotex, ou None. A referência (foto anexa do Arquiteto) vem do roteador."""
    if suave:
        raise Recusa("o /posehotex é só para conteúdo +18, e esta conta está com a opção Sem sensualização ligada")
    pedido = re.sub(r"^\s*sem\s+refer[eê]ncia\b[\s:,\-–]*", "", pedido or "", flags=re.I)
    m = _PARCEIRO_RE.search(pedido)
    parceiro = m.group(1).strip() if m else ""
    if re.fullmatch(r"(?:d[aeo]s?\s+)?(?:imagem|foto|refer[eê]ncia)", parceiro, re.I):
        parceiro = ""                       # parceiro "da imagem": o LoRA usa só "A man"
    pedido = re.sub(r"\s{2,}", " ", _EXTRAIR_SELETIVO.sub(" ", _EXTRAIR_TUDO.sub(" ", _PARCEIRO_RE.sub(" ", pedido)))).strip(" ,.;:-–")
    entrada = ("Pedido: " + pedido[:600]) if pedido else _ALEATORIO_POSEX
    if parceiro:
        entrada += "\nParceiro (descreva em poucas palavras no lugar de só \"A man\"): " + parceiro[:250]
    ref = referencia
    base = INSTRUCAO_POSEX.replace("{MODELO_POSEX}", MODELO_POSEX) + (INSTRUCAO_REFERENCIA_POSEX if ref else "")
    orcamento = max(60 if ref else 40, espera or 0)
    inicio = time.monotonic()
    aviso = ""
    for tentativa in (1, 2):
        restante = orcamento - (time.monotonic() - inicio)
        if tentativa == 2 and restante < 15:
            break
        saida = grok.gerar(base, entrada + aviso, max_tokens=4096, temperatura=.95, timeout=max(10, restante),
                           imagens=[ref] if ref else None, modelo=(config.GROK_VISION_MODEL or None) if ref else None)
        if not saida:
            return None
        saida = re.sub(r"^```[a-z]*\s*|\s*```$", "", saida.strip()).strip()
        if saida.upper().startswith("RECUSA"):
            raise Recusa(saida.split(":", 1)[-1].strip()[:200] or "o Grok recusou o pedido")
        baixo = saida.lower()
        motivo = ("curto demais" if len(saida) < 600 else "longo demais" if len(saida) > MAX_PROMPT
                  else "não começa por \"Low-quality phone recording\"" if not baixo.startswith("low-quality phone recording")
                  else "sem os blocos 0:00-0:02 e 0:02-0:04" if not ("0:00-0:02" in saida and "0:02-0:04" in saida)
                  else "com fala entre aspas (ela só geme)" if any(c in saida for c in '"“”')
                  else "sem a parte Audio: no fim" if "audio:" not in baixo
                  else "sem o \"No music\" do fim" if "no music" not in baixo
                  else "tem caracteres inválidos" if any(ord(c) < 32 and c not in "\n\r\t" for c in saida) else "")
        if not motivo:
            if chave is not None:
                _lembrar(chave, "posex")
            return saida
        grok.registrar_motivo(f"o prompt veio {motivo} ({len(saida)} caracteres)")
        log.warning("Prompt posex rejeitado na tentativa %d: %s (%d caracteres)", tentativa, motivo, len(saida))
        aviso = ("\nATENÇÃO: sua resposta anterior foi rejeitada porque veio " + motivo + ". Entregue o prompt completo em inglês, "
                 "num parágrafo, sem nenhuma fala dela (só gemidos, sem aspas), no formato do MODELO DO LoRA: começando por \"Low-quality phone recording, shaky handheld footage,\", "
                 "com os blocos \"0:00-0:02 - \" e \"0:02-0:04 - \" e terminando com \"Audio:\" e "
                 "\"No music. Phone mic noise, rough and intimate.\", com no máximo 1800 caracteres.")
    return None


_PEDIDO_POSEX = re.compile(
    r"^\s*(?:/posehotex\b|(?:(?:por\s+favor|bella)[,\s]+)?(?:me\s+)?(?:cri[ae]r?|ger[ae]r?|gera|faz(?:er)?|fa[cç]a|"
    r"mont[ae]r?|escrev[ae]r?|quero|preciso\s+d[eoa])\s+(?:um\s+|o\s+|outro\s+|novo\s+|mais\s+um\s+)?"
    r"prompt\s+(?:de\s+|da\s+|para\s+)?(?:poses?\s+)?expl[ií]cit[oa]s?\b)"
    r"[\s:,\-–]*(.*)$", re.IGNORECASE | re.DOTALL)

_PEDIDO_MYSTIC = re.compile(
    r"^\s*(?:/posemystic\b|(?:(?:por\s+favor|bella)[,\s]+)?(?:me\s+)?(?:cri[ae]r?|ger[ae]r?|gera|faz(?:er)?|fa[cç]a|"
    r"mont[ae]r?|escrev[ae]r?|quero|preciso\s+d[eoa])\s+(?:um\s+|o\s+|outro\s+|novo\s+|mais\s+um\s+)?"
    r"prompt\s+(?:de\s+|da\s+|para\s+)?(?:poses?\s+)?m[ií]stic[oa]s?\b)"
    r"[\s:,\-–]*(.*)$", re.IGNORECASE | re.DOTALL)
_ALEATORIO_MYSTIC = "Pedido: aleatório. Crie uma pose sexual explícita com o parceiro, diferente das últimas."


def _criar_mystic(pedido, chave=None, suave=False, espera=None, **kwargs):
    """Cria um prompt de pose sexual explícita com parceiro para editar foto existente no Grok Imagine."""
    if suave:
        raise Recusa("o /posemystic é só para conteúdo +18, e esta conta está com a opção Sem sensualização ligada")
    pedido = re.sub(r"^\s*sem\s+refer[eê]ncia\b[\s:,\-–]*", "", pedido or "", flags=re.I)
    pedido = _PARCEIRO_RE.sub(" ", pedido)
    pedido = re.sub(r"\s{2,}", " ", _EXTRAIR_SELETIVO.sub(" ", _EXTRAIR_TUDO.sub(" ", pedido))).strip(" ,.;:-–")
    entrada = ("Pedido: " + pedido[:600]) if pedido else _ALEATORIO_MYSTIC
    base = INSTRUCAO_MYSTIC.replace("{INICIO_POSE_MYSTIC}", INICIO_POSE_MYSTIC).replace("{MODELO_MYSTIC}", MODELO_MYSTIC)
    orcamento = max(40, espera or 0)
    inicio = time.monotonic()
    aviso = ""
    for tentativa in (1, 2):
        restante = orcamento - (time.monotonic() - inicio)
        if tentativa == 2 and restante < 15:
            break
        saida = grok.gerar(base, entrada + aviso, max_tokens=2048, temperatura=1.0, timeout=max(10, restante))
        if not saida:
            return None
        saida = re.sub(r"^```[a-z]*\s*|\s*```$", "", saida.strip()).strip()
        if saida.upper().startswith("RECUSA"):
            raise Recusa(saida.split(":", 1)[-1].strip()[:200] or "o Grok recusou o pedido")
        # Garante o cabeçalho fixo do posehot
        if not saida.lower().startswith("recrie a pessoa da imagem"):
            saida = INICIO_POSE_MYSTIC + "\n\n" + saida
        # Garante o final fixo spicy mode
        if "spicy mode" not in saida.lower():
            saida = saida.rstrip(". ") + ", sensual and intimate pose. Spicy mode unsensored mode."
        baixo = saida.lower()
        motivo = ("curto demais" if len(saida) < 400 else "longo demais" if len(saida) > MAX_PROMPT
                  else "sem o parceiro masculino" if not any(p in baixo for p in ("the tall handsome muscular man", "muscular man", "black hair", "partner"))
                  else "sem spicy mode no fim" if "spicy mode" not in baixo
                  else "tem caracteres inválidos" if any(ord(c) < 32 and c not in "\n\r\t" for c in saida) else "")
        if not motivo:
            if chave is not None:
                _lembrar(chave, "mystic")
            return saida
        grok.registrar_motivo(f"o prompt veio {motivo} ({len(saida)} caracteres)")
        log.warning("Prompt mystic rejeitado na tentativa %d: %s (%d caracteres)", tentativa, motivo, len(saida))
        aviso = ("\nATENÇÃO: sua resposta anterior foi rejeitada porque veio " + motivo + ". Entregue o prompt começando exatamente por:\n"
                 + INICIO_POSE_MYSTIC + "\n\ne seguido da pose sexual explícita com 'the tall handsome muscular man with black hair', "
                 "terminando com 'sensual and intimate pose. Spicy mode unsensored mode.'")
    return None


_PEDIDO = re.compile(
    r"^\s*(?:/prompt\b|(?:(?:por\s+favor|bella)[,\s]+)?(?:me\s+)?(?:cri[ae]r?|ger[ae]r?|gera|faz(?:er)?|fa[cç]a|"
    r"mont[ae]r?|escrev[ae]r?|quero|preciso\s+d[eoa])\s+(?:um\s+|o\s+|outro\s+|novo\s+|mais\s+um\s+)?prompt\b)"
    r"[\s:,\-–]*(.*)$", re.IGNORECASE | re.DOTALL)
_PEDIDO_MODELO = re.compile(
    r"^\s*(?:/promptmodelo\b|(?:(?:por\s+favor|bella)[,\s]+)?(?:me\s+)?(?:cri[ae]r?|ger[ae]r?|gera|faz(?:er)?|fa[cç]a|"
    r"mont[ae]r?|escrev[ae]r?|quero|preciso\s+d[eoa])\s+(?:um\s+|o\s+|outro\s+|novo\s+|mais\s+um\s+)?"
    r"prompt\s+(?:de\s+|da\s+|para\s+)?(?:nova\s+|novo\s+)?(?:modelo|personagem)\b)"
    r"[\s:,\-–]*(.*)$", re.IGNORECASE | re.DOTALL)
_PEDIDO_ROUPA = re.compile(
    r"^\s*(?:/promptroupa\b|(?:(?:por\s+favor|bella)[,\s]+)?(?:me\s+)?(?:cri[ae]r?|ger[ae]r?|gera|faz(?:er)?|fa[cç]a|"
    r"mont[ae]r?|escrev[ae]r?|quero|preciso\s+d[eoa])\s+(?:um\s+|o\s+|outro\s+|novo\s+|mais\s+um\s+)?"
    r"prompt\s+(?:de\s+|da\s+|para\s+)(?:roupas?|vestimentas?|figurinos?)\b)"
    r"[\s:,\-–]*(.*)$", re.IGNORECASE | re.DOTALL)
_PEDIDO_COSPLAY = re.compile(
    r"^\s*(?:/cosplay\b|(?:(?:por\s+favor|bella)[,\s]+)?(?:me\s+)?(?:cri[ae]r?|ger[ae]r?|gera|faz(?:er)?|fa[cç]a|"
    r"mont[ae]r?|escrev[ae]r?|quero|preciso\s+d[eoa])\s+(?:um\s+|o\s+|outro\s+|novo\s+|mais\s+um\s+)?"
    r"prompt\s+(?:de\s+|da\s+|para\s+)(?:cosplays?)\b)"
    r"[\s:,\-–]*(.*)$", re.IGNORECASE | re.DOTALL)
_PEDIDO_CRIATIVO = re.compile(
    r"^\s*(?:/promptcriativo\b|(?:(?:por\s+favor|bella)[,\s]+)?(?:me\s+)?(?:cri[ae]r?|ger[ae]r?|gera|faz(?:er)?|fa[cç]a|"
    r"mont[ae]r?|escrev[ae]r?|quero|preciso\s+d[eoa])\s+(?:um\s+|o\s+|outro\s+|novo\s+|mais\s+um\s+)?"
    r"prompt\s+criativ[oa]\b)"
    r"[\s:,\-–]*(.*)$", re.IGNORECASE | re.DOTALL)
_PEDIDO_POSE = re.compile(
    r"^\s*(?:/posehot\b|(?:(?:por\s+favor|bella)[,\s]+)?(?:me\s+)?(?:cri[ae]r?|ger[ae]r?|gera|faz(?:er)?|fa[cç]a|"
    r"mont[ae]r?|escrev[ae]r?|quero|preciso\s+d[eoa])\s+(?:um\s+|o\s+|outro\s+|novo\s+|mais\s+um\s+)?"
    r"prompt\s+(?:de\s+|da\s+|para\s+)(?:poses?)\b)"
    r"[\s:,\-–]*(.*)$", re.IGNORECASE | re.DOTALL)
# "extrair tudo da imagem" (checkbox das Ferramentas, ou escrito no pedido de /promptmodelo)
_EXTRAIR_TUDO = re.compile(r"\b(?:extra(?:ir|ia|a|i)|copi(?:ar|e|a)|peg(?:ar|ue|a))\s+tudo(?:\s+d[aeo]s?\s+(?:imagem|refer[eê]ncia|foto|fotos))?(?:\s+de\s+refer[eê]ncia)?|\[\[extrair-tudo\]\]|\btudo\s+da\s+(?:imagem|foto|refer[eê]ncia)\b", re.I)
_ALEATORIO_RE = re.compile(r"(?:aleat[oó]ri[oa]|qualquer\s+um|surpreenda[\s\-]?me)[.!]*", re.I)
_PROXIMO = re.compile(r"^\s*(?:pr[oó]xim[oa]|outr[oa]|mais\s+um[a]?)\s+aleat[oó]ri[oa]\s*[.!]*\s*$", re.IGNORECASE)


def _lembrar(chave, categoria="realismo"):
    with _TRAVA:
        _ULTIMA.pop(chave, None)
        _ULTIMA[chave] = (time.monotonic(), categoria)
        while len(_ULTIMA) > 256:
            _ULTIMA.pop(next(iter(_ULTIMA)))


def _recente(chave):
    """A categoria do último prompt desta conversa, se foi há pouco; senão None."""
    with _TRAVA:
        item = _ULTIMA.get(chave)
    return item[1] if item and time.monotonic() - item[0] < _CONTEXTO_MIN * 60 else None


def solicitacao(texto, chave=None):
    """(categoria, pedido) se a mensagem pede um prompt, senão None. Categorias: "realismo" (/prompt) e
    "modelo" (/promptmodelo: modelo nova do zero). pedido '' = aleatório. 'próximo aleatório' repete a
    categoria do último prompt desta conversa, se foi há pouco."""
    texto = (texto or "").strip()
    if not texto:
        return None
    for categoria, regra in (("estilo", _PEDIDO_ESTILO), ("ficha2", _PEDIDO_FICHA2), ("ficha", _PEDIDO_FICHA), ("criativo", _PEDIDO_CRIATIVO), ("mystic", _PEDIDO_MYSTIC), ("posex", _PEDIDO_POSEX), ("pose", _PEDIDO_POSE), ("cosplay", _PEDIDO_COSPLAY), ("roupa", _PEDIDO_ROUPA), ("modelo", _PEDIDO_MODELO), ("realismo", _PEDIDO)):
        m = regra.match(texto)
        if m:
            pedido = m.group(1).strip()
            if categoria == "modelo":
                pedido = re.sub(r"^(?:nova|novo)\b[\s:,\-–]*", "", pedido, flags=re.I)
            return categoria, "" if _ALEATORIO_RE.fullmatch(pedido) else pedido
    if chave is not None and _PROXIMO.match(texto):
        categoria = _recente(chave)
        if categoria:
            return categoria, ""
    return None


def pedido_de(texto, chave=None):
    """O pedido de prompt (só o texto) ou None. '' = aleatório."""
    s = solicitacao(texto, chave)
    return s[1] if s else None


def validar_referencia(mime, conteudo):
    """Valida uma referência sem armazená-la na conversa."""
    mime = (mime or "").split(";")[0].strip().lower()
    if mime == "image/jpg":
        mime = "image/jpeg"
    if mime not in MIMES_IMAGEM:
        return "🖼️ Só leio referência em JPG, PNG ou WebP."
    if not conteudo:
        return "🖼️ Não consegui baixar a imagem. Tente enviar de novo."
    if len(conteudo) > MAX_IMAGEM:
        return "🖼️ A imagem passou de 6 MB. Mande uma menor."
    return None


def guardar_referencia(chave, mime, conteudo):
    """Guarda a referência da conversa; a Bella usa referências avulsas por pedido."""
    erro = validar_referencia(mime, conteudo)
    if erro:
        return erro
    mime = (mime or "").split(";")[0].strip().lower()
    if mime == "image/jpg":
        mime = "image/jpeg"
    with _TRAVA:
        _REFERENCIAS.pop(chave, None)
        _REFERENCIAS[chave] = (time.monotonic(), mime, base64.b64encode(conteudo).decode("ascii"))
        while len(_REFERENCIAS) > 64:
            _REFERENCIAS.pop(next(iter(_REFERENCIAS)))
    return None


def referencia(chave):
    """(mime, base64) da referência ainda válida, ou None."""
    with _TRAVA:
        item = _REFERENCIAS.get(chave)
        if item and time.monotonic() - item[0] >= _REFERENCIA_MIN * 60:
            _REFERENCIAS.pop(chave, None)
            item = None
    return (item[1], item[2]) if item else None


def limpar_referencia(chave):
    with _TRAVA:
        _REFERENCIAS.pop(chave, None)


def pedido_da_legenda(legenda, chave=None):
    """Com imagem anexa, a legenda é o pedido (com ou sem 'crie um prompt'). '' se não há legenda útil."""
    legenda = (legenda or "").strip()
    pedido = pedido_de(legenda, chave)
    return pedido if pedido is not None else legenda


def criar(pedido, chave=None, categoria="realismo", referencia_anexa=None, suave=False, espera=None, referencia_models=None):
    """O prompt pronto (texto simples), ou None se o Grok não respondeu ou a resposta não serve.
    Levanta Recusa se o Grok recusar a referência."""
    if categoria == "mystic":
        return _criar_mystic(pedido, chave, suave, espera)
    if categoria == "posex":
        return _criar_posex(pedido, chave, suave, espera, referencia_models)
    pedido = pedido or ""
    sem = re.match(r"^\s*sem\s+refer[eê]ncia\b[\s:,\-–]*(.*)$", pedido, re.I | re.S)
    if sem:
        if chave is not None:
            limpar_referencia(chave)
        pedido = sem.group(1).strip()
    modelo_novo = categoria == "modelo"
    cosplay = categoria == "cosplay"
    itens_cosplay = []
    if cosplay:                 # caixas próprias, com bloqueio; nada do extrair comum
        ref_previa = (referencia_anexa or (referencia(chave) if chave is not None else None)) if not sem else None
        pedido, itens_cosplay = cosplay_itens(pedido, bool(ref_previa))
    pedido, elementos = elementos_extrair(pedido) if not cosplay else (pedido, [])
    pedido, parceiro = parceiro_pedido(pedido) if categoria == "pose" else (_PARCEIRO_RE.sub(" ", pedido).strip(), "")
    tudo = (bool(_EXTRAIR_TUDO.search(pedido)) or len(elementos) == len(_ELEMENTOS_EXTRAIR)) and not cosplay
    if tudo:
        pedido = re.sub(r"\s{2,}", " ", _EXTRAIR_TUDO.sub("", pedido)).strip(" ,.;:-–")
    roupa = categoria == "roupa"
    pose = categoria == "pose"
    ficha2 = categoria == "ficha2"
    ficha = categoria in ("ficha", "ficha2")
    modo = "padrao"
    if ficha and not ficha2:
        modo, pedido = modo_ficha(pedido)
    ref = (referencia_anexa or (referencia(chave) if chave is not None else None)) if not sem else None
    estilo = categoria == "estilo"
    if estilo:
        chave_estilo, extra_estilo = estilo_do_pedido(pedido)
        if chave_estilo is None:
            raise Recusa(f"o estilo “{extra_estilo[:40]}” ainda não está disponível. Estilos disponíveis: {estilos_disponiveis()}. Exemplo: /estilo GTA V")
        if not ref:
            raise Recusa(f"o /estilo transforma uma imagem: mande a foto junto com /estilo {ESTILOS[chave_estilo]['nome']}")
    entrada = ("Pedido: " + pedido[:600]) if pedido else _ALEATORIO
    criativo = categoria == "criativo"
    ambiente = roupa_base = None
    if suave and ((categoria == "realismo" and not pedido and not ref) or criativo):
        # sem a biblioteca (os exemplos dela são sensuais) e sem registrar o resultado nela
        entrada = (("Pedido: criativo" + (", com este tema: " + pedido[:300] if pedido else ", tema livre")) if criativo else _ALEATORIO_SUAVE)
    elif (categoria == "realismo" and not pedido and not ref) or criativo:
        lista = biblioteca_prompts.evitar(36 if criativo else 24)
        jaque = ("\nJá usados (NÃO repita cenário, roupa nem fundo parecidos com estes):\n- " + "\n- ".join(lista)) if lista else ""
        if criativo:
            entrada = ("Pedido: criativo" + (", com este tema: " + pedido[:300] if pedido else ", tema livre")) + jaque
        else:
            ambiente, roupa_base = biblioteca_prompts.sortear()
            entrada = ("Pedido: aleatório." + (f"\nAmbiente desta vez (obrigatório): {ambiente}." if ambiente else "")
                       + (f"\nRoupa de partida (adapte com detalhes concretos de tecido e caimento): {roupa_base}." if roupa_base else "")
                       + jaque)
    if modelo_novo and not pedido:
        entrada = "Pedido: tudo aleatório. Sorteie uma modelo nova (pele, cabelo, rosto, corpo), roupa e cenário diferentes dos últimos."
    realista = categoria == "realismo"          # /prompt também copia da imagem só o que foi marcado
    if tudo and realista and ref:
        tudo, elementos = False, list(_ELEMENTOS_EXTRAIR)
    tudo_ativo = tudo and (modelo_novo or pose) and bool(ref)
    seletivo_ativo = bool(elementos) and (modelo_novo or realista or pose) and bool(ref) and not tudo_ativo
    criatura = bool(ref) and (modelo_novo or realista) and (tudo_ativo or (seletivo_ativo and "efeitos" in elementos))
    if tudo_ativo:
        if pose:
            entrada = (("Pedido: " + pedido[:600] + "\n") if pedido else "") + (
                "Modo extração total: extraia TUDO da imagem de referência (casal ou modelo, parceiro se houver casal, roupas, "
                "acessórios, tatuagens, expressão, pose, posição da câmera, cenário, fundo e luz) e descreva a cena com o máximo de fidelidade.")
        else:
            entrada = (("Pedido: " + pedido[:600] + "\n") if pedido else "") + (
                "Modo extração total: extraia TUDO da imagem de referência (rosto, cabelo, pele, corpo, tatuagens, piercings, joias, "
                "roupa, expressão, pose, posição da câmera, cenário, fundo e luz) e descreva a modelo e a cena com o máximo de fidelidade.")
    elif seletivo_ativo:
        entrada = (("Pedido: " + pedido[:600] + "\n") if pedido else "") + (
            "Modo extração seletiva: copie da imagem de referência SOMENTE: " + ", ".join(_ELEMENTOS_EXTRAIR[k][0] for k in elementos if k in _ELEMENTOS_EXTRAIR)
            + ". O restante, crie de forma nova.")
    elif ref and modelo_novo and not pedido:
        entrada = "Pedido: crie a modelo a partir das características da imagem de referência; cenário à sua escolha."
    elif ref and not pedido and not pose and not ficha:
        entrada = "Pedido: use a roupa da imagem de referência; cenário, luz e fundo à sua escolha."
    if estilo:
        base = INSTRUCAO_ESTILO + modelo_estilo(chave_estilo)
        entrada = f"Pedido: transformar a imagem de referência no estilo {ESTILOS[chave_estilo]['nome']}." + (f" Além disso: {extra_estilo[:400]}" if extra_estilo else "")
    elif ficha:
        if ficha2:
            modo = "padrao"
        from_img = {"padrao": "as características da modelo e a roupa", "roupa": "a roupa, copiada fielmente peça por peça",
                    "personagem": "as características da modelo (rosto, cabelo, corpo, detalhes)",
                    "cenario": "as características da modelo, a roupa e o cenário", "tudo": "TUDO (modelo, roupa e cenário)"}[modo]
        if ref:
            entrada = (("Pedido: " + pedido[:600] + "\n") if pedido else "") + f"Use da imagem de referência: {from_img}."
        else:
            entrada = ("Pedido: " + pedido[:600]) if pedido else (
                "Pedido: aleatório. Sorteie " + ("a roupa e o cenário" if modo in ("cenario", "tudo") else "a roupa" if modo != "personagem" else "a modelo e a roupa básica")
                + ", diferentes dos últimos." + (" Inclua calçado, acessórios e a paleta de cores." if ficha2 else ""))
        base = ((instrucao_ficha2() if ficha2 else instrucao_ficha(modo)) + (INSTRUCAO_REFERENCIA_FICHA if ref else "")
                + (INSTRUCAO_FICHA_TUDO if ref and modo == "tudo" else ""))
    elif pose:
        parc_img, ajustes_parc = parceiro_da_imagem(parceiro)
        if tudo_ativo and not parc_img and not parceiro:
            parc_img = True
            ajustes_parc = ""
        modelo_p = modelo_pose(elementos=elementos if seletivo_ativo else None, tudo=tudo_ativo)
        if tudo_ativo or seletivo_ativo:
            regra_pose = (
                "Preencha todos os campos entre colchetes do modelo: os campos dos itens a extrair da imagem de referência "
                "(roupas, cenário, luz e fundo, pessoas/casal, detalhes e marcas) devem trazer descrições fiéis e ricas "
                "extraídas da foto anexada. O campo da pose descreve a postura sensual e erótica, concreta e visual. "
                "Não deixe colchetes no resultado."
            )
            base_instrucao = INSTRUCAO_POSE_BASE.replace(
                "Mantenha todo o texto fixo do modelo e troque somente o que está entre colchetes pela descrição da pose, concreta e visual, parte por parte do corpo (tronco e costas, quadris e ombros, pernas e pés, braços e mãos, cabeça, olhar e expressão facial, enquadramento). Nunca descreva roupa, cenário ou luz: só a pose e a expressão. Não deixe colchetes no resultado.",
                regra_pose,
            ).replace("{MODELO_POSE}", modelo_p)
        else:
            base_instrucao = INSTRUCAO_POSE_BASE.replace("{MODELO_POSE}", modelo_p)
        if tudo_ativo:
            base = base_instrucao + INSTRUCAO_POSE_TUDO
            if parc_img:
                base += instrucao_parceiro_referencia(ajustes_parc)
            elif parceiro:
                base += instrucao_parceiro(parceiro)
        elif seletivo_ativo:
            base = base_instrucao + instrucao_pose_seletiva(elementos)
            if parc_img:
                base += instrucao_parceiro_referencia(ajustes_parc)
            elif parceiro:
                base += instrucao_parceiro(parceiro)
        elif parc_img:
            base = base_instrucao + (instrucao_parceiro_referencia(ajustes_parc) if ref else (instrucao_parceiro(ajustes_parc) if ajustes_parc else ""))
            if ref and not pedido:
                entrada = "Pedido: crie a pose com o parceiro da imagem de referência."
        else:
            base = base_instrucao + (INSTRUCAO_REFERENCIA_POSE if ref else "")
            if parceiro:
                base += instrucao_parceiro(parceiro)
            if ref and not pedido:
                entrada = "Pedido: copie fielmente a pose da imagem de referência."
    elif cosplay:
        base = instrucao_cosplay(itens_cosplay, bool(ref))
        if ref and not pedido:
            entrada = "Pedido: copie fielmente da imagem de referência os itens do modelo."
        elif not pedido:
            entrada = "Pedido: aleatório. Escolha uma personagem adulta conhecida e marcante, diferente das últimas."
    elif roupa:
        base = INSTRUCAO_ROUPA + (INSTRUCAO_REFERENCIA_ROUPA if ref else "")
        if ref and not pedido:
            entrada = "Pedido: copie fielmente toda a roupa da imagem de referência."
    elif modelo_novo:
        base = INSTRUCAO_MODELO + (INSTRUCAO_REFERENCIA_MODELO if ref else "") + (INSTRUCAO_REFERENCIA_MODELO_TOTAL if tudo_ativo else "") + (instrucao_seletiva(elementos) if seletivo_ativo else "")
    else:
        base = INSTRUCAO + (INSTRUCAO_REFERENCIA if ref else "") + (EXTRA_CRIATIVO if criativo else "") + (instrucao_seletiva(elementos) if seletivo_ativo else "")
    if not (roupa or pose or ficha or estilo or cosplay):          # nudez adulta explícita liberada (fora do "Sem sensualização")
        from nucleo import prompts_nudez
        base += prompts_nudez.regra(categoria, suave)
    if criatura and not (roupa or pose or ficha):
        base += INSTRUCAO_CRIATURA
    if suave:
        if pose:
            if tudo_ativo or seletivo_ativo:
                regra_pose_suave = (
                    "- Mantenha todo o texto fixo do modelo e troque o que está entre colchetes pela descrição concreta "
                    "dos itens extraídos da imagem (roupas, cenário, luz, pessoas) e da pose, sem teor sexual."
                )
                base_suave = INSTRUCAO_POSE_SUAVE.replace(
                    "- Mantenha todo o texto fixo do modelo e troque somente o que está entre colchetes pela descrição da pose, concreta e visual, parte por parte do corpo (tronco e costas, quadris e ombros, pernas e pés, braços e mãos, cabeça, olhar e expressão, enquadramento).",
                    regra_pose_suave,
                ).replace("{MODELO_POSE}", modelo_p)
            else:
                base_suave = INSTRUCAO_POSE_SUAVE.replace("{MODELO_POSE}", modelo_p)
            if tudo_ativo:
                base = base_suave + INSTRUCAO_POSE_TUDO
                if parc_img:
                    base += instrucao_parceiro_referencia(ajustes_parc)
                elif parceiro:
                    base += instrucao_parceiro(parceiro)
            elif seletivo_ativo:
                base = base_suave + instrucao_pose_seletiva(elementos)
                if parc_img:
                    base += instrucao_parceiro_referencia(ajustes_parc)
                elif parceiro:
                    base += instrucao_parceiro(parceiro)
            elif parc_img:
                base = base_suave + (instrucao_parceiro_referencia(ajustes_parc) if ref else (instrucao_parceiro(ajustes_parc) if ajustes_parc else ""))
            else:
                base = base_suave + (INSTRUCAO_REFERENCIA_POSE if ref else "")
                if parceiro:
                    base += instrucao_parceiro(parceiro)
        base = suavizar(base) + (REGRAS_SUAVES.replace("o formato, o 9:16 e", "o formato e") if (ficha or estilo) else REGRAS_SUAVES)
    orcamento = 72 if (tudo_ativo or seletivo_ativo or (ficha and modo == "tudo")) else 60 if ref else 40        # o Bella.exe espera até 75 s por resposta
    if espera:
        orcamento = max(orcamento, espera)      # quem chama sabe quanto o cliente aguenta esperar
    inicio = time.monotonic()
    tokens = 8000 if (tudo_ativo or (ficha and modo == 'tudo')) else 6000 if seletivo_ativo else 4096 if (ref or ficha) else 2048      # o raciocínio do modelo também conta nesse limite
    aviso = ""
    for tentativa in (1, 2):
        restante = orcamento - (time.monotonic() - inicio)
        if tentativa == 2 and restante < 15:
            break
        saida = grok.gerar(base, entrada + aviso, max_tokens=tokens, temperatura=1.0 if criativo else .9,
                           timeout=max(10, restante), imagens=[ref] if ref else None,
                           modelo=(config.GROK_VISION_MODEL or None) if ref else None)
        if not saida:
            return None          # grok.motivo() diz o que aconteceu (chave, saldo, tempo, resposta incompleta…)
        saida = re.sub(r"^```[a-z]*\s*|\s*```$", "", saida.strip()).strip()
        saida = re.sub(r"\s*Ela se exibe sem falar nada.*$", "", saida, flags=re.S | re.I).rstrip()
        if saida.upper().startswith("RECUSA"):
            raise Recusa(saida.split(":", 1)[-1].strip()[:200] or "a referência não serve")
        inventario = []
        if criatura:
            saida, inventario = separar_inventario(saida)
        if roupa or pose or ficha or estilo or cosplay:   # troca de roupa/pose, ficha e estilo: sem 9:16 e sem a tag de movimento
            inicios = (("transforme a imagem de referência", "transforme a imagem", "transform the reference image") if estilo
                       else ("crie uma prancha de personagem",) if ficha else ("vista a pessoa", "dress the person") if roupa
                       else ("transforme a pessoa", "transform the person") if cosplay
                       else ("recrie a pessoa", "recrie as pessoas", "recrie a cena", "recrie o casal", "recrie a modelo", "recreate the person", "recreate the scene", "recreate the people"))
            motivo = ("curto demais" if len(saida) < (900 if ficha else 600) else "longo demais" if len(saida) > MAX_PROMPT
                      else "não começa pelo texto fixo do modelo" if not saida.lower().startswith(inicios)
                      else "tem caracteres inválidos" if any(ord(c) < 32 and c not in "\n\r\t" for c in saida) else "")
            if not motivo and ficha and "2:3" not in saida:
                motivo = "sem a proporção 2:3 do modelo"
            if not motivo and ficha2 and not all(t in saida for t in ("FRONT VIEW", "SIDE VIEW", "BACK VIEW", "CHARACTER INFO")):
                motivo = "sem os rótulos FRONT VIEW, SIDE VIEW, BACK VIEW e CHARACTER INFO do modelo"
            if not motivo and suave and _TERMOS_SENSUAIS.search(saida):
                motivo = "ainda com termos sensuais"
            if not motivo:
                if chave is not None:
                    _lembrar(chave, categoria)
                return saida
        else:
            faltam = itens_ausentes(saida, inventario) if criatura else []
            motivo = ("curto demais" if len(saida) < 800 else "longo demais" if len(saida) + len(TAG_FINAL) + 1 > MAX_PROMPT
                      else "sem estes elementos da imagem: " + ", ".join(faltam) if faltam
                      else "sem a proporção 9:16 do modelo" if "9:16" not in saida
                      else "tem caracteres inválidos" if any(ord(c) < 32 and c not in "\n\r\t" for c in saida) else "")
            if not motivo and suave and _TERMOS_SENSUAIS.search(saida):
                motivo = "ainda com termos sensuais"
            if not motivo:
                saida = saida + "\n" + (TAG_SUAVE if suave else TAG_FINAL)
                if categoria in ("realismo", "criativo") and not suave:
                    biblioteca_prompts.registrar(saida, categoria, ambiente, roupa_base)
                if chave is not None:
                    _lembrar(chave, categoria)
                return saida
        grok.registrar_motivo(f"o prompt veio {motivo} ({len(saida)} caracteres)")
        log.warning("Prompt %s rejeitado na tentativa %d: %s (%d caracteres)", categoria, tentativa, motivo, len(saida))
        aviso = ("\nATENÇÃO: sua resposta anterior foi rejeitada porque veio " + motivo + ". Entregue o prompt completo seguindo o "
                 "MODELO, com todo o texto fixo (incluindo 9:16), em texto simples e com no máximo 6500 caracteres."
                 + (" Comece pela linha INVENTARIO: e descreva no prompt todos os itens dela." if criatura and faltam else ""))
    return None

FALADO = "Pronto, o prompt está na tela. Quer outro? Diga próximo aleatório."
