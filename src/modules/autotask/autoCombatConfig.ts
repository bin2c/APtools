/** Unified Auto-Combat configuration, full 23-character rotation library, and meta team presets. */

export const AUTO_COMBAT_STORAGE_KEY = "aptools_auto_combat_config_v1";
export const SHINY_COMBAT_STORAGE_KEY = "aptools_shiny_combat_config_v1";
export const BOSS_COMBAT_STORAGE_KEY = "aptools_boss_combat_config_v1";
export const LEGACY_BOSS_CLASSES_STORAGE_KEY = "aptools_boss_slot_classes_v1";

export const FIRST_SLOT_MODES = [
  { value: "heavy", label: "重击" },
  { value: "basic", label: "只用一号位平 A" },
  { value: "auto", label: "自动识别一号位首发输出" },
] as const;
type FirstSlotMode = typeof FIRST_SLOT_MODES[number]["value"];

function firstSlotMode(value: unknown): FirstSlotMode {
  return value === "basic" || value === "heavy" ? value : "auto";
}

export interface AutoCombatConfig {
  firstSlotOnly: boolean;
  firstSlotMode: FirstSlotMode;
  /** Global master switch for all linked auto-combat modules (AutoRoute & MapBoss) */
  enabled: boolean;
  /** Character / role strategy for party slots 1, 2, 3 */
  slotClasses: [string, string, string];
  /** Automatically fight back when forced off mount into Boss combat during auto-route */
  enableInAutoRoute: boolean;
  /** Rotate camera 360° and middle-click lock when target is not yet locked */
  scan360OnEngage: boolean;
  /** Dodge red flash (SHIFT) and parry yellow flash (Right Click) */
  autoDodgeFlash: boolean;
  /** Max seconds per forced-combat encounter during auto-route */
  maxCombatSec: number;
}

type CombatLineup = Pick<AutoCombatConfig, "slotClasses"> &
  Partial<Pick<AutoCombatConfig, "firstSlotOnly" | "firstSlotMode">>;

export function combatSlots(cfg: CombatLineup): string {
  return cfg.firstSlotOnly ? `solo:${firstSlotMode(cfg.firstSlotMode)}` : cfg.slotClasses.join(",");
}

export function buildMapBossPayload(
  summary: string,
  combat: CombatLineup & Pick<AutoCombatConfig, "autoDodgeFlash" | "scan360OnEngage">,
): string {
  const flash = combat.autoDodgeFlash === false ? 0 : 1;
  const sweep = combat.scan360OnEngage === false ? 0 : 1;
  return `map_boss:${summary}|classes=${combatSlots(combat)}|loot=0|flash=${flash}|sweep=${sweep}`;
}

export interface CharacterCombatProfile {
  value: string;
  name: string;
  role: "主C" | "增幅" | "破防" | "辅助" | "通用";
  element: string;
  rotation: string;
  label: string;
}

export interface MetaTeamPreset {
  id: string;
  name: string;
  tag: string;
  slots: [string, string, string];
  summary: string;
}

