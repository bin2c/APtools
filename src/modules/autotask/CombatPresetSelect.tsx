import { CHARACTER_COMBAT_PROFILES, META_TEAM_PRESETS, type AutoCombatConfig } from "./autoCombatConfig";

type Slots = AutoCombatConfig["slotClasses"];

export function CombatPresetSelect({ slots, onPick, disabled }: {
  slots: Slots;
  onPick: (slots: Slots) => void;
  disabled?: boolean;
}) {
  const selected = META_TEAM_PRESETS.find(t => t.slots.every((s, i) => s === slots[i]));
  const preview = [...slots].reverse().map(s => CHARACTER_COMBAT_PROFILES.find(p => p.value === s))
    .filter(p => p?.value.startsWith("char:")).map(p => p?.name + " " + p?.rotation).join(" → ");
  return (
    <div className="my-2 flex flex-col gap-1 text-xs">
      <select aria-label="配队预设" disabled={disabled} value={selected?.id ?? ""}
        className="w-full min-w-0 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-panel)] p-2 text-[var(--text-primary)]"
        onChange={e => {
          const team = META_TEAM_PRESETS.find(t => t.id === e.target.value);
          onPick(team ? [...team.slots] : ["auto", "auto", "auto"]);
        }}>
        <option value="" disabled>配队预设（1 / 2 / 3 号位）</option>
        <option value="auto">恢复全队自动识别</option>
        {META_TEAM_PRESETS.map(t => <option key={t.id} value={t.id}>{t.name} · {t.tag}</option>)}
      </select>
      {(selected || preview) && <details className="leading-5 text-[var(--text-secondary)]">
        <summary className="cursor-pointer">参考手法（3 → 2 → 1）</summary>
        {selected?.summary ?? preview}
        <p>请在游戏内按槽位配好角色和奇波。印记、闪光与蓄力依赖预设时序，实际出招会有差异。</p>
      </details>}
    </div>
  );
}
