import { useEffect } from "react";
import { convertFileSrc, invoke } from "@tauri-apps/api/core";
import { create } from "zustand";
import { isTauriRuntime } from "@/services/nativeBridge";
import type { HomesteadData } from "@/data/homesteadKibos";
import type { MountsData } from "@/data/mounts";
import type { KiboCatalogFile } from "@/types/kibo";

export type WikiScope = "character" | "equipment" | "kibo" | "mount" | "map";
type WikiModule = "hero" | "soulessence" | "equipment" | "pet";

export interface WikiEntry {
  id: string;
  name: string;
  category: string;
  subtitle: string;
  url: string;
  image?: string;
  facets: Record<string, string[]>;
  equipmentDungeons?: string[];
  guide?: {
    skills: string[];
    fixedPet?: string;
    team: string[];
    souls: string[];
    gear: Array<{ name: string; items: Array<{ slot: string; name: string }> }>;
  };
}

export interface WikiData {
  character?: { updatedAt?: string; sections: Partial<Record<WikiModule, WikiEntry[]>> };
  equipment?: { updatedAt?: string; sections: Partial<Record<WikiModule, WikiEntry[]>> };
  kibo?: { updatedAt?: string; sections: Partial<Record<WikiModule, WikiEntry[]>> };
  mount?: { updatedAt?: string; sections: Partial<Record<WikiModule, WikiEntry[]>> };
  map?: { updatedAt?: string; teleportCount?: number; maps?: Array<{ id: string; region: string; name: string; sourcePackageVersion?: string }> };
  kiboCatalog?: KiboCatalogFile;
  homestead?: HomesteadData;
  mounts?: MountsData;
}

export interface RefreshResult {
  entries: number;
  homesteadEntries?: number;
  mountEntries?: number;
  teleportEntries?: number;
  images: number;
  fallbackImages: number;
  missingImages: number;
  warnings: string[];
}

const useWikiStore = create<{
  data: WikiData;
  refreshing: WikiScope | "all" | null;
  progressText: string;
}>(() => ({
  data: {},
  refreshing: null,
  progressText: "",
}));

let loadPromise: Promise<void> | undefined;

export function hydrateWikiData(): Promise<void> {
  if (!isTauriRuntime()) return Promise.resolve();
  loadPromise ??= invoke<WikiData>("get_wiki_data")
    .then((data) => useWikiStore.setState({ data }))
    .catch((err) => {
      loadPromise = undefined;
      throw err;
    });
  return loadPromise;
}

export function useWikiData(): WikiData {
  const data = useWikiStore((state) => state.data);
  useEffect(() => {
    void hydrateWikiData().catch(() => {});
  }, []);
  return data;
}

export function useWikiRefreshScope(): WikiScope | "all" | null {
  return useWikiStore((state) => state.refreshing);
}

export function useWikiRefreshProgress(): string {
  return useWikiStore((state) => state.progressText);
}

export function getCachedOnlineHomestead(): HomesteadData | null {
  const h = useWikiStore.getState().data.homestead;
  return h && Array.isArray(h.kibos) && h.kibos.length > 0 ? h : null;
}

export function getCachedOnlineMounts(): MountsData | null {
  const m = useWikiStore.getState().data.mounts;
  return m && Array.isArray(m.mounts) && m.mounts.length > 0 ? m : null;
}

function notifyGameDataListeners() {
  if (typeof window !== "undefined") {
    window.dispatchEvent(new CustomEvent("aptools-wiki-data-updated"));
  }
}

