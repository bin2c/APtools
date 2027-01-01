import { EggClicks, readTracking, trackingKey, writeTracking } from "./eggClicks";
import { mapDiscoveries } from "./mapDiscoveries";
import { efficiencyImages, efficiencyPresets, matchingEfficiencySource } from "./efficiencyPresets";
import { buildOptimalSpawnRoutesByRegion, EGG_ROUTE_PALETTE } from "./spawnOptimalRoute";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  AlertTriangle,
  Check,
  Crosshair,
  Download,
  Eraser,
  FolderOpen,
  Image as ImageIcon,
  Layers,
  Maximize2,
  Minimize2,
  Pencil,
  Play,
  Radio,
  Redo2,
  RotateCcw,
  Route as RouteIcon,
  Save,
  Sparkles,
  Square,
  Trash2,
  Undo2,
  Upload,
  X,
} from "lucide-react";
import { listen } from "@tauri-apps/api/event";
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
  exportRouteJson,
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

let liveSyncManuallyStopped = false;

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
  const [discoveryEnabled, setDiscoveryEnabled] = useState(false);
  const [overlayEnabled, setOverlayEnabled] = useState(false);
  const [togglingOverlay, setTogglingOverlay] = useState(false);

  // 3. Kibo coverage overlay
  const [showCoverage] = useState(false);
  const [recordCoverage] = useState(false);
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
  type MapUndoAction =
    | { kind: "draft_line" }
    | { kind: "clear_drafts"; lines: RouteLine[] }
    | { kind: "clear_coverage"; region: RegionId; strokes: CoverageStroke[]; radiusM: number; day: string }
    | { kind: "clear_star_markers"; markers: StarMapMarker[] };
  const [mapUndoStack, setMapUndoStack] = useState<MapUndoAction[]>([]);
  const mapUndoStackRef = useRef<MapUndoAction[]>([]);
  mapUndoStackRef.current = mapUndoStack;
  const regionRef = useRef<RegionId>(region);
  regionRef.current = region;

  // 5. Save & Export PNG + JSON
  const [saveName, setSaveName] = useState("");
  const [exportRes, setExportRes] = useState<2048 | 4096>(2048);
  const [exporting, setExporting] = useState(false);
  const [lastExport, setLastExport] = useState<ExportMapResult | null>(null);

  // Star-color & Kibo egg discovery markers (independent toggles)
  const [showStarMarkers, setShowStarMarkers] = useState(true);
  const [showEggMarkers, setShowEggMarkers] = useState(true);
  const [planOptimalRoute, setPlanOptimalRoute] = useState(false);
  const [planEggRoute, setPlanEggRoute] = useState(false);
  const [starAutoRecord, setStarAutoRecord] = useState(true);
  const [starMarkers, setStarMarkers] = useState<StarMapMarker[]>([]);
  const [hoveredStarMarkerId, setHoveredStarMarkerId] = useState<number | null>(null);
  const [selectedStarMarkerId, setSelectedStarMarkerId] = useState<number | null>(null);
  const [evidenceUrls, setEvidenceUrls] = useState<Record<string, string>>({});
  const [starActionMsg, setStarActionMsg] = useState<{ markerId: number; kind: "info" | "ok" | "err"; text: string } | null>(null);
  const [starFpBusyId, setStarFpBusyId] = useState<number | null>(null);
  const starCardHoveredRef = useRef(false);
  const starHoverTimerRef = useRef<number | null>(null);
  const activeUid = useAppStore((s) => s.settings.activeUid)?.trim() || "default";
  const pickedEggsStorageKey = `aptools_picked_eggs_v1:${activeUid || "default"}:${getGameDayBjt(Date.now())}`;
  const caughtStarsStorageKey = `aptools_caught_stars_v1:${activeUid || "default"}:${getGameDayBjt(Date.now())}`;
  const dismissedStarsStorageKey = `aptools_dismissed_fp_stars_v1:${activeUid || "default"}:${getGameDayBjt(Date.now())}`;
  const [pickedEggIds, setPickedEggIds] = useState<Set<number>>(() => {
    try {
      const raw = localStorage.getItem(pickedEggsStorageKey);
      if (raw) {
        const parsed = JSON.parse(raw);
        if (Array.isArray(parsed)) {
          return new Set(parsed.filter((v): v is number => typeof v === "number"));
        }
      }
    } catch {
      // ignore storage errors
    }
    return new Set();
  });
  const [caughtStarIds, setCaughtStarIds] = useState<Set<number>>(() => {
    try {
      const raw = localStorage.getItem(caughtStarsStorageKey);
      if (raw) {
        const parsed = JSON.parse(raw);
        if (Array.isArray(parsed)) {
          return new Set(parsed.filter((v): v is number => typeof v === "number"));
        }
      }
    } catch {
      // ignore
    }
    return new Set();
  });
  const [dismissedFalsePositiveIds, setDismissedFalsePositiveIds] = useState<Set<number>>(() => {
    try {
      const raw = localStorage.getItem(dismissedStarsStorageKey);
      if (raw) {
        const parsed = JSON.parse(raw);
        if (Array.isArray(parsed)) {
          return new Set(parsed.filter((v): v is number => typeof v === "number"));
        }
      }
    } catch {
      // ignore
    }
    return new Set();
  });

  useEffect(() => {
    try {
      const raw = localStorage.getItem(pickedEggsStorageKey);
      if (raw) {
        const parsed = JSON.parse(raw);
        if (Array.isArray(parsed)) {
          setPickedEggIds(new Set(parsed.filter((v): v is number => typeof v === "number")));
          return;
        }
      }
    } catch {
      // ignore
    }
    setPickedEggIds(new Set());
  }, [pickedEggsStorageKey]);

  useEffect(() => {
    try {
      const raw = localStorage.getItem(caughtStarsStorageKey);
      if (raw) {
        const parsed = JSON.parse(raw);
        if (Array.isArray(parsed)) {
          setCaughtStarIds(new Set(parsed.filter((v): v is number => typeof v === "number")));
        } else {
          setCaughtStarIds(new Set());
        }
      } else {
        setCaughtStarIds(new Set());
      }
    } catch {
      setCaughtStarIds(new Set());
    }
    try {
      const raw = localStorage.getItem(dismissedStarsStorageKey);
      if (raw) {
        const parsed = JSON.parse(raw);
        if (Array.isArray(parsed)) {
          setDismissedFalsePositiveIds(new Set(parsed.filter((v): v is number => typeof v === "number")));
        } else {
          setDismissedFalsePositiveIds(new Set());
        }
      } else {
        setDismissedFalsePositiveIds(new Set());
      }
    } catch {
      setDismissedFalsePositiveIds(new Set());
    }
  }, [caughtStarsStorageKey, dismissedStarsStorageKey]);

  useEffect(() => {
    return () => {
      if (starHoverTimerRef.current !== null) {
        window.clearTimeout(starHoverTimerRef.current);
      }
    };
  }, []);

  useEffect(() => {
    const sync = (e: StorageEvent) => {
      if (e.key !== caughtStarsStorageKey && e.key !== pickedEggsStorageKey) return;
      try {
        const ids = JSON.parse(e.newValue ?? "[]");
        if (Array.isArray(ids)) (e.key === caughtStarsStorageKey ? setCaughtStarIds : setPickedEggIds)(new Set<number>(ids));
      } catch { /* retain the last good list */ }
    };
    window.addEventListener("storage", sync);
    return () => window.removeEventListener("storage", sync);
  }, [caughtStarsStorageKey, pickedEggsStorageKey]);

  const toggleStarCaught = useCallback(
    (markerId: number) => {
      setCaughtStarIds((prev) => {
        const next = new Set(prev);
        if (next.has(markerId)) next.delete(markerId);
        else next.add(markerId);
        try {
          localStorage.setItem(caughtStarsStorageKey, JSON.stringify(Array.from(next)));
        } catch {
          // ignore
        }
        return next;
      });
    },
    [caughtStarsStorageKey],
  );

  const scheduleClearHoveredStar = useCallback(() => {
    if (starHoverTimerRef.current !== null) {
      window.clearTimeout(starHoverTimerRef.current);
    }
    starHoverTimerRef.current = window.setTimeout(() => {
      starHoverTimerRef.current = null;
      if (!starCardHoveredRef.current) {
        setHoveredStarMarkerId(null);
      }
    }, 260);
  }, []);

  const eggClicks = useMemo(() => new EggClicks(), [pickedEggsStorageKey, region]);
  const [trackedId, setTrackedId] = useState<number | null>(() => readTracking(pickedEggsStorageKey));
  useEffect(() => {
    const sync = () => setTrackedId(readTracking(pickedEggsStorageKey));
    sync();
    const onChange = (e: StorageEvent) => {
      if (e.key === trackingKey(pickedEggsStorageKey)) sync();
    };
    window.addEventListener("storage", onChange);
    return () => {
      eggClicks.cancel();
      window.removeEventListener("storage", onChange);
    };
  }, [eggClicks, pickedEggsStorageKey]);

  const toggleEggPicked = useCallback(
    (markerId: number) => {
      setPickedEggIds((prev) => {
        const next = new Set(prev);
        if (next.has(markerId)) next.delete(markerId);
        else next.add(markerId);
        try {
          localStorage.setItem(pickedEggsStorageKey, JSON.stringify(Array.from(next)));
        } catch {
          // ignore
        }
        return next;
      });
    },
    [pickedEggsStorageKey],
  );

  // Auto-mark Kibo egg as picked when Rust F-key watcher confirms the "获得奇波蛋" modal
  useEffect(() => {
    let disposed = false;
    let unlisten: (() => void) | null = null;
    void listen<{ markerId?: number; discoveryKey?: string; distM?: number }>("egg-auto-picked", (ev) => {
      if (disposed) return;
      if (ev.payload.discoveryKey !== pickedEggsStorageKey) return;
      const markerId = Number(ev.payload?.markerId);
      if (!Number.isFinite(markerId)) return;
      setPickedEggIds((prev) => {
        if (prev.has(markerId)) return prev;
        const next = new Set(prev);
        next.add(markerId);
        try {
          localStorage.setItem(pickedEggsStorageKey, JSON.stringify(Array.from(next)));
        } catch {
          // ignore
        }
        return next;
      });
      if (readTracking(pickedEggsStorageKey) === markerId) {
        writeTracking(pickedEggsStorageKey, null);
      }
      notify("已自动识别捡起奇波蛋，已标记为「已捡」");
    })
      .then((fn) => {
        if (disposed) fn();
        else unlisten = fn;
      })
      .catch(() => {});
    return () => {
      disposed = true;
      unlisten?.();
    };
  }, [pickedEggsStorageKey]);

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
        if (def.region === "xll" || presetKey.includes("极简") || ["弗利斯新扫图路线", "新芽山谷新扫图路线"].includes(presetKey)) continue;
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
        (grouped[spawnRegion] ??= []).push({
          x,
          y,
          kiboId: kibo.kiboId,
          iconSrc: kibo.iconSrc,
          color: kibo.color,
          label: kibo.name,
        });
      }
    }
    return grouped;
  }, [mapHighlightKibos]);
  const highlightedRegionSpawns = kiboSpawnsByRegion[region];
  const totalHighlightedSpawnsCount = useMemo(
    () =>
      Object.values(kiboSpawnsByRegion).reduce((sum, list) => sum + (list?.length ?? 0), 0),
    [kiboSpawnsByRegion],
  );
  useEffect(() => {
    if (mapHighlightKibos.length === 0 && planOptimalRoute) {
      setPlanOptimalRoute(false);
    }
  }, [mapHighlightKibos.length, planOptimalRoute]);
  const optimalSpawnRoutesByRegion = useMemo(
    () =>
      planOptimalRoute
        ? buildOptimalSpawnRoutesByRegion(kiboSpawnsByRegion, teleportsFile?.regions)
        : {},
    [planOptimalRoute, kiboSpawnsByRegion, teleportsFile],
  );
  const optimalRegionRoutes = optimalSpawnRoutesByRegion[region] ?? [];
  const toggleOptimalRoute = useCallback(() => {
    if (totalHighlightedSpawnsCount === 0) {
      notify("请先在奇波图鉴或万物图鉴中添加要显示的奇波/采集物点位");
      return;
    }
    setPlanOptimalRoute((prev) => {
      const next = !prev;
      if (next) {
        const planned = buildOptimalSpawnRoutesByRegion(kiboSpawnsByRegion, teleportsFile?.regions);
        const totalSegs = Object.values(planned).reduce((sum, list) => sum + (list?.length ?? 0), 0);
        notify(`已规划最优路线：将 ${totalHighlightedSpawnsCount} 个奇波/采集点连成 ${totalSegs} 段最优路径（不含蛋和星彩）`);
      } else {
        notify("已关闭最优路线连线");
      }
      return next;
    });
  }, [totalHighlightedSpawnsCount, kiboSpawnsByRegion, teleportsFile, notify]);
  const [todayOnly, setTodayOnly] = useState(true);
  const markerDay = getGameDayBjt(Date.now());
  const regionStarMarkers = useMemo(
    () =>
      starMarkers.filter(
        (m) =>
          m.uid === activeUid &&
          m.region === region &&
          (!todayOnly || m.gameDay === markerDay) &&
          !dismissedFalsePositiveIds.has(m.id),
      ),
    [starMarkers, activeUid, region, todayOnly, markerDay, dismissedFalsePositiveIds],
  );
  const nonEggStarMarkers = useMemo(
    () =>
      starMarkers.filter(
        (m) =>
          m.uid === activeUid &&
          !m.routeId.startsWith("egg:") &&
          (!todayOnly || m.gameDay === markerDay) &&
          !dismissedFalsePositiveIds.has(m.id),
      ),
    [starMarkers, activeUid, todayOnly, markerDay, dismissedFalsePositiveIds],
  );
  const visibleRegionStarMarkers = useMemo(
    () =>
      regionStarMarkers.filter((m) =>
        m.routeId.startsWith("egg:") ? showEggMarkers : showStarMarkers,
      ),
    [regionStarMarkers, showEggMarkers, showStarMarkers],
  );
  const eggMarkers = starMarkers.filter((m) => m.uid === activeUid && m.routeId.startsWith("egg:"));
  const eggSpawnsByRegion = useMemo(() => {
    const visibleEggs = starMarkers.filter(
      (m) =>
        m.uid === activeUid &&
        m.routeId.startsWith("egg:") &&
        (!todayOnly || m.gameDay === markerDay) &&
        !dismissedFalsePositiveIds.has(m.id),
    );
    const unpicked = visibleEggs.filter((m) => !pickedEggIds.has(m.id));
    const pool = unpicked.length > 0 ? unpicked : visibleEggs;
    const grouped: Partial<Record<RegionId, KiboSpawnMarker[]>> = {};
    for (const m of pool) {
      const reg = m.region as RegionId;
      (grouped[reg] ??= []).push({
        x: m.x,
        y: m.y,
        kiboId: `egg:${m.id}`,
        label: "奇波蛋",
      });
    }
    return grouped;
  }, [starMarkers, activeUid, todayOnly, markerDay, dismissedFalsePositiveIds, pickedEggIds]);
  const totalPlannableEggsCount = useMemo(
    () =>
      Object.values(eggSpawnsByRegion).reduce((sum, list) => sum + (list?.length ?? 0), 0),
    [eggSpawnsByRegion],
  );
  useEffect(() => {
    if (totalPlannableEggsCount === 0 && planEggRoute) {
      setPlanEggRoute(false);
    }
  }, [totalPlannableEggsCount, planEggRoute]);
  const optimalEggRoutesByRegion = useMemo(
    () =>
      planEggRoute
        ? buildOptimalSpawnRoutesByRegion(eggSpawnsByRegion, teleportsFile?.regions, {
            idPrefix: "optimal-egg",
            endLabelPrefix: "奇波蛋最优",
            palette: EGG_ROUTE_PALETTE,
          })
        : {},
    [planEggRoute, eggSpawnsByRegion, teleportsFile],
  );
  const optimalEggRegionRoutes = optimalEggRoutesByRegion[region] ?? [];
  const toggleEggOptimalRoute = useCallback(() => {
    if (totalPlannableEggsCount === 0) {
      notify("当前地图上暂无可规划的奇波蛋标记");
      return;
    }
    setPlanEggRoute((prev) => {
      const next = !prev;
      if (next) {
        const planned = buildOptimalSpawnRoutesByRegion(eggSpawnsByRegion, teleportsFile?.regions, {
          idPrefix: "optimal-egg",
          endLabelPrefix: "奇波蛋最优",
          palette: EGG_ROUTE_PALETTE,
        });
        const totalSegs = Object.values(planned).reduce((sum, list) => sum + (list?.length ?? 0), 0);
        notify(`已规划奇波蛋最优路线：将 ${totalPlannableEggsCount} 个奇波蛋连成 ${totalSegs} 段最优路径`);
      } else {
        notify("已关闭奇波蛋最优路线");
      }
      return next;
    });
  }, [totalPlannableEggsCount, eggSpawnsByRegion, teleportsFile, notify]);
  const combinedPlannedRoutesByRegion = useMemo(() => {
    if (!planOptimalRoute && !planEggRoute) return undefined;
    const merged: Partial<Record<RegionId, RouteLine[]>> = {};
    for (const r of ["xysg", "fls", "xll"] as RegionId[]) {
      const list = [
        ...(planOptimalRoute ? (optimalSpawnRoutesByRegion[r] ?? []) : []),
        ...(planEggRoute ? (optimalEggRoutesByRegion[r] ?? []) : []),
      ];
      if (list.length > 0) merged[r] = list;
    }
    return merged;
  }, [planOptimalRoute, planEggRoute, optimalSpawnRoutesByRegion, optimalEggRoutesByRegion]);
  const focusEgg = (marker: StarMapMarker) => {
    const target = marker.region as RegionId;
    setFollowPlayer(false);
    setRegion(target);
    setActiveSourceId("base:" + target);
    if (marker.routeId.startsWith("egg:")) {
      setShowEggMarkers(true);
    } else {
      setShowStarMarkers(true);
    }
    setHoveredStarMarkerId(null);
    setSelectedStarMarkerId(marker.id);
    setVp({ cx: marker.x, cy: marker.y, scale: 0.45 });
  };
  const starRegions = (Object.keys(REGION_LABELS) as RegionId[])
    .filter((id) => nonEggStarMarkers.some((marker) => marker.region === id));
  const activeStarMarker =
    visibleRegionStarMarkers.find((m) => m.id === selectedStarMarkerId) ??
    visibleRegionStarMarkers.find((m) => m.id === hoveredStarMarkerId) ??
    null;
  const activeStarMarkerIsSelected =
    activeStarMarker !== null && activeStarMarker.id === selectedStarMarkerId;
  useEffect(() => {
    const path = activeStarMarker?.evidencePath;
    if (!path || evidenceUrls[path]) return;
    let cancelled = false;
    void starSnapshotBridge
      .readStarPreview(path)
      .then((url) => {
        if (!cancelled && url) {
          setEvidenceUrls((prev) => (prev[path] ? prev : { ...prev, [path]: url }));
        }
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [activeStarMarker?.evidencePath, evidenceUrls]);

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
    if (planOptimalRoute && optimalRegionRoutes.length > 0) list.push(...optimalRegionRoutes);
    if (planEggRoute && optimalEggRegionRoutes.length > 0) list.push(...optimalEggRegionRoutes);
    list.push(...draftLines);
    return list;
  }, [showPresetLayer, presetRoutes, planOptimalRoute, optimalRegionRoutes, planEggRoute, optimalEggRegionRoutes, draftLines]);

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
        if (!pos.running && !liveSyncManuallyStopped) {
          void mapBridge
            .startLiveTracker()
            .then((started) => {
              if (active) setLivePos(started);
            })
            .catch(() => {
              // Game window may not be open yet; keep idle state silently.
            });
        }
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
    const pollId = window.setInterval(() => {
      void mapBridge.loadMapCoverage(region).then((cov) => {
        if (!active) return;
        setCoverageStrokes((prev) => {
          if (cov.strokes.length === prev.length) return prev;
          return cov.strokes;
        });
      }).catch(() => {
        // ignore transient poll errors
      });
    }, 4000);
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
      window.clearInterval(pollId);
      unlisten?.();
    };
  }, [region]);

  const loadStarMarkers = useCallback(async () => {
    try {
      const list = await starSnapshotBridge.listStarMapMarkers();
      setStarMarkers((old) => old.length === list.length && old.every((m, i) => m.id === list[i].id && m.uid === list[i].uid && m.x === list[i].x && m.y === list[i].y && m.region === list[i].region && m.routeId === list[i].routeId && m.gameDay === list[i].gameDay) ? old : list);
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

  useEffect(() => {
    let active = true;
    void starSnapshotBridge
      .getStarAutoRecord()
      .then((enabled) => {
        if (active) setStarAutoRecord(enabled);
      })
      .catch(() => {});
    let unsub: (() => void) | null = null;
    void starSnapshotBridge
      .subscribeAutoRecordChanged((enabled) => {
        if (active) setStarAutoRecord(enabled);
      })
      .then((fn) => {
        if (active) unsub = fn;
        else fn();
      })
      .catch(() => {});
    return () => {
      active = false;
      if (unsub) unsub();
    };
  }, []);

  const toggleStarAutoRecord = async () => {
    const next = !starAutoRecord;
    setStarAutoRecord(next);
    try {
      const saved = await starSnapshotBridge.setStarAutoRecord(next);
      setStarAutoRecord(saved);
      notify(
        saved
          ? "已开启星彩与奇波蛋自动记录"
          : "已关闭自动记录：星彩监控仍会提醒，但不再写入地图标记与今日计数",
      );
    } catch {
      setStarAutoRecord(!next);
    }
  };

  const clearTodayStarMarkers = async () => {
    try {
      const today = getGameDayBjt(Date.now());
      const targetDay = todayOnly ? today : null;
      const toRestore = starMarkers.filter(
        (m) => m.uid === activeUid && (!targetDay || m.gameDay === targetDay),
      );
      const removed = await starSnapshotBridge.clearStarMapMarkers(targetDay);
      if (removed > 0 && toRestore.length > 0) {
        setMapUndoStack((prev) => [...prev.slice(-29), { kind: "clear_star_markers", markers: toRestore }]);
      }
      setSelectedStarMarkerId(null);
      setHoveredStarMarkerId(null);
      await loadStarMarkers();
      const scopeText = todayOnly ? "今日" : "全部";
      notify(removed > 0 ? `已清空${scopeText} ${removed} 处地图标记（按 Ctrl+Z 可撤销）` : `${scopeText}暂无地图标记`);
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

  // Auto-focus map region & viewport bounding box when jumped from Kibo Pokedex or 万物图鉴
  useEffect(() => {
    if (!mapHighlightKibo) return;
    const rawTarget = mapHighlightKibo.primaryRegion;
    const fallbackSpawn = mapHighlightKibo.spawns.find((s) => s.region !== "xll");
    const targetRegion: RegionId =
      mapHighlightKibo.kind === "encyclopedia"
        ? rawTarget
        : rawTarget === "xll"
          ? (fallbackSpawn?.region ?? "xysg")
          : rawTarget;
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
      if (active) {
        const data = st.data as Partial<MapOverlayPayload>;
        setOverlayEnabled(st.enabled && data?.radarEnabled !== false);
        setDiscoveryEnabled(st.enabled && Array.isArray(data?.discoveries));
      }
    });
    return () => {
      active = false;
    };
  }, []);

  const discoveries = useMemo(
    () =>
      mapDiscoveries(
        starMarkers,
        activeUid,
        todayOnly ? markerDay : null,
        dismissedFalsePositiveIds,
        pickedEggIds,
        caughtStarIds,
      ).filter((m) => (m.egg ? showEggMarkers : showStarMarkers)),
    [
      starMarkers,
      activeUid,
      todayOnly,
      markerDay,
      dismissedFalsePositiveIds,
      pickedEggIds,
      caughtStarIds,
      showEggMarkers,
      showStarMarkers,
    ],
  );

  const overlayPayload = useMemo(() => (radar: boolean, markers: boolean): MapOverlayPayload => {
    const regionPlanned = [
      ...(planOptimalRoute ? optimalRegionRoutes : []),
      ...(planEggRoute ? optimalEggRegionRoutes : []),
    ];
    return {
      region,
      sourceLabel: activeSourceId,
      radarEnabled: radar,
      routes: radar ? allDisplayedRoutes : regionPlanned,
      routesByRegion: combinedPlannedRoutesByRegion,
      showWaypointNumbers: radar || planOptimalRoute || planEggRoute,
      showCoverage: false,
      coverageStrokes: [],
      kiboSpawnsByRegion,
      discoveryKeys: markers ? { stars: caughtStarsStorageKey, eggs: pickedEggsStorageKey } : undefined,
      discoveries: markers ? discoveries : undefined,
    };
  }, [
    region,
    activeSourceId,
    allDisplayedRoutes,
    planOptimalRoute,
    planEggRoute,
    optimalRegionRoutes,
    optimalEggRegionRoutes,
    combinedPlannedRoutesByRegion,
    kiboSpawnsByRegion,
    discoveries,
    caughtStarsStorageKey,
    pickedEggsStorageKey,
  ]);

  useEffect(() => {
    if (overlayEnabled || discoveryEnabled) {
      void mapBridge.updateMapOverlayData(overlayPayload(overlayEnabled, discoveryEnabled));
    }
  }, [overlayEnabled, discoveryEnabled, overlayPayload]);

  const toggleMapOverlay = async (_markers = false) => {
    if (togglingOverlay) return;
    const nextEnabled = !(overlayEnabled || discoveryEnabled);
    const radar = nextEnabled;
    const stars = nextEnabled;
    setTogglingOverlay(true);
    try {
      if (nextEnabled) {
        if (!livePos.running) setLivePos(await mapBridge.startLiveTracker());
        setFollowPlayer(true);
        await mapBridge.updateMapOverlayData(overlayPayload(radar, stars));
      }
      if (nextEnabled !== (overlayEnabled || discoveryEnabled)) {
        const state = await mapBridge.setMapOverlayEnabled(nextEnabled);
        if (state.enabled !== nextEnabled) throw new Error("覆盖窗口未能切换");
      }
      setOverlayEnabled(radar);
      setDiscoveryEnabled(stars);
      notify(nextEnabled ? "已开启大底图覆盖（大地图与 2× 小地图同步叠加）" : "已关闭大底图覆盖");
      return true;
    } catch (err) {
      notify("切换大底图覆盖失败 " + String(err));
    } finally {
      setTogglingOverlay(false);
    }
  };

  // Start/Stop real live coordinate sync
  const toggleLiveSync = async () => {
    if (livePos.running) {
      liveSyncManuallyStopped = true;
      if (overlayEnabled || discoveryEnabled) {
        await mapBridge.setMapOverlayEnabled(false);
        setOverlayEnabled(false);
        setDiscoveryEnabled(false);
      }
      const stopped = await mapBridge.stopLiveTracker();
      setLivePos(stopped);
      notify("已停止实时坐标同步");
    } else {
      liveSyncManuallyStopped = false;
      try {
        setFollowPlayer(true);
        const started = await mapBridge.startLiveTracker();
        setLivePos(started);
        notify("已开启小地图实时坐标同步");
      } catch (err) {
        notify(String(err));
      }
    }
  };

  // Unified Undo (Ctrl+Z): supports undoing clear_coverage, clear_star_markers, clear_drafts, and drawn lines
  const handleUndo = useCallback(() => {
    const stack = mapUndoStackRef.current;
    if (stack.length > 0) {
      const top = stack[stack.length - 1];
      setMapUndoStack((prev) => prev.slice(0, -1));
      if (top.kind === "clear_coverage") {
        void mapBridge.saveMapCoverage(top.region, top.radiusM, top.strokes, top.day).then(() => {
          if (regionRef.current === top.region) {
            setCoverageStrokes(top.strokes);
          }
          notify(`已撤销清除本区，恢复 ${REGION_LABELS[top.region]} ${top.strokes.length} 条覆盖记录`);
        });
        return;
      }
      if (top.kind === "clear_star_markers") {
        void starSnapshotBridge
          .restoreStarMapMarkers(top.markers)
          .then(async (restored) => {
            await loadStarMarkers();
            notify(`已撤销清除标记，恢复 ${restored} 处星彩/奇波蛋标记`);
          })
          .catch((err) => notify(`撤销清除标记失败：${String(err)}`));
        return;
      }
      if (top.kind === "clear_drafts") {
        setDraftLines(top.lines);
        notify(`已撤销清空，恢复 ${top.lines.length} 条手绘路线`);
        return;
      }
    }
    setDraftLines((prev) => {
      if (prev.length === 0) return prev;
      const last = prev[prev.length - 1];
      setRedoStack((r) => [...r, last]);
      return prev.slice(0, -1);
    });
  }, [loadStarMarkers, notify]);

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

  // Export HD Composite PNG + Standard Route JSON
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
        allDisplayedRoutes.length > 0 ? exportRouteJson(region, allDisplayedRoutes) : null;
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

  // Import standard Route JSON / CSV / TXT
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
        starMarkers: visibleRegionStarMarkers,
        showStarMarkers: showStarMarkers || showEggMarkers,
        hoveredStarMarkerId: selectedStarMarkerId ?? hoveredStarMarkerId,
        pickedEggIds,
        caughtStarIds,
        todayGameDay: markerDay,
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
    visibleRegionStarMarkers,
    showStarMarkers,
    showEggMarkers,
    hoveredStarMarkerId,
    selectedStarMarkerId,
    pickedEggIds,
    caughtStarIds,
    activeStarMarker,
    markerDay,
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
    if (!wantsDraw && e.button === 0 && (showStarMarkers || showEggMarkers)) {
      let nearest: StarMapMarker | null = null;
      let best = 26;
      for (const marker of visibleRegionStarMarkers) {
        const [mx, my] = markerToScreen(marker, vp, rect.width, rect.height);
        const dist = Math.hypot(mx - sx, my - sy);
        if (dist < best) {
          best = dist;
          nearest = marker;
        }
      }
      if (nearest) {
        if (nearest.routeId.startsWith("egg:")) {
          setSelectedStarMarkerId(null);
          setHoveredStarMarkerId(nearest.id);
          const id = nearest.id;
          eggClicks.press(id, e.detail,
            () => setSelectedStarMarkerId(id),
            () => {
              toggleEggPicked(id);
              if (!pickedEggIds.has(id) && readTracking(pickedEggsStorageKey) === id) {
                writeTracking(pickedEggsStorageKey, null);
                setTrackedId(null);
              }
            });
          return;
        }
        eggClicks.cancel();
        setSelectedStarMarkerId(nearest.id);
        setHoveredStarMarkerId(nearest.id);
        return;
      }
    }
    eggClicks.cancel();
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
    if ((showStarMarkers || showEggMarkers) && !dragRef.current) {
      let nearest: StarMapMarker | null = null;
      let best = 26;
      for (const marker of visibleRegionStarMarkers) {
        const [mx, my] = markerToScreen(marker, vp, rect.width, rect.height);
        const dist = Math.hypot(mx - sx, my - sy);
        if (dist < best) {
          best = dist;
          nearest = marker;
        }
      }
      if (nearest) {
        if (starHoverTimerRef.current !== null) {
          window.clearTimeout(starHoverTimerRef.current);
          starHoverTimerRef.current = null;
        }
        setHoveredStarMarkerId(nearest.id);
        setHoveredBeacon(null);
      } else if (!starCardHoveredRef.current && hoveredStarMarkerId !== null) {
        scheduleClearHoveredStar();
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
          setMapUndoStack((prev) => [...prev.slice(-29), { kind: "draft_line" }]);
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
    if (!activeStarMarker || !wrap || activeStarMarker.routeId.startsWith("egg:")) return null;
    const [x, y] = markerToScreen(activeStarMarker, vp, wrap.clientWidth, wrap.clientHeight);
    return {
      x: Math.max(8, Math.min(wrap.clientWidth - 280, x + 14)),
      y: Math.max(8, Math.min(wrap.clientHeight - 310, y - 24)),
    };
  }, [activeStarMarker, vp, region, renderTick]);

  const handleReportStarFalsePositive = useCallback(
    async (marker: StarMapMarker) => {
      setSelectedStarMarkerId(marker.id);
      setStarFpBusyId(marker.id);
      setStarActionMsg({ markerId: marker.id, kind: "info", text: "正在上报误报并强化过滤…" });
      try {
        const snaps = await starSnapshotBridge.listStarCalendarSnapshots(marker.gameDay);
        const normPath = (p: string) => p.replace(/\\/g, "/").trim().toLowerCase();
        const targetPath = marker.evidencePath ? normPath(marker.evidencePath) : "";
        let matched = targetPath
          ? snaps.find((s) => normPath(s.filePath) === targetPath)
          : undefined;
        if (!matched) {
          const markerTs = Date.parse(marker.detectedAt);
          let bestDiff = 90_000;
          for (const s of snaps) {
            if (s.region !== marker.region) continue;
            const diff = Math.abs(Date.parse(s.createdAt) - markerTs);
            if (Number.isFinite(diff) && diff < bestDiff) {
              bestDiff = diff;
              matched = s;
            }
          }
        }
        if (matched) {
          await starSnapshotBridge.reportFalsePositive(matched.id);
        }
        // Ensure the marker row itself is also deleted from SQLite even if snapshot was missing/cleaned.
        await starSnapshotBridge.deleteStarMapMarker(marker.id).catch(() => false);
        await loadStarMarkers();
        setDismissedFalsePositiveIds((prev) => {
          const next = new Set(prev);
          next.add(marker.id);
          try {
            localStorage.setItem(dismissedStarsStorageKey, JSON.stringify(Array.from(next)));
          } catch {
            // ignore
          }
          return next;
        });
        setSelectedStarMarkerId(null);
        setHoveredStarMarkerId(null);
        starCardHoveredRef.current = false;
        setStarActionMsg(null);
      } catch (err) {
        setStarActionMsg({
          markerId: marker.id,
          kind: "err",
          text: `误报上报失败：${err instanceof Error ? err.message : String(err)}`,
        });
      } finally {
        setStarFpBusyId(null);
      }
    },
    [dismissedStarsStorageKey, loadStarMarkers],
  );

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

            <button
              type="button"
              onClick={() => void toggleLiveSync()}
              className="w-full h-9 px-3 rounded-lg border text-[13px] font-medium flex items-center justify-center gap-1.5 cursor-pointer whitespace-nowrap"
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
              disabled={togglingOverlay}
              onClick={() => void toggleMapOverlay(false)}
              className="w-full h-9 px-3 rounded-lg border text-[13px] font-semibold flex items-center justify-center gap-1.5 cursor-pointer disabled:opacity-60 transition-colors whitespace-nowrap"
              style={{
                backgroundColor: (overlayEnabled || discoveryEnabled) ? "var(--accent)" : "var(--bg-panel)",
                borderColor: (overlayEnabled || discoveryEnabled) ? "var(--accent)" : "var(--border-subtle)",
                color: (overlayEnabled || discoveryEnabled) ? "var(--accent-fg)" : "var(--text-primary)",
              }}
            >
              <Layers className="w-3.5 h-3.5 shrink-0" />
              <span>{(overlayEnabled || discoveryEnabled) ? "关闭大底图覆盖" : "开启大底图覆盖"}</span>
            </button>

            <button
              type="button"
              disabled={totalHighlightedSpawnsCount === 0}
              onClick={toggleOptimalRoute}
              title={
                totalHighlightedSpawnsCount === 0
                  ? "先从奇波图鉴或万物图鉴添加点位到地图，即可一键用动态规划连出最优路线（不含蛋和星彩）"
                  : "按最近传送点 + Held-Karp 状压动态规划自动串联所有已显示的奇波与采集物点位（不含奇波蛋与星彩标记），并同步显示到大底图覆盖"
              }
              className="w-full h-8.5 px-3 rounded-lg border text-[12.5px] font-semibold flex items-center justify-center gap-1.5 cursor-pointer disabled:opacity-45 disabled:cursor-not-allowed transition-colors whitespace-nowrap"
              style={{
                backgroundColor: planOptimalRoute ? "rgba(16, 185, 129, 0.22)" : "var(--bg-panel)",
                borderColor: planOptimalRoute ? "#34D399" : "var(--border-subtle)",
                color: planOptimalRoute ? "#34D399" : "var(--text-primary)",
              }}
            >
              <RouteIcon className="w-3.5 h-3.5 shrink-0" />
              <span>
                {planOptimalRoute
                  ? `已规划最优路线 (${optimalRegionRoutes.length}段)`
                  : totalHighlightedSpawnsCount > 0
                    ? `规划最优路线 (${totalHighlightedSpawnsCount}点)`
                    : "规划最优路线"}
              </span>
            </button>

            {/* 星彩出现位置：今日地图标记 */}
            <div className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-panel)] px-2.5 py-2 space-y-2">
              <div className="flex items-center justify-between text-[12px]">
                <span className="flex items-center gap-1.5 font-semibold text-[var(--text-primary)]">
                  <Sparkles className="w-3.5 h-3.5 text-[#B48CFF] shrink-0" />
                  星彩与奇波蛋
                  <button
                    type="button"
                    title={todayOnly ? "当前仅显示今日游戏日（04:00重置）标记，点击切换查看近7日历史标记" : "当前包含近7日历史星彩标记，点击切回仅今日"}
                    className="px-1.5 py-0.5 rounded border text-[11px] font-medium cursor-pointer transition-colors"
                    style={{
                      backgroundColor: todayOnly ? "rgba(16, 185, 129, 0.14)" : "rgba(245, 158, 11, 0.14)",
                      borderColor: todayOnly ? "rgba(16, 185, 129, 0.45)" : "rgba(245, 158, 11, 0.5)",
                      color: todayOnly ? "#10B981" : "#F59E0B",
                    }}
                    onClick={() => setTodayOnly((v) => !v)}
                  >
                    {todayOnly ? "仅今日" : "含历史"}
                  </button>
                </span>
                <span className="text-[11px] text-[var(--text-muted)] tabular">{regionStarMarkers.length} 处</span>
              </div>
              <div className="relative group">
                <button type="button" aria-pressed={overlayEnabled || discoveryEnabled} disabled={togglingOverlay}
                  onClick={() => void toggleMapOverlay(true)}
                  title="在游戏大地图 (M) 与 2× 小地图上同步叠加显示路线、星彩、奇波蛋、奇波与采集物点位"
                  className="w-full h-8 rounded-md border text-xs font-semibold cursor-pointer disabled:opacity-60"
                  style={{ background: (overlayEnabled || discoveryEnabled) ? "var(--accent)" : "var(--bg-panel)",
                    color: (overlayEnabled || discoveryEnabled) ? "var(--accent-fg)" : "var(--text-primary)",
                    borderColor: (overlayEnabled || discoveryEnabled) ? "var(--accent)" : "var(--border-subtle)" }}>
                  {(overlayEnabled || discoveryEnabled) ? "关闭大底图覆盖" : "大底图覆盖"}
                </button>
                <div
                  role="tooltip"
                  className="pointer-events-none absolute left-1/2 -translate-x-1/2 bottom-full mb-1.5 z-30 w-52 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated,rgba(15,23,42,0.95))] px-2.5 py-1.5 text-[11px] leading-relaxed text-[var(--text-primary)] shadow-lg opacity-0 group-hover:opacity-100 transition-opacity duration-150"
                >
                  {(overlayEnabled || discoveryEnabled)
                    ? "大底图覆盖已开启：游戏内 M 大地图与 2× 小地图均已叠加显示路线与追踪点位，再次点击关闭"
                    : "开启后切回游戏，在大地图 (M) 和左上角 2× 小地图同步叠加显示最优路线、奇波、采集物、星彩与奇波蛋"}
                </div>
              </div>
              <button
                type="button"
                disabled={totalPlannableEggsCount === 0}
                onClick={toggleEggOptimalRoute}
                title="使用 Held-Karp 动态规划将地图上所有奇波蛋点位连成最短路径，并同步显示到大底图覆盖"
                className="w-full h-8 rounded-md border text-[11.5px] font-semibold flex items-center justify-center gap-1.5 cursor-pointer disabled:opacity-45 disabled:cursor-not-allowed transition-colors"
                style={{
                  backgroundColor: planEggRoute ? "rgba(245, 158, 11, 0.22)" : "var(--bg-panel)",
                  borderColor: planEggRoute ? "#F59E0B" : "var(--border-subtle)",
                  color: planEggRoute ? "#F59E0B" : "var(--text-primary)",
                }}
              >
                <RouteIcon className="w-3.5 h-3.5 shrink-0" />
                <span>
                  {planEggRoute
                    ? `已规划奇波蛋路线 (${optimalEggRegionRoutes.length}段)`
                    : totalPlannableEggsCount > 0
                      ? `规划奇波蛋路线 (${totalPlannableEggsCount}个)`
                      : "规划奇波蛋路线"}
                </span>
              </button>
              <div className="grid grid-cols-2 gap-1.5">
                <button
                  type="button"
                  onClick={() => setShowStarMarkers((v) => !v)}
                  className="h-8 rounded-md border text-[11.5px] font-medium cursor-pointer whitespace-nowrap px-1.5"
                  style={{
                    backgroundColor: showStarMarkers ? "var(--star-soft)" : "var(--bg-panel)",
                    borderColor: showStarMarkers ? "var(--star-border)" : "var(--border-subtle)",
                    color: showStarMarkers ? "var(--star)" : "var(--text-secondary)",
                  }}
                >
                  {showStarMarkers ? "星彩标记：开" : "星彩标记：关"}
                </button>
                <button
                  type="button"
                  onClick={() => setShowEggMarkers((v) => !v)}
                  className="h-8 rounded-md border text-[11.5px] font-medium cursor-pointer whitespace-nowrap px-1.5"
                  style={{
                    backgroundColor: showEggMarkers ? "rgba(245, 158, 11, 0.16)" : "var(--bg-panel)",
                    borderColor: showEggMarkers ? "rgba(245, 158, 11, 0.55)" : "var(--border-subtle)",
                    color: showEggMarkers ? "#2563EB" : "var(--text-secondary)",
                  }}
                >
                  {showEggMarkers ? "奇波蛋标：开" : "奇波蛋标：关"}
                </button>
                <button
                  type="button"
                  onClick={() => void toggleStarAutoRecord()}
                  className="h-8 rounded-md border text-[11.5px] font-medium cursor-pointer whitespace-nowrap px-1.5"
                  style={{
                    backgroundColor: starAutoRecord ? "rgba(16, 185, 129, 0.14)" : "var(--bg-panel)",
                    borderColor: starAutoRecord ? "rgba(16, 185, 129, 0.45)" : "var(--border-subtle)",
                    color: starAutoRecord ? "#059669" : "var(--text-secondary)",
                  }}
                >
                  {starAutoRecord ? "自动记录中" : "自动记录"}
                </button>
                <button
                  type="button"
                  onClick={() => void clearTodayStarMarkers()}
                  className="h-8 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-panel)] text-[11.5px] text-[var(--text-secondary)] hover:bg-[var(--danger-soft)] hover:text-[var(--danger)] cursor-pointer whitespace-nowrap px-1.5"
                >
                  {todayOnly ? "清除今日记录" : "清除全部记录"}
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

            {/* Saved Custom Route Maps */}
            <div className="text-[11.5px] text-[var(--text-muted)] pt-0.5">
              已保存自定义路线 ({customOptions.length})
            </div>
            {customOptions.length === 0 ? (
              <div className="text-[11.5px] text-[var(--text-muted)] px-1">
                暂无自定义路线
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

          {/* 自定义画图：画线工具 + 保存与导出（始终展开） */}
          <section
            className="shrink-0 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)]/45 overflow-hidden"
          >
            <div
              className="w-full h-10 px-3 flex items-center justify-between gap-2 text-[13px] font-semibold text-[var(--text-primary)]"
            >
              <span className="flex items-center gap-1.5 truncate">
                <Pencil className="w-3.5 h-3.5 text-[var(--accent)] shrink-0" />
                <span>自定义画图</span>
              </span>
              <span className="flex items-center gap-1.5 text-[11px] font-normal text-[var(--text-muted)] shrink-0 tabular">
                <span>{drawMode ? "画线中" : `${draftLines.length} 笔`}</span>
              </span>
            </div>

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
                    disabled={draftLines.length === 0 && mapUndoStack.length === 0}
                    title="撤销 (Ctrl+Z)：支持撤销画线、清除本区和清除标记"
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
                      if (draftLines.length > 0) {
                        setMapUndoStack((prev) => [...prev.slice(-29), { kind: "clear_drafts", lines: draftLines }]);
                      }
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
                </div>
              </div>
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
            if (!starCardHoveredRef.current) {
              scheduleClearHoveredStar();
            }
            setHoveredBeacon(null);
          }}
          onContextMenu={(e) => e.preventDefault()}
          className={`w-full h-full block ${drawMode ? "cursor-crosshair" : "cursor-grab active:cursor-grabbing"}`}
        />

        {showEggMarkers && activeStarMarkerIsSelected && activeStarMarker?.routeId.startsWith("egg:") && (() => {
          const wrap = canvasWrapRef.current;
          if (!wrap) return null;
          const id = activeStarMarker.id;
          const [x, y] = markerToScreen(activeStarMarker, vp, wrap.clientWidth, wrap.clientHeight);
          const cancel = trackedId === id && discoveryEnabled;
          const isPicked = pickedEggIds.has(id);
          return (
            <div
              className="absolute z-30 flex items-center gap-1.5 rounded-xl border border-slate-600/70 bg-slate-900/95 p-1.5 shadow-xl backdrop-blur-md"
              style={{
                top: y > 82 ? y - 74 : y + 34,
                left: Math.max(4, Math.min(wrap.clientWidth - 216, x - 106)),
              }}
            >
              <button
                type="button"
                className="h-9 px-3 rounded-lg bg-emerald-700 hover:bg-emerald-600 text-white text-sm font-semibold cursor-pointer whitespace-nowrap"
                onClick={() => {
                  toggleEggPicked(id);
                  if (!isPicked && readTracking(pickedEggsStorageKey) === id) {
                    writeTracking(pickedEggsStorageKey, null);
                    setTrackedId(null);
                  }
                  setSelectedStarMarkerId(null);
                }}
              >
                {isPicked ? "取消已捡" : "已捡"}
              </button>
              <button
                type="button"
                disabled={togglingOverlay}
                className="h-9 px-3 rounded-lg bg-blue-600 hover:bg-blue-500 text-white text-sm font-semibold cursor-pointer whitespace-nowrap disabled:opacity-60"
                onClick={async () => {
                  if (!discoveryEnabled && !(await toggleMapOverlay(true))) return;
                  const target = cancel ? null : id;
                  writeTracking(pickedEggsStorageKey, target);
                  setTrackedId(target);
                  setSelectedStarMarkerId(null);
                }}
              >
                {cancel ? "取消跟踪" : "跟踪"}
              </button>
            </div>
          );
        })()}

        {(showStarMarkers || showEggMarkers) && activeStarMarker && activeStarMarkerPos && (() => {
          const isCaught = caughtStarIds.has(activeStarMarker.id);
          const isFpBusy = starFpBusyId === activeStarMarker.id;
          const inlineMsg = starActionMsg?.markerId === activeStarMarker.id ? starActionMsg : null;
          return (
            <div
              onMouseEnter={() => {
                starCardHoveredRef.current = true;
                if (starHoverTimerRef.current !== null) {
                  window.clearTimeout(starHoverTimerRef.current);
                  starHoverTimerRef.current = null;
                }
              }}
              onMouseLeave={() => {
                starCardHoveredRef.current = false;
                if (!activeStarMarkerIsSelected) {
                  scheduleClearHoveredStar();
                }
              }}
              className="absolute z-20 w-[268px] rounded-xl border px-3 py-2.5 shadow-xl backdrop-blur-md pointer-events-auto"
              style={{
                left: activeStarMarkerPos.x,
                top: activeStarMarkerPos.y,
                backgroundColor: "rgba(24, 16, 46, 0.95)",
                borderColor: isCaught ? "rgba(74, 222, 128, 0.85)" : "rgba(196, 164, 255, 0.82)",
                color: "#F8FAFC",
              }}
            >
              <div className="flex items-center justify-between gap-2">
                <div className="flex items-center gap-2 min-w-0">
                    <img src="/icons/starcolor-marker.png" alt="" className="w-6 h-6 shrink-0" />
                  <span className="text-[13px] font-semibold text-[#FFE08A] truncate">
                    星彩出现位置
                  </span>
                  {activeStarMarker.gameDay && activeStarMarker.gameDay !== markerDay && (
                    <span className="px-1.5 py-0.5 rounded bg-amber-500/20 text-amber-300 text-[11px] font-semibold shrink-0 tabular">
                      历史 {activeStarMarker.gameDay.slice(5)}
                    </span>
                  )}
                  {(isCaught) && (
                    <span className="px-1.5 py-0.5 rounded bg-emerald-500/25 text-emerald-300 text-[11px] font-semibold shrink-0">
                      已抓
                    </span>
                  )}
                </div>
                {activeStarMarkerIsSelected && (
                  <button
                    type="button"
                    aria-label="关闭"
                    onClick={() => {
                      starCardHoveredRef.current = false;
                      setSelectedStarMarkerId(null);
                      setHoveredStarMarkerId(null);
                    }}
                    className="w-5 h-5 rounded flex items-center justify-center text-[#CBD5E1] hover:text-white hover:bg-white/15 cursor-pointer shrink-0"
                  >
                    <X className="w-3.5 h-3.5" />
                  </button>
                )}
              </div>
              {activeStarMarker.evidencePath && evidenceUrls[activeStarMarker.evidencePath] && (
                <div className="mt-2 overflow-hidden rounded-lg border border-purple-300/40 bg-black/50">
                  <img
                    src={evidenceUrls[activeStarMarker.evidencePath]}
                    alt="星彩发现证据截图"
                    className="w-full h-[126px] object-contain block"
                  />
                </div>
              )}
              <div className="mt-1.5 text-[12px] text-[#E9D5FF] truncate" title={activeStarMarker.routeName || "自动任务"}>
                {activeStarMarker.routeName || "自动任务"}
              </div>
              <div className="mt-1 text-[11.5px] text-[#CBD5E1] tabular">
                发现时间：{new Date(activeStarMarker.detectedAt).toLocaleString("zh-CN", { timeZone: "Asia/Shanghai", hour12: false })}
              </div>
              <div className="mt-0.5 text-[11px] text-[#94A3B8] tabular">
                坐标：{Math.round(activeStarMarker.x)}, {Math.round(activeStarMarker.y)}
                {activeStarMarker.score > 0 ? ` · 置信度 ${(activeStarMarker.score * 100).toFixed(0)}%` : ""}
              </div>
                <div className="mt-2 space-y-1.5">
                  <div className="grid grid-cols-2 gap-1.5">
                    <button
                      type="button"
                      onClick={() => toggleStarCaught(activeStarMarker.id)}
                      title={isCaught ? "点击取消已抓标记" : "标记这只星彩已抓"}
                      className="h-8 rounded-lg text-[12px] font-semibold flex items-center justify-center gap-1 cursor-pointer transition-colors"
                      style={
                        isCaught
                          ? {
                              backgroundColor: "rgba(34, 197, 94, 0.22)",
                              border: "1px solid rgba(74, 222, 128, 0.72)",
                              color: "#86EFAC",
                            }
                          : {
                              backgroundColor: "#22C55E",
                              border: "1px solid #4ADE80",
                              color: "#052E16",
                            }
                      }
                    >
                      <Check className="w-3.5 h-3.5" />
                      <span>{isCaught ? "已抓 ✓" : "标记已抓"}</span>
                    </button>
                    <button
                      type="button"
                      disabled={isFpBusy}
                      onClick={() => void handleReportStarFalsePositive(activeStarMarker)}
                      title="上报为误报并加入负样本过滤，同时从地图移除"
                      className="h-8 rounded-lg text-[12px] font-semibold flex items-center justify-center gap-1 cursor-pointer transition-colors hover:bg-rose-500/30 disabled:opacity-50"
                      style={{
                        backgroundColor: "rgba(244, 63, 94, 0.18)",
                        border: "1px solid rgba(251, 113, 133, 0.58)",
                        color: "#FDA4AF",
                      }}
                    >
                      <AlertTriangle className="w-3.5 h-3.5" />
                      <span>{isFpBusy ? "处理中…" : "误报"}</span>
                    </button>
                  </div>
                </div>
              {inlineMsg && (
                <div
                  className={`mt-1.5 rounded-md px-2 py-1 text-[11px] leading-snug ${
                    inlineMsg.kind === "err"
                      ? "bg-rose-500/20 text-rose-200 border border-rose-400/40"
                      : inlineMsg.kind === "ok"
                        ? "bg-emerald-500/20 text-emerald-200 border border-emerald-400/40"
                        : "bg-sky-500/20 text-sky-200 border border-sky-400/40"
                  }`}
                >
                  {inlineMsg.text}
                </div>
              )}
            </div>
          );
        })()}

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
                  const unpicked = eggs.filter((m) => !pickedEggIds.has(m.id));
                  const pickedCount = eggs.length - unpicked.length;
                  const pool = unpicked.length > 0 ? unpicked : eggs;
                  const next = (pool.findIndex((m) => m.id === selectedStarMarkerId) + 1) % pool.length;
                  return (
                    <button key={r} type="button" title="点击定位，优先切换未捡奇波蛋"
                      onClick={() => focusEgg(pool[next])}
                      className="cursor-pointer rounded px-1.5 py-0.5 hover:bg-amber-400/25 tabular">
                      {REGION_LABELS[r]} · {pickedCount > 0 ? `${pickedCount}/${eggs.length} 已捡` : `${eggs.length} 处`}
                    </button>
                  );
                })}
                <button
                  type="button"
                  onClick={toggleEggOptimalRoute}
                  title="用动态规划自动将地图上全部奇波蛋连成最优路线，并同步显示到大底图覆盖"
                  className="ml-1 inline-flex items-center gap-1 rounded-md border px-2 py-0.5 text-[11.5px] font-semibold cursor-pointer transition-colors"
                  style={
                    planEggRoute
                      ? {
                          backgroundColor: "rgba(245, 158, 11, 0.30)",
                          borderColor: "#FBBF24",
                          color: "#FEF3C7",
                        }
                      : {
                          backgroundColor: "rgba(245, 158, 11, 0.14)",
                          borderColor: "rgba(251, 191, 36, 0.55)",
                          color: "#FDE68A",
                        }
                  }
                >
                  <RouteIcon className="w-3.5 h-3.5 shrink-0" />
                  <span>{planEggRoute ? "已连蛋路线" : "规划奇波蛋路线"}</span>
                </button>
              </div>
            </div>
          )}
          {starRegions.length > 0 && (
            <div className="basis-full flex justify-center">
              <div className="flex flex-wrap items-center gap-2 rounded-lg border border-violet-400/60 bg-slate-950/90 px-3 py-1.5 text-[12px] text-violet-100 shadow-md pointer-events-auto">
                <Sparkles className="h-3.5 w-3.5 text-violet-300" aria-hidden="true" />
                <span className="font-semibold">有星彩提示</span>
                {starRegions.map((targetRegion) => {
                  const stars = nonEggStarMarkers.filter((m) => m.region === targetRegion);
                  const uncaught = stars.filter((m) => !caughtStarIds.has(m.id));
                  const caughtCount = stars.length - uncaught.length;
                  const pool = uncaught.length > 0 ? uncaught : stars;
                  const next = (pool.findIndex((m) => m.id === selectedStarMarkerId) + 1) % Math.max(1, pool.length);
                  return (
                    <button
                      key={targetRegion}
                      type="button"
                      title="点击定位，优先切换未抓星彩"
                      onClick={() => {
                        const target = pool[next];
                        if (target) {
                          focusEgg(target);
                        } else {
                          setRegion(targetRegion);
                          setActiveSourceId(`base:${targetRegion}`);
                          setFollowPlayer(false);
                          setShowStarMarkers(true);
                          fitFullMap(targetRegion);
                        }
                      }}
                      className="cursor-pointer rounded px-1.5 py-0.5 hover:bg-violet-400/25 tabular"
                    >
                      {REGION_LABELS[targetRegion]} · {caughtCount > 0 ? `${caughtCount}/${stars.length} 已抓` : `${stars.length} 处`}
                    </button>
                  );
                })}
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

        {/* Highlighted Kibo & Encyclopedia Collectible Banner（可多选，各自带图标与颜色） */}
        {mapHighlightKibos.length > 0 && (() => {
          const hasEncyc = mapHighlightKibos.some((k) => k.kind === "encyclopedia" || k.kiboId.startsWith("encyc:"));
          const hasKibo = mapHighlightKibos.some((k) => k.kind !== "encyclopedia" && !k.kiboId.startsWith("encyc:"));
          const bannerTitle = hasEncyc && hasKibo ? "奇波与采集点" : hasEncyc ? "万物采集点" : "奇波刷新点";
          return (
            <div
              className={`absolute ${starRegions.length > 0 ? "top-24" : "top-14"} left-1/2 -translate-x-1/2 px-3 py-2 rounded-lg border text-[12.5px] flex flex-wrap items-center gap-2 backdrop-blur-md shadow-md max-w-[92%]`}
              style={{
                backgroundColor: "rgba(15, 23, 42, 0.94)",
                borderColor: hasEncyc ? "#34D399" : "#F59E0B",
                color: "#F8FAFC",
              }}
            >
              <span
                className="font-semibold whitespace-nowrap"
                style={{ color: hasEncyc ? "#6EE7B7" : "#FCD34D" }}
              >
                {bannerTitle}
              </span>
              {mapHighlightKibos.map((kibo) => {
                const inRegion = kibo.spawns.filter((sp) => sp.region === region).length;
                const imgSrc = kibo.iconSrc || (kibo.kiboId.startsWith("encyc:") ? "" : `/kibo-assets/icons/${kibo.kiboId}.png`);
                return (
                  <span
                    key={kibo.kiboId}
                    className="inline-flex items-center gap-1.5 pl-1.5 pr-1.5 py-0.5 rounded-md border bg-white/10"
                    style={{ borderColor: kibo.color ? `${kibo.color}80` : "rgba(255,255,255,0.18)" }}
                  >
                    {imgSrc ? (
                      <img
                        src={imgSrc}
                        alt=""
                        className="w-5 h-5 rounded object-contain bg-black/30"
                        onError={(event) => {
                          event.currentTarget.style.display = "none";
                        }}
                      />
                    ) : (
                      <span
                        className="w-3 h-3 rounded-full shrink-0"
                        style={{ backgroundColor: kibo.color || "#F5C451" }}
                      />
                    )}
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
                onClick={toggleOptimalRoute}
                title="自动将当前地图上显示的全部奇波与采集物点位按动态规划连成最短路径（不含蛋和星彩），并同步至游戏内大底图覆盖"
                className="px-2.5 py-0.5 rounded-md border text-[12px] font-semibold inline-flex items-center gap-1 cursor-pointer shrink-0 transition-colors"
                style={
                  planOptimalRoute
                    ? {
                        backgroundColor: "rgba(16, 185, 129, 0.28)",
                        borderColor: "#34D399",
                        color: "#A7F3D0",
                      }
                    : {
                        backgroundColor: "rgba(56, 189, 248, 0.18)",
                        borderColor: "rgba(56, 189, 248, 0.6)",
                        color: "#BAE6FD",
                      }
                }
              >
                <RouteIcon className="w-3.5 h-3.5 shrink-0" />
                <span>
                  {planOptimalRoute
                    ? `已规划最优路线 (${optimalRegionRoutes.length}段)`
                    : "规划最优路线"}
                </span>
              </button>
              {hasEncyc && (
                <button
                  type="button"
                  onClick={() => useAppStore.getState().setActiveModule("encyclopedia")}
                  className="px-2.5 py-0.5 rounded-md border border-emerald-400/50 bg-emerald-500/15 text-[12px] font-medium text-emerald-200 hover:bg-emerald-500/25 cursor-pointer shrink-0"
                >
                  + 继续添加采集物
                </button>
              )}
              <button
                type="button"
                onClick={clearMapHighlightKibo}
                className="px-2.5 py-0.5 rounded-md border border-white/25 bg-white/10 text-[12px] font-medium text-white hover:bg-white/20 cursor-pointer shrink-0"
              >
                全部清除
              </button>
            </div>
          );
        })()}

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
