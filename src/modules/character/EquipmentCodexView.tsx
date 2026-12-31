import { equipmentIndex, slots } from "@/data/equipmentIndex";
import { useMemo, useState } from "react";
import { Search, Sword } from "lucide-react";
import { ELEMENT_COLORS } from "@/types/kibo";
import { WikiDataUpdateButton } from "@/components/WikiDataUpdateButton";
import { useWikiData, wikiImageUrl } from "@/services/wikiData";
import {
  EQUIPMENT_DUNGEONS,
  EQUIPMENT_ELEMENT_ORDER,
  EQUIPMENT_PAIRS,
  EQUIPMENT_SETS,
  dungeonInfo,
  setsDroppingFrom,
  weaponsOfDungeon,
  weaponIconPath,
  setIconPath,
  type EquipmentElement,
  type EquipmentSet,
  type EquipmentWeapon,
} from "@/data/equipmentCodex";

const NEUTRAL_ELEMENT_STYLE = { bg: "rgba(148, 163, 184, 0.16)", fg: "#CBD5E1" };

function elementStyle(element: string) {
  return ELEMENT_COLORS[element] ?? NEUTRAL_ELEMENT_STYLE;
}

function ElementChip({ element }: { element: string }) {
  const style = elementStyle(element);
  return (
    <span
      className="inline-flex items-center justify-center px-1.5 py-0.5 rounded text-[11.5px] font-semibold leading-none"
      style={{ backgroundColor: style.bg, color: style.fg }}
    >
      {element}
    </span>
  );
}

function matchesText(query: string, parts: Array<string | undefined>) {
  if (!query) return true;
  const haystack = parts.filter(Boolean).join(" ").toLowerCase();
  return haystack.includes(query);
}

