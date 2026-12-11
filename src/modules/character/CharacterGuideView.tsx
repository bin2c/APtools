import { useEffect, useMemo, useState } from "react";
import {
  CheckSquare,
  ExternalLink,
  Layers,
  MapPin,
  Search,
  Sparkles,
  Square,
  Sword,
  Users,
} from "lucide-react";
import { openUrl } from "@tauri-apps/plugin-opener";
import {
  ASCENSION_STAGES,
  CHARACTER_GUIDES,
  type CharacterGuide,
  type CharacterRole,
  type SetDropInfo,
} from "@/data/characterGuides";
import { isTauriRuntime } from "@/services/nativeBridge";
import { useAppStore } from "@/stores/useAppStore";
import { ELEMENT_COLORS, type KiboCatalogFile, type KiboCatalogItem } from "@/types/kibo";
import { EquipmentCodexView } from "@/modules/character/EquipmentCodexView";

const CHECKLIST_STORAGE_KEY = "aptools.character_checklist.v1";
const TARGET_STAGE_STORAGE_KEY = "aptools.character_stage.v1";

function openExternalWiki(url: string) {
  if (isTauriRuntime()) {
    void openUrl(url);
  } else {
    window.open(url, "_blank", "noopener,noreferrer");
  }
}

/**
 * 本作武器即「灵子」：1 把武器 + 4 个防具部位。
 * 毕业用 4 件套；开荒可用两套各 2 件（2+2）过渡。
 */
const GEARING_FORMULA =
  "1 武器（灵子）+ 4 件套（毕业）／2+2 两套两件（过渡）+ 部位词条";

const ROLE_GEARING_NOTES: Record<CharacterRole, { slot: string; text: string }[]> = {
  猛攻: [
    { slot: "武器（灵子）", text: "对应属性伤害 / 攻击力" },
    { slot: "上衣", text: "暴击伤害 ＞ 暴击率" },
    { slot: "下装", text: "攻击力%" },
    { slot: "耳环", text: "对应属性伤害" },
    { slot: "戒指", text: "暴击伤害" },
    { slot: "副词条", text: "暴击伤害 ＞ 暴击率 ＞ 攻击力%" },
  ],
  破坏: [
    { slot: "武器（灵子）", text: "破韧效率" },
    { slot: "上衣", text: "生命值" },
    { slot: "下装", text: "速度" },
    { slot: "耳环", text: "破韧效果" },
    { slot: "戒指", text: "效果命中" },
    { slot: "副词条", text: "破韧效率 ＞ 速度 ＞ 生命" },
  ],
  增幅: [
    { slot: "上衣", text: "生命值" },
    { slot: "下装", text: "速度" },
    { slot: "副词条", text: "效果命中 / 速度" },
  ],
  赋予: [
    { slot: "武器（灵子）", text: "治疗加成" },
    { slot: "上衣", text: "生命值" },
    { slot: "下装", text: "充能效率" },
    { slot: "耳环", text: "生命值%" },
    { slot: "戒指", text: "生命值%" },
    { slot: "副词条", text: "充能 ＞ 生命" },
  ],
};

const GEARING_SOURCE =
  "通用部位参考：第一手游网《蓝色星原旅谣装备怎么选》(2026-08-17)；具体角色以本页角色数据为准";

