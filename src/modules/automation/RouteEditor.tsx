import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  BookOpen,
  Download,
  Layers,
  LocateFixed,
  Maximize2,
  MousePointerClick,
  Plus,
  Radio,
  RotateCcw,
  Save,
  Trash2,
  Upload,
  X,
  ZoomIn,
  ZoomOut,
} from "lucide-react";
import { mapBridge } from "@/services/mapBridge";
import { useAppStore } from "@/stores/useAppStore";
import type { AutomationRegion, AutomationRoute, RouteSegment, RouteWaypoint, RoutesFile } from "@/types/automation";
import type { LivePositionSnapshot, MapOverlayPayload, RegionId } from "@/types/map";
import {
  CANVAS_SIZE,
  addWaypoint,
  createRouteId,
  hitTestWaypoint,
  moveWaypoint,
  removeWaypoint,
  routeLength,
  validateRoute,
} from "./routeEditorMath";
import { PURPOSES, type PurposeId, RouteV2Panel, inferPurpose } from "./RouteV2Panel";
import { FLS_BOSS_ORDER, XYSG_BOSS_ORDER } from "@/utils/bossQueue";
import { ROUTE_EGG_POINTS } from "./routeEggPoints";
import { chestPointsByRegion } from "@/data/chestCatalog";
import { buildReferenceGuideLines } from "./referenceGuideLines";
import type { RouteRecorderController } from "./useRouteRecorder";
import {
  DEFAULT_CAMERA,
  type KiboOverlayPoint,
  type MapCamera,
  type ReferenceSpotPoint,
  cameraForPoints,
  drawRoutePreview,
  hitTestBeacon,
  hitTestReferenceSpot,
  screenToMap,
} from "./routeV2Canvas";
import { hitTestSegment, parseRouteImport, toStandardRoute } from "./routeV2Codec";
import { findNearestTeleport, useTeleportCatalog } from "./teleportCatalog";

const REGION_LABELS: Record<AutomationRegion, string> = {
  xysg: "新芽山谷",
  fls: "弗利斯",
  xll: "夏露露村",
};

const VISIBLE_REGIONS: Array<{ id: AutomationRegion; label: string }> = [
  { id: "xysg", label: "新芽山谷" },
  { id: "fls", label: "弗利斯" },
];

const CHEST_INTERACT_RADIUS_M = 2.5;
const REGION_SCALE_PX_PER_M: Record<string, number> = {
  xysg: 8192 / 2100,
  fls: 8192 / 2500,
  xll: 8192 / 2100,
};

