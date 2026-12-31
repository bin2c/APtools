"""Offline tests of the production boss queue and steering entry points."""
import json
import threading
import pytest
from pathlib import Path
from types import SimpleNamespace as NS
from engine.automation.core import boss_runtime as b
from engine.automation.perception.locator_service import LocatorFix
from engine.automation.tests.helpers import FakeBackend,StubHub
from engine.automation.tests.conftest import FakeClock
NAMES = ["森彩灵蝶", *json.loads((Path(__file__).parents[2]/"boss_presets/index.json").read_text("utf8"))]


@pytest.mark.parametrize("name", NAMES)
def test_cancel_after_steering(name):
    clock=FakeClock()
    stop=threading.Event()
    target=b.BossTargetCatalog().resolve(name)
    data,key=b.load_preset_for(target)
    plan=b.from_preset(data,key=key,region=target.region)
    x,y=data['anchor']['landing']
    fix=LocatorFix(target.region,x,y,0.95,26.6,clock())
    bus=StubHub(clock)
    raw=bus.wait_next
    def read(seq,timeout):
        clock.advance(.05)
        if bus.last_seq>=5:stop.set()
        return raw(seq,timeout)
    bus.wait_next=read
    backend=FakeBackend()
    session=NS(cancelled=False,paused=False,touch=lambda:None)
    try:
        result=b._follow_plan(plan=plan,target=target,bus=bus,backend=backend,
            locator=NS(locate=lambda *a,**k:fix),mount=NS(ensure_mode=lambda mode:True),
            session=session,teleport=NS(teleport=lambda *a,**k:NS(ok=True)),stop_event=stop,
            clock=clock,sleep=clock.sleep,report=lambda *a:None,on_event=None,
            task_cfg=b.default_store().load('tasks'),nav_cfg=b.default_store().load('navigation'))
        assert any(op[0] in ("move_rel", "down") for op in backend.ops)
        assert result == (False, "stopped")
        assert backend.keyguard.empty and not backend.down_now and not backend.buttons_down
    finally:
        backend.emergency_stop()

@pytest.mark.parametrize("cancel", [True, False])
def test_boss_queue_entry(tmp_path, monkeypatch, cancel):
    stop = threading.Event()
    backend = FakeBackend()
    states, fights = [], []
    queue = [(name, 1) for name in NAMES[1:3]]

    def approach(**kw):
        kw["backend"].key_down("W")
        if cancel:
            stop.set()
        return True, "ok"

    def combat(**kw):
        fights.append(kw["target"].name)
        return dict(victory=True, duration=2, ult=0, skill=0, kibo=0)

    monkeypatch.setattr(b, "_follow_plan", approach)
    monkeypatch.setattr(b, "run_combat_round", combat)
    result = b.run_boss_queue_round005(hwnd=1, queue=queue, slot_classes_raw="",
        stop_event=stop, emit_state=lambda *a, **kw: states.append(a[0]),
        cap=NS(), ocr_worker=NS(), diag_dir=tmp_path/"diag",
        backend_factory=lambda:backend, locator=NS())
    assert result["reason"] == ("stopped" if cancel else "finished"), result
    assert len(fights) == result["completed"] == (0 if cancel else 2)
    assert ("DONE" in states) == (not cancel)
    assert backend.keyguard.empty and not backend.down_now and not backend.buttons_down


def test_account_bound_resume():
    queue = [(NAMES[1], 2)]
    catalog = b.BossTargetCatalog()
    detail = b.make_checkpoint_detail(queue, "A", catalog, completed=1, total=2, cycle=0)
    for account in ("A", "B"):
        decision = b.validate_checkpoint(detail, queue=queue, account=account, start_step=1, catalog=catalog)
        assert decision["ok"] == (account == "A")

