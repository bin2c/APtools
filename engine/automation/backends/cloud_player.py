"""Embedded WebView2 transport. Never falls back to OS input or desktop capture."""
import base64
import json
import socket
import threading
import time

import cv2
import numpy as np

from engine.game_view import GameLayout
from .capture_hub import Frame, freeze_frame
from .input_backend import InputBackend, InputBackendError


class CloudChannel:
    def __init__(self, endpoint):
        port, token = endpoint.split(":", 1)
        self.sock = socket.create_connection(("127.0.0.1", int(port)), timeout=4)
        self.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self.sock.sendall((token + "\n").encode("ascii"))
        self.reader = self.sock.makefile("rb")
        self.lock = threading.Lock()
        self.layout = GameLayout()
        self.size = None
        self.css = None
        self.rect = None
        self.last_frame = 0.0
        self.dead = False

    def call(self, name, params=None):
        with self.lock:
            if self.dead:
                raise InputBackendError("云游戏连接已断开，请重新启动任务")
            try:
                self.sock.sendall((json.dumps([name, params]) + "\n").encode())
                result = json.loads(self.reader.readline(16 << 20))
                if "error" in result:
                    raise ValueError("WebView2 拒绝输入")
                return result
            except Exception as exc:
                self.dead = True
                raise InputBackendError("云游戏取帧或输入失败，已停止发送") from exc

    def close(self):
        self.dead = True
        self.reader.close()
        self.sock.close()


class CloudSource:
    def __init__(self, channel, clock=time.monotonic):
        self.channel = channel
        self.clock = clock
        self.seq = 0
        self.layout = channel.layout
        self.last = None
        self.changed_at = time.monotonic()

    def start(self):
        viewport = self.channel.call("size")["cssLayoutViewport"]
        self.channel.css = int(viewport["clientWidth"]), int(viewport["clientHeight"])
        if min(self.channel.css) <= 0:
            raise InputBackendError("云游戏页面不可见，请重新打开预览")

    def grab(self, timeout=1.0):
        begin = self.clock()
        packet = self.channel.call("frame")
        jpg = packet["data"]
        self.channel.rect = packet["rect"]
        frame = cv2.imdecode(np.frombuffer(base64.b64decode(jpg), np.uint8), cv2.IMREAD_COLOR)
        if frame is None or min(frame.shape[:2]) < 240:
            raise InputBackendError("云游戏截图无效")
        h, w = frame.shape[:2]
        if self.channel.size and self.channel.size != (w, h):
            self.channel.dead = True
            raise InputBackendError("云游戏尺寸已变化，请重新启动任务")
        self.channel.size = w, h
        now = time.monotonic()
        if self.last != jpg:
            self.last, self.changed_at = jpg, now
        if now - self.changed_at > 3 or np.max(frame[::8, ::8]) < 12:
            self.channel.last_frame = 0
            return None
        self.seq += 1
        image = freeze_frame(self.layout.crop(frame))
        self.channel.last_frame = now
        return Frame(self.seq, self.clock(), time.time(), image, "cloud", (self.clock()-begin)*1000)

    def close(self):
        self.channel.close()


class CloudInput(InputBackend):
    def __init__(self, channel, keymap):
        super().__init__(keymap)
        self.ch = channel
        self.xy = None
        self.buttons = 0

    def is_foreground(self):
        return not self.ch.dead

    def _ready(self):
        if not self.ch.size or time.monotonic() - self.ch.last_frame > 0.65:
            raise InputBackendError("云游戏画面过期，已暂停输入")

    def _key(self, name, vk, down):
        if down:
            self._ready()
        key = name.upper()
        code = {27:"Escape", 32:"Space", 13:"Enter", 16:"ShiftLeft", 17:"ControlLeft",
                18:"AltLeft", 9:"Tab", 37:"ArrowLeft", 38:"ArrowUp", 39:"ArrowRight", 40:"ArrowDown"}.get(vk, key)
        if 65 <= vk <= 90:
            code = "Key" + chr(vk)
        elif 48 <= vk <= 57:
            code = "Digit" + chr(vk)
        label = {32:" ", 16:"Shift", 17:"Control", 18:"Alt"}.get(vk, chr(vk).lower() if 48 <= vk <= 90 else code)
        self.ch.call("key", dict(type="rawKeyDown" if down else "keyUp", key=label, code=code,
                                 windowsVirtualKeyCode=vk, nativeVirtualKeyCode=vk))

    def _key_down_raw(self, name, vk):
        self._key(name, vk, True)

    def _key_up_raw(self, name, vk):
        self._key(name, vk, False)

    def _release_key_raw(self, name):
        self._key(name, self.vk(name), False)

    def _mouse(self, kind, **params):
        if kind != "mouseReleased":
            self._ready()
        w, h = self.ch.size
        left, top, cw, ch = self.ch.rect or (0, 0, *self.ch.css)
        x, y = self.xy or (w/2, h/2)
        self.ch.call("mouse", dict(type=kind, x=left+x*cw/w, y=top+y*ch/h, buttons=self.buttons, **params))

    def _mouse_button_raw(self, button, down):
        bit = {"left":1, "right":2, "middle":4}[button]
        self.buttons = self.buttons | bit if down else self.buttons & ~bit
        self._mouse("mousePressed" if down else "mouseReleased", button=button, clickCount=1)

    def _release_button_raw(self, button):
        self._mouse_button_raw(button, False)

    def _mouse_wheel_raw(self, delta):
        self._mouse("mouseWheel", deltaX=0, deltaY=-delta)

    def _mouse_move_abs_raw(self, x, y):
        self._ready()
        w, h = self.ch.size
        self.xy = (max(0, min(w-1, x)), max(0, min(h-1, y)))
        self._mouse("mouseMoved")

    def _mouse_move_rel_raw(self, dx, dy):
        self._ready()
        w, h = self.ch.size
        x, y = self.xy or (w/2, h/2)
        self._mouse_move_abs_raw(x+dx, y+dy)

    cloud_surface = True

    def normalized_point(self, x, y):
        self._ready()
        return self.ch.layout.point(x, y, *self.ch.size)

    def _click_norm_raw(self, x, y, button, hold):
        self._ready()
        self._mouse_move_abs_raw(*self.ch.layout.point(x, y, *self.ch.size))
        self.click(button, hold=hold)
