import { describe, expect, it } from "vitest";
import {
  defaultSubRouteIds,
  formatCompositeRouteId,
  getSubRoutePresets,
  normalizeSubRouteSelection,
  splitRouteRegionFromId,
} from "./subRouteCatalog";

describe("subRouteCatalog", () => {
  it("exposes 3 distinct sub-routes per split map", () => {
    expect(getSubRoutePresets("xysg").map((p) => p.id)).toEqual([
      "hzr_xysg_part1",
      "hzr_xysg_part2",
      "hzr_xysg_part3",
    ]);
    expect(getSubRoutePresets("fls").map((p) => p.id)).toEqual([
      "hzr_fls_part1",
      "hzr_fls_part2",
      "hzr_fls_part3",
    ]);
  });

  it("normalizes sub-route order to 1 -> 2 -> 3 and filters foreign IDs", () => {
    expect(
      normalizeSubRouteSelection("xysg", ["hzr_xysg_part3", "hzr_fls_part1", "hzr_xysg_part1"]),
    ).toEqual(["hzr_xysg_part1", "hzr_xysg_part3"]);
    expect(formatCompositeRouteId(defaultSubRouteIds("fls"))).toBe(
      "hzr_fls_part1,hzr_fls_part2,hzr_fls_part3",
    );
  });

  it("detects region from single or composite split route IDs", () => {
    expect(splitRouteRegionFromId("hzr_fls_part2")).toBe("fls");
    expect(splitRouteRegionFromId("hzr_xysg_part1,hzr_xysg_part3")).toBe("xysg");
    expect(splitRouteRegionFromId("custom_route")).toBeNull();
  });
});
