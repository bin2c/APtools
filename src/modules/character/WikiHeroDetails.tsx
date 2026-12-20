import type { WikiEntry } from "@/services/wikiData";

export function WikiHeroDetails({ entry, showName }: { entry: WikiEntry; showName?: boolean }) {
  const guide = entry.guide;
  const lines = [
    { label: "天生搭档", items: guide?.fixedPet ? [guide.fixedPet] : [] },
    { label: "配队奇波", items: guide?.team ?? [] },
    { label: "推荐灵子", items: guide?.souls ?? [] },
    { label: "技能", items: guide?.skills ?? [] },
  ].filter((line) => line.items.length > 0);
  return (
    <section className="az-card p-5 space-y-3">
      <div className="flex items-center justify-between gap-2">
        <h2 className="text-[15px] font-bold">{showName ? entry.name : "星原档案室攻略"}</h2>
        <a href={entry.url} target="_blank" rel="noreferrer"
          className="text-[12px] text-[var(--accent)] hover:underline">查看原文</a>
      </div>
      {showName && <p className="text-[13px] text-[var(--text-secondary)]">{entry.subtitle}</p>}
      {lines.map((line) => (
        <p key={line.label} className="text-[13px] text-[var(--text-secondary)]">
          <strong className="mr-2 text-[var(--text-primary)]">{line.label}</strong>
          {line.items.join("、")}
        </p>
      ))}
      {guide?.gear.filter((stage) => stage.items.length > 0).map((stage, index) => (
        <div key={stage.name + index} className="rounded-lg border border-[var(--border-subtle)] px-3 py-2">
          <h3 className="text-[13px] font-semibold">{stage.name}</h3>
          <p className="text-[12px] text-[var(--text-secondary)]">
            {stage.items.map((item) => item.slot ? item.slot + " · " + item.name : item.name).join(" / ")}
          </p>
        </div>
      ))}
    </section>
  );
}
