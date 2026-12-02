using System;
using System.Collections.Generic;
using System.Drawing;
using System.Diagnostics;
using System.IO;
using System.Runtime.InteropServices;
using System.Threading.Tasks;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;
using Modo = Bella.Capture.Mode;

namespace Bella {
    // A JANELA DO SOLO CAMARIM: a tela em HTML (ui/index.html) + o ícone perto do relógio
    // + o atalho Ctrl+Alt+B + a mini janela. A lógica toda está no Nucleo. A Bella é a personagem da Conversa.
    public sealed class Janela : Form {
        [DllImport("user32.dll")] static extern bool RegisterHotKey(IntPtr h,int id,uint modifiers,uint key);
        [DllImport("user32.dll")] static extern bool UnregisterHotKey(IntPtr h,int id);
        [DllImport("user32.dll")] static extern short GetAsyncKeyState(int key);
        [DllImport("user32.dll")] static extern IntPtr GetForegroundWindow();

        readonly WebView2 web=new WebView2();
        readonly GaleriaImagens galeria=new GaleriaImagens();
        readonly Vista tela;
        readonly Nucleo bella;
        readonly Estudio estudio;
        readonly NotifyIcon tray=new NotifyIcon();
        readonly ToolStripMenuItem itemEscuta;
        readonly Timer esconderMini=new Timer { Interval=5000 };
        readonly Timer teclaFalar=new Timer { Interval=20 };
        readonly Timer perfilTimer=new Timer { Interval=15000 };
        readonly RetratoModels retrato=new RetratoModels();
        string acessoPerfil;
        bool consultandoPerfil, repedirPerfil;
        readonly EsperaTecla esperaTecla=new EsperaTecla();
        readonly Stopwatch tempoTecla=Stopwatch.StartNew();
        readonly string pastaUi=Path.Combine(AppDomain.CurrentDomain.BaseDirectory,"ui");
        readonly bool minimized;
        CoreWebView2Environment ambiente;
        MiniBella mini;
        string foto;
        string avatarId,avatarUrl;
        readonly Stopwatch avatarRelogio=new Stopwatch();
        TaskCompletionSource<bool> avatarInicio,avatarFim;
        bool quitting, medidor, avisouBandeja, atalhoLivre=true;
        // Recorte de tela (CapturaTela): a imagem em pixels reais fica só na memória até copiar, salvar ou descartar.
        Bitmap recorte;
        bool recortando, recorteLivre=true;
        bool conferirAntiga=true, janelaPronta;

