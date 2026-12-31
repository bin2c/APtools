import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { listen } from "@tauri-apps/api/event";
import {
  BookOpen,
  Check,
  CheckCircle2,
  Download,
  Heart,
  MapPin,
  Pin,
  Play,
  Plus,
  RefreshCw,
  Search,
  Square,
  Upload,
} from "lucide-react";
import { kiboBridge } from "@/services/kiboBridge";
import { useAppStore } from "@/stores/useAppStore";
import { WikiDataUpdateButton } from "@/components/WikiDataUpdateButton";
import { loadKiboCatalog, useWikiData, wikiImageUrl } from "@/services/wikiData";
import {
  ALL_ELEMENTS,
  DEFAULT_SKILL_CAST_TARGET,
  ELEMENT_COLORS,
  type KiboCatalogItem,
  type KiboCodexScanStatus,
  type KiboProgressEntry,
} from "@/types/kibo";
import { REGION_LABELS, type RegionId } from "@/types/map";
import {
  computeKiboStats,
  getStarBondTarget,
  isExclusiveKibo,
  mergeCatalogWithProgress,
  parseCodexOrder,
  parseKiboProgressImport,
} from "@/utils/kiboStats";

type ProgressFilter =
  | "bond_pending"
  | "bond_done"
  | "exclusive"
  | "pinned"
  | "all";
type RegionFilter = "all" | RegionId | "special";