export async function refreshWikiData(scope: WikiScope): Promise<RefreshResult> {
  if (!isTauriRuntime()) throw new Error("请在 APtools 桌面端更新资料");
  if (useWikiStore.getState().refreshing !== null) throw new Error("资料更新正在进行");
  const labelMap: Record<WikiScope, string> = {
    character: "角色图鉴与攻略",
    equipment: "装备图鉴",
    kibo: "奇波图鉴、家园与坐骑数据",
    mount: "坐骑速度与技能数据",
    map: "地图底图清单与传送点",
  };
  useWikiStore.setState({ refreshing: scope, progressText: `正在更新${labelMap[scope]}…` });
  try {
    await hydrateWikiData().catch(() => {});
    const result = await invoke<RefreshResult>("refresh_wiki_data", { scope });
    const data = await invoke<WikiData>("get_wiki_data");
    useWikiStore.setState({ data });
    notifyGameDataListeners();
    return result;
  } finally {
    useWikiStore.setState({ refreshing: null, progressText: "" });
  }
}

/** One-click full update across Character + Equipment + Kibo (Catalog/Photos/Capture/Homestead/Mounts). */
export async function refreshAllWikiData(): Promise<RefreshResult> {
  if (!isTauriRuntime()) throw new Error("请在 APtools 桌面端更新资料");
  if (useWikiStore.getState().refreshing !== null) throw new Error("资料更新正在进行");
  const steps: Array<{ scope: WikiScope; label: string }> = [
    { scope: "character", label: "角色与灵子图鉴 (1/4)" },
    { scope: "equipment", label: "装备图鉴 (2/4)" },
    { scope: "kibo", label: "奇波图鉴、家园与坐骑 (3/4)" },
    { scope: "map", label: "地图底图与传送点 (4/4)" },
  ];
  const merged: RefreshResult = {
    entries: 0,
    homesteadEntries: 0,
    mountEntries: 0,
    images: 0,
    fallbackImages: 0,
    missingImages: 0,
    warnings: [],
  };
  useWikiStore.setState({ refreshing: "all", progressText: "准备同步星原档案室全套数据…" });
  try {
    await hydrateWikiData().catch(() => {});
    for (const step of steps) {
      useWikiStore.setState({ progressText: `正在同步${step.label}…` });
      try {
        const res = await invoke<RefreshResult>("refresh_wiki_data", { scope: step.scope });
        merged.entries += res.entries ?? 0;
        merged.homesteadEntries = Math.max(merged.homesteadEntries ?? 0, res.homesteadEntries ?? 0);
        merged.mountEntries = Math.max(merged.mountEntries ?? 0, res.mountEntries ?? 0);
        merged.images += res.images ?? 0;
        merged.fallbackImages += res.fallbackImages ?? 0;
        merged.missingImages += res.missingImages ?? 0;
        if (res.warnings?.length) merged.warnings.push(...res.warnings);
      } catch (err) {
        merged.warnings.push(`${step.label}失败：${String(err)}`);
      }
    }
    const data = await invoke<WikiData>("get_wiki_data");
    useWikiStore.setState({ data });
    notifyGameDataListeners();
    if (merged.entries === 0 && merged.warnings.length > 0) {
      throw new Error(merged.warnings.join("；"));
    }
    return merged;
  } finally {
    useWikiStore.setState({ refreshing: null, progressText: "" });
  }
}

export async function loadKiboCatalog(): Promise<KiboCatalogFile> {
  await hydrateWikiData().catch(() => {});
  const online = useWikiStore.getState().data.kiboCatalog;
  if (online?.items.length) return online;
  const response = await fetch("/kibo-assets/kibo-catalog.json");
  if (!response.ok) throw new Error("图鉴读取失败（HTTP " + response.status + "）");
  return response.json() as Promise<KiboCatalogFile>;
}

export function wikiImageUrl(filename?: string): string | undefined {
  if (!filename || !/^[a-f0-9]{64}\.(?:png|jpg|webp)$/.test(filename) || !isTauriRuntime()) return undefined;
  return convertFileSrc(filename, "wiki-image");
}

export function wikiAvatarUrl(
  data: WikiData,
  module: "hero" | "soulessence",
  id: string | number,
  name?: string,
): string | undefined {
  const rows = data.character?.sections[module] ?? [];
  const target =
    rows.find((row) => row.id === String(id) && row.image)
    ?? rows.find((row) => row.name === name?.trim() && row.image);
  return wikiImageUrl(target?.image);
}
