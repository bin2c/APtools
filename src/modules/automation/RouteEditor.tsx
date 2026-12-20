import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Plus, Save, Trash2 } from "lucide-react";
import { mapBridge } from "@/services/mapBridge";
import type { AutomationRegion, AutomationRoute, RoutesFile } from "@/types/automation";
import {
  CANVAS_SIZE,
  addWaypoint,
  createRouteId,
  defaultRouteName,
  hitTestWaypoint,
  moveWaypoint,
  removeWaypoint,
  routeLength,
  validateRoute,
} from "./routeEditorMath";
import { RouteV2Panel } from "./RouteV2Panel";
import type { RouteRecorderController } from "./useRouteRecorder";
import { drawRoutePreview } from "./routeV2Canvas";
import { hitTestSegment, parseRouteImport, toStandardRoute } from "./routeV2Codec";
import { useTeleportCatalog } from "./teleportCatalog";

const REGION_LABELS: Record<AutomationRegion, string> = {
  xysg: "新芽山谷",
  fls: "弗利斯",
  xll: "夏露露村",
};

const VISIBLE_REGIONS: Array<{ id: AutomationRegion; label: string }> = [
  { id: "xysg", label: "新芽山谷" },
  { id: "fls", label: "弗利斯" },
];

interface RouteEditorProps {
  routesFile: RoutesFile | null;
  onChange: (next: RoutesFile) => void;
  onSave: () => void;
  onSaveImmediate?: (next: RoutesFile) => void;
  saving: boolean;
  recorder: RouteRecorderController;
}

