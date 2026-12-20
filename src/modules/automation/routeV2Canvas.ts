import type { AutomationRoute, RouteWaypoint } from "@/types/automation";
import { CANVAS_SIZE } from "./routeEditorMath";
import { routeSegments } from "./routeV2Codec";
import type { TeleportBeaconOption } from "./teleportCatalog";

const SEGMENT_COLORS = ["#ffd166", "#5ad1ff", "#ff8f6b", "#8be28b", "#c59bff", "#ffe28a", "#6be3c8", "#ff9bd2", "#9bb8ff", "#ffc27a"];

export interface RoutePreviewOptions {
  selectedPoint?: number;
  dragIndex?: number;
  selectedSegment?: number;
  liveTrail?: RouteWaypoint[];
  beacons?: TeleportBeaconOption[];
}

function toCanvas(point: RouteWaypoint, size: number): { x: number; y: number } {
  return { x: (point.x / CANVAS_SIZE) * size, y: (point.y / CANVAS_SIZE) * size };
}

function strokePolyline(context: CanvasRenderingContext2D, points: RouteWaypoint[], size: number, loop: boolean): void {
  if (points.length === 0) return;
  context.beginPath();
  points.forEach((point, index) => {
    const client = toCanvas(point, size);
    if (index === 0) context.moveTo(client.x, client.y);
    else context.lineTo(client.x, client.y);
  });
  if (loop && points.length > 1) {
    const first = toCanvas(points[0], size);
    const last = toCanvas(points[points.length - 1], size);
    context.moveTo(last.x, last.y);
    context.lineTo(first.x, first.y);
  }
  context.stroke();
}

export function drawRoutePreview(
  context: CanvasRenderingContext2D,
  size: number,
  image: HTMLImageElement | null,
  route: AutomationRoute | null,
  options: RoutePreviewOptions = {},
): void {
  const { selectedPoint = -1, dragIndex = -1, selectedSegment = -1, liveTrail = [], beacons = [] } = options;
  context.clearRect(0, 0, size, size);
  if (image) {
    context.drawImage(image, 0, 0, size, size);
    context.fillStyle = "rgba(0,0,0,0.18)";
    context.fillRect(0, 0, size, size);
  } else {
    context.fillStyle = "#1c2a33";
    context.fillRect(0, 0, size, size);
    context.strokeStyle = "rgba(255,255,255,0.12)";
    context.lineWidth = 1;
    for (let i = 0; i <= 8; i += 1) {
      const at = (i / 8) * size;
      context.beginPath();
      context.moveTo(at, 0);
      context.lineTo(at, size);
      context.stroke();
      context.beginPath();
      context.moveTo(0, at);
      context.lineTo(size, at);
      context.stroke();
    }
  }
  if (beacons.length > 0) {
    beacons.forEach((beacon) => {
      const client = toCanvas({ x: beacon.x, y: beacon.y }, size);
      const isSelected = Boolean(route && route.startTeleportId === beacon.id);
      context.save();
      context.beginPath();
      context.arc(client.x, client.y, isSelected ? 10 : 8, 0, Math.PI * 2);
      context.fillStyle = isSelected ? "#0ea5e9" : "rgba(15, 23, 42, 0.82)";
      context.fill();
      context.lineWidth = isSelected ? 2 : 1.4;
      context.strokeStyle = isSelected ? "#fde047" : "#38bdf8";
      context.stroke();
      context.fillStyle = "#ffffff";
      context.font = isSelected ? "bold 10px sans-serif" : "600 9px sans-serif";
      context.textAlign = "center";
      context.textBaseline = "middle";
      context.fillText(String(beacon.number), client.x, client.y + 0.5);
      context.restore();
    });
  }
  if (!route) return;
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
        strokePolyline(context, segment.waypoints, size, false);
      }
      context.strokeStyle = color;
      context.lineWidth = selected ? 4 : 2.5;
      strokePolyline(context, segment.waypoints, size, Boolean(route.loop && position === segments.length - 1));
      context.restore();
      segment.waypoints.forEach((point, index) => {
        const client = toCanvas(point, size);
        const isStart = position === 0 && index === 0;
        const isEnd = position === segments.length - 1 && index === segment.waypoints.length - 1;
        context.beginPath();
        context.arc(client.x, client.y, isStart || isEnd ? 5.5 : selected ? 3.8 : 2.6, 0, Math.PI * 2);
        context.fillStyle = isStart ? "#22c55e" : isEnd ? "#ef4444" : color;
        context.fill();
        if (isStart || isEnd) {
          context.strokeStyle = "#ffffff";
          context.lineWidth = 1.5;
          context.stroke();
        }
        if (selected && (index === 0 || index === segment.waypoints.length - 1)) {
          context.fillStyle = "#ffffff";
          context.font = "bold 10px sans-serif";
          context.textAlign = "center";
          context.textBaseline = "middle";
          context.fillText(String(segment.index + 1), client.x, client.y - 10);
        }
      });
    });
  } else {
    const points = route.waypoints;
    if (points.length > 1) {
      context.strokeStyle = "#ffd166";
      context.lineWidth = 3;
      strokePolyline(context, points, size, Boolean(route.loop));
    }
    points.forEach((point, index) => {
      const client = toCanvas(point, size);
      const active = index === selectedPoint || index === dragIndex;
      context.beginPath();
      context.arc(client.x, client.y, active ? 9 : 6.5, 0, Math.PI * 2);
      context.fillStyle = active ? "#ff615c" : "#ffffff";
      context.fill();
      context.lineWidth = 2;
      context.strokeStyle = "#1a1a1a";
      context.stroke();
      context.fillStyle = "#1a1a1a";
      context.font = "bold 10px sans-serif";
      context.textAlign = "center";
      context.textBaseline = "middle";
      context.fillText(String(index + 1), client.x, client.y + 0.5);
    });
  }
  if (liveTrail.length > 0) {
    context.strokeStyle = "#4ef2ff";
    context.lineWidth = 3;
    context.setLineDash([7, 5]);
    strokePolyline(context, liveTrail, size, false);
    context.setLineDash([]);
    const last = liveTrail[liveTrail.length - 1];
    const client = toCanvas(last, size);
    context.beginPath();
    context.arc(client.x, client.y, 5, 0, Math.PI * 2);
    context.fillStyle = "#4ef2ff";
    context.fill();
    context.strokeStyle = "#ffffff";
    context.lineWidth = 1.5;
    context.stroke();
  }
}
