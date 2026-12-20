export type BossRegionFilter = "all" | "xysg" | "fls" | "unmapped";

export interface BossCatalogEntry {
  id: string;
  name: string;
  elements: string[];
  regions: string[];
  spawnCount: number;
  conditions: string[];
}

export interface BossQueueEntry {
  id: string;
  enabled: boolean;
  rounds: number;
}

export interface BossQueueConfig {
  regionFilter: BossRegionFilter;
  autoLoot: boolean;
  continuousLoop: boolean;
  defaultRounds: number;
  queue: BossQueueEntry[];
}

export interface ResolvedBossQueueStep {
  order: number;
  boss: BossCatalogEntry;
  rounds: number;
}

const STORAGE_KEY = "aptools.map_boss_queue.v1";

export function clampBossRounds(value: number, fallback = 5): number {
  if (!Number.isFinite(value)) return fallback;
  return Math.max(1, Math.min(99, Math.round(value)));
}

// The two special targets are not flagged isBoss in the general codex.
const priorityNames = ["柯瑞夏", "阿玛尔蒂亚", "怯影之翼", "森彩灵蝶", "铁鬃霸主"];

export function mapBossCatalog(rawItems: unknown[]): BossCatalogEntry[] {
  const entries = extractBossCatalog(rawItems.map(raw => {
    if (!raw || typeof raw !== "object") return raw;
    const name = String((raw as Record<string, unknown>).name ?? "").trim();
    return (priorityNames.includes(name) || name === "星鳐") ? { ...raw, isBoss: true } : raw;
  }));
  const byName = new Map(entries.map(item => [item.name, item]));
  // This field boss has a route but no entry in the Kibo codex.
  if (!byName.has("巨刺凶鸟")) {
    byName.set("巨刺凶鸟", {
      id: "map-boss:巨刺凶鸟", name: "巨刺凶鸟", elements: [],
      regions: ["xysg"], spawnCount: 1, conditions: [],
    });
  }
  return [
    ...priorityNames.flatMap(name => byName.get(name) ?? []),
    ...Array.from(byName.values()).filter(item => !priorityNames.includes(item.name)),
  ];
}

export function mapBossQueue(catalog: BossCatalogEntry[], config: BossQueueConfig) {
  const saved = new Map(config.queue.map(item => [item.id, item.enabled]));
  const defaults = new Set(catalog.filter(b => priorityNames.includes(b.name)).map(b => b.id));
  return reconcileBossQueue(catalog, config.queue, config.defaultRounds).map(item => ({
    ...item,
    enabled: saved.get(item.id) ?? (saved.size === 0 && defaults.has(item.id)),
  }));
}

/** 从 kibo-catalog.json 的 items 提取地图/图鉴首领列表 */
export function extractBossCatalog(rawItems: unknown[]): BossCatalogEntry[] {
  const list: BossCatalogEntry[] = [];
  for (const raw of rawItems) {
    if (!raw || typeof raw !== "object") continue;
    const item = raw as Record<string, unknown>;
    if (item.isBoss !== true) continue;
    const id = String(item.id ?? "").trim();
    const name = String(item.name ?? "").trim();
    if (!id || !name) continue;
    const elements = Array.isArray(item.elements)
      ? item.elements.map((e) => String(e))
      : [];
    const regions = Array.isArray(item.regions)
      ? item.regions.map((r) => String(r))
      : [];
    const conditions = Array.isArray(item.conditions)
      ? item.conditions.map((c) => String(c))
      : [];
    const spawnCount = Number(item.spawnCount ?? (Array.isArray(item.spawns) ? item.spawns.length : 0)) || 0;
    list.push({ id, name, elements, regions, spawnCount, conditions });
  }

  return list.sort((a, b) => {
    const aHasSpawn = a.spawnCount > 0 ? 1 : 0;
    const bHasSpawn = b.spawnCount > 0 ? 1 : 0;
    if (aHasSpawn !== bHasSpawn) return bHasSpawn - aHasSpawn;
    if (b.spawnCount !== a.spawnCount) return b.spawnCount - a.spawnCount;
    return Number(a.id) - Number(b.id);
  });
}

