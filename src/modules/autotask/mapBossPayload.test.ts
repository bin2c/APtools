import { describe, expect, it } from "vitest";
import { buildMapBossPayload } from "./autoCombatConfig";

describe("map boss combat options", () => {
  it.each([[false, true], [true, false], [false, false], [true, true]])(
    "keeps flash=%s and sweep=%s independent",
    (autoDodgeFlash, scan360OnEngage) => {
      const payload = buildMapBossPayload("1.雷雷云×2", {
        slotClasses: ["auto", "auto", "char:morwyn"], autoDodgeFlash, scan360OnEngage,
      });
      expect(payload).toBe(`map_boss:1.雷雷云×2|classes=auto,auto,char:morwyn|loot=0|flash=${Number(autoDodgeFlash)}|sweep=${Number(scan360OnEngage)}`);
    },
  );
});
