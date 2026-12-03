using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows.Forms;

namespace Bella {
    // EDITOR DE VÍDEO DO CAMARIM — duas trilhas independentes (imagem e som), dentro do visualizador da Galeria.
    // Abrir um vídeo cria um PROJETO local (%LOCALAPPDATA%\Solo\Bella\editor\<id>), reabrível: o projeto guarda uma
    // cópia do vídeo e a lista de trechos de cada trilha. Cortar não toca nos arquivos: só muda a lista.
    // O FFmpeg (ffmpeg\ffmpeg.exe, build LGPL, ver TERCEIROS.md) entra em duas horas: "Mandar para a base" (só a
    // imagem editada vira o vídeo base no servidor; o som do projeto fica guardado) e "Exportar" (imagem + som).
    // Quando a continuação volta do servidor (vídeo anterior + trecho novo), o editor encaixa só o trecho novo.
    // Tudo local, sem GPU e sem servidor (o servidor só recebe a base).

    public sealed class ClipeImagem {
        public string arquivo; public double ini, fim;
        public double pos;            // onde o trecho começa na linha do tempo (pode haver espaço vazio antes dele)
        public int trilha;            // 0: a linha de vídeo de baixo; 1: a de cima, que cobre a de baixo enquanto dura
        public double opacidade=1;    // na linha de cima: 1 cobre o de baixo; menos que isso mistura os dois
        public bool nuvem;            // trecho gerado na GPU da nuvem (a tela mostra a marca)
    }
    public sealed class ClipeSom {
        public string arquivo; public double ini, fim, pos; public double volume=1; public bool mudo;
        public bool gerado;           // som que veio de um trecho gerado pela continuação (dá para apagar, silenciar ou baixar)
        public int trilha;            // em que linha da trilha de som o clipe aparece (todas tocam juntas)
    }
    /// <summary>Um trecho que o ComfyUI está gerando para um espaço vazio do projeto: o pedido no servidor e de onde a onde o espaço ia.</summary>
    public sealed class TrechoPendente { public int id, trilha; public double a, b; public string texto, modo, destino; }
    /// <summary>Uma imagem carregada num espaço vazio (para ser animada ali): em que linha, onde o espaço começa e o arquivo no projeto.</summary>
    public sealed class ImagemDeEspaco { public int trilha; public double a; public string arquivo; }
    public sealed class FonteEdicao { public double duracao; public int kbps; public bool som; }
    public sealed class ProjetoEdicao {
        public string id, nome, origem;                  // origem: "render:123" ou "importado:arquivo.mp4"
        public int largura, altura; public double fps=24;
        public int versao;                               // 2: cada trecho da imagem tem posição própria (antes era uma fila, sem espaços)
        public List<ClipeImagem> imagem=new List<ClipeImagem>();
        public List<ClipeSom> som=new List<ClipeSom>();
        public Dictionary<string,FonteEdicao> fontes=new Dictionary<string,FonteEdicao>();
        public int base_servidor, ultimo_incorporado;    // o vídeo base que saiu deste projeto e até onde a continuação já foi encaixada
        public double incorporado_s;
        public int finalizado; public string finalizado_em;   // o vídeo final que o projeto já entregou (Galeria e chat) e quando
        public List<ImagemDeEspaco> imagens=new List<ImagemDeEspaco>();     // imagens carregadas em espaços vazios
        public List<TrechoPendente> pendentes=new List<TrechoPendente>();   // trechos pedidos para espaços vazios, ainda na fila
        public List<string> capturas=new List<string>();  // quadros capturados do vídeo (até dois: uma pessoa em cada), para o Juntar casal
        public List<int> servidor=new List<int>();       // todo vídeo do servidor que é deste projeto: as bases enviadas e as continuações encaixadas
        public string criado, alterado;
    }

    /// <summary>As operações do editor sobre o projeto: só contas, sem arquivo nem FFmpeg (testadas no --self-test).</summary>
    public static class Edicao {
        public const double Minimo=0.04;                 // pedaço menor que um quadro não fica
        static readonly CultureInfo Inv=CultureInfo.InvariantCulture;
        static string N(double v) { return Math.Round(v,3).ToString("0.###",Inv); }

        public const int TrilhasImagem=2, TrilhasSom=2;
        static double Fim(ClipeImagem c) { return c.pos+(c.fim-c.ini); }
        /// <summary>Projetos antigos guardavam a imagem como uma fila: cada trecho ganha a posição que tinha nela.</summary>
        public static ProjetoEdicao Atualizar(ProjetoEdicao p) {
            if(p.pendentes==null) p.pendentes=new List<TrechoPendente>();
            if(p.imagens==null) p.imagens=new List<ImagemDeEspaco>();
            if(p.capturas==null) p.capturas=new List<string>();
            foreach(var c in p.imagem) if(c.opacidade<=0) c.opacidade=1;
            if(p.versao>=2) return p;
            double s=0;
            foreach(var c in p.imagem) { c.pos=s; c.trilha=0; s+=c.fim-c.ini; }
            p.versao=2;
            return p;
        }
        static void Ordenar(ProjetoEdicao p) { p.imagem=p.imagem.OrderBy(c=>c.pos).ThenBy(c=>c.trilha).ToList(); }
        /// <summary>Onde a imagem termina (o fim do último trecho, em qualquer linha). É a duração do vídeo que sai.</summary>
        public static double DuracaoImagem(ProjetoEdicao p) { Atualizar(p); return p.imagem.Count==0 ? 0 : p.imagem.Max(c=>Fim(c)); }
        public static double DuracaoSom(ProjetoEdicao p) { return p.som.Count==0 ? 0 : p.som.Max(c=>c.pos+(c.fim-c.ini)); }
        public static double Duracao(ProjetoEdicao p) { return Math.Max(DuracaoImagem(p),DuracaoSom(p)); }

