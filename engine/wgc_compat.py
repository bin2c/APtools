"""Windows Graphics Capture 参数兼容层与全版本 Windows 10+ 抓屏兜底。

windows-capture（Rust 侧）对 cursor_capture / draw_border 的显式覆盖依赖系统与会话能力：
- draw_border（GraphicsCaptureItem.IsBorderRequired）通常需要 Windows 11 22H2（build 22621）及以上，
  且在部分 Win11 企业版/LTSC/RDP/云电脑/子会话或特定显卡驱动上仍可能返回不支持；
- cursor_capture（GraphicsCaptureSession.IsCursorCaptureEnabled）需要 Windows 10 2004（build 19041）及以上；
- 更老的 Windows 10（如 1809 LTSC build 17763）或无 WGC 能力的虚拟桌面需要自动降级到 GDI PrintWindow。

因此这里同时提供：
1. 按系统 build 预判的 wgc_capture_options(build)（兼容既有调用与单测）；
2. 运行时捕获异常自动降级（draw_border=None -> cursor_capture=None -> GDI PrintWindow 轮询）的 start_wgc_capture(...)；
3. 窗口化游戏自动裁掉标题栏与边框的 crop_client_area(hwnd, frame)。
"""

from __future__ import annotations

import ctypes as ct
import ctypes.wintypes as wt
import sys
import threading
import time
from types import SimpleNamespace
from typing import Any, Callable

import numpy as np

MIN_CURSOR_BUILD = 19041
MIN_BORDER_BUILD = 22621

_LOCK = threading.Lock()
_RUNTIME_BORDER_UNSUPPORTED = False
_RUNTIME_CURSOR_UNSUPPORTED = False
_DPI_AWARE_DONE = False


def ensure_dpi_aware() -> bool:
    """启用 Per-Monitor V2 DPI 感知，确保 Win32 客户区/屏幕坐标与 WGC 物理像素一致。

    若进程未开启 DPI 感知，在 125%/150%/175%/200% 缩放屏幕上：
    - WGC 始终输出物理像素帧（如 2560x1440）；
    - GetClientRect / ClientToScreen / GetSystemMetrics 返回虚拟化逻辑像素（如 1707x960）；
    会导致 crop_client_area 切掉右侧和底部画面，且 SendInput 点击严重偏移。
    """
    global _DPI_AWARE_DONE
    if _DPI_AWARE_DONE or sys.platform != "win32":
        return _DPI_AWARE_DONE
    with _LOCK:
        if _DPI_AWARE_DONE:
            return True
        ok = False
        try:
            u32 = ct.windll.user32
            fn = getattr(u32, "SetProcessDpiAwarenessContext", None)
            if fn is not None:
                fn.argtypes = [ct.c_void_p]
                fn.restype = wt.BOOL
                # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 == (HANDLE)-4
                ok = bool(fn(ct.c_void_p(-4)))
        except Exception:
            pass
        if not ok:
            try:
                ok = ct.windll.shcore.SetProcessDpiAwareness(2) in (0, -2147024891)  # S_OK / E_ACCESSDENIED (already set)
            except Exception:
                pass
        if not ok:
            try:
                ok = bool(ct.windll.user32.SetProcessDPIAware())
            except Exception:
                pass
        _DPI_AWARE_DONE = True
        return ok


if sys.platform == "win32":
    ensure_dpi_aware()


def reset_runtime_compat_cache() -> None:
    """仅供单元测试重置运行时降级缓存。"""
    global _RUNTIME_BORDER_UNSUPPORTED, _RUNTIME_CURSOR_UNSUPPORTED
    with _LOCK:
        _RUNTIME_BORDER_UNSUPPORTED = False
        _RUNTIME_CURSOR_UNSUPPORTED = False


def _current_build() -> int:
    try:
        return int(sys.getwindowsversion().build)
    except Exception:
        return 0


def wgc_capture_options(build: int | None = None) -> dict[str, bool | None]:
    """返回当前系统可安全传给 WindowsCapture 的覆盖参数。"""
    if build is None:
        build = _current_build()
    build = int(build)
    return {
        "cursor_capture": False if build >= MIN_CURSOR_BUILD else None,
        "draw_border": False if build >= MIN_BORDER_BUILD else None,
    }


