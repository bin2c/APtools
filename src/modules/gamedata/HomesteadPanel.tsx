import { useEffect, useMemo, useState } from "react";
import {
  AlertCircle,
  ArrowDownWideNarrow,
  Axe,
  Droplets,
  Flame,
  Hammer,
  Heart,
  Loader2,
  Pickaxe,
  RefreshCw,
  Search,
  Sparkles,
  Sprout,
  Wrench,
} from "lucide-react";
import { KiboJumpButton } from "@/modules/gamedata/KiboJump";
import {
  loadHomesteadData,
  scoreTone,
  SIZE_RULES,
  type HomesteadCurveEffect,
  type HomesteadData,
  type HomesteadKibo,
} from "@/data/homesteadKibos";

const JOB_ICON: Record<string, typeof Flame> = {
  燃火: Flame,
  手工: Hammer,
  伐木: Axe,
  元素: Sparkles,
  耕作: Sprout,
  浇水: Droplets,
  采矿: Pickaxe,
  照料: Heart,
  锻造: Wrench,
};

const SIZE_ORDER: Record<string, number> = { 小型: 0, 中型: 1, 大型: 2, 超大型: 3 };

const SIZE_CHIP: Record<string, string> = {
  小型: "var(--success)",
  中型: "var(--accent)",
  大型: "var(--warning)",
  超大型: "var(--star)",
};

const EFFECT_KEYS = ["加工", "锻造", "采集与牧场", "浇水", "孵化", "耕作"];

function effectOf(data: HomesteadData, score: number, key: string): HomesteadCurveEffect | null {
  const row = data.curve.find((r) => r.score === score);
  if (!row) return null;
  const value = row[key];
  if (!value || typeof value === "number") return null;
  return value;
}

function formatEffect(effect: HomesteadCurveEffect | null): string {
  if (!effect) return "—";
  const shorten =
    typeof effect.shorten === "number" ? `${(effect.shorten * 100).toFixed(1)}%` : null;
  const ui = effect.ui === null || effect.ui === undefined ? null : String(effect.ui);
  const mult = effect.mult === null || effect.mult === undefined ? null : String(effect.mult);
  if (shorten) return mult ? `缩短 ${shorten} · 等效 ${mult}` : `缩短 ${shorten}`;
  if (ui) return `界面显示 ${ui}${mult ? ` · ${mult}` : ""}`;
  return mult ?? "—";
}

