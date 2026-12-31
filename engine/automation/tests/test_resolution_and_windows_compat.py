"""全分辨率矩阵 + 全 Windows 版本（Win10 1809 ~ Win11 25H2）+ 首页活动提醒解析综合回归测试。

验证：
1. 16:9 常见/极端分辨率（960x540 ~ 3840x2160）、16:10 居中黑边、21:9 居中黑边与原生超宽屏；
2. GameView / content_view 坐标换算、normalize、popup_guard、CombatHud、MountVision、
   team_portraits、xiaoyu_fan、heading 朝向识别在所有分辨率下零越界、零崩溃且几何一致；
3. Win10 1809 LTSC (17763) ~ Win11 25H2 (26200) 全版本 WGC 选项、运行时降级缓存、GDI 兜底；
4. 静态守卫：整个 engine/ 目录下没有任何模块绕过 wgc_compat 直接裸调 WindowsCapture(...)；
5. 首页活动提醒（wiki_data_refresh.parse_events_page）能正确解析星原档案室活动页面。
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

import cv2
import numpy as np
import pytest

ROOT_DIR = Path(__file__).resolve().parents[3]
ENGINE_DIR = ROOT_DIR / "engine"
for p in (str(ROOT_DIR), str(ENGINE_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

import game_view  # noqa: E402
import wgc_compat  # noqa: E402
import wiki_data_refresh  # noqa: E402
from engine.automation.perception.combat_hud import CombatHud  # noqa: E402
from engine.automation.perception.heading import detect_camera_fan  # noqa: E402
from engine.automation.perception.locator_service import TerrainTracker  # noqa: E402
from engine.automation.perception.mount_vision import MountVision  # noqa: E402
from engine.automation.perception.popup_guard import detect_daily_reward_popup  # noqa: E402
from engine.automation.perception.team_portraits import detect_party_characters  # noqa: E402
from engine.automation.perception.xiaoyu_fan import read_xiaoyu_fan  # noqa: E402


RESOLUTIONS_16_9 = [
    (960, 540),    # 540p 后台小窗 / 子会话
    (1280, 720),   # 720p HD
    (1366, 768),   # 笔记本常见 768p
    (1600, 900),   # 900p HD+
    (1920, 1080),  # 1080p FHD
    (2560, 1440),  # 1440p 2K QHD
    (3840, 2160),  # 2160p 4K UHD
]

RESOLUTIONS_LETTERBOXED = [
    (1920, 1200),  # 16:10 居中上下黑边
    (2560, 1600),  # 16:10 高分屏上下黑边
    (2560, 1080),  # 21:9 带鱼屏左右黑边
    (3440, 1440),  # 21:9 2K 带鱼屏左右黑边
]


def _make_16_9_scene(w: int, h: int) -> np.ndarray:
    """生成带渐变与纹理的非黑 16:9 模拟游戏帧。"""
    y = np.linspace(45, 195, h, dtype=np.uint8)[:, None]
    x = np.linspace(35, 210, w, dtype=np.uint8)[None, :]
    b = np.broadcast_to(x, (h, w))
    g = np.broadcast_to(y, (h, w))
    r = ((b.astype(np.uint16) + g.astype(np.uint16)) // 2).astype(np.uint8)
    return np.stack([b, g, r], axis=-1)


def _make_letterboxed_scene(w: int, h: int) -> tuple[np.ndarray, int, int, int, int]:
    """在非 16:9 帧中嵌入居中 16:9 画面 + 纯黑边框。"""
    canvas = np.zeros((h, w, 3), dtype=np.uint8)
    if w > h * 16 / 9:
        active_w = round(h * 16 / 9)
        pad_x = (w - active_w) // 2
        canvas[:, pad_x : pad_x + active_w] = _make_16_9_scene(active_w, h)
        return canvas, pad_x, 0, active_w, h
    active_h = round(w * 9 / 16)
    pad_y = (h - active_h) // 2
    canvas[pad_y : pad_y + active_h, :] = _make_16_9_scene(w, active_h)
    return canvas, 0, pad_y, w, active_h


@pytest.mark.parametrize("w,h", RESOLUTIONS_16_9)
def test_game_view_all_16_9_resolutions(w: int, h: int):
    frame = _make_16_9_scene(w, h)
    view = game_view.GameView.detect(frame)
    assert (view.left, view.top, view.width, view.height) == (0, 0, w, h)

    norm = view.normalize(frame)
    assert norm.shape == (1440, 2560, 3)

    # 验证归一化点映射往返误差 <= 1px
    rect = (100, 50, w, h)
    px, py = view.point(rect, 1280, 720)
    assert abs((px - 100) - w / 2) <= 1
    assert abs((py - 50) - h / 2) <= 1

    cx, cy = view.client(960, 540, (1920, 1080))
    assert abs(cx - w / 2) <= 1
    assert abs(cy - h / 2) <= 1


@pytest.mark.parametrize("w,h", RESOLUTIONS_LETTERBOXED)
def test_game_view_letterboxed_and_native_ultrawide(w: int, h: int):
    # 1. 带黑边的居中 16:9 窗口必须精确裁出 16:9 有效区
    frame, lx, ty, aw, ah = _make_letterboxed_scene(w, h)
    view = game_view.GameView.detect(frame)
    assert (view.left, view.top, view.width, view.height) == (lx, ty, aw, ah)
    assert view.normalize(frame).shape == (1440, 2560, 3)

    # 中心点映射仍落在整帧中心
    cx, cy = view.client(1280, 720, (2560, 1440))
    assert abs(cx - w / 2) <= 2
    assert abs(cy - h / 2) <= 2

    # 2. 原生超宽/16:10（无黑边）时 GameView.detect 拒绝，content_view 优雅保留原生全屏
    native_frame = _make_16_9_scene(w, h)
    with pytest.raises(RuntimeError):
        game_view.GameView.detect(native_frame)
    cv_view = game_view.content_view(native_frame)
    assert (cv_view.left, cv_view.top, cv_view.width, cv_view.height) == (0, 0, w, h)


@pytest.mark.parametrize("w,h", RESOLUTIONS_16_9)
def test_perception_modules_all_resolutions_no_crash(w: int, h: int):
    frame = _make_16_9_scene(w, h)

    # CombatHud
    hud = CombatHud()
    snap = hud.detect(frame)
    assert snap is not None

    # MountVision
    mv = MountVision()
    msnap = mv.inspect(frame)
    assert msnap is not None

    # Team portraits
    party = detect_party_characters(frame)
    assert isinstance(party, list) and len(party) == 3

    # Xiaoyu fan (returns None when no fan HUD is drawn, must not crash)
    fan = read_xiaoyu_fan(frame)
    assert fan is None or hasattr(fan, "lit_spokes")

    # Minimap crop + camera fan heading
    mcrop = TerrainTracker.minimap(frame)
    assert mcrop is not None and mcrop.size > 0
    angle, quality, edges = detect_camera_fan(mcrop)
    assert isinstance(edges, bool)
    assert isinstance(quality, float)

    # 4AM popup guard with stub OCR returning popup text
    class _StubOcr:
        def __call__(self, img):
            return [([[10, 10], [200, 10], [200, 35], [10, 35]], "点击下方空白处关闭", 0.96)], None

    hit = detect_daily_reward_popup(frame, _StubOcr())
    assert hit is not None
    assert hit.kind
    assert 0.0 < hit.click_norm[0] < 1.0
    assert 0.0 < hit.click_norm[1] < 1.0


@pytest.mark.parametrize("w,h", [(1280, 720), (1920, 1080), (2560, 1440), (3840, 2160)])
def test_popup_guard_on_scaled_synthetic_reward_frame(w: int, h: int):
    # 生成各分辨率下的 04:00 月卡奖励黑底亮框场景，验证裁剪尺寸有效且不越界
    frame = np.full((h, w, 3), 24, dtype=np.uint8)
    # 模拟居中奖励卡片
    x1, x2 = int(w * 0.35), int(w * 0.65)
    y1, y2 = int(h * 0.35), int(h * 0.60)
    frame[y1:y2, x1:x2] = 190
    seen_shapes: list[tuple[int, int]] = []

    class _RecordingOcr:
        def __call__(self, img):
            seen_shapes.append(img.shape[:2])
            if len(seen_shapes) == 1:
                return [([[0, 0], [100, 0], [100, 20], [0, 20]], "点击任意位置继续", 0.95)], None
            return [], None

    hit = detect_daily_reward_popup(frame, _RecordingOcr())
    assert hit is not None
    assert seen_shapes and all(sh[0] > 20 and sh[1] > 40 for sh in seen_shapes)


@pytest.mark.parametrize(
    "build,label,expected_cursor,expected_border",
    [
        (17763, "Win10 1809 LTSC", None, None),
        (18362, "Win10 1903", None, None),
        (18363, "Win10 1909", None, None),
        (19041, "Win10 2004", False, None),
        (19042, "Win10 20H2", False, None),
        (19043, "Win10 21H1", False, None),
        (19044, "Win10 21H2 LTSC", False, None),
        (19045, "Win10 22H2", False, None),
        (22000, "Win11 21H2", False, None),
        (22621, "Win11 22H2", False, False),
        (22631, "Win11 23H2", False, False),
        (26100, "Win11 24H2", False, False),
        (26200, "Win11 25H2", False, False),
    ],
)
def test_all_windows_versions_wgc_cascade(build: int, label: str, expected_cursor, expected_border):
    wgc_compat.reset_runtime_compat_cache()
    opts = wgc_compat.wgc_capture_options(build)
    assert opts == {"cursor_capture": expected_cursor, "draw_border": expected_border}, label
    cascade = wgc_compat._effective_option_cascade(build)
    assert cascade[0] == opts
    assert cascade[-1] == {"cursor_capture": None, "draw_border": None}
    # 确保降级链无重复项
    assert len(cascade) == len({(c["cursor_capture"], c["draw_border"]) for c in cascade})


def test_no_engine_module_bypasses_wgc_compat():
    """静态守卫：防止任何脚本直接裸调 WindowsCapture(...) 导致 Win10 崩溃。"""
    offenders: list[str] = []
    pattern = re.compile(r"\bWindowsCapture\s*\(")
    for py_file in ENGINE_DIR.rglob("*.py"):
        if py_file.name == "wgc_compat.py":
            continue
        if "tests" in py_file.parts:
            continue
        text = py_file.read_text(encoding="utf-8", errors="ignore")
        for lineno, line in enumerate(text.splitlines(), 1):
            stripped = line.lstrip()
            if stripped.startswith("#"):
                continue
            if pattern.search(line):
                offenders.append(f"{py_file.relative_to(ROOT_DIR)}:{lineno}: {line.strip()}")
    assert not offenders, "发现绕过 wgc_compat 的裸调用:\n" + "\n".join(offenders)


@pytest.mark.parametrize("w,h", [(960, 540), (1280, 720), (1366, 768), (1600, 900), (1920, 1080), (2560, 1440), (3840, 2160)])
def test_real_frame_camera_fan_all_7_resolutions(w: int, h: int):
    frames_dir = ROOT_DIR / "tools" / "replay_tests" / "real_frames"
    sample = next(frames_dir.glob("01_*.jpg"), None)
    if sample is None:
        pytest.skip("real_frames sample missing")
    raw = cv2.imread(str(sample))
    assert raw is not None
    interp = cv2.INTER_AREA if w < raw.shape[1] else cv2.INTER_LINEAR
    resized = cv2.resize(raw, (w, h), interpolation=interp)
    crop = TerrainTracker.minimap(resized)
    angle, quality, edges = detect_camera_fan(crop)
    assert edges and quality >= 0.25 and angle is not None and abs(angle - 129) <= 5, (w, h, angle, quality)


def test_wiki_events_parser_extracts_and_sorts_live_events():
    sample_html = """
    <html><head>
      <meta name="description" content="蓝色星原：旅谣国服 1.0 公测活动汇总" />
    </head><body>
      <section>
        <h2>限时玩法</h2>
        <article id="renming" data-event-status="live">
          <span data-status="live">进行中</span>
          <h3>刃鸣！狩猎盛典！</h3>
          <time dateTime="2026-12-17">12-17</time>
          <time dateTime="2027-01-05T03:59:00+08:00">01-05</time>
        </article>
      </section>
      <section>
        <h2>观测</h2>
        <article id="lunyue" data-event-status="live">
          <span data-status="live">进行中</span>
          <h3>弦定 · 胧月绮影</h3>
          <time dateTime="2026-12-17">12-17</time>
          <time dateTime="2027-01-05T03:59:00+08:00">01-05</time>
        </article>
      </section>
      <section>
        <h2>登录与签到</h2>
        <article id="thank-mail" data-event-status="live">
          <span data-status="live">进行中</span>
          <h3>感谢礼 · 限定十连</h3>
          <time dateTime="2026-11-27T20:30:00+08:00">11-27</time>
          <time dateTime="2027-01-05">01-05 维护前</time>
        </article>
        <article id="permanent-one" data-event-status="permanent">
          <span data-status="permanent">常驻</span>
          <h3>常驻活动</h3>
        </article>
      </section>
      <section>
        <h2>网页与渠道 · 联动</h2>
        <article id="nest" data-event-status="live">
          <span data-status="live">进行中</span>
          <h3>集结，勇闯奇波巢穴</h3>
          <time dateTime="2026-11-20">11-20</time>
          <time dateTime="2026-12-31T12:00:00+08:00">12-31</time>
        </article>
      </section>
    </body></html>
    """
    sched = wiki_data_refresh.parse_events_page(sample_html, today="2026-12-26T04:00:00+00:00")
    assert sched["currentVersionName"] == "1.0 公测版本"
    assert sched["currentVersionEndIso"] == "2027-01-05T03:59"
    assert sched["nextVersionName"] == "1.1 版本"
    assert [e["id"] for e in sched["events"]] == [
        "promilia-nest",
        "promilia-thank-mail",
        "promilia-renming",
        "promilia-lunyue",
    ]
    assert sched["events"][0]["tag"] == "限时活动"
    assert sched["events"][1]["endIso"] == "2027-01-05T03:59"
    assert sched["events"][2]["tag"] == "版本活动"
    assert sched["events"][3]["tag"] == "卡池"


def test_crop_client_area_strips_normal_border_and_blocks_dpi_virtualization_chop(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import Mock

    def _run_crop(fw: int, fh: int, cw: int, ch: int, px: int = 8, py: int = 31):
        user32 = Mock()
        dwmapi = Mock()

        def _get_client(hwnd, rect_ref):
            rect_ref._obj.left, rect_ref._obj.top = 0, 0
            rect_ref._obj.right, rect_ref._obj.bottom = cw, ch
            return True

        def _client_to_screen(hwnd, pt_ref):
            pt_ref._obj.x, pt_ref._obj.y = px, py
            return True

        def _dwm_attr(hwnd, attr, rect_ref, size):
            rect_ref._obj.left, rect_ref._obj.top = 0, 0
            rect_ref._obj.right, rect_ref._obj.bottom = fw, fh
            return 0

        user32.GetClientRect.side_effect = _get_client
        user32.ClientToScreen.side_effect = _client_to_screen
        dwmapi.DwmGetWindowAttribute.side_effect = _dwm_attr
        monkeypatch.setattr(wgc_compat, "ensure_dpi_aware", lambda: True)
        monkeypatch.setattr(wgc_compat.ct, "windll", SimpleNamespace(user32=user32, dwmapi=dwmapi), raising=False)
        frame = np.zeros((fh, fw, 3), dtype=np.uint8)
        frame[py : py + min(ch, fh - py), px : px + min(cw, fw - px)] = 77
        return wgc_compat.crop_client_area(12345, frame)

    # 1. 正常窗口化（1920x1080 客户区 + 16px 边框 + 39px 标题栏）：必须精准裁到 1920x1080
    cropped = _run_crop(1936, 1119, 1920, 1080, px=8, py=31)
    assert cropped.shape == (1080, 1920, 3)
    assert int(cropped[10, 10, 0]) == 77

    # 2. 高 DPI 虚拟化失配（2560x1440 @ 150% -> GetClientRect=1707x960）：绝不能切掉右侧与底部画面！
    unmodified_150 = _run_crop(2560, 1440, 1707, 960, px=0, py=0)
    assert unmodified_150.shape == (1440, 2560, 3)

    # 3. 高 DPI 虚拟化失配（1920x1080 @ 125% -> GetClientRect=1536x864）：同样必须保留整帧！
    unmodified_125 = _run_crop(1920, 1080, 1536, 864, px=0, py=0)
    assert unmodified_125.shape == (1080, 1920, 3)


def test_automation_entrypoints_enable_dpi_awareness():
    for rel in (
        "engine/wgc_compat.py",
        "engine/automation/runner.py",
        "engine/automation/backends/input_backend.py",
    ):
        text = (ROOT_DIR / rel).read_text(encoding="utf-8")
        assert "ensure_dpi_aware" in text, f"{rel} missing ensure_dpi_aware()"


def test_open_map_tries_M_before_pressing_ESC_when_hud_check_misses():
    from types import SimpleNamespace
    from engine.automation.core.teleport_v2 import TeleportController

    keys: list[str] = []
    map_opened = {"value": False}
    now = {"t": 10.0}
    seq = {"n": 0}
    img = _make_16_9_scene(1280, 720)

    def _clock():
        now["t"] += 0.05
        return now["t"]

    class _Hub:
        @property
        def last_seq(self):
            return seq["n"]

        def latest(self):
            seq["n"] += 1
            return SimpleNamespace(seq=seq["n"], ts=now["t"], image=img, width=1280, height=720)

        def wait_next(self, after_seq, timeout=0.05):
            return self.latest()

    class _Backend:
        class _KG:
            empty = True
            def release_all(self):
                pass
        keyguard = _KG()
        def emergency_stop(self):
            pass
        def tap_key(self, key, hold=0.06):
            keys.append(key)
            if key == "M":
                map_opened["value"] = True

    ctrl = TeleportController(
        hub=_Hub(),
        backend=_Backend(),
        clock=_clock,
        sleep=lambda _s: None,
        ui_detector=lambda _f, _r: "open_region" if map_opened["value"] else "world",
    )
    # Force _is_main_gameplay_hud to return False (cold start / uncalibrated HUD)
    ctrl._is_main_gameplay_hud = lambda _f, _r: False
    # Stop cleanly right after open_map confirms region so we inspect the exact first keys pressed
    ctrl._bring_clickable = lambda *_a, **_kw: (_ for _ in ()).throw(RuntimeError("stop_after_open_map"))

    anchor = SimpleNamespace(local_id="1001004", source_id="1001004", name="森彩灵蝶", category="boss", spawn_xy=(0, 0), icon_xy=(0, 0))
    try:
        ctrl._attempt(anchor, "xysg", 1, None, None)
    except RuntimeError as exc:
        assert "stop_after_open_map" in str(exc)

    assert keys == ["M"], f"应先直接按 M 打开地图，不得抢先按 ESC，实际按键: {keys}"


