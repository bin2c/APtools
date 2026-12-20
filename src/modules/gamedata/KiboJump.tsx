import { useEffect, useMemo, useState } from "react";
import { BookOpen, MapPin } from "lucide-react";
import { useAppStore } from "@/stores/useAppStore";
import type { KiboCatalogItem } from "@/types/kibo";
import { loadKiboCatalog, useWikiData } from "@/services/wikiData";

let bundledCatalog: Promise<KiboCatalogItem[]> | undefined;

function loadCatalogOnce(): Promise<KiboCatalogItem[]> {
  bundledCatalog ??= loadKiboCatalog().then((catalog) => catalog.items).catch(() => []);
  return bundledCatalog;
}

/** 奇波图鉴（名称 → 条目），家园/坐骑板块用它在表里放「地图 / 图鉴」跳转 */
export function useKiboIndex(): Map<string, KiboCatalogItem> {
  const [items, setItems] = useState<KiboCatalogItem[]>([]);
  const online = useWikiData().kiboCatalog;
  useEffect(() => {
    let active = true;
    void loadCatalogOnce().then((list) => {
      if (active) setItems(list);
    });
    return () => {
      active = false;
    };
  }, []);
  return useMemo(() => new Map((online?.items ?? items).map((item) => [item.name, item])), [online, items]);
}

/**
 * 奇波跳转：能在地图找到点位的直接跳地图高亮，否则跳到图鉴并定位到这只奇波。
 */
export function KiboJumpButton({ name }: { name: string }) {
  const index = useKiboIndex();
  const focusKiboOnMap = useAppStore((s) => s.focusKiboOnMap);
  const focusKiboInCodex = useAppStore((s) => s.focusKiboInCodex);

  const entry = index.get(name);
  const hasSpawns = Boolean(entry && entry.spawns.length > 0);

  if (hasSpawns && entry) {
    return (
      <button
        type="button"
        onClick={(event) => {
          event.stopPropagation();
          focusKiboOnMap({
            kiboId: entry.id,
            name: entry.name,
            elements: entry.elements,
            primaryRegion: entry.regions[0],
            spawns: entry.spawns,
          });
        }}
        title={`在地图上看「${name}」的 ${entry.spawns.length} 个刷新点`}
        className="inline-flex items-center gap-0.5 h-5 px-1 rounded border border-[var(--accent)]/35 bg-[var(--bg-active)] text-[var(--accent)] text-[10.5px] font-medium cursor-pointer hover:brightness-95 shrink-0"
      >
        <MapPin size={10} />
        <span>{entry.spawnCount || entry.spawns.length}</span>
      </button>
    );
  }

  return (
    <button
      type="button"
      onClick={(event) => {
        event.stopPropagation();
        focusKiboInCodex({ id: entry?.id ?? "", name });
      }}
      title={`「${name}」没有大世界固定点位，跳到图鉴查看获取方式`}
      className="inline-flex items-center gap-0.5 h-5 px-1 rounded border border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[var(--text-secondary)] text-[10.5px] font-medium cursor-pointer hover:text-[var(--text-primary)] shrink-0"
    >
      <BookOpen size={10} />
      <span>图鉴</span>
    </button>
  );
}
