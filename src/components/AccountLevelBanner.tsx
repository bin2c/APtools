import { Home, Sparkles } from "lucide-react";
import type { WeeklyResourceSnapshot } from "@/types/stamina";

interface AccountLevelBannerProps {
  weekly: WeeklyResourceSnapshot | null;
  uid?: string;
  compact?: boolean;
  onClick?: () => void;
}

/**
 * 玩家名片风格的账号等级 / 经验条 / 家园等级展示条（对齐游戏 ESC → 头像名片 UI）。
 */
export function AccountLevelBanner({
  weekly,
  uid,
  compact = false,
  onClick,
}: AccountLevelBannerProps) {
  const accountName = weekly?.accountName?.trim() || null;
  const accountLevel = weekly?.accountLevel ?? null;
  const exp = weekly?.accountExp ?? null;
  const expMax = weekly?.accountExpMax ?? null;
  const homeLevel = weekly?.homeLevel ?? null;

  const hasExp = exp !== null && expMax !== null && expMax > 0;
  const expPct = hasExp
    ? Math.max(0, Math.min(100, Math.round((exp / expMax) * 100)))
    : 0;

  const Container = onClick ? "button" : "div";

  return (
    <Container
      {...(onClick ? { type: "button" as const, onClick } : {})}
      className={`shrink-0 w-full rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-panel)] ${
        compact ? "px-4 py-3" : "px-5 py-3.5"
      } flex items-center justify-between gap-4 text-left transition-colors ${
        onClick ? "hover:border-[var(--border-strong)] cursor-pointer" : ""
      }`}
    >
      {/* 左侧：玩家名字（在等级上方） + 账号等级 + EXP 进度条 */}
      <div className="flex-1 min-w-0 space-y-1.5">
        {/* 玩家游戏 ID（昵称）行：显示在等级正上方 */}
        <div className="flex items-center gap-2 min-w-0">
          <span
            className={`${
              compact ? "text-[14px]" : "text-[15.5px]"
            } font-bold text-[var(--text-primary)] truncate`}
          >
            {accountName || "未识别玩家名"}
          </span>
          {!compact && (
            <span className="text-[11.5px] px-2 py-0.5 rounded-md bg-[var(--bg-elevated)] text-[var(--text-muted)] tabular shrink-0">
              {uid && uid !== "default" ? `UID ${uid}` : "UID 待识别"}
            </span>
          )}
        </div>

        <div className="flex flex-wrap items-baseline justify-between gap-2">
          <div className="flex items-baseline gap-2.5">
            <span
              className={`${
                compact ? "text-[17px]" : "text-[19px]"
              } font-bold text-[var(--text-primary)] tracking-tight tabular`}
            >
              {accountLevel !== null ? `Lv.${accountLevel}` : "Lv.--"}
            </span>
            <span className="text-[12px] font-medium text-[var(--text-muted)] inline-flex items-center gap-1">
              <Sparkles className="w-3.5 h-3.5 text-[#38BDF8]" />
              <span>账号等级</span>
            </span>
          </div>

          <div className="flex items-baseline gap-1.5 tabular">
            <span className="text-[11px] font-semibold tracking-wider text-[#38BDF8]">
              EXP
            </span>
            <span className="text-[14px] font-bold text-[#38BDF8]">
              {hasExp ? exp.toLocaleString() : "--"}
            </span>
            <span className="text-[12px] text-[var(--text-muted)]">
              /{hasExp ? expMax.toLocaleString() : "--"}
            </span>
          </div>
        </div>

        {/* 青蓝渐变经验条（对齐游戏名片进度条） */}
        <div className="h-2 w-full rounded-full bg-[var(--bg-elevated)] overflow-hidden">
          <div
            className="h-full rounded-full transition-[width] duration-300"
            style={{
              width: `${expPct}%`,
              background: "linear-gradient(90deg, #38BDF8 0%, #67E8F9 100%)",
            }}
          />
        </div>
      </div>

      {/* 分隔线 */}
      <div className="h-10 w-px bg-[var(--border-subtle)] shrink-0" />

      {/* 右侧：家园等级金色圆环徽章 */}
      <div className="shrink-0 flex items-center gap-2.5">
        <div className="text-right">
          <div className="text-[11.5px] font-medium text-[var(--text-secondary)] flex items-center justify-end gap-1">
            <Home className="w-3 h-3 text-[#D97706]" />
            <span>家园等级</span>
          </div>
          {!compact && (
            <div className="text-[11px] text-[var(--text-muted)] mt-0.5">
              {homeLevel !== null ? "已同步" : "待同步"}
            </div>
          )}
        </div>
        <div
          className={`${
            compact ? "w-10 h-10 text-[15px]" : "w-11 h-11 text-[16px]"
          } rounded-full border-2 flex items-center justify-center font-bold tabular shrink-0`}
          style={{
            borderColor: "#EAB308",
            backgroundColor: "rgba(234, 179, 8, 0.14)",
            color: "#CA8A04",
          }}
          title={homeLevel !== null ? `家园等级 ${homeLevel}` : "点击更新数据后自动识别家园等级"}
        >
          {homeLevel !== null ? homeLevel : "--"}
        </div>
      </div>
    </Container>
  );
}
