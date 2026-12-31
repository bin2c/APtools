import { describe, expect, it } from "vitest";
import type { AutomationRegion } from "@/types/automation";
import {
  buildAiFixPrompt,
  buildAiRoutePrompt,
  parseAiRouteResponse,
} from "./aiRouteCodec";
import type { TeleportBeaconOption } from "./teleportCatalog";

const MOCK_TELEPORTS: Record<AutomationRegion, TeleportBeaconOption[]> = {
  xysg: [
    { id: "tp_xysg_06", number: 6, name: "灰石遗迹·简易节点", label: "6号 · 灰石遗迹·简易节点", region: "xysg", x: 2699.2, y: 5263.7 },
    { id: "tp_xysg_12", number: 12, name: "幽湾白陵·简易节点", label: "12号 · 幽湾白陵·简易节点", region: "xysg", x: 3858.0, y: 1037.7 },
  ],
  fls: [
    { id: "tp_fls_04", number: 4, name: "终战之痕·星脉节点", label: "4号 · 终战之痕·星脉节点", region: "fls", x: 4230.3, y: 5797.5 },
  ],
  xll: [
    { id: "tp_xll_01", number: 1, name: "夏露露村·星脉节点", label: "1号 · 夏露露村·星脉节点", region: "xll", x: 4329.4, y: 3779.4 },
  ],
};

describe("aiRouteCodec", () => {
  it("builds a complete prompt with real teleport coordinates and pinned waypoints", () => {
    const prompt = buildAiRoutePrompt({
      region: "xysg",
      kind: "shiny",
      userGoal: "从灰石遗迹起飞去西边清怪刷闪",
      teleports: MOCK_TELEPORTS.xysg,
      pinnedPoints: [{ x: 2500, y: 4800 }],
    });
    expect(prompt).toContain("tp_xysg_06");
    expect(prompt).toContain("灰石遗迹");
    expect(prompt).toContain("(2500, 4800)");
    expect(prompt).toContain('"type": "shiny"');
    expect(prompt).toContain("scan_and_fight");
  });

  it("extracts messy Markdown AI output, resolves Chinese teleport names, and repairs aliases", () => {
    const messyReply = [
      "好的，这是为你生成的刷闪路线：",
      "```json",
      "{",
      '  // 顶层信息',
      '  "id": "ai_xysg_test",',
      '  "name": "新芽西区刷闪",',
      '  "region": "新芽山谷",',
      '  "type": "刷闪",',
      '  "startTeleportId": "灰石遗迹",',
      '  "segments": [',
      '    {',
      '      "teleportId": "灰石遗迹",',
      '      "mode": "飞行",',
      '      "action": "移动",',
      '      "waypoints": [[2699.2, 5263.7], {"x": 2550, "y": 4900},],',
      '    },',
      '    {',
      '      "teleportId": "幽湾白陵",',
      '      "mode": "步行",',
      '      "action": "清怪",',
      '      "waypoints": [],',
      '    },',
      '  ],',
      "}",
      "```",
      "直接粘进 APtools 就能跑啦！",
    ].join("\n");

    const res = parseAiRouteResponse(messyReply, {
      teleportsByRegion: MOCK_TELEPORTS,
      existingIds: ["ai_xysg_test"],
    });
    expect(res.error).toBeUndefined();
    expect(res.routes).toHaveLength(1);
    const route = res.routes[0];
    expect(route.id).toBe("ai_xysg_custom"); // deduplicated from colliding existing id
    expect(route.region).toBe("xysg");
    expect(route.type).toBe("shiny");
    expect(route.startTeleportId).toBe("tp_xysg_06");
    expect(route.segments).toHaveLength(2);
    expect(route.segments![0].mode).toBe("fly");
    expect(route.segments![0].action).toBe("move");
    expect(route.segments![1].teleportId).toBe("tp_xysg_12");
    expect(route.segments![1].mode).toBe("walk");
    expect(route.segments![1].action).toBe("scan_and_fight");
    expect(route.segments![1].scanDirs).toBe(4);
    // Segment 1 had empty waypoints -> auto-filled from teleport beacon spawn coordinates!
    expect(route.segments![1].waypoints[0]).toEqual({ x: 3858, y: 1037.7 });
    expect(res.notes.length).toBeGreaterThanOrEqual(2);
  });

  it("upgrades flat waypoints into a valid v2 route and builds helpful fix prompts on errors", () => {
    const flat = JSON.stringify({
      name: "弗利斯小环线",
      region: "fls",
      startTeleportId: "终战之痕",
      waypoints: [
        { x: 4230, y: 5797 },
        { x: 4400, y: 5500 },
      ],
    });
    const ok = parseAiRouteResponse(flat, { teleportsByRegion: MOCK_TELEPORTS });
    expect(ok.error).toBeUndefined();
    expect(ok.routes[0].segments).toHaveLength(1);
    expect(ok.routes[0].startTeleportId).toBe("tp_fls_04");

    const bad = parseAiRouteResponse("这里没有任何JSON内容", { teleportsByRegion: MOCK_TELEPORTS });
    expect(bad.error).toBeTruthy();
    const fix = buildAiFixPrompt(bad.error!);
    expect(fix).toContain(bad.error!);
    expect(fix).toContain("```json");
  });
});
