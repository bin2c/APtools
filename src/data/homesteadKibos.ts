/** 家园奇波数据（来源：NGA 帖 tid=48013187 的附件总表，经 tools/fetch_homestead_kibos.py 转 JSON）。 */

export interface HomesteadCurveEffect {
  shorten: number | null;
  ui: string | number | null;
  mult: string | number | null;
}

export interface HomesteadCurveRow {
  score: number;
  /** 加工 / 锻造 / 采集与牧场 / 浇水 / 孵化 / 耕作 */
  [group: string]: HomesteadCurveEffect | number;
}

export interface HomesteadKibo {
  codex: string;
  id: string;
  name: string;
  element: string | null;
  race: string | null;
  stage: string | null;
  tier: string | null;
  evo: string | null;
  size: string | null;
  jobCount: number;
  jobSummary: string | null;
  scores: Record<string, number>;
  talentCount: string | number | null;
  talents: string | null;
  customNote: string | null;
  product: string | null;
  appetite: string | number | null;
  speed: string | number | null;
  official: string | null;
}

export interface WorldBonus {
  world: string;
  /** 评分上限加成 */
  upper: number;
  /** 评分下限加成 */
  lower: number;
}

export interface HomesteadData {
  generatedAt: string;
  source: string;
  sourceTitle: string;
  attachment: string;
  jobs: string[];
  sizes: string[];
  kibos: HomesteadKibo[];
  curve: HomesteadCurveRow[];
  /** 评分封顶（实测：满世界等级下最多 100） */
  scoreCap: number;
  /** 常见基础区间（下限~上限，未加成世界等级） */
  baseRange: [number, number] | number[];
  /** 已解锁最大世界等级 → 评分上下限加成（降级保留） */
  worldBonus: WorldBonus[];
}

/** 基础上限 → 该世界等级下的实际上限（封顶 scoreCap） */
export function effectiveScore(base: number, bonus: number, cap: number): number {
  return Math.min(base + bonus, cap);
}

export const HOMESTEAD_DATA_URL = "/homestead-kibos.json";

let cached: HomesteadData | null = null;

export function invalidateHomesteadCache(): void {
  cached = null;
}

export async function loadHomesteadData(force = false): Promise<HomesteadData> {
  if (force) cached = null;
  try {
    const { hydrateWikiData, getCachedOnlineHomestead } = await import("@/services/wikiData");
    await hydrateWikiData().catch(() => {});
    const online = getCachedOnlineHomestead();
    if (online) {
      cached = online;
      return online;
    }
  } catch {
    // Fall back to bundled public JSON
  }
  if (cached) return cached;
  const res = await fetch(HOMESTEAD_DATA_URL, { cache: "no-cache" });
  if (!res.ok) throw new Error(`读取家园奇波数据失败（HTTP ${res.status}）`);
  const data = (await res.json()) as HomesteadData;
  if (!Array.isArray(data.kibos) || data.kibos.length === 0) {
    throw new Error("家园奇波数据为空，请先运行 tools/fetch_homestead_kibos.py");
  }
  cached = data;
  return data;
}

/** 体型派驻限制：大型进不了小型加工台与孵化桩，超大型连锻造铺也不行。 */
export const SIZE_RULES: Record<string, string> = {
  小型: "可进全部工位",
  中型: "可进全部工位",
  大型: "不能进小型加工台 / 孵化桩",
  超大型: "不能进小型加工台 / 孵化桩 / 锻造铺",
};

/** 分数档位配色（热力格） */
export function scoreTone(score: number): { bg: string; fg: string } {
  if (score >= 75) return { bg: "rgba(245, 196, 81, 0.9)", fg: "#3a2a00" };
  if (score >= 70) return { bg: "rgba(245, 196, 81, 0.55)", fg: "#3a2a00" };
  if (score >= 60) return { bg: "rgba(52, 211, 153, 0.28)", fg: "var(--text-primary)" };
  if (score >= 50) return { bg: "rgba(110, 168, 254, 0.22)", fg: "var(--text-primary)" };
  return { bg: "transparent", fg: "var(--text-secondary)" };
}