/** 将已保存的队列顺序/开关状态与最新 Boss 目录合并 */
export function reconcileBossQueue(
  catalog: BossCatalogEntry[],
  savedQueue: BossQueueEntry[] = [],
  defaultRounds = 5,
): BossQueueEntry[] {
  const catalogMap = new Map(catalog.map((b) => [b.id, b]));
  const seen = new Set<string>();
  const next: BossQueueEntry[] = [];

  for (const saved of savedQueue) {
    if (!catalogMap.has(saved.id) || seen.has(saved.id)) continue;
    seen.add(saved.id);
    next.push({
      id: saved.id,
      enabled: Boolean(saved.enabled),
      rounds: clampBossRounds(saved.rounds, defaultRounds),
    });
  }

  for (const boss of catalog) {
    if (seen.has(boss.id)) continue;
    next.push({
      id: boss.id,
      enabled: boss.spawnCount > 0,
      rounds: clampBossRounds(defaultRounds, 5),
    });
  }

  return next;
}

/** 调整指定 Boss 在队列中的执行顺序 */
export function moveBossQueueItem(
  queue: BossQueueEntry[],
  bossId: string,
  direction: "up" | "down" | "top",
): BossQueueEntry[] {
  const idx = queue.findIndex((item) => item.id === bossId);
  if (idx < 0) return queue;
  const copy = [...queue];

  if (direction === "top") {
    if (idx === 0) return queue;
    const [picked] = copy.splice(idx, 1);
    copy.unshift(picked);
    return copy;
  }

  const targetIdx = direction === "up" ? idx - 1 : idx + 1;
  if (targetIdx < 0 || targetIdx >= copy.length) return queue;
  const [picked] = copy.splice(idx, 1);
  copy.splice(targetIdx, 0, picked);
  return copy;
}

export function toggleBossQueueEntry(
  queue: BossQueueEntry[],
  bossId: string,
): BossQueueEntry[] {
  return queue.map((item) =>
    item.id === bossId ? { ...item, enabled: !item.enabled } : item,
  );
}

export function setBossQueueEntryRounds(
  queue: BossQueueEntry[],
  bossId: string,
  rounds: number,
): BossQueueEntry[] {
  const safe = clampBossRounds(rounds, 5);
  return queue.map((item) => (item.id === bossId ? { ...item, rounds: safe } : item));
}

export function applyBossBatchSelection(
  queue: BossQueueEntry[],
  catalog: BossCatalogEntry[],
  mode: "all" | "none" | "open_world" | "xysg" | "fls",
): BossQueueEntry[] {
  const map = new Map(catalog.map((b) => [b.id, b]));
  return queue.map((item) => {
    const meta = map.get(item.id);
    if (!meta) return item;
    if (mode === "all") return { ...item, enabled: true };
    if (mode === "none") return { ...item, enabled: false };
    if (mode === "open_world") return { ...item, enabled: meta.spawnCount > 0 };
    return { ...item, enabled: meta.regions.includes(mode) };
  });
}

export function matchesBossRegionFilter(
  boss: BossCatalogEntry,
  filter: BossRegionFilter,
): boolean {
  if (filter === "all") return true;
  if (filter === "unmapped") return boss.spawnCount === 0;
  return boss.regions.includes(filter);
}

/** 按当前队列顺序列出已启用 Boss 的待执行序列 */
export function resolveActiveBossQueue(
  catalog: BossCatalogEntry[],
  queue: BossQueueEntry[],
): ResolvedBossQueueStep[] {
  const map = new Map(catalog.map((b) => [b.id, b]));
  const result: ResolvedBossQueueStep[] = [];
  let order = 1;
  for (const item of queue) {
    if (!item.enabled) continue;
    const boss = map.get(item.id);
    if (!boss) continue;
    result.push({
      order: order++,
      boss,
      rounds: clampBossRounds(item.rounds, 5),
    });
  }
  return result;
}

export function loadSavedBossQueueConfig(): BossQueueConfig {
  const fallback: BossQueueConfig = {
    regionFilter: "all",
    autoLoot: true,
    continuousLoop: false,
    defaultRounds: 5,
    queue: [],
  };
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY);
    if (!raw) return fallback;
    const parsed = JSON.parse(raw) as Partial<BossQueueConfig>;
    return {
      regionFilter:
        parsed.regionFilter === "xysg" ||
        parsed.regionFilter === "fls" ||
        parsed.regionFilter === "unmapped"
          ? parsed.regionFilter
          : "all",
      autoLoot: parsed.autoLoot ?? true,
      continuousLoop: Boolean(parsed.continuousLoop),
      defaultRounds: clampBossRounds(Number(parsed.defaultRounds ?? 5), 5),
      queue: Array.isArray(parsed.queue) ? parsed.queue : [],
    };
  } catch {
    return fallback;
  }
}

export function saveBossQueueConfig(config: BossQueueConfig): void {
  try {
    window.localStorage.setItem(STORAGE_KEY, JSON.stringify(config));
  } catch {
    // ignore storage quota errors
  }
}
