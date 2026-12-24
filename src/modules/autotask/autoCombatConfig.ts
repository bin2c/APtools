/** Unified Auto-Combat configuration, full 23-character rotation library, and meta team presets. */

export const AUTO_COMBAT_STORAGE_KEY = "aptools_auto_combat_config_v1";
export const LEGACY_BOSS_CLASSES_STORAGE_KEY = "aptools_boss_slot_classes_v1";

export interface AutoCombatConfig {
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
  { value: "char:tushan_xiaoyu", name: "涂山小玉", role: "主C", element: "风/光", rotation: "E → R → Q → 未结缘重击攒折扇 → 结缘后连点普攻打满爆发（移植OK-AP）", label: "涂山小玉（主C · 折扇结缘连招）" },
  { value: "char:morwyn", name: "末音", role: "主C", element: "雷", rotation: "有大：Q→A×3→E→A×3→R重置E→E→A×3；无大：Q→A×2→(E→A×2)×2→A×5（移植OK-AP）", label: "末音（主C · 雷系璀璨爆发轴）" },
  { value: "char:minamoto_chiyo", name: "源千代", role: "主C", element: "暗", rotation: "E → R → Q → 重击 → 持续普攻打完业火（第16下补E回满业火）", label: "源千代（主C · 暗系业火拔刀）" },
  { value: "char:ruby", name: "红宝石", role: "主C", element: "火", rotation: "入场先重击 → E → R → Q → 普攻连段", label: "红宝石（主C · 入场重击爆发）" },
  { value: "char:shalle", name: "夏儿", role: "主C", element: "水", rotation: "E聚怪 → R投枪核爆 → Q → 重击破韧 → 平A×8", label: "夏儿（主C · 水系聚怪核爆）" },
  { value: "char:terara", name: "忒拉拉", role: "主C", element: "火", rotation: "E → 重击耗火印记 → R → Q → 重击 → 平A×6", label: "忒拉拉（主C · 火印记超限）" },
  // ── 专属手法增幅 / 聚怪辅助（移植OK-AP）──
  { value: "char:mitty", name: "米蒂", role: "增幅", element: "雷", rotation: "E → Q → 长按重击1.4s叠雷印记 → R全队超限会心 → 立刻切主C（移植OK-AP）", label: "米蒂（增幅 · 长按重击叠雷印记）" },
  { value: "char:metsa", name: "米砂", role: "辅助", element: "风", rotation: "E → R → Q → 长按重击0.65s聚怪挂风印记 → 切人（移植OK-AP）", label: "米砂（辅助 · 重击聚怪挂风印记）" },
  { value: "char:han_youyou", name: "寒悠悠", role: "增幅", element: "火", rotation: "R → E → 长按重击0.8s挂火印记聚怪 → Q → 切主C", label: "寒悠悠（增幅 · 火印记聚怪）" },
  // ── 全角色速切辅助 / 破防 ──
  { value: "char:maple", name: "枫糖", role: "增幅", element: "光", rotation: "速切 E → R → Q 挂光印记与攻击增益 → 切主C", label: "枫糖（增幅 · 光印记速切）" },
  { value: "char:starborn", name: "星临者", role: "辅助", element: "通用", rotation: "速切 E → R → Q 提供全队增益/治疗 → 切主C", label: "星临者（辅助 · 全队增益速切）" },
  { value: "char:cathbelle", name: "姬瑟贝露", role: "增幅", element: "暗", rotation: "速切 E → R → Q 挂暗印记 → 切源千代", label: "姬瑟贝露（增幅 · 暗印记速切）" },
  { value: "char:lan_xiangzi", name: "兰香子", role: "破防", element: "暗", rotation: "E → R → Q → 重击削韧 → 切主C", label: "兰香子（破防 · 削韧速切）" },
  { value: "char:abby", name: "阿比", role: "破防", element: "水", rotation: "E → R → Q → 重击削韧减防 → 切夏儿", label: "阿比（破防 · 减防削韧）" },
  { value: "char:luruka", name: "璐璐卡", role: "辅助", element: "水", rotation: "速切 E → R → Q 挂暴击增益与离场治疗", label: "璐璐卡（辅助 · 暴击与治疗）" },
  { value: "char:anais", name: "艾妮丝", role: "辅助", element: "火", rotation: "速切 E → R → Q 提供治疗与重击增伤", label: "艾妮丝（辅助 · 治疗与重击增伤）" },
  { value: "char:faridah", name: "法兰塔", role: "破防", element: "土", rotation: "E → R → Q → 重击破防 → 切主C", label: "法兰塔（破防 · 重击速切）" },
  { value: "char:katalua", name: "卡塔露", role: "辅助", element: "木", rotation: "速切 E → R → Q → 切主C", label: "卡塔露（辅助 · 速切）" },
  { value: "char:lily", name: "莉莉", role: "辅助", element: "木", rotation: "速切 E → R → Q 治疗/增益 → 切主C", label: "莉莉（辅助 · 治疗速切）" },
  { value: "char:nono", name: "诺诺", role: "增幅", element: "风", rotation: "速切 E → R → Q 挂印记 → 切主C", label: "诺诺（增幅 · 速切）" },
  { value: "char:peipei", name: "佩佩", role: "破防", element: "火", rotation: "E → R → Q → 重击破防 → 切主C", label: "佩佩（破防 · 重击速切）" },
  { value: "char:pengpeng", name: "芃芃", role: "辅助", element: "木", rotation: "速切 E → R → Q → 切主C", label: "芃芃（辅助 · 速切）" },
  { value: "char:symphoria", name: "西芙莉雅", role: "增幅", element: "冰", rotation: "速切 E → R → Q 挂印记 → 切主C", label: "西芙莉雅（增幅 · 速切）" },
  // ── 通用职业模板 ──
  { value: "onslaught", name: "通用猛攻", role: "主C", element: "通用", rotation: "长站场主力输出", label: "通用职业：猛攻（主C长站场）" },
  { value: "break", name: "通用破坏", role: "破防", element: "通用", rotation: "高频率重击削韧破防", label: "通用职业：破坏（重击破防）" },
  { value: "burst", name: "通用爆发", role: "主C", element: "通用", rotation: "速切倾泻技能爆发", label: "通用职业：爆发（速切爆发）" },
  { value: "amplify", name: "通用增幅", role: "增幅", element: "通用", rotation: "挂印记增伤后切人", label: "通用职业：增幅（挂印增伤）" },
  { value: "support", name: "通用赋予/辅助", role: "辅助", element: "通用", rotation: "放技能回血加攻后速切", label: "通用职业：赋予 / 辅助" },
];

