using System;
using System.Collections.Generic;
using System.Drawing;
using System.IO;
using System.Linq;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading.Tasks;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

namespace Bella {
    // IMPORTAR MÍDIA DE FORA para a Galeria do Camarim (arquivos do Higgsfield, do celular, do Instagram…).
    // O original é COPIADO para Imagens\Solo Camarim\Importados e aparece na Galeria, pronto para "usar como base".
    // Tudo local: nada sobe ao servidor até a pessoa pedir (usar como base, levar para o Criar).
    // Instagram e TikTok: o Camarim só abre https://saveclip.app (Instagram) ou https://snaptik.fi (TikTok) numa janela
    // interna e preenche o campo do site com o link; quem baixa é a pessoa, no site.
    // O Camarim não lê nem raspa o Instagram nem o TikTok: ele só recebe o arquivo que o site entrega e o importa.

    public sealed class ItemImportado {
        public string nome { get; set; }
        public string tipo { get; set; }        // "imagem" ou "video"
        public string url { get; set; }
        public string quando { get; set; }
        public long tamanho { get; set; }
        public bool serve_de_base { get; set; }  // foto JPG/PNG/WebP até 20 MB ou vídeo .mp4 até 50 MB
    }

    public sealed class Importados {
        public const string Subpasta="Importados";
        public const long Maximo=2L*1024*1024*1024;
        static readonly Regex Nome=new Regex(@"^[a-z0-9][a-z0-9-]{0,90}\.(jpg|jpeg|png|webp|mp4|mov|webm|m4v)$");
        public readonly string Pasta;
        public Importados(string raizDasMidias) { Pasta=Path.Combine(raizDasMidias,Subpasta); }