export function CharacterGuideView() {
  const notify = useAppStore((s) => s.notify);
  const focusKiboOnMap = useAppStore((s) => s.focusKiboOnMap);

  const [selectedId, setSelectedId] = useState<string>(CHARACTER_GUIDES[0].id);
  const [searchText, setSearchText] = useState("");
  const [roleFilter, setRoleFilter] = useState<"all" | CharacterRole>("all");
  const [rarityFilter, setRarityFilter] = useState<"all" | 5 | 4>("all");
  const [codexTab, setCodexTab] = useState<"characters" | "equipment">("characters");

  const [kiboCatalog, setKiboCatalog] = useState<KiboCatalogItem[]>([]);

  // Per-character user progress checklist (level target + checkboxes for set / sigil / kibo / ascension)
  const [checkMap, setCheckMap] = useState<Record<string, Record<string, boolean>>>(() => {
    try {
      const raw = localStorage.getItem(CHECKLIST_STORAGE_KEY);
      return raw ? (JSON.parse(raw) as Record<string, Record<string, boolean>>) : {};
    } catch {
      return {};
    }
  });
  const [stageMap, setStageMap] = useState<Record<string, string>>(() => {
    try {
      const raw = localStorage.getItem(TARGET_STAGE_STORAGE_KEY);
      return raw ? (JSON.parse(raw) as Record<string, string>) : {};
    } catch {
      return {};
    }
  });

  useEffect(() => {
    let active = true;
    fetch("/kibo-assets/kibo-catalog.json")
      .then((r) => r.json() as Promise<KiboCatalogFile>)
      .then((cat) => {
        if (active) setKiboCatalog(cat.items);
      })
      .catch(() => {
        // Optional map jump enrichment
      });
    return () => {
      active = false;
    };
  }, []);

  const kiboByName = useMemo(
    () => new Map(kiboCatalog.map((k) => [k.name, k])),
    [kiboCatalog],
  );

  const filteredCharacters = useMemo(() => {
    const kw = searchText.trim().toLowerCase();
    return CHARACTER_GUIDES.filter((ch) => {
      if (rarityFilter !== "all" && ch.rarity !== rarityFilter) return false;
      if (roleFilter !== "all" && ch.role !== roleFilter) return false;
      if (
        kw &&
        !ch.name.toLowerCase().includes(kw) &&
        !ch.elements.some((e) => e.includes(kw)) &&
        !ch.primarySet.setName.toLowerCase().includes(kw)
      ) {
        return false;
      }
      return true;
    });
  }, [searchText, rarityFilter, roleFilter]);

  const current: CharacterGuide = useMemo(
    () => CHARACTER_GUIDES.find((c) => c.id === selectedId) ?? CHARACTER_GUIDES[0],
    [selectedId],
  );

  const currentChecks = checkMap[current.id] ?? {};
  const currentStageId = stageMap[current.id] ?? "40-60";
  const currentStage =
    ASCENSION_STAGES.find((s) => s.id === currentStageId) ?? ASCENSION_STAGES[1];

  const toggleCheck = (key: string) => {
    setCheckMap((prev) => {
      const charObj = prev[current.id] ?? {};
      const next = {
        ...prev,
        [current.id]: { ...charObj, [key]: !charObj[key] },
      };
      try {
        localStorage.setItem(CHECKLIST_STORAGE_KEY, JSON.stringify(next));
      } catch {
        // ignore quota errors
      }
      return next;
    });
  };

  const setStage = (stageId: string) => {
    setStageMap((prev) => {
      const next = { ...prev, [current.id]: stageId };
      try {
        localStorage.setItem(TARGET_STAGE_STORAGE_KEY, JSON.stringify(next));
      } catch {
        // ignore quota errors
      }
      return next;
    });
  };

  const handleLocateKibo = (kiboName: string) => {
    const found = kiboByName.get(kiboName);
    if (!found || found.spawns.length === 0) {
      notify(`「${kiboName}」暂无大世界野生固定点位（可通过图志/孵化/进化获取）`);
      return;
    }
    focusKiboOnMap({
      kiboId: found.id,
      name: found.name,
      elements: found.elements,
      primaryRegion: found.regions[0],
      spawns: found.spawns,
    });
  };

  const renderSetBlock = (title: string, setInfo: SetDropInfo, badgeColor: string) => (
    <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)]/65 p-4 space-y-2.5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <span
            className="px-2 py-0.5 rounded text-[11.5px] font-semibold"
            style={{ backgroundColor: badgeColor, color: "#fff" }}
          >
            {title}
          </span>
          <span className="text-[16px] font-bold text-[var(--text-primary)]">
            {setInfo.setName}
          </span>
        </div>
        <span className="text-[12px] text-[var(--accent)] font-medium">
          推荐词条：{setInfo.recommendedStats}
        </span>
      </div>

      <div className="grid grid-cols-1 md:grid-cols-2 gap-2 text-[13px]">
        <div className="rounded-lg bg-[var(--bg-panel)] border border-[var(--border-subtle)] px-3 py-2">
          <div className="text-[11.5px] text-[var(--text-muted)]">2 件套效果</div>
          <div className="text-[var(--text-primary)] mt-0.5">{setInfo.twoPieceEffect}</div>
        </div>
        <div className="rounded-lg bg-[var(--bg-panel)] border border-[var(--border-subtle)] px-3 py-2">
          <div className="text-[11.5px] text-[var(--text-muted)]">4 件套效果</div>
          <div className="text-[var(--text-primary)] mt-0.5">{setInfo.fourPieceEffect}</div>
        </div>
      </div>

      <div className="pt-1 space-y-1">
        <div className="text-[12px] font-semibold text-[var(--text-secondary)]">
          所属掉落副本 / 获取途径：
        </div>
        <ul className="space-y-1 text-[13px] text-[var(--text-primary)]">
          {setInfo.domains.map((dom) => (
            <li key={dom} className="flex items-center gap-2">
              <span className="w-1.5 h-1.5 rounded-full bg-[var(--accent)] shrink-0" />
              <span>{dom}</span>
            </li>
          ))}
        </ul>
      </div>
    </div>
  );

  return (
    <div className="h-full w-full flex flex-col overflow-hidden bg-[var(--bg-canvas)] px-6 py-5 gap-4">
      {/* Header Row */}
      <div className="shrink-0 flex flex-wrap items-center justify-between gap-4 border-b border-[var(--border-subtle)] pb-4">
        <div className="flex items-center gap-3">
          <div className="w-10 h-10 rounded-xl bg-[var(--bg-active)] border border-[var(--border-subtle)] flex items-center justify-center text-[var(--accent)]">
            <Users size={20} />
          </div>
          <div>
            <h1 className="text-[20px] font-bold text-[var(--text-primary)] tracking-tight">
              角色养成助手
            </h1>
            <p className="text-[13px] text-[var(--text-secondary)] mt-0.5">
              综合参考 B站数据拉表 (BV1gBCgzgECG)、NGA 机制导论与 Wiki 实装资料：武器（灵子 1）+ 套装（4 件套 / 2+2 过渡）+ 部位词条，附副本掉落与毕业奇波因子
            </p>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={() => openExternalWiki("https://www.bilibili.com/video/BV1gBCgzgECG/")}
            className="h-9 px-3.5 rounded-lg border border-[var(--star-border)] bg-[var(--star-soft)] hover:brightness-95 text-[13px] font-semibold text-[var(--star)] inline-flex items-center gap-1.5 cursor-pointer"
          >
            <ExternalLink size={14} />
            <span>B站拉表视频 BV1gBCgzgECG</span>
          </button>
          <button
            type="button"
            onClick={() => openExternalWiki("https://bbs.nga.cn/read.php?tid=47985685")}
            className="h-9 px-3 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-panel)] hover:bg-[var(--bg-elevated)] text-[13px] font-medium text-[var(--text-primary)] inline-flex items-center gap-1.5 cursor-pointer"
          >
            <ExternalLink size={14} />
            <span>NGA机制导论</span>
          </button>
          <button
            type="button"
            onClick={() => openExternalWiki("https://wiki.biligame.com/ap")}
            className="h-9 px-3 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-panel)] hover:bg-[var(--bg-elevated)] text-[13px] font-medium text-[var(--text-primary)] inline-flex items-center gap-1.5 cursor-pointer"
          >
            <ExternalLink size={14} />
            <span>BWIKI</span>
          </button>
        </div>
      </div>

      {/* Module tabs */}
      <div className="shrink-0 flex items-center gap-1.5">
        {(
          [
            { id: "characters", label: "角色图鉴", icon: Users },
            { id: "equipment", label: "装备图鉴", icon: Sword },
          ] as const
        ).map((tab) => {
          const Icon = tab.icon;
          const active = codexTab === tab.id;
          return (
            <button
              key={tab.id}
              type="button"
              onClick={() => setCodexTab(tab.id)}
              className={`h-8 px-3.5 rounded-lg border text-[13px] font-semibold inline-flex items-center gap-1.5 cursor-pointer ${
                active
                  ? "bg-[var(--accent)] text-[var(--accent-fg)] border-[var(--accent)]"
                  : "bg-[var(--bg-panel)] text-[var(--text-secondary)] border-[var(--border-subtle)] hover:text-[var(--text-primary)]"
              }`}
            >
              <Icon size={14} />
              <span>{tab.label}</span>
            </button>
          );
        })}
      </div>

      {codexTab === "equipment" && <EquipmentCodexView />}

      {/* Main Split: Left Character Roster | Right Development Detail */}
      <div
        className={
          codexTab === "equipment"
            ? "hidden"
            : "flex-1 min-h-0 grid grid-cols-1 lg:grid-cols-12 gap-4 overflow-hidden"
        }
      >
        {/* LEFT RAIL: Character Selector */}
        <aside className="lg:col-span-4 xl:col-span-3 h-full rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-panel)] flex flex-col overflow-hidden">
          <div className="p-3.5 border-b border-[var(--border-subtle)] space-y-2.5 shrink-0">
            <div className="relative">
              <Search className="w-4 h-4 text-[var(--text-muted)] absolute left-3 top-1/2 -translate-y-1/2" />
              <input
                type="text"
                placeholder="搜索角色、属性、套装..."
                value={searchText}
                onChange={(e) => setSearchText(e.target.value)}
                className="w-full h-8.5 pl-9 pr-3 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[13px] text-[var(--text-primary)]"
              />
            </div>

            <div className="flex flex-wrap items-center gap-1.5">
              {(["all", 5, 4] as const).map((r) => (
                <button
                  key={String(r)}
                  type="button"
                  onClick={() => setRarityFilter(r)}
                  className={`h-7 px-2.5 rounded-md text-[12px] font-medium border cursor-pointer ${
                    rarityFilter === r
                      ? "bg-[var(--accent)] text-[var(--accent-fg)] border-[var(--accent)]"
                      : "bg-[var(--bg-elevated)] text-[var(--text-secondary)] border-[var(--border-subtle)]"
                  }`}
                >
                  {r === "all" ? "全部星级" : `${r}★`}
                </button>
              ))}
              {(["all", "猛攻", "破坏", "增幅", "赋予"] as const).map((role) => (
                <button
                  key={role}
                  type="button"
                  onClick={() => setRoleFilter(role)}
                  className={`h-7 px-2 rounded-md text-[12px] font-medium border cursor-pointer ${
                    roleFilter === role
                      ? "bg-[var(--star-soft)] text-[var(--star)] border-[var(--star-border)]"
                      : "bg-[var(--bg-elevated)] text-[var(--text-secondary)] border-[var(--border-subtle)]"
                  }`}
                >
                  {role === "all" ? "全定位" : role}
                </button>
              ))}
            </div>
          </div>

          <div className="flex-1 overflow-y-auto p-2.5 space-y-1.5">
            {filteredCharacters.map((ch) => {
              const active = ch.id === current.id;
              return (
                <button
                  key={ch.id}
                  type="button"
                  onClick={() => setSelectedId(ch.id)}
                  className={`w-full p-2.5 rounded-xl border flex items-center gap-3 text-left cursor-pointer transition-colors ${
                    active
                      ? "bg-[var(--bg-active)] border-[var(--accent)]"
                      : "bg-[var(--bg-elevated)]/40 border-transparent hover:bg-[var(--bg-hover)]"
                  }`}
                >
                  <img
                    src={`/gacha-assets/avatars/${ch.id}.png`}
                    alt={ch.name}
                    className="w-11 h-11 rounded-xl object-cover shrink-0 border border-[var(--border-subtle)] bg-[var(--bg-panel)]"
                  />
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center justify-between gap-1">
                      <span className="text-[14.5px] font-bold text-[var(--text-primary)] truncate">
                        {ch.name}
                      </span>
                      <span
                        className="text-[11px] font-semibold px-1.5 py-0.5 rounded shrink-0"
                        style={{
                          backgroundColor:
                            ch.rarity === 5 ? "var(--star-soft)" : "var(--bg-panel)",
                          color: ch.rarity === 5 ? "var(--star)" : "var(--text-secondary)",
                        }}
                      >
                        {ch.rarity}★
                      </span>
                    </div>
                    <div className="flex flex-wrap items-center gap-1 mt-1">
                      <span className="text-[11px] px-1.5 py-0.5 rounded bg-[var(--bg-panel)] text-[var(--text-secondary)] border border-[var(--border-subtle)]">
                        {ch.role}
                      </span>
                      {ch.elements.map((el) => {
                        const st = ELEMENT_COLORS[el] ?? {
                          bg: "var(--bg-panel)",
                          fg: "var(--text-secondary)",
                        };
                        return (
                          <span
                            key={el}
                            className="text-[11px] px-1.5 py-0.5 rounded font-semibold"
                            style={{ backgroundColor: st.bg, color: st.fg }}
                          >
                            {el}
                          </span>
                        );
                      })}
                    </div>
                  </div>
                </button>
              );
            })}
          </div>
        </aside>

        {/* RIGHT PANEL: Full Character Build & Farm Planner */}
        <div className="lg:col-span-8 xl:col-span-9 h-full overflow-y-auto pr-1 space-y-4">
          {/* Overview Card */}
          <section className="az-card p-5 flex flex-wrap items-center justify-between gap-4">
            <div className="flex items-center gap-4 min-w-0 flex-1">
              <img
                src={`/gacha-assets/avatars/${current.id}.png`}
                alt={current.name}
                className="w-16 h-16 rounded-2xl object-cover border-2 border-[var(--star-border)] bg-[var(--bg-elevated)] shrink-0"
              />
              <div className="min-w-0 space-y-1">
                <div className="flex flex-wrap items-center gap-2">
                  <h2 className="text-[20px] font-bold text-[var(--text-primary)]">
                    {current.name}
                  </h2>
                  <span className="px-2 py-0.5 rounded-full text-[12px] font-semibold bg-[var(--star-soft)] text-[var(--star)]">
                    {current.rarity}★ {current.role}
                  </span>
                  <span
                    className={`px-2 py-0.5 rounded-full text-[12px] font-semibold ${
                      current.damageType === "超限爆发"
                        ? "bg-[var(--warning-soft)] text-[var(--warning)]"
                        : "bg-[var(--bg-active)] text-[var(--accent)]"
                    }`}
                  >
                    {current.damageType}
                  </span>
                  {current.elements.map((el) => {
                    const st = ELEMENT_COLORS[el] ?? {
                      bg: "var(--bg-elevated)",
                      fg: "var(--text-secondary)",
                    };
                    return (
                      <span
                        key={el}
                        className="px-2 py-0.5 rounded-full text-[12px] font-semibold"
                        style={{ backgroundColor: st.bg, color: st.fg }}
                      >
                        {el}属性
                      </span>
                    );
                  })}
                </div>
                <p className="text-[13.5px] text-[var(--text-secondary)] leading-relaxed">
                  {current.summary}
                </p>
                <div className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)]/70 px-3 py-2 text-[12.5px] text-[var(--text-primary)]">
                  <strong>核心机制要点：</strong>
                  {current.mechanismNote}
                </div>
                <div className="text-[12.5px] text-[var(--accent)] font-medium">
                  主流配队参考：{current.teamExample}
                </div>
              </div>
            </div>
          </section>

          {/* DPS-Backed Recommended Teammates & Teammate Kibo Loadouts */}
          <section className="az-card p-5 space-y-3.5">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <Users className="w-4.5 h-4.5 text-[var(--accent)]" />
                <h3 className="text-[16px] font-bold text-[var(--text-primary)]">
                  推荐队友与队友携带奇波（DPS 拉表参考）
                </h3>
              </div>
              <span className="text-[12px] px-2.5 py-0.5 rounded-full bg-[var(--star-soft)] text-[var(--star)] border border-[var(--star-border)] font-medium">
                依据 BV1gBCgzgECG 直伤 36 队与社区测算
              </span>
            </div>

            <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)]/65 px-3.5 py-2.5 text-[12.5px] text-[var(--text-secondary)] leading-relaxed">
              <strong className="text-[var(--text-primary)]">体系 DPS 定位：</strong>
              {current.dpsTierNote}
            </div>

            {/* Teammates Grid: each card shows teammate on top + their DPS Kibo loadout directly below */}
            <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-3.5">
              {current.teammates.map((tm) => (
                <div
                  key={`${current.id}-${tm.characterId}-${tm.name}`}
                  className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)]/65 p-3.5 flex flex-col justify-between gap-3"
                >
                  {/* Recommended Teammate */}
                  <div className="space-y-2">
                    <div className="flex items-center justify-between gap-2">
                      <button
                        type="button"
                        onClick={() => setSelectedId(tm.characterId)}
                        title={`点击查看「${tm.name}」的个人养成详情`}
                        className="flex items-center gap-2.5 min-w-0 text-left group cursor-pointer"
                      >
                        <img
                          src={`/gacha-assets/avatars/${tm.characterId}.png`}
                          alt={tm.name}
                          className="w-10 h-10 rounded-xl object-cover border border-[var(--border-subtle)] bg-[var(--bg-panel)] shrink-0 group-hover:border-[var(--accent)] transition-colors"
                        />
                        <div className="min-w-0">
                          <div className="text-[14.5px] font-bold text-[var(--text-primary)] group-hover:text-[var(--accent)] truncate">
                            {tm.name}
                          </div>
                          <div className="text-[11.5px] font-medium text-[var(--accent)] truncate">
                            {tm.slotRole}
                          </div>
                        </div>
                      </button>

                      <button
                        type="button"
                        onClick={() => setSelectedId(tm.characterId)}
                        className="h-7 px-2 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-panel)] hover:border-[var(--accent)] text-[11.5px] text-[var(--text-secondary)] hover:text-[var(--accent)] cursor-pointer shrink-0"
                      >
                        看养成
                      </button>
                    </div>

                    <p className="text-[12.5px] text-[var(--text-secondary)] leading-relaxed">
                      {tm.synergyReason}
                    </p>
                  </div>

                  {/* Teammate's Kibos from DPS Sheet (directly below teammate) */}
                  <div className="pt-2.5 border-t border-[var(--border-subtle)] space-y-1.5">
                    <div className="text-[11.5px] font-semibold text-[var(--star)] flex items-center gap-1">
                      <Sparkles size={12} />
                      <span>队友携带奇波</span>
                    </div>
                    <div className="space-y-1.5">
                      {tm.kiboLoadout.map((kl, idx) => {
                        const matched = kiboByName.get(kl.kiboName);
                        return (
                          <div
                            key={`${kl.kiboName}-${idx}`}
                            className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-panel)]/85 px-2.5 py-2 space-y-1"
                          >
                            <div className="flex items-center justify-between gap-2">
                              <div className="flex items-center gap-1.5 min-w-0">
                                <span
                                  className={`px-1.5 py-0.2 rounded text-[10.5px] font-semibold shrink-0 ${
                                    idx === 0
                                      ? "bg-[var(--star-soft)] text-[var(--star)] border border-[var(--star-border)]"
                                      : "bg-[var(--bg-elevated)] text-[var(--text-muted)]"
                                  }`}
                                >
                                  {idx === 0 ? "首选" : "备选"}
                                </span>
                                <span className="text-[13px] font-bold text-[var(--text-primary)] truncate">
                                  {kl.kiboName}
                                </span>
                              </div>
                              {matched && matched.spawns.length > 0 && (
                                <button
                                  type="button"
                                  onClick={() => handleLocateKibo(kl.kiboName)}
                                  className="h-6 px-2 rounded border border-[var(--accent)]/35 bg-[var(--bg-active)] text-[var(--accent)] text-[11px] font-medium inline-flex items-center gap-1 cursor-pointer shrink-0 hover:brightness-95"
                                >
                                  <MapPin size={11} />
                                  <span>{matched.spawnCount}点</span>
                                </button>
                              )}
                            </div>
                            <p className="text-[11.5px] text-[var(--text-secondary)] leading-snug">
                              {kl.roleNote}
                            </p>
                          </div>
                        );
                      })}
                    </div>
                  </div>
                </div>
              ))}
            </div>
          </section>

          {/* Two-Column Build Content */}
          <div className="grid grid-cols-1 xl:grid-cols-12 gap-4">
            {/* Left 7 Cols: Recommended Sets + Domain Drops */}
            <div className="xl:col-span-7 space-y-4">
              <section className="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-panel)] p-5 space-y-3.5">
                <div className="flex items-center gap-2">
                  <Layers className="w-4.5 h-4.5 text-[var(--accent)]" />
                  <h3 className="text-[16px] font-bold text-[var(--text-primary)]">
                    推荐套装与所属掉落副本
                  </h3>
                </div>
                {renderSetBlock("毕业推荐", current.primarySet, "var(--accent)")}
                {renderSetBlock("过渡替代", current.fallbackSet, "#64748b")}
              </section>

              {/* Gearing Formula: weapon (sigil) + 4-piece / 2+2 + slot stats */}
              <section className="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-panel)] p-5 space-y-3.5">
                <div className="flex items-center gap-2">
                  <Sword className="w-4.5 h-4.5 text-[var(--accent)]" />
                  <h3 className="text-[16px] font-bold text-[var(--text-primary)]">
                    装备公式与部位词条（2+2+1）
                  </h3>
                </div>

                <div className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)]/65 px-3.5 py-2.5 text-[12.5px] text-[var(--text-primary)]">
                  <span className="font-semibold text-[var(--accent)]">公式：</span>
                  {current.gearing?.formula ?? GEARING_FORMULA}
                </div>

                <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                  {(current.gearing?.slotNotes ?? ROLE_GEARING_NOTES[current.role]).map(
                    (item) => (
                      <div
                        key={item.slot}
                        className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)]/65 px-3 py-2"
                      >
                        <div className="text-[11.5px] text-[var(--text-muted)]">
                          {item.slot}
                        </div>
                        <div className="text-[13px] text-[var(--text-primary)] mt-0.5">
                          {item.text}
                        </div>
                      </div>
                    ),
                  )}
                </div>

                <p className="text-[12.5px] text-[var(--text-secondary)]">
                  <span className="font-semibold text-[var(--text-primary)]">2+2 过渡：</span>
                  {current.gearing?.twoByTwo ??
                    "两套各 2 件（如两套攻击/属性 2 件套）用于开荒过渡，不必强刷四件套；毕业仍优先 4 件套效果。"}
                </p>
                <p className="text-[11.5px] text-[var(--text-muted)]">
                  来源：{current.gearing?.source ?? GEARING_SOURCE}
                </p>
              </section>

              {/* Recommended Graduation Kibos */}
              <section className="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-panel)] p-5 space-y-3.5">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <Sparkles className="w-4.5 h-4.5 text-[var(--star)]" />
                    <h3 className="text-[16px] font-bold text-[var(--text-primary)]">
                      推荐毕业奇波与因子方向
                    </h3>
                  </div>
                </div>

                <div className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)]/65 px-3.5 py-2.5 space-y-1 text-[12.5px]">
                  <div className="text-[var(--text-primary)]">
                    <span className="font-semibold text-[var(--accent)]">装备/角色词条：</span>
                    {current.kiboStatPriority}
                  </div>
                  <div className="text-[var(--text-primary)]">
                    <span className="font-semibold text-[var(--star)]">奇波因子优先：</span>
                    {current.kiboFactorPriority}
                  </div>
                </div>

                <div className="space-y-2.5">
                  {current.kibos.map((kb) => {
                    const matchedCatalog = kiboByName.get(kb.name);
                    return (
                      <div
                        key={kb.name}
                        className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)]/65 px-4 py-3 flex flex-wrap items-center justify-between gap-3"
                      >
                        <div className="space-y-0.5 min-w-0 flex-1">
                          <div className="flex items-center gap-2">
                            <span
                              className={`px-2 py-0.5 rounded text-[11px] font-semibold ${
                                kb.tier === "毕业主推"
                                  ? "bg-[var(--star-soft)] text-[var(--star)] border border-[var(--star-border)]"
                                  : "bg-[var(--bg-panel)] text-[var(--text-secondary)] border border-[var(--border-subtle)]"
                              }`}
                            >
                              {kb.tier}
                            </span>
                            <span className="text-[15px] font-bold text-[var(--text-primary)]">
                              {kb.name}
                            </span>
                          </div>
                          <p className="text-[13px] text-[var(--text-secondary)]">
                            {kb.reason}
                          </p>
                        </div>

                        {matchedCatalog && matchedCatalog.spawns.length > 0 && (
                          <button
                            type="button"
                            onClick={() => handleLocateKibo(kb.name)}
                            className="h-8 px-3 rounded-lg border border-[var(--accent)]/40 bg-[var(--bg-active)] text-[var(--accent)] text-[12.5px] font-semibold inline-flex items-center gap-1 cursor-pointer shrink-0 hover:brightness-95"
                          >
                            <MapPin size={13} />
                            <span>去地图抓捕 ({matchedCatalog.spawnCount}点)</span>
                          </button>
                        )}
                      </div>
                    );
                  })}
                </div>
              </section>
            </div>

            {/* Right 5 Cols: Recommended Sigils (灵子) + Level/Silver/Material Planner */}
            <div className="xl:col-span-5 space-y-4">
              <section className="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-panel)] p-5 space-y-3">
                <div className="flex items-center gap-2">
                  <Sword className="w-4.5 h-4.5 text-[var(--accent)]" />
                  <div>
                    <h3 className="text-[16px] font-bold text-[var(--text-primary)]">
                      武器 / 灵子（毕业与下位）
                    </h3>
                    <p className="text-[11.5px] text-[var(--text-muted)] mt-0.5">
                      本作武器即灵子，只占 1 个部位；套装占其余 4 个防具部位
                    </p>
                  </div>
                </div>
                <div className="space-y-2.5">
                  {current.sigils.map((sg) => (
                    <div
                      key={sg.name}
                      className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)]/65 p-3 flex items-center gap-3"
                    >
                      {sg.iconId ? (
                        <img
                          src={`/gacha-assets/avatars/${sg.iconId}.png`}
                          alt={sg.name}
                          className="w-11 h-11 rounded-xl object-cover border border-[var(--border-subtle)] bg-[var(--bg-panel)] shrink-0"
                        />
                      ) : (
                        <div className="w-11 h-11 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-panel)] flex items-center justify-center text-[var(--star)] font-bold shrink-0">
                          {sg.rarity}★
                        </div>
                      )}
                      <div className="min-w-0">
                        <div className="flex items-center gap-2">
                          <span className="text-[14.5px] font-bold text-[var(--text-primary)] truncate">
                            {sg.name}
                          </span>
                          <span className="text-[11px] font-semibold px-1.5 py-0.5 rounded bg-[var(--star-soft)] text-[var(--star)]">
                            {sg.rarity}★
                          </span>
                        </div>
                        <p className="text-[12.5px] text-[var(--text-secondary)] mt-0.5">
                          {sg.note}
                        </p>
                      </div>
                    </div>
                  ))}
                </div>
              </section>

              {/* Materials & Silver (尤尼) Checklist */}
              <section className="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-panel)] p-5 space-y-3.5">
                <div className="flex items-center justify-between gap-2">
                  <h3 className="text-[16px] font-bold text-[var(--text-primary)]">
                    升级与突破材料规划（银币/灵子）
                  </h3>
                </div>

                <div className="space-y-2">
                  <div className="text-[12.5px] font-semibold text-[var(--text-secondary)]">
                    当前培养阶段目标：
                  </div>
                  <div className="grid grid-cols-2 gap-2">
                    {ASCENSION_STAGES.map((st) => (
                      <button
                        key={st.id}
                        type="button"
                        onClick={() => setStage(st.id)}
                        className={`px-2.5 py-2 rounded-lg border text-left text-[12px] font-medium cursor-pointer transition-colors ${
                          currentStageId === st.id
                            ? "bg-[var(--bg-active)] border-[var(--accent)] text-[var(--accent)] font-semibold"
                            : "bg-[var(--bg-elevated)]/60 border-[var(--border-subtle)] text-[var(--text-secondary)]"
                        }`}
                      >
                        {st.label}
                      </button>
                    ))}
                  </div>
                  <div className="text-[12.5px] text-[var(--text-secondary)] bg-[var(--bg-elevated)]/60 rounded-lg px-3 py-2 border border-[var(--border-subtle)]">
                    {currentStage.note}
                  </div>
                </div>

                <div className="space-y-2 text-[13px]">
                  {(
                    [
                      ["crystal", "元素突破材料", current.materials.elementCrystal],
                      ["boss", "首领突破素材", current.materials.bossMaterialSource],
                      ["sigil", "灵子与强化材料", current.materials.sigilDomain],
                      ["currency", "尤尼（银币）与资源策略", current.materials.currencyNote],
                    ] as const
                  ).map(([key, title, desc]) => {
                    const checked = Boolean(currentChecks[key]);
                    return (
                      <button
                        key={key}
                        type="button"
                        onClick={() => toggleCheck(key)}
                        className={`w-full rounded-xl border p-3 flex items-start gap-2.5 text-left cursor-pointer transition-colors ${
                          checked
                            ? "bg-[var(--success-soft)]/50 border-[var(--success)]/35 opacity-80"
                            : "bg-[var(--bg-elevated)]/50 border-[var(--border-subtle)] hover:bg-[var(--bg-hover)]"
                        }`}
                      >
                        {checked ? (
                          <CheckSquare size={16} className="text-[var(--success)] mt-0.5 shrink-0" />
                        ) : (
                          <Square size={16} className="text-[var(--text-muted)] mt-0.5 shrink-0" />
                        )}
                        <div className="min-w-0">
                          <div
                            className={`font-semibold ${
                              checked
                                ? "line-through text-[var(--text-muted)]"
                                : "text-[var(--text-primary)]"
                            }`}
                          >
                            {title}
                          </div>
                          <div className="text-[12.5px] text-[var(--text-secondary)] mt-0.5">
                            {desc}
                          </div>
                        </div>
                      </button>
                    );
                  })}
                </div>
              </section>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
