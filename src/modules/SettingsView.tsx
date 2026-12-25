import { useEffect, useState } from "react";
import {
  Archive,
  Bell,
  Database,
  Download,
  FileWarning,
  FolderOpen,
  Keyboard,
  Minimize2,
  Moon,
  Plus,
  Power,
  RefreshCw,
  Sliders,
  Sun,
  Trash2,
  Volume2,
} from "lucide-react";
import { playBuiltinSound } from "@/services/audioAlert";
import { nativeBridge } from "@/services/nativeBridge";
import {
  refreshAllWikiData,
  refreshWikiData,
  useWikiData,
  useWikiRefreshProgress,
  useWikiRefreshScope,
  type WikiScope,
} from "@/services/wikiData";
import { modifiers, functionKeys, extraKeys, shortcutError } from "@/utils/hotkeys";
import { useAppStore } from "@/stores/useAppStore";
import type {
  AlarmRule,
  UpdateDownloadProgress,
  UpdateDownloadResult,
} from "@/types/app";

function formatBytes(bytes: number): string {
  if (!bytes) return "未知";
  const mb = bytes / 1024 / 1024;
  if (mb >= 1) return `${mb.toFixed(1)} MB`;
  return `${Math.max(1, Math.round(bytes / 1024))} KB`;
}

type SettingsTab = "general" | "alarms" | "automation" | "updater";

const SOUND_OPTIONS = [
  { value: "builtin:rare-alert", label: "内置 · 星彩警报音" },
  { value: "builtin:chime", label: "内置 · 清脆提示音" },
  { value: "builtin:soft-bell", label: "内置 · 轻柔铃声" },
];

