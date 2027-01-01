import { DiscoveryControls } from "./discoveryControls";
import { readTracking, writeTracking } from "./eggClicks";
import { efficiencyTarget } from "./efficiencyTarget";
import { sameNavigationRoute } from "./navigationRoute";
import { resolveOverlayHintPillY } from "@/modules/hud/hudLayout";
import { subscribePauseKey } from "@/utils/pauseKey";
import { subscribeSnapshot } from "@/utils/subscribeSnapshot";
import { invoke } from "@tauri-apps/api/core";
import { listen } from "@tauri-apps/api/event";
import { useEffect, useRef } from "react";
import { mapBridge } from "@/services/mapBridge";
import {
  MAP_SCALE,
  MAP_SIZE,
  REGION_LABELS,
  TILE_GRID_COUNT,
  TILE_MAP_SPAN,
  type LivePositionSnapshot,
  type MapOverlayPayload,
  type RegionId,
  type RouteLine,
} from "@/types/map";
import {
  createTileCache,
  drawKiboSpawnMarker,
  ensureOverviewImage,
  ensureStarMarkerIcon,
  getTileImage,
} from "./mapCanvasRenderer";

const MINIMAP_FOV_MULTIPLIER = 2.0;
const OVERLAY_HOLD_MS = 10_000;
const WAYPOINT_ARRIVAL_WORLD = 62;

interface NavTargetState {
  routeId: string | null;
  waypointIndex: number;
}

interface InterpolatedDisplayState {
  mode: "none" | "bigmap" | "minimap";
  region: RegionId | null;
  // Minimap state
  x: number;
  y: number;
  heading: number | null;
  cxNorm: number;
  cyNorm: number;
  rNormY: number;
  worldRadius: number;
  // BigMap state
  bmCx: number;
  bmCy: number;
  bmSpanX: number;
  bmSpanY: number;
}

function drawArrowHead(
  ctx: CanvasRenderingContext2D,
  x: number,
  y: number,
  angle: number,
  size: number,
  fill: string,
) {
  ctx.save();
  ctx.translate(x, y);
  ctx.rotate(angle);
  ctx.beginPath();
  ctx.moveTo(size, 0);
  ctx.lineTo(-size * 0.72, -size * 0.62);
  ctx.lineTo(-size * 0.35, 0);
  ctx.lineTo(-size * 0.72, size * 0.62);
  ctx.closePath();
  ctx.fillStyle = "rgba(8, 12, 20, 0.92)";
  ctx.lineWidth = 2.6;
  ctx.strokeStyle = "rgba(8, 12, 20, 0.92)";
  ctx.stroke();
  ctx.fillStyle = fill;
  ctx.fill();
  ctx.restore();
}

function paintHintPill(
  ctx: CanvasRenderingContext2D,
  width: number,
  text: string,
  highlightKey: string,
  topY = 12,
) {
  ctx.save();
  ctx.font = "600 12.5px 'Segoe UI', 'Microsoft YaHei', sans-serif";
  const keyW = ctx.measureText(highlightKey).width + 14;
  const textW = Math.max(0, Math.min(ctx.measureText(text).width, width - keyW - 40));
  const totalW = textW + keyW + 32;
  const bx = (width - totalW) / 2;
  const by = topY;

  ctx.fillStyle = "rgba(15, 23, 42, 0.86)";
  ctx.beginPath();
  ctx.roundRect(bx, by, totalW, 28, 14);
  ctx.fill();
  ctx.strokeStyle = "rgba(56, 217, 245, 0.58)";
  ctx.lineWidth = 1;
  ctx.stroke();

  ctx.fillStyle = "#F1F5F9";
  ctx.textAlign = "left";
  ctx.textBaseline = "middle";
  if (textW > 0) ctx.fillText(text, bx + 14, by + 14, textW);

  const kx = bx + 14 + textW + 8;
  ctx.fillStyle = "rgba(253, 230, 138, 0.16)";
  ctx.beginPath();
  ctx.roundRect(kx, by + 4, keyW, 20, 10);
  ctx.fill();
  ctx.fillStyle = "#FDE68A";
  ctx.textAlign = "center";
  ctx.fillText(highlightKey, kx + keyW / 2, by + 14);
  ctx.restore();
}

function pickOrAdvanceWaypoint(
  routes: RouteLine[],
  px: number,
  py: number,
  nav: NavTargetState,
): { route: RouteLine; index: number; total: number; x: number; y: number; distWorld: number } | null {
  const validRoutes = routes.filter((r) => r.points.length >= 2);
  if (validRoutes.length === 0) return null;

  let activeRoute = validRoutes.find((r) => r.id === nav.routeId) ?? null;
  let idx = nav.waypointIndex;

  if (!activeRoute) {
    let bestDist = Infinity;
    for (const r of validRoutes) {
      for (let i = 0; i < r.points.length; i++) {
        const d = Math.hypot(r.points[i][0] - px, r.points[i][1] - py);
        if (d < bestDist) {
          bestDist = d;
          activeRoute = r;
          idx = i;
        }
      }
    }
    if (!activeRoute) return null;
    nav.routeId = activeRoute.id;
    nav.waypointIndex = idx;
  }

  if (idx >= activeRoute.points.length) {
    idx = activeRoute.points.length - 1;
    nav.waypointIndex = idx;
  }

  let [tx, ty] = activeRoute.points[idx];
  let dist = Math.hypot(tx - px, ty - py);
  if (dist <= WAYPOINT_ARRIVAL_WORLD && idx + 1 < activeRoute.points.length) {
    idx += 1;
    nav.waypointIndex = idx;
    [tx, ty] = activeRoute.points[idx];
    dist = Math.hypot(tx - px, ty - py);
  }

  return {
    route: activeRoute,
    index: idx,
    total: activeRoute.points.length,
    x: tx,
    y: ty,
    distWorld: dist,
  };
}

function lerpAngleDeg(cur: number, target: number, t: number): number {
  const diff = ((target - cur + 540) % 360) - 180;
  return (cur + diff * t + 360) % 360;
}