export const CHARACTER_COMBAT_PROFILES: CharacterCombatProfile[] = [
  { value: "auto", name: "自动识别角色", role: "通用", element: "全部", rotation: "自动识别 HUD 头像并匹配专属连招", label: "自动识别角色（推荐）" },
  // ── 主流主C（猛攻 / 爆发）──
  {"value": "char:tushan_xiaoyu", "name": "涂山小玉", "role": "主C", "element": "风光", "rotation": "Q→R→点A→E→点A→持续按A", "label": "涂山小玉（主C · 风光）"},
  {"value": "char:morwyn", "name": "末音", "role": "主C", "element": "雷风", "rotation": "E中点A追击→A4→A5→Q补雷→R→E中点A→A4→A5", "label": "末音（主C · 雷风）"},
  {"value": "char:minamoto_chiyo", "name": "源千代", "role": "主C", "element": "暗", "rotation": "入场命中→R→A1→A2→第三段点A×4→A4→A5", "label": "源千代（主C · 暗）"},
  {"value": "char:ruby", "name": "红宝石", "role": "主C", "element": "火雷", "rotation": "Q增伤→R→持续按A连射", "label": "红宝石（主C · 火雷）"},
  {"value": "char:shalle", "name": "夏儿", "role": "主C", "element": "水光", "rotation": "Q→E→满蓄松手→枪离手→R→满蓄松手", "label": "夏儿（主C · 水光）"},
  {"value": "char:terara", "name": "忒拉拉", "role": "主C", "element": "火风", "rotation": "火风已铺→R→长按派生→E→A1至5→长按派生", "label": "忒拉拉（主C · 火风）"},
  // ── 专属手法增幅 / 聚怪辅助 ──
  {"value": "char:mitty", "name": "米蒂", "role": "增幅", "element": "雷", "rotation": "E→满蓄射击→Q→[R]→切", "label": "米蒂（增幅 · 雷）"},
  {"value": "char:metsa", "name": "米砂", "role": "辅助", "element": "木风", "rotation": "[缺血R]→E命中→重击聚种→捡种→Q→切", "label": "米砂（辅助 · 木风）"},
  {"value": "char:han_youyou", "name": "寒悠悠", "role": "增幅", "element": "火木", "rotation": "[R]→E命中→蓄力打完两段重击→Q火→切", "label": "寒悠悠（增幅 · 火木）"},
  // ── 全角色速切辅助 / 破防 ──
  {"value": "char:maple", "name": "枫糖", "role": "增幅", "element": "光木", "rotation": "R→E→E→Q光→切", "label": "枫糖（增幅 · 光木）"},
  {"value": "char:starborn", "name": "星临者", "role": "增幅", "element": "无", "rotation": "Q目标属性→E首击命中→[R]→切", "label": "星临者（增幅 · 无）"},
  {"value": "char:cathbelle", "name": "姬瑟贝露", "role": "破防", "element": "雷暗", "rotation": "E命中→接长按蓄满松手→[R]→切", "label": "姬瑟贝露（破防 · 雷暗）"},
  {"value": "char:lan_xiangzi", "name": "兰香子", "role": "增幅", "element": "冰暗", "rotation": "E召棺→[棺在场R]→Q→切", "label": "兰香子（增幅 · 冰暗）"},
  {"value": "char:abby", "name": "阿比", "role": "破防", "element": "水木", "rotation": "E→A1至3或4→长按出第三型→[R]→切", "label": "阿比（破防 · 水木）"},
  {"value": "char:luruka", "name": "璐璐卡", "role": "辅助", "element": "水冰", "rotation": "E→蓄至二段松手→[R]→Q→切", "label": "璐璐卡（辅助 · 水冰）"},
  {"value": "char:anais", "name": "艾妮丝", "role": "辅助", "element": "光地", "rotation": "E→[R]→Q→切", "label": "艾妮丝（辅助 · 光地）"},
  {"value": "char:faridah", "name": "法兰塔", "role": "破防", "element": "风雷", "rotation": "Q→E命中→踩追击窗口点A三次→[R]", "label": "法兰塔（破防 · 风雷）"},
  {"value": "char:katalua", "name": "卡塔露", "role": "辅助", "element": "地火", "rotation": "R起盾→E末击→切", "label": "卡塔露（辅助 · 地火）"},
  {"value": "char:lily", "name": "莉莉", "role": "增幅", "element": "风", "rotation": "[R]→Q→E命中→切", "label": "莉莉（增幅 · 风）"},
  {"value": "char:nono", "name": "诺诺", "role": "破防", "element": "地", "rotation": "E→立即点A→[R→立即点A]→切", "label": "诺诺（破防 · 地）"},
  {"value": "char:peipei", "name": "佩佩", "role": "主C", "element": "地光", "rotation": "Q→E→按住A至闪光松开→重复闪光重击→[R续重击]", "label": "佩佩（主C · 地光）"},
  {"value": "char:pengpeng", "name": "芃芃", "role": "增幅", "element": "火地", "rotation": "普攻到第4段空中连踢→长按A→强化E→切", "label": "芃芃（增幅 · 火地）"},
  {"value": "char:symphoria", "name": "西芙莉雅", "role": "主C", "element": "风木", "rotation": "风木齐→R→补木后E→普攻", "label": "西芙莉雅（主C · 风木）"},
  // ── 通用职业模板 ──
  { value: "onslaught", name: "通用猛攻", role: "主C", element: "通用", rotation: "1号位技能后补8次普攻，2、3号位放完即切", label: "通用猛攻（1号位补A，2/3速切）" },
  { value: "break", name: "通用破坏", role: "破防", element: "通用", rotation: "1号位技能后补8次普攻，2、3号位放完即切", label: "通用破坏（1号位补A，2/3速切）" },
  { value: "burst", name: "通用爆发", role: "主C", element: "通用", rotation: "1号位技能后补8次普攻，2、3号位放完即切", label: "通用爆发（1号位补A，2/3速切）" },
  { value: "amplify", name: "通用增幅", role: "增幅", element: "通用", rotation: "1号位技能后补8次普攻，2、3号位放完即切", label: "通用增幅（1号位补A，2/3速切）" },
  { value: "support", name: "通用赋予/辅助", role: "辅助", element: "通用", rotation: "1号位技能后补8次普攻，2、3号位放完即切", label: "通用赋予/辅助（1号位补A，2/3速切）" },
];

