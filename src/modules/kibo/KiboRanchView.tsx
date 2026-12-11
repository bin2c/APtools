import { useCallback, useEffect, useMemo, useState } from "react";
import {
  CheckCircle2,
  FlaskConical,
  Home,
  Play,
  Plus,
  RotateCcw,
  Save,
  Sparkles,
  Square,
  Trash2,
  Video,
} from "lucide-react";
import { autoTaskBridge, DEFAULT_AUTO_TASK_STATUS, type AutoTaskStatus } from "@/services/autoTaskBridge";
import { nativeBridge } from "@/services/nativeBridge";
import { useAppStore } from "@/stores/useAppStore";
import {
  CROWN_TIERS,
  MAX_CABIN_COUNT,
  SPECIAL_VARIANTS,
  STAT_RANKS,
  createDefaultKiboRanchConfig,
  evaluateKiboDecision,
  parseKiboRanchConfig,
  type CabinSortRule,
  type CrownTier,
  type KiboInspectSample,
  type KiboRanchConfig,
  type SixStats,
  type SpecialVariant,
  type StatRank,
} from "@/utils/kiboRanchRules";

const STAT_LABELS: Array<{ key: keyof SixStats; label: string }> = [
  { key: "hp", label: "生命" },
  { key: "atk", label: "物攻" },
  { key: "def", label: "物防" },
  { key: "matk", label: "魔攻" },
  { key: "mdef", label: "魔防" },
  { key: "spd", label: "速度" },
];

const CABIN_NUMBERS = Array.from({ length: MAX_CABIN_COUNT }, (_, i) => i + 1);

const SIMULATOR_PRESETS: Array<{ label: string; sample: KiboInspectSample }> = [
  {
    label: "全A 无冠 普通",
    sample: {
      name: "全A普通波",
      stats: { hp: "A", atk: "B", def: "A", matk: "C", mdef: "B", spd: "A" },
      crown: "无冠",
      variant: "普通",
    },
  },
  {
    label: "普通 闪光",
    sample: {
      name: "闪光波",
      stats: { hp: "B", atk: "S", def: "C", matk: "D", mdef: "C", spd: "B" },
      crown: "无冠",
      variant: "闪光",
    },
  },
  {
    label: "星彩",
    sample: {
      name: "星彩收藏波",
      stats: { hp: "C", atk: "D", def: "C", matk: "C", mdef: "B", spd: "C" },
      crown: "无冠",
      variant: "星彩",
    },
  },
  {
    label: "闪光星彩",
    sample: {
      name: "闪光星彩波",
      stats: { hp: "C", atk: "D", def: "C", matk: "C", mdef: "B", spd: "C" },
      crown: "无冠",
      variant: "闪光星彩",
    },
  },
  {
    label: "闪光异色",
    sample: {
      name: "闪光异色波",
      stats: { hp: "A", atk: "A", def: "B", matk: "B", mdef: "B", spd: "A" },
      crown: "银冠",
      variant: "闪光异色",
    },
  },
];

