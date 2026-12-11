/** 坐骑数据（来源：官方概率公示「坐骑奇波速度」，经 tools/fetch_mounts.py 抽取）。 */

export interface SpeedTier {
  multLow: number | null;
  multHigh: number | null;
  /** 基础速度 800 时的实际速度区间 */
  speedLow: number | null;
  speedHigh: number | null;
  prob: number | null;
}

export interface MountEntry {
  name: string;
  /** 陆行 / 飞行 / 游泳 */
  moves: string[];
  run: number | null;
  fly: number | null;
  swim: number | null;
  /** 固定获取（剧情 / 任务 / 活动赠送，速度不可随机） */
  fixed: boolean;
  note: string | null;
}

export interface MountsData {
  generatedAt: string;
  source: string;
  pageTitle: string;
  pageUrl: string;
  baseSpeed: number;
  speedTiers: SpeedTier[];
  mounts: MountEntry[];
}

export const MOUNTS_DATA_URL = "/mounts.json";

let cached: MountsData | null = null;

export async function loadMountsData(): Promise<MountsData> {
  if (cached) return cached;
  const res = await fetch(MOUNTS_DATA_URL, { cache: "no-cache" });
  if (!res.ok) throw new Error(`读取坐骑数据失败（HTTP ${res.status}）`);
  const data = (await res.json()) as MountsData;
  if (!Array.isArray(data.mounts) || data.mounts.length === 0) {
    throw new Error("坐骑数据为空，请先运行 tools/fetch_mounts.py");
  }
  cached = data;
  return data;
}

export const MOVE_COLOR: Record<string, string> = {
  陆行: "var(--success)",
  飞行: "var(--accent)",
  游泳: "var(--warning)",
};

/** 该奇波最快的移动速度（用于排序/亮点） */
export function topSpeed(mount: MountEntry): number {
  return Math.max(mount.run ?? 0, mount.fly ?? 0, mount.swim ?? 0);
}

/** 速度分档配色：900+ 金、800+ 绿、700+ 蓝、其余灰 */
export function speedTone(speed: number): { bg: string; fg: string } {
  if (speed >= 900) return { bg: "rgba(245, 196, 81, 0.9)", fg: "#3a2a00" };
  if (speed >= 800) return { bg: "rgba(52, 211, 153, 0.28)", fg: "var(--text-primary)" };
  if (speed >= 700) return { bg: "rgba(110, 168, 254, 0.22)", fg: "var(--text-primary)" };
  return { bg: "transparent", fg: "var(--text-secondary)" };
}
