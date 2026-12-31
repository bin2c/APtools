/**
 * AI-assisted custom route prompt builder and tolerant parser/validator.
 *
 * Produces native APtools v2 routes (identical schema to built-in 跑图 & 刷闪 routes)
 * so any external AI (ChatGPT, Claude, DeepSeek, Kimi, Doubao, etc.) can author routes
 * that import, preview on the 8192 map, save into routes.json, and run immediately.
 */

import type {
  AutomationRegion,
  AutomationRoute,
  RouteAction,
  RouteKind,
  RouteMode,
  RouteWaypoint,
} from "@/types/automation";
import { CANVAS, routeFromRaw, routeSegments } from "./routeV2Codec";
import type { TeleportBeaconOption } from "./teleportCatalog";

export interface AiPromptOptions {
  region: AutomationRegion;
  kind: "route" | "shiny";
  userGoal?: string;
  teleports: TeleportBeaconOption[];
  pinnedPoints?: Array<{ x: number; y: number; label?: string }>;
  referenceRoute?: AutomationRoute | null;
}

export interface AiParseOptions {
  teleportsByRegion: Record<AutomationRegion, TeleportBeaconOption[]>;
  existingIds?: Iterable<string>;
  fallbackRegion?: AutomationRegion;
  fallbackKind?: RouteKind;
}

export interface AiParseResult {
  routes: AutomationRoute[];
  notes: string[];
  error?: string;
}

const REGION_LABEL: Record<AutomationRegion, string> = {
  xysg: "新芽山谷",
  fls: "弗利斯城邦",
  xll: "夏露露村",
};

const REGION_ALIASES: Record<string, AutomationRegion> = {
  xysg: "xysg",
  新芽山谷: "xysg",
  新芽: "xysg",
  fls: "fls",
  弗利斯城邦: "fls",
  弗利斯: "fls",
  xll: "xll",
  夏露露村: "xll",
  夏露露: "xll",
};

const KIND_ALIASES: Record<string, RouteKind> = {
  route: "route",
  跑图: "route",
  自动跑图: "route",
  扫图: "route",
  shiny: "shiny",
  刷闪: "shiny",
  自动刷闪: "shiny",
  清怪刷闪: "shiny",
  boss: "boss",
  首领: "boss",
};

const MODE_ALIASES: Record<string, RouteMode> = {
  fly: "fly",
  flight: "fly",
  飞行: "fly",
  飞: "fly",
  mount: "mount",
  ride: "mount",
  坐骑: "mount",
  骑乘: "mount",
  walk: "walk",
  foot: "walk",
  步行: "walk",
  走路: "walk",
};

const ACTION_ALIASES: Record<string, RouteAction> = {
  move: "move",
  移动: "move",
  巡航: "move",
  跑图: "move",
  scan_only: "scan_only",
  scan: "scan_only",
  环视: "scan_only",
  只环视: "scan_only",
  扫闪: "scan_only",
  scan_and_fight: "scan_and_fight",
  clear: "scan_and_fight",
  fight: "scan_and_fight",
  清怪: "scan_and_fight",
  环视并清怪: "scan_and_fight",
  刷闪清怪: "scan_and_fight",
  collect: "collect",
  采集: "collect",
  boss_engage: "boss_engage",
  首领开战: "boss_engage",
};

function round1(n: number): number {
  return Math.round(n * 10) / 10;
}

