/**
 * 蓝色星原装备图鉴数据。
 *
 * 武器池、套装效果与上/下装副本来自作者提供的两张表；
 * 双副本组合（一次刷两套）与游戏内委托名（如“外围清扫”）来自作者补充资料。
 *
 * 副本正式名以表内为准：苍雷之卫 / 烈炎之佑 / 丘壑之睡（不是“苍雷之位 / 烈焰之佑 / 丘薮之陲”）。
 */

export type EquipmentElement =
  | "地"
  | "水"
  | "火"
  | "风"
  | "冰"
  | "雷"
  | "木"
  | "光"
  | "暗"
  | "无";

export interface EquipmentWeapon {
  name: string;
  dungeon: string;
  element: EquipmentElement;
  /** 副词条 */
  subStat: string;
  /** 技能 1–5，按表内顺序，未列出则留空 */
  skills: string[];
}

export interface EquipmentSet {
  name: string;
  twoPiece: string;
  fourPiece: string;
  /** 适配属性（表内打勾的元素） */
  elements: EquipmentElement[];
  /** 上装掉落副本 */
  topDungeon: string;
  /** 下装掉落副本 */
  bottomDungeon: string;
}

export interface EquipmentDungeon {
  name: string;
  /** 游戏内委托名 / 俗称 */
  alias: string;
  pairId: string;
}

export interface EquipmentDungeonPair {
  id: string;
  dungeons: [string, string];
  /** 该组合可毕业的两套套装 */
  setNames: [string, string];
}

export const EQUIPMENT_DUNGEONS: EquipmentDungeon[] = [
  { name: "苍雷之卫", alias: "外围清扫", pairId: "pair-1" },
  { name: "烈炎之佑", alias: "别怪我没拦着", pairId: "pair-2" },
  { name: "常青之庇", alias: "顺便采点草", pairId: "pair-1" },
  { name: "湍流之守", alias: "暗焰兽太坏了", pairId: "pair-4" },
  { name: "丘壑之睡", alias: "别惊扰太多", pairId: "pair-5" },
  { name: "长风之护", alias: "拿蝶练手", pairId: "pair-3" },
  { name: "厚岩之盾", alias: "本来想捡海草", pairId: "pair-2" },
  { name: "严寒之屏", alias: "白费了阳光", pairId: "pair-4" },
  { name: "日月之捍", alias: "太烫了，但我想吃", pairId: "pair-3" },
  { name: "急炽之御", alias: "卷土重来", pairId: "pair-5" },
];

export const EQUIPMENT_PAIRS: EquipmentDungeonPair[] = [
  { id: "pair-1", dungeons: ["苍雷之卫", "常青之庇"], setNames: ["摧锋", "藏锋破势"] },
  { id: "pair-2", dungeons: ["烈炎之佑", "厚岩之盾"], setNames: ["长空协奏", "愈伤的慈悲"] },
  { id: "pair-3", dungeons: ["长风之护", "日月之捍"], setNames: ["昂扬巡礼", "隙间锐影"] },
  { id: "pair-4", dungeons: ["湍流之守", "严寒之屏"], setNames: ["星月齐音", "复奏之章"] },
  { id: "pair-5", dungeons: ["急炽之御", "丘壑之睡"], setNames: ["陷阵勇志", "行旅磨锋"] },
];

