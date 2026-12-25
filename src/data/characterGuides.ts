import builds from "./promiliaBuilds.json";
import { EQUIPMENT_SETS } from "./equipmentCodex";

/**
 * 《蓝色星原：旅谣》角色养成资料库
 * 综合参考：
 *   - B站《强度榜前瞻02：直伤36队拉表横评》(BV1gBCgzgECG)
 *   - NGA《蓝原数据机制导论》(666bj, tid=47985685)
 *   - BWIKI (wiki.biligame.com/ap) / GameKee / 游戏实装图鉴
 */

export type CharacterRarity = 5 | 4;
export type CharacterRole = "猛攻" | "破坏" | "增幅" | "赋予";
export type DamageArchetype = "超限爆发" | "直伤爆发" | "破势直伤" | "增幅辅助" | "生存赋予";

export interface SetDropInfo {
  setName: string;
  twoPieceEffect: string;
  fourPieceEffect: string;
  domains: string[];
  recommendedStats: string;
}

export interface SigilRecommendation {
  name: string;
  rarity: 3 | 4 | 5;
  iconId?: string;
  note: string;
}

export interface KiboPartnerRecommendation {
  name: string;
  tier: string;
  reason: string;
}

export interface AscensionMaterialPlan {
  elementCrystal: string;
  bossMaterialSource: string;
  sigilDomain: string;
  currencyNote: string;
}

export interface TeammateKiboLoadout {
  kiboName: string;
  roleNote: string;
}

export interface RecommendedTeammate {
  characterId: string;
  name: string;
  slotRole: string;
  synergyReason: string;
  kiboLoadout: TeammateKiboLoadout[];
}

/** 武器推荐。武器与灵子是两类装备：武器占 1 格，灵子另占 1 格。 */
export interface WeaponRecommendation {
  name: string;
  rarity: 5 | 4;
  note: string;
  /** 没有毕业武器时的过渡选择 */
  fallback?: string;
}

export interface CharacterGuide {
  id: string;
  name: string;
  rarity: CharacterRarity;
  elements: string[];
  role: CharacterRole;
  damageType: DamageArchetype;
  summary: string;
  mechanismNote: string;
  starter: string;
  primarySet: SetDropInfo;
  fallbackSet: SetDropInfo;
  sigils: SigilRecommendation[];
  kibos: KiboPartnerRecommendation[];
  kiboStatPriority: string;
  kiboFactorPriority: string;
  materials: AscensionMaterialPlan;
  teamExample: string;
  dpsTierNote: string;
  teammates: RecommendedTeammate[];
  /** 可选：毕业武器；没有可靠来源时留空，UI 显示「待确认」 */
  weapon?: WeaponRecommendation;
  /** B站配队/配装视频出场票数（2026-12-11，157 条去重视频统计） */
  popularity?: number;
  /** 套装 / 武器 / 灵子的来源说明 */
  gearSource?: string;
}

// https://promilia.wiki/hero • 2026-12-12. The two protagonists share one build.
type Build = (typeof builds)[keyof typeof builds];
function armor(plan: Build["advanced"]): SetDropInfo {
  const set = EQUIPMENT_SETS.find(item => item.name === plan.setName);
  if (!set) throw new Error("缺少套装资料 " + plan.setName);
  return {
    setName: set.name,
    twoPieceEffect: set.twoPiece,
    fourPieceEffect: set.fourPiece,
    domains: [
      "上装 · " + plan.pieces[0] + "（" + set.topDungeon + "）",
      "下装 · " + plan.pieces[1] + "（" + set.bottomDungeon + "）",
      "饰品 · " + plan.pieces.slice(2).join("、"),
    ],
    recommendedStats: "Lv." + plan.level + " · 四件套",
  };
}

function loadout(id: keyof typeof builds) {
  const { advanced, mid, starter, sigils, kibos } = builds[id];
  return {
    primarySet: armor(advanced),
    fallbackSet: armor(mid),
    sigils: sigils.map(item => {
      const rarity = item.rarity;
      if (rarity !== 3 && rarity !== 4 && rarity !== 5) throw new Error("灵子星级异常");
      return { ...item, rarity } as SigilRecommendation;
    }),
    kibos,
    weapon: {
      name: advanced.weapon,
      rarity: 5 as const,
      note: "Lv." + advanced.level + " 高级装备 · " + advanced.setName + "四件套",
      fallback: mid.weapon + "（Lv." + mid.level + "）",
    },
    gearSource: "星原档案室 · promilia.wiki/hero/" + id + " · 2026-12-12",
    starter,
  };
}

function teammatePets(id: keyof typeof builds) {
  return builds[id].kibos.map(pet => ({
    kiboName: pet.name, roleNote: pet.tier + " · " + pet.reason,
  }));
}