export const COMBAT_CLASS_OPTIONS: Array<{ value: string; label: string }> =
  CHARACTER_COMBAT_PROFILES.map((p) => ({ value: p.value, label: p.label }));

export const META_TEAM_PRESETS: MetaTeamPreset[] = [
  {"id": "morwyn_starborn_mitty", "name": "末音 / 星临者 / 米蒂", "tag": "攻略整理", "slots": ["char:morwyn", "char:starborn", "char:mitty"], "summary": "米蒂 E满蓄→Q铁鬃霸主→[R] → 星临者 Q音霸蛙→E首击 → 末音 E追击→A4→A5→Q电锯螳→R→E追击"},
  {"id": "chiyo_dark", "name": "源千代 / 姬瑟贝露 / 兰香子", "tag": "攻略整理", "slots": ["char:minamoto_chiyo", "char:cathbelle", "char:lan_xiangzi"], "summary": "兰香子 E→R → 姬瑟贝露 E满蓄→[R破韧] → 源千代 入场命中→R→五段鬼手→重2→E"},
  {"id": "minamoto_chiyo_luruka_lan_xiangzi", "name": "源千代 / 璐璐卡 / 兰香子", "tag": "攻略整理", "slots": ["char:minamoto_chiyo", "char:luruka", "char:lan_xiangzi"], "summary": "兰香子 E → 璐璐卡 E→R → 源千代 E→重2→五段鬼手"},
  {"id": "xiaoyu_wind_light", "name": "涂山小玉 / 枫糖 / 米砂", "tag": "攻略整理", "slots": ["char:tushan_xiaoyu", "char:maple", "char:metsa"], "summary": "米砂 [R]→E重捡种→Q音霸蛙 → 枫糖 R或重击→EE→Q驮驮龙 → 涂山小玉 Q森彩灵蝶→R→A→E→A→长按"},
  {"id": "tushan_xiaoyu_maple_lily", "name": "涂山小玉 / 枫糖 / 莉莉", "tag": "攻略整理", "slots": ["char:tushan_xiaoyu", "char:maple", "char:lily"], "summary": "莉莉 Q蛙→R→E → 枫糖 Q蛙→R→EE → 涂山小玉 Q蝶→R→A→E→A→长按"},
  {"id": "shalle_hydro", "name": "夏儿 / 阿比 / 璐璐卡", "tag": "攻略整理", "slots": ["char:shalle", "char:abby", "char:luruka"], "summary": "璐璐卡 E重2→[R] → 阿比 E→看水印决定是否破韧 → 夏儿 Q黄羽阿尔比→E满蓄投→R满蓄投"},
  {"id": "shalle_abby_anais", "name": "夏儿 / 阿比 / 艾妮丝", "tag": "攻略整理", "slots": ["char:shalle", "char:abby", "char:anais"], "summary": "艾妮丝 E→[R] → 阿比 Q河狸大师→E留双水 → 夏儿 Q萝冠灵狐→E满蓄投→R满蓄投"},
  {"id": "ruby_starborn_luruka", "name": "红宝石 / 星临者 / 璐璐卡", "tag": "攻略整理", "slots": ["char:ruby", "char:starborn", "char:luruka"], "summary": "璐璐卡 E重2→[R]→Q梦华九尾 → 星临者 Q电音花→E复制雷 → 红宝石 Q燎焰炽龙→R长按"},
  {"id": "ruby_cathbelle_lan_xiangzi", "name": "红宝石 / 姬瑟贝露 / 兰香子", "tag": "攻略整理", "slots": ["char:ruby", "char:cathbelle", "char:lan_xiangzi"], "summary": "兰香子 E→R→Q梦华九尾 → 姬瑟贝露 E满蓄→[R]→Q霆羽兽 → 红宝石 R→Q燎焰炽龙→长按"},
  {"id": "ruby_faridah_starborn", "name": "红宝石 / 法兰塔 / 星临者", "tag": "攻略整理", "slots": ["char:ruby", "char:faridah", "char:starborn"], "summary": "星临者 Q梦华九尾→E首击 → 法兰塔 E追击三段→Q霆羽兽 → 红宝石 Q燎焰炽龙→R长按"},
  {"id": "peipei_abby_luruka", "name": "佩佩 / 阿比 / 璐璐卡", "tag": "攻略整理", "slots": ["char:peipei", "char:abby", "char:luruka"], "summary": "璐璐卡 E重2→[R] → 阿比 E→A至第三段→长按破韧 → 佩佩 Q角斗蜥→E→闪放循环"},
  {"id": "peipei_nono_pengpeng", "name": "佩佩 / 诺诺 / 芃芃", "tag": "攻略整理", "slots": ["char:peipei", "char:nono", "char:pengpeng"], "summary": "芃芃 第四段长按→强化E → 诺诺 E点A→[R点A] → 佩佩 Q绒心布里尼→E→闪放循环"},
  {"id": "peipei_cathbelle_lan_xiangzi", "name": "佩佩 / 姬瑟贝露 / 兰香子", "tag": "攻略整理", "slots": ["char:peipei", "char:cathbelle", "char:lan_xiangzi"], "summary": "兰香子 E→R→Q黑白无安 → 姬瑟贝露 E满蓄→[R] → 佩佩 E→Q角斗蜥→闪放循环"},
  {"id": "faridah_metsa_lily", "name": "法兰塔 / 米砂 / 莉莉", "tag": "攻略整理", "slots": ["char:faridah", "char:metsa", "char:lily"], "summary": "莉莉 R→Q蓬尾狐→E → 米砂 [R]→E重捡种 → 法兰塔 Q风翼狮鹫→E追击三段→[R]"},
  {"id": "terara_han_youyou_starborn", "name": "忒拉拉 / 寒悠悠 / 星临者", "tag": "机制推演", "slots": ["char:terara", "char:han_youyou", "char:starborn"], "summary": "星临者 Q风→E首击 → 寒悠悠 R→E→两段重击→Q火 → 忒拉拉 R长按→E→五段有炽腾再长按"},
  {"id": "symphoria_metsa_lily", "name": "西芙莉雅 / 米砂 / 莉莉", "tag": "机制推演", "slots": ["char:symphoria", "char:metsa", "char:lily"], "summary": "莉莉 R→E → 米砂 E重捡种→Q木 → 西芙莉雅 R→有木再E→普攻"},
  {"id": "peipei_pengpeng_katalua", "name": "佩佩 / 芃芃 / 卡塔露", "tag": "机制推演", "slots": ["char:peipei", "char:pengpeng", "char:katalua"], "summary": "卡塔露 R起盾→E → 芃芃 四段长按→强化E → 佩佩 E→闪放循环"},
  {"id": "morwyn_electro", "name": "末音 / 米蒂 / 米砂", "tag": "原有配队", "slots": ["char:morwyn", "char:mitty", "char:metsa"], "summary": "米砂 → 米蒂 → 末音"},
  {"id": "ruby_fire", "name": "红宝石 / 寒悠悠 / 艾妮丝", "tag": "原有配队", "slots": ["char:ruby", "char:han_youyou", "char:anais"], "summary": "艾妮丝 → 寒悠悠 → 红宝石"},
  {"id": "terara_fire", "name": "忒拉拉 / 寒悠悠 / 艾妮丝", "tag": "原有配队", "slots": ["char:terara", "char:han_youyou", "char:anais"], "summary": "艾妮丝 → 寒悠悠 → 忒拉拉"},
];