export function EquipmentCodexView() {
  const [query, setQuery] = useState("");
  const [elementFilter, setElementFilter] = useState<EquipmentElement | "all">("all");

  const keyword = query.trim().toLowerCase();
  const catalog = useWikiData().equipment?.sections.equipment;
  const onlineEquipment = useMemo(() => catalog?.filter(row =>
    row.facets["稀有度"]?.includes("5星") ?? row.subtitle.includes("5星")), [catalog]);
  const wikiWeapons = useMemo(() => new Map(
    (onlineEquipment ?? []).filter((item) => item.category === "武器").map((item) => [item.name, item]),
  ), [onlineEquipment]);
  const wikiSets = useMemo(() => new Map((onlineEquipment ?? [])
    .filter((item) => item.category === "上装" && item.facets["套装"]?.length)
    .flatMap((item) => item.facets["套装"].map((name) => [name, item] as const))), [onlineEquipment]);
  const wikiWeaponIcon = (weapon: EquipmentWeapon) =>
    wikiImageUrl(wikiWeapons.get(weapon.name)?.image) ?? weaponIconPath(weapon);
  const wikiSetIcon = (set: EquipmentSet) =>
    wikiImageUrl(wikiSets.get(set.name)?.image) ?? setIconPath(set);
  const [slot, setSlot] = useState("全部");
  const items = useMemo(() => equipmentIndex(onlineEquipment), [onlineEquipment]);
  const filtered = useMemo(() => items.filter(item =>
    (elementFilter==="all" || item.facets["元素"]?.some(e=>e===elementFilter || (elementFilter==="无" && e==="无元素加成"))) &&
    keyword.split(/\s+/).every(word=>item.search.includes(word))
  ),[items,keyword,elementFilter]);
  const visible = filtered.filter(item => slot==="全部" || item.category===slot);

  const weaponMatches = useMemo(() => {
    return (weapon: EquipmentWeapon) => {
      if (elementFilter !== "all" && weapon.element !== elementFilter) return false;
      const info = dungeonInfo(weapon.dungeon);
      return matchesText(keyword, [
        weapon.name,
        weapon.subStat,
        weapon.dungeon,
        info?.alias,
        ...weapon.skills,
      ]);
    };
  }, [elementFilter, keyword]);

  const setMatches = useMemo(() => {
    return (set: EquipmentSet) => {
      if (elementFilter !== "all" && !set.elements.includes(elementFilter)) return false;
      return matchesText(keyword, [
        set.name,
        set.twoPiece,
        set.fourPiece,
        set.topDungeon,
        set.bottomDungeon,
        dungeonInfo(set.topDungeon)?.alias,
        dungeonInfo(set.bottomDungeon)?.alias,
      ]);
    };
  }, [elementFilter, keyword]);

  const dungeonMatches = useMemo(() => {
    return (dungeon: string) => {
      const info = dungeonInfo(dungeon);
      const weapons = weaponsOfDungeon(dungeon);
      const sets = setsDroppingFrom(dungeon).map((hit) => hit.set);
      const textHit = matchesText(keyword, [
        dungeon,
        info?.alias,
        ...weapons.map((w) => w.name),
        ...sets.map((s) => s.name),
      ]);
      if (filtered.some(item=>item.rarity==="5星" && item.dungeons.includes(dungeon))) return true;
      if (!textHit) return false;
      if (elementFilter === "all") return true;
      return (
        weapons.some((w) => w.element === elementFilter) ||
        sets.some((s) => s.elements.includes(elementFilter))
      );
    };
  }, [elementFilter, keyword, filtered]);

  const weaponRows = useMemo(() => {
    const rows: Array<{
      dungeon: string;
      weapon: EquipmentWeapon;
      first: boolean;
      span: number;
    }> = [];
    for (const dungeon of EQUIPMENT_DUNGEONS) {
      const weapons = weaponsOfDungeon(dungeon.name).filter(weaponMatches);
      if (weapons.length === 0) continue;
      weapons.forEach((weapon, index) => {
        rows.push({ dungeon: dungeon.name, weapon, first: index === 0, span: weapons.length });
      });
    }
    return rows;
  }, [weaponMatches]);

  const visibleSets = useMemo(
    () => EQUIPMENT_SETS.filter(setMatches),
    [setMatches],
  );

  const visiblePairs = useMemo(
    () =>
      EQUIPMENT_PAIRS.map((pair) => ({
        pair,
        dungeons: pair.dungeons.filter(dungeonMatches),
      })).filter((entry) => entry.dungeons.length > 0),
    [dungeonMatches],
  );

  const weaponCount = items.filter(item=>item.category==="武器").length;
  const setCount = EQUIPMENT_SETS.length;
  const pairCount = EQUIPMENT_PAIRS.length;

  return (
    <div className="flex-1 min-h-0 overflow-y-auto pr-1 space-y-4">
      {/* Header & filters */}
      <section className="az-card p-5 space-y-3.5">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="flex items-center gap-3 min-w-0">
            <div className="w-10 h-10 rounded-xl bg-[var(--bg-active)] border border-[var(--border-subtle)] flex items-center justify-center text-[var(--accent)] shrink-0">
              <Sword size={20} />
            </div>
            <h2 className="text-[20px] font-bold text-[var(--text-primary)]">装备图鉴</h2>
          </div>
          <div className="flex items-center gap-1.5 text-[11.5px] text-[var(--text-secondary)] shrink-0">
            <WikiDataUpdateButton scope="equipment" />
            <span className="px-2 py-0.5 rounded-full border border-[var(--border-subtle)] bg-[var(--bg-elevated)] tabular">
              {pairCount} 组双本
            </span>
            <span className="px-2 py-0.5 rounded-full border border-[var(--border-subtle)] bg-[var(--bg-elevated)] tabular">
              {weaponCount} 武器
            </span>
            <span className="px-2 py-0.5 rounded-full border border-[var(--border-subtle)] bg-[var(--bg-elevated)] tabular">
              {setCount} 套装
            </span>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <div className="relative flex-1 min-w-[220px] max-w-[360px]">
            <Search className="w-4 h-4 text-[var(--text-muted)] absolute left-3 top-1/2 -translate-y-1/2" />
            <input
              type="text"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="搜索装备名、部位、套装、副本或委托名…"
              className="w-full h-8.5 pl-9 pr-3 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[13px] text-[var(--text-primary)]"
            />
          </div>

          <div className="flex flex-wrap items-center gap-1.5">
            <button
              type="button"
              onClick={() => setElementFilter("all")}
              className={`h-7 px-2.5 rounded-md text-[12px] font-medium border cursor-pointer ${
                elementFilter === "all"
                  ? "bg-[var(--accent)] text-[var(--accent-fg)] border-[var(--accent)]"
                  : "bg-[var(--bg-elevated)] text-[var(--text-secondary)] border-[var(--border-subtle)]"
              }`}
            >
              全部属性
            </button>
            {EQUIPMENT_ELEMENT_ORDER.map((element) => {
              const active = elementFilter === element;
              const style = elementStyle(element);
              return (
                <button
                  key={element}
                  type="button"
                  onClick={() => setElementFilter(active ? "all" : element)}
                  className="h-7 px-2 rounded-md text-[12px] font-semibold border cursor-pointer"
                  style={{
                    backgroundColor: active ? style.fg : style.bg,
                    borderColor: style.fg,
                    color: active ? "#0B1220" : style.fg,
                  }}
                >
                  {element}
                </button>
              );
            })}
          </div>
        </div>
      </section>

      <section className="az-card p-4 space-y-3">
        <div className="flex flex-wrap items-center gap-2">
          <h3 className="font-semibold text-[15px] mr-2">五星装备 · {visible.length} / {items.length}</h3>
          {["全部",...slots].map(type => (
            <button type="button" key={type} aria-pressed={slot===type} onClick={()=>setSlot(type)}
              className={`px-3 py-1.5 rounded-lg text-[13px] cursor-pointer ${slot===type ? "bg-[var(--accent)] text-[var(--accent-fg)]" : "bg-[var(--bg-elevated)] text-[var(--text-secondary)]"}`}>
              {type} {type==="全部"?filtered.length:filtered.filter(i=>i.category===type).length}
            </button>
          ))}

        </div>
        <div key={slot+keyword+elementFilter} className="overflow-auto max-h-[48vh]">
          <table className="text-left text-[13px] w-full min-w-[610px]">
            <thead className="sticky top-0 bg-[var(--bg-elevated)] text-[var(--text-secondary)]">
              <tr>{["装备名称","部位","元素","所属套装","副本 / 获取途径"].map(h=><th key={h} className="p-2">{h}</th>)}</tr>
            </thead>
            <tbody key={slot+keyword+elementFilter}>
              {visible.map(item=>{
                const image=item.localIcon ?? wikiImageUrl(item.image);
                return <tr key={item.id} className="border-b border-[var(--border-subtle)] hover:bg-[var(--bg-hover)]">
                  <td className="p-2"><a href={item.url} target="_blank" rel="noreferrer" className="flex items-center gap-2 font-semibold hover:text-[var(--accent)]">
                    {image && <img src={image} loading="lazy" alt="" className="size-8 object-contain"/>}{item.name}
                  </a></td>
                  <td className="p-2">{item.category}</td>
                  <td className="p-2">{item.facets["元素"]?.map(e=><ElementChip key={e} element={e==="无元素加成"?"无":e}/>)}</td>
                  <td className="p-2">{item.sets.join("、") || "无套装"}</td>
                  <td className="p-2">{item.dungeons.length ? item.dungeons.map(d=>
                    <div key={d}>{d} <span className="text-xs text-[var(--text-muted)]">{dungeonInfo(d)?.alias}</span></div>
                  ) : item.source}</td>
                </tr>;
              })}
            </tbody>
          </table>
          {!visible.length && <p className="text-center py-6 text-sm">没有匹配的单件装备</p>}
        </div>
      </section>

      {slot==="全部" && <>
      {/* Acquisition routes */}
      <section className="space-y-2.5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h3 className="text-[15px] font-bold text-[var(--text-primary)]">五星装备 · 双副本组合</h3>
        </div>

        {visiblePairs.length === 0 ? (
          <div className="rounded-xl border border-dashed border-[var(--border-strong)] px-4 py-8 text-center text-[13px] text-[var(--text-muted)]">
            没有匹配的副本组合，试试清空搜索或切换属性。
          </div>
        ) : (
          <div className="grid grid-cols-1 xl:grid-cols-2 gap-3">
            {visiblePairs.map(({ pair, dungeons }) => (
              <div
                key={pair.id}
                className="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-panel)] p-4 space-y-3"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex flex-wrap items-center gap-2 min-w-0">
                    <span className="text-[11.5px] font-semibold px-2 py-0.5 rounded bg-[var(--bg-active)] text-[var(--accent)]">
                      组合
                    </span>
                    <span className="text-[14.5px] font-bold text-[var(--text-primary)] truncate">
                      {pair.dungeons.join(" + ")}
                    </span>
                  </div>
                  <div className="flex flex-wrap items-center gap-1.5">
                    {pair.setNames.map((name) => (
                      <span
                        key={name}
                        className="text-[11.5px] px-2 py-0.5 rounded-full border border-[var(--star-border)] bg-[var(--star-soft)] text-[var(--star)] font-semibold"
                      >
                        {name}
                      </span>
                    ))}
                  </div>
                </div>

                <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
                  {dungeons.map((dungeon) => {
                    const info = dungeonInfo(dungeon);
                    const weapons = weaponsOfDungeon(dungeon).filter(weaponMatches);
                    const drops = visible.filter(item=>item.rarity==="5星" && item.category!=="武器" && item.dungeons.includes(dungeon));
                    return (
                      <div
                        key={dungeon}
                        className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)]/60 p-3 space-y-2"
                      >
                        <div className="flex flex-wrap items-baseline gap-1.5">
                          <span className="text-[13.5px] font-bold text-[var(--text-primary)]">
                            {dungeon}
                          </span>
                          {info?.alias && (
                            <span className="text-[11.5px] text-[var(--text-muted)]">
                              （{info.alias}）
                            </span>
                          )}
                        </div>

                        <div className="space-y-1">
                          <div className="text-[11px] text-[var(--text-muted)]">武器</div>
                          <div className="flex flex-wrap gap-1.5">
                            {weapons.length === 0 ? (
                              <span className="text-[12px] text-[var(--text-muted)]">—</span>
                            ) : (
                              weapons.map((weapon) => (
                                <span
                                  key={weapon.name}
                                  className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-panel)] text-[12px] text-[var(--text-primary)]"
                                >
                                  <img
                                    src={wikiWeaponIcon(weapon)}
                                    alt={weapon.name}
                                    loading="lazy"
                                    className="w-5 h-5 rounded object-contain shrink-0"
                                  />
                                  <ElementChip element={weapon.element} />
                                  {weapon.name}
                                </span>
                              ))
                            )}
                          </div>
                        </div>

                        <div className="space-y-1">
                          <div className="text-[11px] text-[var(--text-muted)]">套装部件</div>
                          <div className="space-y-0.5">
                            {drops.length === 0 ? (
                              <span className="text-[12px] text-[var(--text-muted)]">—</span>
                            ) : (
                              drops.map(item => (
                                <div key={item.id} className="flex items-center gap-2 text-[12px] py-0.5">
                                  <span className="text-[var(--accent)]">{item.category}</span>
                                  <img src={item.localIcon ?? wikiImageUrl(item.image) ?? undefined} loading="lazy" alt="" className="size-7 shrink-0 object-contain" />
                                  <strong>{item.name}</strong>
                                  <span className="ml-auto text-[var(--text-secondary)]">{item.sets.join("、")}</span>
                                </div>
                              ))
                            )}
                          </div>
                        </div>
                      </div>
                    );
                  })}
                </div>
              </div>
            ))}
          </div>
        )}
      </section>

      {/* Weapon pool */}
      <section className="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-panel)] overflow-hidden">
        <div className="px-4 py-3 border-b border-[var(--border-subtle)] flex flex-wrap items-center justify-between gap-2">
          <h3 className="text-[15px] font-bold text-[var(--text-primary)]">武器池</h3>
          <span className="text-[12px] text-[var(--text-muted)] tabular">
            {weaponRows.length} 条
          </span>
        </div>
        <div className="overflow-x-auto">
          <table className="w-full min-w-[1000px] border-collapse text-left text-[12.5px]">
            <thead className="bg-[var(--bg-elevated)] text-[12px] font-semibold text-[var(--text-secondary)]">
              <tr>
                <th className="py-2.5 px-3 w-[116px]">副本</th>
                <th className="py-2.5 px-3 w-[180px]">武器名</th>
                <th className="py-2.5 px-3 w-[84px]">主词条属性</th>
                <th className="py-2.5 px-3 w-[130px]">副词条</th>
                {[1, 2, 3, 4, 5].map((n) => (
                  <th key={n} className="py-2.5 px-3 w-[120px]">
                    技能{n}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody className="divide-y divide-[var(--border-subtle)]">
              {weaponRows.length === 0 ? (
                <tr>
                  <td colSpan={9} className="py-10 text-center text-[13px] text-[var(--text-muted)]">
                    没有匹配的武器。
                  </td>
                </tr>
              ) : (
                weaponRows.map(({ dungeon, weapon, first, span }) => {
                  const info = dungeonInfo(dungeon);
                  return (
                    <tr key={`${dungeon}-${weapon.name}`} className="hover:bg-[var(--bg-hover)]">
                      {first && (
                        <td
                          rowSpan={span}
                          className="py-2.5 px-3 align-middle text-[13px] font-semibold text-[var(--text-primary)] bg-[var(--bg-elevated)]/40"
                        >
                          <div>{dungeon}</div>
                          {info?.alias && (
                            <div className="text-[11px] font-normal text-[var(--text-muted)] mt-0.5">
                              {info.alias}
                            </div>
                          )}
                        </td>
                      )}
                      <td className="py-2.5 px-3 font-semibold text-[var(--text-primary)]">
                        <div className="flex items-center gap-2 min-w-0">
                          <img
                            src={wikiWeaponIcon(weapon)}
                            alt={weapon.name}
                            loading="lazy"
                            className="w-8 h-8 rounded-md object-contain bg-[var(--bg-elevated)] border border-[var(--border-subtle)] shrink-0"
                          />
                          <span className="truncate">{weapon.name}</span>
                        </div>
                      </td>
                      <td className="py-2.5 px-3">
                        <ElementChip element={weapon.element} />
                      </td>
                      <td className="py-2.5 px-3 text-[var(--text-secondary)]">{weapon.subStat}</td>
                      {[0, 1, 2, 3, 4].map((idx) => (
                        <td
                          key={idx}
                          className="py-2.5 px-3 text-[var(--text-secondary)] whitespace-nowrap"
                        >
                          {weapon.skills[idx] ?? "—"}
                        </td>
                      ))}
                    </tr>
                  );
                })
              )}
            </tbody>
          </table>
        </div>
      </section>

      {/* Set codex */}
      <section className="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-panel)] overflow-hidden">
        <div className="px-4 py-3 border-b border-[var(--border-subtle)] flex flex-wrap items-center justify-between gap-2">
          <h3 className="text-[15px] font-bold text-[var(--text-primary)]">五星套装图鉴</h3>
          <span className="text-[12px] text-[var(--text-muted)] tabular">
            {visibleSets.length} 套
          </span>
        </div>
        <div className="overflow-x-auto">
          <table className="w-full min-w-[1080px] border-collapse text-left text-[12.5px]">
            <thead className="bg-[var(--bg-elevated)] text-[12px] font-semibold text-[var(--text-secondary)]">
              <tr>
                <th className="py-2.5 px-3 w-[150px]">套装</th>
                <th className="py-2.5 px-3 w-[190px]">2 件套效果</th>
                <th className="py-2.5 px-3">4 件套效果</th>
                <th className="py-2.5 px-3 w-[150px]">适配属性</th>
                <th className="py-2.5 px-3 w-[110px]">上装副本</th>
                <th className="py-2.5 px-3 w-[110px]">下装副本</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[var(--border-subtle)]">
              {visibleSets.length === 0 ? (
                <tr>
                  <td colSpan={6} className="py-10 text-center text-[13px] text-[var(--text-muted)]">
                    没有匹配的套装。
                  </td>
                </tr>
              ) : (
                visibleSets.map((set) => (
                  <tr key={set.name} className="hover:bg-[var(--bg-hover)] align-top">
                    <td className="py-2.5 px-3 font-semibold text-[var(--text-primary)]">
                      <div className="flex items-center gap-2 min-w-0">
                        <img
                          src={wikiSetIcon(set)}
                          alt={set.name}
                          loading="lazy"
                          className="w-9 h-9 rounded-md object-contain bg-[var(--bg-elevated)] border border-[var(--border-subtle)] shrink-0"
                        />
                        <span className="truncate">{set.name}</span>
                      </div>
                    </td>
                    <td className="py-2.5 px-3 text-[var(--text-secondary)]">{set.twoPiece}</td>
                    <td className="py-2.5 px-3 text-[var(--text-secondary)] leading-relaxed">
                      {set.fourPiece}
                    </td>
                    <td className="py-2.5 px-3">
                      <div className="flex flex-wrap gap-1">
                        {set.elements.map((element) => (
                          <ElementChip key={element} element={element} />
                        ))}
                      </div>
                    </td>
                    <td className="py-2.5 px-3 text-[var(--text-primary)]">
                      <strong>{items.find(i=>i.rarity==="5星" && i.category==="上装" && i.sets.includes(set.name))?.name}</strong><div>{set.topDungeon}</div>
                      <div className="text-[11px] text-[var(--text-muted)]">
                        {dungeonInfo(set.topDungeon)?.alias}
                      </div>
                    </td>
                    <td className="py-2.5 px-3 text-[var(--text-primary)]">
                      <strong>{items.find(i=>i.rarity==="5星" && i.category==="下装" && i.sets.includes(set.name))?.name}</strong><div>{set.bottomDungeon}</div>
                      <div className="text-[11px] text-[var(--text-muted)]">
                        {dungeonInfo(set.bottomDungeon)?.alias}
                      </div>
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </section>
      </>}
    </div>
  );
}
