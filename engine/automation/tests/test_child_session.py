"""Unit tests for the native Windows Child Session manager & C# host compiler."""

from __future__ import annotations

from pathlib import Path
import sys

import pytest

ROOT_DIR = Path(__file__).resolve().parents[3]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from engine.child_session import manager as cs


def test_inspect_status_returns_structured_fields(tmp_path):
    st = cs.inspect_status(tmp_path)
    for key in (
        "osLabel",
        "edition",
        "supportedEdition",
        "isAdmin",
        "childSessionsEnabled",
        "mstscaxAvailable",
        "cscAvailable",
        "activeChildSessionId",
        "hostRunning",
        "connected",
        "pip",
        "topmost",
        "readonly",
        "fullscreen",
        "background",
        "aptoolsRunningInChild",
        "state",
    ):
        assert key in st
    assert st["hostRunning"] is False
    assert st["connected"] is False
    assert st["pip"] is False
    assert st["topmost"] is False
    assert st["readonly"] is False
    assert st["fullscreen"] is False
    assert st["background"] is False


def test_resolve_work_dir_prefers_repo_root_for_dev_exe():
    dev_exe = ROOT_DIR / "src-tauri" / "target" / "debug" / "aptools.exe"
    assert Path(cs._resolve_work_dir(str(dev_exe))) == ROOT_DIR


def test_build_sys_launch_task_xml_is_valid_utf16_task_schema():
    import xml.etree.ElementTree as ET

    xml_str = cs._build_sys_launch_task_xml(
        r"G:\python3.13\python.exe",
        r"G:\antigravity\AzPrTools\engine\child_session\manager.py",
        r"C:\Users\admin\AppData\Roaming\com.aptools.desktop\child_session\sys_launch_req.json",
    )
    raw = xml_str.encode("utf-16")
    assert raw[:2] in (b"\xff\xfe", b"\xfe\xff")
    root = ET.fromstring(raw.decode("utf-16"))
    assert "S-1-5-18" in xml_str
    assert "<DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>" in xml_str
    assert "_sys_launch" in xml_str
    assert root.tag.endswith("Task")


def test_diagnose_environment_returns_structured_checks(tmp_path):
    rep = cs.diagnose_environment(tmp_path)
    assert rep["total"] == 10
    assert len(rep["checks"]) == 10
    ids = {c["id"] for c in rep["checks"]}
    assert {
        "edition",
        "admin",
        "child_enabled",
        "rdp_policy",
        "hw_gpu",
        "termservice",
        "schedule",
        "rdp_components",
        "rdp_wrapper",
        "hello_passwordless",
    } <= ids
    assert "rebootRecommended" in rep
    assert "rebootReasons" in rep
    assert isinstance(rep.get("accountInfo"), dict)
    assert {
        "username",
        "accountType",
        "accountLabel",
        "loginHint",
        "blankPasswordRestricted",
        "passwordlessHelloOnly",
        "savedLocalhostCred",
    } <= set(rep["accountInfo"].keys())


def test_reboot_hint_persists_within_same_boot_and_clears_after_reboot(tmp_path, monkeypatch):
    monkeypatch.setattr(cs, "_system_boot_epoch", lambda: 1700000000)
    cs._write_reboot_hint(tmp_path, ["已启用远程桌面硬件 GPU 加速（建议重启生效）"])
    needed, reasons = cs._read_reboot_hint(tmp_path)
    assert needed is True
    assert any("GPU" in r for r in reasons)

    # Simulate a reboot (boot epoch advanced by 1 hour) -> auto-clears marker
    monkeypatch.setattr(cs, "_system_boot_epoch", lambda: 1700003600)
    needed2, reasons2 = cs._read_reboot_hint(tmp_path)
    assert needed2 is False
    assert reasons2 == []
    assert not (tmp_path / "reboot_hint.json").exists()


def test_set_blank_password_policy_toggles_registry_when_admin(tmp_path, monkeypatch):
    writes: list[tuple[str, str, str, int]] = []
    monkeypatch.setattr(cs, "_is_admin", lambda: True)
    monkeypatch.setattr(
        cs,
        "_write_reg_dword",
        lambda root, sub, name, val: (writes.append((root, sub, name, val)) or True),
    )
    monkeypatch.setattr(cs, "_check_blank_password_restricted", lambda: writes[-1][3] != 0 if writes else True)

    rep_allow = cs.set_blank_password_policy(True, runtime_dir=tmp_path)
    assert writes[-1][2:] == ("LimitBlankPasswordUse", 0)
    assert rep_allow["accountInfo"]["blankPasswordRestricted"] is False

    rep_restrict = cs.set_blank_password_policy(False, runtime_dir=tmp_path)
    assert writes[-1][2:] == ("LimitBlankPasswordUse", 1)
    assert rep_restrict["accountInfo"]["blankPasswordRestricted"] is True


