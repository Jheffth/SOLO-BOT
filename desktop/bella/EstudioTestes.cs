using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Net;
using System.Net.Http;
using System.Text;
using System.Threading;
using System.Threading.Tasks;

namespace Bella {
    // Estúdio do Solo Camarim: as regras da tela, a pasta de mídia e o cliente HTTP, com um servidor de mentira.
    static class EstudioTestes {
        static void Check(bool condition,string name) { if(!condition) throw new Exception("Estúdio: "+name); }
        sealed class Servidor : HttpMessageHandler {
            public readonly List<HttpRequestMessage> Pedidos=new List<HttpRequestMessage>();
            public readonly List<byte[]> Corpos=new List<byte[]>();
            public Func<HttpRequestMessage,HttpResponseMessage> Responder;
            protected override async Task<HttpResponseMessage> SendAsync(HttpRequestMessage pedido,CancellationToken token) {
                Pedidos.Add(pedido);
                Corpos.Add(pedido.Content==null ? null : await pedido.Content.ReadAsByteArrayAsync());
                return Responder(pedido);
            }
        }
        static HttpResponseMessage Json(HttpStatusCode status,string texto) {
            return new HttpResponseMessage(status) { Content=new StringContent(texto,Encoding.UTF8,"application/json") };
        }
        static HttpResponseMessage Arquivo(byte[] bytes,string mime) {
            var r=new HttpResponseMessage(HttpStatusCode.OK) { Content=new ByteArrayContent(bytes) };
            r.Content.Headers.ContentType=new System.Net.Http.Headers.MediaTypeHeaderValue(mime);
            return r;
        }
        static T Erro<T>(Func<Task> acao) where T : Exception {
            try { acao().GetAwaiter().GetResult(); } catch(T e) { return e; } catch(Exception) { return null; }
            return null;
        }