/** Build a complete, self-contained prompt any user can paste into any AI. */
export function buildAiRoutePrompt(opts: AiPromptOptions): string {
  const { region, kind, userGoal, teleports, pinnedPoints = [], referenceRoute } = opts;
  const regionName = REGION_LABEL[region];
  const kindLabel = kind === "shiny" ? "自动刷闪（shiny）" : "自动跑图 / 扫星彩（route）";

  const tpLines = teleports.length > 0
    ? teleports
        .map((tp) => `- \`${tp.id}\` | ${tp.name} | 坐标 (${round1(tp.x)}, ${round1(tp.y)})`)
        .join("\n")
    : `- (暂无预设传送点，请填区域 ${region} 的 0~8192 坐标)`;

  const pinSection = pinnedPoints.length > 0
    ? [
        "",
        "## 用户在地图上点选的必经参考坐标（请严格串联经过）",
        ...pinnedPoints.map((pt, idx) => `- 点 ${idx + 1}${pt.label ? ` (${pt.label})` : ""}: (${round1(pt.x)}, ${round1(pt.y)})`),
      ].join("\n")
    : "";

  const firstTp = teleports[0];
  const exX = firstTp ? round1(firstTp.x) : 2700;
  const exY = firstTp ? round1(firstTp.y) : 5260;
  const exTpId = firstTp ? firstTp.id : `tp_${region}_01`;

  const exampleJson = kind === "shiny"
    ? JSON.stringify(
        {
          id: `ai_${region}_shiny_custom`,
          name: `${regionName}·AI自定义刷闪`,
          region,
          type: "shiny",
          loop: true,
          startTeleportId: exTpId,
          segments: [
            {
              index: 0,
              teleportId: exTpId,
              mode: "fly",
              action: "move",
              waypoints: [
                { x: exX, y: exY },
                { x: Math.min(8100, round1(exX + 260)), y: Math.max(100, round1(exY - 220)) },
              ],
              altitudeEvents: [],
            },
            {
              index: 1,
              mode: "walk",
              action: "scan_and_fight",
              scanDirs: 4,
              waypoints: [
                { x: Math.min(8100, round1(exX + 260)), y: Math.max(100, round1(exY - 220)) },
                { x: Math.min(8100, round1(exX + 340)), y: Math.max(100, round1(exY - 260)) },
              ],
              altitudeEvents: [],
            },
          ],
        },
        null,
        2,
      )
    : JSON.stringify(
        {
          id: `ai_${region}_route_custom`,
          name: `${regionName}·AI自定义跑图`,
          region,
          type: "route",
          loop: true,
          startTeleportId: exTpId,
          segments: [
            {
              index: 0,
              teleportId: exTpId,
              mode: "fly",
              action: "move",
              waypoints: [
                { x: exX, y: exY },
                { x: Math.min(8100, round1(exX + 280)), y: Math.max(100, round1(exY - 260)) },
                { x: Math.min(8100, round1(exX + 520)), y: Math.max(100, round1(exY - 500)) },
              ],
              altitudeEvents: [],
            },
          ],
        },
        null,
        2,
      );

  const refSection = referenceRoute
    ? (() => {
        const segs = routeSegments(referenceRoute);
        const summary = segs
          .slice(0, 6)
          .map((s) => {
            const p0 = s.waypoints[0];
            const pn = s.waypoints[s.waypoints.length - 1];
            return `  - 段${s.index} (${s.mode}/${s.action}${s.teleportId ? `, 传:${s.teleportId}` : ""}): ${s.waypoints.length}点 (${round1(p0.x)},${round1(p0.y)}) → (${round1(pn.x)},${round1(pn.y)})`;
          })
          .join("\n");
        return `\n## 参考路线结构（${referenceRoute.name}）\n${summary}\n`;
      })()
    : "";

  const goalText = (userGoal || "").trim()
    || (kind === "shiny"
      ? `请帮我规划一条「${regionName}」的刷闪路线：从合适的传送点出发，飞到目标区域下坐骑清怪并环视扫星彩，串联 2~3 个区域循环。`
      : `请帮我规划一条「${regionName}」的飞行扫图路线：串联 2~3 个相邻传送点，沿平滑航线覆盖沿途奇波与星彩刷新区。`);

  return [
    `你是《蓝色星原：旅谣》APtools 自动化路线工程师。请严格按下方 APtools 路线 v2 规范，为我生成可直接导入执行的 JSON 路线。`,
    "",
    "## 任务目标",
    `- 目标地图：${regionName}（\`region: "${region}"\`）`,
    `- 路线类型：${kindLabel}（\`type: "${kind}"\`）`,
    `- 我的需求：${goalText}`,
    pinSection,
    refSection,
    `## ${regionName} 全部真实传送点（8192×8192 画布，左上角为 (0,0)）`,
    tpLines,
    "",
    "## 严格输出规则",
    "1. 只输出一个合法的 ```json ... ``` 代码块（禁止注释与尾随逗号）。",
    "2. `id` 仅含字母、数字、`_`、`-`；`name` 为中文路线名；`region` 必须是 `" + `"${region}"` + "`；`type` 必须是 `" + `"${kind}"` + "`。",
    "3. `segments` 至少 1 段，每段包含 `index`(从0递增)、`mode`(`fly`/`mount`/`walk`)、`action`(`move`/`scan_only`/`scan_and_fight`/`collect`)、`waypoints`(坐标数组，x/y 在 0~8192)、`altitudeEvents`(可为空 `[]`)。",
    "4. 跨远距离区段请新建 segment 并填对应 `teleportId` 直接传送；同段相邻路点间距建议控制在 150~450 画布像素，避免单条超长直线撞山。",
    kind === "shiny"
      ? "5. 清怪刷闪点位段请设 `mode: \"walk\"`、`action: \"scan_and_fight\"`、`scanDirs: 4`；赶路段设 `mode: \"fly\"`、`action: \"move\"`。"
      : "5. 飞行扫图段请设 `mode: \"fly\"`、`action: \"move\"`，起点尽量与本段 `teleportId` 落点一致。",
    "",
    "## 标准输出范例",
    "```json",
    exampleJson,
    "```",
  ]
    .filter((line, idx, arr) => !(line === "" && arr[idx - 1] === ""))
    .join("\n");
}

