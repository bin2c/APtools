import {
  DEFAULT_SKILL_CAST_TARGET,
  DEFAULT_STAR_BOND_TARGET,
  type KiboCatalogItem,
  type KiboProgressEntry,
} from "@/types/kibo";

export interface KiboSummaryStats {
  totalSpecies: number;
  completedCount: number;
  unfinishedForSilverCount: number;
  skillPendingCount: number;
  starBondCompletedCount: number;
  starBondPendingCount: number;
  bothCompletedCount: number;
  notStartedCount: number;
  inProgressCount: number;
  shinyCount: number;
  totalCastsCompleted: number;
  totalCastsTarget: number;
  completionPct: number;
}

/** 提取图鉴编号数值，用于排序 NO.1, NO.2, ..., NO.13, NO.13A */
export function parseCodexOrder(codexNo?: string): [number, string] {
  if (!codexNo) return [999_999, ""];
  const m = codexNo.toUpperCase().match(/(\d+)([A-Z]*)/);
  if (!m) return [999_999, codexNo];
  return [Number.parseInt(m[1], 10), m[2] || ""];
}

/**
 * 将本地野生分布图鉴（kibo-catalog.json）与自动识别出的星临图志独占奇波（如小芽狐、河狸大师等）合并为统一列表。
 */
export function mergeCatalogWithProgress(
  catalog: KiboCatalogItem[],
  progressList: KiboProgressEntry[],
): KiboCatalogItem[] {
  const catalogIds = new Set(catalog.map((c) => c.id));
  const catalogCodex = new Set(
    catalog
      .map((c) => (c.codexNo || "").trim().toUpperCase())
      .filter(Boolean),
  );
  const catalogNames = new Map(catalog.map((c) => [c.name, c.id]));
  const extras: KiboCatalogItem[] = [];

  for (const p of progressList) {
    if (catalogIds.has(p.kiboId)) continue;
    const cleanCodex = (p.codexNo || "").trim().toUpperCase();
    if (cleanCodex && catalogCodex.has(cleanCodex)) continue;
    const cleanName = (p.name || "").trim();
    if (!cleanCodex && cleanName && catalogNames.has(cleanName)) continue;
    extras.push({
      id: p.kiboId,
      name: cleanName || p.codexNo || p.kiboId,
      codexNo: cleanCodex || undefined,
      elements: [],
      isBoss: false,
      conditions: ["星临图志识别"],
      regions: [],
      spawnCount: 0,
      spawns: [],
      maxStarLevel: 3,
    });
  }

  return [...extras, ...catalog];
}

export function isExclusiveKibo(
  item: Pick<KiboCatalogItem, "partnerRole" | "conditions">,
): boolean {
  return (
    Boolean(item.partnerRole) ||
    (item.conditions ?? []).some((cond) => cond.includes("专属"))
  );
}

export function getStarBondTarget(
  item: Pick<KiboCatalogItem, "partnerRole" | "conditions">,
  progressTarget?: number,
): number {
  return isExclusiveKibo(item)
    ? 1
    : Math.max(1, progressTarget ?? DEFAULT_STAR_BOND_TARGET);
}

export function computeKiboStats(
  catalog: KiboCatalogItem[],
  progressMap: Map<string, KiboProgressEntry>,
  defaultTarget = DEFAULT_SKILL_CAST_TARGET,
): KiboSummaryStats {
  const totalSpecies = catalog.length;
  let completedCount = 0;
  let skillPendingCount = 0;
  let starBondCompletedCount = 0;
  let starBondPendingCount = 0;
  let bothCompletedCount = 0;
  let notStartedCount = 0;
  let inProgressCount = 0;
  let shinyCount = 0;
  let totalCastsCompleted = 0;
  let totalCastsTarget = 0;

  for (const item of catalog) {
    const p = progressMap.get(item.id);
    const target = Math.max(1, p?.targetCasts ?? defaultTarget);
    const casts = Math.max(0, p?.skillCasts ?? 0);
    const bondTarget = getStarBondTarget(item, p?.starBondTarget);
    const bondCount = Math.min(bondTarget, Math.max(0, p?.starBondCount ?? 0));

    totalCastsTarget += target;
    totalCastsCompleted += Math.min(casts, target);

    const skillDone = casts >= target;
    const bondDone = bondCount >= bondTarget;

    if (skillDone) {
      completedCount += 1;
    } else {
      skillPendingCount += 1;
      if (casts === 0) {
        notStartedCount += 1;
      } else {
        inProgressCount += 1;
      }
    }

    if (bondDone) {
      starBondCompletedCount += 1;
    } else {
      starBondPendingCount += 1;
    }

    if (skillDone && bondDone) {
      bothCompletedCount += 1;
    }

    if (p?.shinyOwned) shinyCount += 1;
  }

  return {
    totalSpecies,
    completedCount,
    unfinishedForSilverCount: Math.max(0, totalSpecies - completedCount),
    skillPendingCount,
    starBondCompletedCount,
    starBondPendingCount,
    bothCompletedCount,
    notStartedCount,
    inProgressCount,
    shinyCount,
    totalCastsCompleted,
    totalCastsTarget,
    completionPct:
      totalCastsTarget > 0 ? Math.round((totalCastsCompleted / totalCastsTarget) * 1000) / 10 : 0,
  };
}

