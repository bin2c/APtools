import { useEffect, useMemo, useState } from "react";
import {
  AlertCircle,
  ChevronDown,
  Coins,
  ExternalLink,
  Gem,
  Loader2,
  RefreshCw,
  Search,
  Shield,
  Sparkles,
  Swords,
  UserRound,
  Users,
} from "lucide-react";
import { CHARACTER_MATERIALS, CHARACTER_MATERIALS_UPDATED_AT } from "@/data/characterMaterials";
import {
  loadCharacterGuides,
  rarityValue,
  type CharacterGuidesFile,
  type HeroGuide,
} from "@/data/characterWiki";
import { EquipmentCodexView } from "@/modules/character/EquipmentCodexView";
import { KiboJumpButton } from "@/modules/gamedata/KiboJump";
import { ELEMENT_COLORS } from "@/types/kibo";

const SOURCE_URL = "https://promilia.wiki/hero";
const ROLES = ["全部", "猛攻", "破坏", "增幅", "赋予", "生存"] as const;

function ElementChip({ element }: { element?: string | null }) {
  if (!element) return null;
  const style = ELEMENT_COLORS[element] ?? { bg: "var(--bg-elevated)", fg: "var(--text-secondary)" };
  return (
    <span
      className="px-1.5 py-0.5 rounded text-[11px] font-semibold"
      style={{ backgroundColor: style.bg, color: style.fg }}
    >
      {element}
    </span>
  );
}

function SectionTitle({ icon: Icon, title, hint }: { icon: typeof Users; title: string; hint?: string }) {
  return (
    <div className="flex items-center justify-between gap-2">
      <div className="inline-flex items-center gap-1.5 text-[14.5px] font-bold text-[var(--text-primary)]">
        <Icon size={15} className="text-[var(--accent)]" />
        {title}
      </div>
      {hint && <span className="text-[11px] text-[var(--text-muted)]">{hint}</span>}
    </div>
  );
}

