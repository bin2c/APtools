import type {
  AutomationCapabilities,
  AutomationLevelCapability,
  AutomationRoute,
  AutomationSessionState,
  AutomationSessionInfo,
  RouteWaypoint,
  RoutesFile,
} from "@/types/automation";

export const CANVAS_SIZE = 8192;
export const MIN_WAYPOINTS = 2;
export const MAX_WAYPOINTS = 400;

export function clampToCanvas(value: number, canvas = CANVAS_SIZE): number {
  if (!Number.isFinite(value)) return 0;
  return Math.min(canvas, Math.max(0, Math.round(value * 10) / 10));
}

/** Convert a pointer position inside the rendered square map to 8192-map coordinates. */
export function clientToMap(
  clientX: number,
  clientY: number,
  rectLeft: number,
  rectTop: number,
  rectWidth: number,
  rectHeight: number,
  canvas = CANVAS_SIZE,
): RouteWaypoint {
  const x = rectWidth > 0 ? ((clientX - rectLeft) / rectWidth) * canvas : 0;
  const y = rectHeight > 0 ? ((clientY - rectTop) / rectHeight) * canvas : 0;
  return { x: clampToCanvas(x, canvas), y: clampToCanvas(y, canvas) };
}

export function mapToClient(point: RouteWaypoint, rectWidth: number, rectHeight: number, canvas = CANVAS_SIZE): { x: number; y: number } {
  return { x: (point.x / canvas) * rectWidth, y: (point.y / canvas) * rectHeight };
}

export function hitTestWaypoint(points: RouteWaypoint[], mapX: number, mapY: number, threshold: number): number {
  let bestIndex = -1;
  let bestDistance = Number.POSITIVE_INFINITY;
  points.forEach((point, index) => {
    const distance = Math.hypot(point.x - mapX, point.y - mapY);
    if (distance <= threshold && distance < bestDistance) {
      bestDistance = distance;
      bestIndex = index;
    }
  });
  return bestIndex;
}

export function addWaypoint(points: RouteWaypoint[], point: RouteWaypoint, canvas = CANVAS_SIZE): RouteWaypoint[] {
  if (points.length >= MAX_WAYPOINTS) return points;
  return [...points, { x: clampToCanvas(point.x, canvas), y: clampToCanvas(point.y, canvas) }];
}

export function moveWaypoint(points: RouteWaypoint[], index: number, point: RouteWaypoint, canvas = CANVAS_SIZE): RouteWaypoint[] {
  if (index < 0 || index >= points.length) return points;
  return points.map((item, i) => (i === index ? { x: clampToCanvas(point.x, canvas), y: clampToCanvas(point.y, canvas) } : item));
}

export function removeWaypoint(points: RouteWaypoint[], index: number): RouteWaypoint[] {
  if (index < 0 || index >= points.length) return points;
  return points.filter((_, i) => i !== index);
}

export function routeLength(points: RouteWaypoint[], loop = false): number {
  let total = 0;
  for (let i = 1; i < points.length; i += 1) {
    total += Math.hypot(points[i].x - points[i - 1].x, points[i].y - points[i - 1].y);
  }
  if (loop && points.length > 1) {
    const first = points[0];
    const last = points[points.length - 1];
    total += Math.hypot(first.x - last.x, first.y - last.y);
  }
  return total;
}

export function validateRoute(route: AutomationRoute): string | null {
  if (!/^[a-zA-Z0-9_-]{1,64}$/.test(route.id)) return "路线编号只能包含字母、数字、短横线和下划线";
  if (!route.name.trim()) return "请填写路线名称";
  if (route.name.trim().length > 80) return "路线名称不能超过 80 个字";
  if (!["xysg", "fls", "xll"].includes(route.region)) return "请选择正确的地图区域";
  if (route.waypoints.length < MIN_WAYPOINTS) return `至少需要 ${MIN_WAYPOINTS} 个路点`;
  if (route.segments?.length) {
    if (route.segments.some(segment => segment.waypoints.length > MAX_WAYPOINTS * 5)) {
      return `单段路点不能超过 ${MAX_WAYPOINTS * 5} 个`;
    }
  } else if (route.waypoints.length > MAX_WAYPOINTS) {
    return `路点不能超过 ${MAX_WAYPOINTS} 个`;
  }
  for (const point of route.waypoints) {
    if (!Number.isFinite(point.x) || !Number.isFinite(point.y)) return "路点坐标无效";
    if (point.x < 0 || point.x > CANVAS_SIZE || point.y < 0 || point.y > CANVAS_SIZE) return "路点超出 8192 地图范围";
  }
  return null;
}

export function validateRoutesFile(file: RoutesFile): string | null {
  if (file.version !== 1 || file.canvas !== CANVAS_SIZE) return "路线方案格式不受支持";
  const ids = new Set<string>();
  for (const route of file.routes) {
    const error = validateRoute(route);
    if (error) return `${route.name || route.id}：${error}`;
    if (ids.has(route.id)) return `路线编号重复：${route.id}`;
    ids.add(route.id);
  }
  return null;
}

export function createRouteId(region: string, existing: AutomationRoute[]): string {
  const ids = new Set(existing.map((route) => route.id));
  for (let attempt = 0; attempt < 1000; attempt += 1) {
    const suffix = (Date.now().toString(36) + attempt.toString(36)).slice(-7);
    const id = `${region}_${suffix}`;
    if (!ids.has(id)) return id;
  }
  return `${region}_route`;
}

export function defaultRouteName(existing: AutomationRoute[], regionLabel: string): string {
  let index = existing.length + 1;
  const names = new Set(existing.map((route) => route.name));
  while (names.has(`${regionLabel}路线 ${index}`)) index += 1;
  return `${regionLabel}路线 ${index}`;
}

export function levelLabel(level: string, capabilities?: AutomationCapabilities | null): string {
  const fromApi: AutomationLevelCapability | undefined = capabilities?.levels.find((item) => item.level === level);
  if (fromApi?.label) return fromApi.label;
  switch (level) {
    case "L0":
      return "前台托管";
    case "L1":
      return "窗口软后台";
    case "L2":
      return "独立桌面";
    case "L3":
      return "独立子会话";
    default:
      return "自动选择";
  }
}

export function sessionStateLabel(state: AutomationSessionState | string): string {
  switch (state) {
    case "starting":
      return "准备中";
    case "running":
      return "运行中";
    case "paused":
      return "已暂停";
    case "manual":
      return "已接管";
    case "stopping":
      return "正在停止";
    case "stopped":
      return "已停止";
    case "finished":
      return "已完成";
    case "crashed":
      return "异常退出";
    case "recovering":
      return "正在恢复";
    case "error":
      return "需要处理";
    default:
      return "未知状态";
  }
}

export function taskLabel(task: string): string {
  switch (task) {
    case "route":
      return "自动跑图";
    case "boss":
      return "自动刷地图首领";
    case "shiny":
      return "自动刷闪";
    case "record":
      return "分段录制";
    default:
      return task;
  }
}

export function isActiveSession(session: AutomationSessionInfo | null | undefined): boolean {
  if (!session) return false;
  return ["starting", "running", "paused", "manual", "recovering"].includes(session.state);
}