export const CHARACTER_GUIDES: CharacterGuide[] = [
  {
    id: "101010",
    name: "涂山小玉",
    rarity: 5,
    elements: ["风", "光"],
    role: "猛攻",
    damageType: "超限爆发",
    summary: "1.0 公测「桃笺为契」限定主C，主打风/光调谐超限爆发（社区实测公测超限倍率相对内测有所回调，需堆满超限阈值并配好辅助）。",
    mechanismNote: "超限机制警告：纯超限伤害【不吃常规暴击率/暴伤】，依赖超限强度、防御穿透、印记次数与森彩灵蝶的 1500 超限阈值辅助。",
    ...loadout("101010"),
    popularity: 33,
    kiboStatPriority: "超限强度（优先堆满辅助阈值） ＞ 元素穿透 ＞ 攻击力% ＞ 风/光伤害",
    kiboFactorPriority: "先天/彩因子：超凡 / 洞察力 / 无孔不入（防穿应对高防Boss）",
    materials: {
      elementCrystal: "风属性 / 光属性微粒与结晶（对应元素委托）",
      bossMaterialSource: "对应风/光地区首领及高阶委托掉落",
      sigilDomain: "千锤百炼灵粹副本（灵子升级）+ 尤尼（银币）",
      currencyNote: "超限流极吃角色等级系数，先拉高等级上限再补技能与灵子",
    },
    teamExample: "涂山小玉 + 枫糖 + 星临者/米砂 + 森彩灵蝶",
    dpsTierNote: "BV1gBCgzgECG 对单拉表约 270~400 万超限热启动档，但具备第一梯队大范围聚怪清杂能力；重点靠队友产齐风/光双印记并带森彩灵蝶吃满超限阈值。",
    teammates: [
      {
        characterId: "199008",
        name: "枫糖",
        slotRole: "增幅拐 · 核心产光球",
        synergyReason: "星极快速生成光印记与全队增伤，保障涂山小玉风光调谐超限不断档。",
        kiboLoadout: teammatePets("199008"),
      },
      {
        characterId: "199001",
        name: "星临者",
        slotRole: "功能拼图 · 复制印记/防穿",
        synergyReason: "零额外抽卡成本复制风/光印记并提供防御穿透，也可按卡池替换为米砂。",
        kiboLoadout: teammatePets("199001"),
      },
      {
        characterId: "112002",
        name: "艾妮丝",
        slotRole: "生存赋予 · 备选光奶",
        synergyReason: "高压周本或长线环境替代星临者/米砂，兼顾瞬抬续航与光印记覆盖。",
        kiboLoadout: teammatePets("112002"),
      },
    ],
  },
  {
    id: "103002",
    name: "红宝石",
    rarity: 5,
    elements: ["火", "雷"],
    role: "猛攻",
    damageType: "直伤爆发",
    summary: "BV1gBCgzgECG 拉表推荐的常驻直伤核心大C之一，靠大招补弹叠「红温」打高频强化射击直伤，实战手感极稳。",
    mechanismNote: "纯正直伤乘区角色：全力堆双暴、攻击与易伤/减防区；搭配高因子毕业火龙/火牛奇波协同爆发伤害极高。",
    ...loadout("103002"),
    popularity: 18,
    kiboStatPriority: "暴击率 / 暴击伤害 ＞ 攻击力% ＞ 火/雷元素伤害",
    kiboFactorPriority: "奇波因子：超凡 + 幸运（双暴）+ 大力士（攻击）+ 无孔不入（穿透）",
    materials: {
      elementCrystal: "火属性 / 雷属性微粒与结晶",
      bossMaterialSource: "烈炎/苍雷首领材料（危机讨伐 & 地区首领）",
      sigilDomain: "千锤百炼灵粹副本 + 尤尼（银币）",
      currencyNote: "红宝石是常驻中手感与出伤兼优的直伤大C，优先拉满普攻与大招等级",
    },
    teamExample: "红宝石 + 法兰塔/姬瑟贝露 + 寒悠悠/兰香子/璐璐卡",
    dpsTierNote: "BV1gBCgzgECG 直伤 36 队第一梯队主力之一（理想破韧轴达 700 万+）；全吃暴击、暴伤与破韧易伤乘区，依赖高破势手清白条+火拐供球。",
    teammates: [
      {
        characterId: "111001",
        name: "法兰塔",
        slotRole: "破势副C · 速切清韧",
        synergyReason: "在直伤 36 队速切轴中极速削减 Boss 架势条，并可利用技能动画窗口无缝切红宝石出伤（也可用姬瑟贝露/阿比）。",
        kiboLoadout: teammatePets("111001"),
      },
      {
        characterId: "101003",
        name: "寒悠悠",
        slotRole: "供火增幅 · 核心辅助",
        synergyReason: "高频挂火与补充火元素印记，确保红宝石红温强化射击流畅运转（顶配爆发轴可换兰香子）。",
        kiboLoadout: teammatePets("101003"),
      },
      {
        characterId: "108002",
        name: "璐璐卡",
        slotRole: "赋予辅助 · 减防双暴",
        synergyReason: "提供稀缺全队减防、双暴 buff 与高额治疗（缺璐璐卡时可用艾妮丝下位替代）。",
        kiboLoadout: teammatePets("108002"),
      },
    ],
  },
  {
    id: "109001",
    name: "末音",
    rarity: 5,
    elements: ["雷", "暗"],
    role: "猛攻",
    damageType: "超限爆发",
    summary: "双剑高频猛攻主C，围绕璀璨状态与雷/风/暗印记调谐触发多段超限连击。",
    mechanismNote: "超限/混伤占比高，配装时优先保证超限强度与雷伤；若走双暴直伤散搭需注意团队破韧与降抗覆盖。",
    ...loadout("109001"),
    popularity: 12,
    kiboStatPriority: "超限强度 / 雷元素伤害 ＞ 攻击力% ＞ 暴击 / 暴伤（视混伤占比）",
    kiboFactorPriority: "奇波因子：超凡 + 无孔不入 + 攻击/超限系因子（电锯螳自身倍率极吃攻击与穿透）",
    materials: {
      elementCrystal: "雷属性 / 暗属性微粒与结晶",
      bossMaterialSource: "委托-苍雷之卫 / 危机讨伐首领掉落",
      sigilDomain: "千锤百炼灵粹副本 + 尤尼（银币）",
      currencyNote: "主C 优先冲刺 70→80 级突破阈值，保障伤害倍率最大化",
    },
    teamExample: "末音 + 姬瑟贝露 + 兰香子 + 电锯螳",
    dpsTierNote: "雷暗双核爆发体系：依靠姬瑟贝露高速破韧触发虚弱易伤，再由兰香子高额攻击拐与多段雷暗协同收割。",
    teammates: [
      {
        characterId: "112001",
        name: "姬瑟贝露",
        slotRole: "雷暗破势 · 击倒核心",
        synergyReason: "同属性雷暗巨斧破韧手，极速打空首领白条并帮末音补充雷暗印记。",
        kiboLoadout: teammatePets("112001"),
      },
      {
        characterId: "101014",
        name: "兰香子",
        slotRole: "全队增幅 · 攻击乘区拐",
        synergyReason: "按自身总攻击力高比例提供全队攻击增幅，同时凑齐暗系共鸣。",
        kiboLoadout: teammatePets("101014"),
      },
    ],
  },
  {
    id: "109002",
    name: "夏儿",
    rarity: 5,
    elements: ["水", "光"],
    role: "猛攻",
    damageType: "破势直伤",
    summary: "BV1gBCgzgECG 数据拉表上限第一梯队的「打桩真神」，擅长在破架势瞬间靠蓄力投枪打出巨额单轮直伤爆发。",
    mechanismNote: "实战与拉表差异提示：极度依赖【打破白色架势条】后的直伤窗口及投枪命中率；散搭极品双暴单件往往优于强凑低词条4件套。",
    ...loadout("109002"),
    popularity: 13,
    kiboStatPriority: "暴击率 / 暴击伤害（极优先） ＞ 攻击力% ＞ 水/光伤害",
    kiboFactorPriority: "奇波因子：超凡 + 幸运（双暴）+ 大力士（高白值）+ 破韧/穿透词条",
    materials: {
      elementCrystal: "水属性 / 光属性微粒与结晶",
      bossMaterialSource: "地区首领与水/光系材料委托",
      sigilDomain: "千锤百炼灵粹副本 + 尤尼（银币）",
      currencyNote: "重击投枪占总伤比重极高，优先点亮星赐重击与大招倍率",
    },
    teamExample: "夏儿 + 阿比 + 璐璐卡/艾妮丝 + 电锯螳/汐灵偶",
    dpsTierNote: "BV1gBCgzgECG 拉表上限榜首级「打桩真神」（直伤破韧理论峰值 700 万+）：极度依赖阿比/法兰塔极速破除白条后吃满乘胜追击打蓄力投枪爆发。",
    teammates: [
      {
        characterId: "107003",
        name: "阿比",
        slotRole: "破势核心 · 直伤铁三角",
        synergyReason: "夏儿最优破韧搭档，最快速度击穿 Boss 白色架势条打开全额破防易伤窗口。",
        kiboLoadout: teammatePets("107003"),
      },
      {
        characterId: "108002",
        name: "璐璐卡",
        slotRole: "赋予拐 · 减防双暴",
        synergyReason: "全队减防与双暴拐直接将夏儿投枪伤害拉至上限；平民可用艾妮丝替代。",
        kiboLoadout: teammatePets("108002"),
      },
      {
        characterId: "112002",
        name: "艾妮丝",
        slotRole: "重击奶辅 · 高性价比备选",
        synergyReason: "无璐璐卡时的最优四星平替，同时提供重击增幅、治疗与光印记。",
        kiboLoadout: teammatePets("112002"),
      },
    ],
  },
  {
    id: "101014",
    name: "兰香子",
    rarity: 5,
    elements: ["冰", "暗"],
    role: "增幅",
    damageType: "增幅辅助",
    summary: "强力全队增幅辅助，木棺伤害与全队攻击加成严格按自身面板攻击力比例继承。",
    mechanismNote: "全队增伤吃兰香子【基础攻击力+百分比攻击】，无需强求双暴，把攻击力堆到极致收益最高。",
    ...loadout("101014"),
    kiboStatPriority: "攻击力%（极优先） ＞ 充能效率 ＞ 生命/防御防暴毙",
    kiboFactorPriority: "奇波因子：大力士（全队/自身攻击）+ 洞察力 + 生存词条",
    materials: {
      elementCrystal: "冰属性 / 暗属性微粒与结晶",
      bossMaterialSource: "严寒之屏相关首领与突破材料本",
      sigilDomain: "千锤百炼灵粹副本 + 尤尼（银币）",
      currencyNote: "只升核心增伤技能与高攻击灵子，无需抢主C暴击散件",
    },
    teamExample: "直伤/超限主C + 兰香子 + 璐璐卡/艾妮丝",
    dpsTierNote: "BV1gBCgzgECG 与 NGA 拉表中出场率极高的通用攻击乘区大拐：自身仅需极限堆攻击力即可让红宝石、佩佩、末音等主C 伤害大幅跃升。",
    teammates: [
      {
        characterId: "103002",
        name: "红宝石",
        slotRole: "直伤主C · 吃满攻击拐",
        synergyReason: "高频射击直伤极吃兰香子全队攻击力按比例增益（亦适配佩佩、夏儿、末音）。",
        kiboLoadout: teammatePets("103002"),
      },
      {
        characterId: "112001",
        name: "姬瑟贝露",
        slotRole: "破坏破势 · 暗雷破韧手",
        synergyReason: "快速击破首领白条打开乘胜追击窗口，与兰香子暗系顺畅协同。",
        kiboLoadout: teammatePets("112001"),
      },
      {
        characterId: "108002",
        name: "璐璐卡",
        slotRole: "减防赋予 · 乘区互补",
        synergyReason: "负责减防、双暴与续航，与兰香子的纯攻击力区完全乘法叠乘不稀释。",
        kiboLoadout: teammatePets("108002"),
      },
    ],
  },
  {
    id: "101008",
    name: "佩佩",
    rarity: 5,
    elements: ["地", "光"],
    role: "猛攻",
    damageType: "直伤爆发",
    summary: "BV1gBCgzgECG 重点评测的高性价比平民直伤主C（「小小侠客养成记」免费送本体+专武），带盾且强化重击爆发扎实。",
    mechanismNote: "吃满传统直伤双暴与攻击区，自带护盾容错率极高；在直伤36队对比中对平民最友好。",
    ...loadout("101008"),
    kiboStatPriority: "暴击率 / 暴击伤害 ＞ 攻击力% ＞ 护盾与生命%",
    kiboFactorPriority: "奇波因子：超凡 + 幸运（双暴）+ 大力士（攻击力）",
    materials: {
      elementCrystal: "地属性 / 光属性微粒与结晶",
      bossMaterialSource: "委托-厚岩之盾及地系大世界首领",
      sigilDomain: "千锤百炼灵粹副本 + 尤尼（银币）",
      currencyNote: "配合活动送的「修行中」可零抽数成本快速成形一队",
    },
    teamExample: "佩佩 + 阿比/法兰塔 + 璐璐卡/艾妮丝 + 燎焰炽龙/穿甲蜥",
    dpsTierNote: "BV1gBCgzgECG 平民最友好直伤 36 队核心（「佩天帝」竞速表现亮眼）：靠破势队友击破白条后，阴阳真气强化重击吃满双暴与破韧易伤。",
    teammates: [
      {
        characterId: "107003",
        name: "阿比",
        slotRole: "破势核心 · 速破白条",
        synergyReason: "高效率削减首领韧性条帮佩佩创造完整重击爆发窗口（亦可用法兰塔）。",
        kiboLoadout: teammatePets("107003"),
      },
      {
        characterId: "108002",
        name: "璐璐卡",
        slotRole: "减防双暴 · 顶配赋予位",
        synergyReason: "减防 + 双暴全面放大佩佩直伤倍率；平民可无缝换艾妮丝或芃芃。",
        kiboLoadout: teammatePets("108002"),
      },
      {
        characterId: "101007",
        name: "芃芃",
        slotRole: "平民地拐 · 低金专辅",
        synergyReason: "双倍供给地属性球并附带护盾保护，零抽五星辅助即可快速成形。",
        kiboLoadout: teammatePets("101007"),
      },
    ],
  },
  {
    id: "108002",
    name: "璐璐卡",
    rarity: 5,
    elements: ["水", "木"],
    role: "赋予",
    damageType: "生存赋予",
    summary: "直伤队铁三角的核心五星辅助/奶妈，提供全队减防、双暴增幅与高额续航，拉表出场率极高。",
    mechanismNote: "既要保证全队生存续航，又要稳定续上减防与双暴 buff；后排切位奇波注意补生命/防御防暴毙。",
    ...loadout("108002"),
    popularity: 12,
    kiboStatPriority: "生命值% ＞ 治疗加成 ＞ 充能效率 ＞ 减伤",
    kiboFactorPriority: "奇波因子：坚韧/生命防御系词条 + 充能回转词条",
    materials: {
      elementCrystal: "水属性 / 木属性微粒与结晶",
      bossMaterialSource: "常青之庇 / 严寒之屏首领素材",
      sigilDomain: "千锤百炼灵粹副本 + 尤尼（银币）",
      currencyNote: "辅助练度保持与大世界/周本同步即可，先拉满减防/治疗技能",
    },
    teamExample: "夏儿/红宝石/佩佩 + 阿比 + 璐璐卡",
    dpsTierNote: "直伤 36 队使用率稳居前列的全能生存/减防/双暴赋予核心；切入释放完减防与双暴 buff 后立刻切回破势或主C，奇波以团队光环与补球为主。",
    teammates: [
      {
        characterId: "109002",
        name: "夏儿",
        slotRole: "直伤主C · 破防期收割",
        synergyReason: "与璐璐卡、阿比组成标准水木直伤铁三角，吃满减防双暴打出天价投枪爆发（亦配红宝石/佩佩）。",
        kiboLoadout: teammatePets("109002"),
      },
      {
        characterId: "107003",
        name: "阿比",
        slotRole: "破势搭档 · 击倒启动器",
        synergyReason: "极速击破白条激活直伤队伍最核心的「破韧易伤 + 乘胜追击」双乘区。",
        kiboLoadout: teammatePets("107003"),
      },
    ],
  },
  {
    id: "112001",
    name: "姬瑟贝露",
    rarity: 5,
    elements: ["雷", "暗"],
    role: "破坏",
    damageType: "破势直伤",
    summary: "巨斧雷暗破势专家，高额削减精英与首领架势条，是直伤队快速击倒 Boss 的关键拼图。",
    mechanismNote: "直伤队伍输出峰值高度绑定「破架势」状态，姬瑟贝露的削韧速度直接决定全队输出轴长短。",
    ...loadout("112001"),
    kiboStatPriority: "破势效率 ＞ 暴击 / 暴伤 ＞ 攻击力%",
    kiboFactorPriority: "奇波因子：破韧/超凡 + 幸运 + 攻击穿透",
    materials: {
      elementCrystal: "雷属性 / 暗属性微粒与结晶",
      bossMaterialSource: "委托-苍雷之卫及危机讨伐素材",
      sigilDomain: "千锤百炼灵粹副本 + 尤尼（银币）",
      currencyNote: "重点升级高削韧主动技与星携破防技能",
    },
    teamExample: "末音/红宝石 + 姬瑟贝露 + 兰香子",
    dpsTierNote: "高效率巨斧破势手：在直伤 36 队与雷暗阵容中承担 1 号位开轴击倒职责，白条一破即切换主C 打满窗口伤害。",
    teammates: [
      {
        characterId: "109001",
        name: "末音",
        slotRole: "雷暗主C · 破防期输出",
        synergyReason: "同属雷/暗双属性共鸣，趁姬瑟贝露击倒 Boss 后直接倾泻双剑爆发（也可辅助红宝石）。",
        kiboLoadout: teammatePets("109001"),
      },
      {
        characterId: "101014",
        name: "兰香子",
        slotRole: "全队增幅 · 暗系共鸣",
        synergyReason: "提供稀缺全队攻击加成并顺滑维持暗元素循环。",
        kiboLoadout: teammatePets("101014"),
      },
    ],
  },
  {
    id: "111001",
    name: "法兰塔",
    rarity: 5,
    elements: ["风"],
    role: "破坏",
    damageType: "破势直伤",
    summary: "风系长枪持续输出兼破势位，靠普攻追击与消耗印记叠满「扬翼」暴伤层数。",
    mechanismNote: "连招与追击吃暴击/暴伤直伤乘区，同时依赖风球保持「扬翼」常驻。",
    ...loadout("111001"),
    kiboStatPriority: "暴击率 ＞ 暴击伤害 ＞ 攻击力% ＞ 破势效率",
    kiboFactorPriority: "奇波因子：超凡 + 幸运 + 大力士",
    materials: {
      elementCrystal: "风属性微粒与结晶",
      bossMaterialSource: "烈炎之佑 / 苍雷之卫首领材料",
      sigilDomain: "千锤百炼灵粹副本 + 尤尼（银币）",
      currencyNote: "兼顾副C与破势功能，适合融入风光或混伤直伤队",
    },
    teamExample: "红宝石/夏儿/涂山小玉 + 法兰塔 + 兰香子/枫糖",
    dpsTierNote: "BV1gBCgzgECG 多套直伤 36 队配表常客：兼顾破韧与速切脱手技能衔接，大招动画期间可速切主C 同步叠加「扬翼」收益。",
    teammates: [
      {
        characterId: "103002",
        name: "红宝石",
        slotRole: "直伤主C · 速切接力",
        synergyReason: "利用法兰塔快速削韧并切出红宝石打出破防期间满额火直伤（也可配合夏儿/佩佩）。",
        kiboLoadout: teammatePets("103002"),
      },
      {
        characterId: "101014",
        name: "兰香子",
        slotRole: "攻击增幅 · 团队拐",
        synergyReason: "同时给主C 与长枪追击副C 提供高额全队攻击加成。",
        kiboLoadout: teammatePets("101014"),
      },
    ],
  },
  {
    id: "107003",
    name: "阿比",
    rarity: 5,
    elements: ["水", "木"],
    role: "破坏",
    damageType: "破势直伤",
    summary: "直伤 36 队最常见泛用破韧搭档（夏儿+阿比+璐璐卡铁三角），清白条效率极高且护盾期压制极稳。",
    mechanismNote: "配合夏儿/佩佩时，阿比负责第一时间击破 Boss 架势白条，让主C 吃到满额破防爆发增伤。",
    ...loadout("107003"),
    popularity: 11,
    kiboStatPriority: "破势效率 ＞ 暴击 / 攻击力% ＞ 生命值%",
    kiboFactorPriority: "奇波因子：破韧/防御生命容错 + 攻击系词条",
    materials: {
      elementCrystal: "水属性 / 木属性微粒与结晶",
      bossMaterialSource: "常青之庇相关首领掉落",
      sigilDomain: "千锤百炼灵粹副本 + 尤尼（银币）",
      currencyNote: "破势手前期升级至 60 级解锁关键被动即可高效打工",
    },
    teamExample: "夏儿/佩佩 + 阿比 + 璐璐卡",
    dpsTierNote: "直伤 36 队最标准破韧位（夏阿璐 / 佩阿璐）：自带高削韧与护盾压制力，自身只堆破势效率与生存，奇波重点背团队增益型或属性产球型。",
    teammates: [
      {
        characterId: "109002",
        name: "夏儿",
        slotRole: "核心主C · 破韧窗口收割",
        synergyReason: "阿比破防瞬间交出满蓄投枪，享受乘胜追击乘区打出全游最高单轮爆发之一。",
        kiboLoadout: teammatePets("109002"),
      },
      {
        characterId: "108002",
        name: "璐璐卡",
        slotRole: "赋予辅助 · 减防双暴",
        synergyReason: "与阿比同属水木体系，提供减防、双暴 buff 及团队高额续航。",
        kiboLoadout: teammatePets("108002"),
      },
    ],
  },
  {
    id: "107002",
    name: "米砂",
    rarity: 5,
    elements: ["风", "木"],
    role: "增幅",
    damageType: "增幅辅助",
    summary: "团队润滑型风木功能增幅位，提供属性覆盖、印记衔接与流畅技能轮转。",
    mechanismNote: "优先保证自身充能循环与辅助覆盖率，可无缝替代或补位小玉/风系队。",
    ...loadout("107002"),
    popularity: 13,
    kiboStatPriority: "充能效率 ＞ 攻击力% / 生命值%",
    kiboFactorPriority: "奇波因子：洞察力（充能/辅助）+ 生存词条",
    materials: {
      elementCrystal: "风属性 / 木属性微粒与结晶",
      bossMaterialSource: "常青之庇 / 苍雷之卫首领掉落",
      sigilDomain: "千锤百炼灵粹副本 + 尤尼（银币）",
      currencyNote: "辅助角色技能 1~6 级性价比最高，避免早期溢投银币",
    },
    teamExample: "涂山小玉 + 米砂 + 枫糖",
    dpsTierNote: "风木循环润滑型增幅位：负责稳定维持涂山小玉的风印记消耗与团队充能流畅度。",
    teammates: [
      {
        characterId: "101010",
        name: "涂山小玉",
        slotRole: "超限主C · 风光调谐",
        synergyReason: "风木印记高频补给让涂山小玉无需等待印记自然恢复即可连发调谐超限。",
        kiboLoadout: teammatePets("101010"),
      },
      {
        characterId: "199008",
        name: "枫糖",
        slotRole: "光木增幅 · 产光球拼图",
        synergyReason: "枫糖产光球 + 米砂产风球构成最顺滑的平民风光超限双辅助。",
        kiboLoadout: teammatePets("199008"),
      },
    ],
  },
  {
    id: "112002",
    name: "艾妮丝",
    rarity: 4,
    elements: ["光", "地"],
    role: "赋予",
    damageType: "生存赋予",
    summary: "预约里程碑赠送的高人气生存赋予角色，兼顾瞬抬/持续治疗、重击增益与光地刻印。",
    mechanismNote: "佩佩、夏儿等重击/直伤队性价比极高的四星奶辅，低练度即可提供重击增幅与光印记。",
    ...loadout("112002"),
    kiboStatPriority: "生命值% / 治疗加成 ＞ 充能效率",
    kiboFactorPriority: "奇波因子：生存耐力系词条 + 充能/辅助词条",
    materials: {
      elementCrystal: "光属性 / 地属性微粒与结晶",
      bossMaterialSource: "严寒之屏 / 厚岩之盾首领材料",
      sigilDomain: "千锤百炼灵粹副本 + 尤尼（银币）",
      currencyNote: "四星养成突破消耗更低，开荒期必练的万能生存位",
    },
    teamExample: "夏儿/佩佩 + 阿比/芃芃 + 艾妮丝",
    dpsTierNote: "直伤 36 队最亲民的四星赋予奶辅：提供治疗、重击增伤与光系印记，在佩佩、夏儿队伍中表现接近甚至可平替部分五星辅助。",
    teammates: [
      {
        characterId: "101008",
        name: "佩佩",
        slotRole: "直伤主C · 重击收益最大化",
        synergyReason: "艾妮丝自带重击增益 + 光属性印记，极度契合佩佩强化重击爆发轴（亦可配夏儿）。",
        kiboLoadout: teammatePets("101008"),
      },
      {
        characterId: "107003",
        name: "阿比",
        slotRole: "破势核心 · 速破白条",
        synergyReason: "打穿首领架势条给主C 制造安全爆发环境（地系可用芃芃替补）。",
        kiboLoadout: teammatePets("107003"),
      },
    ],
  },
  {
    id: "199008",
    name: "枫糖",
    rarity: 4,
    elements: ["光", "木"],
    role: "增幅",
    damageType: "增幅辅助",
    summary: "开服极强力四星增幅拐，通过星响/星极快速产出光系印记，为涂山小玉等主C 充能增伤。",
    mechanismNote: "风光超限队最核心的产光球辅助，对自身输出面板要求低，优先堆充能与保命。",
    ...loadout("199008"),
    popularity: 4,
    kiboStatPriority: "充能效率 ＞ 生命值% ＞ 攻击力%",
    kiboFactorPriority: "奇波因子：辅助产球/充能 + 生命防御防暴毙",
    materials: {
      elementCrystal: "光属性 / 木属性微粒与结晶",
      bossMaterialSource: "常青之庇 / 日月之捍对应材料",
      sigilDomain: "千锤百炼灵粹副本 + 尤尼（银币）",
      currencyNote: "仅靠核心辅助被动即可上岗，开荒资源投入回报极高",
    },
    teamExample: "涂山小玉 + 枫糖 + 星临者/兰香子",
    dpsTierNote: "风光超限队不可或缺的产光球增幅引擎：投入很少资源即可通过星响/星极高效产光印记并为全队充能。",
    teammates: [
      {
        characterId: "101010",
        name: "涂山小玉",
        slotRole: "核心主C · 风光超限爆发",
        synergyReason: "高度依赖枫糖高频生成光印记，从而在清杂与对单轮次中不断触发超限调谐。",
        kiboLoadout: teammatePets("101010"),
      },
      {
        characterId: "199001",
        name: "星临者",
        slotRole: "复制拼图 · 补风球/防穿",
        synergyReason: "主线必得主角，复制风/光印记并给全队补一层稀有防御穿透（也可换兰香子或米砂）。",
        kiboLoadout: teammatePets("199001"),
      },
    ],
  },
  {
    id: "101003",
    name: "寒悠悠",
    rarity: 4,
    elements: ["火", "冰"],
    role: "增幅",
    damageType: "增幅辅助",
    summary: "红宝石火系阵容的黄金四星供火副C，稳定提供火元素印记覆盖与衔接。",
    mechanismNote: "主要负责供火球与挂状态，穿高充能/火伤散搭即可稳定辅助红宝石。",
    ...loadout("101003"),
    kiboStatPriority: "充能效率 ＞ 攻击力% ＞ 暴击率",
    kiboFactorPriority: "奇波因子：火系产球/辅助 + 攻击暴击",
    materials: {
      elementCrystal: "火属性 / 冰属性微粒与结晶",
      bossMaterialSource: "烈炎之佑 / 严寒之屏材料",
      sigilDomain: "千锤百炼灵粹副本 + 尤尼（银币）",
      currencyNote: "供火工具人升至 50~60 级解锁技能链即可流畅循环",
    },
    teamExample: "红宝石 + 寒悠悠 + 璐璐卡/艾妮丝",
    dpsTierNote: "火队专精供火工具人：在红宝石缺少火印记衔接时，寒悠悠配合火灵仔能彻底解决断球卡手问题。",
    teammates: [
      {
        characterId: "103002",
        name: "红宝石",
        slotRole: "火系主C · 红温爆发",
        synergyReason: "寒悠悠持续供火让红宝石稳步叠满红温弹仓打出高频强化直伤。",
        kiboLoadout: teammatePets("103002"),
      },
      {
        characterId: "108002",
        name: "璐璐卡",
        slotRole: "减防赋能 · 生存拐",
        synergyReason: "兼顾减防增伤与团队治疗护盾（开荒可用艾妮丝平替）。",
        kiboLoadout: teammatePets("108002"),
      },
    ],
  },
  {
    id: "101007",
    name: "芃芃",
    rarity: 4,
    elements: ["地"],
    role: "增幅",
    damageType: "增幅辅助",
    summary: "地系队伍专精挂印记辅佐手，大幅缩短佩佩攒双地印记打强化重击的间隔。",
    mechanismNote: "主打地印记补给与团队护盾续航，优先充能与生命防御。",
    ...loadout("101007"),
    kiboStatPriority: "生命值% / 充能效率 ＞ 攻击力%",
    kiboFactorPriority: "奇波因子：护盾/生存 + 产球回转",
    materials: {
      elementCrystal: "地属性微粒与结晶",
      bossMaterialSource: "厚岩之盾首领材料",
      sigilDomain: "千锤百炼灵粹副本 + 尤尼（银币）",
      currencyNote: "前期投入较少尤尼即可成型佩佩地系体系",
    },
    teamExample: "佩佩 + 芃芃 + 艾妮丝",
    dpsTierNote: "地光平民队标准副手：专为缺少五星破势/增幅手的新手提供大量地印记球与安全护盾。",
    teammates: [
      {
        characterId: "101008",
        name: "佩佩",
        slotRole: "核心主C · 免费赠送",
        synergyReason: "佩佩重击极吃双地印记与护盾安全环境，芃芃能低成本直接解决。",
        kiboLoadout: teammatePets("101008"),
      },
      {
        characterId: "112002",
        name: "艾妮丝",
        slotRole: "生存赋予 · 重击加伤",
        synergyReason: "预约必送四星奶妈，同时补充佩佩另一半所需的光印记。",
        kiboLoadout: teammatePets("112002"),
      },
    ],
  },
  {
    id: "107001",
    name: "西芙莉雅",
    rarity: 4,
    elements: ["风"],
    role: "猛攻",
    damageType: "直伤爆发",
    summary: "四星风系开荒输出位，机制干脆利落，可在未抽到五星主C 时作前期风队主力。",
    mechanismNote: "前期可直接用高双暴散搭或「出征者的决意」，后期装备无损拆给五星主力。",
    ...loadout("107001"),
    kiboStatPriority: "暴击率 ＞ 暴击伤害 ＞ 攻击力% ＞ 风属性伤害",
    kiboFactorPriority: "奇波因子：超凡 + 幸运 + 大力士",
    materials: {
      elementCrystal: "风属性微粒与结晶",
      bossMaterialSource: "苍雷之卫 / 常青之庇材料",
      sigilDomain: "千锤百炼灵粹副本 + 尤尼（银币）",
      currencyNote: "开荒期装备可后续无损拆给五星风C 使用",
    },
    teamExample: "西芙莉雅 + 枫糖 + 艾妮丝",
    dpsTierNote: "开荒过渡风系主C：在未抽出涂山小玉前承担主力推图职责，装备日后可无损拆给五星风C。",
    teammates: [
      {
        characterId: "199008",
        name: "枫糖",
        slotRole: "增幅辅助 · 产球充能",
        synergyReason: "提供稳定的光木共鸣增幅与团队充能节奏。",
        kiboLoadout: teammatePets("199008"),
      },
      {
        characterId: "112002",
        name: "艾妮丝",
        slotRole: "生存赋予 · 治疗护航",
        synergyReason: "确保开荒越级挑战不暴毙并提供额外重击支持。",
        kiboLoadout: teammatePets("112002"),
      },
    ],
  },
  {
    id: "199003",
    name: "诺诺",
    rarity: 4,
    elements: ["光"],
    role: "增幅",
    damageType: "增幅辅助",
    summary: "登录福利赠送角色，前期开荒大世界解谜与补充团队功能性的顺滑伙伴。",
    mechanismNote: "前期缺人手时作光印记与功能过渡，中后期资源让位给核心卡池角色。",
    ...loadout("199003"),
    kiboStatPriority: "攻击力% / 生命值%",
    kiboFactorPriority: "奇波因子：前期泛用过渡（攻击/生存即可）",
    materials: {
      elementCrystal: "光属性微粒与结晶",
      bossMaterialSource: "大世界常驻首领素材",
      sigilDomain: "千锤百炼灵粹副本 + 尤尼（银币）",
      currencyNote: "前期不建议突破过高，优先留给核心主C",
    },
    teamExample: "前期过渡：佩佩/诺诺 + 星临者 + 艾妮丝",
    dpsTierNote: "前期赠送的泛用光系速切/拼图角色：在帕米/直伤开荒过渡队中利用快速切人补光印记与脱手技能。",
    teammates: [
      {
        characterId: "101008",
        name: "佩佩",
        slotRole: "主力主C · 帕米体系",
        synergyReason: "同为高性价比开服赠送/常驻核心，诺诺帮佩佩补光印记并在大招空窗期速切。",
        kiboLoadout: teammatePets("101008"),
      },
      {
        characterId: "112002",
        name: "艾妮丝",
        slotRole: "生存赋予 · 光系共鸣",
        synergyReason: "构成安全稳定的开荒光系治疗保障。",
        kiboLoadout: teammatePets("112002"),
      },
    ],
  },
  {
    id: "102001",
    name: "莉莉",
    rarity: 4,
    elements: ["水"],
    role: "猛攻",
    damageType: "直伤爆发",
    summary: "水属性四星输出手，兼顾开荒水环境破盾与常规水元素直伤。",
    mechanismNote: "可作水系副C 与超限队水球补位，堆双暴与水伤散件即可。",
    ...loadout("102001"),
    kiboStatPriority: "暴击率 / 暴伤 ＞ 攻击力% ＞ 水伤",
    kiboFactorPriority: "奇波因子：超凡 + 幸运 + 大力士",
    materials: {
      elementCrystal: "水属性微粒与结晶",
      bossMaterialSource: "水系大世界首领素材",
      sigilDomain: "千锤百炼灵粹副本 + 尤尼（银币）",
      currencyNote: "可作副C 或水系破盾补位使用",
    },
    teamExample: "夏儿 + 莉莉 + 艾妮丝",
    dpsTierNote: "水系四星副C/破盾补位：在缺乏阿比或对抗重水弱敌人时协助夏儿补充水球与破盾。",
    teammates: [
      {
        characterId: "109002",
        name: "夏儿",
        slotRole: "水光主C · 爆发收割",
        synergyReason: "同水系产球联动，帮夏儿更快攒够印记打出重击投枪。",
        kiboLoadout: teammatePets("109002"),
      },
      {
        characterId: "112002",
        name: "艾妮丝",
        slotRole: "赋予奶辅 · 补光印记",
        synergyReason: "提供治疗与光属性印记，让水系纯队补齐水/光双触发。",
        kiboLoadout: teammatePets("112002"),
      },
    ],
  },
  {
    id: "108001",
    name: "忒拉拉",
    rarity: 4,
    elements: ["火", "风"],
    role: "猛攻",
    damageType: "直伤爆发",
    summary: "开荒火风属性近战输出/过渡C，技能衔接顺畅。",
    mechanismNote: "常规直伤输出模型，前期主C 未齐时作为近战主力过渡。",
    ...loadout("108001"),
    kiboStatPriority: "暴击率 / 暴伤 ＞ 攻击力%",
    kiboFactorPriority: "奇波因子：超凡 + 大力士",
    materials: {
      elementCrystal: "火属性 / 风属性微粒",
      bossMaterialSource: "烈炎之佑材料",
      sigilDomain: "千锤炼灵粹副本 + 尤尼（银币）",
      currencyNote: "主C 未齐前作前期开荒主战角色",
    },
    teamExample: "忒拉拉 + 寒悠悠 + 艾妮丝",
    dpsTierNote: "前期近战开荒过渡位：适合尚未拥有红宝石时先套用火风基础体系推图，后续火系套装直接转给红宝石。",
    teammates: [
      {
        characterId: "101003",
        name: "寒悠悠",
        slotRole: "供火增幅 · 产球工具人",
        synergyReason: "提供火球衔接与基础增益，开荒后期还可直接保留给红宝石使用。",
        kiboLoadout: teammatePets("101003"),
      },
      {
        characterId: "112002",
        name: "艾妮丝",
        slotRole: "生存赋予 · 续航兜底",
        synergyReason: "近战开荒极需治疗续航与抗打断容错。",
        kiboLoadout: teammatePets("112002"),
      },
    ],
  },
  {
    id: "108003",
    name: "米蒂",
    rarity: 4,
    elements: ["雷"],
    role: "破坏",
    damageType: "破势直伤",
    summary: "雷系破势工具人，低练度即可帮助队伍击破带雷弱点的高护盾敌人。",
    mechanismNote: "只负责快速打掉雷弱点白条，技能优先点破势主技能即可。",
    ...loadout("108003"),
    kiboStatPriority: "破势效率 ＞ 攻击力%",
    kiboFactorPriority: "奇波因子：破韧/电击协同",
    materials: {
      elementCrystal: "雷属性微粒",
      bossMaterialSource: "苍雷之卫材料",
      sigilDomain: "千锤百炼灵粹副本 + 尤尼（银币）",
      currencyNote: "按需培养破韧能力即可，省下尤尼给主C",
    },
    teamExample: "末音 + 米蒂 + 璐璐卡",
    dpsTierNote: "低成本雷系破势工具人：专门应对带雷弱点的厚白条精英与首领，无姬瑟贝露时的平民雷破势替补。",
    teammates: [
      {
        characterId: "109001",
        name: "末音",
        slotRole: "雷暗主C · 爆发收割",
        synergyReason: "同雷系共鸣并趁米蒂击破白条后倾泻全部爆发。",
        kiboLoadout: teammatePets("109001"),
      },
      {
        characterId: "108002",
        name: "璐璐卡",
        slotRole: "减防辅助 · 续航保底",
        synergyReason: "提供全队减防与双暴拐，拉高末音输出上限。",
        kiboLoadout: teammatePets("108002"),
      },
    ],
  },
  {
    id: "108005",
    name: "卡塔露",
    rarity: 4,
    elements: ["冰"],
    role: "赋予",
    damageType: "生存赋予",
    summary: "冰属性功能/续航辅助，在冰系或严寒秘境环境下拥有不错的控制与容错贡献。",
    mechanismNote: "冰系容错辅佐手，确保自身存活并及时开出支援技。",
    ...loadout("108005"),
    kiboStatPriority: "生命值% ＞ 充能效率",
    kiboFactorPriority: "奇波因子：生命防御减伤类因子",
    materials: {
      elementCrystal: "冰属性微粒",
      bossMaterialSource: "严寒之屏材料",
      sigilDomain: "千锤百炼灵粹副本 + 尤尼（银币）",
      currencyNote: "保持等级不掉队即可稳定触发辅助效果",
    },
    teamExample: "兰香子 + 卡塔露 + 任意直伤主C",
    dpsTierNote: "冰系环境续航辅佐：擅长在严寒副本与双冰/控场阵容中补充冻结控制与团队回复。",
    teammates: [
      {
        characterId: "101014",
        name: "兰香子",
        slotRole: "冰暗增幅 · 攻击拐",
        synergyReason: "同冰属性协同覆盖并负责全队攻击力乘区增益。",
        kiboLoadout: teammatePets("101014"),
      },
      {
        characterId: "109002",
        name: "夏儿",
        slotRole: "直伤主C · 破冰收割",
        synergyReason: "卡塔露稳定冰控环境大幅提高夏儿蓄力投枪命中率（亦可换红宝石/佩佩）。",
        kiboLoadout: teammatePets("109002"),
      },
    ],
  },
  {
    id: "199001",
    name: "星临者",
    rarity: 4,
    elements: ["光"],
    role: "猛攻",
    damageType: "增幅辅助",
    summary: "玩家主角，经社区机制实测为【T0.5 万能拼图位】——可跨属性复制队友所需元素印记，并提供防御穿透与增伤。",
    mechanismNote: "不抢主C 资源且养成极便宜，在涂山小玉超限队和缺少双C 拼图的直伤队中出场率极高。",
    ...loadout("199001"),
    popularity: 8,
    kiboStatPriority: "充能效率 / 攻击力% ＞ 暴击率",
    kiboFactorPriority: "奇波因子：辅助/防穿词条 + 团队光环词条",
    materials: {
      elementCrystal: "通用主角突破素材（随主线直接获取，极省体力）",
      bossMaterialSource: "主线任务奖励赠送关键晋升资源",
      sigilDomain: "千锤百炼灵粹副本 + 尤尼（银币）",
      currencyNote: "开荒必练保底万金油，培养成本最低且永不亏本",
    },
    teamExample: "涂山小玉/红宝石/夏儿 + 星临者 + 璐璐卡/艾妮丝",
    dpsTierNote: "T0.5 万能零金拼图位（BV1gBCgzgECG 极高频出场）：不抢主C 突破素材且能跨属性复制团队急需的元素印记+防御穿透，几乎可塞进任何一队。",
    teammates: [
      {
        characterId: "101010",
        name: "涂山小玉",
        slotRole: "超限主C · 风光队核心",
        synergyReason: "主角复制风/光印记直接解决小玉调谐印记缺口，成本极低效果拔群。",
        kiboLoadout: teammatePets("101010"),
      },
      {
        characterId: "103002",
        name: "红宝石",
        slotRole: "直伤主C · 万能兼容",
        synergyReason: "主角复制火印记 + 防穿，在无高金辅助时也能让直伤主C 打出极高下限。",
        kiboLoadout: teammatePets("103002"),
      },
      {
        characterId: "108002",
        name: "璐璐卡",
        slotRole: "赋能辅助 · 减防续航",
        synergyReason: "负责减防、双暴与续航（开荒可换艾妮丝或枫糖）。",
        kiboLoadout: teammatePets("108002"),
      },
    ],
  },
  {
    id: "104001",
    name: "源千代",
    rarity: 5,
    elements: ["暗"],
    role: "猛攻",
    damageType: "直伤爆发",
    summary: "暗属性五星爆发主C（星原档案室实装），专属搭档奇波为薄金鬼，毕业武器暗华缭乱 + 专属灵子斩尽妖影。",
    mechanismNote: "高爆发暗属性站场/速切输出，配合藏锋破势 4 件套与暗属性增益奇波放大爆发窗口。",
    ...loadout("104001"),
    kiboStatPriority: "暴击率 / 暴伤 ＞ 攻击力% ＞ 暗属性伤害",
    kiboFactorPriority: "奇波因子：超凡 + 大力士 / 暗增益协同",
    materials: {
      elementCrystal: "暗属性微粒 / 结晶",
      bossMaterialSource: "林间的迷梦（往厄残影·双翼之舞） / 危机讨伐首领突破材料",
      sigilDomain: "千锤百炼灵粹副本 + 尤尼（银币）",
      currencyNote: "数据同步自星原档案室（promilia.wiki）",
    },
    teamExample: "源千代 + 兰香子 + 姬瑟贝露 / 艾妮丝",
    dpsTierNote: "暗系五星爆发主C：配队围绕暗印记/增幅（兰香子）与破势（姬瑟贝露）或生存赋予（艾妮丝）构建。",
    teammates: [
      {
        characterId: "101014",
        name: "兰香子",
        slotRole: "暗冰增幅 · 团队增益",
        synergyReason: "提供暗属性增益与印记衔接，直接拉高源千代爆发上限。",
        kiboLoadout: teammatePets("101014"),
      },
      {
        characterId: "112001",
        name: "姬瑟贝露",
        slotRole: "暗雷破坏 · 快速破势",
        synergyReason: "负责击破高韧性首领护盾，为源千代创造失衡爆发窗口。",
        kiboLoadout: teammatePets("112001"),
      },
      {
        characterId: "112002",
        name: "艾妮丝",
        slotRole: "生存赋予 · 治疗护航",
        synergyReason: "提供稳定治疗与续航容错。",
        kiboLoadout: teammatePets("112002"),
      },
    ],
  },
];

export const ASCENSION_STAGES = [
  { id: "1-40", label: "开荒期（1 → 40 级）", note: "解锁核心星赐，消耗较少尤尼与基础微粒" },
  { id: "40-60", label: "成型期（40 → 60 级）", note: "解锁主力天赋分支，需刷取元素微粒与首次首领突破材料" },
  { id: "60-70", label: "进阶期（60 → 70 级）", note: "尤尼与角色经验需求大幅上升，建议优先供给 1~2 位主C" },
  { id: "70-80+", label: "毕业期（70 → 80+ 级）", note: "高阶结晶 + 危机讨伐首领材料 + 大量尤尼，辅奶可暂缓" },
] as const;
