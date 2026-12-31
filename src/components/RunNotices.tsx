import { useCallback, useEffect, useRef, useState } from "react";
import { ArrowDownToLine, Download, Loader2, Play, Sparkles, X } from "lucide-react";
import { useAppStore } from "@/stores/useAppStore";
import { taskQueueRunner } from "@/modules/autotask/taskQueueRunner";
import { automationBridge } from "@/services/automationBridge";
import { autoTaskBridge } from "@/services/autoTaskBridge";
import { nativeBridge } from "@/services/nativeBridge";
import type { UpdateDownloadProgress } from "@/types/app";

const action =
  "inline-flex items-center justify-center gap-1.5 px-3 h-8 rounded-lg text-xs font-semibold bg-[var(--accent)] text-[var(--accent-fg)] cursor-pointer shrink-0 disabled:opacity-50";
const row =
  "flex items-center gap-3 shrink-0 px-5 py-2 border-b border-[var(--border-subtle)] bg-[var(--bg-active)] text-[13px]";

function formatBytes(bytes: number): string {
  if (!bytes || bytes <= 0) return "";
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(0)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

async function isAnyAutomationBusy(): Promise<boolean> {
  if (taskQueueRunner.getState().running) return true;
  try {
    const auto = await autoTaskBridge.getStatus();
    if (auto.running) return true;
  } catch {
    // ignore
  }
  try {
    const sessions = await automationBridge.listSessions();
    if (sessions.some((s) => s.state === "running" || s.state === "starting" || s.state === "paused")) {
      return true;
    }
  } catch {
    // ignore
  }
  return false;
}

export function QueuePauseNotice() {
  const [pause, setPause] = useState(taskQueueRunner.getState().shinyPause);
  useEffect(() => taskQueueRunner.subscribe((state) => setPause(state.shinyPause)), []);
  if (!pause) return null;
  const remaining = pause.remainingCount ?? 0;
  return (
    <div role="alert" className={row}>
      <Sparkles size={18} className="text-amber-500 shrink-0" />
      <div className="flex-1 min-w-0">
        <strong>{pause.reason || "发现星彩，整个队列已暂停并保留断点"}</strong>
        {" · "}
        {pause.round > 0 ? `第 ${pause.round} 轮` : "已暂停"}
        {pause.waypoint > 0 ? ` · 第 ${pause.waypoint} 点` : ""}
        {remaining > 0 ? ` · 剩余 ${remaining} 个队列任务待继续` : ""}
      </div>
      {pause.queuePaused && (
        <button
          type="button"
          className="inline-flex items-center justify-center px-2.5 h-8 rounded-lg text-xs font-medium border border-[var(--border-subtle)] bg-[var(--bg-panel)] text-[var(--text-secondary)] cursor-pointer shrink-0"
          onClick={() => taskQueueRunner.dismissShinyPause()}
        >
          结束队列
        </button>
      )}
      <button type="button" className={action} onClick={() => void taskQueueRunner.resumeShiny()}>
        <Play size={14} />
        {pause.queuePaused && remaining === 0 ? "我已抓完，关闭提示" : "抓完了，继续队列"}
      </button>
    </div>
  );
}

export function UpdateNotice({ open }: { open: () => void }) {
  const result = useAppStore((s) => s.updateResult);
  const autoCheck = useAppStore((s) => s.settings.autoCheckUpdate);
  const autoUpdate = useAppStore((s) => s.settings.autoUpdate);
  const updateSettings = useAppStore((s) => s.updateSettings);
  const notify = useAppStore((s) => s.notify);

  const version = result?.hasUpdate ? result.latestVersion : "";
  const [dismissedVersion, setDismissedVersion] = useState("");
  const [busyTaskWaiting, setBusyTaskWaiting] = useState(false);
  const [countdown, setCountdown] = useState<number | null>(null);
  const [updating, setUpdating] = useState(false);
  const [stageText, setStageText] = useState("");
  const [progress, setProgress] = useState<UpdateDownloadProgress | null>(null);
  const [errorText, setErrorText] = useState("");

  const updatingRef = useRef(false);
  const autoAttemptedRef = useRef("");

  // Periodic background check every 15 minutes so published releases reach users promptly.
  useEffect(() => {
    if (!autoCheck && !autoUpdate) return;
    const timer = window.setInterval(() => {
      const state = useAppStore.getState();
      if (!state.checkingUpdate) void state.checkUpdates(true);
    }, 15 * 60 * 1000);
    return () => window.clearInterval(timer);
  }, [autoCheck, autoUpdate]);

  useEffect(() => {
    let unlisten: (() => void) | null = null;
    void nativeBridge.onUpdateDownloadProgress((p) => {
      setProgress(p);
    }).then((fn) => {
      unlisten = fn;
    });
    return () => {
      if (unlisten) unlisten();
    };
  }, []);

  const runDirectUpdate = useCallback(async () => {
    const latest = useAppStore.getState().updateResult;
    if (!latest?.hasUpdate || updatingRef.current) return;
    updatingRef.current = true;
    setUpdating(true);
    setCountdown(null);
    setBusyTaskWaiting(false);
    setErrorText("");
    setProgress(null);

    const preferPatch = Boolean(latest.patchAvailable && latest.patchUrl);
    const tryDownloadAndInstall = async (isPatch: boolean) => {
      const url = isPatch ? latest.patchUrl : latest.downloadUrl;
      const sha = isPatch ? latest.patchSha256 : latest.sha256;
      const size = isPatch ? latest.patchSize : latest.downloadSize;
      if (!url) throw new Error("缺少更新包下载地址，请前往设置页检查更新源");
      setStageText(isPatch ? "正在下载增量更新包…" : "正在下载完整更新包…");
      const dl = await nativeBridge.downloadUpdate(url, sha, size);
      setStageText("校验通过，正在安装并重启 APtools…");
      const msg = await nativeBridge.installUpdate(dl.path, isPatch);
      notify(msg || "正在重启并完成更新…");
    };

    try {
      await tryDownloadAndInstall(preferPatch);
    } catch (err) {
      const errMsg = err instanceof Error ? err.message : String(err);
      if (
        preferPatch &&
        latest.downloadUrl &&
        (errMsg.includes("差分补丁无法合并") || errMsg.includes("缺少便携版 Python"))
      ) {
        setProgress(null);
        try {
          await tryDownloadAndInstall(false);
          return;
        } catch (fullErr) {
          const fullMsg = fullErr instanceof Error ? fullErr.message : String(fullErr);
          setErrorText(`自动切换完整包更新失败：${fullMsg}`);
          updatingRef.current = false;
          setUpdating(false);
          return;
        }
      }
      setErrorText(`更新失败：${errMsg}`);
      updatingRef.current = false;
      setUpdating(false);
    }
  }, [notify]);

  // Auto-update orchestration when autoUpdate is enabled (default true).
  useEffect(() => {
    if (!version || !autoUpdate || dismissedVersion === version || updatingRef.current) {
      setCountdown(null);
      setBusyTaskWaiting(false);
      return;
    }
    if (autoAttemptedRef.current === version) return;

    let cancelled = false;
    let pollTimer: number | null = null;
    let tickTimer: number | null = null;

    const startCountdownIfIdle = async () => {
      const busy = await isAnyAutomationBusy();
      if (cancelled) return;
      if (busy) {
        setBusyTaskWaiting(true);
        setCountdown(null);
        pollTimer = window.setTimeout(() => void startCountdownIfIdle(), 10_000);
        return;
      }
      setBusyTaskWaiting(false);
      let left = 5;
      setCountdown(left);
      tickTimer = window.setInterval(() => {
        if (cancelled) return;
        left -= 1;
        if (left <= 0) {
          if (tickTimer !== null) window.clearInterval(tickTimer);
          tickTimer = null;
          setCountdown(null);
          autoAttemptedRef.current = version;
          void runDirectUpdate();
        } else {
          setCountdown(left);
        }
      }, 1000);
    };

    void startCountdownIfIdle();
    return () => {
      cancelled = true;
      if (pollTimer !== null) window.clearTimeout(pollTimer);
      if (tickTimer !== null) window.clearInterval(tickTimer);
    };
  }, [version, autoUpdate, dismissedVersion, runDirectUpdate]);

  if (!version) return null;

  const showModal = dismissedVersion !== version || updating;
  const sizeLabel = result?.patchAvailable
    ? `增量更新 ${formatBytes(result.patchSize)}`
    : result?.downloadSize
      ? `完整更新 ${formatBytes(result.downloadSize)}`
      : "在线更新";

  const handleDismiss = () => {
    if (updating) return;
    setCountdown(null);
    setBusyTaskWaiting(false);
    setDismissedVersion(version);
  };

  const handleDisableAutoUpdate = () => {
    setCountdown(null);
    setBusyTaskWaiting(false);
    void updateSettings({ autoUpdate: false });
    notify("已关闭自动更新，后续发现新版本将仅弹窗提醒（可在设置中重新开启）");
  };

  return (
    <>
      {!showModal && (
        <div role="status" className={row}>
          <ArrowDownToLine size={17} className="text-[var(--accent)] shrink-0" />
          <div className="flex-1 min-w-0 truncate">
            <strong>发现新版本 v{version}</strong>
            <span className="ml-2 text-xs text-[var(--text-secondary)]">
              当前 v{result?.currentVersion} · {sizeLabel}
            </span>
          </div>
          <button
            type="button"
            className="text-xs text-[var(--text-secondary)] hover:text-[var(--text-primary)] cursor-pointer shrink-0"
            onClick={open}
          >
            更新设置
          </button>
          <button
            type="button"
            className={action}
            onClick={() => {
              setDismissedVersion("");
              void runDirectUpdate();
            }}
          >
            <Download size={14} />
            立即更新
          </button>
        </div>
      )}

      {showModal && (
        <div
          role="dialog"
          aria-modal="true"
          aria-label="发现新版本"
          className="fixed inset-0 z-[120] flex items-center justify-center bg-black/55 backdrop-blur-[2px] p-4"
        >
          <div className="az-card w-full max-w-[440px] rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-panel)] p-5 shadow-2xl space-y-4">
            <div className="flex items-start justify-between gap-3">
              <div className="flex items-center gap-2.5">
                <div
                  className="w-9 h-9 rounded-xl flex items-center justify-center shrink-0"
                  style={{ backgroundColor: "var(--bg-active)", color: "var(--accent)" }}
                >
                  <ArrowDownToLine size={19} />
                </div>
                <div>
                  <h3 className="text-[16px] font-bold text-[var(--text-primary)]">
                    发现新版本 v{version}
                  </h3>
                  <div className="text-xs text-[var(--text-secondary)] tabular">
                    当前 v{result?.currentVersion} → v{version} · {sizeLabel}
                  </div>
                </div>
              </div>
              {!updating && (
                <button
                  type="button"
                  aria-label="关闭更新弹窗"
                  className="p-1 rounded-lg text-[var(--text-muted)] hover:text-[var(--text-primary)] hover:bg-[var(--bg-elevated)] cursor-pointer"
                  onClick={handleDismiss}
                >
                  <X size={16} />
                </button>
              )}
            </div>

            {result?.notes && (
              <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)]/70 p-3 max-h-36 overflow-y-auto text-xs text-[var(--text-secondary)] whitespace-pre-wrap leading-relaxed">
                {result.notes}
              </div>
            )}

            {busyTaskWaiting && !updating && (
              <div className="rounded-xl border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-xs text-amber-600 dark:text-amber-300">
                检测到有自动任务正在运行，暂不自动重启升级；任务结束后将自动更新，你也可以随时点击下方「立即更新」。
              </div>
            )}

            {countdown !== null && !updating && (
              <div className="rounded-xl border border-[var(--accent)]/40 bg-[var(--bg-active)] px-3 py-2 text-xs text-[var(--accent)] font-medium flex items-center justify-between gap-2">
                <span>已开启自动更新，{countdown} 秒后自动下载并重启安装…</span>
                <button
                  type="button"
                  onClick={handleDisableAutoUpdate}
                  className="underline cursor-pointer shrink-0 opacity-85 hover:opacity-100"
                >
                  关闭自动更新
                </button>
              </div>
            )}

            {updating && (
              <div className="space-y-1.5">
                <div className="flex items-center gap-2 text-xs font-medium text-[var(--text-primary)]">
                  <Loader2 size={14} className="animate-spin text-[var(--accent)]" />
                  <span>{stageText || "正在准备更新…"}</span>
                </div>
                {progress && (
                  <>
                    <div className="h-2 rounded-full bg-[var(--bg-elevated)] overflow-hidden">
                      <div
                        className="h-full bg-[var(--accent)] transition-all"
                        style={{ width: `${Math.min(100, Math.max(0, progress.percent))}%` }}
                      />
                    </div>
                    <div className="text-[11px] text-[var(--text-muted)] tabular flex justify-between">
                      <span>
                        {formatBytes(progress.downloaded)} / {formatBytes(progress.total)}
                      </span>
                      <span>{Math.round(progress.percent)}%</span>
                    </div>
                  </>
                )}
              </div>
            )}

            {errorText && (
              <div className="rounded-xl border border-[var(--danger)]/40 bg-[var(--danger-soft)] px-3 py-2 text-xs text-[var(--danger)]">
                {errorText}
              </div>
            )}

            <div className="flex items-center justify-between gap-2 pt-1">
              <div className="flex items-center gap-3">
                <button
                  type="button"
                  disabled={updating}
                  className="text-xs text-[var(--text-muted)] hover:text-[var(--text-primary)] cursor-pointer disabled:opacity-40"
                  onClick={() => {
                    handleDismiss();
                    open();
                  }}
                >
                  去设置查看
                </button>
                <button
                  type="button"
                  className="text-xs text-[var(--accent)] hover:underline cursor-pointer"
                  onClick={() => void nativeBridge.openExternalUrl("https://pan.quark.cn/s/fe00a9755c94")}
                >
                  网盘更新
                </button>
              </div>
              <div className="flex items-center gap-2">
                {!updating && (
                  <button
                    type="button"
                    className="h-8 px-3 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-xs font-medium text-[var(--text-secondary)] hover:text-[var(--text-primary)] cursor-pointer"
                    onClick={handleDismiss}
                  >
                    稍后提醒
                  </button>
                )}
                <button
                  type="button"
                  disabled={updating}
                  className={action}
                  onClick={() => void runDirectUpdate()}
                >
                  {updating ? <Loader2 size={14} className="animate-spin" /> : <Download size={14} />}
                  <span>{updating ? "更新中…" : "立即更新"}</span>
                </button>
              </div>
            </div>
          </div>
        </div>
      )}
    </>
  );
}
