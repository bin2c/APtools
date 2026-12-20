import { useCallback, useEffect, useState } from "react";
import { starSnapshotBridge } from "@/services/starSnapshotBridge";
import type { StarCalendarSnapshot } from "@/types/app";

export function useStarCalendarSnapshots(activeUid: string) {
  const [snapshots, setSnapshots] = useState<StarCalendarSnapshot[]>([]);

  const loadSnapshots = useCallback(async () => {
    try {
      const list = await starSnapshotBridge.listStarCalendarSnapshots();
      setSnapshots(list);
    } catch {
      // A missing desktop bridge in preview mode simply means no snapshots yet.
    }
  }, [activeUid]);

  useEffect(() => {
    let active = true;
    void loadSnapshots();
    let unlisten: (() => void) | null = null;
    void starSnapshotBridge.subscribeSnapshotsUpdated(() => {
      if (active) void loadSnapshots();
    }).then((fn) => {
      if (!active) fn();
      else unlisten = fn;
    });
    return () => {
      active = false;
      if (unlisten) unlisten();
    };
  }, [loadSnapshots]);

  return { snapshots, refreshSnapshots: loadSnapshots };
}