        static void Conferir(ProjetoEdicao p,ref double a,ref double b) {
            if(Double.IsNaN(a) || Double.IsNaN(b)) throw new InvalidOperationException("Marque o início e o fim do corte.");
            if(a>b) { double t=a; a=b; b=t; }
            a=Math.Max(0,a); b=Math.Min(Duracao(p),b);
            if(b-a<Minimo) throw new InvalidOperationException("Marque um trecho maior para cortar.");
        }
        /// <summary>Remove [a,b] das linhas de imagem e fecha o buraco (o que vinha depois encosta).</summary>
        public static void CortarImagem(ProjetoEdicao p,double a,double b) {
            Conferir(p,ref a,ref b);
            var novo=new List<ClipeImagem>(); double corte=b-a;
            foreach(var c in p.imagem) {
                double s=c.pos, e=Fim(c);
                if(e<=a) { novo.Add(c); continue; }
                if(s>=b) { c.pos=s-corte; novo.Add(c); continue; }
                if(a-s>=Minimo) novo.Add(new ClipeImagem { arquivo=c.arquivo, ini=c.ini, fim=c.ini+(a-s), pos=s, trilha=c.trilha, opacidade=c.opacidade, nuvem=c.nuvem });
                if(e-b>=Minimo) novo.Add(new ClipeImagem { arquivo=c.arquivo, ini=c.ini+(b-s), fim=c.fim, pos=a, trilha=c.trilha, opacidade=c.opacidade, nuvem=c.nuvem });
            }
            if(novo.Count==0) throw new InvalidOperationException("O corte tiraria a imagem inteira.");
            p.imagem=novo; Ordenar(p);
        }
        /// <summary>Fatiar: divide em dois, no ponto `t`, cada trecho que passa por ali. Nada sai do lugar.</summary>
        public static void Fatiar(ProjetoEdicao p,double t,bool imagem,bool som) {
            Atualizar(p);
            if(Double.IsNaN(t)) throw new InvalidOperationException("Leve a agulha até o ponto da fatia.");
            int feitos=0;
            if(imagem) {
                var novo=new List<ClipeImagem>();
                foreach(var c in p.imagem) {
                    if(t-c.pos<0.1 || Fim(c)-t<0.1) { novo.Add(c); continue; }
                    double meio=c.ini+(t-c.pos);
                    novo.Add(new ClipeImagem { arquivo=c.arquivo, ini=c.ini, fim=meio, pos=c.pos, trilha=c.trilha, opacidade=c.opacidade, nuvem=c.nuvem });
                    novo.Add(new ClipeImagem { arquivo=c.arquivo, ini=meio, fim=c.fim, pos=t, trilha=c.trilha, opacidade=c.opacidade, nuvem=c.nuvem });
                    feitos++;
                }
                p.imagem=novo; Ordenar(p);
            }
            if(som) {
                var novo=new List<ClipeSom>();
                foreach(var c in p.som) {
                    if(t-c.pos<0.1 || c.pos+(c.fim-c.ini)-t<0.1) { novo.Add(c); continue; }
                    double meio=c.ini+(t-c.pos);
                    novo.Add(new ClipeSom { arquivo=c.arquivo, ini=c.ini, fim=meio, pos=c.pos, volume=c.volume, mudo=c.mudo, gerado=c.gerado, trilha=c.trilha });
                    novo.Add(new ClipeSom { arquivo=c.arquivo, ini=meio, fim=c.fim, pos=t, volume=c.volume, mudo=c.mudo, gerado=c.gerado, trilha=c.trilha });
                    feitos++;
                }
                p.som=novo;
            }
            if(feitos==0) throw new InvalidOperationException("Não há trecho para fatiar nesse ponto. Leve a agulha para dentro de um trecho.");
        }
        /// <summary>Os espaços vazios de uma linha de imagem: antes do primeiro trecho e entre dois trechos. Cada um é [início, fim].</summary>
        public static List<double[]> Espacos(ProjetoEdicao p,int trilha) {
            Atualizar(p);
            var r=new List<double[]>(); double s=0;
            foreach(var c in p.imagem.Where(o=>o.trilha==trilha).OrderBy(o=>o.pos)) {
                if(c.pos-s>=Minimo) r.Add(new[] { s,c.pos });
                s=Math.Max(s,Fim(c));
            }
            return r;
        }
        /// <summary>Fecha o espaço vazio que está em `t` na linha `trilha`: o que vem depois nela encosta (e, com `som`, o som também).</summary>
        public static void FecharEspaco(ProjetoEdicao p,int trilha,double t,bool som) {
            var e=Espacos(p,trilha).FirstOrDefault(x=>t>=x[0]-1e-6 && t<=x[1]+1e-6);
            if(e==null) throw new InvalidOperationException("Não há espaço vazio nesse ponto.");
            double tamanho=e[1]-e[0];
            foreach(var c in p.imagem) if(c.trilha==trilha && c.pos>=e[1]-1e-6) c.pos-=tamanho;
            if(som) foreach(var s in p.som) if(s.pos>=e[1]-1e-6) s.pos=Math.Max(0,s.pos-tamanho);
            Ordenar(p);
        }
        /// <summary>Remove [a,b] da trilha de som e fecha o buraco. A trilha de imagem não muda.</summary>
        public static void CortarSom(ProjetoEdicao p,double a,double b) {
            Conferir(p,ref a,ref b);
            var novo=new List<ClipeSom>(); double corte=b-a;
            foreach(var c in p.som) {
                double len=c.fim-c.ini, s=c.pos, e=s+len;
                if(e<=a) { novo.Add(c); continue; }
                if(s>=b) { c.pos=s-corte; novo.Add(c); continue; }
                if(a-s>=Minimo) novo.Add(new ClipeSom { arquivo=c.arquivo, ini=c.ini, fim=c.ini+(a-s), pos=s, volume=c.volume, mudo=c.mudo, gerado=c.gerado });
                if(e-b>=Minimo) novo.Add(new ClipeSom { arquivo=c.arquivo, ini=c.ini+(b-s), fim=c.fim, pos=a, volume=c.volume, mudo=c.mudo, gerado=c.gerado });
            }
            p.som=novo;
        }
        public static void MoverSom(ProjetoEdicao p,int indice,double pos,int trilha=-1) {
            if(indice<0 || indice>=p.som.Count) throw new InvalidOperationException("Esse clipe de som não existe mais.");
            if(Double.IsNaN(pos)) throw new InvalidOperationException("Ajuste inválido.");
            p.som[indice].pos=Math.Max(0,Math.Min(pos,24*3600));
            if(trilha>=0) p.som[indice].trilha=Math.Min(TrilhasSom-1,trilha);
        }
        /// <summary>A linha de som em que um clipe novo em [pos,pos+len] não fica por cima de outro (só para desenhar: todas tocam).</summary>
        public static int LinhaDeSomLivre(ProjetoEdicao p,double pos,double len) {
            for(int k=0;k<TrilhasSom;k++)
                if(!p.som.Any(s=>s.trilha==k && pos<s.pos+(s.fim-s.ini)-1e-6 && s.pos<pos+len-1e-6)) return k;
            return TrilhasSom-1;
        }
        public static void AjustarSom(ProjetoEdicao p,int indice,double? volume,bool? mudo,bool apagar) {
            if(indice<0 || indice>=p.som.Count) throw new InvalidOperationException("Esse clipe de som não existe mais.");
            if(apagar) { p.som.RemoveAt(indice); return; }
            if(volume.HasValue) p.som[indice].volume=Math.Max(0,Math.Min(2,volume.Value));
            if(mudo.HasValue) p.som[indice].mudo=mudo.Value;
        }
        static double DuracaoDaFonte(ProjetoEdicao p,string arquivo) {
            FonteEdicao f; return p.fontes.TryGetValue(arquivo,out f) ? f.duracao : Double.MaxValue;
        }
        /// <summary>Puxar a borda de um trecho da imagem: encurta ou estica (até onde o vídeo original vai e até encostar no
        /// vizinho da mesma linha). `pos` é onde ele começa; sem `pos`, o começo fica onde está.</summary>
        public static void ApararImagem(ProjetoEdicao p,int indice,double ini,double fim,double pos=Double.NaN) {
            Atualizar(p);
            if(indice<0 || indice>=p.imagem.Count) throw new InvalidOperationException("Esse trecho da imagem não existe mais.");
            if(Double.IsNaN(ini) || Double.IsNaN(fim)) throw new InvalidOperationException("Ajuste inválido.");
            var c=p.imagem[indice];
            ini=Math.Max(0,ini); fim=Math.Min(DuracaoDaFonte(p,c.arquivo),fim);
            if(Double.IsNaN(pos)) pos=c.pos;
            pos=Math.Max(0,pos);
            var vizinhos=p.imagem.Where(o=>o!=c && o.trilha==c.trilha).ToList();
            double antes=vizinhos.Where(o=>Fim(o)<=c.pos+1e-6).Select(o=>Fim(o)).DefaultIfEmpty(0).Max();
            double depois=vizinhos.Where(o=>o.pos>=Fim(c)-1e-6).Select(o=>o.pos).DefaultIfEmpty(Double.MaxValue).Min();
            if(pos<antes) { ini+=antes-pos; pos=antes; }
            if(pos+(fim-ini)>depois) fim=ini+(depois-pos);
            if(fim-ini<0.1) throw new InvalidOperationException("O trecho ficaria curto demais.");
            c.ini=ini; c.fim=fim; c.pos=pos; Ordenar(p);
        }
        /// <summary>Puxar a borda de um clipe de som: encurta ou estica; `pos` é onde ele começa na linha do tempo.</summary>
        public static void ApararSom(ProjetoEdicao p,int indice,double ini,double fim,double pos) {
            if(indice<0 || indice>=p.som.Count) throw new InvalidOperationException("Esse clipe de som não existe mais.");
            if(Double.IsNaN(ini) || Double.IsNaN(fim) || Double.IsNaN(pos)) throw new InvalidOperationException("Ajuste inválido.");
            var c=p.som[indice];
            ini=Math.Max(0,ini); fim=Math.Min(DuracaoDaFonte(p,c.arquivo),fim);
            if(fim-ini<0.1) throw new InvalidOperationException("O clipe ficaria curto demais.");
            c.ini=ini; c.fim=fim; c.pos=Math.Max(0,pos);
        }
        /// <summary>Arrastar um trecho da imagem: ele fica onde for solto, na linha escolhida, e pode deixar espaço vazio.
        /// Dois trechos não ocupam o mesmo lugar na mesma linha: se cair em cima de outro, vai para a borda livre mais perto.
        /// `ima` (segundos) é a distância em que o trecho gruda na borda de um vizinho ou no zero.</summary>
        public static void MoverImagem(ProjetoEdicao p,int indice,double pos,int trilha,double ima=0) {
            Atualizar(p);
            if(indice<0 || indice>=p.imagem.Count) throw new InvalidOperationException("Esse trecho da imagem não existe mais.");
            if(Double.IsNaN(pos)) throw new InvalidOperationException("Ajuste inválido.");
            var c=p.imagem[indice]; double len=c.fim-c.ini;
            trilha=Math.Max(0,Math.Min(TrilhasImagem-1,trilha)); pos=Math.Max(0,Math.Min(pos,24*3600));
            var outros=p.imagem.Where(o=>o!=c && o.trilha==trilha).ToList();
            Func<double,bool> livre=x=>x>=-1e-9 && !outros.Any(o=>x<Fim(o)-1e-6 && o.pos<x+len-1e-6);
            var bordas=new List<double> { 0 };
            foreach(var o in outros) { bordas.Add(Fim(o)); bordas.Add(o.pos-len); }
            if(Double.IsNaN(ima) || ima<0) ima=0;
            var perto=bordas.Where(x=>Math.Abs(x-pos)<=ima && livre(x)).OrderBy(x=>Math.Abs(x-pos)).ToList();
            double destino;
            if(perto.Count>0) destino=perto[0];
            else if(livre(pos)) destino=pos;
            else destino=bordas.Where(livre).OrderBy(x=>Math.Abs(x-pos)).First();      // o fim do último trecho está sempre livre
            c.pos=Math.Max(0,destino); c.trilha=trilha; Ordenar(p);
        }
        /// <summary>O trecho [pos,pos+len] cabe na linha sem ficar por cima de outro?</summary>
        public static bool Cabe(ProjetoEdicao p,int trilha,double pos,double len) {
            Atualizar(p);
            return pos>=0 && !p.imagem.Any(o=>o.trilha==trilha && pos<Fim(o)-1e-6 && o.pos<pos+len-1e-6);
        }
        /// <summary>A mistura de um trecho da linha de cima: 1 cobre o de baixo, 0.5 mostra metade de cada um.</summary>
        public static void Misturar(ProjetoEdicao p,int indice,double opacidade) {
            Atualizar(p);
            if(indice<0 || indice>=p.imagem.Count) throw new InvalidOperationException("Esse trecho da imagem não existe mais.");
            if(Double.IsNaN(opacidade)) throw new InvalidOperationException("Ajuste inválido.");
            p.imagem[indice].opacidade=Math.Max(0.05,Math.Min(1,opacidade));
        }
        /// <summary>Apaga um trecho da imagem. O lugar dele fica vazio (para fechar, use FecharEspaco).</summary>
        public static void ApagarImagem(ProjetoEdicao p,int indice) {
            Atualizar(p);
            if(indice<0 || indice>=p.imagem.Count) throw new InvalidOperationException("Esse trecho da imagem não existe mais.");
            if(p.imagem.Count==1) throw new InvalidOperationException("A imagem precisa de pelo menos um trecho.");
            p.imagem.RemoveAt(indice);
        }
        /// <summary>Encaixa no fim das trilhas o trecho novo [de,ate] de um vídeo que voltou do servidor (anterior + novo).
        /// Se o som do projeto (a música que ficou guardada) já toca nesse intervalo, é ele que continua: o som gerado do
        /// trecho entra mudo, e a função devolve true.</summary>
        public static bool EncaixarTrecho(ProjetoEdicao p,string arquivo,double de,double ate,bool temSom) {
            if(ate-de<Minimo) return false;
            double fimDaImagem=DuracaoImagem(p);
            bool continua=SomDoProjetoCobre(p,fimDaImagem,fimDaImagem+(ate-de));
            p.imagem.Add(new ClipeImagem { arquivo=arquivo, ini=de, fim=ate, pos=fimDaImagem, trilha=0 });
            if(temSom) p.som.Add(new ClipeSom { arquivo=arquivo, ini=de, fim=ate, pos=fimDaImagem, gerado=true, mudo=continua, trilha=LinhaDeSomLivre(p,fimDaImagem,ate-de) });
            return continua;
        }
        /// <summary>Põe no espaço vazio que começa em `a` (linha `trilha`) o trecho gerado para ele. O trecho raramente sai com o
        /// tamanho exato do espaço: o que vem depois nessa linha (e o som que começa depois) acompanha, para a emenda do fim
        /// continuar no quadro certo. Se o espaço não existe mais, o trecho vai para o fim da linha. Devolve true se o som
        /// do projeto já toca ali (então o som gerado entra mudo).</summary>
        public static bool EncaixarNoEspaco(ProjetoEdicao p,int trilha,double a,string arquivo,double ini,double fim,bool temSom) {
            Atualizar(p);
            double len=fim-ini;
            if(len<Minimo) return false;
            trilha=Math.Max(0,Math.Min(TrilhasImagem-1,trilha));
            var e=Espacos(p,trilha).FirstOrDefault(x=>a>=x[0]-0.05 && a<x[1]-Minimo);
            double pos;
            if(e==null) pos=p.imagem.Where(c=>c.trilha==trilha).Select(c=>Fim(c)).DefaultIfEmpty(0).Max();
            else {
                pos=e[0]; double sobra=len-(e[1]-e[0]);
                foreach(var c in p.imagem) if(c.trilha==trilha && c.pos>=e[1]-1e-6) c.pos+=sobra;
                foreach(var s in p.som) if(s.pos>=e[1]-1e-6) s.pos=Math.Max(0,s.pos+sobra);
            }
            bool continua=SomDoProjetoCobre(p,pos,pos+len);
            p.imagem.Add(new ClipeImagem { arquivo=arquivo, ini=ini, fim=fim, pos=pos, trilha=trilha });
            if(temSom) p.som.Add(new ClipeSom { arquivo=arquivo, ini=ini, fim=fim, pos=pos, gerado=true, mudo=continua, trilha=LinhaDeSomLivre(p,pos,len) });
            Ordenar(p);
            return continua;
        }
        /// <summary>Onde termina o último trecho de uma linha de imagem (0 se ela está vazia).</summary>
        public static double FimDaLinha(ProjetoEdicao p,int trilha) { Atualizar(p); return p.imagem.Where(c=>c.trilha==trilha).Select(c=>Fim(c)).DefaultIfEmpty(0).Max(); }
        /// <summary>Os trechos que encostam num espaço vazio da linha: o de antes e o de depois (null se não houver).</summary>
        public static ClipeImagem[] Pontas(ProjetoEdicao p,int trilha,double[] espaco) {
            Atualizar(p);
            return new[] { p.imagem.FirstOrDefault(c=>c.trilha==trilha && Math.Abs(Fim(c)-espaco[0])<0.05),
                           p.imagem.FirstOrDefault(c=>c.trilha==trilha && Math.Abs(c.pos-espaco[1])<0.05) };
        }
        /// <summary>O som do projeto (clipes que não vieram de continuação, audíveis) toca em pelo menos metade de [de,ate]?</summary>
        public static bool SomDoProjetoCobre(ProjetoEdicao p,double de,double ate) {
            if(ate-de<Minimo) return false;
            double coberto=0;
            foreach(var s in p.som) {
                if(s.gerado || s.mudo || s.volume<=0.001) continue;
                coberto+=Math.Max(0,Math.Min(ate,s.pos+(s.fim-s.ini))-Math.Max(de,s.pos));
            }
            return coberto>=(ate-de)*0.5;
        }
        /// <summary>Segundos de som audível do projeto que passam do fim da imagem (a parte que ainda espera imagem).</summary>
        public static double SobraDeSom(ProjetoEdicao p) {
            double fim=p.som.Where(s=>!s.mudo && s.volume>0.001).Select(s=>s.pos+(s.fim-s.ini)).DefaultIfEmpty(0).Max();
            return Math.Max(0,fim-DuracaoImagem(p));
        }
        /// <summary>O projeto tem trabalho feito (cortes, som mexido, base enviada, vídeo final)? Um vídeo só aberto no editor não é rascunho.</summary>
        public static bool TemTrabalho(ProjetoEdicao p) {
            return p.base_servidor>0 || p.finalizado>0 || !(SomIntacto(p) || (ImagemIntacta(p) && p.som.Count==0));
        }
        /// <summary>Anota que o vídeo `id` do servidor é deste projeto (a base que ele mandou ou a continuação que ele encaixou).</summary>
        public static void Ligar(ProjetoEdicao p,int id) {
            if(p.servidor==null) p.servidor=new List<int>();
            if(id>0 && !p.servidor.Contains(id)) p.servidor.Add(id);
        }
        public static bool Pertence(ProjetoEdicao p,int id) {
            return id>0 && (p.base_servidor==id || p.ultimo_incorporado==id || (p.servidor!=null && p.servidor.Contains(id)));
        }
        /// <summary>A imagem é um único arquivo inteiro, sem cortes: dá para copiar sem recodificar.</summary>
        public static bool ImagemIntacta(ProjetoEdicao p) {
            Atualizar(p);
            if(p.imagem.Count!=1) return false;
            var c=p.imagem[0]; FonteEdicao f;
            return p.fontes.TryGetValue(c.arquivo,out f) && c.trilha==0 && c.pos<Minimo && c.ini<Minimo && Math.Abs(c.fim-f.duracao)<Minimo*2;
        }
        public static bool SomIntacto(ProjetoEdicao p) {
            if(!ImagemIntacta(p) || p.som.Count!=1) return false;
            var s=p.som[0]; var c=p.imagem[0];
            return s.arquivo==c.arquivo && s.pos<Minimo && s.ini<Minimo && Math.Abs(s.fim-c.fim)<Minimo*2 && !s.mudo && Math.Abs(s.volume-1)<0.001;
        }
        /// <summary>Taxa da imagem recodificada: bem acima da original (para não perder qualidade) e, na base, dentro de 50 MB.</summary>
        public static int Kbps(ProjetoEdicao p,long? limiteBytes) {
            int origem=p.imagem.Select(c=>p.fontes.ContainsKey(c.arquivo) ? p.fontes[c.arquivo].kbps : 0).DefaultIfEmpty(0).Max();
            int alvo=Math.Max(6000,Math.Min(20000,origem*3));
            if(limiteBytes.HasValue) {
                double segundos=Math.Max(1,DuracaoImagem(p));
                alvo=Math.Min(alvo,(int)(limiteBytes.Value*8/1000.0/segundos*0.92));
            }
            return Math.Max(600,alvo);
        }
        /// <summary>Os argumentos do FFmpeg para renderizar o projeto. `arquivos` devolve a ordem das entradas (-i).</summary>
        public static string Argumentos(ProjetoEdicao p,bool comSom,int kbps,out List<string> arquivos) {
            arquivos=new List<string>();
            var entrada=arquivos;
            Func<string,int> indice=a=>{ int i=entrada.IndexOf(a); if(i<0) { entrada.Add(a); i=entrada.Count-1; } return i; };
            var sons=comSom ? p.som.Where(s=>!s.mudo && s.volume>0.001).ToList() : new List<ClipeSom>();
            double total=DuracaoImagem(p);
            if(ImagemIntacta(p) && (sons.Count==0 || SomIntacto(p))) {                 // nada mudou na imagem: copia
                indice(p.imagem[0].arquivo);
                return sons.Count==0 ? "-map 0:v:0 -c:v copy -an" : "-map 0:v:0 -map 0:a:0 -c copy";
            }
            var g=new StringBuilder(); bool copiaImagem=ImagemIntacta(p);
            if(copiaImagem) indice(p.imagem[0].arquivo);
            else {
                // Todo trecho vai para o tamanho do projeto sem deformar (um vídeo de outra proporção ganha faixas pretas).
                string medida="scale="+p.largura+":"+p.altura+":force_original_aspect_ratio=decrease:flags=lanczos,pad="+p.largura+":"+p.altura+":-1:-1,setsar=1,fps="+N(p.fps)+",format=yuv420p";
                // A linha de baixo vira uma fita contínua: os trechos na ordem e, nos espaços vazios, preto.
                var partes=new List<string>(); double s=0;
                Action<double> preto=d=> {
                    g.Append("color=c=black:s="+p.largura+"x"+p.altura+":r="+N(p.fps)+":d="+N(d)+",format=yuv420p,setsar=1[v"+partes.Count+"];");
                    partes.Add("[v"+partes.Count+"]");
                };
                foreach(var c in p.imagem.Where(c=>c.trilha==0).OrderBy(c=>c.pos)) {
                    if(c.pos-s>=Minimo) preto(c.pos-s);
                    g.Append("["+indice(c.arquivo)+":v:0]trim=start="+N(c.ini)+":end="+N(c.fim)+",setpts=PTS-STARTPTS,"+medida+"[v"+partes.Count+"];");
                    partes.Add("[v"+partes.Count+"]");
                    s=Fim(c);
                }
                if(total-s>=Minimo) preto(total-s);
                var cima=p.imagem.Where(c=>c.trilha>0).OrderBy(c=>c.pos).ToList();
                g.Append(String.Join("",partes)+"concat=n="+partes.Count+":v=1:a=0"+(cima.Count>0 ? "[b0]" : "[v]")+";");
                // A linha de cima cobre a de baixo enquanto cada trecho dela dura.
                for(int k=0;k<cima.Count;k++) {
                    var c=cima[k];
                    g.Append("["+indice(c.arquivo)+":v:0]trim=start="+N(c.ini)+":end="+N(c.fim)+",setpts=PTS-STARTPTS,"+medida+(c.opacidade<0.995 ? ",format=yuva420p,colorchannelmixer=aa="+N(c.opacidade) : "")+",setpts=PTS+"+N(c.pos)+"/TB[o"+k+"];");
                    g.Append("[b"+k+"][o"+k+"]overlay=eof_action=pass:enable='between(t,"+N(c.pos)+","+N(Fim(c))+")'"+(k==cima.Count-1 ? "[v]" : "[b"+(k+1)+"]")+";");
                }
            }
            for(int j=0;j<sons.Count;j++) {
                var s=sons[j]; int atraso=(int)Math.Round(s.pos*1000);
                g.Append("["+indice(s.arquivo)+":a:0]atrim=start="+N(s.ini)+":end="+N(s.fim)+",asetpts=PTS-STARTPTS,aresample=48000,aformat=channel_layouts=stereo,volume="+N(s.volume)
                    +(atraso>0 ? ",adelay="+atraso+":all=1" : "")+"[a"+j+"];");
            }
            if(sons.Count>0) {
                for(int j=0;j<sons.Count;j++) g.Append("[a"+j+"]");
                // o som acompanha a duração da imagem: completa com silêncio até o fim (duração fixa, nunca infinita) e corta o que passar
                g.Append((sons.Count>1 ? "amix=inputs="+sons.Count+":normalize=0:duration=longest," : "anull,")+"apad=whole_dur="+N(total)+",atrim=end="+N(total)+"[a];");
            }
            string grafo=g.ToString().TrimEnd(';');
            string video=copiaImagem ? "-map 0:v:0 -c:v copy" : "-map \"[v]\" -c:v libopenh264 -b:v "+kbps+"k -maxrate "+(kbps*3/2)+"k -allow_skip_frames 0 -g "+(int)Math.Round(p.fps*2);
            string audio=sons.Count>0 ? "-map \"[a]\" -c:a aac -b:a 192k" : "-an";
            return "-filter_complex \""+grafo+"\" "+video+" "+audio+" -t "+N(total);
        }
    }

