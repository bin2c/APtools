import { invoke } from "@tauri-apps/api/core";
import { listen, type UnlistenFn } from "@tauri-apps/api/event";
import { isTauriRuntime } from "@/services/nativeBridge";
import type { StarCalendarSnapshot, StarMapMarker, StarSnapshotDirInfo } from "@/types/app";

export interface StarFalsePositiveSummary {
  count: number;
  regions: string[];
}

export interface StarFalsePositiveReportResult {
  ruleCount: number;
  removedSnapshotId: number;
  gameDay: string;
  region: string;
  reinforcedMapZone: boolean;
  reinforcedScreenZone: boolean;
}

export interface StarSnapshotStorageStats {
  fileCount: number;
  totalBytes: number;
}

export interface StarSnapshotCleanupResult {
  removedRecords: number;
  removedFiles: number;
  freedBytes: number;
}

export type StarSnapshotCleanupMode = "single" | "day" | "older_than_days" | "all";

export const starSnapshotBridge = {
  async listStarMapMarkers(gameDay?: string | null): Promise<StarMapMarker[]> {
    if (!isTauriRuntime()) return [];
    return invoke<StarMapMarker[]>("list_star_map_markers", { gameDay: gameDay || null });
  },

  async clearStarMapMarkers(gameDay?: string | null): Promise<number> {
    if (!isTauriRuntime()) return 0;
    return invoke<number>("clear_star_map_markers", { gameDay: gameDay || null });
  },

  async deleteStarMapMarker(markerId: number): Promise<boolean> {
    if (!isTauriRuntime()) return false;
    return invoke<boolean>("delete_star_map_marker", { markerId });
  },

  async restoreStarMapMarkers(markers: StarMapMarker[]): Promise<number> {
    if (!isTauriRuntime() || markers.length === 0) return 0;
    return invoke<number>("restore_star_map_markers", { markers });
  },

  async getStarAutoRecord(): Promise<boolean> {
    if (!isTauriRuntime()) return true;
    return invoke<boolean>("get_star_auto_record");
  },

  async setStarAutoRecord(enabled: boolean): Promise<boolean> {
    if (!isTauriRuntime()) return enabled;
    return invoke<boolean>("set_star_auto_record", { enabled });
  },

  async subscribeAutoRecordChanged(handler: (enabled: boolean) => void): Promise<UnlistenFn> {
    if (!isTauriRuntime()) return () => {};
    return listen<{ enabled: boolean }>("star-auto-record-changed", (ev) => {
      if (typeof ev.payload?.enabled === "boolean") handler(ev.payload.enabled);
    });
  },

  async listStarCalendarSnapshots(gameDay?: string | null): Promise<StarCalendarSnapshot[]> {
    if (!isTauriRuntime()) return [];
    return invoke<StarCalendarSnapshot[]>("list_star_calendar_snapshots", {
      gameDay: gameDay || null,
    });
  },

  async readStarSnapshotDataUrl(filePath: string): Promise<string> {
    if (!isTauriRuntime()) return "";
    return invoke<string>("read_star_snapshot_data_url", { filePath });
  },

  async readStarPreview(filePath: string): Promise<string> {
    if (/_evidence\.png$/i.test(filePath)) {
      try {
        const url = await starSnapshotBridge.readStarSnapshotDataUrl(filePath.replace(/\.png$/i, ".thumb.png"));
        if (url) return url;
      } catch { /* Older snapshots have only one image. */ }
    }
    return starSnapshotBridge.readStarSnapshotDataUrl(filePath);
  },

  async openStarSnapshotsDir(): Promise<string> {
    if (!isTauriRuntime()) return "";
    return invoke<string>("open_star_snapshots_dir");
  },

  async getStarSnapshotDir(): Promise<StarSnapshotDirInfo | null> {
    if (!isTauriRuntime()) return null;
    return invoke<StarSnapshotDirInfo>("get_star_snapshot_dir");
  },

  async setStarSnapshotDir(dirPath: string | null): Promise<StarSnapshotDirInfo | null> {
    if (!isTauriRuntime()) return null;
    return invoke<StarSnapshotDirInfo>("set_star_snapshot_dir", { dirPath });
  },

  async pickStarSnapshotDir(): Promise<StarSnapshotDirInfo | null> {
    if (!isTauriRuntime()) return null;
    return invoke<StarSnapshotDirInfo | null>("pick_star_snapshot_dir");
  },

  async subscribeMarkersUpdated(handler: () => void): Promise<UnlistenFn> {
    if (!isTauriRuntime()) return () => {};
    return listen("star-map-markers-updated", () => handler());
  },

  async subscribeSnapshotsUpdated(handler: () => void): Promise<UnlistenFn> {
    if (!isTauriRuntime()) return () => {};
    return listen("star-calendar-snapshots-updated", () => handler());
  },

  async reportFalsePositive(snapshotId: number): Promise<StarFalsePositiveReportResult> {
    if (!isTauriRuntime()) {
      return {
        ruleCount: 1,
        removedSnapshotId: snapshotId,
        gameDay: "",
        region: "",
        reinforcedMapZone: false,
        reinforcedScreenZone: false,
      };
    }
    return invoke<StarFalsePositiveReportResult>("report_star_false_positive", { snapshotId });
  },

  async getFalsePositiveSummary(): Promise<StarFalsePositiveSummary> {
    if (!isTauriRuntime()) return { count: 0, regions: [] };
    return invoke<StarFalsePositiveSummary>("get_star_false_positive_summary");
  },

  async clearFalsePositives(): Promise<number> {
    if (!isTauriRuntime()) return 0;
    return invoke<number>("clear_star_false_positives");
  },

  async getSnapshotStorageStats(): Promise<StarSnapshotStorageStats> {
    if (!isTauriRuntime()) return { fileCount: 0, totalBytes: 0 };
    return invoke<StarSnapshotStorageStats>("get_star_snapshot_storage_stats");
  },

  async cleanupSnapshots(options: {
    mode: StarSnapshotCleanupMode;
    gameDay?: string;
    keepDays?: number;
    snapshotId?: number;
  }): Promise<StarSnapshotCleanupResult> {
    if (!isTauriRuntime()) {
      return { removedRecords: 0, removedFiles: 0, freedBytes: 0 };
    }
    return invoke<StarSnapshotCleanupResult>("cleanup_star_calendar_snapshots", {
      mode: options.mode,
      gameDay: options.gameDay ?? null,
      keepDays: options.keepDays ?? null,
      snapshotId: options.snapshotId ?? null,
    });
  },
};
