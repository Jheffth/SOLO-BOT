# video_ref_latente_nuvem

O `video_ref_latente` em qualidade estúdio, só para a nuvem: MiniMax H3 Ref2VA bf16, 736x1280, continuação em latente.
Tudo o que vale para as três variantes (o que muda, modelos, teste real, pendências) está em
`../video_ref_nuvem/INFO.md`.

Próprio desta pasta: `"latente": {"aceita_de": ["corte_nuvem"]}` no manifesto. O trecho que segue um corte de câmera
feito na nuvem continua do latente dele (mesmo modelo e mesma resolução). Latente de qualquer outro workflow não serve:
o trecho nasce do último quadro em PNG.
