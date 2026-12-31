"""Cross-PC capture, geometry, and map input regression tests. No live input."""
from pathlib import Path
from threading import Event
from types import SimpleNamespace as NS
from unittest.mock import Mock

import cv2
import numpy as np
import pytest

from engine import wgc_compat
from engine.automation.backends.input_backend import ForegroundInputBackend, InputBackendError
from engine.automation.core.map_teleport import _StageFail
from engine.automation.core.teleport_v2 import TeleportController
from engine.automation.perception.map_icon import locate_icon, marker_editor, popup_row_changed
from engine.game_view import GameLayout


def scene(center=(450, 260), editor=False):
    image = np.full((540, 960, 3), (54, 85, 35), np.uint8)
    if center:
        x, y = center
        cv2.circle(image, center, 17, (30, 100, 235), 5)
        cv2.circle(image, center, 10, (40, 42, 40), -1)
        cv2.line(image, (x-5, y-5), (x+5, y+5), (245, 235, 195), 3)
    if editor:
        panel = image[:, 720:]
        panel[:] = 236
        for x, y in [(39, 109), (90, 109), (142, 109), (194, 109), (39, 158), (90, 158)]:
            panel[y-18:y+18, x-18:x+18] = 178
        panel[490:515, 15:109] = 40
        panel[490:515, 123:222] = 40
    return image


def controller(second):
    ctl = Mock(tp={})
    ctl.clock.return_value = 10.
    ctl._ocr_lines.return_value = []
    ctl._wait_nonloading.return_value = second
    ctl._verified_icon.side_effect = lambda *a, **kw: TeleportController._verified_icon(ctl, *a, **kw)
    ctl._detect_ui.return_value = "open_region"
    ctl._zoom_map.return_value = False
    return ctl


def select(ctl, first):
    anchor = NS(name="森彩灵蝶", category="boss", icon_xy=(-301., 167.))
    viewport = NS(score=.99, world_to_screen=lambda *_: (462/960, 266/540))
    ctl._fresh_frame.return_value = first
    return TeleportController._select_target_panel(ctl, anchor, "xysg", viewport, frame=first)


def test_click_corrected_to_center_not_projection():
    ctl = controller(NS(image=scene(), seq=2, ts=9.95))
    select(ctl, NS(image=scene(), seq=1, ts=9.83))
    ctl.backend.click_normalized.assert_called_once()
    x, y = ctl.backend.click_normalized.call_args.args
    assert (960*x, 540*y) == pytest.approx((450, 260), abs=3)
    ctl._read_target_panel.assert_called_once()


@pytest.mark.parametrize("bad", [
    "missing", "marker", "late_marker", "stale", "timestamp", "duplicate", "nan", "moving", "resize",
    "unknown", "another_boss",
])
def test_uncertain_target_never_gets_a_click(bad):
    first = NS(image=scene(), seq=1, ts=9.4)
    second = NS(image=scene(), seq=2, ts=9.95)
    ctl = controller(second)
    if bad == "missing":
        first.image = scene(None)
    elif bad == "marker":
        first.image = scene(editor=True)
    elif bad == "late_marker":
        second.image = scene(editor=True)
    elif bad == "stale":
        second.ts = 9.5
    elif bad == "timestamp":
        second.ts = first.ts = 9.92
    elif bad == "nan":
        second.ts = float("nan")
    elif bad == "duplicate":
        second.seq = 1
    elif bad == "moving":
        second.image = scene((470, 260))
    elif bad == "resize":
        second.image = cv2.resize(scene(), (1280, 720))
    else:
        ctl._ocr_lines.return_value = [dict(compact="未知气息" if bad == "unknown" else "Lv.78铁鬃霸主", x=450/960)]
    with pytest.raises(_StageFail, match="marker_editor" if "marker" in bad else "icon_not_confirmed"):
        select(ctl, first)
    ctl.backend.click_normalized.assert_not_called()
    ctl.backend.tap_key.assert_not_called()
    if bad == "missing":
        ctl._zoom_map.assert_called_once_with(out=False, ticks=2)
    if "marker" in bad:
        ctl._zoom_map.assert_not_called()


