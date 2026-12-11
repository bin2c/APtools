import { useEffect, useMemo, useState } from "react";
import {
  ExternalLink,
  Gem,
  Layers,
  MapPin,
  Search,
  Sparkles,
  Sword,
  Users,
} from "lucide-react";
import { openUrl } from "@tauri-apps/plugin-opener";
import {
  CHARACTER_GUIDES,
  type CharacterGuide,
  type CharacterRole,
  type SetDropInfo,
} from "@/data/characterGuides";
import {
  CHARACTER_MATERIALS,
  CHARACTER_MATERIALS_SOURCE,
  CHARACTER_MATERIALS_UPDATED_AT,
} from "@/data/characterMaterials";
import { CHARACTER_RECOMMENDATIONS } from "@/data/characterRecommendations";
import { EQUIPMENT_WEAPONS } from "@/data/equipmentCodex";
import { isTauriRuntime } from "@/services/nativeBridge";
import { useAppStore } from "@/stores/useAppStore";
import { ELEMENT_COLORS, type KiboCatalogFile, type KiboCatalogItem } from "@/types/kibo";
import { EquipmentCodexView } from "@/modules/character/EquipmentCodexView";

function openExternalWiki(url: string) {
  if (isTauriRuntime()) {
    void openUrl(url);
  } else {
    window.open(url, "_blank", "noopener,noreferrer");
  }
}

/**
 * 本作武器和灵子是两类装备：武器占 1 格，灵子另占 1 格，防具 4 格。
 * 毕业用 4 件套；开荒可用两套各 2 件（2+2）过渡。
 */
const GEARING_FORMULA =
  "1 武器 + 4 件套（毕业）+ 1 灵子；开荒可用 2+2 两套两件过渡，毕业仍以 4 件套为主。";

/** 材料图标：azurpromiliawiki 的道具雪碧图坐标（26×26 盒子，背景图 936×572）。 */
const MATERIAL_ICON: Record<string, { x: number; y: number }> = {
  尤尼: { x: -156, y: 0 },
  悖论的利爪: { x: -286, y: -52 },
  林间的迷梦: { x: -312, y: -52 },
  狂潮的回声: { x: -416, y: -546 },
};

function MaterialIcon({ name }: { name: string }) {
  const pos = MATERIAL_ICON[name];
  if (!pos) return null;
  return (
    <i
      aria-hidden
      className="inline-block w-[26px] h-[26px] shrink-0 rounded"
      style={{
        backgroundImage: "url(/materials/sprite_item.webp)",
        backgroundSize: "936px 572px",
        backgroundPosition: `${pos.x}px ${pos.y}px`,
      }}
    />
  );
}

const WEAPON_BY_NAME = new Map(EQUIPMENT_WEAPONS.map((weapon) => [weapon.name, weapon]));