export const DEFAULT_AUTO_COMBAT_CONFIG: AutoCombatConfig = {
  enabled: true,
  firstSlotOnly: false,
  firstSlotMode: "auto",
  slotClasses: ["auto", "auto", "auto"],
  enableInAutoRoute: true,
  scan360OnEngage: true,
  autoDodgeFlash: true,
  maxCombatSec: 180,
};

function sanitizeSlots(raw: unknown): [string, string, string] {
  if (Array.isArray(raw) && raw.length === 3) {
    return [String(raw[0] || "auto"), String(raw[1] || "auto"), String(raw[2] || "auto")];
  }
  return ["auto", "auto", "auto"];
}

export function loadAutoCombatConfig(): AutoCombatConfig {
  try {
    const raw = localStorage.getItem(AUTO_COMBAT_STORAGE_KEY);
    if (raw) {
      const parsed = JSON.parse(raw) as Partial<AutoCombatConfig>;
      return {
        firstSlotOnly: parsed.firstSlotOnly === true,
        firstSlotMode: firstSlotMode(parsed.firstSlotMode),
        enabled: parsed.enabled ?? true,
        slotClasses: sanitizeSlots(parsed.slotClasses),
        enableInAutoRoute: parsed.enableInAutoRoute ?? true,
        scan360OnEngage: parsed.scan360OnEngage ?? true,
        autoDodgeFlash: parsed.autoDodgeFlash ?? true,
        maxCombatSec: Math.max(30, Math.min(360, Number(parsed.maxCombatSec) || 180)),
      };
    }
    const legacy = localStorage.getItem(LEGACY_BOSS_CLASSES_STORAGE_KEY);
    if (legacy) {
      return {
        ...DEFAULT_AUTO_COMBAT_CONFIG,
        slotClasses: sanitizeSlots(JSON.parse(legacy)),
      };
    }
  } catch {
    // ignore corrupted localStorage
  }
  return { ...DEFAULT_AUTO_COMBAT_CONFIG, slotClasses: [...DEFAULT_AUTO_COMBAT_CONFIG.slotClasses] };
}

