from types import SimpleNamespace as Obj
from unittest.mock import Mock
import numpy as np
import pytest
from engine.automation.tasks import egg_hunt as hunt
from engine.automation.core.contracts import map_transform
from engine.automation.perception.egg_marker import EggMarker


@pytest.fixture
def rig(tmp_path,monkeypatch):
    n=hunt.load_nodes()[0]
    monkeypatch.setattr(hunt,"load_nodes",lambda:[n])
    t=Obj(now=0,pos=(n["x"]-8,n["z"]),keys=set(),frozen=False,state="fly",speed=9.3)
    tf=map_transform(n["region"])
    def advance(dt):
        t.now+=dt
        if "CTRL" in t.keys: t.state="mount"
        if "W" in t.keys:
            t.pos=(t.pos[0]+dt*t.speed,t.pos[1])
    def frame(seq,timeout):
        advance(.12)
        image=np.zeros((200,400,3),dtype=np.uint8)
        image[:100]=120 if t.frozen else 90+(seq%100)
        return Obj(seq=seq+1,image=image,ts=t.now)
    def locate(img,ts):
        x,y=tf.world_to_canvas(*t.pos)
        return Obj(region=n["region"],x=x,y=y,ts=ts,confidence=.9)
    def teleport(*a,**kw):
        x,y=tf.world_to_canvas(*t.pos)
        return Obj(ok=True,beacon=dict(actualX=x,actualY=y))
    monkeypatch.setattr(hunt,"camera_from_frame",lambda *_:(tf.bearing_deg((0,0),(1,0)),1,True))
    backend=Obj(key_down=t.keys.add,key_up=t.keys.discard,tap_key=Mock(),click_normalized=Mock())
    def ensure(state):
        t.state=state
        return Obj(ok=True)
    vision=Obj(detect=lambda image:Obj(state=t.state,combat_screen=False,boss_hp=False))
    mount=Obj(vision=vision,ensure_mode=ensure,ascend_key="SPACE",descend_key="CTRL")
    stop=Obj(wait=advance,is_set=lambda:False)
    def create():
        task=hunt.EggHunt(Obj(teleport=Mock(side_effect=teleport)),Obj(wait_next=frame),backend,
             Obj(cancelled=False,release_all=Mock(),touch=lambda:None),Obj(locate=locate),mount,
             Obj(available=True),EggMarker(),Mock(),lambda:t.now,Mock(),None,tmp_path/"db",{"flyoverScan":False})
        task.stop=stop
        task.deadline=1000
        return task
    return create(),create,t,n


def test_full_flight_pick_and_resume(rig):
    a,create,t,n=rig
    a.prompt=Mock(side_effect=["神秘的蛋","神秘的蛋",None])
    a.label=Mock(return_value="获得物品")
    r=a.run(stop_event=a.stop)
    assert r.status=="finished" and a.visits[n["id"]]=="picked"
    assert abs(a.h-t.speed)<.01
    assert a.hook.call_count>3 and not t.keys
    a.backend.tap_key.assert_called_once_with("F",hold=.06)
    a.backend.click_normalized.assert_called_once()
    assert a.marks()[0][4] and a.progress["eggPicked"]==1
    b=create()
    assert b.run(stop_event=b.stop).ticks==0
    b.transport.teleport.assert_not_called()


def test_wrong_item_deferred(rig):
    a,create,t,n=rig
    a.prompt=lambda img:"采集"
    assert a.run(stop_event=a.stop).status=="partial"
    a.backend.tap_key.assert_not_called()
    assert not create().visits and not t.keys


def test_unconfirmed_reward(rig):
    a,create,t,n=rig
    a.prompt=lambda img:"神秘的蛋"
    a.label=lambda *args:"物品不足"
    assert a.run(stop_event=a.stop).status=="partial"
    a.backend.tap_key.assert_called_once()
    a.backend.click_normalized.assert_not_called()
    assert not create().visits


def test_frozen_screen(rig):
    a,create,t,n=rig
    t.frozen=True
    assert a.run(stop_event=a.stop).status=="partial"
    assert not t.keys and not create().visits


def test_empty_then_rediscovery(rig):
    a,create,t,n=rig
    a.prompt=lambda img:None
    assert a.run(stop_event=a.stop).status=="finished"
    assert create().run(stop_event=a.stop).ticks==0
    x,y=a.tf.world_to_canvas(n["x"],n["z"])
    assert create().plan.update(marks=[(7,n["region"],x,y,True,False)])["groups"]


