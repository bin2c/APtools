import { describe, expect, it } from "vitest";
import { mapDiscoveries } from "./mapDiscoveries";

const star = { uid: "one", id: 1, region: "xysg", gameDay: "today", routeId: "route", x: 3400, y: 1950 };
const egg = { ...star, id: 2, routeId: "egg:2:route" };
const list = [star, egg, { ...star, id: 3, region: "fls", gameDay: "yesterday" },
  { ...star, id: 4, uid: "two" }, { ...egg, id: 5 }, { ...star, id: 6, x: NaN }];
const read = (day: string | null) => mapDiscoveries(list, "one", day, new Set([5]), new Set([2]), new Set([1]));

describe("game map discoveries", () => {
  it("keeps star and egg anchors together with separate slot and completion state", () => {
    expect(read("today")).toEqual([
      { id: 1, x: 3400, y: 1950, region: "xysg", egg: false, done: true, slot: 1 },
      { id: 2, x: 3400, y: 1950, region: "xysg", egg: true, done: true, slot: 2 },
    ]);
  });
  it("keeps other regions for game map switching without other accounts or invalid points", () => {
    expect(read(null).map(m => m.region)).toEqual(["xysg", "xysg", "fls"]);
    expect(read(null)[2].done).toBe(false);
  });
});
