/** 底座数值（来源：NGA《蓝原数据机制导论》§6.6.2 / §6.6.3 / §6.6.4，经 tools/fetch_mechanics.py 蒸馏）。 */

export interface MechanicsRankRow {
  rank: number;
  name: string;
  moves: string[];
  base: number;
  panelMax: number;
  sprintPeak: number;
  burst: number;
  cooldown: number;
  note: string | null;
}

export interface MechanicsCore {
  source: string;
  sourceTitle: string;
  generatedAt: string;
  unit: { pointsPerMps: number; note: string };
  formula: { panel: string; sprint: string };
  rideBonus: { steps: Array<{ name: string; value: number }>; max: number; note: string };
  individualRoll: {
    min: number;
    max: number;
    tiers: Array<{ label: string; range: number[]; share: number }>;
    fixedCount: number;
    note: string;
  };
  satiety: Array<{ min: number; factor: number; label: string; note: string }>;
  sprint: { base: number; cooldownDefault: number; cooldownRange: number[]; note: string };
  overrides: Record<string, { burst: number; cooldown: number; note: string }>;
  highlights: string[];
  ranking: MechanicsRankRow[];
}

export const MECHANICS_DATA_URL = "/mechanics-core.json";

let cached: MechanicsCore | null = null;

export async function loadMechanicsCore(): Promise<MechanicsCore> {
  if (cached) return cached;
  const res = await fetch(MECHANICS_DATA_URL, { cache: "no-cache" });
  if (!res.ok) throw new Error(`读取底座数值失败（HTTP ${res.status}）`);
  const data = (await res.json()) as MechanicsCore;
  if (!Array.isArray(data.ranking) || data.ranking.length === 0) {
    throw new Error("底座数值为空，请先运行 tools/fetch_mechanics.py");
  }
  cached = data;
  return data;
}
