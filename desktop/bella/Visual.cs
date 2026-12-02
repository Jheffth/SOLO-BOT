using System;
using System.Collections.Generic;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Runtime.InteropServices;
using System.Windows.Forms;

namespace Bella {
    // O acabamento do Windows: barra de título escura, cantos arredondados,
    // ícones desenhados (o espelho de camarim com lâmpadas, com a cor do estado) e o menu escuro
    // do ícone perto do relógio. Nada de arquivo de imagem no pacote.
    static class Visual {
        [DllImport("dwmapi.dll")] static extern int DwmSetWindowAttribute(IntPtr hwnd,int attr,ref int value,int size);

        public static readonly Color Fundo=Color.FromArgb(18,17,16);
        static readonly Color Dourado=Color.FromArgb(232,194,122), DouradoForte=Color.FromArgb(196,142,60), Rosa=Color.FromArgb(229,143,165);

        static int Cor(Color c) { return c.R | (c.G<<8) | (c.B<<16); }       // COLORREF = 0x00BBGGRR
        static void Atributo(IntPtr h,int attr,int valor) { try { DwmSetWindowAttribute(h,attr,ref valor,4); } catch { } }

        /// <summary>Barra de título escura (Windows 10 20H1+) com a cor do fundo do Camarim (Windows 11).</summary>
        public static void JanelaEscura(Form f) {
            var h=f.Handle;
            Atributo(h,20,1); Atributo(h,19,1);                 // DWMWA_USE_IMMERSIVE_DARK_MODE (novo e antigo)
            Atributo(h,35,Cor(Fundo));                           // DWMWA_CAPTION_COLOR
            Atributo(h,34,Cor(Color.FromArgb(58,50,40)));        // DWMWA_BORDER_COLOR
            Atributo(h,36,Cor(Color.FromArgb(244,237,228)));     // DWMWA_TEXT_COLOR
        }
        /// <summary>Escala da tela (1 = 100%, 1.5 = 150%). O app é "DPI aware": medidas em pixels reais.</summary>
        public static float Escala() {
            try { using(var g=Graphics.FromHwnd(IntPtr.Zero)) return Math.Max(1f,g.DpiX/96f); } catch { return 1f; }
        }
        public static Size Medida(int largura,int altura) { var k=Escala(); return new Size((int)(largura*k),(int)(altura*k)); }

        /// <summary>Cantos arredondados do Windows 11 (sem efeito no 10).</summary>
        public static void CantosRedondos(Form f) { Atributo(f.Handle,33,2); }

        // ── Ícones ───────────────────────────────────────────────────
        static readonly Dictionary<string,Icon> icones=new Dictionary<string,Icon>();
        public static Color CorDoModo(Capture.Mode? modo) {
            if(modo==null) return Color.Empty;
            switch(modo.Value) {
                case Capture.Mode.Listening: return Color.FromArgb(52,211,153);
                case Capture.Mode.Recording: return Color.FromArgb(229,143,165);
                case Capture.Mode.Processing: return Color.FromArgb(251,191,36);
                case Capture.Mode.Greeting:
                case Capture.Mode.Speaking: return Color.FromArgb(240,217,168);
                default: return Color.FromArgb(127,116,104);
            }
        }
        /// <summary>O espelho de camarim com lâmpadas; com modo, ganha o ponto colorido do estado (para o ícone perto do relógio).</summary>
        public static Icon Icone(Capture.Mode? modo,int lado=32) {
            string chave=(modo==null?"janela":modo.Value.ToString())+lado;
            Icon pronto;
            if(icones.TryGetValue(chave,out pronto)) return pronto;
            // O Icon guarda o HICON; fica em cache pelo tempo de vida do app (são poucos).
            using(var bmp=Desenho(modo,lado)) pronto=Icon.FromHandle(bmp.GetHicon());
            icones[chave]=pronto;
            return pronto;
        }
        static GraphicsPath Arredondado(RectangleF r,float raio) {
            var p=new GraphicsPath(); float d=raio*2;
            p.AddArc(r.X,r.Y,d,d,180,90); p.AddArc(r.Right-d,r.Y,d,d,270,90);
            p.AddArc(r.Right-d,r.Bottom-d,d,d,0,90); p.AddArc(r.X,r.Bottom-d,d,d,90,90); p.CloseFigure();
            return p;
        }
        /// <summary>O desenho do ícone: moldura dourada, vidro claro, três lâmpadas de cada lado e o pé do espelho.</summary>
        public static Bitmap Desenho(Capture.Mode? modo,int lado) {
            var bmp=new Bitmap(lado,lado);
            using(var g=Graphics.FromImage(bmp)) {
                g.SmoothingMode=SmoothingMode.AntiAlias; g.PixelOffsetMode=PixelOffsetMode.HighQuality; g.Clear(Color.Transparent);
                float u=lado/100f;
                using(var pe=new Pen(DouradoForte,7*u) { StartCap=LineCap.Round, EndCap=LineCap.Round }) {
                    g.DrawLine(pe,50*u,80*u,50*u,91*u); g.DrawLine(pe,36*u,92*u,64*u,92*u);
                }
                var vidro=new RectangleF(24*u,6*u,52*u,74*u);
                using(var forma=Arredondado(vidro,12*u)) {
                    using(var luz=new LinearGradientBrush(vidro,Color.FromArgb(255,248,228),Color.FromArgb(226,170,104),50f)) g.FillPath(luz,forma);
                    using(var reflexo=new Pen(Color.FromArgb(150,255,255,255),4*u) { StartCap=LineCap.Round, EndCap=LineCap.Round })
                        g.DrawLine(reflexo,36*u,26*u,50*u,16*u);
                    using(var moldura=new Pen(DouradoForte,6*u)) g.DrawPath(moldura,forma);
                }
                foreach(float x in new[] { 11f,89f }) foreach(float y in new[] { 20f,43f,66f }) {
                    using(var brilho=new SolidBrush(Color.FromArgb(70,Dourado))) g.FillEllipse(brilho,(x-11)*u,(y-11)*u,22*u,22*u);
                    using(var lampada=new SolidBrush(Color.FromArgb(255,236,190))) g.FillEllipse(lampada,(x-7)*u,(y-7)*u,14*u,14*u);
                }
                if(modo!=null) {
                    float r=lado*.42f, x=lado-r-lado*.01f, y=lado-r-lado*.01f;
                    using(var borda=new SolidBrush(Fundo)) g.FillEllipse(borda,x-lado*.06f,y-lado*.06f,r+lado*.12f,r+lado*.12f);
                    using(var ponto=new SolidBrush(CorDoModo(modo))) g.FillEllipse(ponto,x,y,r,r);
                }
            }
            return bmp;
        }
        /// <summary>O ícone do .exe: um .ico com o desenho em 256, 48, 32 e 16 px (cada um como PNG).</summary>
        public static void SalvarIco(string caminho) {
            int[] lados={256,48,32,16};
            var pngs=new List<byte[]>();
            foreach(int lado in lados) using(var bmp=Desenho(null,lado)) using(var m=new System.IO.MemoryStream()) {
                bmp.Save(m,System.Drawing.Imaging.ImageFormat.Png); pngs.Add(m.ToArray());
            }
            using(var saida=new System.IO.FileStream(caminho,System.IO.FileMode.Create)) using(var w=new System.IO.BinaryWriter(saida)) {
                w.Write((short)0); w.Write((short)1); w.Write((short)lados.Length);
                int posicao=6+16*lados.Length;
                for(int i=0;i<lados.Length;i++) {
                    w.Write((byte)(lados[i]==256?0:lados[i])); w.Write((byte)(lados[i]==256?0:lados[i])); w.Write((byte)0); w.Write((byte)0);
                    w.Write((short)1); w.Write((short)32); w.Write(pngs[i].Length); w.Write(posicao); posicao+=pngs[i].Length;
                }
                foreach(var png in pngs) w.Write(png);
            }
        }

