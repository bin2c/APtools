import { compareChronological } from "@/utils/gachaAnalyzer";
import { invoke } from "@tauri-apps/api/core";
import { listen, type UnlistenFn } from "@tauri-apps/api/event";
import { isTauriRuntime } from "@/services/nativeBridge";
import type {
  GachaAccountSummary,
  GachaHelperInfo,
  GachaImportResult,
  GachaOcrStatus,
  GachaRecord,
  LocalBackupFile,
} from "@/types/gacha";

const STORAGE_PREFIX = "aptools.gacha.v2.";

const DEFAULT_OCR_STATUS: GachaOcrStatus = {
  running: false,
  state: "idle",
  page: 0,
  collected: 0,
  message: "未开启通道 2 自动采集",
};

function readBrowserStore(uid: string): GachaRecord[] {
  try {
    const raw = localStorage.getItem(STORAGE_PREFIX + uid);
    return raw ? (JSON.parse(raw) as GachaRecord[]) : [];
  } catch {
    return [];
  }
}

function listBrowserUids(): string[] {
  const uids: string[] = [];
  for (let i = 0; i < localStorage.length; i++) {
    const k = localStorage.key(i);
    if (k && k.startsWith(STORAGE_PREFIX)) {
      uids.push(k.slice(STORAGE_PREFIX.length));
    }
  }
  return uids;
}

export const gachaBridge = {
  async listAccounts(): Promise<GachaAccountSummary[]> {
    if (isTauriRuntime()) {
      return invoke<GachaAccountSummary[]>("list_gacha_accounts");
    }
    return listBrowserUids().map((uid) => {
      const recs = readBrowserStore(uid);
      const fiveCount = recs.filter((r) => r.stars === 5).length;
      const latest = recs.reduce<string | null>(
        (acc, r) => (!acc || r.displayTimeUtc8 > acc ? r.displayTimeUtc8 : acc),
        null,
      );
      return { uid, totalCount: recs.length, fiveStarCount: fiveCount, latestTimeUtc8: latest };
    });
  },

  async loadRecords(uid: string): Promise<GachaRecord[]> {
    if (isTauriRuntime()) {
      return invoke<GachaRecord[]>("load_gacha_records", { uid });
    }
    return readBrowserStore(uid).sort(compareChronological);
  },

  async importRecords(records: GachaRecord[]): Promise<GachaImportResult> {
    if (isTauriRuntime()) {
      return invoke<GachaImportResult>("import_gacha_records", { records });
    }
    if (records.length === 0) {
      return { uid: "", inserted: 0, skipped: 0, totalInAccount: 0 };
    }
    const uid = records[0].uid;
    const existing = readBrowserStore(uid);
    const seen = new Set(existing.map((r) => `${r.recordId}:${r.rewardIndex}`));
    let inserted = 0;
    let skipped = 0;
    const merged = [...existing];
    for (const r of records) {
      const key = `${r.recordId}:${r.rewardIndex}`;
      if (seen.has(key)) {
        skipped += 1;
      } else {
        seen.add(key);
        merged.push(r);
        inserted += 1;
      }
    }
    localStorage.setItem(STORAGE_PREFIX + uid, JSON.stringify(merged));
    return { uid, inserted, skipped, totalInAccount: merged.length };
  },

  async deleteAccount(uid: string): Promise<void> {
    if (isTauriRuntime()) {
      await invoke("delete_gacha_account", { uid });
      return;
    }
    localStorage.removeItem(STORAGE_PREFIX + uid);
  },

  async scanLocalHelperBackups(): Promise<LocalBackupFile[]> {
    if (isTauriRuntime()) {
      return invoke<LocalBackupFile[]>("scan_local_helper_backups");
    }
    return [];
  },

  async readLocalHelperBackup(fileName: string): Promise<string> {
    if (isTauriRuntime()) {
      return invoke<string>("read_local_helper_backup", { fileName });
    }
    throw new Error("仅桌面端支持直接扫描本地备份目录");
  },

  async readGachaJsonFile(path: string): Promise<string> {
    if (isTauriRuntime()) {
      return invoke<string>("read_gacha_json_file", { path });
    }
    throw new Error("仅桌面端支持直接读取本地文件路径");
  },

  async findGachaHelper(): Promise<GachaHelperInfo> {
    if (isTauriRuntime()) {
      return invoke<GachaHelperInfo>("find_gacha_helper");
    }
    return { installed: false, exePath: "", backupDir: "" };
  },

  async launchGachaHelper(): Promise<string> {
    if (isTauriRuntime()) {
      return invoke<string>("launch_gacha_helper");
    }
    throw new Error("仅桌面端支持启动小助手");
  },

  async exportGachaBackup(uid: string, jsonContent: string): Promise<string> {
    if (isTauriRuntime()) {
      return invoke<string>("export_gacha_backup", { uid, jsonContent });
    }
    const blob = new Blob([jsonContent], { type: "application/json;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `APtools_gacha_${uid}.json`;
    a.click();
    URL.revokeObjectURL(url);
    return `APtools_gacha_${uid}.json`;
  },

  async startOcrScan(
    uid: string,
    gachaType: number,
    poolName: string,
    incremental = true,
  ): Promise<GachaOcrStatus> {
    if (isTauriRuntime()) {
      if (typeof sessionStorage !== "undefined" && sessionStorage.getItem("aptools.cloud.enabled") === "1") {
        throw new Error("此任务尚未适配云游戏，已阻止本地输入。请先在云游戏页恢复本地任务。");
      }
      return invoke<GachaOcrStatus>("start_gacha_ocr_scan", {
        uid,
        gachaType,
        poolName,
        incremental,
      });
    }
    return {
      running: false,
      state: "error",
      page: 0,
      collected: 0,
      message: "浏览器预览模式无法采集，请在桌面端使用自动翻页采集",
    };
  },

  async stopOcrScan(): Promise<GachaOcrStatus> {
    if (isTauriRuntime()) {
      return invoke<GachaOcrStatus>("stop_gacha_ocr_scan");
    }
    return { ...DEFAULT_OCR_STATUS };
  },

  async getOcrStatus(): Promise<GachaOcrStatus> {
    if (isTauriRuntime()) {
      return invoke<GachaOcrStatus>("get_gacha_ocr_status");
    }
    return { ...DEFAULT_OCR_STATUS };
  },

  async subscribeOcrProgress(
    handler: (status: GachaOcrStatus) => void,
  ): Promise<UnlistenFn> {
    if (isTauriRuntime()) {
      return listen<GachaOcrStatus>("gacha-ocr-progress", (e) => handler(e.payload));
    }
    return () => {};
  },
};
