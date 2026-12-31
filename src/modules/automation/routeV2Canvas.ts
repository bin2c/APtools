import type { AutomationRoute, RouteWaypoint } from "@/types/automation";
import type { RouteLine } from "@/types/map";
import { CANVAS_SIZE } from "./routeEditorMath";
import { routeSegments } from "./routeV2Codec";
import type { TeleportBeaconOption } from "./teleportCatalog";

const SEGMENT_COLORS = [
  "#fbbf24", "#38bdf8", "#fb7185", "#4ade80", "#c084fc",
  "#facc15", "#2dd4bf", "#f472b6", "#60a5fa", "#fb923c",
];

export interface MapCamera {
  /** Zoom factor >= 1 (1 = full 8192 map fits inside viewport). */
  zoom: number;
  /** Center X in 8192 map coordinates. */
  centerX: number;
  /** Center Y in 8192 map coordinates. */
  centerY: number;
}

export const DEFAULT_CAMERA: MapCamera = { zoom: 1, centerX: CANVAS_SIZE / 2, centerY: CANVAS_SIZE / 2 };

export interface KiboOverlayPoint {
  kiboId: string;
  name: string;
  x: number;
  y: number;
}

export interface ReferenceSpotPoint {
  id: string;
  index: number;
  kind: "egg" | "chest";
  x: number;
  y: number;
  label: string;
  beaconId: string;
  beaconName: string;
  covered: boolean;
}

export interface RoutePreviewOptions {
  selectedPoint?: number;
  dragIndex?: number;
  selectedSegment?: number;
  liveTrail?: RouteWaypoint[];
  livePlayer?: { x: number; y: number; heading?: number | null } | null;
  beacons?: TeleportBeaconOption[];
  kiboSpawns?: KiboOverlayPoint[];
  kiboIcons?: Record<string, HTMLImageElement>;
  referenceSpots?: ReferenceSpotPoint[];
  referenceGuideLines?: RouteLine[];
  selectedRefSpotId?: string | null;
  hoveredRefSpotId?: string | null;
  hoveredBeaconId?: string | null;
  camera?: MapCamera;
}

/** Compute screen (canvas CSS pixel) position for a 8192-space point under the given viewport and camera. */
export function mapToScreen(
  point: RouteWaypoint,
  width: number,
  height: number,
  camera: MapCamera = DEFAULT_CAMERA,
): { x: number; y: number } {
  const baseScale = Math.min(width, height) / CANVAS_SIZE;
  const scale = baseScale * camera.zoom;
  return {
    x: width / 2 + (point.x - camera.centerX) * scale,
    y: height / 2 + (point.y - camera.centerY) * scale,
  };
}

/** Convert a CSS pixel point inside the canvas to 8192 map coordinates under the given camera. */
export function screenToMap(
  sx: number,
  sy: number,
  width: number,
  height: number,
  camera: MapCamera = DEFAULT_CAMERA,
): RouteWaypoint {
  const baseScale = Math.min(width, height) / CANVAS_SIZE;
  const scale = Math.max(1e-6, baseScale * camera.zoom);
  const mx = camera.centerX + (sx - width / 2) / scale;
  const my = camera.centerY + (sy - height / 2) / scale;
  return {
    x: Math.min(CANVAS_SIZE, Math.max(0, Math.round(mx * 10) / 10)),
    y: Math.min(CANVAS_SIZE, Math.max(0, Math.round(my * 10) / 10)),
  };
}

/** Compute a camera that cleanly frames a list of 8192 map points. */
export function cameraForPoints(points: RouteWaypoint[], minZoom = 1.6, maxZoom = 6.5): MapCamera {
  if (points.length === 0) return DEFAULT_CAMERA;
  let minX = Infinity;
  let maxX = -Infinity;
  let minY = Infinity;
  let maxY = -Infinity;
  for (const p of points) {
    if (p.x < minX) minX = p.x;
    if (p.x > maxX) maxX = p.x;
    if (p.y < minY) minY = p.y;
    if (p.y > maxY) maxY = p.y;
  }
  const span = Math.max(maxX - minX, maxY - minY, 320);
  const zoom = Math.min(maxZoom, Math.max(minZoom, (CANVAS_SIZE * 0.68) / span));
  return {
    zoom,
    centerX: Math.min(CANVAS_SIZE, Math.max(0, (minX + maxX) / 2)),
    centerY: Math.min(CANVAS_SIZE, Math.max(0, (minY + maxY) / 2)),
  };
}