def test_interrupt_releases_keys(rig):
    a,_,t,_=rig
    a.stop.wait=lambda dt:True
    with pytest.raises(InterruptedError):
        a.pulse("WA",.5)
    assert not t.keys


def test_selected_row(rig):
    a,_,_,_=rig
    a.detector.detect_multi_row_f_prompt=lambda img:Obj(present=True,norm_x=.57,norm_y=.55)
    def recognize(img,roi,**kw):
        assert .52<roi[1]<.55<roi[3]<.58 and not kw["fallback"]
        return Obj(compact=lambda:"神秘的蛋？",lines=[dict(score=.94)])
    a.ocr.recognize_region=recognize
    assert a.prompt(np.zeros((720,1280,3)))=="神秘的蛋"


@pytest.mark.parametrize("speed",[2.,4.7,12.,21.,32.])
def test_adapt_mount_speed(rig,speed):
    a,_,t,n=rig
    t.speed=speed
    t.pos=(n["x"]-35,n["z"])
    a.prompt=lambda img:None
    assert a.run(stop_event=a.stop).status=="finished"
    assert abs(a.h-speed)<.01 and t.state=="walk" and not t.keys


def test_pure_fly_mount_descends_and_dismounts_via_from_fly(rig):
    """Pure flying mounts stay in state='fly' during CTRL descent, then dismount via ensure_mode('walk', from_fly=True)."""
    a, _, t, n = rig
    # Do NOT switch state to 'mount' on CTRL — simulate a pure flying mount!
    orig_wait = a.stop.wait
    def pure_fly_wait(dt):
        t.now += dt
        if "W" in t.keys:
            t.pos = (t.pos[0] + dt * t.speed, t.pos[1])
    a.stop.wait = pure_fly_wait
    dismount_calls = []
    def ensure(state, *, from_fly=False):
        dismount_calls.append((state, from_fly))
        t.state = state
        return Obj(ok=True, state=state, reason="ok")
    a.mount.ensure_mode = ensure
    a.prompt = Mock(side_effect=["火花雀的蛋", "火花雀的蛋", None])
    a.label = Mock(return_value="获得物品")
    res = a.run(stop_event=a.stop)
    assert res.status == "finished"
    assert ("walk", True) in dismount_calls
    assert a.visits[n["id"]] == "picked"
    a.backend.tap_key.assert_called_once_with("F", hold=.06)


def test_failed_dismount_never_presses_f(rig):
    a, _, t, n = rig
    a.mount.vision.detect = lambda img: Obj(state="fly", combat_screen=False, boss_hp=False)
    a.mount.ensure_mode = lambda state, **kw: Obj(ok=(state == "fly"), state="fly", reason="timeout")
    assert a.run(stop_event=a.stop).status == "partial"
    assert not t.keys and not a.visits and t.state != "walk"
    a.backend.tap_key.assert_not_called()


def test_mount_stuck_no_pickup(rig):
    a,_,t,n=rig
    t.speed=0
    assert a.run(stop_event=a.stop).status=="partial"
    assert not t.keys and not a.visits
    a.backend.tap_key.assert_not_called()


def test_uncalibrated_plan_has_no_assumed_eta(rig):
    a,_,_,_=rig
    assert a.plan.update()["groups"][0]["travelSeconds"] is None


def test_runner_egg_args():
    from engine.automation.runner import build_parser
    args=build_parser().parse_args(["--task","eggs","--egg-options",'{"picked":[7]}'])
    assert args.task=="eggs" and args.egg_options=='{"picked":[7]}'


