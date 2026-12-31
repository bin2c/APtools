import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Check,
  ChevronDown,
  ChevronRight,
  Crosshair,
  Egg,
  Eye,
  EyeOff,
  MapPin,
  Minus,
  Play,
  Plus,
  RefreshCw,
  RotateCcw,
  Route,
  Search,
  Sparkles,
  Square,
  Terminal,
  Trash2,
} from "lucide-react";
import {
  EGG_BEACON_BY_KEY,
  EGG_CATALOG_BEACONS,
  EGG_CATALOG_NODES,
  EGG_NODE_BY_ID,
  EGG_REGION_META,
  EGG_ROUTE_GROUPS,
  type EggCatalogBeacon,
  type EggCatalogNode,
  type EggRegionId,
} from "@/data/eggCatalog";
import { sendSingleIfConnected } from "@/modules/autotask/childQueueStart";
import { automationBridge } from "@/services/automationBridge";
import { starSnapshotBridge } from "@/services/starSnapshotBridge";
import { useAppStore } from "@/stores/useAppStore";
import type { StarMapMarker } from "@/types/app";
import type { AutomationRoute, AutomationSessionInfo } from "@/types/automation";
import { isRecordedEggRoute, summarizeRecordedEggRoute, type RecordedEggRouteSummary } from "@/utils/eggRoutes";
import { getGameDayBjt } from "@/utils/gameTime";

interface SavedEggConfig {
  selectedNodes: string[];
  showPaths: boolean;
  includeFixedEggs: boolean;
  skipSilentTracks: boolean;
  flyoverScan: boolean;
  mapOnly: boolean;
  catalogVersion?: number;
}

interface EggLogEntry {
  id: number;
  time: string;
  level: "info" | "warn" | "error";
  text: string;
}

// Keep live logs across tab switches within the same app session (max 1000 lines).
let persistedEggLogs: EggLogEntry[] = [];
let eggLogSeq = 1;

function nowTimeStr(): string {
  const d = new Date();
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
}

const DEFAULT_SELECTED_IDS = EGG_CATALOG_NODES.map((n) => n.id);
const FIXED_EGG_NODES = EGG_CATALOG_NODES.filter((n) => n.eggType === "fixed");
const FIXED_EGG_IDS = new Set(FIXED_EGG_NODES.map((n) => n.id));
const NON_FIXED_SELECTED_IDS = EGG_CATALOG_NODES.filter((n) => n.eggType !== "fixed").map((n) => n.id);
const EGG_CATALOG_VERSION = 2;

const TERRAIN_LABEL: Record<string, string> = {
  tree: "树上",
  entrance: "洞口",
  roof: "高处",
  cliff: "崖边",
  water: "水边",
};

function configStorageKey(uid: string): string {
  return `aptools_egg_hunt_config_v1:${uid}`;
}

function loadEggConfig(uid: string): SavedEggConfig {
  try {
    const raw = localStorage.getItem(configStorageKey(uid));
    if (raw) {
      const parsed = JSON.parse(raw) as Partial<SavedEggConfig>;
      const includeFixedEggs = parsed.includeFixedEggs !== false;
      let validIds = Array.isArray(parsed.selectedNodes)
        ? parsed.selectedNodes.filter((id) => typeof id === "string" && Boolean(EGG_NODE_BY_ID[id]))
        : includeFixedEggs
          ? DEFAULT_SELECTED_IDS
          : NON_FIXED_SELECTED_IDS;
      // Seamless upgrade from 99-egg v1 catalog -> 120-egg v2 catalog: auto-include newly added points
      // for regions the user already had selected (respecting includeFixedEggs).
      if ((parsed.catalogVersion ?? 1) < EGG_CATALOG_VERSION && validIds.length > 0) {
        const activeRegions = new Set(validIds.map((id) => EGG_NODE_BY_ID[id]?.region).filter(Boolean));
        const merged = new Set(validIds);
        for (const node of EGG_CATALOG_NODES) {
          if (!activeRegions.has(node.region)) continue;
          if (node.id.startsWith("video_") && (includeFixedEggs || node.eggType !== "fixed")) {
            merged.add(node.id);
          }
        }
        validIds = Array.from(merged);
      }
      return {
        selectedNodes: validIds,
        showPaths: parsed.showPaths !== false,
        includeFixedEggs,
        skipSilentTracks: parsed.skipSilentTracks === true,
        flyoverScan: parsed.flyoverScan !== false,
        mapOnly: parsed.mapOnly === true,
        catalogVersion: EGG_CATALOG_VERSION,
      };
    }
  } catch {
    // ignore corrupt storage
  }
  return {
    selectedNodes: DEFAULT_SELECTED_IDS,
    showPaths: true,
    includeFixedEggs: true,
    skipSilentTracks: false,
    flyoverScan: true,
    mapOnly: false,
    catalogVersion: EGG_CATALOG_VERSION,
  };
}

function saveEggConfig(uid: string, cfg: SavedEggConfig): void {
  try {
    localStorage.setItem(configStorageKey(uid), JSON.stringify(cfg));
  } catch {
    // ignore quota errors
  }
}