def _effective_option_cascade(build: int | None = None) -> list[dict[str, bool | None]]:
    """按优先级生成去重后的 WGC 尝试参数序列（由高能力向纯系统默认降级）。"""
    base = wgc_capture_options(build)
    with _LOCK:
        no_border = _RUNTIME_BORDER_UNSUPPORTED
        no_cursor = _RUNTIME_CURSOR_UNSUPPORTED
    first = {
        "cursor_capture": None if no_cursor else base["cursor_capture"],
        "draw_border": None if no_border else base["draw_border"],
    }
    candidates = [
        first,
        {"cursor_capture": first["cursor_capture"], "draw_border": None},
        {"cursor_capture": None, "draw_border": None},
    ]
    out: list[dict[str, bool | None]] = []
    for item in candidates:
        if item not in out:
            out.append(item)
    return out


def is_wgc_option_error(exc: BaseException) -> bool:
    """判断异常是否由 WGC 边框/光标覆盖能力不支持引起。"""
    msg = str(exc or "").lower()
    keywords = (
        "draw_border",
        "capture border",
        "border is not supported",
        "cursor capture",
        "cursor_capture",
        "toggling",
        "not supported by the graphics capture api",
        "graphics capture error",
        "e_notimpl",
        "0x80004001",
    )
    return any(k in msg for k in keywords)


def capture_window_gdi(hwnd: int) -> np.ndarray | None:
    """使用 Win32 PrintWindow / BitBlt 抓取窗口客户区 BGR 帧（Win10 1809 / 无 WGC 兜底）。"""
    if sys.platform != "win32" or not hwnd:
        return None
    try:
        user32 = ct.windll.user32
        gdi32 = ct.windll.gdi32
        if not user32.IsWindow(wt.HWND(hwnd)) or user32.IsIconic(wt.HWND(hwnd)):
            return None
        rect = wt.RECT()
        if not user32.GetClientRect(wt.HWND(hwnd), ct.byref(rect)):
            return None
        width = int(rect.right - rect.left)
        height = int(rect.bottom - rect.top)
        if width < 64 or height < 64:
            return None

        hwnd_dc = user32.GetDC(wt.HWND(hwnd))
        if not hwnd_dc:
            return None
        mem_dc = gdi32.CreateCompatibleDC(hwnd_dc)
        bmp = gdi32.CreateCompatibleBitmap(hwnd_dc, width, height)
        if not mem_dc or not bmp:
            if bmp:
                gdi32.DeleteObject(bmp)
            if mem_dc:
                gdi32.DeleteDC(mem_dc)
            user32.ReleaseDC(wt.HWND(hwnd), hwnd_dc)
            return None

        old_obj = gdi32.SelectObject(mem_dc, bmp)
        try:
            if not old_obj or old_obj == -1:
                return None
            # PW_CLIENTONLY (0x1) | PW_RENDERFULLCONTENT (0x2) = 0x3
            ok = bool(user32.PrintWindow(wt.HWND(hwnd), mem_dc, 0x00000003))
            if not ok:
                # Fallback: PW_RENDERFULLCONTENT only or BitBlt from window DC
                ok = bool(gdi32.BitBlt(mem_dc, 0, 0, width, height, hwnd_dc, 0, 0, 0x00CC0020))
            if not ok:
                return None

            class _BITMAPINFOHEADER(ct.Structure):
                _fields_ = [
                    ("biSize", wt.DWORD),
                    ("biWidth", wt.LONG),
                    ("biHeight", wt.LONG),
                    ("biPlanes", wt.WORD),
                    ("biBitCount", wt.WORD),
                    ("biCompression", wt.DWORD),
                    ("biSizeImage", wt.DWORD),
                    ("biXPelsPerMeter", wt.LONG),
                    ("biYPelsPerMeter", wt.LONG),
                    ("biClrUsed", wt.DWORD),
                    ("biClrImportant", wt.DWORD),
                ]

            bmi = _BITMAPINFOHEADER()
            bmi.biSize = ct.sizeof(_BITMAPINFOHEADER)
            bmi.biWidth = width
            bmi.biHeight = -height  # top-down DIB
            bmi.biPlanes = 1
            bmi.biBitCount = 32
            bmi.biCompression = 0  # BI_RGB

            # GetDIBits requires a bitmap that is not selected into any DC.
            restored = gdi32.SelectObject(mem_dc, old_obj)
            if not restored or restored == -1:
                return None
            old_obj = None
            buf = np.empty((height, width, 4), dtype=np.uint8)
            lines = gdi32.GetDIBits(
                mem_dc,
                bmp,
                0,
                height,
                buf.ctypes.data_as(ct.c_void_p),
                ct.byref(bmi),
                0,
            )
            if lines != height:
                return None
            return buf[:, :, :3].copy()
        finally:
            if old_obj and old_obj != -1:
                gdi32.SelectObject(mem_dc, old_obj)
            gdi32.DeleteObject(bmp)
            gdi32.DeleteDC(mem_dc)
            user32.ReleaseDC(wt.HWND(hwnd), hwnd_dc)
    except Exception:
        return None