export const EQUIPMENT_WEAPONS: EquipmentWeapon[] = [
  // 苍雷之卫
  { name: "雷殛", dungeon: "苍雷之卫", element: "雷", subStat: "超限强度", skills: ["超限强度", "累势", "强袭·增伤"] },
  { name: "旷野烈阳", dungeon: "苍雷之卫", element: "火", subStat: "攻击", skills: ["猛击", "贯击·增伤", "劲贯"] },
  // 烈炎之佑
  { name: "潮汐圣典", dungeon: "烈炎之佑", element: "水", subStat: "能量回复增幅", skills: ["丰体", "累势", "坚守", "雄发"] },
  { name: "辉光裂痕", dungeon: "烈炎之佑", element: "光", subStat: "能量回复增幅", skills: ["累势", "猛击", "聚能", "超限会心率"] },
  // 常青之庇
  { name: "古木之谕", dungeon: "常青之庇", element: "木", subStat: "能量回复增幅", skills: ["丰体", "生息", "疾转"] },
  { name: "凌空", dungeon: "常青之庇", element: "冰", subStat: "攻击", skills: ["劲贯", "星移·劲贯", "锐守"] },
  // 湍流之守
  { name: "旷野烈阳", dungeon: "湍流之守", element: "火", subStat: "攻击", skills: ["猛击", "贯击·增伤", "劲贯"] },
  { name: "峰折川断", dungeon: "湍流之守", element: "地", subStat: "攻击", skills: ["猛击", "殊死", "绝地"] },
  // 丘壑之睡
  { name: "古木之谕", dungeon: "丘壑之睡", element: "木", subStat: "能量回复增幅", skills: ["丰体", "生息", "疾转"] },
  { name: "潮鸣之声", dungeon: "丘壑之睡", element: "水", subStat: "攻击", skills: ["生息", "殊死", "绝地"] },
  // 长风之护
  { name: "云啸风吟", dungeon: "长风之护", element: "风", subStat: "攻击", skills: ["超限强度", "累势", "强袭·增伤", "贯击·增伤"] },
  { name: "辉光裂痕", dungeon: "长风之护", element: "光", subStat: "能量回复增幅", skills: ["累势", "猛击", "聚能", "超限会心率"] },
  // 厚岩之盾
  { name: "无瑕重刃", dungeon: "厚岩之盾", element: "无", subStat: "能量回复增幅", skills: ["猛击", "疾转", "坚守", "超限强度", "强袭·增伤"] },
  { name: "迅霆断岳", dungeon: "厚岩之盾", element: "雷", subStat: "能量回复增幅", skills: ["猛击", "累势", "劲贯"] },
  // 严寒之屏
  { name: "霜雪万年", dungeon: "严寒之屏", element: "冰", subStat: "超限强度", skills: ["超限强度", "超限会心率", "绝地"] },
  { name: "不熄的炎光", dungeon: "严寒之屏", element: "火", subStat: "能量回复增幅", skills: ["猛击", "疾转", "坚守", "超限强度", "强袭·增伤"] },
  // 日月之捍
  { name: "潮汐圣典", dungeon: "日月之捍", element: "水", subStat: "能量回复增幅", skills: ["丰体", "累势", "坚守", "雄发"] },
  { name: "无光低语", dungeon: "日月之捍", element: "暗", subStat: "超限强度", skills: ["超限强度", "超限会心率", "累势"] },
  // 急炽之御
  { name: "暗华缭乱", dungeon: "急炽之御", element: "暗", subStat: "攻击", skills: ["猛击", "锐守", "劲贯", "劲贯·累势"] },
  { name: "破晓之光", dungeon: "急炽之御", element: "光", subStat: "攻击", skills: ["劲贯", "星移·劲贯", "锐守"] },
];

export const EQUIPMENT_SETS: EquipmentSet[] = [
  {
    name: "复奏之章",
    twoPiece: "能量回复增幅提高 10%",
    fourPiece: "携带者施放星鸣技后，全队星决蓄能恢复速度提高 20%，持续 30 秒。",
    elements: ["木", "光"],
    topDungeon: "严寒之屏",
    bottomDungeon: "湍流之守",
  },
  {
    name: "愈伤的慈悲",
    twoPiece: "治疗加成提高 20%",
    fourPiece: "携带者进行治疗时，受治疗角色攻击力提高 15%，持续 30 秒。",
    elements: ["水", "木", "光"],
    topDungeon: "烈炎之佑",
    bottomDungeon: "厚岩之盾",
  },
  {
    name: "隙间锐影",
    twoPiece: "架势破坏效率提高 15%",
    fourPiece: "携带者星鸣技和重击命中时，使敌方架势被破坏效率提高 35%，持续 30 秒。",
    elements: ["地", "水", "火"],
    topDungeon: "日月之捍",
    bottomDungeon: "长风之护",
  },
  {
    name: "摧锋",
    twoPiece: "架势破坏效率提高 15%",
    fourPiece: "携带者每次进行普攻或重击时，全队造成的伤害提高 2.5%，持续 30 秒，可叠加 6 层。",
    elements: ["风", "雷", "无"],
    topDungeon: "常青之庇",
    bottomDungeon: "苍雷之卫",
  },
  {
    name: "陷阵勇志",
    twoPiece: "超限强度提高 120 点",
    fourPiece: "携带者施放星决技后，全队超限伤害提高 20%，持续 30 秒。",
    elements: ["火", "风", "冰", "雷", "光", "无"],
    topDungeon: "急炽之御",
    bottomDungeon: "丘壑之睡",
  },
  {
    name: "行旅磨锋",
    twoPiece: "攻击力提高 10%",
    fourPiece: "携带者施放星鸣技后，全队全属性伤害提高 25%，持续 30 秒。",
    elements: ["地", "水"],
    topDungeon: "丘壑之睡",
    bottomDungeon: "急炽之御",
  },
  {
    name: "昂扬巡礼",
    twoPiece: "攻击力提高 10%",
    fourPiece:
      "携带者入场时，自身攻击力提高 12%，持续 30 秒。携带者命中架势被破坏的敌方时，自身攻击力提高 8%，持续 15 秒。",
    elements: ["地", "雷", "暗"],
    topDungeon: "长风之护",
    bottomDungeon: "日月之捍",
  },
  {
    name: "藏锋破势",
    twoPiece: "暴击率提高 8%",
    fourPiece: "携带者造成暴击伤害时，自身暴击伤害提高 3.5%，持续 15 秒，可叠加 10 层。",
    elements: ["火", "暗", "无"],
    topDungeon: "苍雷之卫",
    bottomDungeon: "常青之庇",
  },
  {
    name: "星月齐音",
    twoPiece: "超限会心率提高 8%",
    fourPiece:
      "携带者入场时，自身超限强度提高 16%，持续 30 秒。携带者造成超限伤害时，自身防御穿透提高 8%，持续 15 秒。",
    elements: ["风", "冰", "雷"],
    topDungeon: "湍流之守",
    bottomDungeon: "严寒之屏",
  },
  {
    name: "长空协奏",
    twoPiece: "超限强度提高 120 点",
    fourPiece: "携带者消耗印记时，自身超限伤害提高 8%，持续 15 秒，可叠加 3 层。",
    elements: ["火", "木"],
    topDungeon: "厚岩之盾",
    bottomDungeon: "烈炎之佑",
  },
];

