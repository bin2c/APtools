"""Map-boss defense. Read the existing capture without advancing the navigator's frame cursor."""
from __future__ import annotations

import math
import threading
from queue import Empty, SimpleQueue

from .boss_io import is_backend_foreground
from ..perception.combat_flash import read_combat_flash


class BossDefense:
    def __init__(self, bus, backend, clock, stop, session, report, enabled):
        self.cap = getattr(bus, "cap", None)
        self.backend, self.clock, self.stop = backend, clock, stop
        self.session, self.report, self.enabled = session, report, enabled
        self.done = threading.Event()
        self.pending = threading.Event()
        self.hand = threading.Lock()
        self.messages = SimpleQueue()
        self.thread = None
        self.interval = getattr(self.cap, "frame_interval", None)
        self.until = self.last_frame = self.seen = self.sent = float("-inf")
        self.color = None
        self.samples = self.red = self.yellow = self.errors = 0

    def __enter__(self):
        if self.enabled and self.cap is not None:
            self.thread = threading.Thread(target=self._watch, daemon=True, name="boss-flash")
            self.thread.start()
            if isinstance(self.interval, (int, float)):
                self.cap.frame_interval = min(self.interval, .015)
        return self

    def __exit__(self, *_):
        self.done.set()
        if self.thread:
            self.thread.join()
            if isinstance(self.interval, (int, float)):
                self.cap.frame_interval = self.interval
        self.flush()
        if self.enabled:
            self.report(f"闪反统计 · 检查 {self.samples} 帧，红光闪避 {self.red} 次，黄光弹反 {self.yellow} 次，异常 {self.errors} 次",
                        {"flashFrames": self.samples, "red": self.red, "yellow": self.yellow, "errors": self.errors})

    def flush(self):
        while True:
            try:
                msg, fields = self.messages.get_nowait()
            except Empty:
                return
            self.report(msg, fields)

    def disarm(self):
        self.until = float("-inf")

    def active(self):
        return (not self.done.is_set() and not self.stop.is_set()
                and not getattr(self.session, "cancelled", False)
                and not getattr(self.session, "paused", False)
                and is_backend_foreground(self.backend))

    def update(self, frame, engaged):
        self.flush()
        if not self.enabled or not engaged:
            self.disarm()
            return
        self.until = getattr(frame, "ts", self.clock()) + .45
        if not self.thread:
            self.sample(getattr(frame, "ts", self.clock()), frame.image)

    def _watch(self):
        while not self.done.wait(.008):
            if self.clock() > self.until:
                continue
            if not self.active():
                self.disarm()
                continue
            sample = self.cap.latest
            if sample is not None:
                self.sample(*sample)

    def sample(self, stamp, image):
        if not self.enabled or stamp <= self.last_frame or not math.isfinite(stamp):
            return
        self.last_frame = stamp
        now = self.clock()
        if not 0 <= now - stamp <= .16 or now > self.until or not self.active():
            return
        try:
            self.samples += 1
            color = read_combat_flash(image)
            if not color:
                return
            repeated = self.color == color and stamp - self.seen <= .20
            self.color, self.seen = color, stamp
            if repeated:
                return
            self.pending.set()
            with self.hand:
                now = self.clock()
                if now - stamp > .16 or now > self.until or not self.active():
                    self.color = None
                    return
                if color == "red":
                    self.backend.tap_key("SHIFT", hold=.08)
                    self.red += 1
                    label = "红光闪避 · Shift"
                else:
                    self.backend.click("right", hold=.08)
                    self.yellow += 1
                    label = "黄光弹反 · 右键"
                self.sent = self.clock()
                ms = round((now - stamp) * 1000)
                self.messages.put((f"{label} 已发送 · 采集至输入请求 {ms} ms", {"flash": color, "delayMs": ms}))
        except Exception as exc:
            self.color = None
            self.errors += 1
            if self.errors <= 3:
                self.messages.put((f"闪反检测或输入异常 · {exc}", {"flashError": type(exc).__name__}))
        finally:
            self.pending.clear()

    def heavy(self, hold):
        self.hold("left", hold)

    def hold(self, key, hold):
        """Release a held attack or movement before a counter key goes down."""
        mouse = key == "left"
        if not self.thread or hold < .15:
            action = self.backend.click if mouse else self.backend.tap_key
            action(key, hold=hold)
            return True
        with self.hand:
            start = self.clock()
            if self.pending.is_set() or start - self.sent < .18 or not self.active():
                return False
            if start <= self.until:
                self.until = max(self.until, start + hold)
            down = self.backend.mouse_down if mouse else self.backend.key_down
            up = self.backend.mouse_up if mouse else self.backend.key_up
            down(key)
            try:
                while self.clock() - start < hold:
                    if not self.active() or self.pending.wait(.008):
                        return False
                    sample = self.cap.latest
                    if sample is None or self.clock() - sample[0] > .35:
                        self.disarm()
                        return False
                    if self.session:
                        self.session.touch()
                return True
            finally:
                up(key)
