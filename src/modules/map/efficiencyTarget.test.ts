import { expect, it } from "vitest";
import { MAP_SCALE } from "@/types/map";
import { efficiencyPresets, matchingEfficiencySource } from "./efficiencyPresets";
import { efficiencyTarget } from "./efficiencyTarget";

for (const [name, preset] of Object.entries(efficiencyPresets)) {
  it(name + " 传送后重选、逐点前进、跨区同档", () => {
    const nav = { routeId: null, waypointIndex: 0 };
    const routes = preset.drawings;
    const scale = MAP_SCALE[preset.region];
    expect(routes.length).toBeLessThanOrEqual(4);
    for (const r of routes) {
      expect(r.startInfo?.kind).toBe("teleport");
      for (const [i, p] of r.points.entries()) {
        const t = efficiencyTarget(routes, ...p, nav, scale);
        expect(t?.route.id).toBe(r.id);
        expect(t?.index).toBe(Math.min(i + 1, r.points.length - 1));
      }
    }
    const other = preset.region === "fls" ? "xysg" : "fls";
    const key = matchingEfficiencySource("preset:" + name, other)!;
    expect(efficiencyPresets[key.slice(7)].region).toBe(other);
    expect(key.includes("极致")).toBe(name.includes("极致"));
  });
}