    /// <summary>O FFmpeg que vai no pacote (ffmpeg\ffmpeg.exe): ler um vídeo e renderizar, sem janela e com andamento.</summary>
    public static class Ffmpeg {
        public static string Caminho { get { return Path.Combine(AppDomain.CurrentDomain.BaseDirectory,"ffmpeg","ffmpeg.exe"); } }
        public static bool Disponivel { get { return File.Exists(Caminho); } }

        static readonly List<Process> rodando=new List<Process>();
        /// <summary>Ao sair do Camarim: nenhum FFmpeg fica rodando sozinho.</summary>
        public static void Encerrar() { lock(rodando) foreach(var p in rodando) try { if(!p.HasExited) p.Kill(); } catch { } }
        public static async Task<Tuple<int,string>> Rodar(string argumentos,Action<double> segundosProntos=null,int limiteSegundos=1800) {
            if(!Disponivel) throw new InvalidOperationException("Falta o FFmpeg na pasta do Camarim (ffmpeg\\ffmpeg.exe). Extraia o ZIP inteiro.");
            var info=new ProcessStartInfo(Caminho,"-hide_banner -nostdin -y "+argumentos) { UseShellExecute=false, CreateNoWindow=true, RedirectStandardError=true, StandardErrorEncoding=Encoding.UTF8 };
            using(var processo=new Process { StartInfo=info, EnableRaisingEvents=true }) {
                var saida=new StringBuilder(); var fim=new TaskCompletionSource<bool>();
                var tempo=new Regex(@"time=(\d+):(\d\d):(\d\d(?:\.\d+)?)");
                processo.ErrorDataReceived+=(s,e)=> {
                    if(e.Data==null) return;
                    lock(saida) { if(saida.Length<60000) saida.AppendLine(e.Data); }
                    var m=tempo.Match(e.Data);
                    if(m.Success && segundosProntos!=null) segundosProntos(Int32.Parse(m.Groups[1].Value)*3600+Int32.Parse(m.Groups[2].Value)*60+Double.Parse(m.Groups[3].Value,CultureInfo.InvariantCulture));
                };
                processo.Exited+=(s,e)=>fim.TrySetResult(true);
                processo.Start(); processo.BeginErrorReadLine();
                lock(rodando) rodando.Add(processo);
                try {
                    var terminou=await Task.WhenAny(fim.Task,Task.Delay(TimeSpan.FromSeconds(limiteSegundos)));
                    if(terminou!=fim.Task) { try { processo.Kill(); } catch { } throw new InvalidOperationException("O FFmpeg demorou demais e foi interrompido."); }
                    processo.WaitForExit();
                    lock(saida) return Tuple.Create(processo.ExitCode,saida.ToString());
                } finally { lock(rodando) rodando.Remove(processo); }
            }
        }
        /// <summary>O último quadro do vídeo (ou, com `primeiro`, o primeiro), em JPEG (até 1280 px no lado maior). Null se não deu.</summary>
        public static async Task<byte[]> UltimoQuadro(string video,bool primeiro=false) {
            if(!Disponivel) return null;
            string jpg=Path.Combine(Path.GetTempPath(),"camarim-quadro-"+Guid.NewGuid().ToString("N")+".jpg");
            try {
                // -sseof: só o último segundo é lido; -update 1: cada quadro regrava o arquivo, e fica o último
                var r=await Rodar((primeiro ? "" : "-sseof -1 ")+"-i \""+video+"\" -an -vf \"scale='min(1280,iw)':'min(1280,ih)':force_original_aspect_ratio=decrease\" -q:v 3 "+(primeiro ? "-frames:v 1 " : "")+"-update 1 \""+jpg+"\"",null,60);
                if(r.Item1!=0 || !File.Exists(jpg)) return null;
                var b=File.ReadAllBytes(jpg);
                return b.Length>3 && b[0]==0xFF && b[1]==0xD8 ? b : null;
            } catch { return null; }
            finally { try { if(File.Exists(jpg)) File.Delete(jpg); } catch { } }
        }
        /// <summary>O filtro do FFmpeg que tira do quadro só o pedaço [x, y, w, h] (frações de 0 a 1 da largura e da altura).
        /// Null se o pedaço não é válido (fora do quadro ou pequeno demais).</summary>
        public static string FiltroDeRecorte(double x,double y,double w,double h) {
            if(Double.IsNaN(x) || Double.IsNaN(y) || Double.IsNaN(w) || Double.IsNaN(h)) return null;
            x=Math.Max(0,Math.Min(1,x)); y=Math.Max(0,Math.Min(1,y)); w=Math.Min(w,1-x); h=Math.Min(h,1-y);
            if(w<0.02 || h<0.02) return null;
            Func<double,string> n=v=>v.ToString("0.#####",CultureInfo.InvariantCulture);
            return "crop=trunc(iw*"+n(w)+"):trunc(ih*"+n(h)+"):trunc(iw*"+n(x)+"):trunc(ih*"+n(y)+")";
        }
        /// <summary>O quadro que está em `segundos` do vídeo, em JPEG de alta qualidade e no tamanho original (com `filtro`,
        /// só um pedaço dele: ver FiltroDeRecorte). Null se não deu.</summary>
        public static async Task<byte[]> QuadroEm(string video,double segundos,string filtro=null) {
            if(!Disponivel) return null;
            string jpg=Path.Combine(Path.GetTempPath(),"camarim-quadro-"+Guid.NewGuid().ToString("N")+".jpg");
            try {
                foreach(double recuo in new[] { 0.0,0.1,0.3 }) {          // no fim do arquivo pode não haver quadro exatamente ali
                    double t=Math.Max(0,segundos-recuo);
                    // sem "-ss" no começo: com "-ss 0" este FFmpeg não entrega nada de uma imagem parada (foto .jpg ou .png),
                    // e é por aqui que a foto carregada num espaço e a foto do casal entram no projeto
                    var r=await Rodar((t>0.0005 ? "-ss "+t.ToString("0.###",CultureInfo.InvariantCulture)+" " : "")+"-i \""+video+"\" -an "+(filtro!=null ? "-vf \""+filtro+"\" " : "")+"-frames:v 1 -q:v 1 -update 1 \""+jpg+"\"",null,60);
                    if(r.Item1==0 && File.Exists(jpg)) {
                        var b=File.ReadAllBytes(jpg);
                        if(b.Length>3 && b[0]==0xFF && b[1]==0xD8) return b;
                    }
                }
                return null;
            } catch { return null; }
            finally { try { if(File.Exists(jpg)) File.Delete(jpg); } catch { } }
        }
        /// <summary>Traz o som de um arquivo de áudio (mp3, wav, m4a…) ou de um vídeo para dentro do projeto, como AAC num
        /// .mp4 só de som (o mesmo tipo de arquivo das outras fontes). Devolve a duração dele.</summary>
        public static async Task<FonteEdicao> TrazerSom(string origem,string destino) {
            var r=await Rodar("-i \""+origem+"\" -vn -map 0:a:0 -c:a aac -b:a 192k -movflags +faststart \""+destino+"\"",null,900);
            if(r.Item1!=0 || !File.Exists(destino) || new FileInfo(destino).Length<500) {
                try { if(File.Exists(destino)) File.Delete(destino); } catch { }
                throw new InvalidOperationException("Não consegui ler o som desse arquivo.");
            }
            var lido=await Rodar("-i \""+destino+"\"",null,60);
            var d=Regex.Match(lido.Item2,@"Duration: (\d+):(\d\d):(\d\d(?:\.\d+)?)");
            if(!d.Success) { try { File.Delete(destino); } catch { } throw new InvalidOperationException("Não consegui ler o som desse arquivo."); }
            return new FonteEdicao { duracao=Int32.Parse(d.Groups[1].Value)*3600+Int32.Parse(d.Groups[2].Value)*60+Double.Parse(d.Groups[3].Value,CultureInfo.InvariantCulture), som=true };
        }
        /// <summary>Duração, taxa, tamanho, quadros por segundo e se tem som (lidos do cabeçalho que o FFmpeg imprime).</summary>
        public static async Task<FonteEdicao> Ler(string arquivo,ProjetoEdicao medidas=null) {
            var r=await Rodar("-i \""+arquivo+"\"",null,60);
            string t=r.Item2;
            var d=Regex.Match(t,@"Duration: (\d+):(\d\d):(\d\d(?:\.\d+)?)");
            var v=Regex.Match(t,@"Stream #.*Video:.*?(\d{2,5})x(\d{2,5})");
            if(!d.Success || !v.Success) throw new InvalidOperationException("Não consegui ler esse vídeo.");
            var f=new FonteEdicao { duracao=Int32.Parse(d.Groups[1].Value)*3600+Int32.Parse(d.Groups[2].Value)*60+Double.Parse(d.Groups[3].Value,CultureInfo.InvariantCulture),
                som=Regex.IsMatch(t,@"Stream #.*Audio:") };
            var k=Regex.Match(t,@"bitrate: (\d+) kb/s"); if(k.Success) f.kbps=Int32.Parse(k.Groups[1].Value);
            if(medidas!=null) {
                medidas.largura=Int32.Parse(v.Groups[1].Value)/2*2; medidas.altura=Int32.Parse(v.Groups[2].Value)/2*2;
                var q=Regex.Match(t,@"(\d+(?:\.\d+)?) fps"); if(q.Success) medidas.fps=Math.Max(1,Math.Min(120,Double.Parse(q.Groups[1].Value,CultureInfo.InvariantCulture)));
            }
            return f;
        }
        /// <summary>Renderiza o projeto para `saida`. Com `limiteBytes`, a taxa é calculada para caber (o vídeo base tem 50 MB).</summary>
        public static async Task Renderizar(ProjetoEdicao p,string pasta,string saida,bool comSom,long? limiteBytes,Action<double> andamento,int limiteSegundos=0) {
            List<string> arquivos;
            string resto=Edicao.Argumentos(p,comSom,Edicao.Kbps(p,limiteBytes),out arquivos);
            var entradas=String.Join(" ",arquivos.Select(a=>"-i \""+Path.Combine(pasta,a)+"\""));
            double total=Math.Max(0.1,Edicao.DuracaoImagem(p));
            // o prazo acompanha o tamanho do vídeo: um render que não termina é interrompido, em vez de ficar rodando para sempre
            if(limiteSegundos<=0) limiteSegundos=(int)Math.Min(3600,120+total*20);
            var r=await Rodar(entradas+" "+resto+" -movflags +faststart \""+saida+"\"",s=> { if(andamento!=null) andamento(Math.Min(1,s/total)); },limiteSegundos);
            if(r.Item1!=0 || !File.Exists(saida) || new FileInfo(saida).Length<1000) {
                try { if(File.Exists(saida)) File.Delete(saida); } catch { }
                string ultimas=String.Join(" ",r.Item2.Split('\n').Select(l=>l.Trim()).Where(l=>l.Length>0).Reverse().Take(2).Reverse());
                throw new InvalidOperationException("O FFmpeg não conseguiu renderizar: "+(ultimas.Length>220 ? ultimas.Substring(ultimas.Length-220) : ultimas));
            }
        }
    }