def test_zoom_out_hidden_icon_requires_a_new_verified_position():
    blank = NS(image=scene(None), seq=1, ts=9.6)
    current = NS(image=scene(), seq=2, ts=9.8)
    final = NS(image=scene(), seq=3, ts=9.95)
    ctl = controller(None)
    ctl._zoom_map.return_value = True
    ctl._wait_nonloading.side_effect = [current, final]
    view = NS(score=.97, world_to_screen=lambda *_: (450/960, 260/540))
    ctl._bring_clickable.return_value = (current, view, (.47, .48))
    select(ctl, blank)
    ctl._zoom_map.assert_called_once_with(out=False, ticks=2)
    ctl.backend.click_normalized.assert_called_once()


def test_marker_blocks_drag_or_followup_click_even_with_matching_text():
    panel = NS(image=scene(editor=True))
    assert marker_editor(panel.image) and not marker_editor(scene())
    ctl = controller(panel)
    ctl._label = TeleportController._label
    ctl._ocr_lines.return_value = [{"compact": "森彩灵蝶", "text": "森彩灵蝶"}]
    with pytest.raises(_StageFail, match="marker_editor"):
        TeleportController._locate_viewport(ctl, panel, "xysg")
    with pytest.raises(_StageFail, match="marker_editor"):
        TeleportController._read_target_panel(ctl, NS(name="森彩灵蝶"), "xysg")
    ctl.backend.click_normalized.assert_not_called()


def test_old_text_cannot_act_as_a_popup():
    before = scene()
    after = before.copy()
    assert not popup_row_changed(before, after, .5, .6)
    after[310:338, 420:550] = 219
    assert popup_row_changed(before, after, .5, .6)


def test_unrecognized_world_map_button_does_not_click_or_dismiss():
    frame = NS(image=scene())
    ctl = controller(frame)
    ctl._detect_ui.return_value = "open_other"
    assert TeleportController._switch_region_via_world_map(ctl, frame, "fls") is None
    ctl.backend.tap_key.assert_not_called()
    ctl.backend.click_normalized.assert_not_called()


