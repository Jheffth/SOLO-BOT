using System;
using System.Collections;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Drawing.Imaging;
using System.IO;
using System.Linq;
using System.Net;
using System.Net.Http;
using System.Net.Http.Headers;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows.Forms;

namespace Bella {
    // SOLO CAMARIM — Estúdio, Galeria (com o Criar) e Vozes.
    // A tela não tem a chave: ela pede pela ponte (postMessage) e quem fala com o Solo Bot é este arquivo.
    // Tudo passa pelo Solo Render (fila na VPS + agente no PC); nada aqui conversa com o ComfyUI.
    // A mídia é baixada com a chave no cabeçalho para Imagens\Solo Camarim\AAAA-MM-DD e a tela a exibe por uma
    // pasta virtual do WebView2 (https://midia.camarim.local/). A chave nunca vai em URL.

    public sealed class EstudioNegado : InvalidOperationException { public EstudioNegado(string m) : base(m) { } }

    /// <summary>As rotas /api/bella/estudio/* e /api/bella/vozes/*: JSON, envio em corpo binário e download para arquivo.</summary>
    public sealed class ClienteEstudio : IDisposable {
        readonly HttpClient http;
        readonly string server,key;
        public ClienteEstudio(string url,string credential,HttpMessageHandler handler=null) {
            Settings.Validate(url,credential); server=url.TrimEnd('/'); key=credential;
            // Não encaminha a chave a outro domínio por redirecionamento.
            http=new HttpClient(handler ?? new HttpClientHandler { AllowAutoRedirect=false });
            http.Timeout=Timeout.InfiniteTimeSpan;
        }
        HttpRequestMessage Pedido(HttpMethod metodo,string caminho) {
            var r=new HttpRequestMessage(metodo,server+caminho);
            r.Headers.Add("X-Bella-Chave",key);
            return r;
        }
        public Task<Dictionary<string,object>> Ler(string caminho,int segundos=25) { return Json(Pedido(HttpMethod.Get,caminho),segundos); }
        public Task<Dictionary<string,object>> Mandar(string caminho,object corpo,int segundos=60) {
            var r=Pedido(HttpMethod.Post,caminho);
            r.Content=new StringContent(new JavaScriptSerializer().Serialize(corpo ?? new Dictionary<string,object>()),Encoding.UTF8,"application/json");
            return Json(r,segundos);
        }
        /// <summary>Corpo binário (foto, vídeo ou áudio). Os textos vão em cabeçalhos codificados: não aparecem na URL nem nos registros de acesso.</summary>
        public Task<Dictionary<string,object>> Enviar(string caminho,byte[] conteudo,string mime,Dictionary<string,string> textos=null,int segundos=600) {
            var r=Pedido(HttpMethod.Post,caminho);
            r.Content=new ByteArrayContent(conteudo);
            r.Content.Headers.ContentType=new MediaTypeHeaderValue(mime);
            if(textos!=null) foreach(var par in textos) if(!String.IsNullOrEmpty(par.Value)) r.Headers.Add(par.Key,Uri.EscapeDataString(par.Value));
            return Json(r,segundos);
        }
        /// <summary>Baixa o arquivo de um pedido para `destinoSemExtensao` + a extensão do tipo recebido. Devolve o caminho final.</summary>
        public async Task<string> Baixar(string caminho,string destinoSemExtensao,int segundos=900) {
            string parcial=destinoSemExtensao+".baixando";
            try {
                using(var prazo=new CancellationTokenSource(TimeSpan.FromSeconds(segundos)))
                using(var pedido=Pedido(HttpMethod.Get,caminho))
                using(var resposta=await http.SendAsync(pedido,HttpCompletionOption.ResponseHeadersRead,prazo.Token)) {
                    if(!resposta.IsSuccessStatusCode) throw Falha(resposta,await resposta.Content.ReadAsStringAsync());
                    string tipo=resposta.Content.Headers.ContentType==null ? "" : resposta.Content.Headers.ContentType.MediaType;
                    string extensao=Midias.Extensao(tipo);
                    if(extensao==null) throw new InvalidOperationException("O servidor devolveu um arquivo que não é foto nem vídeo.");
                    long? tamanho=resposta.Content.Headers.ContentLength;
                    if(tamanho.HasValue && tamanho.Value>Midias.MaximoBytes) throw new InvalidOperationException("O arquivo é grande demais.");
                    Directory.CreateDirectory(Path.GetDirectoryName(parcial));
                    using(var entrada=await resposta.Content.ReadAsStreamAsync())
                    using(var saida=new FileStream(parcial,FileMode.Create,FileAccess.Write)) {
                        var bloco=new byte[81920]; long total=0; int lidos;
                        while((lidos=await entrada.ReadAsync(bloco,0,bloco.Length,prazo.Token))>0) {
                            total+=lidos;
                            if(total>Midias.MaximoBytes) throw new InvalidOperationException("O arquivo é grande demais.");
                            await saida.WriteAsync(bloco,0,lidos,prazo.Token);
                        }
                    }
                    if(!Midias.Confere(parcial,extensao)) throw new InvalidOperationException("O arquivo recebido não é a mídia esperada.");
                    string final=destinoSemExtensao+"."+extensao;
                    if(File.Exists(final)) File.Delete(final);
                    File.Move(parcial,final);
                    return final;
                }
            } catch(OperationCanceledException) {
                throw new InvalidOperationException("O download demorou demais. Tente de novo.");
            } catch(HttpRequestException) {
                throw new InvalidOperationException("A conexão com o Solo Bot falhou.");
            } finally { try { if(File.Exists(parcial)) File.Delete(parcial); } catch { } }
        }
        async Task<Dictionary<string,object>> Json(HttpRequestMessage pedido,int segundos) {
            try {
                using(var prazo=new CancellationTokenSource(TimeSpan.FromSeconds(segundos)))
                using(pedido)
                using(var resposta=await http.SendAsync(pedido,prazo.Token)) {
                    string texto=await resposta.Content.ReadAsStringAsync();
                    if(!resposta.IsSuccessStatusCode) throw Falha(resposta,texto);
                    return new JavaScriptSerializer { MaxJsonLength=16*1024*1024 }.Deserialize<Dictionary<string,object>>(texto) ?? new Dictionary<string,object>();
                }
            } catch(OperationCanceledException) {
                throw new InvalidOperationException("O Solo Bot demorou para responder. Confira a fila antes de repetir o pedido.");
            } catch(HttpRequestException) {
                throw new InvalidOperationException("A conexão com o Solo Bot falhou. Confira a internet e tente de novo.");
            }
        }
        static Exception Falha(HttpResponseMessage resposta,string texto) {
            string detalhe="O Solo Bot respondeu HTTP "+(int)resposta.StatusCode+".";
            try {
                var dados=new JavaScriptSerializer().Deserialize<Dictionary<string,object>>(texto);
                object valor; if(dados!=null && dados.TryGetValue("detail",out valor) && valor is string) detalhe=(string)valor;
            } catch { }
            if(resposta.StatusCode==HttpStatusCode.NotFound && detalhe=="Not Found")
                detalhe="O Solo Bot no servidor ainda não tem o Estúdio. Atualize o servidor e tente de novo.";
            if(resposta.StatusCode==HttpStatusCode.Unauthorized) return new UnauthorizedAccessException(detalhe);
            if(resposta.StatusCode==HttpStatusCode.Forbidden) return new EstudioNegado(detalhe);
            return new InvalidOperationException(detalhe);
        }
        public void Dispose() { http.Dispose(); }
    }

    /// <summary>A pasta visível dos resultados: Imagens\Solo Camarim\AAAA-MM-DD\00123-animafoto.mp4.</summary>
    public sealed class Midias {
        public const string Host="midia.camarim.local";
        public const long MaximoBytes=60L*1024*1024;      // o servidor entrega vídeos de até 50 MB
        public static readonly Regex Nome=new Regex(@"^(\d{1,9})-[a-z_]{1,16}\.(jpg|png|webp|mp4)$");
        static readonly Regex Dia=new Regex(@"^\d{4}-\d{2}-\d{2}$");
        public readonly string Raiz;
        readonly Dictionary<int,string> porId=new Dictionary<int,string>();    // id do pedido → "2026-12-01/00123-animafoto.mp4"
        readonly object trava=new object();

