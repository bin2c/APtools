import { useEffect, useMemo, useState } from "react";
import { Play } from "lucide-react";
import { loadHomesteadData, type HomesteadKibo } from "@/data/homesteadKibos";
import { KiboJumpButton, useKiboIndex } from "@/modules/gamedata/KiboJump";
import { autoTaskBridge, DEFAULT_AUTO_TASK_STATUS, type AutoTaskStatus } from "@/services/autoTaskBridge";
import { useAppStore } from "@/stores/useAppStore";
import { TaskLogPanel, TaskStatusBar } from "./autoTaskShared";

const FAMILIES = [
  { id: "森浮浮系", label: "木兜兜家族", job: "耕作" },
  { id: "水岩卫系", label: "水岩卫家族", job: "元素 / 浇水", branch: "水岩" },
  { id: "蓝晶刺系", label: "蓝宝刺家族", job: "采矿" },
  { id: "笑面蝠系", label: "竖耳蝠家族", job: "手工 / 锻造" },
  { id: "落星猫系", label: "小星喵家族", job: "照料" },
  { id: "雷冠牦系", label: "雷冠牦家族", job: "伐木" },
] as const;

interface Props {
  status: AutoTaskStatus;
  onStatus: (status: AutoTaskStatus) => void;
  onStop: () => void;
  emergencyHotkey: string;
}

function readCaptured(key: string): Record<string, string> {
  try {
    const parsed = JSON.parse(localStorage.getItem(key) ?? "{}");
    return parsed && typeof parsed === "object" && !Array.isArray(parsed) ? parsed : {};
  } catch {
    return {};
  }
}

export function HomesteadCapturePanel(props: Props) {
  const uid = useAppStore((s) => s.settings.activeUid) || "default";
  return <CapturePanel key={uid} {...props} uid={uid} />;
}

function CapturePanel({ uid, status, onStatus, onStop, emergencyHotkey }: Props & { uid: string }) {
  const index = useKiboIndex();
  const notify = useAppStore((s) => s.notify);
  const [kibos, setKibos] = useState<HomesteadKibo[]>([]);
  const [error, setError] = useState("");
  const [choices, setChoices] = useState<Record<string, string>>({});
  const [starting, setStarting] = useState(false);
  const key = `aptools.homestead_capture.v1.${uid}`;
  const [captured, setCaptured] = useState(() => readCaptured(key));

  useEffect(() => {
    let active = true;
    void loadHomesteadData()
      .then((data) => { if (active) setKibos(data.kibos); })
      .catch((err) => { if (active) setError(String(err)); });
    return () => { active = false; };
  }, []);

  const families = useMemo(() => FAMILIES.map((family) => ({
    ...family,
    candidates: kibos.filter((kibo) =>
      kibo.evo === family.id
      && (!("branch" in family) || kibo.name.startsWith(family.branch))
      && (index.get(kibo.name)?.spawns.length ?? 0) > 0,
    ),
  })), [index, kibos]);

  const ownTask = status.activeTaskId?.startsWith("homestead_capture:") ?? false;
  useEffect(() => {
    if (!ownTask || status.fsmState !== "DONE" || status.stepIndex !== 3) return;
    const [, encodedName, encodedUid] = status.activeTaskId?.split(":") ?? [];
    if (!encodedName || encodedUid !== encodeURIComponent(uid)) return;
    const family = families.find((entry) => entry.candidates.some(
      (candidate) => encodeURIComponent(candidate.name) === encodedName,
    ));
    const target = family?.candidates.find((candidate) => encodeURIComponent(candidate.name) === encodedName);
    if (!family || !target) return;
    setCaptured((previous) => ({ ...previous, [family.id]: target.name }));
  }, [families, ownTask, status.activeTaskId, status.fsmState, status.stepIndex, uid]);

  useEffect(() => {
    if (Object.keys(captured).length > 0 || localStorage.getItem(key) !== null) {
      localStorage.setItem(key, JSON.stringify(captured));
    }
  }, [captured, key]);

  const start = async (name: string) => {
    setStarting(true);
    try {
      const next = await autoTaskBridge.startTask(
        `homestead_capture:${encodeURIComponent(name)}:${encodeURIComponent(uid)}`,
      );
      onStatus(next);
    } catch (err) {
      notify(String(err));
    } finally {
      setStarting(false);
    }
  };

  const displayStatus = ownTask ? status : DEFAULT_AUTO_TASK_STATUS;
  return (
    <div className="flex-1 min-w-0 min-h-0 flex flex-col gap-4 overflow-hidden">
      <header className="shrink-0 flex flex-wrap items-start justify-between gap-3 border-b border-[var(--border-subtle)] pb-3.5">
        <div>
          <h1 className="text-[20px] font-bold">抓取家园毕业奇波</h1>
          <p className="mt-1 text-[12.5px] text-[var(--text-secondary)]">
            每个家族抓一只。先查看地图点位，靠近并锁定目标，出现 G 星结提示后开始。
          </p>
        </div>
        <TaskStatusBar status={displayStatus} onStop={onStop} emergencyHotkey={emergencyHotkey} />
      </header>

      <div className="flex-1 min-h-0 grid grid-cols-1 lg:grid-cols-12 gap-4 overflow-auto">
        <section className="lg:col-span-7 az-card p-4 space-y-3">
          {error ? <p role="alert" className="text-[var(--danger)]">{error}</p> : families.map((family) => {
            const selected = family.candidates.find((kibo) => kibo.name === choices[family.id]) ?? family.candidates[0];
            const owned = captured[family.id];
            return (
              <div key={family.id} className="az-subpanel flex flex-wrap items-center gap-2 p-3">
                <div className="flex-1 min-w-32">
                  <div className="text-[13px] font-semibold">{family.label}</div>
                  <div className="text-[11.5px] text-[var(--text-muted)]">{family.job}</div>
                </div>
                {owned ? (
                  <>
                    <span className="text-[12px] font-medium text-[var(--success)]">已获得 {owned}</span>
                    <button type="button" disabled={status.running || starting} onClick={() => {
                      setCaptured((old) => Object.fromEntries(Object.entries(old).filter(([id]) => id !== family.id)));
                    }} className="cursor-pointer px-2 text-[12px] text-[var(--text-secondary)] disabled:opacity-40">
                      重置
                    </button>
                  </>
                ) : selected ? (
                  <>
                    <select
                      aria-label={`${family.label}星结目标`}
                      value={selected.name}
                      disabled={status.running || starting}
                      onChange={(event) => setChoices((old) => ({ ...old, [family.id]: event.target.value }))}
                      className="h-8 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-panel)] px-2 text-[12px]"
                    >
                      {family.candidates.map((kibo) => <option key={kibo.id} value={kibo.name}>{kibo.name}</option>)}
                    </select>
                    <KiboJumpButton name={selected.name} />
                    <button type="button" disabled={status.running || starting} onClick={() => void start(selected.name)}
                      className="h-8 rounded-md bg-[var(--accent)] px-2.5 text-[12px] font-semibold text-[var(--accent-fg)] flex items-center gap-1.5 cursor-pointer disabled:opacity-40">
                      <Play className="w-3.5 h-3.5" /> 开始星结
                    </button>
                  </>
                ) : (
                  <span className="text-[12px] text-[var(--text-muted)]">
                    {kibos.length && index.size ? "无大世界点位，跳过" : "读取地图点位中"}
                  </span>
                )}
              </div>
            );
          })}
        </section>
        <div className="lg:col-span-5 min-h-56 flex flex-col">
          <TaskLogPanel status={displayStatus} />
        </div>
      </div>
    </div>
  );
}
