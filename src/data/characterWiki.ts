/** 角色攻略数据（来源：promilia.wiki，经 tools/fetch_characters.py 抓取）。 */

export interface HeroSkill {
  title: string;
  body: string;
}

export interface HeroPetRef {
  id?: string | null;
  name: string;
  href?: string | null;
}

export interface HeroFormationSlot extends HeroPetRef {
  slot?: number;
  label?: string | null;
}

export interface HeroSoul {
  name: string;
  subtitle?: string | null;
}

export interface HeroGearItem {
  slot?: string | null;
  name: string;
}

export interface HeroGearCase {
  name: string;
  recommendedLevel?: number | null;
  items: HeroGearItem[];
}

export interface HeroRange {
  id?: string;
  minLevel: number;
  maxLevel: number;
  stars: number[];
}

export interface HeroGuide {
  id: string;
  name: string;
  subtitle?: string | null;
  summary?: string | null;
  tags: string[];
  rarity?: string | null;
  profession?: string | null;
  elementMain?: string | null;
  elementSub?: string | null;
  faction?: string | null;
  race?: string | null;
  attrs: Array<{ label: string; value: string }>;
  skills: HeroSkill[];
  fixedPet?: HeroPetRef | null;
  formation: HeroFormationSlot[];
  souls: { core: HeroSoul[]; alternatives: HeroSoul[] };
  gear: HeroGearCase[];
  rarityRanges: HeroRange[];
}

export interface CharacterGuidesFile {
  generatedAt: string;
  source: string;
  sourceUrl: string;
  note: string;
  heroes: HeroGuide[];
}

export const CHARACTER_GUIDES_URL = "/character-guides.json";

let cached: CharacterGuidesFile | null = null;

export async function loadCharacterGuides(): Promise<CharacterGuidesFile> {
  if (cached) return cached;
  const res = await fetch(CHARACTER_GUIDES_URL, { cache: "no-cache" });
  if (!res.ok) throw new Error(`读取角色攻略失败（HTTP ${res.status}）`);
  const data = (await res.json()) as CharacterGuidesFile;
  if (!Array.isArray(data.heroes) || data.heroes.length === 0) {
    throw new Error("角色攻略为空，请先运行 tools/fetch_characters.py");
  }
  cached = data;
  return data;
}

/** 星级数值：'5星' → 5 */
export function rarityValue(hero: HeroGuide): number {
  const match = /(\d)/.exec(hero.rarity ?? "");
  return match ? Number(match[1]) : 0;
}
