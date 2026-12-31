from types import SimpleNamespace
import numpy as np
import pytest

from engine.automation.core.navigator import Route
from engine.automation.core.route_plan import from_route
from engine.automation.core.route_progress import RouteProgress
from engine.automation.core.view_track import ViewTracker, view_offset, read_views
from engine.automation.tests.test_route_v2_recorder import make_recorder


@pytest.mark.parametrize("shift", [-14, 16])
def test_camera_only_record_and_replay(tmp_path, monkeypatch, clock, shift):
    monkeypatch.setenv("APPDATA", str(tmp_path))
    img = np.random.default_rng(7).integers(0, 256, (270, 480), dtype=np.uint8)
    rec = make_recorder(clock, region="xysg")
    rec.start_segment("fly", "move")
    for seq, x in enumerate([100, 106, 115]):
        clock.advance(1.1)
        assert rec._live_sample(SimpleNamespace(region="xysg", x=x, y=100, confidence=.9),
                                SimpleNamespace(image=img, seq=seq, ts=clock()))
    rec.finish_segment()
    p = RouteProgress(from_route(Route.from_dict(rec.build_route())))
    assert len(read_views("xysg", p.current_leg().points_canvas)) == 3
    assert not read_views("fls", p.current_leg().points_canvas)
    assert not read_views("xysg", list(reversed(p.current_leg().points_canvas)))
    tracker = ViewTracker()
    live = SimpleNamespace(image=np.roll(img, shift, axis=0), seq=10)
    assert tracker.observe(p, live, 1, True) is None
    assert tracker.observe(p, live, 1.15, True) is None
    live.seq += 1
    assert tracker.observe(p, live, 1.3, False) is None
    assert tracker.observe(p, live, 1.5, True) is None
    live.seq += 1
    assert tracker.observe(p, live, 1.7, True)["pitch"] == np.sign(shift)*12
    for i in range(3):
        live.seq += 1
        assert tracker.observe(p, live, 2+i*.2, True) is None


def test_unreliable_views():
    img = np.random.default_rng(17).integers(0, 256, (270, 480), dtype=np.uint8)
    assert view_offset(img, None) is None
    assert view_offset(img, np.zeros_like(img)) is None
    assert view_offset(img, np.roll(img, 30, axis=1)) is None
    img[:, 240:] = 0
    assert view_offset(img, np.roll(img, 14, axis=0)) is None