export function parseKiboProgressImport(
  rawText: string,
  defaultTarget = DEFAULT_SKILL_CAST_TARGET,
): KiboProgressEntry[] {
  const clean = rawText.replace(/^\uFEFF/, "").trim();
  const parsed = JSON.parse(clean) as unknown;
  const arr = Array.isArray(parsed)
    ? parsed
    : parsed && typeof parsed === "object" && Array.isArray((parsed as Record<string, unknown>).entries)
      ? ((parsed as Record<string, unknown>).entries as unknown[])
      : null;

  if (!arr) {
    throw new Error("无效的奇波图鉴备份文件格式");
  }
  const now = new Date().toISOString();
  const out: KiboProgressEntry[] = [];
  for (const raw of arr) {
    if (!raw || typeof raw !== "object") continue;
    const o = raw as Record<string, unknown>;
    const kiboId = String(o.kiboId ?? o.kibo_id ?? o.id ?? "").trim();
    if (!kiboId) continue;
    const targetCasts = Math.max(1, Math.floor(Number(o.targetCasts ?? o.target_casts ?? defaultTarget)));
    const skillCasts = Math.max(0, Math.floor(Number(o.skillCasts ?? o.skill_casts ?? 0)));
    const starBondTarget = Math.max(
      1,
      Math.floor(Number(o.starBondTarget ?? o.star_bond_target ?? DEFAULT_STAR_BOND_TARGET)),
    );
    const starBondCount = Math.max(
      0,
      Math.min(starBondTarget, Math.floor(Number(o.starBondCount ?? o.star_bond_count ?? 0))),
    );
    out.push({
      kiboId,
      skillCasts,
      targetCasts,
      shinyOwned: Boolean(o.shinyOwned ?? o.shiny_owned ?? false),
      pinned: Boolean(o.pinned ?? false),
      codexNo: typeof o.codexNo === "string" ? o.codexNo : undefined,
      name: typeof o.name === "string" ? o.name : undefined,
      rankLabel: typeof o.rankLabel === "string" ? o.rankLabel : undefined,
      unlocked: typeof o.unlocked === "boolean" ? o.unlocked : true,
      skillMissionTarget: Math.max(
        1,
        Math.floor(Number(o.skillMissionTarget ?? o.skill_mission_target ?? targetCasts)),
      ),
      starBondCount,
      starBondTarget,
      levelCurrent: Math.max(0, Math.floor(Number(o.levelCurrent ?? o.level_current ?? 0))),
      levelTarget: Math.max(0, Math.floor(Number(o.levelTarget ?? o.level_target ?? 0))),
      potentialCount: Math.max(0, Math.floor(Number(o.potentialCount ?? o.potential_count ?? 0))),
      potentialTarget: Math.max(0, Math.floor(Number(o.potentialTarget ?? o.potential_target ?? 0))),
      potentialRank:
        typeof o.potentialRank === "string"
          ? o.potentialRank
          : typeof o.potential_rank === "string"
            ? o.potential_rank
            : undefined,
      updatedAt: typeof o.updatedAt === "string" ? o.updatedAt : now,
    });
  }
  if (out.length === 0) {
    throw new Error("备份文件中没有可恢复的奇波技能次数记录");
  }
  return out;
}