        public Midias(string raiz=null) {
            Raiz=raiz ?? Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.MyPictures),"Solo Camarim");
            Indexar();
        }
        public static string Extensao(string mime) {
            switch((mime ?? "").ToLowerInvariant()) {
                case "image/jpeg": return "jpg";
                case "image/png": return "png";
                case "image/webp": return "webp";
                case "video/mp4": return "mp4";
                default: return null;
            }
        }
        public static string MimeDoArquivo(string caminho) {
            switch(Path.GetExtension(caminho ?? "").ToLowerInvariant()) {
                case ".jpg": case ".jpeg": return "image/jpeg";
                case ".png": return "image/png";
                case ".webp": return "image/webp";
                case ".mp4": return "video/mp4";
                default: return null;
            }
        }
        /// <summary>O começo do arquivo é do tipo que a extensão diz (um .exe não passa por foto).</summary>
        public static bool Confere(string caminho,string extensao) {
            var b=new byte[12]; int n;
            using(var f=new FileStream(caminho,FileMode.Open,FileAccess.Read,FileShare.Read)) n=f.Read(b,0,b.Length);
            if(n<12) return false;
            switch(extensao) {
                case "jpg": return b[0]==0xFF && b[1]==0xD8 && b[2]==0xFF;
                case "png": return b[0]==0x89 && b[1]=='P' && b[2]=='N' && b[3]=='G';
                case "webp": return b[0]=='R' && b[1]=='I' && b[2]=='F' && b[3]=='F' && b[8]=='W' && b[9]=='E' && b[10]=='B' && b[11]=='P';
                case "mp4": return b[4]=='f' && b[5]=='t' && b[6]=='y' && b[7]=='p';
                default: return false;
            }
        }
        public static string NomeBase(int id,string comando) {
            string limpo=Regex.Replace((comando ?? "").ToLowerInvariant(),"[^a-z_]","");
            if(limpo.Length==0) limpo="resultado";
            if(limpo.Length>16) limpo=limpo.Substring(0,16);
            return id.ToString("D5")+"-"+limpo;
        }
        public static string PastaDoDia(DateTime quando) { return quando.ToString("yyyy-MM-dd"); }
        /// <summary>A data local em que o pedido ficou pronto ("2026-12-01T03:10:00Z" vem em UTC); sem data, hoje.</summary>
        public static DateTime DiaDe(string concluidoEm,DateTime agora) {
            DateTime lido;
            if(!String.IsNullOrEmpty(concluidoEm) && DateTime.TryParse(concluidoEm,System.Globalization.CultureInfo.InvariantCulture,
                System.Globalization.DateTimeStyles.AdjustToUniversal|System.Globalization.DateTimeStyles.AssumeUniversal,out lido)) return lido.ToLocalTime();
            return agora;
        }
        void Indexar() {
            lock(trava) {
                porId.Clear();
                if(!Directory.Exists(Raiz)) return;
                foreach(var pasta in Directory.GetDirectories(Raiz)) {
                    string dia=Path.GetFileName(pasta);
                    if(!Dia.IsMatch(dia)) continue;
                    foreach(var arquivo in Directory.GetFiles(pasta)) {
                        var m=Nome.Match(Path.GetFileName(arquivo));
                        if(m.Success) porId[Int32.Parse(m.Groups[1].Value)]=dia+"/"+Path.GetFileName(arquivo);
                    }
                }
            }
        }
        public string Caminho(int id) {
            lock(trava) {
                string rel;
                if(!porId.TryGetValue(id,out rel)) return null;
                string completo=Path.Combine(Raiz,rel.Replace('/',Path.DirectorySeparatorChar));
                if(File.Exists(completo)) return completo;
                porId.Remove(id);              // a pessoa apagou ou moveu o arquivo: baixa de novo se o servidor ainda tiver
                return null;
            }
        }
        public bool Tem(int id) { return Caminho(id)!=null; }
        public string Url(int id) {
            lock(trava) {
                string rel;
                if(!porId.TryGetValue(id,out rel)) return null;
                return "https://"+Host+"/"+rel;
            }
        }
        public string DestinoSemExtensao(int id,string comando,DateTime dia) {
            return Path.Combine(Raiz,PastaDoDia(dia),NomeBase(id,comando));
        }
        public void Registrar(int id,string caminhoCompleto) {
            string dia=Path.GetFileName(Path.GetDirectoryName(caminhoCompleto)), nome=Path.GetFileName(caminhoCompleto);
            if(!Dia.IsMatch(dia) || !Nome.IsMatch(nome)) throw new InvalidOperationException("Nome de mídia inesperado.");
            lock(trava) porId[id]=dia+"/"+nome;
        }
    }

    /// <summary>Regras da tela que valem também aqui (a tela desabilita o botão; isto impede o pedido vazio de sair).</summary>
    public static class RegrasEstudio {
        public static readonly string[] Acoes={ "animafoto","estender","continuar","corte","fotoedit" };
        public const int DuracaoMin=3, DuracaoMax=15, DuracaoPadrao=6;
        public const int FotoMax=20*1024*1024, VideoMax=50*1024*1024, AudioMax=20*1024*1024;
        public const int GravarMin=10, GravarMax=60;
        /// <summary>Animar, Editar e Estender exigem texto; só Continuar e Corte aceitam vazio (a IA decide).</summary>
        public static bool ExigeTexto(string comando) { return comando=="animafoto" || comando=="fotoedit" || comando=="estender"; }
        public static bool TemDuracao(string comando) { return comando!="fotoedit"; }
        /// <summary>Aba Admin: o link do painel de uso de uma conta da nuvem só abre se for https no site da Modal.</summary>
        public static bool PainelPermitido(string texto,out Uri url) {
            url=null;
            if(String.IsNullOrEmpty(texto) || !Uri.TryCreate(texto,UriKind.Absolute,out url)) return false;
            if(url.Scheme!=Uri.UriSchemeHttps || !String.Equals(url.Host,"modal.com",StringComparison.OrdinalIgnoreCase) || !String.IsNullOrEmpty(url.UserInfo)) { url=null; return false; }
            return true;
        }
        public static string Validar(string comando,string texto,int? duracao) {
            if(Array.IndexOf(Acoes,comando)<0) return "Ação desconhecida.";
            if(ExigeTexto(comando) && String.IsNullOrWhiteSpace(texto)) return "Escreva o que deve acontecer antes de enviar.";
            if((texto ?? "").Length>1500) return "O texto passa de 1500 caracteres.";
            if(TemDuracao(comando) && duracao.HasValue && (duracao.Value<DuracaoMin || duracao.Value>DuracaoMax)) return "A duração vai de "+DuracaoMin+" a "+DuracaoMax+" segundos.";
            return null;
        }
        /// <summary>O arquivo escolhido serve de base? Devolve o motivo da recusa, ou null.</summary>
        public static string ValidarMidia(string caminho,long tamanho,bool aceitaVideo) {
            string mime=Midias.MimeDoArquivo(caminho);
            if(mime==null || (mime=="video/mp4" && !aceitaVideo))
                return aceitaVideo ? "Use uma foto JPG, PNG ou WebP, ou um vídeo .mp4." : "Use uma foto JPG, PNG ou WebP.";
            if(tamanho<=0) return "O arquivo está vazio.";
            if(mime=="video/mp4" && tamanho>VideoMax) return "O vídeo passa de 50 MB. Corte ou comprima antes.";
            if(mime!="video/mp4" && tamanho>FotoMax) return "A foto passa de 20 MB.";
            return null;
        }
        public static string MimeDoAudio(string caminho) {
            switch(Path.GetExtension(caminho ?? "").ToLowerInvariant()) {
                case ".wav": return "audio/wav";
                case ".mp3": return "audio/mpeg";
                case ".ogg": case ".opus": return "audio/ogg";
                case ".m4a": return "audio/mp4";
                case ".aac": return "audio/aac";
                case ".webm": return "audio/webm";
                default: return null;
            }
        }
        /// <summary>De quantos em quantos tiques de 4 s consultar o servidor.</summary>
        public static int Intervalo(bool paginaVisivel,bool haAbertos) {
            if(paginaVisivel) return haAbertos ? 1 : 4;          // 4 s com pedido aberto; 16 s só para notar novidades
            return haAbertos ? 5 : 15;                           // em segundo plano: 20 s e 60 s, só para a notificação
        }
        public static double SegundosPcm(long bytes) { return bytes/32000.0; }   // mono, 16 kHz, 16 bits
    }

    /// <summary>Liga a tela ao servidor: consulta, envia, baixa a mídia, avisa quando um resultado fica pronto e grava a voz.</summary>
    sealed class Estudio : IDisposable {
        readonly Form dono;
        readonly Vista tela;
        readonly Nucleo bella;
        readonly NotifyIcon tray;
        public readonly Midias Midias=new Midias();
        readonly Importados importados;
        public readonly Editor Editor;
        int[] corrente=new int[0];
        string historia="";                                   // os títulos da corrente do vídeo base, na ordem (a cena até aqui)
        int ultimoParaOEditor;
        JanelaImportarSite janelaImportar;
        readonly System.Windows.Forms.Timer relogio=new System.Windows.Forms.Timer { Interval=4000 };
        readonly System.Windows.Forms.Timer relogioVoz=new System.Windows.Forms.Timer { Interval=120 };
        readonly HashSet<int> abertos=new HashSet<int>();
        readonly HashSet<int> naFila=new HashSet<int>();
        readonly List<object[]> downloads=new List<object[]>();      // a base, o vídeo base e os resultados novos passam na frente
        readonly HashSet<int> semArquivo=new HashSet<int>();
        string pagina="conversa", acesso, pessoaCaminho;
        bool consultando, baixando, negado, encerrado, primeiraConsulta=true;
        int tiques, maiorVisto;
        // Gravação da amostra de voz (mono 16 kHz, o mesmo formato da escuta).
        Microphone gravador;
        MemoryStream gravacao;
        readonly object travaVoz=new object();
        volatile int nivelVoz;
        bool retomarEscuta;
        byte[] amostra;
        public Func<bool> EmSegundoPlano=()=>false;
        public Action Abrir=()=>{ };

        public Estudio(Form janela,Vista vista,Nucleo nucleo,NotifyIcon icone) {
            dono=janela; tela=vista; bella=nucleo; tray=icone;
            importados=new Importados(Midias.Raiz);
            Editor=new Editor(janela,vista,
                origem=> { var partes=origem.Split(new[] { ':' },2); return partes[0]=="render" ? Midias.Caminho(Int32.Parse(partes[1])) : importados.Caminho(partes[1]); },
                EnviarBaseDoEditor,nome=>importados.Reservar(nome),()=> { var _=PostarImportados(null); },EnviarFinalDoEditor,EnviarTrechoDoEditor,EnviarCasalDoEditor);
            relogio.Tick+=async(s,e)=>await Tique();
            relogioVoz.Tick+=(s,e)=>NivelDaVoz();
            tray.BalloonTipClicked+=(s,e)=>{ if(!encerrado) { Abrir(); tela.Postar(new {tipo="ir",pagina="galeria"}); } };
        }
        public void Iniciar() { relogio.Start(); }

        ClienteEstudio Novo() {
            if(!bella.TemChave) throw new InvalidOperationException("Salve a chave em Configurações para usar o Estúdio.");
            return new ClienteEstudio(bella.Config.Server,bella.Config.Key);
        }
        bool PaginaVisivel { get { return (pagina=="estudio" || pagina=="galeria") && !EmSegundoPlano(); } }

        // ── Leitura do JSON (o JavaScriptSerializer devolve dicionários e listas soltas) ──
        static Dictionary<string,object> Obj(object o) { return o as Dictionary<string,object>; }
        static IEnumerable<Dictionary<string,object>> Itens(object o) {
            var lista=o as IEnumerable;
            if(lista==null || o is string) yield break;
            foreach(var item in lista) { var d=item as Dictionary<string,object>; if(d!=null) yield return d; }
        }
        static object Em(Dictionary<string,object> d,string chave) { object v; return d!=null && d.TryGetValue(chave,out v) ? v : null; }
        static int Inteiro(object v) { try { return v==null || v is string || v is bool ? 0 : Convert.ToInt32(v); } catch { return 0; } }
        static string Texto(object v) { return v as string; }

        // ── Da tela ──
        public async Task<bool> Receber(Dictionary<string,object> d) {
            string acao=Vista.Texto(d,"acao") ?? "";
            if(acao.StartsWith("editor_",StringComparison.Ordinal)) { await Editor.Receber(d); return true; }
            if(acao=="pagina") { pagina=Vista.Texto(d,"nome") ?? "conversa"; if(pagina!="vozes") await PararGravacao(true); return true; }
            if(acao.StartsWith("admin_",StringComparison.Ordinal)) { await Admin(acao,d); return true; }
            if(!acao.StartsWith("estudio_",StringComparison.Ordinal) && !acao.StartsWith("galeria_",StringComparison.Ordinal)
                && !acao.StartsWith("vozes_",StringComparison.Ordinal) && !acao.StartsWith("midia_",StringComparison.Ordinal)
                && !acao.StartsWith("criar_",StringComparison.Ordinal) && !acao.StartsWith("importar_",StringComparison.Ordinal)) return false;
            string destino=Onde(Vista.Texto(d,"destino"));           // "local", "nuvem" ou null (o padrão da conta)
            try {
                switch(acao) {
                    case "estudio_abrir": await Consultar(true,true); await Acoes(); break;
                    case "estudio_acao": await Acao(Vista.Texto(d,"comando"),Vista.Texto(d,"texto"),Vista.Inteiro(d,"duracao"),destino); break;
                    case "estudio_acoes": await Acoes(); break;
                    case "estudio_destino": await Simples("destino","/api/bella/estudio/destino",new {destino=destino ?? "local"}); break;
                    case "estudio_refazer":
                        // um Dançar (Animate 2) só roda na nuvem: no PC ele é refeito com o Dançar comum (o campo só vai quando é o caso)
                        if(Vista.Logico(d,"animate1")==true) await Simples("refazer","/api/bella/estudio/refazer",new {id=Vista.Inteiro(d,"id") ?? 0,destino="local",animate1=true});
                        else await Simples("refazer","/api/bella/estudio/refazer",new {id=Vista.Inteiro(d,"id") ?? 0,destino=destino ?? "local"});
                        break;
                    case "estudio_ref_escolher": EscolherReferencia(Vista.Texto(d,"tipo")); break;
                    case "estudio_danca": await Dancar(Vista.Texto(d,"video") ?? Vista.Texto(d,"origem"),Vista.Texto(d,"foto"),Vista.Texto(d,"modelo"),
                        Vista.Logico(d,"recortar")==true,NumeroDe(d,"ini"),NumeroDe(d,"fim"),Vista.Inteiro(d,"duracao"),destino,Vista.Texto(d,"versao"),Vista.Texto(d,"cenario"),Vista.Texto(d,"midia")); break;
                    case "estudio_modelo_galeria": await GaleriaDaModelo(Vista.Texto(d,"modelo")); break;
                    case "estudio_modelo_foto": await FotoDaModelo(Vista.Texto(d,"modelo"),Vista.Texto(d,"id")); break;
                    case "estudio_workflow": {
                        string wf=Vista.Texto(d,"workflow") ?? "";
                        if(!Regex.IsMatch(wf,"^[a-z0-9_]{1,40}$")) throw new InvalidOperationException("Não conheço esse workflow.");
                        await ComArquivo("workflow","/api/bella/estudio/workflow/"+wf,Vista.Texto(d,"origem"),Vista.Texto(d,"texto"),Vista.Inteiro(d,"duracao"),destino,false);
                        break; }
                    case "estudio_escolher": Escolher(Vista.Texto(d,"alvo"),Vista.Texto(d,"descricao")); break;
                    case "estudio_soltar": await Soltou(Vista.Texto(d,"alvo"),Vista.Texto(d,"descricao"),Em(d,"_arquivos") as string[]); break;
                    case "estudio_pessoa": await Pessoa(Vista.Texto(d,"texto"),destino); break;
                    case "estudio_pessoa_tirar": pessoaCaminho=null; tela.Postar(new {tipo="estudio_pessoa_foto",nome=(string)null,previa=(string)null}); break;
                    case "estudio_video_base": await Simples("video_base","/api/bella/estudio/video-base",new {id=Vista.Inteiro(d,"id") ?? 0}); break;
                    case "estudio_cancelar": await Simples("cancelar","/api/bella/estudio/cancelar",new {id=Vista.Inteiro(d,"id") ?? 0}); break;
                    case "estudio_autorender": await Simples("autorender","/api/bella/estudio/autorender",new {ligado=Vista.Logico(d,"ligado")==true}); break;
                    case "estudio_modelo": await Simples("modelo","/api/bella/estudio/modelo",new {id=Vista.Texto(d,"id")},true); break;
                    case "galeria_listar": await Galeria(Vista.Texto(d,"tipo"),Vista.Texto(d,"modelo"),Vista.Inteiro(d,"antes") ?? 0); break;
                    case "galeria_base": await UsarComoBase(Vista.Inteiro(d,"id") ?? 0,Vista.Texto(d,"midia")); break;
                    case "midia_pasta": AbrirPasta(Vista.Inteiro(d,"id")); break;
                    case "midia_salvar": Salvar(Vista.Inteiro(d,"id") ?? 0); break;
                    case "criar_listar": await CriarListar(Vista.Inteiro(d,"antes") ?? 0); break;
                    case "criar_fio": await CriarFio(Vista.Inteiro(d,"id") ?? 0); break;
                    case "criar_gerar": await CriarGerar(Vista.Texto(d,"texto"),Vista.Inteiro(d,"origem") ?? 0,Vista.Logico(d,"animar")==true,Vista.Inteiro(d,"duracao"),Vista.Logico(d,"reenviar")==true,destino); break;
                    case "criar_escolher": CriarEscolher(); break;
                    case "criar_soltar": await CriarArquivo((Em(d,"_arquivos") as string[] ?? new string[0]).FirstOrDefault()); break;
                    case "criar_imagem": await CriarColada(Vista.Texto(d,"dataUrl")); break;
                    case "importar_listar": await PostarImportados(null); break;
                    case "importar_escolher": await ImportarArquivos(); break;
                    case "importar_soltar": await ImportarCaminhos(Em(d,"_arquivos") as string[]); break;
                    case "importar_link": case "importar_instagram": AbrirSiteDeImportar(Vista.Texto(d,"link")); break;
                    case "importar_pasta": Process.Start("explorer.exe","/select,\""+importados.Caminho(Vista.Texto(d,"nome"))+"\""); break;
                    case "importar_base": await ImportadoComoBase(Vista.Texto(d,"nome")); break;
                    case "importar_criar": await CriarArquivo(importados.Caminho(Vista.Texto(d,"nome"))); break;
                    case "vozes_listar": await Vozes(); break;
                    case "vozes_usar": await Voz("usar","/api/bella/vozes/usar",new {voice_id=Vista.Texto(d,"id")}); break;
                    case "vozes_apagar": await Voz("apagar","/api/bella/vozes/apagar",new {voice_id=Vista.Texto(d,"id")}); break;
                    case "vozes_testar": await Testar(Vista.Texto(d,"id")); break;
                    case "vozes_gravar": await Gravar(); break;
                    case "vozes_parar": await PararGravacao(false); break;
                    case "vozes_descartar": await PararGravacao(true); amostra=null; tela.Postar(new {tipo="vozes_gravacao",estado="vazia"}); break;
                    case "vozes_clonar": await Clonar(Vista.Texto(d,"nome"),Vista.Texto(d,"origem")); break;
                    case "vozes_repetir": await Repetir(); break;
                }
            } catch(EstudioNegado e) { Bloquear(e.Message); }
            catch(UnauthorizedAccessException e) { Bloquear(e.Message); }
            catch(Exception e) { tela.Postar(new {tipo="estudio_resposta",pedido=acao,ok=false,texto=e.Message}); }
            return true;
        }
        // ── Aba Admin (só a conta dona; o servidor responde 403 a qualquer outra e a aba some) ──
        Dictionary<string,object> ultimoAdmin;
        async Task Admin(string acao,Dictionary<string,object> d) {
            try {
                Dictionary<string,object> r;
                string conta=Vista.Texto(d,"conta");
                switch(acao) {
                    case "admin_consultar":
                        using(var c=Novo()) ultimoAdmin=await c.Ler("/api/bella/admin/nuvem");
                        if(!encerrado) tela.Postar(new {tipo="admin_estado",dados=ultimoAdmin});
                        return;
                    case "admin_painel": AbrirPainel(conta); return;
                    case "admin_escolha": using(var c=Novo()) r=await c.Mandar("/api/bella/admin/nuvem/escolha",new {escolha=Vista.Texto(d,"escolha")},40); break;
                    case "admin_disponivel": using(var c=Novo()) r=await c.Mandar("/api/bella/admin/nuvem/disponivel",new {conta=conta,confirmar=true},40); break;
                    case "admin_teto": {
                        object v; double teto=d!=null && d.TryGetValue("teto",out v) && v!=null && !(v is string) && !(v is bool) ? Convert.ToDouble(v) : 0;
                        using(var c=Novo()) r=await c.Mandar("/api/bella/admin/nuvem/teto",new {conta=conta,teto_usd=teto,confirmar=true},40);
                        break;
                    }
                    default: return;
                }
                var painel=Obj(Em(r,"painel"));
                if(painel!=null) ultimoAdmin=painel;
                tela.Postar(new {tipo="admin_resposta",ok=Em(r,"ok") is bool && (bool)Em(r,"ok"),texto=Texto(Em(r,"texto")),aviso=Texto(Em(r,"aviso")),dados=painel});
            } catch(EstudioNegado e) { tela.Postar(new {tipo="admin_negado",texto=e.Message}); }
            catch(UnauthorizedAccessException e) { tela.Postar(new {tipo="admin_negado",texto=e.Message}); }
            catch(Exception e) { tela.Postar(new {tipo="admin_resposta",ok=false,texto=e.Message}); }
        }
        /// <summary>O painel de uso da conta na nuvem, no navegador: só o link que o servidor mandou, e só se for do site
        /// da Modal (https://modal.com/...). Nenhuma chave ou token vai junto.</summary>
        void AbrirPainel(string conta) {
            var lista=Em(ultimoAdmin,"contas");
            foreach(var c in Itens(lista)) {
                if(Texto(Em(c,"nome"))!=conta) continue;
                Uri url;
                if(RegrasEstudio.PainelPermitido(Texto(Em(c,"painel")),out url))
                    Process.Start(new ProcessStartInfo { FileName=url.AbsoluteUri, UseShellExecute=true });
                return;
            }
        }

        void Bloquear(string texto) {
            negado=true;
            tela.Postar(new {tipo="estudio_bloqueado",texto=texto});
        }

        // ── Consulta periódica: 4 s com pedido aberto e a página à vista; mais devagar em segundo plano ──
        async Task Tique() {
            if(encerrado || !bella.TemChave) return;
            string agora=bella.Config.Server+"\n"+bella.Config.Key;
            if(acesso!=agora) { acesso=agora; negado=false; primeiraConsulta=true; abertos.Clear(); naFila.Clear(); maiorVisto=0; }
            if(negado) return;
            tiques++;
            if(tiques % RegrasEstudio.Intervalo(PaginaVisivel,abertos.Count>0)!=0) return;
            await Consultar(false,false);
        }
        async Task Consultar(bool comModelos,bool avisarErro) {
            if(consultando || encerrado) return;
            if(!bella.TemChave) { if(avisarErro) Bloquear("Salve a chave em Configurações para usar o Estúdio."); return; }
            consultando=true;
            try {
                Dictionary<string,object> estado;
                using(var c=Novo()) estado=await c.Ler("/api/bella/estudio/estado"+(comModelos ? "?modelos=1" : ""));
                if(encerrado) return;
                negado=false;
                Acompanhar(estado);
                tela.Postar(new {tipo="estudio_estado",dados=estado,arquivos=Urls(estado)});
            } catch(EstudioNegado e) { Bloquear(e.Message); }
            catch(UnauthorizedAccessException e) { Bloquear(e.Message); }
            catch(Exception e) { if(avisarErro || PaginaVisivel) tela.Postar(new {tipo="estudio_erro",texto=e.Message}); }
            finally { consultando=false; }
        }
        IEnumerable<Dictionary<string,object>> Citados(Dictionary<string,object> estado) {
            foreach(string chave in new[] { "base","video_base" }) { var d=Obj(Em(estado,chave)); if(d!=null) yield return d; }
            foreach(string chave in new[] { "resultados","linha_do_tempo","fila","itens","abertos" }) foreach(var d in Itens(Em(estado,chave))) yield return d;
        }
        Dictionary<string,string> Urls(Dictionary<string,object> estado) {
            var urls=new Dictionary<string,string>();
            foreach(var item in Citados(estado)) {
                int id=Inteiro(Em(item,"id"));
                if(id>0 && Midias.Tem(id)) urls[id.ToString()]=Midias.Url(id);
            }
            return urls;
        }
        /// <summary>Guarda o que chegou (o servidor apaga os antigos) e avisa quando um resultado novo fica pronto.</summary>
        void Acompanhar(Dictionary<string,object> estado) {
            var agoraNaFila=new HashSet<int>();
            foreach(var p in Itens(Em(estado,"fila"))) agoraNaFila.Add(Inteiro(Em(p,"id")));
            var prontos=new List<Dictionary<string,object>>();
            int maior=maiorVisto;
            foreach(var r in Itens(Em(estado,"resultados"))) {
                int id=Inteiro(Em(r,"id"));
                if(id>maiorVisto || naFila.Contains(id)) prontos.Add(r);
                if(id>maior) maior=id;
            }
            if(!primeiraConsulta && prontos.Count>0 && EmSegundoPlano()) {
                var r=prontos[0];
                string titulo=Texto(Em(r,"titulo")) ?? "";
                string oque=Texto(Em(r,"tipo"))=="video" ? "Vídeo pronto" : "Foto pronta";
                string texto=prontos.Count>1 ? prontos.Count+" resultados prontos. Veja na Galeria." : oque+(titulo.Length>0 ? ": "+(titulo.Length>90 ? titulo.Substring(0,90)+"…" : titulo) : ".");
                try { tray.ShowBalloonTip(5000,"Solo Camarim",texto,ToolTipIcon.None); } catch { }
            }
            primeiraConsulta=false; maiorVisto=maior;
            naFila.Clear(); foreach(int id in agoraNaFila) naFila.Add(id);
            abertos.Clear(); foreach(int id in agoraNaFila) abertos.Add(id);
            // Ordem de download: a foto base, o vídeo base e os resultados (do mais novo ao mais antigo); só depois os
            // trechos antigos da linha do tempo, que são vídeos grandes e não podem segurar o que a pessoa está vendo.
            foreach(var item in Itens(Em(estado,"linha_do_tempo"))) Guardar(item,false);
            var urgentes=new List<Dictionary<string,object>>();
            foreach(string chave in new[] { "base","video_base" }) { var d=Obj(Em(estado,chave)); if(d!=null) urgentes.Add(d); }
            urgentes.AddRange(Itens(Em(estado,"resultados")));
            for(int i=urgentes.Count-1;i>=0;i--) Guardar(urgentes[i],true);
            foreach(var r in Itens(Em(estado,"resultados"))) {
                int id=Inteiro(Em(r,"id"));
                int de=Inteiro(Em(r,"de")); if(de>0) trechoDe[id]=de;
                if(Texto(Em(r,"comando"))=="trecho" && Texto(Em(r,"status"))=="pronto" && !trechosVistos.Contains(id) && Midias.Tem(id)) { var _=OferecerTrecho(id); }
                if(Texto(Em(r,"comando"))=="casal" && Texto(Em(r,"status"))=="pronto" && !imagensVistas.Contains(id) && Midias.Tem(id)) { var _=OferecerImagem(id); }
            }
            // Editor: se a continuação de um projeto ficou pronta, ele encaixa só o trecho novo (quando o arquivo já estiver aqui).
            var linha=new List<Dictionary<string,object>>(Itens(Em(estado,"linha_do_tempo")));
            corrente=linha.Select(t=>Inteiro(Em(t,"id"))).ToArray();
            historia=string.Join(" ",linha.Select(t=>(Texto(Em(t,"titulo")) ?? "").Trim()).Where(t=>t.Length>0 && t!="vídeo enviado").Select(t=>t.TrimEnd('.')+"."));
            AvisarEditor();
        }
        void AvisarEditor() {
            for(int i=corrente.Length-1;i>0;i--) {              // o mais novo da corrente que já está neste computador
                int id=corrente[i];
                if(!Midias.Tem(id)) continue;
                if(id!=ultimoParaOEditor) { ultimoParaOEditor=id; var _=Editor.AoVideoPronto(corrente,id,Midias.Caminho(id),abertos.Count==0); }
                break;
            }
        }
        /// <summary>O editor pede o trecho de um espaço vazio: o quadro do fim vai primeiro (o servidor devolve o id dele) e o
        /// do começo vai com o pedido. Devolve o id do pedido na fila.</summary>
        async Task<int> EnviarTrechoDoEditor(byte[] primeiro,byte[] ultimo,string texto,int duracao,string modo,string destino) {
            string onde=Onde(destino)!=null ? "&destino="+destino : "";
            Dictionary<string,object> r; int fim=0;
            if(ultimo!=null) {                        // só o modo "ligar" tem quadro de chegada
                using(var c=Novo()) r=await c.Enviar("/api/bella/estudio/trecho/quadro"+(onde.Length>0 ? "?"+onde.Substring(1) : ""),ultimo,"image/jpeg",null,120);
                fim=Inteiro(Em(r,"id"));
                if(fim<=0) throw new InvalidOperationException("O servidor não aceitou o quadro do fim do espaço.");
            }
            modo=Array.IndexOf(new[] { "ligar","continuar","estender","animar","corte" },modo)<0 ? "ligar" : modo;
            using(var c=Novo()) r=await c.Enviar("/api/bella/estudio/trecho?fim="+fim+"&duracao="+duracao+"&modo="+modo+onde,primeiro,"image/jpeg",new Dictionary<string,string> { {"X-Bella-Descricao",texto ?? ""} },120);
            if(!(Em(r,"ok") is bool) || !(bool)Em(r,"ok")) throw new InvalidOperationException(Texto(Em(r,"texto")) ?? "O servidor não aceitou o pedido do trecho.");
            int id=Inteiro(Em(Obj(Em(r,"pedido")),"id"));
            await Consultar(false,false);
            return id;
        }
        /// <summary>O editor pede a foto do casal: o quadro da segunda pessoa vai primeiro (o servidor devolve o id dele) e o
        /// da primeira vai com o pedido, junto com a ideia. Devolve o id do pedido na fila.</summary>
        async Task<int> EnviarCasalDoEditor(byte[] pessoa1,byte[] pessoa2,string texto,string destino) {
            string onde=Onde(destino)!=null ? "&destino="+destino : "";
            Dictionary<string,object> r;
            using(var c=Novo()) r=await c.Enviar("/api/bella/estudio/trecho/quadro"+(onde.Length>0 ? "?"+onde.Substring(1) : ""),pessoa2,"image/jpeg",null,120);
            int segunda=Inteiro(Em(r,"id"));
            if(segunda<=0) throw new InvalidOperationException("O servidor não aceitou o quadro da segunda pessoa.");
            // a IA olha os dois quadros e monta o prompt antes de responder: dá tempo a ela
            using(var c=Novo()) r=await c.Enviar("/api/bella/estudio/casal?pessoa2="+segunda+onde,pessoa1,"image/jpeg",new Dictionary<string,string> { {"X-Bella-Descricao",texto ?? ""} },180);
            if(!(Em(r,"ok") is bool) || !(bool)Em(r,"ok")) throw new InvalidOperationException(Texto(Em(r,"texto")) ?? "O servidor não aceitou o pedido do casal.");
            int id=Inteiro(Em(Obj(Em(r,"pedido")),"id"));
            await Consultar(false,false);
            return id;
        }
        readonly HashSet<int> trechosVistos=new HashSet<int>();
        readonly Dictionary<int,int> trechoDe=new Dictionary<int,int>();     // trecho do corte de câmera → o pedido da 1ª etapa, que o editor acompanha
        /// <summary>Um trecho gerado para um espaço vazio do editor já está neste computador: o editor o encaixa no projeto.</summary>
        async Task OferecerTrecho(int id) {
            if(!trechosVistos.Add(id)) return;
            bool feito=false;
            int de; trechoDe.TryGetValue(id,out de);
            try { feito=await Editor.AoTrechoPronto(id,Midias.Caminho(id),de); } catch { feito=true; }
            if(!feito) trechosVistos.Remove(id);          // o editor estava ocupado: a próxima consulta tenta de novo
        }
        readonly HashSet<int> imagensVistas=new HashSet<int>();
        /// <summary>A foto do casal pedida pelo editor já está neste computador: o editor a põe no espaço que a pediu.</summary>
        async Task OferecerImagem(int id) {
            if(!imagensVistas.Add(id)) return;
            bool feito=false;
            try { feito=await Editor.AoImagemPronta(id,Midias.Caminho(id)); } catch { feito=true; }
            if(!feito) imagensVistas.Remove(id);
        }
        /// <summary>O editor finaliza um projeto: o vídeo inteiro vai para a Galeria e para o chat. Devolve o id dele no servidor.</summary>
        async Task<int> EnviarFinalDoEditor(string caminho,int continuaDe,string nome) {
            byte[] bytes=await Task.Run(()=>File.ReadAllBytes(caminho));
            string titulo=continuaDe>0 && corrente.Contains(continuaDe) && historia.Length>0 ? historia : (nome ?? "");
            if(titulo.Length>120) titulo=titulo.Substring(0,120);
            Dictionary<string,object> r;
            using(var c=Novo()) r=await c.Enviar("/api/bella/estudio/final",bytes,"video/mp4",new Dictionary<string,string> { {"X-Bella-Descricao",titulo} });
            if(!(Em(r,"ok") is bool) || !(bool)Em(r,"ok")) throw new InvalidOperationException(Texto(Em(r,"texto")) ?? "O servidor não aceitou o vídeo final.");
            int id=Inteiro(Em(Obj(Em(r,"pedido")),"id"));
            GuardarEnviado(Obj(Em(r,"pedido")),caminho);
            await EnviarQuadro(id,caminho);
            await Consultar(false,false);
            return id;
        }
        /// <summary>O vídeo que este computador acabou de enviar já está aqui: a cópia local vale como o download, e a
        /// Galeria mostra na hora, sem esperar a rede devolver o que saiu daqui. Falhar não impede nada (o download cobre).</summary>
        void GuardarEnviado(Dictionary<string,object> pedido,string caminho) {
            try {
                int id=Inteiro(Em(pedido,"id"));
                if(id<=0 || Midias.Tem(id) || Midias.MimeDoArquivo(caminho)!="video/mp4") return;
                string destino=Midias.DestinoSemExtensao(id,Texto(Em(pedido,"comando")) ?? "resultado",Midias.DiaDe(Texto(Em(pedido,"concluido_em")),DateTime.Now))+".mp4";
                Directory.CreateDirectory(Path.GetDirectoryName(destino));
                File.Copy(caminho,destino,true);
                Midias.Registrar(id,destino);
                if(!encerrado) tela.Postar(new {tipo="estudio_midia",id=id,url=Midias.Url(id)});
            } catch { }
        }
        /// <summary>Depois de enviar um vídeo base: manda o último quadro dele (por onde a continuação vê onde o vídeo parou)
        /// e o primeiro (a trava de rosto: a pessoa dos trechos novos é a do vídeo, mesmo que ele termine com o rosto
        /// escondido; sem os quadros, o servidor usa a foto base da modelo selecionada). Falhar não impede nada.</summary>
        async Task EnviarQuadro(int id,string video) {
            if(id<=0) return;
            try {
                byte[] quadro=await Ffmpeg.UltimoQuadro(video);
                if(quadro==null) return;
                using(var c=Novo()) await c.Enviar("/api/bella/estudio/quadro/"+id,quadro,"image/jpeg",null,60);
                byte[] rosto=await Ffmpeg.UltimoQuadro(video,true);
                if(rosto!=null) using(var c=Novo()) await c.Enviar("/api/bella/estudio/quadro/"+id+"?qual=rosto",rosto,"image/jpeg",null,60);
            } catch { }
        }
        /// <summary>O editor manda o vídeo editado como vídeo base (a mesma rota do Estúdio). Devolve o id dele no servidor.
        /// Se ele continua a corrente que está no Estúdio, a história dela vai junto, para o /continuar não perder a cena.</summary>
        async Task<int> EnviarBaseDoEditor(string caminho,int continuaDe) {
            byte[] bytes=await Task.Run(()=>File.ReadAllBytes(caminho));
            string descricao=continuaDe>0 && corrente.Contains(continuaDe) ? (historia.Length>1500 ? historia.Substring(0,1500) : historia) : "";
            Dictionary<string,object> r;
            using(var c=Novo()) r=await c.Enviar("/api/bella/estudio/base",bytes,"video/mp4",new Dictionary<string,string> { {"X-Bella-Descricao",descricao} });
            if(!(Em(r,"ok") is bool) || !(bool)Em(r,"ok")) throw new InvalidOperationException(Texto(Em(r,"texto")) ?? "O servidor não aceitou o vídeo base.");
            int id=Inteiro(Em(Obj(Em(r,"pedido")),"id"));
            GuardarEnviado(Obj(Em(r,"pedido")),caminho);
            await EnviarQuadro(id,caminho);
            ultimoParaOEditor=id;
            await Consultar(false,false);
            return id;
        }
        void Guardar(Dictionary<string,object> item,bool urgente) {
            int id=Inteiro(Em(item,"id"));
            if(id<=0 || Texto(Em(item,"status"))!="pronto" || !(Em(item,"tem_arquivo") is bool) || !(bool)Em(item,"tem_arquivo")) return;
            if(Midias.Tem(id) || semArquivo.Contains(id)) return;
            int posicao=downloads.FindIndex(espera=>(int)espera[0]==id);
            if(posicao>=0 && !urgente) return;
            var pedido=posicao>=0 ? downloads[posicao] : new object[] { id,Texto(Em(item,"comando")) ?? "resultado",Texto(Em(item,"concluido_em")) };
            if(posicao>=0) downloads.RemoveAt(posicao);
            if(urgente) downloads.Insert(0,pedido); else downloads.Add(pedido);
            if(!baixando) { var _=Baixar(); }
        }
        async Task Baixar() {
            if(baixando) return;
            baixando=true;
            try {
                while(downloads.Count>0 && !encerrado) {
                    var item=downloads[0]; downloads.RemoveAt(0); int id=(int)item[0];
                    try {
                        string destino=Midias.DestinoSemExtensao(id,(string)item[1],Midias.DiaDe((string)item[2],DateTime.Now));
                        string final;
                        using(var c=Novo()) final=await c.Baixar("/api/bella/estudio/arquivo/"+id,destino);
                        Midias.Registrar(id,final);
                        if(Array.IndexOf(corrente,id)>0) AvisarEditor();
                        if((string)item[1]=="trecho") { var _=OferecerTrecho(id); }
                        if((string)item[1]=="casal") { var _=OferecerImagem(id); }
                        if(!encerrado) tela.Postar(new {tipo="estudio_midia",id=id,url=Midias.Url(id)});
                    } catch(EstudioNegado) { break; }
                    catch(UnauthorizedAccessException) { break; }
                    catch(Exception) { semArquivo.Add(id); }      // já saiu do servidor (ou a rede caiu): não insiste a cada consulta
                }
            } finally { baixando=false; }
        }

        // ── A galeria de uma modelo (Solo Models), para o modal do Dançar escolher quem dança. Só as fotos (de todos os
        //    níveis): os vídeos dela não entram. Ficam em Imagens\Solo Camarim\Modelos\<modelo>: "<id>-mini" (a tira) e "<id>" (a foto inteira). ──
        static readonly Regex IdDeModelo=new Regex("^[A-Za-z0-9-]{1,36}$");
        static readonly Regex IdDeMidia=new Regex("^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$");
        int voltaDaGaleria;
        string PastaDaModelo(string modelo) { return Path.Combine(Midias.Raiz,"Modelos",modelo); }
        static bool EFoto(string caminho) { return (Midias.MimeDoArquivo(caminho) ?? "").StartsWith("image/",StringComparison.Ordinal); }
        static string FotoGuardada(string pasta,string nome) {
            return Directory.Exists(pasta) ? Directory.GetFiles(pasta,nome+".*").FirstOrDefault(EFoto) : null;
        }
        static string UrlDaModelo(string modelo,string arquivo) { return "https://"+Midias.Host+"/Modelos/"+modelo+"/"+Path.GetFileName(arquivo); }
        async Task<string> BaixarFotoDaModelo(string rota,string destinoSemExtensao,int segundos) {
            string arquivo;
            using(var c=Novo()) arquivo=await c.Baixar(rota,destinoSemExtensao,segundos);
            if(!EFoto(arquivo)) { try { File.Delete(arquivo); } catch { } throw new InvalidOperationException("O servidor não devolveu uma foto."); }
            return arquivo;
        }
        /// <summary>A lista das fotos da modelo vai para a tela na hora (com o que já está neste computador); as miniaturas
        /// que faltam chegam uma a uma. Escolher outra modelo interrompe a fila de miniaturas desta.</summary>
        async Task GaleriaDaModelo(string modelo) {
            if(modelo==null || !IdDeModelo.IsMatch(modelo)) return;
            int volta=++voltaDaGaleria;
            string pasta=PastaDaModelo(modelo), texto=null;
            var fotos=new List<Dictionary<string,object>>();
            try {
                Dictionary<string,object> r;
                using(var c=Novo()) r=await c.Ler("/api/bella/estudio/modelo/"+modelo+"/galeria",40);
                foreach(var f in Itens(Em(r,"fotos"))) {
                    string id=Texto(Em(f,"id"));
                    if(id==null || !IdDeMidia.IsMatch(id)) continue;
                    string mini=FotoGuardada(pasta,id+"-mini"), inteira=FotoGuardada(pasta,id);
                    fotos.Add(new Dictionary<string,object> { {"id",id},{"capa",Em(f,"capa") is bool && (bool)Em(f,"capa")},{"nivel",Inteiro(Em(f,"nivel"))},
                        {"mini",mini==null ? null : UrlDaModelo(modelo,mini)},{"url",inteira==null ? null : UrlDaModelo(modelo,inteira)} });
                }
                if(fotos.Count==0) texto=Texto(Em(r,"texto")) ?? "Esta modelo não tem fotos liberadas no Solo Models.";
            } catch(EstudioNegado) { throw; }
            catch(UnauthorizedAccessException) { throw; }
            catch(Exception e) { texto=e.Message; }
            if(encerrado) return;
            tela.Postar(new {tipo="estudio_modelo_galeria",modelo=modelo,fotos=fotos,texto=texto});
            foreach(var f in fotos) {
                if(encerrado || volta!=voltaDaGaleria) return;
                if(f["mini"]!=null) continue;
                string id=(string)f["id"];
                try {
                    string arquivo=await BaixarFotoDaModelo("/api/bella/estudio/modelo/"+modelo+"/foto/"+id+"?miniatura=true",Path.Combine(pasta,id+"-mini"),60);
                    if(!encerrado) tela.Postar(new {tipo="estudio_modelo_foto",modelo=modelo,id=id,mini=UrlDaModelo(modelo,arquivo)});
                } catch(EstudioNegado) { return; }
                catch(UnauthorizedAccessException) { return; }
                catch(Exception) { }                    // uma miniatura que não veio não para as outras
            }
        }
        /// <summary>A foto inteira (a escolhida), para a prévia do modal.</summary>
        async Task FotoDaModelo(string modelo,string id) {
            if(modelo==null || id==null || !IdDeModelo.IsMatch(modelo) || !IdDeMidia.IsMatch(id)) return;
            string pasta=PastaDaModelo(modelo), url=null, texto=null;
            try {
                string arquivo=FotoGuardada(pasta,id) ?? await BaixarFotoDaModelo("/api/bella/estudio/modelo/"+modelo+"/foto/"+id,Path.Combine(pasta,id),120);
                url=UrlDaModelo(modelo,arquivo);
            } catch(EstudioNegado) { throw; }
            catch(UnauthorizedAccessException) { throw; }
            catch(Exception e) { texto=e.Message; }
            if(!encerrado) tela.Postar(new {tipo="estudio_modelo_foto",modelo=modelo,id=id,url=url,texto=texto});
        }
        // ── Ações ──
        void Responder(string pedido,Dictionary<string,object> r) {
            bool ok=Em(r,"ok") is bool && (bool)Em(r,"ok");
            tela.Postar(new {tipo="estudio_resposta",pedido=pedido,ok=ok,texto=Texto(Em(r,"texto")) ?? (ok ? "Feito." : "Não deu certo.")});
        }
        async Task Simples(string pedido,string rota,object corpo,bool comModelos=false) {
            Dictionary<string,object> r;
            using(var c=Novo()) r=await c.Mandar(rota,corpo,40);
            if(!r.ContainsKey("ok")) r["ok"]=true;
            if(!r.ContainsKey("texto") && pedido=="modelo") {
                var m=Obj(Em(r,"modelo"));
                r["texto"]="Modelo selecionada: "+(Texto(Em(m,"nome")) ?? "Bella (Legado)")+".";
            }
            Responder(pedido,r);
            await Consultar(comModelos,false);
        }
        /// <summary>Onde o pedido roda: "local" (o ComfyUI do PC) ou "nuvem" (a GPU da Modal). Qualquer outra coisa: o padrão da conta.</summary>
        static string Onde(string destino) { return destino=="local" || destino=="nuvem" ? destino : null; }
        static string Consulta(string destino,int? duracao) {
            var partes=new List<string>();
            if(destino!=null) partes.Add("destino="+destino);
            if(duracao.HasValue && duracao.Value>0) partes.Add("duracao="+duracao.Value);
            return partes.Count==0 ? "" : "?"+String.Join("&",partes);
        }
        /// <summary>As ações do Estúdio, lidas dos manifestos dos workflows no servidor. Servidor antigo (sem a rota): a tela
        /// segue com os botões fixos.</summary>
        async Task Acoes() {
            if(encerrado || negado || !bella.TemChave) return;
            try {
                Dictionary<string,object> r;
                using(var c=Novo()) r=await c.Ler("/api/bella/estudio/acoes");
                if(!encerrado) tela.Postar(new {tipo="estudio_acoes",acoes=Em(r,"acoes"),destino=Texto(Em(r,"destino"))});
            } catch { }
        }
        string referencia;                                   // o arquivo do PC escolhido como referência (o vídeo do Dançar)
        void EscolherReferencia(string tipo) {
            bool foto=tipo=="foto";
            using(var dialogo=new OpenFileDialog { Title=foto ? "Escolha a foto" : "Escolha o vídeo de referência",CheckFileExists=true,Multiselect=false,
                Filter=foto ? "Fotos|*.jpg;*.jpeg;*.png;*.webp" : "Vídeos MP4|*.mp4",
                InitialDirectory=Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.MyPictures),"Solo Camarim") }) {
                if(dialogo.ShowDialog(dono)!=DialogResult.OK) return;
                var info=new FileInfo(dialogo.FileName);
                string erro=RegrasEstudio.ValidarMidia(dialogo.FileName,info.Length,!foto);
                if(erro==null && !foto && Midias.MimeDoArquivo(dialogo.FileName)!="video/mp4") erro="O vídeo de referência precisa ser .mp4.";
                if(erro!=null) throw new InvalidOperationException(erro);
                referencia=dialogo.FileName;
                tela.Postar(new {tipo="estudio_ref",nome=info.Name});
            }
        }
        /// <summary>De onde vem o arquivo de uma ação: o escolhido no PC ("arquivo"), um resultado ("render:12") ou um importado.</summary>
        string CaminhoDaOrigem(string origem) {
            origem=origem ?? "";
            if(origem=="arquivo") return referencia;
            if(origem.StartsWith("render:",StringComparison.Ordinal)) { int id; return Int32.TryParse(origem.Substring(7),out id) ? Midias.Caminho(id) : null; }
            if(origem.StartsWith("importado:",StringComparison.Ordinal)) return importados.Caminho(origem.Substring(10));
            return null;
        }
        static double NumeroDe(Dictionary<string,object> d,string chave) {
            object v; if(!d.TryGetValue(chave,out v) || v==null || v is string || v is bool) return Double.NaN;
            try { return Convert.ToDouble(v,System.Globalization.CultureInfo.InvariantCulture); } catch { return Double.NaN; }
        }
        /// <summary>O Dançar do modal: a foto de quem dança (opcional; sem ela vale a foto base) e o vídeo do movimento.
        /// A foto que só existe neste computador sobe antes, por /estudio/danca/foto, e o id dela vai junto com o vídeo
        /// (um corpo binário por pedido, como o resto do app). Com `recortar`, só o trecho [ini, fim] do vídeo é enviado.</summary>
        /// Com `acao` "danca2" é o Dançar com Animate 2 (só na nuvem): o `cenario` vai na descrição e a IA do servidor monta o texto.
        /// Com `modelo` e `midia`, a foto é a escolhida na galeria da modelo: o servidor a copia e devolve o id, que vai em `foto`.
        async Task Dancar(string video,string foto,string modelo,bool recortar,double ini,double fim,int? duracao,string destino,string acao=null,string cenario=null,string midia=null) {
            string caminho=CaminhoDaOrigem(video);
            if(caminho==null || !File.Exists(caminho)) throw new InvalidOperationException("Escolha antes o vídeo do movimento.");
            if(Midias.MimeDoArquivo(caminho)!="video/mp4" || !Midias.Confere(caminho,"mp4")) throw new InvalidOperationException("O vídeo do movimento precisa ser .mp4.");
            string recorte=null;
            tela.Postar(new {tipo="estudio_enviando",ativo=true,video=true});
            try {
                if(recortar && !Double.IsNaN(ini) && !Double.IsNaN(fim) && fim-ini>=1) {
                    if(!Ffmpeg.Disponivel) throw new InvalidOperationException("Falta o FFmpeg na pasta do Camarim para recortar o vídeo.");
                    recorte=Path.Combine(Path.GetTempPath(),"camarim-danca-"+Guid.NewGuid().ToString("N")+".mp4");
                    var inv=System.Globalization.CultureInfo.InvariantCulture;
                    var r0=await Ffmpeg.Rodar("-ss "+Math.Max(0,ini).ToString("0.###",inv)+" -i \""+caminho+"\" -t "+(fim-ini).ToString("0.###",inv)
                        +" -c:v libopenh264 -b:v 6000k -allow_skip_frames 0 -c:a aac -b:a 192k -movflags +faststart \""+recorte+"\"",null,600);
                    if(r0.Item1!=0 || !File.Exists(recorte) || new FileInfo(recorte).Length<1000) throw new InvalidOperationException("Não consegui recortar o vídeo.");
                    caminho=recorte;
                }
                if(new FileInfo(caminho).Length>RegrasEstudio.VideoMax) throw new InvalidOperationException("O vídeo passa de 50 MB. Escolha um trecho menor.");
                var consulta=new List<string>();
                if(destino!=null) consulta.Add("destino="+destino);
                if(duracao.HasValue && duracao.Value>0) consulta.Add("duracao="+Math.Min(30,duracao.Value));
                if(acao=="danca2") consulta.Add("acao=danca2");
                var textos=acao=="danca2" && !String.IsNullOrWhiteSpace(cenario) ? new Dictionary<string,string> { {"X-Bella-Descricao",cenario.Trim()} } : null;
                foto=foto ?? "";
                if(!String.IsNullOrEmpty(modelo) && IdDeModelo.IsMatch(modelo) && foto.Length==0) {
                    if(!String.IsNullOrEmpty(midia) && IdDeMidia.IsMatch(midia)) {
                        Dictionary<string,object> rf;
                        using(var c=Novo()) rf=await c.Mandar("/api/bella/estudio/modelo/"+modelo+"/foto/"+midia,new {},120);
                        int daModelo=Inteiro(Em(rf,"id"));
                        if(daModelo<=0) throw new InvalidOperationException(Texto(Em(rf,"texto")) ?? "Não consegui usar essa foto da modelo. Escolha outra.");
                        consulta.Add("foto="+daModelo);
                    } else consulta.Add("modelo="+modelo);              // sem foto escolhida: a capa, como antes
                }
                else if(foto.Length>0) {
                    int daGaleria=0; string local=CaminhoDaOrigem(foto);
                    bool noServidor=foto.StartsWith("render:",StringComparison.Ordinal) && Int32.TryParse(foto.Substring(7),out daGaleria) && daGaleria>0;
                    if(!noServidor) {
                        if(local==null || !File.Exists(local)) throw new InvalidOperationException("Essa foto não está mais disponível. Escolha outra.");
                        daGaleria=await EnviarFotoDaDanca(local);
                    }
                    consulta.Add("foto="+daGaleria);
                }
                byte[] bytes=await Task.Run(()=>File.ReadAllBytes(caminho));
                Dictionary<string,object> r;
                using(var c=Novo()) r=await c.Enviar("/api/bella/estudio/danca"+(consulta.Count>0 ? "?"+String.Join("&",consulta) : ""),bytes,"video/mp4",textos,600);
                // a foto da Galeria já saiu do servidor, mas a cópia está aqui: sobe a cópia e tenta de novo
                bool ok=Em(r,"ok") is bool && (bool)Em(r,"ok");
                if(!ok && foto.StartsWith("render:",StringComparison.Ordinal) && (Texto(Em(r,"texto")) ?? "").Contains("essa foto")) {
                    string copia=CaminhoDaOrigem(foto);
                    if(copia!=null && File.Exists(copia)) {
                        consulta.RemoveAll(x=>x.StartsWith("foto=",StringComparison.Ordinal));
                        consulta.Add("foto="+await EnviarFotoDaDanca(copia));
                        using(var c=Novo()) r=await c.Enviar("/api/bella/estudio/danca?"+String.Join("&",consulta),bytes,"video/mp4",textos,600);
                    }
                }
                Responder("danca",r);
            } finally {
                tela.Postar(new {tipo="estudio_enviando",ativo=false,video=false});
                try { if(recorte!=null && File.Exists(recorte)) File.Delete(recorte); } catch { }
            }
            await Consultar(false,false);
        }
        async Task<int> EnviarFotoDaDanca(string caminho) {
            string mime=Midias.MimeDoArquivo(caminho);
            if(mime==null || mime=="video/mp4") throw new InvalidOperationException("A foto precisa ser JPG, PNG ou WebP.");
            if(new FileInfo(caminho).Length>RegrasEstudio.FotoMax) throw new InvalidOperationException("A foto passa de 20 MB.");
            byte[] bytes=await Task.Run(()=>File.ReadAllBytes(caminho));
            Dictionary<string,object> r;
            using(var c=Novo()) r=await c.Enviar("/api/bella/estudio/danca/foto",bytes,mime,null,120);
            int id=Inteiro(Em(r,"id"));
            if(id<=0) throw new InvalidOperationException(Texto(Em(r,"texto")) ?? "O servidor não aceitou a foto.");
            return id;
        }
        /// <summary>Uma ação que leva um arquivo no corpo (o vídeo de referência do Dançar, ou o que um workflow novo pedir).</summary>
        async Task ComArquivo(string pedido,string rota,string origem,string texto,int? duracao,string destino,bool exigeVideo) {
            byte[] bytes=new byte[0]; string mime="application/octet-stream";
            if(exigeVideo || !String.IsNullOrEmpty(origem)) {
                string caminho=CaminhoDaOrigem(origem);
                if(caminho==null || !File.Exists(caminho)) throw new InvalidOperationException(exigeVideo ? "Escolha antes o vídeo de referência." : "Escolha antes o arquivo.");
                mime=Midias.MimeDoArquivo(caminho);
                string erro=RegrasEstudio.ValidarMidia(caminho,new FileInfo(caminho).Length,true);
                if(erro==null && exigeVideo && mime!="video/mp4") erro="O vídeo de referência precisa ser .mp4.";
                if(erro!=null) throw new InvalidOperationException(erro);
                bytes=await Task.Run(()=>File.ReadAllBytes(caminho));
            }
            tela.Postar(new {tipo="estudio_enviando",ativo=true,video=mime=="video/mp4"});
            Dictionary<string,object> r;
            try {
                using(var c=Novo()) r=await c.Enviar(rota+Consulta(destino,duracao),bytes,mime,new Dictionary<string,string> { {"X-Bella-Descricao",(texto ?? "").Trim()} },600);
            } finally { tela.Postar(new {tipo="estudio_enviando",ativo=false,video=false}); }
            Responder(pedido,r);
            await Consultar(false,false);
        }
        async Task Acao(string comando,string texto,int? duracao,string destino=null) {
            texto=(texto ?? "").Trim();
            string erro=RegrasEstudio.Validar(comando,texto,duracao);
            if(erro!=null) throw new InvalidOperationException(erro);
            var corpo=new Dictionary<string,object> { {"comando",comando}, {"texto",texto} };
            if(destino!=null) corpo["destino"]=destino;
            if(RegrasEstudio.TemDuracao(comando) && duracao.HasValue) corpo["duracao"]=duracao.Value;
            // o vídeo base saiu de um projeto do editor: o trecho novo é rascunho (entra no projeto; a entrega é no Finalizar)
            if((comando=="continuar" || comando=="estender" || comando=="corte") && await Editor.BaseDeProjeto(corrente)) corpo["rascunho"]=true;
            Dictionary<string,object> r;
            using(var c=Novo()) r=await c.Mandar("/api/bella/estudio/acao",corpo,170);      // o /continuar e o /corte esperam a IA escrever o trecho
            Responder("acao",r);
            await Consultar(false,false);
        }
        void Escolher(string alvo,string descricao) {
            bool base_=alvo=="base";
            using(var dialogo=new OpenFileDialog { Title=base_ ? "Escolha a foto base ou o vídeo base" : "Escolha a foto da pessoa",CheckFileExists=true,Multiselect=false,
                Filter=base_ ? "Fotos e vídeos|*.jpg;*.jpeg;*.png;*.webp;*.mp4|Fotos|*.jpg;*.jpeg;*.png;*.webp|Vídeos MP4|*.mp4" : "Fotos|*.jpg;*.jpeg;*.png;*.webp" }) {
                if(dialogo.ShowDialog(dono)!=DialogResult.OK) return;
                var _=Recebido(alvo,descricao,dialogo.FileName);
            }
        }
        async Task Soltou(string alvo,string descricao,string[] caminhos) {
            if(caminhos==null || caminhos.Length==0) throw new InvalidOperationException("Não consegui ler o arquivo solto. Use o botão Escolher.");
            await Recebido(alvo,descricao,caminhos[0]);
        }
        async Task Recebido(string alvo,string descricao,string caminho) {
            try {
                var info=new FileInfo(caminho);
                if(!info.Exists) throw new InvalidOperationException("Esse arquivo não está mais disponível.");
                string erro=RegrasEstudio.ValidarMidia(caminho,info.Length,alvo=="base");
                if(erro!=null) throw new InvalidOperationException(erro);
                if(alvo=="base") await EnviarBase(caminho,descricao);
                else {
                    pessoaCaminho=caminho;
                    string previa=await Task.Run(()=>Previa(caminho));
                    tela.Postar(new {tipo="estudio_pessoa_foto",nome=info.Name,previa=previa});
                }
            } catch(EstudioNegado e) { Bloquear(e.Message); }
            catch(Exception e) { tela.Postar(new {tipo="estudio_resposta",pedido="arquivo",ok=false,texto=e.Message}); }
        }
        async Task EnviarBase(string caminho,string descricao) {
            string mime=Midias.MimeDoArquivo(caminho);
            tela.Postar(new {tipo="estudio_enviando",ativo=true,video=mime=="video/mp4"});
            try {
                byte[] bytes=await Task.Run(()=>File.ReadAllBytes(caminho));
                Dictionary<string,object> r;
                using(var c=Novo()) r=await c.Enviar("/api/bella/estudio/base",bytes,mime,
                    new Dictionary<string,string> { {"X-Bella-Descricao",mime=="video/mp4" ? (descricao ?? "").Trim() : ""} });
                if(mime=="video/mp4" && Em(r,"ok") is bool && (bool)Em(r,"ok")) GuardarEnviado(Obj(Em(r,"pedido")),caminho);
                if(mime=="video/mp4" && Em(r,"ok") is bool && (bool)Em(r,"ok")) await EnviarQuadro(Inteiro(Em(Obj(Em(r,"pedido")),"id")),caminho);
                Responder("base",r);
            } finally { tela.Postar(new {tipo="estudio_enviando",ativo=false,video=false}); }
            await Consultar(false,false);
        }
        async Task Pessoa(string texto,string destino=null) {
            if(pessoaCaminho==null || !File.Exists(pessoaCaminho)) throw new InvalidOperationException("Escolha antes a foto da pessoa.");
            string caminho=pessoaCaminho;
            byte[] bytes=await Task.Run(()=>File.ReadAllBytes(caminho));
            Dictionary<string,object> r;
            using(var c=Novo()) r=await c.Enviar("/api/bella/estudio/pessoa"+Consulta(destino,null),bytes,Midias.MimeDoArquivo(caminho),
                new Dictionary<string,string> { {"X-Bella-Texto",(texto ?? "").Trim()} },170);
            Responder("pessoa",r);
            if(Em(r,"ok") is bool && (bool)Em(r,"ok")) { pessoaCaminho=null; tela.Postar(new {tipo="estudio_pessoa_foto",nome=(string)null,previa=(string)null}); }
            await Consultar(false,false);
        }
        /// <summary>Miniatura para a tela (a foto inteira não precisa atravessar a ponte). WebP não tem prévia: mostra só o nome.</summary>
        static string Previa(string caminho) {
            try {
                using(var img=Image.FromFile(caminho)) {
                    double k=Math.Min(1.0,360.0/Math.Max(img.Width,img.Height));
                    using(var mini=new Bitmap(Math.Max(1,(int)(img.Width*k)),Math.Max(1,(int)(img.Height*k)))) {
                        using(var g=Graphics.FromImage(mini)) { g.InterpolationMode=InterpolationMode.HighQualityBicubic; g.DrawImage(img,0,0,mini.Width,mini.Height); }
                        using(var m=new MemoryStream()) { mini.Save(m,ImageFormat.Jpeg); return "data:image/jpeg;base64,"+Convert.ToBase64String(m.ToArray()); }
                    }
                }
            } catch { return null; }
        }

        // ── Galeria ──
        async Task Galeria(string tipo,string modelo,int antes) {
            tipo=tipo=="imagem" || tipo=="video" ? tipo : "";
            string consulta="/api/bella/estudio/resultados?limite=30"+(tipo.Length>0 ? "&tipo="+tipo : "")
                +(String.IsNullOrEmpty(modelo) ? "" : "&modelo="+Uri.EscapeDataString(modelo))+(antes>0 ? "&antes="+antes : "");
            Dictionary<string,object> r;
            using(var c=Novo()) r=await c.Ler(consulta);
            foreach(var item in Itens(Em(r,"itens"))) Guardar(item,false);
            tela.Postar(new {tipo="galeria_itens",itens=Em(r,"itens"),tem_mais=Em(r,"tem_mais") is bool && (bool)Em(r,"tem_mais"),continua=antes>0,arquivos=Urls(r),
                             filtro_tipo=tipo,filtro_modelo=modelo ?? ""});
        }
        /// <summary>Foto: vira a foto base (o mesmo que mandar a foto com /base). Vídeo: vira o vídeo base (/video).</summary>
        async Task UsarComoBase(int id,string midia) {
            if(midia=="video") { await Simples("video_base","/api/bella/estudio/video-base",new {id=id}); return; }
            string caminho=Midias.Caminho(id);
            if(caminho==null) throw new InvalidOperationException("Essa foto ainda não foi baixada para este computador.");
            await EnviarBase(caminho,null);
        }
        void AbrirPasta(int? id) {
            string caminho=id.HasValue ? Midias.Caminho(id.Value) : null;
            if(caminho!=null) { Process.Start("explorer.exe","/select,\""+caminho+"\""); return; }
            Directory.CreateDirectory(Midias.Raiz);
            Process.Start("explorer.exe","\""+Midias.Raiz+"\"");
        }
        void Salvar(int id) {
            string caminho=Midias.Caminho(id);
            if(caminho==null) throw new InvalidOperationException("Esse arquivo ainda não foi baixado para este computador.");
            string extensao=Path.GetExtension(caminho);
            using(var dialogo=new SaveFileDialog { Filter="Arquivo|*"+extensao,FileName=Path.GetFileName(caminho),OverwritePrompt=true,
                InitialDirectory=Environment.GetFolderPath(Environment.SpecialFolder.Desktop) }) {
                if(dialogo.ShowDialog(dono)!=DialogResult.OK) return;
                File.Copy(caminho,dialogo.FileName,true);
                tela.Postar(new {tipo="toast",texto="Cópia salva.",erro=false});
            }
        }

        // ── Criar: uma caixa de texto e o ComfyUI. Sem imagem, gera; com imagem, modifica ou anima (não mexe na foto base). ──
        async Task CriarListar(int antes) {
            Dictionary<string,object> r;
            using(var c=Novo()) r=await c.Ler("/api/bella/criar/itens?limite=30"+(antes>0 ? "&antes="+antes : ""));
            foreach(var item in Itens(Em(r,"itens"))) Guardar(item,false);
            tela.Postar(new {tipo="criar_itens",itens=Em(r,"itens"),abertos=Em(r,"abertos"),tem_mais=Em(r,"tem_mais") is bool && (bool)Em(r,"tem_mais"),continua=antes>0,arquivos=Urls(r)});
        }
        async Task CriarFio(int id) {
            if(id<=0) return;
            Dictionary<string,object> r;
            using(var c=Novo()) r=await c.Ler("/api/bella/criar/fio/"+id);
            var itens=new List<Dictionary<string,object>>(Itens(Em(r,"itens")));
            for(int i=itens.Count-1;i>=0;i--) Guardar(itens[i],true);      // o que está aberto na tela baixa primeiro
            tela.Postar(new {tipo="criar_fio",id=id,itens=Em(r,"itens"),arquivos=Urls(r)});
        }
        async Task CriarGerar(string texto,int origem,bool animar,int? duracao,bool reenviar,string destino=null) {
            texto=(texto ?? "").Trim();
            if(texto.Length==0) throw new InvalidOperationException(animar ? "Escreva o que acontece no vídeo." : "Escreva o prompt.");
            if(texto.Length>8000) throw new InvalidOperationException("O prompt passa de 8000 caracteres.");
            if(animar && origem<=0) throw new InvalidOperationException("Para animar, escolha antes uma imagem.");
            if(origem>0 && reenviar) {
                // O servidor já apagou o arquivo desta imagem: a cópia deste computador volta para lá como uma foto nova.
                string local=Midias.Caminho(origem);
                if(local==null || Midias.MimeDoArquivo(local)=="video/mp4") throw new InvalidOperationException("Essa imagem não está mais disponível para continuar dela.");
                origem=await CriarFoto(await Task.Run(()=>File.ReadAllBytes(local)),Midias.MimeDoArquivo(local),false);
                if(origem<=0) return;
            }
            var corpo=new Dictionary<string,object> { {"texto",texto}, {"animar",animar} };
            if(origem>0) corpo["origem_id"]=origem;
            if(animar && duracao.HasValue) corpo["duracao"]=duracao.Value;
            if(destino!=null) corpo["destino"]=destino;
            Dictionary<string,object> r;
            using(var c=Novo()) r=await c.Mandar("/api/bella/criar/gerar",corpo,170);      // a IA de texto prepara a instrução antes de entrar na fila
            var pedido=Obj(Em(r,"pedido"));
            tela.Postar(new {tipo="criar_resposta",ok=Em(r,"ok") is bool && (bool)Em(r,"ok"),texto=Texto(Em(r,"texto")),pedido=pedido,origem=origem,foto=false});
            await Consultar(false,false);
        }
        /// <summary>Envia uma foto para a galeria do Criar. Devolve o id dela (0 se o servidor recusou).</summary>
        async Task<int> CriarFoto(byte[] bytes,string mime,bool avisar) {
            if(bytes==null || bytes.Length==0) throw new InvalidOperationException("A foto está vazia.");
            if(bytes.Length>RegrasEstudio.FotoMax) throw new InvalidOperationException("A foto passa de 20 MB.");
            Dictionary<string,object> r;
            tela.Postar(new {tipo="criar_enviando",ativo=true});
            try { using(var c=Novo()) r=await c.Enviar("/api/bella/criar/foto",bytes,mime); }
            finally { tela.Postar(new {tipo="criar_enviando",ativo=false}); }
            bool ok=Em(r,"ok") is bool && (bool)Em(r,"ok");
            var pedido=Obj(Em(r,"pedido"));
            if(avisar || !ok) tela.Postar(new {tipo="criar_resposta",ok=ok,texto=Texto(Em(r,"texto")),pedido=pedido,origem=0,foto=true});
            return ok ? Inteiro(Em(pedido,"id")) : 0;
        }
        void CriarEscolher() {
            using(var dialogo=new OpenFileDialog { Title="Escolha a foto para modificar",CheckFileExists=true,Multiselect=false,Filter="Fotos|*.jpg;*.jpeg;*.png;*.webp" }) {
                if(dialogo.ShowDialog(dono)!=DialogResult.OK) return;
                var _=CriarArquivoSeguro(dialogo.FileName);
            }
        }
        async Task CriarArquivoSeguro(string caminho) {
            try { await CriarArquivo(caminho); }
            catch(EstudioNegado e) { Bloquear(e.Message); }
            catch(Exception e) { tela.Postar(new {tipo="criar_resposta",ok=false,texto=e.Message,pedido=(object)null,origem=0,foto=true}); }
        }
        async Task CriarArquivo(string caminho) {
            if(String.IsNullOrEmpty(caminho)) throw new InvalidOperationException("Não consegui ler o arquivo solto. Use o botão de anexar.");
            var info=new FileInfo(caminho);
            if(!info.Exists) throw new InvalidOperationException("Esse arquivo não está mais disponível.");
            string erro=RegrasEstudio.ValidarMidia(caminho,info.Length,false);
            if(erro!=null) throw new InvalidOperationException(erro);
            await CriarFoto(await Task.Run(()=>File.ReadAllBytes(caminho)),Midias.MimeDoArquivo(caminho),true);
        }
        /// <summary>Imagem colada (Ctrl + V) ou recortada da tela: chega como data URL pela ponte.</summary>
        async Task CriarColada(string dataUrl) {
            var m=Regex.Match(dataUrl ?? "","^data:(image/(?:png|jpeg|webp));base64,([A-Za-z0-9+/=]+)$");
            if(!m.Success) throw new InvalidOperationException("Use uma imagem JPG, PNG ou WebP.");
            await CriarFoto(Convert.FromBase64String(m.Groups[2].Value),m.Groups[1].Value,true);
        }

        // ── Importar mídia de fora (Importar.cs): tudo local, até a pessoa pedir para usar como base ──
        async Task PostarImportados(string novo) {
            var itens=await Task.Run(()=>importados.Listar());
            if(!encerrado) tela.Postar(new {tipo="importados",itens=itens,novo=novo});
        }
        async Task ImportarArquivos() {
            string[] escolhidos;
            using(var dialogo=new OpenFileDialog { Title="Importar vídeo ou foto para a Galeria",CheckFileExists=true,Multiselect=true,
                Filter="Fotos e vídeos|*.jpg;*.jpeg;*.png;*.webp;*.mp4;*.mov;*.webm;*.m4v|Fotos|*.jpg;*.jpeg;*.png;*.webp|Vídeos|*.mp4;*.mov;*.webm;*.m4v" }) {
                if(dialogo.ShowDialog(dono)!=DialogResult.OK) return;
                escolhidos=dialogo.FileNames;
            }
            await ImportarCaminhos(escolhidos);
        }
        async Task ImportarCaminhos(string[] caminhos) {
            if(caminhos==null || caminhos.Length==0) throw new InvalidOperationException("Não consegui ler o arquivo solto. Use o botão Importar.");
            if(caminhos.Length>30) throw new InvalidOperationException("Importe até 30 arquivos por vez.");
            tela.Postar(new {tipo="importando",ativo=true,quantos=caminhos.Length});
            string ultimo=null; var erros=new List<string>();
            try {
                foreach(string caminho in caminhos) {
                    try { ultimo=await Task.Run(()=>importados.Importar(caminho)); }
                    catch(Exception e) { erros.Add(e.Message); }
                }
            } finally { tela.Postar(new {tipo="importando",ativo=false,quantos=0}); }
            int feitos=caminhos.Length-erros.Count;
            if(feitos>0) tela.Postar(new {tipo="toast",texto=feitos==1 ? "Importado para a Galeria." : feitos+" arquivos importados para a Galeria.",erro=false});
            if(erros.Count>0) tela.Postar(new {tipo="toast",texto=erros[0]+(erros.Count>1 ? " (e mais "+(erros.Count-1)+")" : ""),erro=true});
            await PostarImportados(ultimo);
        }
        // Link do Instagram → saveclip.app; link do TikTok → snaptik.fi. O "importar_instagram" antigo cai aqui também.
        void AbrirSiteDeImportar(string texto) {
            var site=SiteDeImportar.De(Importados.QualSite(texto));
            if(site==null) throw new InvalidOperationException("Cole um link do Instagram ou do TikTok.");
            string link=new Uri(texto.Trim()).AbsoluteUri;
            try { Clipboard.SetText(link); } catch { }
            if(janelaImportar!=null && !janelaImportar.IsDisposed) janelaImportar.Close();
            janelaImportar=new JanelaImportarSite(site,importados,link,nome=> {
                if(encerrado) return;
                tela.Postar(new {tipo="toast",texto="Importado do "+site.Rede+" para a Galeria.",erro=false});
                var _=PostarImportados(nome);
            });
            janelaImportar.Show(dono);
        }
        async Task ImportadoComoBase(string nome) {
            string caminho=importados.Caminho(nome);
            string erro=RegrasEstudio.ValidarMidia(caminho,new FileInfo(caminho).Length,true);
            if(erro!=null) throw new InvalidOperationException(erro+(Importados.Tipo(caminho)=="video" ? " Para ser o vídeo base, ele precisa ser .mp4 de até 50 MB." : ""));
            await EnviarBase(caminho,null);
        }

        // ── Vozes ──
        async Task Vozes() {
            Dictionary<string,object> r;
            using(var c=Novo()) r=await c.Ler("/api/bella/vozes",30);
            tela.Postar(new {tipo="vozes_lista",dados=r});
        }
        async Task Voz(string pedido,string rota,object corpo) {
            Dictionary<string,object> r;
            using(var c=Novo()) r=await c.Mandar(rota,corpo,60);
            tela.Postar(new {tipo="vozes_resposta",pedido=pedido,ok=Em(r,"ok") is bool && (bool)Em(r,"ok"),texto=Texto(Em(r,"texto"))});
            await Vozes();
        }
        async Task Testar(string id) {
            var corpo=new Dictionary<string,object>();
            if(!String.IsNullOrEmpty(id)) corpo["voice_id"]=id;
            Dictionary<string,object> r;
            using(var c=Novo()) r=await c.Mandar("/api/bella/vozes/testar",corpo,90);
            bool ok=Em(r,"ok") is bool && (bool)Em(r,"ok");
            string audio=Texto(Em(r,"audio_base64")), mime=Texto(Em(r,"mime")) ?? "audio/mpeg";
            tela.Postar(new {tipo="vozes_audio",id=id,ok=ok,texto=Texto(Em(r,"texto")),
                             url=ok && audio!=null && Regex.IsMatch(mime,"^audio/[a-z0-9]+$") ? "data:"+mime+";base64,"+audio : null});
        }
        async Task Gravar() {
            if(gravador!=null) return;
            amostra=null;
            retomarEscuta=bella.Escutando;
            if(retomarEscuta) await bella.AlternarEscuta();      // a chamada "Olá Bella" não entra no meio da amostra
            lock(travaVoz) gravacao=new MemoryStream();
            var novo=new Microphone();
            Exception falha=null;
            try {
                novo.Start(pcm=> {
                    lock(travaVoz) { if(gravacao!=null && gravacao.Length<RegrasEstudio.GravarMax*32000L+32000) gravacao.Write(pcm,0,pcm.Length); }
                    nivelVoz=(int)Capture.Energy(pcm);
                },erro=> { try { dono.BeginInvoke((Action)(async()=>{ await PararGravacao(true); tela.Postar(new {tipo="vozes_gravacao",estado="erro",texto=erro}); })); } catch { } });
            } catch(Exception e) { falha=e; }
            if(falha!=null) {          // o microfone não abriu: devolve a escuta como estava e conta o motivo
                try { novo.Dispose(); } catch { }
                lock(travaVoz) gravacao=null;
                if(retomarEscuta) { retomarEscuta=false; try { await bella.AlternarEscuta(); } catch { } }
                throw new InvalidOperationException(falha.Message);
            }
            gravador=novo;
            relogioVoz.Start();
            tela.Postar(new {tipo="vozes_gravacao",estado="gravando",segundos=0.0,nivel=0});
        }
        void NivelDaVoz() {
            if(gravador==null) { relogioVoz.Stop(); return; }
            long bytes; lock(travaVoz) bytes=gravacao==null ? 0 : gravacao.Length;
            double segundos=RegrasEstudio.SegundosPcm(bytes);
            tela.Postar(new {tipo="vozes_gravacao",estado="gravando",segundos=segundos,nivel=nivelVoz});
            if(segundos>=RegrasEstudio.GravarMax) { var _=PararGravacao(false); }
        }
        async Task PararGravacao(bool descartar) {
            if(gravador==null) return;
            var antigo=gravador; gravador=null; relogioVoz.Stop();
            try { await Task.Run(()=>antigo.Dispose()); } catch { }
            byte[] pcm; lock(travaVoz) { pcm=gravacao==null ? new byte[0] : gravacao.ToArray(); gravacao=null; }
            if(retomarEscuta && !encerrado) { retomarEscuta=false; try { await bella.AlternarEscuta(); } catch { } }
            if(descartar || encerrado) return;
            double segundos=RegrasEstudio.SegundosPcm(pcm.Length);
            if(segundos<RegrasEstudio.GravarMin) {
                tela.Postar(new {tipo="vozes_gravacao",estado="curta",segundos=segundos,texto="Ficou curto: grave pelo menos "+RegrasEstudio.GravarMin+" segundos, falando normalmente."});
                return;
            }
            amostra=Capture.Wave(pcm);
            tela.Postar(new {tipo="vozes_gravacao",estado="pronta",segundos=segundos});
        }
        async Task Clonar(string nome,string origem) {
            nome=(nome ?? "").Trim();
            if(nome.Length==0) throw new InvalidOperationException("Dê um nome para a voz.");
            if(nome.Length>60) throw new InvalidOperationException("O nome da voz tem até 60 caracteres.");
            byte[] bytes; string mime;
            if(origem=="arquivo") {
                string caminho;
                using(var dialogo=new OpenFileDialog { Title="Escolha a amostra de voz (10 a 60 segundos)",CheckFileExists=true,
                    Filter="Áudio|*.wav;*.mp3;*.ogg;*.opus;*.m4a;*.aac;*.webm" }) {
                    if(dialogo.ShowDialog(dono)!=DialogResult.OK) return;
                    caminho=dialogo.FileName;
                }
                mime=RegrasEstudio.MimeDoAudio(caminho);
                if(mime==null) throw new InvalidOperationException("Use um áudio WAV, MP3, OGG, M4A, AAC ou WebM.");
                if(new FileInfo(caminho).Length>RegrasEstudio.AudioMax) throw new InvalidOperationException("O áudio passa de 20 MB.");
                bytes=await Task.Run(()=>File.ReadAllBytes(caminho));
            } else {
                if(amostra==null) throw new InvalidOperationException("Grave a amostra antes (pelo menos 10 segundos).");
                bytes=amostra; mime="audio/wav";
            }
            tela.Postar(new {tipo="vozes_clonando",ativo=true,nome=nome});
            try {
                Dictionary<string,object> r;
                using(var c=Novo()) r=await c.Enviar("/api/bella/vozes/clonar",bytes,mime,new Dictionary<string,string> { {"X-Bella-Nome",nome} },320);
                if(Em(r,"ok") is bool && (bool)Em(r,"ok")) amostra=null;
                tela.Postar(new {tipo="vozes_resposta",pedido="clonar",ok=Em(r,"ok") is bool && (bool)Em(r,"ok"),texto=Texto(Em(r,"texto")),
                                 pode_repetir=Em(r,"pode_repetir") is bool && (bool)Em(r,"pode_repetir")});
            } finally { tela.Postar(new {tipo="vozes_clonando",ativo=false,nome=nome}); }
            await Vozes();
        }
        async Task Repetir() {
            tela.Postar(new {tipo="vozes_clonando",ativo=true,nome=""});
            try {
                Dictionary<string,object> r;
                using(var c=Novo()) r=await c.Mandar("/api/bella/vozes/repetir",null,320);
                tela.Postar(new {tipo="vozes_resposta",pedido="clonar",ok=Em(r,"ok") is bool && (bool)Em(r,"ok"),texto=Texto(Em(r,"texto")),
                                 pode_repetir=Em(r,"pode_repetir") is bool && (bool)Em(r,"pode_repetir")});
            } finally { tela.Postar(new {tipo="vozes_clonando",ativo=false,nome=""}); }
            await Vozes();
        }

        public void Dispose() {
            encerrado=true; relogio.Stop(); relogio.Dispose(); relogioVoz.Stop(); relogioVoz.Dispose();
            var antigo=gravador; gravador=null;
            if(antigo!=null) try { antigo.Dispose(); } catch { }
            if(janelaImportar!=null && !janelaImportar.IsDisposed) try { janelaImportar.Close(); } catch { }
            Ffmpeg.Encerrar();
        }
    }
}
