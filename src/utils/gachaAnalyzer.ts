import {
  CATEGORY_NAME_MAP,
  GACHA_CATEGORIES,
  type FiveStarPull,
  type GachaOverviewAnalysis,
  type GachaRecord,
  type LuckTitleBadge,
  type PoolAnalysis,
} from "@/types/gacha";

export function evaluateGachaLuckTitle(
  avgPity: number | null,
  expectedPity: number,
  currentPity = 0,
  pityLimit = 80,
): LuckTitleBadge {
  if (avgPity === null || expectedPity <= 0) {
    if (pityLimit > 0 && currentPity >= Math.round(pityLimit * 0.85)) {
      return {
        title: "蓄力待爆",
        subtitle: `已垫 ${currentPity} 抽，即将触发保底出金`,
        color: "#B45309",
        bg: "rgba(245, 158, 11, 0.14)",
        border: "rgba(245, 158, 11, 0.38)",
      };
    }
    return {
      title: "尚待出金",
      subtitle: currentPity > 0 ? `当前已垫 ${currentPity} 抽，暂未出金` : "暂无五星数据",
      color: "#64748B",
      bg: "rgba(100, 116, 139, 0.12)",
      border: "rgba(100, 116, 139, 0.25)",
    };
  }

  const ratio = avgPity / expectedPity;
  const diff = Math.round((expectedPity - avgPity) * 10) / 10;
  const diffLabel =
    diff > 0 ? `低于期望 ${diff} 抽` : diff < 0 ? `高于期望 ${Math.abs(diff)} 抽` : "与期望持平";

  if (ratio <= 0.48) {
    return {
      title: "究极欧皇",
      subtitle: `天选之子 · ${diffLabel}`,
      color: "#7C3AED",
      bg: "rgba(139, 92, 246, 0.14)",
      border: "rgba(139, 92, 246, 0.42)",
    };
  }
  if (ratio <= 0.68) {
    return {
      title: "大欧皇",
      subtitle: `金光频闪 · ${diffLabel}`,
      color: "#047857",
      bg: "rgba(16, 185, 129, 0.14)",
      border: "rgba(16, 185, 129, 0.38)",
    };
  }
  if (ratio <= 0.90) {
    return {
      title: "欧皇",
      subtitle: `出金飞快 · ${diffLabel}`,
      color: "#15803D",
      bg: "rgba(34, 197, 94, 0.14)",
      border: "rgba(34, 197, 94, 0.35)",
    };
  }
  if (ratio <= 1.06) {
    return {
      title: "稳健旅者",
      subtitle: `贴近期望 · ${diffLabel}`,
      color: "#0369A1",
      bg: "rgba(14, 165, 233, 0.13)",
      border: "rgba(14, 165, 233, 0.32)",
    };
  }
  if (ratio <= 1.15) {
    return {
      title: "略非旅者",
      subtitle: `小幅超标 · ${diffLabel}`,
      color: "#B45309",
      bg: "rgba(245, 158, 11, 0.14)",
      border: "rgba(245, 158, 11, 0.35)",
    };
  }
  if (ratio <= 1.23) {
    return {
      title: "非酋",
      subtitle: `保底常客 · ${diffLabel}`,
      color: "#C2410C",
      bg: "rgba(249, 115, 22, 0.14)",
      border: "rgba(249, 115, 22, 0.38)",
    };
  }
  return {
    title: "大非酋",
    subtitle: `吃满水位 · ${diffLabel}`,
    color: "#B91C1C",
    bg: "rgba(239, 68, 68, 0.14)",
    border: "rgba(239, 68, 68, 0.40)",
  };
}

