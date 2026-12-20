import { efficiencyImages, efficiencyPresets, matchingEfficiencySource } from "./efficiencyPresets";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  ChevronDown,
  Compass,
  Crosshair,
  Download,
  Eraser,
  FolderOpen,
  Image as ImageIcon,
  Layers,
  Maximize2,
  Minimize2,
  Navigation,
  Pencil,
  Play,
  Radio,
  Redo2,
  RotateCcw,
  Save,
  Sparkles,
  Square,
  Trash2,
  Undo2,
  Upload,
} from "lucide-react";
import { mapBridge } from "@/services/mapBridge";
import { starSnapshotBridge } from "@/services/starSnapshotBridge";
import { matchesKey } from "@/utils/hotkeys";
import { getGameDayBjt } from "@/utils/gameTime";
import { useAppStore } from "@/stores/useAppStore";
import type { StarMapMarker } from "@/types/app";
import {
  MAP_SCALE,
  MAP_SIZE,
  REGION_LABELS,
  ROUTE_PALETTE,
  type CoverageStroke,
  type CustomRouteMap,
  type ExportMapResult,
  type KiboSpawnMarker,
  type LivePositionSnapshot,
  type MapOverlayPayload,
  type MapSourceDescriptor,
  type PresetOverlay,
  type PresetMapImage,
  type RegionId,
  type RouteLine,
  type ScanRoutesFile,
  type TeleportBeacon,
  type TeleportsFile,
} from "@/types/map";
import {
  calculateRoutesDistanceMetres,
  exportApBetterMapJson,
  parseImportedRoutes,
} from "@/utils/routeCodec";
import {
  createTileCache,
  mapToScreen,
  markerToScreen,
  renderCompositeMapPng,
  renderMapScene,
  screenToMap,
  type ViewportTransform,
} from "./mapCanvasRenderer";

const MIN_SCALE = 0.06;
const MAX_SCALE = 1.65;

/**
 * 各地区在 8192 画布上的有效范围。
 * 夏露露村是 2048 原生图，瓦片落在 3072~5120；不按这个范围夹取的话，
 * 跟随时会把视口带到四周的黑色空白里（用户说的「飘到地图外」）。
 */
const REGION_VIEW_BOUNDS: Record<RegionId, { x: number; y: number; span: number }> = {
  xysg: { x: 0, y: 0, span: MAP_SIZE },
  fls: { x: 0, y: 0, span: MAP_SIZE },
  xll: { x: 3072, y: 3072, span: 2048 },
};

function clampViewCenter(
  cx: number,
  cy: number,
  scale: number,
  viewW: number,
  viewH: number,
  region: RegionId,
): { cx: number; cy: number } {
  const bounds = REGION_VIEW_BOUNDS[region] ?? REGION_VIEW_BOUNDS.xysg;
  const halfW = viewW / (2 * scale);
  const halfH = viewH / (2 * scale);
  const centerX = bounds.x + bounds.span / 2;
  const centerY = bounds.y + bounds.span / 2;
  const clampAxis = (value: number, min: number, span: number, half: number, center: number) => {
    if (half * 2 >= span) return center;
    return Math.min(min + span - half, Math.max(min + half, value));
  };
  return {
    cx: clampAxis(cx, bounds.x, bounds.span, halfW, centerX),
    cy: clampAxis(cy, bounds.y, bounds.span, halfH, centerY),
  };
}
const COVERAGE_INTERVAL_MS = 10_000;

interface MapAssistantViewProps {
  compactFloating: boolean;
  onToggleCompactFloating: () => void;
}