    /// <summary>Os projetos no disco: um por vídeo aberto no editor, com a cópia do vídeo dentro.</summary>
    public sealed class ProjetosEdicao {
        public const string Host="editor.camarim.local";
        static readonly Regex Id=new Regex(@"^p\d{14}[a-f0-9]{4}$");
        static readonly Regex Fonte=new Regex(@"^fonte\d{1,3}\.mp4$");
        public readonly string Raiz;
        readonly JavaScriptSerializer json=new JavaScriptSerializer { MaxJsonLength=8*1024*1024 };
        public ProjetosEdicao(string raiz=null) { Raiz=raiz ?? Path.Combine(Foto.Pasta,"editor"); }

        public string Pasta(string id) { if(id==null || !Id.IsMatch(id)) throw new InvalidOperationException("Projeto de edição inválido."); return Path.Combine(Raiz,id); }
        public string Url(string id,string arquivo) { return "https://"+Host+"/"+id+"/"+arquivo; }
        /// <summary>A capa do rascunho: o primeiro trecho que aparece no vídeo (no empate, o da linha de cima, que cobre o de baixo)
        /// e o segundo da fonte onde ele começa. Nulo quando o projeto ainda não tem imagem.</summary>
        public string Capa(ProjetoEdicao p,out double segundo) {
            var c=p.imagem.Where(x=>Fonte.IsMatch(x.arquivo ?? "")).OrderBy(x=>x.pos).ThenByDescending(x=>x.trilha).FirstOrDefault();
            segundo=c==null ? 0 : c.ini;
            return c==null ? null : Url(p.id,c.arquivo);
        }
        public void Salvar(ProjetoEdicao p) {
            foreach(var c in p.imagem) if(!Fonte.IsMatch(c.arquivo)) throw new InvalidOperationException("Projeto com arquivo inesperado.");
            foreach(var c in p.som) if(!Fonte.IsMatch(c.arquivo)) throw new InvalidOperationException("Projeto com arquivo inesperado.");
            if(p.imagens!=null) foreach(var c in p.imagens) if(!Imagem.IsMatch(c.arquivo ?? "")) throw new InvalidOperationException("Projeto com arquivo inesperado.");
            if(p.capturas!=null) foreach(string c in p.capturas) if(!Imagem.IsMatch(c ?? "")) throw new InvalidOperationException("Projeto com arquivo inesperado.");
            p.alterado=DateTime.Now.ToString("s");
            string pasta=Pasta(p.id); Directory.CreateDirectory(pasta);
            string destino=Path.Combine(pasta,"projeto.json"), temporario=destino+".novo";
            File.WriteAllText(temporario,json.Serialize(p),Encoding.UTF8);
            if(File.Exists(destino)) File.Delete(destino);
            File.Move(temporario,destino);
        }
        public ProjetoEdicao Ler(string id) {
            var p=json.Deserialize<ProjetoEdicao>(File.ReadAllText(Path.Combine(Pasta(id),"projeto.json"),Encoding.UTF8));
            if(p==null || p.id!=id || p.imagem==null || p.som==null || p.fontes==null) throw new InvalidOperationException("Não consegui abrir esse projeto de edição.");
            return Edicao.Atualizar(p);
        }
        public List<ProjetoEdicao> Todos() {
            var lista=new List<ProjetoEdicao>();
            if(!Directory.Exists(Raiz)) return lista;
            foreach(var pasta in Directory.GetDirectories(Raiz)) {
                string id=Path.GetFileName(pasta);
                if(!Id.IsMatch(id)) continue;
                try { lista.Add(Ler(id)); } catch { }
            }
            return lista;
        }
        public ProjetoEdicao DaOrigem(string origem) { return Todos().Where(p=>p.origem==origem).OrderByDescending(p=>p.alterado).FirstOrDefault(); }
        /// <summary>O projeto dono do vídeo `id` do servidor: o que o mandou como base ou encaixou como continuação.
        /// Abrir esse vídeo no editor é abrir o projeto, com o som que ainda sobra e tudo o que já foi editado.</summary>
        public ProjetoEdicao DoServidor(int id) {
            return Todos().Where(p=>Edicao.Pertence(p,id) && p.origem!="render:"+id).OrderByDescending(p=>p.alterado).FirstOrDefault();
        }
        /// <summary>O nome da próxima fonte livre do projeto (fonte1.mp4, fonte2.mp4…), sem criar o arquivo.</summary>
        public string ProximaFonte(ProjetoEdicao p) {
            string pasta=Pasta(p.id); Directory.CreateDirectory(pasta);
            int n=1; while(File.Exists(Path.Combine(pasta,"fonte"+n+".mp4"))) n++;
            return "fonte"+n+".mp4";
        }
        static readonly Regex Imagem=new Regex(@"^imagem\d{1,3}\.jpg$");
        /// <summary>Guarda no projeto uma imagem (JPEG) carregada num espaço vazio: imagem1.jpg, imagem2.jpg… Devolve o nome.</summary>
        public string AdicionarImagem(ProjetoEdicao p,byte[] jpeg) {
            string pasta=Pasta(p.id); Directory.CreateDirectory(pasta);
            int n=1; while(File.Exists(Path.Combine(pasta,"imagem"+n+".jpg"))) n++;
            string nome="imagem"+n+".jpg";
            File.WriteAllBytes(Path.Combine(pasta,nome),jpeg);
            return nome;
        }
        /// <summary>Copia um vídeo para dentro do projeto como a próxima fonte (fonte1.mp4, fonte2.mp4…). Devolve o nome.</summary>
        public string Adicionar(ProjetoEdicao p,string video) {
            string pasta=Pasta(p.id); Directory.CreateDirectory(pasta);
            int n=1; while(File.Exists(Path.Combine(pasta,"fonte"+n+".mp4"))) n++;
            string nome="fonte"+n+".mp4";
            File.Copy(video,Path.Combine(pasta,nome),false);
            return nome;
        }
        public static string NovoId(DateTime agora) { return "p"+agora.ToString("yyyyMMddHHmmss")+Guid.NewGuid().ToString("N").Substring(0,4); }
    }

