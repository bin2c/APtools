export type AutomationRegion = "xysg" | "fls" | "xll";

export interface RouteWaypoint {
  x: number;
  y: number;
}

export type RouteMode = "walk" | "mount" | "fly";

export type RouteAction = "move" | "scan_only" | "scan_and_fight" | "collect" | "boss_engage";

export type RouteKind = "shiny" | "boss" | "route";

export type AltitudeKind = "takeoff" | "climb" | "descend" | "land";

export interface AltitudeEvent {
  kind: AltitudeKind;
  x: number;
  y: number;
  atWaypoint?: number;
  endWaypoint?: number;
  endScene?: string;
  duration?: number;
}

export interface RouteSegment {
  index: number;
  mode: RouteMode;
  action: RouteAction;
  waypoints: RouteWaypoint[];
  altitudeEvents: AltitudeEvent[];
  scanDirs?: number;
  timeoutSec?: number;
  teleportId?: string | null;
  jumpWaypoints?: number[];
}

export interface TeleportMacroStep {
  kind: "key" | "click" | "drag";
  key?: string;
  x?: number;
  y?: number;
  x1?: number;
  y1?: number;
  x2?: number;
  y2?: number;
  waitSec?: number;
}

export interface AutomationRoute {
  id: string;
  name: string;
  region: AutomationRegion;
  loop?: boolean;
  type?: RouteKind;
  startTeleportId?: string | null;
  startTeleportSteps?: TeleportMacroStep[];
  /** Flattened point list used by the preview map; always present after normalization. */
  waypoints: RouteWaypoint[];
  /** Present for segmented routes; absent means the legacy single walk/move route. */
  segments?: RouteSegment[];
}

export interface RoutesFile {
  version: 1;
  canvas: 8192;
  routes: AutomationRoute[];
}

export interface AutomationEnvInfo {
  osLabel: string;
  edition: string;
  build: number;
  isAdmin: boolean;
  screenWidth: number;
  screenHeight: number;
  dpiScale: number;
  virtualDisplay: boolean;
  virtualDevices: string[];
  monitorCount: number;
}

export interface AutomationLevelCapability {
  level: "L0" | "L1" | "L2" | "L3" | string;
  available: boolean;
  label: string;
  reason: string;
}

export interface AutomationCapabilities {
  env: AutomationEnvInfo;
  l1Available: boolean;
  l1Source: string;
  l2Supported: boolean;
  l3Eligible: boolean;
  l3Reason: string;
  levels: AutomationLevelCapability[];
  recommendedLevel: "L0" | "L1" | "L2" | "L3" | string;
}

export type AutomationSessionState =
  | "starting"
  | "running"
  | "paused"
  | "manual"
  | "stopping"
  | "stopped"
  | "finished"
  | "crashed"
  | "recovering"
  | "error";

export interface AutomationSessionInfo {
  id: string;
  task: "route" | "boss" | "shiny" | string;
  state: AutomationSessionState | string;
  level: string;
  requestedLevel: string;
  pid: number | null;
  helperPid: number | null;
  hwnd: number | null;
  desktopName: string | null;
  pipeName: string | null;
  createdAtMs: number;
  updatedAtMs: number;
  restartCount: number;
  lastStatus: Record<string, unknown> | null;
  lastCheckpoint: Record<string, unknown> | null;
  error: string | null;
  fallbackReason: string | null;
}

export interface AutomationStartRequest {
  task: "route" | "boss" | "shiny" | "survey" | "eggs" | "record";
  routeId?: string;
  eggOptions?: string;
  queue?: string;
  classSlots?: string;
  maxRounds?: number;
  timeout?: number;
  level?: string;
  hwnd?: number;
  inputBackend?: "foreground" | "background" | "cloud";
  sendMessage?: boolean;
  pauseQueueOnShiny?: boolean;
  shinyMode?: "fast" | "clear";
  ignoreShiny?: boolean;
  mountMode?: "walk" | "mount" | "fly";
  startTeleportId?: string;
  autoSwitchTeam?: boolean;
  freshStart?: boolean;
  routeName?: string;
  routeType?: RouteKind;
  region?: AutomationRegion;
}

export type RecorderAction =
  | "start_segment"
  | "finish_segment"
  | "split_segment"
  | "set_preview"
  | "sync_segments"
  | "detect_origin"
  | "preview_segment"
  | "cancel_preview"
  | "rerecord_segment"
  | "cancel_segment"
  | "record_altitude"
  | "start_teleport"
  | "finish_teleport"
  | "clear_teleport"
  | "build_route"
  | "export_boss_preset"
  | "get_state";

export interface RecorderEventPayload {
  quality?: { accepted: number; rejected: number; lostCount: number; maxLostSec: number };
  type?: string;
  event?: string;
  segment?: RouteSegment;
  route?: Record<string, unknown>;
  segments?: RouteSegment[];
  active?: boolean;
  rerecord?: boolean;
  replace_index?: number | null;
  mode?: string;
  action?: string;
  ok?: boolean;
  x?: number;
  y?: number;
  points?: number;
  distance?: number;
  lostCount?: number;
  teleportId?: string;
  teleportName?: string;
  message?: string;
  routeId?: string;
  routeName?: string;
  existing?: boolean;
  presetKey?: string;
  bossName?: string;
  path?: string;
  registered?: boolean;
}

export interface AutomationEventPayload {
  type: "session" | "message" | string;
  session?: AutomationSessionInfo;
  sessionId?: string;
  messageType?: string;
  message?: Record<string, unknown>;
}
