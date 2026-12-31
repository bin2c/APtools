import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Activity,
  AlertTriangle,
  AppWindow,
  BookOpen,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  ChevronUp,
  Copy,
  ExternalLink,
  Eye,
  EyeOff,
  Gamepad2,
  KeyRound,
  Loader2,
  LogOut,
  Maximize2,
  Minimize2,
  Monitor,
  MousePointer2,
  PictureInPicture2,
  Pin,
  PinOff,
  Play,
  Power,
  RefreshCw,
  Rocket,
  RotateCcw,
  ScrollText,
  ShieldAlert,
  ShieldCheck,
  Sparkles,
  Square,
  Volume2,
  VolumeX,
  Wrench,
  XCircle,
} from "lucide-react";
import {
  childSessionBridge,
  type ChildSessionDiagReport,
  type ChildSessionLogFeed,
  type ChildSessionStatus,
} from "@/services/childSessionBridge";
import { useAppStore } from "@/stores/useAppStore";

type ChildSessionTab = "enable" | "env" | "logs" | "guide";
type LogSourceFilter = "all" | "tasks" | "session";
type OneClickStage = "idle" | "diagnose" | "repair" | "enable" | "start" | "done" | "failed";

const RESOLUTIONS = [
  { label: "1920 × 1080", width: 1920, height: 1080 },
  { label: "1600 × 900", width: 1600, height: 900 },
  { label: "1280 × 720", width: 1280, height: 720 },
] as const;

const CONTROL_CHEATSHEET = [
  { name: "弹出 APtools", effect: "自动解锁游戏鼠标，精准把子会话内的 APtools 主窗口弹到最前（不会误弹悬浮框）" },
  { name: "注销子会话", effect: "彻底注销后台子会话并清理残留状态，关闭其中的游戏、APtools 和全部任务以释放内存/显存" },
  { name: "显示鼠标", effect: "3D 游戏隐藏或锁死指针时一键解锁光标并唤出任务栏" },
  { name: "只读", effect: "屏蔽预览窗所有鼠标与键盘输入，纯旁观防误触" },
  { name: "小窗 / 置顶", effect: "16:9 悬浮盯屏并支持独立置顶，大窗小窗互不干扰" },
  { name: "切后台", effect: "将子会话窗口隐身到右下角托盘继续全速挂机，不中断画面渲染，随时点击托盘或「切回前台」恢复" },
  { name: "全屏", effect: "无边框全屏操作，按 ESC 即可退出全屏，或鼠标移至屏幕顶部唤出带右上角 × 的悬浮顶栏" },
  { name: "断开预览", effect: "只关闭预览窗口，保留游戏与后台任务" },
] as const;

const ONBOARDING_DONE_KEY = "aptools_child_session_onboarded_v1";

const FAQ_ROWS = [
  {
    q: "系统版本显示 Home / Core 无法启动",
    a: "Windows 家庭版不含子会话组件，需在「设置 → 系统 → 激活」升级至专业版 / 企业版 / 教育版。",
  },
  {
    q: "本地账户没有设置开机密码，连接被拒",
    a: "可在上方「首次开启引导」或「环境检测与修复」页点击「一键允许无密码连接」（事后随时可恢复禁止），或在 Windows 登录选项中设置开机密码。",
  },
  {
    q: "微软账号提示「你的凭据不工作 / 之前用于连接到 localhost 的凭据无法工作 / 登录没有成功」",
    a: "原因通常是：① 填了 4 位 PIN 码而非微软官网密码；② Win11 开启了「仅允许 Windows Hello」或平时只用 PIN 登电脑导致本机未缓存微软密码；③ 凭据管理器里残留了错误的 localhost 凭据。解决：在「首次开启引导 → 步骤 2」依次点「一键修复环境」→「同步微软密码缓存」（在弹出的黑窗输一次微软官网密码，或 Win+L 锁屏选「密码」登录一次电脑）→「清除旧凭据」后重连。嫌麻烦也可在「登录密码设置」改用本地账户。",
  },
  {
    q: "修复完硬件 GPU / 远程桌面后仍黑屏或连不上",
    a: "首次写入远程桌面开关或硬件 GPU 策略（bEnumerateHWBeforeSW）后，重启一次电脑即可生效。",
  },
  {
    q: "杀毒软件拦截宿主或计划任务",
    a: "APtools 使用系统自带 .NET 编译宿主并通过一次性计划任务拉起会话内应用，将 APtools 目录加入信任即可。",
  },
  {
    q: "关掉预览窗或切后台后任务还会继续跑吗",
    a: "会。点「切后台」或「断开预览」都不影响后台挂机，可在「子会话日志」页随时确认进度。",
  },
] as const;

function formatAgo(seconds: number): string {
  if (seconds < 0) return "无活动";
  if (seconds < 5) return "刚刚活跃";
  if (seconds < 60) return `${seconds}秒前`;
  if (seconds < 3600) return `${Math.floor(seconds / 60)}分钟前`;
  return `${Math.floor(seconds / 3600)}小时前`;
}

