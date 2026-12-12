import { useEffect, useMemo, useState } from "react";
import {
  Bell,
  CalendarClock,
  Check,
  Edit3,
  ExternalLink,
  Gem,
  Minus,
  Plus,
  RefreshCw,
  RotateCcw,
  ShieldAlert,
  Sparkles,
  Trash2,
  Volume2,
  X,
  Zap,
} from "lucide-react";
import { openUrl } from "@tauri-apps/plugin-opener";
import { AccountLevelBanner } from "@/components/AccountLevelBanner";
import { playBuiltinSound } from "@/services/audioAlert";
import { resolveEventArtwork } from "@/utils/artworkResolver";
import { isTauriRuntime } from "@/services/nativeBridge";
import {
  createDefaultWeeklyResources,
  DEFAULT_VERSION_SCHEDULE,
  staminaBridge,
} from "@/services/staminaBridge";
import { useAppStore } from "@/stores/useAppStore";
import type {
  GameEventItem,
  ResourceUpdateProgress,
  StaminaProfile,
  VersionScheduleData,
  WeeklyResourceSnapshot,
} from "@/types/stamina";
import {
  formatDurationHms,
  getMsUntilNextDailyResetBjt,
  projectStamina,
} from "@/utils/gameTime";

const SPEND_PRESETS = [20, 40, 60, 80] as const;
const COMMISSION_HOTKEYS = [
  { value: "F1", label: "委托键 F1" },
  { value: "F2", label: "委托键 F2" },
  { value: "F3", label: "委托键 F3" },
  { value: "F4", label: "委托键 F4" },
  { value: "ESC", label: "Esc 菜单" },
] as const;

function parseLocalDateTimeMs(isoLike: string): number {
  if (!isoLike) return NaN;
  const normalized = isoLike.includes("+") || isoLike.endsWith("Z") ? isoLike : `${isoLike}:00+08:00`;
  const parsed = Date.parse(normalized);
  return Number.isFinite(parsed) ? parsed : Date.parse(isoLike);
}

function formatRemainingDaysHours(ms: number): string {
  const clamped = Math.max(0, ms);
  const totalMin = Math.floor(clamped / 60_000);
  const days = Math.floor(totalMin / (60 * 24));
  const hours = Math.floor((totalMin % (60 * 24)) / 60);
  const mins = totalMin % 60;
  if (days > 0) return `${days} 天 ${hours} 小时`;
  if (hours > 0) return `${hours} 小时 ${mins} 分`;
  return `${mins} 分钟`;
}

function formatShortDate(isoLike: string): string {
  if (!isoLike) return "--";
  return isoLike.replace("T", " ").slice(0, 16);
}

function formatMonthDayTime(isoLike: string): string {
  if (!isoLike) return "--";
  return isoLike.replace("T", " ").slice(5, 16);
}

const EVENT_NEWS_SOURCES = [
  { label: "蛮啾官网", url: "https://azurpromilia.manjuu.com/" },
  { label: "TapTap公告", url: "https://www.taptap.cn/app/242574" },
  { label: "BWIKI", url: "https://wiki.biligame.com/ap" },
  { label: "GameKee", url: "https://www.gamekee.com/ap/" },
] as const;

function openNewsSource(url: string) {
  if (isTauriRuntime()) {
    void openUrl(url);
  } else {
    window.open(url, "_blank", "noopener,noreferrer");
  }
}

