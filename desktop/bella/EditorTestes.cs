using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;

namespace Bella {
    // Editor de vídeo do Camarim: as contas das duas trilhas, o projeto no disco e, com o FFmpeg do pacote, um render de verdade.
    static class EditorTestes {
        static void Check(bool condition,string name) { if(!condition) throw new Exception("Editor: "+name); }
        static bool Perto(double a,double b,double folga=0.001) { return Math.Abs(a-b)<=folga; }
        static ProjetoEdicao Novo() {
            var p=new ProjetoEdicao { id="p202612020000000000", nome="teste", origem="render:1", largura=160, altura=120, fps=24 };
            p.fontes["fonte1.mp4"]=new FonteEdicao { duracao=10, kbps=3000, som=true };
            p.imagem.Add(new ClipeImagem { arquivo="fonte1.mp4", ini=0, fim=10 });
            p.som.Add(new ClipeSom { arquivo="fonte1.mp4", ini=0, fim=10, pos=0 });
            return p;
        }
        static bool Recusa(Action a) { try { a(); } catch(InvalidOperationException) { return true; } return false; }

        public static void Run(string raiz) {
            // ── Cortar a imagem não mexe no som, e o que vem depois encosta ──
            var p=Novo();
            Check(Edicao.ImagemIntacta(p) && Edicao.SomIntacto(p),"projeto novo esta intacto");
            Edicao.CortarImagem(p,2,5);
            Check(p.imagem.Count==2 && Perto(p.imagem[0].fim,2) && Perto(p.imagem[1].ini,5) && Perto(Edicao.DuracaoImagem(p),7),"corte no meio da imagem deixa dois pedacos");
            Check(p.som.Count==1 && Perto(p.som[0].fim,10) && Perto(Edicao.Duracao(p),10),"o som nao muda quando se corta so a imagem");
            Edicao.CortarImagem(p,0,1);                           // aparar o início
            Check(Perto(p.imagem[0].ini,1) && Perto(Edicao.DuracaoImagem(p),6),"aparar o inicio da imagem");
            Edicao.CortarImagem(p,5,6);                           // aparar o fim (na linha do tempo já cortada)
            Check(Perto(p.imagem.Last().fim,9) && Perto(Edicao.DuracaoImagem(p),5),"aparar o fim da imagem");
            Check(!Edicao.ImagemIntacta(p),"imagem cortada precisa ser recodificada");

            // ── Cortar o som não mexe na imagem ──
            p=Novo();
            Edicao.CortarSom(p,4,6);
            Check(p.imagem.Count==1 && Perto(Edicao.DuracaoImagem(p),10),"a imagem nao muda quando se corta so o som");
            Check(p.som.Count==2 && Perto(p.som[0].fim,4) && Perto(p.som[1].ini,6) && Perto(p.som[1].pos,4) && Perto(Edicao.DuracaoSom(p),8),"corte no som fecha o buraco");
            Edicao.MoverSom(p,1,7.5);
            Check(Perto(p.som[1].pos,7.5) && Perto(Edicao.DuracaoSom(p),11.5),"clipe de som movido na linha do tempo");
            Edicao.MoverSom(p,1,-3); Check(Perto(p.som[1].pos,0),"som nao vai para antes do zero");
            Edicao.AjustarSom(p,0,0.4,null,false); Edicao.AjustarSom(p,1,null,true,false);
            Check(Perto(p.som[0].volume,0.4) && p.som[1].mudo,"volume e silenciar por clipe");
            Edicao.AjustarSom(p,1,null,null,true); Check(p.som.Count==1,"apagar um clipe de som");
            Check(Recusa(()=>Edicao.MoverSom(p,5,1)) && Recusa(()=>Edicao.AjustarSom(p,-1,1,null,false)),"clipe inexistente e recusado");

            // ── Puxar as bordas e mover os trechos, como se faz com a mão na trilha ──
            p=Novo();
            Edicao.ApararImagem(p,0,0,5);                         // encurta a imagem pela borda direita: a música continua inteira
            Check(Perto(Edicao.DuracaoImagem(p),5) && p.som.Count==1 && Perto(p.som[0].fim,10) && Perto(Edicao.Duracao(p),10),"imagem encurtada pela borda; o som fica inteiro");
            Edicao.ApararImagem(p,0,0,8); Check(Perto(p.imagem[0].fim,8),"a borda estica de volta o que foi tirado");
            Edicao.ApararImagem(p,0,-3,99); Check(Perto(p.imagem[0].ini,0) && Perto(p.imagem[0].fim,10),"a borda nao passa do video original");
            Check(Recusa(()=>Edicao.ApararImagem(p,0,4,4.05)) && Recusa(()=>Edicao.ApararImagem(p,3,0,1)) && Recusa(()=>Edicao.ApararImagem(p,0,Double.NaN,1)),"ajuste invalido da imagem e recusado");
            Edicao.ApararSom(p,0,2,9,2); Check(Perto(p.som[0].ini,2) && Perto(p.som[0].fim,9) && Perto(p.som[0].pos,2),"clipe de som encurtado pelas bordas");
            Edicao.ApararSom(p,0,-1,50,-4); Check(Perto(p.som[0].ini,0) && Perto(p.som[0].fim,10) && Perto(p.som[0].pos,0),"som nao passa do original nem do zero");
            Check(Recusa(()=>Edicao.ApararSom(p,0,1,1.01,0)) && Recusa(()=>Edicao.ApararSom(p,9,0,1,0)),"ajuste invalido do som e recusado");
            Edicao.CortarImagem(p,3,4);                           // dois trechos: [0,3] e [4,10], encostados (0 a 3 e 3 a 9)
            Check(Perto(p.imagem[1].pos,3) && Edicao.Espacos(p,0).Count==0,"o corte fecha o buraco: o segundo trecho encosta");

            // ── Linha do tempo livre: cada trecho fica onde for solto, e o espaco vazio e de proposito ──
            Edicao.MoverImagem(p,1,5,0);
            Check(Perto(p.imagem[1].pos,5) && Perto(Edicao.DuracaoImagem(p),11) && Edicao.Espacos(p,0).Count==1 && Perto(Edicao.Espacos(p,0)[0][0],3) && Perto(Edicao.Espacos(p,0)[0][1],5),"trecho solto mais adiante deixa um espaco vazio de 2 s");
            Edicao.MoverImagem(p,1,3.2,0,0.3); Check(Perto(p.imagem[1].pos,3),"perto da borda do vizinho, o trecho gruda nela");
            Edicao.MoverImagem(p,1,1,0); Check(Perto(p.imagem[1].pos,3),"solto em cima de outro na mesma linha, vai para a borda livre mais perto");
            Edicao.MoverImagem(p,1,1,1); Check(p.imagem.Single(c=>c.trilha==1).ini==4 && Perto(p.imagem.Single(c=>c.trilha==1).pos,1) && Perto(Edicao.DuracaoImagem(p),7),"na linha de cima ele pode ficar sobre o de baixo");
            Edicao.MoverImagem(p,p.imagem.FindIndex(c=>c.trilha==1),4,0);
            Check(p.imagem.All(c=>c.trilha==0) && Perto(p.imagem[1].pos,4) && Recusa(()=>Edicao.MoverImagem(p,5,0,0)) && Recusa(()=>Edicao.MoverImagem(p,0,Double.NaN,0)),"de volta para a linha de baixo; trecho inexistente e recusado");
            Edicao.FecharEspaco(p,0,3.5,true);
            Check(Perto(p.imagem[1].pos,3) && Perto(p.som[0].pos,0) && Edicao.Espacos(p,0).Count==0 && Recusa(()=>Edicao.FecharEspaco(p,0,3.5,false)),"fechar o espaco vazio faz o resto encostar");
            Edicao.Fatiar(p,1.5,true,true);
            Check(p.imagem.Count==3 && Perto(p.imagem[0].fim,1.5) && Perto(p.imagem[1].ini,1.5) && Perto(p.imagem[1].pos,1.5) && Perto(Edicao.DuracaoImagem(p),9)
                && p.som.Count==2 && Perto(p.som[1].ini,1.5) && Perto(p.som[1].pos,1.5),"fatiar divide imagem e som no ponto, sem tirar nada do lugar");
            Check(Recusa(()=>Edicao.Fatiar(p,1.5,true,true)) && Recusa(()=>Edicao.Fatiar(p,Double.NaN,true,false)),"fatiar na borda de um trecho nao faz nada e avisa");
            Edicao.ApararImagem(p,0,0,9,0); Check(Perto(p.imagem[0].fim,1.5),"a borda nao passa por cima do vizinho da mesma linha");
            Edicao.ApararImagem(p,1,1,3,1); Check(Perto(p.imagem[1].ini,1.5) && Perto(p.imagem[1].pos,1.5),"a borda esquerda tambem para no vizinho");
            Edicao.ApagarImagem(p,1);
            Check(p.imagem.Count==2 && Perto(p.imagem[1].pos,3) && Edicao.Espacos(p,0).Count==1 && Perto(Edicao.DuracaoImagem(p),9),"apagar um trecho deixa o lugar dele vazio");
            Edicao.ApagarImagem(p,0);
            Check(p.imagem.Count==1 && Edicao.Espacos(p,0).Count==1 && Perto(Edicao.Espacos(p,0)[0][1],3) && Recusa(()=>Edicao.ApagarImagem(p,0)),"espaco vazio antes do primeiro trecho; a imagem nao fica vazia");
            Edicao.MoverSom(p,0,2,1); Check(p.som[0].trilha==1 && Edicao.LinhaDeSomLivre(p,0,1)==0 && Edicao.LinhaDeSomLivre(p,4,1)==1,"clipe de som muda de linha");
            // ── Gerar num espaco vazio: o trecho entra entre os dois vizinhos, e o resto da linha acompanha o tamanho dele ──
            var g=Novo(); g.fontes["fonte2.mp4"]=new FonteEdicao { duracao=5, kbps=3000, som=true };
            Edicao.Fatiar(g,4,true,false); Edicao.MoverImagem(g,1,9,0);              // [0,4] em 0 e [4,10] em 9: espaco de 5 s
            var vao=Edicao.Espacos(g,0)[0]; var pontas=Edicao.Pontas(g,0,vao);
            Check(Perto(vao[0],4) && Perto(vao[1],9) && Perto(pontas[0].fim,4) && Perto(pontas[1].ini,4) && Perto(pontas[1].pos,9),"as pontas do espaco sao o trecho de antes e o de depois");
            Check(Edicao.EncaixarNoEspaco(g,0,4,"fonte2.mp4",0.04,4.7,true),"o som do projeto ja toca no espaco: o som gerado entra mudo");
            Check(g.imagem.Count==3 && g.imagem[1].arquivo=="fonte2.mp4" && Perto(g.imagem[1].pos,4) && Perto(g.imagem[2].pos,8.66) && Edicao.Espacos(g,0).Count==0 && Perto(Edicao.DuracaoImagem(g),14.66),"trecho de 4,66 s num espaco de 5 s: o de depois encosta nele");
            Check(g.som.Count==2 && g.som[1].gerado && g.som[1].mudo && g.som[1].trilha==1 && Perto(g.som[0].pos,0),"o som gerado vai para a outra linha de som; o som que ja tocava nao sai do lugar");
            Edicao.EncaixarNoEspaco(g,0,99,"fonte2.mp4",0,2,false);
            Check(Perto(g.imagem.Last().pos,14.66) && Perto(Edicao.DuracaoImagem(g),16.66),"se o espaco nao existe mais, o trecho vai para o fim da linha");
            var comPedido=new ProjetoEdicao { id="p202612020000000002" }; comPedido.pendentes=null;
            comPedido.imagens=null;
            Check(Edicao.Atualizar(comPedido).pendentes!=null && comPedido.imagens!=null && Perto(Edicao.FimDaLinha(comPedido,0),0),"projeto antigo ganha as listas de trechos na fila e de imagens; linha vazia termina no zero");
            Check(Perto(Edicao.FimDaLinha(g,0),16.66) && Perto(Edicao.FimDaLinha(g,1),0),"fim da linha: onde acaba o ultimo trecho dela");
            var antigo=new ProjetoEdicao { id="p202612020000000001", largura=160, altura=120 };
            antigo.imagem.Add(new ClipeImagem { arquivo="fonte1.mp4", ini=2, fim=5 }); antigo.imagem.Add(new ClipeImagem { arquivo="fonte1.mp4", ini=7, fim=8 });
            Edicao.Atualizar(antigo);
            Check(antigo.versao==2 && Perto(antigo.imagem[0].pos,0) && Perto(antigo.imagem[1].pos,3) && Perto(Edicao.DuracaoImagem(antigo),4),"projeto antigo (fila sem espacos) abre igual na linha do tempo livre");

            // ── Limites ──
            p=Novo();
            Check(Recusa(()=>Edicao.CortarImagem(p,3,3.01)) && Recusa(()=>Edicao.CortarImagem(p,Double.NaN,2)),"corte sem tamanho e recusado");
            Check(Recusa(()=>Edicao.CortarImagem(p,0,10)),"nao da para cortar a imagem inteira");
            Edicao.CortarImagem(p,8,99); Check(Perto(Edicao.DuracaoImagem(p),8),"corte alem do fim vale ate o fim");
            Edicao.CortarImagem(p,6,5); Check(Perto(Edicao.DuracaoImagem(p),7),"inicio e fim trocados sao aceitos");

            // ── A continuação volta do servidor com o anterior + o novo: só o novo entra, e o som dele vem separado ──
            p=Novo();
            Edicao.CortarImagem(p,0,4);                           // a base enviada tinha 6 s
            p.fontes["fonte2.mp4"]=new FonteEdicao { duracao=12, kbps=3000, som=true };
            Edicao.EncaixarTrecho(p,"fonte2.mp4",6,12,true);
            Check(p.imagem.Count==2 && p.imagem[1].arquivo=="fonte2.mp4" && Perto(p.imagem[1].ini,6) && Perto(Edicao.DuracaoImagem(p),12),"trecho novo encaixado no fim da imagem");
            Check(p.som.Count==2 && p.som[1].gerado && Perto(p.som[1].pos,6) && !p.som[0].gerado && Perto(p.som[0].fim,10),"som gerado entra como clipe separado; o som do projeto fica intacto");
            Check(p.som[1].mudo,"a musica guardada cobre parte do trecho novo (6 a 10 de 6 a 12): ela continua e o som gerado entra mudo");
            Check(!Edicao.EncaixarTrecho(p,"fonte2.mp4",12,18,true) && !p.som[2].mudo && Perto(p.som[2].pos,12),"a musica acabou: o trecho seguinte fica com o som gerado");
            p.imagem.RemoveAt(2); p.som.RemoveAt(2);
            Check(Edicao.SomDoProjetoCobre(p,6,10) && !Edicao.SomDoProjetoCobre(p,9,12) && !Edicao.SomDoProjetoCobre(p,12,18),"som do projeto cobre o intervalo so quando toca em metade dele");
            p.som[0].mudo=true; Check(!Edicao.SomDoProjetoCobre(p,6,10),"som do projeto silenciado nao conta"); p.som[0].mudo=false;
            Edicao.EncaixarTrecho(p,"fonte2.mp4",12,12.01,true); Check(p.imagem.Count==2,"trecho vazio nao entra");

            // ── Rascunhos e o som que sobra ──
            p=Novo();
            Check(!Edicao.TemTrabalho(p) && Perto(Edicao.SobraDeSom(p),0),"video so aberto no editor nao e rascunho e nao tem som sobrando");
            Edicao.CortarImagem(p,0,4);
            Check(Edicao.TemTrabalho(p) && Perto(Edicao.SobraDeSom(p),4),"imagem cortada: e rascunho, e o som passa 4 s do fim da imagem");
            p.som[0].mudo=true; Check(Perto(Edicao.SobraDeSom(p),0),"som silenciado nao conta como sobra"); p.som[0].mudo=false;
            p=Novo(); p.base_servidor=7; Check(Edicao.TemTrabalho(p),"projeto que ja mandou base e rascunho");
            p=Novo(); p.finalizado=9; Check(Edicao.TemTrabalho(p),"projeto finalizado continua na lista");

            // ── Argumentos do FFmpeg ──
            p=Novo(); List<string> arquivos;
            Check(Edicao.Argumentos(p,true,8000,out arquivos)=="-map 0:v:0 -map 0:a:0 -c copy" && arquivos.SequenceEqual(new[] { "fonte1.mp4" }),"nada mudou: copia imagem e som sem recodificar");
            Check(Edicao.Argumentos(p,false,8000,out arquivos)=="-map 0:v:0 -c:v copy -an","base sem cortes: copia so a imagem");
            Edicao.AjustarSom(p,0,0.5,null,false);
            string args=Edicao.Argumentos(p,true,8000,out arquivos);
            Check(args.Contains("-c:v copy") && args.Contains("volume=0.5") && args.Contains("-c:a aac") && !args.Contains("libopenh264"),"so o som mudou: a imagem continua copiada");
            Edicao.CortarImagem(p,2,5); Edicao.MoverSom(p,0,1.5);
            args=Edicao.Argumentos(p,true,8000,out arquivos);
            Check(args.Contains("trim=start=0:end=2") && args.Contains("trim=start=5:end=10") && args.Contains("concat=n=2:v=1:a=0[v]") && args.Contains("libopenh264 -b:v 8000k")
                && args.Contains("adelay=1500:all=1") && args.Contains("apad=whole_dur=7,atrim=end=7[a]") && args.EndsWith("-t 7"),"imagem cortada e recodificada e o som e posicionado");
            Check(Edicao.Argumentos(p,false,8000,out arquivos).Contains(" -an "),"para a base vai so a imagem");
            Edicao.MoverImagem(p,1,4,0);                          // [0,2] em 0 e [5,10] em 4: espaco de 2 s no meio
            args=Edicao.Argumentos(p,false,8000,out arquivos);
            Check(args.Contains("color=c=black:s=160x120:r=24:d=2,") && args.Contains("concat=n=3:v=1:a=0[v]") && args.EndsWith("-t 9"),"espaco vazio vira preto no video");
            Edicao.MoverImagem(p,1,0.5,1);
            args=Edicao.Argumentos(p,false,8000,out arquivos);
            Check(args.Contains("concat=n=2:v=1:a=0[b0]") && args.Contains("setpts=PTS+0.5/TB[o0]") && args.Contains("[b0][o0]overlay=eof_action=pass:enable='between(t,0.5,5.5)'[v]") && args.EndsWith("-t 5.5"),"a linha de cima cobre a de baixo enquanto dura");
            Edicao.Misturar(p,1,0.4);
            args=Edicao.Argumentos(p,false,8000,out arquivos);
            Check(args.Contains("format=yuva420p,colorchannelmixer=aa=0.4,setpts=PTS+0.5/TB[o0]") && Perto(p.imagem[1].opacidade,0.4) && Recusa(()=>Edicao.Misturar(p,9,0.5)),"mistura: o trecho de cima fica meio transparente sobre o de baixo");
            Edicao.Fatiar(p,3,true,false);
            Check(p.imagem.Count(c=>c.trilha==1)==2 && p.imagem.Where(c=>c.trilha==1).All(c=>Perto(c.opacidade,0.4)),"fatiar um trecho misturado mantem a mistura nos dois pedacos");
            p.imagem.RemoveAll(c=>c.trilha==1 && c.pos>2.9); p.imagem.First(c=>c.trilha==1).fim=10;
            Edicao.Misturar(p,1,1);
            Check(Edicao.Cabe(p,1,5.5,2) && !Edicao.Cabe(p,1,5,2) && !Edicao.Cabe(p,0,1,2) && Edicao.Cabe(p,0,2,50),"cabe: so onde nao ha outro trecho na linha");
            Edicao.MoverImagem(p,1,2,0);
            Edicao.AjustarSom(p,0,null,true,false);
            Check(Edicao.Argumentos(p,true,8000,out arquivos).Contains(" -an "),"som silenciado nao entra na exportacao");
            p=Novo();
            Check(Edicao.Kbps(p,null)==9000 && Edicao.Kbps(p,10L*1024*1024)<9000 && Edicao.Kbps(p,10L*1024*1024)*10/8*1000<10L*1024*1024,"taxa acima da original e, na base, dentro do limite");

            // ── Projetos no disco ──
            var pasta=Path.Combine(raiz,"self-test-editor");
            try {
                if(Directory.Exists(pasta)) Directory.Delete(pasta,true);
                var projetos=new ProjetosEdicao(Path.Combine(pasta,"projetos"));
                Check(projetos.Todos().Count==0 && projetos.DaOrigem("render:1")==null,"sem projetos no comeco");
                p=Novo(); p.id=ProjetosEdicao.NovoId(new DateTime(2026,12,2,8,0,0));
                Edicao.CortarImagem(p,2,5); projetos.Salvar(p);
                var lido=projetos.DaOrigem("render:1");
                Check(lido!=null && lido.id==p.id && lido.imagem.Count==2 && Perto(lido.imagem[1].ini,5) && lido.fontes["fonte1.mp4"].som,"projeto salvo e reaberto com os cortes");
                // o vídeo que saiu do projeto (base enviada, continuação encaixada) leva de volta ao projeto
                Check(projetos.DoServidor(7)==null && projetos.DoServidor(0)==null,"video que nao saiu de projeto nenhum nao tem dono");
                p.base_servidor=7; p.ultimo_incorporado=8; Edicao.Ligar(p,5); Edicao.Ligar(p,5); Edicao.Ligar(p,0); projetos.Salvar(p);
                Check(p.servidor.Count==1 && new[] { 5,7,8 }.All(n=>{ var d=projetos.DoServidor(n); return d!=null && d.id==p.id; }) && projetos.DoServidor(9)==null,"base enviada, continuacao e bases antigas abrem o projeto dono");
                Check(projetos.DoServidor(1)==null,"o video de origem do projeto abre pela origem, nao como dono");
                var solto=Novo(); solto.id=ProjetosEdicao.NovoId(new DateTime(2026,12,2,9,0,0)); solto.origem="render:7"; projetos.Salvar(solto);
                Check(projetos.DoServidor(7).id==p.id,"projeto solto criado em cima da base enviada nao esconde o projeto dono");
                Directory.Delete(projetos.Pasta(solto.id),true);
                Check(projetos.Url(p.id,"fonte1.mp4")=="https://editor.camarim.local/"+p.id+"/fonte1.mp4","fontes pela pasta virtual");
                // a capa dos rascunhos: o primeiro trecho que aparece (no empate, o da linha de cima) e onde ele começa na fonte
                var comCapa=Novo(); comCapa.id=p.id;
                comCapa.imagem.Add(new ClipeImagem { arquivo="fonte2.mp4", ini=3, fim=5, pos=4 });
                comCapa.imagem.Add(new ClipeImagem { arquivo="fonte1.mp4", ini=0.5, fim=2, pos=0 });
                comCapa.imagem.Add(new ClipeImagem { arquivo="fonte3.mp4", ini=1.5, fim=2, pos=0, trilha=1 });
                double capaT; string capa=projetos.Capa(comCapa,out capaT);
                comCapa.imagem.Clear(); double vazioT; string semCapa=projetos.Capa(comCapa,out vazioT);
                Check(capa==projetos.Url(p.id,"fonte3.mp4") && Perto(capaT,1.5) && semCapa==null,"capa do rascunho e o primeiro trecho que aparece");
                Check(Recusa(()=>projetos.Pasta(@"..\..\Windows")) && Recusa(()=>projetos.Pasta(null)),"id de projeto invalido nao vira caminho");
                string guardada=projetos.AdicionarImagem(p,new byte[] { 0xFF,0xD8,0xFF,1,2,3 });
                p.imagens.Add(new ImagemDeEspaco { trilha=0, a=2, arquivo=guardada }); projetos.Salvar(p);
                Check(guardada=="imagem1.jpg" && File.Exists(Path.Combine(projetos.Pasta(p.id),guardada)) && projetos.Ler(p.id).imagens.Count==1 && projetos.AdicionarImagem(p,new byte[] { 1 })=="imagem2.jpg","imagem carregada num espaco fica guardada no projeto");
                p.imagens[0].arquivo=@"..\fora.jpg"; Check(Recusa(()=>projetos.Salvar(p)),"imagem do projeto so pode ser um arquivo dele"); p.imagens.Clear();
                // a tesoura do editor: o pedaço arrastado na tela vira um recorte do quadro, em frações dele
                Check(Ffmpeg.FiltroDeRecorte(0.25,0.1,0.5,0.8)=="crop=trunc(iw*0.5):trunc(ih*0.8):trunc(iw*0.25):trunc(ih*0.1)","recorte do personagem em fracoes do quadro");
                Check(Ffmpeg.FiltroDeRecorte(0.9,0.9,0.5,0.5)=="crop=trunc(iw*0.1):trunc(ih*0.1):trunc(iw*0.9):trunc(ih*0.9)","recorte que passa da borda fica dentro do quadro");
                Check(Ffmpeg.FiltroDeRecorte(0.5,0.5,0.01,0.3)==null && Ffmpeg.FiltroDeRecorte(Double.NaN,0,1,1)==null,"recorte pequeno demais ou incompleto e recusado");
                // quadros capturados para o Juntar casal: ficam no projeto, no máximo dois, e só com arquivos dele
                p.capturas.Add(guardada); p.capturas.Add("imagem2.jpg"); projetos.Salvar(p);
                Check(projetos.Ler(p.id).capturas.Count==2 && Editor.MaxCapturas==2,"os dois quadros capturados ficam guardados no projeto");
                var semQuadros=new ProjetoEdicao { capturas=null }; Check(Edicao.Atualizar(semQuadros).capturas!=null,"projeto antigo, sem quadros capturados, abre normalmente");
                p.capturas[0]=@"..\fora.jpg"; Check(Recusa(()=>projetos.Salvar(p)),"quadro capturado so pode ser um arquivo do projeto"); p.capturas.Clear();
                p.imagem[0].arquivo=@"..\fora.mp4"; Check(Recusa(()=>projetos.Salvar(p)),"projeto so referencia as proprias fontes");

                // ── Render de verdade com o FFmpeg do pacote: um vídeo de teste de 3 s, cortado e exportado ──
                if(Ffmpeg.Disponivel) {
                    var real=new ProjetoEdicao { id=ProjetosEdicao.NovoId(new DateTime(2026,12,2,9,0,0)), nome="real", origem="render:2" };
                    string dir=projetos.Pasta(real.id); Directory.CreateDirectory(dir);
                    string fonte=Path.Combine(dir,"fonte1.mp4");
                    var feito=Ffmpeg.Rodar("-f lavfi -i testsrc=size=160x120:rate=24:duration=3 -f lavfi -i sine=frequency=440:duration=3 -c:v libopenh264 -b:v 300k -c:a aac -shortest \""+fonte+"\"",null,120).GetAwaiter().GetResult();
                    Check(feito.Item1==0 && File.Exists(fonte),"o FFmpeg do pacote gera o video de teste");
                    var medida=Ffmpeg.Ler(fonte,real).GetAwaiter().GetResult();
                    Check(Perto(medida.duracao,3,0.15) && medida.som && real.largura==160 && real.altura==120 && Perto(real.fps,24,0.5),"leitura de duracao, som, tamanho e quadros");
                    // quadro do vídeo, a tesoura (só um pedaço dele) e uma FOTO lida pelo mesmo caminho (a imagem do espaço e a foto do casal)
                    byte[] quadroInteiro=Ffmpeg.QuadroEm(fonte,1.0).GetAwaiter().GetResult();
                    byte[] pedaco=Ffmpeg.QuadroEm(fonte,1.0,Ffmpeg.FiltroDeRecorte(0.5,0,0.5,1)).GetAwaiter().GetResult();
                    Check(quadroInteiro!=null && pedaco!=null && pedaco.Length<quadroInteiro.Length,"a tesoura tira so um pedaco do quadro do video");
                    string foto=Path.Combine(dir,"foto.jpg"); File.WriteAllBytes(foto,quadroInteiro);
                    Check(Ffmpeg.QuadroEm(foto,0).GetAwaiter().GetResult()!=null,"uma foto .jpg entra no projeto (imagem do espaco e foto do casal)");
                    File.Delete(foto);
                    real.fontes["fonte1.mp4"]=medida;
                    real.imagem.Add(new ClipeImagem { arquivo="fonte1.mp4", ini=0, fim=medida.duracao });
                    real.som.Add(new ClipeSom { arquivo="fonte1.mp4", ini=0, fim=medida.duracao, pos=0 });
                    string saida=Path.Combine(dir,"saida.mp4"); double ultimo=0;
                    Ffmpeg.Renderizar(real,dir,saida,true,null,null).GetAwaiter().GetResult();
                    Check(Perto(Ffmpeg.Ler(saida).GetAwaiter().GetResult().duracao,3,0.15),"sem cortes: exporta copiando");
                    Edicao.CortarImagem(real,1,2);
                    Ffmpeg.Renderizar(real,dir,saida,true,null,x=>ultimo=x).GetAwaiter().GetResult();
                    var cortado=Ffmpeg.Ler(saida).GetAwaiter().GetResult();
                    Check(Perto(cortado.duracao,2,0.2) && cortado.som && ultimo>0,"imagem cortada: exporta 2 s com som e andamento");
                    Edicao.CortarSom(real,0.5,1);                   // dois clipes de som mixados (foi o caso que travou no teste real)
                    Edicao.MoverSom(real,1,1.2);
                    Ffmpeg.Renderizar(real,dir,saida,true,null,null,60).GetAwaiter().GetResult();
                    var mixado=Ffmpeg.Ler(saida).GetAwaiter().GetResult();
                    Check(Perto(mixado.duracao,2,0.2) && mixado.som && new FileInfo(saida).Length<3L*1024*1024,"dois clipes de som: o render termina no tamanho da imagem");
                    Ffmpeg.Renderizar(real,dir,saida,false,200L*1024,null).GetAwaiter().GetResult();
                    var paraBase=Ffmpeg.Ler(saida).GetAwaiter().GetResult();
                    Check(Perto(paraBase.duracao,2,0.2) && !paraBase.som && new FileInfo(saida).Length<400L*1024,"para a base: so a imagem, dentro do limite");
                    real.fontes["fonte2.mp4"]=medida; File.Copy(fonte,Path.Combine(dir,"fonte2.mp4"));
                    Edicao.EncaixarTrecho(real,"fonte2.mp4",2,medida.duracao,true);
                    Ffmpeg.Renderizar(real,dir,saida,true,null,null).GetAwaiter().GetResult();
                    Check(Perto(Ffmpeg.Ler(saida).GetAwaiter().GetResult().duracao,2+(medida.duracao-2),0.25),"trecho novo encaixado entra na exportacao");
                    // espaço vazio e linha de cima, com o FFmpeg de verdade
                    var linhas=new ProjetoEdicao { id=real.id, nome="linhas", origem="render:2", largura=real.largura, altura=real.altura, fps=real.fps, versao=2 };
                    linhas.fontes["fonte1.mp4"]=medida; linhas.fontes["fonte2.mp4"]=medida;
                    linhas.imagem.Add(new ClipeImagem { arquivo="fonte1.mp4", ini=0, fim=1, pos=0, trilha=0 });
                    linhas.imagem.Add(new ClipeImagem { arquivo="fonte1.mp4", ini=2, fim=3, pos=2, trilha=0 });
                    linhas.som.Add(new ClipeSom { arquivo="fonte1.mp4", ini=0, fim=3, pos=0 });
                    Ffmpeg.Renderizar(linhas,dir,saida,true,null,null).GetAwaiter().GetResult();
                    var comEspaco=Ffmpeg.Ler(saida).GetAwaiter().GetResult();
                    Check(Perto(comEspaco.duracao,3,0.2) && comEspaco.som,"espaco vazio de 1 s no meio: o video sai com 3 s");
                    linhas.imagem.Add(new ClipeImagem { arquivo="fonte2.mp4", ini=0.5, fim=2, pos=2.5, trilha=1 });
                    Ffmpeg.Renderizar(linhas,dir,saida,true,null,null).GetAwaiter().GetResult();
                    Check(Perto(Ffmpeg.Ler(saida).GetAwaiter().GetResult().duracao,4,0.25),"trecho na linha de cima passando do fim da de baixo: o video vai ate o fim dele");
                    linhas.imagem.Last().opacidade=0.5;
                    Ffmpeg.Renderizar(linhas,dir,saida,true,null,null).GetAwaiter().GetResult();
                    Check(Perto(Ffmpeg.Ler(saida).GetAwaiter().GetResult().duracao,4,0.25),"trecho de cima misturado (meio transparente): o render sai inteiro");
                    string musica=Path.Combine(dir,"musica.mp3");
                    var mp3=Ffmpeg.Rodar("-f lavfi -i sine=frequency=330:duration=2 -c:a libmp3lame \""+musica+"\"",null,60).GetAwaiter().GetResult();
                    if(mp3.Item1!=0) Ffmpeg.Rodar("-f lavfi -i sine=frequency=330:duration=2 \""+(musica=Path.Combine(dir,"musica.wav"))+"\"",null,60).GetAwaiter().GetResult();
                    string somNovo=projetos.ProximaFonte(linhas);
                    var trazido=Ffmpeg.TrazerSom(musica,Path.Combine(dir,somNovo)).GetAwaiter().GetResult();
                    Check(somNovo=="fonte3.mp4" && trazido.som && Perto(trazido.duracao,2,0.2),"musica trazida de um arquivo de audio vira uma fonte so de som");
                    linhas.fontes[somNovo]=trazido; linhas.som.Add(new ClipeSom { arquivo=somNovo, ini=0, fim=trazido.duracao, pos=1, trilha=1, volume=0.8 });
                    Ffmpeg.Renderizar(linhas,dir,saida,true,null,null).GetAwaiter().GetResult();
                    var comMusica=Ffmpeg.Ler(saida).GetAwaiter().GetResult();
                    Check(Perto(comMusica.duracao,4,0.25) && comMusica.som,"a musica entra na mixagem do video final");
                    Check(Recusa(()=>Ffmpeg.TrazerSom(Path.Combine(dir,"nao-existe.mp3"),Path.Combine(dir,"fonte9.mp4")).GetAwaiter().GetResult()) && !File.Exists(Path.Combine(dir,"fonte9.mp4")),"arquivo sem som: avisa e nao deixa resto");
                    var quadro=Ffmpeg.UltimoQuadro(saida).GetAwaiter().GetResult();
                    Check(quadro!=null && quadro.Length>500 && quadro[0]==0xFF && quadro[1]==0xD8,"ultimo quadro do video sai em JPEG");
                    var doMeio=Ffmpeg.QuadroEm(saida,0.5).GetAwaiter().GetResult(); var doFim=Ffmpeg.QuadroEm(saida,99).GetAwaiter().GetResult();
                    Check(doMeio!=null && doMeio.Length>500 && doMeio[0]==0xFF && doMeio[1]==0xD8 && doFim==null,"quadro de um ponto do video sai em JPEG; ponto fora do video: null");
                    var inicio=Ffmpeg.UltimoQuadro(saida,true).GetAwaiter().GetResult();
                    Check(inicio!=null && inicio.Length>500 && inicio[0]==0xFF && inicio[1]==0xD8,"primeiro quadro do video sai em JPEG");
                    Check(Ffmpeg.UltimoQuadro(Path.Combine(dir,"nao-existe.mp4")).GetAwaiter().GetResult()==null,"ultimo quadro de arquivo que nao existe: null, sem erro");
                    real.imagem[0].arquivo="fonte9.mp4";
                    Check(Recusa(()=>Ffmpeg.Renderizar(real,dir,saida,true,null,null).GetAwaiter().GetResult()) && !File.Exists(saida),"falha do FFmpeg e explicada e nao deixa arquivo");
                }
            } finally { if(Directory.Exists(pasta)) Directory.Delete(pasta,true); }
        }
    }
}