export function SettingsView() {
  const settings = useAppStore((s) => s.settings);
  const updateSettings = useAppStore((s) => s.updateSettings);
  const alarmRules = useAppStore((s) => s.alarmRules);
  const saveAlarmRule = useAppStore((s) => s.saveAlarmRule);
  const removeAlarmRule = useAppStore((s) => s.removeAlarmRule);
  const updateResult = useAppStore((s) => s.updateResult);
  const checkingUpdate = useAppStore((s) => s.checkingUpdate);
  const checkUpdates = useAppStore((s) => s.checkUpdates);
  const dataDirPath = useAppStore((s) => s.dataDirPath);
  const notify = useAppStore((s) => s.notify);
  const appendLog = useAppStore((s) => s.appendLog);
  const wikiData = useWikiData();
  const wikiRefreshing = useWikiRefreshScope();
  const wikiProgressText = useWikiRefreshProgress();

  const [tab, setTab] = useState<SettingsTab>("general");
  const [newAlarmName, setNewAlarmName] = useState("");
  const [newAlarmTrigger, setNewAlarmTrigger] = useState("每日 20:00");
  const [appVersion, setAppVersion] = useState("");
  const [downloading, setDownloading] = useState(false);
  const [downloadKind, setDownloadKind] = useState<"patch" | "full" | null>(null);
  const [downloadProgress, setDownloadProgress] =
    useState<UpdateDownloadProgress | null>(null);
  const [downloaded, setDownloaded] = useState<{
    result: UpdateDownloadResult;
    isPatch: boolean;
  } | null>(null);
  const [installing, setInstalling] = useState(false);

  useEffect(() => {
    void nativeBridge
      .getAppVersion()
      .then(setAppVersion)
      .catch(() => setAppVersion(""));
  }, []);

  useEffect(() => {
    let unlisten: (() => void) | undefined;
    void nativeBridge
      .onUpdateDownloadProgress((progress) => setDownloadProgress(progress))
      .then((fn) => {
        unlisten = fn;
      })
      .catch(() => {});
    return () => unlisten?.();
  }, []);

  useEffect(() => {
    setDownloaded(null);
    setDownloadProgress(null);
  }, [updateResult]);

  const handleDownloadUpdate = async (isPatch = false) => {
    if (!updateResult) return;
    const url = isPatch ? updateResult.patchUrl : updateResult.downloadUrl;
    const sha = isPatch ? updateResult.patchSha256 : updateResult.sha256;
    const size = isPatch ? updateResult.patchSize : updateResult.downloadSize;
    if (!url) {
      notify(
        isPatch
          ? "当前版本没有可用的增量包，请下载完整包"
          : "版本清单里没有下载地址，请稍后再试或切换更新源",
      );
      return;
    }
    setDownloading(true);
    setDownloadKind(isPatch ? "patch" : "full");
    setDownloadProgress(null);
    setDownloaded(null);
    try {
      const result = await nativeBridge.downloadUpdate(url, sha, size);
      setDownloaded({ result, isPatch });
      notify(
        result.verified
          ? `${isPatch ? "增量包" : "完整包"}下载完成，SHA256 校验通过`
          : `${isPatch ? "增量包" : "完整包"}下载完成（清单未提供 SHA256，未做完整性校验）`,
      );
    } catch (err) {
      notify(`下载${isPatch ? "增量包" : "更新包"}失败：${String(err)}`);
    } finally {
      setDownloading(false);
      setDownloadKind(null);
    }
  };

  const handleInstallUpdate = async () => {
    if (!downloaded) return;
    const confirmed = window.confirm(
      downloaded.isPatch
        ? "将安装增量补丁：关闭 APtools、覆盖有变化的文件，然后自动重启。\n如果补丁安装失败，程序会自动重新打开；你也可以再下载完整包。\n用户数据保存在独立的数据目录，不会丢失。\n\n继续吗？"
        : "安装会关闭 APtools、覆盖程序文件，然后自动重启。\n用户数据保存在独立的数据目录，不会丢失。\n\n继续安装吗？",
    );
    if (!confirmed) return;
    setInstalling(true);
    try {
      const message = await nativeBridge.installUpdate(
        downloaded.result.path,
        downloaded.isPatch,
      );
      notify(message);
    } catch (err) {
      setInstalling(false);
      notify(`安装更新失败：${String(err)}`);
    }
  };

  const handleAddAlarm = () => {
    const trimmed = newAlarmName.trim();
    if (!trimmed) return;
    const rule: AlarmRule = {
      id: `custom-${Date.now()}`,
      name: trimmed,
      category: "schedule",
      enabled: true,
      triggerValue: newAlarmTrigger.trim() || "自定义提醒",
      soundFile: "builtin:chime",
      repeatCount: 2,
      volume: settings.alarmVolume,
    };
    void saveAlarmRule(rule);
    setNewAlarmName("");
  };

  return (
    <div className="h-full flex flex-col overflow-hidden">
      <div className="px-6 pt-5 pb-3.5 border-b border-[var(--border-subtle)] flex items-center justify-between gap-4">
        <h1 className="text-[22px] font-bold text-[var(--text-primary)] tracking-tight">
          设置
        </h1>
        <div className="text-[12.5px] text-[var(--text-muted)] tabular">
          {dataDirPath || "初始化中..."}
        </div>
      </div>

      {/* Sub-navigation Tabs */}
      <div className="px-6 pt-2 border-b border-[var(--border-subtle)] flex items-center gap-5">
        {(
          [
            { id: "general", label: "常规与外观", icon: Sliders },
            { id: "alarms", label: "闹钟与提醒", icon: Bell },
            { id: "automation", label: "热键与后台捕获", icon: Keyboard },
            { id: "updater", label: "更新设置", icon: Download },
          ] as const
        ).map((item) => {
          const Icon = item.icon;
          const active = tab === item.id;
          return (
            <button
              key={item.id}
              type="button"
              onClick={() => setTab(item.id)}
              className="py-2.5 text-[14px] font-medium flex items-center gap-2 border-b-2 transition-colors cursor-pointer"
              style={{
                borderColor: active ? "var(--accent)" : "transparent",
                color: active ? "var(--text-primary)" : "var(--text-secondary)",
              }}
            >
              <Icon className="w-4 h-4" />
              <span>{item.label}</span>
            </button>
          );
        })}
      </div>

      {/* Tab Content */}
      <div className="flex-1 overflow-y-auto px-6 py-5">
        {tab === "general" && (
          <div className="w-full space-y-5">
            <section className="az-card divide-y divide-[var(--border-subtle)]">
              <div className="p-4 flex items-center justify-between gap-4">
                <div className="text-[15px] font-semibold text-[var(--text-primary)]">
                  界面主题
                </div>
                <div className="flex items-center gap-1.5">
                  <button
                    type="button"
                    onClick={() => void updateSettings({ theme: "dark" })}
                    className="h-8 px-3 rounded-md border text-xs font-medium flex items-center gap-1.5 cursor-pointer"
                    style={{
                      backgroundColor:
                        settings.theme === "dark" ? "var(--bg-active)" : "transparent",
                      borderColor:
                        settings.theme === "dark" ? "var(--accent)" : "var(--border-subtle)",
                      color:
                        settings.theme === "dark" ? "var(--accent)" : "var(--text-secondary)",
                    }}
                  >
                    <Moon className="w-3.5 h-3.5" />
                    <span>暗色</span>
                  </button>
                  <button
                    type="button"
                    onClick={() => void updateSettings({ theme: "light" })}
                    className="h-8 px-3 rounded-md border text-xs font-medium flex items-center gap-1.5 cursor-pointer"
                    style={{
                      backgroundColor:
                        settings.theme === "light" ? "var(--bg-active)" : "transparent",
                      borderColor:
                        settings.theme === "light" ? "var(--accent)" : "var(--border-subtle)",
                      color:
                        settings.theme === "light" ? "var(--accent)" : "var(--text-secondary)",
                    }}
                  >
                    <Sun className="w-3.5 h-3.5" />
                    <span>浅色</span>
                  </button>
                </div>
              </div>

              <div className="p-4 flex items-center justify-between gap-4">
                <div className="text-[15px] font-semibold text-[var(--text-primary)]">
                  低耗省电模式
                </div>
                <ToggleSwitch
                  checked={settings.lowPowerMode}
                  onChange={(v) => void updateSettings({ lowPowerMode: v })}
                />
              </div>

              <div className="p-4 space-y-3">
                <div className="text-[15px] font-semibold text-[var(--text-primary)]">
                  点击右上角关闭按钮时
                </div>
                <div className="flex flex-wrap items-center gap-2">
                  {([["每次询问", null], ["完全退出", false], ["最小化到托盘", true]] as const).map(([label, tray]) => {
                    const selected = tray === null ? !settings.rememberCloseChoice : settings.rememberCloseChoice && settings.closeToTray === tray;
                    return <button key={label} type="button" aria-pressed={selected}
                      onClick={() => void updateSettings(tray === null ? { rememberCloseChoice: false } : { rememberCloseChoice: true, closeToTray: tray })}
                      className="h-8 px-3 rounded-md border text-xs font-medium flex items-center gap-1.5 cursor-pointer"
                      style={{ backgroundColor: selected ? "var(--bg-active)" : "transparent", borderColor: selected ? "var(--accent)" : "var(--border-subtle)", color: selected ? "var(--accent)" : "var(--text-secondary)" }}>
                      {tray === true ? <Minimize2 size={14}/> : tray === false ? <Power size={14}/> : null}{label}
                    </button>;
                  })}
                </div>
              </div>
            </section>
          </div>
        )}

        {tab === "alarms" && (
          <div className="w-full space-y-5">
            <section className="az-card p-4 space-y-4">
              <div className="flex items-center justify-between gap-4">
                <div className="text-[15px] font-semibold text-[var(--text-primary)]">
                  全局告警音量
                </div>
                <div className="flex items-center gap-3 w-52">
                  <input
                    type="range"
                    min={10}
                    max={100}
                    step={5}
                    value={settings.alarmVolume}
                    onChange={(e) =>
                      void updateSettings({ alarmVolume: Number(e.target.value) })
                    }
                    className="flex-1 accent-[var(--accent)] cursor-pointer"
                  />
                  <span className="w-10 text-right text-xs font-medium tabular">
                    {settings.alarmVolume}%
                  </span>
                </div>
              </div>

              <div className="pt-3 border-t border-[var(--border-subtle)] flex items-center justify-between gap-4">
                <div className="text-[15px] font-semibold text-[var(--text-primary)]">
                  夜间免打扰时段
                </div>
                <div className="flex items-center gap-2">
                  <input
                    type="time"
                    value={settings.quietHoursStart}
                    onChange={(e) =>
                      void updateSettings({ quietHoursStart: e.target.value })
                    }
                    className="h-8 px-2 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-xs tabular text-[var(--text-primary)]"
                  />
                  <span className="text-xs text-[var(--text-muted)]">至</span>
                  <input
                    type="time"
                    value={settings.quietHoursEnd}
                    onChange={(e) =>
                      void updateSettings({ quietHoursEnd: e.target.value })
                    }
                    className="h-8 px-2 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-xs tabular text-[var(--text-primary)]"
                  />
                  <ToggleSwitch
                    checked={settings.quietHoursEnabled}
                    onChange={(v) => void updateSettings({ quietHoursEnabled: v })}
                  />
                </div>
              </div>
            </section>

            {/* Alarm Rules List */}
            <section className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-panel)] divide-y divide-[var(--border-subtle)]">
              <div className="px-4 py-3 flex items-center justify-between">
                <h2 className="text-[13px] font-semibold text-[var(--text-primary)]">
                  闹钟与提醒规则
                </h2>
                <span className="text-xs text-[var(--text-muted)] tabular">
                  共 {alarmRules.length} 条
                </span>
              </div>

              {alarmRules.map((rule) => (
                <div
                  key={rule.id}
                  className="px-4 py-3 flex items-center justify-between gap-4"
                >
                  <div className="min-w-0">
                    <div className="flex items-center gap-2">
                      <span className="text-[15px] font-semibold text-[var(--text-primary)] truncate">
                        {rule.name}
                      </span>
                      <span className="px-1.5 py-0.2 rounded text-[11px] bg-[var(--bg-elevated)] text-[var(--text-secondary)] tabular">
                        {rule.triggerValue}
                      </span>
                    </div>
                    <div className="mt-1.5 flex items-center gap-2">
                      <select
                        value={rule.soundFile}
                        onChange={(e) =>
                          void saveAlarmRule({ ...rule, soundFile: e.target.value })
                        }
                        className="h-7 px-2 rounded border border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-xs text-[var(--text-primary)]"
                      >
                        {SOUND_OPTIONS.map((opt) => (
                          <option key={opt.value} value={opt.value}>
                            {opt.label}
                          </option>
                        ))}
                      </select>
                      <button
                        type="button"
                        onClick={() =>
                          playBuiltinSound(rule.soundFile, rule.volume, 1)
                        }
                        className="h-7 px-2 rounded border border-[var(--border-subtle)] text-xs text-[var(--text-secondary)] hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)] flex items-center gap-1 cursor-pointer"
                      >
                        <Volume2 className="w-3.5 h-3.5" />
                        <span>试听</span>
                      </button>
                    </div>
                  </div>

                  <div className="flex items-center gap-2 shrink-0">
                    <ToggleSwitch
                      checked={rule.enabled}
                      onChange={(enabled) => void saveAlarmRule({ ...rule, enabled })}
                    />
                    {rule.id.startsWith("custom-") && (
                      <button
                        type="button"
                        onClick={() => void removeAlarmRule(rule.id)}
                        title="删除该规则"
                        className="p-1.5 rounded text-[var(--text-muted)] hover:text-[var(--danger)] hover:bg-[var(--danger-soft)] cursor-pointer"
                      >
                        <Trash2 className="w-3.5 h-3.5" />
                      </button>
                    )}
                  </div>
                </div>
              ))}

              {/* Inline Add Custom Alarm */}
              <div className="px-4 py-3 flex items-center gap-2">
                <input
                  type="text"
                  placeholder="新建闹钟名称（如：周本清空提醒）"
                  value={newAlarmName}
                  onChange={(e) => setNewAlarmName(e.target.value)}
                  className="flex-1 h-8 px-2.5 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-xs text-[var(--text-primary)] placeholder:text-[var(--text-muted)]"
                />
                <input
                  type="text"
                  placeholder="触发条件"
                  value={newAlarmTrigger}
                  onChange={(e) => setNewAlarmTrigger(e.target.value)}
                  className="w-40 h-8 px-2.5 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-xs text-[var(--text-primary)] placeholder:text-[var(--text-muted)]"
                />
                <button
                  type="button"
                  onClick={handleAddAlarm}
                  disabled={!newAlarmName.trim()}
                  className="h-8 px-3 rounded-md text-xs font-medium flex items-center gap-1 cursor-pointer disabled:opacity-40 disabled:cursor-not-allowed"
                  style={{
                    backgroundColor: "var(--accent)",
                    color: "var(--accent-fg)",
                  }}
                >
                  <Plus className="w-3.5 h-3.5" />
                  <span>添加</span>
                </button>
              </div>
            </section>
          </div>
        )}

        {tab === "automation" && (
          <div className="w-full space-y-5">
            <section className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-panel)] divide-y divide-[var(--border-subtle)]">
              <div className="p-4 flex items-center justify-between gap-4">
                <div>
                  <div className="text-[15px] font-semibold text-[var(--text-primary)]">
                    画面捕获方式
                  </div>
                </div>
                <select
                  value={settings.captureBackend}
                  onChange={(e) =>
                    void updateSettings({
                      captureBackend: e.target.value as "wgc" | "gdi",
                    })
                  }
                  className="h-8 px-2.5 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-xs text-[var(--text-primary)]"
                >
                  <option value="wgc">默认模式（推荐）</option>
                  <option value="gdi">兼容模式</option>
                </select>
              </div>

              <div className="p-4 flex items-center justify-between gap-4">
                <div>
                  <div className="text-[15px] font-semibold text-[var(--text-primary)]">
                    特殊奇波监控阈值
                  </div>
                </div>
                <div className="flex items-center gap-3 w-48">
                  <input
                    type="range"
                    min={80}
                    max={98}
                    step={1}
                    value={Math.round(settings.starMonitorThreshold * 100)}
                    onChange={(e) =>
                      void updateSettings({
                        starMonitorThreshold: Number(e.target.value) / 100,
                      })
                    }
                    className="flex-1 accent-[var(--accent)] cursor-pointer"
                  />
                  <span className="w-11 text-right text-xs font-medium tabular">
                    {settings.starMonitorThreshold.toFixed(2)}
                  </span>
                </div>
              </div>

              <div className="p-4 space-y-3">
                <HotkeySettings />
              </div>
            </section>
          </div>
        )}

        {tab === "updater" && (
          <div className="w-full space-y-5">
            {/* 游戏资料热更新 */}
            <section className="az-card divide-y divide-[var(--border-subtle)]">
              <div className="p-4 flex flex-wrap items-center justify-between gap-4">
                <div className="flex items-center gap-3">
                  <div className="w-9 h-9 rounded-lg bg-[var(--bg-active)] flex items-center justify-center text-[var(--accent)] shrink-0">
                    <Database className="w-4 h-4" />
                  </div>
                  <div className="text-[15px] font-semibold text-[var(--text-primary)]">
                    游戏数据热更新
                  </div>
                </div>
                <button
                  type="button"
                  disabled={wikiRefreshing !== null}
                  onClick={async () => {
                    try {
                      const res = await refreshAllWikiData();
                      const parts = [`共更新 ${res.entries} 条资料`];
                      if (res.homesteadEntries) parts.push(`家园 ${res.homesteadEntries} 条`);
                      if (res.mountEntries) parts.push(`坐骑 ${res.mountEntries} 条`);
                      if (res.images) parts.push(`缓存图片 ${res.images} 张`);
                      if (res.fallbackImages) parts.push(`BWIKI 补图 ${res.fallbackImages} 张`);
                      notify(parts.join(" · "));
                      if (res.warnings.length) appendLog("system", res.warnings.join("；"), "warn");
                    } catch (err) {
                      notify(`游戏数据更新失败，已保留原有资料：${String(err)}`);
                    }
                  }}
                  className="h-9 px-4 rounded-lg text-xs font-semibold flex items-center gap-1.5 cursor-pointer disabled:opacity-50"
                  style={{
                    backgroundColor: "var(--accent)",
                    color: "var(--accent-fg)",
                  }}
                >
                  <RefreshCw className={`w-3.5 h-3.5 ${wikiRefreshing === "all" ? "animate-spin" : ""}`} />
                  <span>{wikiRefreshing === "all" ? "更新中…" : "更新全部数据"}</span>
                </button>
              </div>

              {wikiRefreshing !== null && wikiProgressText ? (
                <div className="px-4 py-2.5 bg-[var(--bg-active)] text-xs text-[var(--accent)] flex items-center gap-2">
                  <RefreshCw className="w-3.5 h-3.5 animate-spin shrink-0" />
                  <span>{wikiProgressText}</span>
                </div>
              ) : null}

              <div className="p-4 grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-3">
                {(
                  [
                    {
                      scope: "character" as WikiScope,
                      title: "角色图鉴",
                      count:
                        (wikiData.character?.sections.hero?.length ?? 0)
                        + (wikiData.character?.sections.soulessence?.length ?? 0),
                      updatedAt: wikiData.character?.updatedAt,
                    },
                    {
                      scope: "equipment" as WikiScope,
                      title: "装备图鉴",
                      count: wikiData.equipment?.sections.equipment?.length ?? 0,
                      updatedAt: wikiData.equipment?.updatedAt,
                    },
                    {
                      scope: "kibo" as WikiScope,
                      title: "奇波与家园",
                      count: wikiData.kiboCatalog?.items.length ?? wikiData.homestead?.kibos.length ?? 0,
                      updatedAt: wikiData.kiboCatalog?.updatedAt ?? wikiData.kibo?.updatedAt,
                    },
                    {
                      scope: "mount" as WikiScope,
                      title: "坐骑数据",
                      count: wikiData.mounts?.mounts.length ?? 0,
                      updatedAt: wikiData.mounts?.generatedAt ?? wikiData.mount?.updatedAt,
                    },
                    {
                      scope: "map" as WikiScope,
                      title: "地图底图与传送点",
                      count: wikiData.map?.maps?.length ?? 0,
                      updatedAt: wikiData.map?.updatedAt,
                    },
                  ] as const
                ).map((item) => (
                  <div
                    key={item.scope}
                    className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] p-3 flex items-center justify-between gap-3"
                  >
                    <div className="min-w-0">
                      <div className="text-[13.5px] font-semibold text-[var(--text-primary)] truncate">
                        {item.title}
                      </div>
                      <div className="text-[11.5px] text-[var(--text-muted)] mt-0.5 tabular">
                        {item.count > 0 ? `${item.count} 条` : "内置数据"}
                        {item.updatedAt ? ` · ${item.updatedAt.slice(5, 16).replace("T", " ")}` : ""}
                      </div>
                    </div>
                    <button
                      type="button"
                      disabled={wikiRefreshing !== null}
                      onClick={async () => {
                        try {
                          const res = await refreshWikiData(item.scope);
                          const extras: string[] = [];
                          if (res.homesteadEntries) extras.push(`家园 ${res.homesteadEntries} 条`);
                          if (res.mountEntries && item.scope !== "mount") extras.push(`坐骑 ${res.mountEntries} 条`);
                          notify(
                            `${item.title}已更新 ${res.entries} 条`
                              + (extras.length ? `（含 ${extras.join(" · ")}）` : "")
                              + (res.images ? ` · ${res.images} 张图` : ""),
                          );
                          if (res.warnings.length) appendLog("system", res.warnings.join("；"), "warn");
                        } catch (err) {
                          notify(`${item.title}更新失败：${String(err)}`);
                        }
                      }}
                      className="h-8 px-3 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-panel)] hover:border-[var(--accent)] text-xs font-medium text-[var(--text-primary)] inline-flex items-center gap-1.5 shrink-0 cursor-pointer disabled:opacity-50"
                    >
                      <RefreshCw className={`w-3.5 h-3.5 ${wikiRefreshing === item.scope ? "animate-spin" : ""}`} />
                      <span>{wikiRefreshing === item.scope ? "更新中" : "更新"}</span>
                    </button>
                  </div>
                ))}
              </div>
            </section>

            <section className="az-card divide-y divide-[var(--border-subtle)]">
              <div className="p-4 flex items-center justify-between gap-4">
                <div className="flex items-center gap-2.5">
                  <div className="text-[15px] font-semibold text-[var(--text-primary)]">
                    本体与数据包更新
                  </div>
                  <span className="text-xs text-[var(--text-muted)] tabular">
                    v{appVersion || updateResult?.currentVersion || "—"}
                  </span>
                </div>
                <button
                  type="button"
                  onClick={() => void checkUpdates()}
                  disabled={checkingUpdate}
                  className="h-8 px-3.5 rounded-md text-xs font-medium flex items-center gap-1.5 cursor-pointer disabled:opacity-50"
                  style={{
                    backgroundColor: "var(--accent)",
                    color: "var(--accent-fg)",
                  }}
                >
                  <RefreshCw
                    className={`w-3.5 h-3.5 ${checkingUpdate ? "animate-spin" : ""}`}
                  />
                  <span>{checkingUpdate ? "检查中..." : "检查更新"}</span>
                </button>
              </div>

              <div className="p-4 flex items-center justify-between gap-4">
                <div className="text-[15px] font-semibold text-[var(--text-primary)]">
                  启动时自动检查更新
                </div>
                <ToggleSwitch
                  checked={settings.autoCheckUpdate}
                  onChange={(v) => void updateSettings({ autoCheckUpdate: v })}
                />
              </div>

              <div className="p-4 flex flex-wrap items-center justify-between gap-4">
                <div className="text-[15px] font-semibold text-[var(--text-primary)]">
                  更新通道与下载源
                </div>
                <div className="flex items-center gap-2">
                  <select
                    value={settings.updateChannel}
                    onChange={(e) =>
                      void updateSettings({
                        updateChannel: e.target.value as "stable" | "beta",
                      })
                    }
                    className="h-8 px-2.5 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-xs text-[var(--text-primary)]"
                  >
                    <option value="stable">Stable 正式版</option>
                    <option value="beta">Beta 灰度版</option>
                  </select>
                  <select
                    value={settings.updateMirror}
                    onChange={(e) =>
                      void updateSettings({
                        updateMirror: e.target.value as
                          | "auto"
                          | "cnb"
                          | "github"
                          | "custom",
                      })
                    }
                    className="h-8 px-2.5 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-xs text-[var(--text-primary)]"
                  >
                    <option value="auto">自动双源</option>
                    <option value="cnb">CNB 国内直连</option>
                    <option value="github">GitHub</option>
                    <option value="custom">自定义清单</option>
                  </select>
                </div>
              </div>

              {(settings.updateMirror === "custom" ||
                settings.updateMirror === "gitee") && (
                <div className="p-4 space-y-1.5">
                  <label className="text-xs font-medium text-[var(--text-primary)] block">
                    自定义版本清单直链（version.json）
                  </label>
                  <input
                    type="url"
                    placeholder="https://example.com/aptools/version.json"
                    value={settings.giteeMirrorUrl}
                    onChange={(e) =>
                      void updateSettings({ giteeMirrorUrl: e.target.value })
                    }
                    className="w-full h-8 px-2.5 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-xs text-[var(--text-primary)] placeholder:text-[var(--text-muted)]"
                  />
                </div>
              )}

              {updateResult && (
                <div className="p-4 bg-[var(--bg-elevated)] text-xs space-y-2">
                  <div className="flex flex-wrap items-center justify-between gap-2 font-medium text-[var(--text-primary)] tabular">
                    <span>
                      本体：v{updateResult.currentVersion} →{" "}
                      {updateResult.hasUpdate
                        ? `v${updateResult.latestVersion}`
                        : updateResult.source.startsWith("检查失败")
                          ? "检查失败"
                          : "已是最新"}
                    </span>
                    <span className="text-[var(--text-secondary)]">
                      数据包：{updateResult.dataPackVersion}
                    </span>
                  </div>
                  <div className="text-[var(--text-secondary)]">
                    来源：{updateResult.source}
                  </div>
                  <p className="text-[var(--text-muted)] whitespace-pre-wrap">
                    {updateResult.notes}
                  </p>
                  {updateResult.hasUpdate && (
                    <div className="pt-1 space-y-2">
                      <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-[var(--text-secondary)]">
                        <span>完整包：{formatBytes(updateResult.downloadSize)}</span>
                        {updateResult.patchAvailable && (
                          <span className="text-[var(--accent)] font-medium">
                            增量包：{formatBytes(updateResult.patchSize)}（v
                            {updateResult.patchFromVersion} → v
                            {updateResult.latestVersion}）
                          </span>
                        )}
                        {updateResult.publishedAt && (
                          <span>发布：{updateResult.publishedAt.slice(0, 10)}</span>
                        )}
                        {updateResult.sha256 && (
                          <span className="truncate max-w-[280px]">
                            SHA256：{updateResult.sha256.slice(0, 16)}…
                          </span>
                        )}
                      </div>

                      {downloading && downloadProgress && (
                        <div className="space-y-1">
                          <div className="h-1.5 rounded-full bg-[var(--bg-panel)] overflow-hidden">
                            <div
                              className="h-full bg-[var(--accent)] transition-all"
                              style={{
                                width: `${Math.min(100, Math.max(0, downloadProgress.percent))}%`,
                              }}
                            />
                          </div>
                          <div className="text-[11px] text-[var(--text-muted)] tabular">
                            {formatBytes(downloadProgress.downloaded)} /{" "}
                            {formatBytes(downloadProgress.total)} ·{" "}
                            {Math.round(downloadProgress.percent)}%
                          </div>
                        </div>
                      )}

                      <div className="flex flex-wrap items-center gap-2">
                        {!downloaded && updateResult.patchAvailable && (
                          <button
                            type="button"
                            onClick={() => void handleDownloadUpdate(true)}
                            disabled={downloading}
                            className="h-8 px-3 rounded-md text-xs font-medium flex items-center gap-1.5 cursor-pointer disabled:opacity-50"
                            style={{
                              backgroundColor: "var(--accent)",
                              color: "var(--accent-fg)",
                            }}
                          >
                            <Download className="w-3.5 h-3.5" />
                            <span>
                              {downloading && downloadKind === "patch"
                                ? `下载增量包 ${Math.round(downloadProgress?.percent ?? 0)}%`
                                : `增量更新 ${formatBytes(updateResult.patchSize)}`}
                            </span>
                          </button>
                        )}
                        {!downloaded && (
                          <button
                            type="button"
                            onClick={() => void handleDownloadUpdate(false)}
                            disabled={downloading || !updateResult.downloadUrl}
                            className={`h-8 px-3 rounded-md text-xs font-medium flex items-center gap-1.5 cursor-pointer disabled:opacity-50 ${
                              updateResult.patchAvailable
                                ? "border border-[var(--border-subtle)] bg-[var(--bg-panel)] text-[var(--text-primary)]"
                                : ""
                            }`}
                            style={
                              updateResult.patchAvailable
                                ? undefined
                                : {
                                    backgroundColor: "var(--accent)",
                                    color: "var(--accent-fg)",
                                  }
                            }
                          >
                            <Download className="w-3.5 h-3.5" />
                            <span>
                              {downloading && downloadKind === "full"
                                ? `下载完整包 ${Math.round(downloadProgress?.percent ?? 0)}%`
                                : updateResult.patchAvailable
                                  ? `完整包 ${formatBytes(updateResult.downloadSize)}`
                                  : `下载完整包 ${formatBytes(updateResult.downloadSize)}`}
                            </span>
                          </button>
                        )}
                        {downloaded && (
                          <>
                            <button
                              type="button"
                              onClick={() => void handleInstallUpdate()}
                              disabled={installing}
                              className="h-8 px-3 rounded-md text-xs font-medium flex items-center gap-1.5 cursor-pointer disabled:opacity-50"
                              style={{
                                backgroundColor: "var(--accent)",
                                color: "var(--accent-fg)",
                              }}
                            >
                              <RefreshCw
                                className={`w-3.5 h-3.5 ${installing ? "animate-spin" : ""}`}
                              />
                              <span>
                                {installing
                                  ? "正在启动安装..."
                                  : downloaded.isPatch
                                    ? "安装增量补丁并重启"
                                    : "立即安装并重启"}
                              </span>
                            </button>
                            <button
                              type="button"
                              onClick={() => void nativeBridge.openUpdateFolder()}
                              className="h-8 px-3 rounded-md text-xs font-medium flex items-center gap-1.5 cursor-pointer border border-[var(--border-subtle)] bg-[var(--bg-panel)] text-[var(--text-primary)]"
                            >
                              <FolderOpen className="w-3.5 h-3.5" />
                              <span>打开下载目录</span>
                            </button>
                            {downloaded.isPatch && (
                              <button
                                type="button"
                                onClick={() => {
                                  setDownloaded(null);
                                  void handleDownloadUpdate(false);
                                }}
                                disabled={downloading}
                                className="h-8 px-3 rounded-md text-xs font-medium flex items-center gap-1.5 cursor-pointer border border-[var(--border-subtle)] bg-[var(--bg-panel)] text-[var(--text-primary)] disabled:opacity-50"
                              >
                                <Download className="w-3.5 h-3.5" />
                                <span>改下完整包</span>
                              </button>
                            )}
                          </>
                        )}
                        {!updateResult.downloadUrl && !updateResult.patchAvailable && (
                          <span className="text-[var(--text-muted)]">
                            该清单未提供下载直链，请到发布页手动下载
                          </span>
                        )}
                      </div>
                    </div>
                  )}
                </div>
              )}

              <div className="p-4 flex flex-wrap items-center justify-between gap-3">
                <div className="text-[15px] font-semibold text-[var(--text-primary)]">
                  快照备份与诊断包
                </div>
                <div className="flex items-center gap-2">
                  <button
                    type="button"
                    onClick={async () => {
                      try {
                        const path = await nativeBridge.backupDatabaseSnapshot();
                        notify(`数据库快照已保存：${path}`);
                      } catch (err) {
                        notify(String(err));
                      }
                    }}
                    className="h-8 px-3 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-xs text-[var(--text-primary)] hover:border-[var(--accent)] flex items-center gap-1.5 cursor-pointer"
                  >
                    <Archive className="w-3.5 h-3.5" />
                    <span>备份数据库</span>
                  </button>
                  <button
                    type="button"
                    onClick={async () => {
                      try {
                        const res = await nativeBridge.exportDiagnosticBundle();
                        notify(`已导出诊断包：${res.filePath}`);
                        if (res.dirPath) await nativeBridge.openLocalPath(res.dirPath);
                      } catch (err) {
                        notify(String(err));
                      }
                    }}
                    className="h-8 px-3 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-xs text-[var(--text-primary)] hover:border-[var(--accent)] flex items-center gap-1.5 cursor-pointer"
                  >
                    <FileWarning className="w-3.5 h-3.5 text-[var(--star)]" />
                    <span>一键导出诊断包</span>
                  </button>
                </div>
              </div>
            </section>
          </div>
        )}
      </div>
    </div>
  );
}

