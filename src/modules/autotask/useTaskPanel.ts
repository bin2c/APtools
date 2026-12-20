import { useCallback, useEffect, useState } from "react";
import {
  autoTaskBridge,
  DEFAULT_AUTO_TASK_STATUS,
  type AutoTaskCheckpoint,
  type AutoTaskStatus,
} from "@/services/autoTaskBridge";
import { useAppStore } from "@/stores/useAppStore";

export function useTaskPanel(taskId: "map_boss" | "silver_farm") {
  const notify = useAppStore((s) => s.notify);
  const emergencyHotkey = useAppStore((s) => s.settings.hotkeyEmergencyStop);

  const [status, setStatus] = useState<AutoTaskStatus>(DEFAULT_AUTO_TASK_STATUS);
  const [checkpoints, setCheckpoints] = useState<AutoTaskCheckpoint[]>([]);

  const refreshCheckpoints = useCallback(async () => {
    const cps = await autoTaskBridge.listCheckpoints();
    setCheckpoints(cps.filter((c) => c.taskId === taskId));
  }, [taskId]);

  useEffect(() => {
    let active = true;
    void autoTaskBridge.getStatus().then((st) => {
      if (active) setStatus(st);
    });
    void refreshCheckpoints();

    let unlisten: (() => void) | null = null;
    void autoTaskBridge
      .subscribeUpdates((next) => {
        if (!active) return;
        setStatus(next);
        if (next.fsmState === "SUSPENDED_CHECKPOINT" || next.fsmState === "DONE") {
          void refreshCheckpoints();
        }
      })
      .then((fn) => {
        if (!active) fn();
        else unlisten = fn;
      });
    return () => {
      active = false;
      if (unlisten) unlisten();
    };
  }, [refreshCheckpoints]);

  const handleStop = async () => {
    const next = await autoTaskBridge.emergencyStop();
    setStatus(next);
    await refreshCheckpoints();
    notify("已停止并保存进度");
  };

  return { status, onStatus: setStatus, onStop: () => void handleStop(), checkpoints,
    onRefreshCheckpoints: refreshCheckpoints, emergencyHotkey };
}
