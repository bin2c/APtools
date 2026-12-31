import { useEffect, useMemo, useRef, useState } from "react";
import {
  BookOpen,
  Bot,
  CalendarDays,
  Coins,
  Compass,
  Database,
  Gamepad2,
  Gauge,
  Gift,
  Home,
  LayoutDashboard,
  Leaf,
  ListOrdered,
  Map,
  Monitor,
  Moon,
  Pause,
  PencilRuler,
  ScrollText,
  Search,
  Settings,
  Sparkles,
  Sun,
  Sword,
  Target,
  Users,
  Wand2,
} from "lucide-react";
import { useAppStore, type AutoTaskSectionId } from "@/stores/useAppStore";
import type { NavModuleId } from "@/types/app";

interface PaletteItem {
  id: string;
  label: string;
  group: "自动任务" | "核心页面" | "快捷操作";
  keywords: string;
  icon: typeof Search;
  run: () => void;
}

export function CommandPalette() {
  const open = useAppStore((s) => s.commandPaletteOpen);
  const setOpen = useAppStore((s) => s.setCommandPaletteOpen);
  const setActiveModule = useAppStore((s) => s.setActiveModule);
  const openAutoTask = useAppStore((s) => s.openAutoTask);
  const settings = useAppStore((s) => s.settings);
  const updateSettings = useAppStore((s) => s.updateSettings);
  const pauseAllTasks = useAppStore((s) => s.pauseAllTasks);
  const toggleStarMonitor = useAppStore((s) => s.toggleStarMonitor);
  const boundWindow = useAppStore((s) => s.boundWindow);
  const focusGameWindow = useAppStore((s) => s.focusGameWindow);
  const launchGame = useAppStore((s) => s.launchGame);
  const starMonitor = useAppStore((s) => s.starMonitor);

  const [query, setQuery] = useState("");
  const [cursor, setCursor] = useState(0);
  const inputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    const onKeyDown = (ev: KeyboardEvent) => {
      if ((ev.ctrlKey || ev.metaKey) && ev.key.toLowerCase() === "k") {
        ev.preventDefault();
        setOpen(!useAppStore.getState().commandPaletteOpen);
      } else if (ev.key === "Escape" && useAppStore.getState().commandPaletteOpen) {
        ev.preventDefault();
        setOpen(false);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [setOpen]);

  useEffect(() => {
    if (open) {
      setQuery("");
      setCursor(0);
      window.setTimeout(() => inputRef.current?.focus(), 10);
    }
  }, [open]);

  const items = useMemo<PaletteItem[]>(() => {
    const navTask = (section: AutoTaskSectionId) => () => {
      openAutoTask(section);
      setOpen(false);
    };
    const navMod = (mod: NavModuleId) => () => {
      setActiveModule(mod);
      setOpen(false);
    };
    return [
      // 自动任务直达
      { id: "task:route", label: "自动跑图", group: "自动任务", keywords: "paotu route explore tansuo 跑图 探索 路线", icon: Compass, run: navTask("route") },
      { id: "task:chest", label: "每日随机宝箱", group: "自动任务", keywords: "chest baoxiang xiangzi 122 123 宝箱 探索", icon: Gift, run: navTask("chest") },
      { id: "task:boss", label: "刷地图 Boss", group: "自动任务", keywords: "boss shouling 首领 讨伐 刷boss", icon: Target, run: navTask("boss") },
      { id: "task:shiny", label: "自动刷闪", group: "自动任务", keywords: "shiny shan xingcai 刷闪 星彩 蝴蝶", icon: Sparkles, run: navTask("shiny") },
      { id: "task:dispatch", label: "家园奇波派驻", group: "自动任务", keywords: "dispatch homestead jiayuan paizhu 家园 派驻", icon: Home, run: navTask("dispatch") },
      { id: "task:silver", label: "刷奇波技能次数", group: "自动任务", keywords: "silver skill jineng 技能 50次 日渡尘影", icon: Coins, run: navTask("silver") },
      { id: "task:queue", label: "任务队列", group: "自动任务", keywords: "queue duilie 队列 串联 通知 关机", icon: ListOrdered, run: navTask("queue") },
      { id: "task:editor", label: "路线编辑", group: "自动任务", keywords: "editor bianji 路线 编辑 录制", icon: PencilRuler, run: navTask("editor") },
      { id: "task:combat", label: "自动战斗配置", group: "自动任务", keywords: "combat zhandou 配队 手法 战斗", icon: Wand2, run: navTask("combat") },
      // 核心页面
      { id: "mod:home", label: "首页总览", group: "核心页面", keywords: "home shouye 首页 总览", icon: LayoutDashboard, run: navMod("home") },
      { id: "mod:autotask", label: "自动任务总览", group: "核心页面", keywords: "autotask hub 自动任务", icon: Bot, run: navTask("hub") },
      { id: "mod:child_session", label: "后台子会话", group: "核心页面", keywords: "child session zihuihua houtai rdp 子会话 后台 挂机 环境 修复 日志 说明", icon: Monitor, run: navMod("child_session") },
      { id: "mod:map", label: "外置地图助手", group: "核心页面", keywords: "map ditu 地图 坐标 标点", icon: Map, run: navMod("map") },
      { id: "mod:encyclopedia", label: "万物图鉴（采集物与点位）", group: "核心页面", keywords: "encyclopedia wanwu caiji 万物 图鉴 采集 矿石 花草 宝箱 wiki", icon: Leaf, run: navMod("encyclopedia") },
      { id: "mod:kibo", label: "奇波图鉴助手", group: "核心页面", keywords: "kibo tujian 奇波 图鉴 扫描", icon: BookOpen, run: navMod("kibo") },
      { id: "mod:character", label: "角色养成", group: "核心页面", keywords: "character juese 角色 攻略 养成", icon: Users, run: navMod("character") },
      { id: "mod:equipment", label: "装备图鉴", group: "核心页面", keywords: "equipment zhuangbei 装备", icon: Sword, run: navMod("equipment") },
      { id: "mod:gacha", label: "抽卡分析", group: "核心页面", keywords: "gacha chouka 抽卡 保底 统计", icon: Sparkles, run: navMod("gacha") },
      { id: "mod:star_calendar", label: "星彩日历", group: "核心页面", keywords: "star calendar rili 星彩 日历 快照", icon: CalendarDays, run: navMod("star_calendar") },
      { id: "mod:gamedata", label: "游戏数据", group: "核心页面", keywords: "data shuju 坐骑 家园 效率", icon: Database, run: navMod("gamedata") },
      { id: "mod:route_editor", label: "路线编辑", group: "核心页面", keywords: "route editor luxian 路线 录制 编辑", icon: PencilRuler, run: navMod("route_editor") },
      { id: "mod:optimizer", label: "卡顿优化", group: "核心页面", keywords: "optimizer youhua 卡顿 优化", icon: Gauge, run: navMod("optimizer") },
      { id: "mod:logs", label: "运行日志", group: "核心页面", keywords: "logs rizhi 日志 报错", icon: ScrollText, run: navMod("logs") },
      { id: "mod:settings", label: "设置与更新", group: "核心页面", keywords: "settings shezhi 设置 热更新 快捷键", icon: Settings, run: navMod("settings") },
      // 快捷操作
      {
        id: "act:theme",
        label: settings.theme === "dark" ? "切换到浅色科技主题" : "切换到深色科技主题",
        group: "快捷操作",
        keywords: "theme dark light zhuti 主题 深色 浅色",
        icon: settings.theme === "dark" ? Sun : Moon,
        run: () => {
          void updateSettings({ theme: settings.theme === "dark" ? "light" : "dark" });
          setOpen(false);
        },
      },
      {
        id: "act:pause",
        label: `强制暂停全部自动任务 (${settings.hotkeyEmergencyStop})`,
        group: "快捷操作",
        keywords: "pause stop zanting 暂停 急停",
        icon: Pause,
        run: () => {
          void pauseAllTasks();
          setOpen(false);
        },
      },
      {
        id: "act:star",
        label: starMonitor.enabled ? "关闭特殊奇波监控" : "开启特殊奇波监控",
        group: "快捷操作",
        keywords: "star monitor 监控 特殊奇波",
        icon: Sparkles,
        run: () => {
          void toggleStarMonitor();
          setOpen(false);
        },
      },
      {
        id: "act:game",
        label: boundWindow.bound && boundWindow.isAlive ? "切回游戏窗口" : "启动游戏",
        group: "快捷操作",
        keywords: "game launch youxi 游戏 启动",
        icon: Gamepad2,
        run: () => {
          if (boundWindow.bound && boundWindow.isAlive) void focusGameWindow();
          else void launchGame();
          setOpen(false);
        },
      },
    ];
  }, [
    boundWindow.bound,
    boundWindow.isAlive,
    focusGameWindow,
    launchGame,
    openAutoTask,
    pauseAllTasks,
    setActiveModule,
    setOpen,
    settings.hotkeyEmergencyStop,
    settings.theme,
    starMonitor.enabled,
    toggleStarMonitor,
    updateSettings,
  ]);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return items;
    const tokens = q.split(/\s+/).filter(Boolean);
    return items.filter((item) => {
      const hay = `${item.label} ${item.group} ${item.keywords}`.toLowerCase();
      return tokens.every((tok) => hay.includes(tok));
    });
  }, [items, query]);

  useEffect(() => {
    setCursor(0);
  }, [query]);

  if (!open) return null;

  const grouped = (["自动任务", "核心页面", "快捷操作"] as const)
    .map((group) => ({ group, list: filtered.filter((i) => i.group === group) }))
    .filter((g) => g.list.length > 0);

  const flat = grouped.flatMap((g) => g.list);

  const onInputKeyDown = (ev: React.KeyboardEvent<HTMLInputElement>) => {
    if (ev.key === "ArrowDown") {
      ev.preventDefault();
      setCursor((c) => (flat.length ? (c + 1) % flat.length : 0));
    } else if (ev.key === "ArrowUp") {
      ev.preventDefault();
      setCursor((c) => (flat.length ? (c - 1 + flat.length) % flat.length : 0));
    } else if (ev.key === "Enter" && flat[cursor]) {
      ev.preventDefault();
      flat[cursor].run();
    }
  };

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label="快速直达功能"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) setOpen(false);
      }}
      className="fixed inset-0 z-50 flex items-start justify-center pt-[12vh] px-4 bg-black/45"
    >
      <div className="az-glass-popover az-pop-in w-full max-w-[520px] rounded-2xl border border-[var(--border-strong)] overflow-hidden">
        <div className="flex items-center gap-2.5 px-4 h-12 border-b border-[var(--border-subtle)]">
          <Search className="w-4 h-4 text-[var(--accent)] shrink-0" />
          <input
            ref={inputRef}
            type="text"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            onKeyDown={onInputKeyDown}
            placeholder="搜任意功能或自动任务（如：Boss、刷闪、对决、抽卡）..."
            className="flex-1 bg-transparent text-[14px] text-[var(--text-primary)] placeholder:text-[var(--text-muted)] focus:outline-none"
          />
          <kbd className="px-1.5 py-0.5 rounded border border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[11px] text-[var(--text-muted)]">
            ESC
          </kbd>
        </div>

        <div className="max-h-[380px] overflow-y-auto p-2 space-y-2">
          {flat.length === 0 ? (
            <div className="py-10 text-center text-[13px] text-[var(--text-muted)]">
              没有匹配的功能
            </div>
          ) : (
            grouped.map(({ group, list }) => (
              <div key={group} className="space-y-0.5">
                <div className="px-2.5 py-1 text-[11px] font-semibold text-[var(--text-muted)]">
                  {group}
                </div>
                {list.map((item) => {
                  const idx = flat.indexOf(item);
                  const active = idx === cursor;
                  const Icon = item.icon;
                  return (
                    <button
                      key={item.id}
                      type="button"
                      onMouseEnter={() => setCursor(idx)}
                      onClick={() => item.run()}
                      className="w-full h-9 px-2.5 rounded-lg flex items-center justify-between gap-2 text-left cursor-pointer"
                      style={{
                        backgroundColor: active ? "var(--bg-active)" : "transparent",
                        color: active ? "var(--accent)" : "var(--text-primary)",
                      }}
                    >
                      <span className="flex items-center gap-2.5 min-w-0">
                        <Icon className="w-4 h-4 shrink-0" />
                        <span className="text-[13.5px] font-medium truncate">{item.label}</span>
                      </span>
                      {active && (
                        <span className="text-[11px] text-[var(--text-muted)] shrink-0">Enter</span>
                      )}
                    </button>
                  );
                })}
              </div>
            ))
          )}
        </div>
      </div>
    </div>
  );
}