function ToggleSwitch({
  checked,
  onChange,
}: {
  checked: boolean;
  onChange: (next: boolean) => void;
}) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={checked}
      onClick={() => onChange(!checked)}
      className="w-11 h-6 rounded-full p-0.5 transition-colors cursor-pointer shrink-0 flex items-center"
      style={{
        backgroundColor: checked ? "var(--accent)" : "var(--border-strong)",
        justifyContent: checked ? "flex-end" : "flex-start",
      }}
    >
      <span className="w-5 h-5 rounded-full bg-white block shadow-sm" />
    </button>
  );
}

function HotkeySettings() {
  const settings = useAppStore(s => s.settings);
  const update = useAppStore(s => s.updateSettings);
  const [draft, setDraft] = useState([settings.hotkeyOverlay, settings.hotkeyFollow, settings.hotkeyEmergencyStop]);
  const [busy, setBusy] = useState(false);
  const error = shortcutError(draft);
  const changed = draft.join("|") !== [settings.hotkeyOverlay, settings.hotkeyFollow, settings.hotkeyEmergencyStop].join("|");
  const field = "min-w-0 flex-1 h-9 px-2 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-xs text-[var(--text-primary)]";
  return (
    <>
      <div className="flex items-center justify-between">
        <strong className="text-[15px]">自定义快捷键</strong>
        <button type="button" disabled={busy} className="text-xs text-[var(--accent)] cursor-pointer" onClick={() => setDraft(["F10", "F9", "F12"])}>恢复默认</button>
      </div>
      <div className="grid grid-cols-1 lg:grid-cols-3 gap-3">
        {["外置地图小窗", "地图跟随角色", "全任务暂停（全局）"].map((label, i) => {
          const parts = draft[i].split("+");
          const main = parts.pop() || "";
          const mod = parts.join("+");
          const edit = (m: string, key: string) => setDraft(draft.map((old, j) =>
            j !== i ? old : [m, key].filter(Boolean).join("+")));
          return <div key={label} className="space-y-1.5">
            <div className="text-xs text-[var(--text-secondary)]">{label}</div>
            <div className="flex gap-1">
              <select disabled={busy} aria-label={label + "组合键"} value={mod} className={field}
                onChange={e => edit(e.target.value, !e.target.value && !functionKeys.includes(main) ? "F12" : main)}>
                {modifiers.map(m => <option key={m} value={m}>{m || "无修饰键"}</option>)}
              </select>
              <select disabled={busy} aria-label={label + "主键"} value={main} className={field}
                onChange={e => edit(mod, e.target.value)}>
                {[...functionKeys, ...(mod ? extraKeys : [])].map(k => <option key={k}>{k}</option>)}
              </select>
            </div>
            <div className="text-xs font-medium text-[var(--accent)]">{draft[i]}</div>
          </div>;
        })}
      </div>
      <div className="flex items-center justify-between gap-3">
        <span role="status" className={error ? "text-xs text-[var(--danger)]" : "text-xs text-[var(--text-muted)]"}>{error || (changed ? "保存后立即生效" : "当前快捷键已生效")}</span>
        <button type="button" disabled={busy || !!error || !changed}
          className="px-4 h-9 text-xs font-semibold rounded-lg bg-[var(--accent)] text-[var(--accent-fg)] cursor-pointer disabled:opacity-50"
          onClick={async () => {
            setBusy(true);
            try { await update({ hotkeyOverlay: draft[0], hotkeyFollow: draft[1], hotkeyEmergencyStop: draft[2] }); }
            finally { setBusy(false); }
          }}>保存快捷键</button>
      </div>
    </>
  );
}