        public Janela(bool startMinimized) {
            minimized=startMinimized;
            Text="Solo Camarim"; BackColor=Visual.Fundo; ForeColor=Color.White;
            StartPosition=FormStartPosition.CenterScreen; AutoScaleMode=AutoScaleMode.None;
            Icon=Visual.Icone(null);
            if(minimized) Opacity=0;
            web.Dock=DockStyle.Fill; web.DefaultBackgroundColor=Visual.Fundo; Controls.Add(web);
            tela=new Vista(web);
            tela.Recebeu+=Receber;

            bella=new Nucleo(this,Settings.Load());
            PosicionarJanela();
            estudio=new Estudio(this,tela,bella,tray);
            estudio.EmSegundoPlano=()=>!Visible || WindowState==FormWindowState.Minimized || Form.ActiveForm!=this;
            estudio.Abrir=Reveal;
            if(!bella.TemChave) retrato.Aplicar(new PerfilDesktop {origem="legado"});
            foto=retrato.Remoto ? null : Foto.Recorte();
            bella.RetratoAtual=()=>retrato.Remoto ? retrato.Foto : Foto.Original() ?? Foto.Recorte();
            bella.EstadoMudou+=AoMudar;
            bella.ReproduzirAvatar=ReproduzirAvatar;
            bella.AvatarEstado+=etapa=> {
                var m=new {tipo="avatar_estado",etapa=etapa}; tela.Postar(m); if(mini!=null) mini.Postar(m);
            };
            bella.Mensagem+=(de,texto,via,opcoes)=>{
                var m=new { tipo="msg", de=de, texto=texto, via=via, opcoes=opcoes ?? new Opcao[0] };
                tela.Postar(m); if(mini!=null) mini.Postar(m);
                SolicitarPerfil();
            };
            bella.Aviso+=(texto,erro)=>tela.Postar(new { tipo="aviso", texto=texto, erro=erro });
            bella.BuscaMudou+=q=> {
                var m=new {tipo="busca",ativa=q.HasValue,consultadas=q ?? 0};
                tela.Postar(m); if(mini!=null) mini.Postar(m);
            };
            bella.GerandoImagem+=(ativa,erro)=>tela.Postar(new {tipo="imagem_estado",gerando=ativa,erro=erro});
            bella.PedirCaptura+=()=>RecortarTela();
            bella.ImagemRecebida+=async r=> {
                try {
                    await Task.Run(()=>galeria.Guardar(r));
                    r.imagem_base64=null;
                    if(!quitting) await PostarGaleria(true);
                } catch(Exception e) {if(!quitting) tela.Postar(new {tipo="toast",texto="Não consegui guardar a imagem: "+e.Message,erro=true});}
            };
            bella.Nivel+=energia=>{
                var m=new { tipo="nivel", v=energia, limiar=bella.Config.Threshold };
                if(Visible && (medidor || bella.Modo==Modo.Recording)) tela.Postar(m);
                if(mini!=null && mini.Visible && bella.Modo==Modo.Recording) mini.Postar(m);
            };

            // Ícone perto do relógio
            var menu=new ContextMenuStrip { Renderer=Visual.MenuEscuro(), ShowImageMargin=false, Font=new Font("Segoe UI",9.5f) };
            menu.Items.Add("Abrir Camarim",null,(s,e)=>Reveal());
            menu.Items.Add("Falar agora",null,async(s,e)=>await Seguro(bella.Begin));
            itemEscuta=new ToolStripMenuItem("Pausar escuta",null,async(s,e)=>await Seguro(bella.AlternarEscuta));
            menu.Items.Add(itemEscuta);
            menu.Items.Add("Recortar tela (Ctrl+Alt+S)",null,(s,e)=>RecortarTela());
            menu.Items.Add(new ToolStripSeparator());
            menu.Items.Add("Sair",null,(s,e)=>Sair());
            tray.ContextMenuStrip=menu; tray.DoubleClick+=(s,e)=>Reveal();
            tray.Icon=Visual.Icone(Modo.Paused,SystemInformation.SmallIconSize.Width*2);
            tray.Text="Camarim · escuta pausada"; tray.Visible=true;

            esconderMini.Tick+=(s,e)=>{ esconderMini.Stop(); if(mini!=null) mini.Hide(); };
            teclaFalar.Tick+=(s,e)=>ObservarTecla();
            perfilTimer.Tick+=(s,e)=>SolicitarPerfil();
            if(IsHandleCreated) AtualizarAtalho();
            FormClosing+=(s,e)=>{
                if(quitting) return;
                e.Cancel=true; GuardarJanela(); Hide();
                if(!avisouBandeja) { avisouBandeja=true; tray.ShowBalloonTip(1500,"Solo Camarim",bella.Config.PushToTalk
                    ? "Continuo perto do relógio. Segure "+ApertarParaFalar.Nome(bella.Config.TalkKey,bella.Config.TalkModifiers)+" para falar."
                    : "Continuo aqui perto do relógio. Diga “"+bella.Config.WakePhrases[0]+"” quando precisar.",ToolTipIcon.None); }
            };
            VisibleChanged+=(s,e)=>AtualizarMini();
            Resize+=(s,e)=>AtualizarMini();
            ResizeEnd+=(s,e)=>GuardarJanela();        // dispara ao soltar a janela depois de mover ou redimensionar
            Shown+=async(s,e)=>await Abrir();
        }

        // ── Tamanho e posição: 1280×800 (mínimo 1000×680), lembrados entre uma abertura e outra ──
        void PosicionarJanela() {
            var c=bella.Config;
            var area=Screen.PrimaryScreen.WorkingArea;
            var minimo=Visual.Medida(1000,680);
            MinimumSize=new Size(Math.Min(minimo.Width,area.Width),Math.Min(minimo.Height,area.Height));
            var padrao=Visual.Medida(1280,800);
            Size=new Size(Math.Min(padrao.Width,area.Width),Math.Min(padrao.Height,area.Height));
            var guardada=new Rectangle(c.JanelaX,c.JanelaY,c.JanelaLargura,c.JanelaAltura);
            if(Visual.JanelaCabe(guardada,MinimumSize,Array.ConvertAll(Screen.AllScreens,s=>s.WorkingArea))) {
                StartPosition=FormStartPosition.Manual; Bounds=guardada;
            }
            if(c.JanelaMaximizada && !minimized) WindowState=FormWindowState.Maximized;
            janelaPronta=true;
        }
        void GuardarJanela() {
            if(!janelaPronta || quitting || WindowState==FormWindowState.Minimized) return;
            bool max=WindowState==FormWindowState.Maximized;
            var r=max ? RestoreBounds : Bounds;
            if(r.Width<=0 || r.Height<=0) return;
            bella.GuardarJanela(r.X,r.Y,r.Width,r.Height,max);
        }

