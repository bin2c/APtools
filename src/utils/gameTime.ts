export interface StaminaProjection {
  current: number;
  max: number;
  isFull: boolean;
  secondsToNextPoint: number;
  secondsToFull: number;
  fullAtIso: string;
}

/**
 * Returns the Azur Promilia game day (YYYY-MM-DD) using UTC+8 04:00 reset boundary.
 */
export function getGameDayBjt(nowMs: number): string {
  const bjtShiftedMs = nowMs + (8 - 4) * 3600 * 1000;
  const d = new Date(bjtShiftedMs);
  const y = d.getUTCFullYear();
  const m = String(d.getUTCMonth() + 1).padStart(2, "0");
  const day = String(d.getUTCDate()).padStart(2, "0");
  return `${y}-${m}-${day}`;
}

/**
 * Returns the ISO week key (YYYY-Www) using Monday 04:00 UTC+8 weekly reset boundary.
 */
export function getGameWeekBjt(nowMs: number): string {
  const bjtShiftedMs = nowMs + (8 - 4) * 3600 * 1000;
  const raw = new Date(bjtShiftedMs);
  // Normalize to UTC midnight so time-of-day never pushes Math.ceil into the next ISO week
  const d = new Date(Date.UTC(raw.getUTCFullYear(), raw.getUTCMonth(), raw.getUTCDate()));
  const utcDay = d.getUTCDay() || 7; // Mon=1..Sun=7
  d.setUTCDate(d.getUTCDate() + 4 - utcDay);
  const yearStart = Date.UTC(d.getUTCFullYear(), 0, 1);
  const weekNo = Math.ceil(((d.getTime() - yearStart) / 86400000 + 1) / 7);
  return `${d.getUTCFullYear()}-W${String(weekNo).padStart(2, "0")}`;
}

/**
 * Checks whether local HH:MM is inside configured quiet hours (handles midnight wrap).
 */
export function isWithinQuietHours(now: Date, startHm: string, endHm: string): boolean {
  const parseMin = (hm: string) => {
    const [h, m] = hm.split(":").map(Number);
    return (Number.isFinite(h) ? h : 0) * 60 + (Number.isFinite(m) ? m : 0);
  };
  const cur = now.getHours() * 60 + now.getMinutes();
  const start = parseMin(startHm);
  const end = parseMin(endHm);
  if (start === end) return false;
  return start < end ? cur >= start && cur < end : cur >= start || cur < end;
}

/**
 * Computes milliseconds remaining until next 04:00 UTC+8 daily reset.
 */
export function getMsUntilNextDailyResetBjt(nowMs: number): number {
  const dayMs = 24 * 3600 * 1000;
  const bjtShiftedMs = nowMs + (8 - 4) * 3600 * 1000;
  const elapsedInGameDay = ((bjtShiftedMs % dayMs) + dayMs) % dayMs;
  return dayMs - elapsedInGameDay;
}

/**
 * Projects live stamina value and recovery countdown from an anchor timestamp.
 */
export function projectStamina(
  anchorValue: number,
  maxValue: number,
  regenSeconds: number,
  anchorUtcMs: number,
  nowUtcMs: number,
): StaminaProjection {
  const clampedAnchor = Math.max(0, Math.floor(anchorValue));
  if (clampedAnchor >= maxValue) {
    return {
      current: clampedAnchor,
      max: maxValue,
      isFull: true,
      secondsToNextPoint: 0,
      secondsToFull: 0,
      fullAtIso: new Date(nowUtcMs).toISOString(),
    };
  }
  const elapsedSec = Math.max(0, Math.floor((nowUtcMs - anchorUtcMs) / 1000));
  const gained = Math.floor(elapsedSec / regenSeconds);
  const current = Math.min(maxValue, clampedAnchor + gained);
  if (current >= maxValue) {
    const neededSec = (maxValue - clampedAnchor) * regenSeconds;
    return {
      current: maxValue,
      max: maxValue,
      isFull: true,
      secondsToNextPoint: 0,
      secondsToFull: 0,
      fullAtIso: new Date(anchorUtcMs + neededSec * 1000).toISOString(),
    };
  }
  const remainderSec = elapsedSec % regenSeconds;
  const secondsToNextPoint = regenSeconds - remainderSec;
  const remainingPointsAfterNext = maxValue - current - 1;
  const secondsToFull = secondsToNextPoint + remainingPointsAfterNext * regenSeconds;
  return {
    current,
    max: maxValue,
    isFull: false,
    secondsToNextPoint,
    secondsToFull,
    fullAtIso: new Date(nowUtcMs + secondsToFull * 1000).toISOString(),
  };
}

/**
 * Converts a 256x256 tile index (x, y in [-16, 16)) to 8192x8192 canvas pixel origin.
 * Matches ShinyHelper / build_own_maps.py coordinate system.
 */
export function tileIndexToCanvasOrigin(tileX: number, tileY: number): { x: number; y: number } {
  return {
    x: (tileX + 16) * 256,
    y: (tileY + 16) * 256,
  };
}

export function formatDurationHms(totalSeconds: number): string {
  const clamped = Math.max(0, Math.floor(totalSeconds));
  const h = Math.floor(clamped / 3600);
  const m = Math.floor((clamped % 3600) / 60);
  const s = clamped % 60;
  return [h, m, s].map((v) => String(v).padStart(2, "0")).join(":");
}