    /// <summary>A ponte do editor: abre projetos, aplica os cortes, manda a imagem para a base e exporta.</summary>
    sealed class Editor {
        readonly Form dono;
        readonly Vista tela;
        public readonly ProjetosEdicao Projetos=new ProjetosEdicao();
        readonly Func<string,string> arquivoDaOrigem;         // "render:123" ou "importado:nome" → caminho do vídeo no disco
        readonly Func<string,int,Task<int>> enviarBase;       // manda um .mp4 como vídeo base (e de qual base ele continua); devolve o id no servidor (0 se recusou)
        readonly Func<string,string> reservarExportacao;      // nome sugerido → caminho livre na pasta do Camarim
        readonly Action aposExportar;
        readonly Func<string,int,string,Task<int>> enviarFinal;   // manda o vídeo final do projeto (Galeria e chat); devolve o id no servidor
        readonly Func<byte[],byte[],string,int,string,string,Task<int>> enviarTrecho;   // pede o trecho de um espaço vazio (quadro de antes, quadro de depois, texto, segundos); devolve o id
        readonly Func<byte[],byte[],string,string,Task<int>> enviarCasal;   // pede a foto do casal (quadro da pessoa 1, quadro da pessoa 2, ideia, destino); devolve o id
        readonly JavaScriptSerializer json=new JavaScriptSerializer { MaxJsonLength=8*1024*1024 };
        ProjetoEdicao atual;
        readonly List<string> desfazer=new List<string>();
        bool ocupado;
        public const int MaxCapturas=2;

