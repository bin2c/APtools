import { CombatPresetSelect } from "@/modules/autotask/CombatPresetSelect";
import { useEffect, useMemo, useState } from "react";
import { Check, CheckSquare, Pause, Play, RotateCcw, Square, Swords } from "lucide-react";
import type { AutomationSessionInfo, RoutesFile } from "@/types/automation";
import {
  COMBAT_CLASS_OPTIONS,
  FIRST_SLOT_MODES,
  loadAutoCombatConfig,
  loadShinyCombatConfig,
  resolveEffectiveShinyCombat,
  saveShinyCombatConfig,
  type ShinyCombatConfig,
} from "@/modules/autotask/autoCombatConfig";
import { routeOptionLabel } from "./automationUi";
import {
  ALL_SPLIT_SUB_ROUTE_IDS,
  CHEST_ROUTE_IDS,
  CHEST_ROUTE_PRESETS,
  SPLIT_MAP_REGIONS,
  type SplitMapRegion,
  chestRouteIdForRegion,
  countRouteWaypoints,
  getSubRoutePresets,
} from "./subRouteCatalog";
import { findBeaconLabel, useTeleportCatalog } from "./teleportCatalog";

export interface LiveLogEntry {
  id: number;
  time: string;
  level: "info" | "warn" | "error";
  text: string;
}

export interface LiveTelemetry {
  coord: string;
  teleport: string;
  moveMode: string;
  progress: string;
  startedAtMs?: number | null;
  endedAtMs?: number | null;
  collectedCount?: number | null;
  collectedLabel?: string | null;
}

export interface TaskConfigPanelProps {
  tab: "route" | "shiny" | "chest";
  routesFile: RoutesFile | null;
  /** Normal route map & split sub-route selection */
  selectedMapRegion: SplitMapRegion;
  setSelectedMapRegion: (region: SplitMapRegion) => void;
  selectedSubRouteIds: string[];
  onToggleSubRoute: (id: string) => void;
  onSelectOnlySubRoute: (id: string) => void;
  onSelectAllSubRoutes: () => void;
  useCustomRoute: boolean;
  setUseCustomRoute: (value: boolean) => void;
  customRouteId: string;
  setCustomRouteId: (value: string) => void;
  effectiveRouteId: string;
  /** Daily random chest route selection */
  chestRegion: SplitMapRegion;
  setChestRegion: (region: SplitMapRegion) => void;
  selectedChestRegions: SplitMapRegion[];
  onToggleChestRegion: (region: SplitMapRegion) => void;
  onSelectAllChestRegions: () => void;
  /** Shiny route selection */
  shinyRouteId: string;
  setShinyRouteId: (value: string) => void;
  maxRounds: number;
  setMaxRounds: (value: number) => void;
  shinyRounds: number;
  setShinyRounds: (value: number) => void;
  shinyInfinite: boolean;
  setShinyInfinite: (value: boolean) => void;
  shinyMode: "fast" | "clear";
  setShinyMode: (value: "fast" | "clear") => void;
  shinyIgnoreStar: boolean;
  setShinyIgnoreStar: (value: boolean) => void;
  startTeleportChoice: string;
  setStartTeleportChoice: (value: string) => void;
  autoSwitchTeam: boolean;
  setAutoSwitchTeam: (value: boolean) => void;
  starting: boolean;
  activeSession: AutomationSessionInfo | null;
  onStart: (task: "route" | "shiny" | "chest") => void;
  onStop: (id: string) => void;
  onRestart: (task: "route" | "shiny" | "chest") => void;
}

