/**
 * Unified top-center floating HUD vertical stacking & collision-avoidance layout.
 *
 * Floating windows / canvas pills that share the top-center strip of the game monitor:
 *   1. `task-hud`   (Tauri window): y = 10..66   (height 56px)
 *   2. `star-hud`   (Tauri window): y = 80..136  (height 56px, 14px gap below task-hud)
 *   3. `map-overlay` top hint pill: height 28px, automatically yields below any visible
 *      floating HUD with a crisp 10px breathing gap so multiple HUDs never overlap or stick.
 */

export const TASK_HUD_TOP_PX = 10;
export const TASK_HUD_HEIGHT_PX = 56;
export const STAR_HUD_TOP_PX = 80;
export const STAR_HUD_HEIGHT_PX = 56;
export const OVERLAY_HINT_PILL_DEFAULT_Y = 12;
export const HUD_STACK_GAP_PX = 10;

export interface ActiveTopHuds {
  taskHudVisible: boolean;
  starHudVisible: boolean;
}

/**
 * Computes the non-overlapping top-Y (logical px) for the MapOverlay top hint pill,
 * automatically yielding below `task-hud` and/or `star-hud` whenever either is active.
 */
export function resolveOverlayHintPillY(active: ActiveTopHuds): number {
  if (active.starHudVisible) {
    return STAR_HUD_TOP_PX + STAR_HUD_HEIGHT_PX + HUD_STACK_GAP_PX;
  }
  if (active.taskHudVisible) {
    return TASK_HUD_TOP_PX + TASK_HUD_HEIGHT_PX + HUD_STACK_GAP_PX;
  }
  return OVERLAY_HINT_PILL_DEFAULT_Y;
}
