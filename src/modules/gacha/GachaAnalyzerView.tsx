import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Crown,
  Download,
  FileJson,
  FolderSearch,
  Play,
  RefreshCw,
  ScanLine,
  Search,
  Square,
  Trash2,
  Upload,
} from "lucide-react";
import { gachaBridge } from "@/services/gachaBridge";
import { useAppStore } from "@/stores/useAppStore";
import {
  CATEGORY_NAME_MAP,
  GACHA_CATEGORIES,
  type GachaAccountSummary,
  type GachaHelperInfo,
  type GachaOcrStatus,
  type GachaRecord,
  type LocalBackupFile,
} from "@/types/gacha";
import {
  analyzeGachaRecords,
  exportGachaPortableJson,
  parseGachaImportJson,
} from "@/utils/gachaAnalyzer";
import { pickNewBackup, snapshotBackups, type BackupSnapshot } from "@/utils/helperBackup";
import { CharacterAvatar, GachaCharts, pityColor } from "./GachaCharts";

import { listen } from "@tauri-apps/api/event";
import { getCurrentWebview } from "@tauri-apps/api/webview";
import { isTauriRuntime } from "@/services/nativeBridge";

type QuickPool = {
  uid: string; code: number; pool: string; total: number; purple: number;
  pity: number | null; updated: string;
  golds: { position: number; draws: number | null; name: string; time: string }[];
};
const quickKey = (uid: string) => "ap.gacha.quick.v1." + uid;
function savedQuick(uid: string): QuickPool[] {
  try { return JSON.parse(localStorage.getItem(quickKey(uid)) || "[]"); }
  catch { return []; }
}
let quickListener: Promise<() => void> | undefined;
function ensureQuickListener() {
  return quickListener ??= listen<QuickPool>("gacha-quick-result", ({ payload }) => {
    const pool = { ...payload, updated: new Date().toLocaleString() };
    const pools = savedQuick(pool.uid).filter(p => p.code !== pool.code);
    localStorage.setItem(quickKey(pool.uid), JSON.stringify([...pools, pool]));
    window.dispatchEvent(new Event("gacha-quick-saved"));
  });
}

const PAGE_SIZE = 30;

