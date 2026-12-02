using System;
using System.Drawing;
using System.IO;

namespace Bella {
    // Solo Camarim: o que mudou com o nome novo e a janela maior, sem abrir janela nenhuma.
    static class CamarimTestes {
        static void Check(bool condition,string name) { if(!condition) throw new Exception("Camarim: "+name); }
        public static void Run(string raiz) {
            // A posição guardada: só vale com o tamanho mínimo e à vista em algum monitor.
            var minimo=new Size(1000,680);
            var telas=new[] { new Rectangle(0,0,1920,1040), new Rectangle(1920,0,1280,984) };
            Check(!Visual.JanelaCabe(new Rectangle(0,0,0,0),minimo,telas),"acesso.dat antigo (sem janela guardada) abre no padrao");
            Check(Visual.JanelaCabe(new Rectangle(100,80,1280,800),minimo,telas),"janela guardada volta ao lugar");
            Check(Visual.JanelaCabe(new Rectangle(2000,50,1100,700),minimo,telas),"janela no segundo monitor volta ao lugar");
            Check(!Visual.JanelaCabe(new Rectangle(5000,50,1280,800),minimo,telas),"monitor desligado: abre no padrao");
            Check(!Visual.JanelaCabe(new Rectangle(100,-900,1280,800),minimo,telas),"barra de titulo fora da tela: abre no padrao");
            Check(!Visual.JanelaCabe(new Rectangle(100,80,480,820),minimo,telas),"tamanho da Bella.exe antiga nao e reaproveitado");

            // O Bella.exe antigo: só é achado se existir e não for o próprio app.
            var pasta=Path.Combine(raiz,"self-test-camarim");
            try {
                Directory.CreateDirectory(pasta);
                string atual=Path.Combine(pasta,"Camarim.exe"), antigo=Path.Combine(pasta,"Bella.exe");
                Check(Visual.ExeAntigo(pasta,atual)==null,"sem Bella.exe nao ha pergunta");
                File.WriteAllText(antigo,"x");
                Check(Visual.ExeAntigo(pasta,atual)==antigo,"Bella.exe antigo ao lado do Camarim.exe e encontrado");
                Check(Visual.ExeAntigo(pasta,Path.Combine(pasta,"bella.EXE"))==null,"o proprio app nunca e o alvo");
                Check(File.Exists(antigo),"procurar nao apaga nada");

                // O ícone do .exe: um .ico com quatro tamanhos em PNG.
                string ico=Path.Combine(pasta,"camarim.ico");
                Visual.SalvarIco(ico);
                var bytes=File.ReadAllBytes(ico);
                Check(bytes.Length>600 && bytes[0]==0 && bytes[2]==1 && bytes[4]==4,"icone com quatro tamanhos");
                int inicio=BitConverter.ToInt32(bytes,6+12);
                Check(bytes[inicio]==0x89 && bytes[inicio+1]=='P' && bytes[inicio+2]=='N' && bytes[inicio+3]=='G',"icone guarda PNG");
            } finally { if(Directory.Exists(pasta)) Directory.Delete(pasta,true); }
            using(var desenho=Visual.Desenho(Capture.Mode.Listening,32)) {
                Check(desenho.GetPixel(16,12).A>200,"o espelho ocupa o centro do icone");
                Check(desenho.GetPixel(0,0).A==0,"o canto do icone e transparente");
            }

            // Vídeo base do palco: uma pasta por modelo; sem arquivo válido, o palco fica com a foto parada.
            var avatares=Path.Combine(raiz,"self-test-avatares");
            try {
                string modelo="3F2504E0-4F89-41D3-9A0C-0305E82C3301", pastaModelo=Path.Combine(avatares,modelo.ToLowerInvariant());
                Check(AvatarBase.Pasta("legado")=="legado" && AvatarBase.Pasta(modelo)==modelo.ToLowerInvariant(),"pasta do video base por modelo");
                Check(AvatarBase.Pasta(@"..\..\Windows")==null && AvatarBase.Pasta(null)==null && AvatarBase.Url(@"..\x",avatares)==null,"id invalido nao vira caminho");
                Check(AvatarBase.Url(modelo,avatares)==null && AvatarBase.Url(null,avatares)==null,"sem video base: foto parada");
                Directory.CreateDirectory(pastaModelo);
                File.WriteAllText(Path.Combine(pastaModelo,"base.mp4"),"isto nao e um video");
                Check(AvatarBase.Url(modelo,avatares)==null,"arquivo que nao e MP4 e ignorado");
                File.WriteAllBytes(Path.Combine(pastaModelo,"base.mp4"),new byte[] { 0,0,0,0x18,(byte)'f',(byte)'t',(byte)'y',(byte)'p',(byte)'m',(byte)'p',(byte)'4',(byte)'2',0,0 });
                string url=AvatarBase.Url(modelo,avatares);
                Check(url!=null && url.StartsWith("https://avatar.camarim.local/"+modelo.ToLowerInvariant()+"/base.mp4?v=") && AvatarBase.Url("legado",avatares)==null,"video base so da modelo que tem");
            } finally { if(Directory.Exists(avatares)) Directory.Delete(avatares,true); }

            // Preferências novas: o arquivo antigo (sem os campos) abre normal, e a janela é guardada sem perder o resto.
            var json=new System.Web.Script.Serialization.JavaScriptSerializer();
            var antiga=json.Deserialize<Settings>("{\"Server\":\"https://solobot.duckdns.org\",\"Key\":\"\",\"Startup\":true,\"Threshold\":300}");
            Check(antiga.Startup && antiga.Threshold==300 && antiga.JanelaLargura==0 && !antiga.JanelaMaximizada && !antiga.PerguntouBellaAntiga,"acesso.dat antigo abre com os campos novos zerados");
            var nova=json.Deserialize<Settings>(json.Serialize(new Settings { JanelaX=-40, JanelaY=12, JanelaLargura=1400, JanelaAltura=900, JanelaMaximizada=true, PerguntouBellaAntiga=true }));
            Check(nova.JanelaX==-40 && nova.JanelaY==12 && nova.JanelaLargura==1400 && nova.JanelaAltura==900 && nova.JanelaMaximizada && nova.PerguntouBellaAntiga,"janela e pergunta sobrevivem ao reinicio");
        }
    }
}
