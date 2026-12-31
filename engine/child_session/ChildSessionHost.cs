using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Runtime.InteropServices;
using System.Runtime.InteropServices.ComTypes;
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

    [ComImport]
    [ComVisible(true)]
    [Guid("336D5562-EFA8-482E-8CB3-C5C0FC7A7DB6")]
    [InterfaceType(ComInterfaceType.InterfaceIsIDispatch)]
    public interface IMsTscAxEvents
    {
        [DispId(1)] void OnConnecting();
        [DispId(2)] void OnConnected();
        [DispId(3)] void OnLoginComplete();
        [DispId(4)] void OnDisconnected(int discReason);
        [DispId(10)] void OnFatalError(int errorCode);
    }

    [ComVisible(true)]
    [ClassInterface(ClassInterfaceType.None)]
    public sealed class RdpEventSink : IMsTscAxEvents
    {
        private readonly Action _onConnected;
        private readonly Action<int> _onDisconnected;
        private readonly Action<int> _onFatalError;

        public RdpEventSink(Action onConnected, Action<int> onDisconnected, Action<int> onFatalError)
        {
            _onConnected = onConnected;
            _onDisconnected = onDisconnected;
            _onFatalError = onFatalError;
        }

        public void OnConnecting() { }
        public void OnConnected() { if (_onConnected != null) _onConnected(); }
        public void OnLoginComplete() { if (_onConnected != null) _onConnected(); }
        public void OnDisconnected(int discReason) { if (_onDisconnected != null) _onDisconnected(discReason); }
        public void OnFatalError(int errorCode) { if (_onFatalError != null) _onFatalError(errorCode); }
    }

    // Verified CLSID_MsRdpClient9NotSafeForScripting = 8b918b82-7985-4c24-89df-c33ad2bbfbcd
    internal sealed class RdpAxHost : AxHost
    {
        private IConnectionPoint _cp;
        private int _cookie;

        public RdpAxHost()
            : base("8b918b82-7985-4c24-89df-c33ad2bbfbcd")
        {
        }

        public object Ocx
        {
            get { return this.GetOcx(); }
        }

        public void AttachEvents(object sink)
        {
            DetachEvents();
            try
            {
                IConnectionPointContainer cpc = this.GetOcx() as IConnectionPointContainer;
                if (cpc == null) return;
                Guid iid = typeof(IMsTscAxEvents).GUID;
                cpc.FindConnectionPoint(ref iid, out _cp);
                if (_cp != null)
                {
                    _cp.Advise(sink, out _cookie);
                }
            }
            catch { }
        }

        public void DetachEvents()
        {
            try
            {
                if (_cp != null && _cookie != 0)
                {
                    _cp.Unadvise(_cookie);
                }
            }
            catch { }
            _cookie = 0;
            _cp = null;
        }
    }

    internal sealed class FullscreenOverlayBar : Form
    {
        protected override bool ShowWithoutActivation
        {
            get { return true; }
        }

        protected override CreateParams CreateParams
        {
            get
            {
                const int WS_EX_TOOLWINDOW = 0x00000080;
                const int WS_EX_TOPMOST = 0x00000008;
                var cp = base.CreateParams;
                cp.ExStyle |= WS_EX_TOOLWINDOW | WS_EX_TOPMOST;
                return cp;
            }
        }

        public FullscreenOverlayBar()
        {
            this.FormBorderStyle = FormBorderStyle.None;
            this.ShowInTaskbar = false;
            this.TopMost = true;
            this.StartPosition = FormStartPosition.Manual;
            this.BackColor = Color.FromArgb(16, 24, 40);
            this.Opacity = 0.94;
            this.Height = 38;
            this.Padding = new Padding(12, 4, 8, 4);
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

        [DllImport("user32.dll", SetLastError = true)]
        private static extern int GetWindowLong(IntPtr hWnd, int nIndex);

        [DllImport("user32.dll", SetLastError = true)]
        private static extern int SetWindowLong(IntPtr hWnd, int nIndex, int dwNewLong);

        [DllImport("user32.dll", SetLastError = true)]
        private static extern bool SetWindowPos(
            IntPtr hWnd,
            IntPtr hWndInsertAfter,
            int X,
            int Y,
            int cx,
            int cy,
            uint uFlags);

        [DllImport("user32.dll", SetLastError = true)]
        private static extern bool SetLayeredWindowAttributes(
            IntPtr hwnd,
            uint crKey,
            byte bAlpha,
            uint dwFlags);

        private const int GWL_EXSTYLE = -20;
        private const int WS_EX_TRANSPARENT = 0x00000020;
        private const int WS_EX_TOOLWINDOW = 0x00000080;
        private const int WS_EX_APPWINDOW = 0x00040000;
        private const int WS_EX_LAYERED = 0x00080000;
        private const int WS_EX_NOACTIVATE = 0x08000000;
        private const uint LWA_ALPHA = 0x00000002;
        private const int SW_HIDE = 0;
        private const int SW_SHOWNOACTIVATE = 4;
        private const int SW_SHOW = 5;
        private const int SW_RESTORE = 9;
        private static readonly IntPtr HWND_BOTTOM = new IntPtr(1);
        private const uint SWP_NOSIZE = 0x0001;
        private const uint SWP_NOMOVE = 0x0002;
        private const uint SWP_NOZORDER = 0x0004;
        private const uint SWP_NOACTIVATE = 0x0010;
        private const uint SWP_FRAMECHANGED = 0x0020;

        private delegate IntPtr LowLevelKeyboardProc(int nCode, IntPtr wParam, IntPtr lParam);

        [DllImport("user32.dll", SetLastError = true)]
        private static extern IntPtr SetWindowsHookEx(int idHook, LowLevelKeyboardProc lpfn, IntPtr hMod, uint dwThreadId);

        [DllImport("user32.dll", SetLastError = true)]
        private static extern bool UnhookWindowsHookEx(IntPtr hhk);

        [DllImport("user32.dll", SetLastError = true)]
        private static extern IntPtr CallNextHookEx(IntPtr hhk, int nCode, IntPtr wParam, IntPtr lParam);

        [DllImport("user32.dll")]
        private static extern IntPtr GetForegroundWindow();

        [DllImport("user32.dll")]
        private static extern uint GetWindowThreadProcessId(IntPtr hWnd, out uint lpdwProcessId);

        [DllImport("kernel32.dll", CharSet = CharSet.Auto, SetLastError = true)]
        private static extern IntPtr GetModuleHandle(string lpModuleName);

        private const int WH_KEYBOARD_LL = 13;
        private const int WM_KEYDOWN = 0x0100;
        private const int WM_SYSKEYDOWN = 0x0104;
        private const int VK_ESCAPE = 0x1B;

        [DllImport("dwmapi.dll")]
        private static extern int DwmSetWindowAttribute(IntPtr hwnd, int attr, ref int attrValue, int attrSize);

        [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
        private struct CREDUI_INFO
        {
            public int cbSize;
            public IntPtr hwndParent;
            public string pszMessageText;
            public string pszCaptionText;
            public IntPtr hbmBanner;
        }

        [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
        private struct CREDENTIAL
        {
            public uint Flags;
            public uint Type;
            public string TargetName;
            public string Comment;
            public System.Runtime.InteropServices.ComTypes.FILETIME LastWritten;
            public uint CredentialBlobSize;
            public IntPtr CredentialBlob;
            public uint Persist;
            public uint AttributeCount;
            public IntPtr Attributes;
            public string TargetAlias;
            public string UserName;
        }

        [DllImport("credui.dll", CharSet = CharSet.Unicode)]
        private static extern uint CredUIPromptForWindowsCredentialsW(
            ref CREDUI_INFO pUiInfo,
            uint dwAuthError,
            ref uint pulAuthPackage,
            IntPtr pvInAuthBuffer,
            uint ulInAuthBufferSize,
            out IntPtr ppvOutAuthBuffer,
            out uint pulOutAuthBufferSize,
            ref bool pfSave,
            uint dwFlags);

        [DllImport("credui.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        private static extern bool CredPackAuthenticationBufferW(
            uint dwFlags,
            string pszUserName,
            string pszPassword,
            IntPtr pPackedCredentials,
            ref uint pcbPackedCredentials);

        [DllImport("credui.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        private static extern bool CredUnPackAuthenticationBufferW(
            uint dwFlags,
            IntPtr pAuthBuffer,
            uint cbAuthBuffer,
            StringBuilder pszUserName,
            ref uint pcchMaxUserName,
            StringBuilder pszDomainName,
            ref uint pcchMaxDomainName,
            StringBuilder pszPassword,
            ref uint pcchMaxPassword);

        [DllImport("advapi32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        private static extern bool CredWriteW(ref CREDENTIAL userCredential, uint flags);

        [DllImport("ole32.dll")]
        private static extern void CoTaskMemFree(IntPtr pv);

        private const uint CREDUIWIN_GENERIC = 0x1;
        private const uint CREDUIWIN_CHECKBOX = 0x2;
        private const uint CRED_TYPE_DOMAIN_PASSWORD = 2;
        private const uint CRED_PERSIST_LOCAL_MACHINE = 2;
        private const uint CRED_PERSIST_ENTERPRISE = 3;

        private readonly int _rdpWidth;
        private readonly int _rdpHeight;
        private readonly int _audioMode;
        private readonly string _statusFile;
        private readonly string _cmdFile;
        private readonly string _pythonExe;
        private readonly string _managerScript;
        private readonly string _aptoolsExe;
        private readonly string _userName;

        private readonly Panel _topBar;
        private readonly Label _statusLabel;
        private readonly Panel _overlayPanel;
        private readonly Panel _overlayCard;
        private readonly Label _overlayTitle;
        private readonly Label _overlayDetail;
        private readonly Button _retryBtn;
        private readonly Button _credRetryBtn;
        private readonly Button _popAptoolsBtn;
        private readonly Button _cursorBtn;
        private readonly Button _stopTasksBtn;
        private readonly Button _readonlyBtn;
        private readonly Button _pipBtn;
        private readonly Button _topmostBtn;
        private readonly Button _backgroundBtn;
        private readonly Button _fullscreenBtn;
        private readonly Button _disconnectBtn;
        private readonly FullscreenOverlayBar _fsBar;
        private readonly Label _fsHintLabel;
        private readonly Button _fsRoBtn;
        private readonly RdpAxHost _rdp;
        private RdpEventSink _eventSink;
        private readonly Timer _pollTimer;
        private readonly NotifyIcon _trayIcon;
        private readonly LowLevelKeyboardProc _kbHookProc;
        private IntPtr _kbHook = IntPtr.Zero;
        private DateTime _fsHintUntil = DateTime.MinValue;
        private DateTime _lastActionAt = DateTime.MinValue;
        private DateTime _connectStartedAt = DateTime.MinValue;
        private DateTime _lastWtsPollAt = DateTime.MinValue;
        private DateTime _lastStatusWriteAt = DateTime.MinValue;
        private string _lastStatusFingerprint = "";

        private bool _isPip = false;
        private bool _isTopMost = false;
        private bool _isReadOnly = false;
        private bool _isFullScreen = false;
        private bool _isBackground = false;
        private bool _connected = false;
        private bool _hasDisconnected = false;
        private bool _usedExplicitCreds = false;
        private string _pendingSaveUser = "";
        private string _pendingSavePassword = "";
        private uint _childSessionId = 0;
        private string _lastError = "";
        private Rectangle _normalBounds = Rectangle.Empty;
        private FormWindowState _preFsWindowState = FormWindowState.Normal;
        private Rectangle _preBgBounds = Rectangle.Empty;
        private FormWindowState _preBgWindowState = FormWindowState.Normal;
        private bool _preBgTopMost = false;
        private bool _shownBgTip = false;

        public ChildSessionForm(
            int rdpWidth,
            int rdpHeight,
            int audioMode,
            string statusFile,
            string cmdFile,
            string pythonExe,
            string managerScript,
            string aptoolsExe,
            string userName)
        {
            _rdpWidth = Math.Max(1024, Math.Min(3840, rdpWidth));
            _rdpHeight = Math.Max(600, Math.Min(2160, rdpHeight));
            _audioMode = (audioMode == 0 || audioMode == 2) ? audioMode : 2;
            _statusFile = statusFile ?? "";
            _cmdFile = cmdFile ?? "";
            _pythonExe = pythonExe ?? "";
            _managerScript = managerScript ?? "";
            _aptoolsExe = aptoolsExe ?? "";
            _userName = (userName ?? "").Trim();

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

            _backgroundBtn = MakeBtn("切后台", 58, Color.FromArgb(42, 66, 108));
            _backgroundBtn.Click += (s, e) => ToggleBackground();

            _topmostBtn = MakeBtn("置顶", 56, Color.FromArgb(30, 52, 86));
            _topmostBtn.Click += (s, e) => ToggleTopMost();

            _pipBtn = MakeBtn("小窗", 52, Color.FromArgb(30, 52, 86));
            _pipBtn.Click += (s, e) => TogglePip();

            _readonlyBtn = MakeBtn("只读", 52, Color.FromArgb(30, 52, 86));
            _readonlyBtn.Click += (s, e) => ToggleReadOnly();

            _cursorBtn = MakeBtn("显示鼠标", 74, Color.FromArgb(34, 62, 102));
            _cursorBtn.Visible = hasHelper;
            _cursorBtn.Click += (s, e) => RunManagerAction("show_cursor", _cursorBtn, "已显示");

            _stopTasksBtn = MakeBtn("结束运行", 68, Color.FromArgb(180, 68, 22));
            _stopTasksBtn.Visible = hasHelper;
            _stopTasksBtn.Click += (s, e) => LogoffPreview(_stopTasksBtn);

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
            if (_stopTasksBtn.Visible)
            {
                _topBar.Controls.Add(_stopTasksBtn);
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
            _topBar.Controls.Add(_backgroundBtn);
            _topBar.Controls.Add(MakeSpacer());
            _topBar.Controls.Add(_fullscreenBtn);
            _topBar.Controls.Add(MakeSpacer());
            _topBar.Controls.Add(_disconnectBtn);

            // System tray icon used while hidden in background (keeps RDP rendering alive)
            var trayMenu = new ContextMenuStrip();
            trayMenu.Items.Add("切回前台", null, (s, e) => SetBackgroundState(false));
            trayMenu.Items.Add("小窗模式", null, (s, e) =>
            {
                SetBackgroundState(false);
                SetPipState(true);
            });
            if (hasHelper)
            {
                trayMenu.Items.Add("结束运行（注销子会话）", null, (s, e) => LogoffPreview(_stopTasksBtn));
                trayMenu.Items.Add("仅停止后台任务", null, (s, e) => RunManagerAction("stop_tasks", null, ""));
            }
            trayMenu.Items.Add(new ToolStripSeparator());
            trayMenu.Items.Add("断开预览", null, (s, e) => SafeDisconnectAndClose());

            _trayIcon = new NotifyIcon
            {
                Icon = SystemIcons.Application,
                Text = "APtools 后台子会话（点击切回前台）",
                ContextMenuStrip = trayMenu,
                Visible = false,
            };
            _trayIcon.MouseClick += (s, e) =>
            {
                if (e.Button == MouseButtons.Left) SetBackgroundState(false);
            };
            _trayIcon.DoubleClick += (s, e) => SetBackgroundState(false);

            // Independent TopMost fullscreen overlay bar (never occluded by MsRdpClient9 ActiveX).
            // Appears when cursor touches anywhere along the top screen edge; has a red '×' at top-right.
            _fsBar = new FullscreenOverlayBar();
            _fsHintLabel = new Label
            {
                AutoSize = false,
                Dock = DockStyle.Fill,
                TextAlign = ContentAlignment.MiddleLeft,
                Font = new Font("Microsoft YaHei UI", 8.8f, FontStyle.Bold),
                ForeColor = Color.FromArgb(148, 210, 255),
                Text = "子会话全屏 · 按 ESC 或点右上角 × 退出全屏",
            };
            var fsCloseXBtn = MakeBtn("×", 40, Color.FromArgb(205, 42, 56));
            fsCloseXBtn.Font = new Font("Microsoft YaHei UI", 12.5f, FontStyle.Bold);
            fsCloseXBtn.Click += (s, e) => SetFullScreenState(false);

            var fsExitBtn = MakeBtn("退出全屏", 76, Color.FromArgb(185, 45, 55));
            fsExitBtn.Click += (s, e) => SetFullScreenState(false);

            var fsBgBtn = MakeBtn("切后台", 60, Color.FromArgb(42, 66, 108));
            fsBgBtn.Click += (s, e) => SetBackgroundState(true);

            _fsRoBtn = MakeBtn("只读", 56, Color.FromArgb(30, 52, 86));
            _fsRoBtn.Click += (s, e) => ToggleReadOnly();

            var fsCurBtn = MakeBtn("显示鼠标", 78, Color.FromArgb(34, 62, 102));
            fsCurBtn.Visible = hasHelper;
            fsCurBtn.Click += (s, e) => RunManagerAction("show_cursor", fsCurBtn, "已显示");

            var fsStopBtn = MakeBtn("结束运行", 74, Color.FromArgb(180, 68, 22));
            fsStopBtn.Visible = hasHelper;
            fsStopBtn.Click += (s, e) => LogoffPreview(fsStopBtn);

            var fsPopBtn = MakeBtn("弹出APtools", 96, Color.FromArgb(15, 98, 254));
            fsPopBtn.Visible = hasHelper && !string.IsNullOrEmpty(_aptoolsExe);
            fsPopBtn.Click += (s, e) => RunManagerAction("pop_aptools", fsPopBtn, "已弹出");

            _fsBar.Controls.Add(_fsHintLabel);
            if (fsPopBtn.Visible)
            {
                _fsBar.Controls.Add(fsPopBtn);
                _fsBar.Controls.Add(MakeSpacer());
            }
            if (fsStopBtn.Visible)
            {
                _fsBar.Controls.Add(fsStopBtn);
                _fsBar.Controls.Add(MakeSpacer());
            }
            if (fsCurBtn.Visible)
            {
                _fsBar.Controls.Add(fsCurBtn);
                _fsBar.Controls.Add(MakeSpacer());
            }
            _fsBar.Controls.Add(_fsRoBtn);
            _fsBar.Controls.Add(MakeSpacer());
            _fsBar.Controls.Add(fsBgBtn);
            _fsBar.Controls.Add(MakeSpacer());
            _fsBar.Controls.Add(fsExitBtn);
            _fsBar.Controls.Add(MakeSpacer());
            _fsBar.Controls.Add(fsCloseXBtn);

            _rdp = new RdpAxHost
            {
                Dock = DockStyle.Fill,
            };

            // Dark overlay shown whenever disconnected/failed so user never stares at a blank white ActiveX box
            _overlayPanel = new Panel
            {
                Dock = DockStyle.Fill,
                BackColor = Color.FromArgb(14, 20, 34),
                Visible = false,
            };
            _overlayCard = new Panel
            {
                Size = new Size(560, 210),
                BackColor = Color.FromArgb(20, 30, 50),
                Padding = new Padding(24, 20, 24, 20),
            };
            _overlayTitle = new Label
            {
                AutoSize = false,
                Bounds = new Rectangle(24, 20, 512, 30),
                Font = new Font("Microsoft YaHei UI", 12.5f, FontStyle.Bold),
                ForeColor = Color.FromArgb(248, 250, 252),
                TextAlign = ContentAlignment.MiddleCenter,
                Text = "后台子会话未连接",
            };
            _overlayDetail = new Label
            {
                AutoSize = false,
                Bounds = new Rectangle(24, 58, 512, 74),
                Font = new Font("Microsoft YaHei UI", 9.2f, FontStyle.Regular),
                ForeColor = Color.FromArgb(203, 213, 225),
                TextAlign = ContentAlignment.MiddleCenter,
                Text = "请点击下方按钮重试连接，或直接输入当前 Windows 账号密码登录。",
            };
            _retryBtn = new Button
            {
                Text = "重新连接",
                Bounds = new Rectangle(118, 146, 130, 36),
                FlatStyle = FlatStyle.Flat,
                BackColor = Color.FromArgb(37, 99, 235),
                ForeColor = Color.White,
                Font = new Font("Microsoft YaHei UI", 9.2f, FontStyle.Bold),
                Cursor = Cursors.Hand,
                FlatAppearance = { BorderSize = 0 },
            };
            _retryBtn.Click += (s, e) => BeginConnect(null, null, null);

            _credRetryBtn = new Button
            {
                Text = "输入账号密码重连",
                Bounds = new Rectangle(268, 146, 174, 36),
                FlatStyle = FlatStyle.Flat,
                BackColor = Color.FromArgb(15, 118, 110),
                ForeColor = Color.White,
                Font = new Font("Microsoft YaHei UI", 9.2f, FontStyle.Bold),
                Cursor = Cursors.Hand,
                FlatAppearance = { BorderSize = 0 },
            };
            _credRetryBtn.Click += (s, e) => PromptCredentialsAndReconnect();

            _overlayCard.Controls.Add(_overlayTitle);
            _overlayCard.Controls.Add(_overlayDetail);
            _overlayCard.Controls.Add(_retryBtn);
            _overlayCard.Controls.Add(_credRetryBtn);
            _overlayPanel.Controls.Add(_overlayCard);
            _overlayPanel.Resize += (s, e) => CenterOverlayCard();

            this.Controls.Add(_overlayPanel);
            this.Controls.Add(_rdp);
            this.Controls.Add(_topBar);

            _kbHookProc = KeyboardHookCallback;

            _pollTimer = new Timer { Interval = 350 };
            _pollTimer.Tick += (s, e) => OnPollTick();

            this.Shown += (s, e) =>
            {
                TryApplyDarkTitlebar();
                InstallKeyboardHook();
                BeginConnect(null, null, null);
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
                UninstallKeyboardHook();
                try
                {
                    if (_fsBar != null && !_fsBar.IsDisposed)
                    {
                        _fsBar.Hide();
                        _fsBar.Dispose();
                    }
                }
                catch { }
                try
                {
                    _trayIcon.Visible = false;
                    _trayIcon.Dispose();
                }
                catch { }
                try
                {
                    _rdp.DetachEvents();
                }
                catch { }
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
            bool narrow = this.ClientSize.Width < 740;
            _fullscreenBtn.Visible = !narrow;
            _statusLabel.Visible = !narrow;
            _popAptoolsBtn.Width = narrow ? 76 : 90;
            _stopTasksBtn.Width = narrow ? 58 : 68;
            _cursorBtn.Width = narrow ? 58 : 74;
            _readonlyBtn.Width = narrow ? 42 : 52;
            _pipBtn.Width = narrow ? 42 : 52;
            _topmostBtn.Width = narrow ? 44 : 56;
            _backgroundBtn.Width = narrow ? 48 : 58;
            _disconnectBtn.Width = narrow ? 42 : 52;
        }

        private void UpdatePollInterval()
        {
            if (_pollTimer == null) return;
            int desired = _isBackground
                ? 800
                : (_isFullScreen ? 120 : 350);
            if (_pollTimer.Interval != desired)
            {
                _pollTimer.Interval = desired;
            }
        }

        private static void SetHostPriority(bool low)
        {
            try
            {
                using (var proc = Process.GetCurrentProcess())
                {
                    proc.PriorityClass = low
                        ? ProcessPriorityClass.BelowNormal
                        : ProcessPriorityClass.Normal;
                }
            }
            catch { }
        }

        private void SetBackgroundState(bool toBackground)
        {
            if (_isBackground == toBackground) return;
            if (toBackground)
            {
                if (_isFullScreen)
                {
                    SetFullScreenState(false);
                }
                _preBgWindowState = this.WindowState;
                if (this.WindowState == FormWindowState.Maximized || this.WindowState == FormWindowState.Minimized)
                {
                    this.WindowState = FormWindowState.Normal;
                }
                _preBgBounds = this.Bounds;
                _preBgTopMost = _isTopMost;
                _isBackground = true;

                // Pure Win32 style swap (NEVER touch Form.ShowInTaskbar, which calls RecreateHandle()
                // and disconnects the MsRdpClient9 ActiveX!). Keeping the window visible & non-minimized
                // at alpha=0 + click-through + toolwindow ensures mstscax NEVER suppresses child DWM
                // rendering, while shrinking the hidden host surface to 160x90 slashes host SmartSizing CPU.
                this.TopMost = false;
                try
                {
                    ShowWindow(this.Handle, SW_HIDE);
                    int ex = GetWindowLong(this.Handle, GWL_EXSTYLE);
                    ex &= ~WS_EX_APPWINDOW;
                    ex |= WS_EX_TOOLWINDOW | WS_EX_TRANSPARENT | WS_EX_NOACTIVATE | WS_EX_LAYERED;
                    SetWindowLong(this.Handle, GWL_EXSTYLE, ex);
                    SetLayeredWindowAttributes(this.Handle, 0, 0, LWA_ALPHA);
                    SetWindowPos(
                        this.Handle,
                        HWND_BOTTOM,
                        0, 0, 160, 90,
                        SWP_NOMOVE | SWP_NOACTIVATE | SWP_FRAMECHANGED);
                    ShowWindow(this.Handle, SW_SHOWNOACTIVATE);
                }
                catch { }
                SetHostPriority(true);
                UpdatePollInterval();

                _trayIcon.Text = _childSessionId > 0
                    ? string.Format("APtools 子会话 #{0}（后台运行中，点击切回前台）", _childSessionId)
                    : "APtools 后台子会话（点击切回前台）";
                _trayIcon.Visible = true;
                if (!_shownBgTip)
                {
                    _shownBgTip = true;
                    try
                    {
                        _trayIcon.ShowBalloonTip(
                            2200,
                            "子会话已切入后台",
                            "游戏与自动任务继续全速运行，已启用后台省 CPU 模式，点击托盘图标即可恢复窗口。",
                            ToolTipIcon.Info);
                    }
                    catch { }
                }
                WriteStatus(true, "后台运行中", true);
            }
            else
            {
                _isBackground = false;
                SetHostPriority(false);
                UpdatePollInterval();
                try { _trayIcon.Visible = false; } catch { }
                try
                {
                    ShowWindow(this.Handle, SW_HIDE);
                    int ex = GetWindowLong(this.Handle, GWL_EXSTYLE);
                    ex &= ~(WS_EX_TOOLWINDOW | WS_EX_TRANSPARENT | WS_EX_NOACTIVATE | WS_EX_LAYERED);
                    ex |= WS_EX_APPWINDOW;
                    SetWindowLong(this.Handle, GWL_EXSTYLE, ex);
                    SetWindowPos(
                        this.Handle,
                        IntPtr.Zero,
                        0, 0, 0, 0,
                        SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_FRAMECHANGED);
                    ShowWindow(this.Handle, SW_SHOW);
                }
                catch { }

                if (_preBgBounds != Rectangle.Empty)
                {
                    this.Bounds = _preBgBounds;
                }
                if (_preBgWindowState == FormWindowState.Maximized)
                {
                    this.WindowState = FormWindowState.Maximized;
                }
                ApplyTopMostState(_preBgTopMost);
                ShowWindow(this.Handle, SW_RESTORE);
                SetForegroundWindow(this.Handle);
                UpdateCompactToolbar();
                WriteStatus(true, _connected ? "运行中" : "连接中");
            }
        }

        private void ToggleBackground()
        {
            SetBackgroundState(!_isBackground);
        }

        private void InstallKeyboardHook()
        {
            if (_kbHook != IntPtr.Zero) return;
            try
            {
                using (var proc = Process.GetCurrentProcess())
                using (var mod = proc.MainModule)
                {
                    IntPtr hMod = mod != null ? GetModuleHandle(mod.ModuleName) : IntPtr.Zero;
                    _kbHook = SetWindowsHookEx(WH_KEYBOARD_LL, _kbHookProc, hMod, 0);
                }
            }
            catch { }
        }

        private void UninstallKeyboardHook()
        {
            if (_kbHook == IntPtr.Zero) return;
            try { UnhookWindowsHookEx(_kbHook); } catch { }
            _kbHook = IntPtr.Zero;
        }

        private bool IsHostForeground()
        {
            try
            {
                IntPtr fg = GetForegroundWindow();
                if (fg == IntPtr.Zero) return false;
                uint fgPid = 0;
                GetWindowThreadProcessId(fg, out fgPid);
                return fgPid == (uint)Process.GetCurrentProcess().Id;
            }
            catch
            {
                return false;
            }
        }

        private IntPtr KeyboardHookCallback(int nCode, IntPtr wParam, IntPtr lParam)
        {
            if (nCode >= 0 && _isFullScreen && !_isBackground)
            {
                int msg = wParam.ToInt32();
                if (msg == WM_KEYDOWN || msg == WM_SYSKEYDOWN)
                {
                    int vkCode = Marshal.ReadInt32(lParam);
                    if (vkCode == VK_ESCAPE && IsHostForeground())
                    {
                        try
                        {
                            this.BeginInvoke(new Action(() => SetFullScreenState(false)));
                        }
                        catch { }
                        return (IntPtr)1;
                    }
                }
            }
            return CallNextHookEx(_kbHook, nCode, wParam, lParam);
        }

        private void PositionFullscreenBar()
        {
            if (!_isFullScreen || _fsBar == null || _fsBar.IsDisposed) return;
            var scr = Screen.FromControl(this).Bounds;
            _fsBar.Bounds = new Rectangle(scr.Left, scr.Top, scr.Width, 38);
            if (_fsBar.Visible)
            {
                _fsBar.TopMost = true;
            }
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
            if (_fsRoBtn != null && !_fsRoBtn.IsDisposed)
            {
                _fsRoBtn.Text = _isReadOnly ? "只读中" : "只读";
                _fsRoBtn.BackColor = _readonlyBtn.BackColor;
            }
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
                _fsHintUntil = DateTime.UtcNow.AddSeconds(2.4);
                PositionFullscreenBar();
                if (!_fsBar.Visible) _fsBar.Show();
                _fsBar.TopMost = true;
            }
            else
            {
                _fsHintUntil = DateTime.MinValue;
                if (_fsBar != null && !_fsBar.IsDisposed && _fsBar.Visible)
                {
                    _fsBar.Hide();
                }
                this.FormBorderStyle = FormBorderStyle.Sizable;
                _topBar.Visible = true;
                if (_normalBounds != Rectangle.Empty)
                {
                    this.Bounds = _normalBounds;
                }
                this.WindowState = _preFsWindowState;
            }
            UpdatePollInterval();
            WriteStatus(true, CurrentStateText(), true);
        }

        private void ToggleFullScreen()
        {
            SetFullScreenState(!_isFullScreen);
        }

        private void LogoffPreview(Button btn)
        {
            uint sid;
            if (!WTSGetChildSessionId(out sid) || sid == 0 || sid == uint.MaxValue ||
                (_childSessionId != 0 && _childSessionId != sid) ||
                (_childSessionId == 0 && !_connected))
            {
                _statusLabel.Text = "未确认当前子会话，已取消注销";
                return;
            }
            RunManagerAction("logoff --expected-sid " + sid, btn, "注销中");
        }

        private void RunManagerAction(string action, Button btn, string feedbackLabel)
        {
            if (string.IsNullOrEmpty(_pythonExe) || string.IsNullOrEmpty(_managerScript))
            {
                return;
            }
            // Debounce rapid double-clicks so overlapping schtasks never race
            if (!action.StartsWith("logoff ") && (DateTime.UtcNow - _lastActionAt).TotalMilliseconds < 1100)
            {
                return;
            }
            _lastActionAt = DateTime.UtcNow;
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
                if (action.StartsWith("logoff "))
                {
                    var proc = new Process { StartInfo = psi, EnableRaisingEvents = true };
                    btn.Enabled = false;
                    proc.Exited += (sender, args) =>
                    {
                        bool failed = proc.ExitCode != 0;
                        proc.Dispose();
                        if (failed && !IsDisposed && IsHandleCreated)
                        {
                            try {
                                BeginInvoke((Action)(() => {
                                    btn.Enabled = true;
                                    btn.Text = "结束运行";
                                    _lastError = "子会话注销失败，请检查连接状态和权限";
                                    _statusLabel.Text = _lastError;
                                }));
                            } catch (InvalidOperationException) { }
                        }
                    };
                    try { proc.Start(); }
                    catch { btn.Enabled = true; proc.Dispose(); throw; }
                    btn.Text = feedbackLabel;
                    return;
                }
                Process.Start(psi);

                if (btn != null && !string.IsNullOrEmpty(feedbackLabel))
                {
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
            }
            catch (Exception ex)
            {
                _lastError = "操作失败：" + ex.Message;
            }
        }

        private static string FormatDisconnectReason(int discReason)
        {
            if (discReason == 1 || discReason == 2 || discReason == 3)
            {
                return "";
            }
            if (discReason == 2055 || discReason == 2825 || discReason == 3847)
            {
                return string.Format(
                    "凭据校验未通过（错误码 {0}）：微软账户请先在 APtools 点击「同步微软密码缓存」并「清除旧凭据」后重连",
                    discReason);
            }
            if (discReason == 516)
            {
                return "本地 RDP 通道连接被拒（错误码 516）：请先执行「一键修复环境」，如首次修改策略需重启电脑";
            }
            if (discReason == 1028 || discReason == 2308)
            {
                return string.Format("连接被断开（错误码 {0}）：无密码本地账户请先点击「一键允许无密码连接」或设置开机密码", discReason);
            }
            return string.Format("子会话连接断开（错误码 {0}），请在 APtools「环境检测与修复」检查后重试", discReason);
        }

        private string CurrentStateText()
        {
            if (_isBackground) return "后台运行中";
            if (_connected) return "运行中";
            if (_hasDisconnected) return string.IsNullOrEmpty(_lastError) ? "未连接" : "连接断开";
            return "连接中";
        }

        private void CenterOverlayCard()
        {
            if (_overlayPanel == null || _overlayCard == null) return;
            _overlayCard.Left = Math.Max(12, (_overlayPanel.ClientSize.Width - _overlayCard.Width) / 2);
            _overlayCard.Top = Math.Max(12, (_overlayPanel.ClientSize.Height - _overlayCard.Height) / 2);
        }

        private void ShowDisconnectedOverlay(string title, string detail)
        {
            _overlayTitle.Text = title;
            _overlayDetail.Text = detail;
            _overlayPanel.Visible = true;
            _overlayPanel.BringToFront();
            _topBar.BringToFront();
            CenterOverlayCard();
        }

        private void HideDisconnectedOverlay()
        {
            if (_overlayPanel.Visible)
            {
                _overlayPanel.Visible = false;
            }
        }

        private static bool SaveLoopbackCredential(string fullUserName, string password)
        {
            if (string.IsNullOrEmpty(fullUserName) || string.IsNullOrEmpty(password)) return false;
            byte[] pwBytes = Encoding.Unicode.GetBytes(password);
            IntPtr blob = Marshal.AllocCoTaskMem(pwBytes.Length);
            try
            {
                Marshal.Copy(pwBytes, 0, blob, pwBytes.Length);
                var cred = new CREDENTIAL
                {
                    Flags = 0,
                    Type = CRED_TYPE_DOMAIN_PASSWORD,
                    TargetName = "TERMSRV/localhost",
                    Comment = "APtools Child Session",
                    CredentialBlobSize = (uint)pwBytes.Length,
                    CredentialBlob = blob,
                    Persist = CRED_PERSIST_ENTERPRISE,
                    AttributeCount = 0,
                    Attributes = IntPtr.Zero,
                    TargetAlias = null,
                    UserName = fullUserName,
                };
                if (CredWriteW(ref cred, 0)) return true;
                cred.Persist = CRED_PERSIST_LOCAL_MACHINE;
                return CredWriteW(ref cred, 0);
            }
            catch
            {
                return false;
            }
            finally
            {
                Array.Clear(pwBytes, 0, pwBytes.Length);
                for (int i = 0; i < pwBytes.Length; i++) Marshal.WriteByte(blob, i, 0);
                Marshal.FreeCoTaskMem(blob);
            }
        }

        private void PromptCredentialsAndReconnect()
        {
            IntPtr inBuf = IntPtr.Zero;
            uint inBufSize = 0;
            IntPtr outBuf = IntPtr.Zero;
            uint outBufSize = 0;
            try
            {
                if (!string.IsNullOrEmpty(_userName))
                {
                    uint needed = 0;
                    CredPackAuthenticationBufferW(0, _userName, "", IntPtr.Zero, ref needed);
                    if (needed > 0)
                    {
                        inBuf = Marshal.AllocCoTaskMem((int)needed);
                        inBufSize = needed;
                        if (!CredPackAuthenticationBufferW(0, _userName, "", inBuf, ref inBufSize))
                        {
                            Marshal.FreeCoTaskMem(inBuf);
                            inBuf = IntPtr.Zero;
                            inBufSize = 0;
                        }
                    }
                }

                var info = new CREDUI_INFO
                {
                    cbSize = Marshal.SizeOf(typeof(CREDUI_INFO)),
                    hwndParent = this.Handle,
                    pszCaptionText = "APtools 后台子会话登录",
                    pszMessageText = string.IsNullOrEmpty(_userName)
                        ? "请输入当前 Windows 账户密码（微软账户请填微软账户密码，而非 PIN）"
                        : string.Format("请输入账户 {0} 的登录密码（微软账户请填微软密码，而非 PIN）", _userName),
                    hbmBanner = IntPtr.Zero,
                };

                uint authPkg = 0;
                bool save = true;
                uint rc = CredUIPromptForWindowsCredentialsW(
                    ref info,
                    0,
                    ref authPkg,
                    inBuf,
                    inBufSize,
                    out outBuf,
                    out outBufSize,
                    ref save,
                    CREDUIWIN_GENERIC | CREDUIWIN_CHECKBOX);

                if (rc != 0 || outBuf == IntPtr.Zero || outBufSize == 0)
                {
                    return;
                }

                uint userLen = 512;
                uint domLen = 512;
                uint pwLen = 512;
                var userSb = new StringBuilder((int)userLen);
                var domSb = new StringBuilder((int)domLen);
                var pwSb = new StringBuilder((int)pwLen);
                if (!CredUnPackAuthenticationBufferW(
                    0,
                    outBuf,
                    outBufSize,
                    userSb,
                    ref userLen,
                    domSb,
                    ref domLen,
                    pwSb,
                    ref pwLen))
                {
                    return;
                }

                string rawUser = userSb.ToString().Trim();
                string domain = domSb.ToString().Trim();
                string password = pwSb.ToString();
                if (string.IsNullOrEmpty(domain) && rawUser.Contains("\\"))
                {
                    int idx = rawUser.IndexOf('\\');
                    domain = rawUser.Substring(0, idx);
                    rawUser = rawUser.Substring(idx + 1);
                }

                if (save && !string.IsNullOrEmpty(password) && !string.IsNullOrEmpty(rawUser))
                {
                    _pendingSaveUser = string.IsNullOrEmpty(domain) ? rawUser : (domain + "\\" + rawUser);
                    _pendingSavePassword = password;
                }
                else
                {
                    _pendingSaveUser = "";
                    _pendingSavePassword = "";
                }

                BeginConnect(domain, rawUser, password);
            }
            catch (Exception ex)
            {
                _lastError = "凭据对话框打开失败：" + ex.Message;
                ShowDisconnectedOverlay("凭据输入失败", _lastError);
            }
            finally
            {
                if (inBuf != IntPtr.Zero) Marshal.FreeCoTaskMem(inBuf);
                if (outBuf != IntPtr.Zero)
                {
                    for (int i = 0; i < (int)outBufSize; i++) Marshal.WriteByte(outBuf, i, 0);
                    CoTaskMemFree(outBuf);
                }
            }
        }

        private void HandleRdpConnected()
        {
            _connected = true;
            _hasDisconnected = false;
            _lastError = "";
            HideDisconnectedOverlay();
            if (!string.IsNullOrEmpty(_pendingSaveUser) && !string.IsNullOrEmpty(_pendingSavePassword))
            {
                SaveLoopbackCredential(_pendingSaveUser, _pendingSavePassword);
                _pendingSaveUser = "";
                _pendingSavePassword = "";
            }
            WriteStatus(true, CurrentStateText());
        }

        private void HandleRdpDisconnected(int discReason)
        {
            _connected = false;
            _hasDisconnected = true;
            _pendingSaveUser = "";
            _pendingSavePassword = "";
            string msg = FormatDisconnectReason(discReason);
            if (!string.IsNullOrEmpty(msg))
            {
                _lastError = msg;
                _statusLabel.ForeColor = Color.FromArgb(248, 113, 113);
                _statusLabel.Text = msg;
                ShowDisconnectedOverlay("子会话连接已断开", msg);
                WriteStatus(true, "连接断开");
            }
            else
            {
                _statusLabel.ForeColor = Color.FromArgb(251, 191, 36);
                _statusLabel.Text = "未连接";
                ShowDisconnectedOverlay(
                    "后台子会话未连接",
                    "连接已结束或登录窗口被取消。可点击「重新连接」或「输入账号密码重连」。");
                WriteStatus(true, "未连接");
            }
        }

        private void BeginConnect(string domain, string userName, string password)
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
                if ((short)ocx.Connected != 0)
                {
                    return;
                }

                _hasDisconnected = false;
                _lastError = "";
                _connectStartedAt = DateTime.UtcNow;
                HideDisconnectedOverlay();
                _statusLabel.ForeColor = Color.FromArgb(148, 210, 255);
                _statusLabel.Text = string.Format("正在连接子会话 ({0}×{1})...", _rdpWidth, _rdpHeight);

                if (_eventSink == null)
                {
                    _eventSink = new RdpEventSink(
                        () =>
                        {
                            if (!this.IsDisposed)
                            {
                                try { this.BeginInvoke((Action)(() => HandleRdpConnected())); } catch { }
                            }
                        },
                        code =>
                        {
                            if (!this.IsDisposed)
                            {
                                try { this.BeginInvoke((Action)(() => HandleRdpDisconnected(code))); } catch { }
                            }
                        },
                        errCode =>
                        {
                            if (!this.IsDisposed)
                            {
                                try
                                {
                                    this.BeginInvoke((Action)(() =>
                                    {
                                        _connected = false;
                                        _hasDisconnected = true;
                                        _lastError = string.Format("RDP 控件致命错误 ({0})", errCode);
                                        _statusLabel.ForeColor = Color.FromArgb(248, 113, 113);
                                        _statusLabel.Text = _lastError;
                                        ShowDisconnectedOverlay("子会话连接失败", _lastError);
                                        WriteStatus(true, "连接失败");
                                    }));
                                }
                                catch { }
                            }
                        });
                    _rdp.AttachEvents(_eventSink);
                }

                // Enable Child Session loopback BEFORE setting Server/AdvancedSettings (matching OK-Manager).
                // IMPORTANT: NEVER set ocx.UserName without ClearTextPassword, or mstscax silently
                // attempts an empty-password login and disconnects to a blank white surface.
                IMsRdpExtendedSettings ext = ocx as IMsRdpExtendedSettings;
                if (ext == null)
                {
                    throw new InvalidOperationException("当前系统不支持 IMsRdpExtendedSettings 子会话接口");
                }

                object flag = true;
                ext.put_Property("ConnectToChildSession", ref flag);

                ocx.Server = "localhost";
                bool hasExplicitCred = !string.IsNullOrEmpty(userName) && !string.IsNullOrEmpty(password);
                bool clearPriorExplicitCred = !hasExplicitCred && _usedExplicitCreds;
                if (hasExplicitCred)
                {
                    _usedExplicitCreds = true;
                    try { ocx.Domain = domain ?? ""; } catch { }
                    try { ocx.UserName = userName; } catch { }
                }
                else if (clearPriorExplicitCred)
                {
                    _usedExplicitCreds = false;
                    try { ocx.Domain = ""; } catch { }
                    try { ocx.UserName = ""; } catch { }
                }

                ocx.DesktopWidth = _rdpWidth;
                ocx.DesktopHeight = _rdpHeight;
                ocx.ColorDepth = 32;

                try
                {
                    dynamic adv = ocx.AdvancedSettings9;
                    adv.SmartSizing = true;
                    adv.EnableCredSspSupport = true;
                    try { adv.AuthenticationLevel = 0u; } catch { }
                    adv.RedirectDrives = false;
                    adv.RedirectPrinters = false;
                    try { adv.RedirectSmartCards = false; } catch { }
                    try { adv.RedirectPorts = false; } catch { }
                    try { adv.RedirectPOSDevices = false; } catch { }
                    adv.RedirectClipboard = true;
                    adv.AudioRedirectionMode = _audioMode;
                    adv.DisplayConnectionBar = false;
                    try { adv.BandwidthDetection = false; adv.NetworkConnectionType = 6u; } catch { }
                    try { adv.BitmapPersistence = 0; } catch { }
                    // Disable wallpaper/window-drag/menu-animations/cursor-shadow in child session RDP
                    // to reduce TermService/DWM encoding CPU while keeping desktop composition intact.
                    try { adv.PerformanceFlags = 0x01 | 0x02 | 0x04 | 0x20; } catch { }
                    try { adv.EnableAutoReconnect = false; } catch { }
                    try { adv.GrabFocusOnConnect = false; } catch { }
                    try { adv.EnableWindowsKey = 1; } catch { }
                    try { adv.RelativeMouseMode = false; } catch { }
                    if (hasExplicitCred)
                    {
                        try { adv.ClearTextPassword = password; } catch { }
                    }
                    else if (clearPriorExplicitCred)
                    {
                        try { adv.ClearTextPassword = ""; } catch { }
                    }
                }
                catch { }

                ocx.Connect();
                WriteStatus(true, "正在建立子会话连接...");
            }
            catch (Exception ex)
            {
                _connected = false;
                _hasDisconnected = true;
                _lastError = ex.Message;
                _statusLabel.ForeColor = Color.FromArgb(248, 113, 113);
                _statusLabel.Text = "连接失败：" + ex.Message;
                ShowDisconnectedOverlay("子会话连接失败", ex.Message);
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

        private void OnPollTick()
        {
            try
            {
                // Fullscreen top-edge hover bar (independent TopMost Form, responds anywhere along top edge)
                if (_isFullScreen && !_isBackground && _fsBar != null && !_fsBar.IsDisposed)
                {
                    var scr = Screen.FromControl(this).Bounds;
                    var mp = Control.MousePosition;
                    bool inScreenX = mp.X >= scr.Left && mp.X <= scr.Right;
                    bool nearTop = inScreenX && mp.Y >= scr.Top && mp.Y <= scr.Top + (_fsBar.Visible ? 56 : 14);
                    bool keepInitialHint = DateTime.UtcNow < _fsHintUntil;
                    bool wantShow = (nearTop && (IsHostForeground() || _fsBar.Visible)) || keepInitialHint;
                    if (_fsBar.Visible != wantShow)
                    {
                        if (wantShow)
                        {
                            PositionFullscreenBar();
                            _fsBar.Show();
                            _fsBar.TopMost = true;
                        }
                        else
                        {
                            _fsBar.Hide();
                        }
                    }
                }

                ProcessPendingCommand();

                // Adaptive status/WTS poll interval: faster while connecting, relaxed once steady/background
                DateTime utcNow = DateTime.UtcNow;
                double pollGapMs = !_connected && !_hasDisconnected
                    ? 400.0
                    : (_isBackground ? 2400.0 : 1200.0);
                if ((utcNow - _lastWtsPollAt).TotalMilliseconds < pollGapMs) return;
                _lastWtsPollAt = utcNow;

                if (_hasDisconnected && !_connected)
                {
                    WriteStatus(true, CurrentStateText(), false);
                    return;
                }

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
                    _hasDisconnected = false;
                    HideDisconnectedOverlay();
                    _statusLabel.ForeColor = _isReadOnly
                        ? Color.FromArgb(251, 191, 36)
                        : Color.FromArgb(52, 211, 153);
                    _statusLabel.Text = _isReadOnly
                        ? string.Format("#{0} · 只读", _childSessionId)
                        : string.Format("#{0} · {1}×{2}", _childSessionId, _rdpWidth, _rdpHeight);
                }
                else if (connState == 2)
                {
                    _statusLabel.ForeColor = Color.FromArgb(251, 191, 36);
                    _statusLabel.Text = string.Format("登录中 ({0}×{1})...", _rdpWidth, _rdpHeight);
                }
                else
                {
                    if (!_hasDisconnected
                        && _connectStartedAt != DateTime.MinValue
                        && (utcNow - _connectStartedAt).TotalSeconds > 2.5)
                    {
                        _hasDisconnected = true;
                        ShowDisconnectedOverlay(
                            "后台子会话未连接",
                            string.IsNullOrEmpty(_lastError)
                                ? "连接尚未建立或已被系统断开。可点击「重新连接」或「输入账号密码重连」。"
                                : _lastError);
                    }
                    if (string.IsNullOrEmpty(_lastError))
                    {
                        _statusLabel.ForeColor = Color.FromArgb(251, 191, 36);
                        _statusLabel.Text = "未连接";
                    }
                }

                WriteStatus(true, CurrentStateText(), false);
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
            else if (cmd == "background")
            {
                ToggleBackground();
            }
            else if (cmd == "background_on" || cmd == "hide")
            {
                SetBackgroundState(true);
            }
            else if (cmd == "background_off" || cmd == "show")
            {
                SetBackgroundState(false);
            }
            else if (cmd == "focus")
            {
                if (_isBackground) SetBackgroundState(false);
                ShowWindow(this.Handle, 9); // SW_RESTORE
                SetForegroundWindow(this.Handle);
            }
            else if (cmd == "pip")
            {
                if (_isBackground) SetBackgroundState(false);
                TogglePip();
            }
            else if (cmd == "pip_on")
            {
                if (_isBackground) SetBackgroundState(false);
                SetPipState(true);
            }
            else if (cmd == "pip_off")
            {
                if (_isBackground) SetBackgroundState(false);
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
                if (_isBackground) SetBackgroundState(false);
                ToggleFullScreen();
            }
            else if (cmd == "fullscreen_on")
            {
                if (_isBackground) SetBackgroundState(false);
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

        private void WriteStatus(bool running, string stateText, bool force = true)
        {
            if (string.IsNullOrEmpty(_statusFile)) return;
            try
            {
                string fingerprint = string.Format(
                    "{0}|{1}|{2}|{3}|{4}|{5}|{6}|{7}|{8}|{9}",
                    running, _connected, _childSessionId, _isPip, _isTopMost,
                    _isReadOnly, _isFullScreen, _isBackground, stateText, _lastError);
                DateTime utcNow = DateTime.UtcNow;
                if (!force && fingerprint == _lastStatusFingerprint && (utcNow - _lastStatusWriteAt).TotalSeconds < 5.0)
                {
                    return;
                }
                _lastStatusFingerprint = fingerprint;
                _lastStatusWriteAt = utcNow;
                string dir = Path.GetDirectoryName(_statusFile);
                if (!string.IsNullOrEmpty(dir)) Directory.CreateDirectory(dir);
                string json = string.Format(
                    "{{\"running\":{0},\"connected\":{1},\"sessionId\":{2},\"pid\":{3},\"hwnd\":{4},\"width\":{5},\"height\":{6},\"pip\":{7},\"topmost\":{8},\"readonly\":{9},\"fullscreen\":{10},\"background\":{11},\"state\":\"{12}\",\"error\":\"{13}\",\"updatedAt\":{14}}}",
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
                    _isBackground ? "true" : "false",
                    Esc(stateText),
                    Esc(_lastError),
                    DateTimeOffset.UtcNow.ToUnixTimeSeconds());
                File.WriteAllText(_statusFile, json, new UTF8Encoding(false));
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
            string userName = "";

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
                else if (a == "--username" && i + 1 < args.Length) userName = args[++i];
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
                aptoolsExe,
                userName));
        }
    }
}
