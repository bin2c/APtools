import type { StarMapMarker } from "@/types/app";

export function mapDiscoveries(
  markers: readonly Pick<StarMapMarker, "uid" | "region" | "gameDay" | "routeId" | "id" | "x" | "y">[],
  uid: string, day: string | null, dismissed: ReadonlySet<number>,
  picked: ReadonlySet<number>, caught: ReadonlySet<number>,
) {
  return markers
    .filter(m => m.uid === uid && (!day || m.gameDay === day)
      && !dismissed.has(m.id) && Number.isFinite(m.x) && Number.isFinite(m.y))
    .map(m => {
      const egg = m.routeId.startsWith("egg:");
      return { id: m.id, x: m.x, y: m.y, region: m.region, egg,
        slot: Number(/^egg:([2-9]):/.exec(m.routeId)?.[1] ?? 1),
        done: (egg ? picked : caught).has(m.id) };
    });
}
