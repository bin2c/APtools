"""Unit tests for calibrated Kibo Duel full-loop & universal XXXm tracking engine."""

from __future__ import annotations

from pathlib import Path
import sys

import cv2
import pytest
import numpy as np

ENGINE_DIR = Path(__file__).resolve().parents[2]
if str(ENGINE_DIR) not in sys.path:
    sys.path.insert(0, str(ENGINE_DIR))

from engine.automation.perception.nav_vision import DistanceMarker
import kibo_duel_runner as kd


def test_parse_kibo_duel_options():
    d = kd.parse_kibo_duel_options("kibo_duel")
    assert d.region == "fls" and d.use_fly is True and d.arrival_mode == "duel" and d.continuous is True and d.auto_pick_npc is True

    g = kd.parse_kibo_duel_options("kibo_duel:region=xysg:move=ground:arrival=stop:continuous=0:autopick=0")
    assert g.region == "xysg" and g.use_fly is False and g.arrival_mode == "stop" and g.continuous is False and g.auto_pick_npc is False

    c = kd.parse_kibo_duel_options("kibo_duel:region=弗里斯城堡")
    assert c.region == "fls"
    cur = kd.parse_kibo_duel_options("kibo_duel:region=current")
    assert cur.region == "current"


def test_compute_marker_steering_143m_climb_land_and_arrive():
    m_far = DistanceMarker(norm_x=0.37, norm_y=0.46, meters=143, text="143m")
    cmd_far = kd.compute_marker_steering(m_far, use_fly=True, currently_flying=False)
    assert not cmd_far.arrived and cmd_far.want_fly is True and cmd_far.dx < 0 and cmd_far.hold_w is True

    m_high = DistanceMarker(norm_x=0.51, norm_y=0.24, meters=90, text="90m")
    cmd_high = kd.compute_marker_steering(m_high, use_fly=True, currently_flying=True)
    assert cmd_high.dx == 0 and cmd_high.hold_space is True and cmd_high.hold_ctrl is False

    m_near = DistanceMarker(norm_x=0.50, norm_y=0.68, meters=15, text="15m")
    assert kd.compute_marker_steering(m_near, use_fly=True, currently_flying=True).want_fly is False

    m_arr = DistanceMarker(norm_x=0.50, norm_y=0.50, meters=6, text="6m")
    cmd_arr = kd.compute_marker_steering(m_arr, use_fly=True, currently_flying=False)
    assert cmd_arr.arrived is True and cmd_arr.hold_w is False


def test_detect_duel_map_npcs_and_difficulty_checkmark_pixels():
    # Synthetic 1920x1080 duel map: 3 NPC cards (slots 0 & 2 beaten with green check, slot 1 unbeaten)
    frame = np.full((1080, 1920, 3), 50, dtype=np.uint8)
    for idx, beaten in ((0, True), (1, False), (2, True)):
        ny = kd.DUEL_MAP_NPC_Y0 + idx * kd.DUEL_MAP_NPC_STEP_Y
        y0, y1 = int((ny - 0.026) * 1080), int((ny + 0.024) * 1080)
        frame[y0:y1, int(0.08 * 1920):int(0.175 * 1920)] = (220, 232, 238)  # warm card paper
        if beaten:
            # Bright teal-green checkmark in HSV H~78 -> BGR (140, 200, 60)
            frame[int((ny - 0.022) * 1080):int((ny - 0.004) * 1080), int(0.158 * 1920):int(0.170 * 1920)] = (140, 200, 60)
    rows = kd.detect_duel_map_npcs(frame)
    assert len(rows) == 3
    assert [r["beaten"] for r in rows] == [True, False, True]

    # Difficulty screen: I Easy beaten, II Normal unbeaten -> picks II Normal
    diff = np.full((1080, 1920, 3), 120, dtype=np.uint8)
    diff[int(0.66 * 1080):int(0.69 * 1080), int(0.42 * 1920):int(0.44 * 1920)] = (140, 200, 60)
    _, _, label = kd.pick_difficulty_card(diff)
    assert label == "II 普通难度"