function stripJsonNoise(raw: string): string {
  // Normalize smart quotes, strip // and /* */ comments, and remove trailing commas before } or ]
  let text = raw
    .replace(/^\uFEFF/, "")
    .replace(/[“”]/g, '"')
    .replace(/[‘’]/g, "'");
  // Remove // line comments outside of strings
  text = text.replace(/(^|[^:\\])\/\/[^\n\r]*/g, "$1");
  text = text.replace(/\/\*[\s\S]*?\*\//g, "");
  text = text.replace(/,\s*([}\]])/g, "$1");
  return text.trim();
}

function extractJsonCandidates(rawText: string): string[] {
  const candidates: string[] = [];
  const fenceRegex = /```(?:json|jsonc)?\s*([\s\S]*?)```/gi;
  let match: RegExpExecArray | null;
  while ((match = fenceRegex.exec(rawText)) !== null) {
    if (match[1]?.trim()) candidates.push(match[1].trim());
  }
  const trimmed = rawText.trim();
  if (trimmed) candidates.push(trimmed);

  // Fallback: slice outermost { ... } or [ ... ]
  const firstObj = trimmed.indexOf("{");
  const lastObj = trimmed.lastIndexOf("}");
  if (firstObj >= 0 && lastObj > firstObj) {
    candidates.push(trimmed.slice(firstObj, lastObj + 1));
  }
  const firstArr = trimmed.indexOf("[");
  const lastArr = trimmed.lastIndexOf("]");
  if (firstArr >= 0 && lastArr > firstArr) {
    candidates.push(trimmed.slice(firstArr, lastArr + 1));
  }
  return candidates;
}

function resolveRegion(raw: unknown, fallback: AutomationRegion): AutomationRegion {
  if (typeof raw === "string") {
    const key = raw.trim().toLowerCase();
    if (REGION_ALIASES[key]) return REGION_ALIASES[key];
    const clean = raw.replace(/\s+/g, "");
    if (REGION_ALIASES[clean]) return REGION_ALIASES[clean];
  }
  return fallback;
}

