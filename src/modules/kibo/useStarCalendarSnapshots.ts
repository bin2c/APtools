import { useCallback, useEffect, useRef, useState } from "react";
import { starSnapshotBridge } from "@/services/starSnapshotBridge";
import type { StarCalendarSnapshot } from "@/types/app";

export function useStarCalendarSnapshots(activeUid: string) {
  const [snapshots, setSnapshots] = useState<StarCalendarSnapshot[]>([]);

  const request = useRef(0);
  const loadSnapshots = useCallback(async () => {
    const seq = ++request.current;
    try {
      const list = await starSnapshotBridge.listStarCalendarSnapshots();
      if (seq !== request.current) return;
      const own = list.filter(s => s.uid === (activeUid.trim() || "default"));
      setSnapshots(prev => JSON.stringify(prev) === JSON.stringify(own) ? prev : own);
    } catch {
      // A missing desktop bridge in preview mode simply means no snapshots yet.
    }
  }, [activeUid]);

  useEffect(() => {
    let active = true;
    setSnapshots([]);
    void loadSnapshots();
    const poll = () => { if (!document.hidden) void loadSnapshots(); };
    window.addEventListener("focus", poll);
    const timer = window.setInterval(poll, 10000);
    let unlisten: (() => void) | null = null;
    void starSnapshotBridge.subscribeSnapshotsUpdated(() => {
      if (active) void loadSnapshots();
    }).then((fn) => {
      if (!active) fn();
      else unlisten = fn;
    });
    return () => {
      ++request.current;
      window.clearInterval(timer);
      window.removeEventListener("focus", poll);
      active = false;
      if (unlisten) unlisten();
    };
  }, [loadSnapshots]);

  return { snapshots, refreshSnapshots: loadSnapshots };
}