def test_selected_nodes_filter_and_mount_wheel_auto_switch(tmp_path, monkeypatch):
    from engine.automation.core.mount_controller import ModeResult, MountController

    all_nodes = hunt.load_nodes()
    # Pick 2 nodes in same group: node0 (prev='beacon') and node1 (prev=node0['id'])
    n0 = all_nodes[0]
    n1 = next(n for n in all_nodes if n["prev"] == n0["id"])
    monkeypatch.setattr(hunt, "load_nodes", lambda: [n0, n1])

    # Only select n0; n1 must be excluded and never visited!
    tf = map_transform(n0["region"])
    t = Obj(now=0.0, pos=(n0["x"] - 4, n0["z"]), keys=set(), state="fly", speed=12.0)

    def advance(dt):
        t.now += dt
        if "CTRL" in t.keys:
            t.state = "mount"
        if "W" in t.keys:
            t.pos = (t.pos[0] + dt * t.speed, t.pos[1])

    def frame(seq, timeout):
        advance(0.12)
        image = np.zeros((200, 400, 3), dtype=np.uint8)
        image[:100] = 90 + (seq % 100)
        return Obj(seq=seq + 1, image=image, ts=t.now)

    def locate(img, ts):
        x, y = tf.world_to_canvas(*t.pos)
        return Obj(region=n0["region"], x=x, y=y, ts=ts, confidence=0.9)

    def teleport(*a, **kw):
        x, y = tf.world_to_canvas(*t.pos)
        return Obj(ok=True, beacon=dict(actualX=x, actualY=y))

    monkeypatch.setattr(hunt, "camera_from_frame", lambda *_: (tf.bearing_deg((0, 0), (1, 0)), 1, True))
    backend = Obj(key_down=t.keys.add, key_up=t.keys.discard, tap_key=Mock(), click_normalized=Mock())
    ensure_fly_calls = []

    def ensure_flying_mount(policy="auto_wheel", preferred_slot="up"):
        ensure_fly_calls.append((policy, preferred_slot))
        t.state = "fly"
        return ModeResult(True, "fly", f"wheel:{preferred_slot}", 1, "fly")

    def ensure(state):
        t.state = state
        return Obj(ok=True)

    vision = Obj(detect=lambda image: Obj(state=t.state, combat_screen=False, boss_hp=False))
    mount = Obj(vision=vision, ensure_mode=ensure, ensure_flying_mount=ensure_flying_mount,
                ascend_key="SPACE", descend_key="CTRL")
    stop = Obj(wait=advance, is_set=lambda: False)

    task = hunt.EggHunt(
        Obj(teleport=Mock(side_effect=teleport)), Obj(wait_next=frame), backend,
        Obj(cancelled=False, release_all=Mock(), touch=lambda: None), Obj(locate=locate), mount,
        Obj(available=True), EggMarker(), Mock(), lambda: t.now, Mock(), None, tmp_path / "db",
        {"selectedNodes": [n0["id"]], "mountPolicy": "slot", "mountWheelSlot": "right", "initialSpeed": 15.0, "flyoverScan": False},
    )
    task.stop = stop
    task.deadline = 1000
    task.prompt = Mock(side_effect=["神秘的蛋", "神秘的蛋", None])
    task.label = Mock(return_value="获得物品")
    res = task.run(stop_event=stop)
    assert res.status == "finished"
    assert task.visits == {n0["id"]: "picked"}
    assert n1["id"] not in task.visits
    assert ensure_fly_calls and ensure_fly_calls[0] == ("slot", "right")
    assert task.progress["eggMountSlot"] == "right"
    assert task.progress["eggTotalSelected"] == 1

    # Also test MountController.ensure_flying_mount probing wheel when current mount can't fly!
    wheel_ops = []
    fake_backend = Obj(
        key_down=lambda k: wheel_ops.append(("down", k)),
        key_up=lambda k: wheel_ops.append(("up", k)),
        move_rel=lambda dx, dy: wheel_ops.append(("rel", dx, dy)),
        emergency_stop=lambda: None,
        keyguard=Obj(empty=True),
    )
    clk = [0.0]
    mc = MountController(Obj(), fake_backend, clock=lambda: clk[0], sleep=lambda s: clk.__setitem__(0, clk[0] + s))
    fly_attempts = [0]
    def fake_ensure_mode(target, **kw):
        if target == "walk":
            return ModeResult(True, "walk", "ok", 0, "walk")
        fly_attempts[0] += 1
        # Attempt 1 (current ground mount) fails; Attempt 2 (slot 'right') fails; Attempt 3 (slot 'up') succeeds!
        if fly_attempts[0] < 3:
            return ModeResult(False, "fly", "timeout", 2, "mount")
        return ModeResult(True, "fly", "ok", 1, "fly")

    mc.ensure_mode = fake_ensure_mode
    res_mc = mc.ensure_flying_mount(policy="auto_wheel", preferred_slot="right")
    assert res_mc.ok is True
    assert res_mc.reason == "wheel:up"
    assert mc._selected_fly_slot == "up"
    assert ("down", "T") in wheel_ops and ("up", "T") in wheel_ops


