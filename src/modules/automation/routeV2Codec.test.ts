import { describe, expect, it } from "vitest";
import type { AutomationRoute, RoutesFile } from "@/types/automation";
import {
  exportRoutesFile,
  hitTestSegment,
  normalizeRoutesFile,
  parseRouteImport,
  routeFromRaw,
  routeSegments,
  toStandardRoute,
} from "./routeV2Codec";
import { validateRoute, validateRoutesFile } from "./routeEditorMath";

const V2_ROUTE = {
  id: "xysg_shiny_ring",
  name: "新芽山谷刷闪环线",
  region: "xysg",
  type: "shiny",
  loop: true,
  startTeleportId: "tp_xysg_06",
  segments: [
    {
      index: 0, mode: "fly", action: "move", waypoints: [[3120, 4050], [3280, 4120]],
      altitudeEvents: [{ kind: "takeoff", x: 3120, y: 4050 }, { kind: "climb", x: 3280, y: 4120, atWaypoint: 1, endWaypoint: 1, endScene: "a".repeat(64) }],
      scanDirs: 4, timeoutSec: 45,
    },
    { index: 1, mode: "walk", action: "scan_and_fight", waypoints: [{ x: 3350, y: 4180 }], scanDirs: 6, timeoutSec: 90 },
  ],
};

const LEGACY_FILE = {
  version: 1,
  canvas: 8192,
  routes: [
    { id: "xysg_min_01", name: "旧版直线路线", region: "xysg", loop: false, waypoints: [{ x: 100, y: 200 }, { x: 900, y: 200 }] },
    { id: "fls_points_01", name: "旧版坐标对路线", region: "fls", points: [[10, 20], [310, 420]] },
  ],
};

describe("route import / export", () => {
  it("loads legacy flat routes and keeps them runnable as one walk/move segment", () => {
    const file = normalizeRoutesFile(LEGACY_FILE) as RoutesFile;
    expect(file.routes).toHaveLength(2);
    expect(file.routes[1].waypoints).toEqual([{ x: 10, y: 20 }, { x: 310, y: 420 }]);
    expect(file.routes[1].segments).toBeUndefined();
    const segments = routeSegments(file.routes[0]);
    expect(segments).toHaveLength(1);
    expect(segments[0].mode).toBe("walk");
    expect(segments[0].action).toBe("move");
    expect(validateRoutesFile(file)).toBeNull();
  });

  it("exports legacy routes as standard segmented JSON and round-trips", () => {
    const legacy = routeFromRaw(LEGACY_FILE.routes[0]).route as AutomationRoute;
    const exported = toStandardRoute(legacy);
    expect(exported.type).toBe("route");
    expect((exported.segments as Array<Record<string, unknown>>)[0].mode).toBe("walk");
    expect((exported.segments as Array<Record<string, unknown>>)[0].action).toBe("move");
    const reparsed = routeFromRaw(exported);
    expect(reparsed.error).toBeUndefined();
    expect(reparsed.route?.waypoints).toEqual(legacy.waypoints);
    expect(reparsed.route?.segments).toHaveLength(1);
  });

  it("validates and imports Route V2 files, arrays and single shared route files", () => {
    const full = parseRouteImport(JSON.stringify({ version: 1, canvas: 8192, routes: [V2_ROUTE] }));
    expect(full.error).toBeUndefined();
    expect(full.routes?.[0].segments).toHaveLength(2);
    expect(full.routes?.[0].waypoints).toHaveLength(3);
    expect(full.routes?.[0].segments?.[0].altitudeEvents[1].atWaypoint).toBe(1);
    expect(full.routes?.[0].segments?.[0].altitudeEvents[1].endScene).toBe("a".repeat(64));
    expect(full.routes?.[0].segments?.[0].altitudeEvents[1].endWaypoint).toBe(1);
    expect(validateRoute(full.routes![0])).toBeNull();

    const single = parseRouteImport(JSON.stringify(V2_ROUTE));
    expect(single.error).toBeUndefined();
    expect(single.routes?.[0].id).toBe("xysg_shiny_ring");

    const array = parseRouteImport(JSON.stringify([V2_ROUTE, LEGACY_FILE.routes[0]]));
    expect(array.routes).toHaveLength(2);

    const roundTrip = parseRouteImport(exportRoutesFile({ version: 1, canvas: 8192, routes: [full.routes![0]] }));
    expect(roundTrip.error).toBeUndefined();
    expect(roundTrip.routes?.[0].segments?.[1].scanDirs).toBe(6);
    expect(roundTrip.routes?.[0].startTeleportId).toBe("tp_xysg_06");
  });

  it("rejects malformed route files and out-of-range segment data", () => {
    expect(parseRouteImport("").error).toContain("为空");
    expect(parseRouteImport("{not json").error).toContain("不是有效");
    expect(parseRouteImport(JSON.stringify({ version: 2, canvas: 8192, routes: [] })).error).toContain("不受支持");

    const badMode = structuredClone(V2_ROUTE);
    badMode.segments[0].mode = "teleport";
    expect(parseRouteImport(JSON.stringify(badMode)).error).toContain("移动方式");
    const badAction = structuredClone(V2_ROUTE);
    badAction.segments[0].action = "dance";
    expect(parseRouteImport(JSON.stringify(badAction)).error).toContain("动作");
    const outOfBounds = structuredClone(V2_ROUTE);
    outOfBounds.segments[0].waypoints[0] = [9000, 10];
    expect(parseRouteImport(JSON.stringify(outOfBounds)).error).toContain("8192");
    const badAltitude = structuredClone(V2_ROUTE) as typeof V2_ROUTE & { segments: Array<Record<string, unknown>> };
    badAltitude.segments[0].altitudeEvents = [{ kind: "dive", x: 1, y: 1 }];
    expect(parseRouteImport(JSON.stringify(badAltitude)).error).toContain("高度事件");
    const badDirs = structuredClone(V2_ROUTE);
    badDirs.segments[0].scanDirs = 20;
    expect(parseRouteImport(JSON.stringify(badDirs)).error).toContain("环视方向数");
    const duplicateIds = { version: 1, canvas: 8192, routes: [V2_ROUTE, V2_ROUTE] };
    expect(parseRouteImport(JSON.stringify(duplicateIds)).error).toContain("重复");
    const noShape = { version: 1, canvas: 8192, routes: [{ id: "empty", name: "空", region: "xysg" }] };
    expect(parseRouteImport(JSON.stringify(noShape)).error).toContain("缺少分段或路点");
  });
});

describe("segment preview helpers", () => {
  it("hit-tests the nearest highlighted segment on the 8192 map", () => {
    const route = routeFromRaw(V2_ROUTE).route as AutomationRoute;
    // Near the middle of the flying segment's line (not near any waypoint).
    expect(hitTestSegment(route, 3200, 4085, 40)).toBe(0);
    // Right on the walking/scan segment endpoint.
    expect(hitTestSegment(route, 3350, 4180, 20)).toBe(1);
    // Far away from everything.
    expect(hitTestSegment(route, 6000, 6000, 40)).toBe(-1);
  });

  it("legacy flat routes still accept manual waypoint validation", () => {
    const legacy = routeFromRaw(LEGACY_FILE.routes[0]).route as AutomationRoute;
    expect(validateRoute({ ...legacy, waypoints: [{ x: 0, y: 0 }] })).toContain("至少需要");
    expect(validateRoute(legacy)).toBeNull();
  });
});
