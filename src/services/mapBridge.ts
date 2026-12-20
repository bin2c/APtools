import { invoke } from "@tauri-apps/api/core";
import { listen, type UnlistenFn } from "@tauri-apps/api/event";
import { openPath } from "@tauri-apps/plugin-opener";
import { isTauriRuntime } from "@/services/nativeBridge";
import type {
  CoverageStroke,
  CustomRouteMap,
  ExportMapResult,
  LivePositionSnapshot,
  MapCoverageData,
  MapOverlayPayload,
  MapOverlayState,
  RegionId,
} from "@/types/map";
import { getGameDayBjt } from "@/utils/gameTime";

const CUSTOM_MAPS_KEY = "aptools.custom_route_maps.v1";
const COVERAGE_KEY_PREFIX = "aptools.coverage.v1.";

const EMPTY_LIVE_POSITION: LivePositionSnapshot = {
  running: false,
  state: "idle",
  message: "未开启坐标同步",
  captureMode: "",
  region: null,
  x: null,
  y: null,
  heading: null,
  confidence: null,
  sampledAt: null,
};

export const mapBridge = {
  async startLiveTracker(): Promise<LivePositionSnapshot> {
    if (isTauriRuntime()) {
      return invoke<LivePositionSnapshot>("start_live_tracker");
    }
    return {
      running: true,
      state: "waiting",
      message: "浏览器预览模式：可点击「模拟走图」体验坐标同步与跟随",
      captureMode: "Browser Preview",
      region: null,
      x: null,
      y: null,
      heading: null,
      confidence: null,
      sampledAt: Date.now() / 1000,
    };
  },

  async stopLiveTracker(): Promise<LivePositionSnapshot> {
    if (isTauriRuntime()) {
      return invoke<LivePositionSnapshot>("stop_live_tracker");
    }
    return { ...EMPTY_LIVE_POSITION };
  },

  async getLivePosition(): Promise<LivePositionSnapshot> {
    if (isTauriRuntime()) {
      return invoke<LivePositionSnapshot>("get_live_position");
    }
    return { ...EMPTY_LIVE_POSITION };
  },

  async subscribeLivePosition(
    handler: (snap: LivePositionSnapshot) => void,
  ): Promise<UnlistenFn> {
    if (isTauriRuntime()) {
      return listen<LivePositionSnapshot>("live-position-update", (event) => {
        handler(event.payload);
      });
    }
    return () => {};
  },

  async setMapOverlayEnabled(enabled: boolean): Promise<MapOverlayState> {
    if (isTauriRuntime()) {
      return invoke<MapOverlayState>("set_map_overlay_enabled", { enabled });
    }
    return { enabled, data: {} };
  },

  async updateMapOverlayData(payload: MapOverlayPayload): Promise<void> {
    if (isTauriRuntime()) {
      await invoke("update_map_overlay_data", { payload });
    }
  },

  async getMapOverlayState(): Promise<MapOverlayState> {
    if (isTauriRuntime()) {
      return invoke<MapOverlayState>("get_map_overlay_state");
    }
    return { enabled: false, data: {} };
  },

  async subscribeMapOverlayData(
    handler: (payload: MapOverlayPayload) => void,
  ): Promise<UnlistenFn> {
    if (isTauriRuntime()) {
      return listen<MapOverlayPayload>("map-overlay-data", (event) => {
        handler(event.payload);
      });
    }
    return () => {};
  },

  async listCustomRouteMaps(): Promise<CustomRouteMap[]> {
    if (isTauriRuntime()) {
      return invoke<CustomRouteMap[]>("list_custom_route_maps");
    }
    try {
      const raw = localStorage.getItem(CUSTOM_MAPS_KEY);
      return raw ? (JSON.parse(raw) as CustomRouteMap[]) : [];
    } catch {
      return [];
    }
  },

  async saveCustomRouteMap(map: CustomRouteMap): Promise<CustomRouteMap[]> {
    if (isTauriRuntime()) {
      return invoke<CustomRouteMap[]>("save_custom_route_map", { map });
    }
    const list = await this.listCustomRouteMaps();
    const stamped = { ...map, updatedAt: new Date().toISOString() };
    const idx = list.findIndex((item) => item.id === map.id);
    const next = idx >= 0 ? list.map((it) => (it.id === map.id ? stamped : it)) : [stamped, ...list];
    localStorage.setItem(CUSTOM_MAPS_KEY, JSON.stringify(next));
    return next;
  },

  async renameCustomRouteMap(id: string, name: string): Promise<CustomRouteMap[]> {
    if (isTauriRuntime()) {
      return invoke<CustomRouteMap[]>("rename_custom_route_map", { id, name });
    }
    const list = await this.listCustomRouteMaps();
    const next = list.map((it) =>
      it.id === id ? { ...it, name, updatedAt: new Date().toISOString() } : it,
    );
    localStorage.setItem(CUSTOM_MAPS_KEY, JSON.stringify(next));
    return next;
  },

  async deleteCustomRouteMap(id: string): Promise<CustomRouteMap[]> {
    if (isTauriRuntime()) {
      return invoke<CustomRouteMap[]>("delete_custom_route_map", { id });
    }
    const list = await this.listCustomRouteMaps();
    const next = list.filter((it) => it.id !== id);
    localStorage.setItem(CUSTOM_MAPS_KEY, JSON.stringify(next));
    return next;
  },

  async subscribeCoverageDayChanged(handler: () => void): Promise<UnlistenFn> {
    if (isTauriRuntime()) return listen("map-coverage-day-changed", () => handler());
    let day = getGameDayBjt(Date.now());
    const timer = window.setInterval(() => {
      const current = getGameDayBjt(Date.now());
      if (current === day) return;
      day = current;
      handler();
    }, 2000);
    return () => window.clearInterval(timer);
  },

  async loadMapCoverage(region: RegionId): Promise<MapCoverageData> {
    if (isTauriRuntime()) {
      return invoke<MapCoverageData>("load_map_coverage", { region });
    }
    const today = getGameDayBjt(Date.now());
    try {
      const raw = localStorage.getItem(COVERAGE_KEY_PREFIX + region);
      if (raw) {
        const parsed = JSON.parse(raw) as MapCoverageData;
        if (parsed.gameDay === today) return parsed;
        return { region, gameDay: today, mountRadius: parsed.mountRadius ?? 55, strokes: [] };
      }
    } catch {
      // ignore corrupt cache
    }
    return { region, gameDay: today, mountRadius: 55, strokes: [] };
  },

  async saveMapCoverage(
    region: RegionId,
    mountRadius: number,
    strokes: CoverageStroke[],
    gameDay: string,
  ): Promise<void> {
    if (isTauriRuntime()) {
      await invoke("save_map_coverage", { region, mountRadius, strokes, gameDay });
      return;
    }
    if (gameDay !== getGameDayBjt(Date.now())) return;
    const data: MapCoverageData = {
      region,
      gameDay,
      mountRadius,
      strokes,
    };
    localStorage.setItem(COVERAGE_KEY_PREFIX + region, JSON.stringify(data));
  },

  async clearMapCoverage(region: RegionId): Promise<void> {
    if (isTauriRuntime()) {
      await invoke("clear_map_coverage", { region });
      return;
    }
    const current = await this.loadMapCoverage(region);
    await this.saveMapCoverage(region, current.mountRadius, [], current.gameDay);
  },

  async exportMapBundle(
    baseName: string,
    pngDataUrl: string,
    routesJson: string | null,
  ): Promise<ExportMapResult> {
    if (isTauriRuntime()) {
      return invoke<ExportMapResult>("export_map_bundle", {
        baseName,
        pngBase64: pngDataUrl,
        routesJson,
      });
    }
    // Browser preview fallback: trigger immediate download
    const a = document.createElement("a");
    a.href = pngDataUrl;
    a.download = `${baseName}.png`;
    a.click();
    return {
      pngPath: `${baseName}.png`,
      jsonPath: routesJson ? `${baseName}-routes.json` : null,
      exportDir: "浏览器默认下载目录",
    };
  },

  async openExportDir(dirPath: string): Promise<void> {
    if (isTauriRuntime() && dirPath) {
      await openPath(dirPath);
    }
  },
};
