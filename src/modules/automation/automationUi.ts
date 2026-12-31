import type { AutomationSessionInfo } from "@/types/automation";
import { sessionStateLabel } from "./routeEditorMath";

export const REGION_NAMES: Record<string, string> = { xysg: "新芽山谷", fls: "弗利斯", xll: "星落林" };
export const CLASS_OPTIONS: Array<{ value: string; label: string }> = [
  { value: "auto", label: "通用" },
  { value: "onslaught", label: "猛攻" },
  { value: "break", label: "破防" },
  { value: "burst", label: "爆发" },
  { value: "amplify", label: "增幅" },
  { value: "support", label: "辅助" },
];

export function errorText(error: unknown): string {
  if (error instanceof Error) return error.message;
  if (typeof error === "string") return error;
  return "操作没有成功，请稍后再试";
}

export function routeOptionLabel(name: string, region: string, count: number): string {
  return `${name}（${REGION_NAMES[region] ?? region} · ${count} 个路点）`;
}

export function sessionStatusText(session: AutomationSessionInfo): string {
  const status = session.lastStatus ?? {};
  const message = typeof status.message === "string" ? status.message : "";
  if (message) return message;
  if (typeof status.round === "number") {
    const waypoint = typeof status.waypoint === "number" ? ` · 第 ${status.waypoint + 1} 个路点` : "";
    const total = typeof status.totalRounds === "number" ? ` / 共 ${status.totalRounds} 轮` : "";
    return `第 ${status.round}${total} 轮${waypoint}`;
  }
  if (typeof status.boss === "string") {
    const meters = typeof status.meters === "number" ? ` · 距离 ${status.meters} 米` : "";
    return `${status.boss}${meters}`;
  }
  return sessionStateLabel(session.state);
}

export function checkpointText(session: AutomationSessionInfo): string {
  const cp = session.lastCheckpoint;
  if (!cp) return "";
  const step = typeof cp.stepIndex === "number" ? cp.stepIndex : null;
  const total = typeof cp.totalSteps === "number" ? cp.totalSteps : null;
  if (step !== null && total !== null) {
    const progressState = typeof cp.state === "string" ? cp.state : "";
    const suffix = progressState === "DONE" ? " · 已完成" : "";
    return `进度 ${Math.min(step + (suffix ? 1 : 0), total)} / ${total}${suffix}`;
  }
  return "";
}
