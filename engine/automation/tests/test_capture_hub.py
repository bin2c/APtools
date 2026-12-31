from __future__ import annotations

import json
import time

import numpy as np
import pytest

from engine.automation.backends.capture_hub import (
    BlackBox, CaptureHub, Frame, RingBuffer, SyntheticFrameSource,
)
from engine.automation.tests.conftest import FakeClock


def frame_image(value: int = 40, shape=(64, 96, 3)):
    return np.full(shape, value, dtype=np.uint8)


def test_ring_is_time_bounded_and_memory_bounded(clock):
    ring = RingBuffer(window_seconds=5.0, max_fps=100.0, clock=clock)
    for i in range(60):
        frame = Frame(seq=i, ts=clock(), wall=1000 + clock(), image=frame_image(i))
        ring.append(frame)
        clock.advance(0.5)
    # t=1000..1029.5 -> entries in (1024.5, 1029.5]
    assert 8 <= len(ring) <= 12
    assert ring.bytes_used > 0
    ring.advance = None
    ring.prune(clock())
    assert len(ring) <= 10


def test_ring_evicts_when_over_byte_budget(clock):
    ring = RingBuffer(window_seconds=100.0, max_fps=100.0, max_bytes=2048, max_long_side=64, clock=clock)
    for i in range(40):
        ring.append(Frame(seq=i, ts=clock(), wall=0, image=frame_image((i * 7) % 255)))
        clock.advance(0.1)
    assert ring.bytes_used <= 2048
    assert ring.dropped > 0


def test_capture_once_shares_one_frame_and_is_fast(clock):
    source = SyntheticFrameSource([frame_image(10), frame_image(20)], clock=clock)
    hub = CaptureHub(source, clock=clock, blackbox_dir="/nonexistent-should-not-write")
    first = hub.capture_once()
    second = hub.capture_once()
    assert first.seq == 1 and second.seq == 2
    assert hub.latest() is second
    assert not second.image.flags.writeable
    stats = hub.stats()
    assert stats["frames"] == 2
    assert stats["grab_ms_p95"] < 8.0, stats


def test_capture_under_8ms_for_1080p_overhead(clock):
    image = np.zeros((1080, 1920, 3), dtype=np.uint8)
    source = SyntheticFrameSource([image], clock=clock)
    ring = RingBuffer(window_seconds=5.0, max_fps=0.0, max_long_side=480, jpeg_quality=40, clock=clock)
    hub = CaptureHub(source, clock=clock, ring=ring, blackbox_dir="/nonexistent")
    for _ in range(30):
        clock.advance(0.02)
        hub.capture_once()
    assert hub.stats()["grab_ms_p95"] < 8.0, hub.stats()


def test_blackbox_writes_ring_state_stack_and_after_frames(clock, tmp_path):
    ring = RingBuffer(window_seconds=5.0, max_fps=100.0, clock=clock)
    states = ["auto_route", "follow"]
    box = BlackBox(ring, tmp_path, after_seconds=0.2, clock=clock, state_provider=lambda: states)
    hub = CaptureHub(SyntheticFrameSource([frame_image(30)], clock=clock), ring=ring, blackbox_dir=tmp_path, clock=clock, state_provider=lambda: states)
    hub.blackbox.after_seconds = 0.2
    for _ in range(5):
        clock.advance(0.1)
        hub.capture_once()
    hub.blackbox.trigger("task_exception", {"error": "boom"})
    for _ in range(4):
        clock.advance(0.1)
        hub.capture_once()
    dumps = list(tmp_path.iterdir())
    assert len(dumps) == 1
    manifest = json.loads((dumps[0] / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["reason"] == "task_exception"
    assert manifest["stateStack"] == ["auto_route", "follow"]
    files = [f["file"] for f in manifest["frames"]]
    assert any(name.startswith("ring_") for name in files)
    assert any(name.startswith("after_") for name in files)
    for name in files:
        assert (dumps[0] / name).stat().st_size > 0


def test_guard_dumps_immediately_on_exception(clock, tmp_path):
    hub = CaptureHub(SyntheticFrameSource([frame_image(10)], clock=clock), blackbox_dir=tmp_path, clock=clock, state_provider=lambda: ["stuck"])
    clock.advance(0.1)
    hub.capture_once()
    with pytest.raises(ValueError):
        with hub.guard("crash"):
            raise ValueError("bad")
    dumps = list(tmp_path.iterdir())
    assert len(dumps) == 1
    manifest = json.loads((dumps[0] / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["reason"] == "crash"
    assert manifest["extra"]["error"] == "bad"


def test_stale_push_source_frame_is_not_republished_as_new_sequence(clock):
    stale = Frame(seq=7, ts=clock(), wall=1.0, image=frame_image(20), source="wgc")

    class PushSource:
        def start(self):
            return None

        def grab(self, timeout=1.0):
            return stale

        def close(self):
            return None

    hub = CaptureHub(PushSource(), clock=clock, blackbox_dir="/nonexistent")
    first = hub.capture_once()
    assert first is not None and first.seq == 1
    assert hub.capture_once() is None
    assert hub.duplicate_grabs == 1
    assert hub.last_seq == 1
    assert hub.stats()["frames"] == 1


def test_wait_next_and_dynamic_fps(clock):
    hub = CaptureHub(SyntheticFrameSource([frame_image(5)], clock=clock), clock=clock, blackbox_dir="/nonexistent")
    hub.set_background_energy_mode(True)
    assert hub.target_fps == 15
    hub.set_background_energy_mode(2 and False)
    assert hub.target_fps == 30
    clock.advance(0.1)
    frame = hub.capture_once()
    assert frame is not None
    clock.advance(0.1)
    hub.capture_once()
    nxt = hub.wait_next(frame.seq, timeout=0.0)
    assert nxt is not None and nxt.seq > frame.seq
    assert hub.wait_next(nxt.seq, timeout=0.0) is None
    jpeg = hub.latest_jpeg(max_long_side=64)
    assert jpeg and jpeg[:2] == b"\xff\xd8"