export function CharacterWikiView() {
  const [data, setData] = useState<CharacterGuidesFile | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [codexTab, setCodexTab] = useState<"characters" | "equipment">("characters");
  const [selectedId, setSelectedId] = useState<string>("");
  const [keyword, setKeyword] = useState("");
  const [role, setRole] = useState<(typeof ROLES)[number]>("全部");
  const [expandedSkill, setExpandedSkill] = useState<number>(-1);

  const load = async () => {
    setLoading(true);
    setError(null);
    try {
      const next = await loadCharacterGuides();
      setData(next);
      setSelectedId((prev) => (next.heroes.some((h) => h.id === prev) ? prev : next.heroes[0].id));
    } catch (err) {
      setError(String(err instanceof Error ? err.message : err));
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    if (!data && !loading && !error) void load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const heroes = data?.heroes ?? [];

  const filtered = useMemo(() => {
    const kw = keyword.trim();
    return heroes.filter((hero) => {
      if (role !== "全部" && hero.profession !== role) return false;
      if (kw && !hero.name.includes(kw) && !(hero.tags ?? []).some((t) => t.includes(kw))) return false;
      return true;
    });
  }, [heroes, keyword, role]);

  const current: HeroGuide | null = useMemo(
    () => heroes.find((hero) => hero.id === selectedId) ?? heroes[0] ?? null,
    [heroes, selectedId],
  );

  const materials = current ? CHARACTER_MATERIALS[current.id] : undefined;

  return (
    <div className="h-full w-full flex flex-col overflow-hidden bg-[var(--bg-canvas)] px-6 py-5 gap-4">
      {/* 头部 */}
      <div className="shrink-0 flex flex-wrap items-center justify-between gap-3 border-b border-[var(--border-subtle)] pb-3.5">
        <div className="flex items-center gap-3">
          <div className="w-10 h-10 rounded-xl bg-[var(--bg-active)] border border-[var(--border-subtle)] flex items-center justify-center text-[var(--accent)]">
            <Users size={20} />
          </div>
          <div>
            <h1 className="text-[20px] font-bold text-[var(--text-primary)] tracking-tight">角色养成助手</h1>
            <p className="text-[12.5px] text-[var(--text-secondary)] mt-0.5">
              技能 / 推荐奇波 / 配队 / 灵子 / 三阶段装备全部来自 promilia.wiki
              {data ? ` · ${data.generatedAt} 抓取` : ""}
            </p>
          </div>
        </div>

        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={() => window.open(SOURCE_URL, "_blank", "noopener,noreferrer")}
            className="h-9 px-3 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-panel)] hover:bg-[var(--bg-elevated)] text-[12.5px] font-medium text-[var(--text-primary)] inline-flex items-center gap-1.5 cursor-pointer"
          >
            <ExternalLink size={13} />
            promilia.wiki 角色页
          </button>
          <button
            type="button"
            onClick={() => void load()}
            disabled={loading}
            className="h-9 px-3 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-panel)] hover:bg-[var(--bg-elevated)] text-[12.5px] font-medium text-[var(--text-primary)] inline-flex items-center gap-1.5 cursor-pointer disabled:opacity-50"
          >
            <RefreshCw size={13} className={loading ? "animate-spin" : ""} />
            重新读取
          </button>
        </div>
      </div>

      {/* 模块 tab */}
      <div className="shrink-0 flex items-center gap-1.5">
        {(
          [
            { id: "characters", label: "角色图鉴", icon: Users },
            { id: "equipment", label: "装备图鉴", icon: Shield },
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
              {tab.label}
            </button>
          );
        })}
      </div>

      {loading && (
        <div className="flex-1 flex flex-col items-center justify-center gap-2 text-[13px] text-[var(--text-muted)]">
          <Loader2 size={20} className="animate-spin" />
          正在读取角色攻略…
        </div>
      )}

      {error && !loading && (
        <div
          className="rounded-xl border px-4 py-3 flex items-start gap-2.5 text-[13px]"
          style={{ borderColor: "var(--danger)", backgroundColor: "var(--danger-soft)" }}
        >
          <AlertCircle size={16} className="mt-0.5 shrink-0" style={{ color: "var(--danger)" }} />
          <div className="flex-1 min-w-0">
            <div className="font-semibold text-[var(--text-primary)]">角色攻略读取失败</div>
            <div className="text-[var(--text-secondary)] mt-0.5 break-all">{error}</div>
            <div className="text-[12px] text-[var(--text-muted)] mt-1">
              数据来自 public/character-guides.json，可用 tools/fetch_characters.py 重新抓取
            </div>
          </div>
        </div>
      )}

      {codexTab === "equipment" && <EquipmentCodexView />}

      {codexTab === "characters" && !loading && !error && current && (
        <div className="flex-1 min-h-0 grid grid-cols-1 lg:grid-cols-12 gap-4 overflow-hidden">
          {/* 左：角色列表 */}
          <aside className="lg:col-span-3 xl:col-span-3 h-full rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-panel)] flex flex-col overflow-hidden">
            <div className="p-3 border-b border-[var(--border-subtle)] space-y-2 shrink-0">
              <div className="relative">
                <Search className="w-3.5 h-3.5 text-[var(--text-muted)] absolute left-2.5 top-1/2 -translate-y-1/2" />
                <input
                  type="text"
                  value={keyword}
                  onChange={(e) => setKeyword(e.target.value)}
                  placeholder="搜索角色 / 标签"
                  className="w-full h-8 pl-8 pr-2 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[12.5px] text-[var(--text-primary)]"
                />
              </div>
              <div className="flex flex-wrap gap-1">
                {ROLES.map((r) => (
                  <button
                    key={r}
                    type="button"
                    onClick={() => setRole(r)}
                    className={`h-6.5 px-2 rounded-md border text-[11.5px] cursor-pointer ${
                      role === r
                        ? "bg-[var(--star-soft)] text-[var(--star)] border-[var(--star-border)]"
                        : "bg-[var(--bg-elevated)] text-[var(--text-secondary)] border-[var(--border-subtle)]"
                    }`}
                  >
                    {r}
                  </button>
                ))}
              </div>
            </div>
            <div className="flex-1 overflow-y-auto p-2 space-y-1">
              {filtered.map((hero) => {
                const active = hero.id === current.id;
                const stars = rarityValue(hero);
                return (
                  <button
                    key={hero.id}
                    type="button"
                    onClick={() => {
                      setSelectedId(hero.id);
                      setExpandedSkill(-1);
                    }}
                    className={`w-full p-2 rounded-xl border flex items-center gap-2.5 text-left cursor-pointer ${
                      active
                        ? "bg-[var(--bg-active)] border-[var(--accent)]"
                        : "bg-[var(--bg-elevated)]/40 border-transparent hover:bg-[var(--bg-hover)]"
                    }`}
                  >
                    <img
                      src={`/gacha-assets/avatars/${hero.id}.png`}
                      alt={hero.name}
                      className="w-9 h-9 rounded-lg object-cover shrink-0 border border-[var(--border-subtle)] bg-[var(--bg-panel)]"
                      onError={(event) => {
                        (event.currentTarget as HTMLImageElement).style.visibility = "hidden";
                      }}
                    />
                    <div className="min-w-0 flex-1">
                      <div className="flex items-center justify-between gap-1">
                        <span className="text-[13.5px] font-semibold text-[var(--text-primary)] truncate">
                          {hero.name}
                        </span>
                        <span
                          className="text-[10.5px] font-semibold px-1 rounded shrink-0"
                          style={{
                            backgroundColor: stars >= 5 ? "var(--star-soft)" : "var(--bg-panel)",
                            color: stars >= 5 ? "var(--star)" : "var(--text-secondary)",
                          }}
                        >
                          {stars}★
                        </span>
                      </div>
                      <div className="flex items-center gap-1 mt-0.5">
                        <span className="text-[10.5px] px-1 rounded bg-[var(--bg-panel)] text-[var(--text-secondary)] border border-[var(--border-subtle)]">
                          {hero.profession ?? "—"}
                        </span>
                        <ElementChip element={hero.elementMain} />
                        {hero.elementSub && <ElementChip element={hero.elementSub} />}
                      </div>
                    </div>
                  </button>
                );
              })}
              {filtered.length === 0 && (
                <div className="py-8 text-center text-[12px] text-[var(--text-muted)]">没有匹配的角色</div>
              )}
            </div>
          </aside>

          {/* 右：详情 */}
          <div className="lg:col-span-9 h-full overflow-y-auto pr-1 space-y-4">
            {/* 概览 */}
            <section className="az-card p-4 space-y-3">
              <div className="flex flex-wrap items-start gap-3">
                <img
                  src={`/gacha-assets/avatars/${current.id}.png`}
                  alt={current.name}
                  className="w-16 h-16 rounded-2xl object-cover border-2 border-[var(--star-border)] bg-[var(--bg-elevated)] shrink-0"
                  onError={(event) => {
                    (event.currentTarget as HTMLImageElement).style.visibility = "hidden";
                  }}
                />
                <div className="min-w-0 flex-1 space-y-1.5">
                  <div className="flex flex-wrap items-center gap-2">
                    <h2 className="text-[19px] font-bold text-[var(--text-primary)]">{current.name}</h2>
                    <span className="px-2 py-0.5 rounded-full text-[11.5px] font-semibold bg-[var(--star-soft)] text-[var(--star)]">
                      {current.rarity}
                    </span>
                    <span className="px-2 py-0.5 rounded-full text-[11.5px] font-semibold bg-[var(--bg-active)] text-[var(--accent)]">
                      {current.profession}
                    </span>
                    <ElementChip element={current.elementMain} />
                    {current.elementSub && <ElementChip element={current.elementSub} />}
                  </div>
                  {current.summary && (
                    <p className="text-[12.5px] text-[var(--text-secondary)] leading-relaxed">
                      {current.summary}
                    </p>
                  )}
                  <div className="flex flex-wrap gap-1">
                    {current.tags.map((tag) => (
                      <span
                        key={tag}
                        className="px-1.5 py-0.5 rounded text-[10.5px] bg-[var(--bg-elevated)] text-[var(--text-secondary)]"
                      >
                        {tag}
                      </span>
                    ))}
                  </div>
                </div>
              </div>

              <div className="grid grid-cols-2 md:grid-cols-4 gap-x-4 gap-y-1 text-[11.5px]">
                {current.attrs
                  .filter((attr) => !["稀有度", "职业", "主属性", "副属性"].includes(attr.label))
                  .map((attr) => (
                    <div key={attr.label} className="flex items-center justify-between gap-2">
                      <span className="text-[var(--text-muted)]">{attr.label}</span>
                      <span className="text-[var(--text-primary)] truncate">{attr.value}</span>
                    </div>
                  ))}
              </div>

              {materials && (
                <div className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)]/70 px-3 py-2 space-y-1">
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-[12px] font-semibold text-[var(--text-primary)]">
                      升级 / 突破材料
                    </span>
                    <span className="text-[10.5px] text-[var(--text-muted)]">
                      azurpromiliawiki · {CHARACTER_MATERIALS_UPDATED_AT}
                    </span>
                  </div>
                  <div className="flex flex-wrap gap-1.5 text-[11.5px]">
                    <span className="px-1.5 py-0.5 rounded bg-[var(--bg-panel)] text-[var(--text-primary)]">
                      周本 {materials.weekly.item} ×{materials.weekly.count}
                      <span className="text-[var(--text-muted)]">（{materials.weekly.boss}）</span>
                    </span>
                    {materials.totals.map((total) => (
                      <span
                        key={total.name}
                        className="px-1.5 py-0.5 rounded bg-[var(--bg-panel)] text-[var(--text-primary)] tabular"
                      >
                        {total.name} ×{total.count.toLocaleString("zh-CN")}
                      </span>
                    ))}
                  </div>
                </div>
              )}
            </section>

            {/* 技能 */}
            <section className="az-card p-4 space-y-2.5">
              <SectionTitle icon={Swords} title="技能" hint={`${current.skills.length} 个`} />
              <div className="space-y-1.5">
                {current.skills.map((skill, index) => {
                  const open = expandedSkill === index;
                  return (
                    <div key={`${skill.title}-${index}`} className="rounded-lg border border-[var(--border-subtle)]">
                      <button
                        type="button"
                        onClick={() => setExpandedSkill(open ? -1 : index)}
                        className="w-full flex items-center justify-between gap-2 px-2.5 py-1.5 text-left cursor-pointer"
                      >
                        <span className="text-[12.5px] font-semibold text-[var(--text-primary)]">
                          {skill.title}
                        </span>
                        <ChevronDown
                          size={13}
                          className={`text-[var(--text-muted)] ${open ? "rotate-180" : ""} transition-transform`}
                        />
                      </button>
                      {open && (
                        <div className="px-2.5 pb-2 text-[12px] text-[var(--text-secondary)] leading-relaxed whitespace-pre-line select-text">
                          {skill.body}
                        </div>
                      )}
                    </div>
                  );
                })}
              </div>
            </section>

            {/* 奇波与配队 */}
            <section className="az-card p-4 space-y-2.5">
              <SectionTitle icon={Sparkles} title="推荐奇波与配队" hint="promilia.wiki" />
              {current.fixedPet && (
                <div className="flex items-center gap-2 rounded-lg border border-[var(--star-border)] bg-[var(--star-soft)]/40 px-2.5 py-2">
                  <span className="text-[11px] font-semibold text-[var(--star)]">专武奇波</span>
                  <span className="text-[13px] font-bold text-[var(--text-primary)]">
                    {current.fixedPet.name}
                  </span>
                  <KiboJumpButton name={current.fixedPet.name} />
                </div>
              )}
              {current.formation.length > 0 ? (
                <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-4 gap-2">
                  {current.formation.map((slot) => (
                    <div
                      key={`${slot.slot}-${slot.name}`}
                      className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)]/60 px-2.5 py-2 space-y-1"
                    >
                      <div className="text-[10.5px] text-[var(--text-muted)]">
                        {slot.slot} 号位 · {slot.label ?? "—"}
                      </div>
                      <div className="flex items-center gap-1.5">
                        <span className="text-[12.5px] font-semibold text-[var(--text-primary)] truncate">
                          {slot.name}
                        </span>
                        <KiboJumpButton name={slot.name} />
                      </div>
                    </div>
                  ))}
                </div>
              ) : (
                <div className="text-[12px] text-[var(--text-muted)]">该角色暂无配队推荐</div>
              )}
            </section>

            {/* 灵子 */}
            <section className="az-card p-4 space-y-2.5">
              <SectionTitle icon={Gem} title="灵子推荐" hint="核心 + 备选" />
              <div className="space-y-2">
                <div className="flex flex-wrap items-center gap-1.5">
                  <span className="text-[11px] text-[var(--text-secondary)]">核心</span>
                  {current.souls.core.map((soul) => (
                    <span
                      key={soul.name}
                      className="px-2 py-0.5 rounded-md border border-[var(--star-border)] bg-[var(--star-soft)] text-[11.5px] text-[var(--text-primary)]"
                    >
                      {soul.name}
                      {soul.subtitle && (
                        <span className="text-[10px] text-[var(--text-muted)] ml-1">{soul.subtitle}</span>
                      )}
                    </span>
                  ))}
                  {current.souls.core.length === 0 && (
                    <span className="text-[11.5px] text-[var(--text-muted)]">—</span>
                  )}
                </div>
                {current.souls.alternatives.length > 0 && (
                  <div className="flex flex-wrap items-center gap-1.5">
                    <span className="text-[11px] text-[var(--text-secondary)]">备选</span>
                    {current.souls.alternatives.map((soul) => (
                      <span
                        key={soul.name}
                        className="px-2 py-0.5 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[11.5px] text-[var(--text-primary)]"
                      >
                        {soul.name}
                        {soul.subtitle && (
                          <span className="text-[10px] text-[var(--text-muted)] ml-1">{soul.subtitle}</span>
                        )}
                      </span>
                    ))}
                  </div>
                )}
              </div>
            </section>

            {/* 装备 */}
            <section className="az-card p-4 space-y-2.5">
              <SectionTitle icon={Coins} title="装备推荐" hint="三阶段" />
              <div className="grid grid-cols-1 md:grid-cols-3 gap-2.5">
                {current.gear.map((gearCase) => (
                  <div
                    key={gearCase.name}
                    className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)]/60 p-2.5 space-y-1.5"
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-[12.5px] font-semibold text-[var(--text-primary)]">
                        {gearCase.name}
                      </span>
                      {gearCase.recommendedLevel != null && (
                        <span className="text-[10.5px] text-[var(--text-muted)] tabular">
                          Lv.{gearCase.recommendedLevel}
                        </span>
                      )}
                    </div>
                    <div className="space-y-1">
                      {gearCase.items.map((item) => (
                        <div
                          key={`${gearCase.name}-${item.slot}-${item.name}`}
                          className="flex items-center justify-between gap-2 text-[11.5px]"
                        >
                          <span className="text-[var(--text-muted)] shrink-0 w-10">{item.slot}</span>
                          <span className="text-[var(--text-primary)] truncate text-right">{item.name}</span>
                        </div>
                      ))}
                    </div>
                  </div>
                ))}
              </div>
            </section>

            {/* 词条区间 */}
            {current.rarityRanges.length > 0 && (
              <section className="az-card p-4 space-y-2">
                <SectionTitle icon={UserRound} title="装备词条星级区间" hint="按等级段" />
                <div className="flex flex-wrap gap-1.5">
                  {current.rarityRanges.map((range) => (
                    <span
                      key={range.id ?? `${range.minLevel}-${range.maxLevel}`}
                      className="px-2 py-0.5 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[11px] text-[var(--text-secondary)] tabular"
                    >
                      Lv.{range.minLevel}~{range.maxLevel}
                      <span className="ml-1 text-[var(--text-primary)]">
                        {range.stars.join("/")}★
                      </span>
                    </span>
                  ))}
                </div>
              </section>
            )}

            <p className="text-[11px] text-[var(--text-muted)]">
              数据：{data?.source}（{data?.generatedAt}）· 角色攻略全权以该站为准
            </p>
          </div>
        </div>
      )}
    </div>
  );
}
