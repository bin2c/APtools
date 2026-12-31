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
  pityLimit = 90,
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

function toSafeInt32(val: unknown, fallback = 0): number {
  if (typeof val === "number") {
    if (!Number.isFinite(val)) return fallback;
    const t = Math.trunc(val);
    return Math.max(-2147483647, Math.min(2147483647, t));
  }
  if (typeof val === "string") {
    const trimmed = val.trim();
    if (!trimmed) return fallback;
    if (/^-?\d+(\.\d+)?$/.test(trimmed)) {
      const n = Math.trunc(Number(trimmed));
      if (Number.isFinite(n)) {
        return Math.max(-2147483647, Math.min(2147483647, n));
      }
    }
  }
  return fallback;
}

const VALID_GACHA_CODES = new Set<number>(GACHA_CATEGORIES.map((c) => c.code));

function normalizeGachaType(rawType: unknown, poolName = ""): number {
  const num = toSafeInt32(rawType, -1);
  if (VALID_GACHA_CODES.has(num)) return num;
  // Common UIGF / third-party numeric pool aliases
  if (num === 301 || num === 400 || num === 11) return 1;
  if (num === 302 || num === 12) return 2;
  if (num === 100) return 8;
  if (num === 200) return 9;

  const text = `${String(rawType ?? "")} ${poolName}`.trim().toLowerCase();
  if (text.includes("新手") || text.includes("novice") || text.includes("beginner")) return 8;
  if (text.includes("灵子常驻") || (text.includes("常驻") && (text.includes("灵子") || text.includes("武器")))) return 10;
  if (text.includes("角色常驻") || text.includes("恒常") || text.includes("常驻") || text.includes("standard")) return 9;
  if (text.includes("羁点") || text.includes("灵子") || text.includes("武器") || text.includes("weapon") || text.includes("echo")) return 2;
  if (text.includes("弦定") || text.includes("角色") || text.includes("限定") || text.includes("character") || text.includes("up")) return 1;
  return 1;
}

function normalizeStars(rawStars: unknown, rawRarity: unknown): number {
  const direct = toSafeInt32(rawStars, -1);
  if (direct >= 3 && direct <= 5) return direct;
  const s = String(rawStars ?? "").trim().toUpperCase();
  if (s.includes("5") || s.includes("五") || s === "SSR" || s === "UR" || s.includes("金")) return 5;
  if (s.includes("4") || s.includes("四") || s === "SR" || s.includes("紫")) return 4;
  if (s.includes("3") || s.includes("三") || s === "R" || s.includes("蓝")) return 3;
  const rar = toSafeInt32(rawRarity, -1);
  if (rar >= 2 && rar <= 4) return rar + 1;
  if (rar >= 3 && rar <= 5) return rar;
  return 3;
}

function normalizeItemType(rawType: unknown): number {
  const num = toSafeInt32(rawType, -1);
  if (num === 1 || num === 9) return num;
  const s = String(rawType ?? "").trim().toLowerCase();
  if (s === "角色" || s === "character" || s === "char" || s === "hero") return 1;
  if (s === "灵子" || s === "武器" || s === "weapon" || s === "echo" || s === "item") return 9;
  return 9;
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
 * 3) UIGF v4.x (`azur_promilia[]` / `promilia[]` / `ap[]` / `lsxy[]` / `accounts[]`)
 * 4) UIGF v3 (`info.uid` + `list[]`, or wrapped `data.list[]` / `data.records[]`)
 * 5) Pool-grouped objects / raw top-level JSON record arrays
 */
