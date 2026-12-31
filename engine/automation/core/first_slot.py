"""One-slot combat policy shared by the boss and field rotations."""


class FirstSlot:
    def __init__(self, raw):
        self.mode = ""
        if raw.startswith("solo:"):
            self.mode = raw[5:]
            if self.mode not in ("auto", "heavy", "basic"):
                raise ValueError("未知的一号位攻击方式")
        self.next_request = 0.0
        self.unknown_since = None
        self.requested_slot1 = False
        self.last_ready = False

    def reset(self):
        self.unknown_since = None
        self.requested_slot1 = False
        self.last_ready = False

    def shift_timers(self, paused_sec: float):
        if self.next_request > 0.0:
            self.next_request += paused_sec
        if self.unknown_since is not None:
            self.unknown_since += paused_sec

    def specs(self):
        return ["auto" if self.mode == "auto" else self.mode, "off", "off"]

    def ready(self, snap, now, tap):
        # Prefer affirmative HUD confirmation (active_slot == 1). If the right-side badge
        # is unreadable (active_slot is None) due to glare/resolution/single-slot party,
        # fall back to allowing slot-1 attacks once "1" has been pressed and active_slot
        # stays non-conflicting (never 2/3) for 1.5s while slot 1 is alive.
        if snap is None or snap.loading:
            self.last_ready = False
            return False
        alive = snap.party.get("alive_slots_raw", snap.party.get("alive_slots", ()))
        if 1 not in alive:
            self.unknown_since = None
            self.last_ready = False
            return False
        active = getattr(snap, "active_slot", None)
        if active == 1:
            self.unknown_since = None
            self.last_ready = True
            return True
        if active in (2, 3):
            self.unknown_since = None
            self.last_ready = False
            if now >= self.next_request:
                tap("1", hold=0.05)
                self.requested_slot1 = True
                self.next_request = now + 1.25
            return False
        # active is None: press "1" if not recently pressed, and track unknown duration.
        if now >= self.next_request:
            tap("1", hold=0.05)
            self.requested_slot1 = True
            self.next_request = now + 1.25
        if self.unknown_since is None:
            self.unknown_since = now
        if self.requested_slot1 and (now - self.unknown_since >= 1.5):
            self.last_ready = True
            return True
        self.last_ready = False
        return False
