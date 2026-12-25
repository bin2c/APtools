import { useState } from "react";
import { Power, RotateCcw, Shield, Sparkles, Swords } from "lucide-react";
import { useAppStore } from "@/stores/useAppStore";
import {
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

  return (
    <div className="flex-1 min-w-0 h-full flex flex-col gap-4 overflow-auto pr-1">
      <header className="shrink-0 flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2">
          <Swords className="w-5 h-5 text-[var(--accent)]" />
          <h1 className="text-[19px] font-bold tracking-[-0.015em]">自动战斗配置</h1>
        </div>
        <button
          type="button"
          onClick={resetDefaults}
          className="h-8.5 px-3 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[12.5px] text-[var(--text-secondary)] hover:text-[var(--text-primary)] hover:border-[var(--accent)] inline-flex items-center gap-1.5 cursor-pointer"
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
            <div className="text-[15.5px] font-bold text-[var(--text-primary)] flex items-center gap-2">
              <span>自动战斗总开关</span>
              <span
                className={`text-[12px] px-2 py-0.5 rounded-full font-semibold ${
                  cfg.enabled
                    ? "bg-emerald-500/20 text-emerald-400"
                    : "bg-slate-500/20 text-slate-400"
                }`}
              >
                {cfg.enabled ? "已开启" : "已关闭"}
              </span>
            </div>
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
          <h2 className="text-[15px] font-semibold text-[var(--text-primary)]">
            主流配队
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
                className={`text-left rounded-xl border px-3.5 py-3 cursor-pointer transition-colors ${
                  active
                    ? "border-[var(--accent)] bg-[var(--bg-active)]"
                    : "border-[var(--border-subtle)] bg-[var(--bg-elevated)] hover:border-[var(--accent)]"
                }`}
              >
                <span className="text-[14px] font-semibold text-[var(--text-primary)]">
                  {preset.name}
                </span>
              </button>
            );
          })}
        </div>
      </section>

      {/* 队伍角色 / 职业连招配置 */}
      <section className="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-panel)] p-4 space-y-3">
        <h2 className="text-[15px] font-semibold text-[var(--text-primary)]">
          出战队伍（1 / 2 / 3 号位）
        </h2>

        <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
          {([0, 1, 2] as const).map((idx) => (
            <div
              key={idx}
              className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] p-3 flex flex-col gap-2"
            >
              <span className="text-[13px] font-semibold text-[var(--text-primary)]">
                {idx + 1} 号位
              </span>
              <select
                value={cfg.slotClasses[idx]}
                onChange={(e) => updateSlot(idx, e.target.value)}
                className="h-9 px-2.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-panel)] text-[13px] text-[var(--text-primary)] outline-none focus:border-[var(--accent)]"
              >
                {COMBAT_CLASS_OPTIONS.map((opt) => (
                  <option key={opt.value} value={opt.value}>
                    {opt.label}
                  </option>
                ))}
              </select>
            </div>
          ))}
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
          <label className="flex items-center justify-between gap-3 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] px-3.5 py-3 cursor-pointer">
            <span className="text-[14px] font-medium text-[var(--text-primary)]">
              跑图遇 Boss 自动接战
            </span>
            <input
              type="checkbox"
              disabled={!cfg.enabled}
              checked={cfg.enableInAutoRoute}
              onChange={(e) => persist({ ...cfg, enableInAutoRoute: e.target.checked })}
              className="h-4 w-4 accent-[var(--accent)] cursor-pointer disabled:opacity-40"
            />
          </label>

          <label className="flex items-center justify-between gap-3 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] px-3.5 py-3 cursor-pointer">
            <span className="text-[14px] font-medium text-[var(--text-primary)]">
              进战未锁定时 360° 搜寻锁定
            </span>
            <input
              type="checkbox"
              disabled={!cfg.enabled}
              checked={cfg.scan360OnEngage}
              onChange={(e) => persist({ ...cfg, scan360OnEngage: e.target.checked })}
              className="h-4 w-4 accent-[var(--accent)] cursor-pointer disabled:opacity-40"
            />
          </label>

          <label className="flex items-center justify-between gap-3 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] px-3.5 py-3 cursor-pointer">
            <span className="text-[14px] font-medium text-[var(--text-primary)]">
              自动红光闪避与黄光弹反
            </span>
            <input
              type="checkbox"
              disabled={!cfg.enabled}
              checked={cfg.autoDodgeFlash}
              onChange={(e) => persist({ ...cfg, autoDodgeFlash: e.target.checked })}
              className="h-4 w-4 accent-[var(--accent)] cursor-pointer disabled:opacity-40"
            />
          </label>

          <div className="flex items-center justify-between gap-3 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] px-3.5 py-3">
            <span className="text-[14px] font-medium text-[var(--text-primary)]">
              单次战斗超时（秒）
            </span>
            <input
              type="number"
              disabled={!cfg.enabled}
              min={30}
              max={360}
              step={15}
              value={cfg.maxCombatSec}
              onChange={(e) => persist({ ...cfg, maxCombatSec: Number(e.target.value) || 180 })}
              className="w-24 h-8.5 px-2.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-panel)] text-[13.5px] text-right tabular disabled:opacity-40"
            />
          </div>
        </div>
      </section>
    </div>
  );
}
