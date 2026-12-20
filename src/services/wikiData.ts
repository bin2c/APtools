import { useEffect } from "react";
import { convertFileSrc, invoke } from "@tauri-apps/api/core";
import { create } from "zustand";
import { isTauriRuntime } from "@/services/nativeBridge";
import type { KiboCatalogFile } from "@/types/kibo";

export type WikiScope = "character" | "equipment" | "kibo";
type WikiModule = "hero" | "soulessence" | "equipment" | "pet";

export interface WikiEntry {
  id: string;
  name: string;
  category: string;
  subtitle: string;
  url: string;
  image?: string;
  facets: Record<string, string[]>;
  guide?: {
    skills: string[];
    fixedPet?: string;
    team: string[];
    souls: string[];
    gear: Array<{ name: string; items: Array<{ slot: string; name: string }> }>;
  };
}

interface WikiData {
  character?: { sections: Partial<Record<WikiModule, WikiEntry[]>> };
  equipment?: { sections: Partial<Record<WikiModule, WikiEntry[]>> };
  kiboCatalog?: KiboCatalogFile;
}

interface RefreshResult {
  entries: number;
  images: number;
  fallbackImages: number;
  missingImages: number;
  warnings: string[];
}

const useWikiStore = create<{ data: WikiData; refreshing: WikiScope | null }>(() => ({
  data: {},
  refreshing: null,
}));

let loadPromise: Promise<void> | undefined;

function hydrateWikiData(): Promise<void> {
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
  useEffect(() => { void hydrateWikiData().catch(() => {}); }, []);
  return data;
}

export function useWikiRefreshScope(): WikiScope | null {
  return useWikiStore((state) => state.refreshing);
}

export async function refreshWikiData(scope: WikiScope): Promise<RefreshResult> {
  if (!isTauriRuntime()) throw new Error("请在 APtools 桌面端更新资料");
  if (useWikiStore.getState().refreshing !== null) throw new Error("资料更新正在进行");
  useWikiStore.setState({ refreshing: scope });
  try {
    await hydrateWikiData().catch(() => {});
    const result = await invoke<RefreshResult>("refresh_wiki_data", { scope });
    const data = await invoke<WikiData>("get_wiki_data");
    useWikiStore.setState({ data });
    return result;
  } finally {
    useWikiStore.setState({ refreshing: null });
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
  data: WikiData, module: "hero" | "soulessence", id: string | number, name?: string,
): string | undefined {
  const rows = data.character?.sections[module] ?? [];
  const target = rows.find((row) => row.id === String(id) && row.image)
    ?? rows.find((row) => row.name === name?.trim() && row.image);
  return wikiImageUrl(target?.image);
}