let chestChimeCtx: AudioContext | null = null;
function playChestValidChime(): void {
  try {
    const AudioCtx = window.AudioContext || (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
    if (!AudioCtx) return;
    if (!chestChimeCtx) chestChimeCtx = new AudioCtx();
    if (chestChimeCtx.state === "suspended") void chestChimeCtx.resume();
    const now = chestChimeCtx.currentTime;
    for (const [freq, start, dur] of [[1318.5, 0, 0.08], [1760.0, 0.085, 0.14]] as const) {
      const osc = chestChimeCtx.createOscillator();
      const gain = chestChimeCtx.createGain();
      osc.type = "sine";
      osc.frequency.setValueAtTime(freq, now + start);
      gain.gain.setValueAtTime(0.0001, now + start);
      gain.gain.exponentialRampToValueAtTime(0.16, now + start + 0.012);
      gain.gain.exponentialRampToValueAtTime(0.0001, now + start + dur);
      osc.connect(gain);
      gain.connect(chestChimeCtx.destination);
      osc.start(now + start);
      osc.stop(now + start + dur + 0.01);
    }
  } catch {
    // ignore audio errors
  }
}

/** Built-in routes stay managed by the task modules and are hidden from custom route editing. */
export function isBuiltinRouteId(id: string): boolean {
  return (
    id.startsWith("hzr_") ||
    id.startsWith("chest_") ||
    /^(xysg|fls|xll)_(scan_\d+|opt_full)$/.test(id)
  );
}

interface RouteEditorProps {
  routesFile: RoutesFile | null;
  dirty?: boolean;
  onChange: (next: RoutesFile) => void;
  onSave: () => void;
  onSaveImmediate?: (next: RoutesFile, toast?: string) => void | Promise<void>;
  saving: boolean;
  recorder: RouteRecorderController;
}

export function RouteEditor({
  routesFile,
  dirty = false,
  onChange,
  onSave,
  onSaveImmediate,
  saving,
  recorder,
}: RouteEditorProps) {
  const [activePurpose, setActivePurpose] = useState<PurposeId>("shiny_clear");
  const [region, setRegion] = useState<AutomationRegion>("xysg");
  const [selectedByPurpose, setSelectedByPurpose] = useState<Record<PurposeId, string>>({
    shiny_clear: "",
    map_boss: "",
    kibo_egg: "",
    random_chest: "",
    plain_move: "",
  });
  const selectedRouteId = selectedByPurpose[activePurpose] ?? "";
  const setSelectedRouteId = useCallback(
    (nextId: string) => {
      setSelectedByPurpose((prev) => (prev[activePurpose] === nextId ? prev : { ...prev, [activePurpose]: nextId }));
    },
    [activePurpose],
  );
  const currentPurposeSpec = PURPOSES.find((p) => p.id === activePurpose) ?? PURPOSES[0];
  const [selectedPoint, setSelectedPoint] = useState<number>(-1);
  const [selectedSegment, setSelectedSegment] = useState<number>(-1);
  const [dragIndex, setDragIndex] = useState<number>(-1);
  const [manualDrawMode, setManualDrawMode] = useState(false);
  const [image, setImage] = useState<HTMLImageElement | null>(null);
  const [viewport, setViewport] = useState<{ w: number; h: number }>({ w: 600, h: 520 });
  const [camera, setCamera] = useState<MapCamera>(DEFAULT_CAMERA);
  const mapHighlightKibos = useAppStore((s) => s.mapHighlightKibos);
  const removeMapHighlightKibo = useAppStore((s) => s.removeMapHighlightKibo);
  const clearMapHighlightKibo = useAppStore((s) => s.clearMapHighlightKibo);
  const setActiveModule = useAppStore((s) => s.setActiveModule);

  const [hoveredBeaconId, setHoveredBeaconId] = useState<string | null>(null);
  const [showRefSpots, setShowRefSpots] = useState(true);
  const [selectedRefSpotId, setSelectedRefSpotId] = useState<string | null>(null);
  const [hoveredRefSpotId, setHoveredRefSpotId] = useState<string | null>(null);
  const [cursorMap, setCursorMap] = useState<RouteWaypoint | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [kiboIcons, setKiboIcons] = useState<Record<string, HTMLImageElement>>({});
  const [liveSnap, setLiveSnap] = useState<LivePositionSnapshot | null>(null);
  const [followPlayer, setFollowPlayer] = useState(false);
  const [guideOverlayEnabled, setGuideOverlayEnabled] = useState(false);
  const [togglingOverlay, setTogglingOverlay] = useState(false);
  const manualLiveSyncStoppedRef = useRef(false);

  const isGuidePage = activePurpose === "kibo_egg" || activePurpose === "random_chest";
  const livePlayer = useMemo<{ x: number; y: number; heading: number | null } | null>(() => {
    if (!liveSnap || liveSnap.region !== region || liveSnap.x === null || liveSnap.y === null) {
      return null;
    }
    return { x: liveSnap.x, y: liveSnap.y, heading: liveSnap.heading ?? null };
  }, [liveSnap, region]);

  const kiboSpawnsInRegion = useMemo<KiboOverlayPoint[]>(() => {
    const list: KiboOverlayPoint[] = [];
    for (const kibo of mapHighlightKibos) {
      for (const sp of kibo.spawns) {
        if (sp.region === region) {
          list.push({ kiboId: kibo.kiboId, name: kibo.name, x: sp.x, y: sp.y });
        }
      }
    }
    return list;
  }, [mapHighlightKibos, region]);

  // Preload avatar images for highlighted Kibos so they render crisply on canvas
  useEffect(() => {
    let alive = true;
    for (const kibo of mapHighlightKibos) {
      if (kiboIcons[kibo.kiboId]) continue;
      const img = new Image();
      img.onload = () => {
        if (!alive) return;
        setKiboIcons((prev) => (prev[kibo.kiboId] ? prev : { ...prev, [kibo.kiboId]: img }));
      };
      img.src = `/kibo-assets/icons/${kibo.kiboId}.png`;
    }
    return () => { alive = false; };
  }, [kiboIcons, mapHighlightKibos]);

  // Real-time live position subscription + auto-start coordinate sync in Route Editor
  useEffect(() => {
    let alive = true;
    let unlisten: (() => void) | null = null;
    void mapBridge.getLivePosition().then((pos) => {
      if (!alive) return;
      setLiveSnap(pos);
      if (!pos.running && !manualLiveSyncStoppedRef.current) {
        void mapBridge
          .startLiveTracker()
          .then((started) => {
            if (alive) setLiveSnap(started);
          })
          .catch(() => {
            // Game window may not be open yet; keep idle state silently.
          });
      }
    }).catch(() => {});

    void mapBridge.subscribeLivePosition((snap) => {
      if (alive) setLiveSnap(snap);
    }).then((fn) => {
      if (!alive) fn();
      else unlisten = fn;
    }).catch(() => {});

    return () => {
      alive = false;
      unlisten?.();
    };
  }, []);

  // Follow live player pointer smoothly when Follow mode is active
  useEffect(() => {
    if (!followPlayer || !livePlayer) return;
    setCamera((prev) => ({
      zoom: Math.max(prev.zoom, 2.6),
      centerX: livePlayer.x,
      centerY: livePlayer.y,
    }));
  }, [followPlayer, livePlayer?.x, livePlayer?.y]);

  // Hydrate initial overlay state so button reflects whether our guide overlay is active
  useEffect(() => {
    let alive = true;
    void mapBridge.getMapOverlayState().then((st) => {
      if (!alive) return;
      const data = st.data as Partial<MapOverlayPayload>;
      const isRefGuide = Boolean(st.enabled && data?.sourceLabel?.startsWith("route_editor_"));
      setGuideOverlayEnabled(isRefGuide);
    }).catch(() => {});
    return () => { alive = false; };
  }, []);

  const teleportCatalog = useTeleportCatalog();
  const regionBeacons = teleportCatalog[region] ?? [];
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const wrapperRef = useRef<HTMLDivElement | null>(null);
  const fileRef = useRef<HTMLInputElement | null>(null);
  const panRef = useRef<{ active: boolean; startX: number; startY: number; startCam: MapCamera; moved: boolean }>({
    active: false, startX: 0, startY: 0, startCam: DEFAULT_CAMERA, moved: false,
  });

  const sessionLocked = Boolean(recorder.state.sessionId);

  const allEditableRoutes = useMemo(
    () => (routesFile?.routes ?? []).filter((item) => !isBuiltinRouteId(item.id)),
    [routesFile],
  );
  const regionRoutes = useMemo(
    () => allEditableRoutes.filter((item) => item.region === region),
    [allEditableRoutes, region],
  );
  const countsByPurpose = useMemo(() => {
    const counts: Record<PurposeId, number> = {
      shiny_clear: 0,
      map_boss: 0,
      kibo_egg: 0,
      random_chest: 0,
      plain_move: 0,
    };
    for (const item of allEditableRoutes) {
      counts[inferPurpose(item)] += 1;
    }
    return counts;
  }, [allEditableRoutes]);
  const countsByRegionForPurpose = useMemo(() => {
    const counts: Record<string, number> = { xysg: 0, fls: 0, xll: 0 };
    for (const item of allEditableRoutes) {
      if (inferPurpose(item) === activePurpose) {
        counts[item.region] = (counts[item.region] ?? 0) + 1;
      }
    }
    return counts;
  }, [allEditableRoutes, activePurpose]);
  const purposeRoutes = useMemo(
    () => regionRoutes.filter((item) => inferPurpose(item) === activePurpose),
    [regionRoutes, activePurpose],
  );
  const route = useMemo(
    () => purposeRoutes.find((item) => item.id === selectedRouteId) ?? null,
    [purposeRoutes, selectedRouteId],
  );

  // Static reference coordinates for Kibo Egg & Random Chest pages (no third-party routes)
  const baseReferenceSpots = useMemo<Array<Omit<ReferenceSpotPoint, "covered"> & { coverRadius: number }>>(() => {
    if (activePurpose !== "kibo_egg" && activePurpose !== "random_chest") return [];
    if (activePurpose === "kibo_egg") {
      return ROUTE_EGG_POINTS.filter((n) => n.region === region).map((n) => {
        const beacon = findNearestTeleport(teleportCatalog, region, n.x, n.y)?.beacon;
        return {
          id: `egg_${n.id}`,
          index: n.index,
          kind: "egg" as const,
          x: n.x,
          y: n.y,
          label: n.label,
          beaconId: beacon?.id ?? "",
          beaconName: beacon?.name ?? "",
          coverRadius: n.coverRadius,
        };
      });
    }
    // Random chests require strict [F] interact range (~2.5m) so empty spots are recorded accurately.
    const chestRadiusPx = (REGION_SCALE_PX_PER_M[region] ?? (8192 / 2100)) * CHEST_INTERACT_RADIUS_M;
    return chestPointsByRegion(region).map((p) => ({
      id: p.id,
      index: p.index,
      kind: "chest" as const,
      x: p.cx,
      y: p.cy,
      label: p.beaconName ? `${p.beaconName.replace(/·(星脉节点|简易节点)$/, "")} 宝箱` : "随机宝箱点位",
      beaconId: p.beacon,
      beaconName: p.beaconName,
      coverRadius: chestRadiusPx,
    }));
  }, [activePurpose, region, teleportCatalog]);

  // Primitive signature of covered reference spots: stays identical across frames while walking
  // between spots so downstream guide lines and in-game overlay IPC do NOT spam at 30 FPS.
  const coveredRefKey = useMemo(() => {
    if (baseReferenceSpots.length === 0) return "";
    const recordedPts: RouteWaypoint[] = [];
    for (const r of purposeRoutes) {
      if (r.segments && r.segments.length > 0) {
        for (const s of r.segments) {
          for (const wp of s.waypoints) recordedPts.push(wp);
        }
      } else {
        for (const wp of r.waypoints) recordedPts.push(wp);
      }
    }
    for (const wp of recorder.state.liveTrail) recordedPts.push(wp);
    if (livePlayer) recordedPts.push({ x: livePlayer.x, y: livePlayer.y });
    if (recordedPts.length === 0) return "";
    const coveredIds: string[] = [];
    for (let sIdx = 0; sIdx < baseReferenceSpots.length; sIdx += 1) {
      const sp = baseReferenceSpots[sIdx];
      const r2 = sp.coverRadius * sp.coverRadius;
      for (let i = 0; i < recordedPts.length; i += 1) {
        const dx = recordedPts[i].x - sp.x;
        const dy = recordedPts[i].y - sp.y;
        if (dx * dx + dy * dy <= r2) {
          coveredIds.push(sp.id);
          break;
        }
      }
    }
    return coveredIds.join(",");
  }, [baseReferenceSpots, livePlayer, purposeRoutes, recorder.state.liveTrail]);

  const referenceSpots = useMemo<ReferenceSpotPoint[]>(() => {
    if (baseReferenceSpots.length === 0) return [];
    const coveredSet = coveredRefKey ? new Set(coveredRefKey.split(",")) : null;
    return baseReferenceSpots.map(({ coverRadius: _r, ...sp }) => ({
      ...sp,
      covered: coveredSet ? coveredSet.has(sp.id) : false,
    }));
  }, [baseReferenceSpots, coveredRefKey]);

  // Real-time [F]-range arrival chime & visual notice for Random Chest recording/guidance
  const chimedChestIdsRef = useRef<Set<string>>(new Set());
  useEffect(() => {
    if (activePurpose !== "random_chest" || !livePlayer) return;
    const scale = REGION_SCALE_PX_PER_M[region] ?? (8192 / 2100);
    for (const sp of baseReferenceSpots) {
      if (sp.kind !== "chest") continue;
      const distM = Math.hypot(livePlayer.x - sp.x, livePlayer.y - sp.y) / scale;
      if (distM <= CHEST_INTERACT_RADIUS_M) {
        if (!chimedChestIdsRef.current.has(sp.id)) {
          chimedChestIdsRef.current.add(sp.id);
          if (!recorder.state.activeSegment) {
            // When recording is active, Python runner_record.py plays the native system chime;
            // when browsing/following in overlay mode without recording, play Web Audio chime here.
            playChestValidChime();
          }
          setNotice(`✅ 宝箱 #${sp.index} 已进入 [F] 交互范围（误差 ${distM.toFixed(1)}m），有效！按 F8 可去下个点`);
        }
      } else if (distM > 6.0 && chimedChestIdsRef.current.has(sp.id)) {
        chimedChestIdsRef.current.delete(sp.id);
      }
    }
  }, [activePurpose, baseReferenceSpots, livePlayer, recorder.state.activeSegment, region]);

  const visibleReferenceSpots = showRefSpots ? referenceSpots : [];
  const referenceGuideLines = useMemo(() => {
    if (!isGuidePage || baseReferenceSpots.length === 0 || (region !== "xysg" && region !== "fls")) {
      return [];
    }
    const kind = activePurpose === "kibo_egg" ? "egg" : "chest";
    const staticSpots: ReferenceSpotPoint[] = baseReferenceSpots.map(({ coverRadius: _r, ...sp }) => ({
      ...sp,
      covered: false,
    }));
    return buildReferenceGuideLines(staticSpots, regionBeacons, region, kind);
  }, [activePurpose, baseReferenceSpots, isGuidePage, region, regionBeacons]);

  const buildGuideOverlayPayload = useCallback((): MapOverlayPayload => {
    const kind = activePurpose === "kibo_egg" ? "egg" : "chest";
    const overlayRegion: RegionId = region === "fls" ? "fls" : "xysg";
    return {
      region: overlayRegion,
      sourceLabel: `route_editor_${kind}_guide`,
      radarEnabled: true,
      routes: referenceGuideLines,
      showWaypointNumbers: true,
      showCoverage: false,
      coverageStrokes: [],
      kiboSpawnsByRegion: {},
      discoveries: referenceSpots.map((sp) => ({
        id: sp.index,
        region: overlayRegion,
        x: sp.x,
        y: sp.y,
        egg: kind === "egg",
        slot: 1,
        done: sp.covered,
      })),
    };
  }, [activePurpose, referenceGuideLines, referenceSpots, region]);

  // Keep in-game overlay synced ONLY when region, page, or covered set actually changes (never 30 FPS)
  const lastOverlaySyncSigRef = useRef<string>("");
  useEffect(() => {
    if (!guideOverlayEnabled || !isGuidePage) {
      lastOverlaySyncSigRef.current = "";
      return;
    }
    const sig = `${activePurpose}|${region}|${referenceGuideLines.length}|${coveredRefKey}`;
    if (lastOverlaySyncSigRef.current === sig) return;
    lastOverlaySyncSigRef.current = sig;
    void mapBridge.updateMapOverlayData(buildGuideOverlayPayload()).catch(() => {});
  }, [activePurpose, buildGuideOverlayPayload, coveredRefKey, guideOverlayEnabled, isGuidePage, referenceGuideLines.length, region]);

  const toggleGuideLiveSync = async () => {
    if (liveSnap?.running) {
      manualLiveSyncStoppedRef.current = true;
      if (guideOverlayEnabled) {
        await mapBridge.setMapOverlayEnabled(false).catch(() => {});
        setGuideOverlayEnabled(false);
      }
      const stopped = await mapBridge.stopLiveTracker().catch(() => null);
      if (stopped) setLiveSnap(stopped);
      setNotice("已停止实时坐标同步");
      return;
    }
    manualLiveSyncStoppedRef.current = false;
    try {
      const started = await mapBridge.startLiveTracker();
      setLiveSnap(started);
      setNotice("已开启实时坐标同步");
    } catch (err) {
      setNotice(`开启坐标同步失败：${String(err)}`);
    }
  };

  const toggleGuideOverlay = async () => {
    if (togglingOverlay || !isGuidePage) return;
    const next = !guideOverlayEnabled;
    setTogglingOverlay(true);
    try {
      if (next) {
        manualLiveSyncStoppedRef.current = false;
        if (!liveSnap?.running) {
          const started = await mapBridge.startLiveTracker();
          setLiveSnap(started);
        }
        setShowRefSpots(true);
        await mapBridge.updateMapOverlayData(buildGuideOverlayPayload());
      }
      const st = await mapBridge.setMapOverlayEnabled(next);
      if (st.enabled !== next) throw new Error("覆盖窗口未能切换");
      setGuideOverlayEnabled(next);
      const kindText = activePurpose === "kibo_egg" ? "奇波蛋" : "随机宝箱";
      setNotice(
        next
          ? `已开启${kindText}大底图覆盖：已将全部 ${referenceSpots.length} 个点按最近传送点连成 ${referenceGuideLines.length} 段指引线（游戏小地图和 M 大地图均可直接跟着跑）`
          : `已关闭${kindText}大底图覆盖`,
      );
    } catch (err) {
      setNotice(`切换大底图覆盖失败：${String(err)}`);
    } finally {
      setTogglingOverlay(false);
    }
  };

  const coveredRefSpotCount = useMemo(
    () => referenceSpots.filter((s) => s.covered).length,
    [referenceSpots],
  );
  const selectedRefSpot = useMemo(
    () => referenceSpots.find((s) => s.id === selectedRefSpotId) ?? null,
    [referenceSpots, selectedRefSpotId],
  );

  const segmented = Boolean(route?.segments && route.segments.length > 0);
  const routeValidation = useMemo(() => {
    if (!route) return null;
    if (segmented) return null;
    if (route.waypoints.length === 0) return null; // Fresh empty draft is allowed before recording
    return validateRoute(route);
  }, [route, segmented]);

  useEffect(() => {
    if (route && route.region !== region) setRegion(route.region);
  }, [route, region]);

  useEffect(() => {
    if (route) return;
    const first = purposeRoutes[0];
    setSelectedRouteId(first?.id ?? "");
    setSelectedPoint(-1);
  }, [purposeRoutes, route, setSelectedRouteId]);

  useEffect(() => {
    if (!route) {
      setSelectedSegment(-1);
      setCamera(DEFAULT_CAMERA);
      return;
    }
    setSelectedSegment(route.segments && route.segments.length > 0 ? route.segments[0].index : -1);
    if (route.segments && route.segments.length > 0) {
      setManualDrawMode(false);
    }
    const pts = route.segments && route.segments.length > 0
      ? route.segments.flatMap((s) => s.waypoints)
      : route.waypoints;
    if (pts.length > 0) {
      setCamera(cameraForPoints(pts, 1.4, 5.5));
    } else if (route.startTeleportId) {
      const b = regionBeacons.find((item) => item.id === route.startTeleportId);
      setCamera(b ? { zoom: 2.6, centerX: b.x, centerY: b.y } : DEFAULT_CAMERA);
    } else {
      setCamera(DEFAULT_CAMERA);
    }
  }, [route?.id]);

  // Smoothly follow live recording dot if it moves near viewport edge
  useEffect(() => {
    const trail = recorder.state.liveTrail;
    if (trail.length === 0) return;
    const head = trail[trail.length - 1];
    setCamera((prev) => ({
      zoom: Math.max(prev.zoom, 2.8),
      centerX: head.x,
      centerY: head.y,
    }));
  }, [recorder.state.liveTrail.length]);

  useEffect(() => {
    let cancelled = false;
    const next = new Image();
    next.onload = () => { if (!cancelled) setImage(next); };
    next.onerror = () => { if (!cancelled) setImage(null); };
    next.src = `/map-assets/overview/${region}.webp`;
    return () => { cancelled = true; };
  }, [region]);

  useEffect(() => {
    const el = wrapperRef.current;
    if (!el) return;
    const measure = () => {
      const rect = el.getBoundingClientRect();
      setViewport({ w: Math.max(280, Math.floor(rect.width)), h: Math.max(260, Math.floor(rect.height)) });
    };
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(el);
    return () => observer.disconnect();
  }, []);

  const updateRoute = useCallback(
    (mutate: (current: AutomationRoute) => AutomationRoute, options?: { persist?: boolean; toast?: string }) => {
      if (!routesFile || !route) return;
      const nextRoute = mutate(route);
      const nextFile: RoutesFile = {
        ...routesFile,
        routes: routesFile.routes.map((item) => (item.id === route.id ? nextRoute : item)),
      };
      onChange(nextFile);
      if (options?.persist && onSaveImmediate) {
        void onSaveImmediate(nextFile, options.toast);
      }
    },
    [onChange, onSaveImmediate, route, routesFile],
  );

  const flushBeforeRecord = useCallback(async () => {
    if (!routesFile || !onSaveImmediate) return;
    await onSaveImmediate(routesFile);
  }, [onSaveImmediate, routesFile]);

  // Render interactive map canvas
  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const context = canvas.getContext("2d");
    if (!context) return;
    const ratio = window.devicePixelRatio || 1;
    canvas.width = Math.round(viewport.w * ratio);
    canvas.height = Math.round(viewport.h * ratio);
    context.setTransform(ratio, 0, 0, ratio, 0, 0);
    drawRoutePreview(
      context,
      viewport.w,
      image,
      route,
      {
        selectedPoint,
        dragIndex,
        selectedSegment,
        liveTrail: recorder.state.liveTrail,
        livePlayer,
        beacons: regionBeacons,
        kiboSpawns: kiboSpawnsInRegion,
        kiboIcons,
        referenceSpots: visibleReferenceSpots,
        referenceGuideLines: guideOverlayEnabled && showRefSpots ? referenceGuideLines : [],
        selectedRefSpotId,
        hoveredRefSpotId,
        hoveredBeaconId,
        camera,
      },
      viewport.h,
    );
  }, [camera, dragIndex, guideOverlayEnabled, hoveredBeaconId, hoveredRefSpotId, image, kiboIcons, kiboSpawnsInRegion, livePlayer, recorder.state.liveTrail, referenceGuideLines, regionBeacons, route, selectedPoint, selectedRefSpotId, selectedSegment, showRefSpots, viewport, visibleReferenceSpots]);

  const handleWheel = (event: React.WheelEvent<HTMLCanvasElement>) => {
    event.preventDefault();
    const rect = event.currentTarget.getBoundingClientRect();
    const sx = event.clientX - rect.left;
    const sy = event.clientY - rect.top;
    const factor = event.deltaY < 0 ? 1.2 : 1 / 1.2;
    setCamera((prev) => {
      const nextZoom = Math.min(8, Math.max(1, prev.zoom * factor));
      if (Math.abs(nextZoom - prev.zoom) < 1e-4) return prev;
      const before = screenToMap(sx, sy, viewport.w, viewport.h, prev);
      const baseScale = Math.min(viewport.w, viewport.h) / CANVAS_SIZE;
      const nextScale = baseScale * nextZoom;
      const nextCenterX = before.x - (sx - viewport.w / 2) / nextScale;
      const nextCenterY = before.y - (sy - viewport.h / 2) / nextScale;
      return {
        zoom: nextZoom,
        centerX: Math.min(CANVAS_SIZE, Math.max(0, nextCenterX)),
        centerY: Math.min(CANVAS_SIZE, Math.max(0, nextCenterY)),
      };
    });
  };

  const handlePointerDown = (event: React.PointerEvent<HTMLCanvasElement>) => {
    const rect = event.currentTarget.getBoundingClientRect();
    const sx = event.clientX - rect.left;
    const sy = event.clientY - rect.top;

    // Right or middle button always pans
    if (event.button === 1 || event.button === 2) {
      event.preventDefault();
      event.currentTarget.setPointerCapture(event.pointerId);
      panRef.current = { active: true, startX: event.clientX, startY: event.clientY, startCam: camera, moved: false };
      return;
    }

    // Clicking a reference egg/chest coordinate spot selects & inspects it
    if (visibleReferenceSpots.length > 0 && !manualDrawMode) {
      const hitRef = hitTestReferenceSpot(visibleReferenceSpots, sx, sy, viewport.w, viewport.h, camera, 14);
      if (hitRef) {
        setSelectedRefSpotId(hitRef.id);
        setNotice(
          `${hitRef.kind === "egg" ? hitRef.label : "随机宝箱"} #${hitRef.index}（${Math.round(hitRef.x)}, ${Math.round(hitRef.y)}）· 最近传送：${hitRef.beaconName || "无"} · ${hitRef.covered ? "已覆盖" : "待录制"}`,
        );
        return;
      }
    }

    // Clicking a teleport beacon sets it as the route's starting teleport directly!
    const hitBeacon = hitTestBeacon(regionBeacons, sx, sy, viewport.w, viewport.h, camera, 15);
    if (hitBeacon && route && !recorder.state.activeSegment) {
      updateRoute((current) => ({ ...current, startTeleportId: hitBeacon.id }));
      setNotice(`已将「${hitBeacon.name}」设为起始传送点`);
      return;
    }

    const mapPt = screenToMap(sx, sy, viewport.w, viewport.h, camera);
    const scale = (Math.min(viewport.w, viewport.h) / CANVAS_SIZE) * camera.zoom;

    // Manual waypoint draw/drag mode (only when explicitly enabled on non-segmented routes)
    if (route && !segmented && manualDrawMode) {
      const hit = hitTestWaypoint(route.waypoints, mapPt.x, mapPt.y, 14 / Math.max(1e-4, scale));
      event.currentTarget.setPointerCapture(event.pointerId);
      if (hit >= 0) {
        setSelectedPoint(hit);
        setDragIndex(hit);
      } else {
        const added = addWaypoint(route.waypoints, mapPt);
        updateRoute((current) => ({ ...current, waypoints: added }));
        setSelectedPoint(added.length - 1);
      }
      return;
    }

    // Otherwise left-drag pans the map; a clean click selects a segment on segmented routes
    event.currentTarget.setPointerCapture(event.pointerId);
    panRef.current = { active: true, startX: event.clientX, startY: event.clientY, startCam: camera, moved: false };
  };

  const handlePointerMove = (event: React.PointerEvent<HTMLCanvasElement>) => {
    const rect = event.currentTarget.getBoundingClientRect();
    const sx = event.clientX - rect.left;
    const sy = event.clientY - rect.top;
    setCursorMap(screenToMap(sx, sy, viewport.w, viewport.h, camera));

    if (dragIndex >= 0 && route && !segmented) {
      const pt = screenToMap(sx, sy, viewport.w, viewport.h, camera);
      updateRoute((current) => ({ ...current, waypoints: moveWaypoint(current.waypoints, dragIndex, pt) }));
      return;
    }

    if (panRef.current.active) {
      const dx = event.clientX - panRef.current.startX;
      const dy = event.clientY - panRef.current.startY;
      if (Math.hypot(dx, dy) > 4) {
        panRef.current.moved = true;
        if (followPlayer) setFollowPlayer(false);
      }
      const baseScale = Math.min(viewport.w, viewport.h) / CANVAS_SIZE;
      const scale = baseScale * panRef.current.startCam.zoom;
      setCamera({
        zoom: panRef.current.startCam.zoom,
        centerX: Math.min(CANVAS_SIZE, Math.max(0, panRef.current.startCam.centerX - dx / scale)),
        centerY: Math.min(CANVAS_SIZE, Math.max(0, panRef.current.startCam.centerY - dy / scale)),
      });
      return;
    }

    const hitBeacon = hitTestBeacon(regionBeacons, sx, sy, viewport.w, viewport.h, camera, 15);
    setHoveredBeaconId(hitBeacon?.id ?? null);
    if (visibleReferenceSpots.length > 0) {
      const hitRef = hitTestReferenceSpot(visibleReferenceSpots, sx, sy, viewport.w, viewport.h, camera, 14);
      setHoveredRefSpotId(hitRef?.id ?? null);
    } else if (hoveredRefSpotId !== null) {
      setHoveredRefSpotId(null);
    }
  };

  const handlePointerUp = (event: React.PointerEvent<HTMLCanvasElement>) => {
    if (dragIndex >= 0) {
      event.currentTarget.releasePointerCapture(event.pointerId);
      setDragIndex(-1);
      return;
    }
    if (panRef.current.active) {
      const wasClick = !panRef.current.moved;
      panRef.current.active = false;
      try { event.currentTarget.releasePointerCapture(event.pointerId); } catch { /* ignore */ }
      if (wasClick && route && segmented) {
        const rect = event.currentTarget.getBoundingClientRect();
        const pt = screenToMap(event.clientX - rect.left, event.clientY - rect.top, viewport.w, viewport.h, camera);
        const scale = (Math.min(viewport.w, viewport.h) / CANVAS_SIZE) * camera.zoom;
        const hitSeg = hitTestSegment(route, pt.x, pt.y, 18 / Math.max(1e-4, scale));
        if (hitSeg >= 0) setSelectedSegment(hitSeg);
      }
    }
  };

  const handleFitRoute = () => {
    if (!route) { setCamera(DEFAULT_CAMERA); return; }
    const pts = segmented ? (route.segments ?? []).flatMap((s) => s.waypoints) : route.waypoints;
    setCamera(pts.length > 0 ? cameraForPoints(pts, 1.4, 6.0) : DEFAULT_CAMERA);
  };

  const handleFocusSegment = (seg: RouteSegment) => {
    if (seg.waypoints.length > 0) {
      setCamera(cameraForPoints(seg.waypoints, 2.4, 6.5));
    }
  };

  const handleCreate = () => {
    if (!routesFile || sessionLocked) return;
    const spec = currentPurposeSpec;
    const rawId = createRouteId(region, routesFile.routes);
    const nextId =
      activePurpose === "kibo_egg"
        ? rawId.replace(`${region}_`, `${region}_egg_`)
        : activePurpose === "random_chest"
          ? rawId.replace(`${region}_`, `${region}_chest_`)
          : activePurpose === "map_boss"
            ? rawId.replace(`${region}_`, `${region}_boss_`)
            : rawId;
    let nextName = `${REGION_LABELS[region]}·${spec.defaultPrefix} ${purposeRoutes.length + 1}`;
    let startTeleportId: string | null | undefined = undefined;
    if (activePurpose === "map_boss") {
      const bosses = region === "fls" ? FLS_BOSS_ORDER : region === "xysg" ? XYSG_BOSS_ORDER : [];
      const existingNames = new Set(purposeRoutes.map((r) => r.name));
      const picked = bosses.find((b) => !existingNames.has(b)) ?? bosses[0];
      if (picked) {
        nextName = picked;
        const bossBeacon = regionBeacons.find(
          (b) => b.category === "boss" && (b.name === picked || b.name.endsWith(`·${picked}`)),
        );
        if (bossBeacon) startTeleportId = bossBeacon.id;
      }
    }
    const nextRoute: AutomationRoute = {
      id: nextId,
      name: nextName,
      region,
      type: spec.routeType,
      loop: spec.loop,
      ...(startTeleportId ? { startTeleportId } : {}),
      waypoints: [],
    };
    onChange({ ...routesFile, routes: [...routesFile.routes, nextRoute] });
    setSelectedRouteId(nextRoute.id);
    setSelectedPoint(-1);
    setManualDrawMode(false);
    setNotice(`已在「${spec.label}」页面新建路线「${nextName}」，直接点右侧「开始录制」即可。`);
  };

  const handleDeleteRoute = (targetId: string) => {
    if (!routesFile || sessionLocked) return;
    const target = routesFile.routes.find((item) => item.id === targetId);
    if (!target) return;
    const remaining = routesFile.routes.filter((item) => item.id !== targetId);
    const nextFile: RoutesFile = { ...routesFile, routes: remaining };
    onChange(nextFile);
    if (selectedRouteId === targetId) {
      const fallback = remaining.find(
        (item) => item.region === region && !isBuiltinRouteId(item.id) && inferPurpose(item) === activePurpose,
      );
      setSelectedRouteId(fallback?.id ?? "");
      setSelectedPoint(-1);
      setSelectedSegment(-1);
    }
    setNotice(`已删除路线「${target.name}」`);
    onSaveImmediate?.(nextFile, `已删除路线「${target.name}」`);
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
    setNotice(`已导出「${route.name}」JSON 文件。`);
  };

  const handleImportFile = async (file: File | undefined) => {
    if (!file || !routesFile) return;
    try {
      const result = parseRouteImport(await file.text());
      if (result.error || !result.routes) {
        setNotice(`导入失败：${result.error ?? "文件格式无效"}`);
        return;
      }
      const incomingIds = new Set(result.routes.map((item) => item.id));
      const merged = [...routesFile.routes.filter((item) => !incomingIds.has(item.id)), ...result.routes];
      const nextFile: RoutesFile = { ...routesFile, routes: merged };
      onChange(nextFile);
      const firstImported = result.routes[0];
      const importedPurpose = inferPurpose(firstImported);
      setRegion(firstImported.region);
      setActivePurpose(importedPurpose);
      setSelectedByPurpose((prev) => ({ ...prev, [importedPurpose]: firstImported.id }));
      onSaveImmediate?.(nextFile, `已导入并保存 ${result.routes.length} 条路线`);
    } catch {
      setNotice("导入失败：无法读取文件内容");
    }
  };

  const totalPoints = route
    ? (segmented ? (route.segments ?? []).reduce((sum, s) => sum + s.waypoints.length, 0) : route.waypoints.length)
    : 0;

  return (
    <div className="h-full w-full flex flex-col gap-2.5 min-h-0 overflow-hidden">
      {/* Dedicated Top-Level Page Switcher per Route Type */}
      <div className="shrink-0 flex flex-wrap items-center justify-between gap-2 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] px-2.5 py-2">
        <div className="flex flex-wrap items-center gap-1.5">
          {PURPOSES.map((item) => {
            const active = activePurpose === item.id;
            const count = countsByPurpose[item.id];
            return (
              <button
                key={item.id}
                type="button"
                disabled={sessionLocked && !active}
                title={item.desc}
                onClick={() => {
                  setActivePurpose(item.id);
                  setSelectedPoint(-1);
                  setSelectedRefSpotId(null);
                  if (!sessionLocked) {
                    const hasInCurrent = allEditableRoutes.some(
                      (r) => r.region === region && inferPurpose(r) === item.id,
                    );
                    if (!hasInCurrent) {
                      const fallbackRegion = VISIBLE_REGIONS.find(({ id: rk }) =>
                        allEditableRoutes.some((r) => r.region === rk && inferPurpose(r) === item.id),
                      );
                      if (fallbackRegion) setRegion(fallbackRegion.id);
                    }
                  }
                }}
                className={`h-8 px-3 rounded-lg border text-[12.5px] font-medium flex items-center gap-1.5 cursor-pointer disabled:opacity-40 transition-colors ${
                  active
                    ? "border-[var(--accent)] bg-[var(--accent)] text-white shadow-sm"
                    : "border-[var(--border-subtle)] bg-[var(--bg-canvas)] text-[var(--text-primary)] hover:border-[var(--accent)]"
                }`}
              >
                <span>{item.label}</span>
                <span
                  className={`px-1.5 py-0.2 rounded-full text-[10.5px] tabular-nums ${
                    active ? "bg-white/20 text-white" : "bg-[var(--bg-elevated)] text-[var(--text-muted)]"
                  }`}
                >
                  {count}
                </span>
              </button>
            );
          })}
        </div>
        <div className="text-[11.5px] text-[var(--text-muted)] truncate">
          {currentPurposeSpec.desc}
        </div>
      </div>

      <div className="flex-1 w-full flex gap-3 min-h-0 overflow-hidden">
      {/* Column 1: Dedicated Route Library for Active Page (216px) */}
      <aside className="w-[216px] shrink-0 flex flex-col gap-2.5 min-h-0 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] p-2.5">
        <div className="shrink-0 space-y-2">
          <div className="grid grid-cols-2 gap-1">
            {VISIBLE_REGIONS.map(({ id: key, label }) => {
              const rCount = countsByRegionForPurpose[key] ?? 0;
              return (
                <button
                  key={key}
                  type="button"
                  disabled={sessionLocked}
                  onClick={() => { setRegion(key); setSelectedRouteId(""); }}
                  className={`h-7 rounded-lg border text-[12px] cursor-pointer disabled:opacity-40 flex items-center justify-center gap-1 ${
                    region === key
                      ? "border-[var(--accent)] bg-[var(--bg-active)] text-[var(--accent)] font-semibold"
                      : "border-[var(--border-subtle)] bg-[var(--bg-canvas)] text-[var(--text-secondary)]"
                  }`}
                >
                  <span>{label}</span>
                  {rCount > 0 ? (
                    <span className="text-[10px] opacity-80 tabular-nums">({rCount})</span>
                  ) : null}
                </button>
              );
            })}
          </div>
          <div className="flex gap-1.5">
            <button
              type="button"
              disabled={sessionLocked}
              onClick={handleCreate}
              className="flex-1 h-8 rounded-lg text-[12px] font-semibold flex items-center justify-center gap-1 cursor-pointer disabled:opacity-40"
              style={{ backgroundColor: "var(--accent)", color: "#fff" }}
            >
              <Plus className="w-3.5 h-3.5" /> 新建{currentPurposeSpec.shortLabel}路线
            </button>
            <button
              type="button"
              disabled={sessionLocked}
              title="导入 JSON 路线文件"
              onClick={() => fileRef.current?.click()}
              className="h-8 px-2.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-canvas)] text-[12px] flex items-center justify-center cursor-pointer disabled:opacity-40 hover:border-[var(--accent)]"
            >
              <Upload className="w-3.5 h-3.5" />
            </button>
            <input
              ref={fileRef}
              type="file"
              accept=".json,application/json"
              className="hidden"
              onChange={(e) => { void handleImportFile(e.target.files?.[0]); e.target.value = ""; }}
            />
          </div>
        </div>

        <div className="shrink-0 flex items-center justify-between text-[11px] text-[var(--text-muted)] px-0.5">
          <span>{currentPurposeSpec.label}路线（{purposeRoutes.length}）</span>
          {sessionLocked ? <span className="text-[var(--accent)]">录制锁定</span> : null}
        </div>

        <div className="flex-1 min-h-0 overflow-auto space-y-1 pr-0.5">
          {purposeRoutes.length === 0 ? (
            <div className="rounded-lg border border-dashed border-[var(--border-subtle)] p-3 text-center text-[11.5px] text-[var(--text-muted)]">
              当前还没有{currentPurposeSpec.label}路线
              <br />
              点上方「新建{currentPurposeSpec.shortLabel}路线」开始
            </div>
          ) : (
            purposeRoutes.map((item) => {
              const segCount = item.segments?.length ?? 0;
              const ptCount = segCount > 0
                ? (item.segments ?? []).reduce((sum, s) => sum + s.waypoints.length, 0)
                : item.waypoints.length;
              const isSelected = item.id === selectedRouteId;
              return (
                <div
                  key={item.id}
                  className={`group flex items-center gap-1 rounded-lg border px-2 py-2 transition-colors ${
                    isSelected
                      ? "border-[var(--accent)] bg-[var(--bg-active)]"
                      : "border-transparent hover:bg-[var(--bg-hover)]"
                  } ${sessionLocked && !isSelected ? "opacity-45 pointer-events-none" : ""}`}
                >
                  <button
                    type="button"
                    onClick={() => { setSelectedRouteId(item.id); setSelectedPoint(-1); }}
                    className="flex-1 min-w-0 text-left cursor-pointer"
                  >
                    <div className="flex items-center gap-1">
                      <span className="text-[12.5px] font-medium truncate">{item.name}</span>
                    </div>
                    <div className="mt-0.5 flex items-center gap-1.5 text-[10.5px] text-[var(--text-muted)]">
                      <span className="px-1 rounded bg-[var(--bg-canvas)] border border-[var(--border-subtle)]">{currentPurposeSpec.shortLabel}</span>
                      <span>{segCount > 0 ? `${segCount}段` : `${ptCount}点`}</span>
                    </div>
                  </button>
                  <button
                    type="button"
                    disabled={sessionLocked}
                    title="删除此路线"
                    onClick={(event) => { event.stopPropagation(); handleDeleteRoute(item.id); }}
                    className="shrink-0 p-1 rounded text-[var(--text-muted)] opacity-60 group-hover:opacity-100 hover:text-[var(--danger)] cursor-pointer disabled:opacity-20"
                  >
                    <Trash2 className="w-3.5 h-3.5" />
                  </button>
                </div>
              );
            })
          )}
        </div>
      </aside>

      {/* Column 2: Interactive Zoomable / Pannable Map Studio */}
      <div className="flex-1 min-w-0 min-h-0 flex flex-col gap-2.5">
        {/* Clean Header Bar */}
        <div className="shrink-0 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] px-3.5 py-2.5 flex flex-wrap items-center gap-2.5">
          {route ? (
            <>
              <input
                value={route.name}
                maxLength={80}
                placeholder="输入路线名称"
                onChange={(event) => updateRoute((current) => ({ ...current, name: event.target.value }))}
                className="h-8 w-44 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-canvas)] px-2.5 text-[13px] font-medium text-[var(--text-primary)]"
              />
              <label className="flex items-center gap-1.5 text-[12px] text-[var(--text-secondary)] cursor-pointer select-none">
                <input
                  type="checkbox"
                  checked={Boolean(route.loop)}
                  onChange={(event) => updateRoute((current) => ({ ...current, loop: event.target.checked }))}
                />
                循环跑
              </label>
              <span className="text-[11.5px] text-[var(--text-muted)] tabular-nums">
                {totalPoints} 点 · 约 {Math.round(routeLength(segmented ? (route.segments ?? []).flatMap((s) => s.waypoints) : route.waypoints, route.loop) * 0.25)}m
              </span>
              {!segmented ? (
                <button
                  type="button"
                  onClick={() => setManualDrawMode((v) => !v)}
                  className={`h-7 px-2.5 rounded-lg border text-[11.5px] font-medium flex items-center gap-1 cursor-pointer ${
                    manualDrawMode
                      ? "border-[var(--accent)] bg-[var(--accent)] text-white"
                      : "border-[var(--border-subtle)] bg-[var(--bg-canvas)] text-[var(--text-secondary)] hover:border-[var(--accent)]"
                  }`}
                >
                  <MousePointerClick className="w-3.5 h-3.5" /> {manualDrawMode ? "手动画点中" : "手动画点"}
                </button>
              ) : null}
              {!segmented && manualDrawMode && selectedPoint >= 0 ? (
                <button
                  type="button"
                  onClick={() => {
                    updateRoute((current) => ({ ...current, waypoints: removeWaypoint(current.waypoints, selectedPoint) }));
                    setSelectedPoint(-1);
                  }}
                  className="h-7 px-2 rounded-lg border border-[var(--danger)] text-[11.5px] text-[var(--danger)] cursor-pointer"
                >
                  删选中点
                </button>
              ) : null}
              <div className="flex-1" />
              <button
                type="button"
                title="导出当前路线 JSON"
                onClick={handleExport}
                className="h-8 px-2.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-canvas)] text-[12px] flex items-center gap-1 cursor-pointer hover:border-[var(--accent)]"
              >
                <Download className="w-3.5 h-3.5" /> 导出
              </button>
              <button
                type="button"
                disabled={saving || Boolean(routeValidation) || totalPoints === 0}
                onClick={onSave}
                className="h-8 px-3.5 rounded-lg text-[12.5px] font-semibold flex items-center gap-1.5 cursor-pointer disabled:opacity-40"
                style={{ backgroundColor: dirty ? "var(--accent)" : "var(--bg-active)", color: dirty ? "#fff" : "var(--accent)" }}
              >
                <Save className="w-3.5 h-3.5" /> {saving ? "保存中…" : dirty ? "保存修改" : "已保存"}
              </button>
            </>
          ) : (
            <div className="text-[12.5px] text-[var(--text-muted)]">在左侧选择一条自定义路线，或点「+ 新建路线」开始。</div>
          )}
        </div>

        {routeValidation ? (
          <div className="shrink-0 rounded-lg border border-[var(--danger)]/60 bg-[var(--danger)]/10 px-3 py-1.5 text-[12px] text-[var(--danger)]">
            {routeValidation}
          </div>
        ) : null}
        {notice ? (
          <div role="status" className="shrink-0 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] px-3 py-1.5 text-[11.5px] text-[var(--text-secondary)] flex items-center justify-between gap-2">
            <span>{notice}</span>
            <button type="button" className="text-[11px] text-[var(--text-muted)] hover:text-[var(--text-primary)] cursor-pointer" onClick={() => setNotice(null)}>关闭</button>
          </div>
        ) : null}

        {/* Zoomable & Pannable Canvas Container */}
        <div
          ref={wrapperRef}
          className="flex-1 min-h-0 rounded-xl border border-[var(--border-subtle)] bg-[#0f172a] overflow-hidden relative select-none"
        >
          <canvas
            ref={canvasRef}
            role="img"
            aria-label="交互式路线地图画布：滚轮缩放、拖拽平移、点击传送点设为起点"
            onWheel={handleWheel}
            onContextMenu={(e) => e.preventDefault()}
            onPointerDown={handlePointerDown}
            onPointerMove={handlePointerMove}
            onPointerUp={handlePointerUp}
            onPointerCancel={handlePointerUp}
            onPointerLeave={() => { setHoveredBeaconId(null); setHoveredRefSpotId(null); setCursorMap(null); }}
            style={{
              width: viewport.w,
              height: viewport.h,
              touchAction: "none",
              cursor: dragIndex >= 0
                ? "grabbing"
                : hoveredBeaconId || hoveredRefSpotId
                  ? "pointer"
                  : manualDrawMode && !segmented
                    ? "crosshair"
                    : "grab",
            }}
          />

          {/* Floating Map Toolbar (Top-Left) */}
          <div className="absolute top-2.5 left-2.5 max-w-[calc(100%-20px)] flex flex-wrap items-center gap-1 rounded-lg bg-slate-900/85 border border-white/15 p-1 backdrop-blur-sm text-white">
            <button
              type="button"
              title="放大地图"
              onClick={() => setCamera((c) => ({ ...c, zoom: Math.min(8, c.zoom * 1.35) }))}
              className="h-7 w-7 rounded hover:bg-white/15 flex items-center justify-center cursor-pointer"
            >
              <ZoomIn className="w-3.5 h-3.5" />
            </button>
            <span className="text-[11px] tabular-nums px-1 min-w-[36px] text-center">{camera.zoom.toFixed(1)}x</span>
            <button
              type="button"
              title="缩小地图"
              onClick={() => setCamera((c) => ({ ...c, zoom: Math.max(1, c.zoom / 1.35) }))}
              className="h-7 w-7 rounded hover:bg-white/15 flex items-center justify-center cursor-pointer"
            >
              <ZoomOut className="w-3.5 h-3.5" />
            </button>
            <div className="w-px h-4 bg-white/15 mx-0.5" />
            <button
              type="button"
              title="聚焦当前路线"
              onClick={handleFitRoute}
              className="h-7 px-2 rounded hover:bg-white/15 flex items-center gap-1 text-[11px] cursor-pointer"
            >
              <Maximize2 className="w-3 h-3" /> 聚焦路线
            </button>
            <div className="w-px h-4 bg-white/15 mx-0.5" />
            <button
              type="button"
              onClick={() => void toggleGuideLiveSync()}
              title={liveSnap?.running ? "实时坐标同步运行中，点击停止" : "点击开启实时坐标同步"}
              className={`h-7 px-2 rounded flex items-center gap-1 text-[11px] font-medium cursor-pointer ${
                liveSnap?.state === "tracking"
                  ? "bg-emerald-500/25 hover:bg-emerald-500/35 text-emerald-200"
                  : liveSnap?.running
                    ? "bg-sky-500/25 hover:bg-sky-500/35 text-sky-200"
                    : "hover:bg-white/15 text-slate-300"
              }`}
            >
              <Radio className="w-3 h-3" />
              {liveSnap?.state === "tracking"
                ? livePlayer
                  ? `已同步 (${Math.round(livePlayer.x)},${Math.round(livePlayer.y)})`
                  : "坐标已同步"
                : liveSnap?.running
                  ? "同步搜图中"
                  : "同步坐标"}
            </button>
            {livePlayer ? (
              <button
                type="button"
                onClick={() => {
                  setFollowPlayer((v) => !v);
                  setCamera((prev) => ({
                    zoom: Math.max(prev.zoom, 2.8),
                    centerX: livePlayer.x,
                    centerY: livePlayer.y,
                  }));
                }}
                title="定位到角色指针并切换自动跟随"
                className={`h-7 px-2 rounded flex items-center gap-1 text-[11px] font-medium cursor-pointer ${
                  followPlayer
                    ? "bg-amber-400 text-slate-950 font-semibold"
                    : "bg-amber-500/20 hover:bg-amber-500/35 text-amber-200"
                }`}
              >
                <LocateFixed className="w-3 h-3" />
                {followPlayer ? "跟随中" : "定位我"}
              </button>
            ) : null}
            {liveSnap?.region && liveSnap.region !== region && (liveSnap.region === "xysg" || liveSnap.region === "fls") && !sessionLocked ? (
              <button
                type="button"
                onClick={() => {
                  const targetRegion = liveSnap.region as AutomationRegion;
                  setRegion(targetRegion);
                  setSelectedRouteId("");
                }}
                className="h-7 px-2 rounded bg-violet-500/25 hover:bg-violet-500/40 text-violet-200 text-[11px] font-medium cursor-pointer"
              >
                角色在{REGION_LABELS[liveSnap.region]}·切图
              </button>
            ) : null}
            {referenceSpots.length > 0 ? (
              <>
                <button
                  type="button"
                  disabled={togglingOverlay}
                  onClick={() => void toggleGuideOverlay()}
                  title="开启后自动将本区所有点位按最近传送点连线，并叠加到游戏 2 倍小地图与 M 大地图上方便跟着跑"
                  className={`h-7 px-2.5 rounded flex items-center gap-1 text-[11px] font-semibold cursor-pointer disabled:opacity-50 ${
                    guideOverlayEnabled
                      ? "bg-sky-500 hover:bg-sky-400 text-slate-950 shadow-sm"
                      : "bg-sky-500/20 hover:bg-sky-500/35 text-sky-200 border border-sky-400/40"
                  }`}
                >
                  <Layers className="w-3 h-3" />
                  {guideOverlayEnabled ? "关闭大底图覆盖" : "大底图覆盖"}
                </button>
                <button
                  type="button"
                  title="显示/隐藏参考坐标点（已录变绿，未录为金色）"
                  onClick={() => setShowRefSpots((v) => !v)}
                  className={`h-7 px-2 rounded flex items-center gap-1 text-[11px] font-medium cursor-pointer ${
                    showRefSpots
                      ? "bg-amber-500/25 hover:bg-amber-500/40 text-amber-200"
                      : "hover:bg-white/15 text-slate-300"
                  }`}
                >
                  <LocateFixed className="w-3 h-3" />
                  {activePurpose === "kibo_egg" ? "蛋位点" : "宝箱点"} {coveredRefSpotCount}/{referenceSpots.length}
                  {activePurpose === "kibo_egg" && ` · 全图 ${ROUTE_EGG_POINTS.length}`}
                </button>
                <button
                  type="button"
                  title="聚焦到下一个尚未录制的参考坐标点"
                  onClick={() => {
                    const uncovered = referenceSpots.filter((s) => !s.covered);
                    const pool = uncovered.length > 0 ? uncovered : referenceSpots;
                    if (pool.length === 0) return;
                    const curIdx = pool.findIndex((s) => s.id === selectedRefSpotId);
                    const next = pool[(curIdx + 1) % pool.length];
                    setShowRefSpots(true);
                    setSelectedRefSpotId(next.id);
                    setCamera({ zoom: 3.4, centerX: next.x, centerY: next.y });
                    setNotice(
                      `已定位 ${next.kind === "egg" ? next.label : "随机宝箱"} #${next.index}（${Math.round(next.x)}, ${Math.round(next.y)}）· 最近传送：${next.beaconName || "无"}`,
                    );
                  }}
                  className="h-7 px-2 rounded bg-emerald-500/20 hover:bg-emerald-500/35 text-emerald-200 flex items-center gap-1 text-[11px] font-medium cursor-pointer"
                >
                  下个未录点
                </button>
              </>
            ) : null}
            {kiboSpawnsInRegion.length > 0 ? (
              <button
                type="button"
                title="聚焦地图上所有已加入的奇波刷新点"
                onClick={() => setCamera(cameraForPoints(kiboSpawnsInRegion, 1.4, 5.5))}
                className="h-7 px-2 rounded bg-amber-500/25 hover:bg-amber-500/40 text-amber-300 flex items-center gap-1 text-[11px] font-medium cursor-pointer"
              >
                <LocateFixed className="w-3 h-3" /> 聚焦奇波({kiboSpawnsInRegion.length})
              </button>
            ) : null}
            <button
              type="button"
              title="去奇波图鉴勾选要显示在地图上的目标奇波"
              onClick={() => setActiveModule("kibo")}
              className="h-7 px-2 rounded hover:bg-white/15 flex items-center gap-1 text-[11px] text-amber-200 cursor-pointer"
            >
              <BookOpen className="w-3 h-3" /> 挑奇波
            </button>
            <button
              type="button"
              title="重置全图视角"
              onClick={() => setCamera(DEFAULT_CAMERA)}
              className="h-7 w-7 rounded hover:bg-white/15 flex items-center justify-center cursor-pointer"
            >
              <RotateCcw className="w-3 h-3" />
            </button>
          </div>

          {/* Selected Reference Egg / Chest Coordinate Info Strip */}
          {selectedRefSpot && showRefSpots ? (
            <div className="absolute top-12 left-2.5 max-w-[calc(100%-20px)] flex flex-wrap items-center gap-2 rounded-lg bg-slate-900/92 border border-amber-400/55 px-2.5 py-1.5 backdrop-blur-sm text-white text-[11.5px] shadow-md">
              <span className={`font-semibold ${selectedRefSpot.covered ? "text-emerald-300" : "text-amber-300"}`}>
                {selectedRefSpot.kind === "egg" ? selectedRefSpot.label : "随机宝箱"} #{selectedRefSpot.index}
              </span>
              <span className="tabular-nums text-slate-200">
                ({Math.round(selectedRefSpot.x)}, {Math.round(selectedRefSpot.y)})
              </span>
              {selectedRefSpot.beaconName ? (
                <span className="text-sky-300">最近传送：{selectedRefSpot.beaconName}</span>
              ) : null}
              <span className={`px-1.5 py-0.5 rounded text-[10.5px] font-medium ${selectedRefSpot.covered ? "bg-emerald-500/25 text-emerald-200" : "bg-amber-500/20 text-amber-200"}`}>
                {selectedRefSpot.covered ? "已覆盖" : "待录制"}
              </span>
              {route && selectedRefSpot.beaconId && !recorder.state.activeSegment ? (
                <button
                  type="button"
                  onClick={() => {
                    const matched = regionBeacons.find(
                      (b) => b.id === selectedRefSpot.beaconId || b.name === selectedRefSpot.beaconName,
                    );
                    if (matched) {
                      updateRoute((current) => ({ ...current, startTeleportId: matched.id }));
                      setNotice(`已将最近传送点「${matched.name}」设为当前路线起点`);
                    }
                  }}
                  className="px-2 py-0.5 rounded bg-sky-500/25 hover:bg-sky-500/40 text-sky-200 text-[11px] font-medium cursor-pointer"
                >
                  设最近点为起点
                </button>
              ) : null}
              <button
                type="button"
                onClick={() => setSelectedRefSpotId(null)}
                className="text-slate-400 hover:text-white cursor-pointer"
                title="关闭点位卡片"
              >
                <X className="w-3.5 h-3.5" />
              </button>
            </div>
          ) : null}

          {/* Highlighted Kibo Spawn Strip (synced from Kibo Codex / Map Assistant) */}
          {mapHighlightKibos.length > 0 ? (
            <div className="absolute top-12 left-2.5 max-w-[calc(100%-20px)] flex flex-wrap items-center gap-1.5 rounded-lg bg-slate-900/88 border border-amber-400/50 px-2.5 py-1.5 backdrop-blur-sm text-white text-[11px] shadow-md">
              <span className="font-semibold text-amber-300 shrink-0">目标奇波：</span>
              {mapHighlightKibos.map((kibo) => {
                const countHere = kibo.spawns.filter((sp) => sp.region === region).length;
                return (
                  <span
                    key={kibo.kiboId}
                    className="inline-flex items-center gap-1 pl-1 pr-1.5 py-0.5 rounded bg-white/10 border border-white/15"
                  >
                    <img
                      src={`/kibo-assets/icons/${kibo.kiboId}.png`}
                      alt={kibo.name}
                      className="w-4 h-4 object-contain"
                      onError={(e) => { e.currentTarget.style.display = "none"; }}
                    />
                    <span>{kibo.name}</span>
                    <span className="text-amber-300/90 tabular-nums">({countHere})</span>
                    <button
                      type="button"
                      title={`移除「${kibo.name}」`}
                      onClick={() => removeMapHighlightKibo(kibo.kiboId)}
                      className="hover:text-rose-300 cursor-pointer"
                    >
                      <X className="w-3 h-3" />
                    </button>
                  </span>
                );
              })}
              <button
                type="button"
                onClick={clearMapHighlightKibo}
                className="px-1.5 py-0.5 rounded bg-white/10 hover:bg-white/20 text-[10.5px] cursor-pointer"
              >
                清空
              </button>
            </div>
          ) : null}

          {/* Bottom status pill (legend + coordinates) */}
          <div className="absolute bottom-2.5 left-2.5 right-2.5 pointer-events-none flex items-center justify-between gap-2 text-[11px] text-white/85">
            <div className="rounded-md bg-slate-900/80 border border-white/10 px-2.5 py-1 backdrop-blur-sm">
              滚轮缩放 · 拖拽平移 · 点击紫色菱形/蓝色传送点直接设为起点（虚线=飞行，实线=步行）
            </div>
            {cursorMap ? (
              <div className="rounded-md bg-slate-900/80 border border-white/10 px-2 py-1 backdrop-blur-sm tabular-nums shrink-0">
                {Math.round(cursorMap.x)}, {Math.round(cursorMap.y)}
              </div>
            ) : null}
          </div>
        </div>
      </div>

      {/* Column 3: Dedicated Full-Height Recording & Segment Workbench (316px) */}
      <aside className="w-[316px] shrink-0 min-h-0 flex flex-col">
        <RouteV2Panel
          route={route}
          purpose={activePurpose}
          selectedSegment={selectedSegment}
          onSelectSegment={setSelectedSegment}
          onFocusSegment={handleFocusSegment}
          updateRoute={updateRoute}
          onBeforeStartRecord={flushBeforeRecord}
          recorder={recorder}
        />
      </aside>
      </div>
    </div>
  );
}
