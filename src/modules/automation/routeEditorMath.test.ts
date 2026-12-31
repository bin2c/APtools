import { describe, expect, it } from "vitest";
import {
  CANVAS_SIZE,
  addWaypoint,
  clampToCanvas,
  clientToMap,
  createRouteId,
  hitTestWaypoint,
  isActiveSession,
  levelLabel,
  mapToClient,
  moveWaypoint,
  removeWaypoint,
  routeLength,
  sessionStateLabel,
  validateRoute,
  validateRoutesFile,
} from "./routeEditorMath";
import type { AutomationCapabilities, AutomationRoute, AutomationSessionInfo } from "@/types/automation";

const route: AutomationRoute = {
  id: "xysg_test_1",
  name: "测试路线",
  region: "xysg",
  loop: false,
  waypoints: [
    { x: 1000, y: 2000 },
    { x: 4096, y: 4096 },
    { x: 8192, y: 8192 },
  ],
};

describe("route editor 8192 coordinate math", () => {
  it("maps pointer positions to the full 8192 canvas and clamps edges", () => {
    expect(clientToMap(500, 250, 0, 0, 1000, 500)).toEqual({ x: 4096, y: 4096 });
    expect(clientToMap(-20, 900, 0, 0, 1000, 500)).toEqual({ x: 0, y: 8192 });
    expect(clientToMap(0, 0, 0, 0, 0, 0)).toEqual({ x: 0, y: 0 });
    expect(clampToCanvas(Number.NaN)).toBe(0);
    expect(clampToCanvas(99999)).toBe(CANVAS_SIZE);
    expect(mapToClient({ x: 4096, y: 2048 }, 800, 800)).toEqual({ x: 400, y: 200 });
  });

  it("hits the nearest waypoint within threshold", () => {
    const points = [{ x: 100, y: 100 }, { x: 140, y: 100 }];
    expect(hitTestWaypoint(points, 130, 100, 15)).toBe(1);
    expect(hitTestWaypoint(points, 300, 300, 15)).toBe(-1);
  });

  it("adds, moves and removes waypoints immutably", () => {
    const added = addWaypoint(route.waypoints, { x: 9000, y: -5 });
    expect(added).toHaveLength(4);
    expect(added[3]).toEqual({ x: 8192, y: 0 });
    expect(route.waypoints).toHaveLength(3);
    const moved = moveWaypoint(route.waypoints, 1, { x: 5000.04, y: 6000.06 });
    expect(moved[1]).toEqual({ x: 5000, y: 6000.1 });
    expect(route.waypoints[1]).toEqual({ x: 4096, y: 4096 });
    const removed = removeWaypoint(moved, 0);
    expect(removed.map((p) => p.x)).toEqual([5000, 8192]);
    expect(removeWaypoint(removed, 99)).toEqual(removed);
  });

  it("computes distance along the path", () => {
    expect(routeLength([{ x: 0, y: 0 }, { x: 3, y: 4 }])).toBe(5);
    expect(routeLength([{ x: 0, y: 0 }, { x: 3, y: 4 }], true)).toBe(10);
  });

  it("validates routes and whole files", () => {
    expect(validateRoute(route)).toBeNull();
    expect(validateRoute({ ...route, waypoints: [{ x: 1, y: 2 }] })).toContain("至少需要 2 个");
    expect(validateRoute({ ...route, waypoints: [{ x: 0, y: 0 }, { x: 9000, y: 0 }] })).toContain("8192");
    expect(validateRoute({ ...route, name: "  " })).toContain("名称");
    expect(validateRoute({ ...route, id: "bad id!" })).toContain("路线编号");
    expect(validateRoutesFile({ version: 1, canvas: 8192, routes: [route] })).toBeNull();
    expect(validateRoutesFile({ version: 1, canvas: 8192, routes: [route, route] })).toContain("重复");
    expect(validateRoutesFile({ version: 1, canvas: 4096 as unknown as 8192, routes: [] })).toContain("不受支持");
  });

  it("creates unique route ids", () => {
    const id = createRouteId("fls", [route]);
    expect(id).toMatch(/^fls_[a-z0-9]+$/);
    expect(id).not.toBe(route.id);
  });
});

describe("automation labels avoid low-level jargon", () => {
  it("maps internal levels and states to plain Chinese labels", () => {
    expect(levelLabel("L0")).toBe("前台托管");
    expect(levelLabel("L3")).toBe("独立子会话");
    expect(levelLabel("auto")).toBe("自动选择");
    expect(sessionStateLabel("awaiting")).toBe("未知状态");
    expect(sessionStateLabel("paused")).toBe("已暂停");
    expect(sessionStateLabel("running")).toBe("运行中");
    const caps = { levels: [{ level: "L2", available: true, label: "独立桌面", reason: "" }] } as unknown as AutomationCapabilities;
    expect(levelLabel("L2", caps)).toBe("独立桌面");
  });

  it("knows which session states are active", () => {
    const base = { state: "running" } as AutomationSessionInfo;
    expect(isActiveSession(base)).toBe(true);
    expect(isActiveSession({ ...base, state: "finished" })).toBe(false);
    expect(isActiveSession({ ...base, state: "paused" })).toBe(true);
    expect(isActiveSession(null)).toBe(false);
  });
});

it("validates long routes per segment when saving the entire library", () => {
  const points = Array.from({length: 500}, (_,x)=>({x, y:100}));
  const segments = Array.from({length:5},(_,index)=>({
    index, mode:"walk" as const, action:"move" as const, waypoints:points, altitudeEvents:[],
  }));
  const long = {...route, segments, waypoints:segments.flatMap(s=>s.waypoints)};
  expect(validateRoute(long)).toBeNull();
  expect(validateRoute({...long,segments:[{...segments[0],waypoints:long.waypoints}]})).toBeTruthy();
});