        // ── O Bella.exe antigo: pergunta UMA vez e só apaga com o Sim. Configurações e dados nunca são apagados. ──
        void ConferirVersaoAntiga() {
            if(!conferirAntiga || quitting || !Visible) return;
            conferirAntiga=false;
            bella.CorrigirInicioComWindows();
            if(bella.Config.PerguntouBellaAntiga) return;
            string antigo=Visual.ExeAntigo(AppDomain.CurrentDomain.BaseDirectory,Application.ExecutablePath);
            if(antigo==null) return;
            var resposta=MessageBox.Show(this,"Remover a versão antiga Bella.exe?\n\nO aplicativo agora se chama Solo Camarim (Camarim.exe). "
                +"Suas configurações, a chave e os seus dados continuam os mesmos, qualquer que seja a resposta.","Solo Camarim",
                MessageBoxButtons.YesNo,MessageBoxIcon.Question,MessageBoxDefaultButton.Button2);
            bella.MarcarPerguntaBellaAntiga();
            if(resposta!=DialogResult.Yes) return;
            try { File.Delete(antigo); tela.Postar(new {tipo="toast",texto="Bella.exe removido. O Camarim continua com tudo o que você já tinha.",erro=false}); }
            catch(Exception e) { tela.Postar(new {tipo="toast",texto="Não consegui remover o Bella.exe ("+e.Message+"). Feche-o e apague o arquivo à mão.",erro=true}); }
        }

        protected override void OnHandleCreated(EventArgs e) {
            base.OnHandleCreated(e);
            Visual.JanelaEscura(this);
            AtualizarAtalho();
            UnregisterHotKey(Handle,2);
            recorteLivre=RegisterHotKey(Handle,2,0x4000|0x0002|0x0001,(uint)Keys.S);   // MOD_NOREPEAT|CTRL|ALT + S
        }
        protected override void WndProc(ref Message m) {
            if(m.Msg==0x0312 && m.WParam.ToInt32()==1) PeloAtalho();
            if(m.Msg==0x0312 && m.WParam.ToInt32()==2) RecortarTela();
            base.WndProc(ref m);
        }

        // ── Recorte de tela ──────────────────────────────────────────
        // A Bella some (janela e Mini-Bella), a tela é congelada e recortada (CapturaTela,
        // numa thread com a escala de cada monitor) e ela volta com a prévia do recorte.
        async void RecortarTela() {
            if(recortando || quitting) return;
            recortando=true;
            bool estavaVisivel=Visible && WindowState!=FormWindowState.Minimized;
            try {
                if(estavaVisivel) Hide();
                if(mini!=null) mini.Hide();
                await Task.Delay(250);                      // a animação de sumir do Windows termina antes da foto
                var imagem=await CapturaTela.Recortar();
                if(quitting) { if(imagem!=null) imagem.Dispose(); return; }
                if(imagem==null) { if(estavaVisivel) Reveal(); return; }
                if(recorte!=null) recorte.Dispose();
                recorte=imagem;
                string url=await Task.Run(()=>CapturaTela.ParaEnviar(imagem));
                Reveal();
                tela.Postar(new {tipo="captura",url=url,largura=imagem.Width,altura=imagem.Height});
            } catch(Exception e) {
                if(!quitting) { if(estavaVisivel) Reveal(); tela.Postar(new {tipo="toast",texto="Não consegui recortar a tela: "+e.Message,erro=true}); }
            } finally { recortando=false; }
        }
        void DescartarRecorte() { if(recorte!=null) { recorte.Dispose(); recorte=null; } }
        async void PeloAtalho() { await Seguro(bella.Begin); }
        void AtualizarAtalho() {
            if(bella==null || !IsHandleCreated) return;
            teclaFalar.Enabled=bella.Config.PushToTalk;
            UnregisterHotKey(Handle,1);
            atalhoLivre=bella.Config.PushToTalk || RegisterHotKey(Handle,1,0x4000|0x0002|0x0001,(uint)Keys.B);
            esperaTecla.Reiniciar();
        }
        static bool TeclaAbaixada(int tecla) { return GetAsyncKeyState(tecla)<0; }
        void ObservarTecla() {
            if(quitting) return;
            var c=bella.Config;
            bool habilitada=c.PushToTalk && bella.Escutando && !bella.Ocupada && !medidor && GetForegroundWindow()!=IntPtr.Zero;
            bool pressionada=false;
            if(habilitada) {
                int modificadores=(TeclaAbaixada(18)?1:0)|(TeclaAbaixada(17)?2:0)|(TeclaAbaixada(16)?4:0);
                pressionada=TeclaAbaixada(c.TalkKey) && modificadores==c.TalkModifiers
                    && !TeclaAbaixada(91) && !TeclaAbaixada(92);
            }
            int anterior=esperaTecla.Restantes; bool contando=esperaTecla.Contando;
            var acao=esperaTecla.Atualizar(habilitada,pressionada,tempoTecla.Elapsed.TotalMilliseconds,c.TalkSeconds);
            if(acao==AcaoTecla.Comecar && !bella.ComecarPorTecla()) esperaTecla.Reiniciar();
            if(acao==AcaoTecla.Enviar) bella.SoltarTecla();
            if(acao==AcaoTecla.Cancelar) bella.SoltarTecla(true);
            if(anterior!=esperaTecla.Restantes || contando!=esperaTecla.Contando || acao!=AcaoTecla.Nenhuma) AoMudar();
        }

