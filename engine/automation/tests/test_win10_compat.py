"""Windows 10+ 跨版本兼容模拟测试矩阵。

覆盖真实用户反馈过的全部环境差异：
1. Win10 1809 LTSC (17763) / 1903 (18362) / 2004 (19041) / 22H2 (19045)
   与 Win11 21H2 (22000) / 22H2 (22621) / 24H2 (26100) 的 WGC 参数与运行时降级；
2. 即使 build >= 22621 但在 RDP/云电脑/LTSC/特定驱动上仍抛出
   "Toggling the capture border is not supported by the Graphics Capture API on this platform."
   时自动降级 draw_border=None 并缓存，不打挂任务；
3. WGC 完全不可用（如 Win10 1809）时自动回退 GDI 抓屏轮询；
4. 中文路径含空格（如 `新建文件夹 (3)`）下的 csc.exe 编译与 GBK 报错解码；
5. 非子会话运行时主桌面日志不会串进后台子会话日志；
6. 跨区切图时右侧 Boss 卡片遮挡「世界地图」按钮并包含当前区域名时，先清卡片且不误判已进入世界地图。
"""

from __future__ import annotations

import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

ROOT_DIR = Path(__file__).resolve().parents[3]
ENGINE_DIR = ROOT_DIR / "engine"
for p in (str(ROOT_DIR), str(ENGINE_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

import wgc_compat  # noqa: E402
from engine.child_session import manager as cs  # noqa: E402


class _FakeControl:
    def __init__(self, opts):
        self.opts = opts
        self.stopped = False

    def stop(self):
        self.stopped = True


@pytest.mark.parametrize(
    "build,expected_cursor,expected_border",
    [
        (17763, None, None),   # Win10 1809 LTSC
        (18362, None, None),   # Win10 1903
        (19041, False, None),  # Win10 2004
        (19045, False, None),  # Win10 22H2
        (22000, False, None),  # Win11 21H2
        (22621, False, False), # Win11 22H2
        (26100, False, False), # Win11 24H2
    ],
)
def test_wgc_build_matrix(build: int, expected_cursor, expected_border):
    assert wgc_compat.wgc_capture_options(build) == {
        "cursor_capture": expected_cursor,
        "draw_border": expected_border,
    }


def test_runtime_border_error_auto_downgrades_and_caches():
    wgc_compat.reset_runtime_compat_cache()
    tried: list[dict] = []

    class _FakeCapture:
        def __init__(self, window_hwnd=None, **opts):
            self.opts = dict(opts)
            tried.append(dict(opts))

        def event(self, fn):
            return fn

        def start_free_threaded(self):
            if self.opts.get("draw_border") is not None:
                raise Exception(
                    "Capture session threw an exception: Graphics capture error: "
                    "Toggling the capture border is not supported by the Graphics Capture API on this platform."
                )
            return _FakeControl(self.opts)

    ctrl1 = wgc_compat.start_wgc_capture(
        12345,
        on_frame_arrived=lambda f, c: None,
        on_closed=lambda: None,
        capture_cls=_FakeCapture,
        build=22621,
        allow_gdi_fallback=False,
    )
    assert ctrl1.opts == {"cursor_capture": False, "draw_border": None}
    assert tried == [
        {"cursor_capture": False, "draw_border": False},
        {"cursor_capture": False, "draw_border": None},
    ]

    # 第二次直接命中缓存，不再触发报错路径
    tried.clear()
    ctrl2 = wgc_compat.start_wgc_capture(
        12345,
        on_frame_arrived=lambda f, c: None,
        on_closed=lambda: None,
        capture_cls=_FakeCapture,
        build=22621,
        allow_gdi_fallback=False,
    )
    assert ctrl2.opts == {"cursor_capture": False, "draw_border": None}
    assert tried == [{"cursor_capture": False, "draw_border": None}]
    wgc_compat.reset_runtime_compat_cache()


def test_runtime_cursor_and_border_error_falls_back_to_os_defaults():
    wgc_compat.reset_runtime_compat_cache()
    tried: list[dict] = []

    class _StrictLegacyCapture:
        def __init__(self, window_hwnd=None, **opts):
            self.opts = dict(opts)
            tried.append(dict(opts))

        def event(self, fn):
            return fn

        def start_free_threaded(self):
            if self.opts.get("draw_border") is not None:
                raise Exception("Toggling the capture border is not supported by the Graphics Capture API")
            if self.opts.get("cursor_capture") is not None:
                raise Exception("Toggling cursor capture is not supported by the Graphics Capture API")
            return _FakeControl(self.opts)

    ctrl = wgc_compat.start_wgc_capture(
        12345,
        on_frame_arrived=lambda f, c: None,
        on_closed=lambda: None,
        capture_cls=_StrictLegacyCapture,
        build=22621,
        allow_gdi_fallback=False,
    )
    assert ctrl.opts == {"cursor_capture": None, "draw_border": None}
    assert tried[-1] == {"cursor_capture": None, "draw_border": None}
    wgc_compat.reset_runtime_compat_cache()


def test_total_wgc_failure_falls_back_to_gdi_polling():
    wgc_compat.reset_runtime_compat_cache()

    class _BrokenWgc:
        def __init__(self, window_hwnd=None, **opts):
            pass

        def event(self, fn):
            return fn

        def start_free_threaded(self):
            raise RuntimeError("Windows.Graphics.Capture unavailable on Win10 1809")

    got = threading.Event()
    frames: list[np.ndarray] = []

    def fake_gdi(_hwnd: int):
        return np.full((120, 160, 3), 42, dtype=np.uint8)

    ctrl = wgc_compat.start_wgc_capture(
        999,
        on_frame_arrived=lambda frame, c: (frames.append(frame.frame_buffer.copy()), got.set()),
        on_closed=lambda: None,
        capture_cls=_BrokenWgc,
        build=17763,
        allow_gdi_fallback=True,
        gdi_fps=30.0,
        gdi_grab_fn=fake_gdi,
    )
    try:
        assert got.wait(2.0), "GDI fallback did not deliver a frame"
        assert frames[0].shape == (120, 160, 4)
        assert int(frames[0][0, 0, 0]) == 42
    finally:
        ctrl.stop()
        ctrl.wait()
    try:
        class Recovered(_BrokenWgc):
            def start_free_threaded(self):
                return _FakeControl({})

        recovered = wgc_compat.start_wgc_capture(
            1000, on_frame_arrived=lambda frame, c: None, on_closed=lambda: None,
            capture_cls=Recovered, allow_gdi_fallback=False,
        )
        assert isinstance(recovered, _FakeControl)
    finally:
        wgc_compat.reset_runtime_compat_cache()


def test_chinese_space_path_host_compile_and_gbk_decode(tmp_path):
    assert "编译" in cs._decode_console_output("编译失败：路径含中文".encode("gbk"))
    nested = tmp_path / "新建文件夹 (3)" / "child_session"
    if sys.platform == "win32" and cs._find_csc():
        exe = cs.ensure_host_exe(nested)
        assert exe.is_file()
        assert "新建文件夹 (3)" in str(exe)


def test_main_desktop_logs_do_not_bleed_into_inactive_child_session(tmp_path, monkeypatch):
    monkeypatch.setattr(cs, "_wts_active_child_session_id", lambda: 0)
    rdir = tmp_path / "child_session"
    rdir.mkdir(parents=True, exist_ok=True)
    (tmp_path / "auto_boss.log").write_text("[2026-12-25 15:34:59] 主桌面Boss日志\n", encoding="utf-8")
    cs._append_event_log(rdir, "仅子会话自身事件")
    feed = cs.read_background_logs(rdir, limit=30)
    msgs = [e["message"] for e in feed["entries"]]
    assert any("仅子会话自身事件" in m for m in msgs)
    assert not any("主桌面Boss日志" in m for m in msgs)


@pytest.mark.parametrize("delayed", [False, True])
def test_world_map_switch_dismisses_blocking_right_card(delayed):
    from engine.automation.core.teleport_support import TeleportSupportMixin

    clicks: list[tuple[float, float]] = []
    phase = {"step": 0}  # 0=card open on xysg, 1=card cleared on xysg, 2=world map, 3=fls open

    class _FakeBackend:
        def click_normalized(self, x, y, button="left", hold=0.045):
            clicks.append((round(x, 3), round(y, 3)))
            if phase["step"] == 1 and x > 0.85 and y > 0.85:
                phase["step"] = 2
            elif phase["step"] == 2 and 0.50 <= x <= 0.70:
                phase["step"] = 3

        def tap_key(self, key, hold):
            assert key == "ESC" and phase["step"] == 0
            phase["step"] = 1

    class _FakeCtrl(TeleportSupportMixin):
        def __init__(self):
            self.tp = {}
            self.ocr = object()
            self.backend = _FakeBackend()
            self._t = 0.0

        def clock(self):
            self._t += 0.1
            return self._t

        def _emit(self, *args, **kwargs):
            pass

        def _mark_baseline(self):
            pass

        def _sleep_checked(self, s):
            self._t += s

        def _wait_nonloading(self, _timeout):
            return SimpleNamespace(step=phase["step"])

        def _detect_ui(self, frame, target_region):
            st = getattr(frame, "step", phase["step"])
            if st in (0, 1):
                return "open_other"
            if st == 2:
                return "world"
            return "open_region"

        def _ocr_lines(self, frame, roi, scale):
            st = getattr(frame, "step", phase["step"])
            if st == 0:
                # 右侧 Boss 卡片挡住了“世界地图”，并且卡片文本里含有“新芽山谷”
                if roi[0] >= 0.80:
                    return [{"compact": "追踪", "x": 0.90, "y": 0.92}]
                return [{"compact": "新芽山谷", "x": 0.85, "y": 0.30}]
            if st == 1 and delayed:
                if roi[0] >= 0.80:
                    return [{"compact": "世界", "x": 0.91, "y": 0.94}]
                return [{"compact": "世界", "x": 0.92, "y": 0.94},
                        {"compact": "地图", "x": 0.96, "y": 0.94}]
            if st == 1 and roi[0] >= 0.80:
                return [{"compact": "世界地图", "x": 0.94, "y": 0.94}]
            if st == 2:
                return [
                    {"compact": "新芽山谷", "x": 0.49, "y": 0.47},
                    {"compact": "弗利斯城邦", "x": 0.60, "y": 0.67},
                ]
            return []

        def _ensure_main_hud(self, *args, **kwargs):
            return True

    ctrl = _FakeCtrl()
    out = ctrl._switch_region_via_world_map(SimpleNamespace(step=0), "fls")
    assert out is not None
    assert getattr(out, "step", None) == 3
    # 只允许点世界地图和目标区域，禁止点地图空白处。
    assert clicks == [(0.94, 0.94), (0.60, 0.67)]


def test_skill_sync_uses_active_uid_and_updates_casts(tmp_path):
    import json
    import sqlite3
    import skill_sync

    db = tmp_path / "aptools.db"
    con = sqlite3.connect(str(db))
    con.execute("CREATE TABLE kv_settings (key TEXT PRIMARY KEY, value_json TEXT, updated_at TEXT)")
    con.execute(
        "CREATE TABLE kibo_progress_v4 ("
        "uid TEXT, kibo_id TEXT, name TEXT, unlocked INTEGER, skill_casts INTEGER, target_casts INTEGER, updated_at TEXT)"
    )
    con.execute(
        "INSERT INTO kv_settings VALUES ('app_settings', ?, '2026-12-25')",
        (json.dumps({"activeUid": "uid_active"}),),
    )
    # 另一个 UID 条目更多，验证优先使用 kv_settings.activeUid 而不是条数最多的 UID
    con.execute("INSERT INTO kibo_progress_v4 VALUES ('uid_other', 'k1', '小芽狐', 1, 0, 50, '')")
    con.execute("INSERT INTO kibo_progress_v4 VALUES ('uid_other', 'k2', '水灵仔', 1, 0, 50, '')")
    con.execute("INSERT INTO kibo_progress_v4 VALUES ('uid_active', 'k1', '小芽狐', 1, 10, 50, '')")
    con.commit()
    con.close()

    rows = skill_sync.add_casts(["星彩小芽狐"], 25, db_path=str(db))
    assert len(rows) == 1
    assert rows[0]["found"] is True
    assert rows[0]["before"] == 10
    assert rows[0]["after"] == 35

    con = sqlite3.connect(str(db))
    active_val = con.execute(
        "SELECT skill_casts FROM kibo_progress_v4 WHERE uid = 'uid_active' AND kibo_id = 'k1'"
    ).fetchone()[0]
    other_val = con.execute(
        "SELECT skill_casts FROM kibo_progress_v4 WHERE uid = 'uid_other' AND kibo_id = 'k1'"
    ).fetchone()[0]
    con.close()
    assert active_val == 35
    assert other_val == 0


def test_star_auto_record_toggle_blocks_python_marker_writes(tmp_path):
    import json
    import sqlite3
    from engine.automation.core.star_markers import persist_star_marker

    db = tmp_path / "aptools.db"
    con = sqlite3.connect(str(db))
    con.execute("CREATE TABLE kv_settings (key TEXT PRIMARY KEY, value_json TEXT, updated_at TEXT)")
    con.execute(
        "INSERT INTO kv_settings VALUES ('star_auto_record', ?, '2026-12-25')",
        (json.dumps({"enabled": False}),),
    )
    con.commit()
    con.close()

    ok = persist_star_marker(
        db,
        {"region": "xysg", "mapX": 4000, "mapY": 4000, "score": 0.95, "routeId": "egg:monitor"},
    )
    assert ok is False


@pytest.mark.parametrize("lines", [90, 89])
def test_gdi_deselect_and_reject_partial_frame(monkeypatch, lines):
    from unittest.mock import Mock
    user, gdi = Mock(), Mock()
    user.IsIconic.return_value = False
    def client_rect(hwnd, rect):
        rect._obj.right, rect._obj.bottom = 160, 90
        return True
    user.GetClientRect.side_effect = client_rect
    user.PrintWindow.return_value = False
    gdi.BitBlt.return_value = True
    gdi.CreateCompatibleBitmap.return_value = 11
    gdi.SelectObject.side_effect = [12, 11]
    gdi.GetDIBits.return_value = lines
    monkeypatch.setattr(wgc_compat.ct, "windll", SimpleNamespace(user32=user, gdi32=gdi), raising=False)
    frame = wgc_compat.capture_window_gdi(42)
    calls = [c[0] for c in gdi.method_calls]
    assert calls[calls.index("GetDIBits")-1] == "SelectObject"
    assert gdi.SelectObject.call_args.args[1] == 12
    assert (frame is None) == (lines != 90)
    gdi.DeleteObject.assert_called_once_with(11)
    user.ReleaseDC.assert_called_once()


@pytest.mark.parametrize("size", [(958,540),(964,540),(1280,724),(1360,768)])
def test_window_rounding(size):
    from game_view import GameView
    w,h = size
    view = GameView.detect(np.full((h,w,3), 90, dtype=np.uint8))
    assert view == GameView(0,0,w,h)
