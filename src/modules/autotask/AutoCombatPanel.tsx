import { useState } from "react";
import { Power, RotateCcw, Shield, Sparkles, Swords } from "lucide-react";
import { useAppStore } from "@/stores/useAppStore";
import {
  CHARACTER_COMBAT_PROFILES,
  COMBAT_CLASS_OPTIONS,
  DEFAULT_AUTO_COMBAT_CONFIG,
  META_TEAM_PRESETS,
  loadAutoCombatConfig,
  saveAutoCombatConfig,
  type AutoCombatConfig,
} from "./autoCombatConfig";

/** 统一自动战斗配置面板（含全局总开关、主流配队一键套用与全角色输出手法） */
export function AutoCombatPanel() {
  const notify = useAppStore((s) => s.notify);
  const [cfg, setCfg] = useState<AutoCombatConfig>(() => loadAutoCombatConfig());

  const persist = (next: AutoCombatConfig, toast?: string) => {
    const saved = saveAutoCombatConfig(next);
    setCfg(saved);
    if (toast) notify(toast);
  };

  const updateSlot = (idx: 0 | 1 | 2, val: string) => {
    const nextSlots: [string, string, string] = [...cfg.slotClasses];
    nextSlots[idx] = val;
    persist({ ...cfg, slotClasses: nextSlots });
  };

  const applyTeamPreset = (preset: (typeof META_TEAM_PRESETS)[number]) => {
    persist(
      { ...cfg, enabled: true, slotClasses: [...preset.slots] },
      `已套用配队：${preset.name}`,
    );
  };

  const resetDefaults = () => {
    persist(
      { ...DEFAULT_AUTO_COMBAT_CONFIG, slotClasses: [...DEFAULT_AUTO_COMBAT_CONFIG.slotClasses] },
      "已恢复默认自动战斗配置",
    );
  };

  const profileFor = (val: string) =>
    CHARACTER_COMBAT_PROFILES.find((p) => p.value === val) ?? CHARACTER_COMBAT_PROFILES[0];

  return (
    <div className="flex-1 min-w-0 h-full flex flex-col gap-4 overflow-auto pr-1">
      <header className="shrink-0 flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2.5">
          <Swords className="w-5 h-5 text-[var(--accent)]" />
          <div>
            <h1 className="text-[20px] font-bold leading-tight">自动战斗（全局联动）</h1>
            <p className="text-[12px] text-[var(--text-muted)] mt-0.5">
              刷地图 Boss 与自动跑图途中被强制进战均统一依据本页总开关、队伍配队与角色输出手法
            </p>
          </div>
        </div>
        <button
          type="button"
          onClick={resetDefaults}
          className="h-9 px-3 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[12.5px] text-[var(--text-secondary)] hover:text-[var(--text-primary)] hover:border-[var(--accent)] inline-flex items-center gap-1.5 cursor-pointer"
        >
          <RotateCcw className="w-3.5 h-3.5" />
          恢复默认
        </button>
      </header>

      {/* 全局总开关 */}
      <section
        className={`rounded-2xl border p-4 flex items-center justify-between gap-4 transition-colors ${
          cfg.enabled
            ? "border-[var(--accent)] bg-[var(--bg-active)]"
            : "border-[var(--border-subtle)] bg-[var(--bg-panel)]"
        }`}
      >
        <div className="flex items-center gap-3">
          <div
            className={`w-10 h-10 rounded-xl flex items-center justify-center shrink-0 ${
              cfg.enabled ? "bg-[var(--accent)] text-white" : "bg-[var(--bg-elevated)] text-[var(--text-muted)]"
            }`}
          >
            <Power className="w-5 h-5" />
          </div>
          <div>
            <div className="text-[15px] font-bold text-[var(--text-primary)] flex items-center gap-2">
              <span>自动战斗总开关</span>
              <span
                className={`text-[11px] px-2 py-0.5 rounded-full font-semibold ${
                  cfg.enabled
                    ? "bg-emerald-500/20 text-emerald-400"
                    : "bg-slate-500/20 text-slate-400"
                }`}
              >
                {cfg.enabled ? "已开启" : "已关闭"}
              </span>
            </div>
            <p className="text-[12px] text-[var(--text-muted)] mt-0.5">
              {cfg.enabled
                ? "所有联动任务（刷地图 Boss、自动跑图遇 Boss 强制下坐骑）均会按下方队伍连招自动战斗。"
                : "总开关已关闭：自动跑图遇到 Boss 不会自动接战，刷地图 Boss 需先开启本开关。"}
            </p>
          </div>
        </div>
        <button
          type="button"
          role="switch"
          aria-checked={cfg.enabled}
          onClick={() =>
            persist(
              { ...cfg, enabled: !cfg.enabled },
              !cfg.enabled ? "已开启全局自动战斗" : "已关闭全局自动战斗",
            )
          }
          className={`shrink-0 h-10 px-5 rounded-xl font-semibold text-[13px] cursor-pointer transition-colors ${
            cfg.enabled
              ? "bg-[var(--accent)] text-white hover:brightness-110"
              : "border border-[var(--border-strong)] bg-[var(--bg-elevated)] text-[var(--text-primary)] hover:border-[var(--accent)]"
          }`}
        >
          {cfg.enabled ? "点击关闭" : "点击开启"}
        </button>
      </section>

      {/* 一键套用主流配队 */}
      <section className="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-panel)] p-4 space-y-3">
        <div className="flex items-center gap-2">
          <Sparkles className="w-4 h-4 text-[var(--accent)]" />
          <h2 className="text-[14.5px] font-semibold text-[var(--text-primary)]">
            主流配队一键套用（参考 OK-AP 开源连招与社区输出轴）
          </h2>
        </div>
        <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-2.5">
          {META_TEAM_PRESETS.map((preset) => {
            const active =
              cfg.slotClasses[0] === preset.slots[0] &&
              cfg.slotClasses[1] === preset.slots[1] &&
              cfg.slotClasses[2] === preset.slots[2];
            return (
              <button
                key={preset.id}
                type="button"
                onClick={() => applyTeamPreset(preset)}
                className={`text-left rounded-xl border p-3 cursor-pointer transition-colors ${
                  active
                    ? "border-[var(--accent)] bg-[var(--bg-active)]"
                    : "border-[var(--border-subtle)] bg-[var(--bg-elevated)] hover:border-[var(--accent)]"
                }`}
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="text-[13px] font-semibold text-[var(--text-primary)]">
                    {preset.name}
                  </span>
                  <span className="text-[10.5px] px-1.5 py-0.5 rounded bg-[var(--accent)]/15 text-[var(--accent)] font-medium shrink-0">
                    {preset.tag}
                  </span>
                </div>
                <p className="text-[11.5px] text-[var(--text-muted)] mt-1 leading-relaxed">
                  {preset.summary}
                </p>
              </button>
            );
          })}
        </div>
      </section>

      {/* 队伍角色 / 职业连招配置 */}
      <section className="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-panel)] p-4 space-y-3">
        <div>
          <h2 className="text-[14.5px] font-semibold text-[var(--text-primary)]">
            出战队伍与专属输出手法（1 / 2 / 3 号位）
          </h2>
          <p className="text-[12px] text-[var(--text-muted)] mt-0.5">
            主 C 放 1 号位，增幅/辅助放 2、3 号位；默认按 3 → 2 → 1 轮换，先手辅助挂印记/增伤，再切 1 号位主 C 吃满增益打爆发。
          </p>
        </div>

        <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
          {([0, 1, 2] as const).map((idx) => {
            const prof = profileFor(cfg.slotClasses[idx]);
            return (
              <div
                key={idx}
                className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] p-3 flex flex-col gap-2"
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="text-[12.5px] font-semibold text-[var(--text-primary)]">
                    {idx + 1} 号位{idx === 0 ? "（主 C 推荐）" : "（副 C / 辅助）"}
                  </span>
                  <span className="text-[10.5px] px-1.5 py-0.5 rounded bg-white/10 text-[var(--text-secondary)]">
                    {prof.role} · {prof.element}
                  </span>
                </div>
                <select
                  value={cfg.slotClasses[idx]}
                  onChange={(e) => updateSlot(idx, e.target.value)}
                  className="h-9 px-2.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-panel)] text-[12.5px] text-[var(--text-primary)] outline-none focus:border-[var(--accent)]"
                >
                  {COMBAT_CLASS_OPTIONS.map((opt) => (
                    <option key={opt.value} value={opt.value}>
                      {opt.label}
                    </option>
                  ))}
                </select>
                <div className="text-[11px] text-[var(--text-muted)] leading-relaxed">
                  手法：{prof.rotation}
                </div>
              </div>
            );
          })}
        </div>
      </section>

      {/* 自动跑图遇敌接战与通用战斗行为 */}
      <section className="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-panel)] p-4 space-y-3">
        <div className="flex items-center gap-2">
          <Shield className="w-4 h-4 text-[var(--accent)]" />
          <h2 className="text-[14.5px] font-semibold text-[var(--text-primary)]">
            途中强制进战与通用战斗机制
          </h2>
        </div>

        <div className="space-y-2.5">
          <label className="flex items-start justify-between gap-3 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] p-3 cursor-pointer">
            <div>
              <div className="text-[13px] font-medium text-[var(--text-primary)]">
                自动跑图遇 Boss 强制下坐骑时自动接战
              </div>
              <div className="text-[11.5px] text-[var(--text-muted)] mt-0.5">
                检测到被强制下坐骑进入 Boss 战后，自动暂停跑图 → 四周旋转视角锁定 Boss → 打死后重新召唤飞行坐骑继续沿原路线跑图。
              </div>
            </div>
            <input
              type="checkbox"
              disabled={!cfg.enabled}
              checked={cfg.enableInAutoRoute}
              onChange={(e) => persist({ ...cfg, enableInAutoRoute: e.target.checked })}
              className="mt-1 h-4 w-4 accent-[var(--accent)] cursor-pointer disabled:opacity-40"
            />
          </label>

          <label className="flex items-start justify-between gap-3 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] p-3 cursor-pointer">
            <div>
              <div className="text-[13px] font-medium text-[var(--text-primary)]">
                进战未锁定时四周 360° 旋转视角搜寻并中键锁定 Boss
              </div>
              <div className="text-[11.5px] text-[var(--text-muted)] mt-0.5">
                防止被背后或侧面 Boss 强制拉入战斗时找不到目标，持续旋转镜头直到锁定血条。
              </div>
            </div>
            <input
              type="checkbox"
              disabled={!cfg.enabled}
              checked={cfg.scan360OnEngage}
              onChange={(e) => persist({ ...cfg, scan360OnEngage: e.target.checked })}
              className="mt-1 h-4 w-4 accent-[var(--accent)] cursor-pointer disabled:opacity-40"
            />
          </label>

          <label className="flex items-start justify-between gap-3 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] p-3 cursor-pointer">
            <div>
              <div className="text-[13px] font-medium text-[var(--text-primary)]">
                战斗中自动红光闪避（SHIFT）与黄光弹反（右键）
              </div>
              <div className="text-[11.5px] text-[var(--text-muted)] mt-0.5">
                复用 OK-AP 十字闪光检测算法，优先抢占闪避/弹反降低掉血风险。
              </div>
            </div>
            <input
              type="checkbox"
              disabled={!cfg.enabled}
              checked={cfg.autoDodgeFlash}
              onChange={(e) => persist({ ...cfg, autoDodgeFlash: e.target.checked })}
              className="mt-1 h-4 w-4 accent-[var(--accent)] cursor-pointer disabled:opacity-40"
            />
          </label>

          <div className="flex items-center justify-between gap-3 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] p-3">
            <div>
              <div className="text-[13px] font-medium text-[var(--text-primary)]">
                单次途中遇敌战斗最长时长（秒）
              </div>
              <div className="text-[11.5px] text-[var(--text-muted)] mt-0.5">
                防止极端情况死循环，超时后自动结束战斗尝试重新起飞。
              </div>
            </div>
            <input
              type="number"
              disabled={!cfg.enabled}
              min={30}
              max={360}
              step={15}
              value={cfg.maxCombatSec}
              onChange={(e) => persist({ ...cfg, maxCombatSec: Number(e.target.value) || 180 })}
              className="w-24 h-8 px-2.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-panel)] text-[13px] text-right tabular disabled:opacity-40"
            />
          </div>
        </div>
      </section>
    </div>
  );
}