        async Task Abrir() {
            if(minimized) { Hide(); Opacity=1; }
            try {
                ambiente=await CoreWebView2Environment.CreateAsync(null,Path.Combine(Foto.Pasta,"WebView2"),new CoreWebView2EnvironmentOptions("--autoplay-policy=no-user-gesture-required"));
                Directory.CreateDirectory(estudio.Midias.Raiz);      // a pasta visível dos resultados (Imagens\Solo Camarim)
                Directory.CreateDirectory(AvatarBase.Raiz);          // vídeos base das modelos (loop do palco; ver LIPSYNC.md)
                Directory.CreateDirectory(estudio.Editor.Projetos.Raiz);   // projetos do editor de vídeo (cópias locais dos vídeos abertos)
                await tela.Iniciar(ambiente,pastaUi,"index.html",estudio.Midias.Raiz,AvatarBase.Raiz,estudio.Editor.Projetos.Raiz);
            } catch(Exception e) {
                MessageBox.Show("Não consegui abrir a tela do Solo Camarim: "+e.Message+"\n\nConfira se a pasta “ui” está ao lado do Camarim.exe e se o Microsoft Edge WebView2 está instalado.",
                    "Solo Camarim",MessageBoxButtons.OK,MessageBoxIcon.Warning);
                Sair(); return;
            }
            if(!atalhoLivre) tela.Postar(new { tipo="aviso", texto="Ctrl + Alt + B está em uso por outro aplicativo. Use o botão do microfone.", erro=false });
            if(!recorteLivre) tela.Postar(new { tipo="aviso", texto="Ctrl + Alt + S está em uso por outro aplicativo. Para recortar a tela, use o botão ✂️ ou o menu do ícone.", erro=false });
            SolicitarPerfil(); perfilTimer.Start();
            estudio.Iniciar();
            ConferirVersaoAntiga();
            if(bella.TemChave) await Seguro(bella.StartListening);   // com a chave salva, ela já abre ouvindo
        }

