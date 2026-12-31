import pytest
import json
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from engine.automation.tests.helpers import StubHub, FakeLocator, FakeBackend, Fix


def test_all_preset_paths_and_modes(clock, monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]))
    import boss_preset as bp
    from automation.core.map_teleport import TeleportOutcome
    names = json.loads((bp.ROOT / 'index.json').read_text('utf8'))
    assert len(names) == 25 and bp.load_preset("柯瑞夏") is None
    for name in names:
        data = bp.load_preset(name)
        route = bp.build_route(data)
        pts = data['points']
        backend = FakeBackend()
        modes = []
        def prepare(mode):
            modes.append(mode)
            return True
        def start(_pose):
            x,y = data['anchor']['landing']
            return TeleportOutcome(True, beacon={'x':x,'y':y})
        def locate(i, ts):
            return Fix(*pts[min(i-1,len(pts)-1)],region=route.region)
        task = bp.PresetTask(hub=StubHub(clock), locator=FakeLocator(locate), backend=backend,
            route=route, start_teleport_handler=start, clock=clock, sleep=clock.sleep,
            config=deepcopy(bp.default_store().load("tasks")),
            nav_config=deepcopy(bp.default_store().load("navigation")),
            mount_controller=SimpleNamespace(ensure_mode=prepare))
        task._is_cutscene = lambda frame: False
        task.nav_cfg['follow'].update(waypoint_accept_radius=15,arrival_radius=18)
        task.route_cfg['segment_arrival_radius']=18
        task.lifts={int(i):v for i,v in data['lift'].items()}
        task.stop=SimpleNamespace(is_set=lambda:False,wait=clock.sleep)
        result=task.run(max_rounds=1,timeout_sec=60,resume=False)
        assert result.status=='finished', (name,result)
        assert modes==(['fly','walk'] if data['land'] else ['walk']), (name,modes)
        assert backend.keyguard.empty


def test_preset_stop_during_lift_releases_controls(clock, monkeypatch):
    import threading
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]))
    import boss_preset as bp
    from automation.core.navigator import DriveCommand
    stop = threading.Event()
    backend = FakeBackend()
    backend.key_callback = lambda key: stop.set() if key == "SPACE" else None
    task = bp.PresetTask(hub=StubHub(clock), locator=FakeLocator(lambda *_:None),
                         backend=backend, route=bp.build_route(bp.load_preset("菜鸡")),
                         clock=clock, sleep=clock.sleep, interrupts=bp.StopAware(stop))
    task.stop = stop
    task.lifts = {3:.2}
    cmd = DriveCommand(True,False,False,0,3,(0,0),0,80)
    task._apply_motion(cmd)
    assert stop.is_set() and "SPACE" not in backend.down_now
    task._apply_motion(cmd)
    assert backend.keyguard.empty


def test_known_challenge_uses_spawn_and_boss_not_other_route(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]))
    import boss_preset as bp
    data = bp.challenge_route("森彩灵蝶")
    route = bp.build_route(data)
    assert route.start_teleport_id == "1001004"
    assert route.waypoints[0].y == 3546.18
    assert route.waypoints[-1].y == 3271.57
    assert bp.challenge_route("雷雷云") is None


def test_landing_requires_image_evidence_and_second_frame(monkeypatch):
    import cv2
    root = Path(__file__).resolve().parents[3]
    monkeypatch.syspath_prepend(str(root / "engine"))
    import boss_preset as bp
    image = cv2.imread(str(root/"tools/replay_tests/real_frames/13_after_teleport_world.jpg"))
    loc = bp.LocatorService()
    try:
        loc.expect_landing("xysg",2699,5264)
        assert loc.locate(image, 1.0) is None and loc.tracker.candidate is None
        loc.reset()
        loc.expect_landing("fls",3850,5780)
        assert loc.locate(image, 2.0) is None
        fix = loc.locate(image, 2.1)
        assert fix.region == "fls" and abs(fix.x-3858)<6 and abs(fix.y-5786)<6
    finally:
        loc.close()


def test_existing_tracking_is_never_cancelled(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]))
    import auto_boss_runner as runner
    monkeypatch.setattr(runner,"_write_log",lambda _:None)
    clicks, keys = [], []
    monkeypatch.setattr(runner,"tap_key",lambda key, **kw: keys.append(key))
    monkeypatch.setattr(runner,"click_client",lambda *args: clicks.append(args))
    monkeypatch.setattr(runner,"visible_client",lambda _: (0,0,1920,1080))
    monkeypatch.setattr(runner,"is_loading_or_transition",lambda _:False)
    monkeypatch.setattr(runner,"time",SimpleNamespace(sleep=lambda _:None))
    def find(frame,ocr,box,keywords,scale):
        return (.5,.5) if keywords[0] in ("铁鬃霸主","取消追踪") else None
    monkeypatch.setattr(runner,"_find_text_pos_in_box",find)
    stop = SimpleNamespace(is_set=lambda:False,wait=lambda _:False)
    assert runner.track_and_teleport_boss(hwnd=1,cap=SimpleNamespace(wait_frame=lambda **kw:1),
        ocr=None,boss_name="铁鬃霸主",stop_event=stop,report=lambda _:None)
    assert len(clicks)==1 and keys==["M","ESC"]


@pytest.mark.parametrize(
    ("task_cfg", "expected_probe"),
    [
        ({}, True),
        ({"boss": {"probe_daily_before_teleport": False}}, False),
        ({"boss": {"verify_daily_count": True}}, True),
    ],
)
def test_mythical_bosses_use_registered_waypoint_ids(task_cfg, expected_probe):
    from types import SimpleNamespace
    from unittest.mock import Mock

    from engine.automation.core.boss_engagement import BossTargetCatalog
    from engine.automation.core.boss_follow import approach_tracked

    catalog = BossTargetCatalog()
    for name, waypoint in (("柯瑞夏", "1011002"), ("阿玛尔蒂亚", "1011003")):
        controller = Mock()
        controller.teleport.return_value = SimpleNamespace(ok=False, reason="landing_timeout", stage="wait_landing")
        result = approach_tracked(
            target=catalog.resolve(name), teleport=controller, bus=None, backend=None,
            ocr=None, locator=None, session=None, stop_event=None, clock=None,
            sleep=None, report=Mock(), nav_cfg={}, task_cfg=task_cfg, held=set(),
        )
        controller.teleport.assert_called_once_with("fls", choice=waypoint, boss_name=name, probe_separate_card=expected_probe)
        assert result == (False, "landing_timeout")