export const COMBAT_CLASS_OPTIONS: Array<{ value: string; label: string }> =
  CHARACTER_COMBAT_PROFILES.map((p) => ({ value: p.value, label: p.label }));

export const META_TEAM_PRESETS: MetaTeamPreset[] = [
  {
    id: "xiaoyu_wind_light",
    name: "涂山小玉 · 风光超限队",
    tag: "T0 爆发",
    slots: ["char:tushan_xiaoyu", "char:maple", "char:metsa"],
    summary: "3号位米砂聚怪挂风 → 2号位枫糖挂光增伤 → 1号位涂山小玉折扇结缘爆发",
  },
  {
    id: "morwyn_electro",
    name: "末音 · 雷系超限队",
    tag: "OK-AP 移植",
    slots: ["char:morwyn", "char:mitty", "char:metsa"],
    summary: "3号位米砂聚怪 → 2号位米蒂长按重击1.4s叠雷印记开R → 1号位末音Q/E/R重置双E轴",
  },
  {
    id: "chiyo_dark",
    name: "源千代 · 暗系拔刀队",
    tag: "对单强势",
    slots: ["char:minamoto_chiyo", "char:cathbelle", "char:lan_xiangzi"],
    summary: "3号位兰香子削韧 → 2号位姬瑟贝露挂暗印记 → 1号位源千代业火连斩",
  },
  {
    id: "ruby_fire",
    name: "红宝石 · 火系爆发队",
    tag: "高倍率",
    slots: ["char:ruby", "char:han_youyou", "char:anais"],
    summary: "3号位艾妮丝重击增伤 → 2号位寒悠悠聚怪挂火 → 1号位红宝石入场重击爆发",
  },
  {
    id: "shalle_hydro",
    name: "夏儿 · 水系核爆队",
    tag: "聚怪破韧",
    slots: ["char:shalle", "char:abby", "char:luruka"],
    summary: "3号位璐璐卡暴击增益 → 2号位阿比破防减防 → 1号位夏儿聚怪投枪核爆",
  },
  {
    id: "terara_fire",
    name: "忒拉拉 · 平民火队",
    tag: "开荒推荐",
    slots: ["char:terara", "char:han_youyou", "char:anais"],
    summary: "3号位艾妮丝治疗增伤 → 2号位寒悠悠挂火印记 → 1号位忒拉拉重击耗印记打超限",
  },
];

export const DEFAULT_AUTO_COMBAT_CONFIG: AutoCombatConfig = {
  enabled: true,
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