        // ── Da tela para o núcleo ─────────────────────────────────────
        async Task PostarGaleria(bool abrir) {
            var itens=await Task.Run(()=>galeria.Listar());
            if(!quitting) tela.Postar(new {tipo="imagens",imagens=itens,abrir=abrir});
        }
        async void Receber(Dictionary<string,object> d) {
            try {
                switch(Vista.Texto(d,"acao")) {
                    case "pronto": PostarConfig(); AoMudar(); break;
                    case "escuta": await bella.AlternarEscuta(); break;
                    case "falar": await bella.Begin(); break;
                    case "parar_voz": bella.PararVoz(); break;
                    case "cancelar_busca": bella.CancelarBusca(); break;
                    case "enviar": await bella.SendText(Vista.Texto(d,"texto"),Vista.Texto(d,"exibir"),Vista.Texto(d,"imagem")); break;
                    case "imagens_abrir": await PostarGaleria(false); break;
                    case "imagem_gerar":
                        string prompt=Vista.Texto(d,"prompt");
                        if(String.IsNullOrWhiteSpace(prompt) || prompt.Length>1800) throw new InvalidOperationException("Descreva a imagem em até 1800 caracteres.");
                        await bella.SendText("/imagem "+prompt,"Gerar imagem: "+prompt); break;
                    case "imagem_salvar":
                        string origemImagem=galeria.Caminho(Vista.Texto(d,"id"));
                        using(var salvar=new SaveFileDialog {Filter="Imagem|*"+Path.GetExtension(origemImagem),FileName="Camarim-"+DateTime.Now.ToString("yyyyMMdd-HHmmss")+Path.GetExtension(origemImagem),OverwritePrompt=true}) {
                            if(salvar.ShowDialog(this)==DialogResult.OK) {
                                File.Copy(origemImagem,salvar.FileName,true);
                                tela.Postar(new {tipo="toast",texto="Imagem salva.",erro=false});
                            }
                        }
                        break;
                    case "medidor": medidor=Vista.Logico(d,"ligado")==true; break;
                    case "recortar_tela": RecortarTela(); break;
                    case "captura_descartar": DescartarRecorte(); break;
                    case "captura_copiar":
                        if(recorte==null) throw new InvalidOperationException("Esse recorte não está mais disponível. Faça um novo.");
                        Clipboard.SetImage(recorte);
                        tela.Postar(new {tipo="toast",texto="Recorte copiado. Cole com Ctrl + V.",erro=false});
                        break;
                    case "captura_salvar":
                        if(recorte==null) throw new InvalidOperationException("Esse recorte não está mais disponível. Faça um novo.");
                        using(var salvarRecorte=new SaveFileDialog {Filter="PNG (melhor qualidade)|*.png|JPEG|*.jpg",FileName="Recorte-"+DateTime.Now.ToString("yyyyMMdd-HHmmss")+".png",
                                                                   InitialDirectory=Environment.GetFolderPath(Environment.SpecialFolder.MyPictures),OverwritePrompt=true}) {
                            if(salvarRecorte.ShowDialog(this)==DialogResult.OK) {
                                CapturaTela.Salvar(recorte,salvarRecorte.FileName);
                                tela.Postar(new {tipo="toast",texto="Recorte salvo.",erro=false});
                            }
                        }
                        break;
                    case "abrir_painel": AbrirPainel(Vista.Texto(d,"servidor")); break;
                    case "sair": Sair(); break;
                    case "comando_pasta":
                        try {
                            bella.ComandoPasta(Vista.Texto(d,"id"),Vista.Texto(d,"frase"),Vista.Texto(d,"caminho"),Vista.Logico(d,"remover")==true,Vista.Texto(d,"tipo"),Vista.Texto(d,"termo"));
                            PostarConfig(); tela.Postar(new {tipo="comando_salvo", removido=Vista.Logico(d,"remover")==true});
                        } catch(Exception e) { tela.Postar(new {tipo="toast",texto=e.Message,erro=true}); }
                        break;
                    case "comando_escolher_pasta":
                        using(var pastaComando=new FolderBrowserDialog {Description="Escolha a pasta para este comando abrir.",ShowNewFolderButton=false}) {
                            if(pastaComando.ShowDialog(this)==DialogResult.OK) tela.Postar(new {tipo="comando_caminho",caminho=pastaComando.SelectedPath});
                        }
                        break;
                    case "comando_escolher_programa":
                        using(var programaComando=new OpenFileDialog {Title="Escolha o programa instalado",Filter="Aplicativos (*.exe)|*.exe",CheckFileExists=true,Multiselect=false}) {
                            if(programaComando.ShowDialog(this)==DialogResult.OK) tela.Postar(new {tipo="comando_caminho",caminho=programaComando.FileName});
                        }
                        break;
                    case "pasta_arquivos":
                        if(bella.Ocupada) throw new InvalidOperationException("Espere o pedido atual terminar.");
                        var remover=Vista.Inteiro(d,"remover");
                        if(remover.HasValue) bella.Pastas(null,remover);
                        else using(var escolha=new FolderBrowserDialog { Description="Escolha uma pasta que o Camarim pode usar.", ShowNewFolderButton=true }) {
                            if(escolha.ShowDialog(this)==DialogResult.OK) bella.Pastas(escolha.SelectedPath,null);
                        }
                        PostarConfig(); break;
                    case "salvar":
                        try { bella.SalvarAcesso(Vista.Texto(d,"servidor"),Vista.Texto(d,"chave")); }
                        catch(Exception e) { tela.Postar(new { tipo="erro_salvar", texto=e.Message }); break; }
                        retrato.Limpar(); foto=null; SolicitarPerfil(); PostarConfig();
                        tela.Postar(new { tipo="salvo", texto="Acesso salvo neste usuário do Windows." });
                        if(!bella.Escutando) await bella.StartListening();
                        break;
                    case "chamadas":
                        try {
                            await bella.SalvarChamadas(Vista.Textos(d,"frases"));
                            tela.Postar(new {tipo="toast",texto="Frases de ativação salvas neste computador.",erro=false});
                        } catch(Exception e) { tela.Postar(new {tipo="toast",texto=e.Message,erro=true}); }
                        PostarConfig(); AoMudar();
                        break;
                    case "avatar_inicio":
                        if(Vista.Texto(d,"id")==avatarId && avatarInicio!=null) { avatarRelogio.Restart(); avatarInicio.TrySetResult(true); }
                        break;
                    case "avatar_fim":
                        if(Vista.Texto(d,"id")==avatarId && avatarFim!=null) avatarFim.TrySetResult(true);
                        break;
                    case "avatar_erro":
                        if(Vista.Texto(d,"id")==avatarId && avatarFim!=null) {
                            if(avatarInicio!=null && avatarInicio.Task.IsCompleted) avatarFim.TrySetResult(false);
                            else avatarFim.TrySetException(new InvalidOperationException("Nao consegui iniciar o video."));
                        }
                        break;
                    case "avatar_motor":
                        if(bella.Ocupada) throw new InvalidOperationException("Espere a resposta terminar.");
                        using(var escolhaMotor=new FolderBrowserDialog {Description="Escolha a pasta do SadTalker (inference.py).",ShowNewFolderButton=false}) {
                            if(escolhaMotor.ShowDialog(this)==DialogResult.OK)
                                await bella.Preferencias(null,null,null,null,motorAvatar:escolhaMotor.SelectedPath);
                        }
                        PostarConfig(); break;
                    case "preferencias":
                        try {
                            await bella.Preferencias(Vista.Logico(d,"iniciar"),Vista.Logico(d,"mini"),Vista.Inteiro(d,"sensibilidade"),Vista.Texto(d,"aparencia"),
                                Vista.Logico(d,"apertarParaFalar"),Vista.Inteiro(d,"teclaFalar"),Vista.Inteiro(d,"modificadoresFalar"),Vista.Inteiro(d,"esperaFalar"),Vista.Logico(d,"ativacaoRapida"),Vista.Logico(d,"modoSafada"),Vista.Logico(d,"avatarAnimado"));
                            if(d.ContainsKey("apertarParaFalar") || d.ContainsKey("teclaFalar") || d.ContainsKey("esperaFalar") || d.ContainsKey("modificadoresFalar")) AtualizarAtalho();
                        } catch(Exception e) { tela.Postar(new {tipo="toast",texto=e.Message,erro=true}); }
                        PostarConfig(); AtualizarMini();
                        break;
                    case "foto":
                        try {
                            if(retrato.Remoto) throw new InvalidOperationException("Troque a foto pelo perfil da modelo no Solo Models.");
                            var url=Vista.Texto(d,"dataUrl");
                            if(url==null) Foto.Remover(); else Foto.Salvar(url,Vista.Texto(d,"original"));
                            foto=Foto.Recorte();
                            PostarConfig();
                            tela.Postar(new { tipo="toast", texto=url==null?"Foto removida. Voltei ao orbe.":"Foto da Bella atualizada.", erro=false });
                        } catch(Exception e) { tela.Postar(new { tipo="toast", texto=e.Message, erro=true }); }
                        break;
                    case "foto_original":
                        if(!retrato.Remoto) tela.Postar(new { tipo="foto_original", dataUrl=Foto.Original() ?? foto });
                        break;
                    case "avatar_base_pasta":
                        string pastaBase=Path.GetDirectoryName(AvatarBase.Arquivo(ModeloDoAvatar()) ?? Path.Combine(AvatarBase.Raiz,"x"));
                        Directory.CreateDirectory(pastaBase);
                        Process.Start("explorer.exe","\""+pastaBase+"\"");
                        break;
                    default: await estudio.Receber(d); break;      // Estúdio, Galeria e Vozes (Estudio.cs)
                }
            } catch(Exception e) { tela.Postar(new { tipo="aviso", texto=e.Message, erro=true }); }
        }