def crop_client_area(hwnd: int, frame: np.ndarray | None) -> np.ndarray | None:
    """将窗口化 WGC 整窗画面（含标题栏/边框）精确裁剪为游戏客户区画面。

    无边框全屏或尺寸已与客户区一致时直接原样返回，零拷贝开销。
    """
    if frame is None or getattr(frame, "size", 0) == 0 or sys.platform != "win32" or not hwnd:
        return frame
    ensure_dpi_aware()
    try:
        user32 = ct.windll.user32
        crect = wt.RECT()
        pt = wt.POINT(0, 0)
        if not user32.GetClientRect(wt.HWND(hwnd), ct.byref(crect)):
            return frame
        if not user32.ClientToScreen(wt.HWND(hwnd), ct.byref(pt)):
            return frame
        cw = int(crect.right - crect.left)
        ch = int(crect.bottom - crect.top)
        fh, fw = frame.shape[:2]
        if cw < 64 or ch < 64 or (fw == cw and fh == ch):
            return frame
        if fw < cw or fh < ch:
            return frame
        # 防止 DPI 虚拟化或异常窗口状态把整帧截掉大半：真实标题栏+边框不会超过画面 8% 宽 / 14% 高
        max_border_w = max(80, int(fw * 0.08))
        max_border_h = max(120, int(fh * 0.14))
        if (fw - cw) > max_border_w or (fh - ch) > max_border_h:
            return frame

        # 优先通过 DWMWA_EXTENDED_FRAME_BOUNDS 获取 WGC 捕获框（剔除 Win10/11 不可见阴影边）
        dx = dy = -1
        try:
            bounds = wt.RECT()
            status = ct.windll.dwmapi.DwmGetWindowAttribute(
                wt.HWND(hwnd), 9, ct.byref(bounds), ct.sizeof(bounds)
            )
            if status == 0:
                cand_dx = int(pt.x - bounds.left)
                cand_dy = int(pt.y - bounds.top)
                if 0 <= cand_dx <= fw - cw and 0 <= cand_dy <= fh - ch:
                    dx, dy = cand_dx, cand_dy
        except Exception:
            pass

        # DWM 不可用或偏移越界时回退到 GetWindowRect
        if dx < 0 or dy < 0:
            wrect = wt.RECT()
            if user32.GetWindowRect(wt.HWND(hwnd), ct.byref(wrect)):
                cand_dx = int(pt.x - wrect.left)
                cand_dy = int(pt.y - wrect.top)
                if 0 <= cand_dx <= fw - cw and 0 <= cand_dy <= fh - ch:
                    dx, dy = cand_dx, cand_dy

        # 最后对称裁剪兜底（例如边框左右对称、底部为薄边、顶部为标题栏）
        if dx < 0 or dy < 0:
            dx = max(0, (fw - cw) // 2)
            dy = max(0, fh - ch - dx)
            if dy > fh - ch:
                dy = fh - ch

        return frame[dy : dy + ch, dx : dx + cw]
    except Exception:
        return frame


def usable_image(image) -> bool:
    """A successful API call can still produce an all-black surface (ignore alpha)."""
    if image is None or getattr(image, "ndim", 0) != 3 or image.shape[2] < 3 or not image.size:
        return False
    return bool(np.max(image[::8, ::8, :3]) > 8)


class _CaptureEvents:
    """The shipped windows-capture binds callbacks by __name__, not by argument order."""

    def __init__(self, receive, closed, probe):
        self.receive, self.closed = receive, closed
        self.probe = probe
        self.committed = not probe
        self.ready = threading.Event()
        self.retired = False
        self.first = False
        self.ended = False

    def on_frame_arrived(self, frame, control):
        if self.retired:
            return
        if self.probe and not self.first:
            if not usable_image(frame.frame_buffer):
                return
            self.first = True
            self.ready.set()
        self.receive(frame, control)

    def on_closed(self):
        self.ended = True
        self.ready.set()
        if not self.retired and (self.committed or self.first):
            self.closed()


class _GdiPollingControl:
    """与 windows_capture.CaptureControl 兼容的 GDI 后台轮询抓屏控制器。"""

    def __init__(
        self,
        hwnd: int,
        on_frame_arrived: Callable[[Any, Any], None],
        on_closed: Callable[[], None],
        *,
        fps: float = 20.0,
        grab_fn: Callable[[int], np.ndarray | None] | None = None,
    ) -> None:
        self.capture_method = "GDI"
        self._hwnd = int(hwnd)
        self._on_frame_arrived = on_frame_arrived
        self._on_closed = on_closed
        self._interval = 1.0 / max(2.0, float(fps))
        self._grab_fn = grab_fn or capture_window_gdi
        self._stop_ev = threading.Event()
        self._finished = False
        self._thread = threading.Thread(target=self._run, name="gdi-capture-fallback", daemon=True)
        self._thread.start()

    def _run(self) -> None:
        internal_ctrl = SimpleNamespace(stop=self.stop)
        try:
            while not self._stop_ev.is_set():
                t0 = time.monotonic()
                bgr = self._grab_fn(self._hwnd)
                if usable_image(bgr):
                    h, w = bgr.shape[:2]
                    bgra = np.empty((h, w, 4), dtype=np.uint8)
                    bgra[:, :, :3] = bgr
                    bgra[:, :, 3] = 255
                    frame = SimpleNamespace(
                        frame_buffer=bgra,
                        width=w,
                        height=h,
                        timespan=int(t0 * 1e7),
                    )
                    try:
                        self._on_frame_arrived(frame, internal_ctrl)
                    except Exception:
                        pass
                wait_s = max(0.005, self._interval - (time.monotonic() - t0))
                self._stop_ev.wait(wait_s)
        finally:
            self._finished = True
            try:
                self._on_closed()
            except Exception:
                pass

    def stop(self) -> None:
        self._stop_ev.set()

    def is_finished(self) -> bool:
        return self._finished

    def wait(self) -> None:
        if self._thread.is_alive() and threading.current_thread() is not self._thread:
            self._thread.join(timeout=2.0)


def start_wgc_capture(
    hwnd: int,
    *,
    on_frame_arrived: Callable[[Any, Any], None],
    on_closed: Callable[[], None],
    capture_cls: Any = None,
    build: int | None = None,
    allow_gdi_fallback: bool = True,
    gdi_fps: float = 20.0,
    first_frame_timeout: float = 0.0,
    gdi_grab_fn: Callable[[int], np.ndarray | None] | None = None,
) -> Any:
    """安全启动 WGC 抓屏会话：自动按系统与运行时能力降级，必要时回退 GDI。

    返回兼容 `CaptureControl`（含 `stop()` 方法）的对象。
    """
    global _RUNTIME_BORDER_UNSUPPORTED, _RUNTIME_CURSOR_UNSUPPORTED

    if capture_cls is None:
        try:
            from windows_capture import WindowsCapture as _WindowsCapture

            capture_cls = _WindowsCapture
        except Exception:
            capture_cls = None

    last_exc: Exception | None = None
    probe_fn = gdi_grab_fn or capture_window_gdi
    sample = None
    if capture_cls is not None:
        for opts in _effective_option_cascade(build):
            try:
                cap = capture_cls(window_hwnd=hwnd, **opts)
                events = _CaptureEvents(on_frame_arrived, on_closed, first_frame_timeout > 0)
                cap.event(events.on_frame_arrived)
                cap.event(events.on_closed)
                control = cap.start_free_threaded()
            except Exception as exc:
                last_exc = exc
                if is_wgc_option_error(exc):
                    with _LOCK:
                        if opts.get("draw_border") is not None:
                            _RUNTIME_BORDER_UNSUPPORTED = True
                        elif opts.get("cursor_capture") is not None:
                            _RUNTIME_CURSOR_UNSUPPORTED = True
                    continue
                # 非参数能力错误（如 Win10 1809 完全无 WGC），跳出尝试 GDI
                break
            if not events.probe:
                return control
            events.ready.wait(first_frame_timeout)
            if events.first:
                return control
            # Avoid switching away from a working WGC session during a slow loading screen.
            if allow_gdi_fallback:
                try:
                    sample = probe_fn(int(hwnd))
                except Exception:
                    sample = None
            if events.first:
                return control
            if not events.ended and not usable_image(sample):
                # Keep waiting on a slow window. A later close must reach its owner.
                events.committed = True
                return control
            events.retired = True
            try:
                control.stop()
            except Exception:
                pass
            last_exc = RuntimeError("WGC 启动后未收到有效画面")
            break

    if allow_gdi_fallback:
        if sample is None:
            sample = probe_fn(int(hwnd))
        if usable_image(sample):
            # A transient failure on one HWND must not disable WGC for other windows.
            return _GdiPollingControl(
                int(hwnd),
                on_frame_arrived,
                on_closed,
                fps=gdi_fps,
                grab_fn=probe_fn,
            )

    if last_exc is not None:
        raise last_exc
    raise RuntimeError("无法启动窗口抓屏会话（WGC 与 GDI 均不可用）")