export function parseGachaImportJson(rawText: string, fallbackUid = "local-uid"): ParsedGachaImport {
  const clean = rawText.replace(/^\uFEFF/, "").trim();
  if (!clean) {
    throw new Error("文件内容为空");
  }
  const parsedRaw: unknown = JSON.parse(clean);

  // Unwrap top-level raw array `[...]` into `{ list: [...] }`
  let rootObj: Record<string, unknown>;
  let isRawArray = false;
  if (Array.isArray(parsedRaw)) {
    isRawArray = true;
    rootObj = { list: parsedRaw };
  } else if (parsedRaw && typeof parsedRaw === "object") {
    rootObj = parsedRaw as Record<string, unknown>;
  } else {
    throw new Error("JSON 顶层结构必须是对象或数组");
  }

  // Unwrap common `{ code: 0, data: { ... } }` envelope when outer has no records/list
  const innerData =
    rootObj.data && typeof rootObj.data === "object" && !Array.isArray(rootObj.data)
      ? (rootObj.data as Record<string, unknown>)
      : null;
  const data =
    !Array.isArray(rootObj.records) &&
    !Array.isArray(rootObj.batches) &&
    !Array.isArray(rootObj.list) &&
    innerData
      ? { ...rootObj, ...innerData }
      : Array.isArray(rootObj.data) && !Array.isArray(rootObj.records) && !Array.isArray(rootObj.list)
        ? { ...rootObj, list: rootObj.data }
        : rootObj;

  const accountObj = (data.account as Record<string, unknown> | undefined) ?? {};
  const infoObj = (data.info as Record<string, unknown> | undefined) ?? {};
  const defaultUid =
    String(accountObj.uid ?? infoObj.uid ?? data.uid ?? fallbackUid).trim() || fallbackUid;

  const records: GachaRecord[] = [];
  const seen = new Set<string>();

  const pushUnique = (rec: GachaRecord) => {
    const key = `${rec.uid}:${rec.recordId}:${rec.rewardIndex}`;
    if (seen.has(key)) return;
    seen.add(key);
    records.push(rec);
  };

  const pushRawRecord = (
    r: Record<string, unknown>,
    idx: number,
    accUid: string,
    defaultSource: string,
    poolOverride?: { gachaType?: unknown; poolName?: string },
  ) => {
    const poolNameRaw = String(
      r.pool_name ?? r.poolName ?? poolOverride?.poolName ?? "",
    ).trim();
    const gachaType = normalizeGachaType(
      r.uigf_gacha_type ?? r.gacha_type ?? r.gachaType ?? poolOverride?.gachaType,
      poolNameRaw,
    );
    const poolId = toSafeInt32(r.pool_id ?? r.poolId, gachaType * 1000 + 1);
    const poolName = poolNameRaw || CATEGORY_NAME_MAP[gachaType] || `卡池 ${gachaType}`;
    const recordId = String(r.record_id ?? r.recordId ?? r.id ?? `rec-${idx}`).trim() || `rec-${idx}`;
    const rewardIndex = Math.max(0, toSafeInt32(r.reward_index ?? r.rewardIndex, 0));
    const itemType = normalizeItemType(r.item_type ?? r.itemType);
    const itemId = Math.max(0, toSafeInt32(r.item_id ?? r.itemId, 0));
    const itemName = String(r.name ?? r.itemName ?? r.item_name ?? r.title ?? "未知物品").trim() || "未知物品";
    const stars = normalizeStars(r.stars ?? r.rank_type ?? r.rank ?? r.rarity, r.rarity_raw);
    const { unix, utc8 } = parseTimestamp(
      r.gacha_time_raw ?? r.pulledAtUnix ?? r.timestamp ?? r.time ?? r.created_at,
      r.display_time_utc8 ?? r.displayTimeUtc8 ?? r.time ?? r.created_at,
    );
    const recUid = String(r.uid ?? accUid).trim() || accUid;

    pushUnique({
      uid: recUid,
      recordId,
      rewardIndex,
      gachaType,
      poolId,
      poolName,
      itemType,
      itemId,
      itemName,
      stars,
      pulledAtUnix: unix,
      displayTimeUtc8: utc8,
      source: String(r.source ?? defaultSource).trim() || defaultSource,
    });
  };

  // Format A: lsxy-gacha / APtools flattened `records` array
  if (Array.isArray(data.records) && data.records.length > 0) {
    const src = data.format === "lsxy-gacha" ? "blue-star-import" : "json-import";
    for (let i = 0; i < data.records.length; i++) {
      const r = data.records[i];
      if (!r || typeof r !== "object") continue;
      pushRawRecord(r as Record<string, unknown>, i, defaultUid, src);
    }
    if (records.length > 0) {
      return {
        uid: records[0].uid,
        formatLabel: data.format === "lsxy-gacha" ? "蓝色星原小助手观测记录 (lsxy-gacha)" : "APtools 标准 JSON",
        records,
      };
    }
  }

  // Format B: lsxy-gacha `batches` array (nested reward_items)
  if (Array.isArray(data.batches) && data.batches.length > 0) {
    for (let bIdx = 0; bIdx < data.batches.length; bIdx++) {
      const batch = data.batches[bIdx] as Record<string, unknown>;
      if (!batch || typeof batch !== "object") continue;
      const items = Array.isArray(batch.reward_items) ? batch.reward_items : [];
      const batchPoolName = String(batch.pool_name ?? batch.poolName ?? "").trim();
      const gachaType = normalizeGachaType(batch.gacha_type ?? batch.gachaType, batchPoolName);
      const poolId = toSafeInt32(batch.pool_id ?? batch.poolId, gachaType * 1000 + 1);
      const poolName = batchPoolName || CATEGORY_NAME_MAP[gachaType] || `卡池 ${gachaType}`;
      const recordId = String(batch.record_id ?? batch.recordId ?? `batch-${bIdx}`).trim() || `batch-${bIdx}`;
      const { unix, utc8 } = parseTimestamp(
        batch.gacha_time_raw ?? batch.time,
        batch.display_time_utc8 ?? batch.time,
      );

      items.forEach((rawItem, idx) => {
        if (!rawItem || typeof rawItem !== "object") return;
        const it = rawItem as Record<string, unknown>;
        pushUnique({
          uid: String(batch.uid ?? defaultUid).trim() || defaultUid,
          recordId,
          rewardIndex: Math.max(0, toSafeInt32(it.reward_index ?? it.rewardIndex, idx)),
          gachaType,
          poolId,
          poolName,
          itemType: normalizeItemType(it.item_type ?? it.itemType),
          itemId: Math.max(0, toSafeInt32(it.item_id ?? it.itemId, 0)),
          itemName: String(it.name ?? it.itemName ?? it.item_name ?? "未知物品").trim() || "未知物品",
          stars: normalizeStars(it.stars ?? it.rank_type ?? it.rarity, it.rarity_raw),
          pulledAtUnix: unix,
          displayTimeUtc8: utc8,
          source: "blue-star-import",
        });
      });
    }
    if (records.length > 0) {
      return { uid: records[0].uid, formatLabel: "蓝色星原小助手批次记录 (batches)", records };
    }
  }

  // Format C: UIGF v4.x multi-account array (`azur_promilia` / `promilia` / `ap` / `lsxy` / `accounts` / `hk4e` / `hkrpg` / `nap`)
  const uigfV4Keys = ["azur_promilia", "promilia", "ap", "lsxy", "accounts", "hk4e", "hkrpg", "nap", "zzz"];
  for (const key of uigfV4Keys) {
    const arr = data[key];
    if (!Array.isArray(arr) || arr.length === 0) continue;
    for (const acc of arr) {
      if (!acc || typeof acc !== "object") continue;
      const accObj = acc as Record<string, unknown>;
      const accUid = String(accObj.uid ?? defaultUid).trim() || defaultUid;
      const list = Array.isArray(accObj.list)
        ? accObj.list
        : Array.isArray(accObj.records)
          ? accObj.records
          : [];
      for (let i = 0; i < list.length; i++) {
        const item = list[i];
        if (!item || typeof item !== "object") continue;
        pushRawRecord(item as Record<string, unknown>, i, accUid, "uigf-v4-import");
      }
    }
    if (records.length > 0) {
      return { uid: records[0].uid, formatLabel: `UIGF v4 抽卡记录 (${key})`, records };
    }
  }

  // Format D: UIGF v3 / generic `list` array (or unwrapped raw top-level array)
  const uigfList = Array.isArray(data.list) ? data.list : null;
  if (uigfList && uigfList.length > 0) {
    uigfList.forEach((raw, idx) => {
      if (!raw || typeof raw !== "object") return;
      pushRawRecord(raw as Record<string, unknown>, idx, defaultUid, isRawArray ? "json-import" : "uigf-import");
    });
    if (records.length > 0) {
      return {
        uid: records[0].uid,
        formatLabel: isRawArray ? "JSON 抽卡记录数组" : "UIGF 标准抽卡记录",
        records,
      };
    }
  }

  // Format E: Pool-grouped `pools` array or map keyed by pool ID/name (e.g. `{ "1": [...], "9": [...] }`)
  if (Array.isArray(data.pools)) {
    for (const poolEntry of data.pools) {
      if (!poolEntry || typeof poolEntry !== "object") continue;
      const pObj = poolEntry as Record<string, unknown>;
      const pList = Array.isArray(pObj.records)
        ? pObj.records
        : Array.isArray(pObj.list)
          ? pObj.list
          : [];
      const pType = pObj.gacha_type ?? pObj.gachaType ?? pObj.code ?? pObj.id;
      const pName = String(pObj.pool_name ?? pObj.poolName ?? pObj.name ?? "").trim();
      pList.forEach((raw, idx) => {
        if (!raw || typeof raw !== "object") return;
        pushRawRecord(raw as Record<string, unknown>, idx, defaultUid, "json-import", {
          gachaType: pType,
          poolName: pName,
        });
      });
    }
    if (records.length > 0) {
      return { uid: records[0].uid, formatLabel: "分池 JSON 抽卡记录", records };
    }
  }

  // Fallback: object whose values are arrays of pull objects keyed by pool code/name
  for (const [k, v] of Object.entries(data)) {
    if (!Array.isArray(v) || v.length === 0) continue;
    const sample = v[0];
    if (!sample || typeof sample !== "object") continue;
    const sObj = sample as Record<string, unknown>;
    if ("name" in sObj || "itemName" in sObj || "item_name" in sObj || "stars" in sObj || "rank_type" in sObj) {
      v.forEach((raw, idx) => {
        if (!raw || typeof raw !== "object") return;
        pushRawRecord(raw as Record<string, unknown>, idx, defaultUid, "json-import", {
          gachaType: k,
          poolName: k,
        });
      });
    }
  }
  if (records.length > 0) {
    return { uid: records[0].uid, formatLabel: "通用 JSON 抽卡记录", records };
  }

  throw new Error("无法识别该 JSON 格式（支持蓝色星原小助手 JSON、APtools 备份、UIGF v3/v4 及分池 JSON）");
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
    maxCurrentPityPool?.category.pityLimit ?? 90,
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
        export_app_version: "1.1.0",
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