        async Task Seguro(Func<Task> acao) {
            try { await acao(); } catch(Exception e) { tela.Postar(new { tipo="aviso", texto=e.Message, erro=true }); }
        }

        // ── Do núcleo para a tela ─────────────────────────────────────
        object Config() {
            var c=bella.Config;
            string final=String.IsNullOrEmpty(c.Key) || c.Key.Length<4 ? "" : c.Key.Substring(c.Key.Length-4);
            return new { tipo="config", temChave=bella.TemChave, servidor=c.Server, chaveFinal=final, iniciar=c.Startup,
                         apertarParaFalar=c.PushToTalk, teclaFalar=c.TalkKey, modificadoresFalar=c.TalkModifiers, esperaFalar=c.TalkSeconds,
                         frasesAtivacao=c.WakePhrases,
                         ativacaoRapida=c.FastWake, modoSafada=c.ModoSafada, avatarAnimado=c.AvatarAnimado, avatarDisponivel=AvatarAnimado.Disponivel(c.AvatarMotor),
                         nomeTeclaFalar=ApertarParaFalar.Nome(c.TalkKey,c.TalkModifiers),
                         mini=c.MiniBella, sensibilidade=c.Threshold, aparencia=c.Aparencia ?? "foto", foto=foto,
                         fotoModels=retrato.Remoto, modeloNome=retrato.Nome, perfilPendente=retrato.Origem=="pendente", pastasArquivos=c.PastasArquivos,
                         comandosPastas=c.ComandosPastas, modelosComandos=Navegador.Modelos(), avatarBase=AvatarBase.Url(ModeloDoAvatar()) };
        }
        /// <summary>De quem é o vídeo base do palco: a modelo selecionada no Solo Models, ou a Bella Legado.</summary>
        string ModeloDoAvatar() { return retrato.Origem=="pendente" ? null : retrato.Remoto ? retrato.ModeloId : "legado"; }
        async Task ReproduzirAvatar(string caminho,System.Threading.CancellationToken token) {
            if(!tela.Pronta) throw new InvalidOperationException("A tela ainda nao esta pronta para o video.");
            avatarId=Guid.NewGuid().ToString("N");
            var inicioTarefa=new TaskCompletionSource<bool>(); var fimTarefa=new TaskCompletionSource<bool>();
            avatarInicio=inicioTarefa; avatarFim=fimTarefa;
            using(token.Register(()=> { inicioTarefa.TrySetCanceled(); fimTarefa.TrySetCanceled(); })) {
                try {
                    // Apenas a janela principal toca som; a Mini-Bella mostra o espelho mudo.
                    string url="data:video/mp4;base64,"+Convert.ToBase64String(File.ReadAllBytes(caminho));
                    avatarUrl=url; avatarRelogio.Reset();
                    var m=new {tipo="avatar_video",id=avatarId,url=url}; tela.Postar(m); if(mini!=null) mini.Postar(m);
                    var inicio=await Task.WhenAny(inicioTarefa.Task,fimTarefa.Task,Task.Delay(10000,token));
                    token.ThrowIfCancellationRequested();
                    if(inicio==fimTarefa.Task) { await fimTarefa.Task; throw new InvalidOperationException("O video nao iniciou."); }
                    if(inicio!=inicioTarefa.Task) throw new InvalidOperationException("O video demorou para iniciar.");
                    await inicioTarefa.Task;
                    var fim=await Task.WhenAny(fimTarefa.Task,Task.Delay(60000,token));
                    token.ThrowIfCancellationRequested();
                    if(fim!=fimTarefa.Task) throw new OperationCanceledException("Tempo de reproducao excedido.");
                    if(!await fimTarefa.Task) tela.Postar(new {tipo="toast",texto="A reproducao do avatar foi interrompida.",erro=true});
                } finally {
                    var m=new {tipo="avatar_parar",id=avatarId}; tela.Postar(m); if(mini!=null) mini.Postar(m);
                    avatarId=null; avatarUrl=null; avatarRelogio.Reset(); avatarInicio=null; avatarFim=null;
                }
            }
        }
        void PostarConfig() { var c=Config(); tela.Postar(c); if(mini!=null) mini.Postar(c); }