export function EggPanel() {
  const uid = useAppStore((s) => s.settings.activeUid)?.trim() || "default";
  const [sessions, setSessions] = useState<AutomationSessionInfo[]>([]);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  const [logs, setLogs] = useState<EggLogEntry[]>(() => persistedEggLogs);

  // Interactive map & selection state
  const [region, setRegion] = useState<EggRegionId>("xysg");
  const [rightTab, setRightTab] = useState<"nodes" | "recorded">("nodes");
  const [recordedRoutes, setRecordedRoutes] = useState<AutomationRoute[]>([]);
  const [loadingRecordedRoutes, setLoadingRecordedRoutes] = useState(false);
  const [previewRouteId, setPreviewRouteId] = useState<string | null>(null);
  const [testingRouteId, setTestingRouteId] = useState<string | null>(null);
  const [config, setConfig] = useState<SavedEggConfig>(() => loadEggConfig(uid));
  const [expandedGroups, setExpandedGroups] = useState<Record<string, boolean>>({});
  const [searchQuery, setSearchQuery] = useState("");
  const [todayMarkers, setTodayMarkers] = useState<StarMapMarker[]>([]);
  const [loadingMarkers, setLoadingMarkers] = useState(false);
  const [hoveredNode, setHoveredNode] = useState<EggCatalogNode | null>(null);
  const [hoveredBeacon, setHoveredBeacon] = useState<EggCatalogBeacon | null>(null);

  // Map zoom / pan state (viewBox inside 0..8192)
  const [zoom, setZoom] = useState(1);
  const [pan, setPan] = useState<{ x: number; y: number }>({ x: 0, y: 0 });
  const dragRef = useRef<{
    active: boolean;
    moved: boolean;
    startX: number;
    startY: number;
    origPanX: number;
    origPanY: number;
  }>({ active: false, moved: false, startX: 0, startY: 0, origPanX: 0, origPanY: 0 });
  const svgRef = useRef<SVGSVGElement | null>(null);
  const logBoxRef = useRef<HTMLDivElement | null>(null);
  const eggSessionIdsRef = useRef<Set<string>>(new Set());
  const testRouteSessionIdsRef = useRef<Set<string>>(new Set());
  const lastStatusMsgRef = useRef<string>("");

  const pushLog = useCallback((text: string, level: "info" | "warn" | "error" = "info") => {
    const clean = text.trim();
    if (!clean) return;
    const last = persistedEggLogs[persistedEggLogs.length - 1];
    if (last && last.text === clean && last.level === level) return;
    const entry: EggLogEntry = {
      id: eggLogSeq++,
      time: nowTimeStr(),
      level,
      text: clean,
    };
    persistedEggLogs = [...persistedEggLogs.slice(-999), entry];
    setLogs(persistedEggLogs);
  }, []);

  const clearLogs = () => {
    persistedEggLogs = [];
    lastStatusMsgRef.current = "";
    setLogs([]);
  };

  // Auto-scroll live log box to bottom
  useEffect(() => {
    const el = logBoxRef.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [logs.length]);

  // Reload config when UID changes
  useEffect(() => {
    setConfig(loadEggConfig(uid));
  }, [uid]);

  // Persist config changes
  useEffect(() => {
    saveEggConfig(uid, config);
  }, [uid, config]);

  // Poll automation sessions + subscribe to real-time egg task logs
  useEffect(() => {
    let live = true;
    const refresh = async () => {
      try {
        const rows = await automationBridge.listSessions();
        if (!live) return;
        const sorted = rows.sort((a, b) => b.createdAtMs - a.createdAtMs);
        for (const r of sorted) {
          if (r.task === "eggs") eggSessionIdsRef.current.add(r.id);
        }
        setSessions(sorted);
        const curEgg = sorted.find((s) => s.task === "eggs");
        const msg = typeof curEgg?.lastStatus?.eggMessage === "string" ? curEgg.lastStatus.eggMessage : "";
        if (msg && msg !== lastStatusMsgRef.current) {
          lastStatusMsgRef.current = msg;
          pushLog(msg, "info");
        }
        if (curEgg?.error) {
          pushLog(`异常：${curEgg.error}`, "error");
        }
      } catch (e) {
        if (live) setError(String(e));
      }
    };
    void refresh();
    const timer = setInterval(refresh, 900);

    let unlisten: (() => void) | undefined;
    void automationBridge
      .subscribe((payload) => {
        if (!live) return;
        if (payload.type === "session" && payload.session) {
          const sess = payload.session;
          if (sess.task === "eggs" || testRouteSessionIdsRef.current.has(sess.id)) {
            if (sess.task === "eggs") eggSessionIdsRef.current.add(sess.id);
            setSessions((old) => [sess, ...old.filter((r) => r.id !== sess.id)]);
            if (sess.error) pushLog(`异常：${sess.error}`, "error");
            if (
              testRouteSessionIdsRef.current.has(sess.id) &&
              ["finished", "stopped", "error", "crashed"].includes(sess.state)
            ) {
              setTestingRouteId(null);
            }
          }
          return;
        }
        if (payload.type === "message" && payload.message) {
          const msgObj = payload.message as Record<string, unknown>;
          const isEggSession =
            (payload.sessionId &&
              (eggSessionIdsRef.current.has(payload.sessionId) ||
                testRouteSessionIdsRef.current.has(payload.sessionId))) ||
            msgObj.task === "eggs" ||
            typeof msgObj.eggMessage === "string";
          if (!isEggSession) return;
          const mType = payload.messageType ?? "";
          if (mType === "log") {
            const text = String(msgObj.message ?? "").trim();
            if (text) {
              const lvl =
                msgObj.level === "error" ? "error" : msgObj.level === "warn" ? "warn" : "info";
              pushLog(text, lvl);
            }
          } else if (mType === "status" && typeof msgObj.eggMessage === "string") {
            lastStatusMsgRef.current = msgObj.eggMessage;
            pushLog(msgObj.eggMessage, "info");
          } else if (mType === "result") {
            const st = String(msgObj.status ?? "");
            if (st) pushLog(`任务结束（${st}）`, st === "finished" ? "info" : "warn");
          }
        }
      })
      .then((fn) => {
        unlisten = fn;
      })
      .catch(() => {});

    return () => {
      live = false;
      clearInterval(timer);
      if (unlisten) unlisten();
    };
  }, [pushLog]);

  // Load today's discovered egg markers from SQLite
  const refreshMarkers = useCallback(async () => {
    setLoadingMarkers(true);
    try {
      const day = getGameDayBjt(Date.now());
      const rows = await starSnapshotBridge.listStarMapMarkers(day);
      const eggs = rows.filter(
        (m) =>
          (m.region === "xysg" || m.region === "fls") &&
          String(m.routeId || "").startsWith("egg:"),
      );
      setTodayMarkers(eggs);
    } catch {
      // ignore in browser preview
    } finally {
      setLoadingMarkers(false);
    }
  }, []);

  useEffect(() => {
    void refreshMarkers();
  }, [refreshMarkers, uid]);

  // Load user's recorded egg routes from routes.json for 1-click preview & live testing
  const refreshRecordedRoutes = useCallback(async () => {
    setLoadingRecordedRoutes(true);
    try {
      const file = await automationBridge.getRoutes();
      const eggRoutes = (file.routes ?? []).filter(isRecordedEggRoute);
      setRecordedRoutes(eggRoutes);
    } catch {
      // ignore in browser preview
    } finally {
      setLoadingRecordedRoutes(false);
    }
  }, []);

  useEffect(() => {
    void refreshRecordedRoutes();
  }, [refreshRecordedRoutes]);

  const recordedRouteSummaries = useMemo<RecordedEggRouteSummary[]>(
    () => recordedRoutes.map(summarizeRecordedEggRoute),
    [recordedRoutes],
  );

  const previewedRouteSummary = useMemo(
    () => recordedRouteSummaries.find((s) => s.route.id === previewRouteId) ?? null,
    [recordedRouteSummaries, previewRouteId],
  );

  const current = sessions.find((s) => s.task === "eggs");
  const active = sessions.find((s) =>
    ["starting", "running", "paused", "manual", "stopping", "recovering"].includes(s.state),
  );
  const running = active?.task === "eggs";
  const runningTestRoute = Boolean(
    active && active.task === "route" && testRouteSessionIdsRef.current.has(active.id),
  );
  const status = (current?.lastStatus ?? {}) as Record<string, unknown>;

  // Auto-switch map region to follow the currently executing egg node
  const liveCurrentNode = typeof status.eggCurrentNode === "string" ? status.eggCurrentNode : null;
  const liveCurrentRegion =
    status.eggCurrentRegion === "xysg" || status.eggCurrentRegion === "fls"
      ? (status.eggCurrentRegion as EggRegionId)
      : null;

  useEffect(() => {
    if (running && liveCurrentRegion && liveCurrentRegion !== region) {
      setRegion(liveCurrentRegion);
    }
  }, [running, liveCurrentRegion]);

  // Persisted today's picked egg node IDs (stays checkmarked even after session stops or app restarts)
  const pickedNodesStorageKey = `aptools_picked_egg_nodes_v1:${uid}:${getGameDayBjt(Date.now())}`;
  const [persistedPickedNodes, setPersistedPickedNodes] = useState<string[]>(() => {
    try {
      const raw = localStorage.getItem(pickedNodesStorageKey);
      if (raw) {
        const arr = JSON.parse(raw);
        if (Array.isArray(arr)) return arr.filter((v): v is string => typeof v === "string");
      }
    } catch {
      // ignore
    }
    return [];
  });

  useEffect(() => {
    try {
      const raw = localStorage.getItem(pickedNodesStorageKey);
      const arr = raw ? JSON.parse(raw) : [];
      setPersistedPickedNodes(Array.isArray(arr) ? arr.filter((v): v is string => typeof v === "string") : []);
    } catch {
      setPersistedPickedNodes([]);
    }
    const onStorage = (e: StorageEvent) => {
      if (e.key !== pickedNodesStorageKey) return;
      try {
        const arr = e.newValue ? JSON.parse(e.newValue) : [];
        if (Array.isArray(arr)) {
          setPersistedPickedNodes(arr.filter((v): v is string => typeof v === "string"));
        }
      } catch {
        // ignore
      }
    };
    window.addEventListener("storage", onStorage);
    return () => window.removeEventListener("storage", onStorage);
  }, [pickedNodesStorageKey]);

  // Sync live status.eggPickedIds back into localStorage so checkmarks persist permanently for today
  useEffect(() => {
    const raw = status.eggPickedIds;
    if (!Array.isArray(raw) || raw.length === 0) return;
    const incoming = raw.filter((v): v is string => typeof v === "string");
    if (incoming.length === 0) return;
    setPersistedPickedNodes((prev) => {
      const merged = Array.from(new Set([...prev, ...incoming]));
      if (merged.length === prev.length) return prev;
      try {
        localStorage.setItem(pickedNodesStorageKey, JSON.stringify(merged));
      } catch {
        // ignore
      }
      return merged;
    });
  }, [status.eggPickedIds, pickedNodesStorageKey]);

  // Compute sets for fast O(1) rendering
  const selectedSet = useMemo(() => new Set(config.selectedNodes), [config.selectedNodes]);

  const pickedNodeSet = useMemo(() => {
    const set = new Set<string>(persistedPickedNodes);
    const raw = status.eggPickedIds;
    if (Array.isArray(raw)) {
      for (const id of raw) {
        if (typeof id === "string") set.add(id);
      }
    }
    return set;
  }, [persistedPickedNodes, status.eggPickedIds]);

  const deferredNodeSet = useMemo(() => {
    const set = new Set<string>();
    const raw = status.eggDeferredIds;
    if (Array.isArray(raw)) {
      for (const id of raw) {
        if (typeof id === "string") set.add(id);
      }
    }
    return set;
  }, [status.eggDeferredIds]);

  const emptyNodeSet = useMemo(() => {
    const set = new Set<string>();
    const raw = status.eggEmptyIds;
    if (Array.isArray(raw)) {
      for (const id of raw) {
        if (typeof id === "string") set.add(id);
      }
    }
    return set;
  }, [status.eggEmptyIds]);

  // Match each unpicked radar egg marker 1-to-1 to its nearest unpicked catalog nest
  // (preferring <= 25m exact match; otherwise nearest within 85m so 1 marker never pulls in 4 empty neighbors).
  const discoveredNodeSet = useMemo(() => {
    const set = new Set<string>();
    const day = getGameDayBjt(Date.now());
    let pickedMarkerIds: Set<number> = new Set();
    try {
      const raw = localStorage.getItem(`aptools_picked_eggs_v1:${uid}:${day}`);
      if (raw) pickedMarkerIds = new Set(JSON.parse(raw) as number[]);
    } catch {
      // ignore
    }
    for (const marker of todayMarkers) {
      if (pickedMarkerIds.has(marker.id)) continue;
      if (marker.region !== "xysg" && marker.region !== "fls") continue;
      const scale = EGG_REGION_META[marker.region].scalePxPerM;
      const maxPx = 85 * scale;
      let bestId: string | null = null;
      let bestDist = maxPx;
      for (const node of EGG_CATALOG_NODES) {
        if (node.region !== marker.region) continue;
        if (pickedNodeSet.has(node.id)) continue;
        const dist = Math.hypot(node.cx - marker.x, node.cy - marker.y);
        if (dist <= bestDist) {
          bestDist = dist;
          bestId = node.id;
        }
      }
      if (bestId) {
        set.add(bestId);
      }
    }
    return set;
  }, [todayMarkers, uid, pickedNodeSet]);

  // Per-region data slices
  const regionNodes = useMemo(
    () => EGG_CATALOG_NODES.filter((n) => n.region === region),
    [region],
  );
  const regionBeacons = useMemo(
    () => EGG_CATALOG_BEACONS.filter((b) => b.region === region),
    [region],
  );
  const regionGroups = useMemo(
    () => EGG_ROUTE_GROUPS.filter((g) => g.region === region),
    [region],
  );
  const regionMarkers = useMemo(
    () => todayMarkers.filter((m) => m.region === region),
    [todayMarkers, region],
  );

  const filteredGroups = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    if (!q) return regionGroups;
    return regionGroups.filter(
      (g) =>
        g.route.toLowerCase().includes(q) ||
        g.beaconName.toLowerCase().includes(q) ||
        g.nodes.some(
          (n) =>
            n.id.toLowerCase().includes(q) ||
            String(n.seq) === q.replace(/^#/, "") ||
            n.label.toLowerCase().includes(q) ||
            (n.kiboName && n.kiboName.toLowerCase().includes(q)),
        ),
    );
  }, [regionGroups, searchQuery]);

  const fixedSelectedCount = useMemo(
    () => FIXED_EGG_NODES.filter((n) => selectedSet.has(n.id)).length,
    [selectedSet],
  );

  const regionStats = useMemo(() => {
    const stats: Record<EggRegionId, { total: number; selected: number; discovered: number; picked: number }> = {
      xysg: { total: 0, selected: 0, discovered: 0, picked: 0 },
      fls: { total: 0, selected: 0, discovered: 0, picked: 0 },
    };
    for (const n of EGG_CATALOG_NODES) {
      const s = stats[n.region];
      s.total += 1;
      if (selectedSet.has(n.id)) s.selected += 1;
      if (discoveredNodeSet.has(n.id)) s.discovered += 1;
      if (pickedNodeSet.has(n.id)) s.picked += 1;
    }
    return stats;
  }, [selectedSet, discoveredNodeSet, pickedNodeSet]);

  // Selection helpers
  const updateSelected = useCallback((updater: (prev: Set<string>) => Set<string>) => {
    setConfig((prev) => {
      const next = updater(new Set(prev.selectedNodes));
      return { ...prev, selectedNodes: Array.from(next) };
    });
  }, []);

  const toggleNode = useCallback(
    (nodeId: string) => {
      updateSelected((set) => {
        if (set.has(nodeId)) set.delete(nodeId);
        else set.add(nodeId);
        return set;
      });
    },
    [updateSelected],
  );

  const toggleGroup = useCallback(
    (nodeIds: string[]) => {
      updateSelected((set) => {
        const allSelected = nodeIds.every((id) => set.has(id));
        if (allSelected) {
          for (const id of nodeIds) set.delete(id);
        } else {
          for (const id of nodeIds) set.add(id);
        }
        return set;
      });
    },
    [updateSelected],
  );

  const toggleRegionNodes = useCallback(
    (targetRegion: EggRegionId) => {
      const ids = EGG_CATALOG_NODES.filter(
        (n) => n.region === targetRegion && (config.includeFixedEggs || n.eggType !== "fixed"),
      ).map((n) => n.id);
      toggleGroup(ids);
    },
    [config.includeFixedEggs, toggleGroup],
  );

  const toggleBeaconNodes = useCallback(
    (beacon: EggCatalogBeacon) => {
      const ids = EGG_CATALOG_NODES.filter(
        (n) =>
          n.region === beacon.region &&
          n.beacon === beacon.id &&
          (config.includeFixedEggs || n.eggType !== "fixed"),
      ).map((n) => n.id);
      toggleGroup(ids);
    },
    [config.includeFixedEggs, toggleGroup],
  );

  const toggleIncludeFixedEggs = () => {
    const nextInclude = !config.includeFixedEggs;
    setConfig((prev) => {
      const nextSet = new Set(prev.selectedNodes);
      if (!nextInclude) {
        for (const id of FIXED_EGG_IDS) nextSet.delete(id);
      } else {
        const activeRegions = new Set(
          prev.selectedNodes.map((id) => EGG_NODE_BY_ID[id]?.region).filter(Boolean),
        );
        const targetRegions = activeRegions.size > 0 ? activeRegions : new Set<EggRegionId>(["xysg", "fls"]);
        for (const node of FIXED_EGG_NODES) {
          if (targetRegions.has(node.region)) nextSet.add(node.id);
        }
      }
      return { ...prev, includeFixedEggs: nextInclude, selectedNodes: Array.from(nextSet) };
    });
    setNotice(
      nextInclude
        ? `已开启固定奇波蛋（最多含 ${FIXED_EGG_NODES.length} 个固定蛋）`
        : `已关闭固定奇波蛋（已跳过全部 ${FIXED_EGG_NODES.length} 个固定奇波蛋）`,
    );
  };

  const toggleSkipSilentTracks = () => {
    const nextSkip = !config.skipSilentTracks;
    setConfig((prev) => ({ ...prev, skipSilentTracks: nextSkip }));
    setNotice(
      nextSkip
        ? "已开启「按足迹跳过」：今日刷图/刷 Boss 飞过 80m 内的蛋窝将自动跳过"
        : "已关闭「按足迹跳过」：所有已勾选蛋窝都会实地巡检，不受其他任务足迹影响",
    );
  };

  const toggleFlyoverScan = () => {
    const nextScan = !config.flyoverScan;
    setConfig((prev) => ({ ...prev, flyoverScan: nextScan, mapOnly: false }));
    setNotice(
      nextScan
        ? "已开启「智能扫图：有蛋才落」：高空按默认路线连续扫图，只有地图关联到蛋图标才降落拾取，空巢直接飞过"
        : "已关闭智能扫图：将逐个蛋窝降落并排查地面交互",
    );
  };

  const toggleMapOnly = () => {
    const nextMapOnly = !config.mapOnly;
    setConfig((prev) => ({
      ...prev,
      mapOnly: nextMapOnly,
      flyoverScan: true,
      selectedNodes: nextMapOnly && discoveredNodeSet.size > 0 ? Array.from(discoveredNodeSet) : prev.selectedNodes,
    }));
    setNotice(
      nextMapOnly
        ? `已开启「只捡地图已发现」：严格只飞往地图已有蛋标的窝点（当前 ${discoveredNodeSet.size} 个），绝不跑任何空巢`
        : "已切回全图智能扫图模式",
    );
  };

  const selectRegionOnly = (targetRegion: EggRegionId) => {
    setRegion(targetRegion);
    const ids = EGG_CATALOG_NODES.filter(
      (n) => n.region === targetRegion && (config.includeFixedEggs || n.eggType !== "fixed"),
    ).map((n) => n.id);
    setConfig((prev) => ({ ...prev, selectedNodes: ids, mapOnly: false }));
  };

  const clearAllNodes = () => {
    setConfig((prev) => ({ ...prev, selectedNodes: [] }));
  };

  const selectAllMaps = () => {
    setConfig((prev) => ({
      ...prev,
      selectedNodes: prev.includeFixedEggs ? DEFAULT_SELECTED_IDS : NON_FIXED_SELECTED_IDS,
      mapOnly: false,
    }));
  };

  const selectOnlyDiscovered = () => {
    if (discoveredNodeSet.size === 0) {
      setNotice("今日地图暂未探测到未捡的奇波蛋标记");
      return;
    }
    setConfig((prev) => ({
      ...prev,
      selectedNodes: Array.from(discoveredNodeSet),
      mapOnly: true,
      flyoverScan: true,
    }));
    setNotice(`已锁定地图已发现的 ${discoveredNodeSet.size} 个蛋窝（严格只捡已发现，绝不跑空巢）`);
  };

  const uncheckPicked = () => {
    updateSelected((set) => {
      for (const id of pickedNodeSet) set.delete(id);
      for (const id of emptyNodeSet) set.delete(id);
      return set;
    });
  };

  // Focus & zoom onto a specific node
  const focusNodeOnMap = (node: EggCatalogNode) => {
    if (node.region !== region) setRegion(node.region);
    const targetZoom = 2.6;
    const vw = 8192 / targetZoom;
    const clampX = Math.max(0, Math.min(8192 - vw, node.cx - vw / 2));
    const clampY = Math.max(0, Math.min(8192 - vw, node.cy - vw / 2));
    setZoom(targetZoom);
    setPan({ x: clampX, y: clampY });
    setHoveredNode(node);
  };

  const focusRecordedRouteOnMap = (summary: RecordedEggRouteSummary) => {
    const r = summary.route.region;
    if ((r === "xysg" || r === "fls") && r !== region) {
      setRegion(r);
    }
    setPreviewRouteId(summary.route.id);
    if (summary.center) {
      const targetZoom = 2.2;
      const vw = 8192 / targetZoom;
      const clampX = Math.max(0, Math.min(8192 - vw, summary.center[0] - vw / 2));
      const clampY = Math.max(0, Math.min(8192 - vw, summary.center[1] - vw / 2));
      setZoom(targetZoom);
      setPan({ x: clampX, y: clampY });
    }
    setNotice(
      `已预览路线「${summary.route.name}」：${summary.segmentCount} 段 · ${summary.waypointCount} 点 · ${summary.collectCount} 处拾取`,
    );
  };

  async function toggleTestRecordedRoute(summary: RecordedEggRouteSummary) {
    const route = summary.route;
    const isStoppingThis = runningTestRoute && active && testingRouteId === route.id;
    if (!isStoppingThis && active) {
      setError("已有自动化任务在运行中，请先停止后再测试路线");
      return;
    }
    setBusy(true);
    setError("");
    setNotice("");
    try {
      if (isStoppingThis && active) {
        pushLog(`正在停止路线测试：${route.name}…`, "warn");
        const row = await automationBridge.stop(active.id);
        setSessions((old) => [row, ...old.filter((r) => r.id !== row.id)]);
        setTestingRouteId(null);
        return;
      }
      focusRecordedRouteOnMap(summary);
      const request = {
        task: "route" as const,
        routeId: route.id,
        maxRounds: 1,
        level: "auto",
        freshStart: true,
        inputBackend: "foreground" as const,
        classSlots: "disabled",
      };
      pushLog(
        `启动已录蛋路线测试：${route.name}（${summary.segmentCount} 段 / ${summary.waypointCount} 点 / ${summary.collectCount} 处拾取）`,
        "info",
      );
      if (await sendSingleIfConnected({ section: "route", request })) {
        const msg = `已在后台子会话启动测试：${route.name}`;
        setNotice(msg);
        pushLog(msg, "info");
        return;
      }
      const row = await automationBridge.start(request);
      testRouteSessionIdsRef.current.add(row.id);
      setTestingRouteId(route.id);
      setSessions((old) => [row, ...old.filter((r) => r.id !== row.id)]);
    } catch (e) {
      const msg = String(e);
      setError(msg);
      pushLog(`路线测试启动失败：${msg}`, "error");
    } finally {
      setBusy(false);
    }
  }

  const resetView = useCallback(() => {
    setZoom(1);
    setPan({ x: 0, y: 0 });
  }, []);

  const handleRegionChange = (nextReg: EggRegionId) => {
    setRegion(nextReg);
    resetView();
    setHoveredNode(null);
    setHoveredBeacon(null);
  };

  // Map zoom / pan pointer handlers
  const viewSize = 8192 / zoom;
  const clampedPanX = Math.max(0, Math.min(8192 - viewSize, pan.x));
  const clampedPanY = Math.max(0, Math.min(8192 - viewSize, pan.y));

  const adjustZoom = (factor: number, anchorX = clampedPanX + viewSize / 2, anchorY = clampedPanY + viewSize / 2) => {
    setZoom((prev) => {
      const next = Math.max(1, Math.min(4.5, Number((prev * factor).toFixed(2))));
      const nextSize = 8192 / next;
      const ratio = nextSize / (8192 / prev);
      setPan((old) => ({
        x: Math.max(0, Math.min(8192 - nextSize, anchorX - (anchorX - old.x) * ratio)),
        y: Math.max(0, Math.min(8192 - nextSize, anchorY - (anchorY - old.y) * ratio)),
      }));
      return next;
    });
  };

  const handleWheel = (e: React.WheelEvent<SVGSVGElement>) => {
    e.preventDefault();
    const rect = svgRef.current?.getBoundingClientRect();
    if (!rect || rect.width <= 0 || rect.height <= 0) return;
    const rx = (e.clientX - rect.left) / rect.width;
    const ry = (e.clientY - rect.top) / rect.height;
    const ax = clampedPanX + rx * viewSize;
    const ay = clampedPanY + ry * viewSize;
    adjustZoom(e.deltaY < 0 ? 1.22 : 1 / 1.22, ax, ay);
  };

  const handlePointerDown = (e: React.PointerEvent<SVGSVGElement>) => {
    if (e.button !== 0) return;
    dragRef.current = {
      active: true,
      moved: false,
      startX: e.clientX,
      startY: e.clientY,
      origPanX: clampedPanX,
      origPanY: clampedPanY,
    };
  };

  const handlePointerMove = (e: React.PointerEvent<SVGSVGElement>) => {
    const d = dragRef.current;
    if (!d.active) return;
    const dxPx = e.clientX - d.startX;
    const dyPx = e.clientY - d.startY;
    if (Math.hypot(dxPx, dyPx) > 4) d.moved = true;
    if (!d.moved || zoom <= 1) return;
    const rect = svgRef.current?.getBoundingClientRect();
    if (!rect || rect.width <= 0) return;
    const scale = viewSize / rect.width;
    setPan({
      x: Math.max(0, Math.min(8192 - viewSize, d.origPanX - dxPx * scale)),
      y: Math.max(0, Math.min(8192 - viewSize, d.origPanY - dyPx * scale)),
    });
  };

  const handlePointerUp = () => {
    dragRef.current.active = false;
  };

  // Start / Stop Egg Hunt
  async function toggleRun() {
    if (!running && config.selectedNodes.length === 0) {
      setError("请至少勾选 1 个蛋窝节点");
      return;
    }
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const day = getGameDayBjt(Date.now());
      const picked = running
        ? []
        : JSON.parse(localStorage.getItem(`aptools_picked_eggs_v1:${uid}:${day}`) || "[]");
      const selectedRegions = Array.from(
        new Set(config.selectedNodes.map((id) => EGG_NODE_BY_ID[id]?.region).filter(Boolean)),
      );
      const mapNames = selectedRegions.map((r) => EGG_REGION_META[r as EggRegionId].label).join(" + ");
      const eggOptions = {
        uid,
        day,
        picked,
        selectedNodes: config.selectedNodes,
        regions: selectedRegions,
        mountPolicy: "current",
        skipSilentTracks: config.skipSilentTracks,
        flyoverScan: config.flyoverScan,
        mapOnly: config.mapOnly,
      };
      const request = {
        task: "eggs" as const,
        classSlots: "disabled",
        eggOptions: JSON.stringify(eggOptions),
      };
      if (!running) {
        const modeDesc = config.mapOnly
          ? "只捡地图已发现（不跑空巢）"
          : config.flyoverScan
          ? "智能扫图：有蛋才落"
          : "逐窝降落排查";
        pushLog(
          `启动智能捡蛋：${mapNames}（共 ${config.selectedNodes.length} 个蛋窝 · ${modeDesc}${config.skipSilentTracks ? " · 按足迹跳过开" : ""}）`,
          "info",
        );
        if (await sendSingleIfConnected({ section: "eggs", request })) {
          const msg = "已在后台子会话启动智能捡蛋";
          setNotice(msg);
          pushLog(msg, "info");
          return;
        }
      } else {
        pushLog("正在停止智能捡蛋…", "warn");
      }
      const row =
        running && active
          ? await automationBridge.stop(active.id)
          : await automationBridge.start({ ...request, level: "auto", inputBackend: "foreground" });
      eggSessionIdsRef.current.add(row.id);
      setSessions((old) => [row, ...old.filter((r) => r.id !== row.id)]);
    } catch (e) {
      const msg = String(e);
      setError(msg);
      pushLog(`启动失败：${msg}`, "error");
    } finally {
      setBusy(false);
    }
  }

  // Flight path segments for current region
  const pathSegments = useMemo(() => {
    const segs: { key: string; points: string; selected: boolean; active: boolean }[] = [];
    for (const node of regionNodes) {
      let origin: [number, number] | null = null;
      if (node.prev === "beacon") {
        const b = EGG_BEACON_BY_KEY[`${node.region}:${node.beacon}`];
        if (b) origin = [b.cx, b.cy];
      } else {
        const prevNode = EGG_NODE_BY_ID[node.prev];
        if (prevNode) origin = [prevNode.cx, prevNode.cy];
      }
      if (!origin) continue;
      const pts: [number, number][] = [origin, ...node.via, [node.cx, node.cy]];
      segs.push({
        key: `${node.prev}->${node.id}`,
        points: pts.map(([x, y]) => `${x},${y}`).join(" "),
        selected: selectedSet.has(node.id),
        active: liveCurrentNode === node.id,
      });
    }
    return segs;
  }, [regionNodes, selectedSet, liveCurrentNode]);

  const liveSpeed = typeof status.eggSpeed === "number" ? status.eggSpeed : null;
  const livePickedCount = typeof status.eggPicked === "number" ? status.eggPicked : pickedNodeSet.size;
  const liveDeferredCount = typeof status.eggDeferred === "number" ? status.eggDeferred : deferredNodeSet.size;
  const totalSelected = config.selectedNodes.length;
  const nodeRadius = Math.max(58, 108 / Math.sqrt(zoom));
  const beaconRadius = Math.max(76, 134 / Math.sqrt(zoom));

  return (
    <div className="flex-1 min-w-0 flex flex-col gap-4 overflow-hidden text-[var(--text-primary)]">
      {/* Header (matches MapBossPanel / SilverFarmPanel / TaskQueuePanel) */}
      <div className="shrink-0 flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-2.5">
          <Egg className="w-5 h-5 text-[var(--accent)]" />
          <h1 className="text-[20px] font-bold text-[var(--text-primary)] tracking-[-0.015em]">
            智能捡蛋
          </h1>
          <span className="h-6.5 px-2.5 rounded-md bg-[var(--bg-active)] text-[var(--accent)] text-[12.5px] font-semibold inline-flex items-center tabular">
            已选 {totalSelected}/{EGG_CATALOG_NODES.length} 点
          </span>
          {discoveredNodeSet.size > 0 && (
            <span className="h-6.5 px-2.5 rounded-md border border-blue-500/25 bg-blue-500/10 text-blue-600 dark:text-blue-400 text-[12.5px] font-semibold inline-flex items-center tabular">
              今日发现 {discoveredNodeSet.size} 处
            </span>
          )}
          <span className="h-6.5 px-2.5 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[var(--text-secondary)] text-[12.5px] font-medium inline-flex items-center gap-2 tabular">
            <span>
              已捡 <strong className="text-emerald-600 dark:text-emerald-400">{livePickedCount}</strong>
            </span>
            <span>·</span>
            <span>
              暂缓 <strong className="text-rose-500">{liveDeferredCount}</strong>
            </span>
            {liveSpeed !== null && (
              <>
                <span>·</span>
                <strong className="text-blue-600 dark:text-blue-400">{liveSpeed} m/s</strong>
              </>
            )}
          </span>
        </div>

        <button
          type="button"
          onClick={() => {
            if (runningTestRoute && active) {
              const targetSummary =
                recordedRouteSummaries.find((s) => s.route.id === testingRouteId) ?? recordedRouteSummaries[0];
              if (targetSummary) {
                void toggleTestRecordedRoute(targetSummary);
                return;
              }
            }
            void toggleRun();
          }}
          disabled={busy || (!running && !runningTestRoute && (!!active || totalSelected === 0))}
          className={`h-9 px-4 rounded-xl text-[13.5px] font-semibold inline-flex items-center gap-1.5 cursor-pointer disabled:opacity-40 transition ${
            running || runningTestRoute ? "bg-rose-600 text-white hover:bg-rose-500" : ""
          }`}
          style={
            running || runningTestRoute
              ? undefined
              : { backgroundColor: "var(--accent)", color: "var(--accent-fg)" }
          }
        >
          {running || runningTestRoute ? (
            <Square className="w-3.5 h-3.5 fill-current" />
          ) : (
            <Play className="w-3.5 h-3.5" />
          )}
          <span>
            {running
              ? "停止捡蛋"
              : runningTestRoute
                ? "停止路线测试"
                : active
                  ? "其他任务运行中"
                  : `开始捡蛋（${totalSelected} 点）`}
          </span>
        </button>
      </div>

      {/* Main Two-Column Full-Height Layout (matches MapBossPanel 7/5 split) */}
      <div className="flex-1 min-h-0 grid grid-cols-1 lg:grid-cols-12 gap-4 overflow-hidden">
        {/* Left: Interactive Map Card */}
        <section className="lg:col-span-7 min-h-0 min-w-0 az-card p-4 flex flex-col gap-3 overflow-hidden">
          {/* Map Toolbar */}
          <div className="shrink-0 flex flex-wrap items-center justify-between gap-2 pb-3 border-b border-[var(--border-subtle)]">
            <div className="flex flex-wrap items-center gap-2">
              {(["xysg", "fls"] as EggRegionId[]).map((r) => {
                const st = regionStats[r];
                const isCur = region === r;
                const allSel = st.selected === st.total && st.total > 0;
                const partialSel = st.selected > 0 && st.selected < st.total;
                return (
                  <div
                    key={r}
                    className={`h-8.5 inline-flex items-center rounded-xl border transition overflow-hidden ${
                      isCur
                        ? "border-[var(--accent)] bg-[var(--accent)] text-white"
                        : "border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[var(--text-primary)]"
                    }`}
                  >
                    <button
                      type="button"
                      disabled={running}
                      title={`勾选/取消整个${EGG_REGION_META[r].label}`}
                      onClick={() => toggleRegionNodes(r)}
                      className={`h-full px-2.5 flex items-center justify-center cursor-pointer disabled:opacity-50 ${
                        isCur ? "hover:bg-white/15" : "hover:bg-[var(--bg-panel)]"
                      }`}
                    >
                      <span
                        className={`w-4 h-4 rounded flex items-center justify-center border ${
                          allSel
                            ? isCur
                              ? "bg-white text-blue-600 border-white"
                              : "bg-[var(--accent)] text-white border-[var(--accent)]"
                            : partialSel
                            ? isCur
                              ? "bg-white/35 text-white border-white"
                              : "bg-[var(--accent)]/35 text-white border-[var(--accent)]"
                            : isCur
                            ? "border-white/75"
                            : "border-[var(--border-strong)]"
                        }`}
                      >
                        {allSel ? <Check className="w-3 h-3" /> : partialSel ? <Minus className="w-3 h-3" /> : null}
                      </span>
                    </button>
                    <button
                      type="button"
                      onClick={() => handleRegionChange(r)}
                      className="h-full inline-flex items-center gap-1.5 pr-3 pl-1 text-[13px] font-semibold cursor-pointer"
                    >
                      <span>{EGG_REGION_META[r].label}</span>
                      <span className={`tabular ${isCur ? "text-white/90" : "text-[var(--text-secondary)]"}`}>
                        {st.selected}/{st.total}
                      </span>
                      {st.discovered > 0 && (
                        <span
                          className={`rounded-md px-1.5 py-0.5 text-[11.5px] font-semibold ${
                            isCur ? "bg-white/20 text-white" : "bg-blue-500/15 text-blue-600 dark:text-blue-400"
                          }`}
                        >
                          {st.discovered} 蛋
                        </span>
                      )}
                    </button>
                  </div>
                );
              })}
            </div>

            <div className="flex items-center gap-1.5">
              <button
                type="button"
                onClick={() => setConfig((p) => ({ ...p, showPaths: !p.showPaths }))}
                title={config.showPaths ? "隐藏飞行连线" : "显示飞行连线"}
                className="h-8 px-2.5 inline-flex items-center gap-1.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[12.5px] text-[var(--text-secondary)] hover:text-[var(--text-primary)] cursor-pointer"
              >
                {config.showPaths ? <Eye className="w-3.5 h-3.5" /> : <EyeOff className="w-3.5 h-3.5" />}
                <span>连线</span>
              </button>
              <button
                type="button"
                onClick={() => void refreshMarkers()}
                disabled={loadingMarkers}
                title="刷新今日已探测到的奇波蛋标记"
                className="h-8 px-2.5 inline-flex items-center gap-1.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[12.5px] text-[var(--text-secondary)] hover:text-[var(--text-primary)] cursor-pointer disabled:opacity-50"
              >
                <RefreshCw className={`w-3.5 h-3.5 ${loadingMarkers ? "animate-spin" : ""}`} />
                <span>刷新</span>
              </button>
              <div className="h-8 inline-flex items-center rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] px-1 gap-0.5">
                <button
                  type="button"
                  onClick={() => adjustZoom(1 / 1.3)}
                  title="缩小"
                  className="w-6.5 h-6.5 rounded flex items-center justify-center text-[var(--text-secondary)] hover:text-[var(--text-primary)] cursor-pointer"
                >
                  <Minus className="w-3.5 h-3.5" />
                </button>
                <span className="min-w-[42px] text-center text-[12px] font-medium tabular text-[var(--text-secondary)]">
                  {Math.round(zoom * 100)}%
                </span>
                <button
                  type="button"
                  onClick={() => adjustZoom(1.3)}
                  title="放大"
                  className="w-6.5 h-6.5 rounded flex items-center justify-center text-[var(--text-secondary)] hover:text-[var(--text-primary)] cursor-pointer"
                >
                  <Plus className="w-3.5 h-3.5" />
                </button>
                <button
                  type="button"
                  onClick={resetView}
                  title="复位视图"
                  className="w-6.5 h-6.5 rounded flex items-center justify-center text-[var(--text-secondary)] hover:text-[var(--text-primary)] cursor-pointer"
                >
                  <RotateCcw className="w-3.5 h-3.5" />
                </button>
              </div>
            </div>
          </div>

          {/* Interactive SVG Map */}
          <div className="relative flex-1 min-h-[300px] rounded-xl border border-[var(--border-subtle)] bg-slate-900 select-none overflow-hidden">
            <svg
              ref={svgRef}
              viewBox={`${clampedPanX} ${clampedPanY} ${viewSize} ${viewSize}`}
              className={`w-full h-full ${zoom > 1 ? "cursor-grab active:cursor-grabbing" : "cursor-default"}`}
              aria-label={`${EGG_REGION_META[region].label} 蛋窝交互地图`}
              onWheel={handleWheel}
              onPointerDown={handlePointerDown}
              onPointerMove={handlePointerMove}
              onPointerUp={handlePointerUp}
              onPointerLeave={handlePointerUp}
            >
              <image
                href={EGG_REGION_META[region].mapImage}
                x="0"
                y="0"
                width="8192"
                height="8192"
                preserveAspectRatio="xMidYMid slice"
              />

              {/* Today's live discovered egg radar halos */}
              {regionMarkers.map((m) => (
                <g key={`radar-${m.id}`} pointerEvents="none">
                  <circle
                    cx={m.x}
                    cy={m.y}
                    r={180 / Math.sqrt(zoom)}
                    fill="#2563eb"
                    fillOpacity="0.22"
                    stroke="#60a5fa"
                    strokeWidth={22 / Math.sqrt(zoom)}
                    strokeDasharray={`${55 / Math.sqrt(zoom)} ${35 / Math.sqrt(zoom)}`}
                  />
                </g>
              ))}

              {/* Planned flight lines */}
              {config.showPaths &&
                pathSegments.map((seg) => (
                  <polyline
                    key={seg.key}
                    points={seg.points}
                    fill="none"
                    stroke={seg.active ? "#60a5fa" : seg.selected ? "#38bdf8" : "#94a3b8"}
                    strokeWidth={(seg.active ? 44 : seg.selected ? 26 : 16) / Math.sqrt(zoom)}
                    strokeOpacity={seg.active ? 0.95 : seg.selected ? 0.72 : 0.28}
                    strokeDasharray={seg.selected ? undefined : `${50 / Math.sqrt(zoom)} ${40 / Math.sqrt(zoom)}`}
                    strokeLinecap="round"
                    strokeLinejoin="round"
                    pointerEvents="none"
                  />
                ))}

              {/* Previewed user-recorded egg route trajectory overlay */}
              {previewedRouteSummary && previewedRouteSummary.route.region === region && (
                <g pointerEvents="none">
                  {previewedRouteSummary.polylines.map((pl) => (
                    <polyline
                      key={pl.key}
                      points={pl.points}
                      fill="none"
                      stroke={pl.isCollect ? "#f59e0b" : pl.mode === "fly" ? "#34d399" : "#22d3ee"}
                      strokeWidth={46 / Math.sqrt(zoom)}
                      strokeOpacity={0.94}
                      strokeDasharray={pl.mode === "fly" ? `${70 / Math.sqrt(zoom)} ${36 / Math.sqrt(zoom)}` : undefined}
                      strokeLinecap="round"
                      strokeLinejoin="round"
                    />
                  ))}
                  {previewedRouteSummary.collectPoints.map(([cx, cy], idx) => (
                    <circle
                      key={`rec-collect-${idx}`}
                      cx={cx}
                      cy={cy}
                      r={130 / Math.sqrt(zoom)}
                      fill="#f59e0b"
                      fillOpacity={0.28}
                      stroke="#fbbf24"
                      strokeWidth={28 / Math.sqrt(zoom)}
                    />
                  ))}
                  {previewedRouteSummary.startPoint && (
                    <circle
                      cx={previewedRouteSummary.startPoint[0]}
                      cy={previewedRouteSummary.startPoint[1]}
                      r={110 / Math.sqrt(zoom)}
                      fill="#10b981"
                      stroke="#ffffff"
                      strokeWidth={30 / Math.sqrt(zoom)}
                    />
                  )}
                </g>
              )}

              {/* Teleport beacons */}
              {regionBeacons.map((b) => {
                const cluster = regionNodes.filter((n) => n.beacon === b.id);
                const selCount = cluster.filter((n) => selectedSet.has(n.id)).length;
                const allSel = cluster.length > 0 && selCount === cluster.length;
                const partialSel = selCount > 0 && selCount < cluster.length;
                const r = beaconRadius;
                return (
                  <g
                    key={`beacon-${b.region}-${b.id}`}
                    transform={`translate(${b.cx}, ${b.cy})`}
                    className="cursor-pointer"
                    onMouseEnter={() => {
                      setHoveredBeacon(b);
                      setHoveredNode(null);
                    }}
                    onMouseLeave={() => setHoveredBeacon(null)}
                    onClick={(e) => {
                      e.stopPropagation();
                      if (dragRef.current.moved) return;
                      toggleBeaconNodes(b);
                    }}
                  >
                    <polygon
                      points={`0,${-r} ${r * 0.85},0 0,${r} ${-r * 0.85},0`}
                      fill={allSel ? "#2563eb" : partialSel ? "#3b82f6" : "#334155"}
                      stroke="#ffffff"
                      strokeWidth={24 / Math.sqrt(zoom)}
                      fillOpacity={allSel || partialSel ? 0.95 : 0.75}
                    />
                    <circle r={r * 0.28} fill="#ffffff" />
                  </g>
                );
              })}

              {/* Egg nest nodes */}
              {regionNodes.map((n) => {
                const isSelected = selectedSet.has(n.id);
                const isPicked = pickedNodeSet.has(n.id);
                const isDeferred = deferredNodeSet.has(n.id);
                const isDiscovered = discoveredNodeSet.has(n.id);
                const isActive = liveCurrentNode === n.id;
                const isHovered = hoveredNode?.id === n.id;

                const isFixed = n.eggType === "fixed";
                let fill = isFixed ? "#78350f" : "#475569";
                let stroke = isFixed ? "#fde68a" : "#cbd5e1";
                let opacity = isFixed ? 0.65 : 0.55;
                if (isActive) {
                  fill = "#2563eb";
                  stroke = "#dbeafe";
                  opacity = 1;
                } else if (isPicked) {
                  fill = "#10b981";
                  stroke = "#ecfdf5";
                  opacity = 0.96;
                } else if (isDeferred) {
                  fill = "#f43f5e";
                  stroke = "#ffe4e6";
                  opacity = 0.95;
                } else if (isDiscovered && isSelected) {
                  fill = "#2563eb";
                  stroke = "#ffffff";
                  opacity = 1;
                } else if (isDiscovered) {
                  fill = "#1d4ed8";
                  stroke = "#bfdbfe";
                  opacity = 0.85;
                } else if (isSelected) {
                  fill = isFixed ? "#f59e0b" : "#0ea5e9";
                  stroke = isFixed ? "#fef3c7" : "#ffffff";
                  opacity = 0.96;
                }

                const r = isActive || isHovered ? nodeRadius * 1.28 : nodeRadius;
                return (
                  <g
                    key={n.id}
                    transform={`translate(${n.cx}, ${n.cy})`}
                    className="cursor-pointer"
                    onMouseEnter={() => {
                      setHoveredNode(n);
                      setHoveredBeacon(null);
                    }}
                    onMouseLeave={() => setHoveredNode(null)}
                    onClick={(e) => {
                      e.stopPropagation();
                      if (dragRef.current.moved) return;
                      toggleNode(n.id);
                    }}
                  >
                    {(isActive || isDiscovered) && (
                      <circle
                        r={r * 1.6}
                        fill="none"
                        stroke={isActive ? "#60a5fa" : "#3b82f6"}
                        strokeWidth={24 / Math.sqrt(zoom)}
                        strokeOpacity={isActive ? 0.95 : 0.65}
                      />
                    )}
                    <circle
                      r={r}
                      fill={fill}
                      fillOpacity={opacity}
                      stroke={stroke}
                      strokeWidth={(isHovered ? 32 : 22) / Math.sqrt(zoom)}
                    />
                    {isPicked ? (
                      <path
                        d={`M ${-r * 0.42} 0 L ${-r * 0.1} ${r * 0.34} L ${r * 0.46} ${-r * 0.34}`}
                        fill="none"
                        stroke="#ffffff"
                        strokeWidth={24 / Math.sqrt(zoom)}
                        strokeLinecap="round"
                        strokeLinejoin="round"
                      />
                    ) : isSelected ? (
                      <circle r={r * 0.3} fill="#ffffff" />
                    ) : null}
                  </g>
                );
              })}
            </svg>

            {/* Hover Info Pill */}
            {(hoveredNode || hoveredBeacon) && (
              <div className="pointer-events-none absolute left-3 top-3 max-w-[320px] rounded-xl border border-white/15 bg-slate-950/90 backdrop-blur-md px-3.5 py-2.5 text-[13px] text-slate-100 shadow-lg space-y-1">
                {hoveredNode ? (
                  <>
                    <div className="flex items-center gap-2 font-semibold">
                      <span>#{hoveredNode.seq} · {hoveredNode.label}</span>
                      {TERRAIN_LABEL[hoveredNode.terrain] && (
                        <span className="rounded bg-white/15 px-1.5 py-0.5 text-[11.5px]">
                          {TERRAIN_LABEL[hoveredNode.terrain]}
                        </span>
                      )}
                      <span
                        className={`ml-auto text-[12px] ${
                          pickedNodeSet.has(hoveredNode.id)
                            ? "text-emerald-400"
                            : selectedSet.has(hoveredNode.id)
                            ? "text-sky-400"
                            : "text-slate-400"
                        }`}
                      >
                        {pickedNodeSet.has(hoveredNode.id)
                          ? "今日已捡"
                          : liveCurrentNode === hoveredNode.id
                          ? "正在执行"
                          : discoveredNodeSet.has(hoveredNode.id)
                          ? "今日已发现"
                          : selectedSet.has(hoveredNode.id)
                          ? "已勾选"
                          : "未勾选"}
                      </span>
                    </div>
                    <div className="text-[12.5px] text-slate-300">{hoveredNode.route}</div>
                    <div className="text-[12px] text-slate-400">信标：{hoveredNode.beaconName}</div>
                  </>
                ) : hoveredBeacon ? (
                  <>
                    <div className="font-semibold text-sky-300">传送锚点 · {hoveredBeacon.name}</div>
                    <div className="text-[12.5px] text-slate-300">
                      {regionNodes.filter((n) => n.beacon === hoveredBeacon.id).length} 个蛋窝
                    </div>
                  </>
                ) : null}
              </div>
            )}
          </div>

          {/* Map Legend Footer */}
          <div className="shrink-0 flex flex-wrap items-center justify-between gap-2 text-[12.5px] text-[var(--text-secondary)]">
            <div className="flex flex-wrap items-center gap-3.5">
              <span className="inline-flex items-center gap-1.5">
                <i className="w-2.5 h-2.5 rounded-full bg-sky-500 inline-block" /> 随机/普通蛋
              </span>
              <span className="inline-flex items-center gap-1.5">
                <i className="w-2.5 h-2.5 rounded-full bg-amber-500 inline-block" /> 固定奇波蛋 ({FIXED_EGG_NODES.length})
              </span>
              <span className="inline-flex items-center gap-1.5">
                <i className="w-2.5 h-2.5 rounded-full bg-blue-600 inline-block" /> 今日发现 / 正在飞
              </span>
              <span className="inline-flex items-center gap-1.5">
                <i className="w-2.5 h-2.5 rounded-full bg-emerald-500 inline-block" /> 今日已捡
              </span>
              <span className="inline-flex items-center gap-1.5">
                <i className="w-2.5 h-2.5 rounded-full bg-rose-500 inline-block" /> 暂缓
              </span>
              <span className="inline-flex items-center gap-1.5">
                <i className="w-2.5 h-2.5 rotate-45 bg-blue-600 inline-block" /> 信标
              </span>
            </div>
            <span className="text-[12.5px] text-[var(--text-muted)] truncate">
              {notice || String(status.eggMessage ?? (running ? "正在运行…" : "等待启动"))}
            </span>
          </div>
        </section>

        {/* Right: Node Picker / Recorded Egg Routes + Live Run Log */}
        <div className="lg:col-span-5 min-w-0 min-h-0 flex flex-col gap-3 overflow-hidden">
          {/* Card 1: Route & Node Selector */}
          <section className="flex-1 min-h-0 az-card p-4 flex flex-col gap-3 overflow-hidden">
            <div className="shrink-0 flex items-center justify-between gap-2 pb-2.5 border-b border-[var(--border-subtle)]">
              <div className="inline-flex items-center rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] p-0.5 gap-0.5">
                <button
                  type="button"
                  onClick={() => setRightTab("nodes")}
                  className={`h-7.5 px-2.5 rounded-lg text-[13px] font-semibold inline-flex items-center gap-1.5 cursor-pointer transition ${
                    rightTab === "nodes"
                      ? "bg-[var(--accent)] text-white shadow-xs"
                      : "text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
                  }`}
                >
                  <MapPin className="w-3.5 h-3.5" />
                  <span>蛋窝节点</span>
                  <span className={`text-[11.5px] tabular ${rightTab === "nodes" ? "text-white/85" : "text-[var(--text-muted)]"}`}>
                    {regionStats[region].selected}/{regionStats[region].total}
                  </span>
                </button>
                <button
                  type="button"
                  onClick={() => setRightTab("recorded")}
                  className={`h-7.5 px-2.5 rounded-lg text-[13px] font-semibold inline-flex items-center gap-1.5 cursor-pointer transition ${
                    rightTab === "recorded"
                      ? "bg-[var(--accent)] text-white shadow-xs"
                      : "text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
                  }`}
                >
                  <Route className="w-3.5 h-3.5" />
                  <span>已录蛋路线</span>
                  <span
                    className={`rounded-md px-1.5 py-0.2 text-[11.5px] tabular ${
                      rightTab === "recorded"
                        ? "bg-white/20 text-white"
                        : recordedRouteSummaries.length > 0
                          ? "bg-emerald-500/15 text-emerald-600 dark:text-emerald-400"
                          : "bg-[var(--bg-panel)] text-[var(--text-muted)]"
                    }`}
                  >
                    {recordedRouteSummaries.length}
                  </span>
                </button>
              </div>
              {rightTab === "recorded" ? (
                <button
                  type="button"
                  onClick={() => void refreshRecordedRoutes()}
                  disabled={loadingRecordedRoutes}
                  title="刷新我录制的奇波蛋路线"
                  className="h-7.5 px-2 inline-flex items-center gap-1 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[12px] text-[var(--text-secondary)] hover:text-[var(--text-primary)] cursor-pointer disabled:opacity-50"
                >
                  <RefreshCw className={`w-3.5 h-3.5 ${loadingRecordedRoutes ? "animate-spin" : ""}`} />
                  <span>刷新</span>
                </button>
              ) : (
                <span className="text-[12.5px] font-semibold text-[var(--text-secondary)] truncate">
                  {EGG_REGION_META[region].label}
                </span>
              )}
            </div>

            {rightTab === "recorded" ? (
              <div className="flex-1 min-h-0 flex flex-col gap-2.5 overflow-hidden">
                <div className="shrink-0 flex items-center justify-between gap-2 text-[12px] text-[var(--text-secondary)]">
                  <span>点击路线可在左图预览轨迹（绿虚线=飞行 / 青线=步行 / 黄圈=拾取点），点右侧按钮可直接实机跑 1 轮测试。</span>
                  {previewRouteId && (
                    <button
                      type="button"
                      onClick={() => setPreviewRouteId(null)}
                      className="shrink-0 text-[12px] text-[var(--text-muted)] hover:text-[var(--text-primary)] cursor-pointer"
                    >
                      清除预览
                    </button>
                  )}
                </div>

                {recordedRouteSummaries.length === 0 ? (
                  <div className="flex-1 rounded-xl border border-dashed border-[var(--border-subtle)] bg-[var(--bg-elevated)]/60 p-6 flex flex-col items-center justify-center text-center gap-2 text-[13px] text-[var(--text-muted)]">
                    <Route className="w-7 h-7 opacity-45" />
                    <div>还没有找到已录制的奇波蛋路线</div>
                    <div className="text-[12px]">
                      在「自动化 → 路线编辑 → 奇波蛋」录制保存后，点击上方刷新即可在此直接预览与测试。
                    </div>
                  </div>
                ) : (
                  <div className="flex-1 min-h-0 overflow-y-auto space-y-2 pr-1">
                    {recordedRouteSummaries.map((summary) => {
                      const r = summary.route;
                      const isPreview = previewRouteId === r.id;
                      const isTestingThis = runningTestRoute && testingRouteId === r.id;
                      const regionLabel =
                        r.region === "xysg"
                          ? "新芽山谷"
                          : r.region === "fls"
                            ? "弗利斯城邦"
                            : r.region;
                      const modeText = summary.modes
                        .map((m) => (m === "fly" ? "飞行" : m === "mount" ? "骑乘" : "步行"))
                        .join(" + ");

                      return (
                        <div
                          key={r.id}
                          onClick={() => focusRecordedRouteOnMap(summary)}
                          className={`rounded-xl border p-3 transition cursor-pointer ${
                            isTestingThis
                              ? "border-emerald-500/60 bg-emerald-500/10"
                              : isPreview
                                ? "border-[var(--accent)] bg-[var(--bg-active)]/55"
                                : "border-[var(--border-subtle)] bg-[var(--bg-elevated)] hover:border-[var(--border-strong)]"
                          }`}
                        >
                          <div className="flex items-start justify-between gap-2">
                            <div className="min-w-0 space-y-1">
                              <div className="flex flex-wrap items-center gap-1.5">
                                <span className="text-[13.5px] font-semibold text-[var(--text-primary)] truncate">
                                  {r.name}
                                </span>
                                <span className="rounded bg-[var(--bg-panel)] border border-[var(--border-subtle)] px-1.5 py-0.5 text-[11px] text-[var(--text-secondary)]">
                                  {regionLabel}
                                </span>
                                {isPreview && (
                                  <span className="rounded bg-emerald-500/15 px-1.5 py-0.5 text-[11px] font-semibold text-emerald-600 dark:text-emerald-400">
                                    预览中
                                  </span>
                                )}
                              </div>
                              <div className="flex flex-wrap items-center gap-2 text-[12px] text-[var(--text-secondary)] tabular">
                                <span>{summary.segmentCount} 段</span>
                                <span>·</span>
                                <span>{summary.waypointCount} 点</span>
                                <span>·</span>
                                <span className="text-amber-600 dark:text-amber-400 font-medium">
                                  {summary.collectCount} 处拾取
                                </span>
                                <span>·</span>
                                <span>{modeText}</span>
                              </div>
                              <div className="text-[11.5px] text-[var(--text-muted)] font-mono truncate">
                                ID: {r.id}
                                {summary.teleportCount > 0
                                  ? ` · 含 ${summary.teleportCount} 处传送`
                                  : " · 未绑起点传送（当前位/自动就近）"}
                              </div>
                            </div>

                            <div className="shrink-0 flex items-center gap-1.5">
                              <button
                                type="button"
                                onClick={(e) => {
                                  e.stopPropagation();
                                  focusRecordedRouteOnMap(summary);
                                }}
                                title="在左图定位并预览路线"
                                className="h-8 w-8 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-panel)] flex items-center justify-center text-[var(--text-secondary)] hover:text-[var(--accent)] cursor-pointer"
                              >
                                <Crosshair className="w-3.5 h-3.5" />
                              </button>
                              <button
                                type="button"
                                disabled={busy || (!isTestingThis && Boolean(active))}
                                onClick={(e) => {
                                  e.stopPropagation();
                                  void toggleTestRecordedRoute(summary);
                                }}
                                className={`h-8 px-3 rounded-lg text-[12.5px] font-semibold inline-flex items-center gap-1.5 cursor-pointer transition disabled:opacity-40 ${
                                  isTestingThis
                                    ? "bg-rose-600 text-white hover:bg-rose-500"
                                    : "bg-[var(--accent)] text-white hover:opacity-90"
                                }`}
                              >
                                {isTestingThis ? (
                                  <>
                                    <Square className="w-3 h-3 fill-current" />
                                    <span>停止</span>
                                  </>
                                ) : (
                                  <>
                                    <Play className="w-3 h-3 fill-current" />
                                    <span>一键测试</span>
                                  </>
                                )}
                              </button>
                            </div>
                          </div>
                        </div>
                      );
                    })}
                  </div>
                )}
              </div>
            ) : (
              <>

            {/* Quick selection actions */}
            <div className="shrink-0 flex flex-wrap gap-1.5">
              <button
                type="button"
                disabled={running}
                onClick={toggleIncludeFixedEggs}
                title="切换是否拾取固定品种的奇波蛋（如火花雀、小浮蝶、柔风鹰等共 17 处）"
                className={`h-7.5 px-2.5 inline-flex items-center gap-1.5 rounded-lg border text-[12.5px] font-semibold cursor-pointer transition disabled:opacity-40 ${
                  config.includeFixedEggs
                    ? "border-amber-500/50 bg-amber-500/15 text-amber-700 dark:text-amber-300 hover:bg-amber-500/25"
                    : "border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[var(--text-muted)] hover:text-[var(--text-primary)]"
                }`}
              >
                <span className={`w-2 h-2 rounded-full ${config.includeFixedEggs ? "bg-amber-500" : "bg-slate-400"}`} />
                <span>
                  固定奇波蛋：{config.includeFixedEggs ? `捡 (${fixedSelectedCount}/${FIXED_EGG_NODES.length})` : "不捡"}
                </span>
              </button>
              <button
                type="button"
                disabled={running}
                onClick={toggleMapOnly}
                title="严格只去捡地图上已经显示出蛋图标的窝点，完全跳过所有未发现蛋图标的空窝"
                className={`h-7.5 px-2.5 inline-flex items-center gap-1.5 rounded-lg border text-[12.5px] font-semibold cursor-pointer transition disabled:opacity-40 ${
                  config.mapOnly
                    ? "border-blue-500/60 bg-blue-500/20 text-blue-700 dark:text-blue-300 hover:bg-blue-500/30"
                    : "border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[var(--text-muted)] hover:text-[var(--text-primary)]"
                }`}
              >
                <span className={`w-2 h-2 rounded-full ${config.mapOnly ? "bg-blue-500" : "bg-slate-400"}`} />
                <span>只捡地图已发现 ({discoveredNodeSet.size})</span>
              </button>
              <button
                type="button"
                disabled={running}
                onClick={toggleFlyoverScan}
                title={
                  config.flyoverScan
                    ? "默认开启：按最优路线高空巡航扫图，小地图/地图关联到蛋图标才降落微调拾取，空巢不停留直接飞过"
                    : "关闭扫图模式：逐个蛋窝降落并排查地面交互"
                }
                className={`h-7.5 px-2.5 inline-flex items-center gap-1.5 rounded-lg border text-[12.5px] font-semibold cursor-pointer transition disabled:opacity-40 ${
                  !config.mapOnly && config.flyoverScan
                    ? "border-violet-500/50 bg-violet-500/15 text-violet-700 dark:text-violet-300 hover:bg-violet-500/25"
                    : "border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[var(--text-muted)] hover:text-[var(--text-primary)]"
                }`}
              >
                <span className={`w-2 h-2 rounded-full ${!config.mapOnly && config.flyoverScan ? "bg-violet-500" : "bg-slate-400"}`} />
                <span>{config.flyoverScan ? "智能扫图：有蛋才落" : "逐窝降落排查"}</span>
              </button>
              <button
                type="button"
                disabled={running}
                onClick={toggleSkipSilentTracks}
                title={
                  config.skipSilentTracks
                    ? "当前开启：今日刷 Boss/刷闪/录制飞过 80m 内的蛋窝会自动跳过。点击改为全检已选点"
                    : "当前关闭（推荐）：逐个巡检所有已勾选蛋窝，仅跳过今日已捡/已确认空的蛋窝，不会被刷 Boss 或录制的足迹误跳过"
                }
                className={`h-7.5 px-2.5 inline-flex items-center gap-1.5 rounded-lg border text-[12.5px] font-semibold cursor-pointer transition disabled:opacity-40 ${
                  config.skipSilentTracks
                    ? "border-sky-500/50 bg-sky-500/15 text-sky-700 dark:text-sky-300 hover:bg-sky-500/25"
                    : "border-emerald-500/40 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300 hover:bg-emerald-500/20"
                }`}
              >
                <span className={`w-2 h-2 rounded-full ${config.skipSilentTracks ? "bg-sky-500" : "bg-emerald-500"}`} />
                <span>{config.skipSilentTracks ? "按足迹跳过：开" : "按足迹跳过：关"}</span>
              </button>
              <button
                type="button"
                disabled={running}
                onClick={() => selectRegionOnly("xysg")}
                className="h-7.5 px-2.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[12.5px] text-[var(--text-secondary)] hover:text-[var(--text-primary)] hover:border-[var(--accent)] cursor-pointer disabled:opacity-40"
              >
                只选新芽山谷
              </button>
              <button
                type="button"
                disabled={running}
                onClick={() => selectRegionOnly("fls")}
                className="h-7.5 px-2.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[12.5px] text-[var(--text-secondary)] hover:text-[var(--text-primary)] hover:border-[var(--accent)] cursor-pointer disabled:opacity-40"
              >
                只选弗利斯城邦
              </button>
              <button
                type="button"
                disabled={running}
                onClick={selectAllMaps}
                className="h-7.5 px-2.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[12.5px] text-[var(--text-secondary)] hover:text-[var(--text-primary)] hover:border-[var(--accent)] cursor-pointer disabled:opacity-40"
              >
                全选两张图
              </button>
              <button
                type="button"
                disabled={running}
                onClick={clearAllNodes}
                className="h-7.5 px-2.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[12.5px] text-[var(--text-secondary)] hover:text-[var(--danger)] cursor-pointer disabled:opacity-40"
              >
                清空
              </button>
              <button
                type="button"
                disabled={running}
                onClick={selectOnlyDiscovered}
                className={`h-7.5 px-2.5 inline-flex items-center gap-1 rounded-lg border text-[12.5px] font-medium cursor-pointer disabled:opacity-40 ${
                  discoveredNodeSet.size > 0
                    ? "border-blue-500/35 bg-blue-500/12 text-blue-600 dark:text-blue-400 hover:bg-blue-500/20"
                    : "border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[var(--text-secondary)]"
                }`}
              >
                <Sparkles className="w-3.5 h-3.5" />
                <span>仅选今日发现 ({discoveredNodeSet.size})</span>
              </button>
              {(pickedNodeSet.size > 0 || emptyNodeSet.size > 0) && (
                <button
                  type="button"
                  disabled={running}
                  onClick={uncheckPicked}
                  className="h-7.5 px-2.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[12.5px] text-[var(--text-secondary)] hover:text-emerald-600 cursor-pointer disabled:opacity-40"
                >
                  跳过已捡/空窝
                </button>
              )}
            </div>

            {/* Search filter */}
            <div className="shrink-0 relative">
              <Search className="w-4 h-4 text-[var(--text-muted)] absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none" />
              <input
                type="text"
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
                placeholder="搜路线名、传送锚点、编号或固定奇波名（如 火花雀）..."
                className="w-full h-9 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] pl-9 pr-3 text-[13px] text-[var(--text-primary)] placeholder:text-[var(--text-muted)] outline-none focus:border-[var(--accent)]"
              />
            </div>

            {/* Grouped Route List */}
            <div className="flex-1 min-h-0 overflow-y-auto space-y-2 pr-1">
              {filteredGroups.map((g) => {
                const nodeIds = g.nodes.map((n) => n.id);
                const selCount = nodeIds.filter((id) => selectedSet.has(id)).length;
                const discCount = nodeIds.filter((id) => discoveredNodeSet.has(id)).length;
                const allSel = selCount === nodeIds.length;
                const partialSel = selCount > 0 && selCount < nodeIds.length;
                const isOpen = !!expandedGroups[g.key];

                return (
                  <div
                    key={g.key}
                    className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] overflow-hidden"
                  >
                    <div className="flex items-center gap-2.5 px-3 py-2.5">
                      <button
                        type="button"
                        disabled={running}
                        onClick={() => toggleGroup(nodeIds)}
                        aria-label={`勾选 ${g.route}`}
                        className={`w-4.5 h-4.5 rounded-md flex items-center justify-center border shrink-0 cursor-pointer transition disabled:opacity-50 ${
                          allSel
                            ? "bg-[var(--accent)] border-[var(--accent)] text-white"
                            : partialSel
                            ? "bg-[var(--accent)]/35 border-[var(--accent)] text-white"
                            : "border-[var(--border-strong)] bg-[var(--bg-panel)]"
                        }`}
                      >
                        {allSel ? <Check className="w-3 h-3" /> : partialSel ? <Minus className="w-3 h-3" /> : null}
                      </button>

                      <button
                        type="button"
                        onClick={() => setExpandedGroups((p) => ({ ...p, [g.key]: !p[g.key] }))}
                        className="flex-1 min-w-0 flex items-center justify-between gap-2 text-left cursor-pointer"
                      >
                        <div className="min-w-0">
                          <div className="text-[13.5px] font-semibold text-[var(--text-primary)] truncate">
                            {g.route}
                          </div>
                          <div className="text-[12px] text-[var(--text-secondary)] truncate">
                            锚点：{g.beaconName}
                          </div>
                        </div>
                        <div className="flex items-center gap-2 shrink-0">
                          {discCount > 0 && (
                            <span className="rounded-md bg-blue-500/15 px-2 py-0.5 text-[12px] text-blue-600 dark:text-blue-400 font-semibold">
                              {discCount} 蛋
                            </span>
                          )}
                          <span className="text-[12.5px] font-medium tabular text-[var(--text-secondary)]">
                            {selCount}/{nodeIds.length}
                          </span>
                          {isOpen ? (
                            <ChevronDown className="w-4 h-4 text-[var(--text-secondary)]" />
                          ) : (
                            <ChevronRight className="w-4 h-4 text-[var(--text-secondary)]" />
                          )}
                        </div>
                      </button>
                    </div>

                    {isOpen && (
                      <div className="border-t border-[var(--border-subtle)] px-3 py-2 space-y-1.5 bg-[var(--bg-panel)]">
                        {g.nodes.map((node) => {
                          const checked = selectedSet.has(node.id);
                          const isPicked = pickedNodeSet.has(node.id);
                          const isDisc = discoveredNodeSet.has(node.id);
                          return (
                            <div
                              key={node.id}
                              className="flex items-center justify-between gap-2 py-1 text-[13px]"
                            >
                              <button
                                type="button"
                                disabled={running}
                                onClick={() => toggleNode(node.id)}
                                className="flex items-center gap-2 min-w-0 cursor-pointer disabled:opacity-50"
                              >
                                <span
                                  className={`w-4 h-4 rounded flex items-center justify-center border shrink-0 ${
                                    checked
                                      ? node.eggType === "fixed"
                                        ? "bg-amber-500 border-amber-500 text-white"
                                        : "bg-sky-500 border-sky-500 text-white"
                                      : "border-[var(--border-strong)] bg-[var(--bg-elevated)]"
                                  }`}
                                >
                                  {checked && <Check className="w-3 h-3" />}
                                </span>
                                <span className="font-mono text-[12.5px] text-[var(--text-primary)] shrink-0">#{node.seq}</span>
                                {node.eggType === "fixed" ? (
                                  <span className="rounded bg-amber-500/15 border border-amber-500/35 px-1.5 py-0.5 text-[11px] font-semibold text-amber-700 dark:text-amber-300 truncate">
                                    固定·{node.kiboName || "奇波"}
                                  </span>
                                ) : node.eggType === "normal" ? (
                                  <span className="rounded bg-slate-500/15 px-1.5 py-0.5 text-[11px] text-[var(--text-secondary)] shrink-0">
                                    普通
                                  </span>
                                ) : null}
                                {TERRAIN_LABEL[node.terrain] && (
                                  <span className="rounded bg-[var(--bg-elevated)] px-1.5 py-0.5 text-[11.5px] text-[var(--text-secondary)] shrink-0">
                                    {TERRAIN_LABEL[node.terrain]}
                                  </span>
                                )}
                                {isPicked && (
                                  <span className="inline-flex items-center gap-0.5 rounded bg-emerald-500/15 border border-emerald-500/35 px-1.5 py-0.5 text-[11.5px] text-emerald-600 dark:text-emerald-400 font-semibold shrink-0">
                                    <Check className="w-3 h-3" />
                                    已捡
                                  </span>
                                )}
                                {!isPicked && isDisc && (
                                  <span className="text-[12px] text-blue-600 dark:text-blue-400 font-semibold">
                                    发现蛋
                                  </span>
                                )}
                              </button>
                              <button
                                type="button"
                                onClick={() => focusNodeOnMap(node)}
                                title="在地图上定位该蛋窝"
                                className="p-1.5 rounded-lg hover:bg-[var(--bg-elevated)] text-[var(--text-secondary)] hover:text-[var(--accent)] cursor-pointer"
                              >
                                <Crosshair className="w-4 h-4" />
                              </button>
                            </div>
                          );
                        })}
                      </div>
                    )}
                  </div>
                );
              })}
            </div>
              </>
            )}
          </section>

          {/* Card 2: Live Run Log */}
          <section className="shrink-0 h-[230px] az-card p-4 flex flex-col gap-2.5 overflow-hidden">
            <div className="shrink-0 flex items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <Terminal className="w-4 h-4 text-[var(--accent)]" />
                <h3 className="text-[15px] font-bold text-[var(--text-primary)]">运行日志</h3>
                <span className="text-[12.5px] text-[var(--text-secondary)] tabular">({logs.length})</span>
              </div>
              <button
                type="button"
                onClick={clearLogs}
                disabled={logs.length === 0}
                className="h-7 px-2.5 inline-flex items-center gap-1 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[12px] text-[var(--text-secondary)] hover:text-[var(--text-primary)] cursor-pointer disabled:opacity-40"
              >
                <Trash2 className="w-3.5 h-3.5" />
                <span>清空</span>
              </button>
            </div>

            <div
              ref={logBoxRef}
              className="flex-1 min-h-0 overflow-y-auto rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] p-3 font-mono text-[12.5px] leading-5 space-y-1"
            >
              {logs.length === 0 ? (
                <div className="h-full flex items-center justify-center text-[var(--text-muted)] font-sans text-[13px]">
                  等待启动
                </div>
              ) : (
                logs.map((entry) => (
                  <div
                    key={entry.id}
                    className={
                      entry.level === "error"
                        ? "text-rose-500"
                        : entry.level === "warn"
                        ? "text-amber-600 dark:text-amber-400"
                        : "text-[var(--text-primary)]"
                    }
                  >
                    <span className="text-[var(--text-muted)] mr-1.5">[{entry.time}]</span>
                    <span>{entry.text}</span>
                  </div>
                ))
              )}
            </div>

            {(error || current?.error) && (
              <p role="alert" className="shrink-0 text-[12.5px] text-rose-500 truncate">
                {error || current?.error}
              </p>
            )}
          </section>
        </div>
      </div>
    </div>
  );
}
