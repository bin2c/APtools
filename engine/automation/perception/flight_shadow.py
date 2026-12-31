"""Bounded, read-only flight observations. Never touch input or navigation state."""
import json
import os
from pathlib import Path
import time
from threading import BoundedSemaphore, Thread
from .scene_match import SceneMatcher, compare_altitude

_slot = BoundedSemaphore(1)


def evaluate_pair(pair, direction, evidence):
    reference, before, live, seq, hits = pair
    matcher = SceneMatcher(max_features=320)
    initial = matcher.match_for_altitude(reference, before.image)
    final = matcher.match_for_altitude(reference, live.image)
    comparison = compare_altitude(initial, final, trial_direction=direction)
    recovery = {}
    if comparison.status == "unknown" and os.getenv("APTOOLS_XFEAT_MODEL"):
        try:
            from .xfeat_locator import recover
            candidate = recover(reference, before.image, live.image, direction)
            if candidate is not None:
                recovery = dict(verdict=candidate.status, common=candidate.common_inliers,
                                detail=candidate.reason)
        except Exception as exc:
            recovery = dict(verdict="unavailable", detail=type(exc).__name__)
    verified = comparison.status == "verified"
    # Compare visible alignment only. A timer release may have just one near frame.
    return dict(xfeat=recovery, frameSeq=seq, direction=direction, originalEvidence=evidence,
                nearHits=hits, originalNear=hits > 0, common=comparison.common_inliers,
                beforeResidual=comparison.before_parallax, afterResidual=comparison.after_parallax,
                verdict=comparison.status, detail=comparison.reason,
                comparison=("inconclusive" if comparison.status == "unknown" else
                            "agree" if verified == (hits > 0) else "disagree"))


def write_result(action_id, fields):
    folder = Path(os.environ["APPDATA"]) / "com.aptools.desktop" / "automation_logs"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"flight-shadow-{os.getpid()}.jsonl"
    with path.open("a", encoding="utf8") as stream:
        stream.write(json.dumps(dict(ts=time.time(), actionId=action_id, **fields), allow_nan=False)+"\n")


def submit_pair(pair, action_id, direction, evidence):
    if not _slot.acquire(blocking=False):
        return False

    def run():
        try:
            try:
                fields = evaluate_pair(pair, direction, evidence)
            except Exception as exc:
                fields = dict(verdict="unknown", detail=type(exc).__name__, comparison="inconclusive")
            write_result(action_id, fields)
        except (OSError, KeyError, TypeError, ValueError):
            pass
        finally:
            _slot.release()

    try:
        Thread(target=run, daemon=True, name="flight-shadow").start()
    except Exception:
        _slot.release()
        raise
    return True
