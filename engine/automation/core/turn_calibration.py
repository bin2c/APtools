"""Persistent mouse-turn calibration shared across flight, shiny clear-site, and boss tasks.

Absorbed from AzurAssistant's ``FlightTurnCalibration``: persists calibrated degrees-per-mouse-count
(``deg_per_count``) under ``%APPDATA%/com.aptools.desktop/automation/turn_calibration.json`` so
different mouse DPI / in-game camera sensitivity settings self-calibrate once and stay accurate
across sessions.
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path

DEFAULT_DEG_PER_COUNT = 90.0 / 1170.0  # ~0.07692 deg per relative mouse count
MIN_DEG_PER_COUNT = 0.025
MAX_DEG_PER_COUNT = 0.25


def default_calibration_path() -> Path:
    if os.environ.get("PYTEST_CURRENT_TEST"):
        import tempfile
        return Path(tempfile.gettempdir()) / "aptools_pytest_turn_calibration.json"
    env = os.environ.get("APTOOLS_DATA_DIR")
    base = Path(env) if env else (Path(os.environ.get("APPDATA") or Path.home()) / "com.aptools.desktop")
    return base / "automation" / "turn_calibration.json"


class TurnCalibrationStore:
    """EMA-smoothed persistent yaw/camera turn calibration."""

    def __init__(self, path: Path | str | None = None):
        self.path = Path(path) if path is not None else default_calibration_path()

    def load(self, default: float = DEFAULT_DEG_PER_COUNT) -> float:
        try:
            if not self.path.is_file():
                return float(default)
            data = json.loads(self.path.read_text(encoding="utf-8"))
            val = float(data.get("deg_per_count", default))
            if MIN_DEG_PER_COUNT <= val <= MAX_DEG_PER_COUNT:
                return val
        except Exception:
            pass
        return float(default)

    def update(self, measured_deg_per_count: float, *, alpha: float = 0.40) -> float:
        measured = float(measured_deg_per_count)
        if not (MIN_DEG_PER_COUNT <= measured <= MAX_DEG_PER_COUNT):
            return self.load()
        prev = self.load()
        samples = 0
        try:
            if self.path.is_file():
                old = json.loads(self.path.read_text(encoding="utf-8"))
                samples = int(old.get("samples", 0))
        except Exception:
            samples = 0
        # First sample snaps faster; subsequent samples use smooth EMA.
        w = 0.70 if samples == 0 else max(0.10, min(0.80, float(alpha)))
        blended = (1.0 - w) * prev + w * measured
        blended = max(MIN_DEG_PER_COUNT, min(MAX_DEG_PER_COUNT, blended))
        payload = {
            "deg_per_count": round(blended, 6),
            "samples": samples + 1,
            "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.replace(self.path)
        except OSError:
            pass
        return blended
