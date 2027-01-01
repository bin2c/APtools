import { describe, expect, it } from "vitest";
import {
  defaultSubRouteIds,
  formatCompositeRouteId,
  getSubRoutePresets,
  normalizeSubRouteSelection,
  splitRouteRegionFromId,
  upgradeLegacyFullSubRoutes,
} from "./subRouteCatalog";

describe("subRouteCatalog", () => {
  it("exposes 4 distinct sub-routes per split map (including part4 egg coverage)", () => {
    expect(getSubRoutePresets("xysg").map((p) => p.id)).toEqual([
      "hzr_xysg_part1",
      "hzr_xysg_part2",
      "hzr_xysg_part3",
      "hzr_xysg_part4",
    ]);
    expect(getSubRoutePresets("fls").map((p) => p.id)).toEqual([
      "hzr_fls_part1",
      "hzr_fls_part2",
      "hzr_fls_part3",
      "hzr_fls_part4",
    ]);
  });

  it("normalizes sub-route order to 1 -> 2 -> 3 -> 4 and filters foreign IDs", () => {
    expect(
      normalizeSubRouteSelection("xysg", ["hzr_xysg_part4", "hzr_fls_part1", "hzr_xysg_part1"]),
    ).toEqual(["hzr_xysg_part1", "hzr_xysg_part4"]);
    expect(formatCompositeRouteId(defaultSubRouteIds("fls"))).toBe(
      "hzr_fls_part1,hzr_fls_part2,hzr_fls_part3,hzr_fls_part4",
    );
  });

  it("upgrades legacy 3-part full selection to automatically include part4", () => {
    expect(
      upgradeLegacyFullSubRoutes("xysg", ["hzr_xysg_part1", "hzr_xysg_part2", "hzr_xysg_part3"]),
    ).toEqual(["hzr_xysg_part1", "hzr_xysg_part2", "hzr_xysg_part3", "hzr_xysg_part4"]);
    expect(upgradeLegacyFullSubRoutes("xysg", ["hzr_xysg_part1"])).toEqual(["hzr_xysg_part1"]);
  });

  it("detects region from single or composite split route IDs", () => {
    expect(splitRouteRegionFromId("hzr_fls_part2")).toBe("fls");
    expect(splitRouteRegionFromId("hzr_xysg_part1,hzr_xysg_part3")).toBe("xysg");
    expect(splitRouteRegionFromId("custom_route")).toBeNull();
  });
});