export function GachaAnalyzerView() {
  const pauseKey = useAppStore(s => s.settings.hotkeyEmergencyStop);
  const notify = useAppStore((s) => s.notify);
  const theme = useAppStore((s) => s.settings.theme);
  const boundWindow = useAppStore((s) => s.boundWindow);

  const [accounts, setAccounts] = useState<GachaAccountSummary[]>([]);
  const [activeUid, setActiveUid] = useState<string>("");
  const [records, setRecords] = useState<GachaRecord[]>([]);
  const [localBackups, setLocalBackups] = useState<LocalBackupFile[]>([]);
  const [helperInfo, setHelperInfo] = useState<GachaHelperInfo | null>(null);
  const [helperWaiting, setHelperWaiting] = useState(false);
  const helperPollRef = useRef<number | null>(null);
  const helperBaselineRef = useRef<BackupSnapshot>({});
  const helperStartedAtRef = useRef(0);
  const helperBusyRef = useRef(false);

  // Channel 2: Auto-scan state (expanded automatically when running or triggered)
  const [ocrPanelOpen, setOcrPanelOpen] = useState(false);
  const [actionBanner, setActionBanner] = useState<{ level: "info" | "warn" | "error"; text: string } | null>(null);
  const [ocrUid, setOcrUid] = useState("local-uid");
  const quickUid = ocrUid.trim() || activeUid || "local-uid";
  const [quickRevision, setQuickRevision] = useState(0);
  useEffect(() => {
    const refresh = () => setQuickRevision(v => v + 1);
    window.addEventListener("gacha-quick-saved", refresh);
    return () => window.removeEventListener("gacha-quick-saved", refresh);
  }, []);
  const quickPools = useMemo(() => savedQuick(quickUid).sort((a,b) => a.code-b.code), [quickUid, quickRevision]);
  const [recordsRevision, setRecordsRevision] = useState(0);
  const scanUidRef = useRef<string | undefined>(undefined);
  const lastCollectedRef = useRef(0);
  const jumpToLatestRef = useRef(false);
  const [ocrStatus, setOcrStatus] = useState<GachaOcrStatus>({
    running: false,
    state: "idle",
    page: 0,
    collected: 0,
    message: "未开启通道 2 自动采集",
  });

  // Filters & table pagination (strictly per-pool, never mixed!)
  const [selectedPoolCode, setSelectedPoolCode] = useState<number>(1);
  const [starFilter, setStarFilter] = useState<number | "all">("all");
  const [searchText, setSearchText] = useState("");
  const [page, setPage] = useState(1);

  const fileInputRef = useRef<HTMLInputElement>(null);

  const reloadAccounts = useCallback(async (preferUid?: string) => {
    const list = await gachaBridge.listAccounts();
    setAccounts(list);
    if (preferUid && list.some((a) => a.uid === preferUid)) {
      setActiveUid(preferUid);
    } else if (list.length > 0) {
      setActiveUid((prev) => (list.some((a) => a.uid === prev) ? prev : list[0].uid));
    } else {
      setActiveUid("");
      setRecords([]);
    }
  }, []);

  useEffect(() => {
    let active = true;
    void reloadAccounts();
    void gachaBridge.scanLocalHelperBackups().then((b) => {
      if (active) setLocalBackups(b);
    });
    void gachaBridge.findGachaHelper().then((info) => {
      if (active) setHelperInfo(info);
    });
    void gachaBridge.getOcrStatus().then((st) => {
      if (active) setOcrStatus(st);
    });

    let unlisten: (() => void) | null = null;
    void gachaBridge.subscribeOcrProgress((status) => {
      if (!active) return;
      setOcrStatus(status);
      if (status.state === "error" && status.message) {
        setActionBanner({ level: "error", text: status.message });
      }
      if (status.message.startsWith("快速统计")) return;
      if (status.collected > lastCollectedRef.current) {
        jumpToLatestRef.current ||= lastCollectedRef.current === 0;
        lastCollectedRef.current = status.collected;
        void reloadAccounts(scanUidRef.current);
        setRecordsRevision((revision) => revision + 1);
      } else if (status.state === "done") {
        void reloadAccounts(scanUidRef.current);
      }
    }).then((fn) => {
      if (!active) fn();
      else unlisten = fn;
    });
    return () => {
      active = false;
      if (unlisten) unlisten();
      if (helperPollRef.current !== null) {
        window.clearInterval(helperPollRef.current);
        helperPollRef.current = null;
      }
    };
  }, [reloadAccounts]);

  const prevLoadedUidRef = useRef<string>("");
  useEffect(() => {
    if (!activeUid) {
      setRecords([]);
      return;
    }
    const uidChanged = prevLoadedUidRef.current !== activeUid;
    prevLoadedUidRef.current = activeUid;
    setOcrUid(activeUid);
    let active = true;
    void gachaBridge.loadRecords(activeUid).then((list) => {
      if (active) {
        setRecords(list);
        setPage(1);
        if (jumpToLatestRef.current && list.length) {
          setSelectedPoolCode(list[list.length - 1].gachaType);
          jumpToLatestRef.current = false;
          return;
        }
        if (!uidChanged && recordsRevision > 0) return;
        const firstActivePool = GACHA_CATEGORIES.find((cat) =>
          list.some((r) => r.gachaType === cat.code),
        );
        if (firstActivePool) {
          setSelectedPoolCode(firstActivePool.code);
        }
      }
    });
    return () => {
      active = false;
    };
  }, [activeUid, recordsRevision]);

  const analysis = useMemo(() => analyzeGachaRecords(records), [records]);

  const activePoolObj = useMemo(
    () =>
      analysis.pools.find((p) => p.category.code === selectedPoolCode) ??
      analysis.pools[0] ??
      null,
    [analysis, selectedPoolCode],
  );

  const activeFiveStarHistory = useMemo(
    () => activePoolObj?.fiveStarHistory ?? [],
    [activePoolObj],
  );

  const activeAvgPity = useMemo(
    () => activePoolObj?.avgFiveStarPity ?? null,
    [activePoolObj],
  );

  const activeExpectedPity = activePoolObj?.expectedFiveStarPity ?? 58.3;
  const activeLuckTitle = activePoolObj?.luckTitle ?? analysis.overallLuckTitle;

  const filteredRecords = useMemo(() => {
    const kw = searchText.trim().toLowerCase();
    return [...records]
      .reverse()
      .filter((r) => {
        if (r.gachaType !== selectedPoolCode) return false;
        if (starFilter !== "all" && r.stars !== starFilter) return false;
        if (kw && !r.itemName.toLowerCase().includes(kw) && !r.poolName.toLowerCase().includes(kw)) {
          return false;
        }
        return true;
      });
  }, [records, selectedPoolCode, starFilter, searchText]);

  const totalPages = Math.max(1, Math.ceil(filteredRecords.length / PAGE_SIZE));
  const pagedRecords = useMemo(() => {
    const start = (page - 1) * PAGE_SIZE;
    return filteredRecords.slice(start, start + PAGE_SIZE);
  }, [filteredRecords, page]);

  // Channel 1A: Import chosen JSON file (supports click-upload, Tauri native drag-drop, and Ctrl+V paste)
  const importJsonContent = useCallback(async (rawText: string, label: string) => {
    try {
      const parsed = parseGachaImportJson(rawText);
      if (parsed.records.length === 0) {
        throw new Error("该 JSON 中没有找到有效的抽卡记录");
      }
      const res = await gachaBridge.importRecords(parsed.records);
      const targetUid = res.uid || parsed.uid;
      await reloadAccounts(targetUid);
      const latest = await gachaBridge.loadRecords(targetUid);
      setRecords(latest);
      setPage(1);
      const firstActive = GACHA_CATEGORIES.find((cat) =>
        latest.some((r) => r.gachaType === cat.code),
      );
      if (firstActive) {
        setSelectedPoolCode(firstActive.code);
      }
      const msg = `${label}导入完成（${parsed.formatLabel}）：新增 ${res.inserted} 条，去重跳过 ${res.skipped} 条`;
      setActionBanner({ level: "info", text: msg });
      notify(msg);
    } catch (err) {
      const msg = `导入失败：${err instanceof Error ? err.message : String(err)}`;
      setActionBanner({ level: "error", text: msg });
      notify(msg);
    }
  }, [notify, reloadAccounts]);

  const handleFileUpload = useCallback(async (file: File) => {
    try {
      const text = await file.text();
      await importJsonContent(text, file.name);
    } catch (err) {
      const msg = `读取文件失败：${err instanceof Error ? err.message : String(err)}`;
      setActionBanner({ level: "error", text: msg });
      notify(msg);
    }
  }, [importJsonContent, notify]);

  // Tauri 2 native OS file drag-and-drop (WebView2 intercepts HTML5 onDrop when dragDropEnabled=true)
  useEffect(() => {
    if (!isTauriRuntime()) return;
    let disposed = false;
    let unlisten: (() => void) | null = null;
    void getCurrentWebview()
      .onDragDropEvent((event) => {
        if (disposed || event.payload.type !== "drop") return;
        const paths = event.payload.paths ?? [];
        const target = paths.find((p) => /\.(json|txt)$/i.test(p));
        if (!target) return;
        const fileName = target.split(/[\\/]/).pop() || target;
        void gachaBridge
          .readGachaJsonFile(target)
          .then((text) => importJsonContent(text, fileName))
          .catch((err) => {
            const msg = `拖入导入失败：${err instanceof Error ? err.message : String(err)}`;
            setActionBanner({ level: "error", text: msg });
            notify(msg);
          });
      })
      .then((fn) => {
        if (disposed) fn();
        else unlisten = fn;
      })
      .catch(() => {});
    return () => {
      disposed = true;
      if (unlisten) unlisten();
    };
  }, [importJsonContent, notify]);

  // Channel 1B: One-click import from detected local BlueStarHelper backup
  const handleImportLocalBackup = async (backup: LocalBackupFile) => {
    try {
      const text = await gachaBridge.readLocalHelperBackup(backup.fileName);
      await importJsonContent(text, backup.fileName);
    } catch (err) {
      notify(`读取本地备份失败：${String(err)}`);
    }
  };

  const stopHelperWatch = useCallback(
    (message?: string) => {
      if (helperPollRef.current !== null) {
        window.clearInterval(helperPollRef.current);
        helperPollRef.current = null;
      }
      helperBusyRef.current = false;
      setHelperWaiting(false);
      if (message) notify(message);
    },
    [notify],
  );

  // Channel 1C: launch the installed helper and auto-import the backup it writes.
  const handleHelperFetch = async () => {
    if (helperWaiting) {
      stopHelperWatch("已取消等待小助手");
      return;
    }
    if (helperPollRef.current !== null) return;
    let info = helperInfo;
    if (!info) {
      info = await gachaBridge.findGachaHelper();
      setHelperInfo(info);
    }
    if (!info.installed) {
      const msg = "本机未安装「蓝色星原小助手」，请直接使用左侧「一键获取抽卡记录」自动采集，或导入 JSON 备份。";
      setActionBanner({ level: "warn", text: msg });
      notify(msg);
      return;
    }
    const current = await gachaBridge.scanLocalHelperBackups();
    helperBaselineRef.current = snapshotBackups(current);
    try {
      await gachaBridge.launchGachaHelper();
    } catch (err) {
      notify(String(err));
      return;
    }
    helperStartedAtRef.current = Date.now();
    setHelperWaiting(true);
    notify("已启动小助手：请在游戏内打开抽卡记录并开始采集，生成备份后会自动导入");
    helperPollRef.current = window.setInterval(async () => {
      if (helperBusyRef.current) return;
      if (Date.now() - helperStartedAtRef.current > 10 * 60 * 1000) {
        stopHelperWatch("等待小助手超时，请稍后手动导入备份");
        return;
      }
      helperBusyRef.current = true;
      try {
        const list = await gachaBridge.scanLocalHelperBackups();
        setLocalBackups(list);
        const fresh = pickNewBackup(helperBaselineRef.current, list);
        if (fresh) {
          stopHelperWatch();
          await handleImportLocalBackup(fresh);
        }
      } catch (err) {
        console.warn("helper backup poll failed", err);
      } finally {
        helperBusyRef.current = false;
      }
    }, 2000);
  };

  // Export portable UIGF/JSON
  const handleExport = async () => {
    if (!activeUid || records.length === 0) {
      notify("当前没有可导出的抽卡记录");
      return;
    }
    const content = exportGachaPortableJson(activeUid, records);
    const outPath = await gachaBridge.exportGachaBackup(activeUid, content);
    notify(`已导出抽卡备份：${outPath}`);
  };

  // Built-in Fast Auto-Scan: Start / Stop
  const handleToggleOcrScan = async (incremental = true, quick = false) => {
    setActionBanner(null);
    setOcrPanelOpen(true);
    if (ocrStatus.running) {
      const stopped = await gachaBridge.stopOcrScan();
      setOcrStatus(stopped);
      notify("已停止自动采集");
      return;
    }
    if (!boundWindow.bound) {
      const msg = "尚未绑定游戏窗口：请先在最上方顶栏点击绑定《蓝色星原》游戏窗口，再点「一键获取抽卡记录」。";
      setActionBanner({ level: "warn", text: msg });
      notify(msg);
      return;
    }
    try {
      lastCollectedRef.current = 0;
      scanUidRef.current = ocrUid.trim() || activeUid || "local-uid";
      if (quick) await ensureQuickListener();
      const useIncremental = incremental && records.length > 0;
      setOcrStatus({
        running: true,
        state: "scanning",
        page: 0,
        collected: 0,
        message: useIncremental ? "正在启动增量补扫..." : "正在启动全池完整重扫...",
      });
      await gachaBridge.startOcrScan(
        scanUidRef.current,
        0,
        quick ? "快速统计" : "全部卡池",
        useIncremental,
      );
      setOcrStatus(await gachaBridge.getOcrStatus());
    } catch (err) {
      const msg = `启动自动采集失败：${String(err)}`;
      setActionBanner({ level: "error", text: msg });
      notify(msg);
    }
  };

  return (
    <div className="h-full flex flex-col overflow-hidden">
      {/* Header & Dual-Channel Toolbar */}
      <div className="px-6 pt-5 pb-3.5 border-b border-[var(--border-subtle)] flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-3.5">
          <h1 className="text-[22px] font-bold text-[var(--text-primary)] tracking-tight">
            抽卡分析
          </h1>
          {accounts.length > 0 && (
            <select
              value={activeUid}
              onChange={(e) => setActiveUid(e.target.value)}
              className="h-9 px-3 rounded-lg border border-[var(--border-strong)] bg-[var(--bg-panel)] text-[13px] font-medium tabular text-[var(--text-primary)]"
            >
              {accounts.map((acc) => (
                <option key={acc.uid} value={acc.uid}>
                  UID {acc.uid} ({acc.totalCount} 抽 · {acc.fiveStarCount} 金)
                </option>
              ))}
            </select>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {/* Primary Actions: Built-in Fast Auto-Scan (Explicit Incremental vs Full Rescan) */}
          {ocrStatus.running ? (
            <button
              type="button"
              onClick={() => void handleToggleOcrScan(true, false)}
              title="立即停止当前抽卡扫描"
              className="h-9 px-3.5 rounded-lg text-[13px] font-semibold flex items-center gap-1.5 cursor-pointer"
              style={{
                backgroundColor: "var(--danger)",
                color: "#FFFFFF",
              }}
            >
              <Square className="w-3.5 h-3.5" />
              <span>暂停采集 ({pauseKey})</span>
            </button>
          ) : records.length > 0 ? (
            <>
              <button
                type="button"
                onClick={() => void handleToggleOcrScan(true, false)}
                title="只补扫上次之后的新抽卡记录，遇到已保存记录自动切下一个卡池，并自动跳过一次性新手池（最快）"
                className="h-9 px-3.5 rounded-lg text-[13px] font-semibold flex items-center gap-1.5 cursor-pointer"
                style={{
                  backgroundColor: "var(--accent)",
                  color: "var(--accent-fg)",
                }}
              >
                <Play className="w-3.5 h-3.5" />
                <span>增量补扫最新</span>
              </button>
              <button
                type="button"
                onClick={() => void handleToggleOcrScan(false, false)}
                title="从第 1 页到末页完整重扫全部卡池（遇到已保存记录不会提前停止）"
                className="h-9 px-3 rounded-lg border border-[var(--border-strong)] bg-[var(--bg-elevated)] text-[13px] font-medium text-[var(--text-primary)] hover:border-[var(--accent)] flex items-center gap-1.5 cursor-pointer"
              >
                <RefreshCw className="w-3.5 h-3.5" />
                <span>全池完整重扫</span>
              </button>
            </>
          ) : (
            <button
              type="button"
              onClick={() => void handleToggleOcrScan(false, false)}
              title="自动进入游戏观测历史并完整扫描全部卡池"
              className="h-9 px-3.5 rounded-lg text-[13px] font-semibold flex items-center gap-1.5 cursor-pointer"
              style={{
                backgroundColor: "var(--accent)",
                color: "var(--accent-fg)",
              }}
            >
              <Play className="w-3.5 h-3.5" />
              <span>全池自动扫描</span>
            </button>
          )}

          <button
            type="button"
            onClick={() => setOcrPanelOpen((v) => !v)}
            className="h-9 px-3 rounded-lg border text-[13px] font-medium flex items-center gap-1.5 cursor-pointer"
            style={{
              backgroundColor:
                ocrPanelOpen || ocrStatus.running ? "var(--bg-active)" : "var(--bg-elevated)",
              borderColor:
                ocrPanelOpen || ocrStatus.running ? "var(--accent)" : "var(--border-subtle)",
              color:
                ocrPanelOpen || ocrStatus.running ? "var(--accent)" : "var(--text-primary)",
            }}
          >
            <ScanLine className="w-3.5 h-3.5" />
            <span>采集选项 / 进度</span>
          </button>

          {helperInfo?.installed && (
            <button
              type="button"
              onClick={() => void handleHelperFetch()}
              title="启动本机已安装的「蓝色星原小助手」，生成新备份后自动导入"
              className="h-9 px-3 rounded-lg border text-[13px] font-medium flex items-center gap-1.5 cursor-pointer"
              style={{
                backgroundColor: helperWaiting ? "var(--bg-active)" : "var(--bg-elevated)",
                borderColor: helperWaiting ? "var(--accent)" : "var(--border-subtle)",
                color: helperWaiting ? "var(--accent)" : "var(--text-primary)",
              }}
            >
              <RefreshCw className={`w-3.5 h-3.5 ${helperWaiting ? "animate-spin" : ""}`} />
              <span>{helperWaiting ? "等待小助手…" : "从小助手获取"}</span>
            </button>
          )}

          {/* Secondary: Manual JSON / UIGF Import */}
          <button
            type="button"
            onClick={() => fileInputRef.current?.click()}
            title="支持 UIGF / 蓝色星原小助手 / APtools 导出的 JSON 文件，也可直接拖入本页面"
            className="h-9 px-3 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[13px] font-medium text-[var(--text-primary)] hover:border-[var(--accent)] flex items-center gap-1.5 cursor-pointer"
          >
            <Upload className="w-3.5 h-3.5" />
            <span>导入 JSON</span>
          </button>
          <input
            ref={fileInputRef}
            type="file"
            accept=".json,.txt,application/json"
            className="hidden"
            onChange={(e) => {
              const f = e.target.files?.[0];
              if (f) void handleFileUpload(f);
              e.target.value = "";
            }}
          />

          {records.length > 0 && (
            <>
              <button
                type="button"
                onClick={() => void handleExport()}
                className="h-8 px-2.5 rounded-md border border-[var(--border-subtle)] text-xs text-[var(--text-secondary)] hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)] flex items-center gap-1.5 cursor-pointer"
              >
                <Download className="w-3.5 h-3.5" />
                <span>导出备份</span>
              </button>
              <button
                type="button"
                title="清空当前 UID 记录"
                onClick={async () => {
                  await gachaBridge.deleteAccount(activeUid);
                  await reloadAccounts();
                  notify(`已删除 UID ${activeUid} 的抽卡记录`);
                }}
                className="h-8 w-8 rounded-md border border-[var(--border-subtle)] flex items-center justify-center text-[var(--text-muted)] hover:text-[var(--danger)] hover:bg-[var(--danger-soft)] cursor-pointer"
              >
                <Trash2 className="w-3.5 h-3.5" />
              </button>
            </>
          )}
        </div>
      </div>

      {/* Main Scroll Area (also supports drag-and-drop JSON / UIGF import) */}
      <div
        className="flex-1 overflow-y-auto px-6 py-4 space-y-4"
        onDragOver={(e) => {
          if (e.dataTransfer.types.includes("Files")) {
            e.preventDefault();
          }
        }}
        onDrop={(e) => {
          e.preventDefault();
          const f = e.dataTransfer.files?.[0];
          if (f && f.name.toLowerCase().endsWith(".json")) {
            void handleFileUpload(f);
          }
        }}
      >
        {actionBanner && (
          <div
            role="alert"
            className="rounded-lg border px-4 py-2.5 flex items-center justify-between gap-3 text-xs"
            style={{
              borderColor:
                actionBanner.level === "error"
                  ? "var(--danger)"
                  : actionBanner.level === "warn"
                    ? "var(--warning)"
                    : "var(--accent)",
              backgroundColor: "var(--bg-panel)",
              color:
                actionBanner.level === "error"
                  ? "var(--danger)"
                  : actionBanner.level === "warn"
                    ? "var(--warning)"
                    : "var(--text-primary)",
            }}
          >
            <span>{actionBanner.text}</span>
            <button
              type="button"
              onClick={() => setActionBanner(null)}
              className="underline shrink-0 cursor-pointer"
            >
              关闭
            </button>
          </div>
        )}

        {helperWaiting && (
          <div className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-panel)] px-4 py-2.5 flex flex-wrap items-center justify-between gap-3">
            <div className="flex items-center gap-2 text-xs text-[var(--text-secondary)]">
              <RefreshCw className="w-4 h-4 text-[var(--accent)] animate-spin shrink-0" />
              <span>
                已启动「蓝色星原小助手」：请在游戏内打开抽卡记录并开始采集；生成或覆盖备份后会自动导入。
              </span>
            </div>
            <button
              type="button"
              onClick={() => stopHelperWatch("已取消等待小助手")}
              className="h-7 px-2.5 rounded-md border border-[var(--border-strong)] bg-[var(--bg-elevated)] text-xs text-[var(--text-primary)] hover:border-[var(--danger)] cursor-pointer"
            >
              取消等待
            </button>
          </div>
        )}

        {/* Detected Local BlueStarHelper Backups Strip (One-Click Import!) */}
        {localBackups.length > 0 && (
          <div className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-panel)] px-4 py-2.5 flex flex-wrap items-center justify-between gap-3">
            <div className="flex items-center gap-2 text-xs text-[var(--text-secondary)]">
              <FolderSearch className="w-4 h-4 text-[var(--accent)] shrink-0" />
              <span>
                检测到本机「蓝色星原小助手」观测记录备份（共 {localBackups.length} 份），可直接零风险一键导入：
              </span>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              {localBackups.slice(0, 3).map((b) => (
                <button
                  key={b.fileName}
                  type="button"
                  onClick={() => void handleImportLocalBackup(b)}
                  className="h-7 px-2.5 rounded-md border border-[var(--border-strong)] bg-[var(--bg-elevated)] text-xs text-[var(--text-primary)] hover:border-[var(--accent)] flex items-center gap-1.5 cursor-pointer tabular"
                >
                  <FileJson className="w-3.5 h-3.5 text-[var(--star)]" />
                  <span>{b.fileName}</span>
                  <span className="text-[11px] text-[var(--text-muted)]">
                    ({Math.round(b.sizeBytes / 1024)} KB)
                  </span>
                </button>
              ))}
            </div>
          </div>
        )}

        {/* Channel 2: Zero-Risk Background OCR Panel */}
        {ocrPanelOpen && (
          <section className="rounded-xl border border-[var(--border-strong)] bg-[var(--bg-panel)] p-4 space-y-3">
            <div className="flex items-center justify-between gap-4">
              <div>
                <h2 className="text-[14px] font-semibold text-[var(--text-primary)]">
                  自动翻页采集
                </h2>
              </div>
              <span className="text-[11px] text-[var(--text-muted)] tabular">
                绑定窗口：{boundWindow.bound ? boundWindow.title : "未绑定（请先在顶栏选择）"}
              </span>
            </div>

            <div className="flex flex-wrap items-center gap-2">
              <input
                type="text"
                value={ocrUid}
                disabled={ocrStatus.running}
                onChange={(e) => setOcrUid(e.target.value)}
                placeholder="目标 UID"
                className="w-40 h-8 px-2.5 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-xs tabular text-[var(--text-primary)]"
              />
              <button
                type="button"
                onClick={() => void handleToggleOcrScan(false, true)}
                className="h-8 px-3.5 rounded-md text-xs font-medium flex items-center gap-1.5 cursor-pointer"
                style={{
                  backgroundColor: ocrStatus.running ? "var(--danger)" : "var(--accent)",
                  color: ocrStatus.running ? "#FFFFFF" : "var(--accent-fg)",
                }}
              >
                {ocrStatus.running ? <Square className="w-3 h-3" /> : <Play className="w-3 h-3" />}
                <span>
                  {ocrStatus.running ? `暂停采集 (${pauseKey})` : `快速统计（金紫 · ${pauseKey} 暂停）`}
                </span>
              </button>
              {!ocrStatus.running && (
                <button
                  type="button"
                  title="极速流水线增量采集：仅补扫上次之后的最新记录，翻页与 ONNX 批量识别并行"
                  className="text-xs px-3 h-8 rounded-md border border-[var(--accent)] bg-[var(--bg-active)] text-[var(--accent)] font-medium cursor-pointer"
                  onClick={() => void handleToggleOcrScan(true)}
                >
                  极速增量同步明细
                </button>
              )}
              {!ocrStatus.running && (
                <button
                  type="button"
                  onClick={() => void handleToggleOcrScan(false)}
                  className="h-8 px-3 rounded-md border border-[var(--border-strong)] bg-[var(--bg-elevated)] text-xs font-medium text-[var(--text-primary)] hover:bg-[var(--bg-hover)] cursor-pointer"
                >
                  全池完整重扫补漏 ({pauseKey} 暂停)
                </button>
              )}
              <span className="text-xs text-[var(--text-secondary)] tabular ml-2">
                第 {ocrStatus.page} 页 · 已采集 {ocrStatus.collected} 条 · {ocrStatus.message}
              </span>
            </div>
            {quickPools.map(p => (
              <details key={p.code} className="rounded-lg border border-[var(--border-subtle)] p-3 text-xs tabular">
                <summary className="cursor-pointer leading-6">
                  <strong>{p.pool}</strong>　{p.total} 抽　{p.golds.length} 金　{p.purple} 紫　
                  出紫率 {p.total ? (100*p.purple/p.total).toFixed(2)+"%" : "—"}　
                  {p.pity === null ? "可见范围无金" : "已垫 "+p.pity+" 抽"}　
                  <span className="text-[var(--text-muted)]">{p.updated}</span>
                </summary>
                {p.golds.map(g => <div key={g.position} className="flex flex-wrap justify-between gap-3 py-2 border-t border-[var(--border-subtle)]">
                  <strong>{g.name}</strong><span>{g.time.slice(0,19).replace("T"," ")} UTC+8</span>
                  <span>第 {Math.ceil(g.position/5)} 页第 {(g.position-1)%5+1} 行</span>
                  <span>{g.draws === null ? "间隔未知" : g.draws+" 抽出金"}</span>
                </div>)}
              </details>
            ))}
          </section>
        )}

        {/* Empty State */}
        {records.length === 0 ? (
          <div className="az-card py-14 px-6 text-center space-y-3">
            <h2 className="text-[15px] font-semibold text-[var(--text-primary)]">
              暂无抽卡记录
            </h2>
            <div className="pt-1 flex items-center justify-center gap-2">
              <button
                type="button"
                onClick={() => fileInputRef.current?.click()}
                className="h-9 px-4 rounded-xl text-[13.5px] font-medium cursor-pointer"
                style={{ backgroundColor: "var(--accent)", color: "var(--accent-fg)" }}
              >
                导入 JSON
              </button>
            </div>
          </div>
        ) : (
          <>
            {/* Summary Strip */}
            <div className="grid grid-cols-2 lg:grid-cols-5 gap-3">
              <MetricTile
                label="总观测抽数"
                value={`${analysis.totalPulls}`}
                sub={`理论期望 ${analysis.overallExpectedFiveStarCount} 金`}
              />
              <MetricTile
                label="五星总数 / 综合概率"
                value={`${analysis.fiveStarCount} 金`}
                sub={`实测 ${analysis.overallFiveStarRate.toFixed(2)}% · 期望 ${(
                  100 / Math.max(1, analysis.overallExpectedFiveStarPity)
                ).toFixed(2)}%`}
                accent="star"
              />
              <MetricTile
                label="平均出金 / 期望对比"
                value={
                  analysis.overallAvgFiveStarPity !== null
                    ? `${analysis.overallAvgFiveStarPity} 抽`
                    : "--"
                }
                sub={
                  analysis.overallAvgFiveStarPity !== null
                    ? `理论期望 ${analysis.overallExpectedFiveStarPity} 抽（${
                        analysis.overallAvgFiveStarPity <= analysis.overallExpectedFiveStarPity
                          ? `快 ${(analysis.overallExpectedFiveStarPity - analysis.overallAvgFiveStarPity).toFixed(1)} 抽`
                          : `多 ${(analysis.overallAvgFiveStarPity - analysis.overallExpectedFiveStarPity).toFixed(1)} 抽`
                      }）`
                    : `理论期望 ${analysis.overallExpectedFiveStarPity} 抽`
                }
              />
              <div
                className="rounded-xl border px-4 py-3.5 flex flex-col justify-between"
                style={{
                  backgroundColor: analysis.overallLuckTitle.bg,
                  borderColor: analysis.overallLuckTitle.border,
                }}
              >
                <div className="text-[12px] font-medium flex items-center gap-1" style={{ color: analysis.overallLuckTitle.color }}>
                  <Crown className="w-3.5 h-3.5" />
                  <span>欧非运势称号</span>
                </div>
                <div
                  className="mt-1 text-[22px] font-bold tracking-tight"
                  style={{ color: analysis.overallLuckTitle.color }}
                >
                  {analysis.overallLuckTitle.title}
                </div>
                <div className="mt-0.5 text-[12px] text-[var(--text-secondary)] truncate">
                  {analysis.overallLuckTitle.subtitle}
                </div>
              </div>
              <MetricTile
                label="四星 / 三星分布"
                value={`${analysis.fourStarCount} / ${analysis.threeStarCount}`}
                sub={`四星占比 ${analysis.totalPulls > 0 ? ((analysis.fourStarCount / analysis.totalPulls) * 100).toFixed(1) : "0.0"}%`}
              />
            </div>

            {/* 5 Official Pools Matrix */}
            <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-5 gap-3">
              {analysis.pools.map((pool) => {
                const selected = selectedPoolCode === pool.category.code;
                const progressPct = Math.min(
                  100,
                  Math.round((pool.currentPity / pool.category.pityLimit) * 100),
                );
                return (
                  <button
                    key={pool.category.code}
                    type="button"
                    onClick={() => {
                      setSelectedPoolCode(pool.category.code);
                      setPage(1);
                    }}
                    className="text-left rounded-xl border p-3.5 transition-colors cursor-pointer flex flex-col justify-between gap-2.5"
                    style={{
                      backgroundColor: selected ? "var(--bg-active)" : "var(--bg-panel)",
                      borderColor: selected ? "var(--accent)" : "var(--border-subtle)",
                    }}
                  >
                    <div>
                      <div className="flex items-center justify-between gap-1">
                        <span className="text-[15px] font-semibold text-[var(--text-primary)]">
                          {pool.category.name}
                        </span>
                        <span className="text-[12px] text-[var(--text-muted)]">
                          {pool.category.shortName}
                        </span>
                      </div>

                      <div className="mt-2.5 flex items-baseline justify-between tabular">
                        <span className="text-[13px] text-[var(--text-secondary)]">
                          已垫{" "}
                          <strong className="text-[16px] text-[var(--text-primary)]">
                            {pool.currentPity}
                          </strong>{" "}
                          / {pool.category.pityLimit}
                        </span>
                        <span className="text-[12px] text-[var(--text-muted)]">
                          共 {pool.totalPulls} 抽
                        </span>
                      </div>

                      {/* Pity Progress Bar */}
                      <div className="mt-2 h-2 w-full rounded-full bg-[var(--bg-elevated)] overflow-hidden">
                        <div
                          className="h-full rounded-full"
                          style={{
                            width: `${progressPct}%`,
                            backgroundColor: pityColor(pool.currentPity),
                          }}
                        />
                      </div>
                    </div>

                    {/* Recent 5-star chips + Pool Expectation & Title */}
                    <div className="space-y-1.5">
                      <div className="flex items-center justify-between text-[11px] text-[var(--text-muted)] tabular">
                        <span>
                          {pool.fiveStarCount} 金 · 期望 {pool.expectedFiveStarPity}
                        </span>
                        <span
                          className="px-1.5 py-0.5 rounded font-semibold"
                          style={{
                            backgroundColor: pool.luckTitle.bg,
                            color: pool.luckTitle.color,
                          }}
                        >
                          {pool.luckTitle.title}
                        </span>
                      </div>
                      <div className="flex items-center justify-between text-[11px] text-[var(--text-muted)] tabular">
                        <span>
                          均值 {pool.avgFiveStarPity !== null ? `${pool.avgFiveStarPity} 抽` : "--"}
                        </span>
                        <span>期望金数 {pool.expectedFiveStarCount}</span>
                      </div>
                      {pool.fiveStarHistory.length > 0 && (
                        <div className="flex flex-wrap gap-1 pt-0.5">
                          {pool.fiveStarHistory.slice(-4).map((f) => (
                            <span
                              key={`${f.recordId}:${f.rewardIndex}`}
                              className="px-1.5 py-0.5 rounded text-[10px] font-medium tabular"
                              style={{
                                backgroundColor: "var(--bg-elevated)",
                                color: pityColor(f.pityUsed),
                              }}
                            >
                              {f.itemName} {f.pityUsed}
                            </span>
                          ))}
                        </div>
                      )}
                    </div>
                  </button>
                );
              })}
            </div>

            {/* Horizontal 5★ Avatar Pity Bar Chart + Pool Donut */}
            <GachaCharts
              fiveStarHistory={activeFiveStarHistory}
              avgPity={activeAvgPity}
              expectedPity={activeExpectedPity}
              luckTitle={activeLuckTitle}
              currentPity={activePoolObj ? activePoolObj.currentPity : null}
              pityLimit={activePoolObj ? activePoolObj.category.pityLimit : 90}
              activePoolLabel={
                activePoolObj ? activePoolObj.category.name : CATEGORY_NAME_MAP[selectedPoolCode] ?? "卡池"
              }
              pools={analysis.pools}
              isDark={theme === "dark"}
            />

            {/* Per-Pool Filterable Records Table */}
            <section className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-panel)] overflow-hidden">
              <div className="px-4 py-3 border-b border-[var(--border-subtle)] flex flex-wrap items-center justify-between gap-3">
                <div className="flex flex-wrap items-center gap-2">
                  <h2 className="text-[14px] font-bold text-[var(--text-primary)] mr-1">
                    卡池流水
                  </h2>
                  {analysis.pools.map((pool) => {
                    const active = selectedPoolCode === pool.category.code;
                    return (
                      <button
                        key={pool.category.code}
                        type="button"
                        onClick={() => {
                          setSelectedPoolCode(pool.category.code);
                          setPage(1);
                        }}
                        className="h-8 px-3 rounded-lg border text-[13px] font-medium tabular transition-colors cursor-pointer"
                        style={{
                          backgroundColor: active ? "var(--accent)" : "var(--bg-elevated)",
                          borderColor: active ? "var(--accent)" : "var(--border-subtle)",
                          color: active ? "var(--accent-fg)" : "var(--text-secondary)",
                        }}
                      >
                        {pool.category.name} ({pool.totalPulls})
                      </button>
                    );
                  })}
                </div>

                <div className="flex items-center gap-2">
                  <div className="flex items-center gap-1">
                    {(["all", 5, 4, 3] as const).map((s) => (
                      <button
                        key={String(s)}
                        type="button"
                        onClick={() => {
                          setStarFilter(s);
                          setPage(1);
                        }}
                        className="h-7 px-2 rounded border text-[11px] cursor-pointer"
                        style={{
                          backgroundColor: starFilter === s ? "var(--bg-active)" : "transparent",
                          borderColor: starFilter === s ? "var(--accent)" : "var(--border-subtle)",
                          color: starFilter === s ? "var(--accent)" : "var(--text-secondary)",
                        }}
                      >
                        {s === "all" ? "全部" : `${s}★`}
                      </button>
                    ))}
                  </div>

                  <div className="relative">
                    <Search className="w-3.5 h-3.5 absolute left-2.5 top-1/2 -translate-y-1/2 text-[var(--text-muted)]" />
                    <input
                      type="text"
                      placeholder="搜索角色/灵子..."
                      value={searchText}
                      onChange={(e) => {
                        setSearchText(e.target.value);
                        setPage(1);
                      }}
                      className="h-7 pl-7 pr-2.5 w-44 rounded border border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-xs text-[var(--text-primary)] placeholder:text-[var(--text-muted)]"
                    />
                  </div>
                </div>
              </div>

              <div className="overflow-x-auto">
                <table className="w-full text-left border-collapse text-[13px]">
                  <thead>
                    <tr className="border-b border-[var(--border-subtle)] text-[12px] text-[var(--text-muted)] bg-[var(--bg-elevated)]">
                      <th className="py-2.5 px-4 font-medium">时间</th>
                      <th className="py-2.5 px-3 font-medium">名称</th>
                      <th className="py-2.5 px-3 font-medium">类型</th>
                      <th className="py-2.5 px-3 font-medium">星级</th>
                      <th className="py-2.5 px-3 font-medium">卡池</th>
                      <th className="py-2.5 px-4 font-medium text-right">来源</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[var(--border-subtle)]">
                    {pagedRecords.map((r) => (
                      <tr
                        key={`${r.recordId}:${r.rewardIndex}`}
                        className="hover:bg-[var(--bg-hover)]"
                      >
                        <td className="py-2 px-4 text-[var(--text-secondary)] tabular">
                          {r.displayTimeUtc8.replace("T", " ").replace("+08:00", "")}
                        </td>
                        <td className="py-2 px-3">
                          <div className="flex items-center gap-2.5">
                            {(r.itemType === 1 || r.stars === 5) && (
                              <CharacterAvatar
                                itemId={r.itemId}
                                itemName={r.itemName}
                                itemType={r.itemType}
                                size="sm"
                              />
                            )}
                            <span
                              className="font-medium"
                              style={{
                                color:
                                  r.stars === 5
                                    ? "var(--star)"
                                    : r.stars === 4
                                      ? "#9333EA"
                                      : "var(--text-primary)",
                              }}
                            >
                              {r.itemName}
                            </span>
                          </div>
                        </td>
                        <td className="py-2 px-3 text-[var(--text-secondary)]">
                          {r.itemType === 1 ? "角色" : "灵子"}
                        </td>
                        <td className="py-2 px-3 tabular">
                          <span
                            className="px-1.5 py-0.2 rounded text-[11px] font-medium"
                            style={{
                              backgroundColor:
                                r.stars === 5
                                  ? "var(--star-soft)"
                                  : r.stars === 4
                                    ? "rgba(147,51,234,0.12)"
                                    : "var(--bg-elevated)",
                              color:
                                r.stars === 5
                                  ? "var(--star)"
                                  : r.stars === 4
                                    ? "#9333EA"
                                    : "var(--text-muted)",
                            }}
                          >
                            {r.stars}★
                          </span>
                        </td>
                        <td className="py-2 px-3 text-[var(--text-secondary)]">
                          {r.poolName}
                        </td>
                        <td className="py-2 px-4 text-right text-[12px] text-[var(--text-muted)]">
                          {r.source === "ocr-scan" ? "翻页采集" : "导入"}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>

              {/* Pagination */}
              {totalPages > 1 && (
                <div className="px-4 py-2.5 border-t border-[var(--border-subtle)] flex items-center justify-between text-xs text-[var(--text-secondary)] tabular">
                  <span>
                    第 {page} / {totalPages} 页
                  </span>
                  <div className="flex items-center gap-1.5">
                    <button
                      type="button"
                      disabled={page <= 1}
                      onClick={() => setPage((p) => Math.max(1, p - 1))}
                      className="h-7 px-2.5 rounded border border-[var(--border-subtle)] disabled:opacity-40 cursor-pointer hover:bg-[var(--bg-hover)]"
                    >
                      上一页
                    </button>
                    <button
                      type="button"
                      disabled={page >= totalPages}
                      onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
                      className="h-7 px-2.5 rounded border border-[var(--border-subtle)] disabled:opacity-40 cursor-pointer hover:bg-[var(--bg-hover)]"
                    >
                      下一页
                    </button>
                  </div>
                </div>
              )}
            </section>
          </>
        )}
      </div>
    </div>
  );
}

function MetricTile({
  label,
  value,
  sub,
  accent,
}: {
  label: string;
  value: string;
  sub: string;
  accent?: "star";
}) {
  return (
    <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-panel)] px-4 py-3.5">
      <div className="text-[12px] text-[var(--text-muted)]">{label}</div>
      <div
        className="mt-1 text-[22px] font-bold tabular"
        style={{ color: accent === "star" ? "var(--star)" : "var(--text-primary)" }}
      >
        {value}
      </div>
      <div className="mt-0.5 text-[12px] text-[var(--text-secondary)] tabular">{sub}</div>
    </div>
  );
}
