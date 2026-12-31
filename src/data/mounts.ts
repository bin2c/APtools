/**
 * 坐骑数据（来源：promilia.wiki 星原档案室 · 奇波详情，客户端 3217420）。
 *
 * 名单口径：奇波图鉴 215 只里「骑乘类型」不是「不可骑乘」的 50 个形态；
 * 速度取 Lv.1 / 饱腹充足面板值，抓到后再 ×0.92~1.10（30 档）。
 */

export interface MountModeSpeed {
  min: number | null;
  max: number | null;
  /** 基准速度（未随机） */
  base: number | null;
}

export interface MountTrait {
  name: string;
  desc: string;
}

export interface MountSource {
  kind: string;
  title: string;
}

export interface MountEvolutionNode {
  id: string;
  name: string;
  stage: string;
}

export interface MountEntry {
  id: string;
  name: string;
  no: number | null;
  element: string[];
  race: string;
  stage: string;
  size: string;
  role: string;
  height: string;
  homestead: string[];
  traits: MountTrait[];
  /** 陆行 / 飞行 / 游泳 / 滑翔 */
  moves: string[];
  modes: Record<string, MountModeSpeed>;
  run: number | null;
  fly: number | null;
  swim: number | null;
  glide: number | null;
  speedMin: number | null;
  speedMax: number | null;
  /** 固定速度（剧情 / 牵绊奖励，不随机） */
  fixed: boolean;
  skill: { name: string; desc: string } | null;
  acquisition: {
    catchable: boolean;
    maps: string[];
    sources: MountSource[];
    evolvesFrom: { name: string; level: number | null }[];
  };
  evolution: MountEvolutionNode[];
  /** 进化链上的曾用名，搜索时也能命中 */
  aliases: string[];
}

export interface MountsData {
  generatedAt: string;
  source: string;
  sourceUrl: string;
  clientVersion: string;
  speedNote: string;
  ratioMin: number;
  ratioMax: number;
  bands: number;
  baseSpeed: number;
  mounts: MountEntry[];
}

export const MOUNTS_DATA_URL = "/mounts.json";

let cached: MountsData | null = null;

export function invalidateMountsCache(): void {
  cached = null;
}

export async function loadMountsData(force = false): Promise<MountsData> {
  if (force) cached = null;
  try {
    const { hydrateWikiData, getCachedOnlineMounts } = await import("@/services/wikiData");
    await hydrateWikiData().catch(() => {});
    const online = getCachedOnlineMounts();
    if (online) {
      cached = online;
      return online;
    }
  } catch {
    // Fall back to bundled public JSON
  }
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
  滑翔: "var(--text-secondary)",
};

/** 该坐骑的最高面板速度（用于排序/亮点） */
export function topSpeed(mount: MountEntry): number {
  return mount.speedMax ?? Math.max(mount.run ?? 0, mount.fly ?? 0, mount.swim ?? 0);
}

/** 速度分档配色：900+ 金、800+ 绿、700+ 蓝、其余灰 */
export function speedTone(speed: number): { bg: string; fg: string } {
  if (speed >= 900) return { bg: "rgba(245, 196, 81, 0.9)", fg: "#3a2a00" };
  if (speed >= 800) return { bg: "rgba(52, 211, 153, 0.28)", fg: "var(--text-primary)" };
  if (speed >= 700) return { bg: "rgba(110, 168, 254, 0.22)", fg: "var(--text-primary)" };
  return { bg: "transparent", fg: "var(--text-secondary)" };
}

const ELEMENT_COLOR: Record<string, string> = {
  火: "#F97362",
  水: "#4FB6E8",
  风: "#5FD3A6",
  地: "#C9A15E",
  冰: "#7FD8F0",
  雷: "#B79CFF",
  木: "#84C96A",
  光: "#F2D072",
  暗: "#A98BD6",
  无: "#9AA4B2",
};

export function elementColor(element: string): string {
  return ELEMENT_COLOR[element] ?? "#9AA4B2";
}