export function KiboRanchView() {
  const activeUid = useAppStore((s) => s.settings.activeUid) || "default";
  const boundWindow = useAppStore((s) => s.boundWindow);
  const appendLog = useAppStore((s) => s.appendLog);
  const notify = useAppStore((s) => s.notify);

  const [config, setConfig] = useState<KiboRanchConfig>(createDefaultKiboRanchConfig);
  const [loaded, setLoaded] = useState(false);
  const [saving, setSaving] = useState(false);
  const [taskStatus, setTaskStatus] = useState<AutoTaskStatus>(DEFAULT_AUTO_TASK_STATUS);
  const [startingSort, setStartingSort] = useState(false);

  // 新增小屋整理规则表单状态
  const [newRuleVariants, setNewRuleVariants] = useState<SpecialVariant[]>(["星彩"]);
  const [newRuleCabin, setNewRuleCabin] = useState<number>(3);
  const [newRuleNote, setNewRuleNote] = useState<string>("");

  // 模拟器实时试算样本
  const [simKibo, setSimKibo] = useState<KiboInspectSample>(
    SIMULATOR_PRESETS[0].sample
  );

  useEffect(() => {
    let active = true;
    void (async () => {
      try {
        const raw = await nativeBridge.loadKiboRanchConfig();
        if (active) {
          setConfig(parseKiboRanchConfig(raw));
        }
      } catch (error) {
        appendLog("autotask", `加载奇波小屋规则失败，使用默认配置：${String(error)}`, "warn");
      } finally {
        if (active) setLoaded(true);
      }
    })();
    return () => {
      active = false;
    };
  }, [appendLog, activeUid]);

  useEffect(() => {
    let active = true;
    void autoTaskBridge.getStatus().then((st) => {
      if (active) setTaskStatus(st);
    });
    let unlisten: (() => void) | null = null;
    void autoTaskBridge
      .subscribeUpdates((next) => {
        if (active) setTaskStatus(next);
      })
      .then((fn) => {
        if (!active) fn();
        else unlisten = fn;
      });
    return () => {
      active = false;
      if (unlisten) unlisten();
    };
  }, []);

  const persistConfig = useCallback(
    async (next: KiboRanchConfig, silent = false) => {
      setConfig(next);
      setSaving(true);
      try {
        await nativeBridge.saveKiboRanchConfig(JSON.stringify(next));
        if (!silent) {
          notify("奇波小屋助手规则已保存");
        }
      } catch (error) {
        notify(`保存规则失败：${String(error)}`);
      } finally {
        setSaving(false);
      }
    },
    [notify]
  );

  const handleAddSortRule = () => {
    if (newRuleVariants.length === 0) {
      notify("请至少选择一种需要整理的特殊品种");
      return;
    }
    const newRule: CabinSortRule = {
      id: `sort-${Date.now()}`,
      enabled: true,
      variants: [...newRuleVariants],
      targetCabin: newRuleCabin,
      note: newRuleNote.trim() || undefined,
    };
    const next: KiboRanchConfig = {
      ...config,
      sortRules: [...config.sortRules, newRule],
    };
    void persistConfig(next, false);
    setNewRuleNote("");
  };

  const handleToggleRule = (id: string) => {
    const next: KiboRanchConfig = {
      ...config,
      sortRules: config.sortRules.map((r) =>
        r.id === id ? { ...r, enabled: !r.enabled } : r
      ),
    };
    void persistConfig(next, true);
  };

  const handleDeleteRule = (id: string) => {
    const next: KiboRanchConfig = {
      ...config,
      sortRules: config.sortRules.filter((r) => r.id !== id),
    };
    void persistConfig(next, true);
  };

  const handleRuleCabinChange = (id: string, targetCabin: number) => {
    const next: KiboRanchConfig = {
      ...config,
      sortRules: config.sortRules.map((r) =>
        r.id === id ? { ...r, targetCabin } : r
      ),
    };
    void persistConfig(next, true);
  };

  const handleResetDefaults = () => {
    const defaults = createDefaultKiboRanchConfig();
    void persistConfig(defaults, false);
    appendLog("autotask", "已恢复奇波小屋助手默认规则", "info");
  };

  const isSortRunning = taskStatus.running && taskStatus.activeTaskId === "kibo_ranch:sort";
  const isOtherTaskRunning =
    taskStatus.running && taskStatus.activeTaskId !== "kibo_ranch:sort";

  const handleToggleSortTask = async () => {
    const targetTaskId = "kibo_ranch:sort";

    if (taskStatus.running && taskStatus.activeTaskId === targetTaskId) {
      const stopped = await autoTaskBridge.emergencyStop();
      setTaskStatus(stopped);
      notify("已停止奇波小屋整理");
      return;
    }
    if (taskStatus.running) {
      notify("当前已有其他自动任务在运行，请先按 F12 停止后再操作");
      return;
    }
    if (!boundWindow.bound || !boundWindow.isAlive) {
      notify("请先在顶部选择并绑定《蓝色星原》游戏窗口，再开始整理");
      return;
    }
    if (!config.sortRules.some((r) => r.enabled)) {
      notify("请先启用或添加至少一条小屋整理规则");
      return;
    }

    setStartingSort(true);
    try {
      await nativeBridge.saveKiboRanchConfig(JSON.stringify(config));
      const res = await autoTaskBridge.startTask(targetTaskId, 0, false);
      setTaskStatus(res);
      appendLog("autotask", "启动奇波小屋一键整理", "info");
    } catch (error) {
      appendLog("autotask", `启动奇波小屋整理失败：${String(error)}`, "error");
      notify(`启动整理失败：${String(error)}`);
    } finally {
      setStartingSort(false);
    }
  };

  const decision = useMemo(
    () => evaluateKiboDecision(simKibo, config),
    [simKibo, config]
  );

  return (
    <div className="h-full w-full flex flex-col overflow-hidden bg-[var(--bg-canvas)] px-6 py-5 gap-4">
      {/* 顶部栏 */}
      <div className="flex flex-wrap items-center justify-between gap-3 shrink-0">
        <div className="flex items-center gap-3">
          <div className="w-10 h-10 rounded-xl bg-[var(--bg-active)] border border-[var(--border-subtle)] flex items-center justify-center text-[var(--accent)]">
            <Home size={20} />
          </div>
          <div>
            <h1 className="text-[20px] font-bold text-[var(--text-primary)] leading-tight">
              奇波小屋助手
            </h1>
            <p className="text-[13px] text-[var(--text-secondary)] mt-0.5">
              按特殊品种配置归档规则，实现自动识别「一键整理入屋」
            </p>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            disabled={!loaded || startingSort || isOtherTaskRunning}
            onClick={() => void handleToggleSortTask()}
            title="按下方整理规则将特殊奇波移入指定小屋"
            className={`h-9 px-4 rounded-lg text-[13.5px] font-semibold inline-flex items-center gap-1.5 cursor-pointer disabled:opacity-55 transition-colors ${
              isSortRunning
                ? "bg-[var(--danger)] text-white"
                : "bg-[var(--accent)] hover:bg-[var(--accent-strong)] text-[var(--accent-fg)]"
            }`}
          >
            {isSortRunning ? <Square size={14} /> : <Play size={14} />}
            <span>
              {isSortRunning
                ? "停止整理 (F12)"
                : startingSort
                  ? "启动整理中..."
                  : "开始整理"}
            </span>
          </button>

          <button
            type="button"
            onClick={handleResetDefaults}
            className="h-9 px-3 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-panel)] hover:bg-[var(--bg-elevated)] text-[13px] text-[var(--text-secondary)] inline-flex items-center gap-1.5 cursor-pointer"
          >
            <RotateCcw size={14} />
            恢复默认
          </button>
          <button
            type="button"
            disabled={!loaded || saving}
            onClick={() => void persistConfig(config, false)}
            className="h-9 px-3.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-panel)] hover:bg-[var(--bg-elevated)] text-[var(--text-primary)] text-[13px] font-semibold inline-flex items-center gap-1.5 cursor-pointer disabled:opacity-60"
          >
            <Save size={14} />
            {saving ? "保存中..." : "保存规则"}
          </button>
        </div>
      </div>

      {/* 实时任务状态提示条 */}
      {taskStatus.activeTaskId === "kibo_ranch:sort" &&
        taskStatus.message && (
          <div
            className={`shrink-0 rounded-xl border px-4 py-2.5 flex items-center justify-between gap-3 text-[13px] ${
              taskStatus.running
                ? "border-[var(--accent)]/40 bg-[var(--bg-active)] text-[var(--text-primary)]"
                : taskStatus.fsmState === "ERROR"
                  ? "border-[var(--danger)]/40 bg-[var(--danger-soft)] text-[var(--danger)]"
                  : "border-[var(--border-subtle)] bg-[var(--bg-panel)] text-[var(--text-secondary)]"
            }`}
          >
            <div className="flex items-center gap-2 min-w-0">
              <span className="font-semibold shrink-0">
                一键整理 · {taskStatus.running ? "运行中" : taskStatus.fsmState}
              </span>
              <span className="truncate">{taskStatus.message}</span>
            </div>
            {taskStatus.running && (
              <button
                type="button"
                onClick={() => void autoTaskBridge.emergencyStop().then(setTaskStatus)}
                className="shrink-0 h-7 px-2.5 rounded-md bg-[var(--danger)] text-white text-[12px] font-semibold cursor-pointer"
              >
                急停 (F12)
              </button>
            )}
          </div>
        )}

      {/* 主体两栏工作区 */}
      <div className="flex-1 min-h-0 grid grid-cols-1 xl:grid-cols-12 gap-4 overflow-hidden">
        {/* 左栏：一键整理规则 */}
        <div className="xl:col-span-7 h-full overflow-y-auto pr-1 flex flex-col gap-4">
          {/* 一键整理到指定小屋 */}
          <section className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-panel)] p-5 shadow-[var(--shadow-card)] flex flex-col gap-4">
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-2.5">
                <Sparkles size={18} className="text-[var(--star)]" />
                <h2 className="text-[16px] font-bold text-[var(--text-primary)]">
                  一键整理规则（特殊奇波归入指定小屋）
                </h2>
              </div>
              <span className="text-[12px] text-[var(--text-muted)]">
                按从上到下顺序优先匹配
              </span>
            </div>

            {/* 已有规则列表 */}
            <div className="flex flex-col gap-2.5">
              {config.sortRules.length === 0 ? (
                <div className="py-6 text-center rounded-lg border border-dashed border-[var(--border-subtle)] text-[13px] text-[var(--text-muted)]">
                  暂未配置整理规则，可在下方添加特殊品种到指定小屋的映射
                </div>
              ) : (
                config.sortRules.map((rule) => (
                  <div
                    key={rule.id}
                    className={`rounded-lg border p-3.5 flex flex-wrap items-center justify-between gap-3 ${
                      rule.enabled
                        ? "border-[var(--border-subtle)] bg-[var(--bg-elevated)]/60"
                        : "border-[var(--border-subtle)] bg-[var(--bg-panel)] opacity-60"
                    }`}
                  >
                    <div className="flex flex-wrap items-center gap-2">
                      <input
                        type="checkbox"
                        checked={rule.enabled}
                        onChange={() => handleToggleRule(rule.id)}
                        className="w-4 h-4 accent-[var(--accent)] cursor-pointer"
                      />
                      <div className="flex flex-wrap items-center gap-1.5">
                        {rule.variants.map((v) => (
                          <span
                            key={v}
                            className="px-2.5 py-0.5 rounded-full text-[12px] font-semibold bg-[var(--star-soft)] text-[var(--star)] border border-[var(--star-border)]"
                          >
                            {v}
                          </span>
                        ))}
                      </div>
                      {rule.note && (
                        <span className="text-[12px] text-[var(--text-muted)]">
                          ({rule.note})
                        </span>
                      )}
                    </div>

                    <div className="flex items-center gap-2">
                      <span className="text-[13px] text-[var(--text-secondary)]">
                        移入 →
                      </span>
                      <select
                        value={rule.targetCabin}
                        onChange={(e) =>
                          handleRuleCabinChange(rule.id, Number(e.target.value))
                        }
                        className="h-8 px-2.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-panel)] text-[13px] font-medium text-[var(--text-primary)]"
                      >
                        {CABIN_NUMBERS.map((num) => (
                          <option key={num} value={num}>
                            {config.cabinNames[num] || `${num}号小屋`}
                          </option>
                        ))}
                      </select>
                      <button
                        type="button"
                        onClick={() => handleDeleteRule(rule.id)}
                        title="删除规则"
                        className="w-8 h-8 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-panel)] hover:bg-[var(--danger-soft)] hover:text-[var(--danger)] flex items-center justify-center text-[var(--text-muted)] cursor-pointer"
                      >
                        <Trash2 size={14} />
                      </button>
                    </div>
                  </div>
                ))
              )}
            </div>

            {/* 新增整理规则表单 */}
            <div className="rounded-lg border border-dashed border-[var(--border-strong)] bg-[var(--bg-elevated)]/40 p-4 flex flex-col gap-3">
              <div className="text-[13px] font-semibold text-[var(--text-primary)] flex flex-wrap items-center justify-between gap-2">
                <span>添加新的整理分配规则</span>
                <span className="text-[11.5px] font-normal text-[var(--text-muted)]">
                  注意：「闪光」仅匹配普通闪光，不包含「闪光星彩」与「闪光异色」
                </span>
              </div>
              <div className="flex flex-wrap gap-2">
                {SPECIAL_VARIANTS.filter((v) => v !== "普通").map((variant) => {
                  const selected = newRuleVariants.includes(variant);
                  return (
                    <button
                      key={variant}
                      type="button"
                      onClick={() =>
                        setNewRuleVariants((prev) =>
                          prev.includes(variant)
                            ? prev.filter((item) => item !== variant)
                            : [...prev, variant]
                        )
                      }
                      className={`h-8 px-3 rounded-lg text-[13px] font-medium border cursor-pointer transition-colors ${
                        selected
                          ? "bg-[var(--star-soft)] text-[var(--star)] border-[var(--star-border)] font-semibold"
                          : "bg-[var(--bg-panel)] text-[var(--text-secondary)] border-[var(--border-subtle)]"
                      }`}
                    >
                      {variant}
                    </button>
                  );
                })}
              </div>

              <div className="flex flex-wrap items-center gap-2.5">
                <label className="inline-flex items-center gap-2 text-[13px] text-[var(--text-secondary)]">
                  <span>目标小屋：</span>
                  <select
                    value={newRuleCabin}
                    onChange={(e) => setNewRuleCabin(Number(e.target.value))}
                    className="h-8 px-2.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-panel)] text-[13px] text-[var(--text-primary)]"
                  >
                    {CABIN_NUMBERS.map((num) => (
                      <option key={num} value={num}>
                        {config.cabinNames[num] || `${num}号小屋`}
                      </option>
                    ))}
                  </select>
                </label>

                <input
                  type="text"
                  value={newRuleNote}
                  onChange={(e) => setNewRuleNote(e.target.value)}
                  placeholder="可选备注，例如：满资质星彩备选"
                  className="flex-1 min-w-[160px] h-8 px-3 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-panel)] text-[13px] text-[var(--text-primary)]"
                />

                <button
                  type="button"
                  onClick={handleAddSortRule}
                  className="h-8 px-3.5 rounded-lg bg-[var(--accent)] hover:bg-[var(--accent-strong)] text-[var(--accent-fg)] text-[13px] font-semibold inline-flex items-center gap-1.5 cursor-pointer"
                >
                  <Plus size={14} />
                  添加规则
                </button>
              </div>
            </div>
          </section>
        </div>

        {/* 右栏：规则试算模拟器 + 实机录制接入引导 */}
        <div className="xl:col-span-5 h-full overflow-y-auto pr-1 flex flex-col gap-4">
          {/* 板块 C：实时规则试算验证器 */}
          <section className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-panel)] p-5 shadow-[var(--shadow-card)] flex flex-col gap-4">
            <div className="flex items-center gap-2.5">
              <FlaskConical size={18} className="text-[var(--accent)]" />
              <h2 className="text-[16px] font-bold text-[var(--text-primary)]">
                整理规则试算校验
              </h2>
            </div>

            <div className="flex flex-wrap gap-1.5">
              {SIMULATOR_PRESETS.map((preset) => (
                <button
                  key={preset.label}
                  type="button"
                  onClick={() => setSimKibo(preset.sample)}
                  className="h-7 px-2.5 rounded-md text-[12px] border border-[var(--border-subtle)] bg-[var(--bg-elevated)] hover:bg-[var(--bg-hover)] text-[var(--text-secondary)] hover:text-[var(--text-primary)] cursor-pointer"
                >
                  {preset.label}
                </button>
              ))}
            </div>

            {/* 六维微调 */}
            <div className="grid grid-cols-3 gap-2.5">
              {STAT_LABELS.map(({ key, label }) => (
                <label
                  key={key}
                  className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)]/60 px-3 py-2 flex items-center justify-between gap-2 text-[13px]"
                >
                  <span className="text-[var(--text-secondary)] font-medium">
                    {label}
                  </span>
                  <select
                    value={simKibo.stats[key]}
                    onChange={(e) =>
                      setSimKibo((prev) => ({
                        ...prev,
                        stats: { ...prev.stats, [key]: e.target.value as StatRank },
                      }))
                    }
                    className="h-7 px-1.5 rounded border border-[var(--border-subtle)] bg-[var(--bg-panel)] font-semibold text-[var(--text-primary)]"
                  >
                    {STAT_RANKS.map((rank) => (
                      <option key={rank} value={rank}>
                        {rank}
                      </option>
                    ))}
                  </select>
                </label>
              ))}
            </div>

            {/* 皇冠 + 品种选择 */}
            <div className="grid grid-cols-2 gap-2.5">
              <label className="flex flex-col gap-1 text-[13px]">
                <span className="text-[var(--text-secondary)] font-medium">
                  测试资质皇冠
                </span>
                <select
                  value={simKibo.crown}
                  onChange={(e) =>
                    setSimKibo((prev) => ({
                      ...prev,
                      crown: e.target.value as CrownTier,
                    }))
                  }
                  className="h-9 px-2.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[var(--text-primary)]"
                >
                  {CROWN_TIERS.map((c) => (
                    <option key={c} value={c}>
                      {c}
                    </option>
                  ))}
                </select>
              </label>

              <label className="flex flex-col gap-1 text-[13px]">
                <span className="text-[var(--text-secondary)] font-medium">
                  测试奇波品种
                </span>
                <select
                  value={simKibo.variant}
                  onChange={(e) =>
                    setSimKibo((prev) => ({
                      ...prev,
                      variant: e.target.value as SpecialVariant,
                    }))
                  }
                  className="h-9 px-2.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[var(--text-primary)]"
                >
                  {SPECIAL_VARIANTS.map((v) => (
                    <option key={v} value={v}>
                      {v}
                    </option>
                  ))}
                </select>
              </label>
            </div>

            {/* 判定结果卡片 */}
            <div
              className={`rounded-xl border p-4 flex flex-col gap-1.5 ${
                decision.action === "sort"
                  ? "bg-[var(--star-soft)] border-[var(--star-border)]"
                  : "bg-[var(--success-soft)] border-[var(--success)]/35"
              }`}
            >
              <div className="flex items-center justify-between">
                <span
                  className={`text-[15px] font-bold ${
                    decision.action === "sort"
                      ? "text-[var(--star)]"
                      : "text-[var(--success)]"
                  }`}
                >
                  {decision.action === "sort"
                    ? `判定结果：整理移入「${decision.targetCabinName}」`
                    : "判定结果：保留在原位"}
                </span>
                <span className="text-[12px] font-semibold px-2 py-0.5 rounded bg-[var(--bg-panel)]/80 text-[var(--text-primary)]">
                  最高单维 {decision.maxRank}
                </span>
              </div>
              <p className="text-[13px] text-[var(--text-primary)] leading-relaxed">
                {decision.reason}
              </p>
            </div>
          </section>

          {/* 板块 D：实机标定与安全说明 */}
          <section className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-panel)] p-5 shadow-[var(--shadow-card)] flex flex-col gap-3">
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-2.5">
                <Video size={18} className="text-[var(--success)]" />
                <h2 className="text-[16px] font-bold text-[var(--text-primary)]">
                  实机操作标定与安全保护
                </h2>
              </div>
              <span className="inline-flex items-center gap-1 text-[12px] font-semibold px-2.5 py-0.5 rounded-full bg-[var(--success-soft)] text-[var(--success)]">
                已完成实机标定 · 可执行
              </span>
            </div>

            <p className="text-[13px] text-[var(--text-secondary)] leading-relaxed">
              已完成奇波小屋内置筛选器（所有小屋 / 异色 / 星彩 / 闪光）、6×5 网格占位检测、详情页品种精确二次校验（严格区分「闪光」与「闪光星彩 / 闪光异色」）、底部小屋栏（支持 1~80 号小屋翻页）与满员红标（30/30 满）的实机标定。
            </p>

            <div className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)]/70 p-3.5 flex flex-col gap-2 text-[13px] text-[var(--text-primary)]">
              <div className="font-semibold flex items-center gap-1.5">
                <CheckCircle2 size={15} className="text-[var(--success)]" />
                <span>自动整理执行流程（随时按 F12 急停）：</span>
              </div>
              <ol className="list-decimal list-inside space-y-1 text-[var(--text-secondary)] pl-1">
                <li>自动打开「奇波小屋」并调用游戏内置筛选器，再逐只点开右侧详情精确核对品种（例如仅选「闪光」会自动跳过「闪光星彩」和「闪光异色」）；</li>
                <li>长按网格中的奇波呼出底部小屋栏（11~80 号自动向后翻页定位），平滑拖拽至目标编号小屋；</li>
                <li>检测到目标小屋出现红色「满」标记或游戏切出前台时，立即安全停止。</li>
              </ol>
            </div>
          </section>
        </div>
      </div>
    </div>
  );
}
