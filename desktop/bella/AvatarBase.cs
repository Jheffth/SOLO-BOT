using System;
using System.IO;

namespace Bella {
    // O VÍDEO BASE DA MODELO: um loop curto (piscando, respirando) que o palco da Conversa toca entre as falas.
    // É a parte do Solo Lipsync (LIPSYNC.md) que já fica pronta no Camarim: cada modelo tem a sua pasta, e sem
    // vídeo base o palco mostra a foto parada. O MuseTalk, que vai mexer a boca nesse vídeo, ainda não existe aqui.
    //   %LOCALAPPDATA%\Solo\Bella\lipsync\avatares\<id da modelo ou "legado">\base.mp4
    static class AvatarBase {
        public const string Host="avatar.camarim.local";
        public const long MaximoBytes=60L*1024*1024;
        public static readonly string Raiz=Path.Combine(Foto.Pasta,"lipsync","avatares");

        /// <summary>O nome da pasta da modelo: o id do Solo Models, ou "legado" para a Bella Legado. Null se o id não é válido.</summary>
        public static string Pasta(string modeloId) {
            if(modeloId=="legado") return "legado";
            Guid id;
            return Guid.TryParse(modeloId,out id) ? id.ToString("D") : null;
        }
        public static string Arquivo(string modeloId,string raiz=null) {
            string pasta=Pasta(modeloId);
            return pasta==null ? null : Path.Combine(raiz ?? Raiz,pasta,"base.mp4");
        }
        /// <summary>O endereço do vídeo base na pasta virtual do WebView2, ou null (sem arquivo, grande demais ou que não é MP4).</summary>
        public static string Url(string modeloId,string raiz=null) {
            try {
                string arquivo=Arquivo(modeloId,raiz);
                if(arquivo==null) return null;
                var info=new FileInfo(arquivo);
                if(!info.Exists || info.Length<12 || info.Length>MaximoBytes || (info.Attributes&FileAttributes.ReparsePoint)!=0) return null;
                if(!Midias.Confere(arquivo,"mp4")) return null;
                return "https://"+Host+"/"+Pasta(modeloId)+"/base.mp4?v="+info.LastWriteTimeUtc.Ticks;   // o "v" troca quando o arquivo muda
            } catch { return null; }
        }
    }
}