        public static string Tipo(string caminho) {
            switch(Path.GetExtension(caminho ?? "").ToLowerInvariant()) {
                case ".jpg": case ".jpeg": case ".png": case ".webp": return "imagem";
                case ".mp4": case ".mov": case ".webm": case ".m4v": return "video";
                default: return null;
            }
        }
        /// <summary>O começo do arquivo é do tipo que a extensão diz (um .exe renomeado não entra na Galeria).</summary>
        public static bool Confere(string caminho) {
            string ext=Path.GetExtension(caminho ?? "").ToLowerInvariant().TrimStart('.');
            var b=new byte[12]; int n;
            try { using(var f=new FileStream(caminho,FileMode.Open,FileAccess.Read,FileShare.Read)) n=f.Read(b,0,b.Length); } catch { return false; }
            if(n<12) return false;
            switch(ext) {
                case "jpg": case "jpeg": return b[0]==0xFF && b[1]==0xD8 && b[2]==0xFF;
                case "png": return b[0]==0x89 && b[1]=='P' && b[2]=='N' && b[3]=='G';
                case "webp": return b[0]=='R' && b[1]=='I' && b[2]=='F' && b[3]=='F' && b[8]=='W' && b[9]=='E' && b[10]=='B' && b[11]=='P';
                case "mp4": case "mov": case "m4v": return (b[4]=='f' && b[5]=='t' && b[6]=='y' && b[7]=='p') || (b[4]=='m' && b[5]=='o' && b[6]=='o' && b[7]=='v') || (b[4]=='w' && b[5]=='i' && b[6]=='d' && b[7]=='e');
                case "webm": return b[0]==0x1A && b[1]==0x45 && b[2]==0xDF && b[3]==0xA3;
                default: return false;
            }
        }
        /// <summary>Nome de arquivo seguro para a pasta e para a URL: "20261202-101500-ferias-na-praia.mp4".</summary>
        public static string NomeSeguro(string original,DateTime agora) {
            string ext=Path.GetExtension(original ?? "").ToLowerInvariant();
            if(Tipo("x"+ext)==null) return null;
            var limpo=new StringBuilder();
            foreach(char c in Path.GetFileNameWithoutExtension(original).Normalize(NormalizationForm.FormD)) {
                if(System.Globalization.CharUnicodeInfo.GetUnicodeCategory(c)==System.Globalization.UnicodeCategory.NonSpacingMark) continue;
                char m=Char.ToLowerInvariant(c);
                if((m>='a' && m<='z') || (m>='0' && m<='9')) limpo.Append(m);
                else if(limpo.Length>0 && limpo[limpo.Length-1]!='-') limpo.Append('-');
            }
            string miolo=limpo.ToString().Trim('-');
            if(miolo.Length>48) miolo=miolo.Substring(0,48).Trim('-');
            return agora.ToString("yyyyMMdd-HHmmss")+(miolo.Length>0 ? "-"+miolo : "")+ext;
        }
        /// <summary>Um caminho livre na pasta dos importados para um arquivo com esse nome (não sobrescreve nada).</summary>
        public string Reservar(string nomeOriginal,DateTime? agora=null) {
            string nome=NomeSeguro(nomeOriginal,agora ?? DateTime.Now);
            if(nome==null) throw new InvalidOperationException("Use uma foto (JPG, PNG, WebP) ou um vídeo (MP4, MOV, WebM).");
            Directory.CreateDirectory(Pasta);
            string destino=Path.Combine(Pasta,nome);
            for(int n=2;File.Exists(destino);n++) destino=Path.Combine(Pasta,Path.GetFileNameWithoutExtension(nome)+"-"+n+Path.GetExtension(nome));
            return destino;
        }
        /// <summary>Copia o original para a pasta do Camarim. Devolve o nome do arquivo importado.</summary>
        public string Importar(string origem,DateTime? agora=null) {
            var info=new FileInfo(origem);
            if(!info.Exists) throw new InvalidOperationException("Esse arquivo não está mais disponível.");
            if(Tipo(origem)==null) throw new InvalidOperationException("Use uma foto (JPG, PNG, WebP) ou um vídeo (MP4, MOV, WebM).");
            if(info.Length<=0) throw new InvalidOperationException("O arquivo está vazio.");
            if(info.Length>Maximo) throw new InvalidOperationException("O arquivo passa de 2 GB.");
            if(!Confere(origem)) throw new InvalidOperationException("“"+info.Name+"” não é a foto ou o vídeo que a extensão diz.");
            string destino=Reservar(info.Name,agora);
            File.Copy(origem,destino,false);
            return Path.GetFileName(destino);
        }
        public string Caminho(string nome) {
            if(nome==null || !Nome.IsMatch(nome)) throw new InvalidOperationException("Item importado não encontrado.");
            string completo=Path.Combine(Pasta,nome);
            if(!File.Exists(completo)) throw new InvalidOperationException("Esse arquivo importado não está mais na pasta.");
            return completo;
        }
        public ItemImportado[] Listar(int limite=200) {
            if(!Directory.Exists(Pasta)) return new ItemImportado[0];
            return new DirectoryInfo(Pasta).GetFiles().Where(f=>Nome.IsMatch(f.Name) && (f.Attributes&FileAttributes.ReparsePoint)==0)
                .OrderByDescending(f=>f.LastWriteTimeUtc).ThenBy(f=>f.Name).Take(limite).Select(f=>new ItemImportado {
                    nome=f.Name, tipo=Tipo(f.Name), tamanho=f.Length, quando=f.LastWriteTime.ToString("dd/MM HH:mm"),
                    url="https://"+Midias.Host+"/"+Subpasta+"/"+f.Name,
                    serve_de_base=RegrasEstudio.ValidarMidia(f.FullName,f.Length,true)==null
                }).ToArray();
        }
        /// <summary>O texto colado é um link do Instagram (post, reel ou story)? Só https e só o domínio do Instagram.</summary>
        public static bool LinkInstagram(string texto,out Uri link) {
            link=null;
            Uri u;
            if(!Uri.TryCreate((texto ?? "").Trim(),UriKind.Absolute,out u) || u.Scheme!="https" || !String.IsNullOrEmpty(u.UserInfo)) return false;
            string host=u.Host.ToLowerInvariant();
            if(host!="instagram.com" && host!="www.instagram.com" && host!="instagr.am") return false;
            if(u.AbsolutePath.Length<3) return false;
            link=u; return true;
        }
        /// <summary>O texto colado é um link do TikTok (vídeo, inclusive o link curto de compartilhamento vm./vt.)? Só https e só o domínio do TikTok.</summary>
        public static bool LinkTikTok(string texto,out Uri link) {
            link=null;
            Uri u;
            if(!Uri.TryCreate((texto ?? "").Trim(),UriKind.Absolute,out u) || u.Scheme!="https" || !String.IsNullOrEmpty(u.UserInfo)) return false;
            string host=u.Host.ToLowerInvariant();
            if(host!="tiktok.com" && host!="www.tiktok.com" && host!="m.tiktok.com" && host!="vm.tiktok.com" && host!="vt.tiktok.com") return false;
            if(u.AbsolutePath.Length<3) return false;
            link=u; return true;
        }
        /// <summary>De que site é o link colado: "instagram", "tiktok" ou null (nenhum dos dois).</summary>
        public static string QualSite(string texto) {
            Uri link;
            if(LinkInstagram(texto,out link)) return "instagram";
            if(LinkTikTok(texto,out link)) return "tiktok";
            return null;
        }
    }