@pytest.mark.parametrize("height", [720, 900, 1080, 1440, 2160])
def test_locate_real_boss_and_beacon_and_reject_empty_map(height):
    path = Path(__file__).resolve().parents[3] / "tools/replay_tests/real_frames/11_bigmap_boss_teleport.jpg"
    if not path.is_file():
        pytest.skip("local gameplay replay not installed")
    img = cv2.resize(cv2.imread(str(path)), (height*16//9, height))
    for x, y, boss in [(960, 540, True), (1243, 610, False)]:
        for dx, dy in ((0, 0), (22, -14), (-32, 18)):
            point = locate_icon(img, (x+dx)/1920, (y+dy)/1080, boss=boss)
            assert point and abs(point[0]*1920-x) < 18 and abs(point[1]*1080-y) < 18
    for x, y, boss in [
        (229, 941, True), (850, 594, True), (773, 841, True), (1055, 442, True),
        (187, 116, False), (1315, 74, False), (183, 297, False),
    ]:
        assert not locate_icon(img, x/1920, y/1080, boss=boss), (x, y)


@pytest.mark.parametrize("w,h,left,top", [(2560, 1080, 320, 0), (1920, 1200, 0, 60), (1920, 1080, 0, 0)])
def test_capture_and_click_share_client_rect_on_left_monitor(w, h, left, top):
    layout = GameLayout()
    image = np.zeros((h, w, 3), np.uint8)
    image[top:top+1080, left:left+1920] = 120
    assert layout.crop(image).shape[:2] == (1080, 1920)
    backend = ForegroundInputBackend()
    backend.set_target_hwnd(1)
    backend.game_layout = layout
    backend._os = NS(client_geometry=lambda _: (-w, 10, w, h))
    assert backend.normalized_point(0, 0) == (left-w, top+10)
    assert backend.normalized_point(1, 1) == (left-w+1919, top+1089)
    backend._os.client_geometry = lambda _: (0, 0, 1280, 720)
    with pytest.raises(InputBackendError):
        backend.normalized_point(.5, .5)


def test_native_ultrawide_is_not_blindly_cropped():
    layout = GameLayout()
    img = np.full((1080, 2560, 3), 120, np.uint8)
    assert layout.crop(img).shape == img.shape


@pytest.mark.parametrize("mode", ["ready", "silent", "dark", "loading"])
def test_named_callbacks_and_valid_first_frame(mode):
    ctrl = Mock()
    handlers = {}
    received, closed = Event(), Mock()
    rgb = np.full((32, 32, 3), 44, np.uint8)

    class FakeCapture:
        def __init__(self, **kwargs):
            pass

        def event(self, handler):
            assert handler.__name__ in ("on_frame_arrived", "on_closed")
            handlers[handler.__name__] = handler

        def start_free_threaded(self):
            if mode in ("ready", "dark"):
                raw = np.zeros((32, 32, 4), np.uint8)
                raw[:, :, 3] = 255
                if mode == "ready":
                    raw[:, :, :3] = rgb
                handlers["on_frame_arrived"](NS(frame_buffer=raw), ctrl)
            return ctrl

    control = wgc_compat.start_wgc_capture(
        1, on_frame_arrived=lambda *_: received.set(), on_closed=closed, capture_cls=FakeCapture,
        first_frame_timeout=.01, gdi_grab_fn=lambda _: None if mode == "loading" else rgb,
    )
    try:
        if mode in ("silent", "dark"):
            assert control.capture_method == "GDI" and received.wait(1)
            ctrl.stop.assert_called_once()
            handlers["on_closed"]()
            closed.assert_not_called()
        else:
            assert control is ctrl and received.is_set() == (mode == "ready")
            handlers["on_closed"]()
            closed.assert_called_once()
    finally:
        control.stop()
        control.wait()


@pytest.mark.parametrize("widths, status", [([960, 1280], 2), ([960, 1280, 1280], 0)])
def test_child_ready_requires_two_frames_after_resize(monkeypatch, widths, status):
    from engine.child_session import queue_ready as q

    clock = [10.]
    frames = iter(widths)
    callback = []
    control = Mock()

    def fake_capture(_hwnd, **kw):
        assert kw["first_frame_timeout"] > 0
        callback.append(kw["on_frame_arrived"])
        return control

    def step(_):
        width = next(frames, None)
        if not width:
            return True
        clock[0] += .6
        image = np.full((width * 9 // 16, width, 4), 85, np.uint8)
        callback[0](NS(frame_buffer=image), None)
        return False

    monkeypatch.setattr(q, "threading", NS(Event=lambda: NS(wait=step)))
    monkeypatch.setattr(q, "time", NS(monotonic=lambda: clock[0]))
    monkeypatch.setattr(q, "start_wgc_capture", fake_capture)
    monkeypatch.setattr(q, "crop_client_area", lambda _, image: image)
    monkeypatch.setattr(q, "in_world", lambda *_: True)
    assert q.probe(1) == status
    control.stop.assert_called_once()


def test_4k_evidence_keeps_all_four_corners_and_no_target_crop(tmp_path):
    from PIL import Image
    from engine.automation.core.star_snapshot import save_shiny_evidence_crop

    frame = np.full((2160, 3840, 3), (45, 70, 105), np.uint8)
    points = [(0, 0), (3839, 0), (0, 2159), (3839, 2159)]
    for i, (x, y) in enumerate(points):
        frame[y, x] = (230, 42, i)
    data = save_shiny_evidence_crop(frame, cx=3400, cy=1770, output_dir=tmp_path)
    path = Path(data["filePath"])
    with Image.open(path) as full:
        assert full.size == (3840, 2160)
        for i, point in enumerate(points):
            assert full.getpixel(point) == (i, 42, 230)
    with Image.open(path.with_suffix(".thumb.png")) as thumb:
        assert thumb.size == (512, 288)
    with Image.open(path.with_suffix(".raw.png")) as patch:
        assert patch.size == (64, 64)
        assert patch.getpixel((32, 32)) == (105, 70, 45)