export function MapOverlayView() {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const coverageBufferRef = useRef<HTMLCanvasElement | null>(null);
  const navRef = useRef<NavTargetState>({ routeId: null, waypointIndex: 0 });
  const tileCacheRef = useRef(createTileCache());
  const lastStableSnapRef = useRef<{ snap: LivePositionSnapshot; atMs: number } | null>(null);

  const targetSnapRef = useRef<LivePositionSnapshot | null>(null);
  const overlayDataRef = useRef<MapOverlayPayload | null>(null);
  const dispRef = useRef<InterpolatedDisplayState>({
    mode: "none",
    region: null,
    x: 0,
    y: 0,
    heading: null,
    cxNorm: 0.072,
    cyNorm: 0.118,
    rNormY: 0.085,
    worldRadius: 212,
    bmCx: 4096,
    bmCy: 4096,
    bmSpanX: 2500,
    bmSpanY: 1406,
  });
  const dirtyRef = useRef(true);
  const pauseKey = useRef("");
  const topHudsRef = useRef<{ taskHudVisible: boolean; starHudVisible: boolean }>({
    taskHudVisible: false,
    starHudVisible: false,
  });
  useEffect(() => subscribePauseKey(key => {
    pauseKey.current = key;
    dirtyRef.current = true;
  }), []);
  useEffect(() => {
    let disposed = false;
    const cleanups: Array<() => void> = [];
    const applyTaskHud = (visible: boolean) => {
      if (topHudsRef.current.taskHudVisible !== visible) {
        topHudsRef.current = { ...topHudsRef.current, taskHudVisible: visible };
        dirtyRef.current = true;
      }
    };
    const applyStarHud = (visible: boolean) => {
      if (topHudsRef.current.starHudVisible !== visible) {
        topHudsRef.current = { ...topHudsRef.current, starHudVisible: visible };
        dirtyRef.current = true;
      }
    };

    void invoke<{ visible?: boolean }>("get_task_hud_state")
      .then((snap) => {
        if (!disposed) applyTaskHud(Boolean(snap?.visible));
      })
      .catch(() => {});

    void listen<{ visible?: boolean }>("task-hud-update", (ev) => {
      if (!disposed) applyTaskHud(Boolean(ev.payload?.visible));
    }).then((fn) => {
      if (disposed) fn();
      else cleanups.push(fn);
    }).catch(() => {});

    void listen<{ visible?: boolean }>("star-hud-update", (ev) => {
      if (!disposed) applyStarHud(Boolean(ev.payload?.visible));
    }).then((fn) => {
      if (disposed) fn();
      else cleanups.push(fn);
    }).catch(() => {});

    return () => {
      disposed = true;
      for (const fn of cleanups) fn();
    };
  }, []);
  function drawTopHintPill(ctx: CanvasRenderingContext2D, width: number, text: string) {
    const by = resolveOverlayHintPillY(topHudsRef.current);
    paintHintPill(ctx, width, text, "全局暂停 " + (pauseKey.current || "…") + " · 退出覆盖", by);
  }

  useEffect(() => {
    document.documentElement.style.background = "transparent";
    document.body.style.background = "transparent";
    document.body.style.overflow = "hidden";
    const root = document.getElementById("root");
    if (root) root.style.background = "transparent";

    let active = true;
    const controls = new DiscoveryControls(() => { dirtyRef.current = true; });
    const stopControls = controls.start(canvasRef.current!);
    const acceptSnap = (snap: LivePositionSnapshot | null | undefined) => {
      if (!active || !snap) return;
      const isGoodBigMap = Boolean(
        snap.bigMap?.open &&
          snap.bigMap.region &&
          snap.bigMap.centerX != null &&
          snap.bigMap.centerY != null &&
          (snap.bigMap.worldSpanX ?? 0) > 0,
      );
      const isGoodMini = Boolean(
        snap.state === "tracking" &&
          snap.region &&
          snap.x != null &&
          snap.y != null &&
          snap.minimap,
      );
      if (isGoodMini && !isGoodBigMap) controls.position({ region: snap.region!, x: snap.x!, y: snap.y! });
      if (isGoodBigMap || isGoodMini) {
        lastStableSnapRef.current = { snap, atMs: Date.now() };
        targetSnapRef.current = snap;
        dirtyRef.current = true;
        return;
      }
      const held = lastStableSnapRef.current;
      // Never hold a closed M big-map snapshot: clear big-map overlay immediately on close
      const heldWasBigMap = Boolean(held?.snap.bigMap?.open);
      if (held && !heldWasBigMap && Date.now() - held.atMs <= OVERLAY_HOLD_MS && snap.running) {
        return;
      }
      if (heldWasBigMap && !isGoodBigMap) {
        lastStableSnapRef.current = null;
      }
      targetSnapRef.current = snap;
      dirtyRef.current = true;
    };

    const unlistenPos = subscribeSnapshot<LivePositionSnapshot>(
      mapBridge.subscribeLivePosition,
      mapBridge.getLivePosition,
      acceptSnap,
    );
    const unlistenData = subscribeSnapshot<MapOverlayPayload>(
      mapBridge.subscribeMapOverlayData,
      async () => {
        const { data } = await mapBridge.getMapOverlayState();
        return data && "routes" in data ? data as MapOverlayPayload : undefined;
      },
      payload => {
        if (!sameNavigationRoute(overlayDataRef.current, payload, navRef.current.routeId)) {
          navRef.current = { routeId: null, waypointIndex: 0 };
        }
        controls.update(payload);
        overlayDataRef.current = payload;
        dirtyRef.current = true;
      },
    );

    let unlistenAutoEgg: (() => void) | null = null;
    void listen<{ markerId?: number; discoveryKey?: string }>("egg-auto-picked", (ev) => {
      if (!active) return;
      const markerId = Number(ev.payload?.markerId);
      if (!Number.isFinite(markerId)) return;
      const eggKey = overlayDataRef.current?.discoveryKeys?.eggs;
      if (eggKey !== ev.payload.discoveryKey) return;
      if (eggKey) {
        try {
          const raw = localStorage.getItem(eggKey);
          const parsed = raw ? JSON.parse(raw) : [];
          const set = new Set<number>(
            Array.isArray(parsed) ? parsed.filter((v): v is number => typeof v === "number") : [],
          );
          if (!set.has(markerId)) {
            set.add(markerId);
            localStorage.setItem(eggKey, JSON.stringify(Array.from(set)));
          }
          if (readTracking(eggKey) === markerId) {
            writeTracking(eggKey, null);
          }
        } catch {
          // ignore
        }
      }
      const cur = overlayDataRef.current;
      if (cur?.discoveries) {
        let changed = false;
        const nextDisc = cur.discoveries.map((d) => {
          if (d.egg && d.id === markerId && !d.done) {
            changed = true;
            return { ...d, done: true };
          }
          return d;
        });
        if (changed) {
          const nextPayload = { ...cur, discoveries: nextDisc };
          controls.update(nextPayload);
          overlayDataRef.current = nextPayload;
          dirtyRef.current = true;
        }
      }
    })
      .then((fn) => {
        if (!active) fn();
        else unlistenAutoEgg = fn;
      })
      .catch(() => {});

    let rafId = 0;
    let lastTs = performance.now();
    const markAssetDirty = () => {
      dirtyRef.current = true;
    };

    const renderFrame = (nowTs: number) => {
      if (!active) return;
      rafId = window.requestAnimationFrame(renderFrame);

      const dt = Math.min(0.08, Math.max(0.001, (nowTs - lastTs) / 1000));
      lastTs = nowTs;
      const smoothAlpha = 1 - Math.exp(-dt * 14);
      // 引擎侧已升级为 60Hz 静止零抖动锁死 + 精确 3-DOF 缩放平移直通，前端直接贴合不留橡胶拖尾。
      const bigMapAlpha = 1 - Math.exp(-dt * 110);

      const snap = targetSnapRef.current;
      const overlayData = overlayDataRef.current;
      const d = dispRef.current;

      // Advance interpolated display state smoothly toward target
      let animating = false;
      const bm = snap?.bigMap;
      const heldAtMs = lastStableSnapRef.current?.atMs ?? 0;
      const isStaleHold = Boolean(snap && snap.state !== "tracking" && heldAtMs > 0 && Date.now() - heldAtMs > 2500);
      const hasBigMap = Boolean(
        bm?.open &&
          bm.region &&
          bm.centerX != null &&
          bm.centerY != null &&
          bm.worldSpanX != null &&
          bm.worldSpanY != null &&
          bm.worldSpanX > 0 &&
          bm.worldSpanY > 0,
      );
      const hasMinimap = Boolean(
        !hasBigMap &&
          snap &&
          snap.state === "tracking" &&
          snap.region &&
          snap.x != null &&
          snap.y != null &&
          snap.minimap,
      );

      if (hasBigMap && bm) {
        const reg = bm.region!;
        const tCx = bm.centerX!;
        const tCy = bm.centerY!;
        const tSx = bm.worldSpanX!;
        const tSy = bm.worldSpanY!;
        if (d.mode !== "bigmap" || d.region !== reg || Math.hypot(tCx - d.bmCx, tCy - d.bmCy) > 600) {
          d.mode = "bigmap";
          d.region = reg;
          d.bmCx = tCx;
          d.bmCy = tCy;
          d.bmSpanX = tSx;
          d.bmSpanY = tSy;
          dirtyRef.current = true;
        } else {
          const err = Math.hypot(tCx - d.bmCx, tCy - d.bmCy) + Math.abs(tSx - d.bmSpanX);
          if (err > 0.25) {
            d.bmCx += (tCx - d.bmCx) * bigMapAlpha;
            d.bmCy += (tCy - d.bmCy) * bigMapAlpha;
            d.bmSpanX += (tSx - d.bmSpanX) * bigMapAlpha;
            d.bmSpanY += (tSy - d.bmSpanY) * bigMapAlpha;
            animating = true;
          } else {
            d.bmCx = tCx;
            d.bmCy = tCy;
            d.bmSpanX = tSx;
            d.bmSpanY = tSy;
          }
        }
      } else if (hasMinimap && snap && snap.minimap) {
        const mm = snap.minimap;
        const reg = snap.region!;
        const tx = snap.x!;
        const ty = snap.y!;
        const trNormY = Math.max(0.02, mm.rNormY || 0.085);
        const twRad = Math.max(40, mm.worldRadius || 212);
        const th = snap.heading ?? null;

        if (d.mode !== "minimap" || d.region !== reg || Math.hypot(tx - d.x, ty - d.y) > 220) {
          d.mode = "minimap";
          d.region = reg;
          d.x = tx;
          d.y = ty;
          d.heading = th;
          d.cxNorm = mm.cxNorm;
          d.cyNorm = mm.cyNorm;
          d.rNormY = trNormY;
          d.worldRadius = twRad;
          dirtyRef.current = true;
        } else {
          const posErr = Math.hypot(tx - d.x, ty - d.y);
          if (posErr > 0.12) {
            d.x += (tx - d.x) * smoothAlpha;
            d.y += (ty - d.y) * smoothAlpha;
            animating = true;
          } else {
            d.x = tx;
            d.y = ty;
          }
          if (Math.abs(twRad - d.worldRadius) > 0.3) {
            d.worldRadius += (twRad - d.worldRadius) * (1 - Math.exp(-dt * 6));
            animating = true;
          }
          // Keep circle position/radius rock-steady unless it changes noticeably (>0.002 norm)
          if (Math.hypot(mm.cxNorm - d.cxNorm, mm.cyNorm - d.cyNorm) > 0.002) {
            d.cxNorm = mm.cxNorm;
            d.cyNorm = mm.cyNorm;
            dirtyRef.current = true;
          }
          if (Math.abs(trNormY - d.rNormY) > 0.002) {
            d.rNormY = trNormY;
            dirtyRef.current = true;
          }
          if (th !== null && Number.isFinite(th)) {
            if (d.heading === null) {
              d.heading = th;
              dirtyRef.current = true;
            } else {
              const angDiff = Math.abs(((th - d.heading + 540) % 360) - 180);
              if (angDiff > 0.4) {
                d.heading = lerpAngleDeg(d.heading, th, smoothAlpha);
                animating = true;
              }
            }
          } else if (d.heading !== null) {
            d.heading = null;
            dirtyRef.current = true;
          }
        }
      } else if (d.mode !== "none") {
        d.mode = "none";
        dirtyRef.current = true;
      }

      if (!dirtyRef.current && !animating) {
        return;
      }
      dirtyRef.current = false;

      const canvas = canvasRef.current;
      if (!canvas) return;
      const ctx = canvas.getContext("2d");
      if (!ctx) return;

      const dpr = window.devicePixelRatio || 1;
      const width = window.innerWidth;
      const height = window.innerHeight;
      if (canvas.width !== Math.round(width * dpr) || canvas.height !== Math.round(height * dpr)) {
        canvas.width = Math.round(width * dpr);
        canvas.height = Math.round(height * dpr);
      }

      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.clearRect(0, 0, width, height);

      controls.reset(d.mode === "bigmap" && !!overlayData?.discoveries);
      if (overlayData?.radarEnabled === false && d.mode !== "bigmap") {
        if (d.mode === "minimap" && snap?.state === "tracking") {
          controls.guide(ctx, Math.round(d.cxNorm*width), Math.round(d.cyNorm*height),
            Math.max(24,d.rNormY*height),d.worldRadius);
        }
        const activeRegion = d.region || overlayData.region;
        const regionName = activeRegion ? (REGION_LABELS[activeRegion] ?? activeRegion) : "";
        const regionMarkers = overlayData.discoveries?.filter(m => !activeRegion || m.region === activeRegion) ?? [];
        const regionSpawns = activeRegion ? (overlayData.kiboSpawnsByRegion?.[activeRegion] ?? []) : [];
        const regionPlanned = activeRegion ? (overlayData.routesByRegion?.[activeRegion] ?? []) : [];
        const eggs = regionMarkers.filter(m => m.egg).length;
        const stars = regionMarkers.length - eggs;
        const extraParts: string[] = [];
        if (regionSpawns.length > 0) extraParts.push(`追踪点 ${regionSpawns.length}`);
        if (regionPlanned.length > 0) extraParts.push(`最优路线 ${regionPlanned.length}段`);
        if (overlayData.discoveries) extraParts.push(`星彩 ${stars}`, `奇波蛋 ${eggs}`);
        const pill = d.mode === "minimap" && regionName
          ? [`大底图覆盖 · ${regionName}`, ...extraParts, "按 M 查看"].join(" · ")
          : "大底图覆盖已开启 · 按 M 打开大地图查看";
        drawTopHintPill(ctx, width, pill);
        return;
      }
      if (!snap || !overlayData) {
        drawTopHintPill(
          ctx,
          width,
          "大底图覆盖已开启 · 等待定位同步",
        );
        return;
      }

      const sameRegion = overlayData.region === d.region;
      const plannedRegionRoutes = d.region ? (overlayData.routesByRegion?.[d.region] ?? []) : [];
      const routes = sameRegion ? (overlayData.routes ?? []) : plannedRegionRoutes;
      const kiboSpawns = d.region ? (overlayData.kiboSpawnsByRegion?.[d.region] ?? []) : [];

      // ── Mode A: In-game M Big Map ('冒险地图') -> bold, crisp route projection ──
      if (d.mode === "bigmap" && d.region) {
        const regionName = REGION_LABELS[d.region] ?? d.region;
        const markers = overlayData.discoveries?.filter(m => m.region === d.region) ?? [];
        if (!overlayData.discoveries && !sameRegion && kiboSpawns.length === 0 && routes.length === 0) {
          drawTopHintPill(
            ctx,
            width,
            `大底图覆盖 · ${regionName}（请在地图助手切到此区域）`,
          );
          return;
        }

        const toScreen = (wx: number, wy: number): [number, number] => [
          (0.5 + (wx - d.bmCx) / d.bmSpanX) * width,
          (0.5 + (wy - d.bmCy) / d.bmSpanY) * height,
        ];

        ctx.lineJoin = "round";
        ctx.lineCap = "round";

        // Render Kibo coverage layer on Big Map if enabled
        const bmCov = sameRegion && overlayData.showCoverage ? (overlayData.coverageStrokes ?? []) : [];
        if (bmCov.length > 0) {
          if (!coverageBufferRef.current) {
            coverageBufferRef.current = document.createElement("canvas");
          }
          const buf = coverageBufferRef.current;
          if (buf.width !== Math.round(width) || buf.height !== Math.round(height)) {
            buf.width = Math.max(1, Math.round(width));
            buf.height = Math.max(1, Math.round(height));
          }
          const cctx = buf.getContext("2d");
          if (cctx) {
            cctx.clearRect(0, 0, buf.width, buf.height);
            const scaleM = MAP_SCALE[d.region] ?? 0.256;
            const pxPerWorldX = width / d.bmSpanX;
            // Paint the union, then extend its silhouette behind it. Overlapping
            // samples share one outline instead of drawing a mesh of inner rings.
            const area = new Path2D();
            for (const stroke of bmCov) {
              const [sx, sy] = toScreen(stroke.x, stroke.y);
              const sr = Math.max(2, (stroke.radiusM / scaleM) * pxPerWorldX);
              if (sx + sr < -6 || sy + sr < -6 || sx - sr > width + 6 || sy - sr > height + 6) continue;
              area.moveTo(sx + sr, sy);
              area.arc(sx, sy, sr, 0, Math.PI * 2);
              area.closePath();
            }
            cctx.save();
            cctx.fillStyle = "#26E2DA";
            cctx.fill(area);
            cctx.globalCompositeOperation = "destination-over";
            cctx.strokeStyle = "#BFFFF6";
            cctx.lineWidth = 5;
            cctx.stroke(area);
            cctx.strokeStyle = "#04202E";
            cctx.lineWidth = 10;
            cctx.stroke(area);
            cctx.globalCompositeOperation = "destination-out";
            cctx.fillStyle = "rgba(0,0,0,0.60)";
            cctx.fill(area);
            cctx.restore();
            ctx.save();
            ctx.drawImage(buf, 0, 0, width, height);
            ctx.restore();
          }
        }

        for (const line of routes) {
          if (line.points.length < 2) continue;
          const pts = line.points.map(([wx, wy]) => toScreen(wx, wy));

          // Bold dark outer casing (matching high-contrast reference route maps)
          ctx.beginPath();
          ctx.moveTo(pts[0][0], pts[0][1]);
          for (let i = 1; i < pts.length; i++) {
            ctx.lineTo(pts[i][0], pts[i][1]);
          }
          ctx.strokeStyle = "rgba(8, 12, 20, 0.92)";
          ctx.lineWidth = 10.5;
          ctx.stroke();

          // Thick bright inner route stroke
          ctx.strokeStyle = line.color || "#38D9F5";
          ctx.lineWidth = 5.8;
          ctx.stroke();

          // Crisp directional arrowheads along segments
          for (let i = 0; i < pts.length - 1; i++) {
            const [x1, y1] = pts[i];
            const [x2, y2] = pts[i + 1];
            const segLen = Math.hypot(x2 - x1, y2 - y1);
            if (segLen >= 38) {
              const angle = Math.atan2(y2 - y1, x2 - x1);
              drawArrowHead(ctx, (x1 + x2) * 0.5, (y1 + y2) * 0.5, angle, 9.5, line.color || "#38D9F5");
            }
          }

          // Start & End anchors + badges
          const accent = line.color || "#38D9F5";
          const routeIdx = routes.indexOf(line) + 1;
          const [sx, sy] = pts[0];
          const [ex, ey] = pts[pts.length - 1];
          const startMap = line.points[0];
          const endMap = line.points[line.points.length - 1];

          const drawMiniTag = (
            px: number,
            py: number,
            isStart: boolean,
            badge: string,
            sub: string,
          ) => {
            ctx.save();
            ctx.beginPath();
            ctx.arc(px, py, isStart ? 7.5 : 6.5, 0, Math.PI * 2);
            ctx.fillStyle = isStart ? "#FFFFFF" : accent;
            ctx.fill();
            ctx.lineWidth = 2.4;
            ctx.strokeStyle = isStart ? accent : "#FFFFFF";
            ctx.stroke();

            ctx.font = "700 11.5px 'Segoe UI', 'Microsoft YaHei', sans-serif";
            const label = sub ? `${badge} · ${sub}` : badge;
            const tw = ctx.measureText(label).width + 12;
            const th = 20;
            const bx = px - tw / 2;
            const by = isStart ? py - 30 : py + 11;
            ctx.beginPath();
            ctx.roundRect(bx, by, tw, th, 6);
            ctx.fillStyle = isStart ? accent : "rgba(10, 16, 26, 0.92)";
            ctx.fill();
            ctx.lineWidth = 1.4;
            ctx.strokeStyle = isStart ? "#0B111C" : accent;
            ctx.stroke();
            ctx.fillStyle = isStart ? "#0B111C" : "#F8FAFC";
            ctx.textAlign = "center";
            ctx.textBaseline = "middle";
            ctx.fillText(label, px, by + th / 2 + 0.5);
            ctx.restore();
          };

          const startBadge = line.startInfo?.badge ?? `${routeIdx}起`;
          const endBadge = line.endInfo?.badge ?? `${routeIdx}终`;
          const startSub = line.startInfo?.label
            ? `${line.startInfo.label} (${Math.round(startMap[0])},${Math.round(startMap[1])})`
            : `(${Math.round(startMap[0])},${Math.round(startMap[1])})`;
          const endSub = line.endInfo?.label
            ? `${line.endInfo.label} (${Math.round(endMap[0])},${Math.round(endMap[1])})`
            : `(${Math.round(endMap[0])},${Math.round(endMap[1])})`;

          drawMiniTag(sx, sy, true, startBadge, startSub);
          drawMiniTag(ex, ey, false, endBadge, endSub);
        }

        for (const spawn of kiboSpawns) {
          const [sx, sy] = toScreen(spawn.x, spawn.y);
          if (sx < 0 || sx > width || sy < 0 || sy > height) continue;
          drawKiboSpawnMarker(ctx, tileCacheRef.current, spawn.kiboId, sx, sy, markAssetDirty, 26, spawn.iconSrc, spawn.color);
        }

        // Keep the anchor at the recorded position even when eggs overlap a star.
        for (const m of markers) {
          const [x, y] = toScreen(m.x, m.y);
          if (x < 0 || y < 0 || x > width || y > height) continue;
          const px = m.egg ? Math.max(26, Math.min(width - 26, x + (m.slot % 2 ? -28 : 28))) : x;
          const offset = 54 + Math.floor((m.slot - 1) / 2) * 54;
          const py = m.egg ? (y < offset + 26 ? y + offset : y - offset) : y;
          const color = m.done ? "#4ade80" : m.egg ? "#ffd572" : "#dfbaff";
          ctx.save();
          ctx.shadowColor = "#10101b";
          ctx.shadowBlur = 4;
          ctx.lineWidth = 2;
          ctx.strokeStyle = color;
          ctx.fillStyle = color;
          if (m.egg) {
            ctx.beginPath();
            ctx.moveTo(x, y);
            ctx.lineTo(px, py);
            ctx.stroke();
            ctx.beginPath();
            ctx.arc(x, y, 3, 0, Math.PI * 2);
            ctx.fill();
          }
          ctx.fillStyle = m.done ? "#103527" : "#19152d";
          ctx.beginPath();
          ctx.arc(px, py, 24, 0, Math.PI * 2);
          ctx.fill();
          ctx.stroke();
          const icon = ensureStarMarkerIcon(tileCacheRef.current, markAssetDirty, m.egg);
          if (icon) {
            ctx.save();
            if (m.done) ctx.globalAlpha = 0.45;
            ctx.drawImage(icon, px - 20, py - 20, 40, 40);
            ctx.restore();
          } else {
            ctx.save();
            if (m.done) ctx.globalAlpha = 0.45;
            ctx.font = "bold 16px sans-serif";
            ctx.textAlign = "center";
            ctx.textBaseline = "middle";
            ctx.fillStyle = color;
            ctx.fillText(m.egg ? "蛋" : "✦", px, py);
            ctx.restore();
          }
          controls.marker(ctx, m, px, py);
          ctx.restore();
        }
        const details: string[] = [];
        if (routes.length > 0) details.push(routes.length + " 条路线");
        if (kiboSpawns.length > 0) details.push(kiboSpawns.length + " 个追踪点位");
        if (overlayData.discoveries) {
          const eggs = markers.filter(m => m.egg).length;
          details.push("星彩 " + (markers.length - eggs), "奇波蛋 " + eggs);
        }
        drawTopHintPill(ctx, width, [regionName, ...details].join(" · "));
        controls.finish(ctx, width, height);
        return;
      }

      // ── Mode B: Open World Minimap 2x FOV Expanded Radar + Bold GPS Routes ──
      if (d.mode === "minimap" && d.region) {
        // Round radar center & radius to exact 1:1 CSS pixels covering the in-game minimap (+6% rim)
        const cx = Math.round(d.cxNorm * width);
        const cy = Math.round(d.cyNorm * height);
        const exactR = Math.max(24, d.rNormY * height);
        const r = Math.round(exactR * 1.06);
        const viewWorldRadius = d.worldRadius * MINIMAP_FOV_MULTIPLIER;
        const pxPerWorld = r / viewWorldRadius;

        const toMini = (wx: number, wy: number): [number, number] => [
          cx + (wx - d.x) * pxPerWorld,
          cy + (wy - d.y) * pxPerWorld,
        ];

        const segments = routes.filter(line => line.id.startsWith("eff80-"));
        const target = segments.length
          ? efficiencyTarget(segments, d.x, d.y, navRef.current, MAP_SCALE[d.region])
          : pickOrAdvanceWaypoint(routes, d.x, d.y, navRef.current);

        // 1. Draw 2x FOV HD terrain clipped inside the circular radar
        ctx.save();
        ctx.beginPath();
        ctx.arc(cx, cy, r, 0, Math.PI * 2);
        ctx.clip();

        ctx.fillStyle = "rgba(12, 18, 28, 0.92)";
        ctx.fillRect(cx - r, cy - r, r * 2, r * 2);

        const cache = tileCacheRef.current;
        const overviewImg = ensureOverviewImage(cache, d.region, markAssetDirty);
        if (overviewImg) {
          const [mapLeft, mapTop] = toMini(0, 0);
          const mapDrawSize = MAP_SIZE * pxPerWorld;
          ctx.drawImage(overviewImg, mapLeft, mapTop, mapDrawSize, mapDrawSize);
        }

        const visLeft = d.x - viewWorldRadius;
        const visTop = d.y - viewWorldRadius;
        const visRight = d.x + viewWorldRadius;
        const visBottom = d.y + viewWorldRadius;
        const minTx = Math.max(0, Math.floor(visLeft / TILE_MAP_SPAN));
        const maxTx = Math.min(TILE_GRID_COUNT - 1, Math.floor(visRight / TILE_MAP_SPAN));
        const minTy = Math.max(0, Math.floor(visTop / TILE_MAP_SPAN));
        const maxTy = Math.min(TILE_GRID_COUNT - 1, Math.floor(visBottom / TILE_MAP_SPAN));
        const tileScreenSpan = TILE_MAP_SPAN * pxPerWorld;
        for (let ty = minTy; ty <= maxTy; ty++) {
          for (let tx = minTx; tx <= maxTx; tx++) {
            const tileImg = getTileImage(cache, d.region, tx, ty, markAssetDirty);
            if (tileImg) {
              const [sx, sy] = toMini(tx * TILE_MAP_SPAN, ty * TILE_MAP_SPAN);
              ctx.drawImage(tileImg, sx, sy, tileScreenSpan + 0.5, tileScreenSpan + 0.5);
            }
          }
        }

        // Subtle rim vignette for route readability
        const vig = ctx.createRadialGradient(cx, cy, r * 0.68, cx, cy, r);
        vig.addColorStop(0, "rgba(10, 14, 22, 0)");
        vig.addColorStop(1, "rgba(10, 14, 22, 0.36)");
        ctx.fillStyle = vig;
        ctx.fillRect(cx - r, cy - r, r * 2, r * 2);

        // 1B. Draw Kibo coverage layer inside 2x minimap radar if enabled for this region
        const miniCov =
          overlayData.showCoverage && overlayData.region === d.region
            ? (overlayData.coverageStrokes ?? [])
            : [];
        if (miniCov.length > 0) {
          if (!coverageBufferRef.current) {
            coverageBufferRef.current = document.createElement("canvas");
          }
          const buf = coverageBufferRef.current;
          if (buf.width !== Math.round(width) || buf.height !== Math.round(height)) {
            buf.width = Math.max(1, Math.round(width));
            buf.height = Math.max(1, Math.round(height));
          }
          const cctx = buf.getContext("2d");
          if (cctx) {
            cctx.clearRect(0, 0, buf.width, buf.height);
            const scaleM = MAP_SCALE[d.region] ?? 0.256;
            cctx.fillStyle = "#4FE6DF";
            for (const s of miniCov) {
              const [sx, sy] = toMini(s.x, s.y);
              const sr = (s.radiusM / scaleM) * pxPerWorld;
              if (Math.hypot(sx - cx, sy - cy) > r + sr + 4) continue;
              cctx.beginPath();
              cctx.arc(sx, sy, Math.max(2, sr), 0, Math.PI * 2);
              cctx.fill();
            }
            ctx.save();
            ctx.globalAlpha = 0.36;
            ctx.drawImage(buf, 0, 0, width, height);
            ctx.restore();
          }
        }

        // 2. Draw BOLD routes at 2x FOV scale
        ctx.lineJoin = "round";
        ctx.lineCap = "round";
        for (const line of routes) {
          if (line.points.length < 2) continue;
          const pts = line.points.map(([wx, wy]) => toMini(wx, wy));

          ctx.beginPath();
          ctx.moveTo(pts[0][0], pts[0][1]);
          for (let i = 1; i < pts.length; i++) {
            ctx.lineTo(pts[i][0], pts[i][1]);
          }
          ctx.strokeStyle = "rgba(8, 12, 20, 0.92)";
          ctx.lineWidth = 7.6;
          ctx.stroke();

          ctx.strokeStyle = line.color || "#38D9F5";
          ctx.lineWidth = 4.2;
          ctx.stroke();

          for (let i = 0; i < pts.length - 1; i++) {
            const [x1, y1] = pts[i];
            const [x2, y2] = pts[i + 1];
            const segLen = Math.hypot(x2 - x1, y2 - y1);
            if (segLen >= 28) {
              const mx = (x1 + x2) * 0.5;
              const my = (y1 + y2) * 0.5;
              if (Math.hypot(mx - cx, my - cy) <= r - 8) {
                drawArrowHead(ctx, mx, my, Math.atan2(y2 - y1, x2 - x1), 6.2, line.color || "#38D9F5");
              }
            }
          }

          if (line.id.startsWith("ref-guide-")) {
            const isChestGuide = overlayData.sourceLabel === "route_editor_chest_guide";
            const scaleM = MAP_SCALE[d.region] ?? 0.256;
            for (let i = 1; i < pts.length; i++) {
              const [wx, wy] = line.points[i];
              const [px, py] = pts[i];
              if (Math.hypot(px - cx, py - cy) > r - 8) continue;
              const matchedDisc = (overlayData.discoveries ?? []).find(
                (disc) => disc.region === d.region && Math.hypot(disc.x - wx, disc.y - wy) < 2.0,
              );
              const distM = Math.hypot(wx - d.x, wy - d.y) * scaleM;
              const isDone = Boolean(matchedDisc?.done) || (isChestGuide && distM <= 2.5);
              ctx.save();
              if (isChestGuide && !isDone && distM <= 18) {
                // Draw faint dashed [F]-interact target ring (~2.5m) around nearby uncovered chest spots
                const fRingPx = Math.max(7, (2.5 / scaleM) * pxPerWorld);
                ctx.beginPath();
                ctx.arc(px, py, fRingPx, 0, Math.PI * 2);
                ctx.strokeStyle = "rgba(52, 211, 153, 0.85)";
                ctx.lineWidth = 1.6;
                ctx.setLineDash([4, 3]);
                ctx.stroke();
                ctx.setLineDash([]);
              }
              if (isDone) {
                // Bright glowing emerald green checkmark when valid / covered!
                ctx.beginPath();
                ctx.arc(px, py, 10.5, 0, Math.PI * 2);
                ctx.fillStyle = "rgba(16, 185, 129, 0.34)";
                ctx.fill();
                ctx.beginPath();
                ctx.arc(px, py, 7.0, 0, Math.PI * 2);
                ctx.fillStyle = "#10B981";
                ctx.fill();
                ctx.lineWidth = 1.8;
                ctx.strokeStyle = "#ECFDF5";
                ctx.stroke();
                ctx.font = "bold 9.5px sans-serif";
                ctx.fillStyle = "#FFFFFF";
                ctx.textAlign = "center";
                ctx.textBaseline = "middle";
                ctx.fillText("✓", px, py + 0.5);
              } else {
                ctx.beginPath();
                ctx.arc(px, py, 5.4, 0, Math.PI * 2);
                ctx.fillStyle = "#FEF08A";
                ctx.fill();
                ctx.lineWidth = 1.8;
                ctx.strokeStyle = "#0B111C";
                ctx.stroke();
              }
              ctx.restore();
            }
          }
        }

        if (segments.length && overlayData.showCoverage) {
          ctx.save();
          ctx.strokeStyle = "rgba(255,255,255,.78)";
          ctx.lineWidth = 1.4;
          ctx.setLineDash([5, 4]);
          ctx.beginPath();
          ctx.arc(cx, cy, 80 * pxPerWorld / MAP_SCALE[d.region], 0, Math.PI * 2);
          ctx.stroke();
          ctx.restore();
        }
        for (const [idx, route] of segments.entries()) {
          for (const end of [false, true]) {
            const [x, y] = toMini(...route.points[end ? route.points.length - 1 : 0]);
            if (Math.hypot(x - cx, y - cy) > r - 12) continue;
            ctx.save();
            ctx.beginPath();
            ctx.arc(x, y, end ? 6 : 11, 0, Math.PI * 2);
            ctx.fillStyle = "#101b30";
            ctx.fill();
            ctx.strokeStyle = route.color;
            ctx.lineWidth = 2.5;
            ctx.stroke();
            if (!end) {
              ctx.font = "bold 13px sans-serif";
              ctx.textAlign = "center";
              ctx.textBaseline = "middle";
              ctx.fillStyle = "#fff";
              ctx.fillText(String(idx + 1), x, y);
            }
            ctx.restore();
          }
        }

        // Draw only the nearby selected Kibo / encyclopedia collectible markers above route lines.
        for (const spawn of kiboSpawns) {
          const [sx, sy] = toMini(spawn.x, spawn.y);
          if ((sx - cx) ** 2 + (sy - cy) ** 2 > r * r) continue;
          drawKiboSpawnMarker(ctx, tileCacheRef.current, spawn.kiboId, sx, sy, markAssetDirty, 20, spawn.iconSrc, spawn.color);
        }

        // Also draw nearby egg & star discovery markers inside the 2x minimap circle.
        const miniDiscoveries = overlayData.discoveries?.filter((m) => m.region === d.region) ?? [];
        for (const m of miniDiscoveries) {
          const [mx, my] = toMini(m.x, m.y);
          if ((mx - cx) ** 2 + (my - cy) ** 2 > (r - 6) * (r - 6)) continue;
          const color = m.done ? "#4ade80" : m.egg ? "#ffd572" : "#dfbaff";
          ctx.save();
          ctx.fillStyle = m.done ? "#103527" : "#19152d";
          ctx.strokeStyle = color;
          ctx.lineWidth = 1.8;
          ctx.beginPath();
          ctx.arc(mx, my, 10, 0, Math.PI * 2);
          ctx.fill();
          ctx.stroke();
          const icon = ensureStarMarkerIcon(tileCacheRef.current, markAssetDirty, m.egg);
          if (icon) {
            if (m.done) ctx.globalAlpha = 0.45;
            ctx.drawImage(icon, mx - 8, my - 8, 16, 16);
          } else {
            ctx.font = "bold 10px sans-serif";
            ctx.textAlign = "center";
            ctx.textBaseline = "middle";
            ctx.fillStyle = color;
            ctx.fillText(m.egg ? "蛋" : "✦", mx, my);
          }
          ctx.restore();
        }

        // 3. Next waypoint target inside the 2x minimap circle
        if (target) {
          const [tx, ty] = toMini(target.x, target.y);
          const dPx = Math.hypot(tx - cx, ty - cy);
          if (dPx <= r - 8) {
            ctx.beginPath();
            ctx.arc(tx, ty, 8, 0, Math.PI * 2);
            ctx.fillStyle = "rgba(56, 217, 245, 0.36)";
            ctx.fill();
            ctx.beginPath();
            ctx.arc(tx, ty, 4.6, 0, Math.PI * 2);
            ctx.fillStyle = "#FFFFFF";
            ctx.fill();
            ctx.lineWidth = 2.2;
            ctx.strokeStyle = target.route.color || "#38D9F5";
            ctx.stroke();
          }
        }

        // 4. Player heading cone & directional arrow right at center
        if (d.heading !== null && Number.isFinite(d.heading)) {
          const rad = ((d.heading - 90) * Math.PI) / 180;
          const coneGrad = ctx.createRadialGradient(cx, cy, 2, cx, cy, r * 0.42);
          coneGrad.addColorStop(0, "rgba(56, 217, 245, 0.42)");
          coneGrad.addColorStop(1, "rgba(56, 217, 245, 0)");
          ctx.beginPath();
          ctx.moveTo(cx, cy);
          ctx.arc(cx, cy, r * 0.42, rad - 0.42, rad + 0.42);
          ctx.closePath();
          ctx.fillStyle = coneGrad;
          ctx.fill();
          drawArrowHead(ctx, cx, cy, rad, 8, "#38D9F5");
        } else {
          ctx.beginPath();
          ctx.arc(cx, cy, 5, 0, Math.PI * 2);
          ctx.fillStyle = "#38D9F5";
          ctx.fill();
          ctx.lineWidth = 2;
          ctx.strokeStyle = "#FFFFFF";
          ctx.stroke();
        }
        ctx.restore();

        // 5. Crisp outer circular frame + "×2" FOV badge (glows emerald when inside chest [F] range!)
        const isChestGuideOverlay = overlayData.sourceLabel === "route_editor_chest_guide";
        let nearestChestGuide: { id: number; distM: number; done: boolean } | null = null;
        if (isChestGuideOverlay && (overlayData.discoveries?.length ?? 0) > 0) {
          const scaleM = MAP_SCALE[d.region] ?? 0.256;
          for (const disc of overlayData.discoveries ?? []) {
            if (disc.region !== d.region) continue;
            const dm = Math.hypot(disc.x - d.x, disc.y - d.y) * scaleM;
            if (!nearestChestGuide || dm < nearestChestGuide.distM) {
              nearestChestGuide = { id: disc.id, distM: dm, done: Boolean(disc.done) };
            }
          }
        }
        const chestValidNow = Boolean(nearestChestGuide && nearestChestGuide.distM <= 2.5);

        ctx.beginPath();
        ctx.arc(cx, cy, r, 0, Math.PI * 2);
        ctx.lineWidth = chestValidNow ? 7.5 : 6;
        ctx.strokeStyle = chestValidNow ? "rgba(6, 78, 59, 0.92)" : "rgba(5, 22, 35, 0.92)";
        ctx.stroke();
        ctx.lineWidth = chestValidNow ? 3.4 : 2.6;
        ctx.strokeStyle = chestValidNow ? "#10B981" : "#6CFFF4";
        ctx.stroke();

        const badgeX = cx + r * 0.72;
        const badgeY = cy - r * 0.72;
        ctx.fillStyle = "rgba(15, 23, 42, 0.90)";
        ctx.beginPath();
        ctx.roundRect(badgeX - 16, badgeY - 10, 32, 20, 10);
        ctx.fill();
        ctx.strokeStyle = "rgba(56, 217, 245, 0.78)";
        ctx.lineWidth = 1;
        ctx.stroke();
        ctx.font = "700 11px 'Segoe UI', sans-serif";
        ctx.fillStyle = isStaleHold ? "#FBBF24" : "#38D9F5";
        ctx.textAlign = "center";
        ctx.textBaseline = "middle";
        ctx.fillText(isStaleHold ? "重定" : "×2", badgeX, badgeY);

        // 6. Rim GPS arrow & distance pill if next waypoint is outside the 2x circle
        if (target) {
          const [tx, ty] = toMini(target.x, target.y);
          const angle = Math.atan2(ty - cy, tx - cx);
          const dPx = Math.hypot(tx - cx, ty - cy);
          if (dPx > r - 8) {
            const ax = cx + Math.cos(angle) * (r - 2);
            const ay = cy + Math.sin(angle) * (r - 2);
            drawArrowHead(ctx, ax, ay, angle, 10, target.route.color || "#38D9F5");
          }

          const meters = Math.round(target.distWorld * (MAP_SCALE[d.region] ?? 0.256));
          const section = segments.indexOf(target.route);
          const arrived = target.index === target.total - 1 && meters <= 10;
          const next = segments[section + 1];
          const pillText = chestValidNow && nearestChestGuide
            ? `✓ 宝箱 #${nearestChestGuide.id} 有效（${nearestChestGuide.distM.toFixed(1)}m · [F] 范围）→ 按 F8`
            : isChestGuideOverlay && nearestChestGuide && nearestChestGuide.distM <= 20
              ? `宝箱 #${nearestChestGuide.id} · 还差 ${nearestChestGuide.distM.toFixed(1)}m（进 2.5m 亮绿）`
              : section < 0
            ? `视野 ×2 · 路线站 ${target.index + 1}/${target.total} · ${meters}m`
            : arrived
              ? (next ? `第${section + 1}段结束 · 传送至${next.startInfo?.label}` : "末段已到达")
              : `第${section + 1}/${segments.length}段 · ${target.index + 1}/${target.total} · ${meters}m`;
          ctx.font = "600 11.5px 'Segoe UI', 'Microsoft YaHei', sans-serif";
          const pw = ctx.measureText(pillText).width + 18;
          const px = Math.max(8, Math.min(width - pw - 8, cx - pw / 2));
          const py = cy + r + 8;
          ctx.fillStyle = "rgba(15, 23, 42, 0.86)";
          ctx.beginPath();
          ctx.roundRect(px, py, pw, 22, 11);
          ctx.fill();
          ctx.strokeStyle = "rgba(56, 217, 245, 0.58)";
          ctx.lineWidth = 1;
          ctx.stroke();
          ctx.fillStyle = "#F8FAFC";
          ctx.textAlign = "center";
          ctx.textBaseline = "middle";
          ctx.fillText(pillText, px + pw / 2, py + 11);
        }

        const regionName = REGION_LABELS[d.region] ?? d.region;
        if (snap.state === "tracking") controls.guide(ctx, cx, cy, r, viewWorldRadius, target ? 54 : 24);
        drawTopHintPill(ctx, width, `大底图覆盖 · ${regionName} · 视野 ×2`);
        return;
      }

      drawTopHintPill(ctx, width, "大底图覆盖已开启 · 正在同步位置");
    };

    rafId = window.requestAnimationFrame(renderFrame);

    return () => {
      active = false;
      window.cancelAnimationFrame(rafId);
      stopControls();
      unlistenPos();
      unlistenData();
      unlistenAutoEgg?.();
    };
  }, []);

  return (
    <canvas
      ref={canvasRef}
      className="fixed inset-0 w-screen h-screen cursor-pointer select-none"
      style={{ background: "transparent" }}
    />
  );
}
