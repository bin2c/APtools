// Offline snapshot of https://promilia.wiki/content/v2/catalogs/equipment.json.gz
import snapshot from "./equipmentItems.json";
import { dungeonInfo, EQUIPMENT_ICON_BASE } from "./equipmentCodex";
import type { WikiEntry } from "../services/wikiData";

const bundledIds = new Set(snapshot.map(item => item.id));

export const slots = ["武器","上装","下装","耳环","戒指"];


export function equipmentIndex(online: WikiEntry[] = []) {
  const entries = new Map<string,WikiEntry>();
  for (const row of snapshot) entries.set(row.id, row as WikiEntry);
  for (const row of online) {
    if (!(row.facets["稀有度"]?.includes("5星") ?? row.subtitle.includes("5星"))) continue;
    const old = entries.get(row.id);
    entries.set(row.id, {...old,...row,facets:{...old?.facets,...row.facets},
      equipmentDungeons:row.equipmentDungeons ?? old?.equipmentDungeons});
  }
  return Array.from(entries.values()).map(item => {
    const dungeons = item.equipmentDungeons ?? [];
    const source = dungeons.join("、") || "出处待核实";
    const sets = item.facets["套装"] ?? [];
    const rarity = item.facets["稀有度"]?.[0] ?? "";
    const search = [item.name,item.category,item.subtitle,source,...Object.values(item.facets).flat(),
      ...dungeons.map(d=>dungeonInfo(d)?.alias),item.category==="耳环"?"耳饰":item.category==="上装"?"护甲":"",
      dungeons.includes("丘薮之陲")?"丘壑之睡":""].join(" ").toLowerCase();
    const localIcon = bundledIds.has(item.id) ? `${EQUIPMENT_ICON_BASE}/items/${item.id}.webp` : undefined;
    return {...item,localIcon,dungeons,source,sets,rarity,search};
  }).sort((a,b)=> b.rarity.localeCompare(a.rarity) || slots.indexOf(a.category)-slots.indexOf(b.category));
}