        void PostarPerfil() {
            var p=new {tipo="perfil",foto=foto,fotoModels=retrato.Remoto,modeloNome=retrato.Nome,perfilPendente=retrato.Origem=="pendente",avatarBase=AvatarBase.Url(ModeloDoAvatar())};
            tela.Postar(p); if(mini!=null) mini.Postar(p);
        }

        async void SolicitarPerfil() {
            if(quitting) return;
            if(consultandoPerfil) { repedirPerfil=true; return; }
            consultandoPerfil=true;
            try {
                do {
                    repedirPerfil=false;
                    var c=bella.Config; string acesso=c.Server+"\n"+c.Key;
                    if(acessoPerfil!=acesso) { acessoPerfil=acesso; retrato.Limpar(); foto=null; PostarPerfil(); }
                    if(!bella.TemChave) { retrato.Aplicar(new PerfilDesktop {origem="legado"}); foto=Foto.Recorte(); PostarPerfil(); break; }
                    try {
                        using(var client=new Client(c.Server,c.Key)) {
                            var p=await client.Perfil(retrato.FotoId);
                            if(quitting || acesso!=bella.Config.Server+"\n"+bella.Config.Key) { repedirPerfil=!quitting; continue; }
                            retrato.Aplicar(p); foto=retrato.Remoto ? retrato.Foto : Foto.Recorte(); PostarPerfil();
                        }
                    } catch(UnauthorizedAccessException) { retrato.Limpar(); foto=null; if(!quitting) PostarPerfil(); }
                    catch(Exception) { /* Falha transitória preserva o último retrato desta conexão; próxima consulta tenta de novo. */ }
                } while(repedirPerfil && !quitting);
            } finally { consultandoPerfil=false; }
        }