def test_is_duel_arena_frame_detects_blue_and_red_top_bars():
    arena = np.full((1080, 1920, 3), 80, dtype=np.uint8)
    # Left blue HP bar (BGR: high B, low R) + right orange-red HP bar (BGR: high R, low B)
    arena[int(0.025 * 1080):int(0.038 * 1080), int(0.20 * 1920):int(0.40 * 1920)] = (230, 150, 30)
    arena[int(0.025 * 1080):int(0.038 * 1080), int(0.60 * 1920):int(0.80 * 1920)] = (35, 95, 235)
    ok, _ = kd.is_duel_arena_frame(arena, ocr=None)
    assert ok is True

    blank = np.full((1080, 1920, 3), 80, dtype=np.uint8)
    ok2, _ = kd.is_duel_arena_frame(blank, ocr=None)
    assert ok2 is False


def test_detect_duel_head_badge_matches_composited_template_across_resolutions():
    tmpl = kd._load_head_badge_template()
    assert tmpl is not None
    t_bgr, t_msk = tmpl
    th, tw = t_bgr.shape[:2]

    # Blank overworld frame must return None
    blank = np.full((1080, 1920, 3), 90, dtype=np.uint8)
    assert kd.detect_duel_head_badge(blank) is None

    # Composite circular duel badge onto 1080p frame at (0.50, 0.36)
    frame = blank.copy()
    x0, y0 = int(0.50 * 1920) - tw // 2, int(0.36 * 1080) - th // 2
    alpha = (t_msk.astype(np.float32) / 255.0)[:, :, None]
    patch = frame[y0:y0 + th, x0:x0 + tw].astype(np.float32)
    frame[y0:y0 + th, x0:x0 + tw] = (t_bgr * alpha + patch * (1.0 - alpha)).astype(np.uint8)

    hit = kd.detect_duel_head_badge(frame)
    assert hit is not None
    score, nx, ny = hit
    assert score >= 0.90
    assert abs(nx - 0.50) < 0.015 and abs(ny - 0.36) < 0.015


def test_find_recommended_card_template_and_ocr_fallback():
    tmpl = kd._load_recommend_pill_template()
    assert tmpl is not None
    t_bgr, t_msk = tmpl
    th, tw = t_bgr.shape[:2]

    blank = np.full((1080, 1920, 3), 85, dtype=np.uint8)
    assert kd.find_recommended_card(blank, ocr=None) is None

    # Composite upright recommend pill above center card at (0.52, 0.76)
    frame = blank.copy()
    x0, y0 = int(0.52 * 1920) - tw // 2, int(0.76 * 1080) - th // 2
    alpha = (t_msk.astype(np.float32) / 255.0)[:, :, None]
    patch = frame[y0:y0 + th, x0:x0 + tw].astype(np.float32)
    frame[y0:y0 + th, x0:x0 + tw] = (t_bgr * alpha + patch * (1.0 - alpha)).astype(np.uint8)

    hit = kd.find_recommended_card(frame, ocr=None)
    assert hit is not None
    cx, cy, src = hit
    assert src.startswith("pill(")
    assert abs(cx - 0.52) < 0.025 and 0.84 <= cy <= 0.93

    # OCR fallback when template does not match
    class _MockOcr:
        def recognize(self, crop, scale=1.6):
            cw = crop.shape[1]
            return {"lines": [{"text": "推荐", "x": cw * 0.72, "w": 40}]}

    hit_ocr = kd.find_recommended_card(blank, ocr=_MockOcr())
    assert hit_ocr is not None
    ox, oy, osrc = hit_ocr
    assert osrc == "ocr_recommend"
    assert 0.60 <= ox <= 0.70 and oy == kd.ARENA_HAND_Y