export function RouteEditor({ routesFile, onChange, onSave, onSaveImmediate, saving, recorder }: RouteEditorProps) {
  const [region, setRegion] = useState<AutomationRegion>("xysg");
  const [selectedRouteId, setSelectedRouteId] = useState<string>("");
  const [selectedPoint, setSelectedPoint] = useState<number>(-1);
  const [selectedSegment, setSelectedSegment] = useState<number>(-1);
  const [dragIndex, setDragIndex] = useState<number>(-1);
  const [image, setImage] = useState<HTMLImageElement | null>(null);
  const [size, setSize] = useState(520);
  const [validation, setValidation] = useState<string | null>(null);
  const [recording, setRecording] = useState(false);
  const [recordNotice, setRecordNotice] = useState<string | null>(null);
  const teleportCatalog = useTeleportCatalog();
  const regionBeacons = teleportCatalog[region] ?? [];
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const wrapperRef = useRef<HTMLDivElement | null>(null);

  const regionRoutes = useMemo(
    () => (routesFile?.routes ?? []).filter((route) => route.region === region),
    [routesFile, region],
  );
  const route = useMemo(
    () => routesFile?.routes.find((item) => item.id === selectedRouteId) ?? null,
    [routesFile, selectedRouteId],
  );

  useEffect(() => {
    if (route && route.region !== region) setRegion(route.region);
  }, [route, region]);

  useEffect(() => {
    if (route) return;
    const first = regionRoutes[0];
    if (first) {
      setSelectedRouteId(first.id);
      setSelectedPoint(-1);
    } else {
      setSelectedRouteId("");
      setSelectedPoint(-1);
    }
  }, [regionRoutes, route]);

  useEffect(() => {
    if (!routesFile) return;
    const current = routesFile.routes.find((item) => item.id === selectedRouteId);
    if (current) setValidation(validateRoute(current));
  }, [routesFile, selectedRouteId]);

  useEffect(() => {
    const current = routesFile?.routes.find((item) => item.id === selectedRouteId);
    setSelectedSegment(current?.segments && current.segments.length > 0 ? current.segments[0].index : -1);
  }, [routesFile, selectedRouteId]);

  useEffect(() => {
    let cancelled = false;
    const next = new Image();
    next.onload = () => {
      if (!cancelled) setImage(next);
    };
    next.onerror = () => {
      if (!cancelled) setImage(null);
    };
    next.src = `/map-assets/overview/${region}.webp`;
    return () => {
      cancelled = true;
    };
  }, [region]);

  useEffect(() => {
    const element = wrapperRef.current;
    if (!element) return;
    const measure = () => {
      const rect = element.getBoundingClientRect();
      const next = Math.max(240, Math.floor(Math.min(rect.width, rect.height)));
      setSize(next);
    };
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(element);
    return () => observer.disconnect();
  }, []);

  const updateRoute = useCallback(
    (mutate: (current: AutomationRoute) => AutomationRoute) => {
      if (!routesFile || !route) return;
      const nextRoute = mutate(route);
      onChange({
        ...routesFile,
        routes: routesFile.routes.map((item) => (item.id === route.id ? nextRoute : item)),
      });
    },
    [onChange, route, routesFile],
  );

  const liveRef = useRef({ route: null as AutomationRoute | null, updateRoute });
  liveRef.current = { route, updateRoute };

  const appendLivePosition = useCallback(async () => {
    try {
      const snap = await mapBridge.getLivePosition();
      if (snap.x === null || snap.y === null || snap.region === null) {
        setRecordNotice("等待实时位置，请确认外置地图助手已开启实时定位。");
        return;
      }
      const current = liveRef.current.route;
      if (!current) {
        setRecordNotice("请先在左侧新建或选择一条路线。");
        return;
      }
      if (current.segments && current.segments.length > 0) {
        setRecordNotice("这条路线已经是分段路线，请用左侧的“开始分段录制”。");
        return;
      }
      if (snap.region !== current.region) {
        setRecordNotice(`当前位置在${REGION_LABELS[snap.region as AutomationRegion] ?? snap.region}，请切换到对应地图区域与路线。`);
        return;
      }
      const last = current.waypoints[current.waypoints.length - 1];
      if (last && Math.hypot(last.x - snap.x, last.y - snap.y) < 60) {
        setRecordNotice("位置已记录，移动后会继续添加。");
        return;
      }
      const added = addWaypoint(current.waypoints, { x: snap.x, y: snap.y });
      if (added.length === current.waypoints.length) return;
      liveRef.current.updateRoute((item) => ({ ...item, waypoints: added }));
      setSelectedPoint(added.length - 1);
      setRecordNotice(`已记录第 ${added.length} 个路点（${Math.round(snap.x)}，${Math.round(snap.y)}）。`);
    } catch {
      setRecordNotice("需要先在外置地图助手里开启实时定位，才能记录当前位置。");
    }
  }, []);

  useEffect(() => {
    if (!recording) return;
    void appendLivePosition();
    const timer = window.setInterval(() => void appendLivePosition(), 900);
    return () => window.clearInterval(timer);
  }, [appendLivePosition, recording]);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const context = canvas.getContext("2d");
    if (!context) return;
    const ratio = window.devicePixelRatio || 1;
    canvas.width = Math.round(size * ratio);
    canvas.height = Math.round(size * ratio);
    context.setTransform(ratio, 0, 0, ratio, 0, 0);
    drawRoutePreview(context, size, image, route, {
      selectedPoint, dragIndex, selectedSegment, liveTrail: recorder.state.liveTrail, beacons: regionBeacons,
    });
  }, [dragIndex, image, recorder.state.liveTrail, regionBeacons, route, selectedPoint, selectedSegment, size]);

  const mapPointFromEvent = (event: React.PointerEvent<HTMLCanvasElement>) => {
    const rect = event.currentTarget.getBoundingClientRect();
    const x = ((event.clientX - rect.left) / Math.max(1, rect.width)) * CANVAS_SIZE;
    const y = ((event.clientY - rect.top) / Math.max(1, rect.height)) * CANVAS_SIZE;
    return { x: Math.min(CANVAS_SIZE, Math.max(0, x)), y: Math.min(CANVAS_SIZE, Math.max(0, y)) };
  };

  const handlePointerDown = (event: React.PointerEvent<HTMLCanvasElement>) => {
    if (!route) return;
    const point = mapPointFromEvent(event);
    if (route.segments && route.segments.length > 0) {
      const hitSegment = hitTestSegment(route, point.x, point.y, (34 * CANVAS_SIZE) / Math.max(1, size));
      if (hitSegment >= 0) setSelectedSegment(hitSegment);
      return;
    }
    event.currentTarget.setPointerCapture(event.pointerId);
    const threshold = (14 * CANVAS_SIZE) / Math.max(1, size);
    const hit = hitTestWaypoint(route.waypoints, point.x, point.y, threshold);
    if (hit >= 0) {
      setSelectedPoint(hit);
      setDragIndex(hit);
    } else {
      const added = addWaypoint(route.waypoints, point);
      if (added.length === route.waypoints.length) return;
      updateRoute((current) => ({ ...current, waypoints: added }));
      setSelectedPoint(added.length - 1);
    }
  };

  const handleExport = () => {
    if (!route) return;
    const text = JSON.stringify(toStandardRoute(route), null, 2);
    const blob = new Blob([`${text}\n`], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = `${route.id}.json`;
    anchor.click();
    URL.revokeObjectURL(url);
    setRecordNotice(`已导出路线「${route.name}」的标准路线文件。`);
  };

  const handleImportText = (text: string) => {
    if (!routesFile) return;
    const result = parseRouteImport(text);
    if (result.error || !result.routes) {
      setRecordNotice(`导入失败：${result.error ?? "路线文件无效"}`);
      return;
    }
    const incomingIds = new Set(result.routes.map((item) => item.id));
    const merged = [...routesFile.routes.filter((item) => !incomingIds.has(item.id)), ...result.routes];
    onChange({ ...routesFile, routes: merged });
    setSelectedRouteId(result.routes[0].id);
    setRegion(result.routes[0].region);
    setSelectedPoint(-1);
    setRecordNotice(`已导入 ${result.routes.length} 条路线，请检查后点击“保存路线”。`);
  };

  const handlePointerMove = (event: React.PointerEvent<HTMLCanvasElement>) => {
    if (dragIndex < 0 || !route) return;
    const point = mapPointFromEvent(event);
    updateRoute((current) => ({ ...current, waypoints: moveWaypoint(current.waypoints, dragIndex, point) }));
  };

  const handlePointerUp = (event: React.PointerEvent<HTMLCanvasElement>) => {
    if (dragIndex >= 0) {
      event.currentTarget.releasePointerCapture(event.pointerId);
      setDragIndex(-1);
    }
  };

  const handleCreate = () => {
    if (!routesFile) return;
    const nextRoute: AutomationRoute = {
      id: createRouteId(region, routesFile.routes),
      name: defaultRouteName(routesFile.routes, REGION_LABELS[region]),
      region,
      loop: false,
      waypoints: [],
    };
    onChange({ ...routesFile, routes: [...routesFile.routes, nextRoute] });
    setSelectedRouteId(nextRoute.id);
    setSelectedPoint(-1);
  };

  const handleDeleteRoute = (targetId: string) => {
    if (!routesFile) return;
    const target = routesFile.routes.find((item) => item.id === targetId);
    if (!target) return;
    const remaining = routesFile.routes.filter((item) => item.id !== targetId);
    const nextFile: RoutesFile = { ...routesFile, routes: remaining };
    onChange(nextFile);
    if (selectedRouteId === targetId) {
      const fallback = remaining.find((item) => item.region === region) ?? remaining[0];
      setSelectedRouteId(fallback?.id ?? "");
      setSelectedPoint(-1);
      setSelectedSegment(-1);
      setValidation(null);
    }
    setRecordNotice(`已删除路线「${target.name}」`);
    onSaveImmediate?.(nextFile);
  };

  const segmented = Boolean(route?.segments && route.segments.length > 0);

  return (
    <div className="h-full w-full flex gap-4 min-h-0 overflow-hidden">
      <aside className="w-72 shrink-0 flex flex-col gap-3 min-h-0">
        <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] p-3 space-y-2">
          <div className="text-[12px] font-semibold text-[var(--text-secondary)]">地图区域</div>
          <div className="grid grid-cols-2 gap-1.5">
            {VISIBLE_REGIONS.map(({ id: key, label }) => (
              <button
                key={key}
                type="button"
                onClick={() => {
                  setRegion(key);
                  setSelectedRouteId("");
                }}
                className={`h-8 rounded-lg border text-[12px] cursor-pointer ${
                  region === key
                    ? "border-[var(--accent)] bg-[var(--bg-active)] text-[var(--accent)] font-semibold"
                    : "border-[var(--border-subtle)] bg-[var(--bg-canvas)] text-[var(--text-secondary)]"
                }`}
              >
                {label}
              </button>
            ))}
          </div>
          <button
            type="button"
            onClick={handleCreate}
            className="w-full h-8 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-canvas)] text-[12px] font-medium flex items-center justify-center gap-1.5 cursor-pointer hover:border-[var(--accent)]"
          >
            <Plus className="w-3.5 h-3.5" /> 新建路线
          </button>
        </div>

        <div className="flex-1 min-h-0 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] overflow-auto p-2 space-y-1">
          {regionRoutes.length === 0 ? (
            <div className="text-[12px] text-[var(--text-muted)] p-2">还没有路线，点击上方新建。</div>
          ) : (
            regionRoutes.map((item) => {
              const ptCount = item.segments && item.segments.length > 0
                ? item.segments.reduce((sum, s) => sum + s.waypoints.length, 0)
                : item.waypoints.length;
              return (
                <div
                  key={item.id}
                  className={`group flex items-center gap-1 rounded-lg border px-2 py-1.5 ${
                    item.id === selectedRouteId
                      ? "border-[var(--accent)] bg-[var(--bg-active)]"
                      : "border-transparent hover:bg-[var(--bg-hover)]"
                  }`}
                >
                  <button
                    type="button"
                    onClick={() => {
                      setSelectedRouteId(item.id);
                      setSelectedPoint(-1);
                    }}
                    className="flex-1 min-w-0 text-left cursor-pointer"
                  >
                    <div className="text-[12.5px] font-medium truncate">{item.name}</div>
                    <div className="text-[11px] text-[var(--text-muted)]">
                      {ptCount} 个路点{item.segments && item.segments.length > 0 ? ` · ${item.segments.length} 段` : ""}{item.loop ? " · 循环" : ""}
                    </div>
                  </button>
                  <button
                    type="button"
                    title="删除此路线"
                    onClick={(event) => {
                      event.stopPropagation();
                      handleDeleteRoute(item.id);
                    }}
                    className="shrink-0 p-1 rounded-md text-[var(--text-muted)] hover:text-[var(--danger)] hover:bg-[var(--bg-canvas)] cursor-pointer"
                  >
                    <Trash2 className="w-3.5 h-3.5" />
                  </button>
                </div>
              );
            })
          )}
        </div>

        <div className="shrink-0 max-h-[62%] overflow-auto">
          <RouteV2Panel
            route={route}
            selectedSegment={selectedSegment}
            onSelectSegment={setSelectedSegment}
            updateRoute={updateRoute}
            recorder={recorder}
            onExport={handleExport}
            onImportText={handleImportText}
          />
        </div>
      </aside>

      <div className="flex-1 min-w-0 min-h-0 flex flex-col gap-3">
        <div className="shrink-0 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] px-4 py-3 flex flex-wrap items-center gap-3">
          {route ? (
            <>
              <label className="flex items-center gap-2 text-[12px] text-[var(--text-secondary)]">
                名称
                <input
                  value={route.name}
                  maxLength={80}
                  onChange={(event) => updateRoute((current) => ({ ...current, name: event.target.value }))}
                  className="h-8 w-56 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-canvas)] px-2.5 text-[13px] text-[var(--text-primary)]"
                />
              </label>
              <label className="flex items-center gap-1.5 text-[12px] text-[var(--text-secondary)] cursor-pointer">
                <input
                  type="checkbox"
                  checked={Boolean(route.loop)}
                  onChange={(event) => updateRoute((current) => ({ ...current, loop: event.target.checked }))}
                />
                循环往返
              </label>
              <span className="text-[12px] text-[var(--text-muted)]">
                {(() => {
                  const pts = segmented ? (route.segments ?? []).flatMap((s) => s.waypoints) : route.waypoints;
                  return `${pts.length} 个路点 · 路程 ${Math.round(routeLength(pts, route.loop))}`;
                })()}
              </span>
              {!segmented ? (
                <>
                  <button
                    type="button"
                    onClick={() => void appendLivePosition()}
                    className="h-8 px-3 rounded-lg border border-[var(--border-subtle)] text-[12px] font-medium cursor-pointer hover:border-[var(--accent)]"
                  >
                    记录当前位置
                  </button>
                  <button
                    type="button"
                    onClick={() => {
                      setRecording((value) => !value);
                      setRecordNotice(null);
                    }}
                    className={`h-8 px-3 rounded-lg border text-[12px] font-medium cursor-pointer ${
                      recording
                        ? "border-[var(--danger)] text-[var(--danger)]"
                        : "border-[var(--border-subtle)] hover:border-[var(--accent)]"
                    }`}
                  >
                    {recording ? "停止记录" : "开始记录"}
                  </button>
                </>
              ) : null}
              <div className="flex-1" />
              <button
                type="button"
                disabled={segmented || selectedPoint < 0}
                onClick={() => {
                  updateRoute((current) => ({ ...current, waypoints: removeWaypoint(current.waypoints, selectedPoint) }));
                  setSelectedPoint(-1);
                }}
                className="h-8 px-3 rounded-lg border border-[var(--border-subtle)] text-[12px] font-medium flex items-center gap-1.5 cursor-pointer disabled:opacity-40 hover:border-[var(--danger)]"
              >
                <Trash2 className="w-3.5 h-3.5" /> 删除选中路点
              </button>
              <button
                type="button"
                onClick={() => handleDeleteRoute(route.id)}
                className="h-8 px-3 rounded-lg border border-[var(--border-subtle)] text-[12px] font-medium flex items-center gap-1.5 cursor-pointer hover:border-[var(--danger)] hover:text-[var(--danger)]"
              >
                <Trash2 className="w-3.5 h-3.5" /> 删除路线
              </button>
              <button
                type="button"
                disabled={saving || Boolean(validation)}
                onClick={onSave}
                className="h-8 px-4 rounded-lg text-[12.5px] font-semibold flex items-center gap-1.5 cursor-pointer disabled:opacity-40"
                style={{ backgroundColor: "var(--accent)", color: "#fff" }}
              >
                <Save className="w-3.5 h-3.5" /> {saving ? "正在保存..." : "保存路线"}
              </button>
            </>
          ) : (
            <div className="text-[12.5px] text-[var(--text-muted)]">选择左侧路线，或新建一条路线后在地图上点击添加路点。</div>
          )}
        </div>

        {validation ? (
          <div className="shrink-0 rounded-lg border border-[var(--danger)] px-3 py-2 text-[12px] text-[var(--danger)]">
            {validation}
          </div>
        ) : null}
        {recordNotice ? (
          <div role="status" className="shrink-0 rounded-lg border border-[var(--border-subtle)] px-3 py-2 text-[12px] text-[var(--text-secondary)]">
            {recordNotice}
          </div>
        ) : null}

        <div ref={wrapperRef} className="flex-1 min-h-0 flex items-center justify-center overflow-hidden rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] relative">
          <canvas
            ref={canvasRef}
            role="img"
            aria-label={segmented ? "路线地图画布，点击线段可选中分段并高亮预览" : "路线地图画布，点击空白处添加路点，拖动路点调整位置"}
            style={{ width: size, height: size, touchAction: "none", cursor: dragIndex >= 0 ? "grabbing" : segmented ? "pointer" : "crosshair" }}
            onPointerDown={handlePointerDown}
            onPointerMove={handlePointerMove}
            onPointerUp={handlePointerUp}
            onPointerCancel={handlePointerUp}
          />
        </div>
        <div className="shrink-0 text-[11.5px] text-[var(--text-muted)] flex items-center justify-between gap-3">
          <span>
            {segmented
              ? "地图与地图助手使用同一套 8192 坐标：点击线段可选中分段并高亮，青色虚线是正在录制时的实时轨迹。"
              : "地图与地图助手使用同一套 8192 坐标：点击空白处添加路点，按住路点可拖动，拖动后松开即可。"}
          </span>
          {!segmented && route && selectedPoint >= 0 && route.waypoints[selectedPoint] ? (
            <span className="tabular-nums shrink-0">
              第 {selectedPoint + 1} 点：{Math.round(route.waypoints[selectedPoint].x)}, {Math.round(route.waypoints[selectedPoint].y)}
            </span>
          ) : null}
        </div>
      </div>
    </div>
  );
}
