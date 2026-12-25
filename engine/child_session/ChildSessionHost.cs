using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using System.Windows.Forms;

namespace APtoolsChildSession
{
    // Verified directly from Windows 11 C:\Windows\System32\mstscax.dll TypeLib:
    // TKIND_INTERFACE IMsRdpExtendedSettings = 302d8188-0052-4807-806a-362b628f9ac5
    // vft=24: INVOKE_PROPERTYPUT Property(BSTR, VARIANT*)
    // vft=32: INVOKE_PROPERTYGET Property(BSTR, VARIANT*)
    [ComImport]
    [Guid("302d8188-0052-4807-806a-362b628f9ac5")]
    [InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    internal interface IMsRdpExtendedSettings
    {
        void put_Property(
            [MarshalAs(UnmanagedType.BStr)] string bstrPropertyName,
            [In] ref object pVariant);

        void get_Property(
            [MarshalAs(UnmanagedType.BStr)] string bstrPropertyName,
            [Out] out object pVariant);
    }

    // Verified CLSID_MsRdpClient9NotSafeForScripting = 8b918b82-7985-4c24-89df-c33ad2bbfbcd
    internal sealed class RdpAxHost : AxHost
    {
        public RdpAxHost()
            : base("8b918b82-7985-4c24-89df-c33ad2bbfbcd")
        {
        }

        public object Ocx
        {
            get { return this.GetOcx(); }
        }
    }

    internal sealed class ChildSessionForm : Form
    {
        [DllImport("wtsapi32.dll", SetLastError = true)]
        private static extern bool WTSGetChildSessionId(out uint pSessionId);

        [DllImport("wtsapi32.dll", SetLastError = true)]
        private static extern bool WTSIsChildSessionsEnabled(out bool pfEnabled);

        [DllImport("wtsapi32.dll", SetLastError = true)]
        private static extern bool WTSEnableChildSessions(bool fEnable);

        [DllImport("user32.dll")]
        private static extern bool SetForegroundWindow(IntPtr hWnd);

        [DllImport("user32.dll")]
        private static extern bool ShowWindow(IntPtr hWnd, int nCmdShow);

        [DllImport("user32.dll")]
        private static extern bool EnableWindow(IntPtr hWnd, bool bEnable);

        [DllImport("dwmapi.dll")]
        private static extern int DwmSetWindowAttribute(IntPtr hwnd, int attr, ref int attrValue, int attrSize);

        private readonly int _rdpWidth;
        private readonly int _rdpHeight;
        private readonly int _audioMode;
        private readonly string _statusFile;
        private readonly string _cmdFile;
        private readonly string _pythonExe;
        private readonly string _managerScript;
        private readonly string _aptoolsExe;

        private readonly Panel _topBar;
        private readonly Label _statusLabel;
        private readonly Button _popAptoolsBtn;
        private readonly Button _cursorBtn;
        private readonly Button _readonlyBtn;
        private readonly Button _pipBtn;
        private readonly Button _topmostBtn;
        private readonly Button _fullscreenBtn;
        private readonly Button _disconnectBtn;
        private readonly Panel _fsBar;
        private readonly RdpAxHost _rdp;
        private readonly Timer _pollTimer;

        private bool _isPip = false;
        private bool _isTopMost = false;
        private bool _isReadOnly = false;
        private bool _isFullScreen = false;
        private bool _connected = false;
        private uint _childSessionId = 0;
        private string _lastError = "";
        private Rectangle _normalBounds = Rectangle.Empty;
        private FormWindowState _preFsWindowState = FormWindowState.Normal;

        public ChildSessionForm(
            int rdpWidth,
            int rdpHeight,
            int audioMode,
            string statusFile,
            string cmdFile,
            string pythonExe,
            string managerScript,
            string aptoolsExe)
        {
            _rdpWidth = Math.Max(1024, Math.Min(3840, rdpWidth));
            _rdpHeight = Math.Max(600, Math.Min(2160, rdpHeight));
            _audioMode = (audioMode == 0 || audioMode == 2) ? audioMode : 2;
            _statusFile = statusFile ?? "";
            _cmdFile = cmdFile ?? "";
            _pythonExe = pythonExe ?? "";
            _managerScript = managerScript ?? "";
            _aptoolsExe = aptoolsExe ?? "";

            this.Text = "APtools 后台子会话";
            this.BackColor = Color.FromArgb(12, 18, 30);
            this.ForeColor = Color.FromArgb(238, 244, 255);
            this.StartPosition = FormStartPosition.CenterScreen;
            this.ClientSize = new Size(1220, 722);
            this.MinimumSize = new Size(340, 224);

            _topBar = new Panel
            {
                Dock = DockStyle.Top,
                Height = 36,
                BackColor = Color.FromArgb(16, 24, 40),
                Padding = new Padding(10, 4, 8, 4),
            };

            _statusLabel = new Label
            {
                AutoSize = false,
                Dock = DockStyle.Fill,
                TextAlign = ContentAlignment.MiddleLeft,
                Font = new Font("Microsoft YaHei UI", 8.8f, FontStyle.Bold),
                ForeColor = Color.FromArgb(148, 210, 255),
                Text = string.Format("正在连接子会话 ({0}×{1})...", _rdpWidth, _rdpHeight),
            };

            bool hasHelper = !string.IsNullOrEmpty(_pythonExe) && !string.IsNullOrEmpty(_managerScript);

            _disconnectBtn = MakeBtn("断开", 52, Color.FromArgb(185, 45, 55));
            _disconnectBtn.Click += (s, e) => SafeDisconnectAndClose();

            _fullscreenBtn = MakeBtn("全屏", 52, Color.FromArgb(30, 52, 86));
            _fullscreenBtn.Click += (s, e) => ToggleFullScreen();

            _topmostBtn = MakeBtn("置顶", 56, Color.FromArgb(30, 52, 86));
            _topmostBtn.Click += (s, e) => ToggleTopMost();

            _pipBtn = MakeBtn("小窗", 52, Color.FromArgb(30, 52, 86));
            _pipBtn.Click += (s, e) => TogglePip();

            _readonlyBtn = MakeBtn("只读", 52, Color.FromArgb(30, 52, 86));
            _readonlyBtn.Click += (s, e) => ToggleReadOnly();

            _cursorBtn = MakeBtn("显示鼠标", 74, Color.FromArgb(34, 62, 102));
            _cursorBtn.Visible = hasHelper;
            _cursorBtn.Click += (s, e) => RunManagerAction("show_cursor", _cursorBtn, "已显示");

            _popAptoolsBtn = MakeBtn("弹出APtools", 90, Color.FromArgb(15, 98, 254));
            _popAptoolsBtn.Visible = hasHelper && !string.IsNullOrEmpty(_aptoolsExe);
            _popAptoolsBtn.Click += (s, e) => RunManagerAction("pop_aptools", _popAptoolsBtn, "已弹出");

            // WinForms Dock.Right packs right-to-left in reverse add order
            _topBar.Controls.Add(_statusLabel);
            if (_popAptoolsBtn.Visible)
            {
                _topBar.Controls.Add(_popAptoolsBtn);
                _topBar.Controls.Add(MakeSpacer());
            }
            if (_cursorBtn.Visible)
            {
                _topBar.Controls.Add(_cursorBtn);
                _topBar.Controls.Add(MakeSpacer());
            }
            _topBar.Controls.Add(_readonlyBtn);
            _topBar.Controls.Add(MakeSpacer());
            _topBar.Controls.Add(_pipBtn);
            _topBar.Controls.Add(MakeSpacer());
            _topBar.Controls.Add(_topmostBtn);
            _topBar.Controls.Add(MakeSpacer());
            _topBar.Controls.Add(_fullscreenBtn);
            _topBar.Controls.Add(MakeSpacer());
            _topBar.Controls.Add(_disconnectBtn);

            // Fullscreen floating hover bar (appears when mouse moves to top-center in fullscreen)
            _fsBar = new Panel
            {
                Height = 36,
                Width = 368,
                BackColor = Color.FromArgb(20, 30, 48),
                Visible = false,
                Padding = new Padding(6, 4, 6, 4),
            };
            var fsExitBtn = MakeBtn("退出全屏", 82, Color.FromArgb(185, 45, 55));
            fsExitBtn.Click += (s, e) => SetFullScreenState(false);
            var fsRoBtn = MakeBtn("只读", 56, Color.FromArgb(30, 52, 86));
            fsRoBtn.Click += (s, e) => ToggleReadOnly();
            var fsCurBtn = MakeBtn("显示鼠标", 78, Color.FromArgb(34, 62, 102));
            fsCurBtn.Click += (s, e) => RunManagerAction("show_cursor", fsCurBtn, "已显示");
            var fsPopBtn = MakeBtn("弹出APtools", 96, Color.FromArgb(15, 98, 254));
            fsPopBtn.Click += (s, e) => RunManagerAction("pop_aptools", fsPopBtn, "已弹出");
            _fsBar.Controls.Add(fsPopBtn);
            _fsBar.Controls.Add(MakeSpacer());
            _fsBar.Controls.Add(fsCurBtn);
            _fsBar.Controls.Add(MakeSpacer());
            _fsBar.Controls.Add(fsRoBtn);
            _fsBar.Controls.Add(MakeSpacer());
            _fsBar.Controls.Add(fsExitBtn);

            _rdp = new RdpAxHost
            {
                Dock = DockStyle.Fill,
            };

            this.Controls.Add(_fsBar);
            this.Controls.Add(_rdp);
            this.Controls.Add(_topBar);
            _fsBar.BringToFront();

            _pollTimer = new Timer { Interval = 250 };
            _pollTimer.Tick += (s, e) => OnPollTick();

            this.Shown += (s, e) =>
            {
                TryApplyDarkTitlebar();
                BeginConnect();
                _pollTimer.Start();
            };

            this.Resize += (s, e) =>
            {
                UpdateCompactToolbar();
                PositionFullscreenBar();
            };

            this.FormClosing += (s, e) =>
            {
                _pollTimer.Stop();
                try
                {
                    dynamic ocx = _rdp.Ocx;
                    if (ocx != null && (short)ocx.Connected != 0)
                    {
                        ocx.Disconnect();
                    }
                }
                catch { }
                WriteStatus(false, "已关闭");
            };
        }

        private static Panel MakeSpacer()
        {
            return new Panel
            {
                Dock = DockStyle.Right,
                Width = 5,
                BackColor = Color.Transparent,
            };
        }

        private static Button MakeBtn(string text, int width, Color bg)
        {
            return new Button
            {
                Text = text,
                Dock = DockStyle.Right,
                Width = width,
                FlatStyle = FlatStyle.Flat,
                BackColor = bg,
                ForeColor = Color.White,
                Font = new Font("Microsoft YaHei UI", 8.2f, FontStyle.Bold),
                Cursor = Cursors.Hand,
                FlatAppearance = { BorderSize = 0 },
            };
        }

        private void TryApplyDarkTitlebar()
        {
            try
            {
                int dark = 1;
                DwmSetWindowAttribute(this.Handle, 20, ref dark, sizeof(int));
            }
            catch { }
        }

        private void UpdateCompactToolbar()
        {
            bool narrow = this.ClientSize.Width < 600;
            _fullscreenBtn.Visible = !narrow;
            _statusLabel.Visible = !narrow;
        }

        private void PositionFullscreenBar()
        {
            if (!_isFullScreen) return;
            _fsBar.Location = new Point(Math.Max(0, (this.ClientSize.Width - _fsBar.Width) / 2), 0);
            _fsBar.BringToFront();
        }

        private void ApplyTopMostState(bool enabled)
        {
            _isTopMost = enabled;
            this.TopMost = _isTopMost;
            _topmostBtn.Text = _isTopMost ? "已置顶" : "置顶";
            _topmostBtn.BackColor = _isTopMost
                ? Color.FromArgb(15, 118, 110)
                : Color.FromArgb(30, 52, 86);
            WriteStatus(true, _connected ? "运行中" : "连接中");
        }

        private void ToggleTopMost()
        {
            ApplyTopMostState(!_isTopMost);
        }

        private void ApplyReadOnlyState(bool readOnly)
        {
            _isReadOnly = readOnly;
            try
            {
                if (_rdp.IsHandleCreated)
                {
                    EnableWindow(_rdp.Handle, !_isReadOnly);
                }
            }
            catch { }
            _readonlyBtn.Text = _isReadOnly ? "只读中" : "只读";
            _readonlyBtn.BackColor = _isReadOnly
                ? Color.FromArgb(180, 83, 9)
                : Color.FromArgb(30, 52, 86);
            WriteStatus(true, _connected ? "运行中" : "连接中");
        }

        private void ToggleReadOnly()
        {
            ApplyReadOnlyState(!_isReadOnly);
        }

        private void SetPipState(bool enablePip)
        {
            if (_isFullScreen && enablePip)
            {
                SetFullScreenState(false);
            }
            if (_isPip == enablePip) return;
            _isPip = enablePip;
            if (_isPip)
            {
                if (this.WindowState == FormWindowState.Maximized)
                {
                    this.WindowState = FormWindowState.Normal;
                }
                _normalBounds = this.Bounds;
                this.ClientSize = new Size(480, 270 + _topBar.Height);
                var wa = Screen.FromControl(this).WorkingArea;
                this.Location = new Point(
                    Math.Max(wa.Left, wa.Right - this.Width - 16),
                    Math.Max(wa.Top, wa.Bottom - this.Height - 16));
                _pipBtn.Text = "还原";
                _pipBtn.BackColor = Color.FromArgb(15, 118, 110);
                if (!_isTopMost)
                {
                    ApplyTopMostState(true);
                }
            }
            else
            {
                if (_normalBounds != Rectangle.Empty)
                {
                    this.Bounds = _normalBounds;
                }
                else
                {
                    this.ClientSize = new Size(1220, 722);
                }
                _pipBtn.Text = "小窗";
                _pipBtn.BackColor = Color.FromArgb(30, 52, 86);
            }
            UpdateCompactToolbar();
            WriteStatus(true, _connected ? "运行中" : "连接中");
        }

        private void TogglePip()
        {
            SetPipState(!_isPip);
        }

        private void SetFullScreenState(bool enableFs)
        {
            if (_isFullScreen == enableFs) return;
            if (enableFs && _isPip)
            {
                SetPipState(false);
            }
            _isFullScreen = enableFs;
            if (_isFullScreen)
            {
                _preFsWindowState = this.WindowState;
                if (this.WindowState == FormWindowState.Maximized)
                {
                    this.WindowState = FormWindowState.Normal;
                }
                _normalBounds = this.Bounds;
                var scr = Screen.FromControl(this).Bounds;
                _topBar.Visible = false;
                this.FormBorderStyle = FormBorderStyle.None;
                this.Bounds = scr;
                PositionFullscreenBar();
                _fsBar.Visible = false;
            }
            else
            {
                _fsBar.Visible = false;
                this.FormBorderStyle = FormBorderStyle.Sizable;
                _topBar.Visible = true;
                if (_normalBounds != Rectangle.Empty)
                {
                    this.Bounds = _normalBounds;
                }
                this.WindowState = _preFsWindowState;
            }
            WriteStatus(true, _connected ? "运行中" : "连接中");
        }

        private void ToggleFullScreen()
        {
            SetFullScreenState(!_isFullScreen);
        }

        private void RunManagerAction(string action, Button btn, string feedbackLabel)
        {
            if (string.IsNullOrEmpty(_pythonExe) || string.IsNullOrEmpty(_managerScript))
            {
                return;
            }
            try
            {
                string extra = (action == "pop_aptools" && !string.IsNullOrEmpty(_aptoolsExe))
                    ? string.Format(" --exe \"{0}\"", _aptoolsExe)
                    : "";
                var psi = new ProcessStartInfo
                {
                    FileName = _pythonExe,
                    Arguments = string.Format(
                        "-X utf8 \"{0}\" {1}{2}",
                        _managerScript,
                        action,
                        extra),
                    UseShellExecute = false,
                    CreateNoWindow = true,
                };
                Process.Start(psi);

                // If currently in read-only mode and user clicked Pop APtools or Show Cursor,
                // keep read-only state as-is unless user wants to interact.
                string orig = btn.Text;
                btn.Text = feedbackLabel;
                var reset = new Timer { Interval = 1800 };
                reset.Tick += (s, e) =>
                {
                    reset.Stop();
                    reset.Dispose();
                    if (!this.IsDisposed) btn.Text = orig;
                };
                reset.Start();
            }
            catch (Exception ex)
            {
                _lastError = "操作失败：" + ex.Message;
            }
        }

        private void BeginConnect()
        {
            try
            {
                bool enabled = false;
                if (WTSIsChildSessionsEnabled(out enabled) && !enabled)
                {
                    WTSEnableChildSessions(true);
                }

                dynamic ocx = _rdp.Ocx;
                if (ocx == null)
                {
                    throw new InvalidOperationException("MsRdpClient9 ActiveX 初始化失败");
                }

                ocx.Server = "localhost";
                ocx.DesktopWidth = _rdpWidth;
                ocx.DesktopHeight = _rdpHeight;
                ocx.ColorDepth = 32;

                try
                {
                    dynamic adv = ocx.AdvancedSettings9;
                    adv.SmartSizing = true;
                    adv.EnableCredSspSupport = true;
                    adv.RedirectDrives = false;
                    adv.RedirectPrinters = false;
                    adv.RedirectClipboard = true;
                    adv.AudioRedirectionMode = _audioMode;
                    adv.DisplayConnectionBar = false;
                    try { adv.RelativeMouseMode = false; } catch { }
                }
                catch { }

                IMsRdpExtendedSettings ext = ocx as IMsRdpExtendedSettings;
                if (ext == null)
                {
                    throw new InvalidOperationException("当前系统不支持 IMsRdpExtendedSettings 子会话接口");
                }

                object flag = true;
                ext.put_Property("ConnectToChildSession", ref flag);

                ocx.Connect();
                WriteStatus(true, "正在建立子会话连接...");
            }
            catch (Exception ex)
            {
                _lastError = ex.Message;
                _statusLabel.ForeColor = Color.FromArgb(248, 113, 113);
                _statusLabel.Text = "连接失败：" + ex.Message;
                WriteStatus(true, "连接失败");
            }
        }

        private void SafeDisconnectAndClose()
        {
            try
            {
                dynamic ocx = _rdp.Ocx;
                if (ocx != null && (short)ocx.Connected != 0)
                {
                    ocx.Disconnect();
                }
            }
            catch { }
            this.Close();
        }

        private int _tickCount = 0;

        private void OnPollTick()
        {
            try
            {
                // Fullscreen top-center hover bar detection (runs every 250ms for snappy feel)
                if (_isFullScreen)
                {
                    var scr = Screen.FromControl(this).Bounds;
                    var mp = Control.MousePosition;
                    int cx = scr.Left + scr.Width / 2;
                    bool nearTop = mp.Y >= scr.Top && mp.Y <= scr.Top + (_fsBar.Visible ? 44 : 10);
                    bool nearCenter = Math.Abs(mp.X - cx) <= (_fsBar.Width / 2 + 40);
                    bool wantShow = nearTop && nearCenter;
                    if (_fsBar.Visible != wantShow)
                    {
                        PositionFullscreenBar();
                        _fsBar.Visible = wantShow;
                        if (wantShow) _fsBar.BringToFront();
                    }
                }

                ProcessPendingCommand();

                _tickCount++;
                if (_tickCount % 2 != 0) return; // Update status & WTS every 500ms

                uint sid = 0;
                if (WTSGetChildSessionId(out sid) && sid > 0)
                {
                    _childSessionId = sid;
                }

                short connState = 0;
                try
                {
                    dynamic ocx = _rdp.Ocx;
                    if (ocx != null) connState = (short)ocx.Connected;
                }
                catch { }

                _connected = (connState == 1);
                if (_connected)
                {
                    _statusLabel.ForeColor = _isReadOnly
                        ? Color.FromArgb(251, 191, 36)
                        : Color.FromArgb(52, 211, 153);
                    _statusLabel.Text = _isReadOnly
                        ? string.Format("#{0} · 只读", _childSessionId)
                        : string.Format("#{0} · {1}×{2}", _childSessionId, _rdpWidth, _rdpHeight);
                }
                else if (string.IsNullOrEmpty(_lastError))
                {
                    _statusLabel.ForeColor = Color.FromArgb(251, 191, 36);
                    _statusLabel.Text = connState == 2
                        ? string.Format("登录中 ({0}×{1})...", _rdpWidth, _rdpHeight)
                        : "未连接";
                }

                WriteStatus(true, _connected ? "运行中" : "连接中");
            }
            catch { }
        }

        private void ProcessPendingCommand()
        {
            if (string.IsNullOrEmpty(_cmdFile) || !File.Exists(_cmdFile)) return;
            string cmd = "";
            try
            {
                cmd = File.ReadAllText(_cmdFile, Encoding.UTF8).Trim();
                File.Delete(_cmdFile);
            }
            catch
            {
                return;
            }
            if (string.IsNullOrEmpty(cmd)) return;

            if (cmd == "disconnect" || cmd == "stop")
            {
                SafeDisconnectAndClose();
            }
            else if (cmd == "focus")
            {
                ShowWindow(this.Handle, 9); // SW_RESTORE
                SetForegroundWindow(this.Handle);
            }
            else if (cmd == "pip")
            {
                TogglePip();
            }
            else if (cmd == "pip_on")
            {
                SetPipState(true);
            }
            else if (cmd == "pip_off")
            {
                SetPipState(false);
            }
            else if (cmd == "topmost")
            {
                ToggleTopMost();
            }
            else if (cmd == "topmost_on")
            {
                ApplyTopMostState(true);
            }
            else if (cmd == "topmost_off")
            {
                ApplyTopMostState(false);
            }
            else if (cmd == "readonly")
            {
                ToggleReadOnly();
            }
            else if (cmd == "readonly_on")
            {
                ApplyReadOnlyState(true);
            }
            else if (cmd == "readonly_off")
            {
                ApplyReadOnlyState(false);
            }
            else if (cmd == "fullscreen")
            {
                ToggleFullScreen();
            }
            else if (cmd == "fullscreen_on")
            {
                SetFullScreenState(true);
            }
            else if (cmd == "fullscreen_off")
            {
                SetFullScreenState(false);
            }
        }

        private static string Esc(string s)
        {
            if (s == null) return "";
            return s.Replace("\\", "\\\\").Replace("\"", "\\\"").Replace("\r", "").Replace("\n", " ");
        }

        private void WriteStatus(bool running, string stateText)
        {
            if (string.IsNullOrEmpty(_statusFile)) return;
            try
            {
                string dir = Path.GetDirectoryName(_statusFile);
                if (!string.IsNullOrEmpty(dir)) Directory.CreateDirectory(dir);
                string json = string.Format(
                    "{{\"running\":{0},\"connected\":{1},\"sessionId\":{2},\"pid\":{3},\"hwnd\":{4},\"width\":{5},\"height\":{6},\"pip\":{7},\"topmost\":{8},\"readonly\":{9},\"fullscreen\":{10},\"state\":\"{11}\",\"error\":\"{12}\",\"updatedAt\":{13}}}",
                    running ? "true" : "false",
                    _connected ? "true" : "false",
                    _childSessionId,
                    Process.GetCurrentProcess().Id,
                    this.IsHandleCreated ? this.Handle.ToInt64() : 0L,
                    _rdpWidth,
                    _rdpHeight,
                    _isPip ? "true" : "false",
                    _isTopMost ? "true" : "false",
                    _isReadOnly ? "true" : "false",
                    _isFullScreen ? "true" : "false",
                    Esc(stateText),
                    Esc(_lastError),
                    DateTimeOffset.UtcNow.ToUnixTimeSeconds());
                File.WriteAllText(_statusFile, json, Encoding.UTF8);
            }
            catch { }
        }
    }

    internal static class Program
    {
        [STAThread]
        private static void Main(string[] args)
        {
            int width = 1920;
            int height = 1080;
            int audioMode = 2;
            string statusFile = "";
            string cmdFile = "";
            string pythonExe = "";
            string managerScript = "";
            string aptoolsExe = "";

            for (int i = 0; i < args.Length; i++)
            {
                string a = args[i];
                if (a == "--width" && i + 1 < args.Length) int.TryParse(args[++i], out width);
                else if (a == "--height" && i + 1 < args.Length) int.TryParse(args[++i], out height);
                else if (a == "--audio-mode" && i + 1 < args.Length) int.TryParse(args[++i], out audioMode);
                else if (a == "--status-file" && i + 1 < args.Length) statusFile = args[++i];
                else if (a == "--cmd-file" && i + 1 < args.Length) cmdFile = args[++i];
                else if (a == "--python-exe" && i + 1 < args.Length) pythonExe = args[++i];
                else if (a == "--manager-script" && i + 1 < args.Length) managerScript = args[++i];
                else if (a == "--aptools-exe" && i + 1 < args.Length) aptoolsExe = args[++i];
            }

            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            Application.Run(new ChildSessionForm(
                width,
                height,
                audioMode,
                statusFile,
                cmdFile,
                pythonExe,
                managerScript,
                aptoolsExe));
        }
    }
}