def test_detect_duel_map_tiers_and_world_map_region_click():
    # Synthetic 1080p duel map: slots 0..6 unlocked (slot 0 selected orange), slots 7..8 locked dim
    frame = np.full((1080, 1920, 3), 65, dtype=np.uint8)
    for idx, ny in enumerate(kd.DUEL_MAP_TIER_YS):
        y0, y1 = int((ny - 0.020) * 1080), int((ny + 0.020) * 1080)
        if idx == 0:
            # Bright orange highlight in BGR (high R, mid G, low B)
            frame[y0:y1, int(0.018 * 1920):int(0.054 * 1920)] = (45, 145, 240)
        elif idx <= 6:
            # Crisp white star icon (low S, high V)
            frame[y0:y1, int(0.026 * 1920):int(0.046 * 1920)] = (238, 238, 238)
        else:
            # Dim grey locked icon
            frame[y0:y1, int(0.028 * 1920):int(0.044 * 1920)] = (120, 120, 120)

    tiers = kd.detect_duel_map_tiers(frame)
    assert len(tiers) == 9
    assert [t["selected"] for t in tiers] == [True] + [False] * 8
    assert [t["locked"] for t in tiers] == [False] * 7 + [True, True]

    class _MockWorldOcr:
        def recognize(self, crop, scale=1.15):
            return {"lines": [{"text": "新芽山谷", "x": 800, "y": 400, "w": 80, "h": 24}]}

    hit = kd.find_world_map_region_click(frame, _MockWorldOcr(), "fls")
    assert hit is not None
    assert hit[2] == "world_fallback"
    assert hit[0] == kd.WORLD_MAP_FALLBACK_POS["fls"][0]


def test_duel_eighth_tier_green_map_and_stability():
    import kibo_duel_runner as duel
    assert duel.ARENA_RECOMMEND_INTERVAL_SEC == 5
    frame = np.full((1440,2560,3), (97,140,76),np.uint8)
    frame[920:1028,30:162]=(16,150,250)
    for i in range(7):
        y=223+i*97
        frame[y-40:y+40,188:444]=(195,211,223)
        if i in (0,1,6):
            cv2.polylines(frame,[np.array([[407,y-17],[416,y-9],[431,y-30]])],False,(60,104,55),5)
    for h in (720,900,1080,1440,2160):
        img=cv2.resize(frame,(int(h*16/9),h))
        rows=duel.stable_duel_rows(img,img,7,"fls")
        assert [r["slot"]+1 for r in rows if not r["beaten"]]==[3,4,5,6]
        assert duel.stable_duel_rows(img,None,7) is None
        assert duel.stable_duel_rows(img,img,6) is None


def test_duel_recording_maps_only_exact_slot(tmp_path, monkeypatch):
    import threading
    import kibo_duel_runner as duel
    from engine.automation import runner
    from engine.automation.runner_record import save_route_record
    rid = "duel_fls_8_3"
    path = tmp_path/"automation"/"duel_routes"/(rid+".json")
    route = dict(id=rid,region="fls",name="8-3",type="route",loop=False,startTeleportId="2001001",
                 segments=[dict(index=0,mode="walk",action="move",waypoints=[dict(x=1299,y=3359),dict(x=1312,y=3350)])])
    save_route_record(path,path,route)
    rec = duel.duel_route_for(tmp_path,"fls",7,2)
    assert rec == (rid,path,"2001001")
    assert duel.duel_route_for(tmp_path,"xysg",7,2) is None
    assert duel.duel_route_for(tmp_path,"fls",7,3) is None
    calls=[]
    stop=threading.Event()
    monkeypatch.setattr(runner,"main",lambda args,external_stop: calls.append((args,external_stop)) or 0)
    assert duel.follow_duel_route(rec,tmp_path,123,stop)
    args=runner.build_parser().parse_args(calls[0][0])
    assert args.route_id==rid and args.max_rounds==1 and args.start_teleport_id=="2001001"
    assert calls[0][1] is stop
    stop.set()
    assert not duel.follow_duel_route(rec,tmp_path,123,stop)
    assert len(calls)==1