export function StaminaScheduleView() {
  const pauseKey = useAppStore(s => s.settings.hotkeyEmergencyStop);
  const autoSync = useAppStore((s) => s.staminaSync.running);
  const toggleAutoSync = useAppStore((s) => s.toggleStaminaAutoSync);
  const notify = useAppStore((s) => s.notify);
  const alarmVolume = useAppStore((s) => s.settings.alarmVolume);
  const activeUid = useAppStore((s) => s.settings.activeUid) || "default";
  const profile = useAppStore((s) => s.staminaProfile);
  const saveStaminaProfile = useAppStore((s) => s.saveStaminaProfile);
  const updating = useAppStore((s) => s.updatingResources);
  const runResourceAutoUpdate = useAppStore((s) => s.runResourceAutoUpdate);
  const pauseAllTasks = useAppStore((s) => s.pauseAllTasks);

  const [weekly, setWeekly] = useState<WeeklyResourceSnapshot>(() => createDefaultWeeklyResources());
  const [versionSchedule, setVersionSchedule] = useState<VersionScheduleData>(() =>
    staminaBridge.loadVersionSchedule(),
  );
  const [calibrateInput, setCalibrateInput] = useState(String(profile.currentValue));
  const [progress, setProgress] = useState<ResourceUpdateProgress | null>(null);
  const [nowMs, setNowMs] = useState(() => Date.now());

  // Inline editors for Version & Events
  const [editingVersion, setEditingVersion] = useState(false);
  const [versionDraft, setVersionDraft] = useState<VersionScheduleData>(versionSchedule);
  const [addingEvent, setAddingEvent] = useState(false);
  const [newEvName, setNewEvName] = useState("");
  const [newEvTag, setNewEvTag] = useState<GameEventItem["tag"]>("版本活动");
  const [newEvStart, setNewEvStart] = useState("2026-12-17T10:00");
  const [newEvEnd, setNewEvEnd] = useState("2027-01-05T03:59");

  useEffect(() => {
    let active = true;
    void staminaBridge.loadWeeklyResources().then((snap) => {
      if (active) setWeekly(snap);
    });

    let unlistenProg: (() => void) | null = null;
    let unlistenWeekly: (() => void) | null = null;

    void staminaBridge
      .subscribeResourceUpdateProgress((p) => {
        if (active) setProgress(p);
      })
      .then((fn) => {
        if (!active) fn();
        else unlistenProg = fn;
      });

    void staminaBridge
      .subscribeWeeklyResourcesUpdated((snap) => {
        if (active) setWeekly(snap);
      })
      .then((fn) => {
        if (!active) fn();
        else unlistenWeekly = fn;
      });

    const timer = window.setInterval(() => setNowMs(Date.now()), 1000);
    return () => {
      active = false;
      window.clearInterval(timer);
      if (unlistenProg) unlistenProg();
      if (unlistenWeekly) unlistenWeekly();
    };
  }, [activeUid]);

  useEffect(() => {
    setCalibrateInput(String(profile.currentValue));
  }, [profile.currentValue]);

  const projection = useMemo(
    () =>
      projectStamina(
        profile.currentValue,
        profile.maxValue,
        profile.regenSeconds,
        profile.anchorUtcMs,
        nowMs,
      ),
    [profile, nowMs],
  );

  useEffect(() => {
    setCalibrateInput(String(projection.current));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [profile.anchorUtcMs, profile.currentValue]);

  const dailyResetHms = formatDurationHms(Math.floor(getMsUntilNextDailyResetBjt(nowMs) / 1000));
  const regenPerHour = Math.round((3600 / Math.max(60, profile.regenSeconds)) * 10) / 10;
  const fillPct = Math.min(100, Math.round((projection.current / Math.max(1, profile.maxValue)) * 100));

  const persistProfile = async (next: StaminaProfile, toast?: string) => {
    await saveStaminaProfile(next, toast);
  };

  const persistWeekly = async (patch: Partial<WeeklyResourceSnapshot>) => {
    const next: WeeklyResourceSnapshot = {
      ...weekly,
      ...patch,
      updatedAtMs: Date.now(),
    };
    setWeekly(next);
    await staminaBridge.saveWeeklyResources(next);
  };

  const persistVersionSchedule = (next: VersionScheduleData, toast?: string) => {
    setVersionSchedule(next);
    staminaBridge.saveVersionSchedule(next);
    if (toast) notify(toast);
  };

  const applyCalibration = async (newValue: number) => {
    const clamped = Math.max(0, Math.min(999, Math.round(newValue)));
    const next: StaminaProfile = {
      ...profile,
      currentValue: clamped,
      anchorUtcMs: Date.now(),
    };
    setCalibrateInput(String(clamped));
    await persistProfile(next, `体力已更新为 ${clamped} / ${profile.maxValue}`);
  };

  const spendStamina = async (cost: number) => {
    await applyCalibration(Math.max(0, projection.current - cost));
  };

  const handleAutoUpdateData = async () => {
    if (updating) return;
    setProgress({ step: 1, total: 5, message: "正在打开菜单并读取等级经验..." });
    try {
      await runResourceAutoUpdate(weekly.commissionHotkey || "F1");
    } finally {
      setProgress(null);
    }
  };

  const handleSaveVersion = () => {
    persistVersionSchedule(
      {
        ...versionSchedule,
        currentVersionName: versionDraft.currentVersionName.trim() || "当前版本",
        currentVersionStartIso: versionDraft.currentVersionStartIso,
        currentVersionEndIso: versionDraft.currentVersionEndIso,
        nextVersionName: versionDraft.nextVersionName.trim() || "下个版本",
        nextVersionStartIso: versionDraft.nextVersionStartIso,
      },
      "已更新版本时间",
    );
    setEditingVersion(false);
  };

  const handleAddEvent = () => {
    const name = newEvName.trim();
    if (!name) return;
    const nextItem: GameEventItem = {
      id: `ev-${Date.now()}`,
      name,
      tag: newEvTag,
      startIso: newEvStart,
      endIso: newEvEnd,
    };
    persistVersionSchedule(
      { ...versionSchedule, events: [...versionSchedule.events, nextItem] },
      `已添加活动「${name}」`,
    );
    setNewEvName("");
    setAddingEvent(false);
  };

  const handleDeleteEvent = (id: string) => {
    persistVersionSchedule(
      { ...versionSchedule, events: versionSchedule.events.filter((e) => e.id !== id) },
      "已删除活动",
    );
  };

  const fullAtText = projection.isFull
    ? "已满体"
    : new Date(projection.fullAtIso).toLocaleString("zh-CN", {
        month: "2-digit",
        day: "2-digit",
        hour: "2-digit",
        minute: "2-digit",
        hour12: false,
      });

  const lastUpdateText = weekly.updatedAtMs
    ? new Date(weekly.updatedAtMs).toLocaleTimeString("zh-CN", {
        hour: "2-digit",
        minute: "2-digit",
        second: "2-digit",
        hour12: false,
      })
    : "未更新";

  const remnantDone = Math.max(0, weekly.remnantTotal - weekly.remnantRemaining);

  // Version countdown calculations
  const curStartMs = parseLocalDateTimeMs(versionSchedule.currentVersionStartIso);
  const curEndMs = parseLocalDateTimeMs(versionSchedule.currentVersionEndIso);
  const nextStartMs = parseLocalDateTimeMs(versionSchedule.nextVersionStartIso);
  const curVersionRemainingMs = Number.isFinite(curEndMs) ? curEndMs - nowMs : NaN;
  const nextVersionUntilMs = Number.isFinite(nextStartMs) ? nextStartMs - nowMs : NaN;
  const versionProgressPct =
    Number.isFinite(curStartMs) && Number.isFinite(curEndMs) && curEndMs > curStartMs
      ? Math.max(0, Math.min(100, Math.round(((nowMs - curStartMs) / (curEndMs - curStartMs)) * 100)))
      : 0;

  // Sort events: ongoing (soonest ending first) -> upcoming (soonest starting first) -> ended
  const classifiedEvents = useMemo(() => {
    return versionSchedule.events
      .map((ev) => {
        const sMs = parseLocalDateTimeMs(ev.startIso);
        const eMs = parseLocalDateTimeMs(ev.endIso);
        let status: "ongoing" | "upcoming" | "ended" = "ongoing";
        let sortKey = eMs;
        if (Number.isFinite(sMs) && nowMs < sMs) {
          status = "upcoming";
          sortKey = sMs;
        } else if (Number.isFinite(eMs) && nowMs > eMs) {
          status = "ended";
          sortKey = -eMs;
        }
        return { ev, sMs, eMs, status, sortKey };
      })
      .sort((a, b) => {
        const order = { ongoing: 0, upcoming: 1, ended: 2 };
        if (order[a.status] !== order[b.status]) return order[a.status] - order[b.status];
        return a.sortKey - b.sortKey;
      });
  }, [versionSchedule.events, nowMs]);

  return (
    <div className="h-full w-full flex flex-col overflow-y-auto px-6 py-5 gap-5">
      {/* Header Row with Primary「更新数据」Action */}
      <div className="shrink-0 flex flex-wrap items-center justify-between gap-4 border-b border-[var(--border-subtle)] pb-4">
        <div className="flex flex-wrap items-baseline gap-4">
          <h1 className="text-[22px] font-bold text-[var(--text-primary)] tracking-tight">
            体力日程
          </h1>
          <span className="text-[13.5px] text-[var(--text-secondary)] tabular">
            上限 {profile.maxValue} · 每小时 +{regenPerHour} · 距 04:00 换日 {dailyResetHms}
          </span>
          <span className="text-[12.5px] text-[var(--text-muted)] tabular">
            最近更新：{lastUpdateText}
          </span>
        </div>

        <div className="flex flex-wrap items-center gap-2.5">
          <select
            value={weekly.commissionHotkey}
            onChange={(e) => void persistWeekly({ commissionHotkey: e.target.value })}
            disabled={updating}
            className="h-9 px-3 rounded-lg border border-[var(--border-strong)] bg-[var(--bg-panel)] text-[13.5px] text-[var(--text-primary)] cursor-pointer"
          >
            {COMMISSION_HOTKEYS.map((k) => (
              <option key={k.value} value={k.value}>
                {k.label}
              </option>
            ))}
          </select>

          <button
            type="button"
            disabled={updating}
            onClick={() => void handleAutoUpdateData()}
            className="h-9 px-4 rounded-lg text-[14px] font-semibold flex items-center gap-2 cursor-pointer disabled:opacity-60"
            style={{ backgroundColor: "var(--accent)", color: "var(--accent-fg)" }}
          >
            <RefreshCw className={`w-4 h-4 ${updating ? "animate-spin" : ""}`} />
            <span>{updating ? "正在更新数据..." : "更新数据"}</span>
            {!updating && (
              <span className="px-1.5 py-0.2 rounded bg-black/15 text-[11px] font-semibold">
                {pauseKey} 暂停
              </span>
            )}
          </button>
          {updating && (
            <button
              type="button"
              onClick={() => void pauseAllTasks()}
              className="h-9 px-3.5 rounded-lg text-[13.5px] font-semibold cursor-pointer"
              style={{ backgroundColor: "var(--danger)", color: "#FFFFFF" }}
            >
              暂停 ({pauseKey})
            </button>
          )}

          <button
            type="button"
            onClick={() => playBuiltinSound("builtin:chime", alarmVolume, 1)}
            className="h-9 px-3 rounded-lg border border-[var(--border-strong)] bg-[var(--bg-panel)] text-[13px] font-medium text-[var(--text-primary)] hover:bg-[var(--bg-hover)] flex items-center gap-1.5 cursor-pointer"
          >
            <Volume2 className="w-4 h-4" />
            <span>试听提醒</span>
          </button>
        </div>
      </div>

      {/* Live Progress Strip when Auto-Updating */}
      {progress && (
        <div
          className="shrink-0 rounded-xl border px-4 py-3 flex items-center justify-between gap-4"
          style={{
            backgroundColor: "var(--bg-active)",
            borderColor: "var(--accent)",
          }}
        >
          <div className="flex items-center gap-2.5 text-[14px] font-medium text-[var(--accent)]">
            <RefreshCw className="w-4 h-4 animate-spin shrink-0" />
            <span>{progress.message}</span>
          </div>
          <span className="text-[13px] font-semibold tabular text-[var(--accent)]">
            步骤 {progress.step} / {progress.total}
          </span>
        </div>
      )}

      {/* Main Top-to-Bottom 50/50 Split: Left = 紧凑体力 + 周本委托 + 版本时间 | Right = 整半边版本活动 */}
      <div className="flex-1 min-h-0 grid grid-cols-1 lg:grid-cols-12 gap-4">
        {/* LEFT COLUMN (6 cols): Account/Home Level + Stamina + Compact Weekly Commissions + Version Schedule */}
        <div className="lg:col-span-6 flex flex-col gap-3.5 min-h-0 overflow-y-auto pr-0.5">
          {/* 0. 玩家名片风格：账号等级与家园等级 */}
          <AccountLevelBanner weekly={weekly} uid={activeUid} compact />

          {/* 1. 紧凑半宽：当前体力卡片 */}
          <section className="shrink-0 rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-panel)] p-4 space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div>
                <div className="text-[12.5px] font-semibold text-[var(--text-secondary)] flex items-center gap-1.5">
                  <Zap className="w-3.5 h-3.5 text-[var(--accent)]" />
                  <span>当前体力</span>
                </div>
                <div className="mt-1 flex items-baseline gap-2 tabular">
                  <span
                    className="text-[32px] font-bold leading-none"
                    style={{
                      color:
                        projection.current >= profile.alertThreshold
                          ? "var(--warning)"
                          : "var(--text-primary)",
                    }}
                  >
                    {projection.current}
                  </span>
                  <span className="text-[14px] text-[var(--text-muted)]">/ {profile.maxValue}</span>
                  <span className="text-[12.5px] font-medium text-[var(--text-secondary)]">
                    ({fillPct}%)
                  </span>
                </div>
              </div>

              <div className="grid grid-cols-3 gap-4 text-[12.5px] tabular">
                <div>
                  <div className="text-[11px] text-[var(--text-muted)]">下一点恢复</div>
                  <div className="font-bold text-[var(--text-primary)] mt-0.5 text-[14px]">
                    {projection.isFull ? "00:00:00" : formatDurationHms(projection.secondsToNextPoint)}
                  </div>
                </div>
                <div>
                  <div className="text-[11px] text-[var(--text-muted)]">回满倒计时</div>
                  <div className="font-bold text-[var(--text-primary)] mt-0.5 text-[14px]">
                    {projection.isFull ? "已回满" : formatDurationHms(projection.secondsToFull)}
                  </div>
                </div>
                <div>
                  <div className="text-[11px] text-[var(--text-muted)]">预计满体</div>
                  <div
                    className="font-bold mt-0.5 text-[14px]"
                    style={{ color: projection.isFull ? "var(--warning)" : "var(--accent)" }}
                  >
                    {fullAtText}
                  </div>
                </div>
              </div>
            </div>

            <div className="relative h-2.5 w-full rounded-full bg-[var(--bg-elevated)] overflow-hidden">
              <div
                className="h-full rounded-full transition-[width] duration-300"
                style={{
                  width: `${fillPct}%`,
                  backgroundColor:
                    projection.isFull
                      ? "var(--danger)"
                      : projection.current >= profile.alertThreshold
                        ? "var(--warning)"
                        : "var(--accent)",
                }}
              />
              <div
                title={`提醒阈值 ${profile.alertThreshold}`}
                className="absolute top-0 bottom-0 w-0.5 bg-[var(--star)]"
                style={{
                  left: `${Math.min(100, (profile.alertThreshold / Math.max(1, profile.maxValue)) * 100)}%`,
                }}
              />
            </div>

            <div className="pt-2 flex flex-wrap items-center justify-between gap-2 border-t border-[var(--border-subtle)]">
              <div className="flex flex-wrap items-center gap-1.5">
                <input
                  type="number"
                  min={0}
                  max={999}
                  value={calibrateInput}
                  onChange={(e) => setCalibrateInput(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter") void applyCalibration(Number(calibrateInput));
                  }}
                  className="w-16 h-7 px-2 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[12.5px] tabular text-[var(--text-primary)]"
                />
                <button
                  type="button"
                  onClick={() => void applyCalibration(Number(calibrateInput))}
                  className="h-7 px-2.5 rounded-md text-[12px] font-medium cursor-pointer"
                  style={{ backgroundColor: "var(--accent)", color: "var(--accent-fg)" }}
                >
                  校准
                </button>
                <button
                  type="button"
                  aria-pressed={autoSync}
                  onClick={() => void toggleAutoSync()}
                  className="h-7 px-2 rounded-md border border-[var(--border-subtle)] text-[12px] cursor-pointer aria-pressed:text-[var(--accent)]"
                >
                  {autoSync ? "暂停自动识别" : "开启自动识别"}
                </button>
                <button
                  type="button"
                  onClick={() => void applyCalibration(0)}
                  className="h-7 px-2 rounded-md border border-[var(--border-subtle)] text-[12px] text-[var(--text-secondary)] hover:bg-[var(--bg-hover)] cursor-pointer flex items-center gap-1"
                >
                  <RotateCcw className="w-3 h-3" />
                  <span>清零</span>
                </button>

                <span className="w-px h-4 bg-[var(--border-subtle)] mx-0.5" />

                {SPEND_PRESETS.map((cost) => (
                  <button
                    key={cost}
                    type="button"
                    onClick={() => void spendStamina(cost)}
                    className="h-7 px-2 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[12px] font-medium tabular text-[var(--text-primary)] hover:border-[var(--accent)] cursor-pointer"
                  >
                    -{cost}
                  </button>
                ))}
              </div>

              <div className="flex items-center gap-1.5">
                <span className="text-[12px] text-[var(--text-muted)]">提醒</span>
                <input
                  type="number"
                  min={1}
                  max={profile.maxValue}
                  value={profile.alertThreshold}
                  onChange={(e) =>
                    void persistProfile({
                      ...profile,
                      alertThreshold: Math.max(
                        1,
                        Math.min(profile.maxValue, Number(e.target.value) || 280),
                      ),
                    })
                  }
                  className="w-14 h-7 px-1.5 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[12.5px] tabular text-[var(--text-primary)]"
                />
                <button
                  type="button"
                  onClick={() =>
                    void persistProfile(
                      { ...profile, alertEnabled: !profile.alertEnabled },
                      !profile.alertEnabled ? "已开启满体提醒" : "已关闭满体提醒",
                    )
                  }
                  className="h-7 px-2.5 rounded-md border text-[12px] font-medium flex items-center gap-1 cursor-pointer"
                  style={{
                    backgroundColor: profile.alertEnabled ? "var(--bg-active)" : "transparent",
                    borderColor: profile.alertEnabled ? "var(--accent)" : "var(--border-subtle)",
                    color: profile.alertEnabled ? "var(--accent)" : "var(--text-secondary)",
                  }}
                >
                  <Bell className="w-3 h-3" />
                  <span>{profile.alertEnabled ? "开" : "关"}</span>
                </button>
              </div>
            </div>
          </section>

          {/* 2. 紧凑合并：本周往厄残影 + 蓝色/金色晶钥石 */}
          <section className="shrink-0 rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-panel)] p-4 space-y-3">
            {/* 本周往厄残影 3/3 */}
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div className="flex items-center gap-2.5 min-w-0">
                <span
                  className="w-8 h-8 rounded-lg flex items-center justify-center shrink-0"
                  style={{ backgroundColor: "var(--star-soft)", color: "var(--star)" }}
                >
                  <ShieldAlert className="w-4 h-4" />
                </span>
                <div className="min-w-0">
                  <div className="flex items-center gap-2">
                    <h2 className="text-[14.5px] font-bold text-[var(--text-primary)]">
                      本周往厄残影
                    </h2>
                    <span
                      className="px-2 py-0.5 rounded-full text-[11.5px] font-semibold"
                      style={{
                        backgroundColor:
                          weekly.remnantRemaining === 0
                            ? "var(--success-soft)"
                            : "var(--warning-soft)",
                        color:
                          weekly.remnantRemaining === 0
                            ? "var(--success)"
                            : "var(--warning)",
                      }}
                    >
                      {weekly.remnantRemaining === 0
                        ? "已完成"
                        : `还差 ${weekly.remnantRemaining} 次`}
                    </span>
                  </div>
                  <span className="text-[12px] text-[var(--text-muted)]">
                    周一 04:00 刷新 · 已刷 {remnantDone} / {weekly.remnantTotal}
                  </span>
                </div>
              </div>

              <div className="flex items-center gap-2.5 shrink-0">
                <span className="text-[20px] font-bold tabular text-[var(--text-primary)]">
                  {weekly.remnantRemaining}
                  <span className="text-[13px] font-normal text-[var(--text-muted)]">
                    /{weekly.remnantTotal}
                  </span>
                </span>
                <div className="flex items-center gap-1">
                  <button
                    type="button"
                    onClick={() =>
                      void persistWeekly({
                        remnantRemaining: Math.max(0, weekly.remnantRemaining - 1),
                      })
                    }
                    className="w-7 h-7 rounded-md border border-[var(--border-strong)] bg-[var(--bg-elevated)] flex items-center justify-center hover:bg-[var(--bg-hover)] cursor-pointer"
                  >
                    <Minus className="w-3.5 h-3.5" />
                  </button>
                  <button
                    type="button"
                    onClick={() =>
                      void persistWeekly({
                        remnantRemaining: Math.min(
                          weekly.remnantTotal,
                          weekly.remnantRemaining + 1,
                        ),
                      })
                    }
                    className="w-7 h-7 rounded-md border border-[var(--border-strong)] bg-[var(--bg-elevated)] flex items-center justify-center hover:bg-[var(--bg-hover)] cursor-pointer"
                  >
                    <Plus className="w-3.5 h-3.5" />
                  </button>
                </div>
              </div>
            </div>

            <div className="grid grid-cols-3 gap-1.5">
              {Array.from({ length: weekly.remnantTotal }, (_, i) => {
                const completed = i < remnantDone;
                return (
                  <div
                    key={i}
                    className="h-2 rounded-full transition-colors"
                    style={{
                      backgroundColor: completed ? "var(--success)" : "var(--bg-elevated)",
                      border: completed ? "none" : "1px solid var(--border-strong)",
                    }}
                  />
                );
              })}
            </div>

            <div className="border-t border-[var(--border-subtle)] pt-3 grid grid-cols-1 sm:grid-cols-2 gap-2.5">
              {/* 蓝色晶钥石（仅扫图同步，不支持手动改动） */}
              <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)]/65 px-3.5 py-2.5 flex items-center justify-between gap-2">
                <div className="flex items-center gap-2.5 min-w-0">
                  <span
                    className="w-8 h-8 rounded-lg flex items-center justify-center shrink-0"
                    style={{ backgroundColor: "rgba(37, 99, 235, 0.12)", color: "#2563EB" }}
                  >
                    <Gem className="w-4 h-4" />
                  </span>
                  <div className="min-w-0">
                    <div className="text-[13.5px] font-bold text-[var(--text-primary)] truncate">
                      蓝色晶钥石
                    </div>
                    <div className="text-[11.5px] text-[var(--text-muted)]">仅扫图获取</div>
                  </div>
                </div>
                <span className="text-[20px] font-bold tabular text-[#2563EB] shrink-0">
                  {weekly.blueKeystones}
                </span>
              </div>

              {/* 金色晶钥石（仅扫图同步，不支持手动改动） */}
              <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)]/65 px-3.5 py-2.5 flex items-center justify-between gap-2">
                <div className="flex items-center gap-2.5 min-w-0">
                  <span
                    className="w-8 h-8 rounded-lg flex items-center justify-center shrink-0"
                    style={{ backgroundColor: "rgba(217, 119, 6, 0.14)", color: "#D97706" }}
                  >
                    <Gem className="w-4 h-4" />
                  </span>
                  <div className="min-w-0">
                    <div className="text-[13.5px] font-bold text-[var(--text-primary)] truncate">
                      金色晶钥石
                    </div>
                    <div className="text-[11.5px] text-[var(--text-muted)]">仅扫图获取</div>
                  </div>
                </div>
                <span className="text-[20px] font-bold tabular text-[#D97706] shrink-0">
                  {weekly.goldKeystones}
                </span>
              </div>
            </div>
          </section>

          {/* 2. 当前版本与下个版本时间 */}
          <section className="shrink-0 rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-panel)] p-4 space-y-3">
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <CalendarClock className="w-4.5 h-4.5 text-[var(--accent)]" />
                <h2 className="text-[15px] font-bold text-[var(--text-primary)]">
                  当前与下版本时间
                </h2>
              </div>
              <div className="flex items-center gap-2">
                {editingVersion ? (
                  <>
                    <button
                      type="button"
                      onClick={handleSaveVersion}
                      className="h-7 px-2.5 rounded-lg text-[12.5px] font-semibold flex items-center gap-1 cursor-pointer"
                      style={{ backgroundColor: "var(--accent)", color: "var(--accent-fg)" }}
                    >
                      <Check className="w-3.5 h-3.5" />
                      <span>保存</span>
                    </button>
                    <button
                      type="button"
                      onClick={() => setEditingVersion(false)}
                      className="h-7 px-2.5 rounded-lg border border-[var(--border-subtle)] text-[12.5px] text-[var(--text-secondary)] cursor-pointer"
                    >
                      取消
                    </button>
                  </>
                ) : (
                  <>
                    <button
                      type="button"
                      onClick={() => {
                        setVersionDraft(versionSchedule);
                        setEditingVersion(true);
                      }}
                      className="h-7 px-2.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[12.5px] text-[var(--text-secondary)] hover:text-[var(--text-primary)] flex items-center gap-1 cursor-pointer"
                    >
                      <Edit3 className="w-3 h-3" />
                      <span>编辑</span>
                    </button>
                    <button
                      type="button"
                      onClick={() =>
                        persistVersionSchedule(DEFAULT_VERSION_SCHEDULE, "已恢复默认版本与活动日历")
                      }
                      title="恢复默认日程"
                      className="h-7 px-2 rounded-lg border border-[var(--border-subtle)] text-[12px] text-[var(--text-muted)] hover:text-[var(--text-primary)] cursor-pointer"
                    >
                      重置
                    </button>
                  </>
                )}
              </div>
            </div>

            {editingVersion ? (
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5 text-[12.5px]">
                <label className="space-y-1">
                  <span className="text-[var(--text-secondary)] block">当前版本名称</span>
                  <input
                    type="text"
                    value={versionDraft.currentVersionName}
                    onChange={(e) =>
                      setVersionDraft({ ...versionDraft, currentVersionName: e.target.value })
                    }
                    className="w-full h-8 px-2.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[var(--text-primary)]"
                  />
                </label>
                <label className="space-y-1">
                  <span className="text-[var(--text-secondary)] block">当前版本结束时间</span>
                  <input
                    type="datetime-local"
                    value={versionDraft.currentVersionEndIso}
                    onChange={(e) =>
                      setVersionDraft({ ...versionDraft, currentVersionEndIso: e.target.value })
                    }
                    className="w-full h-8 px-2 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] tabular text-[var(--text-primary)]"
                  />
                </label>
                <label className="space-y-1">
                  <span className="text-[var(--text-secondary)] block">下个版本名称</span>
                  <input
                    type="text"
                    value={versionDraft.nextVersionName}
                    onChange={(e) =>
                      setVersionDraft({ ...versionDraft, nextVersionName: e.target.value })
                    }
                    className="w-full h-8 px-2.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[var(--text-primary)]"
                  />
                </label>
                <label className="space-y-1">
                  <span className="text-[var(--text-secondary)] block">下个版本开启时间</span>
                  <input
                    type="datetime-local"
                    value={versionDraft.nextVersionStartIso}
                    onChange={(e) =>
                      setVersionDraft({ ...versionDraft, nextVersionStartIso: e.target.value })
                    }
                    className="w-full h-8 px-2 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] tabular text-[var(--text-primary)]"
                  />
                </label>
              </div>
            ) : (
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                {/* Current Version Box */}
                <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] p-3.5 space-y-2">
                  <div className="flex items-center justify-between">
                    <span className="text-[12px] font-medium text-[var(--text-muted)]">
                      当前版本
                    </span>
                    <span
                      className="px-2 py-0.5 rounded-full text-[11px] font-semibold"
                      style={{ backgroundColor: "var(--success-soft)", color: "var(--success)" }}
                    >
                      进行中
                    </span>
                  </div>
                  <div className="text-[16px] font-bold text-[var(--text-primary)] truncate">
                    {versionSchedule.currentVersionName}
                  </div>
                  <div className="text-[12.5px] text-[var(--text-secondary)] tabular">
                    开到：<strong className="text-[var(--text-primary)]">{formatShortDate(versionSchedule.currentVersionEndIso)}</strong>
                  </div>
                  <div className="flex items-center justify-between text-[12.5px] tabular">
                    <span className="text-[var(--accent)] font-semibold">
                      {Number.isFinite(curVersionRemainingMs)
                        ? curVersionRemainingMs > 0
                          ? `还剩 ${formatRemainingDaysHours(curVersionRemainingMs)}`
                          : "已结束"
                        : "--"}
                    </span>
                    <span className="text-[var(--text-muted)]">已过 {versionProgressPct}%</span>
                  </div>
                  <div className="h-1.5 w-full rounded-full bg-[var(--bg-panel)] overflow-hidden">
                    <div
                      className="h-full rounded-full bg-[var(--accent)]"
                      style={{ width: `${versionProgressPct}%` }}
                    />
                  </div>
                </div>

                {/* Next Version Box */}
                <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] p-3.5 flex flex-col justify-between space-y-2">
                  <div className="flex items-center justify-between">
                    <span className="text-[12px] font-medium text-[var(--text-muted)]">
                      下个版本
                    </span>
                    <span
                      className="px-2 py-0.5 rounded-full text-[11px] font-semibold"
                      style={{ backgroundColor: "var(--bg-active)", color: "var(--accent)" }}
                    >
                      预告
                    </span>
                  </div>
                  <div className="text-[16px] font-bold text-[var(--text-primary)] truncate">
                    {versionSchedule.nextVersionName}
                  </div>
                  <div className="text-[12.5px] text-[var(--text-secondary)] tabular">
                    开启：<strong className="text-[var(--text-primary)]">{formatShortDate(versionSchedule.nextVersionStartIso)}</strong>
                  </div>
                  <div className="text-[13.5px] font-bold text-[var(--star)] tabular">
                    {Number.isFinite(nextVersionUntilMs)
                      ? nextVersionUntilMs > 0
                        ? `距开启 ${formatRemainingDaysHours(nextVersionUntilMs)}`
                        : "已开启"
                      : "--"}
                  </div>
                </div>
              </div>
            )}
          </section>
        </div>

        {/* RIGHT COLUMN (6 cols, Full Height): Dedicated Version Events Board */}
        <div className="lg:col-span-6 flex flex-col min-h-0">
          {/* Activity Events List Card */}
          <section className="flex-1 min-h-0 rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-panel)] flex flex-col overflow-hidden">
            <div className="px-5 py-3 border-b border-[var(--border-subtle)] flex flex-wrap items-center justify-between gap-2 shrink-0">
              <div className="flex items-center gap-2.5">
                <Sparkles className="w-4.5 h-4.5 text-[var(--star)]" />
                <h2 className="text-[16px] font-bold text-[var(--text-primary)]">版本活动时间</h2>
                <span className="text-[12.5px] text-[var(--text-muted)] tabular">
                  共 {versionSchedule.events.length} 项
                </span>
              </div>
              <div className="flex flex-wrap items-center gap-1.5">
                {EVENT_NEWS_SOURCES.map((src) => (
                  <button
                    key={src.label}
                    type="button"
                    onClick={() => openNewsSource(src.url)}
                    className="h-7 px-2 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-elevated)] hover:bg-[var(--bg-hover)] text-[11.5px] text-[var(--text-secondary)] hover:text-[var(--text-primary)] inline-flex items-center gap-1 cursor-pointer"
                  >
                    <ExternalLink className="w-3 h-3" />
                    <span>{src.label}</span>
                  </button>
                ))}
                <button
                  type="button"
                  onClick={() => setAddingEvent((v) => !v)}
                  className="h-7 px-2.5 rounded-lg text-[12.5px] font-medium flex items-center gap-1 cursor-pointer ml-1"
                  style={{ backgroundColor: "var(--accent)", color: "var(--accent-fg)" }}
                >
                  {addingEvent ? <X className="w-3.5 h-3.5" /> : <Plus className="w-3.5 h-3.5" />}
                  <span>{addingEvent ? "取消" : "添加活动"}</span>
                </button>
              </div>
            </div>

            {addingEvent && (
              <div className="px-5 py-3.5 border-b border-[var(--border-subtle)] bg-[var(--bg-elevated)] grid grid-cols-1 md:grid-cols-12 gap-2.5 items-end text-[13px] shrink-0">
                <label className="md:col-span-4 space-y-1">
                  <span className="text-[12px] text-[var(--text-muted)] block">活动名称</span>
                  <input
                    type="text"
                    placeholder="如：新限定卡池 / 限时挑战"
                    value={newEvName}
                    onChange={(e) => setNewEvName(e.target.value)}
                    className="w-full h-8 px-2.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-panel)] text-[var(--text-primary)]"
                  />
                </label>
                <label className="md:col-span-2 space-y-1">
                  <span className="text-[12px] text-[var(--text-muted)] block">分类</span>
                  <select
                    value={newEvTag}
                    onChange={(e) => setNewEvTag(e.target.value as GameEventItem["tag"])}
                    className="w-full h-8 px-2 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-panel)] text-[var(--text-primary)]"
                  >
                    <option value="卡池">卡池</option>
                    <option value="版本活动">版本活动</option>
                    <option value="限时活动">限时活动</option>
                  </select>
                </label>
                <label className="md:col-span-2 space-y-1">
                  <span className="text-[12px] text-[var(--text-muted)] block">开启时间</span>
                  <input
                    type="datetime-local"
                    value={newEvStart}
                    onChange={(e) => setNewEvStart(e.target.value)}
                    className="w-full h-8 px-1.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-panel)] text-[12px] tabular text-[var(--text-primary)]"
                  />
                </label>
                <label className="md:col-span-2 space-y-1">
                  <span className="text-[12px] text-[var(--text-muted)] block">结束时间</span>
                  <input
                    type="datetime-local"
                    value={newEvEnd}
                    onChange={(e) => setNewEvEnd(e.target.value)}
                    className="w-full h-8 px-1.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-panel)] text-[12px] tabular text-[var(--text-primary)]"
                  />
                </label>
                <div className="md:col-span-2">
                  <button
                    type="button"
                    disabled={!newEvName.trim()}
                    onClick={handleAddEvent}
                    className="w-full h-8 rounded-lg text-[13px] font-semibold cursor-pointer disabled:opacity-40"
                    style={{ backgroundColor: "var(--accent)", color: "var(--accent-fg)" }}
                  >
                    确认添加
                  </button>
                </div>
              </div>
            )}

            <div className="flex-1 overflow-y-auto divide-y divide-[var(--border-subtle)]">
              {classifiedEvents.map(({ ev, sMs, eMs, status }) => {
                const statusBadge =
                  status === "ongoing"
                    ? {
                        label: `剩 ${formatRemainingDaysHours(eMs - nowMs)}`,
                        bg: "var(--success-soft)",
                        fg: "var(--success)",
                      }
                    : status === "upcoming"
                      ? {
                          label: `${formatRemainingDaysHours(sMs - nowMs)} 后开启`,
                          bg: "var(--bg-active)",
                          fg: "var(--accent)",
                        }
                      : {
                          label: "已结束",
                          bg: "var(--bg-elevated)",
                          fg: "var(--text-muted)",
                        };

                const tagColor =
                  ev.tag === "卡池"
                    ? { bg: "var(--star-soft)", fg: "var(--star)" }
                    : ev.tag === "限时活动"
                      ? { bg: "var(--warning-soft)", fg: "var(--warning)" }
                      : { bg: "var(--bg-elevated)", fg: "var(--text-secondary)" };

                const evArt = ev.tag === "卡池" ? resolveEventArtwork(ev) : null;
                return (
                  <div
                    key={ev.id}
                    className="group relative overflow-hidden px-5 py-3.5 flex items-center justify-between gap-3 hover:bg-[var(--bg-hover)] transition-colors"
                  >
                    {evArt && (
                      <div
                        aria-hidden
                        className="pointer-events-none select-none absolute inset-y-0 right-0 w-[34%] overflow-hidden"
                        style={{
                          WebkitMaskImage:
                            "linear-gradient(to left, rgba(0,0,0,0.92) 0%, rgba(0,0,0,0.5) 55%, rgba(0,0,0,0) 100%)",
                          maskImage:
                            "linear-gradient(to left, rgba(0,0,0,0.92) 0%, rgba(0,0,0,0.5) 55%, rgba(0,0,0,0) 100%)",
                        }}
                      >
                        <img
                          src={evArt.src}
                          alt=""
                          loading="lazy"
                          className="w-full h-full object-cover opacity-[0.46] group-hover:opacity-[0.62] transition-all duration-300"
                          style={{ objectPosition: "center 22%" }}
                        />
                      </div>
                    )}
                    <div className="relative z-10 min-w-0 space-y-1">
                      <div className="flex items-center gap-2">
                        <span
                          className="px-2 py-0.5 rounded text-[11.5px] font-semibold shrink-0"
                          style={{ backgroundColor: tagColor.bg, color: tagColor.fg }}
                        >
                          {ev.tag}
                        </span>
                        <span
                          className={`text-[14.5px] font-semibold truncate ${
                            status === "ended"
                              ? "line-through text-[var(--text-muted)]"
                              : "text-[var(--text-primary)]"
                          }`}
                        >
                          {ev.name}
                        </span>
                      </div>
                      <div className="text-[12px] text-[var(--text-muted)] tabular flex flex-wrap items-center gap-2">
                        <span>
                          {formatMonthDayTime(ev.startIso)} ~ {formatMonthDayTime(ev.endIso)}
                        </span>
                        {ev.sourceLabel && (
                          <span className="px-1.5 py-0.5 rounded bg-[var(--bg-elevated)] text-[11px] text-[var(--text-secondary)]">
                            来源：{ev.sourceLabel}
                          </span>
                        )}
                      </div>
                    </div>

                    <div className="flex items-center gap-2.5 shrink-0">
                      <span
                        className="px-2.5 py-1 rounded-lg text-[12.5px] font-semibold tabular"
                        style={{ backgroundColor: statusBadge.bg, color: statusBadge.fg }}
                      >
                        {statusBadge.label}
                      </span>
                      <button
                        type="button"
                        onClick={() => handleDeleteEvent(ev.id)}
                        title="删除"
                        className="p-1.5 rounded-md text-[var(--text-muted)] hover:text-[var(--danger)] hover:bg-[var(--danger-soft)] cursor-pointer"
                      >
                        <Trash2 className="w-4 h-4" />
                      </button>
                    </div>
                  </div>
                );
              })}
              {classifiedEvents.length === 0 && (
                <div className="p-8 text-center text-[13.5px] text-[var(--text-muted)]">
                  暂无活动日程，可点击右上角「添加活动」记录。
                </div>
              )}
            </div>
          </section>
        </div>
      </div>
    </div>
  );
}
