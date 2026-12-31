"""Offline perturbation checks using shipped UI anchors, no game inputs."""
import sys
from pathlib import Path
import cv2
import numpy as np
from PIL import Image

directory = Path(__file__).resolve().parents[1] / "engine/kibo_loop"
sys.path.insert(0, str(directory))
from kibo import Playbook, anchor_match
from unittest.mock import patch, Mock
import windows_game as game

book = Playbook(directory / "日渡尘影.json")
images = {n: np.asarray(book.anchors[n][1][0]) for n in book.features}


def variant(img, height, shift):
    h,w = img.shape[:2]
    canvas = cv2.copyMakeBorder(img,5+shift,5-shift,5-shift,5+shift,cv2.BORDER_REPLICATE)
    if height != 1440:
        ratio = height/1440
        small = cv2.resize(canvas,None,fx=ratio,fy=ratio,interpolation=cv2.INTER_AREA)
        canvas = cv2.resize(small,(w+10,h+10),interpolation=cv2.INTER_CUBIC)
    if shift:
        canvas = np.clip(canvas.astype(float)*.84 + [9,18,3],0,255).astype(np.uint8)
        canvas = cv2.imdecode(cv2.imencode(".jpg",canvas,[cv2.IMWRITE_JPEG_QUALITY,75])[1],1)
    return Image.fromarray(canvas)


bad = []
for height in (540,720,900,1080,1440,2160):
    missed = [name for name,img in images.items() if not anchor_match(variant(img,height,2),book.features[name])]
    print(height,len(images)-len(missed),"/",len(images),missed)
    bad.extend(missed)
wrong = []
total = 0
for name,img in images.items():
    h,w = img.shape[:2]
    assert anchor_match(variant(img,1440,0),book.features[name]),name
    for other,negative in [*images.items(),("white",np.full_like(img,255)),("black",np.zeros_like(img))]:
        if other==name:
            continue
        total += 1
        if anchor_match(variant(cv2.resize(negative,(w,h)),1440,0),book.features[name]):
            wrong.append((name,other))
print("false positives",wrong,"of",total)
assert not wrong
assert not bad

desktop = game.Desktop.__new__(game.Desktop)
desktop.size = (2560,1440)
for w,h in ((1280,720),(1920,1200),(2560,1080),(3440,1440)):
    aw,ah = min(w,round(h*16/9)),min(h,round(w*9/16))
    screen = Image.new("RGB",(w,h))
    screen.paste(Image.new("RGB",(aw,ah),(175,175,175)),((w-aw)//2,(h-ah)//2))
    desktop.bounds = Mock(return_value=(0,0,w,h))
    desktop.send = Mock()
    with patch.object(game.ImageGrab,"grab",return_value=screen), patch.object(
            game.USER,"GetSystemMetrics",side_effect=[0,0,w,h]):
        frame = desktop.capture()
        assert frame.size == desktop.size and frame.getpixel((0,0))[0]==175
        assert desktop.last_capture[1].width == aw
        desktop.move(640,360)
        desktop.send.assert_called_once()
        event = desktop.send.call_args.args[0].data.mouse
        assert event.x == ((((w-aw)//2+aw//4)*65536+w//2)//w)
        assert event.y == ((((h-ah)//2+ah//4)*65536+h//2)//h)
print("4 simulated desktop layouts OK")

from PIL import ImageDraw, ImageFont
from homestead_dispatch import Reader

reader = Reader({"kibos":[]})
font = ImageFont.truetype("C:/Windows/Fonts/msyh.ttc",32)
correct = blank = 0
errors = []
for height in (540,720,900,1080,1440,2160):
    samples = []
    expected = ["采矿先锋","劳作管理","79","77","11/32","0/32"]
    for i, text in enumerate(expected):
        width = 160 if i < 2 else 116
        src = Image.new("RGB",(width,52),(245,238,223))
        ImageDraw.Draw(src).text((6,1),text,font=font,fill=(35,30,23))
        img = np.asarray(variant(np.array(src),height,1))[5:-5,5:-5,::-1].copy()
        samples.append(img)
    frame = np.vstack([cv2.copyMakeBorder(a,0,0,0,160-a.shape[1],cv2.BORDER_REPLICATE) for a in samples])
    results = reader.texts(frame,[(0,i*52,a.shape[1],52) for i,a in enumerate(samples)])
    for truth,raw in zip(expected,results):
        if not raw:
            blank += 1
        elif "".join(raw.split()) == truth:
            correct += 1
        else:
            errors.append((height,truth,raw))
print("OCR correct",correct,"abstained",blank,"incorrect",errors)
assert not errors and correct >= 30
