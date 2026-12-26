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
        private readonly Timer _pollTimer;
        private readonly NotifyIcon _trayIcon;
        private readonly LowLevelKeyboardProc _kbHookProc;
        private IntPtr _kbHook = IntPtr.Zero;
        private DateTime _fsHintUntil = DateTime.MinValue;
        private DateTime _lastActionAt = DateTime.MinValue;

        private bool _isPip = false;
        private bool _isTopMost = false;
        private bool _isReadOnly = false;
        private bool _isFullScreen = false;
        private bool _isBackground = false;
        private bool _connected = false;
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
            _stopTasksBtn.Click += (s, e) => RunManagerAction("stop_tasks", _stopTasksBtn, "已停止");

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
                trayMenu.Items.Add("结束后台任务", null, (s, e) => RunManagerAction("stop_tasks", null, ""));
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
            fsStopBtn.Click += (s, e) => RunManagerAction("stop_tasks", fsStopBtn, "已停止");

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

            this.Controls.Add(_rdp);
            this.Controls.Add(_topBar);

            _kbHookProc = KeyboardHookCallback;

            _pollTimer = new Timer { Interval = 100 };
            _pollTimer.Tick += (s, e) => OnPollTick();

            this.Shown += (s, e) =>
            {
                TryApplyDarkTitlebar();
                InstallKeyboardHook();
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
                // at alpha=0 + click-through + toolwindow ensures mstscax NEVER suppresses rendering.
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
                        0, 0, 0, 0,
                        SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_FRAMECHANGED);
                    ShowWindow(this.Handle, SW_SHOWNOACTIVATE);
                }
                catch { }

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
                            "游戏与自动任务继续全速运行，点击托盘图标或 APtools「切回前台」即可恢复窗口。",
                            ToolTipIcon.Info);
                    }
                    catch { }
                }
                WriteStatus(true, "后台运行中");
            }
            else
            {
                _isBackground = false;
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
            // Debounce rapid double-clicks so overlapping schtasks never race
            if ((DateTime.UtcNow - _lastActionAt).TotalMilliseconds < 1100)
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
                    try { adv.BitmapPeristence = 0; } catch { }
                    try { adv.EnableWindowsKey = 1; } catch { }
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

                _tickCount++;
                if (_tickCount % 5 != 0) return; // Update status & WTS every 500ms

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

                WriteStatus(true, _isBackground ? "后台运行中" : (_connected ? "运行中" : "连接中"));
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

        private void WriteStatus(bool running, string stateText)
        {
            if (string.IsNullOrEmpty(_statusFile)) return;
            try
            {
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