export function CharacterGuideView() {
  const notify = useAppStore((s) => s.notify);
  const focusKiboOnMap = useAppStore((s) => s.focusKiboOnMap);

  const [selectedId, setSelectedId] = useState<string>(CHARACTER_GUIDES[0].id);
  const [searchText, setSearchText] = useState("");
  const [roleFilter, setRoleFilter] = useState<"all" | CharacterRole>("all");
  const [rarityFilter, setRarityFilter] = useState<"all" | 5 | 4>("all");
  const [codexTab, setCodexTab] = useState<"characters" | "equipment">("characters");

  const [kiboCatalog, setKiboCatalog] = useState<KiboCatalogItem[]>([]);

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

  const weaponInfo = current.weapon ? WEAPON_BY_NAME.get(current.weapon.name) : undefined;

  const wikiRec = CHARACTER_RECOMMENDATIONS[current.id];
  // 社区实战修正（与 wiki 冲突时优先展示，并在 reason 标注来源）
  const COMMUNITY_KIBO: Record<string, string> = { "109002": "黄羽阿尔比" };
  const communityKibo = COMMUNITY_KIBO[current.id];
  const displayKibos = wikiRec?.kibos.length
    ? [
        ...(communityKibo
          ? [{ name: communityKibo, tier: "毕业主推" as const, reason: "社区实战（黄鸭）" }]
          : []),
        ...wikiRec.kibos
          .filter((k) => k !== communityKibo)
          .map((k, i) => ({
            name: k,
            tier: (i === 0 && !communityKibo ? "毕业主推" : "优质替代") as
              | "毕业主推"
              | "优质替代",
            reason: "azurpromiliawiki 推荐",
          })),
      ]
    : current.kibos;
  const displayTeam = wikiRec
    ? [wikiRec.main, ...wikiRec.supports].filter(Boolean).join(" + ") || current.teamExample
    : current.teamExample;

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
              综合 B站配队配装视频、BWIKI 装备/灵子图鉴与 NGA 讨论：逐个角色给出套装、武器、灵子三类推荐，按出场/提及频率排序，附掉落副本与过渡方案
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
                  {current.popularity ? (
                    <span className="px-2 py-0.5 rounded-full text-[12px] font-semibold bg-[var(--bg-active)] text-[var(--accent)]">
                      B站出场 {current.popularity} 票
                    </span>
                  ) : null}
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
                  主流配队参考：{displayTeam}
                </div>
                {(() => {
                  const mat = CHARACTER_MATERIALS[current.id];
                  if (!mat) return null;
                  return (
                    <div className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)]/70 px-3 py-2.5 space-y-2">
                      <div className="flex items-center justify-between gap-2">
                        <span className="text-[12.5px] font-semibold text-[var(--text-primary)]">
                          升级 / 突破材料汇总
                        </span>
                        <span className="text-[11px] text-[var(--text-muted)]">
                          {CHARACTER_MATERIALS_SOURCE} · {CHARACTER_MATERIALS_UPDATED_AT}
                        </span>
                      </div>
                      <div className="flex items-center gap-2 text-[12.5px] text-[var(--text-primary)]">
                        <MaterialIcon name={mat.weekly.item} />
                        <span className="text-[var(--text-secondary)]">往厄残影（周本）素材：</span>
                        <strong>
                          {mat.weekly.item} ×{mat.weekly.count}
                        </strong>
                        <span className="text-[var(--text-muted)]">
                          （{mat.weekly.boss}，Ⅰ~Ⅵ 均掉落，每周可领奖 3 次）
                        </span>
                      </div>
                      <div className="flex flex-wrap gap-1.5">
                        <span className="text-[12px] text-[var(--text-secondary)] self-center">
                          升满 12 阶总计：
                        </span>
                        {mat.totals.map((t) => (
                          <span
                            key={t.name}
                            className="px-2 py-0.5 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-panel)] text-[12px] text-[var(--text-primary)] tabular inline-flex items-center gap-1.5"
                          >
                            <MaterialIcon name={t.name} />
                            {t.name} <strong>×{t.count.toLocaleString("zh-CN")}</strong>
                          </span>
                        ))}
                      </div>
                      <p className="text-[11.5px] text-[var(--text-muted)]">
                        不含元素微粒；天赋书与角色经验另计。
                      </p>
                    </div>
                  );
                })()}
              </div>
            </div>
          </section>

          {/* Wiki-based recommendation summary (azurpromiliawiki) */}
          {(() => {
            const rec = CHARACTER_RECOMMENDATIONS[current.id];
            if (!rec) return null;
            const charms = rec.charms.map((c) => `${c.name} ${"★".repeat(c.stars)}`);
            return (
              <section className="az-card p-5 space-y-3">
                <div className="flex items-center justify-between gap-2">
                  <h3 className="text-[16px] font-bold text-[var(--text-primary)]">
                    培养推荐
                  </h3>
                  <span className="text-[11px] text-[var(--text-muted)]">
                    azurpromiliawiki.net · {CHARACTER_MATERIALS_UPDATED_AT}
                  </span>
                </div>
                <div className="grid grid-cols-1 md:grid-cols-2 gap-x-6 gap-y-2 text-[13px]">
                  <div>
                    <span className="text-[var(--text-secondary)]">推荐队伍：</span>
                    {[rec.main, ...rec.supports].filter(Boolean).join(" + ") || "—"}
                  </div>
                  <div className="flex flex-wrap items-center gap-1.5">
                    <span className="text-[var(--text-secondary)]">推荐奇波：</span>
                    {rec.kibos.length > 0
                      ? rec.kibos.map((k) => (
                          <span
                            key={k}
                            className="px-2 py-0.5 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[12px]"
                          >
                            {k}
                          </span>
                        ))
                      : "—"}
                  </div>
                  <div>
                    <span className="text-[var(--text-secondary)]">推荐灵子：</span>
                    {rec.spirit || "—"}
                  </div>
                  <div>
                    <span className="text-[var(--text-secondary)]">定弦推荐：</span>
                    {charms.join(" / ") || "—"}
                  </div>
                </div>
              </section>
            );
          })()}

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

              {/* Weapon: separate slot from sigil (灵子) */}
              <section className="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-panel)] p-5 space-y-3.5">
                <div className="flex items-center gap-2">
                  <Sword className="w-4.5 h-4.5 text-[var(--accent)]" />
                  <h3 className="text-[16px] font-bold text-[var(--text-primary)]">
                    武器（毕业与过渡）
                  </h3>
                </div>

                {current.weapon ? (
                  <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)]/65 p-4 space-y-2">
                    <div className="flex flex-wrap items-center gap-2">
                      <span
                        className="px-2 py-0.5 rounded text-[11.5px] font-semibold"
                        style={{ backgroundColor: "var(--accent)", color: "#fff" }}
                      >
                        毕业
                      </span>
                      <span className="text-[17px] font-bold text-[var(--text-primary)]">
                        {current.weapon.name}
                      </span>
                      <span className="text-[12px] font-semibold text-[var(--star)]">
                        {current.weapon.rarity}★
                      </span>
                      {weaponInfo && (
                        <span className="text-[12px] text-[var(--text-secondary)]">
                          {weaponInfo.element}属性 · 副词条 {weaponInfo.subStat}
                        </span>
                      )}
                    </div>
                    {weaponInfo && (
                      <div className="text-[12px] text-[var(--text-secondary)]">
                        掉落：{weaponInfo.dungeon}
                        {weaponInfo.skills.length > 0
                          ? ` · 技能：${weaponInfo.skills.join(" / ")}`
                          : ""}
                      </div>
                    )}
                    <p className="text-[13px] text-[var(--text-primary)]">
                      {current.weapon.note}
                    </p>
                    {current.weapon.fallback && (
                      <div className="text-[12px] text-[var(--text-muted)]">
                        过渡武器：{current.weapon.fallback}
                      </div>
                    )}
                  </div>
                ) : (
                  <div className="rounded-xl border border-dashed border-[var(--border-subtle)] bg-[var(--bg-elevated)]/50 px-4 py-3 text-[12.5px] text-[var(--text-secondary)]">
                    暂无可靠武器来源（B站 / Wiki / NGA 都只给了套装与灵子）。辅助位先用同属性或充能武器过渡，标为待确认。
                  </div>
                )}

                <div className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)]/65 px-3.5 py-2.5 text-[12px] text-[var(--text-primary)]">
                  <span className="font-semibold text-[var(--accent)]">配装公式：</span>
                  {GEARING_FORMULA}
                </div>
                {current.gearSource && (
                  <p className="text-[11.5px] text-[var(--text-muted)]">
                    来源：{current.gearSource}
                  </p>
                )}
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
                  {displayKibos.map((kb) => {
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
                  <Gem className="w-4.5 h-4.5 text-[var(--star)]" />
                  <div>
                    <h3 className="text-[16px] font-bold text-[var(--text-primary)]">
                      灵子（毕业与下位）
                    </h3>
                    <p className="text-[11.5px] text-[var(--text-muted)] mt-0.5">
                      灵子与武器是两类装备：武器占 1 格，灵子另占 1 格，防具 4 格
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

            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