export function ChildSessionView() {
  const notify = useAppStore((s) => s.notify);
  const [activeTab, setActiveTab] = useState<ChildSessionTab>("enable");
  const [status, setStatus] = useState<ChildSessionStatus | null>(null);
  const [diag, setDiag] = useState<ChildSessionDiagReport | null>(null);
  const [logFeed, setLogFeed] = useState<ChildSessionLogFeed | null>(null);
  const [checkingEnv, setCheckingEnv] = useState(false);
  const [repairing, setRepairing] = useState(false);
  const [restoring, setRestoring] = useState(false);
  const [busy, setBusy] = useState(false);
  const [oneClickStage, setOneClickStage] = useState<OneClickStage>("idle");
  const [oneClickMsg, setOneClickMsg] = useState("");
  const [resIdx, setResIdx] = useState(0);
  const [autoOpenAptools, setAutoOpenAptools] = useState(true);
  const [autoLaunchGame, setAutoLaunchGame] = useState(true);
  const [muteAudio, setMuteAudio] = useState(true);
  const [logFilter, setLogFilter] = useState<LogSourceFilter>("all");
  const [autoScroll, setAutoScroll] = useState(true);
  const [togglingBlankPwd, setTogglingBlankPwd] = useState(false);
  const [credBusy, setCredBusy] = useState(false);
  const [wizardExpanded, setWizardExpanded] = useState<boolean>(() => {
    try {
      return window.localStorage.getItem(ONBOARDING_DONE_KEY) !== "1";
    } catch {
      return true;
    }
  });
  const wizardManualOverrideRef = useRef(false);

  const logBoxRef = useRef<HTMLDivElement>(null);

  const runDiagnose = useCallback(
    async (toast = false): Promise<ChildSessionDiagReport | null> => {
      setCheckingEnv(true);
      try {
        const report = await childSessionBridge.diagnose();
        setDiag(report);
        setStatus(report.status);
        if (toast) {
          notify(
            report.ok
              ? `环境检测通过（${report.passed}/${report.total}）`
              : `检测完成：${report.passed}/${report.total} 项通过`,
          );
        }
        return report;
      } catch (err) {
        notify(String(err));
        return null;
      } finally {
        setCheckingEnv(false);
      }
    },
    [notify],
  );

  const refreshLogs = useCallback(async (limit = 1000) => {
    try {
      const feed = await childSessionBridge.getLogs(limit);
      setLogFeed(feed);
    } catch {
      // background poll
    }
  }, []);

  useEffect(() => {
    void runDiagnose(false);
    void refreshLogs(1000);
  }, [runDiagnose, refreshLogs]);

  // Adaptive low-CPU polling:
  // - Completely pauses when window is minimized/hidden (document.hidden)
  // - Never spawns 2 concurrent Python subprocesses every 2.5s
  // - On 'logs' tab: polls logs every 4s when active (9s when idle)
  // - On other tabs: polls status every 5s when active (12s when idle), logs only when active every 10s
  const pollActiveRef = useRef(false);
  pollActiveRef.current = Boolean(
    status?.hostRunning || status?.connected || (status?.activeChildSessionId ?? 0) > 0,
  );
  const activeTabRef = useRef<ChildSessionTab>(activeTab);
  activeTabRef.current = activeTab;

  useEffect(() => {
    let cancelled = false;
    let timerId: number | null = null;
    let tickCount = 0;

    const scheduleNext = () => {
      if (cancelled) return;
      const isLogs = activeTabRef.current === "logs";
      const isActive = pollActiveRef.current;
      const delayMs = isLogs
        ? isActive
          ? 4000
          : 9000
        : isActive
          ? 5000
          : 12000;
      timerId = window.setTimeout(runTick, delayMs);
    };

    const runTick = async () => {
      if (cancelled) return;
      if (typeof document !== "undefined" && document.hidden) {
        scheduleNext();
        return;
      }
      tickCount += 1;
      try {
        if (activeTabRef.current === "logs") {
          await refreshLogs(1000);
        } else {
          const st = await childSessionBridge.getStatus();
          if (!cancelled) setStatus(st);
          const nowActive = Boolean(
            st.hostRunning || st.connected || st.activeChildSessionId > 0,
          );
          if (nowActive && tickCount % 2 === 0) {
            await refreshLogs(60);
          }
        }
      } catch {
        // background poll
      }
      scheduleNext();
    };

    const handleVisibility = () => {
      if (typeof document !== "undefined" && !document.hidden) {
        if (timerId !== null) window.clearTimeout(timerId);
        void runTick();
      }
    };

    scheduleNext();
    document.addEventListener("visibilitychange", handleVisibility);
    return () => {
      cancelled = true;
      if (timerId !== null) window.clearTimeout(timerId);
      document.removeEventListener("visibilitychange", handleVisibility);
    };
  }, [refreshLogs]);

  const filteredLogs = useMemo(() => {
    const list = logFeed?.entries ?? [];
    if (logFilter === "all") return list;
    if (logFilter === "session") return list.filter((e) => e.source === "子会话");
    return list.filter((e) => e.source !== "子会话");
  }, [logFeed, logFilter]);

  useEffect(() => {
    if (activeTab !== "logs" || !autoScroll) return;
    const el = logBoxRef.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [filteredLogs.length, autoScroll, activeTab]);

  const runAction = async (fn: () => Promise<ChildSessionStatus>, okToast?: string) => {
    setBusy(true);
    try {
      const next = await fn();
      setStatus(next);
      void refreshLogs(1000);
      if (next.error) notify(next.error);
      else if (okToast) notify(okToast);
    } catch (err) {
      notify(String(err));
    } finally {
      setBusy(false);
    }
  };

  const handleRepair = async (): Promise<ChildSessionDiagReport | null> => {
    setRepairing(true);
    try {
      const report = await childSessionBridge.repair();
      setDiag(report);
      setStatus(report.status);
      void refreshLogs(1000);
      const summary =
        report.repairedActions.length > 0
          ? report.repairedActions.join(" · ")
          : report.ok
            ? "环境已全部就绪"
            : "已尝试修复，请查看未通过项";
      notify(summary);
      return report;
    } catch (err) {
      notify(String(err));
      return null;
    } finally {
      setRepairing(false);
    }
  };

  const handleRestoreDefaults = async () => {
    const ok = window.confirm(
      "一键恢复子会话设置将还原 APtools 修改过的系统项与本页偏好：\n\n" +
        "• 关闭并注销当前/残留后台子会话\n" +
        "• 恢复 Windows 子会话权限与空密码安全限制 (LimitBlankPasswordUse)\n" +
        "• 恢复/移除远程桌面硬件 GPU 策略与 Windows Hello 设置\n" +
        "• 清除本机 localhost 缓存凭据与临时计划任务\n" +
        "• 重置子会话分辨率、静音与首次引导偏好\n\n" +
        "确认一键恢复默认设置？",
    );
    if (!ok) return;
    setRestoring(true);
    try {
      const report = await childSessionBridge.restoreDefaults();
      setDiag(report);
      setStatus(report.status);
      setResIdx(0);
      setAutoOpenAptools(true);
      setAutoLaunchGame(true);
      setMuteAudio(true);
      setOneClickStage("idle");
      setOneClickMsg("");
      try {
        window.localStorage.removeItem(ONBOARDING_DONE_KEY);
      } catch {
        // ignore storage errors
      }
      void refreshLogs(1000);
      const summary =
        report.repairedActions.length > 0
          ? report.repairedActions.join(" · ")
          : "已恢复子会话默认设置";
      notify(summary);
    } catch (err) {
      notify(String(err));
    } finally {
      setRestoring(false);
    }
  };

  /**
   * 一键启用子会话方案：
   * 1) 检测环境 -> 2) 自动一键修复可修项 -> 3) 必要时开启子会话权限 -> 4) 启动后台子会话并拉起 APtools
   */
  const handleOneClickLaunch = async () => {
    const chosen = RESOLUTIONS[resIdx];
    setBusy(true);
    setOneClickStage("diagnose");
    setOneClickMsg("正在检测系统环境...");
    try {
      let report = await childSessionBridge.diagnose();
      setDiag(report);
      setStatus(report.status);

      if (!report.status.supportedEdition) {
        setOneClickStage("failed");
        setOneClickMsg(`当前系统（${report.status.edition}）不支持原生子会话，需升级专业版`);
        notify("当前 Windows 版本不支持原生子会话");
        wizardManualOverrideRef.current = false;
        setWizardExpanded(true);
        return;
      }

      if (!report.ok && (report.fixableCount > 0 || !report.status.childSessionsEnabled)) {
        setOneClickStage("repair");
        setOneClickMsg("检测到环境未就绪，正在自动执行一键修复...");
        report = await childSessionBridge.repair();
        setDiag(report);
        setStatus(report.status);
      }

      if (!report.status.childSessionsEnabled) {
        setOneClickStage("enable");
        setOneClickMsg("正在启用 Windows 子会话权限...");
        const enabledStatus = await childSessionBridge.enable();
        setStatus(enabledStatus);
        if (!enabledStatus.childSessionsEnabled) {
          setOneClickStage("failed");
          setOneClickMsg(enabledStatus.error || "子会话权限启用未完成，请允许 UAC 提权后重试");
          notify(enabledStatus.error || "启用子会话权限失败");
          return;
        }
      }

      setOneClickStage("start");
      setOneClickMsg(
        autoOpenAptools && autoLaunchGame
          ? "正在启动后台子会话，并准备自动弹出 APtools 与启动游戏..."
          : autoOpenAptools
            ? "正在启动后台子会话并弹出 APtools..."
            : autoLaunchGame
              ? "正在启动后台子会话并准备启动游戏..."
              : "正在启动后台子会话...",
      );
      let next = await childSessionBridge.start(
        chosen.width,
        chosen.height,
        autoOpenAptools,
        muteAudio,
      );
      setStatus(next);
      if (next.error) {
        void refreshLogs(1000);
        setOneClickStage("failed");
        setOneClickMsg(next.error);
        notify(next.error);
        return;
      }

      // Wait up to 30s for RDP connection + active child session ID to settle before launching apps.
      const sleepMs = (ms: number) => new Promise<void>((r) => setTimeout(r, ms));
      if (!next.connected || next.activeChildSessionId <= 0) {
        setOneClickMsg("等待后台子会话桌面连接就绪...");
        for (let i = 0; i < 35; i++) {
          await sleepMs(800);
          next = await childSessionBridge.getStatus();
          setStatus(next);
          if (next.error) {
            void refreshLogs(1000);
            setOneClickStage("failed");
            setOneClickMsg(next.error);
            notify(next.error);
            return;
          }
          if (next.connected && next.activeChildSessionId > 0) break;
        }
      }

      // Auto-launch APtools & game once the child session desktop is connected.
      let gameLaunched = false;
      let gameAlreadyRunning = false;
      let gameWarn = "";
      if (next.connected && next.activeChildSessionId > 0 && (autoLaunchGame || autoOpenAptools)) {
        if (autoOpenAptools) {
          // Give start()'s auto-launch APtools a moment to appear, then launch/pop if needed.
          if (!next.aptoolsRunningInChild) {
            await sleepMs(1800);
            next = await childSessionBridge.getStatus();
            setStatus(next);
          }
          setOneClickMsg("正在子会话前台弹出 APtools...");
          try {
            next = next.aptoolsRunningInChild
              ? await childSessionBridge.sendCommand("pop_aptools")
              : await childSessionBridge.launchApp("aptools");
            setStatus(next);
          } catch {
            // ignore transient pop errors; continue to launch game
          }
        }
        if (autoLaunchGame) {
          // Brief pause so sequential SYSTEM task launches never collide on sys_launch_req.json.
          if (autoOpenAptools) await sleepMs(1200);
          try {
            const feed = await childSessionBridge.getLogs(12);
            setLogFeed(feed);
            gameAlreadyRunning = Boolean(feed.gameRunningInChild);
          } catch {
            // proceed to attempt launch
          }
          if (!gameAlreadyRunning) {
            setOneClickMsg("子会话已就绪，正在自动启动游戏...");
            for (let attempt = 0; attempt < 2 && !gameLaunched; attempt++) {
              if (attempt > 0) await sleepMs(1500);
              try {
                next = await childSessionBridge.launchApp("game");
                setStatus(next);
                if (!next.error) {
                  gameLaunched = true;
                  gameWarn = "";
                } else {
                  gameWarn = next.error;
                }
              } catch (gameErr) {
                gameWarn = String(gameErr);
              }
            }
          }
        }
      }

      void refreshLogs(1000);
      setOneClickStage("done");
      const sidLabel =
        next.activeChildSessionId > 0
          ? `后台子会话 #${next.activeChildSessionId}`
          : "后台子会话";
      const summaryParts: string[] = [`${sidLabel} 已就绪`];
      if (autoOpenAptools) summaryParts.push("已弹出 APtools");
      if (autoLaunchGame) {
        if (gameLaunched) summaryParts.push("已自动启动游戏");
        else if (gameAlreadyRunning) summaryParts.push("游戏已在运行");
      }
      const summaryText = summaryParts.join(" · ");
      setOneClickMsg(gameWarn ? `${summaryText}（启动游戏提示：${gameWarn}）` : summaryText);
      notify(gameWarn ? `${summaryText}；自动启动游戏未完成：${gameWarn}` : summaryText);
      setActiveTab("enable");
    } catch (err) {
      setOneClickStage("failed");
      setOneClickMsg(String(err));
      notify(String(err));
    } finally {
      setBusy(false);
    }
  };

  useEffect(() => {
    if (status?.connected || (status?.activeChildSessionId ?? 0) > 0) {
      try {
        window.localStorage.setItem(ONBOARDING_DONE_KEY, "1");
      } catch {
        // ignore storage errors
      }
      if (!wizardManualOverrideRef.current && diag?.ok && !diag?.rebootRecommended) {
        setWizardExpanded(false);
      }
    }
  }, [status?.connected, status?.activeChildSessionId, diag?.ok, diag?.rebootRecommended]);

  useEffect(() => {
    if (!diag || wizardManualOverrideRef.current) return;
    if (!diag.ok || diag.rebootRecommended) {
      setWizardExpanded(true);
    }
  }, [diag]);

  const handleToggleBlankPassword = async (allow: boolean) => {
    if (allow) {
      const ok = window.confirm(
        "将临时关闭 Windows「使用空密码的本地账户只允许控制台登录」策略（LimitBlankPasswordUse=0），以便无密码本地账户连接子会话。\n\n注意：这会降低局域网安全性，建议事后在此处点击「恢复禁止空密码登录」，或直接设置开机密码。\n\n确认允许无密码连接？",
      );
      if (!ok) return;
    }
    setTogglingBlankPwd(true);
    try {
      const report = await childSessionBridge.setBlankPasswordPolicy(allow);
      setDiag(report);
      setStatus(report.status);
      void refreshLogs(1000);
      notify(
        allow
          ? "已允许无密码本地账户连接子会话"
          : "已恢复禁止无密码远程登录安全策略",
      );
    } catch (err) {
      notify(String(err));
    } finally {
      setTogglingBlankPwd(false);
    }
  };

  const handleOpenSettings = async (page: "signin" | "activation" | "rdp") => {
    try {
      await childSessionBridge.openWindowsSettings(page);
    } catch (err) {
      notify(String(err));
    }
  };

  const handleReboot = async () => {
    const ok = window.confirm(
      "远程桌面 / 硬件 GPU 策略已写入，重启电脑后即可完全生效。\n\n请先保存好其他软件里的未保存内容，确认立即重启电脑？",
    );
    if (!ok) return;
    try {
      await childSessionBridge.rebootSystem();
      notify("将在 3 秒后重启电脑...");
    } catch (err) {
      notify(String(err));
    }
  };

  const handleClearCredentials = async () => {
    setCredBusy(true);
    try {
      const report = await childSessionBridge.clearSavedCredentials();
      setDiag(report);
      setStatus(report.status);
      void refreshLogs(1000);
      notify(report.repairedActions[0] || "已清除本机旧凭据");
    } catch (err) {
      notify(String(err));
    } finally {
      setCredBusy(false);
    }
  };

  const handlePrimeMsaCache = async () => {
    setCredBusy(true);
    try {
      const report = await childSessionBridge.primeMsaPasswordCache();
      setDiag(report);
      setStatus(report.status);
      void refreshLogs(1000);
      notify(report.repairedActions[0] || "已弹出微软密码缓存同步窗口");
    } catch (err) {
      notify(String(err));
    } finally {
      setCredBusy(false);
    }
  };

  const handleLogoff = () => {
    const sid = status?.activeChildSessionId ?? 0;
    const msg =
      sid > 0
        ? `注销子会话 (#${sid}) 会彻底关闭其中所有程序（包括游戏和任务）并释放内存/显存，确认注销？`
        : "当前未检测到活动预览窗，点击确认将扫描并注销残留后台子会话、同时清理预览状态。确认继续？";
    if (!window.confirm(msg)) {
      return;
    }
    void runAction(() => childSessionBridge.sendCommand("logoff"), "已注销后台子会话");
  };

  const handleCopyLogs = () => {
    const text = filteredLogs
      .map((e) => `${e.time || "--:--:--"} [${e.source}] ${e.message}`)
      .join("\n");
    if (!text) return;
    void navigator.clipboard.writeText(text).then(
      () => notify(`已复制 ${filteredLogs.length} 条日志`),
      () => notify("复制失败"),
    );
  };

  const chosen = RESOLUTIONS[resIdx];
  const running = Boolean(status?.hostRunning);
  const connected = Boolean(status?.connected);
  const hasActiveSession = Boolean(status && status.activeChildSessionId > 0);
  const taskActiveRecently = Boolean(
    logFeed &&
      (logFeed.activePythonWorkers > 0 ||
        (logFeed.lastActivitySecondsAgo >= 0 && logFeed.lastActivitySecondsAgo <= 15)),
  );
  const recentLogs = useMemo(() => (logFeed?.entries ?? []).slice(-6), [logFeed]);
  const failedChecks = useMemo(
    () => (diag?.checks ?? []).filter((c) => !c.ok),
    [diag],
  );
  const accountInfo = diag?.accountInfo ?? null;
  const isMicrosoftAccount =
    accountInfo?.accountType === "microsoft" || accountInfo?.accountType === "azuread";
  const step1Done = Boolean(diag?.ok && !diag?.rebootRecommended);
  const step3Done = Boolean(connected || hasActiveSession);

  const TABS: ReadonlyArray<{
    id: ChildSessionTab;
    label: string;
    icon: typeof Play;
  }> = [
    { id: "enable", label: "启用", icon: Rocket },
    { id: "env", label: "环境检测与修复", icon: Wrench },
    { id: "logs", label: "子会话日志", icon: ScrollText },
    { id: "guide", label: "使用说明", icon: BookOpen },
  ];

  const oneClickBusy =
    busy &&
    (oneClickStage === "diagnose" ||
      oneClickStage === "repair" ||
      oneClickStage === "enable" ||
      oneClickStage === "start");

  return (
    <div className="h-full w-full flex flex-col overflow-hidden">
      {/* Module Top Bar with 4 Dedicated Sub-Page Tabs */}
      <header className="shrink-0 px-6 py-3.5 border-b border-[var(--border-subtle)] bg-[var(--bg-panel)] flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2.5">
          <Monitor className="w-5 h-5 text-[var(--accent)]" />
          <h1 className="text-[19px] font-bold tracking-[-0.015em] text-[var(--text-primary)]">
            后台子会话
          </h1>
          {status && (
            <span
              className="h-6.5 px-2.5 rounded-full border text-[12px] font-semibold inline-flex items-center gap-1.5 tabular"
              style={{
                backgroundColor: connected
                  ? "var(--success-soft)"
                  : hasActiveSession
                    ? "var(--bg-active)"
                    : "var(--bg-elevated)",
                borderColor: connected
                  ? "var(--success)"
                  : hasActiveSession
                    ? "var(--accent)"
                    : "var(--border-subtle)",
                color: connected
                  ? "var(--success)"
                  : hasActiveSession
                    ? "var(--accent)"
                    : "var(--text-secondary)",
              }}
            >
              {connected
                ? status.background
                  ? `后台挂机 · #${status.activeChildSessionId}`
                  : `预览已连 · #${status.activeChildSessionId}`
                : hasActiveSession
                  ? `后台驻留 · #${status.activeChildSessionId}`
                  : status.state || "未启动"}
            </span>
          )}
        </div>

        <button type="button" disabled={busy} onClick={handleLogoff}
          title="核对并注销后台子会话，预览断开时也可检查残留会话"
          className="rounded-lg px-3 py-2 text-sm text-white font-semibold disabled:opacity-45"
          style={{backgroundColor: "var(--danger)"}}>结束运行（注销）</button>
        <nav aria-label="后台子会话分页" className="flex items-center gap-1.5 flex-wrap">
          <button
            type="button"
            onClick={() => {
              wizardManualOverrideRef.current = true;
              setActiveTab("enable");
              setWizardExpanded((v) => !v);
            }}
            className="h-8.5 px-3 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] hover:border-[var(--accent)] text-[12.5px] font-semibold text-[var(--text-primary)] inline-flex items-center gap-1.5 cursor-pointer mr-1"
          >
            <Sparkles className="w-3.5 h-3.5 text-[var(--accent)]" />
            <span>首次配置引导</span>
            {wizardExpanded && activeTab === "enable" ? (
              <ChevronUp className="w-3.5 h-3.5 text-[var(--text-muted)]" />
            ) : (
              <ChevronDown className="w-3.5 h-3.5 text-[var(--text-muted)]" />
            )}
          </button>

          {TABS.map((tab) => {
            const Icon = tab.icon;
            const active = activeTab === tab.id;
            return (
              <button
                key={tab.id}
                type="button"
                onClick={() => setActiveTab(tab.id)}
                className="h-8.5 px-3.5 rounded-lg text-[13.5px] inline-flex items-center gap-1.5 cursor-pointer"
                style={{
                  backgroundColor: active ? "var(--bg-active)" : "transparent",
                  color: active ? "var(--accent)" : "var(--text-secondary)",
                  fontWeight: active ? 600 : 500,
                }}
              >
                <Icon className="w-4 h-4 shrink-0" />
                <span>{tab.label}</span>
                {tab.id === "env" && diag && (
                  <span
                    className="px-1.5 py-0.2 rounded text-[11px] font-semibold tabular"
                    style={{
                      backgroundColor: diag.ok ? "var(--success-soft)" : "var(--warning-soft)",
                      color: diag.ok ? "var(--success)" : "var(--warning)",
                    }}
                  >
                    {diag.passed}/{diag.total}
                  </span>
                )}
                {tab.id === "logs" && taskActiveRecently && (
                  <span
                    className="w-2 h-2 rounded-full animate-pulse"
                    style={{ backgroundColor: "var(--success)" }}
                  />
                )}
              </button>
            );
          })}
        </nav>
      </header>

      {/* Active Page Body */}
      <div className="flex-1 min-h-0 flex flex-col overflow-hidden px-6 py-5">
        {/* TAB 1: 启用 */}
        {activeTab === "enable" && (
          <div className="flex-1 min-h-0 overflow-y-auto space-y-4 pr-0.5">
            {/* First-Time Setup Wizard (auto-opens when environment isn't ready or first use) */}
            {wizardExpanded && (
              <section className="az-card p-5 space-y-4 border-[var(--accent)]/40">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <Sparkles className="w-4.5 h-4.5 text-[var(--accent)]" />
                    <h2 className="text-[15.5px] font-bold text-[var(--text-primary)]">
                      子会话首次开启引导
                    </h2>
                    {diag && (
                      <span
                        className="px-2 py-0.5 rounded-md text-[12px] font-semibold tabular"
                        style={{
                          backgroundColor: diag.ok ? "var(--success-soft)" : "var(--warning-soft)",
                          color: diag.ok ? "var(--success)" : "var(--warning)",
                        }}
                      >
                        环境 {diag.passed}/{diag.total}
                      </span>
                    )}
                  </div>
                  <button
                    type="button"
                    onClick={() => {
                      wizardManualOverrideRef.current = true;
                      setWizardExpanded(false);
                    }}
                    className="h-7.5 px-2.5 rounded-lg text-[12.5px] font-medium text-[var(--text-secondary)] hover:text-[var(--text-primary)] hover:bg-[var(--bg-elevated)] cursor-pointer"
                  >
                    收起引导
                  </button>
                </div>

                {/* Reboot Recommended Banner (after enabling RDP / Hardware GPU policy) */}
                {diag?.rebootRecommended && (
                  <div className="rounded-xl border border-[var(--warning)]/60 bg-[var(--warning-soft)] px-4 py-3 flex flex-wrap items-center justify-between gap-3">
                    <div className="flex items-start gap-2.5 min-w-0">
                      <AlertTriangle className="w-4.5 h-4.5 text-[var(--warning)] shrink-0 mt-0.5" />
                      <div className="text-[13px] text-[var(--text-primary)] space-y-0.5">
                        <div className="font-bold text-[var(--warning)]">
                          系统策略已写入，建议重启电脑使其完全生效
                        </div>
                        {diag.rebootReasons && diag.rebootReasons.length > 0 && (
                          <div className="text-[12.5px] text-[var(--text-secondary)]">
                            {diag.rebootReasons.join(" · ")}
                          </div>
                        )}
                      </div>
                    </div>
                    <button
                      type="button"
                      onClick={() => void handleReboot()}
                      className="h-8.5 px-3.5 rounded-lg text-[12.5px] font-semibold inline-flex items-center gap-1.5 cursor-pointer shrink-0"
                      style={{ backgroundColor: "var(--warning)", color: "#FFFFFF" }}
                    >
                      <Power className="w-3.5 h-3.5" />
                      <span>立即重启电脑</span>
                    </button>
                  </div>
                )}

                <div className="grid grid-cols-1 lg:grid-cols-3 gap-3">
                  {/* STEP 1: Environment Check & One-Click Repair */}
                  <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] p-4 flex flex-col justify-between gap-3">
                    <div className="space-y-2">
                      <div className="flex items-center justify-between gap-2">
                        <span className="text-[13.5px] font-bold text-[var(--text-primary)]">
                          1. 环境检测与一键修复
                        </span>
                        {step1Done ? (
                          <CheckCircle2 className="w-4.5 h-4.5 text-[var(--success)] shrink-0" />
                        ) : (
                          <span className="px-1.5 py-0.2 rounded text-[11px] font-semibold bg-[var(--warning-soft)] text-[var(--warning)]">
                            待处理
                          </span>
                        )}
                      </div>

                      {diag && !diag.status.supportedEdition ? (
                        <div className="space-y-2 text-[12.5px] text-[var(--danger)]">
                          <div>
                            当前为 <span className="font-semibold">{diag.status.edition}</span>（家庭版不含原生子会话），需升级至 Windows 专业版。
                          </div>
                          <button
                            type="button"
                            onClick={() => void handleOpenSettings("activation")}
                            className="h-8 px-3 rounded-lg border border-[var(--danger)]/60 bg-[var(--bg-panel)] text-[var(--danger)] text-[12px] font-semibold inline-flex items-center gap-1.5 cursor-pointer"
                          >
                            <ExternalLink className="w-3.5 h-3.5" />
                            <span>打开系统激活升级专业版</span>
                          </button>
                        </div>
                      ) : failedChecks.length > 0 ? (
                        <div className="space-y-1.5">
                          <div className="flex flex-wrap gap-1.5">
                            {failedChecks.map((item) => (
                              <span
                                key={item.id}
                                className="px-2 py-0.5 rounded-md text-[11.5px] font-medium bg-[var(--bg-panel)] border border-[var(--danger)]/40 text-[var(--danger)]"
                              >
                                {item.label}：{item.detail}
                              </span>
                            ))}
                          </div>
                        </div>
                      ) : (
                        <div className="text-[12.5px] text-[var(--success)] font-medium">
                          环境已就绪
                        </div>
                      )}
                    </div>

                    <div className="flex flex-wrap items-center gap-2 pt-1">
                      <button
                        type="button"
                        disabled={repairing || checkingEnv || restoring}
                        onClick={() => void handleRepair()}
                        className="h-8.5 px-3.5 rounded-lg text-[12.5px] font-semibold inline-flex items-center gap-1.5 cursor-pointer disabled:opacity-50"
                        style={{
                          backgroundColor: failedChecks.length > 0 ? "var(--accent)" : "var(--bg-panel)",
                          color: failedChecks.length > 0 ? "var(--accent-fg)" : "var(--text-primary)",
                          border: failedChecks.length > 0 ? "none" : "1px solid var(--border-subtle)",
                        }}
                      >
                        <Wrench className={`w-3.5 h-3.5 ${repairing ? "animate-spin" : ""}`} />
                        <span>{repairing ? "修复中..." : "一键修复环境"}</span>
                      </button>

                      <button
                        type="button"
                        disabled={checkingEnv || repairing || restoring}
                        onClick={() => void runDiagnose(true)}
                        className="h-8.5 px-2.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-panel)] hover:border-[var(--accent)] text-[12px] font-medium text-[var(--text-secondary)] inline-flex items-center gap-1 cursor-pointer disabled:opacity-50"
                      >
                        <RefreshCw className={`w-3.5 h-3.5 ${checkingEnv ? "animate-spin" : ""}`} />
                        <span>复检</span>
                      </button>

                      <button
                        type="button"
                        disabled={restoring || repairing || checkingEnv}
                        onClick={() => void handleRestoreDefaults()}
                        className="h-8.5 px-2.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-panel)] hover:border-[var(--warning)] hover:text-[var(--warning)] text-[12px] font-medium text-[var(--text-secondary)] inline-flex items-center gap-1 cursor-pointer disabled:opacity-50"
                        title="将 APtools 修改过的子会话系统策略与本页偏好一键恢复为默认状态"
                      >
                        <RotateCcw className={`w-3.5 h-3.5 ${restoring ? "animate-spin" : ""}`} />
                        <span>{restoring ? "恢复中..." : "一键恢复设置"}</span>
                      </button>
                    </div>
                  </div>

                  {/* STEP 2: Windows Account & Password Preparation */}
                  <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] p-4 flex flex-col justify-between gap-3">
                    <div className="space-y-2">
                      <div className="flex items-center justify-between gap-2">
                        <span className="text-[13.5px] font-bold text-[var(--text-primary)]">
                          2. 登录密码准备
                        </span>
                        <span className="px-2 py-0.5 rounded-md text-[11.5px] font-semibold bg-[var(--bg-panel)] border border-[var(--border-subtle)] text-[var(--text-secondary)] inline-flex items-center gap-1">
                          <KeyRound className="w-3 h-3 text-[var(--accent)]" />
                          <span>{accountInfo?.accountLabel || "本地账户"}</span>
                        </span>
                      </div>

                      {accountInfo?.loginHint && (
                        <div className="text-[12px] font-mono text-[var(--text-secondary)] truncate">
                          账户：{accountInfo.loginHint}
                        </div>
                      )}

                      {isMicrosoftAccount ? (
                        <div className="text-[12.5px] text-[var(--text-primary)] leading-relaxed space-y-1">
                          <div>
                            弹窗请填 <span className="font-bold text-[var(--accent)]">微软账户网页密码</span>（<span className="font-semibold text-[var(--danger)]">不要填 4 位 PIN</span>）。
                          </div>
                          <div className="text-[12px] text-[var(--text-secondary)]">
                            {accountInfo?.passwordlessHelloOnly ? (
                              <span className="text-[var(--warning)] font-semibold">
                                检测到「仅允许 Windows Hello」，请先点步骤 1 一键修复，再点下方「同步微软密码缓存」；
                              </span>
                            ) : (
                              <span>若输对密码仍报「你的凭据不工作 / 登录没有成功」，点下方「同步微软密码缓存」（或 Win+L 锁屏用密码登一次）并「清除旧凭据」即可。</span>
                            )}
                          </div>
                        </div>
                      ) : (
                        <div className="text-[12.5px] text-[var(--text-primary)] leading-relaxed">
                          弹窗中填开机密码并勾选「记住我的凭据」。
                          {accountInfo?.blankPasswordRestricted ? (
                            <span className="text-[var(--warning)] font-medium">
                              {" "}如果电脑没设开机密码，点下方一键放行或先设密码：
                            </span>
                          ) : (
                            <span className="text-[var(--success)] font-medium">
                              {" "}当前已允许无密码本地账户直接连接。
                            </span>
                          )}
                        </div>
                      )}
                    </div>

                    <div className="flex flex-wrap items-center gap-2 pt-1">
                      {isMicrosoftAccount && (
                        <button
                          type="button"
                          disabled={credBusy}
                          onClick={() => void handlePrimeMsaCache()}
                          className="h-8.5 px-3 rounded-lg text-[12px] font-semibold inline-flex items-center gap-1 cursor-pointer disabled:opacity-50"
                          style={{ backgroundColor: "var(--accent)", color: "var(--accent-fg)" }}
                        >
                          <KeyRound className="w-3.5 h-3.5" />
                          <span>同步微软密码缓存</span>
                        </button>
                      )}

                      <button
                        type="button"
                        disabled={credBusy}
                        onClick={() => void handleClearCredentials()}
                        className="h-8.5 px-3 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-panel)] hover:border-[var(--accent)] text-[12px] font-medium text-[var(--text-primary)] inline-flex items-center gap-1 cursor-pointer disabled:opacity-50"
                      >
                        <RefreshCw className={`w-3.5 h-3.5 text-[var(--accent)] ${credBusy ? "animate-spin" : ""}`} />
                        <span>清除旧凭据</span>
                      </button>

                      <button
                        type="button"
                        onClick={() => void handleOpenSettings("signin")}
                        className="h-8.5 px-3 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-panel)] hover:border-[var(--accent)] text-[12px] font-medium text-[var(--text-primary)] inline-flex items-center gap-1 cursor-pointer"
                      >
                        <ExternalLink className="w-3.5 h-3.5 text-[var(--accent)]" />
                        <span>登录密码设置</span>
                      </button>

                      {!isMicrosoftAccount && accountInfo && (
                        accountInfo.blankPasswordRestricted ? (
                          <button
                            type="button"
                            disabled={togglingBlankPwd}
                            onClick={() => void handleToggleBlankPassword(true)}
                            className="h-8.5 px-3 rounded-lg border border-[var(--warning)]/60 bg-[var(--warning-soft)] text-[var(--warning)] text-[12px] font-semibold inline-flex items-center gap-1 cursor-pointer disabled:opacity-50"
                          >
                            <ShieldAlert className="w-3.5 h-3.5" />
                            <span>{togglingBlankPwd ? "处理中..." : "一键允许无密码连接"}</span>
                          </button>
                        ) : (
                          <button
                            type="button"
                            disabled={togglingBlankPwd}
                            onClick={() => void handleToggleBlankPassword(false)}
                            className="h-8.5 px-3 rounded-lg border border-[var(--success)]/50 bg-[var(--success-soft)] text-[var(--success)] text-[12px] font-semibold inline-flex items-center gap-1 cursor-pointer disabled:opacity-50"
                          >
                            <ShieldCheck className="w-3.5 h-3.5" />
                            <span>{togglingBlankPwd ? "处理中..." : "恢复禁止空密码登录"}</span>
                          </button>
                        )
                      )}
                    </div>
                  </div>

                  {/* STEP 3: One-Click Connect */}
                  <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] p-4 flex flex-col justify-between gap-3">
                    <div className="space-y-2">
                      <div className="flex items-center justify-between gap-2">
                        <span className="text-[13.5px] font-bold text-[var(--text-primary)]">
                          3. 一键启动子会话
                        </span>
                        {step3Done ? (
                          <CheckCircle2 className="w-4.5 h-4.5 text-[var(--success)] shrink-0" />
                        ) : (
                          <span className="px-1.5 py-0.2 rounded text-[11px] font-semibold bg-[var(--bg-active)] text-[var(--accent)]">
                            {chosen.label}
                          </span>
                        )}
                      </div>
                    </div>

                    <div className="flex flex-wrap items-center gap-2 pt-1">
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() => void handleOneClickLaunch()}
                        className="h-8.5 px-4 rounded-lg text-[12.5px] font-semibold inline-flex items-center gap-1.5 cursor-pointer disabled:opacity-50"
                        style={{ backgroundColor: "var(--accent)", color: "var(--accent-fg)" }}
                      >
                        {oneClickBusy ? (
                          <Loader2 className="w-3.5 h-3.5 animate-spin" />
                        ) : (
                          <Rocket className="w-3.5 h-3.5" />
                        )}
                        <span>{step3Done ? "前置/重连预览" : "立即启动子会话"}</span>
                      </button>
                    </div>
                  </div>
                </div>
              </section>
            )}

            {/* Live Background Health Strip */}
            <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
              <div className="az-card px-4 py-3 flex items-center justify-between">
                <span className="text-[13px] font-medium text-[var(--text-secondary)]">
                  子会话游戏
                </span>
                <span
                  className="text-[14px] font-bold inline-flex items-center gap-1.5"
                  style={{
                    color: logFeed?.gameRunningInChild ? "var(--success)" : "var(--text-muted)",
                  }}
                >
                  <span
                    className="w-2 h-2 rounded-full"
                    style={{
                      backgroundColor: logFeed?.gameRunningInChild
                        ? "var(--success)"
                        : "var(--text-muted)",
                    }}
                  />
                  {logFeed?.gameRunningInChild ? "运行中" : "未运行"}
                </span>
              </div>

              <div className="az-card px-4 py-3 flex items-center justify-between">
                <span className="text-[13px] font-medium text-[var(--text-secondary)]">
                  子会话 APtools
                </span>
                <span
                  className="text-[14px] font-bold inline-flex items-center gap-1.5"
                  style={{
                    color: logFeed?.aptoolsRunningInChild ? "var(--accent)" : "var(--text-muted)",
                  }}
                >
                  <span
                    className="w-2 h-2 rounded-full"
                    style={{
                      backgroundColor: logFeed?.aptoolsRunningInChild
                        ? "var(--accent)"
                        : "var(--text-muted)",
                    }}
                  />
                  {logFeed?.aptoolsRunningInChild ? "运行中" : "未运行"}
                </span>
              </div>

              <div className="az-card px-4 py-3 flex items-center justify-between">
                <span className="text-[13px] font-medium text-[var(--text-secondary)]">
                  后台活跃度
                </span>
                <span
                  className="text-[14px] font-bold tabular inline-flex items-center gap-1.5"
                  style={{
                    color: taskActiveRecently ? "var(--success)" : "var(--text-secondary)",
                  }}
                >
                  <Activity className="w-3.5 h-3.5" />
                  {logFeed ? formatAgo(logFeed.lastActivitySecondsAgo) : "检测中"}
                </span>
              </div>
            </div>

            {/* Primary Control & One-Click Launch Card */}
            <section className="az-card p-5 space-y-5">
              {/* Settings Row */}
              <div className="flex flex-wrap items-end justify-between gap-4">
                <div className="space-y-1.5">
                  <div className="text-[13px] font-semibold text-[var(--text-secondary)]">
                    分辨率
                  </div>
                  <div className="grid grid-cols-3 gap-2 w-[360px] max-w-full">
                    {RESOLUTIONS.map((r, idx) => (
                      <button
                        key={r.label}
                        type="button"
                        disabled={running || busy}
                        onClick={() => setResIdx(idx)}
                        className={`h-9 rounded-lg border text-[13px] font-semibold tabular cursor-pointer disabled:opacity-50 ${
                          resIdx === idx
                            ? "border-[var(--accent)] bg-[var(--bg-active)] text-[var(--accent)]"
                            : "border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[var(--text-primary)] hover:border-[var(--border-strong)]"
                        }`}
                      >
                        {r.label}
                      </button>
                    ))}
                  </div>
                </div>

                <div className="flex flex-wrap items-center gap-2">
                  <label className="h-9 px-3 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] inline-flex items-center gap-2 text-[13px] font-medium text-[var(--text-primary)] cursor-pointer select-none">
                    <input
                      type="checkbox"
                      checked={autoOpenAptools}
                      onChange={(e) => setAutoOpenAptools(e.target.checked)}
                      className="w-3.5 h-3.5 accent-[var(--accent)] cursor-pointer"
                    />
                    <span>自动弹出 APtools</span>
                  </label>

                  <label className="h-9 px-3 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] inline-flex items-center gap-2 text-[13px] font-medium text-[var(--text-primary)] cursor-pointer select-none">
                    <input
                      type="checkbox"
                      checked={autoLaunchGame}
                      onChange={(e) => setAutoLaunchGame(e.target.checked)}
                      className="w-3.5 h-3.5 accent-[var(--accent)] cursor-pointer"
                    />
                    <span>自动启动游戏</span>
                  </label>

                  <button
                    type="button"
                    disabled={running || busy}
                    onClick={() => setMuteAudio((v) => !v)}
                    className="h-9 px-3 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] hover:border-[var(--border-strong)] inline-flex items-center gap-1.5 text-[13px] font-medium text-[var(--text-primary)] cursor-pointer disabled:opacity-50"
                  >
                    {muteAudio ? (
                      <VolumeX className="w-4 h-4 text-[var(--text-muted)]" />
                    ) : (
                      <Volume2 className="w-4 h-4 text-[var(--accent)]" />
                    )}
                    <span>{muteAudio ? "静音" : "有声"}</span>
                  </button>
                </div>
              </div>

              {/* Action Area */}
              {running ? (
                <div className="space-y-3 pt-1">
                  <div className="flex flex-wrap items-center gap-2.5">
                    <button
                      type="button"
                      disabled={busy || !connected}
                      onClick={() =>
                        void runAction(
                          () => childSessionBridge.sendCommand("pop_aptools"),
                          "已在子会话前台弹出 APtools",
                        )
                      }
                      className="h-10 px-4.5 rounded-xl text-[14px] font-semibold inline-flex items-center gap-2 cursor-pointer disabled:opacity-40"
                      style={{ backgroundColor: "var(--accent)", color: "var(--accent-fg)" }}
                    >
                      <AppWindow className="w-4 h-4" />
                      <span>{status?.aptoolsRunningInChild ? "弹出 APtools" : "打开 APtools"}</span>
                    </button>

                    <button
                      type="button"
                      disabled={busy || !connected}
                      onClick={() =>
                        void runAction(
                          () => childSessionBridge.sendCommand("show_cursor"),
                          "已解锁并显示子会话鼠标",
                        )
                      }
                      className="h-10 px-4 rounded-xl border border-[var(--accent)]/60 bg-[var(--bg-active)] text-[var(--accent)] text-[14px] font-semibold inline-flex items-center gap-1.5 cursor-pointer disabled:opacity-40"
                    >
                      <MousePointer2 className="w-4 h-4" />
                      <span>显示鼠标</span>
                    </button>

                    <button
                      type="button"
                      disabled={busy || !connected}
                      onClick={() =>
                        void runAction(() => childSessionBridge.launchApp("game"), "已在子会话直接启动游戏")
                      }
                      className="h-10 px-4 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] hover:border-[var(--accent)] text-[14px] font-medium inline-flex items-center gap-1.5 cursor-pointer disabled:opacity-40"
                    >
                      <Gamepad2 className="w-4 h-4 text-[var(--accent)]" />
                      <span>启动游戏</span>
                    </button>

                  </div>

                  <div className="flex flex-wrap items-center gap-2 pt-3 border-t border-[var(--border-subtle)]">
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => void runAction(() => childSessionBridge.sendCommand("pip"))}
                      className={`h-9 px-3 rounded-lg border text-[13px] font-medium inline-flex items-center gap-1.5 cursor-pointer disabled:opacity-50 ${
                        status?.pip
                          ? "border-[var(--accent)] bg-[var(--bg-active)] text-[var(--accent)]"
                          : "border-[var(--border-subtle)] bg-[var(--bg-elevated)] hover:border-[var(--accent)] text-[var(--text-primary)]"
                      }`}
                    >
                      <PictureInPicture2 className="w-3.5 h-3.5 text-[var(--accent)]" />
                      <span>{status?.pip ? "还原大窗" : "小窗"}</span>
                    </button>

                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => void runAction(() => childSessionBridge.sendCommand("topmost"))}
                      className={`h-9 px-3 rounded-lg border text-[13px] font-medium inline-flex items-center gap-1.5 cursor-pointer disabled:opacity-50 ${
                        status?.topmost
                          ? "border-[var(--accent)] bg-[var(--bg-active)] text-[var(--accent)]"
                          : "border-[var(--border-subtle)] bg-[var(--bg-elevated)] hover:border-[var(--accent)] text-[var(--text-primary)]"
                      }`}
                    >
                      {status?.topmost ? (
                        <PinOff className="w-3.5 h-3.5 text-[var(--accent)]" />
                      ) : (
                        <Pin className="w-3.5 h-3.5 text-[var(--accent)]" />
                      )}
                      <span>{status?.topmost ? "取消置顶" : "置顶"}</span>
                    </button>

                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => void runAction(() => childSessionBridge.sendCommand("fullscreen"))}
                      className={`h-9 px-3 rounded-lg border text-[13px] font-medium inline-flex items-center gap-1.5 cursor-pointer disabled:opacity-50 ${
                        status?.fullscreen
                          ? "border-[var(--accent)] bg-[var(--bg-active)] text-[var(--accent)]"
                          : "border-[var(--border-subtle)] bg-[var(--bg-elevated)] hover:border-[var(--accent)] text-[var(--text-primary)]"
                      }`}
                    >
                      {status?.fullscreen ? (
                        <Minimize2 className="w-3.5 h-3.5 text-[var(--accent)]" />
                      ) : (
                        <Maximize2 className="w-3.5 h-3.5 text-[var(--accent)]" />
                      )}
                      <span>{status?.fullscreen ? "退出全屏" : "全屏"}</span>
                    </button>

                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => void runAction(() => childSessionBridge.sendCommand("readonly"))}
                      className={`h-9 px-3 rounded-lg border text-[13px] font-medium inline-flex items-center gap-1.5 cursor-pointer disabled:opacity-50 ${
                        status?.readonly
                          ? "border-[var(--warning)] bg-[var(--warning-soft)] text-[var(--warning)]"
                          : "border-[var(--border-subtle)] bg-[var(--bg-elevated)] hover:border-[var(--accent)] text-[var(--text-primary)]"
                      }`}
                    >
                      {status?.readonly ? (
                        <EyeOff className="w-3.5 h-3.5" />
                      ) : (
                        <Eye className="w-3.5 h-3.5 text-[var(--accent)]" />
                      )}
                      <span>{status?.readonly ? "解除只读" : "只读"}</span>
                    </button>

                    <button
                      type="button"
                      disabled={busy}
                      onClick={() =>
                        void runAction(
                          () => childSessionBridge.sendCommand("background"),
                          status?.background ? "子会话窗口已切回前台" : "子会话已切入后台（任务继续全速运行）",
                        )
                      }
                      className={`h-9 px-3 rounded-lg border text-[13px] font-medium inline-flex items-center gap-1.5 cursor-pointer disabled:opacity-50 ${
                        status?.background
                          ? "border-[var(--accent)] bg-[var(--bg-active)] text-[var(--accent)]"
                          : "border-[var(--border-subtle)] bg-[var(--bg-elevated)] hover:border-[var(--accent)] text-[var(--text-primary)]"
                      }`}
                    >
                      <Minimize2 className="w-3.5 h-3.5 text-[var(--accent)]" />
                      <span>{status?.background ? "切回前台" : "切后台"}</span>
                    </button>

                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => void runAction(() => childSessionBridge.sendCommand("focus"))}
                      className="h-9 px-3 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] hover:border-[var(--accent)] text-[13px] font-medium inline-flex items-center gap-1.5 cursor-pointer disabled:opacity-50"
                    >
                      <Monitor className="w-3.5 h-3.5 text-[var(--accent)]" />
                      <span>前置</span>
                    </button>

                    <div className="flex-1" />

                    <button
                      type="button"
                      disabled={busy}
                      onClick={() =>
                        void runAction(() => childSessionBridge.stop(), "已断开预览（子会话仍在后台）")
                      }
                      className="h-9 px-3.5 rounded-lg border border-[var(--border-strong)] bg-[var(--bg-elevated)] hover:border-[var(--danger)] hover:text-[var(--danger)] text-[13px] font-medium inline-flex items-center gap-1.5 cursor-pointer disabled:opacity-50"
                    >
                      <Square className="w-3.5 h-3.5" />
                      <span>断开预览</span>
                    </button>

                    <button
                      type="button"
                      disabled={busy}
                      onClick={handleLogoff}
                      className="h-9 px-3.5 rounded-lg text-[13px] font-semibold inline-flex items-center gap-1.5 cursor-pointer disabled:opacity-50"
                      style={{ backgroundColor: "var(--danger)", color: "#FFFFFF" }}
                    >
                      <LogOut className="w-3.5 h-3.5" />
                      <span>
                        {status && status.activeChildSessionId > 0
                          ? `注销子会话 (#${status.activeChildSessionId})`
                          : "注销子会话"}
                      </span>
                    </button>
                  </div>
                </div>
              ) : (
                <div className="space-y-3 pt-1">
                  <div className="flex flex-wrap items-center gap-2.5">
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => void handleOneClickLaunch()}
                      className="h-11 px-6 rounded-xl text-[14.5px] font-semibold inline-flex items-center gap-2 cursor-pointer disabled:opacity-50"
                      style={{ backgroundColor: "var(--accent)", color: "var(--accent-fg)" }}
                    >
                      {oneClickBusy ? (
                        <Loader2 className="w-4 h-4 animate-spin" />
                      ) : hasActiveSession ? (
                        <Play className="w-4 h-4" />
                      ) : (
                        <Rocket className="w-4 h-4" />
                      )}
                      <span>
                        {oneClickBusy
                          ? oneClickMsg
                          : hasActiveSession
                            ? "重连预览窗"
                            : "一键启用并启动子会话"}
                      </span>
                    </button>

                    {hasActiveSession && (
                      <>
                        <button
                          type="button"
                          disabled={busy}
                          onClick={() =>
                            void runAction(
                              () => childSessionBridge.sendCommand("pop_aptools"),
                              "已在后台子会话拉起 APtools",
                            )
                          }
                          className="h-11 px-4 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] hover:border-[var(--accent)] text-[13.5px] font-medium inline-flex items-center gap-1.5 cursor-pointer disabled:opacity-50"
                        >
                          <AppWindow className="w-4 h-4 text-[var(--accent)]" />
                          <span>{status?.aptoolsRunningInChild ? "弹出 APtools" : "打开 APtools"}</span>
                        </button>

                        <button
                          type="button"
                          disabled={busy}
                          onClick={() =>
                            void runAction(
                              () => childSessionBridge.launchApp("game"),
                              "已在后台子会话直接启动游戏",
                            )
                          }
                          className="h-11 px-4 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] hover:border-[var(--accent)] text-[13.5px] font-medium inline-flex items-center gap-1.5 cursor-pointer disabled:opacity-50"
                        >
                          <Gamepad2 className="w-4 h-4 text-[var(--accent)]" />
                          <span>启动游戏</span>
                        </button>
                      </>
                    )}

                    <button
                      type="button"
                      disabled={busy}
                      onClick={handleLogoff}
                      className="h-11 px-4 rounded-xl border border-[var(--border-strong)] bg-[var(--bg-elevated)] hover:border-[var(--danger)] hover:text-[var(--danger)] text-[13.5px] font-medium inline-flex items-center gap-1.5 cursor-pointer disabled:opacity-50"
                    >
                      <LogOut className="w-4 h-4" />
                      <span>
                        {hasActiveSession
                          ? `注销子会话 (#${status?.activeChildSessionId})`
                          : "注销子会话"}
                      </span>
                    </button>
                  </div>

                  {/* One-click progress indicator */}
                  {oneClickStage !== "idle" && oneClickMsg && (
                    <div
                      className="rounded-lg border px-3.5 py-2.5 text-[13px] font-medium flex items-center justify-between gap-2"
                      style={{
                        backgroundColor:
                          oneClickStage === "failed"
                            ? "var(--danger-soft, var(--bg-elevated))"
                            : oneClickStage === "done"
                              ? "var(--success-soft)"
                              : "var(--bg-elevated)",
                        borderColor:
                          oneClickStage === "failed"
                            ? "var(--danger)"
                            : oneClickStage === "done"
                              ? "var(--success)"
                              : "var(--border-subtle)",
                        color:
                          oneClickStage === "failed"
                            ? "var(--danger)"
                            : oneClickStage === "done"
                              ? "var(--success)"
                              : "var(--text-primary)",
                      }}
                    >
                      <span>{oneClickMsg}</span>
                      {oneClickStage === "failed" && (
                        <button
                          type="button"
                          onClick={() => setActiveTab("env")}
                          className="text-[12.5px] font-semibold underline cursor-pointer shrink-0"
                        >
                          查看环境检测
                        </button>
                      )}
                    </div>
                  )}

                  {/* Quick jump if environment has unfixed items */}
                  {diag && !diag.ok && oneClickStage === "idle" && (
                    <div className="rounded-lg border border-[var(--warning)]/50 bg-[var(--warning-soft)] px-3.5 py-2.5 flex items-center justify-between gap-2 text-[13px]">
                      <span className="font-medium text-[var(--warning)]">
                        环境检测 {diag.passed}/{diag.total} 通过，点击上方按钮会自动尝试修复并启用
                      </span>
                      <button
                        type="button"
                        onClick={() => setActiveTab("env")}
                        className="text-[12.5px] font-semibold text-[var(--warning)] inline-flex items-center gap-0.5 cursor-pointer shrink-0"
                      >
                        <span>详情</span>
                        <ChevronRight className="w-3.5 h-3.5" />
                      </button>
                    </div>
                  )}
                </div>
              )}

              {status?.error && (
                <div
                  role="alert"
                  className="rounded-xl border border-[var(--danger)]/50 bg-[var(--bg-elevated)] px-4 py-3 space-y-2.5"
                >
                  <div className="text-[13px] font-medium text-[var(--danger)]">
                    {status.error}
                  </div>
                  <div className="flex flex-wrap items-center gap-2">
                    <button
                      type="button"
                      disabled={repairing}
                      onClick={() => void handleRepair()}
                      className="h-8 px-3 rounded-lg text-[12px] font-semibold inline-flex items-center gap-1.5 cursor-pointer disabled:opacity-50"
                      style={{ backgroundColor: "var(--accent)", color: "var(--accent-fg)" }}
                    >
                      <Wrench className="w-3.5 h-3.5" />
                      <span>一键修复环境</span>
                    </button>
                    {!isMicrosoftAccount && accountInfo?.blankPasswordRestricted && (
                      <button
                        type="button"
                        disabled={togglingBlankPwd}
                        onClick={() => void handleToggleBlankPassword(true)}
                        className="h-8 px-3 rounded-lg border border-[var(--warning)]/60 bg-[var(--warning-soft)] text-[var(--warning)] text-[12px] font-semibold inline-flex items-center gap-1 cursor-pointer disabled:opacity-50"
                      >
                        <ShieldAlert className="w-3.5 h-3.5" />
                        <span>空密码？一键允许无密码连接</span>
                      </button>
                    )}
                    {!wizardExpanded && (
                      <button
                        type="button"
                        onClick={() => {
                          wizardManualOverrideRef.current = true;
                          setWizardExpanded(true);
                        }}
                        className="h-8 px-3 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-panel)] text-[12px] font-medium text-[var(--text-primary)] inline-flex items-center gap-1 cursor-pointer"
                      >
                        <Sparkles className="w-3.5 h-3.5 text-[var(--accent)]" />
                        <span>打开首次配置引导</span>
                      </button>
                    )}
                  </div>
                </div>
              )}
            </section>

            {/* Recent Background Activity Preview */}
            <section className="az-card overflow-hidden">
              <div className="px-4 py-2.5 border-b border-[var(--border-subtle)] flex items-center justify-between gap-2">
                <div className="flex items-center gap-1.5">
                  <ScrollText className="w-4 h-4 text-[var(--accent)]" />
                  <span className="text-[13.5px] font-bold text-[var(--text-primary)]">
                    最近动态
                  </span>
                </div>
                <button
                  type="button"
                  onClick={() => setActiveTab("logs")}
                  className="text-[12.5px] font-medium text-[var(--accent)] inline-flex items-center gap-0.5 cursor-pointer hover:underline"
                >
                  <span>查看完整日志</span>
                  <ChevronRight className="w-3.5 h-3.5" />
                </button>
              </div>
              <div className="p-3 space-y-1.5 font-mono text-[12px]">
                {recentLogs.length === 0 ? (
                  <div className="py-4 text-center font-sans text-[13px] text-[var(--text-muted)]">
                    暂无后台日志
                  </div>
                ) : (
                  recentLogs.map((entry, idx) => (
                    <div key={`${entry.ts}-${idx}`} className="flex items-baseline gap-2 leading-snug">
                      <span className="text-[11px] text-[var(--text-muted)] tabular shrink-0">
                        {entry.time || "--:--:--"}
                      </span>
                      <span className="px-1.5 py-0.2 rounded bg-[var(--bg-elevated)] font-sans text-[11px] text-[var(--text-secondary)] shrink-0">
                        {entry.source}
                      </span>
                      <span
                        className="truncate"
                        style={{
                          color:
                            entry.level === "error"
                              ? "var(--danger)"
                              : entry.level === "warn"
                                ? "var(--warning)"
                                : "var(--text-primary)",
                        }}
                      >
                        {entry.message}
                      </span>
                    </div>
                  ))
                )}
              </div>
            </section>
          </div>
        )}

        {/* TAB 2: 环境检测与修复 */}
        {activeTab === "env" && (
          <div className="flex-1 min-h-0 overflow-y-auto space-y-4 pr-0.5">
            <section className="az-card p-5 space-y-4">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div className="flex items-center gap-2.5">
                  <ShieldCheck className="w-5 h-5 text-[var(--accent)]" />
                  <span className="text-[15.5px] font-bold text-[var(--text-primary)]">
                    子会话运行环境
                  </span>
                  {diag && (
                    <span
                      className="px-2.5 py-0.5 rounded-md text-[12.5px] font-semibold tabular"
                      style={{
                        backgroundColor: diag.ok ? "var(--success-soft)" : "var(--warning-soft)",
                        color: diag.ok ? "var(--success)" : "var(--warning)",
                      }}
                    >
                      {diag.passed} / {diag.total} 通过
                    </span>
                  )}
                </div>

                <div className="flex flex-wrap items-center gap-2">
                  <button
                    type="button"
                    disabled={checkingEnv || repairing || restoring}
                    onClick={() => void runDiagnose(true)}
                    className="h-9 px-3.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] hover:border-[var(--accent)] text-[13px] font-medium text-[var(--text-primary)] inline-flex items-center gap-1.5 cursor-pointer disabled:opacity-50"
                  >
                    <RefreshCw className={`w-3.5 h-3.5 ${checkingEnv ? "animate-spin" : ""}`} />
                    <span>重新检测</span>
                  </button>

                  <button
                    type="button"
                    disabled={repairing || checkingEnv || restoring}
                    onClick={() => void handleRepair()}
                    className="h-9 px-4 rounded-lg text-[13px] font-semibold inline-flex items-center gap-1.5 cursor-pointer disabled:opacity-50"
                    style={{
                      backgroundColor: "var(--accent)",
                      color: "var(--accent-fg)",
                    }}
                  >
                    <Wrench className={`w-3.5 h-3.5 ${repairing ? "animate-spin" : ""}`} />
                    <span>{repairing ? "修复中..." : "一键修复"}</span>
                  </button>

                  <button
                    type="button"
                    disabled={restoring || repairing || checkingEnv}
                    onClick={() => void handleRestoreDefaults()}
                    className="h-9 px-3.5 rounded-lg border border-[var(--warning)]/60 bg-[var(--warning-soft)] text-[var(--warning)] hover:opacity-90 text-[13px] font-semibold inline-flex items-center gap-1.5 cursor-pointer disabled:opacity-50"
                    title="撤销 APtools 修改过的子会话系统策略、清除 localhost 缓存凭据并重置本页设置"
                  >
                    <RotateCcw className={`w-3.5 h-3.5 ${restoring ? "animate-spin" : ""}`} />
                    <span>{restoring ? "恢复中..." : "一键恢复子会话设置"}</span>
                  </button>

                  {diag?.ok && (
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => {
                        setActiveTab("enable");
                        if (!running) void handleOneClickLaunch();
                      }}
                      className="h-9 px-4 rounded-lg border border-[var(--success)] bg-[var(--success-soft)] text-[var(--success)] text-[13px] font-semibold inline-flex items-center gap-1.5 cursor-pointer disabled:opacity-50"
                    >
                      <Rocket className="w-3.5 h-3.5" />
                      <span>{running ? "返回控制" : "立即启动子会话"}</span>
                    </button>
                  )}
                </div>
              </div>

              <div className="grid grid-cols-1 md:grid-cols-2 gap-2.5">
                {(diag?.checks ?? []).map((item) => (
                  <div
                    key={item.id}
                    className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] px-4 py-3 flex items-center justify-between gap-3"
                  >
                    <div className="min-w-0 space-y-0.5">
                      <div className="flex items-center gap-2">
                        <span className="text-[14px] font-semibold text-[var(--text-primary)] truncate">
                          {item.label}
                        </span>
                        {!item.ok && (
                          <span
                            className="px-1.5 py-0.2 rounded text-[11px] font-semibold shrink-0"
                            style={{
                              backgroundColor: item.fixable
                                ? "var(--bg-active)"
                                : "var(--warning-soft)",
                              color: item.fixable ? "var(--accent)" : "var(--warning)",
                            }}
                          >
                            {item.fixable ? "可一键修复" : "需手动处理"}
                          </span>
                        )}
                      </div>
                      <div
                        className={`text-[12.5px] truncate ${
                          item.ok
                            ? "text-[var(--text-muted)]"
                            : "text-[var(--danger)] font-medium"
                        }`}
                      >
                        {item.detail}
                      </div>
                    </div>
                    {item.ok ? (
                      <CheckCircle2 className="w-5 h-5 text-[var(--success)] shrink-0" />
                    ) : (
                      <XCircle className="w-5 h-5 text-[var(--danger)] shrink-0" />
                    )}
                  </div>
                ))}
              </div>

              {diag && diag.repairedActions.length > 0 && (
                <div className="rounded-lg border border-[var(--success)]/40 bg-[var(--success-soft)] px-3.5 py-2.5 space-y-1">
                  <div className="text-[12.5px] font-semibold text-[var(--success)]">
                    最近修复记录
                  </div>
                  <div className="text-[12.5px] text-[var(--text-primary)] space-y-0.5">
                    {diag.repairedActions.map((act, i) => (
                      <div key={i}>• {act}</div>
                    ))}
                  </div>
                </div>
              )}

              {/* Account & Blank Password Policy Card */}
              {accountInfo && (
                <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] px-4 py-3.5 flex flex-wrap items-center justify-between gap-3">
                  <div className="space-y-0.5 min-w-0">
                    <div className="flex items-center gap-2 text-[13.5px] font-semibold text-[var(--text-primary)]">
                      <KeyRound className="w-4 h-4 text-[var(--accent)] shrink-0" />
                      <span>
                        当前账户：{accountInfo.loginHint || accountInfo.username}（{accountInfo.accountLabel}）
                      </span>
                      <span
                        className="px-2 py-0.2 rounded text-[11px] font-semibold"
                        style={{
                          backgroundColor: accountInfo.blankPasswordRestricted
                            ? "var(--bg-panel)"
                            : "var(--warning-soft)",
                          color: accountInfo.blankPasswordRestricted
                            ? "var(--text-secondary)"
                            : "var(--warning)",
                        }}
                      >
                        {accountInfo.blankPasswordRestricted ? "已禁止空密码远程登录" : "已允许空密码远程登录"}
                      </span>
                    </div>
                    <div className="text-[12.5px] text-[var(--text-secondary)]">
                      {isMicrosoftAccount
                        ? "登录子会话请使用微软账户密码（不要使用 PIN 码）。"
                        : accountInfo.blankPasswordRestricted
                          ? "无密码本地账户被系统默认拒绝登录子会话，可设置开机密码或临时允许无密码连接。"
                          : "已放行无密码本地账户连接子会话；如已设置开机密码，建议恢复安全限制。"}
                    </div>
                  </div>

                  <div className="flex flex-wrap items-center gap-2 shrink-0">
                    <button
                      type="button"
                      onClick={() => void handleOpenSettings("signin")}
                      className="h-8.5 px-3 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-panel)] hover:border-[var(--accent)] text-[12.5px] font-medium text-[var(--text-primary)] inline-flex items-center gap-1.5 cursor-pointer"
                    >
                      <ExternalLink className="w-3.5 h-3.5 text-[var(--accent)]" />
                      <span>打开 Windows 登录设置</span>
                    </button>
                    {accountInfo.blankPasswordRestricted ? (
                      <button
                        type="button"
                        disabled={togglingBlankPwd}
                        onClick={() => void handleToggleBlankPassword(true)}
                        className="h-8.5 px-3 rounded-lg border border-[var(--warning)]/60 bg-[var(--warning-soft)] text-[var(--warning)] text-[12.5px] font-semibold inline-flex items-center gap-1.5 cursor-pointer disabled:opacity-50"
                      >
                        <ShieldAlert className="w-3.5 h-3.5" />
                        <span>{togglingBlankPwd ? "处理中..." : "允许无密码连接"}</span>
                      </button>
                    ) : (
                      <button
                        type="button"
                        disabled={togglingBlankPwd}
                        onClick={() => void handleToggleBlankPassword(false)}
                        className="h-8.5 px-3 rounded-lg border border-[var(--success)]/50 bg-[var(--success-soft)] text-[var(--success)] text-[12.5px] font-semibold inline-flex items-center gap-1.5 cursor-pointer disabled:opacity-50"
                      >
                        <ShieldCheck className="w-3.5 h-3.5" />
                        <span>{togglingBlankPwd ? "处理中..." : "恢复禁止空密码登录"}</span>
                      </button>
                    )}
                  </div>
                </div>
              )}

              {diag?.rebootRecommended && (
                <div className="rounded-xl border border-[var(--warning)]/60 bg-[var(--warning-soft)] px-4 py-3 flex flex-wrap items-center justify-between gap-3">
                  <div className="text-[13px] font-semibold text-[var(--warning)]">
                    已写入新的远程桌面 / 硬件 GPU 策略，建议重启电脑生效
                  </div>
                  <button
                    type="button"
                    onClick={() => void handleReboot()}
                    className="h-8.5 px-3.5 rounded-lg text-[12.5px] font-semibold inline-flex items-center gap-1.5 cursor-pointer"
                    style={{ backgroundColor: "var(--warning)", color: "#FFFFFF" }}
                  >
                    <Power className="w-3.5 h-3.5" />
                    <span>立即重启电脑</span>
                  </button>
                </div>
              )}
            </section>
          </div>
        )}

        {/* TAB 3: 子会话日志 */}
        {activeTab === "logs" && (
          <section className="flex-1 min-h-0 az-card flex flex-col overflow-hidden">
            <div className="shrink-0 px-4 py-3 border-b border-[var(--border-subtle)] bg-[var(--bg-elevated)] flex flex-wrap items-center justify-between gap-3">
              <div className="flex items-center gap-4 text-[13px]">
                <span className="inline-flex items-center gap-1.5 font-semibold">
                  <span
                    className="w-2 h-2 rounded-full"
                    style={{
                      backgroundColor: logFeed?.gameRunningInChild
                        ? "var(--success)"
                        : "var(--text-muted)",
                    }}
                  />
                  <span className="text-[var(--text-secondary)]">游戏：</span>
                  <span
                    style={{
                      color: logFeed?.gameRunningInChild
                        ? "var(--success)"
                        : "var(--text-muted)",
                    }}
                  >
                    {logFeed?.gameRunningInChild ? "运行中" : "未运行"}
                  </span>
                </span>

                <span className="inline-flex items-center gap-1.5 font-semibold">
                  <span
                    className="w-2 h-2 rounded-full"
                    style={{
                      backgroundColor: logFeed?.aptoolsRunningInChild
                        ? "var(--accent)"
                        : "var(--text-muted)",
                    }}
                  />
                  <span className="text-[var(--text-secondary)]">APtools：</span>
                  <span
                    style={{
                      color: logFeed?.aptoolsRunningInChild
                        ? "var(--accent)"
                        : "var(--text-muted)",
                    }}
                  >
                    {logFeed?.aptoolsRunningInChild ? "运行中" : "未运行"}
                  </span>
                </span>

                <span className="inline-flex items-center gap-1 font-semibold tabular text-[var(--text-secondary)]">
                  <Activity className="w-3.5 h-3.5 text-[var(--accent)]" />
                  <span>{logFeed ? formatAgo(logFeed.lastActivitySecondsAgo) : "检测中"}</span>
                </span>
              </div>

              <div className="flex flex-wrap items-center gap-1.5">
                {(
                  [
                    { id: "all", label: "全部" },
                    { id: "tasks", label: "自动任务" },
                    { id: "session", label: "子会话" },
                  ] as const
                ).map((tab) => (
                  <button
                    key={tab.id}
                    type="button"
                    onClick={() => setLogFilter(tab.id)}
                    className={`h-7.5 px-2.5 rounded-md text-[12.5px] font-medium cursor-pointer ${
                      logFilter === tab.id
                        ? "bg-[var(--bg-active)] text-[var(--accent)]"
                        : "text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
                    }`}
                  >
                    {tab.label}
                  </button>
                ))}

                <label className="mx-1 inline-flex items-center gap-1 text-[12px] text-[var(--text-secondary)] cursor-pointer select-none">
                  <input
                    type="checkbox"
                    checked={autoScroll}
                    onChange={(e) => setAutoScroll(e.target.checked)}
                    className="w-3.5 h-3.5 accent-[var(--accent)]"
                  />
                  <span>滚底</span>
                </label>

                <button
                  type="button"
                  onClick={() => void refreshLogs(1500)}
                  className="h-7.5 px-2.5 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-panel)] hover:border-[var(--accent)] text-[12px] font-medium inline-flex items-center gap-1 cursor-pointer"
                >
                  <RefreshCw className="w-3 h-3" />
                  <span>刷新</span>
                </button>

                <button
                  type="button"
                  disabled={filteredLogs.length === 0}
                  onClick={handleCopyLogs}
                  className="h-7.5 px-2.5 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-panel)] hover:border-[var(--accent)] text-[12px] font-medium inline-flex items-center gap-1 cursor-pointer disabled:opacity-40"
                >
                  <Copy className="w-3 h-3" />
                  <span>复制</span>
                </button>
              </div>
            </div>

            <div
              ref={logBoxRef}
              className="flex-1 min-h-0 overflow-y-auto p-4 space-y-1.5 font-mono text-[12.5px]"
            >
              {filteredLogs.length === 0 ? (
                <div className="h-full flex items-center justify-center font-sans text-[13.5px] text-[var(--text-muted)]">
                  暂无后台日志
                </div>
              ) : (
                filteredLogs.map((entry, idx) => (
                  <div key={`${entry.ts}-${idx}`} className="flex items-baseline gap-2.5 leading-snug">
                    <span className="text-[11.5px] text-[var(--text-muted)] tabular shrink-0">
                      {entry.time || "--:--:--"}
                    </span>
                    <span className="px-1.5 py-0.2 rounded bg-[var(--bg-elevated)] font-sans text-[11.5px] text-[var(--text-secondary)] shrink-0">
                      {entry.source}
                    </span>
                    <span
                      className="break-all select-text"
                      style={{
                        color:
                          entry.level === "error"
                            ? "var(--danger)"
                            : entry.level === "warn"
                              ? "var(--warning)"
                              : "var(--text-primary)",
                      }}
                    >
                      {entry.message}
                    </span>
                  </div>
                ))
              )}
            </div>
          </section>
        )}

        {/* TAB 4: 使用说明 */}
        {activeTab === "guide" && (
          <div className="flex-1 min-h-0 overflow-y-auto space-y-4 pr-0.5">
            {/* One-Click Interactive Setup Bar */}
            <section className="az-card p-5 space-y-3.5">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div className="flex items-center gap-2">
                  <Rocket className="w-5 h-5 text-[var(--accent)]" />
                  <h2 className="text-[15.5px] font-bold text-[var(--text-primary)]">
                    一键启用子会话方案
                  </h2>
                </div>
                {diag && (
                  <span
                    className="px-2.5 py-0.5 rounded-md text-[12px] font-semibold tabular"
                    style={{
                      backgroundColor: diag.ok ? "var(--success-soft)" : "var(--warning-soft)",
                      color: diag.ok ? "var(--success)" : "var(--warning)",
                    }}
                  >
                    当前环境 {diag.passed}/{diag.total} 通过
                  </span>
                )}
              </div>

              <div className="grid grid-cols-1 md:grid-cols-3 gap-2.5">
                <button
                  type="button"
                  disabled={checkingEnv || repairing}
                  onClick={() => {
                    void runDiagnose(true);
                    setActiveTab("env");
                  }}
                  className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] hover:border-[var(--accent)] px-4 py-3 text-left flex items-center justify-between gap-2 cursor-pointer disabled:opacity-50"
                >
                  <div className="text-[13.5px] font-bold text-[var(--text-primary)]">
                    1. 检测环境
                  </div>
                  <RefreshCw className={`w-4 h-4 text-[var(--accent)] shrink-0 ${checkingEnv ? "animate-spin" : ""}`} />
                </button>

                <button
                  type="button"
                  disabled={repairing || checkingEnv}
                  onClick={() => void handleRepair()}
                  className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] hover:border-[var(--accent)] px-4 py-3 text-left flex items-center justify-between gap-2 cursor-pointer disabled:opacity-50"
                >
                  <div className="text-[13.5px] font-bold text-[var(--text-primary)]">
                    2. 一键修复
                  </div>
                  <Wrench className={`w-4 h-4 text-[var(--accent)] shrink-0 ${repairing ? "animate-spin" : ""}`} />
                </button>

                <button
                  type="button"
                  disabled={busy}
                  onClick={() => void handleOneClickLaunch()}
                  className="rounded-xl px-4 py-3 text-left flex items-center justify-between gap-2 cursor-pointer disabled:opacity-50"
                  style={{ backgroundColor: "var(--accent)", color: "var(--accent-fg)" }}
                >
                  <div className="text-[13.5px] font-bold">
                    3. 一键启用并启动
                  </div>
                  {oneClickBusy ? (
                    <Loader2 className="w-4 h-4 animate-spin shrink-0" />
                  ) : (
                    <Play className="w-4 h-4 shrink-0" />
                  )}
                </button>
              </div>
            </section>

            {/* Prerequisites & 3-Step Flow */}
            <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
              <section className="az-card p-5 space-y-3">
                <h3 className="text-[14.5px] font-bold text-[var(--text-primary)]">
                  首次使用前置条件
                </h3>
                <ol className="space-y-2.5 text-[13px] text-[var(--text-primary)] leading-relaxed">
                  <li>
                    <span className="font-semibold">1. Windows 专业版及以上：</span>
                    支持 Win10 / Win11 专业版、企业版、教育版（家庭版需先升级专业版）。
                  </li>
                  <li>
                    <span className="font-semibold">2. 设置账号登录密码：</span>
                    首次本地环回登录需本机有登录密码；微软账号弹框时请选择「使用其他账户」并填写微软密码（勿填 PIN）。
                  </li>
                  <li>
                    <span className="font-semibold">3. 管理员权限运行：</span>
                    保持以管理员身份启动 APtools，首次点击一键修复 / 启用时允许 UAC 提权即可永久生效。
                  </li>
                </ol>
              </section>

              <section className="az-card p-5 space-y-3">
                <h3 className="text-[14.5px] font-bold text-[var(--text-primary)]">
                  日常挂机步骤
                </h3>
                <ol className="space-y-2.5 text-[13px] text-[var(--text-primary)] leading-relaxed">
                  <li>
                    <span className="font-semibold">1. 启动独立桌面：</span>
                    在「启用」页选择分辨率（推荐 {chosen.label}），点击「一键启用并启动子会话」。
                  </li>
                  <li>
                    <span className="font-semibold">2. 拉起游戏与任务：</span>
                    在子会话内的 APtools 点右上角「启动游戏」（直启游戏本体），启动跑图 / 刷 Boss / 任务队列。
                  </li>
                  <li>
                    <span className="font-semibold">3. 后台无感运行：</span>
                    可开「小窗 + 只读」盯屏，或直接「断开预览」后台挂机，通过「子会话日志」页随时确认进度。
                  </li>
                </ol>
              </section>
            </div>

            {/* Control Cheatsheet */}
            <section className="az-card p-5 space-y-3">
              <h3 className="text-[14.5px] font-bold text-[var(--text-primary)]">
                预览窗与控制按钮说明
              </h3>
              <div className="grid grid-cols-1 md:grid-cols-2 gap-2.5">
                {CONTROL_CHEATSHEET.map((item) => (
                  <div
                    key={item.name}
                    className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] px-3.5 py-2.5"
                  >
                    <div className="text-[13px] font-semibold text-[var(--text-primary)]">
                      {item.name}
                    </div>
                    <div className="text-[12.5px] text-[var(--text-secondary)] mt-0.5">
                      {item.effect}
                    </div>
                  </div>
                ))}
              </div>
            </section>

            {/* FAQ */}
            <section className="az-card p-5 space-y-3">
              <h3 className="text-[14.5px] font-bold text-[var(--text-primary)]">
                常见问题排查
              </h3>
              <div className="divide-y divide-[var(--border-subtle)]">
                {FAQ_ROWS.map((row) => (
                  <div key={row.q} className="py-2.5 first:pt-0 last:pb-0 space-y-0.5">
                    <div className="text-[13px] font-semibold text-[var(--text-primary)]">
                      {row.q}
                    </div>
                    <div className="text-[12.5px] text-[var(--text-secondary)]">
                      {row.a}
                    </div>
                  </div>
                ))}
              </div>
            </section>
          </div>
        )}
      </div>
    </div>
  );
}