        public Editor(Form janela,Vista vista,Func<string,string> origem,Func<string,int,Task<int>> basePeloEstudio,Func<string,string> reservar,Action exportou,Func<string,int,string,Task<int>> finalPeloEstudio,Func<byte[],byte[],string,int,string,string,Task<int>> trechoPeloEstudio=null,Func<byte[],byte[],string,string,Task<int>> casalPeloEstudio=null) {
            dono=janela; tela=vista; arquivoDaOrigem=origem; enviarBase=basePeloEstudio; reservarExportacao=reservar; aposExportar=exportou; enviarFinal=finalPeloEstudio;
            enviarTrecho=trechoPeloEstudio; enviarCasal=casalPeloEstudio;
        }
        /// <summary>O andamento do FFmpeg chega por outra linha de execução; a tela (WebView2) só aceita a da janela.</summary>
        Action<double> Andamento(string oque) {
            double ultimo=-1;
            return pct=> {
                if(pct-ultimo<0.02 && pct<1) return;
                ultimo=pct;
                try { dono.BeginInvoke((Action)(()=>tela.Postar(new {tipo="editor_progresso",oque=oque,pct=pct}))); } catch { }
            };
        }
        void Postar() {
            Edicao.Atualizar(atual);
            var urls=new Dictionary<string,string>();
            foreach(string a in atual.fontes.Keys) urls[a]=Projetos.Url(atual.id,a);
            foreach(var i in atual.imagens) urls[i.arquivo]=Projetos.Url(atual.id,i.arquivo);
            foreach(string q in atual.capturas) urls[q]=Projetos.Url(atual.id,q);
            tela.Postar(new {tipo="editor_projeto",projeto=atual,urls=urls,duracao_imagem=Edicao.DuracaoImagem(atual),duracao=Edicao.Duracao(atual),pode_desfazer=desfazer.Count>0,
                             ffmpeg=Ffmpeg.Disponivel,na_base=atual.base_servidor>0});
        }
        void Mudar(Action<ProjetoEdicao> operacao) {
            if(atual==null) throw new InvalidOperationException("Abra um vídeo no editor antes.");
            if(ocupado) throw new InvalidOperationException("Espere a renderização terminar.");
            string antes=json.Serialize(atual);
            var copia=json.Deserialize<ProjetoEdicao>(antes);
            operacao(copia);
            Projetos.Salvar(copia);
            desfazer.Add(antes); if(desfazer.Count>40) desfazer.RemoveAt(0);
            atual=copia; Postar();
        }
        public async Task Receber(Dictionary<string,object> d) {
            string acao=Vista.Texto(d,"acao");
            try {
                switch(acao) {
                    case "editor_abrir": await Abrir(Vista.Texto(d,"origem")); break;
                    case "editor_cortar": {
                        double a=Numero(d,"a"), b=Numero(d,"b"); bool imagem=Vista.Logico(d,"imagem")==true, som=Vista.Logico(d,"som")==true;
                        if(!imagem && !som) throw new InvalidOperationException("Escolha cortar a imagem, o som ou os dois.");
                        Mudar(p=> { if(som) Edicao.CortarSom(p,a,b); if(imagem) Edicao.CortarImagem(p,a,b); });
                        break; }
                    case "editor_aparar": {
                        int i=Vista.Inteiro(d,"i") ?? -1; double ini=Numero(d,"ini"), fim=Numero(d,"fim"), pos=Numero(d,"pos");
                        if(Vista.Texto(d,"trilha")=="imagem") Mudar(p=>Edicao.ApararImagem(p,i,ini,fim,pos)); else Mudar(p=>Edicao.ApararSom(p,i,ini,fim,pos));
                        break; }
                    case "editor_fatiar": {
                        bool imagem=Vista.Logico(d,"imagem")==true, som=Vista.Logico(d,"som")==true;
                        if(!imagem && !som) throw new InvalidOperationException("Escolha fatiar a imagem, o som ou os dois.");
                        Mudar(p=>Edicao.Fatiar(p,Numero(d,"t"),imagem,som));
                        break; }
                    case "editor_fechar_espaco": Mudar(p=>Edicao.FecharEspaco(p,Vista.Inteiro(d,"trilha") ?? 0,Numero(d,"t"),Vista.Logico(d,"som")==true)); break;
                    case "editor_mover_imagem": Mudar(p=>Edicao.MoverImagem(p,Vista.Inteiro(d,"i") ?? -1,Numero(d,"pos"),Vista.Inteiro(d,"trilha") ?? 0,Numero(d,"ima"))); break;
                    case "editor_apagar_imagem": Mudar(p=>Edicao.ApagarImagem(p,Vista.Inteiro(d,"i") ?? -1)); break;
                    case "editor_mover_som": Mudar(p=>Edicao.MoverSom(p,Vista.Inteiro(d,"i") ?? -1,Numero(d,"pos"),Vista.Inteiro(d,"trilha") ?? -1)); break;
                    case "editor_importar": await Importar(Numero(d,"t")); break;
                    case "editor_misturar": Mudar(p=>Edicao.Misturar(p,Vista.Inteiro(d,"i") ?? -1,Numero(d,"opacidade"))); break;
                    case "editor_gerar": await GerarNoEspaco(Vista.Inteiro(d,"trilha") ?? 0,Numero(d,"a"),Vista.Texto(d,"texto"),Vista.Texto(d,"modo"),Vista.Inteiro(d,"duracao") ?? 0,Vista.Texto(d,"destino"),Vista.Texto(d,"lugar")); break;
                    case "editor_imagem_espaco": await ImagemNoEspaco(Vista.Inteiro(d,"trilha") ?? 0,Numero(d,"a")); break;
                    case "editor_imagem_tirar": { int k=Vista.Inteiro(d,"trilha") ?? 0; double a=Numero(d,"a"); Mudar(p=>p.imagens.RemoveAll(x=>x.trilha==k && Math.Abs(x.a-a)<0.05)); break; }
                    case "editor_esquecer": { int id=Vista.Inteiro(d,"id") ?? 0; Mudar(p=>p.pendentes.RemoveAll(x=>x.id==id)); break; }
                    case "editor_capturar": await Capturar(Numero(d,"t"),Numero(d,"x"),Numero(d,"y"),Numero(d,"w"),Numero(d,"h")); break;
                    case "editor_captura_tirar": { int i=Vista.Inteiro(d,"i") ?? -1; Mudar(p=> { if(i>=0 && i<p.capturas.Count) p.capturas.RemoveAt(i); }); break; }
                    case "editor_casal": await JuntarCasal(Vista.Inteiro(d,"trilha") ?? 0,Numero(d,"a"),Vista.Texto(d,"texto"),Vista.Texto(d,"destino"),Vista.Texto(d,"lugar")); break;
                    case "editor_som": Mudar(p=>Edicao.AjustarSom(p,Vista.Inteiro(d,"i") ?? -1,d.ContainsKey("volume") ? (double?)Numero(d,"volume") : null,Vista.Logico(d,"mudo"),Vista.Logico(d,"apagar")==true)); break;
                    case "editor_desfazer":
                        if(atual==null || desfazer.Count==0 || ocupado) break;
                        atual=json.Deserialize<ProjetoEdicao>(desfazer[desfazer.Count-1]); desfazer.RemoveAt(desfazer.Count-1);
                        Projetos.Salvar(atual); Postar(); break;
                    case "editor_base": await MandarParaBase(); break;
                    case "editor_exportar": await Exportar(); break;
                    case "editor_finalizar": await Finalizar(Vista.Logico(d,"descartar")==true); break;
                    case "editor_rascunhos": await PostarRascunhos(); break;
                    case "editor_abrir_projeto": {
                        if(ocupado) throw new InvalidOperationException("Espere a renderização terminar.");
                        string id=Vista.Texto(d,"id");
                        atual=await Task.Run(()=>Projetos.Ler(id)); desfazer.Clear(); Postar();
                        break;
                    }
                    case "editor_apagar": await Apagar(Vista.Texto(d,"id")); break;
                }
            } catch(Exception e) { ocupado=false; tela.Postar(new {tipo="editor_resposta",ok=false,texto=e.Message}); }
        }
        static double Numero(Dictionary<string,object> d,string chave) {
            object v; if(!d.TryGetValue(chave,out v) || v==null || v is string || v is bool) return Double.NaN;
            try { return Convert.ToDouble(v,CultureInfo.InvariantCulture); } catch { return Double.NaN; }
        }
        async Task Abrir(string origem) {
            if(ocupado) throw new InvalidOperationException("Espere a renderização terminar.");
            if(!Regex.IsMatch(origem ?? "",@"^(render:\d{1,9}|importado:[a-z0-9][a-z0-9.-]{0,100})$")) throw new InvalidOperationException("Não sei que vídeo abrir.");
            // um vídeo que saiu de um projeto (a base que ele mandou, a continuação que ele encaixou) abre o projeto
            int doServidor=origem.StartsWith("render:") ? Int32.Parse(origem.Substring(7)) : 0;
            var existente=doServidor>0 ? await Task.Run(()=>Projetos.DoServidor(doServidor)) : null;
            bool peloDono=existente!=null;
            if(existente==null) existente=await Task.Run(()=>Projetos.DaOrigem(origem));
            if(existente==null) {
                string video=arquivoDaOrigem(origem);
                if(video==null || !File.Exists(video)) throw new InvalidOperationException("Esse vídeo ainda não foi baixado para este computador.");
                if(!video.EndsWith(".mp4",StringComparison.OrdinalIgnoreCase)) throw new InvalidOperationException("Por enquanto o editor abre vídeos .mp4.");
                tela.Postar(new {tipo="editor_progresso",oque="Abrindo o vídeo no editor…",pct=-1.0});
                var p=new ProjetoEdicao { id=ProjetosEdicao.NovoId(DateTime.Now), origem=origem, criado=DateTime.Now.ToString("s"), versao=2,
                    nome=Path.GetFileNameWithoutExtension(video) };
                string fonte=await Task.Run(()=>Projetos.Adicionar(p,video));
                var lido=await Ffmpeg.Ler(Path.Combine(Projetos.Pasta(p.id),fonte),p);
                p.fontes[fonte]=lido;
                p.imagem.Add(new ClipeImagem { arquivo=fonte, ini=0, fim=lido.duracao, pos=0, trilha=0 });
                if(lido.som) p.som.Add(new ClipeSom { arquivo=fonte, ini=0, fim=lido.duracao, pos=0 });
                Projetos.Salvar(p);
                existente=p;
            }
            atual=existente; desfazer.Clear(); Postar();
            if(peloDono) {
                double sobra=atual.som.Where(s=>!s.gerado && !s.mudo).Select(s=>s.pos+(s.fim-s.ini)).DefaultIfEmpty(0).Max()-Edicao.DuracaoImagem(atual);
                tela.Postar(new {tipo="editor_resposta",ok=true,texto="O vídeo #"+doServidor+" saiu do projeto “"+atual.nome+"”: abri o projeto, com tudo o que já foi editado"
                    +(sobra>0.2 ? " e os "+sobra.ToString("0.#")+" s de som que ainda esperam imagem. A próxima continuação entra nesse espaço." : ".")});
            }
        }
        /// <summary>Traz outro vídeo do computador para dentro do projeto: ele entra no fim da linha de baixo, com o som dele
        /// num clipe separado. Dali é só arrastar para onde quiser (inclusive para a linha de cima).</summary>
        async Task Importar(double t) {
            if(atual==null) throw new InvalidOperationException("Abra um vídeo no editor antes.");
            if(ocupado) throw new InvalidOperationException("Espere a renderização terminar.");
            string escolhido;
            using(var dialogo=new OpenFileDialog { Title="Trazer um vídeo ou uma música para este projeto",Filter="Vídeo ou áudio|*.mp4;*.mp3;*.wav;*.m4a;*.aac;*.ogg;*.flac|Vídeo MP4|*.mp4|Áudio|*.mp3;*.wav;*.m4a;*.aac;*.ogg;*.flac",CheckFileExists=true,
                InitialDirectory=Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.MyPictures),"Solo Camarim") }) {
                if(dialogo.ShowDialog(dono)!=DialogResult.OK) { Postar(); return; }
                escolhido=dialogo.FileName;
            }
            long tamanho=new FileInfo(escolhido).Length;
            if(tamanho<12) throw new InvalidOperationException("Esse arquivo está vazio.");
            if(tamanho>500L*1024*1024) throw new InvalidOperationException("O arquivo passa de 500 MB.");
            if(atual.fontes.Count>=60) throw new InvalidOperationException("Este projeto já tem arquivos demais.");
            if(Double.IsNaN(t) || t<0) t=0;
            ocupado=true;
            try {
                tela.Postar(new {tipo="editor_progresso",oque="Trazendo o arquivo para o projeto…",pct=-1.0});
                string antes=json.Serialize(atual);
                var copia=json.Deserialize<ProjetoEdicao>(antes);
                string pasta=Projetos.Pasta(copia.id);
                bool video=escolhido.EndsWith(".mp4",StringComparison.OrdinalIgnoreCase) && Midias.Confere(escolhido,"mp4");
                string fonte=null; FonteEdicao lido=null;
                if(video) {
                    fonte=await Task.Run(()=>Projetos.Adicionar(copia,escolhido));
                    try { lido=await Ffmpeg.Ler(Path.Combine(pasta,fonte)); }
                    catch { try { File.Delete(Path.Combine(pasta,fonte)); } catch { } video=false; }      // um .mp4 só com som entra como áudio
                }
                if(!video) {
                    fonte=Projetos.ProximaFonte(copia);
                    lido=await Ffmpeg.TrazerSom(escolhido,Path.Combine(pasta,fonte));
                }
                copia.fontes[fonte]=lido;
                string onde;
                if(video) {
                    // no ponto da agulha: na linha de baixo se ali estiver livre; senão na de cima; senão no fim da de baixo
                    int trilha=Edicao.Cabe(copia,0,t,lido.duracao) ? 0 : Edicao.Cabe(copia,1,t,lido.duracao) ? 1 : 0;
                    double pos=Edicao.Cabe(copia,trilha,t,lido.duracao) ? t : Edicao.FimDaLinha(copia,0);
                    copia.imagem.Add(new ClipeImagem { arquivo=fonte, ini=0, fim=lido.duracao, pos=pos, trilha=trilha });
                    if(lido.som) copia.som.Add(new ClipeSom { arquivo=fonte, ini=0, fim=lido.duracao, pos=pos, trilha=Edicao.LinhaDeSomLivre(copia,pos,lido.duracao) });
                    Edicao.Atualizar(copia); copia.imagem=copia.imagem.OrderBy(c=>c.pos).ThenBy(c=>c.trilha).ToList();
                    onde="O vídeo entrou no Vídeo "+(trilha+1)+", em "+pos.ToString("0.#")+" s ("+lido.duracao.ToString("0.#")+" s"+(lido.som ? ", com o som dele num clipe separado" : ", sem som")+")."
                        +(trilha==1 ? " Ele cobre o Vídeo 1; clique nele para escolher a mistura." : "")+" Arraste para onde quiser.";
                } else {
                    int linha=Edicao.LinhaDeSomLivre(copia,t,lido.duracao);
                    copia.som.Add(new ClipeSom { arquivo=fonte, ini=0, fim=lido.duracao, pos=t, trilha=linha });
                    onde="O áudio entrou no Som "+(linha+1)+", em "+t.ToString("0.#")+" s ("+lido.duracao.ToString("0.#")+" s). Arraste para onde quiser; clique nele para o volume.";
                }
                Projetos.Salvar(copia);
                desfazer.Add(antes); if(desfazer.Count>40) desfazer.RemoveAt(0);
                atual=copia; Postar();
                tela.Postar(new {tipo="editor_resposta",ok=true,texto=onde});
            } finally { ocupado=false; }
        }
        /// <summary>Gerar num espaço vazio da linha (ou no fim dela). As outras linhas não contam, e o vídeo base do Estúdio não é
        /// usado nem trocado. Modos: ligar (do último quadro do trecho de antes ao primeiro do de depois), continuar (parte do
        /// último quadro do trecho de antes e a IA decide), estender (parte dele e faz o que o texto diz) e animar (anima a
        /// imagem carregada no espaço). O espaço fica marcado, e o trecho entra nele sozinho quando ficar pronto.</summary>
        async Task GerarNoEspaco(int trilha,double a,string texto,string modo,int duracaoPedida,string destino=null,string lugar=null) {
            if(destino!="local" && destino!="nuvem") destino=null;       // vazio: o padrão da conta (a tela só manda quando difere dele)
            if(lugar!="local" && lugar!="nuvem") lugar=destino;          // onde o trecho roda de fato, para a marca de nuvem
            if(atual==null) throw new InvalidOperationException("Abra um vídeo no editor antes.");
            if(ocupado) throw new InvalidOperationException("Espere a renderização terminar.");
            if(enviarTrecho==null) throw new InvalidOperationException("A geração não está disponível aqui.");
            if(Array.IndexOf(new[] { "ligar","continuar","estender","animar","corte" },modo)<0) modo="ligar";
            if(Double.IsNaN(a)) throw new InvalidOperationException("Escolha antes o espaço vazio.");
            trilha=Math.Max(0,Math.Min(Edicao.TrilhasImagem-1,trilha));
            var e=Edicao.Espacos(atual,trilha).FirstOrDefault(x=>Math.Abs(x[0]-a)<0.05);
            double fimDaLinha=Edicao.FimDaLinha(atual,trilha);
            bool noFim=e==null && fimDaLinha>0 && Math.Abs(a-fimDaLinha)<0.05;       // depois do último trecho da linha
            if(e==null && !noFim) throw new InvalidOperationException("Esse espaço vazio não existe mais.");
            double inicio=noFim ? fimDaLinha : e[0];
            var pontas=noFim ? new[] { atual.imagem.Where(c=>c.trilha==trilha).OrderByDescending(c=>c.pos+(c.fim-c.ini)).FirstOrDefault(),null } : Edicao.Pontas(atual,trilha,e);
            var imagem=atual.imagens.FirstOrDefault(x=>x.trilha==trilha && Math.Abs(x.a-inicio)<0.05);
            texto=(texto ?? "").Trim();
            if(texto.Length>1500) throw new InvalidOperationException("O texto passa de 1500 caracteres.");
            if(modo=="ligar" && (pontas[0]==null || pontas[1]==null)) throw new InvalidOperationException("Para ligar, o espaço precisa ter um trecho antes e outro depois, na mesma linha.");
            if((modo=="continuar" || modo=="estender" || modo=="corte") && pontas[0]==null) throw new InvalidOperationException("Para "+(modo=="corte" ? "o corte de câmera" : modo)+", precisa haver um trecho antes do espaço, na mesma linha.");
            if(modo=="animar" && imagem==null) throw new InvalidOperationException("Carregue antes uma imagem neste espaço.");
            if((modo=="estender" || modo=="animar") && texto.Length==0) throw new InvalidOperationException("Escreva o que acontece nesse trecho.");
            int segundos;
            if(noFim) segundos=Math.Max(RegrasEstudio.DuracaoMin,Math.Min(RegrasEstudio.DuracaoMax,duracaoPedida>0 ? duracaoPedida : RegrasEstudio.DuracaoPadrao));
            else {
                double tamanho=e[1]-e[0];
                if(tamanho<RegrasEstudio.DuracaoMin-0.05 || tamanho>RegrasEstudio.DuracaoMax+0.5)
                    throw new InvalidOperationException("O gerador faz trechos de "+RegrasEstudio.DuracaoMin+" a "+RegrasEstudio.DuracaoMax+" s, e este espaço tem "+tamanho.ToString("0.#")+" s. Arraste um dos trechos para ajustar o espaço.");
                segundos=Math.Max(RegrasEstudio.DuracaoMin,Math.Min(RegrasEstudio.DuracaoMax,(int)Math.Round(tamanho)));
            }
            if(atual.pendentes.Any(x=>x.trilha==trilha && Math.Abs(x.a-inicio)<0.05)) throw new InvalidOperationException("Já há um trecho sendo gerado para este espaço.");
            ocupado=true;
            try {
                tela.Postar(new {tipo="editor_progresso",oque=modo=="animar" ? "Preparando a imagem…" : "Tirando os quadros das pontas do espaço…",pct=-1.0});
                string pasta=Projetos.Pasta(atual.id); double quadro=1/Math.Max(1,atual.fps);
                byte[] primeiro=modo=="animar" ? await Task.Run(()=>File.ReadAllBytes(Path.Combine(pasta,imagem.arquivo)))
                    : await Ffmpeg.QuadroEm(Path.Combine(pasta,pontas[0].arquivo),Math.Max(pontas[0].ini,pontas[0].fim-quadro));
                byte[] ultimo=modo=="ligar" ? await Ffmpeg.QuadroEm(Path.Combine(pasta,pontas[1].arquivo),pontas[1].ini) : null;
                if(primeiro==null || (modo=="ligar" && ultimo==null)) throw new InvalidOperationException("Não consegui tirar os quadros das pontas do espaço.");
                tela.Postar(new {tipo="editor_progresso",oque="Pedindo o trecho ao ComfyUI…",pct=-1.0});
                int id=await enviarTrecho(primeiro,ultimo,texto,segundos,modo,destino);
                if(id<=0) throw new InvalidOperationException("O servidor não aceitou o pedido do trecho.");
                atual.pendentes.Add(new TrechoPendente { id=id, trilha=trilha, a=inicio, b=noFim ? inicio+segundos : e[1], texto=texto, modo=modo, destino=lugar });
                Projetos.Salvar(atual); Postar();
                string oque=modo=="ligar" ? "ele vai do último quadro do trecho de antes ao primeiro do de depois"
                    : modo=="animar" ? "ele anima a imagem carregada"
                    : modo=="corte" ? "primeiro sai a câmera nova (a mesma cena de outro ângulo), depois o trecho a partir dela;" : "ele parte do último quadro do trecho de antes";
                tela.Postar(new {tipo="editor_resposta",ok=true,texto="Trecho #"+id+" na fila ("+segundos+" s"+(lugar=="nuvem" ? ", na nuvem" : "")+"): "+oque+" e entra sozinho "+(noFim ? "no fim da linha" : "neste espaço")+" quando ficar pronto."});
            } finally { ocupado=false; }
        }
        /// <summary>Carrega uma imagem do computador num espaço vazio: ela fica guardada no projeto para ser animada ali.</summary>
        async Task ImagemNoEspaco(int trilha,double a) {
            if(atual==null) throw new InvalidOperationException("Abra um vídeo no editor antes.");
            if(ocupado) throw new InvalidOperationException("Espere a renderização terminar.");
            if(Double.IsNaN(a)) throw new InvalidOperationException("Escolha antes o espaço vazio.");
            string escolhida;
            using(var dialogo=new OpenFileDialog { Title="Imagem para animar neste espaço",Filter="Imagem|*.jpg;*.jpeg;*.png;*.webp",CheckFileExists=true,
                InitialDirectory=Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.MyPictures),"Solo Camarim") }) {
                if(dialogo.ShowDialog(dono)!=DialogResult.OK) { Postar(); return; }
                escolhida=dialogo.FileName;
            }
            if(new FileInfo(escolhida).Length>RegrasEstudio.FotoMax) throw new InvalidOperationException("A imagem passa de 20 MB.");
            byte[] jpg=await Ffmpeg.QuadroEm(escolhida,0);
            if(jpg==null) throw new InvalidOperationException("Não consegui ler essa imagem.");
            Mudar(p=> {
                string nome=Projetos.AdicionarImagem(p,jpg);
                p.imagens.RemoveAll(x=>x.trilha==trilha && Math.Abs(x.a-a)<0.05);
                p.imagens.Add(new ImagemDeEspaco { trilha=trilha, a=a, arquivo=nome });
            });
        }
        /// <summary>Guarda o quadro que está na agulha (o da linha de cima, se ela cobre a de baixo ali). Com dois quadros
        /// guardados, uma pessoa em cada, a caixinha do espaço vazio oferece o "Juntar casal". Com [x, y, w, h] (a tesoura da
        /// tela: frações de 0 a 1 do quadro), guarda só esse pedaço, tirado do arquivo do vídeo na resolução original.</summary>
        async Task Capturar(double t,double rx=Double.NaN,double ry=Double.NaN,double rw=Double.NaN,double rh=Double.NaN) {
            bool recorte=!Double.IsNaN(rx) || !Double.IsNaN(ry) || !Double.IsNaN(rw) || !Double.IsNaN(rh);
            string filtro=recorte ? Ffmpeg.FiltroDeRecorte(rx,ry,rw,rh) : null;
            if(recorte && filtro==null) throw new InvalidOperationException("Arraste um retângulo maior em volta do personagem.");
            if(atual==null) throw new InvalidOperationException("Abra um vídeo no editor antes.");
            if(ocupado) throw new InvalidOperationException("Espere a renderização terminar.");
            if(Double.IsNaN(t)) throw new InvalidOperationException("Leve a agulha até o quadro que quer capturar.");
            if(atual.capturas.Count>=MaxCapturas) throw new InvalidOperationException("Já há dois quadros capturados. Tire um deles (×) para capturar outro.");
            var c=atual.imagem.Where(x=>t>=x.pos-0.001 && t<x.pos+(x.fim-x.ini)).OrderByDescending(x=>x.trilha).FirstOrDefault()
                ?? atual.imagem.Where(x=>Math.Abs(x.pos+(x.fim-x.ini)-t)<0.05).OrderByDescending(x=>x.trilha).FirstOrDefault();   // a agulha parada no fim exato do trecho
            if(c==null) throw new InvalidOperationException("Não há imagem nesse ponto: leve a agulha para dentro de um trecho de vídeo.");
            ocupado=true;
            byte[] jpg;
            try {
                double quadro=1/Math.Max(1,atual.fps);
                jpg=await Ffmpeg.QuadroEm(Path.Combine(Projetos.Pasta(atual.id),c.arquivo),Math.Max(c.ini,Math.Min(c.fim-quadro,c.ini+(t-c.pos))),filtro);
            } finally { ocupado=false; }
            if(jpg==null) throw new InvalidOperationException(recorte ? "Não consegui recortar esse pedaço do vídeo." : "Não consegui tirar esse quadro do vídeo.");
            Mudar(p=>p.capturas.Add(Projetos.AdicionarImagem(p,jpg)));
            tela.Postar(new {tipo="editor_resposta",ok=true,texto=atual.capturas.Count<MaxCapturas
                ? (recorte ? "Personagem recortado" : "Quadro capturado")+" (pessoa "+atual.capturas.Count+"). Agora a outra pessoa: capture o quadro ou recorte com a tesoura."
                : "Dois quadros capturados. Escolha um espaço vazio (ou o fim da linha), escreva a ideia e clique em Juntar casal."});
        }
        /// <summary>Juntar casal: os dois quadros capturados vão ao servidor, a IA monta o prompt pela ideia e o workflow
        /// "casal" gera uma foto com as duas pessoas. O espaço fica marcado, e a foto entra nele sozinha quando ficar pronta
        /// (como a imagem do "+ imagem"), para ser animada com o Animar.</summary>
        async Task JuntarCasal(int trilha,double a,string texto,string destino=null,string lugar=null) {
            if(destino!="local" && destino!="nuvem") destino=null;
            if(lugar!="local" && lugar!="nuvem") lugar=destino;
            if(atual==null) throw new InvalidOperationException("Abra um vídeo no editor antes.");
            if(ocupado) throw new InvalidOperationException("Espere a renderização terminar.");
            if(enviarCasal==null) throw new InvalidOperationException("A geração não está disponível aqui.");
            if(atual.capturas.Count<MaxCapturas) throw new InvalidOperationException("Capture antes dois quadros: um de cada pessoa.");
            if(Double.IsNaN(a)) throw new InvalidOperationException("Escolha antes o espaço vazio onde a foto do casal vai entrar.");
            trilha=Math.Max(0,Math.Min(Edicao.TrilhasImagem-1,trilha));
            var e=Edicao.Espacos(atual,trilha).FirstOrDefault(x=>Math.Abs(x[0]-a)<0.05);
            double fimDaLinha=Edicao.FimDaLinha(atual,trilha);
            bool noFim=e==null && fimDaLinha>0 && Math.Abs(a-fimDaLinha)<0.05;
            if(e==null && !noFim) throw new InvalidOperationException("Esse espaço vazio não existe mais.");
            double inicio=noFim ? fimDaLinha : e[0];
            texto=(texto ?? "").Trim();
            if(texto.Length>1500) throw new InvalidOperationException("O texto passa de 1500 caracteres.");
            if(atual.pendentes.Any(x=>x.trilha==trilha && Math.Abs(x.a-inicio)<0.05)) throw new InvalidOperationException("Já há um pedido na fila para este espaço.");
            ocupado=true;
            try {
                tela.Postar(new {tipo="editor_progresso",oque="Enviando os dois quadros e pedindo a foto do casal…",pct=-1.0});
                string pasta=Projetos.Pasta(atual.id);
                byte[] um=await Task.Run(()=>File.ReadAllBytes(Path.Combine(pasta,atual.capturas[0])));
                byte[] dois=await Task.Run(()=>File.ReadAllBytes(Path.Combine(pasta,atual.capturas[1])));
                int id=await enviarCasal(um,dois,texto,destino);
                if(id<=0) throw new InvalidOperationException("O servidor não aceitou o pedido do casal.");
                atual.pendentes.Add(new TrechoPendente { id=id, trilha=trilha, a=inicio, b=noFim ? inicio+RegrasEstudio.DuracaoPadrao : e[1], texto=texto, modo="casal", destino=lugar });
                Projetos.Salvar(atual); Postar();
                tela.Postar(new {tipo="editor_resposta",ok=true,texto="Casal #"+id+" na fila"+(lugar=="nuvem" ? " (na nuvem)" : "")+": a foto dos dois entra neste espaço quando ficar pronta. Depois é só escrever o que acontece e clicar em Animar."});
            } finally { ocupado=false; }
        }
        /// <summary>A foto do casal pedida para um espaço ficou pronta e já está neste computador: vira a imagem daquele espaço
        /// (a mesma do "+ imagem"), pronta para o Animar. Devolve false se o editor está ocupado agora.</summary>
        public async Task<bool> AoImagemPronta(int id,string arquivoLocal) {
            if(arquivoLocal==null || !File.Exists(arquivoLocal)) return true;
            if(ocupado) return false;
            ProjetoEdicao alvo=atual!=null && atual.pendentes.Any(x=>x.id==id && x.modo=="casal") ? atual
                : (await Task.Run(()=>Projetos.Todos())).FirstOrDefault(p=>p.pendentes.Any(x=>x.id==id && x.modo=="casal"));
            if(alvo==null) return true;
            if(ocupado) return false;
            ocupado=true;
            try {
                var pedido=alvo.pendentes.First(x=>x.id==id);
                byte[] jpg=await Ffmpeg.QuadroEm(arquivoLocal,0);
                if(jpg==null) return true;
                string nome=Projetos.AdicionarImagem(alvo,jpg);
                alvo.imagens.RemoveAll(x=>x.trilha==pedido.trilha && Math.Abs(x.a-pedido.a)<0.05);
                alvo.imagens.Add(new ImagemDeEspaco { trilha=pedido.trilha, a=pedido.a, arquivo=nome });
                alvo.pendentes.RemoveAll(x=>x.id==id);
                Projetos.Salvar(alvo);
                if(atual!=null && atual.id==alvo.id) { atual=alvo; Postar(); }
                tela.Postar(new {tipo="toast",texto="Editor: a foto do casal #"+id+" entrou no espaço do projeto “"+alvo.nome+"”. Escreva o que acontece e clique em Animar.",erro=false});
                return true;
            } catch { return true; } finally { ocupado=false; }
        }
        /// <summary>Um trecho pedido para um espaço vazio ficou pronto e já está neste computador: entra no projeto que o pediu.
        /// `de` é o pedido que o editor acompanhava quando o trecho nasceu em duas etapas (o corte de câmera: a 1ª etapa é a
        /// câmera nova). Devolve false se o editor está ocupado agora (para tentar de novo depois).</summary>
        public async Task<bool> AoTrechoPronto(int id,string arquivoLocal,int de=0) {
            if(arquivoLocal==null || !File.Exists(arquivoLocal)) return true;
            if(ocupado) return false;
            if(de>0) {              // o projeto guardou o id da 1ª etapa: passa a valer o do trecho
                ProjetoEdicao dono2=atual!=null && atual.pendentes.Any(x=>x.id==de) ? atual
                    : (await Task.Run(()=>Projetos.Todos())).FirstOrDefault(p=>p.pendentes.Any(x=>x.id==de));
                if(dono2!=null) { foreach(var espera in dono2.pendentes.Where(x=>x.id==de).ToList()) espera.id=id; Projetos.Salvar(dono2); if(atual!=null && atual.id==dono2.id) atual=dono2; }
            }
            ProjetoEdicao alvo=atual!=null && atual.pendentes.Any(x=>x.id==id) ? atual
                : (await Task.Run(()=>Projetos.Todos())).FirstOrDefault(p=>p.pendentes.Any(x=>x.id==id));
            if(alvo==null) return true;
            if(ocupado) return false;
            ocupado=true;
            try {
                var pedido=alvo.pendentes.First(x=>x.id==id);
                var lido=await Ffmpeg.Ler(arquivoLocal);
                string fonte=await Task.Run(()=>Projetos.Adicionar(alvo,arquivoLocal));
                alvo.fontes[fonte]=lido;
                // o primeiro quadro do trecho repete o último do trecho de antes, e o último repete o primeiro do de depois: ficam de fora
                // (só quando existem: animar não repete nada, e continuar e estender só repetem o primeiro)
                string modo=pedido.modo ?? "ligar";
                // (o corte de câmera também não repete: o trecho começa no ângulo novo)
                double quadro=1/Math.Max(1,alvo.fps), ini=(modo=="animar" || modo=="corte") ? 0 : Math.Min(quadro,lido.duracao/4), fim=modo=="ligar" ? Math.Max(ini+0.1,lido.duracao-quadro) : lido.duracao;
                if(modo=="animar") alvo.imagens.RemoveAll(x=>x.trilha==pedido.trilha && Math.Abs(x.a-pedido.a)<0.05);
                bool musica=Edicao.EncaixarNoEspaco(alvo,pedido.trilha,pedido.a,fonte,ini,fim,lido.som);
                var encaixado=alvo.imagem.FirstOrDefault(c=>c.arquivo==fonte);
                if(encaixado!=null) encaixado.nuvem=pedido.destino=="nuvem";
                alvo.pendentes.RemoveAll(x=>x.id==id);
                Edicao.Ligar(alvo,id);
                Projetos.Salvar(alvo);
                if(atual!=null && atual.id==alvo.id) { atual=alvo; desfazer.Clear(); Postar(); }
                tela.Postar(new {tipo="toast",texto="Editor: o trecho #"+id+" ("+(fim-ini).ToString("0.#")+" s) entrou no espaço vazio do projeto “"+alvo.nome+"”."
                    +(musica ? " O som do projeto continua nele." : ""),erro=false});
                return true;
            } catch { return true; } finally { ocupado=false; }
        }
        /// <summary>Renderiza o projeto (a imagem editada com o som do projeto, até onde a imagem vai) e manda como vídeo base.</summary>
        async Task<int> RenderizarEEnviar(ProjetoEdicao p,bool comAndamento) {
            string saida=Path.Combine(Projetos.Pasta(p.id),"base.mp4");
            try {
                if(comAndamento) tela.Postar(new {tipo="editor_progresso",oque="Renderizando a imagem e o som para a base…",pct=0.0});
                await Ffmpeg.Renderizar(p,Projetos.Pasta(p.id),saida,true,48L*1024*1024,comAndamento ? Andamento("Renderizando a imagem e o som para a base…") : null);
                if(new FileInfo(saida).Length>RegrasEstudio.VideoMax) throw new InvalidOperationException("O vídeo editado passa de 50 MB. Corte mais um pouco antes de mandar para a base.");
                var medida=await Ffmpeg.Ler(saida);
                if(comAndamento) tela.Postar(new {tipo="editor_progresso",oque="Enviando como vídeo base…",pct=-1.0});
                int id=await enviarBase(saida,p.base_servidor);
                if(id<=0) throw new InvalidOperationException("O servidor não aceitou o vídeo base.");
                p.base_servidor=id; p.ultimo_incorporado=id; p.incorporado_s=medida.duracao;
                Edicao.Ligar(p,id);
                Projetos.Salvar(p);
                return id;
            } finally { try { if(File.Exists(saida)) File.Delete(saida); } catch { } }
        }
        async Task MandarParaBase() {
            if(atual==null || ocupado) return;
            ocupado=true;
            try {
                bool comSom=atual.som.Any(s=>!s.mudo && s.volume>0.001);
                int id=await RenderizarEEnviar(atual,true);
                tela.Postar(new {tipo="editor_resposta",ok=true,texto="O vídeo editado é o vídeo base #"+id+(comSom ? ", com o som do projeto até onde a imagem vai. O resto do som ficou guardado: quando a continuação ficar pronta, o trecho novo entra aqui e recebe a continuação dele." : ". Quando a continuação ficar pronta, o trecho novo entra aqui sozinho.")});
                Postar();
            } finally { ocupado=false; }
        }
        async Task Exportar() {
            if(atual==null || ocupado) return;
            ocupado=true;
            try {
                string destino=reservarExportacao("editado-"+Regex.Replace(atual.nome ?? "video","[^A-Za-z0-9]+","-").Trim('-')+".mp4");
                tela.Postar(new {tipo="editor_progresso",oque="Exportando imagem e som…",pct=0.0});
                await Ffmpeg.Renderizar(atual,Projetos.Pasta(atual.id),destino,true,null,Andamento("Exportando imagem e som…"));
                tela.Postar(new {tipo="editor_resposta",ok=true,texto="Exportado: "+Path.GetFileName(destino)+". Já está na Galeria (Importados)."+(Edicao.ImagemIntacta(atual) ? " A imagem foi copiada sem recodificar." : "")});
                if(aposExportar!=null) aposExportar();
            } finally { ocupado=false; }
        }
        /// <summary>Finalizar: renderiza o vídeo inteiro (imagem e som do projeto) e entrega — Galeria e chat. Até aqui, os trechos
        /// gerados eram rascunhos. Com som sobrando depois do fim da imagem, pergunta antes: esse pedaço fica fora do vídeo.</summary>
        async Task Finalizar(bool descartar) {
            if(atual==null || ocupado) return;
            double sobra=Edicao.SobraDeSom(atual);
            if(sobra>0.2 && !descartar) { tela.Postar(new {tipo="editor_confirmar_final",sobra=sobra}); return; }
            ocupado=true;
            string saida=Path.Combine(Projetos.Pasta(atual.id),"final.mp4");
            try {
                tela.Postar(new {tipo="editor_progresso",oque="Renderizando o vídeo final…",pct=0.0});
                await Ffmpeg.Renderizar(atual,Projetos.Pasta(atual.id),saida,true,48L*1024*1024,Andamento("Renderizando o vídeo final…"));
                if(new FileInfo(saida).Length>RegrasEstudio.VideoMax) throw new InvalidOperationException("O vídeo final passa de 50 MB. Encurte o projeto antes de finalizar.");
                tela.Postar(new {tipo="editor_progresso",oque="Enviando o vídeo final…",pct=-1.0});
                int id=await enviarFinal(saida,atual.base_servidor,atual.nome);
                if(id<=0) throw new InvalidOperationException("O servidor não aceitou o vídeo final.");
                atual.finalizado=id; atual.finalizado_em=DateTime.Now.ToString("s"); Edicao.Ligar(atual,id);
                Projetos.Salvar(atual);
                tela.Postar(new {tipo="editor_resposta",ok=true,texto="Projeto finalizado: o vídeo #"+id+" foi para a Galeria e para o chat."
                    +(sobra>0.2 ? " Os "+sobra.ToString("0.#")+" s de som sem imagem ficaram fora do vídeo (seguem guardados no projeto)." : "")
                    +" O projeto continua nos rascunhos e pode ser editado e finalizado de novo."});
                Postar();
            } finally { ocupado=false; try { if(File.Exists(saida)) File.Delete(saida); } catch { } }
        }
        /// <summary>A área de rascunhos: os projetos com trabalho feito, do mais recente ao mais antigo.</summary>
        async Task PostarRascunhos() {
            string aberto=atual!=null ? atual.id : null;
            var itens=await Task.Run(()=>Projetos.Todos().Where(Edicao.TemTrabalho).OrderByDescending(p=>p.alterado).Take(80).Select(p=>{
                double capaT; string capa=Projetos.Capa(p,out capaT);
                return (object)new {
                id=p.id,nome=p.nome,imagem_s=Edicao.DuracaoImagem(p),sobra_s=Edicao.SobraDeSom(p),trechos=p.imagem.Count,alterado=p.alterado,
                @base=p.base_servidor,finalizado=p.finalizado,aberto=p.id==aberto,capa=capa,capa_t=capaT }; }).ToList());
            tela.Postar(new {tipo="editor_rascunhos",itens=itens});
        }
        async Task Apagar(string id) {
            if(ocupado) throw new InvalidOperationException("Espere a renderização terminar.");
            string pasta=Projetos.Pasta(id);
            if(atual!=null && atual.id==id) { atual=null; desfazer.Clear(); }
            for(int tentativa=0;Directory.Exists(pasta);tentativa++) {          // a prévia pode ainda estar soltando o arquivo
                bool preso=false;
                try { Directory.Delete(pasta,true); }
                catch(IOException) { preso=true; }
                catch(UnauthorizedAccessException) { preso=true; }
                if(!preso) break;
                if(tentativa>=6) throw new InvalidOperationException("Não consegui apagar o rascunho agora: um arquivo dele ainda está em uso. Tente de novo.");
                await Task.Delay(350);
            }
            await PostarRascunhos();
        }
        /// <summary>O vídeo base do Estúdio (a corrente dele) saiu de um projeto? Então o que for continuado dele é rascunho:
        /// entra no projeto e só é entregue quando o projeto for finalizado.</summary>
        public Task<bool> BaseDeProjeto(int[] corrente) {
            if(corrente==null || corrente.Length==0) return Task.FromResult(false);
            return Task.Run(()=>Projetos.Todos().Any(p=>p.base_servidor>0 && corrente.Contains(p.base_servidor)));
        }
        /// <summary>A linha do tempo do servidor mudou: se a continuação de um projeto ficou pronta, encaixa só o trecho novo.</summary>
        public async Task AoVideoPronto(int[] corrente,int id,string arquivoLocal,bool filaLivre) {
            if(ocupado || corrente==null || arquivoLocal==null || !File.Exists(arquivoLocal)) return;
            ProjetoEdicao alvo=null;
            foreach(var p in await Task.Run(()=>Projetos.Todos()))
                if(p.base_servidor>0 && corrente.Contains(p.base_servidor) && id>p.ultimo_incorporado && Array.IndexOf(corrente,id)>Array.IndexOf(corrente,p.base_servidor)) { alvo=p; break; }
            if(alvo==null) return;
            ocupado=true;
            try {
                var lido=await Ffmpeg.Ler(arquivoLocal);
                if(lido.duracao-alvo.incorporado_s<0.2) { alvo.ultimo_incorporado=id; Projetos.Salvar(alvo); return; }
                string fonte=await Task.Run(()=>Projetos.Adicionar(alvo,arquivoLocal));
                alvo.fontes[fonte]=lido;
                bool musica=Edicao.EncaixarTrecho(alvo,fonte,alvo.incorporado_s,lido.duracao,lido.som);
                double novo=lido.duracao-alvo.incorporado_s;
                alvo.incorporado_s=lido.duracao; alvo.ultimo_incorporado=id;
                Edicao.Ligar(alvo,id);
                Projetos.Salvar(alvo);
                string aviso="Editor: o trecho novo ("+novo.ToString("0.#")+" s) da continuação #"+id+" entrou no projeto “"+alvo.nome+"”.";
                bool erro=false;
                // O som do projeto continuou no trecho novo: o vídeo base do Estúdio passa a ser o projeto inteiro, com esse som,
                // para a próxima continuação partir dele. Com pedido na fila, a base não é trocada no meio do caminho.
                if(musica) {
                    if(!Ffmpeg.Disponivel || !filaLivre) aviso+=" O som do projeto continua nele; use “Mandar para a base” para o vídeo base levar esse som.";
                    else try {
                        int nova=await RenderizarEEnviar(alvo,false);
                        aviso+=" O som do projeto continua nele, e o vídeo base agora é o #"+nova+", com esse som.";
                    } catch(Exception e) { erro=true; aviso+=" Não consegui atualizar o vídeo base com o som do projeto ("+e.Message+"); use “Mandar para a base”."; }
                }
                if(atual!=null && atual.id==alvo.id) { atual=alvo; desfazer.Clear(); Postar(); }
                tela.Postar(new {tipo="toast",texto=aviso,erro=erro});
            } catch { } finally { ocupado=false; }
        }
    }
}