        static string NomeDoModo(Modo modo) {
            switch(modo) {
                case Modo.Listening: return "espera";
                case Modo.Greeting: return "saudando";
                case Modo.Recording: return "ouvindo";
                case Modo.Processing: return "pensando";
                case Modo.Speaking: return "falando";
                default: return "pausada";
            }
        }
        static readonly Dictionary<Modo,string> Dica=new Dictionary<Modo,string> {
            { Modo.Paused, "escuta pausada" }, { Modo.Listening, "esperando chamada" },
            { Modo.Greeting, "respondendo à chamada" }, { Modo.Recording, "pode falar" },
            { Modo.Processing, "pensando" }, { Modo.Speaking, "respondendo" }
        };

        void AoMudar() {
            var modo=bella.Modo;
            if(!bella.Escutando && modo==Modo.Listening) modo=Modo.Paused;
            var m=new { tipo="estado", modo=NomeDoModo(modo), escutando=bella.Escutando, ocupada=bella.Ocupada, esperandoVoz=bella.EsperandoVoz,
                        segurando=esperaTecla.Contando, restante=esperaTecla.Restantes, tempos=bella.Tempos, tempoChamada=bella.TempoChamada };
            tela.Postar(m); if(mini!=null) mini.Postar(m);
            tray.Icon=Visual.Icone(modo,SystemInformation.SmallIconSize.Width*2);
            var dica="Camarim · "+(bella.Escutando && modo==Modo.Listening ? (bella.Config.PushToTalk ? "segure "+ApertarParaFalar.Nome(bella.Config.TalkKey,bella.Config.TalkModifiers) : "diga “"+bella.Config.WakePhrases[0]+"”") : Dica[modo]); tray.Text=dica.Length>63?dica.Substring(0,63):dica;
            itemEscuta.Text=bella.Escutando?"Pausar escuta":"Ligar escuta";
            AtualizarMini();
        }

        // ── Mini-Bella: aparece quando a janela está fechada e ela está em ação ──
        void AtualizarMini() {
            if(quitting || ambiente==null) return;
            if(recortando) { esconderMini.Stop(); if(mini!=null) mini.Hide(); return; }   // a Mini-Bella não aparece no recorte
            bool fora=!Visible || WindowState==FormWindowState.Minimized;
            var modo=bella.Modo;
            bool emAcao=esperaTecla.Contando || modo==Modo.Greeting || modo==Modo.Recording || modo==Modo.Processing || modo==Modo.Speaking;
            if(!fora || !bella.Config.MiniBella) { esconderMini.Stop(); if(mini!=null) mini.Hide(); return; }
            if(emAcao) {
                esconderMini.Stop();
                if(mini==null) {
                    mini=new MiniBella(ambiente,pastaUi);
                    mini.Abrir+=Reveal;
                    mini.Pronta+=()=>{ mini.Postar(Config()); AoMudar(); if(avatarId!=null && avatarUrl!=null) mini.Postar(new {tipo="avatar_video",id=avatarId,url=avatarUrl,tempo=avatarRelogio.Elapsed.TotalSeconds}); };
                }
                mini.Mostrar();
            } else if(mini!=null && mini.Visible && !esconderMini.Enabled) esconderMini.Start();
        }

        public void Reveal() {
            Show(); if(WindowState==FormWindowState.Minimized) WindowState=FormWindowState.Normal;
            Activate(); if(mini!=null) mini.Hide();
            SolicitarPerfil(); ConferirVersaoAntiga();
        }

        void AbrirPainel(string servidor) {
            try {
                var uri=new Uri(String.IsNullOrEmpty(servidor)?bella.Config.Server:servidor);
                if(uri.Scheme!="https") throw new InvalidOperationException("Use o endereço HTTPS do painel.");
                System.Diagnostics.Process.Start(uri.GetLeftPart(UriPartial.Authority)+"/painel");
            } catch(Exception e) { tela.Postar(new { tipo="toast", texto=e.Message, erro=true }); }
        }

        public void Sair() {
            if(quitting) return;
            GuardarJanela();
            quitting=true; teclaFalar.Stop(); perfilTimer.Stop(); estudio.Dispose(); bella.Encerrar(); tray.Visible=false;
            if(mini!=null) mini.Close();
            Close();
        }

        protected override void Dispose(bool disposing) {
            if(disposing) {
                if(IsHandleCreated) { UnregisterHotKey(Handle,1); UnregisterHotKey(Handle,2); }
                DescartarRecorte();
                teclaFalar.Dispose(); perfilTimer.Dispose(); bella.Dispose(); tray.Dispose(); esconderMini.Dispose();
                if(mini!=null) mini.Dispose();
            }
            base.Dispose(disposing);
        }
    }
}
