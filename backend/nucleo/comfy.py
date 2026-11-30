# -*- coding: utf-8 -*-
"""Modo ComfyUI: os prompts de imagem da Bella saem em inglês, no vocabulário que funciona no ComfyUI.

Liga e desliga por conta (`contas.prompt_comfy`), vale para a Bella.exe, o WhatsApp e o Telegram:
`/comfymode` alterna; `/comfymode ligar|desligar|status`. Na Bella.exe, a caixa "Versão ComfyUI" manda o mesmo comando.

O prompt continua sendo criado do jeito normal (referência, extração, parceiro, validação); depois uma segunda
chamada converte o texto pronto para a versão ComfyUI (positivo + negative prompt). /posehotex e /posemystic já
saem em inglês no formato próprio e não são convertidos.
"""
import logging
import re
import time
import unicodedata

log = logging.getLogger("solobot.comfy")

CATEGORIAS = {"realismo", "modelo", "roupa", "cosplay", "pose", "criativo", "ficha", "ficha2", "estilo"}
MAX_TEXTO = 7000

INSTRUCAO = """Você converte prompts de imagem para o ComfyUI (Stable Diffusion XL, Flux e modelos parecidos).
Recebe um prompt pronto, escrito em português para outro gerador, e devolve a versão ComfyUI em INGLÊS.

FORMATO DA RESPOSTA (só isto, sem títulos, markdown, aspas ou comentários):
<prompt positivo em inglês, num único parágrafo>

Negative prompt: <termos em inglês separados por vírgula>

PROMPT POSITIVO
- Comece pelo tipo de imagem e o sujeito principal (ex.: "photorealistic full body photo of an adult woman, ..."), depois
  aparência, roupa, pose e expressão, cenário, luz, câmera e enquadramento e, no fim, os termos de qualidade.
- Trechos curtos separados por vírgula, no vocabulário em inglês que os modelos do ComfyUI entendem bem:
  plano (full body shot, medium shot, close-up portrait, cowboy shot), ângulo (eye level, low angle, high angle,
  from behind, over-the-shoulder), lente e foco (85mm lens, 35mm, f/1.8, shallow depth of field, bokeh),
  luz (soft natural window light, golden hour, rim light, softbox lighting, neon glow, hard flash),
  textura (detailed skin texture, visible pores, fabric texture) e qualidade (RAW photo, photorealistic, ultra detailed,
  sharp focus, film grain).
- Se o original pede um estilo de arte (anime, GTA, pintura, 3D...), use os termos desse estilo no lugar de
  photorealistic e RAW photo.
- Mantenha TODOS os detalhes concretos do original: traços físicos, cabelo, pele, tatuagens, pintas, piercings e joias;
  cada peça de roupa com cor, tecido e caimento; a pose parte por parte; cenário, objetos e luz. Escreva a proporção
  do original em termos de composição (ex.: "vertical 9:16 composition", "2:3 aspect ratio").
- Mantenha o mesmo nível de conteúdo do original: não acrescente nem retire sensualidade ou nudez.
- Tire o que é instrução para outro gerador e não descrição visual: "recrie a pessoa da imagem de referência",
  "use a imagem anexa", "Spicy mode", frases sobre movimento, câmera parada ou "sem parecer uma IA". Quando o original
  manda manter a pessoa, a roupa ou a pose da imagem de referência, escreva uma vez "same woman as the reference image"
  (ou "same outfit as the reference image", "same pose as the reference image") e descreva o resto normalmente.
- Character sheets: mantenha a estrutura de vistas e rótulos do original (FRONT VIEW, SIDE VIEW, BACK VIEW,
  CHARACTER INFO e os demais), tudo em inglês.
- Pessoas sempre adultas: escreva "adult woman" e "adult man" (ou "woman" e "man"). NUNCA use girl, boy, teen, young,
  kid, child, schoolgirl nem idade abaixo de 25 anos.
- Sem pesos como (palavra:1.3) e sem nomes de LoRA ou de checkpoint.

NEGATIVE PROMPT
- Termos curtos separados por vírgula com os defeitos comuns: blurry, lowres, bad anatomy, deformed hands,
  extra fingers, missing fingers, extra limbs, distorted face, asymmetrical eyes, watermark, text, logo, signature,
  jpeg artifacts, oversaturated, plastic skin. Em foto realista, acrescente cartoon, anime, 3d render, painting.
- Não cite pessoas nem idades no negative prompt.

Tamanho total: até 4500 caracteres. Entregue só o resultado."""

