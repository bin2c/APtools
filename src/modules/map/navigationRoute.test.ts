import { expect, it } from "vitest";
import type { MapOverlayPayload } from "@/types/map";
import { sameNavigationRoute } from "./navigationRoute";

const prev: MapOverlayPayload = {
  region: "xysg", sourceLabel: "scan",
  routes: [{ id: "r", color: "#fff", points: [[1, 2], [3, 4]] }],
};

it("keeps waypoint progress on coverage-only updates", () => {
  const next = structuredClone(prev);
  next.coverageStrokes = [{ x: 12, y: 34, radiusM: 50 }];
  expect(sameNavigationRoute(prev, next, "r")).toBe(true);
});

it("resets navigation on route edits and region changes", () => {
  const next = structuredClone(prev);
  next.routes[0].points.reverse();
  expect(sameNavigationRoute(prev, next, "r")).toBe(false);
  expect(sameNavigationRoute(prev, { ...prev, region: "fls" }, "r")).toBe(false);
  expect(sameNavigationRoute(prev, { ...prev, routes: [] }, "r")).toBe(false);
});