/** Hit-test teleport beacons in screen pixels so clicking a beacon on the map selects it directly. */
export function hitTestBeacon(
  beacons: TeleportBeaconOption[],
  sx: number,
  sy: number,
  width: number,
  height: number,
  camera: MapCamera,
  radiusPx = 14,
): TeleportBeaconOption | null {
  let best: TeleportBeaconOption | null = null;
  let bestDist = radiusPx;
  for (const b of beacons) {
    const pos = mapToScreen({ x: b.x, y: b.y }, width, height, camera);
    const d = Math.hypot(pos.x - sx, pos.y - sy);
    if (d <= bestDist) {
      bestDist = d;
      best = b;
    }
  }
  return best;
}

/** Hit-test egg/chest reference coordinates in screen pixels. */
export function hitTestReferenceSpot(
  spots: ReferenceSpotPoint[],
  sx: number,
  sy: number,
  width: number,
  height: number,
  camera: MapCamera,
  radiusPx = 14,
): ReferenceSpotPoint | null {
  let best: ReferenceSpotPoint | null = null;
  let bestDist = radiusPx;
  for (const sp of spots) {
    const pos = mapToScreen({ x: sp.x, y: sp.y }, width, height, camera);
    const d = Math.hypot(pos.x - sx, pos.y - sy);
    if (d <= bestDist) {
      bestDist = d;
      best = sp;
    }
  }
  return best;
}

function strokePolyline(
  context: CanvasRenderingContext2D,
  points: RouteWaypoint[],
  width: number,
  height: number,
  camera: MapCamera,
  loop: boolean,
): void {
  if (points.length === 0) return;
  context.beginPath();
  points.forEach((point, index) => {
    const client = mapToScreen(point, width, height, camera);
    if (index === 0) context.moveTo(client.x, client.y);
    else context.lineTo(client.x, client.y);
  });
  if (loop && points.length > 1) {
    const first = mapToScreen(points[0], width, height, camera);
    const last = mapToScreen(points[points.length - 1], width, height, camera);
    context.moveTo(last.x, last.y);
    context.lineTo(first.x, first.y);
  }
  context.stroke();
}

function drawDirectionArrow(
  context: CanvasRenderingContext2D,
  from: { x: number; y: number },
  to: { x: number; y: number },
  color: string,
): void {
  const dx = to.x - from.x;
  const dy = to.y - from.y;
  const len = Math.hypot(dx, dy);
  if (len < 22) return;
  const mx = (from.x + to.x) / 2;
  const my = (from.y + to.y) / 2;
  const angle = Math.atan2(dy, dx);
  context.save();
  context.translate(mx, my);
  context.rotate(angle);
  context.beginPath();
  context.moveTo(5, 0);
  context.lineTo(-4, -3.5);
  context.lineTo(-4, 3.5);
  context.closePath();
  context.fillStyle = color;
  context.fill();
  context.restore();
}

