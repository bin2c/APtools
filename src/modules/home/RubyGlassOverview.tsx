import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type CSSProperties,
  type PointerEvent as ReactPointerEvent,
} from "react";
import {
  BookOpen,
  CalendarDays,
  Cloud,
  Database,
  Gauge,
  GripVertical,
  Info,
  LayoutGrid,
  Leaf,
  Map as MapIcon,
  Monitor,
  PencilRuler,
  Play,
  RefreshCw,
  RotateCcw,
  ScrollText,
  Settings,
  Sparkles,
  Sword,
  Users,
  type LucideIcon,
} from "lucide-react";
import type { AutoTaskSectionId } from "@/stores/useAppStore";
import { FEATURE_FLAGS } from "@/config/featureFlags";
import type { NavModuleId } from "@/types/app";
import { GameHealth } from "./GameHealth";

interface OverviewFeatureTile {
  key: string;
  title: string;
  desc?: string;
  image?: string;
  icon?: LucideIcon;
  accentHex: string;
  borderRgba: string;
  glowRgba: string;
  action:
    | { kind: "autotask"; section: AutoTaskSectionId }
    | { kind: "module"; module: NavModuleId };
}

type TileGroupId = "auto" | "tools";

interface TileGroupOrder {
  auto: string[];
  tools: string[];
}

const TILE_GROUPS_STORAGE_KEY = "aptools.home.tileGroups.v2";

const DEFAULT_AUTO_KEYS: readonly string[] = [
  "route",
  ...(FEATURE_FLAGS.enableAutoEggHunt ? ["eggs"] : []),
  ...(FEATURE_FLAGS.enableFullMapKiboSurvey ? ["survey"] : []),
  "chest",
  "boss",
  "shiny",
  "dispatch",
  "silver",
  "queue",
  "combat",
  "child_session",
  "cloud_player",
];

const DEFAULT_TOOL_KEYS: readonly string[] = [
  "encyclopedia",
  "route_editor",
  "kibo",
  "character",
  "equipment",
  "gacha",
  "gamedata",
  "optimizer",
  "settings",
  "about",
];