def test_read_background_logs_aggregates_events(tmp_path):
    rdir = tmp_path / "child_session"
    rdir.mkdir(parents=True, exist_ok=True)
    cs._append_event_log(rdir, "测试子会话启动日志")
    feed = cs.read_background_logs(rdir, limit=20)
    assert any("测试子会话启动日志" in e["message"] for e in feed["entries"])
    assert "gameRunningInChild" in feed
    assert "aptoolsRunningInChild" in feed


def test_ensure_host_exe_compiles_cleanly(tmp_path):
    if sys.platform != "win32" or not cs._find_csc():
        return
    exe = cs.ensure_host_exe(tmp_path)
    assert exe.is_file()
    assert exe.stat().st_size > 4096
    # Second call hits SHA-256 cache cleanly
    exe2 = cs.ensure_host_exe(tmp_path)
    assert exe2 == exe


def test_decode_console_output_handles_gbk_bytes():
    raw = "error CS1010: 常量中有换行符".encode("gbk")
    assert "CS1010" in cs._decode_console_output(raw)
    assert "常量中有换行符" in cs._decode_console_output(raw)


def test_ensure_host_exe_forces_utf8_codepage_and_reports_gbk_failure_detail(tmp_path, monkeypatch):
    class FakeProc:
        returncode = 1
        stderr = b""
        stdout = b"ChildSessionHost.cs(117,25): error CS1010: " + "常量中有换行符".encode("gbk")

    seen = {}

    def fake_run(cmd, **kwargs):
        seen["cmd"] = cmd
        seen["kwargs"] = kwargs
        return FakeProc()

    monkeypatch.setattr(cs, "_find_csc", lambda: Path(r"C:\fake\csc.exe"))
    monkeypatch.setattr(cs.subprocess, "run", fake_run)
    with pytest.raises(RuntimeError) as exc:
        cs.ensure_host_exe(tmp_path)
    assert "/codepage:65001" in seen["cmd"]
    assert "text" not in seen["kwargs"]
    msg = str(exc.value)
    assert "退出码 1" in msg
    assert "CS1010" in msg
    assert "常量中有换行符" in msg