export function TaskConfigPanel(props: TaskConfigPanelProps) {
  const {
    tab, routesFile,
    selectedMapRegion, setSelectedMapRegion, selectedSubRouteIds,
    onToggleSubRoute, onSelectOnlySubRoute, onSelectAllSubRoutes,
    useCustomRoute, setUseCustomRoute, customRouteId, setCustomRouteId, effectiveRouteId,
    chestRegion, setChestRegion, selectedChestRegions, onToggleChestRegion, onSelectAllChestRegions,
    shinyRouteId, setShinyRouteId,
    maxRounds, setMaxRounds, shinyRounds, setShinyRounds, shinyInfinite, setShinyInfinite, shinyMode, setShinyMode,
    shinyIgnoreStar, setShinyIgnoreStar,
    autoSwitchTeam, setAutoSwitchTeam,
    starting, activeSession, onStart, onStop, onRestart,
  } = props;

  // Shiny-only combat strategy (isolated from global Auto-Combat defaults)
  const [globalCombat, setGlobalCombat] = useState(() => loadAutoCombatConfig());
  const [shinyCombat, setShinyCombat] = useState<ShinyCombatConfig>(() => loadShinyCombatConfig());

  useEffect(() => {
    const sync = () => {
      setGlobalCombat(loadAutoCombatConfig());
      setShinyCombat(loadShinyCombatConfig());
    };
    window.addEventListener("focus", sync);
    window.addEventListener("storage", sync);
    return () => {
      window.removeEventListener("focus", sync);
      window.removeEventListener("storage", sync);
    };
  }, []);

  const effectiveShinyCombat = useMemo(
    () => resolveEffectiveShinyCombat(globalCombat, shinyCombat),
    [globalCombat, shinyCombat],
  );

  const updateShinyCombat = (patch: Partial<ShinyCombatConfig>) => {
    const base: ShinyCombatConfig = shinyCombat.useGlobalDefault
      ? {
          useGlobalDefault: false,
          enabled: globalCombat.enabled,
          firstSlotOnly: globalCombat.firstSlotOnly,
          firstSlotMode: globalCombat.firstSlotMode,
          slotClasses: [...globalCombat.slotClasses],
          autoDodgeFlash: globalCombat.autoDodgeFlash,
        }
      : { ...shinyCombat, useGlobalDefault: false, slotClasses: [...shinyCombat.slotClasses] };
    const saved = saveShinyCombatConfig({ ...base, ...patch, useGlobalDefault: false });
    setShinyCombat(saved);
  };

  const resetShinyToGlobal = () => {
    const saved = saveShinyCombatConfig({
      useGlobalDefault: true,
      enabled: globalCombat.enabled,
      firstSlotOnly: globalCombat.firstSlotOnly,
      firstSlotMode: globalCombat.firstSlotMode,
      slotClasses: [...globalCombat.slotClasses],
      autoDodgeFlash: globalCombat.autoDodgeFlash,
    });
    setShinyCombat(saved);
  };

  const teleportCatalog = useTeleportCatalog();
  const routeOptions = useMemo(() => routesFile?.routes ?? [], [routesFile]);
  const routesById = useMemo(() => {
    const map = new Map(routeOptions.map((r) => [r.id, r]));
    return map;
  }, [routeOptions]);

  const customRouteOptions = useMemo(
    () =>
      routeOptions.filter(
        (r) =>
          r.type !== "shiny"
          && !ALL_SPLIT_SUB_ROUTE_IDS.has(r.id)
          && !CHEST_ROUTE_IDS.has(r.id),
      ),
    [routeOptions],
  );
  const shinyRouteOptions = useMemo(
    () => routeOptions.filter((r) => r.type === "shiny"),
    [routeOptions],
  );

  const subPresets = useMemo(() => getSubRoutePresets(selectedMapRegion), [selectedMapRegion]);
  const allSubSelected = subPresets.length > 0 && subPresets.every((p) => selectedSubRouteIds.includes(p.id));

  const renderActions = (task: "route" | "shiny" | "chest", startLabel: string, pauseLabel: string, disabled: boolean) => {
    const running = Boolean(activeSession && (task === "chest" ? activeSession.task === "route" : activeSession.task === task));
    return (
      <div className="space-y-2">
        <div className="flex items-center gap-2">
          {running && activeSession ? (
            <button
              type="button"
              onClick={() => onStop(activeSession.id)}
              className="flex-1 h-10 rounded-xl text-[13.5px] font-semibold flex items-center justify-center gap-2 cursor-pointer"
              style={{ backgroundColor: "var(--warning)", color: "#fff" }}
            >
              <span className="w-2 h-2 rounded-full bg-white animate-pulse" />
              <Pause className="w-4 h-4" />
              {pauseLabel}
            </button>
          ) : (
            <button
              type="button"
              disabled={starting || disabled}
              onClick={() => onStart(task)}
              className="flex-1 h-10 rounded-xl text-[13.5px] font-semibold flex items-center justify-center gap-1.5 cursor-pointer disabled:opacity-40"
              style={{ backgroundColor: "var(--accent)", color: "#fff" }}
            >
              <Play className="w-4 h-4" /> {starting ? "正在启动..." : startLabel}
            </button>
          )}
          <button
            type="button"
            disabled={starting || disabled}
            title="停止当前进度并从起点重新开始"
            onClick={() => onRestart(task)}
            className="h-10 px-3 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-canvas)] text-[12.5px] font-medium text-[var(--text-primary)] flex items-center justify-center gap-1 cursor-pointer disabled:opacity-40 hover:border-[var(--accent)]"
          >
            <RotateCcw className="w-3.5 h-3.5" /> 从头开始
          </button>
        </div>
      </div>
    );
  };

  return (
    <section className="w-[356px] shrink-0 min-h-0 overflow-auto az-card p-4 flex flex-col gap-4">
      {tab === "route" ? (
        <>
          <h2 className="text-[16px] font-bold">自动跑图</h2>

          {/* 地图选择 */}
          <div className="flex flex-col gap-1.5 text-[12px] text-[var(--text-secondary)]">
            <div className="flex items-center justify-between">
              <span>选择地图</span>
              <button
                type="button"
                onClick={() => setUseCustomRoute(!useCustomRoute)}
                className={`text-[11.5px] px-2 py-0.5 rounded-md border cursor-pointer transition-colors ${
                  useCustomRoute
                    ? "border-[var(--accent)] bg-[var(--bg-active)] text-[var(--accent)]"
                    : "border-[var(--border-subtle)] bg-[var(--bg-canvas)] text-[var(--text-muted)] hover:text-[var(--text-primary)]"
                }`}
              >
                {useCustomRoute ? "返回 3 子路线模式" : "自定义 / 其他路线"}
              </button>
            </div>
            {!useCustomRoute ? (
              <div className="grid grid-cols-2 gap-2">
                {SPLIT_MAP_REGIONS.map((item) => {
                  const active = selectedMapRegion === item.id;
                  return (
                    <button
                      key={item.id}
                      type="button"
                      onClick={() => setSelectedMapRegion(item.id)}
                      className={`h-9 rounded-lg border text-[13px] font-semibold cursor-pointer transition-colors ${
                        active
                          ? "border-[var(--accent)] bg-[var(--bg-active)] text-[var(--accent)]"
                          : "border-[var(--border-subtle)] bg-[var(--bg-canvas)] text-[var(--text-secondary)] hover:border-[var(--border-strong)]"
                      }`}
                    >
                      {item.label}
                    </button>
                  );
                })}
              </div>
            ) : null}
          </div>

          {/* 3 条子路线多选 / 全选，或自定义路线下拉 */}
          {!useCustomRoute ? (
            <div className="flex flex-col gap-2">
              <div className="flex items-center justify-between text-[12px]">
                <span className="text-[var(--text-secondary)]">
                  子路线选择（已选 <strong className="text-[var(--text-primary)]">{selectedSubRouteIds.length}</strong>/{subPresets.length}）
                </span>
                <button
                  type="button"
                  onClick={onSelectAllSubRoutes}
                  className={`h-7 px-2.5 rounded-lg border text-[11.5px] font-medium flex items-center gap-1 cursor-pointer transition-colors ${
                    allSubSelected
                      ? "border-[var(--accent)] bg-[var(--bg-active)] text-[var(--accent)]"
                      : "border-[var(--border-subtle)] bg-[var(--bg-canvas)] text-[var(--text-secondary)] hover:border-[var(--accent)]"
                  }`}
                >
                  {allSubSelected ? <CheckSquare className="w-3.5 h-3.5" /> : <Square className="w-3.5 h-3.5" />}
                  全选（跑全图）
                </button>
              </div>

              <div className="space-y-1.5">
                {subPresets.map((preset) => {
                  const checked = selectedSubRouteIds.includes(preset.id);
                  const routeObj = routesById.get(preset.id);
                  const segCount = routeObj?.segments?.length ?? 0;
                  const ptCount = countRouteWaypoints(routeObj);
                  const startTpId = routeObj?.startTeleportId || routeObj?.segments?.[0]?.teleportId;
                  const tpLabel = findBeaconLabel(teleportCatalog, preset.region, startTpId).replace(/^\d+号\s*·\s*/, "");
                  return (
                    <div
                      key={preset.id}
                      onClick={() => onToggleSubRoute(preset.id)}
                      className={`rounded-xl border px-3 py-2 flex items-center gap-2.5 cursor-pointer transition-all ${
                        checked
                          ? "border-[var(--accent)] bg-[var(--bg-active)]"
                          : "border-[var(--border-subtle)] bg-[var(--bg-canvas)] opacity-75 hover:opacity-100 hover:border-[var(--border-strong)]"
                      }`}
                    >
                      <span
                        className={`w-4 h-4 rounded flex items-center justify-center shrink-0 border ${
                          checked
                            ? "border-[var(--accent)] bg-[var(--accent)] text-white"
                            : "border-[var(--border-strong)] bg-transparent"
                        }`}
                      >
                        {checked ? <Check className="w-3 h-3" /> : null}
                      </span>
                      <span
                        className="w-2.5 h-2.5 rounded-full shrink-0"
                        style={{ backgroundColor: preset.color }}
                      />
                      <div className="flex-1 min-w-0">
                        <div className="flex items-center gap-1.5">
                          <span className="text-[12.5px] font-semibold text-[var(--text-primary)] truncate">
                            {preset.shortLabel}
                          </span>
                          <span className="text-[10.5px] text-[var(--text-muted)] shrink-0">
                            {segCount}段 · {ptCount}点
                          </span>
                        </div>
                        <div className="text-[11px] text-[var(--text-muted)] truncate mt-0.5">
                          起点：{tpLabel || preset.areaHint}
                        </div>
                      </div>
                      <button
                        type="button"
                        title={`只跑「${preset.shortLabel}」`}
                        onClick={(event) => {
                          event.stopPropagation();
                          onSelectOnlySubRoute(preset.id);
                        }}
                        className="h-6 px-2 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[10.5px] text-[var(--text-secondary)] hover:border-[var(--accent)] hover:text-[var(--accent)] shrink-0 cursor-pointer"
                      >
                        只跑
                      </button>
                    </div>
                  );
                })}
              </div>
              {selectedSubRouteIds.length === 0 ? (
                <div className="text-[11.5px] text-[var(--warning)]">请至少勾选 1 条子路线，或点击「全选（跑全图）」。</div>
              ) : null}
            </div>
          ) : (
            <label className="flex flex-col gap-1.5 text-[12px] text-[var(--text-secondary)]">
              自定义 / 其他路线
              <select
                value={customRouteId}
                onChange={(event) => setCustomRouteId(event.target.value)}
                className="h-9 w-full rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-canvas)] px-2.5 text-[13px] text-[var(--text-primary)]"
              >
                {customRouteOptions.length === 0 ? <option value="">暂无其他路线</option> : null}
                {customRouteOptions.map((route) => (
                  <option key={route.id} value={route.id}>
                    {routeOptionLabel(route.name, route.region, countRouteWaypoints(route))}
                  </option>
                ))}
              </select>
            </label>
          )}

          <label className="flex flex-col gap-1.5 text-[12px] text-[var(--text-secondary)]">
            循环轮数
            <input
              type="text"
              inputMode="numeric"
              maxLength={3}
              value={maxRounds > 0 ? String(maxRounds) : ""}
              onChange={(event) => {
                const digits = event.target.value.replace(/\D/g, "");
                setMaxRounds(digits ? Math.min(999, Number(digits)) : 0);
              }}
              onBlur={() => {
                if (maxRounds < 1) setMaxRounds(1);
              }}
              placeholder="输入轮数"
              className="h-9 w-full rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-canvas)] px-2.5 text-[13px] text-[var(--text-primary)]"
            />
          </label>
          <label className="h-9 px-3 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-canvas)] flex items-center justify-between gap-2 text-[12.5px] font-medium text-[var(--text-primary)] cursor-pointer select-none hover:border-[var(--border-strong)]">
            <span className="flex items-center gap-2">
              <input
                type="checkbox"
                checked={autoSwitchTeam}
                onChange={(event) => setAutoSwitchTeam(event.target.checked)}
                className="w-4 h-4 accent-[var(--accent)] cursor-pointer"
              />
              <span>自动切人</span>
            </span>
            <span className="text-[11px] text-[var(--text-muted)] tabular">1 → 2 → 3</span>
          </label>
          {renderActions("route", "开始自动跑图 (F7)", "暂停跑图 (F7)", !effectiveRouteId)}
        </>
      ) : tab === "shiny" ? (
        <>
          <h2 className="text-[16px] font-bold">自动刷闪</h2>
          <div className="flex flex-col gap-1.5 text-[12px] text-[var(--text-secondary)]">
            刷闪方式
            <div className="grid grid-cols-2 gap-2">
              <button
                type="button"
                onClick={() => setShinyMode("fast")}
                className={`h-9 rounded-lg border text-[12.5px] font-medium cursor-pointer ${
                  shinyMode === "fast"
                    ? "border-[var(--accent)] bg-[var(--bg-active)] text-[var(--accent)]"
                    : "border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[var(--text-secondary)]"
                }`}
              >
                极速扫闪
              </button>
              <button
                type="button"
                onClick={() => setShinyMode("clear")}
                className={`h-9 rounded-lg border text-[12.5px] font-medium cursor-pointer ${
                  shinyMode === "clear"
                    ? "border-[var(--accent)] bg-[var(--bg-active)] text-[var(--accent)]"
                    : "border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[var(--text-secondary)]"
                }`}
              >
                清怪刷闪
              </button>
            </div>
          </div>
          <label className="px-3 py-2 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-canvas)] flex items-start justify-between gap-2.5 cursor-pointer select-none hover:border-[var(--border-strong)]">
            <span className="flex items-start gap-2 min-w-0">
              <input
                type="checkbox"
                checked={shinyIgnoreStar}
                onChange={(event) => {
                  const checked = event.target.checked;
                  setShinyIgnoreStar(checked);
                  if (checked) setShinyMode("clear");
                }}
                className="mt-0.5 w-4 h-4 accent-[var(--accent)] cursor-pointer shrink-0"
              />
              <span className="flex flex-col gap-0.5">
                <span className="text-[12.5px] font-semibold text-[var(--text-primary)]">
                  清怪模式（出闪不停）
                </span>
                <span className="text-[11px] leading-snug text-[var(--text-muted)]">
                  勾选后出了星彩也不停止，仅记录到星彩日历并继续清怪
                </span>
              </span>
            </span>
          </label>
          <label className="flex flex-col gap-1.5 text-[12px] text-[var(--text-secondary)]">
            刷闪路线
            <select
              value={shinyRouteId}
              onChange={(event) => {
                const nextId = event.target.value;
                setShinyRouteId(nextId);
                const chosen = shinyRouteOptions.find((r) => r.id === nextId);
                if (chosen?.segments?.some((seg) => seg.action === "scan_and_fight")) {
                  setShinyMode("clear");
                }
              }}
              className="h-9 w-full rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-canvas)] px-2.5 text-[13px] text-[var(--text-primary)]"
            >
              {shinyRouteOptions.length === 0 ? <option value="">暂无刷闪路线</option> : null}
              {shinyRouteOptions.map((route) => (
                <option key={route.id} value={route.id}>
                  {routeOptionLabel(route.name, route.region, countRouteWaypoints(route))}
                </option>
              ))}
            </select>
          </label>
          <div className="flex flex-col gap-1.5 text-[12px] text-[var(--text-secondary)]">
            <span>循环次数</span>
            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={() => setShinyInfinite(!shinyInfinite)}
                className={`h-9 px-3.5 rounded-lg border text-[12.5px] font-medium shrink-0 cursor-pointer ${
                  shinyInfinite
                    ? "border-[var(--accent)] bg-[var(--bg-active)] text-[var(--accent)]"
                    : "border-[var(--border-subtle)] bg-[var(--bg-canvas)] text-[var(--text-secondary)]"
                }`}
              >
                一直
              </button>
              <input
                type="text"
                inputMode="numeric"
                maxLength={3}
                placeholder="自定义次数"
                value={shinyInfinite ? "" : (shinyRounds > 0 ? String(shinyRounds) : "")}
                onFocus={() => {
                  if (shinyInfinite) setShinyInfinite(false);
                }}
                onChange={(event) => {
                  if (shinyInfinite) setShinyInfinite(false);
                  const digits = event.target.value.replace(/\D/g, "");
                  setShinyRounds(digits ? Math.min(999, Number(digits)) : 0);
                }}
                onBlur={() => {
                  if (!shinyInfinite && shinyRounds < 1) setShinyRounds(1);
                }}
                className="h-9 flex-1 min-w-0 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-canvas)] px-2.5 text-[13px] text-[var(--text-primary)]"
              />
            </div>
          </div>
          {renderActions("shiny", "开始 / 继续 (F7)", "暂停刷闪 (F7)", !shinyRouteId)}
        </>
      ) : null}

      {tab === "chest" ? (() => {
        const allChestSelected =
          CHEST_ROUTE_PRESETS.length > 0
          && CHEST_ROUTE_PRESETS.every((preset) => selectedChestRegions.includes(preset.region));
        const selectedChestCount = CHEST_ROUTE_PRESETS
          .filter((preset) => selectedChestRegions.includes(preset.region))
          .reduce((sum, preset) => sum + preset.chestCount, 0);
        const hasValidChestRoute = selectedChestRegions.some((r) => routesById.has(chestRouteIdForRegion(r)));
        return (
          <>
            <h2 className="text-[16px] font-bold">每日随机宝箱</h2>
            <div className="flex flex-col gap-2 text-[12px] text-[var(--text-secondary)]">
              <div className="flex items-center justify-between gap-2">
                <span>
                  选择区域（已选 <strong className="text-[var(--text-primary)]">{selectedChestRegions.length}</strong>/{CHEST_ROUTE_PRESETS.length} · 共 <strong className="text-[var(--text-primary)]">{selectedChestCount}</strong> 点）
                </span>
                <button
                  type="button"
                  onClick={onSelectAllChestRegions}
                  className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-md border text-[11.5px] font-medium cursor-pointer transition-colors ${
                    allChestSelected
                      ? "border-[var(--accent)] bg-[var(--bg-active)] text-[var(--accent)]"
                      : "border-[var(--border-subtle)] bg-[var(--bg-canvas)] text-[var(--text-secondary)] hover:border-[var(--accent)] hover:text-[var(--accent)]"
                  }`}
                >
                  <CheckSquare className="w-3.5 h-3.5" />
                  <span>全选全图</span>
                </button>
              </div>
              <div className="grid grid-cols-1 gap-2">
                {CHEST_ROUTE_PRESETS.map((preset) => {
                  const checked = selectedChestRegions.includes(preset.region);
                  const previewing = chestRegion === preset.region;
                  return (
                    <div
                      key={preset.id}
                      className={`rounded-xl border px-3 py-2.5 transition-all flex items-center justify-between gap-2 ${
                        checked
                          ? "border-[var(--accent)] bg-[var(--bg-active)]"
                          : "border-[var(--border-subtle)] bg-[var(--bg-canvas)] hover:border-[var(--border-strong)]"
                      }`}
                    >
                      <button
                        type="button"
                        onClick={() => {
                          onToggleChestRegion(preset.region);
                          setChestRegion(preset.region);
                        }}
                        className="flex-1 min-w-0 flex items-center gap-2.5 text-left cursor-pointer"
                      >
                        <span
                          className={`w-4 h-4 rounded flex items-center justify-center border shrink-0 ${
                            checked
                              ? "border-[var(--accent)] bg-[var(--accent)] text-white"
                              : "border-[var(--border-strong)] bg-[var(--bg-panel)]"
                          }`}
                        >
                          {checked ? <Check className="w-3 h-3 stroke-[3]" /> : null}
                        </span>
                        <span className="text-[13px] font-semibold text-[var(--text-primary)] truncate">
                          {preset.label}
                        </span>
                      </button>
                      <div className="flex items-center gap-1.5 shrink-0">
                        <span className="px-1.5 py-0.5 rounded bg-[var(--bg-elevated)] text-[11px] font-semibold text-[var(--accent)] tabular">
                          {preset.chestCount} 点
                        </span>
                        <button
                          type="button"
                          onClick={() => setChestRegion(preset.region)}
                          title="在右侧地图预览此区域路线"
                          className={`px-1.5 py-0.5 rounded text-[11px] border cursor-pointer transition-colors ${
                            previewing
                              ? "border-[var(--accent)] text-[var(--accent)] bg-[var(--bg-panel)] font-medium"
                              : "border-[var(--border-subtle)] text-[var(--text-muted)] hover:text-[var(--text-primary)]"
                          }`}
                        >
                          预览
                        </button>
                      </div>
                    </div>
                  );
                })}
              </div>
              {selectedChestRegions.length > 1 ? (
                <p className="text-[11.5px] text-[var(--text-muted)] m-0 leading-relaxed">
                  已选全部区域：将按顺序先跑新芽山谷，完成后自动跨图传送跑弗利斯城邦。
                </p>
              ) : null}
            </div>

            {renderActions(
              "chest",
              allChestSelected ? "开始全图宝箱 (F7)" : "开始每日宝箱 (F7)",
              "暂停开箱 (F7)",
              selectedChestRegions.length === 0 || !hasValidChestRoute,
            )}
          </>
        );
      })() : null}

      {/* 自动刷闪策略（仅作用于自动刷闪，不影响全局自动战斗默认设置） */}
      {tab === "shiny" ? (
        <div className="border-t border-[var(--border-subtle)] pt-3.5 space-y-3">
          <div className="flex items-center justify-between gap-2">
            <div className="flex items-center gap-1.5">
              <Swords className="w-4 h-4 text-[var(--accent)]" />
              <h3 className="text-[13px] font-semibold text-[var(--text-primary)]">自动刷闪策略</h3>
              <span
                className={`px-1.5 py-0.5 rounded-full text-[10.5px] font-semibold ${
                  shinyCombat.useGlobalDefault
                    ? "bg-[var(--bg-elevated)] text-[var(--text-secondary)] border border-[var(--border-subtle)]"
                    : "bg-[var(--accent)]/15 text-[var(--accent)] border border-[var(--accent)]/30"
                }`}
              >
                {shinyCombat.useGlobalDefault ? "跟随全局默认" : "刷闪独立设置"}
              </span>
            </div>
            {!shinyCombat.useGlobalDefault && (
              <button
                type="button"
                onClick={resetShinyToGlobal}
                title="恢复为跟随「自动战斗」页的全局默认配置"
                className="text-[11px] text-[var(--text-secondary)] hover:text-[var(--accent)] inline-flex items-center gap-1 cursor-pointer"
              >
                <RotateCcw className="w-3 h-3" />
                跟随全局
              </button>
            )}
          </div>

          {/* 刷闪战斗开关 */}
          <label className="flex items-center justify-between gap-2 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] px-3 py-2 cursor-pointer">
            <span className="text-[12.5px] font-medium text-[var(--text-primary)]">启用刷闪自动战斗</span>
            <input
              type="checkbox"
              checked={effectiveShinyCombat.enabled}
              onChange={(e) => updateShinyCombat({ enabled: e.target.checked })}
              className="h-4 w-4 accent-[var(--accent)] cursor-pointer"
            />
          </label>

          {/* 只用一号位 */}
          <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] p-2.5 space-y-2">
            <label className="flex items-center gap-2 text-[12.5px] font-semibold text-[var(--text-primary)] cursor-pointer">
              <input
                type="checkbox"
                checked={effectiveShinyCombat.firstSlotOnly}
                aria-expanded={effectiveShinyCombat.firstSlotOnly}
                onChange={(e) => updateShinyCombat({ firstSlotOnly: e.target.checked })}
                className="h-4 w-4 accent-[var(--accent)] cursor-pointer"
              />
              <span>只用一号位</span>
            </label>
            {effectiveShinyCombat.firstSlotOnly && (
              <div role="radiogroup" aria-label="刷闪一号位攻击方式" className="flex flex-col gap-1.5 pl-1">
                {FIRST_SLOT_MODES.map(({ value, label }) => (
                  <label
                    key={value}
                    className={`flex items-center gap-2 cursor-pointer rounded-lg border px-2.5 py-1.5 text-[12px] ${
                      effectiveShinyCombat.firstSlotMode === value
                        ? "border-[var(--accent)] bg-[var(--bg-active)] text-[var(--accent)] font-medium"
                        : "border-[var(--border-subtle)] bg-[var(--bg-panel)] text-[var(--text-primary)]"
                    }`}
                  >
                    <input
                      type="radio"
                      name="shiny-first-slot-mode"
                      value={value}
                      checked={effectiveShinyCombat.firstSlotMode === value}
                      className="accent-[var(--accent)]"
                      onChange={() => updateShinyCombat({ firstSlotMode: value })}
                    />
                    <span>{label}</span>
                  </label>
                ))}
              </div>
            )}
          </div>

          {/* 3人配队与角色设置（未开启只用一号位时显示） */}
          {!effectiveShinyCombat.firstSlotOnly && (
            <div className="space-y-1.5">
              <span className="text-[11.5px] font-medium text-[var(--text-secondary)]">
                刷闪出战队伍（1 / 2 / 3 号位）
              </span>
              <CombatPresetSelect slots={effectiveShinyCombat.slotClasses} onPick={slotClasses => updateShinyCombat({ slotClasses })} />
              {([0, 1, 2] as const).map((idx) => (
                <div key={idx} className="flex items-center gap-2">
                  <span className="w-11 shrink-0 text-[11.5px] font-semibold text-[var(--text-secondary)]">
                    {idx + 1} 号位
                  </span>
                  <select
                    aria-label={`刷闪 ${idx + 1} 号位角色`}
                    value={effectiveShinyCombat.slotClasses[idx]}
                    onChange={(e) => {
                      const nextSlots: [string, string, string] = [...effectiveShinyCombat.slotClasses];
                      nextSlots[idx] = e.target.value;
                      updateShinyCombat({ slotClasses: nextSlots });
                    }}
                    className="flex-1 min-w-0 h-8 px-2 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[12px] text-[var(--text-primary)] outline-none focus:border-[var(--accent)]"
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
          )}

          {/* 红光闪避 / 黄光弹反 */}
          <label className="flex items-center justify-between gap-2 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] px-3 py-2 cursor-pointer">
            <span className="text-[12px] font-medium text-[var(--text-primary)]">自动红光闪避与黄光弹反</span>
            <input
              type="checkbox"
              disabled={!effectiveShinyCombat.enabled}
              checked={effectiveShinyCombat.autoDodgeFlash}
              onChange={(e) => updateShinyCombat({ autoDodgeFlash: e.target.checked })}
              className="h-4 w-4 accent-[var(--accent)] cursor-pointer disabled:opacity-40"
            />
          </label>
        </div>
      ) : null}
    </section>
  );
}
