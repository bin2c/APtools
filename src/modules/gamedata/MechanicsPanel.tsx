import { useEffect, useState } from "react";
import { AlertCircle, Gauge, Loader2, RefreshCw, Trophy, Zap } from "lucide-react";
import { loadMechanicsCore, type MechanicsCore } from "@/data/mechanics";

const MEDAL = ["var(--star)", "#94a3b8", "#b45309"];

export function MechanicsPanel() {
  const [data, setData] = useState<MechanicsCore | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [showAll, setShowAll] = useState(false);

  const load = async () => {
    setLoading(true);
    setError(null);
    try {
      setData(await loadMechanicsCore());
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

  if (loading) {
    return (
      <div className="flex-1 flex flex-col items-center justify-center gap-2 text-[13px] text-[var(--text-muted)]">
        <Loader2 size={20} className="animate-spin" />
        正在读取底座数值…
      </div>
    );
  }

  if (error || !data) {
    return (
      <div
        className="rounded-xl border px-4 py-3 flex items-start gap-2.5 text-[13px]"
        style={{ borderColor: "var(--danger)", backgroundColor: "var(--danger-soft)" }}
      >
        <AlertCircle size={16} className="mt-0.5 shrink-0" style={{ color: "var(--danger)" }} />
        <div className="flex-1 min-w-0">
          <div className="font-semibold text-[var(--text-primary)]">底座数值读取失败</div>
          <div className="text-[var(--text-secondary)] mt-0.5 break-all">{error ?? "数据为空"}</div>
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
    );
  }

  const rows = showAll ? data.ranking : data.ranking.slice(0, 8);
  const champion = data.ranking[0];

  return (
    <div className="flex-1 min-w-0 flex flex-col gap-3 overflow-y-auto pr-1">
      {/* 结论卡 */}
      <div
        className="rounded-xl border px-4 py-3"
        style={{ borderColor: "var(--star-border)", backgroundColor: "var(--star-soft)" }}
      >
        <div className="inline-flex items-center gap-1.5 text-[13.5px] font-bold text-[var(--star)]">
          <Trophy size={15} />
          理论跑图第一：{champion.name}
        </div>
        <div className="text-[12px] text-[var(--text-secondary)] mt-1 leading-relaxed">
          基础 {champion.base} × 个体 1.10 × 骑术 1.10 = 面板极速{" "}
          <strong className="text-[var(--text-primary)]">{champion.panelMax}</strong>（≈
          {(champion.panelMax / data.unit.pointsPerMps).toFixed(2)} m/s）；冲刺基准 {data.sprint.base} ×
          爆发 {champion.burst}× ={" "}
          <strong className="text-[var(--text-primary)]">{champion.sprintPeak}</strong>（≈
          {(champion.sprintPeak / data.unit.pointsPerMps).toFixed(2)} m/s），冲刺冷却仅{" "}
          <strong className="text-[var(--text-primary)]">{champion.cooldown}s</strong>
          （全游最短）。同样是 900 基础的炎豹，缺爆发与短冷却，只能排第二。
        </div>
      </div>

      {/* 公式 + 参数 */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-3">
        <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-panel)] p-3.5 space-y-2">
          <div className="inline-flex items-center gap-1.5 text-[13px] font-semibold text-[var(--text-primary)]">
            <Gauge size={14} className="text-[var(--accent)]" />
            移速公式
          </div>
          <div className="rounded-lg bg-[var(--bg-elevated)] px-2.5 py-2 text-[12px] font-mono text-[var(--text-primary)] leading-relaxed">
            {data.formula.panel}
          </div>
          <div className="rounded-lg bg-[var(--bg-elevated)] px-2.5 py-2 text-[12px] font-mono text-[var(--text-primary)] leading-relaxed">
            {data.formula.sprint}
          </div>
          <div className="text-[11.5px] text-[var(--text-muted)]">{data.unit.note}</div>
        </div>

        <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-panel)] p-3.5 space-y-2">
          <div className="inline-flex items-center gap-1.5 text-[13px] font-semibold text-[var(--text-primary)]">
            <Zap size={14} className="text-[var(--star)]" />
            三个乘区
          </div>
          <div className="space-y-1.5 text-[11.5px]">
            <div className="flex items-start justify-between gap-2">
              <span className="text-[var(--text-secondary)]">骑术训练 I / II</span>
              <span className="text-[var(--text-primary)] tabular">
                +{Math.round(data.rideBonus.steps[0].value * 100)}% / +
                {Math.round(data.rideBonus.steps[1].value * 100)}%（满级 +
                {Math.round(data.rideBonus.max * 100)}%）
              </span>
            </div>
            <div className="flex items-start justify-between gap-2">
              <span className="text-[var(--text-secondary)]">个体速度随机</span>
              <span className="text-[var(--text-primary)] tabular">
                {data.individualRoll.min.toFixed(2)}~{data.individualRoll.max.toFixed(2)}×
              </span>
            </div>
            <div className="flex items-start justify-between gap-2">
              <span className="text-[var(--text-secondary)]">冲刺基准 / 冷却</span>
              <span className="text-[var(--text-primary)] tabular">
                {data.sprint.base} / {data.sprint.cooldownRange[0]}~{data.sprint.cooldownRange[1]}s
              </span>
            </div>
          </div>
          <div className="flex flex-wrap gap-1 pt-1">
            {data.individualRoll.tiers.map((tier) => (
              <span
                key={tier.label}
                className="px-1.5 py-0.5 rounded text-[10.5px] bg-[var(--bg-elevated)] text-[var(--text-secondary)] tabular"
                title={`${tier.range[0]}~${tier.range[1]}×`}
              >
                {tier.label} {tier.share}%
              </span>
            ))}
          </div>
          <div className="flex flex-wrap gap-1 pt-1">
            {data.satiety.map((row) => (
              <span
                key={row.label}
                className="px-1.5 py-0.5 rounded text-[10.5px] bg-[var(--bg-elevated)] text-[var(--text-secondary)]"
                title={row.note}
              >
                {row.label} ×{row.factor.toFixed(2)}
              </span>
            ))}
          </div>
        </div>
      </div>

      {/* 理论极速榜 */}
      <section className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-panel)] overflow-hidden">
        <div className="flex items-center justify-between gap-2 px-3.5 py-2.5 border-b border-[var(--border-subtle)]">
          <span className="text-[13px] font-semibold text-[var(--text-primary)]">
            理论极速排行（面板极速 → 冲刺峰值 → 冷却）
          </span>
          <button
            type="button"
            onClick={() => setShowAll((prev) => !prev)}
            className="h-7 px-2 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[11.5px] text-[var(--text-secondary)] hover:text-[var(--text-primary)] cursor-pointer"
          >
            {showAll ? "只看前 8" : `展开全部 ${data.ranking.length} 只`}
          </button>
        </div>
        <table className="w-full border-collapse text-[12px]">
          <thead style={{ backgroundColor: "var(--bg-elevated)" }}>
            <tr>
              <th className="px-3 py-1.5 text-left font-semibold text-[var(--text-secondary)]">#</th>
              <th className="px-2 py-1.5 text-left font-semibold text-[var(--text-secondary)]">奇波</th>
              <th className="px-2 py-1.5 text-center font-semibold text-[var(--text-secondary)]">基础</th>
              <th className="px-2 py-1.5 text-center font-semibold text-[var(--text-secondary)]">
                面板极速
              </th>
              <th className="px-2 py-1.5 text-center font-semibold text-[var(--text-secondary)]">
                冲刺峰值
              </th>
              <th className="px-2 py-1.5 text-center font-semibold text-[var(--text-secondary)]">
                冷却
              </th>
              <th className="px-2 py-1.5 text-left font-semibold text-[var(--text-secondary)]">备注</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => (
              <tr
                key={row.name}
                className="border-b border-[var(--border-subtle)] last:border-b-0 hover:bg-[var(--bg-hover)]"
                style={
                  row.rank <= 3
                    ? { backgroundColor: "color-mix(in srgb, var(--star-soft) 45%, transparent)" }
                    : undefined
                }
              >
                <td className="px-3 py-1.5">
                  <span
                    className="inline-flex w-5 h-5 items-center justify-center rounded text-[10.5px] font-bold"
                    style={{
                      backgroundColor: MEDAL[row.rank - 1] ?? "var(--bg-elevated)",
                      color: row.rank <= 3 ? "#1a1206" : "var(--text-secondary)",
                    }}
                  >
                    {row.rank}
                  </span>
                </td>
                <td className="px-2 py-1.5 text-[var(--text-primary)] font-medium">{row.name}</td>
                <td className="px-2 py-1.5 text-center tabular text-[var(--text-secondary)]">
                  {row.base}
                </td>
                <td className="px-2 py-1.5 text-center tabular font-semibold text-[var(--text-primary)]">
                  {row.panelMax}
                </td>
                <td className="px-2 py-1.5 text-center tabular text-[var(--text-secondary)]">
                  {row.sprintPeak}
                </td>
                <td className="px-2 py-1.5 text-center tabular text-[var(--text-secondary)]">
                  {row.cooldown}s
                </td>
                <td className="px-2 py-1.5 text-[11.5px] text-[var(--text-muted)]">
                  {row.note ?? "—"}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>

      <p className="text-[11px] text-[var(--text-muted)]">
        口径：{data.sourceTitle} · 面板只展示常态巡航速度，不显示 1200 疾跑基准；个体随机与骑术按上限计算。
        <a
          href={data.source}
          target="_blank"
          rel="noreferrer"
          className="text-[var(--accent)] hover:underline ml-1"
        >
          原帖
        </a>
      </p>
    </div>
  );
}