        // ── A janela do Camarim ──────────────────────────────────────
        /// <summary>A posição guardada só vale se a janela tiver o tamanho mínimo e ficar com um bom pedaço dentro de algum monitor.</summary>
        public static bool JanelaCabe(Rectangle guardada,Size minimo,Rectangle[] telas) {
            if(guardada.Width<minimo.Width || guardada.Height<minimo.Height) return false;
            foreach(var tela in telas) {
                var visivel=Rectangle.Intersect(guardada,tela);
                if(visivel.Width>=200 && visivel.Height>=120 && guardada.Top>=tela.Top-8) return true;   // a barra de título fica alcançável
            }
            return false;
        }
        /// <summary>O Bella.exe antigo ao lado do Camarim.exe, ou null (não existe, ou o app ainda está rodando com esse nome).</summary>
        public static string ExeAntigo(string pasta,string exeAtual) {
            string antigo=System.IO.Path.Combine(pasta,"Bella.exe");
            if(!System.IO.File.Exists(antigo)) return null;
            if(String.Equals(System.IO.Path.GetFullPath(antigo),System.IO.Path.GetFullPath(exeAtual),StringComparison.OrdinalIgnoreCase)) return null;
            return antigo;
        }

        // ── Menu escuro do ícone ─────────────────────────────────────
        public static ToolStripRenderer MenuEscuro() { return new Renderizador(); }
        sealed class Renderizador : ToolStripProfessionalRenderer {
            public Renderizador() : base(new Cores()) { RoundedEdges=false; }
            protected override void OnRenderItemText(ToolStripItemTextRenderEventArgs e) {
                e.TextColor=e.Item.Enabled?Color.FromArgb(244,237,228):Color.FromArgb(127,116,104); base.OnRenderItemText(e);
            }
        }
        sealed class Cores : ProfessionalColorTable {
            static readonly Color fundo=Color.FromArgb(32,29,26), sel=Color.FromArgb(58,50,40), borda=Color.FromArgb(70,61,50);
            public override Color ToolStripDropDownBackground { get { return fundo; } }
            public override Color ImageMarginGradientBegin { get { return fundo; } }
            public override Color ImageMarginGradientMiddle { get { return fundo; } }
            public override Color ImageMarginGradientEnd { get { return fundo; } }
            public override Color MenuBorder { get { return borda; } }
            public override Color MenuItemBorder { get { return sel; } }
            public override Color MenuItemSelected { get { return sel; } }
            public override Color MenuItemSelectedGradientBegin { get { return sel; } }
            public override Color MenuItemSelectedGradientEnd { get { return sel; } }
            public override Color SeparatorDark { get { return borda; } }
            public override Color SeparatorLight { get { return fundo; } }
        }
    }
}
