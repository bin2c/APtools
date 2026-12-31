from unittest.mock import Mock
import pytest
from engine.automation.backends import input_backend as ib
from engine.automation.core import boss_combat_runtime as boss


@pytest.mark.parametrize("drift,moves,clicks", [(7, 2, 1), (13, 1, 0), (9, 3, 0), (0, 1, 1)])
def test_pointer_retry(monkeypatch, drift, moves, clicks):
    monkeypatch.setattr(ib.time, "sleep", lambda _: None)
    target = Mock(_target_hwnd=42)
    target.normalized_point.return_value = (100, 100)
    osx = target._bind()
    osx.user32.WindowFromPoint.return_value = 42
    point = osx.wt.POINT.return_value
    point.y = 100

    def verify(*args):
        point.x = 100 + (0 if drift == 7 and target.mouse_move_abs.call_count > 1 else drift)
        ib._ForegroundOS.verify_cursor(osx, *args)

    osx.verify_cursor.side_effect = verify
    def run():
        ib.ForegroundInputBackend._click_norm_raw(target, .5, .5, "left", None)
    if clicks:
        run()
    else:
        with pytest.raises(ib.InputBackendError):
            run()
    assert target.mouse_move_abs.call_count == moves
    assert target.click.call_count == clicks


@pytest.mark.parametrize("loading,wiped,ok", [(True, False, False), (False, True, False), (False, False, True)])
def test_revival_bounded(monkeypatch, loading, wiped, ok):
    monkeypatch.setattr(boss, "wait_for_focus", lambda *a, **kw: 0)
    bus, hud, stop = Mock(), Mock(), Mock()
    stop.is_set.return_value = False
    hud.is_loading_or_transition.return_value = loading
    hud.detect_wipe_screen.return_value = {"wiped": wiped}
    ticks = iter(range(150))
    def frame(*args, **kwargs):
        return Mock(seq=next(ticks))
    bus.wait_next.side_effect = frame
    result, _ = boss._click_revive_and_wait(bus=bus, backend=Mock(), hud=hud, ocr=None,
        revive_pos=(.4,.5), last_seq=0, stop_event=stop, session=None,
        clock=lambda: next(ticks)/10, sleep=lambda _: None, report=Mock())
    assert result is ok