const DEFAULT_OVERVIEW_TILES: readonly OverviewFeatureTile[] = [
  {
    key: "route",
    title: "自动跑图",
    image: "/home-ruby/route.png?v=17",
    accentHex: "#2563eb",
    borderRgba: "rgba(37, 99, 235, 0.34)",
    glowRgba: "rgba(59, 130, 246, 0.30)",
    action: { kind: "autotask", section: "route" },
  },
  {
    key: "eggs",
    title: "自动捡蛋",
    image: "/home-ruby/eggs.png?v=17",
    accentHex: "#ea580c",
    borderRgba: "rgba(234, 88, 12, 0.34)",
    glowRgba: "rgba(249, 115, 22, 0.30)",
    action: { kind: "autotask", section: "eggs" },
  },
  {
    key: "survey",
    title: "一键探测全图奇波",
    image: "/home-ruby/survey.png?v=17",
    accentHex: "#7c3aed",
    borderRgba: "rgba(124, 58, 237, 0.35)",
    glowRgba: "rgba(139, 92, 246, 0.30)",
    action: { kind: "autotask", section: "survey" },
  },
  {
    key: "chest",
    title: "自动每日随机宝箱",
    image: "/home-ruby/chest.png?v=17",
    accentHex: "#d97706",
    borderRgba: "rgba(217, 119, 6, 0.36)",
    glowRgba: "rgba(245, 158, 11, 0.30)",
    action: { kind: "autotask", section: "chest" },
  },
  {
    key: "boss",
    title: "刷地图 Boss",
    image: "/home-ruby/boss.png?v=17",
    accentHex: "#0891b2",
    borderRgba: "rgba(8, 145, 178, 0.36)",
    glowRgba: "rgba(6, 182, 212, 0.30)",
    action: { kind: "autotask", section: "boss" },
  },
  {
    key: "shiny",
    title: "自动刷闪",
    desc: "支持出闪不停的清怪模式",
    image: "/home-ruby/shiny.png?v=17",
    accentHex: "#db2777",
    borderRgba: "rgba(219, 39, 119, 0.36)",
    glowRgba: "rgba(236, 72, 153, 0.30)",
    action: { kind: "autotask", section: "shiny" },
  },
  {
    key: "dispatch",
    title: "自动选出最优家园奇波",
    desc: "进入家园中枢开启任务",
    image: "/home-ruby/dispatch.png?v=17",
    accentHex: "#059669",
    borderRgba: "rgba(5, 150, 105, 0.36)",
    glowRgba: "rgba(16, 185, 129, 0.30)",
    action: { kind: "autotask", section: "dispatch" },
  },
  {
    key: "silver",
    title: "刷奇波技能图鉴",
    desc: "在日度尘影·汐变寰影III中快速使用奇波技能完成图鉴任务",
    image: "/home-ruby/silver.png?v=17",
    accentHex: "#16a34a",
    borderRgba: "rgba(22, 163, 74, 0.34)",
    glowRgba: "rgba(34, 197, 94, 0.30)",
    action: { kind: "autotask", section: "silver" },
  },
  {
    key: "queue",
    title: "自动任务队列",
    image: "/home-ruby/queue.png?v=17",
    accentHex: "#4f46e5",
    borderRgba: "rgba(79, 70, 229, 0.36)",
    glowRgba: "rgba(99, 102, 241, 0.30)",
    action: { kind: "autotask", section: "queue" },
  },
  {
    key: "combat",
    title: "自动战斗设置",
    image: "/home-ruby/combat.png?v=17",
    accentHex: "#e11d48",
    borderRgba: "rgba(225, 29, 72, 0.36)",
    glowRgba: "rgba(244, 63, 94, 0.30)",
    action: { kind: "autotask", section: "combat" },
  },
  {
    key: "child_session",
    title: "后台启动",
    image: "/home-ruby/child_session.png?v=17",
    icon: Monitor,
    accentHex: "#0284c7",
    borderRgba: "rgba(2, 132, 199, 0.36)",
    glowRgba: "rgba(14, 165, 233, 0.28)",
    action: { kind: "module", module: "child_session" },
  },
  {
    key: "cloud_player",
    title: "云游戏启动",
    image: "/home-ruby/cloud_player.png?v=17",
    icon: Cloud,
    accentHex: "#6366f1",
    borderRgba: "rgba(99, 102, 241, 0.36)",
    glowRgba: "rgba(129, 140, 248, 0.28)",
    action: { kind: "module", module: "cloud_player" },
  },
  {
    key: "encyclopedia",
    title: "万物图鉴",
    image: "/home-ruby/encyclopedia.png?v=18",
    icon: Leaf,
    accentHex: "#10b981",
    borderRgba: "rgba(16, 185, 129, 0.36)",
    glowRgba: "rgba(16, 185, 129, 0.28)",
    action: { kind: "module", module: "encyclopedia" },
  },
  {
    key: "route_editor",
    title: "路线编辑",
    image: "/home-ruby/route_editor.png?v=17",
    icon: PencilRuler,
    accentHex: "#2563eb",
    borderRgba: "rgba(37, 99, 235, 0.34)",
    glowRgba: "rgba(59, 130, 246, 0.26)",
    action: { kind: "module", module: "route_editor" },
  },
  {
    key: "kibo",
    title: "奇波图鉴",
    image: "/home-ruby/kibo.png?v=17",
    icon: BookOpen,
    accentHex: "#7c3aed",
    borderRgba: "rgba(124, 58, 237, 0.34)",
    glowRgba: "rgba(139, 92, 246, 0.26)",
    action: { kind: "module", module: "kibo" },
  },
  {
    key: "character",
    title: "角色养成",
    image: "/home-ruby/character.png?v=17",
    icon: Users,
    accentHex: "#db2777",
    borderRgba: "rgba(219, 39, 119, 0.34)",
    glowRgba: "rgba(236, 72, 153, 0.26)",
    action: { kind: "module", module: "character" },
  },
  {
    key: "equipment",
    title: "装备图鉴",
    image: "/home-ruby/equipment.png?v=17",
    icon: Sword,
    accentHex: "#d97706",
    borderRgba: "rgba(217, 119, 6, 0.34)",
    glowRgba: "rgba(245, 158, 11, 0.26)",
    action: { kind: "module", module: "equipment" },
  },
  {
    key: "gacha",
    title: "抽卡分析",
    image: "/home-ruby/gacha.png?v=17",
    icon: Sparkles,
    accentHex: "#ca8a04",
    borderRgba: "rgba(202, 138, 4, 0.34)",
    glowRgba: "rgba(234, 179, 8, 0.26)",
    action: { kind: "module", module: "gacha" },
  },
  {
    key: "gamedata",
    title: "游戏数据",
    image: "/home-ruby/gamedata.png?v=17",
    icon: Database,
    accentHex: "#0891b2",
    borderRgba: "rgba(8, 145, 178, 0.34)",
    glowRgba: "rgba(6, 182, 212, 0.26)",
    action: { kind: "module", module: "gamedata" },
  },
  {
    key: "optimizer",
    title: "卡顿优化",
    image: "/home-ruby/optimizer.png?v=17",
    icon: Gauge,
    accentHex: "#059669",
    borderRgba: "rgba(5, 150, 105, 0.34)",
    glowRgba: "rgba(16, 185, 129, 0.26)",
    action: { kind: "module", module: "optimizer" },
  },
  {
    key: "settings",
    title: "软件设置",
    image: "/home-ruby/settings.png?v=17",
    icon: Settings,
    accentHex: "#475569",
    borderRgba: "rgba(100, 116, 139, 0.36)",
    glowRgba: "rgba(148, 163, 184, 0.26)",
    action: { kind: "module", module: "settings" },
  },
  {
    key: "about",
    title: "关于与更新",
    image: "/home-ruby/about.png?v=17",
    icon: Info,
    accentHex: "#64748b",
    borderRgba: "rgba(100, 116, 139, 0.34)",
    glowRgba: "rgba(148, 163, 184, 0.24)",
    action: { kind: "module", module: "about" },
  },
];