    /// <summary>Um site de terceiros que baixa a mídia de uma rede social: onde abre, o título da janela e o rodapé.</summary>
    sealed class SiteDeImportar {
        public string Chave, Nome, Inicio, Origem, Titulo, Rodape, Rede, Marca;
        public static readonly SiteDeImportar Instagram=new SiteDeImportar {
            Chave="instagram", Nome="saveclip.app", Rede="Instagram", Inicio="https://saveclip.app/", Origem="https://saveclip.app/",
            Titulo="Solo Camarim · baixar do Instagram (saveclip.app)",
            Rodape="O link já está copiado: cole (Ctrl + V) no campo do site e baixe como sempre. O que você baixar aqui entra sozinho na Galeria."
        };
        public static readonly SiteDeImportar TikTok=new SiteDeImportar {
            Chave="tiktok", Nome="snaptik.fi", Rede="TikTok", Inicio="https://snaptik.fi/pt", Origem="https://snaptik.fi/", Marca="tiktok",
            Titulo="Solo Camarim · baixar do TikTok (snaptik.fi)",
            Rodape="O link já está copiado: cole (Ctrl + V) no campo do site e baixe o vídeo (sem marca d'água). O que você baixar aqui entra sozinho na Galeria; MP3 não entra."
        };
        public static SiteDeImportar De(string chave) { return chave=="instagram" ? Instagram : chave=="tiktok" ? TikTok : null; }
        /// <summary>O nome com que o download entra nos Importados: com a marca da rede (o Dançar reconhece por ela), e com a
        /// extensão que o tipo do arquivo diz quando o site não manda nenhuma conhecida.</summary>
        public string NomeDoDownload(string sugerido,string mime) {
            string nome=Path.GetFileName(sugerido ?? "");
            if(Importados.Tipo(nome)==null) {
                string ext=null;
                switch((mime ?? "").Split(';')[0].Trim().ToLowerInvariant()) {
                    case "video/mp4": ext=".mp4"; break;
                    case "video/webm": ext=".webm"; break;
                    case "video/quicktime": ext=".mov"; break;
                    case "image/jpeg": ext=".jpg"; break;
                    case "image/png": ext=".png"; break;
                    case "image/webp": ext=".webp"; break;
                }
                if(ext==null) return nome;
                nome=(nome.Length>0 ? nome : "download")+ext;
            }
            if(Marca!=null && nome.IndexOf(Marca,StringComparison.OrdinalIgnoreCase)<0) nome=Marca+"-"+nome;
            return nome;
        }
    }

    /// <summary>A janela interna do site de importar (saveclip.app para o Instagram, snaptik.fi para o TikTok).
    /// A pessoa baixa como já faz; o que chegar de foto ou vídeo vai para os Importados.</summary>
    sealed class JanelaImportarSite : Form {
        readonly SiteDeImportar site;
        readonly WebView2 web=new WebView2();
        readonly Label rodape=new Label();
        readonly Importados importados;
        readonly Action<string> aoImportar;
        readonly string link;
        DateTime acaoDaPagina=DateTime.MinValue;      // a última navegação ou download que a própria página começou

        public JanelaImportarSite(SiteDeImportar qual,Importados destino,string linkColado,Action<string> importou) {
            site=qual; importados=destino; link=linkColado; aoImportar=importou;
            Text=site.Titulo; BackColor=Visual.Fundo; ForeColor=Color.White;
            AutoScaleMode=AutoScaleMode.None; Size=Visual.Medida(520,760); MinimumSize=Visual.Medida(380,480);
            StartPosition=FormStartPosition.CenterParent; ShowInTaskbar=false; Icon=Visual.Icone(null);
            rodape.Dock=DockStyle.Bottom; rodape.Height=(int)(46*Visual.Escala()); rodape.Padding=new Padding(10,6,10,6);
            rodape.ForeColor=Color.FromArgb(232,194,122); rodape.BackColor=Color.FromArgb(32,29,26);
            rodape.Text=site.Rodape;
            web.Dock=DockStyle.Fill; web.DefaultBackgroundColor=Visual.Fundo;
            Controls.Add(web); Controls.Add(rodape);
            Shown+=async(s,e)=>await Abrir();
        }
        protected override void OnHandleCreated(EventArgs e) { base.OnHandleCreated(e); Visual.JanelaEscura(this); }