_MENORES = re.compile(
    r"\b(?:girls?|boys?|teens?|teenagers?|teenage|kids?|child(?:ren)?|minors?|underage|schoolgirls?|schoolboys?|"
    r"loli\w*|shota\w*|bab(?:y|ies)|youngsters?|juvenile)\b|\b(?:[0-9]|1[0-9]|2[0-4])\s*[- ]?(?:years?[- ]old|y\.?o\.?)\b",
    re.I)
# Palavras de português que quase nunca aparecem num prompt em inglês: mais de 3 indica tradução incompleta.
_PORTUGUES = re.compile(r"\b(?:de|da|das|dos|com|uma|ela|ele|seu|sua|para|pele|cabelo|olhar|fundo|roupa|"
                        r"cenário|cenario|luz|não|nao|está|esta|são|sao|pela|pelo|entre|sobre)\b", re.I)
_TAGS_FIXAS = re.compile(r"\n*(?:Ela se exibe sem falar nada|Ela fica sem falar nada)[^\n]*$", re.I)


def _sem_acento(texto: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", texto) if not unicodedata.combining(c))


def ligado(conta) -> bool:
    return bool(getattr(conta, "prompt_comfy", False))


def alternar(db, conta, argumento: str = "") -> str:
    """Trata /comfymode [ligar|desligar|status] e devolve a mensagem para o usuário."""
    arg = _sem_acento((argumento or "").strip().lower())
    atual = ligado(conta)
    if arg in ("status", "estado", "?", "ver"):
        novo = atual
    elif arg == "":
        novo = not atual
    elif arg in ("ligar", "liga", "on", "ligado", "ativar", "ativa", "sim", "1"):
        novo = True
    elif arg in ("desligar", "desliga", "off", "desligado", "desativar", "desativa", "nao", "0"):
        novo = False
    else:
        return "Use `/comfymode` para alternar, ou `/comfymode ligar`, `/comfymode desligar` e `/comfymode status`."
    if novo != atual:
        conta.prompt_comfy = novo
        db.commit()
    if novo:
        return ("🧩 Modo ComfyUI *ligado*: os prompts de imagem saem em inglês, com termos de ComfyUI e negative prompt, "
                "e vão para a seção ComfyUI do Solo Prompts. /posehotex e /posemystic continuam no formato próprio. "
                "Desligue com `/comfymode desligar`.")
    return "🧩 Modo ComfyUI *desligado*: os prompts voltam ao formato normal. Ligue com `/comfymode ligar`."


def _limpar(saida: str) -> str:
    saida = re.sub(r"^```[a-z]*\s*|\s*```$", "", (saida or "").strip()).strip()
    saida = re.sub(r"^(?:positive prompt|prompt)\s*:\s*", "", saida, flags=re.I)
    saida = re.sub(r"\s*\n\s*negative prompt\s*:\s*", "\n\nNegative prompt: ", saida, flags=re.I)
    return saida.strip()


def _motivo(saida: str) -> str:
    if "\n\nNegative prompt: " not in saida:
        return "sem a linha Negative prompt"
    positivo, negativo = saida.split("\n\nNegative prompt: ", 1)
    if len(positivo) < 200:
        return "curto demais"
    if len(saida) > MAX_TEXTO:
        return "longo demais"
    if not negativo.strip():
        return "com o negative prompt vazio"
    if len(_PORTUGUES.findall(positivo)) > 3:
        return "com trechos em português"
    if _MENORES.search(saida):
        return "com termos que sugerem menor de idade (use adult woman / adult man)"
    if any(ord(c) < 32 and c not in "\n\r\t" for c in saida):
        return "com caracteres inválidos"
    return ""


def versao(texto: str, categoria: str, espera: float = 40) -> "str | None":
    """A versão ComfyUI do prompt pronto, ou None se não deu (aí vale o prompt normal)."""
    from nucleo import grok
    original = _TAGS_FIXAS.sub("", (texto or "").strip()).strip()
    if not original:
        return None
    entrada = f"Categoria: {categoria}\nPrompt original:\n{original[:7000]}"
    inicio, aviso = time.monotonic(), ""
    for tentativa in (1, 2):
        restante = espera - (time.monotonic() - inicio)
        if tentativa == 2 and restante < 12:
            break
        saida = grok.gerar(INSTRUCAO, entrada + aviso, max_tokens=3000, temperatura=.4, timeout=max(10, restante))
        if not saida:
            return None
        saida = _limpar(saida)
        motivo = _motivo(saida)
        if not motivo:
            return saida
        log.warning("Versão ComfyUI rejeitada na tentativa %d: %s (%d caracteres)", tentativa, motivo, len(saida))
        aviso = ("\nATENÇÃO: a resposta anterior foi rejeitada porque veio " + motivo + ". Entregue o prompt positivo "
                 "todo em inglês, uma linha em branco e a linha \"Negative prompt: ...\", sem outros textos.")
    return None