const ALL_VALID_KEYS = new Set(
  DEFAULT_OVERVIEW_TILES.filter((t) => {
    if (t.key === "eggs" && !FEATURE_FLAGS.enableAutoEggHunt) return false;
    if (t.key === "survey" && !FEATURE_FLAGS.enableFullMapKiboSurvey) return false;
    return true;
  }).map((t) => t.key),
);

function defaultGroups(): TileGroupOrder {
  return {
    auto: [...DEFAULT_AUTO_KEYS],
    tools: [...DEFAULT_TOOL_KEYS],
  };
}

function loadTileGroups(): TileGroupOrder {
  try {
    const raw = window.localStorage.getItem(TILE_GROUPS_STORAGE_KEY);
    if (!raw) return defaultGroups();
    const parsed = JSON.parse(raw) as Partial<TileGroupOrder>;
    if (!parsed || !Array.isArray(parsed.auto) || !Array.isArray(parsed.tools)) {
      return defaultGroups();
    }
    const seen = new Set<string>();
    const clean = (arr: unknown[]) =>
      arr.filter((k): k is string => {
        if (typeof k !== "string" || !ALL_VALID_KEYS.has(k) || seen.has(k)) return false;
        seen.add(k);
        return true;
      });
    const auto = clean(parsed.auto);
    const tools = clean(parsed.tools);
    for (const k of DEFAULT_AUTO_KEYS) {
      if (!seen.has(k)) {
        auto.push(k);
        seen.add(k);
      }
    }
    for (const k of DEFAULT_TOOL_KEYS) {
      if (!seen.has(k)) {
        tools.push(k);
        seen.add(k);
      }
    }
    return { auto, tools };
  } catch {
    return defaultGroups();
  }
}

export interface RubyGlassOverviewProps {
  accountLabel: string;
  versionName: string;
  versionRemainText: string;
  refreshing: boolean;
  onRefresh: () => void;
  onSwitchClassic: () => void;
  openAutoTask: (section: AutoTaskSectionId) => void;
  setActiveModule: (module: NavModuleId) => void;
}

interface PointerDragState {
  key: string;
  x: number;
  y: number;
  offsetX: number;
  offsetY: number;
  width: number;
}