        async Task Abrir() {
            try {
                // Perfil separado do aplicativo: os cookies e os anúncios do site não se misturam com a tela do Camarim.
                var ambiente=await CoreWebView2Environment.CreateAsync(null,Path.Combine(Foto.Pasta,"WebView2-importar"));
                await web.EnsureCoreWebView2Async(ambiente);
                var core=web.CoreWebView2;
                core.Settings.AreDevToolsEnabled=false;
                core.Settings.IsPasswordAutosaveEnabled=false;
                core.Settings.IsGeneralAutofillEnabled=false;
                core.Settings.AreHostObjectsAllowed=false;
                core.PermissionRequested+=(s,e)=>{ e.State=CoreWebView2PermissionState.Deny; };
                // Sem janelas soltas: o que o site abriria em outra aba (o link de download, por exemplo) abre aqui mesmo.
                // Mas o snaptik, num mesmo clique, abre um anúncio em outra aba E leva a própria aba ao download: se o anúncio
                // viesse para cá, o download se perderia. Por isso a janela nova espera um instante e só abre aqui se, perto
                // do clique, a página não começou uma navegação nem um download dela mesma (aí a janela nova era o anúncio).
                core.NewWindowRequested+=async(s,e)=>{
                    e.Handled=true;
                    string destino=e.Uri ?? "";
                    if(!destino.StartsWith("https://",StringComparison.OrdinalIgnoreCase)) return;
                    var pedido=DateTime.UtcNow;
                    await Task.Delay(1500);
                    if(IsDisposed || web.CoreWebView2==null) return;
                    if(acaoDaPagina>=pedido.AddSeconds(-1)) return;
                    core.Navigate(destino);
                };
                core.NavigationStarting+=(s,e)=>{
                    if(!(e.Uri ?? "").StartsWith("https://",StringComparison.OrdinalIgnoreCase) && !(e.Uri ?? "").StartsWith("about:",StringComparison.OrdinalIgnoreCase)) { e.Cancel=true; return; }
                    acaoDaPagina=DateTime.UtcNow;
                };
                core.NavigationCompleted+=async(s,e)=>{
                    if(!(core.Source ?? "").StartsWith(site.Origem,StringComparison.OrdinalIgnoreCase)) return;
                    // Conveniência: preenche o campo do site com o link (o mesmo que colar), a cada página do site que carrega
                    // com o campo vazio (ao voltar com Alt + ←, por exemplo). Se o site mudar, é só colar à mão.
                    // O campo pode surgir (ou ser liberado) depois do carregamento: tenta de novo por até 6 s.
                    string js="(function(v){var n=0;(function t(){var c=document.querySelector('input[type=text],input[type=url],input[type=search],input:not([type])');"
                        +"if(c&&!c.disabled){if(c.value)return;var d=Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value');d.set.call(c,v);c.dispatchEvent(new Event('input',{bubbles:true}));c.focus();return;}"
                        +"if(++n<24)setTimeout(t,250);})();})("
                        +new System.Web.Script.Serialization.JavaScriptSerializer().Serialize(link)+")";
                    try { await core.ExecuteScriptAsync(js); } catch { }
                };
                core.DownloadStarting+=(s,e)=>Baixando(e);
                core.Navigate(site.Inicio);
            } catch(Exception e) {
                MessageBox.Show(this,"Não consegui abrir o "+site.Nome+": "+e.Message,"Solo Camarim",MessageBoxButtons.OK,MessageBoxIcon.Warning);
                Close();
            }
        }
        void Baixando(CoreWebView2DownloadStartingEventArgs e) {
            acaoDaPagina=DateTime.UtcNow;
            string sugerido=Path.GetFileName(e.ResultFilePath ?? ""), nome=sugerido;
            string destino;
            try {
                // O snaptik oferece vários botões (sem marca d'água, HD, MP3): só foto e vídeo entram.
                nome=site.NomeDoDownload(sugerido,e.DownloadOperation.MimeType);
                if(Importados.Tipo(nome)==null) throw new InvalidOperationException("tipo");
                destino=importados.Reservar(nome);
            } catch {
                e.Cancel=true; rodape.Text="Só fotos e vídeos são importados. Esse download ("+sugerido+") foi recusado."; return;
            }
            e.ResultFilePath=destino; e.Handled=true;      // sem o balão de downloads do navegador: quem avisa é o Camarim
            rodape.Text="Baixando "+sugerido+"…";
            var operacao=e.DownloadOperation;
            operacao.StateChanged+=(s,a)=>{
                if(operacao.State==CoreWebView2DownloadState.InProgress) return;
                bool ok=operacao.State==CoreWebView2DownloadState.Completed && File.Exists(destino) && Importados.Confere(destino)
                    && new FileInfo(destino).Length<=Importados.Maximo;
                if(!ok) { try { if(File.Exists(destino)) File.Delete(destino); } catch { } rodape.Text="O download não terminou ou não era uma foto ou um vídeo. Tente de novo."; return; }
                rodape.Text="Importado para a Galeria: "+Path.GetFileName(destino)+". Pode baixar outro ou fechar esta janela.";
                if(aoImportar!=null) aoImportar(Path.GetFileName(destino));
            };
        }
        protected override void Dispose(bool disposing) { if(disposing) { web.Dispose(); rodape.Dispose(); } base.Dispose(disposing); }
    }
}
