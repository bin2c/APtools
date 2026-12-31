import { invoke } from "@tauri-apps/api/core";
import { listen, type UnlistenFn } from "@tauri-apps/api/event";
import type {
  AutomationCapabilities,
  AutomationEventPayload,
  AutomationRegion,
  AutomationRoute,
  AutomationSessionInfo,
  AutomationStartRequest,
  RecorderAction,
  RouteWaypoint,
  RoutesFile,
} from "@/types/automation";
import { normalizeRoutesFile } from "@/modules/automation/routeV2Codec";

const ROUTE_STORAGE_KEY = "aptools.automation.routes.v1";

function isTauriRuntime(): boolean {
  return typeof window !== "undefined" && "__TAURI_INTERNALS__" in window;
}

function previewCapabilities(): AutomationCapabilities {
  return {
    env: {
      osLabel: "当前设备（界面预览）",
      edition: "",
      build: 0,
      isAdmin: false,
      screenWidth: typeof window !== "undefined" ? window.screen.width : 1920,
      screenHeight: typeof window !== "undefined" ? window.screen.height : 1080,
      dpiScale: typeof window !== "undefined" ? window.devicePixelRatio || 1 : 1,
      virtualDisplay: false,
      virtualDevices: [],
      monitorCount: 1,
    },
    l1Available: false,
    l1Source: "界面预览模式未连接实机探针",
    l2Supported: false,
    l3Eligible: false,
    l3Reason: "界面预览模式不启动后台任务",
    levels: [
      { level: "L0", available: true, label: "前台托管", reason: "全版本 Windows 保底，无需管理员" },
      { level: "L1", available: false, label: "窗口软后台", reason: "需要实机探针确认" },
      { level: "L2", available: false, label: "独立桌面", reason: "界面预览模式不可用" },
      { level: "L3", available: false, label: "独立子会话", reason: "界面预览模式不可用" },
    ],
    recommendedLevel: "L0",
  };
}

function scanRoutesToFile(scan: Record<string, unknown>): RoutesFile {
  const presets = (scan.presets ?? {}) as Record<string, { region?: string; drawings?: Array<{ points?: number[][] }> }>;
  const routes: AutomationRoute[] = [];
  let seq = 0;
  for (const [name, preset] of Object.entries(presets)) {
    const region = (preset.region === "fls" || preset.region === "xll" ? preset.region : "xysg") as AutomationRegion;
    for (const drawing of preset.drawings ?? []) {
      const waypoints: RouteWaypoint[] = (drawing.points ?? [])
        .filter((point) => Array.isArray(point) && point.length >= 2)
        .map((point) => ({ x: Math.min(8192, Math.max(0, Number(point[0]) || 0)), y: Math.min(8192, Math.max(0, Number(point[1]) || 0)) }));
      if (waypoints.length < 2) continue;
      seq += 1;
      routes.push({
        id: `${region}_preview_${String(seq).padStart(2, "0")}`,
        name: `${name} #${(preset.drawings ?? []).indexOf(drawing) + 1}`,
        region,
        loop: name.includes("极简"),
        waypoints,
      });
    }
  }
  return { version: 1, canvas: 8192, routes };
}

export class AutomationBridge {
  async getCapabilities(): Promise<AutomationCapabilities> {
    if (isTauriRuntime()) return invoke<AutomationCapabilities>("automation_capabilities");
    return previewCapabilities();
  }

  async refreshCapabilities(): Promise<AutomationCapabilities> {
    if (isTauriRuntime()) return invoke<AutomationCapabilities>("automation_capabilities_refresh");
    return previewCapabilities();
  }

  async listSessions(): Promise<AutomationSessionInfo[]> {
    if (isTauriRuntime()) return invoke<AutomationSessionInfo[]>("automation_list_sessions");
    return [];
  }

  async start(request: AutomationStartRequest): Promise<AutomationSessionInfo> {
    if (!isTauriRuntime()) throw new Error("当前为界面预览，无法启动自动化任务");
    if (typeof sessionStorage !== "undefined" && sessionStorage.getItem("aptools.cloud.enabled") === "1") {
      if (request.task === "record") throw new Error("云游戏未开放录制，请先关闭云游戏任务模式");
      request = { ...request, inputBackend: "cloud", hwnd: undefined };
    }
    return invoke<AutomationSessionInfo>("automation_start", { request });
  }

  async stop(id: string): Promise<AutomationSessionInfo> {
    return invoke<AutomationSessionInfo>("automation_stop", { id });
  }

  async emergencyStop(): Promise<number> {
    if (!isTauriRuntime()) return 0;
    return invoke<number>("automation_emergency_stop");
  }

  async takeover(id: string): Promise<AutomationSessionInfo> {
    return invoke<AutomationSessionInfo>("automation_takeover", { id });
  }

  async resume(id: string): Promise<AutomationSessionInfo> {
    return invoke<AutomationSessionInfo>("automation_resume", { id });
  }

  async setFps(id: string, fps: number): Promise<void> {
    return invoke<void>("automation_set_fps", { id, fps });
  }

  async pipFrame(id: string): Promise<string | null> {
    if (!isTauriRuntime()) return null;
    return invoke<string | null>("automation_pip_frame", { id });
  }

  async getRoutes(): Promise<RoutesFile> {
    if (isTauriRuntime()) {
      const raw = await invoke<unknown>("automation_get_routes");
      return normalizeRoutesFile(raw);
    }
    try {
      const saved = window.localStorage.getItem(ROUTE_STORAGE_KEY);
      if (saved) {
        const parsed = JSON.parse(saved) as RoutesFile;
        if (parsed && parsed.version === 1 && parsed.canvas === 8192 && Array.isArray(parsed.routes)) return normalizeRoutesFile(parsed);
      }
    } catch {
      // Ignore broken local preview storage.
    }
    try {
      const response = await fetch("/map-assets/scan-routes.json");
      if (response.ok) return normalizeRoutesFile(scanRoutesToFile((await response.json()) as Record<string, unknown>));
    } catch {
      // Fall through to an empty editable plan.
    }
    return { version: 1, canvas: 8192, routes: [] };
  }

  async recordCommand(id: string, action: RecorderAction, payload?: Record<string, unknown>): Promise<boolean> {
    if (!isTauriRuntime()) throw new Error("当前为界面预览，无法录制路线");
    return invoke<boolean>("automation_record_command", { id, action, payload: payload ?? null });
  }

  async saveRoutes(routes: RoutesFile): Promise<void> {
    if (isTauriRuntime()) {
      await invoke<void>("automation_save_routes", { routes });
      return;
    }
    window.localStorage.setItem(ROUTE_STORAGE_KEY, JSON.stringify(routes));
  }

  async subscribe(callback: (payload: AutomationEventPayload) => void): Promise<UnlistenFn> {
    if (!isTauriRuntime()) return () => undefined;
    return listen<AutomationEventPayload>("automation-session-event", (event) => callback(event.payload));
  }
}

export const automationBridge = new AutomationBridge();
