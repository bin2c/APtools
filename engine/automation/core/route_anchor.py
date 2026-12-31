"""Local, content-addressed flight references. Routes only carry opaque IDs."""
import base64
import hashlib
import os
import re
from pathlib import Path

import cv2
import numpy as np

from ..perception.scene_match import SceneMatcher


def _folder():
    return Path(os.environ["APPDATA"]) / "com.aptools.desktop" / "route-scenes-v1"


def store_anchor(encoded):
    try:
        data = base64.b64decode(encoded, validate=True)
        key = hashlib.sha256(data).hexdigest()
        folder = _folder()
        folder.mkdir(parents=True, exist_ok=True)
        target = folder / (key + ".jpg")
        if not target.exists():
            target.write_bytes(data)
        return key
    except (ValueError, OSError, KeyError, TypeError):
        return None


def load_anchor(key):
    if not isinstance(key, str) or not re.fullmatch("[a-f0-9]{64}", key):
        return None
    try:
        with (_folder() / (key + ".jpg")).open("rb") as stream:
            data = stream.read(160001)
        if len(data) > 160000 or hashlib.sha256(data).hexdigest() != key:
            return None
        image = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_GRAYSCALE)
        if image is not None and image.shape == (270, 480):
            return image
    except (OSError, KeyError, cv2.error):
        pass
    return None


class EndpointProbe:
    """Require a changed view and two recent, distinct observations near the reference."""
    def __init__(self, key):
        self.image = load_anchor(key)
        self.last = None
        self.hits = 0
        self.matcher = None
        self.observe_altitude = os.getenv("APTOOLS_VISION_FLIGHT_SHADOW") == "1"
        self._baseline = None
        self._latest = None
        self._live_seq = None

    def check(self, before, live, now):
        seq = getattr(live, "seq", None)
        if self.image is None or seq is None or before is None:
            return False
        if self.last:
            if seq <= self.last[0] or now - self.last[1] < .16:
                return False
            if now - self.last[1] > .5:
                self.hits = 0
        self.last = seq, now
        try:
            if self.matcher is None:
                self.matcher = SceneMatcher(max_features=320)
                if self.near(before):
                    self.image = None
                    return False
            if self.observe_altitude:
                self._baseline = before
                self._latest = live
                self._live_seq = seq
            self.hits = self.hits + 1 if self.near(live) else 0
            return self.hits >= 2
        except (cv2.error, ValueError, TypeError, AttributeError):
            self.image = None
            return False

    def near(self, frame):
        m = self.matcher.match(self.image, frame.image)
        return (m.status == "matched" and m.inliers >= 20 and m.coverage >= .04
                and abs(m.rotation_deg) <= 3 and abs(m.shift_x) <= 8
                and abs(m.shift_y) <= 5 and m.parallax <= 2.5)

    def take_shadow_pair(self):
        """Detach immutable frame references once. Matching runs outside the input loop."""
        if not self.observe_altitude or self.image is None or self._latest is None:
            return None
        pair = (self.image, self._baseline, self._latest, self._live_seq, self.hits)
        self._baseline = self._latest = None
        return pair
