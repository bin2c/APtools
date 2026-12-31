import { describe, expect, it } from "vitest";
import type { AutomationRoute } from "@/types/automation";
import { isRecordedEggRoute, summarizeRecordedEggRoute } from "./eggRoutes";

describe("eggRoutes", () => {
  it("detects recorded egg routes by id or name and excludes shiny/boss routes", () => {
    const eggById: AutomationRoute = {
      id: "xysg_egg_a11i8i0",
      name: "新芽山谷·路线 1",
      region: "xysg",
      type: "route",
      waypoints: [],
    };
    const eggByName: AutomationRoute = {
      id: "custom_1",
      name: "弗利斯·奇波蛋测试",
      region: "fls",
      type: "route",
      waypoints: [],
    };
    const shinyRoute: AutomationRoute = {
      id: "xysg_egg_shiny",
      name: "奇波蛋刷闪",
      region: "xysg",
      type: "shiny",
      waypoints: [],
    };
    const normalRoute: AutomationRoute = {
      id: "xysg_chest_1",
      name: "新芽山谷·宝箱 1",
      region: "xysg",
      type: "route",
      waypoints: [],
    };

    expect(isRecordedEggRoute(eggById)).toBe(true);
    expect(isRecordedEggRoute(eggByName)).toBe(true);
    expect(isRecordedEggRoute(shinyRoute)).toBe(false);
    expect(isRecordedEggRoute(normalRoute)).toBe(false);
  });

  it("summarizes segments, collect points, modes, and map polylines", () => {
    const route: AutomationRoute = {
      id: "xysg_egg_test",
      name: "新芽山谷·奇波蛋路线 1",
      region: "xysg",
      type: "route",
      startTeleportId: "tp_xysg_01",
      waypoints: [],
      segments: [
        {
          index: 0,
          mode: "fly",
          action: "move",
          altitudeEvents: [],
          waypoints: [
            { x: 1000, y: 2000 },
            { x: 1200, y: 2100 },
          ],
        },
        {
          index: 1,
          mode: "walk",
          action: "collect",
          altitudeEvents: [],
          waypoints: [
            { x: 1200, y: 2100 },
            { x: 1240, y: 2120 },
          ],
        },
      ],
    };

    const summary = summarizeRecordedEggRoute(route);
    expect(summary.segmentCount).toBe(2);
    expect(summary.waypointCount).toBe(4);
    expect(summary.collectCount).toBe(1);
    expect(summary.teleportCount).toBe(1);
    expect(summary.modes).toEqual(["fly", "walk"]);
    expect(summary.polylines).toHaveLength(2);
    expect(summary.collectPoints).toEqual([[1240, 2120]]);
    expect(summary.startPoint).toEqual([1000, 2000]);
    expect(summary.endPoint).toEqual([1240, 2120]);
    expect(summary.center).toEqual([1120, 2060]);
  });
});