export function HomesteadPanel() {
  const [data, setData] = useState<HomesteadData | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [job, setJob] = useState<string>("照料");
  const [size, setSize] = useState<string>("all");
  const [codexOnly, setCodexOnly] = useState(true);
  const [keyword, setKeyword] = useState("");
  const [sortBy, setSortBy] = useState<string>("照料");
  const [world, setWorld] = useState<string>("世界 4~7");

  const load = useMemo(
    () => async () => {
      setLoading(true);
      setError(null);
      try {
        setData(await loadHomesteadData());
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

  /** 每个工种的最高分与 T0 名单 */
  const jobTop = useMemo(() => {
    if (!data) return [] as Array<{ job: string; max: number; names: HomesteadKibo[] }>;
    return data.jobs.map((j) => {
      const scored = data.kibos.filter((k) => typeof k.scores[j] === "number");
      const max = scored.reduce((acc, k) => Math.max(acc, k.scores[j]), 0);
      const names = scored
        .filter((k) => k.scores[j] === max)
        .sort(
          (a, b) =>
            (SIZE_ORDER[a.size ?? "小型"] ?? 9) - (SIZE_ORDER[b.size ?? "小型"] ?? 9) ||
            a.name.localeCompare(b.name, "zh-CN"),
        );
      return { job: j, max, names };
    });
  }, [data]);

  const rows = useMemo(() => {
    if (!data) return [];
    const kw = keyword.trim();
    const list = data.kibos.filter((k) => {
      if (codexOnly && !k.codex) return false;
      if (size !== "all" && k.size !== size) return false;
      if (kw && !k.name.includes(kw) && !(k.evo ?? "").includes(kw)) return false;
      return true;
    });
    return list.sort((a, b) => {
      const sa = a.scores[sortBy] ?? -1;
      const sb = b.scores[sortBy] ?? -1;
      if (sb !== sa) return sb - sa;
      const ja = a.jobCount ?? 9;
      const jb = b.jobCount ?? 9;
      if (ja !== jb) return ja - jb;
      return (SIZE_ORDER[a.size ?? "小型"] ?? 9) - (SIZE_ORDER[b.size ?? "小型"] ?? 9);
    });
  }, [data, codexOnly, size, keyword, sortBy]);

  const selectedTop = jobTop.find((t) => t.job === job);
  const effectScore = selectedTop?.max ?? 70;

  const worldBonus = data?.worldBonus.find((w) => w.world === world) ?? { upper: 0, lower: 0 };
  const cap = data?.scoreCap ?? 100;
  const boost = (base: number) => Math.min(base + worldBonus.upper, cap);

  return (
    <div className="flex-1 min-w-0 flex flex-col gap-3 overflow-hidden">
      {loading && (
        <div className="flex-1 flex flex-col items-center justify-center gap-2 text-[13px] text-[var(--text-muted)]">
          <Loader2 size={20} className="animate-spin" />
          正在读取家园奇波数据…
        </div>
      )}

      {error && !loading && (
        <div
          className="rounded-xl border px-4 py-3 flex items-start gap-2.5 text-[13px]"
          style={{ borderColor: "var(--danger)", backgroundColor: "var(--danger-soft)" }}
        >
          <AlertCircle size={16} className="mt-0.5 shrink-0" style={{ color: "var(--danger)" }} />
          <div className="flex-1 min-w-0">
            <div className="font-semibold text-[var(--text-primary)]">家园奇波数据读取失败</div>
            <div className="text-[var(--text-secondary)] mt-0.5 break-all">{error}</div>
            <div className="text-[12px] text-[var(--text-muted)] mt-1">
              数据来自 public/homestead-kibos.json，可用 tools/fetch_homestead_kibos.py 重新生成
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
          {/* 9 工种速查 */}
          <div className="shrink-0 grid grid-cols-3 md:grid-cols-5 xl:grid-cols-9 gap-2">
            {jobTop.map(({ job: j, max, names }) => {
              const Icon = JOB_ICON[j] ?? Sparkles;
              const active = job === j;
              return (
                <button
                  key={j}
                  type="button"
                  onClick={() => {
                    setJob(j);
                    setSortBy(j);
                  }}
                  className={`text-left rounded-xl border px-2.5 py-2 cursor-pointer ${
                    active ? "" : "hover:border-[var(--border-strong)]"
                  }`}
                  style={{
                    backgroundColor: active ? "var(--bg-active)" : "var(--bg-panel)",
                    borderColor: active ? "var(--accent)" : "var(--border-subtle)",
                  }}
                >
                  <div className="flex items-center justify-between gap-1">
                    <span className="inline-flex items-center gap-1 text-[12.5px] font-semibold text-[var(--text-primary)]">
                      <Icon size={13} className="text-[var(--accent)]" />
                      {j}
                    </span>
                    <span
                      className="text-[12px] font-bold tabular px-1 rounded"
                      style={{
                        backgroundColor: scoreTone(boost(max)).bg,
                        color: scoreTone(boost(max)).fg,
                      }}
                      title={`基础上限 ${max}${worldBonus.upper ? ` + ${worldBonus.upper}` : ""}`}
                    >
                      {boost(max)}
                    </span>
                  </div>
                  <div className="text-[10.5px] text-[var(--text-muted)] mt-1 tabular">
                    T0 {names.length} 只
                  </div>
                  <div className="text-[10.5px] text-[var(--text-secondary)] leading-snug mt-0.5 line-clamp-2">
                    {names
                      .slice(0, 3)
                      .map((k) => k.name)
                      .join("、")}
                    {names.length > 3 ? "…" : ""}
                  </div>
                </button>
              );
            })}
          </div>

          {/* 筛选 */}
          <div className="shrink-0 flex flex-wrap items-center gap-2">
            <div className="relative">
              <Search className="w-3.5 h-3.5 text-[var(--text-muted)] absolute left-2.5 top-1/2 -translate-y-1/2" />
              <input
                type="text"
                value={keyword}
                onChange={(e) => setKeyword(e.target.value)}
                placeholder="搜索奇波 / 进化系"
                className="h-7.5 w-[180px] pl-8 pr-2 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[12px] text-[var(--text-primary)]"
              />
            </div>

            <div className="flex items-center gap-1">
              {(["all", ...data.sizes] as string[]).map((s) => (
                <button
                  key={s}
                  type="button"
                  onClick={() => setSize(s)}
                  className={`h-7 px-2 rounded-md border text-[11.5px] font-medium cursor-pointer ${
                    size === s
                      ? "bg-[var(--accent)] text-[var(--accent-fg)] border-[var(--accent)]"
                      : "bg-[var(--bg-elevated)] text-[var(--text-secondary)] border-[var(--border-subtle)]"
                  }`}
                >
                  {s === "all" ? "全部体型" : s}
                </button>
              ))}
            </div>

            <div className="flex items-center gap-1">
              <span className="text-[11.5px] text-[var(--text-muted)]">已解锁世界</span>
              {data.worldBonus.map((w) => (
                <button
                  key={w.world}
                  type="button"
                  onClick={() => setWorld(w.world)}
                  title={`上限 +${w.upper} / 下限 +${w.lower}`}
                  className={`h-7 px-2 rounded-md border text-[11.5px] font-medium cursor-pointer ${
                    world === w.world
                      ? "bg-[var(--star-soft)] text-[var(--star)] border-[var(--star-border)]"
                      : "bg-[var(--bg-elevated)] text-[var(--text-secondary)] border-[var(--border-subtle)]"
                  }`}
                >
                  {w.world}
                </button>
              ))}
            </div>

            <label className="inline-flex items-center gap-1.5 text-[12px] text-[var(--text-secondary)] cursor-pointer">
              <input
                type="checkbox"
                checked={codexOnly}
                onChange={(e) => setCodexOnly(e.target.checked)}
                className="w-3.5 h-3.5 accent-[var(--accent)]"
              />
              只看正式图鉴
            </label>

            <span className="ml-auto inline-flex items-center gap-1 text-[11.5px] text-[var(--text-muted)]">
              <ArrowDownWideNarrow size={12} />
              按「{sortBy}」分数排序 · {rows.length} 只
            </span>
          </div>

          <div className="flex-1 min-h-0 grid grid-cols-1 xl:grid-cols-12 gap-3 overflow-hidden">
            {/* 热力表 */}
            <section className="xl:col-span-9 min-h-0 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-panel)] overflow-hidden flex flex-col">
              <div className="flex-1 min-h-0 overflow-auto">
                <table className="w-full border-collapse text-[12px]">
                  <thead className="sticky top-0 z-10" style={{ backgroundColor: "var(--bg-elevated)" }}>
                    <tr>
                      <th className="px-2.5 py-2 text-left font-semibold text-[var(--text-secondary)] border-b border-[var(--border-subtle)]">
                        奇波
                      </th>
                      <th className="px-2 py-2 text-center font-semibold text-[var(--text-secondary)] border-b border-[var(--border-subtle)]">
                        体型
                      </th>
                      <th className="px-2 py-2 text-center font-semibold text-[var(--text-secondary)] border-b border-[var(--border-subtle)]">
                        工种
                      </th>
                      {data.jobs.map((j) => (
                        <th
                          key={j}
                          onClick={() => {
                            setJob(j);
                            setSortBy(j);
                          }}
                          title={`按「${j}」排序`}
                          className={`px-1.5 py-2 text-center font-semibold border-b border-[var(--border-subtle)] cursor-pointer ${
                            sortBy === j ? "text-[var(--accent)]" : "text-[var(--text-secondary)]"
                          }`}
                        >
                          {j}
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {rows.map((k) => (
                      <tr
                        key={`${k.id}-${k.codex}`}
                        className="border-b border-[var(--border-subtle)] last:border-b-0 hover:bg-[var(--bg-hover)]"
                      >
                        <td className="px-2.5 py-1.5">
                          <div className="flex items-center gap-1.5">
                            <span className="font-medium text-[var(--text-primary)]">{k.name}</span>
                            {k.element && (
                              <span className="text-[10.5px] px-1 rounded bg-[var(--bg-elevated)] text-[var(--text-muted)]">
                                {k.element}
                              </span>
                            )}
                            <KiboJumpButton name={k.name} />
                            {k.jobCount === 1 && (
                              <span
                                className="text-[10px] px-1 rounded"
                                style={{ backgroundColor: "var(--success-soft)", color: "var(--success)" }}
                                title="单工种：天赋池最干净，最容易定向出满级天赋"
                              >
                                纯
                              </span>
                            )}
                          </div>
                        </td>
                        <td className="px-2 py-1.5 text-center">
                          <span
                            className="text-[11px]"
                            style={{ color: SIZE_CHIP[k.size ?? "小型"] ?? "var(--text-secondary)" }}
                            title={SIZE_RULES[k.size ?? ""] ?? ""}
                          >
                            {k.size ?? "—"}
                          </span>
                        </td>
                        <td className="px-2 py-1.5 text-center text-[var(--text-secondary)] tabular">
                          {k.jobCount}
                        </td>
                        {data.jobs.map((j) => {
                          const score = k.scores[j];
                          if (typeof score !== "number") {
                            return <td key={j} className="px-1 py-1.5 text-center text-[var(--text-muted)]">·</td>;
                          }
                          const shown = boost(score);
                          const tone = scoreTone(shown);
                          return (
                            <td key={j} className="px-1 py-1 text-center">
                              <span
                                className="inline-block min-w-[26px] px-1 py-0.5 rounded text-[11.5px] font-semibold tabular"
                                style={{ backgroundColor: tone.bg, color: tone.fg }}
                                title={`基础 ${score}${worldBonus.upper ? ` + ${worldBonus.upper} = ${shown}` : ""}`}
                              >
                                {shown}
                              </span>
                            </td>
                          );
                        })}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </section>

            {/* 右侧：评分效果 + 体型规则 */}
            <aside className="xl:col-span-3 min-h-0 overflow-y-auto space-y-3">
              <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-panel)] p-3.5 space-y-2">
                <div className="text-[13px] font-semibold text-[var(--text-primary)]">
                  「{job}」{boost(effectScore)} 分的实际效果
                </div>
                <p className="text-[11px] text-[var(--text-muted)] leading-snug">
                  分数越高，产出越快；下面是总表曲线里该评分对应的加成。
                </p>
                <div className="space-y-1.5">
                  {EFFECT_KEYS.map((key) => {
                    const effect = effectOf(data, boost(effectScore), key);
                    if (!effect) return null;
                    return (
                      <div key={key} className="flex items-center justify-between gap-2 text-[11.5px]">
                        <span className="text-[var(--text-secondary)]">{key}</span>
                        <span className="text-[var(--text-primary)] tabular text-right">
                          {formatEffect(effect)}
                        </span>
                      </div>
                    );
                  })}
                </div>
              </div>

              <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-panel)] p-3.5 space-y-2">
                <div className="text-[13px] font-semibold text-[var(--text-primary)]">世界等级加成</div>
                <p className="text-[11px] text-[var(--text-muted)] leading-snug">
                  抓到奇波时，工种评分的上下限按「已解锁的最大世界等级」抬升；降级后仍保留该加成，最终封顶 {cap} 分。
                </p>
                <div className="space-y-1">
                  {data.worldBonus.map((w) => (
                    <div
                      key={w.world}
                      className={`flex items-center justify-between gap-2 text-[11.5px] px-1.5 py-0.5 rounded ${
                        world === w.world ? "bg-[var(--star-soft)]" : ""
                      }`}
                    >
                      <span className="text-[var(--text-secondary)]">{w.world}</span>
                      <span className="tabular text-[var(--text-primary)]">
                        上限 +{w.upper} · 下限 +{w.lower}
                      </span>
                    </div>
                  ))}
                </div>
                <div className="text-[11px] text-[var(--text-secondary)] pt-1 border-t border-[var(--border-subtle)]">
                  例：基础上限 {effectScore} 分 → {world}
                  {worldBonus.upper ? ` ${effectScore} + ${worldBonus.upper} = ` : " "}
                  <strong className="text-[var(--star)]">{boost(effectScore)}</strong> 分
                </div>
              </div>

              <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-panel)] p-3.5 space-y-2">
                <div className="text-[13px] font-semibold text-[var(--text-primary)]">体型派驻限制</div>
                {data.sizes.map((s) => (
                  <div key={s} className="flex items-start gap-2 text-[11.5px]">
                    <span
                      className="shrink-0 w-12 text-right font-medium"
                      style={{ color: SIZE_CHIP[s] ?? "var(--text-secondary)" }}
                    >
                      {s}
                    </span>
                    <span className="text-[var(--text-secondary)] leading-snug">{SIZE_RULES[s]}</span>
                  </div>
                ))}
              </div>

              <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-panel)] p-3.5 space-y-1.5">
                <div className="text-[13px] font-semibold text-[var(--text-primary)]">怎么看这张表</div>
                <ul className="text-[11.5px] text-[var(--text-secondary)] leading-relaxed space-y-1 list-disc pl-4">
                  <li>金色 = 该工种最高档（75 / 70），绿色 60~65，蓝色 50 上下。</li>
                  <li>「纯」= 单工种，天赋池只有 1~3 组，最容易定向出满级天赋。</li>
                  <li>点工种卡或表头可切换排序；大型 / 超大型不能进小型加工台与孵化桩。</li>
                  <li>分数已按当前选择的「已解锁世界」加成显示，悬停可看基础上限。</li>
                  <li>数据：{data.sourceTitle}（{data.generatedAt} 生成）。</li>
                </ul>
              </div>
            </aside>
          </div>
        </>
      )}
    </div>
  );
}