export const EQUIPMENT_ELEMENT_ORDER: EquipmentElement[] = [
  "地",
  "水",
  "火",
  "风",
  "冰",
  "雷",
  "木",
  "光",
  "暗",
  "无",
];

/**
 * 图标来自 BWIKI《蓝色星原：旅谣》装备图鉴（Tex_icon_equipment_item_*）。
 * 凌空 / 无瑕重刃 尚未在 wiki 上传图标，使用带属性色的占位图。
 */
export const EQUIPMENT_ICON_BASE = "/equipment-assets";

const WEAPON_ICON_FILES: Record<string, string> = {
  雷殛: "weapon_4_7.png",
  旷野烈阳: "weapon_4_3.png",
  潮汐圣典: "weapon_4_14.png",
  辉光裂痕: "weapon_4_13.png",
  古木之谕: "weapon_4_12.png",
  凌空: "missing-lingkong.png",
  峰折川断: "weapon_4_4.png",
  潮鸣之声: "weapon_4_5.png",
  云啸风吟: "weapon_4_8.png",
  无瑕重刃: "missing-wuxiazhongren.png",
  迅霆断岳: "weapon_4_6.png",
  霜雪万年: "weapon_4_10.png",
  不熄的炎光: "weapon_4_9.png",
  无光低语: "weapon_4_11.png",
  暗华缭乱: "weapon_4_2.png",
  破晓之光: "weapon_4_1.png",
};

const SET_ICON_FILES: Record<string, string> = {
  复奏之章: "fuzouzhizhang.png",
  愈伤的慈悲: "yushangdecibei.png",
  隙间锐影: "xijianruiying.png",
  摧锋: "cuifeng.png",
  陷阵勇志: "xianzhenzhiyong.png",
  行旅磨锋: "xinglvmofeng.png",
  昂扬巡礼: "angyangxunli.png",
  藏锋破势: "cangfengposhi.png",
  星月齐音: "xingyueqiyin.png",
  长空协奏: "changkongxiezou.png",
};

export function weaponIconPath(weapon: EquipmentWeapon): string {
  const file = WEAPON_ICON_FILES[weapon.name];
  return file
    ? `${EQUIPMENT_ICON_BASE}/weapons/${file}`
    : `${EQUIPMENT_ICON_BASE}/weapons/missing-wuxiazhongren.png`;
}

export function setIconPath(set: EquipmentSet): string {
  const file = SET_ICON_FILES[set.name];
  return file
    ? `${EQUIPMENT_ICON_BASE}/sets/${file}`
    : `${EQUIPMENT_ICON_BASE}/sets/fuzouzhizhang.png`;
}

export function weaponsOfDungeon(dungeon: string): EquipmentWeapon[] {
  return EQUIPMENT_WEAPONS.filter((w) => w.dungeon === dungeon);
}

export function setsDroppingFrom(dungeon: string): Array<{ set: EquipmentSet; slot: "上装" | "下装" }> {
  const hits: Array<{ set: EquipmentSet; slot: "上装" | "下装" }> = [];
  for (const set of EQUIPMENT_SETS) {
    if (set.topDungeon === dungeon) hits.push({ set, slot: "上装" });
    if (set.bottomDungeon === dungeon) hits.push({ set, slot: "下装" });
  }
  return hits;
}

export function pairOfDungeon(dungeon: string): EquipmentDungeonPair | undefined {
  const found = EQUIPMENT_DUNGEONS.find((d) => d.name === dungeon);
  return found ? EQUIPMENT_PAIRS.find((p) => p.id === found.pairId) : undefined;
}

export function dungeonInfo(dungeon: string): EquipmentDungeon | undefined {
  return EQUIPMENT_DUNGEONS.find((d) => d.name === dungeon);
}
