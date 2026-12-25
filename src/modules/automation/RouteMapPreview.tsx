import { useEffect, useMemo, useRef, useState } from "react";
import { Map as MapIcon } from "lucide-react";
import type { AutomationRegion, AutomationRoute, RouteWaypoint } from "@/types/automation";
import { CANVAS_SIZE } from "./routeEditorMath";
import { routeSegments } from "./routeV2Codec";
import {
  REGION_NAME_MAP,
  type SplitMapRegion,
  type SubRoutePreset,
  getSubRoutePresets,
} from "./subRouteCatalog";
import { findBeaconLabel, type TeleportBeaconOption, useTeleportCatalog } from "./teleportCatalog";

const FALLBACK_COLORS = ["#ffd166", "#5ad1ff", "#ff8f6b", "#8be28b", "#c59bff", "#6be3c8"];

export interface RouteMapPreviewProps {
  /** Current map region to display. */
  region: AutomationRegion;
  /** When displaying split sub-routes (normal route mode), pass the 3 presets and which IDs are selected. */
  splitMode: boolean;
  selectedSubRouteIds: string[];
  onToggleSubRoute?: (id: string) => void;
  /** All loaded routes (used to look up sub-routes or the active single route). */
  routes: AutomationRoute[];
  /** Active single route when not in splitMode (e.g., custom route or shiny tab). */
  singleRoute: AutomationRoute | null;
  /** Optional live player position parsed from telemetry. */
  livePose?: RouteWaypoint | null;
}

function toPx(point: RouteWaypoint, size: number): { x: number; y: number } {
  return {
    x: (point.x / CANVAS_SIZE) * size,
    y: (point.y / CANVAS_SIZE) * size,
  };
}

function strokePoints(ctx: CanvasRenderingContext2D, points: RouteWaypoint[], size: number, loop = false): void {
  if (points.length < 2) return;
  ctx.beginPath();
  points.forEach((pt, idx) => {
    const p = toPx(pt, size);
    if (idx === 0) ctx.moveTo(p.x, p.y);
    else ctx.lineTo(p.x, p.y);
  });
  if (loop) {
    const first = toPx(points[0], size);
    ctx.lineTo(first.x, first.y);
  }
  ctx.stroke();
}

function drawRouteOverlay(
  ctx: CanvasRenderingContext2D,
  size: number,
  route: AutomationRoute,
  color: string,
  highlighted: boolean,
  badgeText: string,
): void {
  const segs = route.segments && route.segments.length > 0 ? routeSegments(route) : null;
  const polylines = segs ? segs.map((s) => s.waypoints) : [route.waypoints];

  ctx.save();
  ctx.lineJoin = "round";
  ctx.lineCap = "round";

  if (!highlighted) {
    ctx.globalAlpha = 0.24;
    ctx.strokeStyle = color;
    ctx.lineWidth = 2;
    ctx.setLineDash([5, 4]);
    polylines.forEach((pts) => strokePoints(ctx, pts, size, false));
    ctx.restore();
    return;
  }

  // Outer contrast halo so route stays readable over bright snow or green terrain
  ctx.strokeStyle = "rgba(15, 23, 42, 0.78)";
  ctx.lineWidth = 6.2;
  polylines.forEach((pts, idx) =>
    strokePoints(ctx, pts, size, Boolean(route.loop && idx === polylines.length - 1)),
  );

  // Vivid main stroke
  ctx.strokeStyle = color;
  ctx.lineWidth = 3.2;
  polylines.forEach((pts, idx) =>
    strokePoints(ctx, pts, size, Boolean(route.loop && idx === polylines.length - 1)),
  );

  // Mark each segment's start dot + direction indicator
  polylines.forEach((pts, segIdx) => {
    if (pts.length === 0) return;
    const start = toPx(pts[0], size);
    ctx.beginPath();
    ctx.arc(start.x, start.y, segIdx === 0 ? 4.5 : 3.2, 0, Math.PI * 2);
    ctx.fillStyle = color;
    ctx.fill();
    ctx.lineWidth = 1.5;
    ctx.strokeStyle = "#0f172a";
    ctx.stroke();

    // Small arrowhead near midpoint of each segment to indicate travel direction
    if (pts.length >= 4) {
      const midIdx = Math.floor(pts.length / 2);
      const a = toPx(pts[Math.max(0, midIdx - 1)], size);
      const b = toPx(pts[Math.min(pts.length - 1, midIdx + 1)], size);
      const angle = Math.atan2(b.y - a.y, b.x - a.x);
      if (Math.hypot(b.x - a.x, b.y - a.y) > 2) {
        const len = 6.5;
        ctx.beginPath();
        ctx.moveTo(b.x, b.y);
        ctx.lineTo(b.x - len * Math.cos(angle - 0.55), b.y - len * Math.sin(angle - 0.55));
        ctx.lineTo(b.x - len * Math.cos(angle + 0.55), b.y - len * Math.sin(angle + 0.55));
        ctx.closePath();
        ctx.fillStyle = color;
        ctx.fill();
        ctx.strokeStyle = "#0f172a";
        ctx.lineWidth = 1;
        ctx.stroke();
      }
    }
  });

  // Prominent route number / start badge at first point
  const firstPt = polylines[0]?.[0];
  if (firstPt && badgeText) {
    const p = toPx(firstPt, size);
    ctx.beginPath();
    ctx.arc(p.x, p.y, 10.5, 0, Math.PI * 2);
    ctx.fillStyle = color;
    ctx.fill();
    ctx.lineWidth = 2.2;
    ctx.strokeStyle = "#0f172a";
    ctx.stroke();
    ctx.fillStyle = "#0f172a";
    ctx.font = "bold 11px sans-serif";
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.fillText(badgeText, p.x, p.y + 0.5);
  }

  ctx.restore();
}

