"""Map the same active game area to OCR pixels and input coordinates."""
from dataclasses import dataclass

import cv2
import numpy as np


@dataclass(frozen=True)
class GameView:
    """One content rectangle for both capture and client-relative input."""
    left: int
    top: int
    width: int
    height: int

    @classmethod
    def detect(cls, f):
        h,w=f.shape[:2]
        if abs(w-h*16/9)<=max(2,w*.003):
            return cls(0,0,w,h)
        # Accept centered letterboxing only with actual dark bars and a
        # visible boundary on both sides. Native ultrawide may reflow the UI.
        horizontal=w>h*16/9
        strip=f if horizontal else f.swapaxes(0,1)
        size=w if horizontal else h
        active=round(h*16/9 if horizontal else w*9/16)
        pad=(size-active)//2
        if pad<3:
            # Sub-three-pixel bars are indistinguishable from window rounding.
            return cls(0,0,w,h)
        for side in (strip,strip[:,::-1]):
            bar=side[::6,:pad-2:3]
            edge=side[::6,pad+2:pad+24:3]
            if np.mean(bar>18)>.01 or np.mean(edge>25)<.1:
                raise RuntimeError(f"{w}×{h} 未识别到居中的 16:9 游戏画面，请切换为 16:9 窗口")
        return cls(pad,0,active,h) if horizontal else cls(0,pad,w,active)

    def normalize(self,f):
        area=f[self.top:self.top+self.height,self.left:self.left+self.width]
        if (self.width,self.height)==(2560,1440):
            return area
        mode=cv2.INTER_AREA if self.width>2560 else cv2.INTER_LINEAR
        return cv2.resize(area,(2560,1440),interpolation=mode)

    def point(self,rect,x,y):
        return (rect[0]+self.left+round(x*self.width/2560),
                rect[1]+self.top+round(y*self.height/1440))

    def client(self, x, y, canvas):
        return (self.left + round(x*self.width/canvas[0]),
                self.top + round(y*self.height/canvas[1]))

    def crop(self, frame):
        return frame[self.top:self.top+self.height, self.left:self.left+self.width]


def content_view(frame):
    """Preserve native layouts unless actual black bars can be confirmed."""
    try:
        return GameView.detect(frame)
    except RuntimeError:
        return GameView(0, 0, frame.shape[1], frame.shape[0])


class GameLayout:
    """Use the same confirmed content rectangle for vision, clicks and map drags."""

    def __init__(self):
        self.snapshot = None

    def crop(self, image):
        height, width = image.shape[:2]
        current = self.snapshot
        if current is None or current[:2] != (width, height):
            view = content_view(image)
            # A dark loading frame cannot establish whether the side bars are real.
            if (view.left or view.top or abs(width - height * 16 / 9) <= max(2, width * .003)
                    or np.mean(image[::16, ::16, :3] > 25) > .1):
                self.snapshot = width, height, view
        else:
            view = current[2]
        return view.crop(image)

    def point(self, x, y, width, height):
        current = self.snapshot
        if current is None or current[:2] != (width, height):
            raise ValueError("截图与游戏客户区尺寸不一致，已取消操作，请等窗口稳定后重试")
        view = current[2]
        return (view.left + round(x * (view.width - 1)),
                view.top + round(y * (view.height - 1)))
