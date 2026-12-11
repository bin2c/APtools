import type { KiboCatalogItem } from "@/types/kibo";
import type { GameEventItem } from "@/types/stamina";

export interface CardArtwork {
  src: string;
  accent: string;
  label?: string;
}

const CHARACTER_ARTWORKS: Array<{ keywords: string[]; src: string; accent: string; label: string }> = [
  { keywords: ["涂山小玉", "小玉", "桃笺为契"], src: "/gacha-assets/avatars/101010.png", accent: "#F472B6", label: "涂山小玉" },
  { keywords: ["花之舞", "绯影入怀"], src: "/gacha-assets/avatars/10122.png", accent: "#FB7185", label: "花之舞" },
  { keywords: ["兰香子"], src: "/gacha-assets/avatars/101014.png", accent: "#34D399", label: "兰香子" },
  { keywords: ["佩佩"], src: "/gacha-assets/avatars/101008.png", accent: "#F59E0B", label: "佩佩" },
  { keywords: ["夏儿"], src: "/gacha-assets/avatars/109002.png", accent: "#38BDF8", label: "夏儿" },
  { keywords: ["末音"], src: "/gacha-assets/avatars/109001.png", accent: "#818CF8", label: "末音" },
  { keywords: ["璐璐卡"], src: "/gacha-assets/avatars/108002.png", accent: "#F472B6", label: "璐璐卡" },
  { keywords: ["法兰塔"], src: "/gacha-assets/avatars/111001.png", accent: "#60A5FA", label: "法兰塔" },
  { keywords: ["姬瑟贝露"], src: "/gacha-assets/avatars/112001.png", accent: "#C084FC", label: "姬瑟贝露" },
  { keywords: ["红宝石"], src: "/gacha-assets/avatars/103002.png", accent: "#EF4444", label: "红宝石" },
  { keywords: ["米砂"], src: "/gacha-assets/avatars/107002.png", accent: "#FBBF24", label: "米砂" },
  { keywords: ["阿比"], src: "/gacha-assets/avatars/107003.png", accent: "#FB923C", label: "阿比" },
  { keywords: ["寒悠悠"], src: "/gacha-assets/avatars/101003.png", accent: "#67E8F9", label: "寒悠悠" },
  { keywords: ["芃芃"], src: "/gacha-assets/avatars/101007.png", accent: "#4ADE80", label: "芃芃" },
  { keywords: ["星临者"], src: "/gacha-assets/avatars/199001.png", accent: "#60A5FA", label: "星临者" },
];

const EVENT_ARTWORK_BY_ID: Record<string, CardArtwork> = {
  "ev-kibo-recon": { src: "/kibo-assets/icons/500258.png", accent: "#F59E0B", label: "奇波侦察队" },
  "ev-banner-xiaoyu": { src: "/gacha-assets/avatars/101010.png", accent: "#F472B6", label: "涂山小玉" },
  "ev-sigil-feiying": { src: "/gacha-assets/avatars/10122.png", accent: "#FB7185", label: "花之舞" },
  "ev-yuanjie": { src: "/gacha-assets/avatars/10240.png", accent: "#34D399", label: "花会缘结" },
  "ev-battlepass": { src: "/gacha-assets/avatars/199001.png", accent: "#60A5FA", label: "星之旅录" },
  "ev-web-kibo": { src: "/kibo-assets/icons/500246.png", accent: "#FB923C", label: "奇波巢穴" },
  "ev-web-coconut": { src: "/kibo-assets/icons/500024.png", accent: "#38BDF8", label: "菜鸡" },
  "ev-xinglin-signin": { src: "/gacha-assets/avatars/10076.png", accent: "#38BDF8", label: "星临旅记" },
};

const KIBO_ELEMENT_ACCENT: Record<string, string> = {
  木: "#22C55E",
  火: "#F97316",
  水: "#0EA5E9",
  冰: "#38BDF8",
  雷: "#A855F7",
  风: "#14B8A6",
  地: "#D97706",
  光: "#EAB308",
  暗: "#8B5CF6",
};

export function resolveEventArtwork(ev: Pick<GameEventItem, "id" | "name" | "tag">): CardArtwork {
  if (EVENT_ARTWORK_BY_ID[ev.id]) {
    return EVENT_ARTWORK_BY_ID[ev.id];
  }
  const haystack = `${ev.name} ${ev.tag}`;
  for (const item of CHARACTER_ARTWORKS) {
    if (item.keywords.some((kw) => haystack.includes(kw))) {
      return { src: item.src, accent: item.accent, label: item.label };
    }
  }
  if (haystack.includes("奇波") || haystack.includes("星彩")) {
    return { src: "/gacha-assets/avatars/10220.png", accent: "#F59E0B" };
  }
  if (haystack.includes("签到") || haystack.includes("旅记")) {
    return { src: "/gacha-assets/avatars/10076.png", accent: "#38BDF8" };
  }
  if (haystack.includes("卡池") || haystack.includes("观测")) {
    return { src: "/gacha-assets/avatars/10083.png", accent: "#818CF8" };
  }
  return { src: "/gacha-assets/avatars/10146.png", accent: "#60A5FA" };
}

export function resolveVersionArtwork(
  versionName: string,
  events: GameEventItem[],
): CardArtwork {
  // Check explicit character in version name first
  for (const item of CHARACTER_ARTWORKS) {
    if (item.keywords.some((kw) => versionName.includes(kw))) {
      return { src: item.src, accent: item.accent, label: item.label };
    }
  }
  // Fall back to the active UP character banner in this version
  const upBanner = events.find((e) => e.tag === "卡池" && (e.name.includes("弦定") || e.name.includes("UP")));
  if (upBanner) {
    return resolveEventArtwork(upBanner);
  }
  // 1.0 launch version featured character: 涂山小玉
  return { src: "/gacha-assets/avatars/101010.png", accent: "#F472B6", label: "涂山小玉" };
}

export function resolveKiboArtwork(item: Pick<KiboCatalogItem, "id" | "name" | "elements">): CardArtwork {
  const elem = item.elements?.[0] ?? "";
  const accent = (elem && KIBO_ELEMENT_ACCENT[elem]) || "#38BDF8";
  const cleanId = String(item.id || "").trim();
  if (/^\d+$/.test(cleanId)) {
    return {
      src: `/kibo-assets/icons/${cleanId}.png`,
      accent,
      label: elem || "奇波",
    };
  }
  return {
    src: "/icons/starcolor-bright.png",
    accent,
    label: elem || "奇波",
  };
}

export function resolveCharacterArtworkByName(name: string): CardArtwork | null {
  for (const item of CHARACTER_ARTWORKS) {
    if (item.keywords.some((kw) => name.includes(kw))) {
      return { src: item.src, accent: item.accent, label: item.label };
    }
  }
  return null;
}
