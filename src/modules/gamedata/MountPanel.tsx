import { useEffect, useMemo, useState } from "react";
import {
  AlertCircle,
  ArrowDownWideNarrow,
  Loader2,
  RefreshCw,
  Search,
  Zap,
} from "lucide-react";
import { KiboJumpButton } from "@/modules/gamedata/KiboJump";
import {
  loadMountsData,
  MOVE_COLOR,
  speedTone,
  topSpeed,
  type MountEntry,
  type MountsData,
} from "@/data/mounts";

type SortKey = "top" | "run" | "fly" | "swim";

const SORT_LABEL: Record<SortKey, string> = {
  top: "最快速度",
  run: "奔跑",
  fly: "飞行",
  swim: "游泳",
};

function maxOf(mounts: MountEntry[], key: SortKey): MountEntry | null {
  const pick = (m: MountEntry): number =>
    key === "top" ? topSpeed(m) : key === "run" ? m.run ?? 0 : key === "fly" ? m.fly ?? 0 : m.swim ?? 0;
  return mounts.reduce<MountEntry | null>(
    (best, m) => (best === null || pick(m) > pick(best) ? m : best),
    null,
  );
}

export function MountPanel() {
  const [data, setData] = useState<MountsData | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [sortBy, setSortBy] = useState<SortKey>("top");
  const [move, setMove] = useState<string>("all");
  const [fixedOnly, setFixedOnly] = useState(false);
  const [keyword, setKeyword] = useState("");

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
    const kw = keyword.trim();
    const list = data.mounts.filter((m) => {
      if (move !== "all" && !m.moves.includes(move)) return false;
      if (fixedOnly && !m.fixed) return false;
      if (kw && !m.name.includes(kw)) return false;
      return true;
    });
    const value = (m: MountEntry): number =>
      sortBy === "top" ? topSpeed(m) : sortBy === "run" ? m.run ?? -1 : sortBy === "fly" ? m.fly ?? -1 : m.swim ?? -1;
    return list.sort((a, b) => value(b) - value(a) || a.name.localeCompare(b.name, "zh-CN"));
  }, [data, move, fixedOnly, keyword, sortBy]);

  const maxProb = useMemo(
    () => Math.max(1, ...(data?.speedTiers ?? []).map((t) => t.prob ?? 0)),
    [data],
  );

  const fastest = useMemo(() => {
    if (!data) return null;
    return {
      陆行: maxOf(data.mounts.filter((m) => m.moves.includes("陆行")), "run"),
      飞行: maxOf(data.mounts.filter((m) => m.moves.includes("飞行")), "fly"),
      游泳: maxOf(data.mounts.filter((m) => m.moves.includes("游泳")), "swim"),
    } as Record<string, MountEntry | null>;
  }, [data]);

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
              速度均为<strong className="text-[var(--star)]">基础值</strong>，没有计入骑术等级带来的加成
            </div>
            <div>
              本表只含官方概率公示里列出的 <strong className="text-[var(--text-primary)]">{data.mounts.length}</strong>{" "}
              只坐骑奇波；图鉴里其他奇波（例如森彩灵蝶）官方没有给出移动速度，因此不在本表——不是漏抓。
              抓到手的速度 = 基础速度 × 下面那 30 档随机修正。
            </div>
          </div>

          {/* 三大类最快 */}
          <div className="shrink-0 grid grid-cols-2 md:grid-cols-4 gap-2">
            {(["陆行", "飞行", "游泳"] as const).map((kind) => {
              const best = fastest?.[kind] ?? null;
              const speed = kind === "陆行" ? best?.run : kind === "飞行" ? best?.fly : best?.swim;
              return (
                <div
                  key={kind}
                  className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-panel)] px-3 py-2"
                >
                  <div className="text-[11.5px]" style={{ color: MOVE_COLOR[kind] }}>
                    最快{kind}
                  </div>
                  <div className="text-[15px] font-bold text-[var(--text-primary)] truncate">
                    {best?.name ?? "—"}
                  </div>
                  <div className="text-[12px] tabular text-[var(--text-secondary)]">
                    {speed ? `${speed} 速度` : "—"}
                  </div>
                </div>
              );
            })}
            <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-panel)] px-3 py-2">
              <div className="text-[11.5px] text-[var(--text-muted)]">坐骑奇波</div>
              <div className="text-[15px] font-bold text-[var(--text-primary)] tabular">
                {data.mounts.length} 只
              </div>
              <div className="text-[12px] tabular text-[var(--text-secondary)]">
                基准速度 {data.baseSpeed}
              </div>
            </div>
          </div>

          {/* 速度档位分布 */}
          <div className="shrink-0 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-panel)] px-3.5 py-3 space-y-2">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="inline-flex items-center gap-1.5 text-[13px] font-semibold text-[var(--text-primary)]">
                <Zap size={14} className="text-[var(--star)]" />
                抓到时的速度档位（按基础速度 {data.baseSpeed} 计算）
              </div>
              <div className="text-[11.5px] text-[var(--text-muted)] tabular">
                {data.speedTiers[0]?.speedLow?.toFixed(1)} ~{" "}
                {data.speedTiers[data.speedTiers.length - 1]?.speedHigh?.toFixed(1)} 速度 ·{" "}
                {data.speedTiers.length} 档
              </div>
            </div>
            <div className="flex items-end gap-[2px] h-[64px]">
              {data.speedTiers.map((tier) => {
                const height = Math.max(4, Math.round(((tier.prob ?? 0) / maxProb) * 60));
                const crossesBase =
                  (tier.speedLow ?? 0) <= data.baseSpeed && (tier.speedHigh ?? 0) >= data.baseSpeed;
                return (
                  <div
                    key={`${tier.multLow}-${tier.multHigh}`}
                    className="flex-1 rounded-t"
                    style={{
                      height,
                      backgroundColor: crossesBase ? "var(--star)" : "var(--accent)",
                      opacity: crossesBase ? 1 : 0.6,
                    }}
                    title={`${tier.multLow?.toFixed(3)}~${tier.multHigh?.toFixed(3)} 倍 · ${tier.speedLow?.toFixed(
                      1,
                    )}~${tier.speedHigh?.toFixed(1)} 速度 · 抽出 ${tier.prob?.toFixed(3)}%`}
                  />
                );
              })}
            </div>
            <div className="flex items-center justify-between text-[11px] text-[var(--text-muted)] tabular">
              <span>越低越慢</span>
              <span className="inline-flex items-center gap-1">
                <span className="inline-block w-2 h-2 rounded-sm" style={{ backgroundColor: "var(--star)" }} />
                覆盖基准 {data.baseSpeed} 的那一档
              </span>
              <span>越高越快</span>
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
                placeholder="搜索奇波"
                className="h-7.5 w-[160px] pl-8 pr-2 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[12px] text-[var(--text-primary)]"
              />
            </div>

            <div className="flex items-center gap-1">
              {["all", "陆行", "飞行", "游泳"].map((m) => (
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
                  {m === "all" ? "全部" : m}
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
              只看固定获取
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
                    <th className="px-3 py-2 text-left font-semibold text-[var(--text-secondary)] border-b border-[var(--border-subtle)]">
                      奇波
                    </th>
                    <th className="px-2 py-2 text-left font-semibold text-[var(--text-secondary)] border-b border-[var(--border-subtle)]">
                      移动方式
                    </th>
                    {(["run", "fly", "swim"] as const).map((key) => (
                      <th
                        key={key}
                        onClick={() => setSortBy(key)}
                        className={`px-2 py-2 text-center font-semibold border-b border-[var(--border-subtle)] cursor-pointer ${
                          sortBy === key ? "text-[var(--accent)]" : "text-[var(--text-secondary)]"
                        }`}
                      >
                        {key === "run" ? "奔跑" : key === "fly" ? "飞行" : "游泳"}
                      </th>
                    ))}
                    <th className="px-2 py-2 text-center font-semibold text-[var(--text-secondary)] border-b border-[var(--border-subtle)]">
                      获取
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {rows.map((m) => (
                    <tr
                      key={`${m.name}-${m.note ?? ""}`}
                      className="border-b border-[var(--border-subtle)] last:border-b-0 hover:bg-[var(--bg-hover)]"
                    >
                      <td className="px-3 py-1.5">
                        <div className="flex items-center gap-1.5">
                          <span className="text-[var(--text-primary)] font-medium">{m.name}</span>
                          <KiboJumpButton name={m.name} />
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
                      {(["run", "fly", "swim"] as const).map((key) => {
                        const v = m[key];
                        if (!v) {
                          return (
                            <td key={key} className="px-2 py-1.5 text-center text-[var(--text-muted)]">
                              ·
                            </td>
                          );
                        }
                        const tone = speedTone(v);
                        return (
                          <td key={key} className="px-2 py-1.5 text-center">
                            <span
                              className="inline-block min-w-[38px] px-1 py-0.5 rounded text-[11.5px] font-semibold tabular"
                              style={{ backgroundColor: tone.bg, color: tone.fg }}
                            >
                              {v}
                            </span>
                          </td>
                        );
                      })}
                      <td className="px-2 py-1.5 text-center text-[11.5px]">
                        {m.fixed ? (
                          <span className="text-[var(--star)]">固定{m.note && m.note !== "固定" ? `·${m.note}` : ""}</span>
                        ) : (
                          <span className="text-[var(--text-muted)]">
                            随机{m.note ? `·${m.note}` : ""}
                          </span>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>

          <p className="shrink-0 text-[11px] text-[var(--text-muted)]">
            数据：{data.source}（{data.generatedAt} 生成）· 抓到的坐骑速度 = 基础速度 × 速度修正档位；
            「固定」表示剧情 / 任务 / 活动赠送，速度不可随机。
          </p>
        </>
      )}
    </div>
  );
}