def test_same_npc_number_across_maps(tmp_path):
    from engine.automation.runner_record import save_route_record
    import kibo_duel_runner as duel
    maps = {"xysg":"1001005", "fls":"2001001", "xll":"3001001"}
    for region, beacon in maps.items():
        rid = f"duel_{region}_1_2"
        file = tmp_path/"automation"/"duel_routes"/(rid+".json")
        save_route_record(file,file,dict(id=rid,region=region,startTeleportId=beacon,segments=[{"index":0}]))
    for region, beacon in maps.items():
        rid, path, origin = duel.duel_route_for(tmp_path,region,0,1)
        assert origin == beacon and rid == f"duel_{region}_1_2" and path.stem == rid
    assert duel.duel_route_for(tmp_path,"current",0,1) is None


@pytest.mark.parametrize("retry",[False, True])
def test_duel_f_saves_capture_outside_routes(tmp_path, monkeypatch, retry):
    import threading, json
    from unittest.mock import Mock
    from types import SimpleNamespace
    from engine.automation import runner_record as rr
    from engine.automation.core.config_schema import load_routes
    commands, events, logs = {}, [], []
    def send(data):
        events.append(data)
        if data.get("event") == ("error" if retry else "origin_detected") and not any(e.get("event")=="segment_started" for e in events) and len(events)<5:
            commands["record"]({"cmd":"record","action":"start_segment","payload":{"strictGuard":True, "autoMode":True}})
    bridge = SimpleNamespace(on=lambda k,v: commands.update({k:v}),send=send)
    user = Mock()
    user.GetForegroundWindow.return_value = 789
    user.GetAsyncKeyState.return_value = 0x8000
    monkeypatch.setattr(rr,"ctypes",SimpleNamespace(windll=SimpleNamespace(user32=user)))
    for obj in ("_RecorderHudOverlay","TeleportMacroRecorder","_beep_async","MountVision"):
        monkeypatch.setattr(rr,obj,Mock())
    real = rr.RouteRecorder
    def new_recorder(*args, **kwargs):
        kwargs["use_thread"] = False
        rec = real(*args,**kwargs)
        def detect():
            if retry and not any(e.get("event")=="error" for e in events):
                raise ValueError("小地图不可见")
            rec.start_teleport_id = "2001001"
            return dict(region="fls",teleportName="测试",teleportId="2001001",distanceWorld=2)
        rec.detect_origin = detect
        start = rec.start_segment
        def sample(*a,**kw):
            out = start(*a,**kw)
            for x in range(100,170,5):
                rec._sample_locked(x,150,region="fls")
            return out
        rec.start_segment = sample
        return rec
    monkeypatch.setattr(rr,"RouteRecorder",new_recorder)
    path=tmp_path/"routes.json"
    rr.run_record_session(hub=SimpleNamespace(last_seq=1),locator=None,bridge=bridge,tasks_cfg={},nav_cfg={},
        route_id="duel_fls_1_2",route_name="弗利斯 1-2",route_type="route",region="fls",
        routes_path=path,seed_path=path,stop_event=threading.Event(),hwnd=789,timeout_sec=.3,
        log=lambda level,message,**fields:logs.append(fields["ev"]))
    assert ("error" in logs) == retry
    assert logs[-4:] == ["origin_detected","segment_started","segment_finished","stop"]
    assert not path.exists()
    dest=tmp_path/"duel_routes"/"duel_fls_1_2.json"
    assert dest.exists(), [e for e in events if e.get("event")=="error"]
    route=load_routes(dest)["routes"][0]
    assert route["startTeleportId"]=="2001001" and not route["loop"] and route["region"]=="fls"
    assert route["segments"][0]["waypoints"][-1]["x"]==165


def test_xll_has_13_slots_and_rejects_truncated_lists():
    import kibo_duel_runner as duel
    from engine.automation.core.duel_roster import valid_slot
    assert [sum(valid_slot("xll",i,j) for j in range(7)) for i in range(9)] == [5,5,3,0,0,0,0,0,0]
    for tier,count in enumerate([5,5,3]):
        f=np.full((1080,1920,3), 42, np.uint8)
        y=int(duel.DUEL_MAP_TIER_YS[tier]*1080)
        f[y-30:y+30,30:110]=(0,147,255)
        for row in range(count):
            ny=round((duel.DUEL_MAP_NPC_Y0+duel.DUEL_MAP_NPC_STEP_Y*row)*1080)
            f[ny-29:ny+29,150:333]=(190,210,222)
        assert len(duel.stable_duel_rows(f,f,tier,"xll"))==count
        f[ny-29:ny+29,150:333]=42
        assert duel.stable_duel_rows(f,f,tier,"xll") is None


