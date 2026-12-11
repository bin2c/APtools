/**
 * 奇波小屋助手规则引擎：
 * - 一键整理判定（按特殊品种分配到指定小屋）
 * - 规则序列化与版本校验
 */

export const STAT_RANKS = [
  "F",
  "E",
  "D",
  "C",
  "B",
  "A",
  "S",
  "SS",
  "SSS",
] as const;

export type StatRank = (typeof STAT_RANKS)[number];

export const CROWN_TIERS = [
  "无冠",
  "铜冠",
  "银冠",
  "金冠",
  "彩冠",
] as const;

export type CrownTier = (typeof CROWN_TIERS)[number];

export const SPECIAL_VARIANTS = [
  "普通",
  "星彩",
  "闪光",
  "异色",
  "闪光异色",
  "闪光星彩",
] as const;

export type SpecialVariant = (typeof SPECIAL_VARIANTS)[number];

export interface SixStats {
  hp: StatRank;
  atk: StatRank;
  def: StatRank;
  matk: StatRank;
  mdef: StatRank;
  spd: StatRank;
}

export interface KiboInspectSample {
  name: string;
  stats: SixStats;
  crown: CrownTier;
  variant: SpecialVariant;
}

export interface CabinSortRule {
  id: string;
  enabled: boolean;
  variants: SpecialVariant[];
  targetCabin: number;
  note?: string;
}

export interface KiboRanchConfig {
  version: 1;
  sortRules: CabinSortRule[];
  cabinNames: Record<number, string>;
}

export interface KiboDecisionResult {
  action: "sort" | "keep";
  targetCabin?: number;
  targetCabinName?: string;
  matchedRuleId?: string;
  maxRank: StatRank;
  reason: string;
}

const RANK_ORDER: Record<StatRank, number> = {
  F: 0,
  E: 1,
  D: 2,
  C: 3,
  B: 4,
  A: 5,
  S: 6,
  SS: 7,
  SSS: 8,
};

export const MAX_CABIN_COUNT = 80;

export const DEFAULT_CABIN_NAMES: Record<number, string> = Object.fromEntries(
  Array.from({ length: MAX_CABIN_COUNT }, (_, i) => [i + 1, `${i + 1}号小屋`])
);

export function createDefaultKiboRanchConfig(): KiboRanchConfig {
  return {
    version: 1,
    sortRules: [
      {
        id: "sort-star-shiny",
        enabled: true,
        variants: ["闪光星彩", "星彩"],
        targetCabin: 1,
        note: "星彩与闪光星彩集中保管",
      },
      {
        id: "sort-shiny-chromatic",
        enabled: true,
        variants: ["闪光异色", "闪光", "异色"],
        targetCabin: 2,
        note: "闪光与异色品种归档",
      },
    ],
    cabinNames: { ...DEFAULT_CABIN_NAMES },
  };
}

/** 计算六维图中的最高单维评级 */
export function getMaxStatRank(stats: SixStats): StatRank {
  const values: StatRank[] = [
    stats.hp,
    stats.atk,
    stats.def,
    stats.matk,
    stats.mdef,
    stats.spd,
  ];
  let best: StatRank = "F";
  for (const rank of values) {
    if (RANK_ORDER[rank] > RANK_ORDER[best]) {
      best = rank;
    }
  }
  return best;
}

function checkSortMatch(
  kibo: KiboInspectSample,
  config: KiboRanchConfig
): CabinSortRule | null {
  for (const rule of config.sortRules) {
    if (!rule.enabled) continue;
    if (rule.variants.includes(kibo.variant)) {
      return rule;
    }
  }
  return null;
}

/**
 * 评估单只奇波在当前配置下的处理动作。
 */
export function evaluateKiboDecision(
  kibo: KiboInspectSample,
  config: KiboRanchConfig
): KiboDecisionResult {
  const maxRank = getMaxStatRank(kibo.stats);
  const sortRule = checkSortMatch(kibo, config);

  if (sortRule) {
    const cabinName =
      config.cabinNames[sortRule.targetCabin] || `${sortRule.targetCabin}号小屋`;
    return {
      action: "sort",
      targetCabin: sortRule.targetCabin,
      targetCabinName: cabinName,
      matchedRuleId: sortRule.id,
      maxRank,
      reason: `品种「${kibo.variant}」匹配整理规则，移入「${cabinName}」`,
    };
  }
  return {
    action: "keep",
    maxRank,
    reason: `品种「${kibo.variant}」未匹配整理规则，保留在原位`,
  };
}

/** 安全解析保存的配置 JSON，缺少字段时用默认值补齐 */
export function parseKiboRanchConfig(raw: string | null | undefined): KiboRanchConfig {
  const fallback = createDefaultKiboRanchConfig();
  if (!raw) return fallback;
  try {
    const parsed = JSON.parse(raw) as Partial<KiboRanchConfig>;

    const sortRules: CabinSortRule[] = Array.isArray(parsed.sortRules)
      ? parsed.sortRules
          .filter((r) => r && typeof r.id === "string" && typeof r.targetCabin === "number")
          .map((r) => ({
            id: r.id,
            enabled: Boolean(r.enabled),
            variants: Array.isArray(r.variants)
              ? r.variants.filter((v): v is SpecialVariant =>
                  SPECIAL_VARIANTS.includes(v as SpecialVariant)
                )
              : [],
            targetCabin: Math.max(1, Math.min(MAX_CABIN_COUNT, Math.round(r.targetCabin))),
            note: typeof r.note === "string" ? r.note : undefined,
          }))
      : fallback.sortRules;

    const cabinNames: Record<number, string> = { ...DEFAULT_CABIN_NAMES };
    if (parsed.cabinNames && typeof parsed.cabinNames === "object") {
      for (let i = 1; i <= MAX_CABIN_COUNT; i++) {
        const val = (parsed.cabinNames as Record<string, unknown>)[String(i)];
        if (typeof val === "string" && val.trim()) {
          cabinNames[i] = val.trim().slice(0, 16);
        }
      }
    }

    return {
      version: 1,
      sortRules,
      cabinNames,
    };
  } catch {
    return fallback;
  }
}
