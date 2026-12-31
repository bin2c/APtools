export const BOSS_DAILY_DEFAULT_LIMIT = 5;
const RESET_HOUR = 4;

export interface BossDailyCountEntry {
  remaining: number;
  limit: number;
  verified: boolean;
  source?: string;
  updatedAt?: string;
}

export interface BossDailyCountsPayload {
  gameDay: string;
  updatedAt?: string;
  bosses?: Record<string, BossDailyCountEntry>;
}

/** 04:00 本地时间刷新日界线，与游戏内每日首领次数刷新一致 */
export function getBossGameDay(now: Date = new Date()): string {
  const shifted = new Date(now.getTime() - RESET_HOUR * 60 * 60 * 1000);
  const y = shifted.getFullYear();
  const m = String(shifted.getMonth() + 1).padStart(2, "0");
  const d = String(shifted.getDate()).padStart(2, "0");
  return `${y}-${m}-${d}`;
}

export function resolveBossDailyCount(
  payload: BossDailyCountsPayload | null | undefined,
  bossName: string,
  now: Date = new Date(),
): BossDailyCountEntry {
  const fallback: BossDailyCountEntry = {
    remaining: BOSS_DAILY_DEFAULT_LIMIT,
    limit: BOSS_DAILY_DEFAULT_LIMIT,
    verified: false,
  };
  if (!payload || payload.gameDay !== getBossGameDay(now) || !payload.bosses) {
    return fallback;
  }
  const clean = bossName.trim();
  const direct =
    payload.bosses[clean] ??
    payload.bosses[`幻域兽·${clean}`] ??
    (clean.includes("·") ? payload.bosses[clean.split("·").pop() ?? ""] : undefined);
  if (!direct) {
    return fallback;
  }
  const limit = Math.max(1, Math.round(Number(direct.limit || BOSS_DAILY_DEFAULT_LIMIT)));
  const remaining = Math.max(0, Math.min(limit, Math.round(Number(direct.remaining ?? limit))));
  return {
    remaining,
    limit,
    verified: Boolean(direct.verified),
    source: direct.source,
    updatedAt: direct.updatedAt,
  };
}

/** 仅返回今日已实地查证过（点开地图首领头像读取到 X/Y）的剩余次数；未查证返回 null（界面默认隐藏） */
export function resolveVerifiedBossDailyCount(
  payload: BossDailyCountsPayload | null | undefined,
  bossName: string,
  now: Date = new Date(),
): BossDailyCountEntry | null {
  const info = resolveBossDailyCount(payload, bossName, now);
  return info.verified ? info : null;
}

export interface VerifiedBossDailySummary {
  verifiedCount: number;
  totalCount: number;
  remaining: number;
  limit: number;
}

/** 仅汇总今日已实地查证过的首领剩余次数，绝不把未查证首领默认计作 5/5 */
export function summarizeVerifiedBossDailyCounts(
  payload: BossDailyCountsPayload | null | undefined,
  bossNames: readonly string[],
  now: Date = new Date(),
): VerifiedBossDailySummary {
  let verifiedCount = 0;
  let remaining = 0;
  let limit = 0;
  for (const name of bossNames) {
    const info = resolveVerifiedBossDailyCount(payload, name, now);
    if (!info) continue;
    verifiedCount += 1;
    remaining += info.remaining;
    limit += info.limit;
  }
  return {
    verifiedCount,
    totalCount: bossNames.length,
    remaining,
    limit,
  };
}
