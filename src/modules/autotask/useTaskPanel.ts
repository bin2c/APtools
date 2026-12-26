import { useCallback, useEffect, useState } from "react";
import {
  autoTaskBridge,
  DEFAULT_AUTO_TASK_STATUS,
  type AutoTaskCheckpoint,
  type AutoTaskStatus,
} from "@/services/autoTaskBridge";
import { useAppStore } from "@/stores/useAppStore";

export type TaskFamily =
  | "map_boss"
  | "silver_farm"
  | "homestead_dispatch"
  | "kibo_duel";

export function resolveTaskFamily(taskId: string | null | undefined): TaskFamily | null {
  const id = (taskId ?? "").trim();
  if (!id) return null;
  if (id.startsWith("map_boss") || id.startsWith("boss_farm")) return "map_boss";
  if (id.startsWith("silver_farm")) return "silver_farm";
  if (id.startsWith("kibo_duel")) return "kibo_duel";
  if (id.startsWith("homestead_")) return "homestead_dispatch";
  return null;
}

function emptyStatus(): AutoTaskStatus {
  return { ...DEFAULT_AUTO_TASK_STATUS, logs: [] };
}

// 每个自动任务独立的内存状态与日志槽位，互相严格隔离，不会串日志。
const scopedStatusStore: Record<TaskFamily, AutoTaskStatus> = {
  map_boss: emptyStatus(),
  silver_farm: emptyStatus(),
  homestead_dispatch: emptyStatus(),
  kibo_duel: emptyStatus(),
};

let globalActiveTaskId: string | null = null;
let globalRunning = false;
let bridgeSubscribed = false;
const listeners = new Set<() => void>();

function notifyListeners() {
  for (const fn of listeners) fn();
}

function ingestBridgeStatus(next: AutoTaskStatus) {
  globalRunning = Boolean(next.running);
  globalActiveTaskId = next.running ? next.activeTaskId : null;
  const family = resolveTaskFamily(next.activeTaskId);
  if (family) {
    scopedStatusStore[family] = {
      ...next,
      logs: Array.isArray(next.logs) ? [...next.logs] : [],
    };
  }
  // 如果当前有其他家族之前标着 running 但实际已被切换/停止，清理它们的 running 标记但保留各自日志。
  for (const key of Object.keys(scopedStatusStore) as TaskFamily[]) {
    if (key !== family && scopedStatusStore[key].running) {
      scopedStatusStore[key] = {
        ...scopedStatusStore[key],
        running: false,
      };
    }
  }
  notifyListeners();
}

function ensureBridgeSubscribed() {
  if (bridgeSubscribed) return;
  bridgeSubscribed = true;
  void autoTaskBridge.getStatus().then((st) => ingestBridgeStatus(st)).catch(() => {});
  void autoTaskBridge.subscribeUpdates((next) => ingestBridgeStatus(next));
}

export function useGlobalAutoTaskState() {
  const [, setTick] = useState(0);
  useEffect(() => {
    ensureBridgeSubscribed();
    const bump = () => setTick((t) => t + 1);
    listeners.add(bump);
    return () => {
      listeners.delete(bump);
    };
  }, []);
  return {
    running: globalRunning,
    activeTaskId: globalActiveTaskId,
  };
}

export function useTaskPanel(taskId: TaskFamily) {
  const notify = useAppStore((s) => s.notify);
  const emergencyHotkey = useAppStore((s) => s.settings.hotkeyEmergencyStop);

  const [, setTick] = useState(0);
  const [checkpoints, setCheckpoints] = useState<AutoTaskCheckpoint[]>([]);

  const refreshCheckpoints = useCallback(async () => {
    const cps = await autoTaskBridge.listCheckpoints();
    setCheckpoints(cps.filter((c) => resolveTaskFamily(c.taskId) === taskId || c.taskId === taskId));
  }, [taskId]);

  useEffect(() => {
    ensureBridgeSubscribed();
    let active = true;
    const bump = () => {
      if (!active) return;
      setTick((t) => t + 1);
      const st = scopedStatusStore[taskId];
      if (st.fsmState === "SUSPENDED_CHECKPOINT" || st.fsmState === "DONE") {
        void refreshCheckpoints();
      }
    };
    listeners.add(bump);
    void refreshCheckpoints();
    return () => {
      active = false;
      listeners.delete(bump);
    };
  }, [refreshCheckpoints, taskId]);

  const onStatus = useCallback(
    (next: AutoTaskStatus) => {
      const fam = resolveTaskFamily(next.activeTaskId) ?? taskId;
      scopedStatusStore[fam] = {
        ...next,
        logs: Array.isArray(next.logs) ? [...next.logs] : [],
      };
      globalRunning = Boolean(next.running);
      globalActiveTaskId = next.running ? next.activeTaskId : null;
      notifyListeners();
    },
    [taskId],
  );

  const handleStop = useCallback(async () => {
    const next = await autoTaskBridge.emergencyStop();
    ingestBridgeStatus(next);
    await refreshCheckpoints();
    notify("已停止并保存进度");
  }, [notify, refreshCheckpoints]);

  return {
    status: scopedStatusStore[taskId],
    onStatus,
    onStop: () => void handleStop(),
    checkpoints,
    onRefreshCheckpoints: refreshCheckpoints,
    emergencyHotkey,
  };
}
