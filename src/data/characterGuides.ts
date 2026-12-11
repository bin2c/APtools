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
  rarity: 5 | 4;
  iconId?: string;
  note: string;
}

export interface KiboPartnerRecommendation {
  name: string;
  tier: "毕业主推" | "优质替代";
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

const SET_LIBRARY: Record<string, SetDropInfo> = {
  长空协奏: {
    setName: "长空协奏",
    twoPieceEffect: "超限强度 +110",
    fourPieceEffect: "每次消耗印记时，超限伤害提高 7%，持续 15 秒（至多叠加 3 层）",
    domains: [
      "委托-苍雷之卫 Ⅳ / Ⅴ（星云同声、碎星、火华之绽）",
      "委托-常青之庇 Ⅳ / Ⅴ（心之回响、裂隙、翠华响）",
      "家园-锻造铺（自选部件打造）",
    ],
    recommendedStats: "超限强度 / 元素穿透 / 攻击力%（注意：纯超限伤害不吃常规双暴）",
  },
  乘风巡空: {
    setName: "乘风巡空",
    twoPieceEffect: "风属性 / 追击与架势削减收益（前期高效破势散件组合）",
    fourPieceEffect: "强化普攻/追击手感与破韧效率，适合连段与破势输出",
    domains: [
      "委托-烈炎之佑 Ⅳ / Ⅴ",
      "家园-锻造铺（防具/首饰制作）",
    ],
    recommendedStats: "暴击率 / 暴击伤害 / 破势效率 / 攻击力%",
  },
  归律之诗: {
    setName: "归律之诗",
    twoPieceEffect: "超限强度与技能运转增强",
    fourPieceEffect: "兼顾技能回转、超限覆盖与团队节奏稳定性",
    domains: [
      "委托-急炽之御 Ⅳ / Ⅴ",
      "家园-锻造铺",
    ],
    recommendedStats: "攻击力% / 充能效率 / 超限强度",
  },
  星息之光: {
    setName: "星息之光",
    twoPieceEffect: "基础攻击与元素协同收益",
    fourPieceEffect: "适配高爆发直伤与护盾重击体系，稳定提升破韧后爆发窗口伤害",
    domains: [
      "委托-厚岩之盾 Ⅳ / Ⅴ",
      "家园-锻造铺",
    ],
    recommendedStats: "暴击率 / 暴击伤害 / 攻击力%（直伤流词条歪时可优先高双暴散搭）",
  },
  圣辉恩祝: {
    setName: "圣辉恩祝",
    twoPieceEffect: "治疗与光/辅助属性向加成",
    fourPieceEffect: "强化队伍治疗续航、护盾收益与光系印记覆盖能力",
    domains: [
      "委托-严寒之屏 Ⅳ / Ⅴ",
      "家园-锻造铺",
    ],
    recommendedStats: "生命值% / 治疗加成 / 攻击力%（视辅助倍率）",
  },
  古木之谕: {
    setName: "古木之谕",
    twoPieceEffect: "生命 / 木元素辅助与生存增强",
    fourPieceEffect: "提升团队抗压与持久战增益覆盖",
    domains: [
      "委托-苍雷之卫 Ⅳ / Ⅴ",
      "委托-常青之庇 Ⅳ / Ⅴ",
      "委托-日月之捍 Ⅳ / Ⅴ",
    ],
    recommendedStats: "生命值% / 攻击力% / 充能效率",
  },
  出征者的决意: {
    setName: "出征者的决意（昂扬过渡套 / 优质散搭底座）",
    twoPieceEffect: "基础攻击与实战常规伤害加成",
    fourPieceEffect: "前期极易凑齐的开荒通用输出 4 件套；若副词条极佳也可作 2+2 散搭部件",
    domains: [
      "委托-常青之庇 Ⅱ / Ⅲ",
      "委托-苍雷之卫 Ⅱ / Ⅲ",
      "家园-锻造铺",
    ],
    recommendedStats: "暴击率 / 暴击伤害 / 攻击力%",
  },
  藏锋破势: {
    setName: "藏锋破势",
    twoPieceEffect: "暴击率提高 8%",
    fourPieceEffect: "造成暴击伤害时，自身暴击伤害提高 3.5%，持续 15 秒，可叠 10 层。",
    domains: ["委托-苍雷之卫（上装）", "委托-常青之庇（下装）"],
    recommendedStats: "暴击率 / 暴击伤害 / 攻击力%（直伤主 C）",
  },
  愈伤的慈悲: {
    setName: "愈伤的慈悲",
    twoPieceEffect: "治疗加成提高 20%",
    fourPieceEffect: "进行治疗时，受治疗角色攻击力提高 15%，持续 30 秒。",
    domains: ["委托-烈炎之佑（上装）", "委托-厚岩之盾（下装）"],
    recommendedStats: "生命值% / 治疗加成 / 充能效率",
  },
  隙间锐影: {
    setName: "隙间锐影",
    twoPieceEffect: "架势破坏效率提高 15%",
    fourPieceEffect: "星鸣技和重击命中时，使敌方架势被破坏效率提高 35%，持续 30 秒。",
    domains: ["委托-日月之捍（上装）", "委托-长风之护（下装）"],
    recommendedStats: "破韧效率 / 速度 / 效果命中",
  },
  摧锋: {
    setName: "摧锋",
    twoPieceEffect: "架势破坏效率提高 15%",
    fourPieceEffect: "普攻或重击时，全队造成的伤害提高 2.5%，持续 30 秒，可叠 6 层。",
    domains: ["委托-常青之庇（上装）", "委托-苍雷之卫（下装）"],
    recommendedStats: "破韧效率 / 生命值 / 速度",
  },
  行旅磨锋: {
    setName: "行旅磨锋",
    twoPieceEffect: "攻击力提高 10%",
    fourPieceEffect: "施放星鸣技后，全队全属性伤害提高 25%，持续 30 秒。",
    domains: ["委托-丘壑之睡（上装）", "委托-急炽之御（下装）"],
    recommendedStats: "生命值% / 充能效率 / 效果命中（辅助位）",
  },
  陷阵勇志: {
    setName: "陷阵勇志",
    twoPieceEffect: "超限强度提高 120 点",
    fourPieceEffect: "施放星决技后，全队超限伤害提高 20%，持续 30 秒。",
    domains: ["委托-急炽之御（上装）", "委托-丘壑之睡（下装）"],
    recommendedStats: "生命值% / 充能效率 / 超限强度（辅助位）",
  },
};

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
    primarySet: SET_LIBRARY["长空协奏"],
    fallbackSet: SET_LIBRARY["出征者的决意"],
    weapon: {
      name: "云啸风吟",
      rarity: 5,
      note: "风系超限毕业武器；上装星云同声、下装心之回响、戒指琉璃卷云、耳环翠华响，正好长空协奏 4 件套。",
      fallback: "逐风惊岚",
    },
    sigils: [
      { name: "花之舞", rarity: 5, iconId: "10122", note: "毕业灵子：大幅补强超限循环与上限" },
      { name: "折纸寄情", rarity: 4, note: "缺花之舞时的过渡灵子，先保证风/光印记循环" },
    ],
    popularity: 33,
    gearSource: "游侠网 2026-11-26 涂山小玉配队 / BWIKI 装备页；B站配队配装 33 票（最高）",
    kibos: [
      { name: "森彩灵蝶", tier: "毕业主推", reason: "T0 毕业绑定：提供风伤与超限强度加成（需堆至 1500 阈值）+ 聚怪降抗 + 风/光印记" },
      { name: "幻蝶", tier: "优质替代", reason: "大世界必刷闪光个体（小浮蝶/幻蝶），稳定补齐风/光双球" },
      { name: "风灵偶", tier: "优质替代", reason: "零成本过渡风系产球奇波" },
    ],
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
        kiboLoadout: [
          { kiboName: "耶罗达", roleNote: "光系双倍产球补印记，优先保小玉技能轴循环" },
          { kiboName: "绒心布里尼", roleNote: "DPS 拉表高配选择，稳定产出光印记与全队收益" },
        ],
      },
      {
        characterId: "199001",
        name: "星临者",
        slotRole: "功能拼图 · 复制印记/防穿",
        synergyReason: "零额外抽卡成本复制风/光印记并提供防御穿透，也可按卡池替换为米砂。",
        kiboLoadout: [
          { kiboName: "森彩灵蝶", roleNote: "队友位背出第二只灵蝶吃满风伤、降抗与超限增益" },
          { kiboName: "幻蝶", roleNote: "稳定补充风/光双属性印记球" },
        ],
      },
      {
        characterId: "112002",
        name: "艾妮丝",
        slotRole: "生存赋予 · 备选光奶",
        synergyReason: "高压周本或长线环境替代星临者/米砂，兼顾瞬抬续航与光印记覆盖。",
        kiboLoadout: [
          { kiboName: "黄羽阿尔比", roleNote: "光系生存支援与团队压制协同" },
        ],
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
    primarySet: SET_LIBRARY["藏锋破势"],
    fallbackSet: SET_LIBRARY["出征者的决意"],
    weapon: {
      name: "旷野烈阳",
      rarity: 5,
      note: "火系直伤毕业武器，走强化普攻暴击；缺专武用燃铁之响、承启黎明过渡。",
      fallback: "燃铁之响",
    },
    sigils: [
      { name: "月下秘仪", rarity: 5, note: "游侠网推荐毕业灵子：消耗火印记后提升普攻暴击收益；B站有实测认为五星专武灵子只吃 1–2 层，可先用高火伤 3★ 过渡" },
      { name: "恶作剧前奏", rarity: 4, note: "缺月下秘仪时的过渡灵子" },
    ],
    popularity: 18,
    gearSource: "游侠网 2026-11-26 红宝石配队 / BWIKI 装备页；B站配队配装 18 票",
    kibos: [
      { name: "燎焰炽龙", tier: "毕业主推", reason: "T0 火队拉表首选输出奇波：大范围三段高倍技能 + 为搭档提供高额暴率与暴伤" },
      { name: "炎灼角牛", tier: "优质替代", reason: "兼具高倍率火伤协同与架势破韧能力" },
      { name: "焰灵偶", tier: "优质替代", reason: "大世界易刷取的火系供火产球过渡搭档" },
    ],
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
        kiboLoadout: [
          { kiboName: "电锯螳", roleNote: "拉表首选雷系破韧奇波，显著缩短破防爆发等待时间" },
          { kiboName: "迅狼", roleNote: "高机动风向追击补伤害与跑图衔接" },
        ],
      },
      {
        characterId: "101003",
        name: "寒悠悠",
        slotRole: "供火增幅 · 核心辅助",
        synergyReason: "高频挂火与补充火元素印记，确保红宝石红温强化射击流畅运转（顶配爆发轴可换兰香子）。",
        kiboLoadout: [
          { kiboName: "火灵仔", roleNote: "高频供火与快速产球，拉表火系标准搭档" },
          { kiboName: "火灵偶", roleNote: "零门槛稳定产火球过渡" },
        ],
      },
      {
        characterId: "108002",
        name: "璐璐卡",
        slotRole: "赋予辅助 · 减防双暴",
        synergyReason: "提供稀缺全队减防、双暴 buff 与高额治疗（缺璐璐卡时可用艾妮丝下位替代）。",
        kiboLoadout: [
          { kiboName: "大白大黑", roleNote: "直伤 36 队拉表高配：提供暴击/乘区协同收益" },
          { kiboName: "菜鸡", roleNote: "高压生存环境补生命光环与续航" },
        ],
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
    primarySet: SET_LIBRARY["长空协奏"],
    fallbackSet: SET_LIBRARY["乘风巡空"],
    weapon: {
      name: "雷殛",
      rarity: 5,
      note: "雷系超限毕业武器；缺专武用迅霆断岳，前期可用裂空之击。",
      fallback: "迅霆断岳",
    },
    sigils: [
      { name: "厨房的秘密", rarity: 5, note: "毕业灵子：星鸣技后提升超限强度，贴合末音超限循环" },
      { name: "星晚的追忆", rarity: 4, note: "缺厨房的秘密时过渡，攒够 2 枚雷印记再放星鸣技/星决技" },
    ],
    popularity: 12,
    gearSource: "游侠网 2026-11-26 末音配队 + 第一手游网 2026-11-23 / BWIKI 装备页；B站配装 12 票",
    kibos: [
      { name: "电锯螳", tier: "毕业主推", reason: "T0 雷光猛袭毕业奇波：超高连击总倍率 + 挂触电麻痹 + 雷伤/破韧增益" },
      { name: "雷雷云", tier: "优质替代", reason: "大世界Boss级雷伤与产球辅助搭档" },
    ],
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
        kiboLoadout: [
          { kiboName: "雷雷云", roleNote: "大世界首领级雷系协同，与主C 电锯螳错开挂雷产球" },
          { kiboName: "电锯螳", roleNote: "双核堆高雷系破防速率时携带" },
        ],
      },
      {
        characterId: "101014",
        name: "兰香子",
        slotRole: "全队增幅 · 攻击乘区拐",
        synergyReason: "按自身总攻击力高比例提供全队攻击增幅，同时凑齐暗系共鸣。",
        kiboLoadout: [
          { kiboName: "星云伊欧", roleNote: "暗系协同增幅与补充暗属性球" },
          { kiboName: "森彩灵蝶", roleNote: "通用聚怪、降抗与团队面板增强" },
        ],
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
    primarySet: SET_LIBRARY["藏锋破势"],
    fallbackSet: SET_LIBRARY["出征者的决意"],
    weapon: {
      name: "破晓之光",
      rarity: 5,
      note: "光系蓄力重击毕业武器；缺专武用辉光裂痕，前期燃铁之响/承启黎明过渡。",
      fallback: "辉光裂痕",
    },
    sigils: [
      { name: "羽夜的思念", rarity: 5, iconId: "10071", note: "毕业灵子：配合 2 枚水/光印记放大蓄力投枪爆发" },
      { name: "陪伴", rarity: 4, note: "缺羽夜的思念时过渡，先放星鸣技再打蓄力" },
    ],
    popularity: 13,
    gearSource: "游侠网 2026-11-26 夏儿配队 / BWIKI 装备页；B站配队配装 13 票",
    kibos: [
      { name: "电锯螳", tier: "毕业主推", reason: "补足全队破韧速度与高倍协同爆发，助力打出满额破防窗口" },
      { name: "汐灵偶", tier: "优质替代", reason: "水系稳定产球，保障蓄力投枪的水/光印记循环" },
      { name: "水灵偶", tier: "优质替代", reason: "亲民高性价比水系辅助产球" },
    ],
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
        kiboLoadout: [
          { kiboName: "菜鸡", roleNote: "水木系稳定产球并在破韧窗口期提升全队压制" },
          { kiboName: "大白大黑", roleNote: "直伤 36 队极限竞速拉表常带的高倍率协同奇波" },
        ],
      },
      {
        characterId: "108002",
        name: "璐璐卡",
        slotRole: "赋予拐 · 减防双暴",
        synergyReason: "全队减防与双暴拐直接将夏儿投枪伤害拉至上限；平民可用艾妮丝替代。",
        kiboLoadout: [
          { kiboName: "绒心布里尼", roleNote: "稳定产出光属性印记，防止夏儿水/光双印记断球" },
          { kiboName: "汐灵偶", roleNote: "补足水球供应与协同减防" },
        ],
      },
      {
        characterId: "112002",
        name: "艾妮丝",
        slotRole: "重击奶辅 · 高性价比备选",
        synergyReason: "无璐璐卡时的最优四星平替，同时提供重击增幅、治疗与光印记。",
        kiboLoadout: [
          { kiboName: "耶罗达", roleNote: "高频提供光印记球与生存支援" },
        ],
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
    primarySet: SET_LIBRARY["归律之诗"],
    fallbackSet: SET_LIBRARY["圣辉恩祝"],
    sigils: [
      { name: "唤灵", rarity: 5, iconId: "10032", note: "高基础攻击白值与增幅循环" },
      { name: "充能时间", rarity: 5, iconId: "10147", note: "加速大招启动与全队buff覆盖" },
    ],
    kibos: [
      { name: "森彩灵蝶", tier: "毕业主推", reason: "全队攻击力词条增益 + 通用聚怪降抗支持" },
      { name: "星云伊欧", tier: "优质替代", reason: "暗属性协同辅助并补充元素球" },
    ],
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
        kiboLoadout: [
          { kiboName: "燎焰炽龙", roleNote: "主C 必带 T0 火龙，提供高额双暴与三段爆发" },
        ],
      },
      {
        characterId: "112001",
        name: "姬瑟贝露",
        slotRole: "破坏破势 · 暗雷破韧手",
        synergyReason: "快速击破首领白条打开乘胜追击窗口，与兰香子暗系顺畅协同。",
        kiboLoadout: [
          { kiboName: "电锯螳", roleNote: "全队破韧速率最快的选择，辅助抢出破防期" },
        ],
      },
      {
        characterId: "108002",
        name: "璐璐卡",
        slotRole: "减防赋予 · 乘区互补",
        synergyReason: "负责减防、双暴与续航，与兰香子的纯攻击力区完全乘法叠乘不稀释。",
        kiboLoadout: [
          { kiboName: "大白大黑", roleNote: "拉表双暴乘区协同奇波，进一步拔高主C 单轮总伤" },
        ],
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
    primarySet: SET_LIBRARY["星息之光"],
    fallbackSet: SET_LIBRARY["出征者的决意"],
    sigils: [
      { name: "修行中", rarity: 5, iconId: "10021", note: "活动免费满获取专武，养成零沉没成本" },
      { name: "破坏大王", rarity: 5, iconId: "10238", note: "强化重击与破势能力备选" },
    ],
    kibos: [
      { name: "燎焰炽龙", tier: "毕业主推", reason: "顶配直伤队携带补高额暴率暴伤与协同输出" },
      { name: "穿甲蜥", tier: "优质替代", reason: "稳定产出地系印记球，确保强化重击轴不断档" },
      { name: "岩甲蜥", tier: "优质替代", reason: "极易满星培养的地系平民搭档" },
    ],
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
        kiboLoadout: [
          { kiboName: "穿甲蜥", roleNote: "稳定补充地属性印记，确保佩佩强化重击顺滑连发" },
          { kiboName: "大白大黑", roleNote: "极限竞速拉表常带的高倍率协同增益奇波" },
        ],
      },
      {
        characterId: "108002",
        name: "璐璐卡",
        slotRole: "减防双暴 · 顶配赋予位",
        synergyReason: "减防 + 双暴全面放大佩佩直伤倍率；平民可无缝换艾妮丝或芃芃。",
        kiboLoadout: [
          { kiboName: "绒心布里尼", roleNote: "补充佩佩所需光印记与高阶辅助加成" },
          { kiboName: "菜鸡", roleNote: "稳健提升队伍容错与续航能力" },
        ],
      },
      {
        characterId: "101007",
        name: "芃芃",
        slotRole: "平民地拐 · 低金专辅",
        synergyReason: "双倍供给地属性球并附带护盾保护，零抽五星辅助即可快速成形。",
        kiboLoadout: [
          { kiboName: "岩甲蜥", roleNote: "极易满星培养的地系产球协作伙伴" },
        ],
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
    primarySet: SET_LIBRARY["愈伤的慈悲"],
    fallbackSet: SET_LIBRARY["行旅磨锋"],
    sigils: [
      { name: "林间舞会", rarity: 5, iconId: "10240", note: "B站神辅攻略首选：全队暴击/暴伤增益，契合璐璐卡减防+暴击辅助定位" },
      { name: "药草大丰收", rarity: 5, iconId: "10218", note: "平替：星鸣技同时实现治疗与暴伤增益" },
    ],
    popularity: 12,
    gearSource: "B站《公测常驻三大五星神辅全解》/ 游侠网 2026-11-26 夏儿队 / BWIKI；B站配队配装 12 票",
    kibos: [
      { name: "菜鸡", tier: "毕业主推", reason: "提供治疗/生命百分比与木系生存光环" },
      { name: "水灵仔", tier: "优质替代", reason: "协助水系产球与团队回复衔接" },
    ],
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
        kiboLoadout: [
          { kiboName: "电锯螳", roleNote: "主C 携带补破防效率与高额倍率协同" },
          { kiboName: "燎焰炽龙", roleNote: "红宝石/佩佩作主C 时的拉表首选毕业火龙" },
        ],
      },
      {
        characterId: "107003",
        name: "阿比",
        slotRole: "破势搭档 · 击倒启动器",
        synergyReason: "极速击破白条激活直伤队伍最核心的「破韧易伤 + 乘胜追击」双乘区。",
        kiboLoadout: [
          { kiboName: "大白大黑", roleNote: "拉表高配增伤协同；或换水灵偶补充水印记" },
        ],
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
    primarySet: SET_LIBRARY["乘风巡空"],
    fallbackSet: SET_LIBRARY["出征者的决意"],
    sigils: [
      { name: "破坏大王", rarity: 5, iconId: "10238", note: "专为破势手打造的五星高架势伤害灵子" },
      { name: "彻底清理！", rarity: 5, iconId: "10255", note: "重武器破盾泛用备选" },
    ],
    kibos: [
      { name: "电锯螳", tier: "毕业主推", reason: "大幅强化雷暗破韧效率并打满协同输出" },
      { name: "雷雷云", tier: "优质替代", reason: "大世界易刷雷系产球协同搭档" },
    ],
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
        kiboLoadout: [
          { kiboName: "电锯螳", roleNote: "主C 配毕业电锯螳打满雷系高倍率连斩" },
          { kiboName: "燎焰炽龙", roleNote: "红宝石当主C 时标配火龙吃高双暴加成" },
        ],
      },
      {
        characterId: "101014",
        name: "兰香子",
        slotRole: "全队增幅 · 暗系共鸣",
        synergyReason: "提供稀缺全队攻击加成并顺滑维持暗元素循环。",
        kiboLoadout: [
          { kiboName: "星云伊欧", roleNote: "补足暗属性印记并兼顾协同补伤" },
        ],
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
    primarySet: SET_LIBRARY["乘风巡空"],
    fallbackSet: SET_LIBRARY["长空协奏"],
    sigils: [
      { name: "碧空之下", rarity: 5, iconId: "10076", note: "风系追击暴伤五星契合之选" },
      { name: "林间舞会", rarity: 5, iconId: "10240", note: "风伤长枪泛用备选" },
    ],
    kibos: [
      { name: "森彩灵蝶", tier: "毕业主推", reason: "产出风球并兼顾降抗聚怪" },
      { name: "迅狼", tier: "优质替代", reason: "风系追击输出型高机动搭档" },
    ],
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
        kiboLoadout: [
          { kiboName: "燎焰炽龙", roleNote: "提供暴击率、暴击伤害与爆发火伤协同" },
        ],
      },
      {
        characterId: "101014",
        name: "兰香子",
        slotRole: "攻击增幅 · 团队拐",
        synergyReason: "同时给主C 与长枪追击副C 提供高额全队攻击加成。",
        kiboLoadout: [
          { kiboName: "大白大黑", roleNote: "拉表双暴与协同攻击增益" },
          { kiboName: "森彩灵蝶", roleNote: "搭配小玉超限体系时补充风伤与降抗" },
        ],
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
    primarySet: SET_LIBRARY["隙间锐影"],
    fallbackSet: SET_LIBRARY["摧锋"],
    sigils: [
      { name: "洪流之怒", rarity: 5, note: "毕业灵子：直接提升破韧效率，破韧手核心" },
      { name: "可以吃吗", rarity: 4, note: "未凑齐隙间锐影时的过渡灵子" },
    ],
    popularity: 11,
    gearSource: "游侠网 2026-11-26 夏儿队 / BWIKI 装备页；B站配队配装 11 票；武器暂无可靠来源，标待确认",
    kibos: [
      { name: "菜鸡", tier: "毕业主推", reason: "木水相辅产出印记并增强团队压制" },
      { name: "水灵偶", tier: "优质替代", reason: "水系高频辅助破防" },
    ],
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
        kiboLoadout: [
          { kiboName: "电锯螳", roleNote: "主C 高倍率协同与破韧加速度" },
          { kiboName: "汐灵偶", roleNote: "稳定补充水球确保夏儿蓄力不断档" },
        ],
      },
      {
        characterId: "108002",
        name: "璐璐卡",
        slotRole: "赋予辅助 · 减防双暴",
        synergyReason: "与阿比同属水木体系，提供减防、双暴 buff 及团队高额续航。",
        kiboLoadout: [
          { kiboName: "绒心布里尼", roleNote: "补光印记服务夏儿/佩佩双属性需求" },
          { kiboName: "菜鸡", roleNote: "木系生命/治疗续航光环" },
        ],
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
    primarySet: SET_LIBRARY["愈伤的慈悲"],
    fallbackSet: SET_LIBRARY["行旅磨锋"],
    sigils: [
      { name: "新生", rarity: 5, iconId: "10146", note: "专武灵子：消耗木/风印记后接重击触发，兼顾治疗与增益" },
      { name: "林间舞会", rarity: 5, iconId: "10240", note: "平替：群体暴击增益；也可用「暗中观察」过渡" },
    ],
    popularity: 13,
    gearSource: "B站《公测常驻三大五星神辅全解》/ 游侠网 2026-11-26 末音队 / BWIKI；B站配队配装 13 票",
    kibos: [
      { name: "幻蝶", tier: "毕业主推", reason: "补充风系印记球并契合风伤队伍" },
      { name: "蒜鸟", tier: "优质替代", reason: "木系均衡辅助与异常覆盖" },
    ],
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
        kiboLoadout: [
          { kiboName: "森彩灵蝶", roleNote: "主C 绑定 1500 超限阈值核心灵蝶" },
        ],
      },
      {
        characterId: "199008",
        name: "枫糖",
        slotRole: "光木增幅 · 产光球拼图",
        synergyReason: "枫糖产光球 + 米砂产风球构成最顺滑的平民风光超限双辅助。",
        kiboLoadout: [
          { kiboName: "耶罗达", roleNote: "稳定双倍提供光印记球" },
        ],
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
    primarySet: SET_LIBRARY["圣辉恩祝"],
    fallbackSet: SET_LIBRARY["星息之光"],
    sigils: [
      { name: "月下秘仪", rarity: 5, iconId: "10154", note: "增强光系治疗与护盾循环" },
      { name: "利箭锋芒", rarity: 5, iconId: "10221", note: "兼顾团队辅助收益的泛用备选" },
    ],
    kibos: [
      { name: "耶罗达", tier: "毕业主推", reason: "高效提供光属性球与团队生存支援" },
      { name: "黄羽阿尔比", tier: "优质替代", reason: "强力光属性首领级辅助搭档" },
    ],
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
        kiboLoadout: [
          { kiboName: "燎焰炽龙", roleNote: "顶配主C 携带提供双暴与火伤输出" },
          { kiboName: "穿甲蜥", roleNote: "平民稳定补地系印记球" },
        ],
      },
      {
        characterId: "107003",
        name: "阿比",
        slotRole: "破势核心 · 速破白条",
        synergyReason: "打穿首领架势条给主C 制造安全爆发环境（地系可用芃芃替补）。",
        kiboLoadout: [
          { kiboName: "大白大黑", roleNote: "直伤竞速轴补充高额双暴乘区" },
          { kiboName: "菜鸡", roleNote: "水木产球与团队韧性期压制" },
        ],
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
    primarySet: SET_LIBRARY["陷阵勇志"],
    fallbackSet: SET_LIBRARY["行旅磨锋"],
    weapon: {
      name: "深庭箴言",
      rarity: 5,
      note: "辅助向武器；上装先驱之旗、下装决战之心、戒指云霞涌、耳环朝雾蒸，正好陷阵勇志 4 件套。",
      fallback: "承启黎明",
    },
    sigils: [
      { name: "未来之星", rarity: 5, note: "游侠网推荐：光系辅助毕业灵子" },
      { name: "充能时间", rarity: 5, iconId: "10147", note: "稳定团队节奏的通用充能备选" },
    ],
    popularity: 4,
    gearSource: "游侠网 2026-11-26 涂山小玉队 / BWIKI 装备页；B站配队配装 4 票（样本较少）",
    kibos: [
      { name: "耶罗达", tier: "毕业主推", reason: "配合自身光印记机制双倍产球" },
      { name: "苗鸡", tier: "优质替代", reason: "木属性亲民增幅与日常过渡" },
    ],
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
        kiboLoadout: [
          { kiboName: "森彩灵蝶", roleNote: "T0 绑定毕业灵蝶，吃满超限强度与聚怪降抗" },
        ],
      },
      {
        characterId: "199001",
        name: "星临者",
        slotRole: "复制拼图 · 补风球/防穿",
        synergyReason: "主线必得主角，复制风/光印记并给全队补一层稀有防御穿透（也可换兰香子或米砂）。",
        kiboLoadout: [
          { kiboName: "幻蝶", roleNote: "大世界必刷闪光个体，协助稳住风球供应" },
          { kiboName: "小芽狐", roleNote: "开荒通用协战与印记辅助" },
        ],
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
    primarySet: SET_LIBRARY["归律之诗"],
    fallbackSet: SET_LIBRARY["出征者的决意"],
    sigils: [
      { name: "热火朝天", rarity: 5, iconId: "10196", note: "兼顾挂火效率与副C 补伤" },
    ],
    kibos: [
      { name: "火灵仔", tier: "毕业主推", reason: "高频供火与快速产球，完美服务主C 红温输出" },
    ],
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
        kiboLoadout: [
          { kiboName: "燎焰炽龙", roleNote: "火系绝对毕业输出搭档，提供高双暴" },
        ],
      },
      {
        characterId: "108002",
        name: "璐璐卡",
        slotRole: "减防赋能 · 生存拐",
        synergyReason: "兼顾减防增伤与团队治疗护盾（开荒可用艾妮丝平替）。",
        kiboLoadout: [
          { kiboName: "菜鸡", roleNote: "木水相融提供生命光环与团队续航" },
        ],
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
    primarySet: SET_LIBRARY["星息之光"],
    fallbackSet: SET_LIBRARY["出征者的决意"],
    sigils: [
      { name: "捕捉「闪亮」", rarity: 5, iconId: "10220", note: "地系过渡与护盾辅佐良选" },
    ],
    kibos: [
      { name: "穿甲蜥", tier: "毕业主推", reason: "双倍产出地属性球，加快重击爆发轴" },
    ],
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
        kiboLoadout: [
          { kiboName: "燎焰炽龙", roleNote: "中后期毕业主C 携带火龙吃双暴乘区" },
          { kiboName: "岩甲蜥", roleNote: "开荒极易获取的地系输出过渡搭档" },
        ],
      },
      {
        characterId: "112002",
        name: "艾妮丝",
        slotRole: "生存赋予 · 重击加伤",
        synergyReason: "预约必送四星奶妈，同时补充佩佩另一半所需的光印记。",
        kiboLoadout: [
          { kiboName: "耶罗达", roleNote: "光系双倍产球补足光印记" },
        ],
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
    primarySet: SET_LIBRARY["长空协奏"],
    fallbackSet: SET_LIBRARY["出征者的决意"],
    sigils: [
      { name: "林间舞会", rarity: 5, iconId: "10240", note: "五星风系输出首选过渡" },
    ],
    kibos: [
      { name: "迅狼", tier: "毕业主推", reason: "高机动风伤配合与前期大世界跑图" },
    ],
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
        kiboLoadout: [
          { kiboName: "森彩灵蝶", roleNote: "提前培养给后续五星风C 继承，兼顾当前聚怪降抗" },
        ],
      },
      {
        characterId: "112002",
        name: "艾妮丝",
        slotRole: "生存赋予 · 治疗护航",
        synergyReason: "确保开荒越级挑战不暴毙并提供额外重击支持。",
        kiboLoadout: [
          { kiboName: "耶罗达", roleNote: "补充光属性球与应急续航" },
        ],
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
    primarySet: SET_LIBRARY["出征者的决意"],
    fallbackSet: SET_LIBRARY["圣辉恩祝"],
    sigils: [
      { name: "点滴积累", rarity: 5, iconId: "10218", note: "平稳过渡泛用之选" },
    ],
    kibos: [
      { name: "耶罗达", tier: "毕业主推", reason: "前期易获取的光系产球伙伴" },
    ],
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
        kiboLoadout: [
          { kiboName: "穿甲蜥", roleNote: "补充地印记并强化重击节奏" },
        ],
      },
      {
        characterId: "112002",
        name: "艾妮丝",
        slotRole: "生存赋予 · 光系共鸣",
        synergyReason: "构成安全稳定的开荒光系治疗保障。",
        kiboLoadout: [
          { kiboName: "黄羽阿尔比", roleNote: "前期强力光系首领协同伙伴" },
        ],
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
    primarySet: SET_LIBRARY["出征者的决意"],
    fallbackSet: SET_LIBRARY["星息之光"],
    sigils: [
      { name: "碧水激浪", rarity: 5, iconId: "10237", note: "水伤强化输出备选" },
    ],
    kibos: [
      { name: "水灵偶", tier: "毕业主推", reason: "水球供应与稳定挂水协同" },
    ],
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
        kiboLoadout: [
          { kiboName: "电锯螳", roleNote: "主C 携带补足破韧速度与超高连击倍率" },
        ],
      },
      {
        characterId: "112002",
        name: "艾妮丝",
        slotRole: "赋予奶辅 · 补光印记",
        synergyReason: "提供治疗与光属性印记，让水系纯队补齐水/光双触发。",
        kiboLoadout: [
          { kiboName: "绒心布里尼", roleNote: "高效稳定生成光属性印记" },
        ],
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
    primarySet: SET_LIBRARY["出征者的决意"],
    fallbackSet: SET_LIBRARY["长空协奏"],
    sigils: [
      { name: "猛攻对决", rarity: 5, iconId: "10239", note: "泛用前中期猛攻选择" },
    ],
    kibos: [
      { name: "火灵偶", tier: "毕业主推", reason: "高性价比火系产球与增伤伙伴" },
    ],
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
        kiboLoadout: [
          { kiboName: "火灵仔", roleNote: "高频挂火与火球补充" },
        ],
      },
      {
        characterId: "112002",
        name: "艾妮丝",
        slotRole: "生存赋予 · 续航兜底",
        synergyReason: "近战开荒极需治疗续航与抗打断容错。",
        kiboLoadout: [
          { kiboName: "耶罗达", roleNote: "提供光球与应急续航" },
        ],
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
    primarySet: SET_LIBRARY["乘风巡空"],
    fallbackSet: SET_LIBRARY["出征者的决意"],
    sigils: [
      { name: "夜栖鸮语", rarity: 5, iconId: "10241", note: "提升雷属性伤害与技能回转" },
    ],
    kibos: [
      { name: "霹啪丁", tier: "毕业主推", reason: "低成本雷系协同破防" },
    ],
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
        kiboLoadout: [
          { kiboName: "电锯螳", roleNote: "雷系毕业高倍输出奇波" },
        ],
      },
      {
        characterId: "108002",
        name: "璐璐卡",
        slotRole: "减防辅助 · 续航保底",
        synergyReason: "提供全队减防与双暴拐，拉高末音输出上限。",
        kiboLoadout: [
          { kiboName: "菜鸡", roleNote: "提供稳定治疗与生命光环" },
        ],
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
    primarySet: SET_LIBRARY["圣辉恩祝"],
    fallbackSet: SET_LIBRARY["古木之谕"],
    sigils: [
      { name: "一梦千约", rarity: 5, iconId: "10083", note: "团队辅助续航向通用灵子" },
    ],
    kibos: [
      { name: "汐灵偶", tier: "毕业主推", reason: "水冰协同减防与生存辅佐" },
    ],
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
        kiboLoadout: [
          { kiboName: "森彩灵蝶", roleNote: "补充聚怪与团队降抗效果" },
        ],
      },
      {
        characterId: "109002",
        name: "夏儿",
        slotRole: "直伤主C · 破冰收割",
        synergyReason: "卡塔露稳定冰控环境大幅提高夏儿蓄力投枪命中率（亦可换红宝石/佩佩）。",
        kiboLoadout: [
          { kiboName: "电锯螳", roleNote: "加速破韧并在冰控期打出满额暴击直伤" },
        ],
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
    primarySet: SET_LIBRARY["行旅磨锋"],
    fallbackSet: SET_LIBRARY["出征者的决意"],
    weapon: {
      name: "深庭箴言",
      rarity: 5,
      note: "辅助向武器：上装未竟的征途、下装未尽的荒路、戒指汹潮、耳环激流，正好行旅磨锋 4 件套。",
      fallback: "承启黎明",
    },
    sigils: [
      { name: "星之意志", rarity: 5, note: "游侠网推荐：给全队提供增伤，适配万能辅助定位" },
      { name: "今日风平浪静", rarity: 4, note: "缺星之意志时的四星过渡灵子" },
    ],
    popularity: 8,
    gearSource: "游侠网 2026-11-26 涂山小玉/红宝石队 / BWIKI 装备页；B站配队配装 8 票",
    kibos: [
      { name: "小芽狐", tier: "毕业主推", reason: "主线高星同伴，万能协战与印记辅助" },
      { name: "森彩灵蝶", tier: "优质替代", reason: "配队里缺人背森彩灵蝶时可由星临者携带吃满辅助光环" },
    ],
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
        kiboLoadout: [
          { kiboName: "森彩灵蝶", roleNote: "主C 携带吃满 1500 超限加成（若缺由星临者背灵蝶）" },
        ],
      },
      {
        characterId: "103002",
        name: "红宝石",
        slotRole: "直伤主C · 万能兼容",
        synergyReason: "主角复制火印记 + 防穿，在无高金辅助时也能让直伤主C 打出极高下限。",
        kiboLoadout: [
          { kiboName: "燎焰炽龙", roleNote: "提供双暴加成与三段大范围火伤" },
        ],
      },
      {
        characterId: "108002",
        name: "璐璐卡",
        slotRole: "赋能辅助 · 减防续航",
        synergyReason: "负责减防、双暴与续航（开荒可换艾妮丝或枫糖）。",
        kiboLoadout: [
          { kiboName: "绒心布里尼", roleNote: "高配光系产球并优化全队印记节奏" },
        ],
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
