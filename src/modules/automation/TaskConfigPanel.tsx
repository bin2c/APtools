import { useMemo } from "react";
import { Check, CheckSquare, Pause, Play, RotateCcw, ShieldCheck, Square } from "lucide-react";
import type { AutomationCapabilities, AutomationSessionInfo, RoutesFile } from "@/types/automation";
import { routeOptionLabel } from "./automationUi";
import {
  ALL_SPLIT_SUB_ROUTE_IDS,
  SPLIT_MAP_REGIONS,
  type SplitMapRegion,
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
}

export interface TaskConfigPanelProps {
  tab: "route" | "shiny";
  caps: AutomationCapabilities | null;
  routesFile: RoutesFile | null;
  levelChoice: string;
  setLevelChoice: (value: string) => void;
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
  startTeleportChoice: string;
  setStartTeleportChoice: (value: string) => void;
  autoSwitchTeam: boolean;
  setAutoSwitchTeam: (value: boolean) => void;
  starting: boolean;
  recommendedLabel: string;
  activeSession: AutomationSessionInfo | null;
  onStart: (task: "route" | "shiny") => void;
  onStop: (id: string) => void;
  onRestart: (task: "route" | "shiny") => void;
}

export function TaskConfigPanel(props: TaskConfigPanelProps) {
  const {
    tab, caps, routesFile, levelChoice, setLevelChoice,
    selectedMapRegion, setSelectedMapRegion, selectedSubRouteIds,
    onToggleSubRoute, onSelectOnlySubRoute, onSelectAllSubRoutes,
    useCustomRoute, setUseCustomRoute, customRouteId, setCustomRouteId, effectiveRouteId,
    shinyRouteId, setShinyRouteId,
    maxRounds, setMaxRounds, shinyRounds, setShinyRounds, shinyInfinite, setShinyInfinite, shinyMode, setShinyMode,
    autoSwitchTeam, setAutoSwitchTeam,
    starting, recommendedLabel, activeSession, onStart, onStop, onRestart,
  } = props;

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
          && r.id !== "xysg_butterfly_shiny"
          && !ALL_SPLIT_SUB_ROUTE_IDS.has(r.id),
      ),
    [routeOptions],
  );
  const shinyRouteOptions = useMemo(
    () => routeOptions.filter((r) => r.type === "shiny" || r.id === "xysg_butterfly_shiny"),
    [routeOptions],
  );

  const subPresets = useMemo(() => getSubRoutePresets(selectedMapRegion), [selectedMapRegion]);
  const allSubSelected = subPresets.length > 0 && subPresets.every((p) => selectedSubRouteIds.includes(p.id));

  const renderActions = (task: "route" | "shiny", startLabel: string, pauseLabel: string, disabled: boolean) => {
    const running = Boolean(activeSession && activeSession.task === task);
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
      ) : (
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
          {renderActions("shiny", "开始刷闪 (F7)", "暂停刷闪 (F7)", !shinyRouteId)}
        </>
      )}

      {/* 托管方式 */}
      <div className="border-t border-[var(--border-subtle)] pt-3.5 space-y-2.5">
        <div className="flex items-center justify-between gap-2">
          <div className="flex items-center gap-1.5">
            <ShieldCheck className="w-4 h-4 text-[var(--accent)]" />
            <h3 className="text-[13px] font-semibold text-[var(--text-primary)]">托管方式</h3>
          </div>
          <span className="text-[11.5px] text-[var(--text-muted)]">{recommendedLabel}</span>
        </div>

        <select
          aria-label="托管方式选择"
          value={levelChoice}
          onChange={(event) => setLevelChoice(event.target.value)}
          className="h-9 w-full rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] px-2.5 text-[12.5px] text-[var(--text-primary)]"
        >
          <option value="auto">自动（{recommendedLabel}）</option>
          {(caps?.levels ?? []).map((item) => (
            <option key={item.level} value={item.level} disabled={!item.available}>
              {item.label}{item.available ? "" : "（不可用）"}
            </option>
          ))}
        </select>

        <div className="flex flex-wrap gap-1.5">
          {(caps?.levels ?? []).map((item) => (
            <span
              key={item.level}
              title={item.reason}
              className="h-6 px-2 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[11px] inline-flex items-center gap-1.5"
            >
              <span
                className="w-1.5 h-1.5 rounded-full shrink-0"
                style={{ backgroundColor: item.available ? "var(--success)" : "var(--text-muted)" }}
              />
              <span className={item.available ? "text-[var(--text-primary)] font-medium" : "text-[var(--text-muted)]"}>
                {item.label}
              </span>
            </span>
          ))}
        </div>
      </div>
    </section>
  );
}
