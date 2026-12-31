import { useState, useEffect } from "react";
import {
  BookOpen,
  Bot,
  CalendarDays,
  Database,
  Gauge,
  Info,
  LayoutDashboard,
  Leaf,
  Map,
  Monitor,
  Cloud,
  PencilRuler,
  ScrollText,
  Settings,
  Sparkles,
  Sword,
  Users,
} from "lucide-react";
import type { NavModuleId } from "@/types/app";
import { useAppStore } from "@/stores/useAppStore";

interface NavItemDef {
  id: NavModuleId;
  label: string;
  icon: typeof Map;
}

const PRIMARY_ITEMS: NavItemDef[] = [
  { id: "home", label: "总览", icon: LayoutDashboard },
  { id: "autotask", label: "自动任务", icon: Bot },
  { id: "child_session", label: "后台子会话", icon: Monitor },
  { id: "cloud_player", label: "云游戏", icon: Cloud },
  { id: "map", label: "外置地图", icon: Map },
];

const CODEX_ITEMS: NavItemDef[] = [
  { id: "encyclopedia", label: "万物图鉴", icon: Leaf },
  { id: "kibo", label: "奇波图鉴", icon: BookOpen },
  { id: "character", label: "角色养成", icon: Users },
  { id: "equipment", label: "装备图鉴", icon: Sword },
  { id: "gacha", label: "抽卡分析", icon: Sparkles },
  { id: "star_calendar", label: "星彩日历", icon: CalendarDays },
  { id: "gamedata", label: "游戏数据", icon: Database },
  { id: "route_editor", label: "路线编辑", icon: PencilRuler },
];

const UTILITY_ITEMS: NavItemDef[] = [
  { id: "optimizer", label: "卡顿优化", icon: Gauge },
  { id: "logs", label: "运行日志", icon: ScrollText },
  { id: "settings", label: "设置", icon: Settings },
  { id: "about", label: "关于", icon: Info },
];

export function Sidebar() {
  const [cloud, setCloud] = useState(sessionStorage.getItem("aptools.cloud.enabled") === "1");
  useEffect(() => {
    const sync = () => setCloud(sessionStorage.getItem("aptools.cloud.enabled") === "1");
    window.addEventListener("cloud-mode", sync);
    return () => window.removeEventListener("cloud-mode", sync);
  }, []);
  const collapsed = useAppStore((s) => s.sidebarCollapsed);
  const activeModule = useAppStore((s) => s.activeModule);
  const setActiveModule = useAppStore((s) => s.setActiveModule);
  const setAutoTaskSection = useAppStore((s) => s.setAutoTaskSection);
  const unreadErrorCount = useAppStore((s) => s.unreadErrorCount);

  const handleSelect = (id: NavModuleId) => {
    if (id === "autotask" && activeModule === "autotask") {
      setAutoTaskSection("hub");
      return;
    }
    setActiveModule(id);
  };

  const renderNavItem = (item: NavItemDef, compact = false) => {
    const Icon = item.icon;
    const active = activeModule === item.id;
    return (
      <button
        key={item.id}
        type="button"
        onClick={() => handleSelect(item.id)}
        className={`w-full ${compact ? "h-8.5" : "h-9.5"} px-3 rounded-lg flex items-center justify-between gap-2 text-left cursor-pointer ${
          active ? "" : "hover:bg-[var(--bg-hover)]"
        }`}
        style={{
          backgroundColor: active ? "var(--bg-active)" : "transparent",
          color: active ? "var(--accent)" : "var(--text-secondary)",
        }}
      >
        <span className="flex items-center gap-2.5 min-w-0">
          <Icon className="w-[16px] h-[16px] shrink-0" />
          <span
            className={`text-[13.5px] truncate ${
              active ? "font-semibold text-[var(--accent)]" : "font-medium"
            }`}
          >
            {item.id === "cloud_player" && cloud ? "云游戏 · 已启用" : item.label}
          </span>
        </span>
        {item.id === "logs" && unreadErrorCount > 0 && (
          <span
            className="px-1.5 py-0.5 rounded-full text-[11px] font-bold tabular shrink-0"
            style={{ backgroundColor: "var(--danger)", color: "#FFFFFF" }}
          >
            {unreadErrorCount > 99 ? "99+" : unreadErrorCount}
          </span>
        )}
      </button>
    );
  };

  return (
    <aside
      id="app-sidebar"
      hidden={collapsed}
      className={
        collapsed
          ? "hidden"
          : "az-glass-sidebar shrink-0 border-r flex flex-col justify-between py-2.5"
      }
      style={{
        width: 184,
        borderColor: "var(--border-subtle)",
      }}
    >
      <nav aria-label="主导航" className="px-2 space-y-3 overflow-y-auto">
        <div className="space-y-0.5">
          {PRIMARY_ITEMS.map((item) => renderNavItem(item))}
        </div>

        <div className="border-t border-[var(--border-subtle)] pt-2.5 space-y-0.5">
          {CODEX_ITEMS.map((item) => renderNavItem(item))}
        </div>
      </nav>

      <div className="px-2 pt-2.5 space-y-0.5 border-t border-[var(--border-subtle)]">
        {UTILITY_ITEMS.map((item) => renderNavItem(item, true))}
      </div>
    </aside>
  );
}