function resolveKind(raw: unknown, fallback: RouteKind): RouteKind {
  if (typeof raw === "string") {
    const key = raw.trim().toLowerCase();
    if (KIND_ALIASES[key]) return KIND_ALIASES[key];
    const clean = raw.replace(/\s+/g, "");
    if (KIND_ALIASES[clean]) return KIND_ALIASES[clean];
  }
  return fallback;
}

function resolveTeleportId(
  raw: unknown,
  teleports: TeleportBeaconOption[],
  notes: string[],
): TeleportBeaconOption | null {
  if (typeof raw !== "string" || !raw.trim()) return null;
  const text = raw.trim();
  const exactId = teleports.find((tp) => tp.id.toLowerCase() === text.toLowerCase());
  if (exactId) return exactId;
  const compact = text.replace(/[\s·•\-_]/g, "");
  const byName = teleports.find((tp) => {
    const tpClean = tp.name.replace(/[\s·•\-_]/g, "");
    const tpShort = tp.name.split("·")[0].replace(/\s+/g, "");
    return (
      tpClean === compact
      || tpShort === compact
      || (compact.length >= 2 && (tpClean.includes(compact) || compact.includes(tpShort)))
    );
  });
  if (byName) {
    notes.push(`已将传送点「${text}」自动匹配为 ${byName.id}（${byName.name}）`);
    return byName;
  }
  return null;
}

function slugifyId(name: string, region: AutomationRegion, usedIds: Set<string>): string {
  const ascii = name
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "_")
    .replace(/^_+|_+$/g, "")
    .slice(0, 24);
  const base = `ai_${region}_${ascii || "custom"}`;
  if (!usedIds.has(base)) {
    usedIds.add(base);
    return base;
  }
  for (let i = 2; i < 999; i += 1) {
    const candidate = `${base}_${i}`;
    if (!usedIds.has(candidate)) {
      usedIds.add(candidate);
      return candidate;
    }
  }
  const fallback = `ai_${region}_${Date.now().toString(36)}`;
  usedIds.add(fallback);
  return fallback;
}

function normalizeWaypoint(raw: unknown): RouteWaypoint | null {
  let x: unknown;
  let y: unknown;
  if (Array.isArray(raw) && raw.length >= 2) {
    [x, y] = raw;
  } else if (raw && typeof raw === "object") {
    const obj = raw as Record<string, unknown>;
    x = obj.x ?? obj.X ?? obj.mapX;
    y = obj.y ?? obj.Y ?? obj.mapY;
  } else {
    return null;
  }
  const nx = typeof x === "string" ? Number(x) : x;
  const ny = typeof y === "string" ? Number(y) : y;
  if (typeof nx !== "number" || typeof ny !== "number" || !Number.isFinite(nx) || !Number.isFinite(ny)) {
    return null;
  }
  return {
    x: Math.max(0, Math.min(CANVAS, Math.round(nx * 100) / 100)),
    y: Math.max(0, Math.min(CANVAS, Math.round(ny * 100) / 100)),
  };
}