function drawBeacons(
  ctx: CanvasRenderingContext2D,
  size: number,
  beacons: TeleportBeaconOption[],
  activeStartIds: Set<string>,
): void {
  beacons.forEach((beacon) => {
    const p = toPx({ x: beacon.x, y: beacon.y }, size);
    const active = activeStartIds.has(beacon.id);
    ctx.save();
    ctx.beginPath();
    ctx.arc(p.x, p.y, active ? 7.5 : 4.5, 0, Math.PI * 2);
    ctx.fillStyle = active ? "#0ea5e9" : "rgba(15, 23, 42, 0.72)";
    ctx.fill();
    ctx.lineWidth = active ? 2 : 1.1;
    ctx.strokeStyle = active ? "#fde047" : "rgba(56, 189, 248, 0.72)";
    ctx.stroke();
    if (active) {
      ctx.fillStyle = "#ffffff";
      ctx.font = "bold 8.5px sans-serif";
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";
      ctx.fillText("传", p.x, p.y + 0.5);
    }
    ctx.restore();
  });
}

export function RouteMapPreview(props: RouteMapPreviewProps) {
  const { region, splitMode, selectedSubRouteIds, onToggleSubRoute, routes, singleRoute, livePose } = props;
  const [image, setImage] = useState<HTMLImageElement | null>(null);
  const [canvasSize, setCanvasSize] = useState(340);
  const containerRef = useRef<HTMLDivElement | null>(null);
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const teleportCatalog = useTeleportCatalog();
  const beacons = teleportCatalog[region] ?? [];

  const presets: SubRoutePreset[] = useMemo(() => {
    if (!splitMode || (region !== "xysg" && region !== "fls")) return [];
    return getSubRoutePresets(region as SplitMapRegion);
  }, [region, splitMode]);

  const routesById = useMemo(() => {
    const map = new Map<string, AutomationRoute>();
    routes.forEach((r) => map.set(r.id, r));
    return map;
  }, [routes]);

  useEffect(() => {
    let cancelled = false;
    const img = new Image();
    img.onload = () => {
      if (!cancelled) setImage(img);
    };
    img.onerror = () => {
      if (!cancelled) setImage(null);
    };
    img.src = `/map-assets/overview/${region}.webp`;
    return () => {
      cancelled = true;
    };
  }, [region]);

  useEffect(() => {
    const el = containerRef.current;
    if (!el) return;
    const measure = () => {
      const rect = el.getBoundingClientRect();
      const next = Math.max(200, Math.floor(Math.min(rect.width - 8, rect.height - 8)));
      setCanvasSize(next);
    };
    measure();
    const obs = new ResizeObserver(measure);
    obs.observe(el);
    return () => obs.disconnect();
  }, []);

  const activeStartBeaconIds = useMemo(() => {
    const set = new Set<string>();
    if (splitMode && presets.length > 0) {
      const selSet = new Set(selectedSubRouteIds);
      presets.forEach((preset) => {
        if (!selSet.has(preset.id)) return;
        const r = routesById.get(preset.id);
        const tp = r?.startTeleportId || r?.segments?.[0]?.teleportId;
        if (tp) set.add(tp);
      });
    } else if (singleRoute) {
      const tp = singleRoute.startTeleportId || singleRoute.segments?.[0]?.teleportId;
      if (tp) set.add(tp);
    }
    return set;
  }, [presets, routesById, selectedSubRouteIds, singleRoute, splitMode]);

  const startBeaconSummary = useMemo(() => {
    if (activeStartBeaconIds.size === 0) return "未选择路线";
    return Array.from(activeStartBeaconIds)
      .map((id) => {
        const label = findBeaconLabel(teleportCatalog, region, id);
        return label.replace(/^\d+号\s*·\s*/, "");
      })
      .join(" / ");
  }, [activeStartBeaconIds, region, teleportCatalog]);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    canvas.width = Math.round(canvasSize * dpr);
    canvas.height = Math.round(canvasSize * dpr);
    const ctx = canvas.getContext("2d");
    if (!ctx) return;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, canvasSize, canvasSize);

    // 1. Background map image
    if (image) {
      ctx.drawImage(image, 0, 0, canvasSize, canvasSize);
      ctx.fillStyle = "rgba(8, 15, 25, 0.22)";
      ctx.fillRect(0, 0, canvasSize, canvasSize);
    } else {
      ctx.fillStyle = "#17242e";
      ctx.fillRect(0, 0, canvasSize, canvasSize);
      ctx.strokeStyle = "rgba(255,255,255,0.08)";
      ctx.lineWidth = 1;
      for (let i = 0; i <= 8; i += 1) {
        const at = (i / 8) * canvasSize;
        ctx.beginPath();
        ctx.moveTo(at, 0);
        ctx.lineTo(at, canvasSize);
        ctx.stroke();
        ctx.beginPath();
        ctx.moveTo(0, at);
        ctx.lineTo(canvasSize, at);
        ctx.stroke();
      }
    }

    // 2. Teleport beacons
    drawBeacons(ctx, canvasSize, beacons, activeStartBeaconIds);

    // 3. Routes overlay
    if (splitMode && presets.length > 0) {
      const selSet = new Set(selectedSubRouteIds);
      // Draw unselected first so highlighted routes always sit crisply on top
      presets.forEach((preset) => {
        if (selSet.has(preset.id)) return;
        const r = routesById.get(preset.id);
        if (r) drawRouteOverlay(ctx, canvasSize, r, preset.color, false, String(preset.partNumber));
      });
      presets.forEach((preset) => {
        if (!selSet.has(preset.id)) return;
        const r = routesById.get(preset.id);
        if (r) drawRouteOverlay(ctx, canvasSize, r, preset.color, true, String(preset.partNumber));
      });
    } else if (singleRoute) {
      const segs = singleRoute.segments && singleRoute.segments.length > 0 ? routeSegments(singleRoute) : null;
      if (segs) {
        segs.forEach((seg, idx) => {
          const color = FALLBACK_COLORS[idx % FALLBACK_COLORS.length];
          const pseudo: AutomationRoute = {
            ...singleRoute,
            segments: [seg],
            waypoints: seg.waypoints,
          };
          drawRouteOverlay(ctx, canvasSize, pseudo, color, true, idx === 0 ? "起" : "");
        });
      } else {
        drawRouteOverlay(ctx, canvasSize, singleRoute, "#ffd166", true, "起");
      }
    }

    // 4. Live player marker
    if (livePose && Number.isFinite(livePose.x) && Number.isFinite(livePose.y)) {
      const p = toPx(livePose, canvasSize);
      ctx.save();
      ctx.beginPath();
      ctx.arc(p.x, p.y, 9, 0, Math.PI * 2);
      ctx.fillStyle = "rgba(78, 242, 255, 0.28)";
      ctx.fill();
      ctx.beginPath();
      ctx.arc(p.x, p.y, 4.8, 0, Math.PI * 2);
      ctx.fillStyle = "#4ef2ff";
      ctx.fill();
      ctx.lineWidth = 1.8;
      ctx.strokeStyle = "#ffffff";
      ctx.stroke();
      ctx.restore();
    }
  }, [activeStartBeaconIds, beacons, canvasSize, image, livePose, presets, routesById, selectedSubRouteIds, singleRoute, splitMode]);

  return (
    <div className="flex-[1.15] min-h-[280px] rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] p-3.5 flex flex-col gap-2.5 overflow-hidden">
      <div className="shrink-0 flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2 min-w-0">
          <MapIcon className="w-4 h-4 text-[var(--accent)] shrink-0" />
          <h2 className="text-[14.5px] font-semibold truncate">
            路线地图 · {REGION_NAME_MAP[region] ?? region}
          </h2>
          {splitMode && presets.length > 0 ? (
            <span className="text-[11.5px] px-2 py-0.5 rounded-full bg-[var(--bg-canvas)] border border-[var(--border-subtle)] text-[var(--text-secondary)]">
              已选 {selectedSubRouteIds.length}/{presets.length} 条
            </span>
          ) : singleRoute ? (
            <span className="text-[11.5px] px-2 py-0.5 rounded-full bg-[var(--bg-canvas)] border border-[var(--border-subtle)] text-[var(--text-secondary)] truncate max-w-[200px]">
              {singleRoute.name}
            </span>
          ) : null}
        </div>

        {splitMode && presets.length > 0 ? (
          <div className="flex flex-wrap items-center gap-1.5">
            {presets.map((preset) => {
              const selected = selectedSubRouteIds.includes(preset.id);
              return (
                <button
                  key={preset.id}
                  type="button"
                  onClick={() => onToggleSubRoute?.(preset.id)}
                  title={`${selected ? "点击取消" : "点击勾选"} ${preset.shortLabel}（${preset.areaHint}）`}
                  className={`h-7 px-2.5 rounded-lg border text-[11.5px] font-medium flex items-center gap-1.5 cursor-pointer transition-all ${
                    selected
                      ? "border-[var(--border-strong)] bg-[var(--bg-active)] text-[var(--text-primary)]"
                      : "border-[var(--border-subtle)] bg-[var(--bg-canvas)] text-[var(--text-muted)] opacity-60 hover:opacity-95"
                  }`}
                >
                  <span
                    className="w-2.5 h-2.5 rounded-full shrink-0"
                    style={{ backgroundColor: preset.color, opacity: selected ? 1 : 0.45 }}
                  />
                  <span>{preset.shortLabel}</span>
                </button>
              );
            })}
          </div>
        ) : null}
      </div>

      <div
        ref={containerRef}
        className="flex-1 min-h-0 rounded-xl border border-[var(--border-subtle)] bg-[#0f172a] flex items-center justify-center overflow-hidden p-1"
      >
        <canvas
          ref={canvasRef}
          style={{ width: canvasSize, height: canvasSize }}
          className="rounded-lg block"
        />
      </div>

      <div className="shrink-0 flex flex-wrap items-center justify-between gap-2 text-[11.5px] text-[var(--text-muted)]">
        <span className="truncate">
          起始传送点：<span className="text-[var(--text-secondary)] font-medium">{startBeaconSummary}</span>
        </span>
        <span>亮色 = 当前将跑路线 · 虚线 = 未选路线</span>
      </div>
    </div>
  );
}
