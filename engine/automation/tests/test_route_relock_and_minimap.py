from types import SimpleNamespace as NS
from unittest.mock import Mock
import threading
import numpy as np
import pytest

from engine.automation.tasks.explorer_route import ExplorerRouteTask
from engine.automation.tests.test_explorer_route import _make_fly_route
from engine.automation.core.contracts import map_transform
from engine.automation.perception.star_service import StarService
from engine.geo_locator import hide_star_minimap


@pytest.mark.parametrize("height", [720, 1080, 1440, 2160])
def test_hud_copy_does_not_hide_scene_star(height):
    ratio = height / 1440
    img = np.full((height, int(2560*ratio), 3), 120, np.uint8)
    img.setflags(write=False)
    view = hide_star_minimap(img, copy=True)
    detector = StarService()
    for x, y in [(153, 246), (106, 153), (177, 88), (209, 255)]:
        assert not view[round(y*ratio), round(x*ratio)].any()
        assert detector._review_candidate(img, x*ratio, y*ratio)[1] == "minimap_excluded"
    for x, y in [(1166,1185), (2108,785), (1506,812), (506,891), (1579,1159), (1086,1178), (1205,1187)]:
        assert view[round(y*ratio), round(x*ratio)].all()
    assert img.min() == 120


@pytest.mark.parametrize("loss", [3, 10, 100])
def test_landing_relock_and_bounded_retry(clock, loss):
    route = _make_fly_route()
    tf = map_transform("fls")
    calls, events = [], []
    state = NS(x=0, y=0, frames=0)
    img = np.zeros((360,640,3), np.uint8)

    def teleport(bid, pose):
        calls.append(bid)
        state.x, state.y = (0., 0.) if bid == "tp_fls_04" else (200., 100.)
        x,y = tf.world_to_canvas(state.x, state.y)
        return NS(ok=True, beacon=dict(landingFrames=2, actualX=x, actualY=y, region="fls"))

    def sample(seq, timeout):
        clock.advance(.25)
        state.frames += 1
        return NS(image=img, seq=state.frames, ts=clock())

    def locate(image, ts):
        if state.y == 0 and state.frames <= loss * 4:
            return None
        state.x += 8
        x,y = tf.world_to_canvas(state.x,state.y)
        return NS(region="fls", x=x,y=y,heading=90.,confidence=.98)

    backend = Mock()
    backend.is_foreground.return_value = True
    loc = NS(locate=locate, reset=Mock(), expect_landing=Mock())
    task = ExplorerRouteTask(hub=NS(wait_next=sample), locator=loc, backend=backend,
        route=route, clock=clock, sleep=clock.sleep, beacon_teleport_handler=teleport,
        on_event=lambda e, fields: events.append((e, fields)))
    result = task.run(max_rounds=1, timeout_sec=100, stop_event=threading.Event(), resume=False)
    assert result.status == "finished"
    loc.reset.assert_not_called()
    assert loc.expect_landing.called
    assert calls == ["tp_fls_04"] * (1 if loss == 3 else 2) + ["tp_fls_12"]
    assert result.detail["coverageComplete"] == (loss < 100)
    assert [v["incompleteSegments"] for k,v in events if k=="round_complete"] == ([[1]] if loss==100 else [[]])


@pytest.mark.parametrize("height", [720, 1080, 1440, 2160])
def test_hud_copy_never_reaches_calendar_or_session(tmp_path, height):
    from engine.automation.core.star_markers import prepare_star_payload
    from engine.automation.core.star_snapshot import save_shiny_evidence_crop
    from unittest.mock import Mock
    frame = np.zeros((height, height*16//9, 3), np.uint8)
    frame.setflags(write=False)
    session = Mock()
    for x, y in [(153, 246), (106, 153), (177, 88), (209, 255)]:
        x, y = x*height/1440, y*height/1440
        assert save_shiny_evidence_crop(frame, x, y, output_dir=tmp_path) is None
        result = prepare_star_payload(dict(x=x,y=y), pose=("fls", 2723.8, 2771.1),
                                      frame=frame, session=session, db_path=tmp_path/"test.db", snapshot_dir=tmp_path)
        assert result["duplicate"] and result["minimapExcluded"]
    session.record.assert_not_called()
    assert not list(tmp_path.iterdir())
    assert save_shiny_evidence_crop(frame, 1579*height/1440, 1159*height/1440, output_dir=tmp_path)
    assert len(list(tmp_path.rglob("*_evidence.png"))) == 1
