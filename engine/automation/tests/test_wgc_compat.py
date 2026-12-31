from __future__ import annotations

import sys
from pathlib import Path

ENGINE_DIR = Path(__file__).resolve().parents[2]
if str(ENGINE_DIR) not in sys.path:
    sys.path.insert(0, str(ENGINE_DIR))

from wgc_compat import wgc_capture_options  # noqa: E402


def test_win10_19045_does_not_override_border():
    # Windows 10 22H2：不支持 IsBorderRequired，必须传 None 沿用默认，否则捕获会话创建即报错。
    assert wgc_capture_options(19045) == {"cursor_capture": False, "draw_border": None}


def test_win10_18362_does_not_override_cursor():
    # Windows 10 1903：光标与边框设置都不支持显式覆盖。
    assert wgc_capture_options(18362) == {"cursor_capture": None, "draw_border": None}


def test_win10_19041_overrides_cursor_only():
    assert wgc_capture_options(19041) == {"cursor_capture": False, "draw_border": None}


def test_win11_22621_keeps_border_and_cursor_overrides():
    # Windows 11 22H2+：行为与本机既有版本一致。
    assert wgc_capture_options(22621) == {"cursor_capture": False, "draw_border": False}
    assert wgc_capture_options(26100) == {"cursor_capture": False, "draw_border": False}
