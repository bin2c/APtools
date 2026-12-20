import {BookOpen,
  Bot,
  CalendarDays,
  Database,
  Gauge,
  Info,
  LayoutDashboard,
  Map,
  ScrollText,
  Settings,
  Sparkles,
  Sword,
  Users } from "lucide-react";
import type { NavModuleId } from "@/types/app";
import { useAppStore } from "@/stores/useAppStore";

interface NavItemDef {
  id: NavModuleId;
  label: string;
  icon: typeof Map;
}

const HOME_ITEM: NavItemDef = {
  id: "home",
  label: "首页",
  icon: LayoutDashboard,
};

const NAV_GROUPS: Array<{
  id: string;
  label: string;
  items: NavItemDef[];
}> = [
  {
    id: "assistant",
    label: "助手",
    items: [
      { id: "map", label: "外置地图助手", icon: Map },
      { id: "kibo", label: "奇波图鉴助手", icon: BookOpen },
    ],
  },
  {
    id: "growth",
    label: "养成",
    items: [
      { id: "character", label: "角色养成", icon: Users },
      { id: "equipment", label: "装备图鉴", icon: Sword },
    ],
  },
  {
    id: "other",
    label: "其他",
    items: [
      { id: "gamedata", label: "游戏数据", icon: Database },
      { id: "gacha", label: "抽卡分析", icon: Sparkles },
      { id: "star_calendar", label: "星彩日历", icon: CalendarDays },
      { id: "autotask", label: "自动任务", icon: Bot },
      { id: "optimizer", label: "卡顿优化", icon: Gauge },
    ],
  },
];

