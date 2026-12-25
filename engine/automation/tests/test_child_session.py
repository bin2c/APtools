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
    assert rep["total"] == 7
    assert len(rep["checks"]) == 7
    ids = {c["id"] for c in rep["checks"]}
    assert {"edition", "admin", "child_enabled", "termservice", "schedule", "rdp_components", "rdp_wrapper"} <= ids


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
