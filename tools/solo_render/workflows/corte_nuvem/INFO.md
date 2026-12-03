# corte_nuvem

O trecho de vídeo do `/corte` (a 2ª etapa, depois do `corte_quadro`) em qualidade estúdio, só para a nuvem. É o
`video_ref_latente` com o H3 Ref2VA bf16 em 736x1280; o manifesto só oferece a ação "Corte de câmera". Tudo o que vale
para as três variantes está em `../video_ref_nuvem/INFO.md`.

Como no PC, o agente não carrega latente no corte (a imagem muda de ângulo), mas o trecho salva o próprio latente e o
`/continuar` seguinte, em `video_ref_latente_nuvem`, continua dele. De volta ao PC (`/render local N`), o pedido roda
no workflow de vídeo de lá.