export function KiboCodexView() {
  const pauseKey = useAppStore(s => s.settings.hotkeyEmergencyStop);
  const notify = useAppStore((s) => s.notify);
  const appendLog = useAppStore((s) => s.appendLog);
  const focusKiboOnMap = useAppStore((s) => s.focusKiboOnMap);
  const toggleKiboOnMap = useAppStore((s) => s.toggleKiboOnMap);
  const mapHighlightKibos = useAppStore((s) => s.mapHighlightKibos);
  const clearMapHighlightKibo = useAppStore((s) => s.clearMapHighlightKibo);
  const setActiveModule = useAppStore((s) => s.setActiveModule);
  const boundWindow = useAppStore((s) => s.boundWindow);
  const activeUid = useAppStore((s) => s.settings.activeUid) || "default";

  const onlineCatalog = useWikiData().kiboCatalog;
  const [catalog, setCatalog] = useState<KiboCatalogItem[]>([]);
  const [catalogMeta, setCatalogMeta] = useState<{ updatedAt: string }>({ updatedAt: "" });
  const [progressList, setProgressList] = useState<KiboProgressEntry[]>([]);
  const [loading, setLoading] = useState(true);
  const [scanStarting, setScanStarting] = useState(false);

  const [scanMode, setScanMode] = useState<"enter_and_scan" | "current_view" | "update_scan">(
    "enter_and_scan",
  );
  const scanModeTouchedRef = useRef(false);
  const [scanStatus, setScanStatus] = useState<KiboCodexScanStatus>({
    running: false,
    state: "idle",
    scanned: 0,
    message: "待命",
  });

  const [progressFilter, setProgressFilter] = useState<ProgressFilter>("all");
  const mapSelectedIds = useMemo(
    () => new Set(mapHighlightKibos.map((k) => k.kiboId)),
    [mapHighlightKibos],
  );
  const [elementFilter, setElementFilter] = useState<string>("all");
  const [regionFilter, setRegionFilter] = useState<RegionFilter>("all");
  const [searchText, setSearchText] = useState("");
  /** 从其他模块跳进来时要定位的奇波（绕过滤，确保一定能看到） */
  const [focusName, setFocusName] = useState<string | null>(null);
  const kiboCodexFocus = useAppStore((s) => s.kiboCodexFocus);
  const clearKiboCodexFocus = useAppStore((s) => s.clearKiboCodexFocus);

  useEffect(() => {
    if (!kiboCodexFocus) return;
    setFocusName(kiboCodexFocus.name);
    setSearchText(kiboCodexFocus.name);
    clearKiboCodexFocus();
  }, [kiboCodexFocus, clearKiboCodexFocus]);

  const fileInputRef = useRef<HTMLInputElement>(null);
  const lastRefreshMsRef = useRef<number>(0);

  const loadCatalog = useCallback(async () => {
    try {
      const cat = await loadKiboCatalog();
      setCatalog(Array.isArray(cat.items) ? cat.items : []);
      setCatalogMeta({ updatedAt: cat.updatedAt || "" });
    } catch (error) {
      appendLog("kibo", `加载奇波图鉴目录失败：${String(error)}`, "error");
      notify(`加载奇波图鉴目录失败：${String(error)}`);
    }
  }, [appendLog, notify]);

  useEffect(() => {
    if (!onlineCatalog) return;
    setCatalog(onlineCatalog.items);
    setCatalogMeta({ updatedAt: onlineCatalog.updatedAt });
  }, [onlineCatalog]);

  const refreshProgress = useCallback(async () => {
    try {
      const prog = await kiboBridge.listProgress();
      setProgressList(prog);
    } catch (error) {
      appendLog("kibo", `刷新奇波图鉴进度失败：${String(error)}`, "warn");
    }
  }, [appendLog]);

  useEffect(() => {
    let active = true;
    let unlisten: (() => void) | null = null;
    void listen("kibo-progress-updated", () => {
      if (active) void refreshProgress();
    })
      .then((fn) => {
        if (!active) fn();
        else unlisten = fn;
      })
      .catch(() => {});
    return () => {
      active = false;
      if (unlisten) unlisten();
    };
  }, [refreshProgress]);

  const handleManualRefresh = useCallback(async () => {
    if (catalog.length === 0) {
      await loadCatalog();
    }
    await refreshProgress();
  }, [catalog.length, loadCatalog, refreshProgress]);

  useEffect(() => {
    let active = true;
    setLoading(true);
    Promise.allSettled([
      loadCatalog(),
      refreshProgress(),
      kiboBridge
        .getCodexScanStatus()
        .then((st) => {
          if (active) setScanStatus(st);
        })
        .catch(() => {}),
    ]).finally(() => {
      if (active) setLoading(false);
    });

    let unlistenFn: (() => void) | null = null;
    void kiboBridge
      .subscribeCodexScanProgress((st) => {
        if (!active) return;
        setScanStatus(st);
        const now = Date.now();
        // Throttle full-table progress reload during active scanning to avoid SQLite & UI contention
        if (!st.running || now - lastRefreshMsRef.current >= 900) {
          lastRefreshMsRef.current = now;
          void refreshProgress();
        }
        if (!st.running && st.state === "done") {
          notify(st.message || `图志扫描完成，共读取 ${st.scanned} 条奇波`);
        } else if (!st.running && st.state === "error") {
          notify(st.message || "图志扫描异常中断");
        }
      })
      .then((fn) => {
        if (!active) {
          fn();
        } else {
          unlistenFn = fn;
        }
      });

    return () => {
      active = false;
      if (unlistenFn) unlistenFn();
    };
  }, [loadCatalog, notify, refreshProgress]);

  const prevUidRef = useRef(activeUid);
  useEffect(() => {
    if (prevUidRef.current !== activeUid) {
      prevUidRef.current = activeUid;
      void refreshProgress();
    }
  }, [activeUid, refreshProgress]);

  const mergedCatalog = useMemo(
    () => mergeCatalogWithProgress(catalog, progressList),
    [catalog, progressList],
  );

  const progressMap = useMemo(
    () => new Map(progressList.map((entry) => [entry.kiboId, entry])),
    [progressList],
  );

  const graduatedCount = useMemo(
    () =>
      progressList.filter((e) => {
        if (!e.unlocked) return false;
        const bondDone = (e.starBondCount ?? 0) >= Math.max(5, e.starBondTarget || 5);
        const skillDone = (e.skillCasts ?? 0) >= Math.max(50, e.targetCasts || 50);
        const levelDone = !e.levelTarget || (e.levelCurrent ?? 0) >= e.levelTarget;
        const potDone =
          !e.potentialTarget
          || ((e.potentialCount ?? 0) >= e.potentialTarget && (e.potentialRank || "").toUpperCase().startsWith("S"));
        return bondDone && skillDone && levelDone && potDone;
      }).length,
    [progressList],
  );

  useEffect(() => {
    if (!scanModeTouchedRef.current && graduatedCount > 0) {
      setScanMode("update_scan");
    }
  }, [graduatedCount]);

  const stats = useMemo(
    () => computeKiboStats(mergedCatalog, progressMap, DEFAULT_SKILL_CAST_TARGET),
    [mergedCatalog, progressMap],
  );

  const filteredItems = useMemo(() => {
    if (focusName) {
      return mergedCatalog.filter((item) => item.name === focusName);
    }
    const kw = searchText.trim().toLowerCase();
    const list = mergedCatalog.filter((item) => {
      const p = progressMap.get(item.id);
      const bondTarget = getStarBondTarget(item, p?.starBondTarget);
      const bondCount = Math.min(bondTarget, p?.starBondCount ?? 0);
      const bondDone = bondCount >= bondTarget;

      const isExclusive = isExclusiveKibo(item);

      if (progressFilter === "bond_pending" && bondDone) return false;
      if (progressFilter === "bond_done" && !bondDone) return false;
      if (progressFilter === "exclusive" && !isExclusive) return false;
      if (progressFilter === "pinned" && !p?.pinned) return false;

      if (elementFilter !== "all" && !item.elements.includes(elementFilter)) return false;

      if (regionFilter === "special") {
        if (item.regions.length > 0) return false;
      } else if (regionFilter !== "all" && !item.regions.includes(regionFilter)) {
        return false;
      }

      if (kw) {
        const codexMatch = (p?.codexNo || item.codexNo || "").toLowerCase().includes(kw);
        const nameMatch = item.name.toLowerCase().includes(kw);
        const partnerMatch = (item.partnerRole ?? "").toLowerCase().includes(kw);
        const idMatch = item.id.toLowerCase().includes(kw);
        if (!codexMatch && !nameMatch && !partnerMatch && !idMatch) return false;
      }
      return true;
    });

    // 排序：严格按图鉴编号 NO.x 从小到大排列（重点刷取置顶优先）
    return list.sort((a, b) => {
      const pa = progressMap.get(a.id);
      const pb = progressMap.get(b.id);
      const pinDiff = Number(Boolean(pb?.pinned)) - Number(Boolean(pa?.pinned));
      if (pinDiff !== 0) return pinDiff;

      const [numA, sufA] = parseCodexOrder(pa?.codexNo || a.codexNo);
      const [numB, sufB] = parseCodexOrder(pb?.codexNo || b.codexNo);
      if (numA !== numB) return numA - numB;
      if (sufA !== sufB) return sufA.localeCompare(sufB);
      return a.id.localeCompare(b.id);
    });
  }, [mergedCatalog, progressMap, progressFilter, elementFilter, regionFilter, searchText, focusName]);

  const updateItem = async (
    item: KiboCatalogItem,
    patch: Partial<KiboProgressEntry>,
  ) => {
    const existing = progressMap.get(item.id);
    const nextEntry: KiboProgressEntry = {
      kiboId: item.id,
      skillCasts: existing?.skillCasts ?? 0,
      targetCasts: existing?.targetCasts ?? DEFAULT_SKILL_CAST_TARGET,
      shinyOwned: existing?.shinyOwned ?? false,
      pinned: existing?.pinned ?? false,
      codexNo: existing?.codexNo ?? "",
      name: existing?.name || item.name,
      rankLabel: existing?.rankLabel ?? "",
      unlocked: existing?.unlocked ?? true,
      skillMissionTarget: existing?.skillMissionTarget ?? DEFAULT_SKILL_CAST_TARGET,
      starBondCount: existing?.starBondCount ?? 0,
      starBondTarget: getStarBondTarget(item, existing?.starBondTarget),
      levelCurrent: existing?.levelCurrent ?? 0,
      levelTarget: existing?.levelTarget ?? 0,
      potentialCount: existing?.potentialCount ?? 0,
      potentialTarget: existing?.potentialTarget ?? 0,
      potentialRank: existing?.potentialRank ?? "",
      updatedAt: new Date().toISOString(),
      ...patch,
    };
    const updated = await kiboBridge.upsertProgress(nextEntry);
    setProgressList(updated);
  };

  const handleStartScan = async (overrideMode?: "resume" | "enter_and_scan" | "current_view" | "update_scan") => {
    if (scanStarting) return;
    if (scanStatus.running) {
      setScanStarting(true);
      try {
        const stopped = await kiboBridge.stopCodexScan();
        setScanStatus(stopped);
        notify("已停止扫描图志");
      } finally {
        setScanStarting(false);
      }
      return;
    }
    const modeToRun = overrideMode ?? scanMode;
    setScanStarting(true);
    try {
      const targetHwnd = boundWindow.bound && boundWindow.isAlive ? boundWindow.hwnd : null;
      const res = await kiboBridge.startCodexScan(modeToRun, targetHwnd);
      setScanStatus(res);
      appendLog("kibo", `启动奇波图鉴助手自动扫描（模式：${modeToRun}）`, "info");
    } catch (error) {
      appendLog("kibo", `启动图志扫描失败：${String(error)}`, "error");
      notify(`启动扫描失败：${String(error)}`);
    } finally {
      setScanStarting(false);
    }
  };

  const handleExport = async () => {
    const payload = {
      version: 3,
      app: "APtools",
      exportedAt: new Date().toISOString(),
      entries: progressList,
    };
    const saved = await kiboBridge.exportBackup(JSON.stringify(payload, null, 2));
    notify(`已导出 ${progressList.length} 条图鉴进度：${saved}`);
  };

  const handleImportFile = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file) return;
    try {
      const text = await file.text();
      const entries = parseKiboProgressImport(text, DEFAULT_SKILL_CAST_TARGET);
      const updated = await kiboBridge.batchUpsertProgress(entries);
      setProgressList(updated);
      notify(`成功导入 ${entries.length} 条奇波图鉴进度`);
    } catch (err) {
      notify(`导入失败：${String(err)}`);
    }
  };

  const buildMapTarget = (item: KiboCatalogItem) => {
    const preferredRegion =
      regionFilter !== "all" && regionFilter !== "special" && item.regions.includes(regionFilter)
        ? regionFilter
        : item.regions[0];
    return {
      kiboId: item.id,
      name: item.name,
      elements: item.elements,
      primaryRegion: preferredRegion,
      spawns: item.spawns,
    };
  };

  const handleLocateOnMap = (item: KiboCatalogItem) => {
    if (item.spawns.length === 0) {
      notify(`「${item.name}」为进化/图志专属奇波，暂无大世界野生刷新点`);
      return;
    }
    focusKiboOnMap(buildMapTarget(item));
  };

  const handleToggleOnMap = (item: KiboCatalogItem) => {
    if (item.spawns.length === 0) {
      notify(`「${item.name}」为进化/图志专属奇波，暂无大世界野生刷新点`);
      return;
    }
    toggleKiboOnMap(buildMapTarget(item));
  };

  return (
    <div className="h-full w-full flex flex-col overflow-hidden bg-[var(--bg-canvas)] px-6 py-5 gap-4">
      {/* Header Row with Auto-Scan Trigger */}
      <div className="shrink-0 flex flex-wrap items-center justify-between gap-4 border-b border-[var(--border-subtle)] pb-4">
        <div className="flex items-center gap-3">
          <div className="w-10 h-10 rounded-xl bg-[var(--bg-active)] border border-[var(--border-subtle)] flex items-center justify-center text-[var(--accent)]">
            <BookOpen size={20} />
          </div>
          <div className="flex items-center gap-2.5">
            <h1 className="text-[20px] font-bold text-[var(--text-primary)] tracking-tight">
              奇波图鉴
            </h1>
            {catalogMeta.updatedAt && (
              <span className="text-[12.5px] px-2.5 py-0.5 rounded-full bg-[var(--bg-elevated)] text-[var(--text-muted)] tabular">
                {mergedCatalog.length} 种
              </span>
            )}
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <WikiDataUpdateButton scope="kibo" />
          <select
            value={scanMode}
            disabled={scanStatus.running}
            onChange={(e) => {
              scanModeTouchedRef.current = true;
              setScanMode(e.target.value as "enter_and_scan" | "current_view" | "update_scan");
            }}
            className="h-9 px-3 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-panel)] text-[13px] text-[var(--text-primary)] cursor-pointer disabled:opacity-60"
          >
            <option value="enter_and_scan">从大世界自动打开图志并全扫</option>
            <option value="update_scan">
              {graduatedCount > 0
                ? `增量更新（自动跳过 ${graduatedCount} 只已毕业）`
                : "增量更新（跳过所有任务已全满奇波）"}
            </option>
            <option value="current_view">我已打开「星临图志」，直接开始扫</option>
          </select>

          {!scanStatus.running && (
            <button
              type="button"
              disabled={scanStarting}
              onClick={() => void handleStartScan("resume")}
              title="继续当前账号上次中断的扫描，优先补扫未确认的卡位"
              className="h-9 px-3 rounded-lg border border-[var(--border-subtle)] text-[13px] font-semibold text-[var(--accent)] hover:bg-[var(--bg-active)] disabled:opacity-60"
            >
              断点继续
            </button>
          )}

          {!scanStatus.running && (
            <button
              type="button"
              disabled={scanStarting}
              onClick={() => void handleStartScan("update_scan")}
              title="增量更新：自动跳过星结、技能、等级与6S潜能已全部完成的奇波，不再重复点击"
              className="h-9 px-3.5 rounded-lg border border-[var(--accent)] bg-[var(--bg-active)] hover:brightness-95 text-[13px] font-semibold text-[var(--accent)] inline-flex items-center gap-1.5 cursor-pointer disabled:opacity-60 transition-colors"
            >
              <RefreshCw size={14} className={scanStarting ? "animate-spin" : ""} />
              <span>{scanStarting ? "启动中..." : "增量更新"}</span>
            </button>
          )}

          <button
            type="button"
            disabled={scanStarting}
            onClick={() => void handleStartScan()}
            className={`h-9 px-4 rounded-lg text-[13.5px] font-semibold inline-flex items-center gap-2 cursor-pointer disabled:opacity-60 transition-colors ${
              scanStatus.running
                ? "bg-[var(--danger)] text-white"
                : "bg-[var(--accent)] hover:bg-[var(--accent-strong)] text-[var(--accent-fg)]"
            }`}
          >
            {scanStatus.running ? (
              <>
                <Square size={14} />
                <span>暂停扫描 ({pauseKey} · 已读 {scanStatus.scanned})</span>
              </>
            ) : (
              <>
                <Play size={14} />
                <span>自动扫描图志进度</span>
                <span className="px-1.5 py-0.5 rounded bg-black/15 text-[11px] font-semibold">
                  {pauseKey} 暂停
                </span>
              </>
            )}
          </button>

          <button
            type="button"
            onClick={() => void handleManualRefresh()}
            title="刷新列表与目录"
            className="h-9 px-3 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-panel)] hover:bg-[var(--bg-elevated)] text-[13px] text-[var(--text-secondary)] inline-flex items-center gap-1.5 cursor-pointer"
          >
            <RefreshCw size={14} />
            <span>刷新</span>
          </button>

          <button
            type="button"
            onClick={() => void handleExport()}
            className="h-9 px-3 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-panel)] hover:bg-[var(--bg-elevated)] text-[13px] text-[var(--text-primary)] inline-flex items-center gap-1.5 cursor-pointer"
          >
            <Download size={14} />
            <span>导出</span>
          </button>

          <button
            type="button"
            onClick={() => fileInputRef.current?.click()}
            className="h-9 px-3 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-panel)] hover:bg-[var(--bg-elevated)] text-[13px] text-[var(--text-primary)] inline-flex items-center gap-1.5 cursor-pointer"
          >
            <Upload size={14} />
            <span>导入</span>
          </button>
          <input
            ref={fileInputRef}
            type="file"
            accept=".json,application/json"
            onChange={(e) => void handleImportFile(e)}
            className="hidden"
          />
        </div>
      </div>

      {/* Live Scanner Banner */}
      {(scanStatus.running || (scanStatus.state !== "idle" && scanStatus.message !== "待命")) && (
        <div
          className="shrink-0 rounded-xl border px-4 py-2.5 flex items-center justify-between gap-4 text-[13.5px]"
          style={{
            backgroundColor:
              scanStatus.state === "error"
                ? "var(--danger-soft)"
                : scanStatus.running
                  ? "var(--bg-active)"
                  : "var(--success-soft)",
            borderColor:
              scanStatus.state === "error"
                ? "var(--danger)"
                : scanStatus.running
                  ? "var(--accent)"
                  : "var(--success)",
            color:
              scanStatus.state === "error"
                ? "var(--danger)"
                : scanStatus.running
                  ? "var(--accent)"
                  : "var(--success)",
          }}
        >
          <div className="flex items-center gap-2 font-medium truncate">
            {scanStatus.running ? (
              <RefreshCw size={15} className="animate-spin shrink-0" />
            ) : (
              <CheckCircle2 size={15} className="shrink-0" />
            )}
            <span className="truncate">{scanStatus.message}</span>
          </div>
          <div className="flex items-center gap-3 shrink-0">
            <span className="font-bold tabular">
              已采集 {scanStatus.scanned} 条
            </span>
            {scanStatus.state === "error" && (
              <button
                type="button"
                onClick={() => setActiveModule("logs")}
                className="h-7 px-2.5 rounded-md border border-[var(--danger)]/40 bg-[var(--bg-panel)] text-[12px] font-semibold hover:bg-[var(--danger-soft)] cursor-pointer"
              >
                查看日志
              </button>
            )}
          </div>
        </div>
      )}

      {/* Top 4 Overview Cards (Clickable Quick Filters) */}
      <div className="shrink-0 grid grid-cols-2 lg:grid-cols-4 gap-3">
        <button
          type="button"
          onClick={() => setProgressFilter("bond_pending")}
          className={`text-left rounded-xl border p-4 transition-colors cursor-pointer ${
            progressFilter === "bond_pending"
              ? "border-[var(--warning)] bg-[var(--warning-soft)]/50"
              : "border-[var(--border-subtle)] bg-[var(--bg-panel)] hover:bg-[var(--bg-elevated)]/60"
          }`}
        >
          <div className="flex items-center justify-between text-[12.5px] text-[var(--text-secondary)]">
            <span>星结未满 5 次</span>
            <Heart size={15} className="text-[var(--warning)]" />
          </div>
          <div className="mt-1 flex items-baseline gap-2 tabular">
            <span className="text-[26px] font-bold text-[var(--warning)] leading-none">
              {stats.starBondPendingCount}
            </span>
            <span className="text-[12.5px] text-[var(--text-muted)]">
              只待星结 · 已满 {stats.starBondCompletedCount}
            </span>
          </div>
        </button>

        <button
          type="button"
          onClick={() => setProgressFilter("bond_done")}
          className={`text-left rounded-xl border p-4 transition-colors cursor-pointer ${
            progressFilter === "bond_done"
              ? "border-[var(--accent)] bg-[var(--bg-active)]"
              : "border-[var(--border-subtle)] bg-[var(--bg-panel)] hover:bg-[var(--bg-elevated)]/60"
          }`}
        >
          <div className="flex items-center justify-between text-[12.5px] text-[var(--text-secondary)]">
            <span>星结已完成</span>
            <CheckCircle2 size={15} className="text-[var(--success)]" />
          </div>
          <div className="mt-1 flex items-baseline gap-2 tabular">
            <span className="text-[26px] font-bold text-[var(--success)] leading-none">
              {stats.totalSpecies - stats.starBondPendingCount}
            </span>
            <span className="text-[12.5px] text-[var(--text-muted)]">
              / {stats.totalSpecies} 种
            </span>
          </div>
        </button>

        <button
          type="button"
          onClick={() => setProgressFilter("all")}
          className={`text-left rounded-xl border p-4 transition-colors cursor-pointer ${
            progressFilter === "all"
              ? "border-[var(--success)] bg-[var(--success-soft)]/60"
              : "border-[var(--border-subtle)] bg-[var(--bg-panel)] hover:bg-[var(--bg-elevated)]/60"
          }`}
        >
          <div className="flex items-center justify-between text-[12.5px] text-[var(--text-secondary)]">
            <span>全部图鉴</span>
            <BookOpen size={15} className="text-[var(--accent)]" />
          </div>
          <div className="mt-1 flex items-baseline gap-2 tabular">
            <span className="text-[26px] font-bold text-[var(--text-primary)] leading-none">
              {stats.totalSpecies}
            </span>
            <span className="text-[12.5px] text-[var(--text-muted)]">
              种收录奇波
            </span>
          </div>
        </button>

        <button
          type="button"
          onClick={() => setProgressFilter("bond_pending")}
          className={`text-left rounded-xl border p-4 transition-colors cursor-pointer ${
            progressFilter === "bond_pending"
              ? "border-[var(--star)] bg-[var(--star-soft)]/50"
              : "border-[var(--border-subtle)] bg-[var(--bg-panel)] hover:bg-[var(--bg-elevated)]/60"
          }`}
        >
          <div className="flex items-center justify-between text-[12.5px] text-[var(--text-secondary)]">
            <span>全图鉴技能累计进度</span>
            <BookOpen size={15} className="text-[var(--star)]" />
          </div>
          <div className="mt-1 flex items-baseline gap-2 tabular">
            <span className="text-[26px] font-bold text-[var(--text-primary)] leading-none">
              {stats.completionPct}%
            </span>
            <span className="text-[12.5px] text-[var(--text-muted)]">
              {stats.totalCastsCompleted} / {stats.totalCastsTarget} 次
            </span>
          </div>
        </button>
      </div>

      {/* Filter Bar */}
      <div className="shrink-0 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-panel)] px-4 py-3 flex flex-wrap items-center gap-2.5">
        <div className="flex flex-wrap items-center gap-1.5">
          {(
            [
              ["all", "全部图鉴"],
              ["bond_pending", "星结未完成"],
              ["bond_done", "星结已完成"],
              ["exclusive", "专属奇波"],
              ["pinned", "重点刷取"],
            ] as const
          ).map(([id, label]) => (
            <button
              key={id}
              type="button"
              onClick={() => setProgressFilter(id)}
              className={`h-8 px-3 rounded-lg text-[13px] font-medium cursor-pointer border transition-colors ${
                progressFilter === id
                  ? "bg-[var(--accent)] text-[var(--accent-fg)] border-[var(--accent)] font-semibold"
                  : "bg-[var(--bg-elevated)] text-[var(--text-secondary)] border-[var(--border-subtle)] hover:text-[var(--text-primary)]"
              }`}
            >
              {label}
            </button>
          ))}
        </div>

        <div className="h-5 w-px bg-[var(--border-subtle)] hidden md:block" />

        <select
          value={elementFilter}
          onChange={(e) => setElementFilter(e.target.value)}
          className="h-8 px-2.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[13px] text-[var(--text-primary)]"
        >
          <option value="all">全部属性</option>
          {ALL_ELEMENTS.map((el) => (
            <option key={el} value={el}>
              {el}属性
            </option>
          ))}
        </select>

        <select
          value={regionFilter}
          onChange={(e) => setRegionFilter(e.target.value as RegionFilter)}
          className="h-8 px-2.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[13px] text-[var(--text-primary)]"
        >
          <option value="all">全部地区</option>
          {(Object.keys(REGION_LABELS) as RegionId[]).map((r) => (
            <option key={r} value={r}>
              {REGION_LABELS[r]}
            </option>
          ))}
          <option value="special">图志/进化专属</option>
        </select>

        <div className="relative flex-1 min-w-[180px]">
          <Search className="w-4 h-4 text-[var(--text-muted)] absolute left-3 top-1/2 -translate-y-1/2" />
          <input
            type="text"
            placeholder="搜索奇波名称或编号（如 菜鸡 / NO.13）..."
            value={searchText}
            onChange={(e) => setSearchText(e.target.value)}
            className="w-full h-8 pl-9 pr-3 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[13px] text-[var(--text-primary)]"
          />
        </div>

        <span className="text-[12.5px] text-[var(--text-muted)] tabular">
          当前显示 {filteredItems.length} 项
        </span>
        {mapHighlightKibos.length > 0 && (
          <div className="flex items-center gap-1.5">
            <button
              type="button"
              onClick={() => setActiveModule("map")}
              className="h-8 px-2.5 rounded-lg bg-[var(--accent)] text-[var(--accent-fg)] text-[12px] font-semibold flex items-center gap-1 cursor-pointer hover:opacity-90"
            >
              <MapPin size={13} />
              <span>去地图查看 ({mapHighlightKibos.length})</span>
            </button>
            <button
              type="button"
              onClick={() => {
                clearMapHighlightKibo();
                notify("已清空地图上的奇波标记");
              }}
              className="h-8 px-2 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[12px] text-[var(--text-muted)] hover:text-[var(--text-primary)] cursor-pointer"
            >
              清空
            </button>
          </div>
        )}
      </div>

      {/* Main List */}
      <div className="flex-1 min-h-0 rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-panel)] overflow-y-auto divide-y divide-[var(--border-subtle)]">
        {loading ? (
          <div className="h-48 flex items-center justify-center text-[14px] text-[var(--text-muted)]">
            正在加载奇波图鉴数据...
          </div>
        ) : filteredItems.length === 0 ? (
          <div className="h-52 flex flex-col items-center justify-center gap-2 text-[14px] text-[var(--text-muted)]">
            <span>没有匹配当前筛选条件的奇波</span>
            <span className="text-[12.5px]">
              可点击右上角「自动扫描图志进度」同步游戏内最新数据，或切换上方筛选标签查看全部
            </span>
          </div>
        ) : (
          filteredItems.map((item) => {
            const p = progressMap.get(item.id);
            const casts = p?.skillCasts ?? 0;
            const target = p?.targetCasts ?? DEFAULT_SKILL_CAST_TARGET;
            const missionTarget = p?.skillMissionTarget ?? target;
            const bondTarget = getStarBondTarget(item, p?.starBondTarget);
            const bondCount = Math.min(bondTarget, p?.starBondCount ?? 0);
            const skillDone = casts >= target;
            const bondDone = bondCount >= bondTarget;
            const skillPct = Math.min(100, Math.round((casts / Math.max(1, target)) * 100));
            const bondRemain = Math.max(0, bondTarget - bondCount);
            const skillRemain = Math.max(0, target - casts);

            const levelCur = p?.levelCurrent ?? 0;
            const levelTgt = p?.levelTarget ?? 0;
            const levelDone = levelTgt > 0 && levelCur >= levelTgt;
            const levelPct =
              levelTgt > 0 ? Math.min(100, Math.round((levelCur / levelTgt) * 100)) : 0;

            const potCur = p?.potentialCount ?? 0;
            const potTgt = p?.potentialTarget ?? 0;
            const potRank = p?.potentialRank ?? "";
            const potDone = potTgt > 0 && potCur >= potTgt;
            const potPct =
              potTgt > 0 ? Math.min(100, Math.round((potCur / potTgt) * 100)) : 0;

            return (
              <div
                key={item.id}
                className="px-4 py-3.5 flex flex-col lg:flex-row lg:items-center gap-3.5 hover:bg-[var(--bg-hover)] transition-colors"
              >
                {/* Left: Identity + Codex No + Rank + Map Locate (compact so metrics shift left) */}
                <div className="min-w-0 flex items-center gap-2.5 lg:w-[300px] xl:w-[322px] shrink-0">
                  <button
                    type="button"
                    onClick={() => void updateItem(item, { pinned: !p?.pinned })}
                    title={p?.pinned ? "取消重点刷取置顶" : "置顶为重点刷取"}
                    className={`w-7.5 h-7.5 rounded-lg border flex items-center justify-center shrink-0 cursor-pointer transition-colors ${
                      p?.pinned
                        ? "border-[var(--star)] bg-[var(--star-soft)] text-[var(--star)]"
                        : "border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[var(--text-muted)] hover:text-[var(--text-primary)]"
                    }`}
                  >
                    <Pin size={13} />
                  </button>

                  <div className="flex-1 min-w-0 space-y-1">
                    <div className="flex flex-wrap items-center gap-1">
                      {(p?.codexNo || item.codexNo) && (
                        <span className="px-1.5 py-0.5 rounded bg-[var(--bg-elevated)] border border-[var(--border-subtle)] text-[11px] font-bold tabular text-[var(--text-secondary)]">
                          {p?.codexNo || item.codexNo}
                        </span>
                      )}
                      <span className="text-[14.5px] font-bold text-[var(--text-primary)] truncate">
                        {item.name}
                      </span>
                      {item.partnerRole && (
                        <span className="px-1.5 py-0.5 rounded bg-[var(--star-soft)] text-[var(--star)] text-[10.5px] font-semibold">
                          {item.partnerRole}专属
                        </span>
                      )}
                      {p?.rankLabel && (
                        <span className="px-1.5 py-0.5 rounded bg-[var(--bg-active)] text-[var(--accent)] text-[10.5px] font-semibold">
                          {p.rankLabel}
                        </span>
                      )}
                      {item.isBoss && (
                        <span className="px-1.5 py-0.5 rounded bg-[var(--star-soft)] text-[var(--star)] text-[10.5px] font-semibold">
                          首领
                        </span>
                      )}
                      {item.elements.map((el) => {
                        const style = ELEMENT_COLORS[el] ?? {
                          bg: "var(--bg-elevated)",
                          fg: "var(--text-secondary)",
                        };
                        return (
                          <span
                            key={el}
                            className="px-1.5 py-0.5 rounded text-[10.5px] font-semibold"
                            style={{ backgroundColor: style.bg, color: style.fg }}
                          >
                            {el}
                          </span>
                        );
                      })}
                    </div>

                    <div className="flex flex-wrap items-center gap-2 text-[11.5px] text-[var(--text-muted)]">
                      {item.regions.length > 0 ? (
                        <span className="truncate">
                          {item.regions.map((r) => REGION_LABELS[r]).join(" / ")} ·{" "}
                          {item.spawnCount} 点
                        </span>
                      ) : (
                        <span>图志档案</span>
                      )}
                      {item.spawns.length > 0 && (() => {
                        const onMap = mapSelectedIds.has(item.id);
                        return (
                          <div className="inline-flex items-center gap-1.5 shrink-0">
                            <button
                              type="button"
                              onClick={() => handleToggleOnMap(item)}
                              title={onMap ? "从地图移出该奇波（留在图鉴页）" : "加入地图显示点位，并停留在图鉴页继续添加"}
                              className={`inline-flex items-center gap-0.5 px-1.5 py-0.5 rounded border text-[11px] font-medium cursor-pointer transition-colors ${
                                onMap
                                  ? "border-[var(--success)]/50 bg-[var(--success-soft)] text-[var(--success)]"
                                  : "border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[var(--text-secondary)] hover:border-[var(--accent)] hover:text-[var(--accent)]"
                              }`}
                            >
                              {onMap ? <Check size={11} /> : <Plus size={11} />}
                              <span>{onMap ? "已在地图" : "加入地图"}</span>
                            </button>
                            <button
                              type="button"
                              onClick={() => handleLocateOnMap(item)}
                              title="加入并立即跳转到地图查看"
                              className="inline-flex items-center gap-0.5 text-[var(--accent)] hover:underline cursor-pointer font-medium"
                            >
                              <MapPin size={11.5} />
                              <span>查看</span>
                            </button>
                          </div>
                        );
                      })()}
                    </div>
                  </div>
                  <img
                    src={wikiImageUrl(item.wikiImage) ?? `/kibo-assets/icons/${item.id}.png`}
                    alt={item.name}
                    loading="lazy"
                    onError={(event) => {
                      event.currentTarget.style.visibility = "hidden";
                    }}
                    className="w-20 h-20 object-contain shrink-0 ml-auto"
                  />
                </div>

                {/* Middle: 星结 · 等级 · 六维潜能 —— 三等分对齐，向左靠齐且拥有相同空间与高度 */}
                <div className="grid grid-cols-1 sm:grid-cols-4 gap-2.5 flex-1 min-w-0">
                  {/* Slot 1: 星结 */}
                  <div className="rounded-xl border border-[var(--border-subtle)]/75 bg-[var(--bg-elevated)]/35 px-3 py-2 flex flex-col justify-between gap-1.5 min-w-0">
                    <div className="flex items-center justify-between gap-1.5 text-[11.5px] tabular">
                      <span className="font-semibold text-[var(--text-secondary)] shrink-0">
                        星结
                      </span>
                      <span
                        className={`font-bold truncate ${
                          bondDone ? "text-[var(--success)]" : "text-[var(--warning)]"
                        }`}
                      >
                        {bondCount}/{bondTarget}
                      </span>
                    </div>
                    <div className="flex items-center gap-1">
                      {Array.from({ length: bondTarget }, (_, idx) => {
                        const filled = idx < bondCount;
                        const nextVal = filled && idx + 1 === bondCount ? idx : idx + 1;
                        return (
                          <button
                            key={idx}
                            type="button"
                            onClick={() => void updateItem(item, { starBondCount: nextVal })}
                            title={`设为星结 ${nextVal}/${bondTarget} 次`}
                            className={`w-6 h-6 rounded-md border flex items-center justify-center cursor-pointer transition-colors shrink-0 ${
                              filled
                                ? "border-[var(--warning)]/50 bg-[var(--warning-soft)] text-[var(--warning)]"
                                : "border-[var(--border-subtle)] bg-[var(--bg-panel)] text-[var(--text-muted)] hover:text-[var(--text-primary)]"
                            }`}
                          >
                            <Heart size={12} fill={filled ? "currentColor" : "none"} />
                          </button>
                        );
                      })}
                    </div>
                    <div className="text-[10.5px] text-[var(--text-muted)] truncate tabular">
                      {bondDone ? "星结已满" : `还差 ${bondRemain} 次`}
                    </div>
                  </div>

                  {/* Slot 2: 等级 */}
                  <div className="rounded-xl border border-[var(--border-subtle)]/75 bg-[var(--bg-elevated)]/35 px-3 py-2 flex flex-col justify-between gap-1.5 min-w-0 tabular">
                    <div className="flex items-center justify-between gap-1.5 text-[11.5px]">
                      <span className="text-[var(--text-secondary)] font-semibold shrink-0">
                        等级
                      </span>
                      <span
                        className={`font-bold truncate ${
                          levelDone ? "text-[var(--success)]" : "text-[var(--text-primary)]"
                        }`}
                      >
                        {levelTgt > 0 ? `${levelCur}/${levelTgt}级` : `${levelCur}级`}
                      </span>
                    </div>
                    <div className="h-2 w-full rounded-full bg-[var(--bg-panel)] border border-[var(--border-subtle)]/60 overflow-hidden my-auto">
                      <div
                        className="h-full rounded-full transition-all"
                        style={{
                          width: `${levelPct}%`,
                          backgroundColor: levelDone ? "var(--success)" : "var(--accent)",
                        }}
                      />
                    </div>
                    <div className="text-[10.5px] text-[var(--text-muted)] truncate">
                      {levelDone
                        ? "等级已达标"
                        : levelTgt > 0
                          ? `距离目标还差 ${Math.max(0, levelTgt - levelCur)} 级`
                          : "待扫描等级目标"}
                    </div>
                  </div>

                  {/* Slot 3: 六维潜能 */}
                  <div
                    className="rounded-xl border border-[var(--border-subtle)]/75 bg-[var(--bg-elevated)]/35 px-3 py-2 flex flex-col justify-between gap-1.5 min-w-0 tabular"
                    title={
                      potTgt > 0
                        ? `当前生态记录阶段要求：${potTgt} 项六维潜能达到 ${potRank || "目标等级"}（当前 ${potCur}/${potTgt} 项）。终极满配目标为 6S（全部 6 项六维潜能均达到 S 级）。`
                        : "六维潜能终极目标为 6S（全部 6 项潜能均达到 S 级，生态记录按 C/B/A/S 阶段递增）"
                    }
                  >
                    <div className="flex items-center justify-between gap-1.5 text-[11.5px]">
                      <span className="text-[var(--text-secondary)] font-semibold shrink-0">
                        六维潜能
                      </span>
                      <span
                        className={`font-bold truncate ${
                          potDone && potRank === "S级" && potTgt >= 6
                            ? "text-[var(--success)]"
                            : potDone
                              ? "text-[var(--accent)]"
                              : "text-[var(--text-primary)]"
                        }`}
                      >
                        {potTgt > 0
                          ? `${potRank ? `${potRank} ` : ""}${potCur}/${potTgt}`
                          : potRank || "--"}
                      </span>
                    </div>
                    <div className="h-2 w-full rounded-full bg-[var(--bg-panel)] border border-[var(--border-subtle)]/60 overflow-hidden my-auto">
                      <div
                        className="h-full rounded-full transition-all"
                        style={{
                          width: `${potPct}%`,
                          backgroundColor:
                            potDone && potRank === "S级" && potTgt >= 6
                              ? "var(--success)"
                              : "var(--star)",
                        }}
                      />
                    </div>
                    <div className="text-[10.5px] text-[var(--text-muted)] truncate">
                      {potDone && potRank === "S级" && potTgt >= 6
                        ? "已满 6S（六维全S）"
                        : potTgt > 0
                          ? `${potTgt}项达${potRank || "目标级"} · 终极6S`
                          : "终极目标：6项全S"}
                    </div>
                  </div>
                  {/* Slot 4: 主动技能（只读，与其它三格同尺寸） */}
                  <div className="rounded-xl border border-[var(--border-subtle)]/75 bg-[var(--bg-elevated)]/35 px-3 py-2 flex flex-col justify-between gap-1.5 min-w-0">
                    <div className="flex items-center justify-between gap-1.5 text-[11.5px] tabular">
                      <span className="font-semibold text-[var(--text-secondary)] shrink-0">
                        主动技能
                      </span>
                      <span
                        className={`font-bold truncate ${
                          skillDone ? "text-[var(--success)]" : "text-[var(--text-primary)]"
                        }`}
                      >
                        {casts}/{target}
                      </span>
                    </div>
                    <div className="h-2 w-full rounded-full bg-[var(--bg-panel)] border border-[var(--border-subtle)]/60 overflow-hidden my-auto">
                      <div
                        className="h-full rounded-full transition-all"
                        style={{
                          width: `${skillPct}%`,
                          backgroundColor: skillDone ? "var(--success)" : "var(--accent)",
                        }}
                      />
                    </div>
                    <div className="text-[10.5px] text-[var(--text-muted)] truncate">
                      {skillDone
                        ? "已达标"
                        : missionTarget < target
                          ? `当前阶段 ${casts}/${missionTarget}`
                          : `还差 ${skillRemain} 次`}
                    </div>
                  </div>
                </div>
              </div>
            );
          })
        )}

      </div>
    </div>
  );
}