function normalizeRawRoute(
  rawItem: unknown,
  opts: AiParseOptions,
  usedIds: Set<string>,
  notes: string[],
): { route?: AutomationRoute; error?: string } {
  if (!rawItem || typeof rawItem !== "object" || Array.isArray(rawItem)) {
    return { error: "路线 JSON 必须是对象（或包含 routes 数组的对象）" };
  }
  const src = rawItem as Record<string, unknown>;
  const region = resolveRegion(src.region ?? src.map, opts.fallbackRegion ?? "xysg");
  const kind = resolveKind(src.type ?? src.kind, opts.fallbackKind ?? "route");
  const teleports = opts.teleportsByRegion[region] ?? [];

  const name = typeof src.name === "string" && src.name.trim()
    ? src.name.trim().slice(0, 80)
    : `${REGION_LABEL[region]}·AI自定义${kind === "shiny" ? "刷闪" : "跑图"}`;

  let id = typeof src.id === "string" ? src.id.trim().replace(/[^a-zA-Z0-9_-]/g, "_") : "";
  if (!id || id.length > 64 || usedIds.has(id)) {
    const oldId = id;
    id = slugifyId(name, region, usedIds);
    if (oldId && oldId !== id) {
      notes.push(`路线编号「${oldId}」已自动调整为「${id}」以避免冲突`);
    }
  } else {
    usedIds.add(id);
  }

  const startBeacon = resolveTeleportId(src.startTeleportId ?? src.startTeleport ?? src.teleportId, teleports, notes);
  let startTeleportId = startBeacon
    ? startBeacon.id
    : typeof src.startTeleportId === "string" && src.startTeleportId.trim()
      ? src.startTeleportId.trim()
      : null;

  const normalizedObj: Record<string, unknown> = {
    id,
    name,
    region,
    type: kind,
    loop: src.loop !== undefined ? Boolean(src.loop) : true,
  };

  if (Array.isArray(src.segments) && src.segments.length > 0) {
    const outSegments: Record<string, unknown>[] = [];
    const flatWaypoints: RouteWaypoint[] = [];
    for (let i = 0; i < src.segments.length; i += 1) {
      const segRaw = src.segments[i];
      if (!segRaw || typeof segRaw !== "object" || Array.isArray(segRaw)) {
        return { error: `第 ${i + 1} 段格式不是对象` };
      }
      const seg = segRaw as Record<string, unknown>;
      const modeKey = typeof seg.mode === "string" ? seg.mode.trim().toLowerCase() : "";
      const mode: RouteMode = MODE_ALIASES[modeKey] ?? MODE_ALIASES[String(seg.mode ?? "").trim()] ?? "fly";
      const actKey = typeof seg.action === "string" ? seg.action.trim().toLowerCase() : "";
      const action: RouteAction = ACTION_ALIASES[actKey] ?? ACTION_ALIASES[String(seg.action ?? "").trim()] ?? "move";

      const segBeacon = resolveTeleportId(seg.teleportId ?? seg.teleport, teleports, notes);
      const segTeleportId = segBeacon
        ? segBeacon.id
        : typeof seg.teleportId === "string" && seg.teleportId.trim()
          ? seg.teleportId.trim()
          : undefined;
      if (i === 0 && !startTeleportId && segTeleportId) {
        startTeleportId = segTeleportId;
      }

      const rawPts = Array.isArray(seg.waypoints) ? seg.waypoints : Array.isArray(seg.points) ? seg.points : [];
      const pts: RouteWaypoint[] = [];
      for (const p of rawPts) {
        const pt = normalizeWaypoint(p);
        if (pt) pts.push(pt);
      }
      if (pts.length === 0 && segBeacon) {
        pts.push({ x: round1(segBeacon.x), y: round1(segBeacon.y) });
        notes.push(`第 ${i + 1} 段缺少路点，已自动补入传送点「${segBeacon.name}」落点坐标`);
      }
      if (pts.length === 0) {
        return { error: `第 ${i + 1} 段没有有效坐标（waypoints 不能为空）` };
      }
      const outSeg: Record<string, unknown> = {
        index: i,
        mode,
        action,
        waypoints: pts,
        altitudeEvents: Array.isArray(seg.altitudeEvents) ? seg.altitudeEvents : [],
      };
      if (segTeleportId) outSeg.teleportId = segTeleportId;
      if (seg.scanDirs !== undefined) {
        const sd = Math.round(Number(seg.scanDirs));
        if (Number.isFinite(sd) && sd >= 1 && sd <= 12) outSeg.scanDirs = sd;
      } else if (action === "scan_only" || action === "scan_and_fight") {
        outSeg.scanDirs = 4;
      }
      if (seg.timeoutSec !== undefined) {
        const ts = Number(seg.timeoutSec);
        if (Number.isFinite(ts) && ts >= 0.1 && ts <= 3600) outSeg.timeoutSec = ts;
      }
      outSegments.push(outSeg);
      flatWaypoints.push(...pts);
    }
    normalizedObj.segments = outSegments;
    normalizedObj.waypoints = flatWaypoints;
    if (startTeleportId) normalizedObj.startTeleportId = startTeleportId;
  } else {
    const rawPts = Array.isArray(src.waypoints) ? src.waypoints : Array.isArray(src.points) ? src.points : [];
    const pts: RouteWaypoint[] = [];
    for (const p of rawPts) {
      const pt = normalizeWaypoint(p);
      if (pt) pts.push(pt);
    }
    if (pts.length < 2) {
      return { error: "未找到有效的 segments 或至少 2 个 waypoints 坐标" };
    }
    normalizedObj.waypoints = pts;
    normalizedObj.segments = [
      {
        index: 0,
        mode: kind === "shiny" ? "walk" : "fly",
        action: kind === "shiny" ? "scan_and_fight" : "move",
        ...(kind === "shiny" ? { scanDirs: 4 } : {}),
        ...(startTeleportId ? { teleportId: startTeleportId } : {}),
        waypoints: pts,
        altitudeEvents: [],
      },
    ];
    if (startTeleportId) normalizedObj.startTeleportId = startTeleportId;
    notes.push("已将平铺路点自动升级为标准分段 v2 路线");
  }

  return routeFromRaw(normalizedObj);
}

