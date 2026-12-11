import { Fragment, useEffect, useMemo, useState } from "react";
import {
  AlertCircle,
  ArrowDownWideNarrow,
  ChevronDown,
  ChevronRight,
  Loader2,
  RefreshCw,
  Search,
} from "lucide-react";
import { KiboJumpButton } from "@/modules/gamedata/KiboJump";
import {
  elementColor,
  loadMountsData,
  MOVE_COLOR,
  speedTone,
  topSpeed,
  type MountEntry,
  type MountsData,
} from "@/data/mounts";

type SortKey = "top" | "run" | "fly" | "swim" | "no";

const SORT_LABEL: Record<SortKey, string> = {
  top: "最快速度",
  run: "陆行",
  fly: "飞行",
  swim: "游泳",
  no: "图鉴",
};

const MOVE_FILTERS = ["全部", "陆行", "飞行", "游泳", "滑翔"] as const;

function maxBy(mounts: MountEntry[], value: (m: MountEntry) => number): MountEntry[] {
  let best = 0;
  const out: MountEntry[] = [];
  for (const mount of mounts) {
    const v = value(mount);
    if (v <= 0) continue;
    if (v > best) {
      best = v;
      out.length = 0;
      out.push(mount);
    } else if (v === best) {
      out.push(mount);
    }
  }
  return out;
}

function acquisitionLabel(m: MountEntry): string {
  const source = m.acquisition.sources[0];
  if (m.fixed) return `固定 · ${source?.kind ?? "剧情 / 奖励"}`;
  if (m.acquisition.catchable) {
    return m.acquisition.maps.length > 0
      ? `可捕捉 · ${m.acquisition.maps.join("/")}`
      : "可捕捉";
  }
  return source ? source.kind : "—";
}

function ModeSpeedRows({ mount }: { mount: MountEntry }) {
  return (
    <div className="space-y-0.5">
      {mount.moves.map((mode) => {
        const speed = mount.modes[mode];
        if (!speed) return null;
        return (
          <div key={mode} className="flex items-baseline gap-1.5 whitespace-nowrap">
            <span
              className="text-[10.5px] px-1 rounded"
              style={{ color: MOVE_COLOR[mode] ?? "var(--text-secondary)", backgroundColor: "var(--bg-elevated)" }}
            >
              {mode}
            </span>
            <span className="tabular text-[11.5px] text-[var(--text-secondary)]">
              {speed.base ?? "—"}
              <span className="text-[var(--text-muted)]"> · </span>
              {speed.min ?? "—"}~{speed.max ?? "—"}
            </span>
          </div>
        );
      })}
    </div>
  );
}