export function saveAutoCombatConfig(next: AutoCombatConfig): AutoCombatConfig {
  const normalized: AutoCombatConfig = {
    firstSlotOnly: next.firstSlotOnly === true,
    firstSlotMode: firstSlotMode(next.firstSlotMode),
    enabled: Boolean(next.enabled),
    slotClasses: sanitizeSlots(next.slotClasses),
    enableInAutoRoute: Boolean(next.enableInAutoRoute),
    scan360OnEngage: Boolean(next.scan360OnEngage),
    autoDodgeFlash: Boolean(next.autoDodgeFlash),
    maxCombatSec: Math.max(30, Math.min(360, Math.round(Number(next.maxCombatSec) || 180))),
  };
  try {
    localStorage.setItem(AUTO_COMBAT_STORAGE_KEY, JSON.stringify(normalized));
    localStorage.setItem(LEGACY_BOSS_CLASSES_STORAGE_KEY, JSON.stringify(normalized.slotClasses));
  } catch {
    // ignore storage quota errors
  }
  return normalized;
}

/** Auto-Shiny isolated combat strategy (overrides global Auto-Combat defaults ONLY for shiny tasks). */
export interface ShinyCombatConfig {
  /** When true, inherit global Auto-Combat default settings; any local edit flips this to false. */
  useGlobalDefault: boolean;
  enabled: boolean;
  firstSlotOnly: boolean;
  firstSlotMode: FirstSlotMode;
  slotClasses: [string, string, string];
  autoDodgeFlash: boolean;
}

export const DEFAULT_SHINY_COMBAT_CONFIG: ShinyCombatConfig = {
  useGlobalDefault: true,
  enabled: true,
  firstSlotOnly: false,
  firstSlotMode: "auto",
  slotClasses: ["auto", "auto", "auto"],
  autoDodgeFlash: true,
};

export function loadShinyCombatConfig(): ShinyCombatConfig {
  try {
    const raw = localStorage.getItem(SHINY_COMBAT_STORAGE_KEY);
    if (raw) {
      const parsed = JSON.parse(raw) as Partial<ShinyCombatConfig>;
      return {
        useGlobalDefault: parsed.useGlobalDefault === true,
        enabled: parsed.enabled ?? true,
        firstSlotOnly: parsed.firstSlotOnly === true,
        firstSlotMode: firstSlotMode(parsed.firstSlotMode),
        slotClasses: sanitizeSlots(parsed.slotClasses),
        autoDodgeFlash: parsed.autoDodgeFlash ?? true,
      };
    }
  } catch {
    // ignore corrupted localStorage
  }
  return { ...DEFAULT_SHINY_COMBAT_CONFIG, slotClasses: [...DEFAULT_SHINY_COMBAT_CONFIG.slotClasses] };
}