/** Parse one or more APtools routes from any raw AI response text. */
export function parseAiRouteResponse(rawText: string, opts: AiParseOptions): AiParseResult {
  const notes: string[] = [];
  if (!rawText || !rawText.trim()) {
    return { routes: [], notes, error: "请先粘贴 AI 生成的路线内容" };
  }

  let parsed: unknown = undefined;
  let lastSyntaxErr = "";
  for (const candidate of extractJsonCandidates(rawText)) {
    try {
      parsed = JSON.parse(stripJsonNoise(candidate));
      break;
    } catch (err) {
      lastSyntaxErr = err instanceof Error ? err.message : String(err);
    }
  }
  if (parsed === undefined) {
    return {
      routes: [],
      notes,
      error: `未能在回复中找到合法 JSON（${lastSyntaxErr || "请确认 AI 输出了 ```json 代码块"}）`,
    };
  }

  const rawList: unknown[] = Array.isArray(parsed)
    ? parsed
    : parsed && typeof parsed === "object" && Array.isArray((parsed as Record<string, unknown>).routes)
      ? ((parsed as Record<string, unknown>).routes as unknown[])
      : [parsed];

  if (rawList.length === 0) {
    return { routes: [], notes, error: "JSON 中的 routes 数组为空" };
  }

  const usedIds = new Set<string>(opts.existingIds ?? []);
  const routes: AutomationRoute[] = [];
  for (let i = 0; i < rawList.length; i += 1) {
    const res = normalizeRawRoute(rawList[i], opts, usedIds, notes);
    if (res.error || !res.route) {
      return {
        routes: [],
        notes,
        error: rawList.length > 1 ? `第 ${i + 1} 条路线校验失败：${res.error}` : (res.error ?? "路线格式无效"),
      };
    }
    routes.push(res.route);
  }
  return { routes, notes };
}

/** Generate a 1-click correction prompt the user can send straight back to their AI. */
export function buildAiFixPrompt(errorText: string): string {
  return [
    "刚才生成的 APtools 路线 JSON 校验未通过，报错如下：",
    `> ${errorText}`,
    "",
    "请严格修正上述问题，并重新只输出一个合法的 ```json ... ``` 代码块（无注释、无尾随逗号，坐标在 0~8192 范围内，传送点使用规范中的真实 ID）。",
  ].join("\n");
}
