"""In-world probe for a game window in the current child desktop."""
from pathlib import Path
import ctypes
import sys
import threading
import time

if __name__ == "__main__":
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
    root = Path(__file__).resolve().parents[2]
    sys.path[:0] = [str(root), str(root / "engine")]

import cv2
from engine.automation.perception.combat_hud import CombatHud
from engine.automation.perception.heading import detect_camera_fan
from engine.automation.perception.locator_service import TerrainTracker
from engine.game_view import GameLayout, content_view
from engine.wgc_compat import crop_client_area, start_wgc_capture


def in_world(frame, hud):
    if frame is None or min(frame.shape[:2]) < 180:
        return False
    image = content_view(frame).crop(frame)
    if hud.is_loading_or_transition(image) or not hud.detect_party_slots(image)["alive_slots_raw"]:
        return False
    angle, quality, edges = detect_camera_fan(TerrainTracker.minimap(image))
    return bool(edges and quality >= 0.25 and angle is not None)


def enter_prompt(image, ocr):
    """Only an explicit enter-game prompt in the lower center, never generic OK/login."""
    h, w = image.shape[:2]
    top, left = int(h * .55), int(w * .2)
    crop = image[top:, left:w-left]
    result, _ = ocr(crop)
    for box, text, score in result or []:
        if float(score) < .91 or "".join(text.split()) not in {
            "点击进入游戏", "点击任意位置进入游戏", "点击屏幕进入游戏", "进入游戏", "点击开始游戏",
        }:
            continue
        x = (left + sum(p[0] for p in box) / len(box)) / w
        y = (top + sum(p[1] for p in box) / len(box)) / h
        if .34 <= x <= .66 and .55 <= y < .98:
            return float(x), float(y)
    return None


def still_active(db, request_id):
    import json
    import sqlite3
    from contextlib import closing
    with closing(sqlite3.connect(Path(db).as_uri() + "?mode=ro", uri=True)) as conn:
        row = conn.execute("SELECT value_json FROM kv_settings WHERE key='child_queue_once_v1'").fetchone()
    ticket = json.loads(row[0]) if row else {}
    return (ticket.get("id") == request_id and ticket.get("phase") == "claimed"
            and ticket.get("expires", 0) > time.time())


def probe(hwnd, db=None, request_id=None):
    hud = CombatHud()
    closed = threading.Event()
    latest = None
    last = 0.0
    layout = GameLayout()

    def on_frame_arrived(frame, _control):
        nonlocal last, latest
        now = time.monotonic()
        if now - last < 0.5:
            return
        last = now
        image = crop_client_area(hwnd, frame.frame_buffer)
        if image is not None and image.size:
            latest = now, cv2.cvtColor(image, cv2.COLOR_BGRA2BGR)

    def on_closed():
        closed.set()

    control = start_wgc_capture(hwnd, on_frame_arrived=on_frame_arrived,
                                on_closed=on_closed, gdi_fps=3, first_frame_timeout=1.6)
    try:
        deadline = time.monotonic() + 7
        seen, hits = 0, 0
        ocr = previous = previous_size = None
        while time.monotonic() < deadline and not closed.wait(.1):
            sample = latest
            if not sample or sample[0] <= seen:
                continue
            seen, image = sample
            stale = time.monotonic() - seen > 1
            if previous_size != image.shape[:2] or stale:
                hits, previous = 0, None
                previous_size = image.shape[:2]
            if stale:
                continue
            if in_world(image, hud):
                previous = None
                hits += 1
                if hits >= 2:
                    return 0
                continue
            hits = 0
            if db is None or hud.is_loading_or_transition(image):
                previous = None
                continue
            if ocr is None:
                from engine.region_ocr import RapidOCR
                ocr = RapidOCR(intra_op_num_threads=2, inter_op_num_threads=1)
                continue
            point = enter_prompt(layout.crop(image), ocr)
            if (point and previous and max(abs(a-b) for a,b in zip(point, previous)) < .015
                    and time.monotonic() - seen < 1 and still_active(db, request_id)):
                from engine.automation.backends.input_backend import ForegroundInputBackend
                backend = ForegroundInputBackend()
                backend.set_target_hwnd(hwnd)
                backend.game_layout = layout
                try:
                    if backend.current_foreground_hwnd() != hwnd:
                        return 2
                    backend.click_normalized(*point)
                    return 3
                finally:
                    backend.close()
            previous = point
        return 2
    finally:
        control.stop()


if __name__ == "__main__":
    raise SystemExit(probe(int(sys.argv[1]), *sys.argv[2:]))
