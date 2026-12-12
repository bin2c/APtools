import type { MapOverlayPayload } from "@/types/map";

export function sameNavigationRoute(
  previous: MapOverlayPayload | null,
  next: MapOverlayPayload,
  routeId: string | null,
): boolean {
  if (!previous || !routeId || previous.region !== next.region ||
      previous.sourceLabel !== next.sourceLabel) return false;
  const before = previous.routes.find(route => route.id === routeId)?.points;
  const after = next.routes.find(route => route.id === routeId)?.points;
  return !!before && !!after && before.length === after.length &&
    before.every(([x, y], i) => after[i][0] === x && after[i][1] === y);
}
