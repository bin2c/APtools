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
    assert rep["total"] == 9
    assert len(rep["checks"]) == 9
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
    } <= ids
    assert "rebootRecommended" in rep
    assert "rebootReasons" in rep
    assert isinstance(rep.get("accountInfo"), dict)
    assert {"username", "accountType", "accountLabel", "loginHint", "blankPasswordRestricted"} <= set(rep["accountInfo"].keys())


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


