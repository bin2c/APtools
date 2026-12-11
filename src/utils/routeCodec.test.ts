import { describe, expect, it } from "vitest";
import {
  calculateRoutesDistanceMetres,
  exportApBetterMapJson,
  parseImportedRoutes,
} from "./routeCodec";

describe("routeCodec (APBetterMap / CSV / TXT compatibility)", () => {
  it("parses and round-trips APBetterMap JSON format", () => {
    const sample = JSON.stringify({
      version: 1,
      done: {},
      markers: {},
      drawings: {
        fls: [
          {
            id: "line-a",
            color: "#FF5A5F",
            points: [
              [3794.3, 6538.2],
              [3811.0, 6537.4],
              [3868.5, 6534.8],
            ],
          },
        ],
      },
    });

    const parsed = parseImportedRoutes("APBetterMap-fls-routes.json", sample, "xysg");
    expect(parsed.totalLines).toBe(1);
    expect(parsed.routesByRegion.fls?.[0].points).toHaveLength(3);

    const exported = exportApBetterMapJson("fls", parsed.routesByRegion.fls!);
    const reparsed = parseImportedRoutes("exported.json", exported, "fls");
    expect(reparsed.routesByRegion.fls?.[0].id).toBe("line-a");
  });

  it("parses trajectory CSV and splits segments on >5s gaps", () => {
    const csv = [
      "time,region,x,y",
      "2026-12-09T10:00:00+08:00,xysg,1000,2000",
      "2026-12-09T10:00:02+08:00,xysg,1100,2000",
      "2026-12-09T10:00:20+08:00,xysg,3000,4000",
      "2026-12-09T10:00:22+08:00,xysg,3100,4000",
    ].join("\n");

    const parsed = parseImportedRoutes("trace.csv", csv, "xysg");
    expect(parsed.totalLines).toBe(2);
    expect(parsed.routesByRegion.xysg).toHaveLength(2);
  });

  it("calculates calibrated route length in metres", () => {
    const dist = calculateRoutesDistanceMetres("xysg", [
      {
        id: "r1",
        color: "#FF5A5F",
        points: [
          [1000, 1000],
          [1100, 1000],
        ],
      },
    ]);
    expect(dist).toBeCloseTo(25.634765625, 4);
  });
});