function toIsoUtc8(unixSec: number): string {
  const d = new Date((unixSec + 8 * 3600) * 1000);
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${d.getUTCFullYear()}-${pad(d.getUTCMonth() + 1)}-${pad(d.getUTCDate())}T${pad(d.getUTCHours())}:${pad(d.getUTCMinutes())}:${pad(d.getUTCSeconds())}+08:00`;
}

function parseTimestamp(rawTime: unknown, displayTime: unknown): { unix: number; utc8: string } {
  if (typeof rawTime === "number" && Number.isFinite(rawTime) && rawTime > 1_000_000_000) {
    const unix = Math.floor(rawTime > 10_000_000_000 ? rawTime / 1000 : rawTime);
    return {
      unix,
      utc8: typeof displayTime === "string" && displayTime ? displayTime : toIsoUtc8(unix),
    };
  }
  if (typeof rawTime === "string" && /^\d{10,13}$/.test(rawTime.trim())) {
    const n = Number(rawTime.trim());
    const unix = Math.floor(n > 10_000_000_000 ? n / 1000 : n);
    return {
      unix,
      utc8: typeof displayTime === "string" && displayTime ? displayTime : toIsoUtc8(unix),
    };
  }
  const str = (typeof displayTime === "string" ? displayTime : typeof rawTime === "string" ? rawTime : "").trim();
  if (str) {
    const hasTz = /(?:Z|[+-]\d{2}:?\d{2})$/i.test(str);
    const normalized = str.includes("T") ? str : str.replace(" ", "T");
    const parsed = Date.parse(hasTz ? normalized : `${normalized}+08:00`);
    if (Number.isFinite(parsed)) {
      const unix = Math.floor(parsed / 1000);
      return { unix, utc8: toIsoUtc8(unix) };
    }
  }
  const nowUnix = Math.floor(Date.now() / 1000);
  return { unix: nowUnix, utc8: toIsoUtc8(nowUnix) };
}

export interface ParsedGachaImport {
  uid: string;
  formatLabel: string;
  records: GachaRecord[];
}

/**
 * Parses:
 * 1) 蓝色星原小助手 `lsxy-gacha` JSON (records[] or batches[])
 * 2) APtools exported JSON
 * 3) UIGF-compatible JSON (`info.uid` + `list[]` or `azur_promilia[]`)
 */
export function parseGachaImportJson(rawText: string, fallbackUid = "local-uid"): ParsedGachaImport {
  const clean = rawText.replace(/^\uFEFF/, "").trim();
  if (!clean) {
    throw new Error("文件内容为空");
  }
  const data = JSON.parse(clean) as Record<string, unknown>;
  const accountObj = (data.account as Record<string, unknown> | undefined) ?? {};
  const infoObj = (data.info as Record<string, unknown> | undefined) ?? {};
  const uid = String(accountObj.uid ?? infoObj.uid ?? data.uid ?? fallbackUid).trim() || fallbackUid;

  const records: GachaRecord[] = [];
  const seen = new Set<string>();

  const pushUnique = (rec: GachaRecord) => {
    const key = `${rec.recordId}:${rec.rewardIndex}`;
    if (seen.has(key)) return;
    seen.add(key);
    records.push(rec);
  };

  // Format A: lsxy-gacha / APtools flattened `records` array
  if (Array.isArray(data.records) && data.records.length > 0) {
    for (let i = 0; i < data.records.length; i++) {
      const r = data.records[i] as Record<string, unknown>;
      const gachaType = Number(r.gacha_type ?? r.gachaType ?? 1);
      const poolId = Number(r.pool_id ?? r.poolId ?? gachaType * 1000 + 1);
      const poolName = String(r.pool_name ?? r.poolName ?? CATEGORY_NAME_MAP[gachaType] ?? `卡池 ${gachaType}`);
      const recordId = String(r.record_id ?? r.recordId ?? r.id ?? `rec-${i}`);
      const rewardIndex = Number(r.reward_index ?? r.rewardIndex ?? 0);
      const itemType = Number(r.item_type ?? r.itemType ?? 9);
      const itemId = Number(r.item_id ?? r.itemId ?? 0);
      const itemName = String(r.name ?? r.itemName ?? r.item_name ?? "未知物品");
      const stars = Number(r.stars ?? r.rank_type ?? (Number(r.rarity_raw ?? 2) + 1));
      const { unix, utc8 } = parseTimestamp(
        r.gacha_time_raw ?? r.pulledAtUnix ?? r.time,
        r.display_time_utc8 ?? r.displayTimeUtc8 ?? r.time,
      );

      pushUnique({
        uid: String(r.uid ?? uid),
        recordId,
        rewardIndex: Number.isFinite(rewardIndex) ? rewardIndex : 0,
        gachaType: Number.isFinite(gachaType) ? gachaType : 1,
        poolId: Number.isFinite(poolId) ? poolId : 0,
        poolName,
        itemType: Number.isFinite(itemType) ? itemType : 9,
        itemId: Number.isFinite(itemId) ? itemId : 0,
        itemName,
        stars: Math.max(3, Math.min(5, Number.isFinite(stars) ? stars : 3)),
        pulledAtUnix: unix,
        displayTimeUtc8: utc8,
        source: String(r.source ?? (data.format === "lsxy-gacha" ? "blue-star-import" : "json-import")),
      });
    }
    return {
      uid,
      formatLabel: data.format === "lsxy-gacha" ? "蓝色星原小助手观测记录 (lsxy-gacha)" : "APtools 标准 JSON",
      records,
    };
  }

  // Format B: lsxy-gacha `batches` array (nested reward_items)
  if (Array.isArray(data.batches) && data.batches.length > 0) {
    for (let bIdx = 0; bIdx < data.batches.length; bIdx++) {
      const batch = data.batches[bIdx] as Record<string, unknown>;
      const items = Array.isArray(batch.reward_items) ? batch.reward_items : [];
      const gachaType = Number(batch.gacha_type ?? 1);
      const poolId = Number(batch.pool_id ?? gachaType * 1000 + 1);
      const poolName = String(batch.pool_name ?? CATEGORY_NAME_MAP[gachaType] ?? `卡池 ${gachaType}`);
      const recordId = String(batch.record_id ?? `batch-${bIdx}`);
      const { unix, utc8 } = parseTimestamp(batch.gacha_time_raw, batch.display_time_utc8);

      items.forEach((rawItem, idx) => {
        const it = rawItem as Record<string, unknown>;
        pushUnique({
          uid,
          recordId,
          rewardIndex: Number(it.reward_index ?? idx),
          gachaType,
          poolId,
          poolName,
          itemType: Number(it.item_type ?? 9),
          itemId: Number(it.item_id ?? 0),
          itemName: String(it.name ?? "未知物品"),
          stars: Math.max(3, Math.min(5, Number(it.stars ?? 3))),
          pulledAtUnix: unix,
          displayTimeUtc8: utc8,
          source: "blue-star-import",
        });
      });
    }
    return { uid, formatLabel: "蓝色星原小助手批次记录 (batches)", records };
  }

  // Format C: UIGF v3/v4 (`list` array)
  const uigfList = Array.isArray(data.list) ? data.list : null;
  if (uigfList && uigfList.length > 0) {
    uigfList.forEach((raw, idx) => {
      const r = raw as Record<string, unknown>;
      const gachaType = Number(r.uigf_gacha_type ?? r.gacha_type ?? 1);
      const recordId = String(r.id ?? `uigf-${idx}`);
      const itemTypeStr = String(r.item_type ?? "");
      const itemType = itemTypeStr === "角色" || itemTypeStr === "1" ? 1 : 9;
      const { unix, utc8 } = parseTimestamp(r.time, r.time);
      pushUnique({
        uid: String(r.uid ?? uid),
        recordId,
        rewardIndex: Number(r.reward_index ?? 0),
        gachaType: Number.isFinite(gachaType) ? gachaType : 1,
        poolId: Number(r.pool_id ?? gachaType * 1000 + 1),
        poolName: String(r.pool_name ?? CATEGORY_NAME_MAP[gachaType] ?? `卡池 ${gachaType}`),
        itemType,
        itemId: Number(r.item_id ?? 0),
        itemName: String(r.name ?? "未知物品"),
        stars: Math.max(3, Math.min(5, Number(r.rank_type ?? r.stars ?? 3))),
        pulledAtUnix: unix,
        displayTimeUtc8: utc8,
        source: "uigf-import",
      });
    });
    return { uid, formatLabel: "UIGF 标准抽卡记录", records };
  }

  throw new Error("无法识别该 JSON 格式（支持蓝色星原小助手观测记录 JSON 与 UIGF JSON）");
}

export function compareChronological(a: GachaRecord, b: GachaRecord): number {
  if (a.pulledAtUnix !== b.pulledAtUnix) return a.pulledAtUnix - b.pulledAtUnix;
  // OCR IDs encode items, not draw positions. Stable sort preserves scan order.
  const aScan = a.source === "ocr-scan";
  const bScan = b.source === "ocr-scan";
  if (aScan || bScan) return Number(aScan) - Number(bScan);
  if (a.recordId !== b.recordId) {
    if (a.recordId.length !== b.recordId.length) return a.recordId.length - b.recordId.length;
    return a.recordId < b.recordId ? -1 : 1;
  }
  return a.rewardIndex - b.rewardIndex;
}

export function analyzeGachaRecords(records: GachaRecord[]): GachaOverviewAnalysis {
  const sorted = [...records].sort(compareChronological);
  const byCat = new Map<number, GachaRecord[]>();
  for (const r of sorted) {
    const arr = byCat.get(r.gachaType) ?? [];
    arr.push(r);
    byCat.set(r.gachaType, arr);
  }

  const pools: PoolAnalysis[] = GACHA_CATEGORIES.map((category) => {
    const list = byCat.get(category.code) ?? [];
    let pity = 0;
    let fiveStarCount = 0;
    let fourStarCount = 0;
    let threeStarCount = 0;
    const fiveStarHistory: FiveStarPull[] = [];

    list.forEach((rec, idx) => {
      pity += 1;
      if (rec.stars === 5) {
        fiveStarCount += 1;
        fiveStarHistory.push({
          recordId: rec.recordId,
          rewardIndex: rec.rewardIndex,
          itemId: rec.itemId,
          itemName: rec.itemName,
          itemType: rec.itemType,
          poolName: rec.poolName,
          gachaType: rec.gachaType,
          pityUsed: pity,
          pullNumber: idx + 1,
          displayTimeUtc8: rec.displayTimeUtc8,
        });
        pity = 0;
      } else if (rec.stars === 4) {
        fourStarCount += 1;
      } else {
        threeStarCount += 1;
      }
    });

    const totalPulls = list.length;
    const pityValues = fiveStarHistory.map((f) => f.pityUsed);
    const avgFiveStarPity =
      pityValues.length > 0
        ? Math.round((pityValues.reduce((a, b) => a + b, 0) / pityValues.length) * 10) / 10
        : null;
    const expectedFiveStarPity = category.expectedPity;
    const expectedFiveStarCount =
      Math.round((totalPulls / Math.max(1, expectedFiveStarPity)) * 100) / 100;
    const luckTitle = evaluateGachaLuckTitle(
      avgFiveStarPity,
      expectedFiveStarPity,
      pity,
      category.pityLimit,
    );

    return {
      category,
      totalPulls,
      fiveStarCount,
      fourStarCount,
      threeStarCount,
      fiveStarRate: totalPulls > 0 ? (fiveStarCount / totalPulls) * 100 : 0,
      fourStarRate: totalPulls > 0 ? (fourStarCount / totalPulls) * 100 : 0,
      currentPity: pity,
      remainingToHardPity: Math.max(0, category.pityLimit - pity),
      avgFiveStarPity,
      expectedFiveStarPity,
      expectedFiveStarCount,
      minFiveStarPity: pityValues.length > 0 ? Math.min(...pityValues) : null,
      maxFiveStarPity: pityValues.length > 0 ? Math.max(...pityValues) : null,
      luckTitle,
      fiveStarHistory,
    };
  });

  const allFiveStarsChrono = pools
    .flatMap((p) => p.fiveStarHistory)
    .sort(
      (a, b) =>
        a.displayTimeUtc8.localeCompare(b.displayTimeUtc8) ||
        a.recordId.localeCompare(b.recordId),
    );

  const totalPulls = pools.reduce((sum, p) => sum + p.totalPulls, 0);
  const fiveStarCount = pools.reduce((sum, p) => sum + p.fiveStarCount, 0);
  const fourStarCount = pools.reduce((sum, p) => sum + p.fourStarCount, 0);
  const threeStarCount = totalPulls - fiveStarCount - fourStarCount;
  const overallAvgFiveStarPity =
    allFiveStarsChrono.length > 0
      ? Math.round(
          (allFiveStarsChrono.reduce((sum, f) => sum + f.pityUsed, 0) / allFiveStarsChrono.length) *
            10,
        ) / 10
      : null;

  const totalWeightedExpectedPity = pools.reduce(
    (sum, p) => sum + p.fiveStarCount * p.expectedFiveStarPity,
    0,
  );
  const overallExpectedFiveStarPity =
    fiveStarCount > 0
      ? Math.round((totalWeightedExpectedPity / fiveStarCount) * 10) / 10
      : 58.3;
  const overallExpectedFiveStarCount =
    Math.round(
      pools.reduce((sum, p) => sum + p.totalPulls / Math.max(1, p.expectedFiveStarPity), 0) * 10,
    ) / 10;
  const maxCurrentPityPool = pools.reduce<PoolAnalysis | null>(
    (best, p) => (!best || p.currentPity > best.currentPity ? p : best),
    null,
  );
  const overallLuckTitle = evaluateGachaLuckTitle(
    overallAvgFiveStarPity,
    overallExpectedFiveStarPity,
    maxCurrentPityPool?.currentPity ?? 0,
    maxCurrentPityPool?.category.pityLimit ?? 80,
  );

  return {
    totalPulls,
    fiveStarCount,
    fourStarCount,
    threeStarCount,
    overallFiveStarRate: totalPulls > 0 ? (fiveStarCount / totalPulls) * 100 : 0,
    overallAvgFiveStarPity,
    overallExpectedFiveStarPity,
    overallExpectedFiveStarCount,
    overallLuckTitle,
    pools,
    allFiveStarsChrono,
  };
}

export function exportGachaPortableJson(uid: string, records: GachaRecord[]): string {
  const sorted = [...records].sort(compareChronological);
  return JSON.stringify(
    {
      format: "aptools-gacha-v1",
      info: {
        uid,
        export_app: "APtools",
        export_app_version: "0.1.0",
        export_timestamp: Math.floor(Date.now() / 1000),
      },
      account: { uid },
      records: sorted,
      list: sorted.map((r) => ({
        id: `${r.recordId}_${r.rewardIndex}`,
        uid: r.uid,
        gacha_type: String(r.gachaType),
        uigf_gacha_type: String(r.gachaType),
        pool_id: r.poolId,
        pool_name: r.poolName,
        item_id: String(r.itemId),
        item_type: r.itemType === 1 ? "角色" : "灵子",
        name: r.itemName,
        rank_type: String(r.stars),
        time: r.displayTimeUtc8.replace("T", " ").replace("+08:00", ""),
      })),
    },
    null,
    2,
  );
}