export function MapAssistantView({
  compactFloating,
  onToggleCompactFloating,
}: MapAssistantViewProps) {
  const { hotkeyOverlay, hotkeyFollow } = useAppStore(s => s.settings);
  const notify = useAppStore((s) => s.notify);
  const mapHighlightKibo = useAppStore((s) => s.mapHighlightKibo);
  const mapHighlightKibos = useAppStore((s) => s.mapHighlightKibos);
  const clearMapHighlightKibo = useAppStore((s) => s.clearMapHighlightKibo);
  const removeMapHighlightKibo = useAppStore((s) => s.removeMapHighlightKibo);

  // Loaded static assets (all 5 built-in route maps + 26 teleport beacons)
  const [scanRoutes, setScanRoutes] = useState<ScanRoutesFile | null>(null);
  const [teleportsFile, setTeleportsFile] = useState<TeleportsFile | null>(null);
  const [customRouteMaps, setCustomRouteMaps] = useState<CustomRouteMap[]>([]);

  // Active source & region
  const [activeSourceId, setActiveSourceId] = useState<string>("scan:xysg");
  const [region, setRegion] = useState<RegionId>("xysg");
  const [panelCollapsed, setPanelCollapsed] = useState(false);
  const [expandedRouteRegions, setExpandedRouteRegions] = useState<Record<string, boolean>>({
    xysg: true,
    fls: false,
  });
  const [openToolSection, setOpenToolSection] = useState<"draw" | null>(null);
  const drawSectionRef = useRef<HTMLElement | null>(null);

  // Viewport transform
  const [vp, setVp] = useState<ViewportTransform>({
    cx: MAP_SIZE / 2,
    cy: MAP_SIZE / 2,
    scale: 0.11,
  });

  // 1. Live coordinate sync & 2. Follow camera
  const [livePos, setLivePos] = useState<LivePositionSnapshot>({
    running: false,
    state: "idle",
    message: "未开启坐标同步",
    captureMode: "",
    region: null,
    x: null,
    y: null,
    heading: null,
    confidence: null,
    sampledAt: null,
  });
  const [followPlayer, setFollowPlayer] = useState(true);
  const [overlayEnabled, setOverlayEnabled] = useState(false);
  const [togglingOverlay, setTogglingOverlay] = useState(false);

  // 3. Kibo coverage overlay
  const [showCoverage, setShowCoverage] = useState(true);
  const [recordCoverage, setRecordCoverage] = useState(false);
  const [savedRadiusM, setMountRadiusM] = useState(55);
  const efficiencyImage = activeSourceId.startsWith("preset:") ? efficiencyImages[activeSourceId.slice(7)] : undefined;
  const mountRadiusM = efficiencyImage ? 80 : savedRadiusM;
  const [coverageStrokes, setCoverageStrokes] = useState<CoverageStroke[]>([]);
  const [coverageScope, setCoverageScope] = useState<{ region: RegionId; gameDay: string } | null>(null);
  const coverageDay = coverageScope?.region === region ? coverageScope.gameDay : null;
  const lastCoverageStampRef = useRef<number>(0);

  // 4. Custom freehand drawing (preserving base map!)
  const [drawMode, setDrawMode] = useState(false);
  const [drawColor, setDrawColor] = useState<string>(ROUTE_PALETTE[0]);
  const [routeWidth, setRouteWidth] = useState(3.5);
  const [showTeleports, setShowTeleports] = useState(true);
  const [showBadges, setShowBadges] = useState(true);
  const [keepPresetWhileDrawing, setKeepPresetWhileDrawing] = useState(true);
  const [draftLines, setDraftLines] = useState<RouteLine[]>([]);
  const [redoStack, setRedoStack] = useState<RouteLine[]>([]);
  const [activeStroke, setActiveStroke] = useState<RouteLine | null>(null);

  // 5. Save & Export PNG + JSON
  const [saveName, setSaveName] = useState("");
  const [exportRes, setExportRes] = useState<2048 | 4096>(2048);
  const [exporting, setExporting] = useState(false);
  const [lastExport, setLastExport] = useState<ExportMapResult | null>(null);

  // Star-color discovery markers (today, current region)
  const [showStarMarkers, setShowStarMarkers] = useState(true);
  const [starMarkers, setStarMarkers] = useState<StarMapMarker[]>([]);
  const [hoveredStarMarkerId, setHoveredStarMarkerId] = useState<number | null>(null);
  const [selectedStarMarkerId, setSelectedStarMarkerId] = useState<number | null>(null);
  const activeUid = useAppStore((s) => s.settings.activeUid);

  // Hover readout
  const [cursorMapPos, setCursorMapPos] = useState<[number, number] | null>(null);
  const [hoveredBeacon, setHoveredBeacon] = useState<TeleportBeacon | null>(null);
  const [renderTick, setRenderTick] = useState(0);

  const canvasWrapRef = useRef<HTMLDivElement>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const tileCacheRef = useRef(createTileCache());
  const coverageBufferRef = useRef<HTMLCanvasElement | null>(null);
  const shiftRef = useRef(false);
  const dragRef = useRef<{
    kind: "pan" | "draw";
    startX: number;
    startY: number;
    origCx: number;
    origCy: number;
  } | null>(null);

  // Build the list of base maps, built-in routes, and saved custom maps (excluding 夏露露村).
  const sourceOptions = useMemo<MapSourceDescriptor[]>(() => {
    const list: MapSourceDescriptor[] = [
      { id: "base:xysg", label: "新芽山谷", region: "xysg", kind: "base" },
      { id: "base:fls", label: "弗利斯城邦", region: "fls", kind: "base" },
      { id: "scan:xysg", label: "新芽山谷扫图路线", region: "xysg", kind: "builtin_scan" },
      { id: "scan:fls", label: "弗利斯扫图路线", region: "fls", kind: "builtin_scan" },
    ];
    if (scanRoutes?.presets) {
      for (const [presetKey, def] of Object.entries(scanRoutes.presets)) {
        if (def.region === "xll" || presetKey.includes("极简")) continue;
        list.push({
          id: `preset:${presetKey}`,
          label: presetKey,
          region: def.region,
          kind: "builtin_preset",
          presetKey,
        });
      }
    }
    for (const cm of customRouteMaps) {
      if (cm.region === "xll") continue;
      list.push({
        id: `custom:${cm.id}`,
        label: cm.name,
        region: cm.region,
        kind: "custom",
        customMapId: cm.id,
      });
    }
    return list;
  }, [scanRoutes, customRouteMaps]);

  const activeSource = useMemo(
    () => sourceOptions.find((s) => s.id === activeSourceId) ?? sourceOptions[0],
    [sourceOptions, activeSourceId],
  );

  // Active preset lines & overlays
  const { presetRoutes, presetOverlays, presetMapImage } = useMemo<{
    presetRoutes: RouteLine[];
    presetOverlays: PresetOverlay[];
    presetMapImage?: PresetMapImage;
  }>(() => {
    if (!activeSource || !scanRoutes) return { presetRoutes: [], presetOverlays: [] };
    if (activeSource.kind === "builtin_scan") {
      return {
        presetRoutes: scanRoutes.drawings[activeSource.region] ?? [],
        presetOverlays: [],
      };
    }
    if (activeSource.kind === "builtin_preset" && activeSource.presetKey) {
      const def = scanRoutes.presets[activeSource.presetKey];
      return {
        presetRoutes: def?.drawings ?? [],
        presetOverlays: def?.overlays ?? [],
        presetMapImage: def?.mapImage,
      };
    }
    if (activeSource.kind === "custom" && activeSource.customMapId) {
      const found = customRouteMaps.find((m) => m.id === activeSource.customMapId);
      return {
        presetRoutes: found?.routes ?? [],
        presetOverlays: [],
      };
    }
    return { presetRoutes: [], presetOverlays: [] };
  }, [activeSource, scanRoutes, customRouteMaps]);

  const kiboSpawnsByRegion = useMemo(() => {
    const grouped: Partial<Record<RegionId, KiboSpawnMarker[]>> = {};
    for (const kibo of mapHighlightKibos) {
      for (const { region: spawnRegion, x, y } of kibo.spawns) {
        (grouped[spawnRegion] ??= []).push({ x, y, kiboId: kibo.kiboId });
      }
    }
    return grouped;
  }, [mapHighlightKibos]);
  const highlightedRegionSpawns = kiboSpawnsByRegion[region];
  const regionStarMarkers = useMemo(
    () => starMarkers.filter((m) => m.uid === activeUid && m.region === region),
    [starMarkers, activeUid, region],
  );
  const eggMarkers = starMarkers.filter((m) => m.uid === activeUid && m.routeId.startsWith("egg:"));
  const focusEgg = (marker: StarMapMarker) => {
    const target = marker.region as RegionId;
    setFollowPlayer(false);
    setRegion(target);
    setActiveSourceId("base:" + target);
    setShowStarMarkers(true);
    setHoveredStarMarkerId(null);
    setSelectedStarMarkerId(marker.id);
    setVp({ cx: marker.x, cy: marker.y, scale: 0.45 });
  };
  const starRegions = (Object.keys(REGION_LABELS) as RegionId[])
    .filter((id) => starMarkers.some((marker) => marker.uid === activeUid && marker.region === id && !marker.routeId.startsWith("egg:")));
  const activeStarMarker =
    regionStarMarkers.find((m) => m.id === hoveredStarMarkerId) ??
    regionStarMarkers.find((m) => m.id === selectedStarMarkerId) ??
    null;

  const showPresetLayer =
    activeSource?.kind !== "base" && (!drawMode || keepPresetWhileDrawing);

  const useEmbeddedMapMarkers = Boolean(presetMapImage && showPresetLayer);
  const regionTeleports = useMemo<TeleportBeacon[]>(
    () => useEmbeddedMapMarkers ? [] : teleportsFile?.regions[region] ?? [],
    [teleportsFile, region, useEmbeddedMapMarkers],
  );

  const allDisplayedRoutes = useMemo(() => {
    const list: RouteLine[] = [];
    if (showPresetLayer) list.push(...presetRoutes);
    list.push(...draftLines);
    return list;
  }, [showPresetLayer, presetRoutes, draftLines]);

  const totalDistanceM = useMemo(
    () => Math.round(calculateRoutesDistanceMetres(region, allDisplayedRoutes)),
    [region, allDisplayedRoutes],
  );

  // Initial load of offline scan-routes.json, teleports.json, custom maps & live tracker state
  useEffect(() => {
    const down = (event: KeyboardEvent) => {
      if (event.key === "Shift") shiftRef.current = true;
    };
    const up = (event: KeyboardEvent) => {
      if (event.key === "Shift") shiftRef.current = false;
    };
    window.addEventListener("keydown", down);
    window.addEventListener("keyup", up);
    return () => {
      window.removeEventListener("keydown", down);
      window.removeEventListener("keyup", up);
    };
  }, []);

  useEffect(() => {
    let active = true;
    Promise.all([
      fetch("/map-assets/scan-routes.json").then((r) => r.json() as Promise<ScanRoutesFile>),
      fetch("/map-assets/teleports.json").then((r) => r.json() as Promise<TeleportsFile>),
      mapBridge.listCustomRouteMaps(),
      mapBridge.getLivePosition(),
    ])
      .then(([routes, teleports, savedMaps, pos]) => {
        if (!active) return;
        setScanRoutes({ ...routes, presets: { ...efficiencyPresets, ...routes.presets } });
        setTeleportsFile(teleports);
        setCustomRouteMaps(savedMaps);
        setLivePos(pos);
      })
      .catch((err) => {
        notify(`加载离线地图资源失败：${String(err)}`);
      });

    let unlisten: (() => void) | null = null;
    void mapBridge.subscribeLivePosition((snap) => {
      if (!active) return;
      setLivePos(snap);
    }).then((fn) => {
      if (!active) fn();
      else unlisten = fn;
    });

    return () => {
      active = false;
      if (unlisten) unlisten();
    };
  }, [notify]);

  useEffect(() => {
    let active = true;
    let request = 0;
    const load = async () => {
      const id = ++request;
      const cov = await mapBridge.loadMapCoverage(region);
      if (!active || id !== request) return;
      setCoverageStrokes(cov.strokes);
      setCoverageScope({ region, gameDay: cov.gameDay });
      setMountRadiusM(cov.mountRadius);
    };
    let unlisten: (() => void) | undefined;
    void mapBridge.subscribeCoverageDayChanged(() => {
      if (!active) return;
      setCoverageScope(null);
      setCoverageStrokes([]);
      lastCoverageStampRef.current = 0;
      void load();
    }).then((fn) => {
      if (!active) {
        fn();
        return;
      }
      unlisten = fn;
      void load();
    });
    return () => {
      active = false;
      unlisten?.();
    };
  }, [region]);

  const loadStarMarkers = useCallback(async () => {
    try {
      const list = await starSnapshotBridge.listStarMapMarkers();
      setStarMarkers((old) => old.length === list.length && old.every((m, i) => m.id === list[i].id && m.uid === list[i].uid) ? old : list);
    } catch {
      // Keep the last visible markers if a transient read fails.
    }
  }, []);

  useEffect(() => {
    let active = true;
    let unlisten: (() => void) | null = null;
    void loadStarMarkers();
    window.addEventListener("focus", loadStarMarkers);
    const timer = window.setInterval(() => {
      if (!document.hidden) void loadStarMarkers();
    }, 10000);
    void starSnapshotBridge.subscribeMarkersUpdated(() => {
      if (active) void loadStarMarkers();
    }).then((fn) => {
      if (!active) {
        fn();
        return;
      }
      unlisten = fn;
    }).catch(() => {});
    return () => {
      window.clearInterval(timer);
      window.removeEventListener("focus", loadStarMarkers);
      active = false;
      unlisten?.();
    };
  }, [activeUid, loadStarMarkers]);

  const clearTodayStarMarkers = async () => {
    try {
      const removed = await starSnapshotBridge.clearStarMapMarkers(getGameDayBjt(Date.now()));
      setSelectedStarMarkerId(null);
      setHoveredStarMarkerId(null);
      await loadStarMarkers();
      notify(removed > 0 ? `已清空今日 ${removed} 处地图标记` : "今日暂无地图标记");
    } catch (err) {
      notify(`清空地图标记失败：${String(err)}`);
    }
  };

  // Fit full map helper
  const fitFullMap = useCallback(
    (targetRegion: RegionId = region) => {
      const wrap = canvasWrapRef.current;
      const w = wrap?.clientWidth ?? 800;
      const h = wrap?.clientHeight ?? 600;
      const bounds = REGION_VIEW_BOUNDS[targetRegion] ?? REGION_VIEW_BOUNDS.xysg;
      const fitScale = Math.max(MIN_SCALE, Math.min(MAX_SCALE, (Math.min(w, h) * 0.92) / bounds.span));
      setVp({
        cx: bounds.x + bounds.span / 2,
        cy: bounds.y + bounds.span / 2,
        scale: fitScale,
      });
    },
    [region],
  );

  // Fit map on first mount once container has real dimensions
  useEffect(() => {
    const id = window.requestAnimationFrame(() => fitFullMap("xysg"));
    return () => window.cancelAnimationFrame(id);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Auto-focus map region & viewport bounding box when jumped from Kibo Pokedex
  useEffect(() => {
    if (!mapHighlightKibo) return;
    const rawTarget = mapHighlightKibo.primaryRegion;
    const fallbackSpawn = mapHighlightKibo.spawns.find((s) => s.region !== "xll");
    const targetRegion: RegionId =
      rawTarget === "xll" ? (fallbackSpawn?.region ?? "xysg") : rawTarget;
    setRegion(targetRegion);
    setActiveSourceId(`base:${targetRegion}`);
    setFollowPlayer(false);

    const pts = mapHighlightKibo.spawns.filter((s) => s.region === targetRegion);
    if (pts.length > 0) {
      const xs = pts.map((p) => p.x);
      const ys = pts.map((p) => p.y);
      const minX = Math.min(...xs);
      const maxX = Math.max(...xs);
      const minY = Math.min(...ys);
      const maxY = Math.max(...ys);
      const cx = (minX + maxX) / 2;
      const cy = (minY + maxY) / 2;
      const wrap = canvasWrapRef.current;
      const w = wrap?.clientWidth ?? 800;
      const h = wrap?.clientHeight ?? 600;
      const span = Math.max(1200, maxX - minX + 900, maxY - minY + 900);
      const scale = Math.max(MIN_SCALE, Math.min(0.45, (Math.min(w, h) * 0.85) / span));
      setVp({ cx, cy, scale });
    }
  }, [mapHighlightKibo]);

  // Follow player automatically + stamp coverage every 10s when live position arrives
  useEffect(() => {
    if (livePos.state !== "tracking" || !livePos.region || livePos.x === null || livePos.y === null) {
      return;
    }

    if (followPlayer) {
      const liveRegion: RegionId = livePos.region;
      if (liveRegion !== region) {
        setRegion(liveRegion);
        setActiveSourceId((prevId) => {
          const match = matchingEfficiencySource(prevId, liveRegion);
          if (match) return match;
          const prevSrc = sourceOptions.find((s) => s.id === prevId);
          if (prevSrc?.region === liveRegion) return prevId;
          if (prevSrc?.kind === "builtin_scan") {
            const scanId = `scan:${liveRegion}`;
            if (sourceOptions.some((s) => s.id === scanId)) return scanId;
          }
          return `base:${liveRegion}`;
        });
      }
      setVp((prev) => {
        const nextCx = livePos.x ?? prev.cx;
        const nextCy = livePos.y ?? prev.cy;
        // Skip redundant state updates when position barely moved (<0.2 map px)
        if (Math.abs(nextCx - prev.cx) < 0.2 && Math.abs(nextCy - prev.cy) < 0.2) {
          return prev;
        }
        const wrap = canvasWrapRef.current;
        const viewW = wrap?.clientWidth ?? 800;
        const viewH = wrap?.clientHeight ?? 600;
        const clamped = clampViewCenter(nextCx, nextCy, prev.scale, viewW, viewH, liveRegion);
        return {
          ...prev,
          cx: clamped.cx,
          cy: clamped.cy,
        };
      });
    }

    if (recordCoverage && livePos.region === region && coverageDay === getGameDayBjt(Date.now())) {
      const now = Date.now();
      if (now - lastCoverageStampRef.current >= COVERAGE_INTERVAL_MS) {
        lastCoverageStampRef.current = now;
        const nextStroke: CoverageStroke = {
          x: livePos.x,
          y: livePos.y,
          radiusM: mountRadiusM,
        };
        setCoverageStrokes((prev) => {
          const next = [...prev, nextStroke];
          void mapBridge.saveMapCoverage(region, savedRadiusM, next, coverageDay);
          return next;
        });
      }
    }
  }, [livePos, followPlayer, recordCoverage, region, mountRadiusM, savedRadiusM, sourceOptions, coverageDay]);

  // Switch active map source
  const selectSource = (src: MapSourceDescriptor) => {
    setActiveSourceId(src.id);
    if (src.region !== region) {
      setRegion(src.region);
      setFollowPlayer(false);
      fitFullMap(src.region);
    }
  };

  // Hydrate initial map overlay state
  useEffect(() => {
    let active = true;
    void mapBridge.getMapOverlayState().then((st) => {
      if (active) setOverlayEnabled(Boolean(st.enabled));
    });
    return () => {
      active = false;
    };
  }, []);

  const overlayPayload = useMemo<MapOverlayPayload>(() => ({
    region,
    sourceLabel: activeSourceId,
    routes: allDisplayedRoutes,
    showWaypointNumbers: true,
    showCoverage,
    coverageStrokes,
    kiboSpawnsByRegion,
  }), [region, activeSourceId, allDisplayedRoutes, showCoverage, coverageStrokes, kiboSpawnsByRegion]);

  useEffect(() => {
    if (overlayEnabled) void mapBridge.updateMapOverlayData(overlayPayload);
  }, [overlayEnabled, overlayPayload]);

  const toggleMapOverlay = async () => {
    if (togglingOverlay) return;
    setTogglingOverlay(true);
    try {
      const next = !overlayEnabled;
      if (next) {
        await mapBridge.updateMapOverlayData(overlayPayload);
        if (!livePos.running) {
          const started = await mapBridge.startLiveTracker();
          setLivePos(started);
        }
      }
      const st = await mapBridge.setMapOverlayEnabled(next);
      setOverlayEnabled(st.enabled);
      notify(
        st.enabled
          ? "已开启小地图覆盖模式：视野 ×2 · 同步路线与已选奇波点位"
          : "已关闭小地图覆盖模式",
      );
    } catch (err) {
      notify(`切换小地图覆盖模式失败：${String(err)}`);
    } finally {
      setTogglingOverlay(false);
    }
  };

  // Start/Stop real live coordinate sync
  const toggleLiveSync = async () => {
    if (livePos.running) {
      const stopped = await mapBridge.stopLiveTracker();
      setLivePos(stopped);
      notify("已停止实时坐标同步");
    } else {
      try {
        const started = await mapBridge.startLiveTracker();
        setLivePos(started);
        notify("已开启小地图实时坐标同步");
      } catch (err) {
        notify(String(err));
      }
    }
  };

  // Manual coverage stamp at current live position or viewport center
  const stampCoverageNow = () => {
    if (coverageDay !== getGameDayBjt(Date.now())) return;
    const x = livePos.region === region && livePos.x !== null ? livePos.x : vp.cx;
    const y = livePos.region === region && livePos.y !== null ? livePos.y : vp.cy;
    const stroke: CoverageStroke = { x: Math.round(x * 10) / 10, y: Math.round(y * 10) / 10, radiusM: mountRadiusM };
    setShowCoverage(true);
    setCoverageStrokes((prev) => {
      const next = [...prev, stroke];
      void mapBridge.saveMapCoverage(region, savedRadiusM, next, coverageDay);
      return next;
    });
    notify(`已标记奇波覆盖 (${Math.round(x)}, ${Math.round(y)}) · 半径 ${mountRadiusM}m`);
  };

  const clearCoverage = async () => {
    await mapBridge.clearMapCoverage(region);
    setCoverageStrokes([]);
    notify(`已清空 ${REGION_LABELS[region]} 今日覆盖`);
  };

  // Undo / Redo for custom drawing
  const handleUndo = useCallback(() => {
    setDraftLines((prev) => {
      if (prev.length === 0) return prev;
      const last = prev[prev.length - 1];
      setRedoStack((r) => [...r, last]);
      return prev.slice(0, -1);
    });
  }, []);

  const handleRedo = useCallback(() => {
    setRedoStack((prev) => {
      if (prev.length === 0) return prev;
      const restored = prev[prev.length - 1];
      setDraftLines((d) => [...d, restored]);
      return prev.slice(0, -1);
    });
  }, []);

  // Save current routes (draft + optional visible preset) as a named custom route map in SQLite
  const handleSaveCustomRouteMap = useCallback(async () => {
    const linesToSave = allDisplayedRoutes;
    if (linesToSave.length === 0) {
      notify("当前画布没有可保存的路线，请先画线或导入路线");
      return;
    }
    const label =
      saveName.trim() || `${REGION_LABELS[region]}-自定义路线-${new Date().toLocaleTimeString("zh-CN", { hour12: false }).replace(/:/g, "")}`;
    const newId = `custom-${Date.now()}`;
    const savedList = await mapBridge.saveCustomRouteMap({
      id: newId,
      name: label,
      region,
      routes: linesToSave,
      updatedAt: new Date().toISOString(),
    });
    setCustomRouteMaps(savedList);
    setDraftLines([]);
    setRedoStack([]);
    setSaveName("");
    setActiveSourceId(`custom:${newId}`);
    notify(`已保存自定义路线图「${label}」`);
  }, [allDisplayedRoutes, notify, region, saveName]);

  // Export HD Composite PNG + APBetterMap JSON
  const handleExportPng = async () => {
    setExporting(true);
    try {
      const pngDataUrl = await renderCompositeMapPng({
        resolution: exportRes,
        region,
        teleports: regionTeleports,
        includeTeleports: showTeleports,
        presetRoutes,
        includePresetRoutes: showPresetLayer,
        presetOverlays,
        presetMapImage,
        customRoutes: draftLines,
        routeWidth,
        showBadges,
        includeCoverage: showCoverage,
        coverageStrokes,
      });
      const routesJson =
        allDisplayedRoutes.length > 0 ? exportApBetterMapJson(region, allDisplayedRoutes) : null;
      const baseName = `${activeSource?.label ?? REGION_LABELS[region]}`;
      const res = await mapBridge.exportMapBundle(baseName, pngDataUrl, routesJson);
      setLastExport(res);
      notify(`导出成功：${res.pngPath}`);
    } catch (err) {
      notify(`导出成图失败：${String(err)}`);
    } finally {
      setExporting(false);
    }
  };

  // Import APBetterMap JSON / CSV / TXT
  const handleImportFile = async (file: File) => {
    try {
      const text = await file.text();
      const imported = parseImportedRoutes(file.name, text, region);
      const firstRegion = Object.keys(imported.routesByRegion)[0] as RegionId;
      const routes = imported.routesByRegion[firstRegion] ?? [];
      const stem = file.name.replace(/\.[^.]+$/, "");
      const newId = `import-${Date.now()}`;
      const savedList = await mapBridge.saveCustomRouteMap({
        id: newId,
        name: stem,
        region: firstRegion,
        routes,
        updatedAt: new Date().toISOString(),
      });
      setCustomRouteMaps(savedList);
      setRegion(firstRegion);
      setActiveSourceId(`custom:${newId}`);
      notify(`已导入「${stem}」（${imported.totalLines} 条路线）`);
    } catch (err) {
      notify(`导入失败：${String(err)}`);
    }
  };

  // Keyboard shortcuts: configurable follow and compact map, Ctrl+Z undo, Ctrl+Y redo, Ctrl+S save
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      const tag = (e.target as HTMLElement | null)?.tagName;
      const editingInput = tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT";

      if (matchesKey(e, hotkeyFollow)) {
        e.preventDefault();
        setFollowPlayer((v) => {
          notify(!v ? "已开启角色跟随" : "已暂停角色跟随");
          return !v;
        });
      } else if (matchesKey(e, hotkeyOverlay)) {
        e.preventDefault();
        onToggleCompactFloating();
      } else if (!editingInput && (e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "z") {
        e.preventDefault();
        handleUndo();
      } else if (!editingInput && (e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "y") {
        e.preventDefault();
        handleRedo();
      } else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "s") {
        e.preventDefault();
        void handleSaveCustomRouteMap();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [handleUndo, handleRedo, handleSaveCustomRouteMap, notify, onToggleCompactFloating, hotkeyOverlay, hotkeyFollow]);

  // Canvas resize observer + 6-layer render effect
  useEffect(() => {
    const wrap = canvasWrapRef.current;
    const canvas = canvasRef.current;
    if (!wrap || !canvas) return;

    const draw = () => {
      const rect = wrap.getBoundingClientRect();
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      const cssW = Math.max(1, Math.floor(rect.width));
      const cssH = Math.max(1, Math.floor(rect.height));
      if (canvas.width !== Math.floor(cssW * dpr) || canvas.height !== Math.floor(cssH * dpr)) {
        canvas.width = Math.floor(cssW * dpr);
        canvas.height = Math.floor(cssH * dpr);
      }
      const ctx = canvas.getContext("2d");
      if (!ctx) return;
      ctx.save();
      ctx.scale(dpr, dpr);

      if (!coverageBufferRef.current) {
        coverageBufferRef.current = document.createElement("canvas");
      }

      renderMapScene({
        ctx,
        width: cssW,
        height: cssH,
        region,
        vp,
        cache: tileCacheRef.current,
        onAssetReady: () => setRenderTick((t) => t + 1),
        teleports: regionTeleports,
        showTeleports,
        hoveredBeaconName: hoveredBeacon?.name ?? null,
        presetRoutes,
        showPresetRoutes: showPresetLayer,
        presetOverlays,
        presetMapImage,
        customRoutes: draftLines,
        activeDraftStroke: activeStroke,
        routeWidth,
        showBadges,
        showCoverage,
        coverageStrokes,
        livePos,
        highlightedSpawns: highlightedRegionSpawns ?? [],
        coverageBuffer: coverageBufferRef.current,
        starMarkers: regionStarMarkers,
        showStarMarkers,
        hoveredStarMarkerId: hoveredStarMarkerId ?? selectedStarMarkerId,
      });
      ctx.restore();
    };

    draw();
    const ro = new ResizeObserver(draw);
    ro.observe(wrap);
    return () => ro.disconnect();
  }, [
    region,
    vp,
    regionTeleports,
    showTeleports,
    hoveredBeacon,
    presetRoutes,
    showPresetLayer,
    presetOverlays,
    presetMapImage,
    draftLines,
    activeStroke,
    routeWidth,
    showBadges,
    showCoverage,
    coverageStrokes,
    livePos,
    highlightedRegionSpawns,
    renderTick,
    regionStarMarkers,
    showStarMarkers,
    hoveredStarMarkerId,
    selectedStarMarkerId,
  ]);

  // Pointer interactions (smooth wheel zoom, left-drag pan or draw, right-drag always pans)
  const handleWheel = (e: React.WheelEvent<HTMLCanvasElement>) => {
    e.preventDefault();
    if (e.deltaY === 0) return;
    const rect = e.currentTarget.getBoundingClientRect();
    const sx = e.clientX - rect.left;
    const sy = e.clientY - rect.top;
    // Normalize wheel delta (supports both stepped mouse wheels and high-res smooth wheels)
    const rawDelta = e.deltaMode === 1 ? e.deltaY * 32 : e.deltaMode === 2 ? e.deltaY * 400 : e.deltaY;
    const clamped = Math.max(-180, Math.min(180, rawDelta));
    const factor = Math.exp(-clamped * 0.0015);

    setVp((prev) => {
      const nextScale = Math.max(MIN_SCALE, Math.min(MAX_SCALE, prev.scale * factor));
      if (Math.abs(nextScale - prev.scale) < 1e-6) return prev;
      // While following player, zoom around viewport center (player) so livePos ticks never yank the camera back
      if (followPlayer) {
        return { ...prev, scale: nextScale };
      }
      const [mxBefore, myBefore] = screenToMap(sx, sy, prev, rect.width, rect.height);
      const nextCx = mxBefore - (sx - rect.width / 2) / nextScale;
      const nextCy = myBefore - (sy - rect.height / 2) / nextScale;
      return { cx: nextCx, cy: nextCy, scale: nextScale };
    });
  };

  const handleMouseDown = (e: React.MouseEvent<HTMLCanvasElement>) => {
    const rect = e.currentTarget.getBoundingClientRect();
    const sx = e.clientX - rect.left;
    const sy = e.clientY - rect.top;

    // Right button or middle button ALWAYS pans (even during drawing mode!)
    const wantsDraw = drawMode && e.button === 0;
    if (!wantsDraw && e.button === 0 && showStarMarkers) {
      let nearest: StarMapMarker | null = null;
      let best = 22;
      for (const marker of regionStarMarkers) {
        const [mx, my] = markerToScreen(marker, vp, rect.width, rect.height);
        const dist = Math.hypot(mx - sx, my - sy);
        if (dist < best) {
          best = dist;
          nearest = marker;
        }
      }
      if (nearest) {
        setSelectedStarMarkerId(nearest.id);
        setHoveredStarMarkerId(nearest.id);
        return;
      }
    }
    if (!wantsDraw && selectedStarMarkerId !== null) setSelectedStarMarkerId(null);
    if (wantsDraw) {
      const [mx, my] = screenToMap(sx, sy, vp, rect.width, rect.height);
      if (mx >= 0 && mx < MAP_SIZE && my >= 0 && my < MAP_SIZE) {
        dragRef.current = { kind: "draw", startX: sx, startY: sy, origCx: vp.cx, origCy: vp.cy };
        setActiveStroke({
          id: `draw-${Date.now()}`,
          color: drawColor,
          points: [[Math.round(mx * 10) / 10, Math.round(my * 10) / 10]],
        });
      }
      return;
    }

    if (e.button === 0 || e.button === 1 || e.button === 2) {
      if (followPlayer) setFollowPlayer(false);
      dragRef.current = { kind: "pan", startX: sx, startY: sy, origCx: vp.cx, origCy: vp.cy };
    }
  };

  const handleMouseMove = (e: React.MouseEvent<HTMLCanvasElement>) => {
    const rect = e.currentTarget.getBoundingClientRect();
    const sx = e.clientX - rect.left;
    const sy = e.clientY - rect.top;
    const [mx, my] = screenToMap(sx, sy, vp, rect.width, rect.height);
    setCursorMapPos([Math.round(mx), Math.round(my)]);

    // Hit-test star markers first so the discovery bubble takes priority.
    if (showStarMarkers && !dragRef.current) {
      let nearest: StarMapMarker | null = null;
      let best = 22;
      for (const marker of regionStarMarkers) {
        const [mx, my] = markerToScreen(marker, vp, rect.width, rect.height);
        const dist = Math.hypot(mx - sx, my - sy);
        if (dist < best) {
          best = dist;
          nearest = marker;
        }
      }
      setHoveredStarMarkerId(nearest?.id ?? null);
      if (nearest) {
        setHoveredBeacon(null);
      }
    }

    // Hit-test teleport beacons for tooltip
    if (showTeleports && !dragRef.current) {
      let nearest: TeleportBeacon | null = null;
      let bestDist = 14;
      for (const b of regionTeleports) {
        const [bx, by] = mapToScreen(b.x, b.y, vp, rect.width, rect.height);
        const d = Math.hypot(bx - sx, by - sy);
        if (d < bestDist) {
          bestDist = d;
          nearest = b;
        }
      }
      setHoveredBeacon(nearest);
    }

    const drag = dragRef.current;
    if (!drag) return;

    if (drag.kind === "pan") {
      const dx = (sx - drag.startX) / vp.scale;
      const dy = (sy - drag.startY) / vp.scale;
      setVp((prev) => ({ ...prev, cx: drag.origCx - dx, cy: drag.origCy - dy }));
    } else if (drag.kind === "draw") {
      const clampedX = Math.max(0, Math.min(MAP_SIZE - 1, Math.round(mx * 10) / 10));
      const clampedY = Math.max(0, Math.min(MAP_SIZE - 1, Math.round(my * 10) / 10));
      setActiveStroke((prev) => {
        if (!prev) return null;
        if (shiftRef.current && prev.points.length >= 1) {
          // 按住 Shift：从起点拉一条直线，吸附到 0/45/90 度，跟画图工具一致
          const [x0, y0] = prev.points[0];
          const dx = clampedX - x0;
          const dy = clampedY - y0;
          const length = Math.hypot(dx, dy);
          if (length < 2) return prev;
          const step = Math.PI / 4;
          const angle = Math.round(Math.atan2(dy, dx) / step) * step;
          const nx = Math.max(0, Math.min(MAP_SIZE - 1, x0 + Math.cos(angle) * length));
          const ny = Math.max(0, Math.min(MAP_SIZE - 1, y0 + Math.sin(angle) * length));
          return { ...prev, points: [prev.points[0], [nx, ny]] };
        }
        const last = prev.points[prev.points.length - 1];
        if (last && Math.hypot(last[0] - clampedX, last[1] - clampedY) < 4 / Math.max(vp.scale, 0.08)) {
          return prev;
        }
        return { ...prev, points: [...prev.points, [clampedX, clampedY]] };
      });
    }
  };

  const finishDrag = () => {
    const drag = dragRef.current;
    dragRef.current = null;
    if (drag?.kind === "draw") {
      setActiveStroke((current) => {
        if (current && current.points.length >= 2) {
          setDraftLines((prev) => [...prev, current]);
          setRedoStack([]);
        }
        return null;
      });
    }
  };

  // Dynamic calibrated scale bar length
  const scaleBar = useMemo(() => {
    const pxPerMeter = vp.scale / MAP_SCALE[region];
    const candidates = [10, 25, 50, 100, 200, 500, 1000];
    let best = 100;
    let bestDiff = Infinity;
    for (const m of candidates) {
      const diff = Math.abs(m * pxPerMeter - 96);
      if (diff < bestDiff) {
        bestDiff = diff;
        best = m;
      }
    }
    return { metres: best, widthPx: Math.round(best * pxPerMeter) };
  }, [vp.scale, region]);

  const builtinScanOptions = sourceOptions.filter((s) => s.kind === "builtin_scan" || s.kind === "builtin_preset");
  const baseOptions = sourceOptions.filter((s) => s.kind === "base");
  const customOptions = sourceOptions.filter((s) => s.kind === "custom");
  const activeStarMarkerPos = useMemo(() => {
    const wrap = canvasWrapRef.current;
    if (!activeStarMarker || !wrap) return null;
    const [x, y] = markerToScreen(activeStarMarker, vp, wrap.clientWidth, wrap.clientHeight);
    if (activeStarMarker.routeId.startsWith("egg:")) {
      const top = y > 155 ? y - 148 : y + 32;
      return { x: Math.max(8, Math.min(wrap.clientWidth - 228, x - 110)), y: top };
    }
    return { x: Math.max(8, Math.min(wrap.clientWidth - 228, x + 18)), y: Math.max(8, y - 28) };
  }, [activeStarMarker, vp, region, renderTick]);

  return (
    <div className="h-full w-full flex overflow-hidden relative bg-[#101622]">
      {/* Left Map Control Rail */}
      {!compactFloating && !panelCollapsed && (
        <aside
          className="w-[316px] shrink-0 h-full min-h-0 border-r flex flex-col overflow-y-auto px-4 py-4 gap-3.5"
          style={{
            backgroundColor: "var(--bg-panel)",
            borderColor: "var(--border-subtle)",
          }}
        >
          {/* Section 1: Live Coordinate Sync, Follow & Game Overlay */}
          <section className="shrink-0 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)]/45 p-3 space-y-2.5">
            <div className="flex items-center justify-between gap-2">
              <h2 className="text-[13.5px] font-semibold text-[var(--text-primary)] flex items-center gap-1.5">
                <Radio className="w-3.5 h-3.5 text-[var(--accent)] shrink-0" />
                <span>定位与游戏浮层</span>
              </h2>
              <span
                className="text-[11px] font-medium px-2 py-0.5 rounded-full bg-[var(--bg-panel)] border border-[var(--border-subtle)] tabular shrink-0"
                style={{
                  color:
                    livePos.state === "tracking"
                      ? "var(--success)"
                      : livePos.running
                        ? "var(--warning)"
                        : "var(--text-muted)",
                }}
              >
                {livePos.state === "tracking"
                  ? "已同步"
                  : livePos.state === "lost"
                    ? "未匹配"
                    : livePos.running
                      ? "搜图中"
                      : "未开启"}
              </span>
            </div>

            <div className="grid grid-cols-2 gap-2">
              <button
                type="button"
                onClick={() => void toggleLiveSync()}
                className="h-8.5 px-2.5 rounded-lg border text-[12.5px] font-medium flex items-center justify-center gap-1.5 cursor-pointer whitespace-nowrap"
                style={{
                  backgroundColor: livePos.running ? "var(--bg-active)" : "var(--bg-panel)",
                  borderColor: livePos.running ? "var(--accent)" : "var(--border-subtle)",
                  color: livePos.running ? "var(--accent)" : "var(--text-primary)",
                }}
              >
                {livePos.running ? <Square className="w-3.5 h-3.5 shrink-0" /> : <Play className="w-3.5 h-3.5 shrink-0" />}
                <span>{livePos.running ? "停止同步" : "同步坐标"}</span>
              </button>

              <button
                type="button"
                onClick={() => setFollowPlayer((v) => !v)}
                className="h-8.5 px-2.5 rounded-lg border text-[12.5px] font-medium flex items-center justify-center gap-1.5 cursor-pointer whitespace-nowrap"
                style={{
                  backgroundColor: followPlayer ? "var(--bg-active)" : "var(--bg-panel)",
                  borderColor: followPlayer ? "var(--accent)" : "var(--border-subtle)",
                  color: followPlayer ? "var(--accent)" : "var(--text-secondary)",
                }}
              >
                <Navigation className="w-3.5 h-3.5 shrink-0" />
                <span>跟随 ({hotkeyFollow})</span>
              </button>
            </div>

            <button
              type="button"
              disabled={togglingOverlay}
              onClick={() => void toggleMapOverlay()}
              title="贴合游戏窗口的透明鼠标穿透层：大世界在小地图显示路线与2倍视野，按 M 打开大地图自动贴合显示全图路线"
              className="w-full h-9 px-3 rounded-lg border text-[12.5px] font-semibold flex items-center justify-center gap-1.5 cursor-pointer disabled:opacity-60 transition-colors whitespace-nowrap"
              style={{
                backgroundColor: overlayEnabled ? "var(--accent)" : "var(--bg-panel)",
                borderColor: overlayEnabled ? "var(--accent)" : "var(--border-subtle)",
                color: overlayEnabled ? "var(--accent-fg)" : "var(--text-primary)",
              }}
            >
              <Layers className="w-3.5 h-3.5 shrink-0" />
              <span>{overlayEnabled ? "关闭小地图覆盖模式" : "开启小地图覆盖模式"}</span>
            </button>

            <div className="text-[11px] text-[var(--text-muted)] text-center leading-tight">
              小地图实时路线 + 视野×2，按 M 自动显大地图
            </div>

            {/* 奇波路线覆盖（与同步/跟随并列常驻） */}
            <div className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-panel)] px-2.5 py-2 space-y-2">
              <div className="flex items-center justify-between text-[12px]">
                <span className="flex items-center gap-1.5 font-semibold text-[var(--text-primary)]">
                  <Compass className="w-3.5 h-3.5 text-[var(--accent)] shrink-0" />
                  奇波路线覆盖
                </span>
                <span className="text-[11px] text-[var(--text-muted)] tabular">{coverageStrokes.length} 点</span>
              </div>
              <div className="grid grid-cols-2 gap-2">
                  <button
                    type="button"
                    onClick={() => setShowCoverage((v) => !v)}
                    className="h-8 rounded-md border text-[12px] font-medium cursor-pointer whitespace-nowrap"
                    style={{
                      backgroundColor: showCoverage ? "var(--bg-active)" : "var(--bg-panel)",
                      borderColor: showCoverage ? "var(--accent)" : "var(--border-subtle)",
                      color: showCoverage ? "var(--accent)" : "var(--text-secondary)",
                    }}
                  >
                    {showCoverage ? "显示覆盖：开" : "显示覆盖：关"}
                  </button>
                  <button
                    type="button"
                    onClick={() => {
                      setRecordCoverage((v) => {
                        if (!v) setShowCoverage(true);
                        return !v;
                      });
                    }}
                    className="h-8 rounded-md border text-[12px] font-medium cursor-pointer whitespace-nowrap"
                    style={{
                      backgroundColor: recordCoverage ? "var(--success-soft)" : "var(--bg-panel)",
                      borderColor: recordCoverage ? "var(--success)" : "var(--border-subtle)",
                      color: recordCoverage ? "var(--success)" : "var(--text-secondary)",
                    }}
                  >
                    {recordCoverage ? "自动记录中" : "自动记录"}
                  </button>
                </div>

                <div className="grid grid-cols-2 gap-2">
                  <button
                    type="button"
                    onClick={stampCoverageNow}
                    className="h-8 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-panel)] text-[12px] text-[var(--text-secondary)] hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)] cursor-pointer whitespace-nowrap"
                  >
                    立即打点
                  </button>
                  <button
                    type="button"
                    onClick={() => void clearCoverage()}
                    className="h-8 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-panel)] text-[12px] text-[var(--text-secondary)] hover:bg-[var(--danger-soft)] hover:text-[var(--danger)] cursor-pointer whitespace-nowrap"
                  >
                    清除本区
                  </button>
                </div>
              </div>

            {/* 星彩出现位置：今日地图标记 */}
            <div className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-panel)] px-2.5 py-2 space-y-2">
              <div className="flex items-center justify-between text-[12px]">
                <span className="flex items-center gap-1.5 font-semibold text-[var(--text-primary)]">
                  <Sparkles className="w-3.5 h-3.5 text-[#B48CFF] shrink-0" />
                  星彩与奇波蛋
                </span>
                <span className="text-[11px] text-[var(--text-muted)] tabular">{regionStarMarkers.length} 处</span>
              </div>
              <div className="grid grid-cols-2 gap-2">
                <button
                  type="button"
                  onClick={() => setShowStarMarkers((v) => !v)}
                  className="h-8 rounded-md border text-[12px] font-medium cursor-pointer whitespace-nowrap"
                  style={{
                    backgroundColor: showStarMarkers ? "var(--star-soft)" : "var(--bg-panel)",
                    borderColor: showStarMarkers ? "var(--star-border)" : "var(--border-subtle)",
                    color: showStarMarkers ? "var(--star)" : "var(--text-secondary)",
                  }}
                >
                  {showStarMarkers ? "显示标记：开" : "显示标记：关"}
                </button>
                <button
                  type="button"
                  onClick={() => void clearTodayStarMarkers()}
                  className="h-8 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-panel)] text-[12px] text-[var(--text-secondary)] hover:bg-[var(--danger-soft)] hover:text-[var(--danger)] cursor-pointer whitespace-nowrap"
                >
                  清空今日标记
                </button>
              </div>
            </div>

            <div className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-panel)] px-3 py-2 text-[12px] space-y-1">
              <div className="flex items-center justify-between gap-2 text-[var(--text-secondary)]">
                <span className="shrink-0">状态</span>
                <span className="text-[var(--text-primary)] truncate text-right" title={livePos.message}>
                  {livePos.message}
                </span>
              </div>
              <div className="flex items-center justify-between gap-2 text-[var(--text-secondary)] tabular">
                <span className="shrink-0">坐标 / 朝向</span>
                <span className="text-[var(--text-primary)] font-medium truncate">
                  {livePos.x !== null && livePos.y !== null
                    ? `${Math.round(livePos.x)}, ${Math.round(livePos.y)} · ${
                        livePos.heading !== null ? `${Math.round(livePos.heading)}°` : "静止"
                      }`
                    : "--"}
                </span>
              </div>
              {livePos.region && livePos.region !== region && livePos.x !== null && (
                <button
                  type="button"
                  onClick={() => {
                    const targetRegion = livePos.region!;
                    setRegion(targetRegion);
                    const scanId = matchingEfficiencySource(activeSourceId, targetRegion) ?? `scan:${targetRegion}`;
                    setActiveSourceId(
                      sourceOptions.some((s) => s.id === scanId) ? scanId : `base:${targetRegion}`,
                    );
                    setFollowPlayer(true);
                  }}
                  className="w-full h-7 mt-1 rounded-md border border-[var(--accent)] bg-[var(--bg-active)] text-[11.5px] font-medium text-[var(--accent)] cursor-pointer"
                >
                  角色在 {REGION_LABELS[livePos.region]} · 点击切图
                </button>
              )}
            </div>
          </section>

          {/* Section 2: Map Base & Built-in + Custom Routes */}
          <section className="shrink-0 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)]/45 p-3 space-y-2.5">
            <div className="flex items-center justify-between gap-2">
              <h2 className="text-[13.5px] font-semibold text-[var(--text-primary)] flex items-center gap-1.5">
                <Layers className="w-3.5 h-3.5 text-[var(--accent)] shrink-0" />
                <span>地区与路线</span>
              </h2>
              <button
                type="button"
                onClick={() => fileInputRef.current?.click()}
                className="text-[11.5px] text-[var(--accent)] hover:underline flex items-center gap-1 cursor-pointer shrink-0 whitespace-nowrap"
              >
                <Upload className="w-3 h-3" />
                <span>导入路线</span>
              </button>
              <input
                ref={fileInputRef}
                type="file"
                accept=".json,.csv,.txt"
                className="hidden"
                onChange={(e) => {
                  const file = e.target.files?.[0];
                  if (file) void handleImportFile(file);
                  e.target.value = "";
                }}
              />
            </div>

            {/* Clean Base Maps (2 regions: 新芽山谷 & 弗利斯城邦) */}
            <div className="grid grid-cols-2 gap-2">
              {baseOptions.map((src) => {
                const selected = activeSourceId === src.id;
                return (
                  <button
                    key={src.id}
                    type="button"
                    onClick={() => selectSource(src)}
                    className="h-8.5 px-2.5 rounded-lg border text-[12.5px] font-medium truncate cursor-pointer transition-colors"
                    style={{
                      backgroundColor: selected ? "var(--bg-active)" : "var(--bg-panel)",
                      borderColor: selected ? "var(--accent)" : "var(--border-subtle)",
                      color: selected ? "var(--accent)" : "var(--text-secondary)",
                    }}
                  >
                    {REGION_LABELS[src.region]}
                    {eggMarkers.some((m) => m.region === src.region) && (
                      <img src="/icons/egg-marker.png" alt="有奇波蛋" className="inline-block ml-1 h-5 w-auto align-middle" />
                    )}
                  </button>
                );
              })}
            </div>

            {/* Built-in Route Maps Grouped by Region Accordion */}
            <div className="text-[11.5px] text-[var(--text-muted)] pt-0.5">
              内置扫图路线
            </div>
            <div className="space-y-1.5">
              {(["xysg", "fls"] as RegionId[])
                .map((rKey) => ({
                  regionId: rKey,
                  items: builtinScanOptions.filter((src) => src.region === rKey),
                }))
                .filter((group) => group.items.length > 0)
                .map((group) => {
                  const isOpen = Boolean(expandedRouteRegions[group.regionId]);
                  const hasSelected = group.items.some((src) => src.id === activeSourceId);
                  return (
                    <div
                      key={group.regionId}
                      className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-panel)] overflow-hidden"
                    >
                      <button
                        type="button"
                        onClick={() =>
                          setExpandedRouteRegions((prev) => ({
                            ...prev,
                            [group.regionId]: !prev[group.regionId],
                          }))
                        }
                        className="w-full h-8.5 px-3 flex items-center justify-between text-[12.5px] font-semibold cursor-pointer hover:bg-[var(--bg-hover)]"
                        style={{
                          color: hasSelected ? "var(--accent)" : "var(--text-primary)",
                        }}
                      >
                        <span className="truncate">
                          {isOpen ? "▾ " : "▸ "}
                          {REGION_LABELS[group.regionId]}
                        </span>
                        <span className="text-[11px] font-medium text-[var(--text-muted)] shrink-0">
                          {group.items.length} 条
                        </span>
                      </button>

                      {isOpen && (
                        <div className="px-2 pb-2 pt-1.5 space-y-1 border-t border-[var(--border-subtle)]/70 bg-[var(--bg-elevated)]/30">
                          {group.items.map((src) => {
                            const selected = activeSourceId === src.id;
                            return (
                              <button
                                key={src.id}
                                type="button"
                                onClick={() => selectSource(src)}
                                title={src.label}
                                className="w-full h-8 px-2.5 rounded-md border flex items-center text-left text-[12px] cursor-pointer"
                                style={{
                                  backgroundColor: selected ? "var(--bg-active)" : "var(--bg-panel)",
                                  borderColor: selected ? "var(--accent)" : "var(--border-subtle)",
                                  color: selected ? "var(--accent)" : "var(--text-primary)",
                                }}
                              >
                                <span className="truncate">{src.label}</span>
                              </button>
                            );
                          })}
                        </div>
                      )}
                    </div>
                  );
                })}
            </div>

            {efficiencyImage && showPresetLayer && (
              <details key={activeSourceId} className="text-xs text-[var(--text-secondary)]">
                <summary className="cursor-pointer">路线全图 · 固定半径 80 米</summary>
                <img src={efficiencyImage} alt={activeSource.label} loading="lazy" className="mt-2 w-full rounded-lg" />
              </details>
            )}
            {/* Route Start / End Legend (when active routes carry endpoint metadata) */}
            {showPresetLayer && presetRoutes.some((r) => r.startInfo || r.endInfo) && (
              <div className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-panel)] p-2.5 space-y-1.5">
                <div className="text-[11.5px] font-semibold text-[var(--text-primary)] flex items-center justify-between">
                  <span>起终点与奇波标注</span>
                  <span className="text-[10.5px] font-normal text-[var(--text-muted)]">点击定位</span>
                </div>
                <div className="space-y-1.5">
                  {presetRoutes.map((route, idx) => {
                    if (route.points.length < 2) return null;
                    const sPt = route.points[0];
                    const ePt = route.points[route.points.length - 1];
                    const sBadge = route.startInfo?.badge ?? `${idx + 1}起`;
                    const eBadge = route.endInfo?.badge ?? `${idx + 1}终`;
                    const panToPt = (pt: [number, number]) => {
                      setFollowPlayer(false);
                      setVp((prev) => ({
                        cx: pt[0],
                        cy: pt[1],
                        scale: Math.max(prev.scale, 0.24),
                      }));
                    };
                    return (
                      <div
                        key={route.id}
                        className="rounded-md border border-[var(--border-subtle)]/80 bg-[var(--bg-elevated)]/40 p-1.5 space-y-1 text-[11px]"
                      >
                        <button
                          type="button"
                          onClick={() => panToPt(sPt)}
                          className="w-full flex items-center gap-1.5 text-left hover:bg-[var(--bg-hover)] rounded px-1 py-0.5 cursor-pointer"
                        >
                          <span
                            className="px-1.5 py-0.5 rounded text-[10px] font-bold shrink-0"
                            style={{ backgroundColor: route.color, color: "#0B111C" }}
                          >
                            {sBadge}
                          </span>
                          {route.startInfo?.iconSrc && (
                            <img
                              src={route.startInfo.iconSrc}
                              alt=""
                              className="w-4 h-4 rounded-full object-cover shrink-0 border border-white/25"
                            />
                          )}
                          <span className="truncate text-[var(--text-primary)] font-medium">
                            {route.startInfo?.label || "起点"}
                          </span>
                          <span className="ml-auto text-[10px] text-[var(--text-muted)] tabular shrink-0">
                            {Math.round(sPt[0])},{Math.round(sPt[1])}
                          </span>
                        </button>

                        <button
                          type="button"
                          onClick={() => panToPt(ePt)}
                          className="w-full flex items-center gap-1.5 text-left hover:bg-[var(--bg-hover)] rounded px-1 py-0.5 cursor-pointer"
                        >
                          <span
                            className="px-1.5 py-0.5 rounded text-[10px] font-bold shrink-0 border"
                            style={{
                              backgroundColor: "#0C131E",
                              borderColor: route.color,
                              color: "#F8FAFC",
                            }}
                          >
                            {eBadge}
                          </span>
                          {route.endInfo?.iconSrc && (
                            <img
                              src={route.endInfo.iconSrc}
                              alt=""
                              className="w-4 h-4 rounded-full object-cover shrink-0 border border-white/25"
                            />
                          )}
                          <span className="truncate text-[var(--text-primary)] font-medium">
                            {route.endInfo?.label || "终点"}
                          </span>
                          <span className="ml-auto text-[10px] text-[var(--text-muted)] tabular shrink-0">
                            {Math.round(ePt[0])},{Math.round(ePt[1])}
                          </span>
                        </button>
                      </div>
                    );
                  })}
                </div>
              </div>
            )}

            {/* Saved Custom Route Maps */}
            <div className="text-[11.5px] text-[var(--text-muted)] pt-0.5">
              已保存自定义路线 ({customOptions.length})
            </div>
            {customOptions.length === 0 ? (
              <div className="text-[11.5px] text-[var(--text-muted)] leading-relaxed px-1">
                画线后展开「自定义画图」用其中的「保存与导出」保存，或导入 APBetterMap JSON
              </div>
            ) : (
              <div className="space-y-1 max-h-[120px] overflow-y-auto">
                {customOptions.map((src) => {
                  const selected = activeSourceId === src.id;
                  return (
                    <div key={src.id} className="flex items-center gap-1.5">
                      <button
                        type="button"
                        onClick={() => selectSource(src)}
                        title={src.label}
                        className="flex-1 min-w-0 h-7.5 px-2.5 rounded-md border text-left text-[12px] truncate cursor-pointer"
                        style={{
                          backgroundColor: selected ? "var(--bg-active)" : "var(--bg-panel)",
                          borderColor: selected ? "var(--accent)" : "var(--border-subtle)",
                          color: selected ? "var(--accent)" : "var(--text-primary)",
                        }}
                      >
                        {src.label}
                      </button>
                      <button
                        type="button"
                        title="删除此自定义路线"
                        onClick={async () => {
                          if (!src.customMapId) return;
                          const next = await mapBridge.deleteCustomRouteMap(src.customMapId);
                          setCustomRouteMaps(next);
                          if (activeSourceId === src.id) setActiveSourceId(`base:${region}`);
                          notify(`已删除「${src.label}」`);
                        }}
                        className="w-7.5 h-7.5 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-panel)] flex items-center justify-center text-[var(--text-muted)] hover:text-[var(--danger)] hover:bg-[var(--danger-soft)] cursor-pointer shrink-0"
                      >
                        <Trash2 className="w-3.5 h-3.5" />
                      </button>
                    </div>
                  );
                })}
              </div>
            )}
          </section>

          {/* 自定义画图：画线工具 + 保存与导出 */}
          <section
            ref={drawSectionRef}
            className="shrink-0 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)]/45 overflow-hidden"
          >
            <button
              type="button"
              onClick={() => {
                const next = openToolSection === "draw" ? null : "draw";
                setOpenToolSection(next);
                if (next) {
                  window.requestAnimationFrame(() => {
                    drawSectionRef.current?.scrollIntoView({ block: "nearest", behavior: "smooth" });
                  });
                }
              }}
              className="w-full h-10 px-3 flex items-center justify-between gap-2 text-[13px] font-semibold text-[var(--text-primary)] hover:bg-[var(--bg-hover)] cursor-pointer"
            >
              <span className="flex items-center gap-1.5 truncate">
                <Pencil className="w-3.5 h-3.5 text-[var(--accent)] shrink-0" />
                <span>自定义画图</span>
              </span>
              <span className="flex items-center gap-1.5 text-[11px] font-normal text-[var(--text-muted)] shrink-0 tabular">
                <span>{drawMode ? "画线中" : `${draftLines.length} 笔`}</span>
                <ChevronDown
                  className={`w-3.5 h-3.5 transition-transform ${
                    openToolSection === "draw" ? "rotate-180" : ""
                  }`}
                />
              </span>
            </button>

            {openToolSection === "draw" && (
              <div className="px-3 pb-3 pt-2 border-t border-[var(--border-subtle)] space-y-2.5">
                <button
                  type="button"
                  onClick={() => {
                    setDrawMode((v) => {
                      if (!v) setFollowPlayer(false);
                      return !v;
                    });
                  }}
                  className="w-full h-8.5 px-2.5 rounded-lg border text-[12px] font-medium flex items-center justify-center gap-1.5 cursor-pointer whitespace-nowrap"
                  style={{
                    backgroundColor: drawMode ? "var(--accent)" : "var(--bg-panel)",
                    borderColor: drawMode ? "var(--accent)" : "var(--border-subtle)",
                    color: drawMode ? "var(--accent-fg)" : "var(--text-primary)",
                  }}
                >
                  <Pencil className="w-3.5 h-3.5 shrink-0" />
                  <span>{drawMode ? "退出画线（左键画 / 右键移）" : "进入底图画线模式"}</span>
                </button>

                <div className="flex items-center justify-between gap-1.5">
                  <div className="flex items-center gap-1.5">
                    {ROUTE_PALETTE.map((hex) => (
                      <button
                        key={hex}
                        type="button"
                        onClick={() => setDrawColor(hex)}
                        title={hex}
                        className="w-5 h-5 rounded-full border cursor-pointer"
                        style={{
                          backgroundColor: hex,
                          borderColor: drawColor.toUpperCase() === hex ? "#FFFFFF" : "rgba(0,0,0,0.45)",
                          boxShadow: drawColor.toUpperCase() === hex ? "0 0 0 2px var(--accent)" : "none",
                        }}
                      />
                    ))}
                  </div>
                  <input
                    type="color"
                    value={drawColor}
                    onChange={(e) => setDrawColor(e.target.value.toUpperCase())}
                    title="自定义颜色"
                    className="w-6 h-6 rounded border border-[var(--border-subtle)] bg-transparent cursor-pointer"
                  />
                </div>

                <div className="flex items-center gap-2 text-[12px]">
                  <span className="text-[var(--text-secondary)] shrink-0">线宽</span>
                  <input
                    type="range"
                    min={2}
                    max={8}
                    step={0.5}
                    value={routeWidth}
                    onChange={(e) => setRouteWidth(Number(e.target.value))}
                    className="flex-1 accent-[var(--accent)] cursor-pointer"
                  />
                  <span className="tabular text-[var(--text-primary)] w-8 text-right">{routeWidth}px</span>
                </div>

                <div className="grid grid-cols-3 gap-1.5">
                  <button
                    type="button"
                    onClick={handleUndo}
                    disabled={draftLines.length === 0}
                    className="h-7.5 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-panel)] text-[11.5px] flex items-center justify-center gap-1 text-[var(--text-secondary)] hover:bg-[var(--bg-hover)] disabled:opacity-40 cursor-pointer"
                  >
                    <Undo2 className="w-3 h-3" />
                    <span>撤销</span>
                  </button>
                  <button
                    type="button"
                    onClick={handleRedo}
                    disabled={redoStack.length === 0}
                    className="h-7.5 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-panel)] text-[11.5px] flex items-center justify-center gap-1 text-[var(--text-secondary)] hover:bg-[var(--bg-hover)] disabled:opacity-40 cursor-pointer"
                  >
                    <Redo2 className="w-3 h-3" />
                    <span>重做</span>
                  </button>
                  <button
                    type="button"
                    onClick={() => {
                      setDraftLines([]);
                      setRedoStack([]);
                    }}
                    disabled={draftLines.length === 0}
                    className="h-7.5 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-panel)] text-[11.5px] flex items-center justify-center gap-1 text-[var(--text-secondary)] hover:bg-[var(--danger-soft)] hover:text-[var(--danger)] disabled:opacity-40 cursor-pointer"
                  >
                    <Eraser className="w-3 h-3" />
                    <span>清空</span>
                  </button>
                </div>

                <label className="flex items-center gap-2 text-[12px] text-[var(--text-secondary)] cursor-pointer">
                  <input
                    type="checkbox"
                    checked={keepPresetWhileDrawing}
                    onChange={(e) => setKeepPresetWhileDrawing(e.target.checked)}
                    className="accent-[var(--accent)]"
                  />
                  <span>画线时保留当前预设路线作参照</span>
                </label>

                {/* 保存与导出（与画图同属「自定义画图」） */}
                <div className="pt-2 border-t border-[var(--border-subtle)]/70 space-y-2">
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-[12px] font-semibold text-[var(--text-primary)] flex items-center gap-1.5">
                      <ImageIcon className="w-3.5 h-3.5 text-[var(--accent)] shrink-0" />
                      保存与导出
                    </span>
                    <span className="text-[11px] text-[var(--text-muted)] tabular">
                      {draftLines.length === 0 ? "先画线再保存" : `${draftLines.length} 笔待保存`}
                    </span>
                  </div>

                  <div className="flex items-center gap-1.5">
                    <input
                      type="text"
                      placeholder="路线名称（如：新芽速刷）"
                      value={saveName}
                      onChange={(e) => setSaveName(e.target.value)}
                      className="flex-1 min-w-0 h-8 px-2.5 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-panel)] text-[12px] text-[var(--text-primary)] placeholder:text-[var(--text-muted)]"
                    />
                    <button
                      type="button"
                      onClick={() => void handleSaveCustomRouteMap()}
                      title="保存路线到本地列表 (Ctrl+S)"
                      className="h-8 px-2.5 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-panel)] text-[12px] text-[var(--text-primary)] hover:bg-[var(--bg-hover)] flex items-center gap-1 shrink-0 cursor-pointer whitespace-nowrap"
                    >
                      <Save className="w-3.5 h-3.5" />
                      <span>保存</span>
                    </button>
                  </div>

                  <div className="flex items-center gap-1.5">
                    <select
                      value={exportRes}
                      onChange={(e) => setExportRes(Number(e.target.value) as 2048 | 4096)}
                      className="h-8 px-2 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-panel)] text-[12px] text-[var(--text-primary)]"
                    >
                      <option value={2048}>2048px</option>
                      <option value={4096}>4096px</option>
                    </select>
                    <button
                      type="button"
                      disabled={exporting}
                      onClick={() => void handleExportPng()}
                      className="flex-1 h-8 px-2.5 rounded-md text-[12px] font-medium flex items-center justify-center gap-1.5 cursor-pointer disabled:opacity-50 whitespace-nowrap"
                      style={{
                        backgroundColor: "var(--accent)",
                        color: "var(--accent-fg)",
                      }}
                    >
                      <Download className="w-3.5 h-3.5 shrink-0" />
                      <span>{exporting ? "导出中..." : "导出 PNG + JSON"}</span>
                    </button>
                  </div>

                  {lastExport && (
                    <button
                      type="button"
                      onClick={() => void mapBridge.openExportDir(lastExport.exportDir)}
                      className="w-full h-7.5 px-2 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-panel)] text-[11.5px] text-[var(--accent)] hover:bg-[var(--bg-hover)] flex items-center justify-center gap-1.5 cursor-pointer"
                    >
                      <FolderOpen className="w-3.5 h-3.5" />
                      <span>打开导出目录</span>
                    </button>
                  )}

                  <div className="text-[11px] text-[var(--text-muted)] leading-relaxed">
                    保存后会出现在上方「已保存自定义路线」，可再次选中继续编辑。
                  </div>
                </div>
              </div>
            )}
          </section>
        </aside>
      )}

      {/* Main Interactive Offline Tile Canvas */}
      <div ref={canvasWrapRef} className="flex-1 min-w-0 h-full relative overflow-hidden">
        <canvas
          ref={canvasRef}
          onWheel={handleWheel}
          onMouseDown={handleMouseDown}
          onMouseMove={handleMouseMove}
          onMouseUp={finishDrag}
          onMouseLeave={() => {
            finishDrag();
            setHoveredStarMarkerId(null);
            setHoveredBeacon(null);
          }}
          onContextMenu={(e) => e.preventDefault()}
          className={`w-full h-full block ${drawMode ? "cursor-crosshair" : "cursor-grab active:cursor-grabbing"}`}
        />

        {showStarMarkers && activeStarMarker && activeStarMarkerPos && (
          <div
            className="absolute z-20 w-[220px] rounded-xl border px-3 py-2.5 shadow-xl pointer-events-none backdrop-blur-md"
            style={{
              left: activeStarMarkerPos.x,
              top: activeStarMarkerPos.y,
              backgroundColor: "rgba(24, 16, 46, 0.94)",
              borderColor: "rgba(196, 164, 255, 0.8)",
              color: "#F8FAFC",
            }}
          >
            <div className="flex items-center gap-2">
              {activeStarMarker.routeId.startsWith("egg:") ? <img src="/icons/egg-marker.png" alt="" className="h-6 w-auto shrink-0" /> : <img src="/icons/starcolor-marker.png" alt="" className="w-6 h-6 shrink-0" />}
              <span className="text-[13px] font-semibold text-[#FFE08A]">{activeStarMarker.routeId.startsWith("egg:") ? "奇波蛋发现位置" : "星彩出现位置"}</span>
            </div>
            <div className="mt-1.5 text-[12px] text-[#E9D5FF] truncate" title={activeStarMarker.routeName || "自动任务"}>
              {activeStarMarker.routeName || "自动任务"}
            </div>
            <div className="mt-1 text-[11.5px] text-[#CBD5E1] tabular">
              发现时间：{new Date(activeStarMarker.detectedAt).toLocaleString("zh-CN", { timeZone: "Asia/Shanghai", hour12: false })}
            </div>
            <div className="mt-0.5 text-[11px] text-[#94A3B8] tabular">
              坐标：{Math.round(activeStarMarker.x)}, {Math.round(activeStarMarker.y)}
            </div>
          </div>
        )}

        {/* Unified Responsive Top HUD Bar (Never overlaps or overflows on narrow windows) */}
        <div className="absolute top-3 left-3 right-3 flex flex-wrap items-center justify-between gap-2 pointer-events-none">
          {eggMarkers.length > 0 && (
            <div className="basis-full flex justify-center">
              <div className="flex items-center gap-2 rounded-lg border border-amber-400/60 bg-slate-950/90 px-3 py-1.5 text-[12px] text-amber-100 shadow-md pointer-events-auto">
                <img src="/icons/egg-marker.png" alt="" className="h-5 w-auto" />
                <span className="font-semibold">奇波蛋</span>
                {(Object.keys(REGION_LABELS) as RegionId[]).map((r) => {
                  const eggs = eggMarkers.filter((m) => m.region === r);
                  if (!eggs.length) return null;
                  const next = (eggs.findIndex((m) => m.id === selectedStarMarkerId) + 1) % eggs.length;
                  return (
                    <button key={r} type="button" title="点击定位，重复点击切换发现位置"
                      onClick={() => focusEgg(eggs[next])}
                      className="cursor-pointer rounded px-1.5 py-0.5 hover:bg-amber-400/25">
                      {REGION_LABELS[r]} · {eggs.length} 处
                    </button>
                  );
                })}
              </div>
            </div>
          )}
          {starRegions.length > 0 && (
            <div className="basis-full flex justify-center">
              <div className="flex flex-wrap items-center gap-2 rounded-lg border border-violet-400/60 bg-slate-950/90 px-3 py-1.5 text-[12px] text-violet-100 shadow-md pointer-events-auto">
                <Sparkles className="h-3.5 w-3.5 text-violet-300" aria-hidden="true" />
                <span className="font-semibold">有星彩提示</span>
                {starRegions.map((targetRegion) => (
                  <button
                    key={targetRegion}
                    type="button"
                    onClick={() => {
                      setRegion(targetRegion);
                      setActiveSourceId(`base:${targetRegion}`);
                      setFollowPlayer(false);
                      setShowStarMarkers(true);
                      fitFullMap(targetRegion);
                    }}
                    className="cursor-pointer rounded px-1.5 py-0.5 hover:bg-violet-400/25"
                  >
                    {REGION_LABELS[targetRegion]}
                  </button>
                ))}
              </div>
            </div>
          )}
          <div className="flex flex-wrap items-center gap-1.5 pointer-events-auto">
            {!compactFloating && (
              <button
                type="button"
                onClick={() => setPanelCollapsed((v) => !v)}
                className="h-8 px-2.5 rounded-lg border text-[12.5px] font-medium backdrop-blur-md shadow-sm cursor-pointer transition-colors hover:brightness-110 whitespace-nowrap"
                style={{
                  backgroundColor: "rgba(15, 23, 42, 0.88)",
                  borderColor: "rgba(255, 255, 255, 0.22)",
                  color: "#F8FAFC",
                }}
              >
                {panelCollapsed ? "展开栏" : "收起栏"}
              </button>
            )}

            <button
              type="button"
              onClick={() => {
                setFollowPlayer(false);
                fitFullMap(region);
              }}
              title="恢复当前区域全图视野"
              className="h-8 px-2.5 rounded-lg border text-[12.5px] font-medium flex items-center gap-1.5 backdrop-blur-md shadow-sm cursor-pointer transition-colors hover:brightness-110 whitespace-nowrap"
              style={{
                backgroundColor: "rgba(15, 23, 42, 0.88)",
                borderColor: "rgba(255, 255, 255, 0.22)",
                color: "#F8FAFC",
              }}
            >
              <RotateCcw className="w-3.5 h-3.5 shrink-0" />
              <span>全图</span>
            </button>

            {!useEmbeddedMapMarkers && (
              <button
                type="button"
                onClick={() => setShowTeleports((v) => !v)}
                className="h-8 px-2.5 rounded-lg border text-[12.5px] font-medium backdrop-blur-md shadow-sm cursor-pointer transition-colors whitespace-nowrap"
                style={{
                  backgroundColor: showTeleports ? "rgba(37, 99, 235, 0.92)" : "rgba(15, 23, 42, 0.88)",
                  borderColor: showTeleports ? "#60A5FA" : "rgba(255, 255, 255, 0.22)",
                  color: showTeleports ? "#FFFFFF" : "#CBD5E1",
                }}
              >
                信标 ({regionTeleports.length})
              </button>
            )}

            <button
              type="button"
              onClick={() => setShowBadges((v) => !v)}
              title="显示/隐藏路线起点编号"
              className="h-8 px-2.5 rounded-lg border text-[12.5px] font-medium backdrop-blur-md shadow-sm cursor-pointer transition-colors whitespace-nowrap"
              style={{
                backgroundColor: showBadges ? "rgba(37, 99, 235, 0.92)" : "rgba(15, 23, 42, 0.88)",
                borderColor: showBadges ? "#60A5FA" : "rgba(255, 255, 255, 0.22)",
                color: showBadges ? "#FFFFFF" : "#CBD5E1",
              }}
            >
              编号
            </button>
          </div>

          <div className="flex flex-wrap items-center gap-1.5 pointer-events-auto max-w-full">
            <div
              className="h-8 px-2.5 rounded-lg border text-[12.5px] flex items-center gap-2 backdrop-blur-md shadow-sm tabular max-w-[260px]"
              style={{
                backgroundColor: "rgba(15, 23, 42, 0.88)",
                borderColor: "rgba(255, 255, 255, 0.22)",
                color: "#F8FAFC",
              }}
              title={activeSource?.label}
            >
              <span className="font-semibold text-[#F8FAFC] truncate">{activeSource?.label}</span>
              {allDisplayedRoutes.length > 0 && (
                <span className="text-[#CBD5E1] shrink-0 whitespace-nowrap">
                  {allDisplayedRoutes.length}段·{totalDistanceM}m
                </span>
              )}
            </div>

            <button
              type="button"
              onClick={onToggleCompactFloating}
              title={"切换外置地图独立小窗模式 (" + hotkeyOverlay + ")"}
              className="h-8 px-2.5 rounded-lg border text-[12.5px] font-medium flex items-center gap-1.5 backdrop-blur-md shadow-sm cursor-pointer transition-colors hover:brightness-110 whitespace-nowrap"
              style={{
                backgroundColor: compactFloating ? "rgba(37, 99, 235, 0.94)" : "rgba(15, 23, 42, 0.88)",
                borderColor: compactFloating ? "#60A5FA" : "rgba(255, 255, 255, 0.22)",
                color: "#FFFFFF",
              }}
            >
              {compactFloating ? <Minimize2 className="w-3.5 h-3.5 shrink-0" /> : <Maximize2 className="w-3.5 h-3.5 shrink-0" />}
              <span>{compactFloating ? "退出小窗" : "外置小窗"}</span>
            </button>
          </div>
        </div>

        {/* Highlighted Kibo Spawn Banner（可多选，各自带图标） */}
        {mapHighlightKibos.length > 0 && (
          <div
            className={`absolute ${starRegions.length > 0 ? "top-24" : "top-14"} left-1/2 -translate-x-1/2 px-3 py-2 rounded-lg border text-[12.5px] flex flex-wrap items-center gap-2 backdrop-blur-md shadow-md max-w-[92%]`}
            style={{
              backgroundColor: "rgba(15, 23, 42, 0.94)",
              borderColor: "#F59E0B",
              color: "#F8FAFC",
            }}
          >
            <span className="font-semibold text-[#FCD34D] whitespace-nowrap">奇波刷新点</span>
            {mapHighlightKibos.map((kibo) => {
              const inRegion = kibo.spawns.filter((sp) => sp.region === region).length;
              return (
                <span
                  key={kibo.kiboId}
                  className="inline-flex items-center gap-1.5 pl-1 pr-1.5 py-0.5 rounded-md border border-white/15 bg-white/10"
                >
                  <img
                    src={`/kibo-assets/icons/${kibo.kiboId}.png`}
                    alt=""
                    className="w-5 h-5 rounded object-cover bg-black/30"
                    onError={(event) => {
                      event.currentTarget.style.visibility = "hidden";
                    }}
                  />
                  <span className="font-medium text-white whitespace-nowrap">{kibo.name}</span>
                  <span className="tabular text-[11px] text-[#CBD5E1] whitespace-nowrap">
                    {inRegion}/{kibo.spawns.length}
                  </span>
                  <button
                    type="button"
                    onClick={() => removeMapHighlightKibo(kibo.kiboId)}
                    title={`移除「${kibo.name}」`}
                    className="w-4 h-4 rounded text-[11px] leading-none text-[#CBD5E1] hover:text-white hover:bg-white/20 cursor-pointer"
                  >
                    ×
                  </button>
                </span>
              );
            })}
            <button
              type="button"
              onClick={clearMapHighlightKibo}
              className="px-2.5 py-0.5 rounded-md border border-white/25 bg-white/10 text-[12px] font-medium text-white hover:bg-white/20 cursor-pointer shrink-0"
            >
              全部清除
            </button>
          </div>
        )}

        {hoveredBeacon && (
          <div
            className="absolute bottom-14 left-3 px-3 py-1.5 rounded-lg border text-[12.5px] backdrop-blur-md shadow-sm tabular pointer-events-none"
            style={{
              backgroundColor: "rgba(15, 23, 42, 0.92)",
              borderColor: "#60A5FA",
              color: "#F8FAFC",
            }}
          >
            <span className="font-semibold text-[#93C5FD]">{hoveredBeacon.name}</span>
            <span className="ml-2 text-[#E2E8F0]">
              ({Math.round(hoveredBeacon.x)}, {Math.round(hoveredBeacon.y)})
            </span>
          </div>
        )}

        {/* Bottom Status Strip: Cursor Coords + Calibrated Scale Bar */}
        <div className="absolute bottom-3 left-3 right-3 flex flex-wrap items-center justify-between gap-2 pointer-events-none">
          <div
            className="px-3 py-1.5 rounded-lg border text-[12px] font-medium flex items-center gap-2.5 backdrop-blur-md shadow-sm tabular whitespace-nowrap"
            style={{
              backgroundColor: "rgba(15, 23, 42, 0.88)",
              borderColor: "rgba(255, 255, 255, 0.2)",
              color: "#F1F5F9",
            }}
          >
            <Crosshair className="w-3.5 h-3.5 text-[#60A5FA] shrink-0" />
            <span>{REGION_LABELS[region]}</span>
            <span>
              {cursorMapPos ? `X ${cursorMapPos[0]} · Y ${cursorMapPos[1]}` : "X -- · Y --"}
            </span>
            <span className="text-[#CBD5E1]">{Math.round(vp.scale * 100)}%</span>
          </div>

          <div
            className="px-3 py-1.5 rounded-lg border text-[12px] font-medium flex items-center gap-2.5 backdrop-blur-md shadow-sm tabular whitespace-nowrap"
            style={{
              backgroundColor: "rgba(15, 23, 42, 0.88)",
              borderColor: "rgba(255, 255, 255, 0.2)",
              color: "#F8FAFC",
            }}
          >
            <span>{scaleBar.metres} m</span>
            <div
              className="h-1.5 border-b-2 border-x-2 border-[#F8FAFC]"
              style={{ width: Math.max(24, Math.min(180, scaleBar.widthPx)) }}
            />
          </div>
        </div>
      </div>
    </div>
  );
}