def test_all_known_duel_counts():
    from engine.automation.core.duel_roster import COUNTS,valid_slot
    assert COUNTS == {"xll":[5,5,3], "xysg":[5,5,5,5,6,4,7], "fls":[5,5,5,5,5,5,6,7,None]}
    assert not valid_slot("xysg",7,2)
    assert valid_slot("fls",7,2)
    for area,counts in COUNTS.items():
        for i,n in enumerate(counts):
            assert sum(valid_slot(area,i,j) for j in range(9)) == (n or 7)
        assert not valid_slot(area,len(counts),0)


def test_duel_flow_record_f_and_two_double_clicks(tmp_path,monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import Mock, MagicMock
    import kibo_duel_runner as duel
    from engine.automation.backends import input_backend
    from engine.automation.runner_record import save_route_record
    backend = Mock()
    cap = MagicMock()
    cap.__enter__.return_value.wait_frame.return_value=np.zeros((1080,1920,3),np.uint8)
    clicks=[]
    monkeypatch.setattr(input_backend,"ForegroundInputBackend",lambda **kw:backend)
    monkeypatch.setitem(sys.modules,"engine.gacha_ocr_scanner",SimpleNamespace(ContinuousWindowCapture=lambda *a,**k:cap))
    monkeypatch.setitem(sys.modules,"engine.kibo_codex_scanner",SimpleNamespace(_bring_window_to_front=lambda hwnd:True))
    monkeypatch.setitem(sys.modules,"engine.resource_updater",SimpleNamespace(BoxOcrWorker=Mock,
        click_client=lambda rect,x,y:clicks.append((x,y)),visible_client=lambda _: (0,0,1000,1000)))
    monkeypatch.setattr(duel,"ForegroundInterruptionGuard",lambda: SimpleNamespace(check=lambda *a,**kw:SimpleNamespace(reobserve_required=False)))
    monkeypatch.setattr(duel,"TurnCalibrationStore",Mock)
    stages=iter(["duel_map","overworld","npc_prompt","duel_arena","duel_arena","duel_arena","settlement"])
    monkeypatch.setattr(duel,"classify_duel_screen",lambda *a:(next(stages),{}))
    monkeypatch.setattr(duel,"detect_map_region",lambda *a:"xll")
    monkeypatch.setattr(duel,"detect_duel_map_tiers",lambda _: [dict(selected=i==0,tier=i,locked=False) for i in range(3)])
    monkeypatch.setattr(duel,"detect_duel_map_npcs",lambda _: [dict(slot=i,beaten=i==0,greenRatio=.1 if not i else 0.) for i in range(5)])
    monkeypatch.setattr(duel,"find_recommended_card",lambda *a:(.25,.75,"test"))
    times=iter([1,2,10,14.9,15])
    monkeypatch.setattr(duel,"time",SimpleNamespace(sleep=lambda _:None,monotonic=lambda:next(times)))
    seen=[]
    monkeypatch.setattr(duel,"follow_duel_route",lambda record,*a:seen.append(record[0]) or True)
    rid="duel_xll_1_2"
    path=tmp_path/"automation"/"duel_routes"/(rid+".json")
    save_route_record(path,path,dict(id=rid,region="xll",startTeleportId="tp_xll_01",segments=[dict(index=0)]))
    stop=Mock()
    stop.is_set.return_value=stop.wait.return_value=False
    duel.run_kibo_duel(raw_task_id="kibo_duel:region=xll:continuous=0",hwnd=789,diag_dir=tmp_path/"diagnostics",
                       stop_event=stop,report=Mock())
    assert seen==[rid]
    assert [c.args[0] for c in backend.tap_key.call_args_list]==["ESC","F","1","1"]
    assert clicks[:-1]==[(250.,750.)]*4
