import { describe, expect, it } from "vitest";
import {
  HUD_STACK_GAP_PX,
  OVERLAY_HINT_PILL_DEFAULT_Y,
  STAR_HUD_HEIGHT_PX,
  STAR_HUD_TOP_PX,
  TASK_HUD_HEIGHT_PX,
  TASK_HUD_TOP_PX,
  resolveOverlayHintPillY,
} from "./hudLayout";

describe("hudLayout collision avoidance", () => {
  it("uses top default Y when no other floating HUD is visible", () => {
    expect(
      resolveOverlayHintPillY({ taskHudVisible: false, starHudVisible: false }),
    ).toBe(OVERLAY_HINT_PILL_DEFAULT_Y);
  });

  it("yields cleanly below task-hud with gap when task-hud is visible", () => {
    const y = resolveOverlayHintPillY({ taskHudVisible: true, starHudVisible: false });
    expect(y).toBe(TASK_HUD_TOP_PX + TASK_HUD_HEIGHT_PX + HUD_STACK_GAP_PX);
    expect(y).toBeGreaterThanOrEqual(TASK_HUD_TOP_PX + TASK_HUD_HEIGHT_PX + 10);
  });

  it("yields cleanly below star-hud when star-hud (or both HUDs) are visible", () => {
    const yStarOnly = resolveOverlayHintPillY({ taskHudVisible: false, starHudVisible: true });
    const yBoth = resolveOverlayHintPillY({ taskHudVisible: true, starHudVisible: true });
    expect(yStarOnly).toBe(STAR_HUD_TOP_PX + STAR_HUD_HEIGHT_PX + HUD_STACK_GAP_PX);
    expect(yBoth).toBe(STAR_HUD_TOP_PX + STAR_HUD_HEIGHT_PX + HUD_STACK_GAP_PX);
    expect(yBoth).toBeGreaterThanOrEqual(STAR_HUD_TOP_PX + STAR_HUD_HEIGHT_PX + 10);
  });
});
