"""Use bundled overview pixels, including the production OpenCV matching path."""
from types import SimpleNamespace

import cv2
import pytest

from engine.automation.perception.bigmap_locator import BigMapLocator
from engine.automation.core.teleport_v2 import TeleportController


@pytest.mark.parametrize("region", ["xysg", "fls", "xll"])
@pytest.mark.parametrize("width", [800, 1920])
def test_real_map_projection(region, width):
    locator = BigMapLocator()
    overview = locator._load_overview(region)
    frame = cv2.resize(overview[250:700, 100:900], (width, width * 9 // 16))
    vp = locator.locate_verified(frame, region)
    assert vp is not None
    assert vp.world_to_screen(300 * 8, 400 * 8) == pytest.approx((.25, 1 / 3), abs=.004)
    assert vp.world_to_screen(580 * 8, 520 * 8) == pytest.approx((.6, .6), abs=.004)
    other = "xll" if region == "xysg" else "xysg"
    assert locator.locate_verified(frame, other) is None
    controller = TeleportController(hub=None, backend=None, bigmap=locator)
    assert controller._detect_ui(SimpleNamespace(image=frame), region) == "open_region"


def test_real_world_map_and_loading_are_distinct():
    from pathlib import Path
    frames = Path(__file__).resolve().parents[3] / "tools/replay_tests/real_frames"
    controller = TeleportController(hub=None, backend=None)
    for path in sorted(frames.glob("*.jpg")):
        frame = SimpleNamespace(image=cv2.imread(str(path)))
        assert frame.image is not None
        state = controller._detect_ui(frame, "fls")
        if path.name.startswith("11_"):
            assert state == "open_region"
            assert controller._locate_viewport(frame, "fls").region == "fls"
            assert controller._detect_ui(frame, "xysg") == "open_other"
        elif path.name.startswith("12_"):
            assert state == "loading"
        else:
            assert state not in ("open_region", "open_other"), path
    assert len(list(frames.glob("*.jpg"))) >= 13


def test_marker_menu_requires_a_second_title_check():
    from tools.replay_tests.round005_phase_a import make_teleport
    env = make_teleport()
    ctl = env.controller
    anchor = ctl.catalog.lookup("xysg", "tp_xysg_06")
    menu = dict(text=anchor.name.replace("·", ""), x=.66, y=.6)
    def read(frame, roi, scale):
        if roi[1] == .475:
            return [menu]
        if any(op[0] == "click_norm" for op in env.backend.ops):
            return [menu]
        return []
    ctl._ocr_lines = read
    assert ctl._read_target_panel(anchor, "xysg") is not None
    assert len([op for op in env.backend.ops if op[0] == "click_norm"]) == 1
