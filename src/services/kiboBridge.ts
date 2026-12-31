import { invoke } from "@tauri-apps/api/core";
import { listen, type UnlistenFn } from "@tauri-apps/api/event";
import {
  isTauriRuntime,
  readBrowserUidItem,
  writeBrowserUidItem,
} from "@/services/nativeBridge";
import {
  DEFAULT_SKILL_CAST_TARGET,
  DEFAULT_STAR_BOND_TARGET,
  type KiboCodexScanStatus,
  type KiboProgressEntry,
} from "@/types/kibo";

const STORAGE_KEY = "aptools.kibo_progress.v3";

function readBrowserProgress(): KiboProgressEntry[] {
  try {
    const raw = readBrowserUidItem(STORAGE_KEY);
    return raw ? (JSON.parse(raw) as KiboProgressEntry[]) : [];
  } catch {
    return [];
  }
}

function writeBrowserProgress(entries: KiboProgressEntry[]): void {
  writeBrowserUidItem(STORAGE_KEY, JSON.stringify(entries));
}

function normalizeEntry(entry: KiboProgressEntry): KiboProgressEntry {
  const starTarget = Math.max(1, Math.floor(entry.starBondTarget ?? DEFAULT_STAR_BOND_TARGET));
  const starCount = Math.max(0, Math.min(starTarget, Math.floor(entry.starBondCount ?? 0)));
  return {
    ...entry,
    skillCasts: Math.max(0, Math.floor(entry.skillCasts)),
    targetCasts: Math.max(1, Math.floor(entry.targetCasts || DEFAULT_SKILL_CAST_TARGET)),
    skillMissionTarget: Math.max(1, Math.floor(entry.skillMissionTarget ?? entry.targetCasts ?? DEFAULT_SKILL_CAST_TARGET)),
    starBondCount: starCount,
    starBondTarget: starTarget,
    levelCurrent: Math.max(0, Math.floor(entry.levelCurrent ?? 0)),
    levelTarget: Math.max(0, Math.floor(entry.levelTarget ?? 0)),
    potentialCount: Math.max(0, Math.floor(entry.potentialCount ?? 0)),
    potentialTarget: Math.max(0, Math.floor(entry.potentialTarget ?? 0)),
    potentialRank: (entry.potentialRank ?? "").trim(),
    unlocked: entry.unlocked ?? true,
    updatedAt: new Date().toISOString(),
  };
}

export const kiboBridge = {
  async listProgress(): Promise<KiboProgressEntry[]> {
    if (isTauriRuntime()) {
      return invoke<KiboProgressEntry[]>("list_kibo_progress");
    }
    return readBrowserProgress();
  },

  async upsertProgress(entry: KiboProgressEntry): Promise<KiboProgressEntry[]> {
    const normalized = normalizeEntry(entry);
    if (isTauriRuntime()) {
      return invoke<KiboProgressEntry[]>("upsert_kibo_progress", { entry: normalized });
    }
    const list = readBrowserProgress();
    const idx = list.findIndex((i) => i.kiboId === normalized.kiboId);
    const next = idx >= 0
      ? list.map((i) => (i.kiboId === normalized.kiboId ? normalized : i))
      : [...list, normalized];
    writeBrowserProgress(next);
    return next;
  },

  async batchUpsertProgress(entries: KiboProgressEntry[]): Promise<KiboProgressEntry[]> {
    const normalized = entries.map(normalizeEntry);
    if (isTauriRuntime()) {
      return invoke<KiboProgressEntry[]>("batch_upsert_kibo_progress", { entries: normalized });
    }
    const map = new Map(readBrowserProgress().map((e) => [e.kiboId, e]));
    for (const entry of normalized) {
      map.set(entry.kiboId, entry);
    }
    const next = Array.from(map.values());
    writeBrowserProgress(next);
    return next;
  },

  async exportBackup(jsonContent: string): Promise<string> {
    if (isTauriRuntime()) {
      return invoke<string>("export_kibo_progress_backup", { jsonContent });
    }
    const blob = new Blob([jsonContent], { type: "application/json;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = "APtools_kibo_skill_progress.json";
    a.click();
    URL.revokeObjectURL(url);
    return "APtools_kibo_skill_progress.json";
  },

  async startCodexScan(
    mode: "resume" | "enter_and_scan" | "current_view" | "update_scan" = "enter_and_scan",
    hwnd?: number | null,
    maxCards = 260,
  ): Promise<KiboCodexScanStatus> {
    if (isTauriRuntime()) {
      if (typeof sessionStorage !== "undefined" && sessionStorage.getItem("aptools.cloud.enabled") === "1") {
        throw new Error("此任务尚未适配云游戏，已阻止本地输入。请先在云游戏页恢复本地任务。");
      }
      return invoke<KiboCodexScanStatus>("start_kibo_codex_scan", {
        hwnd: hwnd ?? null,
        mode,
        maxCards,
      });
    }
    return {
      running: false,
      state: "idle",
      scanned: 0,
      message: "网页预览模式不支持实时抓屏扫描，请在桌面客户端中运行",
    };
  },

  async stopCodexScan(): Promise<KiboCodexScanStatus> {
    if (isTauriRuntime()) {
      return invoke<KiboCodexScanStatus>("stop_kibo_codex_scan");
    }
    return { running: false, state: "stopped", scanned: 0, message: "已停止" };
  },

  async getCodexScanStatus(): Promise<KiboCodexScanStatus> {
    if (isTauriRuntime()) {
      return invoke<KiboCodexScanStatus>("get_kibo_codex_scan_status");
    }
    return { running: false, state: "idle", scanned: 0, message: "待命" };
  },

  async subscribeCodexScanProgress(
    callback: (status: KiboCodexScanStatus) => void,
  ): Promise<UnlistenFn> {
    if (isTauriRuntime()) {
      return listen<KiboCodexScanStatus>("kibo-codex-scan-progress", (e) => callback(e.payload));
    }
    return () => {};
  },
};
