from types import SimpleNamespace as NS
from unittest.mock import Mock
import threading

import numpy as np
import pytest

from engine.automation.core.boss_combat_runtime import run_combat_round
from engine.automation.core.boss_engagement import BossTargetCatalog, EngagementTracker
from engine.automation.core.shiny_combat import ShinyMobCombatEngine
from engine.automation.perception.combat_hud import CombatHud, HudSnapshot
from engine.automation.tests.helpers import FakeBackend


def snap(active=1,alive=(1,2,3)):
    return HudSnapshot(loading=False, active_slot=active, party={"alive_slots":alive,"alive_slots_raw":alive},
                       boss={"present":True,"hp_ratio":.8}, skills={})


@pytest.mark.parametrize("mode",["basic","heavy","auto"])
def test_field_solo(mode,clock,monkeypatch):
    backend=Mock()
    e=ShinyMobCombatEngine(hub=None,backend=backend,clock=clock,class_slots_raw="solo:"+mode)
    e.begin_encounter(clock())
    detect=Mock(return_value=("char:ruby","红宝石",.95))
    monkeypatch.setattr("engine.automation.core.shiny_combat.detect_slot_character",detect)
    img=np.zeros((360,640,3),np.uint8)
    e._detect_portraits_if_needed(img,clock())
    for frame in (snap(2),snap(None),snap(2,(2,3))):
        e.first_slot_step(frame,img,clock())
    backend.click.assert_not_called()
    backend.tap_key.assert_called_once_with("1",hold=.05)
    clock.advance(2)
    e.first_slot_step(snap(),img,clock())
    if mode=="auto":
        assert detect.call_count==1 and detect.call_args.args[1]==0
        assert e.slot_specs[0]=="char:ruby"
        assert backend.tap_key.call_args.args[0] == "Q"
        clock.advance(.4)
        e.first_slot_step(snap(),img,clock())
        assert backend.tap_key.call_args.args[0] == "R"
        clock.advance(1)
        e.first_slot_step(snap(),img,clock())
    else:
        detect.assert_not_called()
    assert (backend.click.call_args.kwargs["hold"]>.3)==(mode!="basic")
    for _ in range(24):
        clock.advance(.9)
        e.first_slot_step(snap(),img,clock())
    keys=[c.args[0] for c in backend.tap_key.call_args_list]
    assert not {"2","3"}.intersection(keys)
    if mode!="auto":
        assert keys==["1"]


@pytest.mark.parametrize("mode",["basic","heavy","auto"])
def test_map_boss_solo(mode,clock,monkeypatch):
    backend=FakeBackend()
    backend.click=Mock(wraps=backend.click)
    hud=CombatHud(clock=clock)
    hud.detect=lambda *args,**kw:snap()
    target=BossTargetCatalog().resolve("雷雷云")
    image=np.zeros((360,640,3),np.uint8)
    detect=Mock(return_value=("char:ruby","红宝石",.95))
    monkeypatch.setattr("engine.automation.core.boss_combat_runtime.detect_slot_character",detect)
    def wait(seq,timeout):
        clock.advance(.07)
        return NS(seq=seq+1,ts=clock(),image=image)
    run_combat_round(bus=NS(wait_next=wait), backend=backend, hud=hud, target=target,
        encounter=NS(detect_lock_marker=lambda _: (True,1)),tracker=EngagementTracker(target),
        stop_event=threading.Event(),clock=clock,sleep=clock.sleep,report=Mock(),
        name_provider=lambda _:target.name,max_duration_sec=1.5,class_slots_raw="solo:"+mode,
        boss_config={"auto_dodge_flash":False})
    holds=[c.kwargs["hold"] for c in backend.click.call_args_list if c.args[0]=="left"]
    assert holds and (holds[0]>.3)==(mode!="basic")
    keys=[op[1] for op in backend.ops if op[0]=="down"]
    assert not {"2","3"}.intersection(keys)
    if mode!="auto":
        assert not {"E","R","Q","F"}.intersection(keys)
        detect.assert_not_called()
    else:
        assert detect.call_count==1 and detect.call_args.args[1]==0


def test_first_slot_unreadable_badge_falls_back_after_slot1_confirm_without_w_spam(clock):
    backend = Mock()
    hud = CombatHud(clock=clock)
    hud.detect = lambda *args, **kw: snap(active=None, alive=(1, 2, 3))
    e = ShinyMobCombatEngine(hub=None, backend=backend, hud=hud, clock=clock, class_slots_raw="solo:basic")
    e.begin_encounter(clock())
    img = np.zeros((360, 640, 3), np.uint8)
    frame = NS(seq=1, ts=clock(), image=img)

    # First second: active_slot is None -> taps "1", does not attack or spam "W" yet.
    e.step(frame, clock(), locked=True)
    assert any(c.args[0] == "1" for c in backend.tap_key.call_args_list)
    assert not any(c.args[0] == "W" for c in backend.tap_key.call_args_list)
    backend.click.assert_not_called()

    # After >= 1.5s with slot 1 still alive and no conflicting slot 2/3, fallback unlocks attacks.
    clock.advance(1.6)
    e.step(frame, clock(), locked=True)
    assert any(c.args[0] == "left" for c in backend.click.call_args_list)


def test_active_badge_detects_dim_active_digit_at_calibrated_x_center():
    hud = CombatHud()
    frame = np.full((540, 960, 3), 50, dtype=np.uint8)
    roi = hud.rois["active_badge"]
    h, w = frame.shape[:2]
    # Draw slot 1 dimmed (active) and slots 2 & 3 bright (inactive) at real x_center ~ 0.969
    for i, val in enumerate((135, 220, 195)):
        y = roi["y_start"] + roi["y_step"] * i
        x1, x2 = round((0.969 - 0.002) * w), round((0.969 + 0.002) * w)
        y1, y2 = round((y - 0.005) * h), round((y + 0.005) * h)
        frame[y1:y2, x1:x2] = val
    assert hud.active_badge(frame) == 1


def test_boss_generic_handoff(clock):
    backend = FakeBackend()
    backend.click = Mock(wraps=backend.click)
    hud = CombatHud(clock=clock)
    def detect(*args, **kwargs):
        active = next((int(op[1]) for op in reversed(backend.ops)
                       if op[0] == "down" and op[1] in ("1", "2", "3")), 1)
        frame = snap(active)
        frame.skills.update(e_ready=True, r_ready=True, q_ready=True)
        return frame
    hud.detect = detect
    target = BossTargetCatalog().resolve("雷雷云")
    image = np.zeros((360,640,3),np.uint8)
    def wait(seq, timeout):
        clock.advance(.07)
        return NS(seq=seq+1, ts=clock(), image=image)
    run_combat_round(bus=NS(wait_next=wait), backend=backend, hud=hud, target=target,
        encounter=NS(detect_lock_marker=lambda _: (True,1)), tracker=EngagementTracker(target),
        stop_event=threading.Event(), clock=clock, sleep=clock.sleep, report=Mock(),
        name_provider=lambda _:target.name, max_duration_sec=2, class_slots_raw="onslaught,break,support",
        boss_config={"auto_dodge_flash":False})
    keys = [op[1] for op in backend.ops if op[0]=="down" and op[1] in ("1","2","3","E","Q","R")]
    assert keys[:5] == ["3","E","R","Q","2"]
    assert not any(c.args[0]=="left" for c in backend.click.call_args_list)
