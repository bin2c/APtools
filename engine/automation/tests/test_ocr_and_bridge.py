from __future__ import annotations

import base64
import json
import time

import numpy as np

from engine.automation.backends.session_bridge import MemoryTransport, SessionBridge
from engine.automation.perception.ocr_service import OcrService


def fake_ocr_engine(image):
    h, w = image.shape[:2]
    # Only the full-size image yields a line; crops return nothing to force fallback.
    if w < 1000:
        return []
    return [dict(text="是否传送至目标附近", score=0.92, x=w * 0.35, y=h * 0.4, w=w * 0.3, h=h * 0.06)]


def test_ocr_region_fallback_translates_coordinates():
    frame = np.zeros((720, 1280, 3), dtype=np.uint8)
    service = OcrService(fake_ocr_engine)
    roi = (0.30, 0.35, 0.72, 0.75)
    # Region OCR has no text; fallback finds a full-frame line inside the ROI.
    # ocr_core.read_crop(scale=1.5) passes a resized image to the engine; make the fallback engine hit by width>=1000.
    result = service.recognize_region(frame, roi, scale=1.0)
    assert result.source == "full_fallback"
    assert result.attempts == 2
    assert result.lines and "传送" in result.text
    line = result.lines[0]
    cx = (line["x"] + line["w"] / 2) / 1280
    cy = (line["y"] + line["h"] / 2) / 720
    assert 0.30 <= cx <= 0.72 and 0.35 <= cy <= 0.75
    point = service.find_text(frame, ("传送",), roi)
    assert point is not None


def test_ocr_region_only_restores_frame_offset():
    calls = {"n": 0}

    def engine(image):
        calls["n"] += 1
        h, w = image.shape[:2]
        return [dict(text="108m", score=0.95, x=w * 0.5, y=h * 0.5, w=w * 0.1, h=h * 0.1)]

    frame = np.zeros((720, 1280, 3), dtype=np.uint8)
    service = OcrService(engine)
    roi = (0.1, 0.2, 0.5, 0.6)
    result = service.recognize_region(frame, roi, scale=1.0)
    assert result.source == "region"
    line = result.lines[0]
    x0, y0 = int(round(0.1 * 1280)), int(round(0.2 * 720))
    assert line["x"] >= x0 and line["y"] >= y0
    assert calls["n"] == 1


def _command_line(message: dict) -> bytes:
    return (json.dumps(message, ensure_ascii=False) + "\n").encode("utf-8")


def test_bridge_emergency_dispatched_immediately_and_commands_queued(clock):
    transport = MemoryTransport()
    bridge = SessionBridge(transport=transport, clock=clock)
    bridge.connect()
    calls = []
    bridge.on("emergency_stop", lambda msg: calls.append((msg, clock())))
    transport.inbound.put(_command_line({"cmd": "emergency_stop", "ts": time.time()}))
    assert bridge.wait_emergency(2.0)
    assert calls and calls[0][0]["cmd"] == "emergency_stop"
    # emergency is both flagged and still available as a queued command
    command = bridge.poll_command(1.0)
    assert command is not None and command["cmd"] == "emergency_stop"
    assert bridge.connected


def test_bridge_send_status_checkpoint_pip_and_throttle(clock):
    transport = MemoryTransport()
    bridge = SessionBridge(transport=transport, config={"session": {"pip_max_fps": 5.0, "pip_jpeg_quality": 60}}, clock=clock)
    bridge.connect()
    assert bridge.send_status("running", task="auto_route", fps=15)
    assert bridge.send_checkpoint("automation:route", "自动跑图", 2, 10, "SUSPENDED_CHECKPOINT", "detail")
    assert bridge.send_pip(b"\xff\xd8fakejpeg")
    assert not bridge.send_pip(b"\xff\xd8fakejpeg2")  # throttled within 0.2 s
    clock.advance(0.25)
    assert bridge.send_pip(b"\xff\xd8fakejpeg3")
    messages = []
    while not transport.outbound.empty():
        messages.append(json.loads(transport.outbound.get_nowait().decode("utf-8")))
    types = [m["type"] for m in messages]
    assert types == ["status", "checkpoint", "pip", "pip"]
    pip = messages[2]
    assert base64.b64decode(pip["data"]) == b"\xff\xd8fakejpeg"
    assert messages[0]["task"] == "auto_route"
    assert messages[1]["stepIndex"] == 2 and messages[1]["state"] == "SUSPENDED_CHECKPOINT"


def test_bridge_tracks_command_latency(clock):
    transport = MemoryTransport()
    bridge = SessionBridge(transport=transport, clock=clock)
    bridge.connect()
    transport.inbound.put(_command_line({"cmd": "set_fps", "fps": 15, "ts": clock() - 0.03}))
    command = bridge.poll_command(2.0)
    assert command["fps"] == 15
    assert abs(bridge.command_latency_ms["set_fps"] - 30.0) < 1e-6
