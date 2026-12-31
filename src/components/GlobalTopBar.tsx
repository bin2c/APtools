import { useEffect, useRef, useState } from "react";
import {
  Check,
  ChevronDown,
  Eye,
  FolderOpen,
  Gamepad2,
  Minus,
  Moon,
  PanelLeftClose,
  PanelLeftOpen,
  Pause,
  Pencil,
  Pin,
  PinOff,
  Play,
  Plus,
  RefreshCw,
  Search,
  Square,
  Sun,
  Trash2,
  UserCheck,
  Volume2,
  VolumeX,
  X,
} from "lucide-react";
import { version as appVersion } from "../../package.json";
import { nativeBridge } from "@/services/nativeBridge";
import { useAppStore } from "@/stores/useAppStore";

export function GlobalTopBar() {
  const settings = useAppStore((s) => s.settings);
  const sidebarCollapsed = useAppStore((s) => s.sidebarCollapsed);
  const toggleSidebar = useAppStore((s) => s.toggleSidebar);
  const sidebarLabel = sidebarCollapsed ? "展开侧边栏" : "收起侧边栏";
  const updateSettings = useAppStore((s) => s.updateSettings);
  const availableWindows = useAppStore((s) => s.availableWindows);
  const loadingWindows = useAppStore((s) => s.loadingWindows);
  const boundWindow = useAppStore((s) => s.boundWindow);
  const refreshWindows = useAppStore((s) => s.refreshWindows);
  const bindWindow = useAppStore((s) => s.bindWindow);
  const starMonitor = useAppStore((s) => s.starMonitor);
  const toggleStarMonitor = useAppStore((s) => s.toggleStarMonitor);
  const triggerStarTestAlert = useAppStore((s) => s.triggerStarTestAlert);
  const acknowledgeStarAlert = useAppStore((s) => s.acknowledgeStarAlert);
  const updateStarTodayCount = useAppStore((s) => s.updateStarTodayCount);
  const availableLaunchers = useAppStore((s) => s.availableLaunchers);
  const loadingLaunchers = useAppStore((s) => s.loadingLaunchers);
  const refreshLaunchers = useAppStore((s) => s.refreshLaunchers);
  const launchGame = useAppStore((s) => s.launchGame);
  const focusGameWindow = useAppStore((s) => s.focusGameWindow);
  const browseCustomLauncher = useAppStore((s) => s.browseCustomLauncher);
  const accounts = useAppStore((s) => s.accounts);
  const loadingAccounts = useAppStore((s) => s.loadingAccounts);
  const refreshAccounts = useAppStore((s) => s.refreshAccounts);
  const switchAccount = useAppStore((s) => s.switchAccount);
  const renameAccount = useAppStore((s) => s.renameAccount);
  const deleteAccount = useAppStore((s) => s.deleteAccount);
  const notify = useAppStore((s) => s.notify);
  const pauseAllTasks = useAppStore((s) => s.pauseAllTasks);
  const setCommandPaletteOpen = useAppStore((s) => s.setCommandPaletteOpen);
  const [pausingTasks, setPausingTasks] = useState(false);

  const pauseTasks = async () => {
    setPausingTasks(true);
    try {
      const paused = await pauseAllTasks();
      if (paused.length === 0) notify("当前没有正在运行的自动任务");
    } catch (error) {
      notify(`暂停自动任务失败：${String(error)}`);
    } finally {
      setPausingTasks(false);
    }
  };
  const closeDialog = useRef<HTMLDialogElement>(null);
  const [rememberClose, setRememberClose] = useState(false);
  const [closing, setClosing] = useState(false);
  const chooseClose = async (toTray: boolean, remember = false) => {
    if (closing) return;
    setClosing(true);
    try {
      if (remember) {
        await updateSettings({ closeToTray: toTray, rememberCloseChoice: true });
        const saved = useAppStore.getState().settings;
        if (!saved.rememberCloseChoice || saved.closeToTray !== toTray) return;
      }
      closeDialog.current?.close();
      await nativeBridge.chooseClose(toTray);
    } catch (err) {
      notify("关闭失败，" + String(err));
    } finally {
      setClosing(false);
    }
  };
  const closeLabel = !settings.rememberCloseChoice ? "关闭应用" : settings.closeToTray ? "最小化到托盘" : "完全退出";

  const [windowMenuOpen, setWindowMenuOpen] = useState(false);
  const [includeAllWindows, setIncludeAllWindows] = useState(false);
  const [accountMenuOpen, setAccountMenuOpen] = useState(false);
  const [opacityMenuOpen, setOpacityMenuOpen] = useState(false);
  const [starCountMenuOpen, setStarCountMenuOpen] = useState(false);
  const [launcherMenuOpen, setLauncherMenuOpen] = useState(false);
  const [starCountDraft, setStarCountDraft] = useState("0");
  const [customPathDraft, setCustomPathDraft] = useState("");
  const [newUidDraft, setNewUidDraft] = useState("");
  const [newLabelDraft, setNewLabelDraft] = useState("");
  const [editingAccountUid, setEditingAccountUid] = useState<string | null>(null);
  const [editingLabelDraft, setEditingLabelDraft] = useState("");

  const windowBtnRef = useRef<HTMLButtonElement>(null);
  const accountBtnRef = useRef<HTMLButtonElement>(null);
  const opacityBtnRef = useRef<HTMLButtonElement>(null);
  const starCountBtnRef = useRef<HTMLButtonElement>(null);
  const launcherBtnRef = useRef<HTMLDivElement>(null);
  const [windowPopoverPos, setWindowPopoverPos] = useState<{ left: number; top: number }>({
    left: 20,
    top: 86,
  });
  const [accountPopoverPos, setAccountPopoverPos] = useState<{ left: number; top: number }>({
    left: 260,
    top: 86,
  });
  const [opacityPopoverPos, setOpacityPopoverPos] = useState<{ right: number; top: number }>({
    right: 24,
    top: 86,
  });
  const [starCountPopoverPos, setStarCountPopoverPos] = useState<{ right: number; top: number }>({
    right: 240,
    top: 86,
  });
  const [launcherPopoverPos, setLauncherPopoverPos] = useState<{ right: number; top: number }>({
    right: 16,
    top: 86,
  });

  useEffect(() => {
    const onPointerDown = (e: MouseEvent) => {
      const target = e.target as HTMLElement | null;
      if (!target) return;
      if (
        windowMenuOpen &&
        !target.closest("[data-popover='window-picker']") &&
        !windowBtnRef.current?.contains(target)
      ) {
        setWindowMenuOpen(false);
      }
      if (
        accountMenuOpen &&
        !target.closest("[data-popover='account-picker']") &&
        !accountBtnRef.current?.contains(target)
      ) {
        setAccountMenuOpen(false);
      }
      if (
        opacityMenuOpen &&
        !target.closest("[data-popover='opacity-picker']") &&
        !opacityBtnRef.current?.contains(target)
      ) {
        setOpacityMenuOpen(false);
      }
      if (
        starCountMenuOpen &&
        !target.closest("[data-popover='star-count-picker']") &&
        !starCountBtnRef.current?.contains(target)
      ) {
        setStarCountMenuOpen(false);
      }
      if (
        launcherMenuOpen &&
        !target.closest("[data-popover='launcher-picker']") &&
        !launcherBtnRef.current?.contains(target)
      ) {
        setLauncherMenuOpen(false);
      }
    };
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        setWindowMenuOpen(false);
        setAccountMenuOpen(false);
        setOpacityMenuOpen(false);
        setStarCountMenuOpen(false);
        setLauncherMenuOpen(false);
      }
    };
    window.addEventListener("mousedown", onPointerDown);
    window.addEventListener("keydown", onKeyDown);
    return () => {
      window.removeEventListener("mousedown", onPointerDown);
      window.removeEventListener("keydown", onKeyDown);
    };
  }, [windowMenuOpen, accountMenuOpen, opacityMenuOpen, starCountMenuOpen, launcherMenuOpen]);

  const openWindowMenu = () => {
    if (!windowMenuOpen) {
      const rect = windowBtnRef.current?.getBoundingClientRect();
      if (rect) {
        setWindowPopoverPos({ left: rect.left, top: rect.bottom + 8 });
      }
      void refreshWindows(includeAllWindows);
    }
    setAccountMenuOpen(false);
    setOpacityMenuOpen(false);
    setStarCountMenuOpen(false);
    setLauncherMenuOpen(false);
    setWindowMenuOpen((v) => !v);
  };

  const openAccountMenu = () => {
    if (!accountMenuOpen) {
      const rect = accountBtnRef.current?.getBoundingClientRect();
      if (rect) {
        setAccountPopoverPos({
          left: Math.min(rect.left, Math.max(16, window.innerWidth - 390)),
          top: rect.bottom + 8,
        });
      }
      void refreshAccounts();
    }
    setWindowMenuOpen(false);
    setOpacityMenuOpen(false);
    setStarCountMenuOpen(false);
    setLauncherMenuOpen(false);
    setAccountMenuOpen((v) => !v);
  };

  const openOpacityMenu = () => {
    if (!opacityMenuOpen) {
      const rect = opacityBtnRef.current?.getBoundingClientRect();
      if (rect) {
        setOpacityPopoverPos({
          right: Math.max(16, window.innerWidth - rect.right),
          top: rect.bottom + 8,
        });
      }
    }
    setWindowMenuOpen(false);
    setAccountMenuOpen(false);
    setStarCountMenuOpen(false);
    setLauncherMenuOpen(false);
    setOpacityMenuOpen((v) => !v);
  };

  const openStarCountMenu = () => {
    if (!starCountMenuOpen) {
      const rect = starCountBtnRef.current?.getBoundingClientRect();
      if (rect) {
        setStarCountPopoverPos({
          right: Math.max(16, window.innerWidth - rect.right),
          top: rect.bottom + 8,
        });
      }
      setStarCountDraft(String(starMonitor.todayCount));
    }
    setWindowMenuOpen(false);
    setAccountMenuOpen(false);
    setOpacityMenuOpen(false);
    setLauncherMenuOpen(false);
    setStarCountMenuOpen((v) => !v);
  };

  const openLauncherMenu = () => {
    if (!launcherMenuOpen) {
      const rect = launcherBtnRef.current?.getBoundingClientRect();
      if (rect) {
        setLauncherPopoverPos({
          right: Math.max(16, window.innerWidth - rect.right),
          top: rect.bottom + 8,
        });
      }
      setCustomPathDraft(settings.customLauncherPath ?? "");
      void refreshLaunchers();
    }
    setWindowMenuOpen(false);
    setAccountMenuOpen(false);
    setOpacityMenuOpen(false);
    setStarCountMenuOpen(false);
    setLauncherMenuOpen((v) => !v);
  };

  const submitStarCount = async (nextVal?: number) => {
    const parsed = nextVal ?? Number(starCountDraft);
    const safe = Number.isFinite(parsed) ? Math.max(0, Math.min(999, Math.round(parsed))) : 0;
    await updateStarTodayCount(safe);
    setStarCountMenuOpen(false);
  };

  const windowStatusColor = !boundWindow.bound
    ? "var(--text-muted)"
    : !boundWindow.isAlive
      ? "var(--danger)"
      : boundWindow.isMinimized
        ? "var(--warning)"
        : "var(--success)";

  const boundTitle = !boundWindow.bound
    ? "未绑定游戏窗口"
    : !boundWindow.isAlive
      ? "窗口已关闭"
      : boundWindow.title || boundWindow.processName || "已绑定窗口";

  const boundMeta = !boundWindow.bound
    ? "点击选择"
    : boundWindow.isMinimized
      ? "已最小化"
      : `${boundWindow.width}×${boundWindow.height}`;

  return (
    <>
      <dialog ref={closeDialog} aria-labelledby="close-title"
        className="m-auto w-[380px] max-w-[92vw] rounded-2xl border border-[var(--border-strong)] bg-[var(--bg-panel)] p-5 text-[var(--text-primary)] shadow-2xl backdrop:bg-black/40"
        onCancel={event => { if (closing) event.preventDefault(); }}>
        <div className="flex items-center justify-between">
          <h2 id="close-title" className="text-base font-semibold">关闭 APtools</h2>
          <button type="button" aria-label="取消关闭" disabled={closing} onClick={() => closeDialog.current?.close()}
            className="p-1 rounded-md hover:bg-[var(--bg-hover)] cursor-pointer"><X size={16}/></button>
        </div>
        <label className="my-4 flex items-center gap-2 text-xs cursor-pointer">
          <input type="checkbox" checked={rememberClose} disabled={closing} onChange={e => setRememberClose(e.target.checked)} />
          以后不再提醒
        </label>
        <div className="flex gap-3 text-sm">
          <button type="button" disabled={closing} onClick={() => void chooseClose(false, rememberClose)}
            className="flex-1 h-10 cursor-pointer rounded-lg border border-[var(--border-strong)] hover:bg-[var(--danger-soft)] text-[var(--danger)]">完全退出</button>
          <button type="button" disabled={closing} onClick={() => void chooseClose(true, rememberClose)}
            className="flex-1 h-10 cursor-pointer rounded-lg bg-[var(--accent)] text-[var(--accent-fg)]">最小化到托盘</button>
        </div>
      </dialog>
      <header className="shrink-0 select-none">
        {/* Row 1: Window Bar (34px) — Brand & APtools Window Controls */}
        <div
          className="az-glass-titlebar h-[34px] px-3 flex items-center justify-between gap-2 border-b"
          style={{ borderColor: "var(--border-subtle)" }}
        >
          <button
            type="button"
            onClick={toggleSidebar}
            aria-controls="app-sidebar"
            aria-expanded={!sidebarCollapsed}
            aria-label={sidebarLabel}
            title={sidebarLabel}
            className="w-7 h-6 shrink-0 rounded-md flex items-center justify-center text-[var(--text-secondary)] hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)] cursor-pointer"
          >
            {sidebarCollapsed ? <PanelLeftOpen className="w-4 h-4" /> : <PanelLeftClose className="w-4 h-4" />}
          </button>

          <div data-tauri-drag-region className="flex items-center gap-2 flex-1 h-full">
            <img
              src="/app-icon.png"
              alt="APtools"
              className="w-[15px] h-[15px] rounded object-contain pointer-events-none shrink-0"
            />
            <span className="text-[13.5px] font-bold tracking-[-0.01em] text-[var(--text-primary)]">
              APtools
            </span>
            <span className="text-[11.5px] font-medium tabular text-[var(--text-muted)]">
              v{appVersion}
            </span>
          </div>

          <div className="flex items-center gap-1 shrink-0">
            <button
              type="button"
              onClick={() => void updateSettings({ alwaysOnTop: !settings.alwaysOnTop })}
              aria-label={settings.alwaysOnTop ? "取消置顶" : "窗口置顶"}
              title={settings.alwaysOnTop ? "取消置顶" : "窗口置顶"}
              className="w-7 h-6 rounded-md flex items-center justify-center cursor-pointer hover:bg-[var(--bg-hover)]"
              style={{
                backgroundColor: settings.alwaysOnTop ? "var(--bg-active)" : "transparent",
                color: settings.alwaysOnTop ? "var(--accent)" : "var(--text-secondary)",
              }}
            >
              {settings.alwaysOnTop ? <Pin className="w-3.5 h-3.5" /> : <PinOff className="w-3.5 h-3.5" />}
            </button>

            <button
              ref={opacityBtnRef}
              type="button"
              onClick={openOpacityMenu}
              title={`窗口透明度 ${Math.round(settings.windowOpacity * 100)}%`}
              className="h-6 px-1.5 rounded-md hover:bg-[var(--bg-hover)] flex items-center gap-1 text-[11.5px] tabular text-[var(--text-secondary)] hover:text-[var(--text-primary)] cursor-pointer"
            >
              <Eye className="w-3.5 h-3.5" />
              <span>{Math.round(settings.windowOpacity * 100)}%</span>
            </button>

            <button
              type="button"
              onClick={() =>
                void updateSettings({ theme: settings.theme === "dark" ? "light" : "dark" })
              }
              aria-label={settings.theme === "dark" ? "切换到浅色主题" : "切换到深色主题"}
              title={settings.theme === "dark" ? "切换到浅色主题" : "切换到深色主题"}
              className="w-7 h-6 rounded-md flex items-center justify-center text-[var(--text-secondary)] hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)] cursor-pointer"
            >
              {settings.theme === "dark" ? <Sun className="w-3.5 h-3.5" /> : <Moon className="w-3.5 h-3.5" />}
            </button>

            <span className="w-px h-3.5 bg-[var(--border-subtle)] mx-1" aria-hidden="true" />

            <button
              type="button"
              onClick={() => void nativeBridge.minimizeWindow()}
              aria-label="最小化"
              className="w-7 h-6 rounded-md flex items-center justify-center text-[var(--text-secondary)] hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)] cursor-pointer"
            >
              <Minus className="w-3.5 h-3.5" />
            </button>
            <button
              type="button"
              onClick={() => void nativeBridge.toggleMaximizeWindow()}
              aria-label="最大化或还原"
              className="w-7 h-6 rounded-md flex items-center justify-center text-[var(--text-secondary)] hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)] cursor-pointer"
            >
              <Square className="w-3 h-3" />
            </button>
            <button
              type="button"
              onClick={() => {
                if (settings.rememberCloseChoice) void chooseClose(settings.closeToTray);
                else {
                  setRememberClose(false);
                  closeDialog.current?.showModal();
                }
              }}
              aria-label={closeLabel}
              title={closeLabel}
              className="w-7 h-6 rounded-md flex items-center justify-center text-[var(--text-secondary)] hover:bg-[var(--danger-soft)] hover:text-[var(--danger)] cursor-pointer"
            >
              <X className="w-3.5 h-3.5" />
            </button>
          </div>
        </div>

        {/* Row 2: Game & Command Bar (44px) — Context | Jump | Live Actions */}
        <div
          className="az-glass-bar h-[44px] px-4 flex items-center justify-between gap-3 border-b"
          style={{ borderColor: "var(--border-subtle)" }}
        >
          {/* Left: Bound Window + UID */}
          <div className="flex items-center gap-2 min-w-0 shrink">
            <button
              ref={windowBtnRef}
              type="button"
              onClick={openWindowMenu}
              title="选择游戏窗口"
              className="h-8 px-2.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] hover:border-[var(--border-strong)] flex items-center gap-2 cursor-pointer max-w-[240px]"
            >
              <span
                className="w-2 h-2 rounded-full shrink-0"
                style={{ backgroundColor: windowStatusColor }}
              />
              <span className="text-[13px] font-semibold text-[var(--text-primary)] truncate">
                {boundTitle}
              </span>
              <span className="text-[12px] text-[var(--text-muted)] tabular shrink-0 hidden xl:inline">
                {boundMeta}
              </span>
              <ChevronDown className="w-3.5 h-3.5 text-[var(--text-muted)] shrink-0" />
            </button>

            <button
              ref={accountBtnRef}
              type="button"
              onClick={openAccountMenu}
              title="切换游戏账号 UID"
              className="h-8 px-2.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] hover:border-[var(--border-strong)] flex items-center gap-1.5 cursor-pointer max-w-[170px] shrink-0"
            >
              <UserCheck className="w-3.5 h-3.5 text-[var(--accent)] shrink-0" />
              <span className="text-[13px] font-medium text-[var(--text-primary)] truncate tabular">
                {(() => {
                  const uid = settings.activeUid || "default";
                  const acct = accounts.find((a) => a.uid === uid);
                  if (acct?.label && acct.label !== `UID ${uid}`) {
                    return acct.label;
                  }
                  return uid === "default" ? "默认账号" : `UID ${uid}`;
                })()}
              </span>
              <ChevronDown className="w-3.5 h-3.5 text-[var(--text-muted)] shrink-0" />
            </button>
          </div>

          {/* Center: Ctrl+K Instant Command Launcher */}
          <button
            type="button"
            onClick={() => setCommandPaletteOpen(true)}
            title="快速搜索任意功能或自动任务 (Ctrl+K)"
            className="hidden md:flex h-8 flex-1 max-w-[340px] px-3 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] hover:border-[var(--accent)] items-center justify-between gap-2 text-[13px] text-[var(--text-muted)] cursor-pointer"
          >
            <span className="flex items-center gap-2 truncate">
              <Search className="w-3.5 h-3.5 shrink-0" />
              <span className="truncate">直达功能 / 自动任务</span>
            </span>
            <kbd className="px-1.5 py-0.5 rounded border border-[var(--border-subtle)] bg-[var(--bg-panel)] text-[11px] font-semibold text-[var(--text-secondary)] shrink-0">
              Ctrl K
            </kbd>
          </button>

          {/* Right: Live Actions */}
          <div className="flex items-center gap-2 shrink-0">
            <div
              className={`h-8 rounded-lg border flex items-center ${
                starMonitor.alertActive ? "star-alert-pulse" : ""
              }`}
              style={{
                backgroundColor: starMonitor.alertActive
                  ? "var(--star-soft)"
                  : starMonitor.enabled
                    ? "var(--bg-active)"
                    : "var(--bg-elevated)",
                borderColor: starMonitor.alertActive
                  ? "var(--star-border)"
                  : starMonitor.enabled
                    ? "var(--accent)"
                    : "var(--border-subtle)",
              }}
            >
              <button
                type="button"
                onClick={() => void toggleStarMonitor()}
                title={starMonitor.enabled ? "关闭特殊奇波监控" : "开启特殊奇波监控"}
                className="h-full pl-2.5 pr-1.5 flex items-center gap-1.5 text-[13px] font-medium cursor-pointer"
                style={{
                  color: starMonitor.alertActive
                    ? "var(--star)"
                    : starMonitor.enabled
                      ? "var(--accent)"
                      : "var(--text-primary)",
                }}
              >
                <img
                  src="/icons/starcolor-marker.png"
                  alt=""
                  className="w-4 h-4 object-contain shrink-0"
                />
                <span>
                  {starMonitor.alertActive
                    ? "发现星彩"
                    : starMonitor.enabled
                      ? "监控中"
                      : "星彩监控"}
                </span>
              </button>
              <button
                ref={starCountBtnRef}
                type="button"
                onClick={openStarCountMenu}
                title="调整今日发现数 / 试报提示音"
                className="mr-1 px-1.5 py-0.5 rounded text-[11.5px] tabular hover:bg-[var(--bg-hover)] cursor-pointer"
                style={{
                  backgroundColor: "var(--bg-panel)",
                  color: "var(--text-secondary)",
                }}
              >
                {starMonitor.todayCount}
              </button>
            </div>

            {starMonitor.alertActive && (
              <button
                type="button"
                onClick={() => void acknowledgeStarAlert()}
                className="h-8 px-2.5 rounded-lg text-[13px] font-semibold flex items-center gap-1 cursor-pointer"
                style={{ backgroundColor: "var(--star)", color: "#FFFFFF" }}
              >
                <VolumeX className="w-3.5 h-3.5" />
                <span>静音</span>
              </button>
            )}

            <button
              type="button"
              onClick={() => void pauseTasks()}
              disabled={pausingTasks}
              title={`强制暂停全部自动任务 (${settings.hotkeyEmergencyStop})`}
              className="h-8 px-2.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] hover:border-[var(--danger)] hover:text-[var(--danger)] flex items-center gap-1.5 text-[13px] font-medium text-[var(--text-secondary)] whitespace-nowrap cursor-pointer disabled:cursor-wait disabled:opacity-60"
            >
              <Pause className="w-3.5 h-3.5" aria-hidden="true" />
              <span>{pausingTasks ? "暂停中" : "急停"}</span>
              <kbd className="text-[11px] font-semibold text-[var(--text-muted)]">
                {settings.hotkeyEmergencyStop}
              </kbd>
            </button>

            {/* Launch Game / Focus Game Split Control */}
            <div
              ref={launcherBtnRef}
              className="h-8 rounded-lg flex items-center overflow-hidden border"
              style={{
                backgroundColor: "var(--accent)",
                borderColor: "var(--accent-strong)",
              }}
            >
              <button
                type="button"
                onClick={() => {
                  if (boundWindow.bound && boundWindow.isAlive) {
                    void focusGameWindow();
                  } else {
                    void launchGame();
                  }
                }}
                title={
                  boundWindow.bound && boundWindow.isAlive
                    ? "切回游戏窗口"
                    : "启动游戏"
                }
                className="h-full pl-2.5 pr-2 flex items-center gap-1.5 text-[13px] font-semibold hover:brightness-110 cursor-pointer"
                style={{ color: "var(--accent-fg)" }}
              >
                <Gamepad2 className="w-3.5 h-3.5 shrink-0" />
                <span>
                  {boundWindow.bound && boundWindow.isAlive ? "切到游戏" : "启动游戏"}
                </span>
              </button>
              <button
                type="button"
                onClick={openLauncherMenu}
                aria-label="选择启动器"
                title="选择或配置游戏启动器"
                className="h-full px-1.5 border-l border-white/20 flex items-center justify-center hover:brightness-110 cursor-pointer"
                style={{ color: "var(--accent-fg)" }}
              >
                <ChevronDown className="w-3.5 h-3.5" />
              </button>
            </div>
          </div>
        </div>
      </header>

      {/* Launcher Picker Popover */}
      {launcherMenuOpen && (
        <div
          data-popover="launcher-picker"
          className="az-glass-popover az-pop-in fixed z-50 w-[430px] rounded-xl border p-3.5 space-y-3"
          style={{
            right: launcherPopoverPos.right,
            top: launcherPopoverPos.top,
            borderColor: "var(--border-strong)",
          }}
        >
          <div className="flex items-center justify-between pb-2.5 border-b border-[var(--border-subtle)]">
            <div className="text-[14px] font-semibold text-[var(--text-primary)]">
              启动游戏
            </div>
            <div className="flex items-center gap-1.5">
              <button
                type="button"
                onClick={() => void refreshLaunchers()}
                disabled={loadingLaunchers}
                title="重新扫描已安装启动器"
                className="p-1.5 rounded-md text-[var(--text-secondary)] hover:bg-[var(--bg-hover)] cursor-pointer"
              >
                <RefreshCw className={`w-4 h-4 ${loadingLaunchers ? "animate-spin" : ""}`} />
              </button>
              <button
                type="button"
                onClick={() => {
                  void browseCustomLauncher().then((picked) => {
                    if (picked) setCustomPathDraft(picked);
                  });
                }}
                className="h-7 px-2.5 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[12px] font-medium text-[var(--text-primary)] hover:border-[var(--accent)] inline-flex items-center gap-1 cursor-pointer"
              >
                <FolderOpen className="w-3.5 h-3.5" />
                <span>浏览文件</span>
              </button>
            </div>
          </div>

          <div className="max-h-[240px] overflow-y-auto space-y-1.5 pr-0.5">
            {availableLaunchers.length === 0 ? (
              <div className="py-6 text-center text-[13px] text-[var(--text-muted)]">
                暂未自动探测到启动器，可点击右上「浏览文件」或在下方输入路径 / 启动协议
              </div>
            ) : (
              availableLaunchers.map((item) => {
                const isDefault = availableLaunchers.find(
                  (candidate) => candidate.exists && candidate.kind !== "platform",
                )?.target === item.target;
                return (
                  <div
                    key={item.id}
                    className="rounded-lg border px-3 py-2 flex items-center justify-between gap-2.5"
                    style={{
                      backgroundColor: isDefault ? "var(--bg-active)" : "var(--bg-elevated)",
                      borderColor: isDefault ? "var(--accent)" : "var(--border-subtle)",
                    }}
                  >
                    <div className="min-w-0 flex-1">
                      <div className="flex items-center gap-1.5">
                        <span className="text-[13.5px] font-semibold text-[var(--text-primary)] truncate">
                          {item.name}
                        </span>
                        <span className="px-1.5 py-0.2 rounded text-[11px] bg-[var(--bg-panel)] text-[var(--text-muted)] shrink-0">
                          {item.source}
                        </span>
                      </div>
                      <div className="text-[11.5px] text-[var(--text-muted)] truncate">
                        {item.target}
                      </div>
                    </div>
                    <div className="flex items-center gap-1.5 shrink-0">
                      <button
                        type="button"
                        onClick={() => {
                          void updateSettings({ customLauncherPath: item.target }).then(() =>
                            refreshLaunchers(),
                          );
                          setCustomPathDraft(item.target);
                          notify(`已将「${item.name}」设为默认启动项`);
                        }}
                        title="设为默认启动项"
                        className="h-7 px-2 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-panel)] text-[11.5px] text-[var(--text-secondary)] hover:text-[var(--text-primary)] inline-flex items-center gap-1 cursor-pointer"
                      >
                        {isDefault && <Check className="w-3 h-3 text-[var(--accent)]" />}
                        <span>{isDefault ? "默认" : "设为默认"}</span>
                      </button>
                      <button
                        type="button"
                        onClick={() => {
                          setLauncherMenuOpen(false);
                          void launchGame(item.target);
                        }}
                        className="h-7 px-2.5 rounded-md text-[12px] font-semibold inline-flex items-center gap-1 cursor-pointer"
                        style={{ backgroundColor: "var(--accent)", color: "var(--accent-fg)" }}
                      >
                        <Play className="w-3 h-3" />
                        <span>启动</span>
                      </button>
                    </div>
                  </div>
                );
              })
            )}
          </div>

          <div className="pt-2 border-t border-[var(--border-subtle)] space-y-2">
            <label className="block text-[12px] font-medium text-[var(--text-secondary)]">
              自定义路径
            </label>
            <div className="flex items-center gap-1.5">
              <input
                type="text"
                placeholder="AzurPromilia.exe 或启动器路径"
                value={customPathDraft}
                onChange={(e) => setCustomPathDraft(e.target.value)}
                className="flex-1 min-w-0 h-8 px-2.5 rounded-lg border border-[var(--border-strong)] bg-[var(--bg-elevated)] text-[12.5px] text-[var(--text-primary)]"
              />
              <button
                type="button"
                onClick={() => {
                  const trimmed = customPathDraft.trim();
                  void updateSettings({ customLauncherPath: trimmed }).then(() => refreshLaunchers());
                  notify(trimmed ? "已保存自定义启动器" : "已清空自定义启动器");
                }}
                className="h-8 px-3 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-panel)] text-[12px] font-medium text-[var(--text-primary)] hover:bg-[var(--bg-hover)] cursor-pointer shrink-0"
              >
                保存
              </button>
              <button
                type="button"
                disabled={!customPathDraft.trim()}
                onClick={() => {
                  const target = customPathDraft.trim();
                  if (!target) return;
                  void updateSettings({ customLauncherPath: target });
                  setLauncherMenuOpen(false);
                  void launchGame(target);
                }}
                className="h-8 px-3 rounded-lg text-[12px] font-semibold disabled:opacity-40 cursor-pointer shrink-0"
                style={{ backgroundColor: "var(--accent)", color: "var(--accent-fg)" }}
              >
                直接启动
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Window Picker Popover */}
      {windowMenuOpen && (
        <div
          data-popover="window-picker"
          className="az-glass-popover az-pop-in fixed z-50 w-[390px] rounded-xl border p-3"
          style={{
            left: windowPopoverPos.left,
            top: windowPopoverPos.top,
            borderColor: "var(--border-strong)",
          }}
        >
          <div className="flex items-center justify-between px-1 pb-2.5 border-b border-[var(--border-subtle)]">
            <span className="text-[14px] font-semibold text-[var(--text-primary)]">
              选择游戏窗口
            </span>
            <div className="flex items-center gap-1.5">
              {boundWindow.bound && (
                <button
                  type="button"
                  onClick={() => {
                    void bindWindow(null);
                    setWindowMenuOpen(false);
                  }}
                  className="px-2.5 py-1 rounded-md text-[13px] text-[var(--danger)] hover:bg-[var(--danger-soft)] cursor-pointer"
                >
                  解绑
                </button>
              )}
              <button
                type="button"
                onClick={() => void refreshWindows(includeAllWindows)}
                disabled={loadingWindows}
                className="p-1.5 rounded-md text-[var(--text-secondary)] hover:bg-[var(--bg-hover)] cursor-pointer"
                title="重新扫描运行中的窗口"
              >
                <RefreshCw className={`w-4 h-4 ${loadingWindows ? "animate-spin" : ""}`} />
              </button>
            </div>
          </div>

          <label className="mt-2 px-1.5 py-1 rounded-lg bg-[var(--bg-elevated)] border border-[var(--border-subtle)] flex items-center justify-between gap-2 text-[12px] text-[var(--text-secondary)] cursor-pointer">
            <span>显示云游戏 / 全部窗口（网易云游戏、START、浏览器）</span>
            <input
              type="checkbox"
              checked={includeAllWindows}
              onChange={(e) => {
                const next = e.target.checked;
                setIncludeAllWindows(next);
                void refreshWindows(next);
              }}
              className="w-3.5 h-3.5 accent-[var(--accent)] cursor-pointer shrink-0"
            />
          </label>

          <div className="mt-2 max-h-[290px] overflow-y-auto space-y-1.5">
            {availableWindows.length === 0 ? (
              <div className="py-8 px-2 text-center text-[13px] text-[var(--text-muted)]">
                未检测到《蓝色星原：旅谣》或云游戏窗口，请先启动游戏或勾选上方「显示云游戏 / 全部窗口」后刷新
              </div>
            ) : (
              availableWindows.map((win) => {
                const isSelected = boundWindow.hwnd === win.hwnd;
                const lowerTitle = win.title.toLowerCase();
                const lowerProc = win.processName.toLowerCase();
                const isCloud =
                  !win.isRecommended &&
                  (lowerTitle.includes("云游戏") ||
                    lowerTitle.includes("蓝色星原") ||
                    lowerTitle.includes("azur promilia") ||
                    lowerProc.includes("cloud") ||
                    lowerProc.includes("start") ||
                    lowerProc.includes("chrome") ||
                    lowerProc.includes("msedge"));
                return (
                  <button
                    key={win.hwnd}
                    type="button"
                    onClick={() => {
                      void bindWindow(win.hwnd);
                      setWindowMenuOpen(false);
                    }}
                    className="w-full text-left px-3 py-2.5 rounded-lg border transition-colors cursor-pointer"
                    style={{
                      backgroundColor: isSelected ? "var(--bg-active)" : "transparent",
                      borderColor: isSelected ? "var(--accent)" : "var(--border-subtle)",
                    }}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-[14px] font-medium text-[var(--text-primary)] truncate">
                        {win.title}
                      </span>
                      {win.isRecommended ? (
                        <span
                          className="px-2 py-0.5 rounded text-[12px] font-medium shrink-0"
                          style={{
                            backgroundColor: "var(--success-soft)",
                            color: "var(--success)",
                          }}
                        >
                          推荐
                        </span>
                      ) : isCloud ? (
                        <span
                          className="px-2 py-0.5 rounded text-[12px] font-medium shrink-0"
                          style={{
                            backgroundColor: "var(--bg-active)",
                            color: "var(--accent)",
                          }}
                        >
                          云游戏
                        </span>
                      ) : null}
                    </div>
                    <div className="mt-0.5 flex items-center justify-between text-[12px] text-[var(--text-muted)] tabular">
                      <span className="truncate">{win.processName}</span>
                      <span>
                        {win.isMinimized ? "已最小化" : `${win.width}×${win.height}`}
                      </span>
                    </div>
                  </button>
                );
              })
            )}
          </div>
        </div>
      )}

      {/* Custom Star Count Popover */}
      {starCountMenuOpen && (
        <div
          data-popover="star-count-picker"
          className="az-glass-popover az-pop-in fixed z-50 w-[240px] rounded-xl border p-3.5 space-y-3"
          style={{
            right: starCountPopoverPos.right,
            top: starCountPopoverPos.top,
            borderColor: "var(--border-strong)",
          }}
        >
          <div className="flex items-center justify-between text-[13px]">
            <span className="font-semibold text-[var(--text-primary)]">自定义今日发现数</span>
            <button
              type="button"
              onClick={() => void submitStarCount(0)}
              className="text-[12px] text-[var(--text-muted)] hover:text-[var(--danger)] cursor-pointer"
            >
              清零
            </button>
          </div>
          <div className="flex items-center gap-1.5">
            <button
              type="button"
              onClick={() => {
                const n = Math.max(0, (Number(starCountDraft) || 0) - 1);
                setStarCountDraft(String(n));
              }}
              className="w-8 h-8 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] flex items-center justify-center text-[var(--text-primary)] hover:bg-[var(--bg-hover)] cursor-pointer"
            >
              <Minus className="w-3.5 h-3.5" />
            </button>
            <input
              type="number"
              min={0}
              max={999}
              value={starCountDraft}
              onChange={(e) => setStarCountDraft(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter") {
                  void submitStarCount();
                }
              }}
              className="flex-1 min-w-0 h-8 px-2 rounded-lg border border-[var(--border-strong)] bg-[var(--bg-elevated)] text-center text-[14px] font-bold tabular text-[var(--text-primary)]"
            />
            <button
              type="button"
              onClick={() => {
                const n = Math.min(999, (Number(starCountDraft) || 0) + 1);
                setStarCountDraft(String(n));
              }}
              className="w-8 h-8 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] flex items-center justify-center text-[var(--text-primary)] hover:bg-[var(--bg-hover)] cursor-pointer"
            >
              <Plus className="w-3.5 h-3.5" />
            </button>
          </div>
          <div className="flex items-center justify-between gap-2 pt-1 border-t border-[var(--border-subtle)]">
            <button
              type="button"
              onClick={() => {
                setStarCountMenuOpen(false);
                void triggerStarTestAlert();
              }}
              className="h-7 px-2.5 rounded-md border border-[var(--border-subtle)] text-[12px] text-[var(--text-secondary)] hover:text-[var(--text-primary)] hover:bg-[var(--bg-hover)] inline-flex items-center gap-1 cursor-pointer"
            >
              <Volume2 className="w-3.5 h-3.5" />
              <span>试报提示音</span>
            </button>
            <div className="flex items-center gap-1.5">
              <button
                type="button"
                onClick={() => setStarCountMenuOpen(false)}
                className="h-7 px-2.5 rounded-md text-[12px] text-[var(--text-secondary)] hover:bg-[var(--bg-hover)] cursor-pointer"
              >
                取消
              </button>
              <button
                type="button"
                onClick={() => void submitStarCount()}
                className="h-7 px-3 rounded-md text-[12px] font-semibold cursor-pointer"
                style={{ backgroundColor: "var(--accent)", color: "var(--accent-fg)" }}
              >
                确定
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Account UID Switcher Popover */}
      {accountMenuOpen && (
        <div
          data-popover="account-picker"
          className="az-glass-popover az-pop-in fixed z-50 w-[370px] rounded-xl border p-3.5 space-y-3"
          style={{
            left: accountPopoverPos.left,
            top: accountPopoverPos.top,
            borderColor: "var(--border-strong)",
          }}
        >
          <div className="flex items-center justify-between pb-2 border-b border-[var(--border-subtle)]">
            <div className="text-[14px] font-semibold text-[var(--text-primary)]">
              账号切换 (UID)
            </div>
            <button
              type="button"
              onClick={() => void refreshAccounts()}
              disabled={loadingAccounts}
              title="刷新账号列表"
              className="p-1.5 rounded-md text-[var(--text-secondary)] hover:bg-[var(--bg-hover)] cursor-pointer"
            >
              <RefreshCw className={`w-4 h-4 ${loadingAccounts ? "animate-spin" : ""}`} />
            </button>
          </div>

          <div className="max-h-[240px] overflow-y-auto space-y-1.5 pr-0.5">
            {accounts.map((acct) => {
              const isEditing = editingAccountUid === acct.uid;
              return (
                <div
                  key={acct.uid}
                  className="rounded-lg border px-2.5 py-2 flex items-center justify-between gap-2"
                  style={{
                    backgroundColor: acct.isActive ? "var(--bg-active)" : "var(--bg-elevated)",
                    borderColor: acct.isActive ? "var(--accent)" : "var(--border-subtle)",
                  }}
                >
                  <button
                    type="button"
                    onClick={() => {
                      if (!acct.isActive) {
                        void switchAccount(acct.uid);
                      }
                      setAccountMenuOpen(false);
                    }}
                    className="flex-1 min-w-0 text-left cursor-pointer"
                  >
                    <div className="flex items-center gap-1.5">
                      {acct.isActive && <Check className="w-3.5 h-3.5 text-[var(--accent)] shrink-0" />}
                      <span className="text-[13.5px] font-semibold text-[var(--text-primary)] truncate">
                        {acct.label}
                      </span>
                      {acct.uid !== "default" && (
                        <span className="text-[11px] font-mono text-[var(--text-muted)] tabular shrink-0">
                          {acct.uid}
                        </span>
                      )}
                    </div>
                    <div className="mt-0.5 text-[11.5px] text-[var(--text-muted)] tabular truncate">
                      图鉴 {acct.kiboCount} · 抽卡 {acct.gachaCount} · 星彩 {acct.starCount}
                      {acct.staminaValue !== null ? ` · 体力 ${acct.staminaValue}/300` : ""}
                    </div>
                  </button>

                  {isEditing ? (
                    <div className="flex items-center gap-1 shrink-0">
                      <input
                        type="text"
                        value={editingLabelDraft}
                        onChange={(e) => setEditingLabelDraft(e.target.value)}
                        onKeyDown={(e) => {
                          if (e.key === "Enter") {
                            void renameAccount(acct.uid, editingLabelDraft);
                            setEditingAccountUid(null);
                          }
                        }}
                        placeholder="备注名"
                        className="w-24 h-7 px-2 rounded border border-[var(--border-strong)] bg-[var(--bg-panel)] text-[12px] text-[var(--text-primary)]"
                      />
                      <button
                        type="button"
                        onClick={() => {
                          void renameAccount(acct.uid, editingLabelDraft);
                          setEditingAccountUid(null);
                        }}
                        className="h-7 px-2 rounded text-[11.5px] font-semibold cursor-pointer"
                        style={{ backgroundColor: "var(--accent)", color: "var(--accent-fg)" }}
                      >
                        存
                      </button>
                    </div>
                  ) : (
                    <div className="flex items-center gap-1 shrink-0">
                      <button
                        type="button"
                        onClick={() => {
                          setEditingAccountUid(acct.uid);
                          setEditingLabelDraft(acct.label);
                        }}
                        title="修改账号备注名"
                        className="p-1.5 rounded text-[var(--text-muted)] hover:text-[var(--text-primary)] hover:bg-[var(--bg-hover)] cursor-pointer"
                      >
                        <Pencil className="w-3.5 h-3.5" />
                      </button>
                      {acct.uid !== "default" && (
                        <button
                          type="button"
                          onClick={() => void deleteAccount(acct.uid)}
                          title="清理该 UID 的本地进度数据"
                          className="p-1.5 rounded text-[var(--text-muted)] hover:text-[var(--danger)] hover:bg-[var(--danger-soft)] cursor-pointer"
                        >
                          <Trash2 className="w-3.5 h-3.5" />
                        </button>
                      )}
                    </div>
                  )}
                </div>
              );
            })}
          </div>

          <div className="pt-2 border-t border-[var(--border-subtle)] space-y-2">
            <div className="text-[12px] font-medium text-[var(--text-secondary)]">
              新增 / 切换到指定游戏 UID
            </div>
            <div className="flex items-center gap-1.5">
              <input
                type="text"
                value={newUidDraft}
                onChange={(e) => setNewUidDraft(e.target.value)}
                placeholder="游戏 UID（如 14156901709）"
                className="flex-1 min-w-0 h-8 px-2.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[12.5px] tabular text-[var(--text-primary)]"
              />
              <input
                type="text"
                value={newLabelDraft}
                onChange={(e) => setNewLabelDraft(e.target.value)}
                placeholder="备注(可选)"
                className="w-24 h-8 px-2 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[12.5px] text-[var(--text-primary)]"
              />
              <button
                type="button"
                disabled={!newUidDraft.trim()}
                onClick={() => {
                  const target = newUidDraft.trim();
                  if (!target) return;
                  void switchAccount(target, newLabelDraft.trim() || undefined);
                  setNewUidDraft("");
                  setNewLabelDraft("");
                  setAccountMenuOpen(false);
                }}
                className="h-8 px-3 rounded-lg text-[12px] font-semibold cursor-pointer disabled:opacity-45 shrink-0"
                style={{ backgroundColor: "var(--accent)", color: "var(--accent-fg)" }}
              >
                切换
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Opacity Popover */}
      {opacityMenuOpen && (
        <div
          data-popover="opacity-picker"
          className="az-glass-popover az-pop-in fixed z-50 w-[250px] rounded-xl border p-4"
          style={{
            right: opacityPopoverPos.right,
            top: opacityPopoverPos.top,
            borderColor: "var(--border-strong)",
          }}
        >
          <div className="flex items-center justify-between text-[13px] mb-2.5">
            <span className="text-[var(--text-secondary)]">窗口不透明度</span>
            <span className="font-semibold tabular text-[var(--text-primary)]">
              {Math.round(settings.windowOpacity * 100)}%
            </span>
          </div>
          <input
            type="range"
            min={40}
            max={100}
            step={5}
            value={Math.round(settings.windowOpacity * 100)}
            onChange={(e) => {
              const val = Number(e.target.value) / 100;
              void updateSettings({ windowOpacity: val });
            }}
            className="w-full accent-[var(--accent)] cursor-pointer"
          />
          <div className="mt-3 flex items-center justify-between gap-1.5">
            {[50, 75, 90, 100].map((pct) => (
              <button
                key={pct}
                type="button"
                onClick={() => void updateSettings({ windowOpacity: pct / 100 })}
                className="flex-1 py-1.5 rounded-md text-[12px] tabular border transition-colors cursor-pointer hover:bg-[var(--bg-hover)]"
                style={{
                  borderColor:
                    Math.round(settings.windowOpacity * 100) === pct
                      ? "var(--accent)"
                      : "var(--border-subtle)",
                  color: "var(--text-primary)",
                }}
              >
                {pct}%
              </button>
            ))}
          </div>
        </div>
      )}
    </>
  );
}