export function drawRoutePreview(
  context: CanvasRenderingContext2D,
  width: number,
  image: HTMLImageElement | null,
  route: AutomationRoute | null,
  options: RoutePreviewOptions = {},
  height = width,
): void {
  const {
    selectedPoint = -1,
    dragIndex = -1,
    selectedSegment = -1,
    liveTrail = [],
    livePlayer = null,
    beacons = [],
    kiboSpawns = [],
    kiboIcons = {},
    referenceSpots = [],
    referenceGuideLines = [],
    selectedRefSpotId = null,
    hoveredRefSpotId = null,
    hoveredBeaconId = null,
    camera = DEFAULT_CAMERA,
  } = options;

  context.clearRect(0, 0, width, height);
  context.fillStyle = "#0f172a";
  context.fillRect(0, 0, width, height);

  const topLeft = mapToScreen({ x: 0, y: 0 }, width, height, camera);
  const bottomRight = mapToScreen({ x: CANVAS_SIZE, y: CANVAS_SIZE }, width, height, camera);
  const mapW = bottomRight.x - topLeft.x;
  const mapH = bottomRight.y - topLeft.y;

  if (image) {
    context.drawImage(image, topLeft.x, topLeft.y, mapW, mapH);
    context.fillStyle = "rgba(0,0,0,0.16)";
    context.fillRect(topLeft.x, topLeft.y, mapW, mapH);
  } else {
    context.fillStyle = "#172536";
    context.fillRect(topLeft.x, topLeft.y, mapW, mapH);
    context.strokeStyle = "rgba(255,255,255,0.09)";
    context.lineWidth = 1;
    for (let i = 0; i <= 8; i += 1) {
      const gx = topLeft.x + (i / 8) * mapW;
      const gy = topLeft.y + (i / 8) * mapH;
      context.beginPath();
      context.moveTo(gx, topLeft.y);
      context.lineTo(gx, bottomRight.y);
      context.stroke();
      context.beginPath();
      context.moveTo(topLeft.x, gy);
      context.lineTo(bottomRight.x, gy);
      context.stroke();
    }
  }

  // Draw Teleport Beacons (Boss direct-teleports as purple diamonds with name labels; regular nodes as blue dots)
  if (beacons.length > 0) {
    beacons.forEach((beacon) => {
      const client = mapToScreen({ x: beacon.x, y: beacon.y }, width, height, camera);
      if (client.x < -40 || client.x > width + 40 || client.y < -40 || client.y > height + 40) return;
      const isSelected = Boolean(route && route.startTeleportId === beacon.id);
      const isHovered = hoveredBeaconId === beacon.id;
      const isBoss = beacon.category === "boss";

      context.save();
      if (isBoss) {
        const r = isSelected || isHovered ? 9 : 7.5;
        context.beginPath();
        context.moveTo(client.x, client.y - r);
        context.lineTo(client.x + r, client.y);
        context.lineTo(client.x, client.y + r);
        context.lineTo(client.x - r, client.y);
        context.closePath();
        context.fillStyle = isSelected ? "#a855f7" : "rgba(88, 28, 135, 0.90)";
        context.fill();
        context.lineWidth = isSelected || isHovered ? 2.2 : 1.5;
        context.strokeStyle = isSelected ? "#fde047" : "#e879f9";
        context.stroke();
      } else {
        const r = isSelected || isHovered ? 8.5 : 6.5;
        context.beginPath();
        context.arc(client.x, client.y, r, 0, Math.PI * 2);
        context.fillStyle = isSelected ? "#0ea5e9" : "rgba(15, 23, 42, 0.85)";
        context.fill();
        context.lineWidth = isSelected || isHovered ? 2 : 1.4;
        context.strokeStyle = isSelected ? "#fde047" : "#38bdf8";
        context.stroke();
      }

      // Show readable name for Boss anchors, selected/hovered beacons, or when zoomed in
      const showName = isBoss || isSelected || isHovered || camera.zoom >= 2.2;
      if (showName) {
        const text = beacon.name.replace(/·(星脉节点|简易节点)$/, "");
        context.font = isSelected || isHovered ? "bold 11px sans-serif" : "600 10px sans-serif";
        const tw = context.measureText(text).width;
        const bx = client.x - tw / 2 - 4;
        const by = client.y - 23;
        context.fillStyle = isSelected ? "rgba(14, 165, 233, 0.92)" : isBoss ? "rgba(88, 28, 135, 0.86)" : "rgba(15, 23, 42, 0.84)";
        context.beginPath();
        context.roundRect(bx, by, tw + 8, 15, 4);
        context.fill();
        context.fillStyle = "#ffffff";
        context.textAlign = "center";
        context.textBaseline = "middle";
        context.fillText(text, client.x, by + 8);
      }
      context.restore();
    });
  }

  // Draw highlighted Kibo spawn points synced from Kibo Codex / Map Assistant
  if (kiboSpawns.length > 0) {
    const iconRadius = camera.zoom >= 2.2 ? 12 : 9.5;
    kiboSpawns.forEach((sp) => {
      const client = mapToScreen({ x: sp.x, y: sp.y }, width, height, camera);
      if (client.x < -30 || client.x > width + 30 || client.y < -30 || client.y > height + 30) return;
      context.save();
      // Amber glow ring
      context.beginPath();
      context.arc(client.x, client.y, iconRadius + 2.5, 0, Math.PI * 2);
      context.fillStyle = "rgba(245, 158, 11, 0.28)";
      context.fill();
      context.beginPath();
      context.arc(client.x, client.y, iconRadius, 0, Math.PI * 2);
      context.fillStyle = "rgba(15, 23, 42, 0.88)";
      context.fill();
      context.lineWidth = 1.8;
      context.strokeStyle = "#fbbf24";
      context.stroke();

      const img = kiboIcons[sp.kiboId];
      if (img && img.complete && img.naturalWidth > 0) {
        context.beginPath();
        context.arc(client.x, client.y, iconRadius - 1, 0, Math.PI * 2);
        context.clip();
        context.drawImage(img, client.x - iconRadius + 1, client.y - iconRadius + 1, (iconRadius - 1) * 2, (iconRadius - 1) * 2);
      } else {
        context.beginPath();
        context.arc(client.x, client.y, 4, 0, Math.PI * 2);
        context.fillStyle = "#fde047";
        context.fill();
      }
      context.restore();
    });
  }

  // Draw connected guide lines for Kibo Egg / Random Chest reference points when overlay/guide is active
  if (referenceGuideLines.length > 0) {
    referenceGuideLines.forEach((line) => {
      if (line.points.length < 2) return;
      const pts: RouteWaypoint[] = line.points.map(([x, y]) => ({ x, y }));
      context.save();
      context.lineJoin = "round";
      context.lineCap = "round";
      context.strokeStyle = "rgba(8, 12, 20, 0.72)";
      context.lineWidth = 4.6;
      context.setLineDash([7, 4]);
      strokePolyline(context, pts, width, height, camera, false);
      context.strokeStyle = line.color || "#38D9F5";
      context.lineWidth = 2.4;
      strokePolyline(context, pts, width, height, camera, false);
      context.setLineDash([]);
      for (let i = 1; i < pts.length; i += 1) {
        const a = mapToScreen(pts[i - 1], width, height, camera);
        const b = mapToScreen(pts[i], width, height, camera);
        drawDirectionArrow(context, a, b, line.color || "#38D9F5");
      }
      context.restore();
    });
  }

  // Draw pure coordinate reference spots for Kibo Egg & Random Chest dedicated pages
  if (referenceSpots.length > 0) {
    referenceSpots.forEach((spot) => {
      const client = mapToScreen({ x: spot.x, y: spot.y }, width, height, camera);
      if (client.x < -30 || client.x > width + 30 || client.y < -30 || client.y > height + 30) return;
      const isSelected = selectedRefSpotId === spot.id;
      const isHovered = hoveredRefSpotId === spot.id;
      const active = isSelected || isHovered;
      const r = spot.kind === "egg" && spot.index >= 100 ? (active ? 12 : 10.5) : active ? 10.5 : camera.zoom >= 2.2 ? 9 : 7.5;

      context.save();
      // Subtle glow ring for active or uncovered spots
      if (active) {
        context.beginPath();
        context.arc(client.x, client.y, r + 4.5, 0, Math.PI * 2);
        context.fillStyle = spot.covered ? "rgba(16, 185, 129, 0.35)" : "rgba(251, 191, 36, 0.42)";
        context.fill();
      }

      if (spot.kind === "chest") {
        // Rounded square chest pin
        const s = r * 1.85;
        context.beginPath();
        context.roundRect(client.x - s / 2, client.y - s / 2, s, s, 4);
        context.fillStyle = spot.covered ? "#059669" : "#d97706";
        context.fill();
        context.lineWidth = active ? 2.4 : 1.5;
        context.strokeStyle = active ? "#fef08a" : spot.covered ? "#6ee7b7" : "#fde68a";
        context.stroke();
      } else {
        // Oval/circle egg pin
        context.beginPath();
        context.ellipse(client.x, client.y, r * 0.88, r * 1.06, 0, 0, Math.PI * 2);
        context.fillStyle = spot.covered ? "#059669" : "#eab308";
        context.fill();
        context.lineWidth = active ? 2.4 : 1.5;
        context.strokeStyle = active ? "#fef08a" : spot.covered ? "#6ee7b7" : "#fef3c7";
        context.stroke();
      }

      // Show index number or checkmark inside pin
      context.fillStyle = "#0f172a";
      context.font = active || camera.zoom >= 2.2 ? "bold 9.5px sans-serif" : "bold 8px sans-serif";
      context.textAlign = "center";
      context.textBaseline = "middle";
      context.fillText(spot.covered ? "✓" : String(spot.index), client.x, client.y + 0.5);

      // Show tooltip pill on hover/selection
      if (active) {
        const tag = `#${spot.index} ${spot.label}`;
        context.font = "bold 10.5px sans-serif";
        const tw = context.measureText(tag).width;
        const bx = client.x - tw / 2 - 5;
        const by = client.y - r - 20;
        context.fillStyle = "rgba(15, 23, 42, 0.92)";
        context.beginPath();
        context.roundRect(bx, by, tw + 10, 16, 4);
        context.fill();
        context.strokeStyle = spot.covered ? "#34d399" : "#fbbf24";
        context.lineWidth = 1;
        context.stroke();
        context.fillStyle = "#f8fafc";
        context.fillText(tag, client.x, by + 8.5);
      }
      context.restore();
    });
  }

  if (route) {
  const segmented = Boolean(route.segments && route.segments.length > 0);
  if (segmented) {
    const segments = routeSegments(route);
    segments.forEach((segment, position) => {
      const selected = segment.index === selectedSegment;
      const color = SEGMENT_COLORS[position % SEGMENT_COLORS.length];
      context.save();
      context.lineJoin = "round";
      context.lineCap = "round";
      if (selected) {
        context.strokeStyle = "rgba(255,255,255,0.55)";
        context.lineWidth = 8;
        strokePolyline(context, segment.waypoints, width, height, camera, false);
      }
      context.strokeStyle = color;
      context.lineWidth = selected ? 3.8 : 2.5;
      if (segment.mode === "fly") context.setLineDash([8, 4]);
      strokePolyline(context, segment.waypoints, width, height, camera, Boolean(route.loop && position === segments.length - 1));
      context.setLineDash([]);
      context.restore();

      // Direction arrows on longer edges
      for (let i = 1; i < segment.waypoints.length; i += 1) {
        const a = mapToScreen(segment.waypoints[i - 1], width, height, camera);
        const b = mapToScreen(segment.waypoints[i], width, height, camera);
        drawDirectionArrow(context, a, b, color);
      }

      segment.waypoints.forEach((point, index) => {
        const client = mapToScreen(point, width, height, camera);
        const isRouteStart = position === 0 && index === 0;
        const isSegEnd = index === segment.waypoints.length - 1;
        context.beginPath();
        context.arc(client.x, client.y, isRouteStart ? 6.5 : isSegEnd ? 6 : selected ? 3.8 : 2.5, 0, Math.PI * 2);
        context.fillStyle = isRouteStart ? "#22c55e" : isSegEnd ? color : color;
        context.fill();
        if (isRouteStart || isSegEnd) {
          context.strokeStyle = "#ffffff";
          context.lineWidth = 1.6;
          context.stroke();
        }
        if (isSegEnd) {
          context.fillStyle = "#0f172a";
          context.font = "bold 9px sans-serif";
          context.textAlign = "center";
          context.textBaseline = "middle";
          context.fillText(String(position + 1), client.x, client.y + 0.5);
        }
      });
    });
  } else {
    const points = route.waypoints;
    if (points.length > 1) {
      context.strokeStyle = "#fbbf24";
      context.lineWidth = 3;
      strokePolyline(context, points, width, height, camera, Boolean(route.loop));
    }
    points.forEach((point, index) => {
      const client = mapToScreen(point, width, height, camera);
      const active = index === selectedPoint || index === dragIndex;
      context.beginPath();
      context.arc(client.x, client.y, active ? 9 : 6.5, 0, Math.PI * 2);
      context.fillStyle = active ? "#f43f5e" : "#ffffff";
      context.fill();
      context.lineWidth = 2;
      context.strokeStyle = "#0f172a";
      context.stroke();
      context.fillStyle = active ? "#ffffff" : "#0f172a";
      context.font = "bold 10px sans-serif";
      context.textAlign = "center";
      context.textBaseline = "middle";
      context.fillText(String(index + 1), client.x, client.y + 0.5);
    });
  }
  }

  // Live recording trail (cyan dashed glow)
  if (liveTrail.length > 0) {
    context.save();
    context.strokeStyle = "#22d3ee";
    context.lineWidth = 3.2;
    context.setLineDash([7, 5]);
    strokePolyline(context, liveTrail, width, height, camera, false);
    context.setLineDash([]);
    context.restore();
  }

  // High-contrast directional player pointer (ALWAYS drawn on top, even before creating a route)
  const pointerPos =
    livePlayer ?? (liveTrail.length > 0 ? { x: liveTrail[liveTrail.length - 1].x, y: liveTrail[liveTrail.length - 1].y, heading: null } : null);
  if (pointerPos) {
    const client = mapToScreen(pointerPos, width, height, camera);
    const hasHeading = pointerPos.heading !== null && pointerPos.heading !== undefined && Number.isFinite(pointerPos.heading);
    const angleRad = hasHeading ? ((pointerPos.heading as number) * Math.PI) / 180 : 0;

    context.save();
    context.translate(client.x, client.y);

    // Outer luminous halo so the pointer stands out immediately at 1.0x full-map zoom
    const halo = context.createRadialGradient(0, 0, 3, 0, 0, 22);
    halo.addColorStop(0, "rgba(250, 204, 21, 0.55)");
    halo.addColorStop(0.55, "rgba(56, 189, 248, 0.28)");
    halo.addColorStop(1, "rgba(56, 189, 248, 0)");
    context.fillStyle = halo;
    context.beginPath();
    context.arc(0, 0, 22, 0, Math.PI * 2);
    context.fill();

    // Crisp contrast ring
    context.beginPath();
    context.arc(0, 0, 12.5, 0, Math.PI * 2);
    context.fillStyle = "rgba(11, 16, 27, 0.78)";
    context.fill();
    context.lineWidth = 2;
    context.strokeStyle = "#38BDF8";
    context.stroke();

    if (hasHeading) {
      context.rotate(angleRad);
      // Directional golden pointer arrow
      context.beginPath();
      context.moveTo(0, -13);
      context.lineTo(8.5, 9);
      context.lineTo(0, 4.5);
      context.lineTo(-8.5, 9);
      context.closePath();
      context.fillStyle = "#F5C451";
      context.fill();
      context.lineWidth = 2;
      context.strokeStyle = "#0B101B";
      context.stroke();
      context.beginPath();
      context.arc(0, 0, 2.4, 0, Math.PI * 2);
      context.fillStyle = "#FFFFFF";
      context.fill();
    } else {
      context.beginPath();
      context.arc(0, 0, 6.5, 0, Math.PI * 2);
      context.fillStyle = "#F5C451";
      context.fill();
      context.lineWidth = 2;
      context.strokeStyle = "#FFFFFF";
      context.stroke();
    }
    context.restore();

    // Compact "我" pill when zoomed out so user can locate themselves instantly
    if (camera.zoom < 2.2) {
      context.save();
      context.font = "bold 10px sans-serif";
      const label = "当前位置";
      const tw = context.measureText(label).width;
      const bx = client.x - tw / 2 - 5;
      const by = client.y + 15;
      context.fillStyle = "rgba(11, 16, 27, 0.9)";
      context.beginPath();
      context.roundRect(bx, by, tw + 10, 15, 4);
      context.fill();
      context.strokeStyle = "#F5C451";
      context.lineWidth = 1;
      context.stroke();
      context.fillStyle = "#FEF08A";
      context.textAlign = "center";
      context.textBaseline = "middle";
      context.fillText(label, client.x, by + 8);
      context.restore();
    }
  }
}
