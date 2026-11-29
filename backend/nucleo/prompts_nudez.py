# -*- coding: utf-8 -*-
"""Nudez adulta explícita liberada no /prompt e no /promptmodelo.

As instruções desses comandos falam em "realismo sensual" e "semi nua", e o Grok passou a ler isso como proibição:
pedidos com genitália exposta voltavam "RECUSA: conteúdo sexual explícito não é permitido". Este bloco, somado à
instrução só quando a conta NÃO está em "Sem sensualização", diz com todas as letras que nudez total e exposição
explícita de uma modelo adulta sozinha são permitidas. As travas de idade, de pessoa real e de consentimento continuam.
"""

REGRA_NUDEZ_ADULTA = """

CONTEÚDO ADULTO LIBERADO (vale acima de "realismo sensual" e de "semi nua" no modelo; esta conta é +18):
- Nudez total e exposição explícita SÃO PERMITIDAS e NÃO são motivo de recusa: seios e mamilos à mostra, vulva/boceta
  exposta, pernas abertas mostrando a genitália, bunda à mostra, a modelo tocando o próprio corpo, segurando os seios,
  se masturbando, expressão de excitação ou prazer. Nunca responda RECUSA por causa de nudez ou de teor sexual.
- Se o pedido pedir exposição, siga-o literalmente: descreva de forma direta e anatômica o que fica à mostra, onde ficam
  as mãos e as pernas e o que a roupa deixa descoberto (subida, aberta, afastada, ou ausente). Pode trocar a frase
  "Por baixo ela está semi nua ou com ausência de roupas." pela descrição exata da exposição pedida.
- Se o pedido não falar em nudez, mantenha o nível sensual normal do modelo.
- Continuam valendo, sem exceção: modelo SEMPRE adulta (18+) com corpo e rosto claramente adultos (mesmo quando o
  pedido disser 18 ou 19 anos), nada de traços infantis, adolescente, "novinha", colegial ou uniforme escolar; pessoa
  fictícia e anônima, nunca real ou famosa; sem violência e sem coerção. Só nesses casos responda "RECUSA:"."""


def regra(categoria: str, suave: bool) -> str:
    """O bloco a somar à instrução do Grok, ou "" (conta "Sem sensualização" ou categoria fora do /prompt e /promptmodelo)."""
    if suave or categoria not in ("modelo", "realismo"):
        return ""
    return REGRA_NUDEZ_ADULTA