export function RubyGlassOverview({
  accountLabel,
  versionName,
  versionRemainText,
  refreshing,
  onRefresh,
  onSwitchClassic,
  openAutoTask,
  setActiveModule,
}: RubyGlassOverviewProps) {
  const [groups, setGroups] = useState<TileGroupOrder>(loadTileGroups);
  const [dragState, setDragState] = useState<PointerDragState | null>(null);
  const [dragOverKey, setDragOverKey] = useState<string | null>(null);
  const [dragOverGroup, setDragOverGroup] = useState<TileGroupId | null>(null);

  const groupsRef = useRef(groups);
  groupsRef.current = groups;
  const dragOverKeyRef = useRef<string | null>(null);
  const dragOverGroupRef = useRef<TileGroupId | null>(null);
  const suppressClickUntilRef = useRef(0);
  const pendingDragRef = useRef<{
    key: string;
    pointerId: number;
    startX: number;
    startY: number;
    offsetX: number;
    offsetY: number;
    width: number;
    active: boolean;
  } | null>(null);

  const tilesByKey = useMemo(
    () => new Map(DEFAULT_OVERVIEW_TILES.map((t) => [t.key, t])),
    [],
  );

  const autoTiles = useMemo(
    () =>
      groups.auto
        .map((key) => tilesByKey.get(key))
        .filter((item): item is OverviewFeatureTile => Boolean(item)),
    [groups.auto, tilesByKey],
  );

  const toolTiles = useMemo(
    () =>
      groups.tools
        .map((key) => tilesByKey.get(key))
        .filter((item): item is OverviewFeatureTile => Boolean(item)),
    [groups.tools, tilesByKey],
  );

  const isCustomOrder = useMemo(
    () =>
      groups.auto.length !== DEFAULT_AUTO_KEYS.length
      || groups.tools.length !== DEFAULT_TOOL_KEYS.length
      || groups.auto.some((k, i) => k !== DEFAULT_AUTO_KEYS[i])
      || groups.tools.some((k, i) => k !== DEFAULT_TOOL_KEYS[i]),
    [groups],
  );

  const saveGroups = useCallback((next: TileGroupOrder) => {
    setGroups(next);
    try {
      window.localStorage.setItem(TILE_GROUPS_STORAGE_KEY, JSON.stringify(next));
    } catch {
      // ignore storage failure
    }
  }, []);

  const resetOrder = useCallback(() => {
    saveGroups(defaultGroups());
  }, [saveGroups]);

  useEffect(() => {
    const resolveTargetAt = (clientX: number, clientY: number) => {
      const stack = document.elementsFromPoint(clientX, clientY);
      let foundTile: string | null = null;
      let foundGroup: TileGroupId | null = null;
      for (const el of stack) {
        if (!(el instanceof HTMLElement)) continue;
        if (!foundTile) {
          const tileEl = el.closest<HTMLElement>("[data-tile-key]");
          if (tileEl?.dataset.tileKey) {
            foundTile = tileEl.dataset.tileKey;
            const grp = tileEl.dataset.tileGroup;
            if (grp === "auto" || grp === "tools") foundGroup = grp;
          }
        }
        if (!foundGroup) {
          const grpEl = el.closest<HTMLElement>("[data-drop-group]");
          const grp = grpEl?.dataset.dropGroup;
          if (grp === "auto" || grp === "tools") foundGroup = grp;
        }
        if (foundTile && foundGroup) break;
      }
      return { foundTile, foundGroup };
    };

    const handlePointerMove = (e: PointerEvent) => {
      const pending = pendingDragRef.current;
      if (!pending || e.pointerId !== pending.pointerId) return;
      const dist = Math.hypot(e.clientX - pending.startX, e.clientY - pending.startY);
      if (!pending.active) {
        if (dist < 7) return;
        pending.active = true;
      }
      e.preventDefault();
      setDragState({
        key: pending.key,
        x: e.clientX,
        y: e.clientY,
        offsetX: pending.offsetX,
        offsetY: pending.offsetY,
        width: pending.width,
      });
      const { foundTile, foundGroup } = resolveTargetAt(e.clientX, e.clientY);
      const nextTile = foundTile && foundTile !== pending.key ? foundTile : null;
      if (dragOverKeyRef.current !== nextTile) {
        dragOverKeyRef.current = nextTile;
        setDragOverKey(nextTile);
      }
      if (dragOverGroupRef.current !== foundGroup) {
        dragOverGroupRef.current = foundGroup;
        setDragOverGroup(foundGroup);
      }
    };

    const finishDrag = (e: PointerEvent, commit: boolean) => {
      const pending = pendingDragRef.current;
      if (!pending || e.pointerId !== pending.pointerId) return;
      const wasActive = pending.active;
      const sourceKey = pending.key;
      pendingDragRef.current = null;

      if (wasActive) {
        suppressClickUntilRef.current = Date.now() + 250;
        if (commit) {
          const { foundTile, foundGroup } = resolveTargetAt(e.clientX, e.clientY);
          const targetTile = (foundTile && foundTile !== sourceKey ? foundTile : null) ?? dragOverKeyRef.current;
          const targetGroup = foundGroup ?? dragOverGroupRef.current;
          if (targetGroup) {
            const cur = groupsRef.current;
            const next: TileGroupOrder = {
              auto: cur.auto.filter((k) => k !== sourceKey),
              tools: cur.tools.filter((k) => k !== sourceKey),
            };
            const dest = next[targetGroup];
            if (targetTile) {
              const idx = dest.indexOf(targetTile);
              if (idx >= 0) dest.splice(idx, 0, sourceKey);
              else dest.push(sourceKey);
            } else {
              dest.push(sourceKey);
            }
            saveGroups(next);
          }
        }
      }

      dragOverKeyRef.current = null;
      dragOverGroupRef.current = null;
      setDragState(null);
      setDragOverKey(null);
      setDragOverGroup(null);
    };

    const handlePointerUp = (e: PointerEvent) => finishDrag(e, true);
    const handlePointerCancel = (e: PointerEvent) => finishDrag(e, false);

    window.addEventListener("pointermove", handlePointerMove, { passive: false });
    window.addEventListener("pointerup", handlePointerUp);
    window.addEventListener("pointercancel", handlePointerCancel);
    return () => {
      window.removeEventListener("pointermove", handlePointerMove);
      window.removeEventListener("pointerup", handlePointerUp);
      window.removeEventListener("pointercancel", handlePointerCancel);
    };
  }, [saveGroups]);

  const handleTilePointerDown = (key: string, e: ReactPointerEvent<HTMLButtonElement>) => {
    if (e.button !== 0) return;
    const rect = e.currentTarget.getBoundingClientRect();
    pendingDragRef.current = {
      key,
      pointerId: e.pointerId,
      startX: e.clientX,
      startY: e.clientY,
      offsetX: e.clientX - rect.left,
      offsetY: e.clientY - rect.top,
      width: rect.width,
      active: false,
    };
  };

  const triggerTile = (item: OverviewFeatureTile) => {
    if (Date.now() < suppressClickUntilRef.current) return;
    if (item.action.kind === "autotask") {
      openAutoTask(item.action.section);
    } else {
      setActiveModule(item.action.module);
    }
  };

  const draggingTile = dragState ? tilesByKey.get(dragState.key) ?? null : null;

  const renderTileGrid = (items: OverviewFeatureTile[], groupId: TileGroupId, ariaLabel: string) => (
    <section
      aria-label={ariaLabel}
      data-drop-group={groupId}
      className={`w-full grid grid-cols-2 md:grid-cols-3 lg:grid-cols-4 gap-x-4 gap-y-5 rounded-2xl transition-all ${
        dragState && dragOverGroup === groupId && !dragOverKey
          ? "ring-2 ring-[var(--accent)]/55 bg-white/25 dark:bg-slate-800/25 p-2 -m-2"
          : ""
      }`}
    >
      {items.map((item) => {
        const Icon = item.icon;
        const isDragging = dragState?.key === item.key;
        const isDropTarget = Boolean(dragState && dragOverKey === item.key && dragState.key !== item.key);
        return (
          <button
            key={item.key}
            type="button"
            data-tile-key={item.key}
            data-tile-group={groupId}
            onPointerDown={(e) => handleTilePointerDown(item.key, e)}
            onClick={() => triggerTile(item)}
            style={
              {
                "--tile-border": item.borderRgba,
                "--tile-glow": item.glowRgba,
              } as CSSProperties
            }
            className={`ruby-feature-tile group/tile relative px-3.5 py-4 flex flex-col items-center text-center ${
              dragState ? "cursor-grabbing" : "cursor-pointer"
            } ${
              isDragging ? "opacity-30 scale-95" : ""
            } ${
              isDropTarget
                ? "ring-2 ring-[var(--accent)] bg-white/55 dark:bg-slate-700/45 scale-[1.02]"
                : ""
            }`}
          >
            <span
              aria-hidden="true"
              className="absolute top-2.5 right-2.5 opacity-0 group-hover/tile:opacity-65 transition-opacity text-[var(--text-muted)] pointer-events-none"
            >
              <GripVertical className="w-4 h-4" />
            </span>
            <div className="w-full h-[98px] sm:h-[108px] flex items-center justify-center mb-3">
              {item.image ? (
                <img
                  src={item.image}
                  alt={item.title}
                  className="ruby-feature-art max-h-full max-w-[176px] object-contain select-none pointer-events-none"
                  draggable={false}
                />
              ) : (
                <div className="ruby-art-placeholder w-[90px] h-[90px] rounded-2xl flex flex-col items-center justify-center gap-1.5 pointer-events-none">
                  {Icon && (
                    <Icon
                      className="w-7 h-7"
                      style={{ color: item.accentHex }}
                    />
                  )}
                  <span className="text-[11px] font-medium text-[var(--text-muted)]">
                    待配图
                  </span>
                </div>
              )}
            </div>
            <h3 className="text-[17.5px] sm:text-[18.5px] font-bold leading-[1.3] text-[var(--text-primary)] m-0">
              {item.title}
            </h3>
            {item.desc ? (
              <p className="mt-1.5 text-[13px] leading-[1.55] text-[var(--text-muted)] m-0 max-w-[240px]">
                {item.desc}
              </p>
            ) : null}
          </button>
        );
      })}
    </section>
  );

  return (
    <div className="ruby-glass-canvas h-full w-full overflow-y-auto px-5 sm:px-8 py-4">
      {/* Compact Top Utility Strip */}
      <div className="max-w-[1180px] mx-auto flex flex-wrap items-center justify-between gap-2.5 pb-3">
        <div className="flex items-center gap-2.5 min-w-0">
          <span className="ruby-glass-pill h-7 px-3 rounded-full text-[var(--accent)] text-[12px] font-semibold inline-flex items-center tabular shrink-0">
            {accountLabel}
          </span>
          <span className="text-[12.5px] text-[var(--text-secondary)] tabular truncate hidden sm:inline">
            {versionName}
            {versionRemainText ? ` · ${versionRemainText}` : ""}
          </span>
        </div>

        <div className="flex items-center gap-2 shrink-0">
          {isCustomOrder && (
            <button
              type="button"
              onClick={resetOrder}
              className="ruby-glass-pill h-8 px-3 rounded-full text-[12.5px] font-medium text-[var(--text-secondary)] hover:text-[var(--accent)] inline-flex items-center gap-1.5 cursor-pointer"
            >
              <RotateCcw className="w-3.5 h-3.5" />
              <span>重置排序</span>
            </button>
          )}
          <button
            type="button"
            onClick={onSwitchClassic}
            className="ruby-glass-pill h-8 px-3 rounded-full text-[12.5px] font-medium text-[var(--text-secondary)] hover:text-[var(--text-primary)] inline-flex items-center gap-1.5 cursor-pointer"
          >
            <LayoutGrid className="w-3.5 h-3.5" />
            <span>原版总览</span>
          </button>
          <button
            type="button"
            disabled={refreshing}
            onClick={onRefresh}
            className="ruby-glass-pill h-8 px-3 rounded-full text-[12.5px] font-medium text-[var(--text-secondary)] hover:text-[var(--text-primary)] inline-flex items-center gap-1.5 cursor-pointer disabled:opacity-50"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${refreshing ? "animate-spin" : ""}`} />
            <span>刷新</span>
          </button>
        </div>
      </div>

      {/* Main Showcase Canvas */}
      <div className="max-w-[1180px] mx-auto flex flex-col items-center">
        {/* Top Run Environment Health Check — Transparent Frosted Glass Bar */}
        <div className="w-full pb-4">
          <GameHealth glass />
        </div>

        {/* 1. Hero Section — Clean Borderless on Frosted-Glass Canvas */}
        <section className="ruby-glass-hero w-full max-w-[980px] pt-4 sm:pt-6 pb-8 flex flex-col sm:flex-row items-center justify-center gap-7 sm:gap-10">
          <div className="relative shrink-0 group">
            <div
              className="ruby-glass-orb w-[148px] h-[148px] sm:w-[166px] sm:h-[166px] rounded-full p-2 flex items-center justify-center transition-transform duration-300 group-hover:-translate-y-1"
            >
              <img
                src="/home-ruby/ruby-logo.png?v=17"
                alt="APTools 红宝石徽章"
                className="w-full h-full object-contain select-none transition-transform duration-300 group-hover:scale-105"
                draggable={false}
              />
            </div>
          </div>

          <div className="flex flex-col items-center sm:items-start text-center sm:text-left gap-3 max-w-[680px]">
            {/* Azur Promilia Official Logo Style: White-Stroked Starlight Azure Gradient Wordmark + Tapered Star-Needle Banner */}
            <div className="flex flex-col items-center sm:items-start w-full">
              <h1 className="sr-only">APTools · 蓝色星原工具箱</h1>
              <svg
                viewBox="0 0 460 64"
                className="w-full max-w-[460px] h-auto overflow-visible select-none drop-shadow-[0_4px_14px_rgba(37,99,235,0.24)]"
                role="img"
                aria-label="APTools · 蓝色星原工具箱"
              >
                <defs>
                  <linearGradient id="promiliaWordGrad" x1="0" y1="0" x2="0" y2="1">
                    <stop offset="0%" stopColor="#0f2c63" />
                    <stop offset="46%" stopColor="#1b54a8" />
                    <stop offset="78%" stopColor="#2f8de0" />
                    <stop offset="100%" stopColor="#67d2f8" />
                  </linearGradient>
                </defs>
                {/* Decorative starlight glints echoing the official Azur Promilia title */}
                <g aria-hidden="true">
                  <path d="M168 9 L170 15 L176 17 L170 19 L168 25 L166 19 L160 17 L166 15 Z" fill="#ffffff" stroke="#38bdf8" strokeWidth="0.6" />
                  <path d="M376 6 L377.6 10.5 L382 12 L377.6 13.5 L376 18 L374.4 13.5 L370 12 L374.4 10.5 Z" fill="#ffffff" stroke="#60a5fa" strokeWidth="0.6" />
                  <circle cx="242" cy="12" r="1.8" fill="#ffffff" opacity="0.92" />
                  <circle cx="432" cy="14" r="1.6" fill="#bae6fd" opacity="0.9" />
                </g>
                <text
                  x="4"
                  y="49"
                  className="ruby-display-font"
                  fontSize="36"
                  letterSpacing="2"
                  fill="url(#promiliaWordGrad)"
                  stroke="#ffffff"
                  strokeWidth="5.5"
                  strokeLinejoin="round"
                  paintOrder="stroke fill"
                >
                  APTools · 蓝色星原工具箱
                </text>
              </svg>

              {/* Official Logo Tapered Star-Needle Line + Wide-Tracked Subtitle */}
              <div className="mt-1 flex items-center justify-center sm:justify-start gap-2.5 w-full max-w-[540px]">
                <svg width="72" height="14" viewBox="0 0 72 14" fill="none" aria-hidden="true" className="shrink-0">
                  <path d="M0 7 L60 5.6 L62 7 L60 8.4 Z" fill="url(#needleL)" />
                  <path d="M64 1 L66.3 5.2 L71 7 L66.3 8.8 L64 13 L61.7 8.8 L57 7 L61.7 5.2 Z" fill="#ffffff" stroke="#1e56a0" strokeWidth="1.1" />
                  <defs>
                    <linearGradient id="needleL" x1="0" y1="7" x2="62" y2="7" gradientUnits="userSpaceOnUse">
                      <stop offset="0%" stopColor="rgba(56,189,248,0)" />
                      <stop offset="100%" stopColor="#1e56a0" />
                    </linearGradient>
                  </defs>
                </svg>
                <span className="ruby-promilia-sub text-[12px] tracking-[0.28em] uppercase whitespace-nowrap">
                  AZUR PROMILIA TOOLBOX
                </span>
                <svg width="72" height="14" viewBox="0 0 72 14" fill="none" aria-hidden="true" className="shrink-0">
                  <path d="M72 7 L12 5.6 L10 7 L12 8.4 Z" fill="url(#needleR)" />
                  <path d="M8 1 L10.3 5.2 L15 7 L10.3 8.8 L8 13 L5.7 8.8 L1 7 L5.7 5.2 Z" fill="#ffffff" stroke="#1e56a0" strokeWidth="1.1" />
                  <defs>
                    <linearGradient id="needleR" x1="72" y1="7" x2="10" y2="7" gradientUnits="userSpaceOnUse">
                      <stop offset="0%" stopColor="rgba(56,189,248,0)" />
                      <stop offset="100%" stopColor="#1e56a0" />
                    </linearGradient>
                  </defs>
                </svg>
              </div>
            </div>
            <p className="text-[14.5px] sm:text-[15.5px] leading-[1.65] text-[var(--text-secondary)] m-0">
              基于计算机视觉与路径规划的数据统计工具，支持云游戏与后台启动，涵盖自动跑图、捡蛋、宝箱与刷闪。
            </p>
            <div className="pt-1 flex flex-wrap items-center justify-center sm:justify-start gap-2.5">
              <button
                type="button"
                onClick={() => openAutoTask("hub")}
                className="h-9.5 px-5 rounded-full bg-[#2481e6]/92 hover:bg-[#1c6ec7] text-white text-[13.5px] font-semibold inline-flex items-center gap-1.5 cursor-pointer transition-all hover:-translate-y-0.5"
                style={{
                  boxShadow:
                    "0 10px 22px -8px rgba(36, 129, 230, 0.55), inset 0 1px 0 rgba(255, 255, 255, 0.35)",
                }}
              >
                <Play className="w-3.5 h-3.5 fill-current" />
                <span>开始自动任务</span>
              </button>
              <button
                type="button"
                onClick={() => setActiveModule("map" as NavModuleId)}
                className="ruby-glass-pill h-9.5 px-4.5 rounded-full text-[var(--text-primary)] text-[13.5px] font-medium inline-flex items-center gap-1.5 cursor-pointer"
              >
                <MapIcon className="w-3.5 h-3.5 text-[var(--accent)]" />
                <span>外置地图</span>
              </button>
              <button
                type="button"
                onClick={() => setActiveModule("logs" as NavModuleId)}
                className="ruby-glass-pill h-9.5 px-4.5 rounded-full text-[var(--text-primary)] text-[13.5px] font-medium inline-flex items-center gap-1.5 cursor-pointer"
              >
                <ScrollText className="w-3.5 h-3.5 text-[var(--accent)]" />
                <span>运行日志</span>
              </button>
              <button
                type="button"
                onClick={() => setActiveModule("star_calendar" as NavModuleId)}
                className="ruby-glass-pill h-9.5 px-4.5 rounded-full text-[var(--text-primary)] text-[13.5px] font-medium inline-flex items-center gap-1.5 cursor-pointer"
              >
                <CalendarDays className="w-3.5 h-3.5 text-[#9333ea] dark:text-[#c084fc]" />
                <span>星彩日历</span>
              </button>
            </div>
          </div>
        </section>

        {/* 2. Auto Tasks Section */}
        <section className="w-full text-center pt-0.5 pb-5">
          <h2 className="ruby-section-serif text-[25px] sm:text-[29px] tracking-[0.10em] m-0 inline-flex items-center gap-3">
            <svg width="46" height="12" viewBox="0 0 46 12" fill="none" aria-hidden="true">
              <path d="M0 6 L36 4.8 L38 6 L36 7.2 Z" fill="rgba(30,86,160,0.45)" />
              <path d="M40 1 L41.8 4.4 L45.5 6 L41.8 7.6 L40 11 L38.2 7.6 L34.5 6 L38.2 4.4 Z" fill="#ffffff" stroke="#1e56a0" strokeWidth="1" />
            </svg>
            <span>自动任务</span>
            <svg width="46" height="12" viewBox="0 0 46 12" fill="none" aria-hidden="true">
              <path d="M46 6 L10 4.8 L8 6 L10 7.2 Z" fill="rgba(30,86,160,0.45)" />
              <path d="M6 1 L7.8 4.4 L11.5 6 L7.8 7.6 L6 11 L4.2 7.6 L0.5 6 L4.2 4.4 Z" fill="#ffffff" stroke="#1e56a0" strokeWidth="1" />
            </svg>
          </h2>
          <p className="mt-1.5 text-[13px] text-[var(--text-secondary)] m-0">
            点击模块直接进入 · 长按拖拽任意模块可自由调整顺序，支持跨分类拖放
          </p>
        </section>

        <div className="w-full pb-10">
          {renderTileGrid(autoTiles, "auto", "自动任务模块列表")}
        </div>

        {/* 3. Utility Tools Section */}
        <section className="w-full text-center pt-1 pb-5">
          <h2 className="ruby-section-serif text-[23px] sm:text-[27px] tracking-[0.10em] m-0 inline-flex items-center gap-3">
            <svg width="46" height="12" viewBox="0 0 46 12" fill="none" aria-hidden="true">
              <path d="M0 6 L36 4.8 L38 6 L36 7.2 Z" fill="rgba(30,86,160,0.45)" />
              <path d="M40 1 L41.8 4.4 L45.5 6 L41.8 7.6 L40 11 L38.2 7.6 L34.5 6 L38.2 4.4 Z" fill="#ffffff" stroke="#1e56a0" strokeWidth="1" />
            </svg>
            <span>实用工具</span>
            <svg width="46" height="12" viewBox="0 0 46 12" fill="none" aria-hidden="true">
              <path d="M46 6 L10 4.8 L8 6 L10 7.2 Z" fill="rgba(30,86,160,0.45)" />
              <path d="M6 1 L7.8 4.4 L11.5 6 L7.8 7.6 L6 11 L4.2 7.6 L0.5 6 L4.2 4.4 Z" fill="#ffffff" stroke="#1e56a0" strokeWidth="1" />
            </svg>
          </h2>
        </section>

        <div className="w-full pb-10">
          {renderTileGrid(toolTiles, "tools", "实用工具模块列表")}
        </div>
      </div>

      {/* Floating Glass Drag Ghost (Pointer-Event Drag works in Tauri WebView2) */}
      {dragState && draggingTile && (
        <div
          aria-hidden="true"
          className="ruby-drag-ghost fixed z-50 pointer-events-none px-4 py-3.5 flex flex-col items-center text-center"
          style={{
            left: dragState.x - dragState.offsetX,
            top: dragState.y - dragState.offsetY,
            width: Math.max(160, Math.min(240, dragState.width)),
          }}
        >
          <div className="w-full h-[84px] flex items-center justify-center mb-2">
            {draggingTile.image ? (
              <img
                src={draggingTile.image}
                alt=""
                className="max-h-full max-w-[148px] object-contain"
                draggable={false}
              />
            ) : draggingTile.icon ? (
              <draggingTile.icon className="w-8 h-8" style={{ color: draggingTile.accentHex }} />
            ) : null}
          </div>
          <span className="text-[16px] font-bold text-[var(--text-primary)]">
            {draggingTile.title}
          </span>
        </div>
      )}
    </div>
  );
}
