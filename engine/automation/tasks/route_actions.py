"""Reusable route segment actions (collect F-spam) and prompt detection glue."""

from __future__ import annotations

from typing import Any

from ..perception.nav_vision import InteractDetector


class CollectAction:
    """Dismount once, then tap F until the interact prompt disappears or timeout."""

    def __init__(self, task: Any):
        self.task = task
        cfg = task.nav_cfg.get("collect", {})
        self.cfg = cfg
        self.key = str(cfg.get("key", "F"))
        self.hold = float(cfg.get("hold_sec", 0.05))
        self.interval = float(cfg.get("interval_sec", 0.32))
        self.timeout = float(cfg.get("timeout_sec", 12.0))
        self.min_taps = int(cfg.get("min_taps", 2))
        self.stop_when_gone = bool(cfg.get("stop_when_prompt_gone", True))
        self.detector = InteractDetector({
            "roi": cfg.get("prompt_roi", [0.588, 0.495, 0.752, 0.552]),
            "key_roi": cfg.get("key_roi"),
            "white_s_max": cfg.get("white_s_max", 60), "white_v_min": cfg.get("white_v_min", 185),
            "min_white_ratio": cfg.get("min_white_ratio", 0.25),
            "max_white_ratio": cfg.get("max_white_ratio", 1.0),
            "key_white_min": cfg.get("key_white_min", 0.0),
            "key_white_max": cfg.get("key_white_max", 1.0),
            "template": cfg.get("template"),
        })
        self.deadline = 0.0
        self.next_tap_at = 0.0
        self.taps = 0
        self.saw_prompt = False
        self.aborted = False
        self.finished = False

    def start(self, ctx: Any, segment: Any) -> str:
        now = self.task.clock()
        self.deadline = now + self.timeout
        self.next_tap_at = now
        self.taps = 0
        self.saw_prompt = False
        self.aborted = False
        self.finished = False
        self.task._release_motion()
        controller = getattr(self.task, "mount_controller", None)
        if controller is not None:
            try:
                result = controller.ensure_mode("walk")
            except Exception as exc:
                self.task._emit("collect", stage="dismount", ok=False, reason=str(exc))
                return "failed"
            ok = bool(getattr(result, "ok", result is True))
            reason = str(getattr(result, "reason", "") or "")
            self.task._emit("collect", stage="dismount", ok=ok, reason=reason, action=getattr(segment, "action", "collect"))
            if not ok and (reason.startswith("emergency") or reason.startswith("interrupted")):
                self.aborted = True
                return "aborted"
        return "started"

    def tick(self, ctx: Any) -> str | None:
        task = self.task
        if self.aborted:
            return "aborted"
        if self.finished:
            return "done"
        now = task.clock()
        frame = task._latest_frame(ctx, timeout=0.025)
        prompt: bool | None = None
        if frame is not None:
            prompt = bool(self.detector.detect(frame.image).present)
        if prompt is True:
            self.saw_prompt = True
        if prompt is False and self.saw_prompt and self.taps >= self.min_taps and self.stop_when_gone:
            self.finished = True
            task._emit("collect", stage="finished", taps=self.taps, reason="prompt_gone")
            return "done"
        if now >= self.deadline:
            self.finished = True
            task._emit("collect", stage="timeout", taps=self.taps)
            return "timeout"
        if now >= self.next_tap_at:
            try:
                task.backend.tap_key(self.key, hold=self.hold)
            except Exception:
                task.backend.keyguard.release_all()
                return "aborted"
            self.taps += 1
            self.next_tap_at = now + self.interval
        return None
