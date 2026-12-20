import type { RouteLine } from "@/types/map";

interface SegmentState {
  routeId: string | null;
  waypointIndex: number;
  lastX?: number;
  lastY?: number;
}

// Match the nearest leg on entry or teleport. Keep the current leg at crossings.
export function efficiencyTarget(routes: RouteLine[], x: number, y: number, state: SegmentState, scale: number) {
  const moved = Math.hypot(x - (state.lastX ?? x), y - (state.lastY ?? y)) * scale;
  state.lastX = x;
  state.lastY = y;
  let route = routes.find(r => r.id === state.routeId);
  let index = state.waypointIndex;
  const distance = ([u, v]: [number, number]) => Math.hypot(x - u, y - v);
  const atStart = routes.find(r => distance(r.points[0]) * scale <= 12);
  if (atStart && (route !== atStart || moved > 50)) {
    route = atStart;
    index = 1;
  } else if (!route || moved > 50) {
    let best = Infinity;
    for (const candidate of routes) {
      for (let i = 1; i < candidate.points.length; i++) {
        const [ax, ay] = candidate.points[i - 1];
        const dx = candidate.points[i][0] - ax;
        const dy = candidate.points[i][1] - ay;
        const t = Math.max(0, Math.min(1, ((x-ax)*dx + (y-ay)*dy) / (dx*dx + dy*dy || 1)));
        const dist = Math.hypot(x-ax-t*dx, y-ay-t*dy);
        if (dist < best) {
          best = dist;
          route = candidate;
          index = i === 1 && t === 0 ? 0 : i;
        }
      }
    }
  }
  if (!route) return null;
  const points = route.points;
  while (index < points.length - 1 && distance(points[index]) * scale <= 10) index++;
  state.routeId = route.id;
  state.waypointIndex = index;
  return { route, index, total: points.length, x: points[index][0], y: points[index][1], distWorld: distance(points[index]) };
}
