"""Offline geometry, input alignment and bundled OCR checks. No game input."""
from pathlib import Path
import sys
from unittest.mock import patch
import time

import cv2
import numpy as np

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"engine"))
from game_view import GameView, content_view
import gacha_ocr_scanner as gacha
from resource_updater import BoxOcrWorker

sizes = [(960,540),(1024,576),(1152,648),(1280,720),(1366,768),(1600,900),
         (1920,1080),(2048,1152),(2304,1296),(2560,1440),(3200,1800),(3840,2160),
         (5120,2880),(7680,4320),(1280,800),(1920,1200),(2560,1600),(2560,1080),
         (3440,1440),(3840,1600),(5120,1440),(1600,1200),(1024,768)]
with patch.object(BoxOcrWorker, "_start_winrt", side_effect=OSError):
    worker = BoxOcrWorker()
try:
    for w,h in sizes:
        aw,ah=(w,h) if abs(w/h-16/9)<.003 else (min(w,round(h*16/9)),min(h,round(w*9/16)))
        x,y=(w-aw)//2,(h-ah)//2
        frame=np.zeros((h,w,3),np.uint8)
        area=frame[y:y+ah,x:x+aw]
        area[:]=245
        cv2.putText(area,"79",(round(.46*aw),round(.52*ah)),cv2.FONT_HERSHEY_SIMPLEX,
                    ah/720,(0,0,0),max(1,round(ah/360)),cv2.LINE_AA)
        cap=gacha.ContinuousWindowCapture.__new__(gacha.ContinuousWindowCapture)
        cap.content_only=True
        cap.frame_size=cap.view=None
        cap.latest=(time.monotonic(),frame)
        cap.hwnd=1
        rect=(-200,37,w,h)
        with patch.object(gacha,"visible_client",return_value=rect):
            got=cap.wait_frame()
        assert cap.input_rect(rect)==(-200+x,37+y,aw,ah),(w,h)
        assert got.shape[:2]==(ah,aw)
        for cw,ch in [(1920,1080),(2560,1440)]:
            assert cap.view.client(cw/2,ch/2,(cw,ch))==(x+round(aw/2),y+round(ah/2))
        roi=got[round(.44*ah):round(.55*ah),round(.41*aw):round(.57*aw)]
        data=worker.recognize(roi,scale=1440/ah)
        assert "79" in data["text"],(w,h,data)
        assert all(0<=line["x"]<roi.shape[1] and 0<=line["y"]<roi.shape[0] for line in data["lines"])
        del area,got,roi,frame,cap
        print(w,h,"OK",flush=True)
    native=np.full((1080,2560,3),200,np.uint8)
    assert content_view(native).width==2560
    try:
        GameView.detect(native)
    except RuntimeError:
        pass
    else:
        raise AssertionError("unverified native layout must not be clicked")
finally:
    worker.close()