export function Sidebar() {
  const pauseKey = useAppStore((s) => s.settings.hotkeyEmergencyStop);
  const collapsed = useAppStore((s) => s.sidebarCollapsed);
  const activeModule = useAppStore((s) => s.activeModule);
  const setActiveModule = useAppStore((s) => s.setActiveModule);
  const unreadErrorCount = useAppStore((s) => s.unreadErrorCount);

  const renderNavItem = (item: NavItemDef) => {
    const Icon = item.icon;
    const active = activeModule === item.id;
    return (
      <button
        key={item.id}
        type="button"
        onClick={() => setActiveModule(item.id)}
        className={`w-full h-9.5 px-2.5 rounded-xl border flex items-center gap-2.5 text-left cursor-pointer ${
          active ? "" : "hover:bg-[var(--bg-hover)] hover:translate-x-[1px]"
        }`}
        style={{
          backgroundColor: active ? "var(--glass-panel)" : "transparent",
          borderColor: active ? "var(--border-strong)" : "transparent",
          color: active ? "var(--text-primary)" : "var(--text-secondary)",
          boxShadow: active ? "var(--glass-highlight), var(--shadow-card)" : "none",
        }}
      >
        <span
          className="w-7 h-7 rounded-lg flex items-center justify-center shrink-0 transition-transform duration-150"
          style={{
            backgroundColor: active ? "var(--bg-active)" : "transparent",
            color: active ? "var(--accent)" : "var(--text-secondary)",
            transform: active ? "scale(1.04)" : "scale(1)",
          }}
        >
          <Icon className="w-[16.5px] h-[16.5px]" />
        </span>
        <span className={`text-[13.5px] truncate ${active ? "font-semibold" : "font-medium"}`}>
          {item.label}
        </span>
      </button>
    );
  };

  return (
    <aside
      id="app-sidebar"
      hidden={collapsed}
      className={collapsed ? "hidden" : "az-glass-sidebar shrink-0 border-r flex flex-col justify-between py-3"}
      style={{
        width: 206,
        borderColor: "var(--border-subtle)",
      }}
    >
      <nav aria-label="主导航" className="px-2.5 space-y-2.5 overflow-y-auto">
        <div>{renderNavItem(HOME_ITEM)}</div>

        {NAV_GROUPS.map((group) => (
          <div key={group.id} className="space-y-0.5">
            <div className="px-2.5 py-1 text-[11.5px] font-semibold text-[var(--text-muted)]">
              {group.label}
            </div>
            <div className="space-y-0.5">
              {group.items.map((item) => renderNavItem(item))}
            </div>
          </div>
        ))}
      </nav>

      {/* Bottom-Left Utility Stack: Logs + Settings */}
      <div className="px-2.5 pt-3 space-y-2 border-t border-[var(--border-subtle)]">
        <div className="space-y-1">
          <button
            type="button"
            onClick={() => setActiveModule("logs")}
            className={`w-full h-10 px-3 rounded-xl border flex items-center justify-between gap-2 text-[14px] cursor-pointer ${
              activeModule === "logs" ? "" : "hover:bg-[var(--bg-hover)]"
            }`}
            style={{
              backgroundColor: activeModule === "logs" ? "var(--bg-panel)" : "transparent",
              borderColor: activeModule === "logs" ? "var(--border-strong)" : "transparent",
              color: activeModule === "logs" ? "var(--text-primary)" : "var(--text-secondary)",
              boxShadow: activeModule === "logs" ? "var(--shadow-card)" : "none",
              fontWeight: activeModule === "logs" ? 600 : 500,
            }}
          >
            <span className="flex items-center gap-3 min-w-0">
              <span
                className="w-7 h-7 rounded-lg flex items-center justify-center shrink-0"
                style={{
                  backgroundColor: activeModule === "logs" ? "var(--bg-active)" : "transparent",
                  color: activeModule === "logs" ? "var(--accent)" : "var(--text-secondary)",
                }}
              >
                <ScrollText className="w-[17px] h-[17px]" />
              </span>
              <span className="truncate">日志</span>
            </span>
            {unreadErrorCount > 0 && (
              <span
                className="px-1.5 py-0.2 rounded-full text-[11px] font-bold tabular shrink-0"
                style={{ backgroundColor: "var(--danger)", color: "#FFFFFF" }}
              >
                {unreadErrorCount > 99 ? "99+" : unreadErrorCount}
              </span>
            )}
          </button>

          <div className="flex items-center justify-between gap-1 px-3 py-1.5 text-xs text-[var(--text-secondary)]">
            <span className="shrink-0">全局暂停</span>
            <kbd className="rounded-md border border-[var(--border-subtle)] bg-[var(--bg-panel)] px-1.5 py-0.5 font-semibold text-[var(--accent)] text-right break-all">{pauseKey}</kbd>
          </div>
          <button
            type="button"
            onClick={() => setActiveModule("settings")}
            className={`w-full h-10 px-3 rounded-xl border flex items-center gap-3 text-[14px] cursor-pointer ${
              activeModule === "settings" ? "" : "hover:bg-[var(--bg-hover)]"
            }`}
            style={{
              backgroundColor: activeModule === "settings" ? "var(--bg-panel)" : "transparent",
              borderColor: activeModule === "settings" ? "var(--border-strong)" : "transparent",
              color: activeModule === "settings" ? "var(--text-primary)" : "var(--text-secondary)",
              boxShadow: activeModule === "settings" ? "var(--shadow-card)" : "none",
              fontWeight: activeModule === "settings" ? 600 : 500,
            }}
          >
            <span
              className="w-7 h-7 rounded-lg flex items-center justify-center shrink-0"
              style={{
                backgroundColor: activeModule === "settings" ? "var(--bg-active)" : "transparent",
                color: activeModule === "settings" ? "var(--accent)" : "var(--text-secondary)",
              }}
            >
              <Settings className="w-[17px] h-[17px]" />
            </span>
            <span className="truncate">设置</span>
          </button>

          <button
            type="button"
            onClick={() => setActiveModule("about")}
            className={`w-full h-10 px-3 rounded-xl border flex items-center gap-3 text-[14px] cursor-pointer ${
              activeModule === "about" ? "" : "hover:bg-[var(--bg-hover)]"
            }`}
            style={{
              backgroundColor: activeModule === "about" ? "var(--bg-panel)" : "transparent",
              borderColor: activeModule === "about" ? "var(--border-strong)" : "transparent",
              color: activeModule === "about" ? "var(--text-primary)" : "var(--text-secondary)",
              boxShadow: activeModule === "about" ? "var(--shadow-card)" : "none",
              fontWeight: activeModule === "about" ? 600 : 500,
            }}
          >
            <span
              className="w-7 h-7 rounded-lg flex items-center justify-center shrink-0"
              style={{
                backgroundColor: activeModule === "about" ? "var(--bg-active)" : "transparent",
                color: activeModule === "about" ? "var(--accent)" : "var(--text-secondary)",
              }}
            >
              <Info className="w-[17px] h-[17px]" />
            </span>
            <span className="truncate">关于</span>
          </button>
        </div>
      </div>
    </aside>
  );
}