export function MountPanel() {
  const [data, setData] = useState<MountsData | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [sortBy, setSortBy] = useState<SortKey>("top");
  const [move, setMove] = useState<string>("全部");
  const [fixedOnly, setFixedOnly] = useState(false);
  const [keyword, setKeyword] = useState("");
  const [expandedId, setExpandedId] = useState<string | null>(null);

  const load = useMemo(
    () => async () => {
      setLoading(true);
      setError(null);
      try {
        setData(await loadMountsData());
      } catch (err) {
        setError(String(err instanceof Error ? err.message : err));
      } finally {
        setLoading(false);
      }
    },
    [],
  );

  useEffect(() => {
    if (!data && !loading && !error) void load();
  }, [data, loading, error, load]);

  const rows = useMemo(() => {
    if (!data) return [];
    const kw = keyword.trim().toLowerCase();
    const list = data.mounts.filter((m) => {
      if (move !== "全部" && !m.moves.includes(move)) return false;
      if (fixedOnly && !m.fixed) return false;
      if (kw) {
        const haystack = [m.name, ...m.aliases, ...m.element, m.role, m.stage].join(" ").toLowerCase();
        if (!haystack.includes(kw)) return false;
      }
      return true;
    });
    const value = (m: MountEntry): number =>
      sortBy === "top"
        ? topSpeed(m)
        : sortBy === "run"
          ? (m.run ?? -1)
          : sortBy === "fly"
            ? (m.fly ?? -1)
            : sortBy === "swim"
              ? (m.swim ?? -1)
              : 0;
    return list.sort((a, b) => {
      if (sortBy === "no") {
        return (a.no ?? 9999) - (b.no ?? 9999) || a.name.localeCompare(b.name, "zh-CN");
      }
      return value(b) - value(a) || a.name.localeCompare(b.name, "zh-CN");
    });
  }, [data, move, fixedOnly, keyword, sortBy]);

  const fastest = useMemo(() => {
    if (!data) return { 陆行: [], 飞行: [], 游泳: [] } as Record<string, MountEntry[]>;
    return {
      陆行: maxBy(data.mounts.filter((m) => m.moves.includes("陆行")), (m) => m.run ?? 0),
      飞行: maxBy(data.mounts.filter((m) => m.moves.includes("飞行")), (m) => m.fly ?? 0),
      游泳: maxBy(data.mounts.filter((m) => m.moves.includes("游泳")), (m) => m.swim ?? 0),
    } as Record<string, MountEntry[]>;
  }, [data]);

  const fixedCount = useMemo(() => data?.mounts.filter((m) => m.fixed).length ?? 0, [data]);
  const uniqueNames = useMemo(() => new Set(data?.mounts.map((m) => m.name)).size, [data]);

  return (
    <div className="flex-1 min-w-0 flex flex-col gap-3 overflow-hidden">
      {loading && (
        <div className="flex-1 flex flex-col items-center justify-center gap-2 text-[13px] text-[var(--text-muted)]">
          <Loader2 size={20} className="animate-spin" />
          正在读取坐骑数据…
        </div>
      )}

      {error && !loading && (
        <div
          className="rounded-xl border px-4 py-3 flex items-start gap-2.5 text-[13px]"
          style={{ borderColor: "var(--danger)", backgroundColor: "var(--danger-soft)" }}
        >
          <AlertCircle size={16} className="mt-0.5 shrink-0" style={{ color: "var(--danger)" }} />
          <div className="flex-1 min-w-0">
            <div className="font-semibold text-[var(--text-primary)]">坐骑数据读取失败</div>
            <div className="text-[var(--text-secondary)] mt-0.5 break-all">{error}</div>
            <div className="text-[12px] text-[var(--text-muted)] mt-1">
              数据来自 public/mounts.json，可用 tools/fetch_mounts.py 重新生成
            </div>
          </div>
          <button
            type="button"
            onClick={() => void load()}
            className="h-8 px-3 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-panel)] text-[12.5px] font-medium inline-flex items-center gap-1.5 cursor-pointer shrink-0"
          >
            <RefreshCw size={13} />
            重试
          </button>
        </div>
      )}

      {!loading && !error && data && (
        <>
          {/* 口径说明 */}
          <div
            className="shrink-0 rounded-xl border px-3.5 py-2.5 text-[11.5px] leading-relaxed"
            style={{
              borderColor: "var(--border-strong)",
              backgroundColor: "var(--bg-elevated)",
              color: "var(--text-secondary)",
            }}
          >
            <div className="font-semibold text-[var(--text-primary)] mb-0.5">
              共 <strong className="text-[var(--star)]">{data.mounts.length}</strong> 个可骑乘形态 /{" "}
              <strong className="text-[var(--star)]">{uniqueNames}</strong> 只奇波，含森彩灵蝶、绒绒云、雷雷云等
              官方概率公示没有列出的坐骑
            </div>
            <div>
              速度是 Lv.1 / 饱腹充足的<strong className="text-[var(--text-primary)]">面板基准</strong>
              ，没有计入骑术加成；抓到后 = 基准 × {data.ratioMin}~{data.ratioMax}（{data.bands} 档随机）。
              表里写作「基准 · 抓到区间」，例如 900 · 828~990。
            </div>
            <div className="mt-0.5 text-[11px] text-[var(--text-muted)]">
              名单按客户端「骑乘类型」逐只核对，48 个鞍具 ID 全部覆盖；幻蝶 / 夜蝠是进化前形态，
              坐骑形态是<strong className="text-[var(--text-secondary)]">森彩灵蝶</strong> /
              <strong className="text-[var(--text-secondary)]">怯影之翼</strong>
              ，表里的「旧称」和搜索都能命中这两个名字。
            </div>
          </div>

          {/* 三大类最快 + 统计 */}
          <div className="shrink-0 grid grid-cols-2 md:grid-cols-4 gap-2">
            {(["陆行", "飞行", "游泳"] as const).map((kind) => {
              const best = fastest[kind] ?? [];
              const key = kind === "陆行" ? "run" : kind === "飞行" ? "fly" : "swim";
              const speed = best[0]?.[key] ?? null;
              return (
                <div key={kind} className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-panel)] px-3 py-2">
                  <div className="text-[11.5px]" style={{ color: MOVE_COLOR[kind] }}>
                    最快{kind}
                  </div>
                  <div className="text-[15px] font-bold text-[var(--text-primary)] truncate">
                    {best.length > 0 ? best.map((m) => m.name).join(" / ") : "—"}
                  </div>
                  <div className="text-[12px] tabular text-[var(--text-secondary)]">
                    {speed ? `基准 ${speed}` : "—"}
                  </div>
                </div>
              );
            })}
            <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-panel)] px-3 py-2">
              <div className="text-[11.5px] text-[var(--text-muted)]">固定速度坐骑</div>
              <div className="text-[15px] font-bold text-[var(--text-primary)] tabular">{fixedCount} 个</div>
              <div className="text-[12px] tabular text-[var(--text-secondary)]">剧情 / 牵绊奖励，不随机</div>
            </div>
          </div>

          {/* 筛选 */}
          <div className="shrink-0 flex flex-wrap items-center gap-2">
            <div className="relative">
              <Search className="w-3.5 h-3.5 text-[var(--text-muted)] absolute left-2.5 top-1/2 -translate-y-1/2" />
              <input
                type="text"
                value={keyword}
                onChange={(e) => setKeyword(e.target.value)}
                placeholder="搜索坐骑 / 旧名 / 属性"
                className="h-7.5 w-[200px] pl-8 pr-2 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[12px] text-[var(--text-primary)]"
              />
            </div>

            <div className="flex items-center gap-1">
              {MOVE_FILTERS.map((m) => (
                <button
                  key={m}
                  type="button"
                  onClick={() => setMove(m)}
                  className={`h-7 px-2 rounded-md border text-[11.5px] font-medium cursor-pointer ${
                    move === m
                      ? "bg-[var(--accent)] text-[var(--accent-fg)] border-[var(--accent)]"
                      : "bg-[var(--bg-elevated)] text-[var(--text-secondary)] border-[var(--border-subtle)]"
                  }`}
                >
                  {m}
                </button>
              ))}
            </div>

            <label className="inline-flex items-center gap-1.5 text-[12px] text-[var(--text-secondary)] cursor-pointer">
              <input
                type="checkbox"
                checked={fixedOnly}
                onChange={(e) => setFixedOnly(e.target.checked)}
                className="w-3.5 h-3.5 accent-[var(--accent)]"
              />
              只看固定速度
            </label>

            <div className="ml-auto flex items-center gap-1">
              <ArrowDownWideNarrow size={12} className="text-[var(--text-muted)]" />
              {(Object.keys(SORT_LABEL) as SortKey[]).map((k) => (
                <button
                  key={k}
                  type="button"
                  onClick={() => setSortBy(k)}
                  className={`h-7 px-2 rounded-md border text-[11.5px] cursor-pointer ${
                    sortBy === k
                      ? "bg-[var(--bg-active)] text-[var(--accent)] border-[var(--accent)]"
                      : "bg-[var(--bg-elevated)] text-[var(--text-secondary)] border-[var(--border-subtle)]"
                  }`}
                >
                  {SORT_LABEL[k]}
                </button>
              ))}
            </div>
          </div>

          {/* 坐骑表 */}
          <section className="flex-1 min-h-0 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-panel)] overflow-hidden">
            <div className="h-full overflow-auto">
              <table className="w-full border-collapse text-[12.5px]">
                <thead className="sticky top-0 z-10" style={{ backgroundColor: "var(--bg-elevated)" }}>
                  <tr>
                    <th className="w-[180px] px-3 py-2 text-left font-semibold text-[var(--text-secondary)] border-b border-[var(--border-subtle)]">
                      坐骑
                    </th>
                    <th className="w-[170px] px-2 py-2 text-left font-semibold text-[var(--text-secondary)] border-b border-[var(--border-subtle)]">
                      分类
                    </th>
                    <th className="w-[110px] px-2 py-2 text-left font-semibold text-[var(--text-secondary)] border-b border-[var(--border-subtle)]">
                      移动方式
                    </th>
                    <th className="w-[210px] px-2 py-2 text-left font-semibold text-[var(--text-secondary)] border-b border-[var(--border-subtle)]">
                      速度（基准 · 抓到区间）
                    </th>
                    <th
                      onClick={() => setSortBy("top")}
                      className={`w-[80px] px-2 py-2 text-center font-semibold border-b border-[var(--border-subtle)] cursor-pointer ${
                        sortBy === "top" ? "text-[var(--accent)]" : "text-[var(--text-secondary)]"
                      }`}
                    >
                      峰值
                    </th>
                    <th className="w-[150px] px-2 py-2 text-left font-semibold text-[var(--text-secondary)] border-b border-[var(--border-subtle)]">
                      骑乘技能
                    </th>
                    <th className="w-[150px] px-2 py-2 text-left font-semibold text-[var(--text-secondary)] border-b border-[var(--border-subtle)]">
                      获取
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {rows.map((m) => {
                    const peak = topSpeed(m);
                    const tone = speedTone(peak);
                    const expanded = expandedId === m.id;
                    return (
                      <Fragment key={m.id}>
                        <tr
                          onClick={() => setExpandedId(expanded ? null : m.id)}
                          className="border-b border-[var(--border-subtle)] hover:bg-[var(--bg-hover)] cursor-pointer"
                        >
                          <td className="px-3 py-1.5">
                            <div className="flex items-center gap-1.5">
                              {expanded ? (
                                <ChevronDown size={12} className="text-[var(--text-muted)] shrink-0" />
                              ) : (
                                <ChevronRight size={12} className="text-[var(--text-muted)] shrink-0" />
                              )}
                              <span className="text-[var(--text-primary)] font-medium">{m.name}</span>
                              <KiboJumpButton name={m.name} />
                            </div>
                            <div
                              className="text-[10.5px] text-[var(--text-muted)] tabular pl-[18px] truncate"
                              title={`${m.no ? `NO.${m.no}` : "特殊形态"}${
                                m.aliases.length > 0 ? ` · 旧称 ${m.aliases.join(" / ")}` : ""
                              }`}
                            >
                              {m.no ? `NO.${m.no}` : "特殊形态"}
                              {m.aliases.length > 0 && (
                                <span> · 旧称 {m.aliases.join(" / ")}</span>
                              )}
                            </div>
                          </td>
                          <td className="px-2 py-1.5">
                            <div className="flex flex-wrap items-center gap-1">
                              {m.element.map((el) => (
                                <span
                                  key={el}
                                  className="text-[10.5px] px-1 py-0.2 rounded font-medium"
                                  style={{ color: elementColor(el), backgroundColor: "var(--bg-elevated)" }}
                                >
                                  {el}
                                </span>
                              ))}
                              <span className="text-[10.5px] text-[var(--text-muted)]">
                                {m.stage} · {m.size} · {m.role}
                              </span>
                            </div>
                          </td>
                          <td className="px-2 py-1.5">
                            <div className="flex flex-wrap gap-1">
                              {m.moves.map((mv) => (
                                <span
                                  key={mv}
                                  className="text-[10.5px] px-1 py-0.2 rounded"
                                  style={{
                                    color: MOVE_COLOR[mv] ?? "var(--text-secondary)",
                                    backgroundColor: "var(--bg-elevated)",
                                  }}
                                >
                                  {mv}
                                </span>
                              ))}
                            </div>
                          </td>
                          <td className="px-2 py-1.5">
                            <ModeSpeedRows mount={m} />
                          </td>
                          <td className="px-2 py-1.5 text-center">
                            <span
                              className="inline-block min-w-[42px] px-1 py-0.5 rounded text-[12px] font-semibold tabular"
                              style={{ backgroundColor: tone.bg, color: tone.fg }}
                            >
                              {peak || "—"}
                            </span>
                            {m.fixed && (
                              <div className="text-[10px] text-[var(--star)] mt-0.5">固定</div>
                            )}
                          </td>
                          <td className="px-2 py-1.5 text-[11.5px]">
                            {m.skill ? (
                              <span
                                className="text-[var(--text-secondary)] line-clamp-2"
                                title={m.skill.desc ?? m.skill.name}
                              >
                                {m.skill.name}
                              </span>
                            ) : (
                              <span className="text-[var(--text-muted)]">—</span>
                            )}
                          </td>
                          <td className="px-2 py-1.5 text-[11px] text-[var(--text-muted)]">
                            <span title={m.acquisition.sources.map((s) => `${s.kind}：${s.title}`).join("\n")}>
                              {acquisitionLabel(m)}
                            </span>
                          </td>
                        </tr>
                        {expanded && (
                          <tr className="border-b border-[var(--border-subtle)] bg-[var(--bg-elevated)]/45">
                            <td colSpan={7} className="px-3 py-3">
                              <div className="grid grid-cols-1 lg:grid-cols-3 gap-4 text-[12px] leading-relaxed">
                                <div className="space-y-1.5">
                                  <div className="text-[11px] font-semibold text-[var(--text-muted)]">图鉴资料</div>
                                  <div className="text-[var(--text-secondary)]">
                                    种族：<span className="text-[var(--text-primary)]">{m.race}</span>
                                  </div>
                                  <div className="text-[var(--text-secondary)]">
                                    身高 / 体型：
                                    <span className="text-[var(--text-primary)]">
                                      {m.height} · {m.size}
                                    </span>
                                  </div>
                                  <div className="text-[var(--text-secondary)]">
                                    家园工种：
                                    <span className="text-[var(--text-primary)]">
                                      {m.homestead.length > 0 ? m.homestead.join(" / ") : "—"}
                                    </span>
                                  </div>
                                  <div className="text-[var(--text-secondary)]">
                                    进化链：
                                    <span className="text-[var(--text-primary)]">
                                      {m.evolution.length > 0
                                        ? m.evolution.map((n) => `${n.name}(${n.stage})`).join(" → ")
                                        : "无进化"}
                                    </span>
                                  </div>
                                </div>
                                <div className="space-y-1.5">
                                  <div className="text-[11px] font-semibold text-[var(--text-muted)]">特性</div>
                                  {m.traits.length > 0 ? (
                                    m.traits.map((t) => (
                                      <div key={t.name}>
                                        <span className="text-[var(--star)] font-medium">{t.name}</span>
                                        <span className="text-[var(--text-secondary)]">：{t.desc}</span>
                                      </div>
                                    ))
                                  ) : (
                                    <div className="text-[var(--text-muted)]">—</div>
                                  )}
                                </div>
                                <div className="space-y-1.5">
                                  <div className="text-[11px] font-semibold text-[var(--text-muted)]">骑乘技能</div>
                                  {m.skill ? (
                                    <div>
                                      <span className="text-[var(--accent)] font-medium">{m.skill.name}</span>
                                      <div className="text-[var(--text-secondary)] whitespace-pre-line">
                                        {m.skill.desc}
                                      </div>
                                    </div>
                                  ) : (
                                    <div className="text-[var(--text-muted)]">—</div>
                                  )}
                                  <div className="text-[11px] font-semibold text-[var(--text-muted)] pt-1">
                                    获取方式
                                  </div>
                                  {m.acquisition.sources.length > 0 ? (
                                    <div className="text-[var(--text-secondary)]">
                                      {m.acquisition.sources.map((s) => `${s.kind}：${s.title}`).join("；")}
                                    </div>
                                  ) : (
                                    <div className="text-[var(--text-muted)]">—</div>
                                  )}
                                  {m.acquisition.evolvesFrom.length > 0 && (
                                    <div className="text-[var(--text-secondary)]">
                                      进化自：
                                      {m.acquisition.evolvesFrom
                                        .map((e) => `${e.name}${e.level ? ` Lv.${e.level}` : ""}`)
                                        .join("、")}
                                    </div>
                                  )}
                                </div>
                              </div>
                            </td>
                          </tr>
                        )}
                      </Fragment>
                    );
                  })}
                </tbody>
              </table>
              {rows.length === 0 && (
                <div className="py-12 text-center text-[12.5px] text-[var(--text-muted)]">
                  没有符合条件的坐骑
                </div>
              )}
            </div>
          </section>

          <p className="shrink-0 text-[11px] text-[var(--text-muted)]">
            数据：{data.source}（{data.generatedAt} 生成，客户端 {data.clientVersion}）· 点任意一行展开种族、特性、进化链与获取方式。
          </p>
        </>
      )}
    </div>
  );
}
