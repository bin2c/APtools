import { expect, it } from "vitest";
import { bearing } from "./discoveryControls";

const point = { x: 4100, y: 4096, region: "xysg", id: 7, egg: false, slot: 1, done: false };
it("measures a straight line using each game's regional map scale", () => {
  const player = { x: 3500, y: 3296 };
  expect(bearing(point, {...player, region: "xysg"})?.meters).toBe(256);
  expect(bearing({...point, region: "fls"}, {...player, region: "fls"})?.meters).toBe(305);
  expect(bearing({...point, region: "xll"}, {...player, region: "xll"})?.meters).toBe(171);
});
it("never compares coordinates from different maps", () => {
  expect(bearing(point, {x: 4100, y: 4096, region: "fls"})).toBeNull();
});