def test_read_host_status_handles_utf8_bom_and_background_logs_stay_live_when_detached(tmp_path, monkeypatch):
    import json, os, time

    base_dir = tmp_path / "appdata"
    rdir = base_dir / "child_session"
    auto_dir = base_dir / "automation_logs"
    rdir.mkdir(parents=True, exist_ok=True)
    auto_dir.mkdir(parents=True, exist_ok=True)

    # 1. BOM-prefixed status.json (as written by C# Encoding.UTF8) must still parse cleanly
    status_payload = {
        "running": True,
        "connected": True,
        "sessionId": 14,
        "pid": os.getpid(),
        "hwnd": 12345,
        "width": 1920,
        "height": 1080,
        "pip": True,
        "topmost": True,
        "readonly": False,
        "fullscreen": False,
        "background": True,
        "state": "后台运行中",
        "error": "",
    }
    (rdir / "status.json").write_bytes(b"\xef\xbb\xbf" + json.dumps(status_payload).encode("utf-8"))
    parsed = cs._read_host_status(rdir)
    assert parsed.get("running") is True
    assert parsed.get("background") is True

    # 2. Even when preview host is closed (hostRunning=False), active child session workers must still stream task logs
    (rdir / "status.json").unlink()
    now = time.time()
    cs._append_event_log(rdir, "启动后台子会话预览 (1920×1080)")
    (auto_dir / "live.jsonl").write_text(
        json.dumps({
            "type": "log",
            "level": "info",
            "ev": "segment_ready",
            "segment": 2,
            "message": "刷闪:segment_ready",
            "ts": now + 1.0,
        }, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(cs, "_wts_active_child_session_id", lambda: 14)
    monkeypatch.setattr(cs, "_list_session_processes", lambda sid: [(1001, "aptools.exe"), (1002, "python.exe")])

    feed = cs.read_background_logs(rdir, limit=30)
    assert feed["sessionId"] == 14
    assert feed["hostRunning"] is False
    assert feed["activePythonWorkers"] == 1
    assert any("段3" in e["message"] and e["source"] == "自动刷闪" for e in feed["entries"])


def test_select_aptools_main_hwnd_never_picks_hud_or_overlay_windows():
    # Simulates real Z-order where topmost hidden HUD/overlay windows appear BEFORE the main APtools window
    WS_EX_TOOLWINDOW = 0x00000080
    candidates = [
        {"hwnd": 1001, "title": "APtools 任务状态", "exStyle": WS_EX_TOOLWINDOW, "visible": False, "iconic": False, "width": 320, "height": 84},
        {"hwnd": 1002, "title": "APtools 小地图覆盖模式", "exStyle": WS_EX_TOOLWINDOW, "visible": False, "iconic": False, "width": 400, "height": 400},
        {"hwnd": 1003, "title": "APtools 任务状态", "exStyle": 0, "visible": True, "iconic": False, "width": 340, "height": 90},
        {"hwnd": 2001, "title": "APtools", "exStyle": 0, "visible": True, "iconic": True, "width": 160, "height": 28},
    ]
    assert cs._select_aptools_main_hwnd(candidates) == 2001
    # If only HUD/overlay windows exist, must return 0 rather than popping a floating HUD
    assert cs._select_aptools_main_hwnd(candidates[:3]) == 0


def test_logoff_cleans_stale_state_when_session_id_is_zero(tmp_path, monkeypatch):
    rdir = tmp_path / "child_session"
    rdir.mkdir(parents=True, exist_ok=True)
    (rdir / "status.json").write_text('{"running":false,"sessionId":0}', encoding="utf-8")
    (rdir / "cmd.txt").write_text("stop", encoding="utf-8")
    monkeypatch.setattr(cs, "_current_process_session_id", lambda: 1)
    monkeypatch.setattr(cs, "_confirmed_child_id", lambda: 0)
    monkeypatch.setattr(cs, "_wts_active_child_session_id", lambda: 0)
    monkeypatch.setattr(cs, "_enumerate_same_user_other_sessions", lambda: [])

    st = cs.logoff_child_session(rdir)
    assert st["hostRunning"] is False
    assert st["activeChildSessionId"] == 0
    assert not (rdir / "status.json").exists()
    assert not (rdir / "cmd.txt").exists()


def test_wts_active_child_session_falls_back_to_disconnected_same_user_session(monkeypatch):
    class _FakeWts:
        def WTSGetChildSessionId(self, _ptr):
            return 0  # Windows returns 0 when preview host already exited

    monkeypatch.setattr(cs, "_current_process_session_id", lambda: 1)
    monkeypatch.setattr(cs.ct, "WinDLL", lambda *a, **kw: _FakeWts())
    monkeypatch.setattr(cs, "_enumerate_same_user_other_sessions", lambda: [14, 16])
    monkeypatch.setattr(
        cs,
        "_list_session_processes",
        lambda sid: [(9001, "aptools.exe")] if sid == 14 else [(9002, "explorer.exe")],
    )
    assert cs._wts_active_child_session_id() == 14


def test_child_session_host_cs_guards_against_white_screen_disconnect():
    src = (Path(__file__).resolve().parents[2] / "child_session" / "ChildSessionHost.cs").read_text(encoding="utf-8")
    # ConnectToChildSession MUST be configured before Server = "localhost"
    pos_child = src.index('put_Property("ConnectToChildSession"')
    pos_server = src.index('ocx.Server = "localhost"')
    assert pos_child < pos_server

    # NEVER pre-populate ocx.UserName = _userName without ClearTextPassword (causes instant white-screen disconnect)
    assert "ocx.UserName = _userName" not in src
    assert "NegotiateSecurityLayer" not in src

    # COM event sink must be public + ComVisible(true) so mstscax OnDisconnected actually fires
    assert "[ComVisible(true)]" in src
    assert "public interface IMsTscAxEvents" in src
    assert "public sealed class RdpEventSink" in src
    assert "CredUIPromptForWindowsCredentialsW" in src
    # CPU optimizations: RDP performance flags, adaptive poll interval, background shrink & priority drop
    assert "PerformanceFlags" in src
    assert "ProcessPriorityClass.BelowNormal" in src
    assert "UpdatePollInterval" in src


def test_restore_default_settings_reverts_backup_and_cleans_markers(tmp_path, monkeypatch):
    import json
    from types import SimpleNamespace

    rdir = tmp_path / "child_session"
    rdir.mkdir(parents=True, exist_ok=True)
    (rdir / "settings_backup.json").write_text(
        json.dumps({
            "childSessionsEnabled": False,
            "fEnableWinStation": 1,
            "bEnumerateHWBeforeSW": None,
            "LimitBlankPasswordUse": 1,
            "DevicePasswordLessBuildVersion": 2,
        }),
        encoding="utf-8",
    )
    (rdir / "reboot_hint.json").write_text('{"bootEpoch":1,"reasons":["test"]}', encoding="utf-8")

    writes: list[tuple[str, str, str, int]] = []
    deletes: list[tuple[str, str, str]] = []
    wts_calls: list[bool] = []

    class _FakeWts:
        def WTSEnableChildSessions(self, flag):
            wts_calls.append(bool(flag))
            return True

    monkeypatch.setattr(cs, "_is_admin", lambda: True)
    monkeypatch.setattr(cs, "inspect_status", lambda _r=None: {
        "osLabel": "Windows 11", "edition": "Professional", "supportedEdition": True,
        "isAdmin": True, "childSessionsEnabled": False, "mstscaxAvailable": True,
        "cscAvailable": True, "activeChildSessionId": 0, "hostRunning": False,
        "connected": False, "hostPid": 0, "hostHwnd": 0, "width": 1920, "height": 1080,
        "pip": False, "topmost": False, "readonly": False, "fullscreen": False,
        "background": False, "aptoolsRunningInChild": False, "state": "未启动", "error": "",
    })
    monkeypatch.setattr(cs.ct, "WinDLL", lambda *a, **kw: _FakeWts())
    monkeypatch.setattr(cs, "_write_reg_dword", lambda r, k, n, v: writes.append((r, k, n, v)) or True)
    monkeypatch.setattr(cs, "_delete_reg_value", lambda r, k, n: deletes.append((r, k, n)) or True)
    monkeypatch.setattr(cs.subprocess, "run", lambda *a, **kw: SimpleNamespace(returncode=1, stdout=b"", stderr=b""))
    monkeypatch.setattr(cs, "diagnose_environment", lambda _r=None: {"ok": False, "passed": 5, "total": 10, "fixableCount": 2, "checks": [], "status": cs.inspect_status(_r), "repairedActions": []})

    rep = cs.restore_default_settings(rdir)
    assert wts_calls == [False]
    assert any(n == "LimitBlankPasswordUse" and v == 1 for _, _, n, v in writes)
    assert any(n == "DevicePasswordLessBuildVersion" and v == 2 for _, _, n, v in writes)
    assert any(n == "bEnumerateHWBeforeSW" for _, _, n in deletes)
    assert not (rdir / "settings_backup.json").exists()
    assert not (rdir / "reboot_hint.json").exists()
    assert len(rep["repairedActions"]) >= 3


def test_kereixia_calibrated_and_title_matches():
    from engine.automation.core.boss_engagement import BossTargetCatalog
    from engine.automation.core.teleport_v2 import TeleportController

    cat = BossTargetCatalog()
    t1 = cat.resolve("柯瑞夏")
    assert t1.name == "柯瑞夏"
    assert t1.region == "fls"
    assert t1.anchor_id == "1011002"
    assert t1.calibration == "calibrated"
    assert cat.resolve("幻域兽·柯瑞夏").name == "柯瑞夏"
    assert cat.resolve("柯瑞亚").name == "柯瑞夏"

    lbl = TeleportController._label("幻域兽·柯瑞夏")
    assert TeleportController._title_matches("幻域兽·柯瑞夏", lbl) is True
    assert TeleportController._title_matches("柯瑞夏", lbl) is True
    assert TeleportController._title_matches("Lv.45 幻域兽·柯瑞夏", lbl) is True
    assert TeleportController._title_matches("Lv.45 柯瑞夏", lbl) is True
    assert TeleportController._title_matches("其他传送点", lbl) is False


def test_mythical_boss_select_target_panel_without_red_boss_ring(monkeypatch):
    from types import SimpleNamespace
    import numpy as np
    from engine.automation.core.contracts import Anchor, map_transform
    from engine.automation.core.teleport_v2 import TeleportController
    from engine.automation.core import teleport_v2 as tv2

    # Force locate_icon to return None (reproducing 幻域兽·柯瑞夏's non-red/gold mythical icon)
    monkeypatch.setattr(tv2, "locate_icon", lambda *a, **kw: None)

    now = [100.0]

    def clock():
        return now[0]

    def sleep(dt):
        now[0] += float(dt)

    img = np.full((720, 1280, 3), 60, dtype=np.uint8)
    seq = [1]

    class FakeHub:
        @property
        def last_seq(self):
            return seq[0]

        def latest(self):
            return SimpleNamespace(seq=seq[0], ts=now[0], image=img, width=1280, height=720)

        def wait_next(self, after_seq, timeout=0.05):
            now[0] += 0.02
            seq[0] = max(seq[0], after_seq) + 1
            return SimpleNamespace(seq=seq[0], ts=now[0], image=img, width=1280, height=720)

    clicks = []

    class FakeBackend:
        class keyguard:
            empty = True

            @staticmethod
            def release_all():
                pass

        def click_normalized(self, x, y, **kw):
            clicks.append((round(x, 4), round(y, 4)))

        def tap_key(self, *a, **kw):
            pass

        def emergency_stop(self):
            pass

    class FakeOcr:
        def recognize_region(self, image, roi, scale=1.4):
            # Right-side target header ROI -> returns 幻域兽·柯瑞夏 card title
            if roi[0] >= 0.70:
                return SimpleNamespace(
                    lines=[{"text": "幻域兽·柯瑞夏", "x": int(0.84 * 1280), "y": int(0.06 * 720), "w": 120, "h": 24, "score": 0.98}]
                )
            return SimpleNamespace(lines=[])

    class FakeViewport:
        region = "fls"
        score = 0.96

        def world_to_screen(self, cx, cy):
            return 0.45, 0.52

    events = []
    ctrl = TeleportController(
        hub=FakeHub(),
        backend=FakeBackend(),
        ocr=FakeOcr(),
        clock=clock,
        sleep=sleep,
        on_event=lambda stage, payload: events.append((stage, payload)),
        ui_detector=lambda frame, region: "open_region",
        viewport_locator=lambda frame, region: FakeViewport(),
    )
    tf = map_transform("fls")
    anchor = Anchor(
        region="fls",
        local_id="1011002",
        source_id="1011002",
        category="mythical_boss",
        icon_xy=tf.canvas_to_world(3268.28, 4636.38),
        spawn_xy=tf.canvas_to_world(3277.06, 4552.07),
        name="幻域兽·柯瑞夏",
    )
    frame0 = SimpleNamespace(seq=1, ts=now[0], image=img, width=1280, height=720)
    panel = ctrl._select_target_panel(anchor, "fls", FakeViewport(), frame=frame0, retry_overlap=True)
    assert panel is not None
    assert clicks == [(0.45, 0.52)]
    assert any(st == "icon_confirmed" and pl.get("method") == "mythical_viewport" for st, pl in events)


def test_track_and_teleport_named_drags_to_mythical_boss_anchor(monkeypatch):
    from types import SimpleNamespace
    import numpy as np
    from engine.automation.core.teleport_v2 import TeleportController
    from engine.automation.core import teleport_v2 as tv2
    from engine.automation.core import teleport_track as tt

    monkeypatch.setattr(tv2, "locate_icon", lambda *a, **kw: None)

    now = [200.0]

    def clock():
        return now[0]

    def sleep(dt):
        now[0] += float(dt)

    img = np.full((720, 1280, 3), 60, dtype=np.uint8)
    seq = [1]
    state = {"dragged": False, "card_open": False, "transported": False}

    class FakeHub:
        @property
        def last_seq(self):
            return seq[0]

        def latest(self):
            return SimpleNamespace(seq=seq[0], ts=now[0], image=img, width=1280, height=720)

        def wait_next(self, after_seq, timeout=0.05):
            now[0] += 0.02
            seq[0] = max(seq[0], after_seq) + 1
            return SimpleNamespace(seq=seq[0], ts=now[0], image=img, width=1280, height=720)

    clicks = []

    class FakeBackend:
        class keyguard:
            empty = True

            @staticmethod
            def release_all():
                pass

        def click_normalized(self, x, y, **kw):
            clicks.append((round(x, 4), round(y, 4)))
            if x < 0.70:
                state["card_open"] = True
            else:
                state["transported"] = True

        def tap_key(self, *a, **kw):
            pass

        def emergency_stop(self):
            pass

    class FakeOcr:
        def recognize_region(self, image, roi, scale=1.4):
            # Button ROI
            if roi[1] >= 0.85 and state["card_open"]:
                return SimpleNamespace(
                    lines=[{"text": "传送", "x": int(0.86 * 1280), "y": int(0.92 * 720), "w": 60, "h": 24, "score": 0.99}]
                )
            # Card header ROI
            if roi[0] >= 0.68 and roi[3] <= 0.36 and state["card_open"]:
                return SimpleNamespace(
                    lines=[{"text": "幻域兽·柯瑞夏", "x": int(0.84 * 1280), "y": int(0.06 * 720), "w": 120, "h": 24, "score": 0.98}]
                )
            # Full map scan: NOT visible until after dragging to anchor!
            if state["dragged"] and roi[0] < 0.60:
                return SimpleNamespace(
                    lines=[{"text": "幻域兽·柯瑞夏", "x": int(0.42 * 1280), "y": int(0.50 * 720), "w": 120, "h": 24, "score": 0.95}]
                )
            return SimpleNamespace(lines=[])

    class FakeViewport:
        region = "fls"
        score = 0.95

        def world_to_screen(self, cx, cy):
            return 0.42, 0.48

    ctrl = TeleportController(
        hub=FakeHub(),
        backend=FakeBackend(),
        ocr=FakeOcr(),
        clock=clock,
        sleep=sleep,
        ui_detector=lambda frame, region: "world" if state["transported"] else "open_region",
        viewport_locator=lambda frame, region: FakeViewport(),
    )
    monkeypatch.setattr(
        ctrl,
        "_bring_clickable",
        lambda frame, region, anchor, max_drags=24: (
            state.__setitem__("dragged", True) or frame,
            FakeViewport(),
            (0.42, 0.48),
        ),
    )
    monkeypatch.setattr(ctrl, "_is_main_gameplay_hud", lambda frame, region: state["transported"])

    outcome = tt.track_and_teleport_named(ctrl, "柯瑞夏", region_hint="fls", skip_if_zero=False)
    assert outcome.ok is True
    assert state["dragged"] is True
    assert state["card_open"] is True
    assert state["transported"] is True
    assert len(clicks) == 2


def test_sub_transfer_node_senjinglu_fallback_after_zoom_in(monkeypatch):
    from types import SimpleNamespace
    import numpy as np
    from engine.automation.core.boss_engagement import BossTargetCatalog
    from engine.automation.core.contracts import Anchor, map_transform
    from engine.automation.core.teleport_v2 import TeleportController
    from engine.automation.core import teleport_v2 as tv2

    # Alias "森镜鹿" resolves to "森境鹿"
    assert BossTargetCatalog().resolve("森镜鹿").name == "森境鹿"

    monkeypatch.setattr(tv2, "locate_icon", lambda *a, **kw: None)
    now = [300.0]

    def clock():
        return now[0]

    def sleep(dt):
        now[0] += float(dt)

    img = np.full((720, 1280, 3), 60, dtype=np.uint8)
    seq = [1]

    class FakeHub:
        @property
        def last_seq(self):
            return seq[0]

        def latest(self):
            return SimpleNamespace(seq=seq[0], ts=now[0], image=img, width=1280, height=720)

        def wait_next(self, after_seq, timeout=0.05):
            now[0] += 0.02
            seq[0] = max(seq[0], after_seq) + 1
            return SimpleNamespace(seq=seq[0], ts=now[0], image=img, width=1280, height=720)

    clicks = []
    zooms = []

    class FakeBackend:
        class keyguard:
            empty = True

            @staticmethod
            def release_all():
                pass

        def click_normalized(self, x, y, **kw):
            clicks.append((round(x, 4), round(y, 4)))

        def tap_key(self, *a, **kw):
            pass

        def emergency_stop(self):
            pass

    class FakeOcr:
        def recognize_region(self, image, roi, scale=1.4):
            if roi[0] >= 0.70:
                return SimpleNamespace(
                    lines=[{"text": "花林幽境·简易节点", "x": int(0.84 * 1280), "y": int(0.06 * 720), "w": 150, "h": 24, "score": 0.98}]
                )
            return SimpleNamespace(lines=[])

    class FakeViewport:
        region = "fls"
        score = 0.94

        def world_to_screen(self, cx, cy):
            return 0.44, 0.50

    events = []
    ctrl = TeleportController(
        hub=FakeHub(),
        backend=FakeBackend(),
        ocr=FakeOcr(),
        clock=clock,
        sleep=sleep,
        on_event=lambda stage, payload: events.append((stage, payload)),
        ui_detector=lambda frame, region: "open_region",
        viewport_locator=lambda frame, region: FakeViewport(),
    )
    monkeypatch.setattr(ctrl, "_zoom_map", lambda out=False, ticks=2: zooms.append((out, ticks)) or True)
    monkeypatch.setattr(ctrl, "_bring_clickable", lambda frame, region, anchor, max_drags=24: (frame, FakeViewport(), (0.44, 0.50)))

    tf = map_transform("fls")
    anchor = Anchor(
        region="fls",
        local_id="1010008",
        source_id="1010008",
        category="sub_transfer_node",
        icon_xy=tf.canvas_to_world(1657.6, 5770.14),
        spawn_xy=tf.canvas_to_world(1670.29, 5771.04),
        name="花林幽境·简易节点",
    )
    frame0 = SimpleNamespace(seq=1, ts=now[0], image=img, width=1280, height=720)
    panel = ctrl._select_target_panel(anchor, "fls", FakeViewport(), frame=frame0, retry_overlap=False)
    assert panel is not None
    assert zooms == [(False, 2)]
    assert clicks == [(0.44, 0.50)]
    assert any(st == "icon_confirmed" and pl.get("method") == "projected_viewport" for st, pl in events)


def test_straight_flight_coast_distance_for_huangyu_over_water():
    import json
    from pathlib import Path
    from engine.automation.core.flight_safety import straight_flight_coast_distance
    from engine.automation.core.route_plan import from_preset
    from engine.automation.core.route_progress import RouteProgress

    pts = [[2000.0 + i * 8.0, 3000.0] for i in range(120)]
    data = {"name": "黄羽阿尔比", "region": "xysg", "anchor": {"id": "1000001", "name": "狼嚎平原·星脉节点", "x": 2000.0, "y": 3000.0, "landing": [2000.0, 3000.0]}, "points": pts, "land": 115, "lift": {"1": 1.2}}
    plan = from_preset(data, key="synthetic_huangyu", region="xysg")
    progress = RouteProgress(plan)
    progress.set_global_edge(20)
    dist = straight_flight_coast_distance(progress)
    assert dist >= 85.0, f"expected >=85m straight over-water coast distance, got {dist}"
    # Verify remaining distance cap near end of leg (never overshoots landing!)
    last_fly_edge = max(0, len(plan.ordered_legs[0].points_world) - 3)
    progress.set_global_edge(last_fly_edge)
    assert straight_flight_coast_distance(progress) == 0.0


def test_daily_chest_routes_122_123_load_and_resolve_all_anchors():
    import json
    from pathlib import Path
    from engine.automation.core.anchor_catalog import default_anchor_catalog
    from engine.automation.core.navigator import Route
    from engine.automation.tasks.explorer_route import is_explorer_fly_route

    cat = default_anchor_catalog()
    routes_path = Path(__file__).resolve().parents[1] / "config" / "routes.json"
    data = json.loads(routes_path.read_text(encoding="utf-8-sig"))
    by_id = {r["id"]: r for r in data["routes"]}

    for rid, expected_region, expected_chests in (
        ("chest_xysg_122", "xysg", 41),
        ("chest_fls_123", "fls", 51),
    ):
        assert rid in by_id, f"missing route {rid}"
        rt = Route.from_dict(by_id[rid])
        assert rt.region == expected_region
        assert is_explorer_fly_route(rt) is False
        collect_segs = [s for s in rt.segments if s.action == "collect"]
        assert len(collect_segs) == expected_chests
        tps = sorted({s.teleport_id for s in rt.segments if s.teleport_id})
        assert len(tps) >= 10
        missing = [tp for tp in tps if cat.lookup(expected_region, tp) is None]
        assert missing == [], f"unresolved anchors in {rid}: {missing}"


def test_collect_action_chest_fast_skip_and_mimic_combat(monkeypatch):
    from types import SimpleNamespace
    import numpy as np
    from engine.automation.tasks import route_actions

    now = [10.0]

    def clock():
        return now[0]

    taps = []
    events = []
    mimic_calls = []

    class FakeBackend:
        class keyguard:
            @staticmethod
            def release_all():
                pass

        def tap_key(self, key, hold=0.05):
            taps.append(key)

    class FakeCombat:
        def engage_mimic(self, **kw):
            mimic_calls.append(kw)
            return {"engaged": True, "victory": True, "reason": "killed", "duration": 2.1}

    frame_img = np.zeros((720, 1280, 3), dtype=np.uint8)
    task = SimpleNamespace(
        clock=clock,
        backend=FakeBackend(),
        nav_cfg={"collect": {"min_taps": 2, "interval_sec": 0.3, "mimic_wait_sec": 3.0, "chest_empty_timeout_sec": 2.0}},
        route=SimpleNamespace(id="chest_xysg_122"),
        mount_controller=None,
        route_combat_handler=FakeCombat(),
        _active_stop_event=None,
        _release_motion=lambda: None,
        _emit=lambda ev, **kw: events.append((ev, kw)),
        _latest_frame=lambda ctx, timeout=0.025: SimpleNamespace(image=frame_img),
    )

    # Case 1: No chest spawned today -> fast exit around 2.0s after 2 taps
    act = route_actions.CollectAction(task)
    act.detector = SimpleNamespace(detect=lambda img: SimpleNamespace(present=False))
    assert act.start(SimpleNamespace(), SimpleNamespace(action="collect")) == "started"
    res = None
    for _ in range(30):
        res = act.tick(SimpleNamespace())
        if res is not None:
            break
        now[0] += 0.35
    assert res == "done"
    assert any(kw.get("reason") == "no_chest_today" for _, kw in events)
    assert not mimic_calls

    # Case 2: Chest prompt seen -> cleared -> mimic appears -> triggers engage_mimic
    events.clear()
    taps.clear()
    prompt_seq = iter([True, True, False, False, False])
    monkeypatch.setattr(route_actions, "f_glyph", lambda img, hint: True)
    monkeypatch.setattr(route_actions, "has_dark_mimic", lambda img: True)
    act2 = route_actions.CollectAction(task)
    act2.detector = SimpleNamespace(detect_multi_row_f_prompt=lambda img: SimpleNamespace(present=next(prompt_seq, False), norm_x=.57, norm_y=.55))
    assert act2.start(SimpleNamespace(), SimpleNamespace(action="collect")) == "started"
    res2 = None
    for _ in range(30):
        res2 = act2.tick(SimpleNamespace())
        if res2 is not None:
            break
        now[0] += 0.35
    assert res2 == "done"
    assert len(mimic_calls) == 1









@pytest.mark.parametrize("actual, parent, expected", [(0, 1, 7), (8, 1, 7), (7, 7, 7)])
def test_preview_logoff_rejects_changed_or_parent_session(tmp_path, monkeypatch, actual, parent, expected):
    from unittest.mock import Mock
    monkeypatch.setattr(cs, "inspect_status", lambda _: {"activeChildSessionId":actual, "hostRunning":True})
    monkeypatch.setattr(cs, "_confirmed_child_id", lambda: actual)
    monkeypatch.setattr(cs, "_current_process_session_id", lambda: parent)
    dll = Mock()
    monkeypatch.setattr(cs.ct, "WinDLL", dll, raising=False)
    with pytest.raises(RuntimeError):
        cs.logoff_child_session(tmp_path, expected_sid=expected)
    dll.assert_not_called()


def test_preview_logoff_only_ends_verified_child(tmp_path, monkeypatch):
    from unittest.mock import Mock
    monkeypatch.setattr(cs, "inspect_status", lambda _: {"activeChildSessionId":7, "hostRunning":True})
    monkeypatch.setattr(cs, "_confirmed_child_id", Mock(side_effect=[7,7,0,0]))
    monkeypatch.setattr(cs, "_current_process_session_id", lambda: 1)
    monkeypatch.setattr(cs, "_list_session_processes", lambda *a, **kw: [])
    host = Mock()
    monkeypatch.setattr(cs, "send_host_command", host)
    dll = Mock()
    monkeypatch.setattr(cs.ct, "WinDLL", dll, raising=False)
    cs.logoff_child_session(tmp_path, expected_sid=7)
    logout = dll.return_value.WTSLogoffSession
    logout.assert_called_once()
    assert logout.call_args.args[1].value == 7
    host.assert_called_once_with("stop",tmp_path)
