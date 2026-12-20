import { useMemo } from "react";
import { Pause, Play, RotateCcw } from "lucide-react";
import type { AutomationCapabilities, AutomationSessionInfo, RoutesFile } from "@/types/automation";
import { routeOptionLabel } from "./automationUi";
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
  routeId: string;
  setRouteId: (value: string) => void;
  shinyRouteId: string;
  setShinyRouteId: (value: string) => void;
  maxRounds: number;
  setMaxRounds: (value: number) => void;
  shinyRounds: number;
  setShinyRounds: (value: number) => void;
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
  const { tab, caps, routesFile, levelChoice, setLevelChoice, routeId, setRouteId, shinyRouteId, setShinyRouteId,
    maxRounds, setMaxRounds, shinyRounds, setShinyRounds, shinyMode, setShinyMode,
    startTeleportChoice, setStartTeleportChoice, autoSwitchTeam, setAutoSwitchTeam,
    starting, recommendedLabel, activeSession, onStart, onStop, onRestart } = props;
  const routeOptions = useMemo(() => routesFile?.routes ?? [], [routesFile]);
  const teleportCatalog = useTeleportCatalog();
  const activeRouteObj = useMemo(() => {
    const targetId = tab === "shiny" ? shinyRouteId : routeId;
    return routeOptions.find((r) => r.id === targetId) ?? null;
  }, [routeId, routeOptions, shinyRouteId, tab]);
  const activeBeacons = activeRouteObj ? (teleportCatalog[activeRouteObj.region] ?? []) : [];
  const defaultBeaconText = activeRouteObj?.startTeleportId
    ? findBeaconLabel(teleportCatalog, activeRouteObj.region, activeRouteObj.startTeleportId)
    : "无固定传送点";
  const countPoints = (r: { waypoints: unknown[]; segments?: Array<{ waypoints: unknown[] }> }) =>
    r.segments && r.segments.length > 0 ? r.segments.reduce((s, seg) => s + seg.waypoints.length, 0) : r.waypoints.length;

  const renderActions = (task: "route" | "shiny", startLabel: string, pauseLabel: string, disabled: boolean) => {
    const running = Boolean(activeSession && activeSession.task === task);
    return (
      <div className="space-y-2.5">
          <>
            <label className="flex flex-col gap-1.5 text-[12px] text-[var(--text-secondary)]">
              起始传送点
              <select
                value={startTeleportChoice}
                onChange={(event) => setStartTeleportChoice(event.target.value)}
                className="h-9 w-full rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-canvas)] px-2.5 text-[13px] text-[var(--text-primary)]"
              >
                <option value="route">按路线默认（{defaultBeaconText}）</option>
                <option value="none">不传送（原地直接开跑）</option>
                {activeBeacons.map((beacon) => (
                  <option key={beacon.id} value={beacon.id}>{beacon.label}</option>
                ))}
              </select>
            </label>
          </>
        <label className="flex items-center gap-2 text-[12px] text-[var(--text-secondary)] cursor-pointer select-none">
          <input
            type="checkbox"
            checked={autoSwitchTeam}
            onChange={(event) => setAutoSwitchTeam(event.target.checked)}
            className="w-3.5 h-3.5 accent-[var(--accent)] cursor-pointer"
          />
          <span>自动切人（每秒按 1 → 2 → 3 顺序切换）</span>
        </label>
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
    <section className="w-[350px] shrink-0 min-h-0 overflow-auto rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] p-4 flex flex-col gap-4">
              {tab === "route" ? (
                <>
                  <div>
                    <h2 className="text-[15px] font-semibold">自动跑图</h2>
                    <p className="text-[12px] text-[var(--text-muted)] mt-1 leading-relaxed">按路线自动移动，遇到卡点会先后尝试跳跃、侧移，仍卡住时打开地图传送到最近信标再接回路线。</p>
                  </div>
                  <label className="flex flex-col gap-1.5 text-[12px] text-[var(--text-secondary)]">
                    路线
                    <select
                      value={routeId}
                      onChange={(event) => setRouteId(event.target.value)}
                      className="h-9 w-full rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-canvas)] px-2.5 text-[13px] text-[var(--text-primary)]"
                    >
                      {routeOptions.length === 0 ? <option value="">暂无路线，请先到路线编辑创建</option> : null}
                      {routeOptions.map((route) => (
                        <option key={route.id} value={route.id}>{routeOptionLabel(route.name, route.region, countPoints(route))}</option>
                      ))}
                    </select>
                  </label>
                  <label className="flex flex-col gap-1.5 text-[12px] text-[var(--text-secondary)]">
                    循环轮数
                    <input
                      type="number"
                      min={1}
                      max={999}
                      value={maxRounds}
                      onChange={(event) => setMaxRounds(Math.max(1, Math.min(999, Number(event.target.value) || 1)))}
                      className="h-9 w-full rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-canvas)] px-2.5 text-[13px] text-[var(--text-primary)]"
                    />
                  </label>
                  {renderActions("route", "开始自动跑图 (F7)", "暂停跑图 (F7)", !routeId)}
                </>
              ) : (
                <>
                  <div>
                    <h2 className="text-[15px] font-semibold">自动刷闪</h2>
                    <p className="text-[12px] text-[var(--text-muted)] mt-1 leading-relaxed">沿高密度路线循环探索。发现星彩后会立刻停下、松开所有按键，并响铃提醒你；第一版不会自动捕捉，由你一键接管手动抓。</p>
                  </div>
                  <div className="flex flex-col gap-1.5 text-[12px] text-[var(--text-secondary)]">
                    刷闪方式
                    <div className="grid grid-cols-2 gap-2">
                      <button
                        type="button"
                        onClick={() => setShinyMode("fast")}
                        className={`h-9 rounded-lg border text-[12.5px] font-medium cursor-pointer ${
                          shinyMode === "fast"
                            ? "border-[var(--accent)] bg-[var(--bg-active)] text-[var(--accent)]"
                            : "border-[var(--border-subtle)] bg-[var(--bg-canvas)] text-[var(--text-secondary)]"
                        }`}
                      >
                        极速扫闪（默认）
                      </button>
                      <button
                        type="button"
                        onClick={() => setShinyMode("clear")}
                        className={`h-9 rounded-lg border text-[12.5px] font-medium cursor-pointer ${
                          shinyMode === "clear"
                            ? "border-[var(--accent)] bg-[var(--bg-active)] text-[var(--accent)]"
                            : "border-[var(--border-subtle)] bg-[var(--bg-canvas)] text-[var(--text-secondary)]"
                        }`}
                      >
                        清怪刷闪
                      </button>
                    </div>
                    <span className="text-[11px] text-[var(--text-muted)] leading-relaxed">
                      {shinyMode === "fast"
                        ? "沿分段路线飞行或骑乘坐骑巡游，每个到点环视一圈但不打怪，跑完一圈后切线或传送刷新。"
                        : "到刷怪点下坐骑，朝设定方向环视并按中键索敌；看到红色锁定标记且画面里没有星彩时清怪促刷，清完再上坐骑去下一点。"}
                    </span>
                  </div>
                  <label className="flex flex-col gap-1.5 text-[12px] text-[var(--text-secondary)]">
                    刷闪路线
                    <select
                      value={shinyRouteId}
                      onChange={(event) => setShinyRouteId(event.target.value)}
                      className="h-9 w-full rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-canvas)] px-2.5 text-[13px] text-[var(--text-primary)]"
                    >
                      {routeOptions.length === 0 ? <option value="">暂无路线，请先到路线编辑创建</option> : null}
                      {routeOptions.map((route) => (
                        <option key={route.id} value={route.id}>{routeOptionLabel(route.name, route.region, countPoints(route))}</option>
                      ))}
                    </select>
                  </label>
                  <label className="flex flex-col gap-1.5 text-[12px] text-[var(--text-secondary)]">
                    循环轮数
                    <input
                      type="number"
                      min={1}
                      max={999}
                      value={shinyRounds}
                      onChange={(event) => setShinyRounds(Math.max(1, Math.min(999, Number(event.target.value) || 1)))}
                      className="h-9 w-full rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-canvas)] px-2.5 text-[13px] text-[var(--text-primary)]"
                    />
                  </label>
                  {renderActions("shiny", "开始刷闪 (F7)", "暂停刷闪 (F7)", !shinyRouteId)}
                </>
              )}

              <div className="border-t border-[var(--border-subtle)] pt-3 space-y-2">
                <label className="flex flex-col gap-1.5 text-[12px] text-[var(--text-secondary)]">
                  运行方式
                  <select
                    value={levelChoice}
                    onChange={(event) => setLevelChoice(event.target.value)}
                    className="h-9 w-full rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-canvas)] px-2.5 text-[13px] text-[var(--text-primary)]"
                  >
                    <option value="auto">自动选择（推荐：{recommendedLabel}）</option>
                    {(caps?.levels ?? []).map((item) => (
                      <option key={item.level} value={item.level} disabled={!item.available}>
                        {item.label}{item.available ? "" : "（当前不可用）"}
                      </option>
                    ))}
                  </select>
                </label>
                <p className="text-[11.5px] text-[var(--text-muted)] leading-relaxed">
                  {caps ? caps.l3Reason : "正在检测可用的运行方式。"}
                </p>
              </div>
    </section>
  );
}
