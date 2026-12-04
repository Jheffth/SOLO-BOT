# Componentes de terceiros

O pacote contém os binários oficiais de `vosk-win64-0.3.45` e o modelo
`vosk-model-small-pt-0.3`, distribuídos pela Alpha Cephei. Vosk e o modelo português
usam Apache License 2.0. Copyright 2020–2021 Alpha Cephei Inc. para a API.

Fontes e código da versão: https://github.com/alphacep/vosk-api/tree/v0.3.45
Modelo: https://alphacephei.com/vosk/models/vosk-model-small-pt-0.3.zip

Os binários oficiais incluem as bibliotecas de execução GCC `libstdc++-6.dll`,
`libgcc_s_seh-1.dll` e `libwinpthread-1.dll`. Consulte os termos correspondentes
do GCC/MinGW e a GCC Runtime Library Exception nos links abaixo. Os arquivos de
licença são incluídos na pasta `licencas` durante a compilação. O README original
do modelo também permanece em `modelo`.

- Apache 2.0: https://www.apache.org/licenses/LICENSE-2.0
- GCC runtime: https://www.gnu.org/licenses/gcc-exception-3.1.html
- GCC source: https://gcc.gnu.org/git.html
- MinGW-w64 source and licenses: https://www.mingw-w64.org/

A tela usa o **Microsoft Edge WebView2**. O pacote inclui as DLLs do SDK
`Microsoft.Web.WebView2` 1.0.2903.40 (`Microsoft.Web.WebView2.Core.dll`,
`Microsoft.Web.WebView2.WinForms.dll` e `WebView2Loader.dll`), distribuídas pela Microsoft
sob a licença do pacote: https://www.nuget.org/packages/Microsoft.Web.WebView2/1.0.2903.40/License
O WebView2 Runtime em si já vem no Windows 11 e na maioria dos Windows 10 e não é
redistribuído; se faltar, o Camarim indica a página oficial de download da Microsoft.

O editor de vídeo usa o **FFmpeg** (`ffmpeg\ffmpeg.exe`), build **LGPL** (sem componentes GPL nem non-free) do projeto
FFmpeg-Builds: `ffmpeg-n8.1.3-1018-g945159fc5b-win64-lgpl-8.1.zip`, release `autobuild-2026-11-30-12-45`, com o SHA256
conferido na compilação. O FFmpeg é software livre sob a GNU Lesser General Public License versão 2.1 ou posterior; o
Camarim o executa como um programa separado, sem alterações, e ele pode ser trocado por outra build colocando outro
`ffmpeg.exe` na mesma pasta. O texto da licença vai em `ffmpeg\LICENSE.txt`.

- FFmpeg: https://ffmpeg.org/ · código-fonte da versão: https://github.com/FFmpeg/FFmpeg/tree/n8.1.3
- Build e roteiros de compilação: https://github.com/BtbN/FFmpeg-Builds
- LGPL 2.1: https://www.gnu.org/licenses/old-licenses/lgpl-2.1.html
- H.264 pelo OpenH264 (Cisco, licença BSD de 2 cláusulas): https://github.com/cisco/openh264

## Sites de terceiros abertos numa janela interna

Para importar vídeos e fotos de redes sociais, o Camarim abre sites de terceiros numa janela própria (WebView2 com
perfil separado em `%LOCALAPPDATA%\Solo\Bella\WebView2-importar`, só https, sem DevTools, senhas, preenchimento automático nem
permissões). O Camarim não inclui nem redistribui código desses sites, não lê nem raspa as redes sociais: só abre o
site, preenche o campo dele com o link colado e recebe o arquivo que a pessoa baixar lá. Cada site tem os próprios
termos de uso, e cabe a quem baixa respeitar os direitos de quem publicou o conteúdo.

- **saveclip.app** (https://saveclip.app/): baixar do Instagram.
- **snaptik.fi** (https://snaptik.fi/pt): baixar do TikTok.

Windows, WinForms, WinMM, System.Speech e DPAPI são componentes do Windows/.NET
Framework; não são redistribuídos neste pacote.