def test_skip_silent_tracks_false_visits_covered_nests(rig):
    from engine.automation.core.star_markers import append_silent_egg_track

    a, _, t, n = rig
    tf = map_transform(n["region"])
    fx, fy = tf.world_to_canvas(n["x"] + 20.0, n["z"])
    assert append_silent_egg_track(a.db, n["region"], fx, fy) is True

    # Default skipSilentTracks=True skips the nest covered by today's silent flight track and explains why.
    task_skip = hunt.EggHunt(
        a.transport, a.hub, a.backend, a.session, a.locator, a.mount,
        a.ocr, a.egg, a.hook, a.clock, Mock(), None, a.db,
        {"selectedNodes": [n["id"]], "skipSilentTracks": True},
    )
    task_skip.stop = a.stop
    task_skip.deadline = 1000
    res_skip = task_skip.run(stop_event=a.stop)
    assert res_skip.status == "finished"
    assert res_skip.ticks == 0
    assert "足迹跳过 1" in task_skip.progress["eggMessage"]

    # skipSilentTracks=False ignores silent tracks and actually visits & picks the nest.
    task_visit = hunt.EggHunt(
        a.transport, a.hub, a.backend, a.session, a.locator, a.mount,
        a.ocr, a.egg, a.hook, a.clock, Mock(), None, a.db,
        {"selectedNodes": [n["id"]], "skipSilentTracks": False, "flyoverScan": False},
    )
    task_visit.stop = a.stop
    task_visit.deadline = 1000
    task_visit.prompt = Mock(side_effect=["神秘的蛋", "神秘的蛋", None])
    task_visit.label = Mock(return_value="获得物品")
    res_visit = task_visit.run(stop_event=a.stop)
    assert res_visit.status == "finished"
    assert res_visit.ticks == 1
    assert task_visit.visits[n["id"]] == "picked"



def test_walk_until_egg_prompt_then_stop(rig):
    a, _, t, n = rig
    t.state = "walk"
    t.pos = n["x"], n["z"]
    a.region = n["region"]
    a.tf = map_transform(a.region)
    a.check_day = Mock()
    a.prompt = lambda img: "神秘的蛋" if a.backend.tap_key.call_count >= 3 else None
    a.reward = Mock(return_value="picked")
    assert a.inspect(n) == "picked"
    assert [c.args[0] for c in a.backend.tap_key.call_args_list] == list("WDSF")


def test_high_altitude_bright_sky_unknown_flight_hud_does_not_abort_or_teleport(rig):
    """After high-altitude climb, bright sky/mist can make mount_vision return 'unknown'.
    EggHunt must keep flying smoothly to the nest and land cleanly instead of throwing '飞行状态丢失'."""
    a, _, t, n = rig
    t.pos = (n["x"] - 35.0, n["z"])
    t.state = "unknown"  # Simulate bright sky making Space/Ctrl HUD return 'unknown' continuously!
    a.mount.ensure_mode = lambda target, **kw: (
        setattr(t, "state", "walk" if target == "walk" else "unknown")
        or Obj(ok=True, state=target, reason="ok")
    )
    a.prompt = Mock(side_effect=["神秘的蛋", "神秘的蛋", None])
    a.reward = Mock(return_value="picked")
    res = a.run(stop_event=a.stop)
    assert res.status == "finished"
    assert a.visits.get(n["id"]) == "picked"
    assert not a.deferred


def test_reward_dismisses_static_egg_screen_even_when_ocr_takes_1_9s(rig):
    """Regression: PaddleOCR taking 1.9s on '获得！' must NEVER discard the left-click
    because of `clock() - f.ts > 0.9`; it must click to close the egg screen and return 'picked'."""
    a, _, t, n = rig
    t.state = "walk"
    t.pos = (n["x"], n["z"])
    a.region = n["region"]
    a.tf = map_transform(a.region)
    a.check_day = Mock()
    a.prompt = Mock(return_value=None)

    def slow_ocr_label(img, roi):
        t.now += 1.90  # Realistic PaddleOCR latency (> 0.9s!)
        return "获得"

    a.label = slow_ocr_label
    assert a.reward((n["x"], n["z"])) == "picked"
    assert a.backend.click_normalized.call_count >= 1