export function saveShinyCombatConfig(next: ShinyCombatConfig): ShinyCombatConfig {
  const normalized: ShinyCombatConfig = {
    useGlobalDefault: Boolean(next.useGlobalDefault),
    enabled: Boolean(next.enabled),
    firstSlotOnly: next.firstSlotOnly === true,
    firstSlotMode: firstSlotMode(next.firstSlotMode),
    slotClasses: sanitizeSlots(next.slotClasses),
    autoDodgeFlash: Boolean(next.autoDodgeFlash),
  };
  try {
    localStorage.setItem(SHINY_COMBAT_STORAGE_KEY, JSON.stringify(normalized));
  } catch {
    // ignore storage quota errors
  }
  return normalized;
}

/** Resolve the effective combat configuration for Auto-Shiny without affecting global defaults. */
export function resolveEffectiveShinyCombat(
  globalCfg: AutoCombatConfig = loadAutoCombatConfig(),
  shinyCfg: ShinyCombatConfig = loadShinyCombatConfig(),
): AutoCombatConfig {
  if (shinyCfg.useGlobalDefault) {
    return globalCfg;
  }
  return {
    ...globalCfg,
    enabled: shinyCfg.enabled,
    firstSlotOnly: shinyCfg.firstSlotOnly,
    firstSlotMode: shinyCfg.firstSlotMode,
    slotClasses: [...shinyCfg.slotClasses],
    autoDodgeFlash: shinyCfg.autoDodgeFlash,
  };
}

/** Auto-Boss isolated combat strategy (mirrors Auto-Shiny strategy, overrides global defaults ONLY for Map Boss). */
export type BossCombatConfig = ShinyCombatConfig;

export const DEFAULT_BOSS_COMBAT_CONFIG: BossCombatConfig = {
  useGlobalDefault: true,
  enabled: true,
  firstSlotOnly: false,
  firstSlotMode: "auto",
  slotClasses: ["auto", "auto", "auto"],
  autoDodgeFlash: true,
};

export function loadBossCombatConfig(): BossCombatConfig {
  try {
    const raw = localStorage.getItem(BOSS_COMBAT_STORAGE_KEY);
    if (raw) {
      const parsed = JSON.parse(raw) as Partial<BossCombatConfig>;
      return {
        useGlobalDefault: parsed.useGlobalDefault === true,
        enabled: parsed.enabled ?? true,
        firstSlotOnly: parsed.firstSlotOnly === true,
        firstSlotMode: firstSlotMode(parsed.firstSlotMode),
        slotClasses: sanitizeSlots(parsed.slotClasses),
        autoDodgeFlash: parsed.autoDodgeFlash ?? true,
      };
    }
  } catch {
    // ignore corrupted localStorage
  }
  return { ...DEFAULT_BOSS_COMBAT_CONFIG, slotClasses: [...DEFAULT_BOSS_COMBAT_CONFIG.slotClasses] };
}

export function saveBossCombatConfig(next: BossCombatConfig): BossCombatConfig {
  const normalized: BossCombatConfig = {
    useGlobalDefault: Boolean(next.useGlobalDefault),
    enabled: Boolean(next.enabled),
    firstSlotOnly: next.firstSlotOnly === true,
    firstSlotMode: firstSlotMode(next.firstSlotMode),
    slotClasses: sanitizeSlots(next.slotClasses),
    autoDodgeFlash: Boolean(next.autoDodgeFlash),
  };
  try {
    localStorage.setItem(BOSS_COMBAT_STORAGE_KEY, JSON.stringify(normalized));
  } catch {
    // ignore storage quota errors
  }
  return normalized;
}

/** Resolve the effective combat configuration for Auto-Boss without affecting global defaults. */
export function resolveEffectiveBossCombat(
  globalCfg: AutoCombatConfig = loadAutoCombatConfig(),
  bossCfg: BossCombatConfig = loadBossCombatConfig(),
): AutoCombatConfig {
  if (bossCfg.useGlobalDefault) {
    return globalCfg;
  }
  return {
    ...globalCfg,
    enabled: bossCfg.enabled,
    firstSlotOnly: bossCfg.firstSlotOnly,
    firstSlotMode: bossCfg.firstSlotMode,
    slotClasses: [...bossCfg.slotClasses],
    autoDodgeFlash: bossCfg.autoDodgeFlash,
  };
}
