"""Windows Graphics Capture 参数兼容层。

windows-capture（Rust 侧）对 cursor_capture / draw_border 的“显式覆盖”依赖系统版本：
- draw_border（GraphicsCaptureItem.IsBorderRequired）需要 Windows 11 22H2（build 22621）及以上；
- cursor_capture（GraphicsCaptureSession.IsCursorCaptureEnabled）需要 Windows 10 2004（build 19041）及以上。

在旧系统上传 False 会让捕获会话在创建阶段直接抛出
"Toggling the capture border is not supported by the Graphics Capture API on this platform."。
传 None 表示沿用系统默认值，避免在 Windows 10 上把图鉴/自动任务/星结追踪等所有抓屏路径一起打挂。
"""

from __future__ import annotations

import sys

MIN_CURSOR_BUILD = 19041
MIN_BORDER_BUILD = 22621


def _current_build() -> int:
    try:
        return int(sys.getwindowsversion().build)
    except Exception:
        return 0


def wgc_capture_options(build: int | None = None) -> dict:
    """返回当前系统可安全传给 WindowsCapture 的覆盖参数。"""
    if build is None:
        build = _current_build()
    build = int(build)
    return {
        "cursor_capture": False if build >= MIN_CURSOR_BUILD else None,
        "draw_border": False if build >= MIN_BORDER_BUILD else None,
    }