        public static void Run(string raiz) {
            // ── Regras: Animar, Editar e Estender exigem texto; Continuar e Corte aceitam vazio ──
            foreach(string comando in new[] { "animafoto","fotoedit","estender" }) {
                Check(RegrasEstudio.ExigeTexto(comando) && RegrasEstudio.Validar(comando,"   ",6)!=null,comando+" sem texto nao sai");
                Check(RegrasEstudio.Validar(comando,"ela sorri",6)==null,comando+" com texto sai");
            }
            foreach(string comando in new[] { "continuar","corte" })
                Check(!RegrasEstudio.ExigeTexto(comando) && RegrasEstudio.Validar(comando,"",6)==null,comando+" aceita vazio");
            Check(RegrasEstudio.Validar("render","cancelar 1",null)!=null && RegrasEstudio.Validar("removeroupa","tudo",null)!=null,"so as cinco acoes da tela");
            Uri painel;
            Check(RegrasEstudio.PainelPermitido("https://modal.com/settings/ws/usage",out painel) && painel.Host=="modal.com","admin: painel da Modal abre");
            Check(!RegrasEstudio.PainelPermitido("http://modal.com/x",out painel) && !RegrasEstudio.PainelPermitido("https://modal.com.evil.io/x",out painel)
                && !RegrasEstudio.PainelPermitido("https://u:s@modal.com/x",out painel) && !RegrasEstudio.PainelPermitido("file:///c:/x",out painel)
                && !RegrasEstudio.PainelPermitido(null,out painel),"admin: outro link nao abre");
            Check(RegrasEstudio.Validar("animafoto","x",2)!=null && RegrasEstudio.Validar("animafoto","x",16)!=null
                && RegrasEstudio.Validar("animafoto","x",3)==null && RegrasEstudio.Validar("animafoto","x",15)==null,"duracao de 3 a 15 segundos");
            Check(RegrasEstudio.Validar("fotoedit","x",99)==null && !RegrasEstudio.TemDuracao("fotoedit"),"editar foto ignora duracao");
            Check(RegrasEstudio.Validar("estender",new string('a',1501),6)!=null,"texto limitado");
            Check(RegrasEstudio.DuracaoPadrao==6,"duracao padrao 6 s");
            Check(RegrasEstudio.ValidarMidia(@"C:\a\foto.webp",1000,false)==null && RegrasEstudio.ValidarMidia(@"C:\a\clipe.mp4",1000,false)!=null,"o Criar recebe foto, nao video");

            // ── Arquivos aceitos como base e como pessoa ──
            Check(RegrasEstudio.ValidarMidia(@"C:\a\foto.JPG",1000,true)==null && RegrasEstudio.ValidarMidia(@"C:\a\v.mp4",1000,true)==null,"foto e mp4 servem de base");
            Check(RegrasEstudio.ValidarMidia(@"C:\a\v.mp4",1000,false)!=null,"pessoa precisa ser foto");
            Check(RegrasEstudio.ValidarMidia(@"C:\a\v.mov",1000,true)!=null && RegrasEstudio.ValidarMidia(@"C:\a\x.exe",1000,true)!=null,"outros formatos recusados");
            Check(RegrasEstudio.ValidarMidia(@"C:\a\v.mp4",RegrasEstudio.VideoMax+1L,true)!=null && RegrasEstudio.ValidarMidia(@"C:\a\f.png",RegrasEstudio.FotoMax+1L,true)!=null
                && RegrasEstudio.ValidarMidia(@"C:\a\f.png",0,true)!=null,"limites de tamanho");
            Check(RegrasEstudio.MimeDoAudio("voz.WAV")=="audio/wav" && RegrasEstudio.MimeDoAudio("voz.m4a")=="audio/mp4" && RegrasEstudio.MimeDoAudio("voz.txt")==null,"audio da amostra");
            Check(Math.Abs(RegrasEstudio.SegundosPcm(320000)-10)<0.001,"dez segundos de gravacao");
            Check(RegrasEstudio.GravarMin==10 && RegrasEstudio.GravarMax==60,"amostra de 10 a 60 segundos");

            // ── Consulta: 4 s com pedido aberto e a pagina a vista; mais devagar em segundo plano ──
            Check(RegrasEstudio.Intervalo(true,true)==1 && RegrasEstudio.Intervalo(true,false)>1,"4 s so com pedido aberto");
            Check(RegrasEstudio.Intervalo(false,true)>RegrasEstudio.Intervalo(true,true) && RegrasEstudio.Intervalo(false,false)>RegrasEstudio.Intervalo(false,true),"segundo plano consulta mais devagar");

            // ── Importar midia de fora: nome seguro, tipo conferido, copia sem sobrescrever, link so do Instagram ou do TikTok ──
            var quando=new DateTime(2026,12,2,10,15,0);
            Check(Importados.NomeSeguro(@"C:\x\Férias na Praia (1).MP4",quando)=="20261202-101500-ferias-na-praia-1.mp4","nome seguro para a pasta e a URL");
            Check(Importados.NomeSeguro("../../segredo.exe",quando)==null && Importados.NomeSeguro("???.png",quando)=="20261202-101500.png","so foto e video; nome sem letras vira so a data");
            Check(Importados.Tipo("a.MOV")=="video" && Importados.Tipo("a.webp")=="imagem" && Importados.Tipo("a.gif")==null,"tipos aceitos na importacao");
            Uri link;
            Check(Importados.LinkInstagram(" https://www.instagram.com/reel/Cabc123/?igsh=x ",out link) && link.Host=="www.instagram.com","link do Instagram aceito");
            foreach(string ruim in new[] { "http://www.instagram.com/reel/a/","https://instagram.com.evil.example/reel/a/","https://example.com/?u=instagram.com","https://user@instagram.com/reel/a/","instagram.com/reel/a","https://www.instagram.com/","" })
                Check(!Importados.LinkInstagram(ruim,out link),"link recusado: "+ruim);
            // TikTok: o vídeo, o link de celular e os links curtos de compartilhar; nada fora do domínio dele
            foreach(string bom in new[] { "https://www.tiktok.com/@usuario/video/1234567890","https://vm.tiktok.com/ZMabc123/","https://m.tiktok.com/v/123.html","https://vt.tiktok.com/ZSabc/"," https://tiktok.com/@a/video/1 " })
                Check(Importados.LinkTikTok(bom,out link) && link.Host.EndsWith("tiktok.com"),"link do TikTok aceito: "+bom);
            foreach(string ruim in new[] { "http://www.tiktok.com/@usuario/video/1","https://tiktok.com.golpe.com/@a/video/1","https://usuario@tiktok.com/@a/video/1","javascript:alert(1)","","https://www.tiktok.com/","https://www.tiktok.com","https://example.com/?u=tiktok.com","www.tiktok.com/@a/video/1" })
                Check(!Importados.LinkTikTok(ruim,out link),"link do TikTok recusado: "+ruim);
            Check(Importados.QualSite("https://www.instagram.com/reel/Cabc123/")=="instagram" && Importados.QualSite("https://vm.tiktok.com/ZMabc123/")=="tiktok","QualSite separa Instagram e TikTok");
            Check(Importados.QualSite("https://www.youtube.com/watch?v=x")==null && Importados.QualSite("http://www.tiktok.com/@a/video/1")==null && Importados.QualSite(null)==null,"QualSite recusa os outros");
            Check(SiteDeImportar.De("instagram").Inicio=="https://saveclip.app/" && SiteDeImportar.De("tiktok").Inicio=="https://snaptik.fi/pt" && SiteDeImportar.De("x")==null,"cada rede abre o seu site");
            Check(SiteDeImportar.TikTok.Titulo=="Solo Camarim · baixar do TikTok (snaptik.fi)" && SiteDeImportar.Instagram.Titulo=="Solo Camarim · baixar do Instagram (saveclip.app)","titulo de cada janela");
            // o que o snaptik entrega: vídeo e foto entram com a marca "tiktok" no nome (o Dançar reconhece por ela); MP3 não entra
            Check(SiteDeImportar.TikTok.NomeDoDownload("SnapTik.App_7123.mp4","video/mp4")=="tiktok-SnapTik.App_7123.mp4","download do TikTok leva a marca");
            Check(SiteDeImportar.TikTok.NomeDoDownload("tiktok_video_7123.mp4",null)=="tiktok_video_7123.mp4","marca nao se repete");
            Check(SiteDeImportar.TikTok.NomeDoDownload("download","video/mp4")=="tiktok-download.mp4" && SiteDeImportar.TikTok.NomeDoDownload("capa","image/jpeg")=="tiktok-capa.jpg","sem extensao, vale o tipo do arquivo");
            Check(Importados.Tipo(SiteDeImportar.TikTok.NomeDoDownload("SnapTik.App_7123.mp3","audio/mpeg"))==null && Importados.Tipo(SiteDeImportar.TikTok.NomeDoDownload("audio","audio/mpeg"))==null,"MP3 do snaptik recusado");
            Check(SiteDeImportar.Instagram.NomeDoDownload("SaveClip.App_reel.mp4","video/mp4")=="SaveClip.App_reel.mp4","nome do Instagram fica como veio");
            var pastaImportar=Path.Combine(raiz,"self-test-importar");
            try {
                if(Directory.Exists(pastaImportar)) Directory.Delete(pastaImportar,true);
                Directory.CreateDirectory(Path.Combine(pastaImportar,"fora"));
                var fotoFora=Path.Combine(pastaImportar,"fora","Minha Foto.jpg"); File.WriteAllBytes(fotoFora,new byte[] { 0xFF,0xD8,0xFF,0xE0,0,0x10,(byte)'J',(byte)'F',(byte)'I',(byte)'F',0,1,2,3 });
                var videoFora=Path.Combine(pastaImportar,"fora","clipe.mov"); File.WriteAllBytes(videoFora,new byte[] { 0,0,0,0x14,(byte)'f',(byte)'t',(byte)'y',(byte)'p',(byte)'q',(byte)'t',32,32,0,0 });
                var falso=Path.Combine(pastaImportar,"fora","virus.mp4"); File.WriteAllText(falso,"MZ isto nao e um video de verdade");
                var imp=new Importados(Path.Combine(pastaImportar,"midias"));
                Check(imp.Listar().Length==0,"pasta de importados comeca vazia");
                string n1=imp.Importar(fotoFora,quando), n2=imp.Importar(fotoFora,quando), n3=imp.Importar(videoFora,quando);
                Check(n1=="20261202-101500-minha-foto.jpg" && n2=="20261202-101500-minha-foto-2.jpg" && n3=="20261202-101500-clipe.mov","copia com nome novo e sem sobrescrever");
                Check(File.Exists(fotoFora) && File.ReadAllBytes(imp.Caminho(n1)).Length==14,"o original fica onde estava");
                bool recusou=false; try { imp.Importar(falso,quando); } catch(InvalidOperationException) { recusou=true; }
                Check(recusou,"arquivo que nao e midia nao entra");
                recusou=false; try { imp.Importar(Path.Combine(pastaImportar,"fora","nao-existe.png"),quando); } catch(InvalidOperationException) { recusou=true; }
                Check(recusou,"arquivo ausente e explicado");
                var lista=imp.Listar();
                Check(lista.Length==3 && lista.All(i=>i.url.StartsWith("https://midia.camarim.local/Importados/")) && lista.Count(i=>i.tipo=="video")==1,"importados aparecem pela pasta virtual");
                Check(lista.First(i=>i.nome==n1).serve_de_base && !lista.First(i=>i.nome==n3).serve_de_base,"foto serve de base; .mov ainda nao (so .mp4)");
                foreach(string ruim in new[] { @"..\fora\Minha Foto.jpg","C:/Windows/win.ini","x.exe",null }) {
                    recusou=false; try { imp.Caminho(ruim); } catch(InvalidOperationException) { recusou=true; }
                    Check(recusou,"so nomes da propria pasta de importados");
                }
                Check(Path.GetDirectoryName(imp.Reservar("reel do insta.mp4",quando))==imp.Pasta,"download da janela interna cai na pasta dos importados");
            } finally { if(Directory.Exists(pastaImportar)) Directory.Delete(pastaImportar,true); }

            // ── Pasta de midia ──
            Check(Midias.NomeBase(123,"animafoto")=="00123-animafoto" && Midias.NomeBase(7,"../x y")=="00007-xy" && Midias.NomeBase(9,"")=="00009-resultado","nome do arquivo sem caminho");
            Check(Midias.Extensao("image/jpeg")=="jpg" && Midias.Extensao("video/mp4")=="mp4" && Midias.Extensao("text/html")==null,"so foto e video");
            Check(Midias.DiaDe("2026-12-01T12:00:00Z",DateTime.Now).ToUniversalTime().Day==1 && Midias.DiaDe(null,new DateTime(2026,5,4)).Day==4,"dia do resultado");
            Check(Midias.PastaDoDia(new DateTime(2026,12,1))=="2026-12-01","pasta por data");
            var jpeg=new byte[] { 0xFF,0xD8,0xFF,0xE0,0,0x10,(byte)'J',(byte)'F',(byte)'I',(byte)'F',0,1,2,3 };
            var mp4=new byte[] { 0,0,0,0x18,(byte)'f',(byte)'t',(byte)'y',(byte)'p',(byte)'m',(byte)'p',(byte)'4',(byte)'2',0,0 };
            var pasta=Path.Combine(raiz,"self-test-estudio");
            try {
                if(Directory.Exists(pasta)) Directory.Delete(pasta,true);
                var midias=new Midias(pasta);
                Check(!midias.Tem(5) && midias.Url(5)==null,"pasta nova comeca vazia");
                string destino=midias.DestinoSemExtensao(5,"fotoedit",new DateTime(2026,12,1));
                Check(destino==Path.Combine(pasta,"2026-12-01","00005-fotoedit"),"destino dentro da pasta do dia");

                // ── Cliente: chave no cabecalho (nunca na URL), JSON, corpo binario e textos em cabecalho codificado ──
                var servidor=new Servidor { Responder=p=>Json(HttpStatusCode.OK,"{\"ok\":true,\"texto\":\"na fila\",\"fila\":[{\"id\":3}]}") };
                string chave="bella_"+new string('k',43);
                using(var cliente=new ClienteEstudio("https://solo.test/",chave,servidor)) {
                    var estado=cliente.Ler("/api/bella/estudio/estado?modelos=1").GetAwaiter().GetResult();
                    Check((bool)estado["ok"] && servidor.Pedidos[0].RequestUri.ToString()=="https://solo.test/api/bella/estudio/estado?modelos=1","consulta o estado");
                    Check(servidor.Pedidos[0].Headers.GetValues("X-Bella-Chave").Single()==chave && !servidor.Pedidos[0].RequestUri.ToString().Contains("bella_"),"chave so no cabecalho");
                    cliente.Mandar("/api/bella/estudio/acao",new Dictionary<string,object> { {"comando","animafoto"},{"texto","ela sorri"},{"duracao",3} }).GetAwaiter().GetResult();
                    string corpo=Encoding.UTF8.GetString(servidor.Corpos[1]);
                    Check(servidor.Pedidos[1].Method==HttpMethod.Post && corpo.Contains("\"comando\":\"animafoto\"") && corpo.Contains("\"duracao\":3"),"acao em JSON");
                    cliente.Enviar("/api/bella/estudio/base",mp4,"video/mp4",new Dictionary<string,string> { {"X-Bella-Descricao","ela dança, câmera parada"} }).GetAwaiter().GetResult();
                    var envio=servidor.Pedidos[2];
                    Check(servidor.Corpos[2].SequenceEqual(mp4) && envio.Content.Headers.ContentType.MediaType=="video/mp4","video vai em corpo binario");
                    string descricao=envio.Headers.GetValues("X-Bella-Descricao").Single();
                    Check(descricao.All(c=>c<128) && Uri.UnescapeDataString(descricao)=="ela dança, câmera parada" && !envio.RequestUri.ToString().Contains("dan"),"descricao em cabecalho codificado, fora da URL");
                    cliente.Enviar("/api/bella/estudio/base",jpeg,"image/jpeg",new Dictionary<string,string> { {"X-Bella-Descricao",""} }).GetAwaiter().GetResult();
                    Check(!servidor.Pedidos[3].Headers.Contains("X-Bella-Descricao"),"cabecalho vazio nao e enviado");

                    // ── Erros do servidor viram mensagens; 401 e 403 tem tipo proprio ──
                    servidor.Responder=p=>Json(HttpStatusCode.Forbidden,"{\"detail\":\"Esta área é só da conta administradora, por enquanto.\"}");
                    var negado=Erro<EstudioNegado>(()=>cliente.Ler("/api/bella/estudio/estado"));
                    Check(negado!=null && negado.Message.Contains("administradora"),"conta comum recebe a explicacao");
                    servidor.Responder=p=>Json(HttpStatusCode.Unauthorized,"{\"detail\":\"Chave da Bella inválida. Gere outra no painel.\"}");
                    Check(Erro<UnauthorizedAccessException>(()=>cliente.Ler("/api/bella/vozes"))!=null,"chave invalida");
                    servidor.Responder=p=>Json((HttpStatusCode)413,"{\"detail\":\"O arquivo passa de 50 MB.\"}");
                    var grande=Erro<InvalidOperationException>(()=>cliente.Enviar("/api/bella/estudio/base",mp4,"video/mp4"));
                    Check(grande!=null && grande.Message=="O arquivo passa de 50 MB.","limite do servidor chega como mensagem");
                    servidor.Responder=p=>Json(HttpStatusCode.NotFound,"{\"detail\":\"Not Found\"}");
                    var antigo=Erro<InvalidOperationException>(()=>cliente.Ler("/api/bella/estudio/estado"));
                    Check(antigo!=null && antigo.Message.Contains("Atualize o servidor"),"servidor sem o Estudio e explicado");
                    servidor.Responder=p=>new HttpResponseMessage(HttpStatusCode.BadGateway) { Content=new StringContent("<html>erro</html>") };
                    var gateway=Erro<InvalidOperationException>(()=>cliente.Ler("/api/bella/estudio/estado"));
                    Check(gateway!=null && gateway.Message.Contains("502") && !gateway.Message.Contains("html"),"erro sem JSON nao vaza HTML");

                    // ── Download: grava na pasta do dia, confere o tipo e entra no indice ──
                    servidor.Responder=p=>Arquivo(jpeg,"image/jpeg");
                    string final=cliente.Baixar("/api/bella/estudio/arquivo/5",destino).GetAwaiter().GetResult();
                    Check(final==destino+".jpg" && File.ReadAllBytes(final).SequenceEqual(jpeg) && !File.Exists(destino+".baixando"),"foto baixada sem sobra de arquivo parcial");
                    Check(servidor.Pedidos.Last().Headers.GetValues("X-Bella-Chave").Single()==chave,"download leva a chave no cabecalho");
                    midias.Registrar(5,final);
                    Check(midias.Tem(5) && midias.Url(5)=="https://midia.camarim.local/2026-12-01/00005-fotoedit.jpg" && midias.Caminho(5)==final,"midia exibida pela pasta virtual");
                    servidor.Responder=p=>Arquivo(mp4,"video/mp4");
                    string video=cliente.Baixar("/api/bella/estudio/arquivo/6",midias.DestinoSemExtensao(6,"animafoto",new DateTime(2026,12,1))).GetAwaiter().GetResult();
                    midias.Registrar(6,video);
                    Check(video.EndsWith("00006-animafoto.mp4") && midias.Tem(6),"video baixado");
                    servidor.Responder=p=>Arquivo(Encoding.ASCII.GetBytes("MZ este nao e um video"),"video/mp4");
                    string falso=midias.DestinoSemExtensao(7,"animafoto",new DateTime(2026,12,1));
                    Check(Erro<InvalidOperationException>(()=>cliente.Baixar("/api/bella/estudio/arquivo/7",falso))!=null && !File.Exists(falso+".mp4") && !File.Exists(falso+".baixando"),"arquivo que nao e midia nao fica no disco");
                    servidor.Responder=p=>Arquivo(Encoding.ASCII.GetBytes("<html>"),"text/html");
                    Check(Erro<InvalidOperationException>(()=>cliente.Baixar("/api/bella/estudio/arquivo/8",falso))!=null,"tipo inesperado recusado");
                    servidor.Responder=p=>Json(HttpStatusCode.NotFound,"{\"detail\":\"O arquivo já saiu do servidor.\"}");
                    var sumiu=Erro<InvalidOperationException>(()=>cliente.Baixar("/api/bella/estudio/arquivo/9",falso));
                    Check(sumiu!=null && sumiu.Message.Contains("saiu do servidor"),"arquivo apagado no servidor e explicado");
                }
                bool recusou=false; try { new ClienteEstudio("http://example.com",chave,servidor); } catch { recusou=true; }
                Check(recusou,"chave nunca vai por HTTP publico");

                // ── O indice sobrevive ao reinicio e ignora o que nao e do Camarim ──
                File.WriteAllText(Path.Combine(pasta,"2026-12-01","anotacoes.txt"),"x");
                File.WriteAllBytes(Path.Combine(pasta,"2026-12-01","99999-fotoedit.exe"),jpeg);
                Directory.CreateDirectory(Path.Combine(pasta,"outra pasta"));
                File.WriteAllBytes(Path.Combine(pasta,"outra pasta","00010-fotoedit.jpg"),jpeg);
                var reaberta=new Midias(pasta);
                Check(reaberta.Tem(5) && reaberta.Tem(6) && !reaberta.Tem(99999) && !reaberta.Tem(10),"indice refeito so com as midias do Camarim");
                File.Delete(reaberta.Caminho(5));
                Check(!reaberta.Tem(5) && reaberta.Url(5)==null,"arquivo apagado pela pessoa sai do indice");
                recusou=false; try { reaberta.Registrar(11,Path.Combine(pasta,"2026-12-01","segredo.txt")); } catch { recusou=true; }
                Check(recusou,"so registra nomes do padrao");
            } finally { if(Directory.Exists(pasta)) Directory.Delete(pasta,true); }
        }
    }
}
