import { useEffect, useState } from "react";
import {BookOpen,
  Bot,
  CalendarDays,
  Clock,
  Database,
  Info,
  LayoutDashboard,
  Map,
  RefreshCw,
  ScrollText,
  Settings,
  Sparkles,
  Sword,
  Users,
  Zap } from "lucide-react";
import type { NavModuleId } from "@/types/app";
import { useAppStore } from "@/stores/useAppStore";
import { projectStamina } from "@/utils/gameTime";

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
      { id: "stamina", label: "体力日程", icon: Clock },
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
    ],
  },
];

export function Sidebar() {
  const pauseKey = useAppStore(s => s.settings.hotkeyEmergencyStop);
  const collapsed = useAppStore((s) => s.sidebarCollapsed);
  const activeModule = useAppStore((s) => s.activeModule);
  const setActiveModule = useAppStore((s) => s.setActiveModule);
  const staminaProfile = useAppStore((s) => s.staminaProfile);
  const staminaSync = useAppStore((s) => s.staminaSync);
  const updatingResources = useAppStore((s) => s.updatingResources);
  const runResourceAutoUpdate = useAppStore((s) => s.runResourceAutoUpdate);
  const unreadErrorCount = useAppStore((s) => s.unreadErrorCount);

  const [nowMs, setNowMs] = useState(() => Date.now());
  useEffect(() => {
    const id = window.setInterval(() => setNowMs(Date.now()), 15_000);
    return () => window.clearInterval(id);
  }, []);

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

  const proj = projectStamina(
    staminaProfile.currentValue,
    staminaProfile.maxValue,
    staminaProfile.regenSeconds,
    staminaProfile.anchorUtcMs,
    nowMs,
  );
  const pct = Math.min(100, Math.round((proj.current / Math.max(1, proj.max)) * 100));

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

      {/* Bottom-Left Utility Stack: Stamina Mini Card + Logs + Settings */}
      <div className="px-2.5 pt-3 space-y-2 border-t border-[var(--border-subtle)]">
        <div
          role="button"
          tabIndex={0}
          onClick={() => setActiveModule("stamina")}
          onKeyDown={(e) => {
            if (e.key === "Enter" || e.key === " ") {
              e.preventDefault();
              setActiveModule("stamina");
            }
          }}
          className="w-full rounded-xl border p-3 text-left transition-colors hover:border-[var(--accent)] cursor-pointer space-y-2 backdrop-blur-md"
          style={{
            backgroundColor: "var(--glass-panel)",
            borderColor: "var(--border-subtle)",
            boxShadow: "var(--glass-highlight), var(--shadow-card)",
          }}
        >
            <div className="flex items-center justify-between gap-1.5 text-[12.5px]">
              <span className="flex items-center gap-1 font-semibold text-[var(--text-primary)]">
                <Zap className="w-3.5 h-3.5 text-[var(--accent)]" />
                <span>体力</span>
              </span>
              <div className="flex items-center gap-1.5">
                <span
                  className="text-[11.5px] font-medium"
                  style={{
                    color:
                      staminaSync.state === "calibrated"
                        ? "var(--success)"
                        : staminaSync.running
                          ? "var(--accent)"
                          : "var(--text-muted)",
                  }}
                >
                  {staminaSync.state === "calibrated"
                    ? "已校准"
                    : staminaSync.running
                      ? "同步中"
                      : "推算"}
                </span>
                <button
                  type="button"
                  disabled={updatingResources}
                  onClick={(e) => {
                    e.stopPropagation();
                    void runResourceAutoUpdate();
                  }}
                  title={`一键更新体力与委托数据（按 ${pauseKey} 可暂停）`}
                  className="h-5.5 px-1.5 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-elevated)] hover:border-[var(--accent)] hover:text-[var(--accent)] text-[11px] font-medium text-[var(--text-secondary)] flex items-center gap-1 disabled:opacity-50 cursor-pointer"
                >
                  <RefreshCw className={`w-3 h-3 ${updatingResources ? "animate-spin" : ""}`} />
                  <span>{updatingResources ? "更新" : "更新"}</span>
                </button>
              </div>
            </div>
            <div className="flex items-baseline justify-between tabular">
              <span className="text-[18px] font-bold text-[var(--text-primary)] leading-none">
                {proj.current}
                <span className="text-[12.5px] font-normal text-[var(--text-muted)]">
                  {" "}
                  / {proj.max}
                </span>
              </span>
              <span className="text-[12px] text-[var(--text-muted)]">{pct}%</span>
            </div>
            <div className="h-1.5 w-full rounded-full bg-[var(--bg-elevated)] overflow-hidden">
              <div
                className="h-full rounded-full transition-[width] duration-300"
                style={{
                  width: `${pct}%`,
                  backgroundColor:
                    proj.isFull
                      ? "var(--danger)"
                      : proj.current >= staminaProfile.alertThreshold
                        ? "var(--warning)"
                        : "var(--accent)",
                }}
              />
            </div>
          </div>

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
