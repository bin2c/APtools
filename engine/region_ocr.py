"""Per-game-language OCR. Preserve the original Simplified Chinese engine by default."""
from pathlib import Path
import json
import os
import re
import unicodedata
from functools import lru_cache

ASSETS = Path(__file__).resolve().parent / "markers"
MODELS = {"jp":"japan_PP-OCRv4_rec_mobile.onnx","tw":"chinese_cht_PP-OCRv3_rec_mobile.onnx"}

def game_region():
    path = Path(os.environ.get("APPDATA", str(Path.home()))) / "com.aptools.desktop" / "game-region.txt"
    try:
        code = path.read_text("utf8").strip()
    except FileNotFoundError:
        return "cn"
    if code not in ("cn","tw","jp"):
        raise ValueError("游戏区服配置无效")
    return code

@lru_cache(maxsize=1)
def characters():
    return str.maketrans(json.loads((ASSETS/"traditional.json").read_text("utf8")))

@lru_cache(maxsize=2)
def words(code):
    entries=json.loads((ASSETS/"region_words.json").read_text("utf8"))[code]
    return re.compile("|".join(map(re.escape,sorted(entries,key=len,reverse=True)))),entries

def normalize(text,code):
    if code=="cn" or not text:
        return text
    text=unicodedata.normalize("NFKC",text)
    pattern,entries=words(code)
    text=pattern.sub(lambda m:entries[m.group()],text)
    return text.translate(characters())

class LocalRecognizer:
    def __init__(self, engine, region):
        self.engine=engine
        self.region=region

    def __getattr__(self, name):
        return getattr(self.engine,name)

    def __call__(self,*args,**kwargs):
        rows, elapsed=self.engine(*args,**kwargs)
        return [(normalize(row[0],self.region),*row[1:]) for row in rows],elapsed

def RapidOCR(*args, region=None, **kwargs):
    from rapidocr_onnxruntime import RapidOCR as Base
    code=region or game_region()
    if code=="cn":
        return Base(*args,**kwargs)
    model=ASSETS/MODELS[code]
    if not model.is_file():
        raise RuntimeError(f"缺少区服文字模型 {model.name}")
    engine=Base(*args, rec_model_path=str(model), **kwargs)
    engine.text_rec=LocalRecognizer(engine.text_rec,code)
    engine.text_recognizer=engine.text_rec
    return JapaneseOCR(engine) if code=="jp" else engine

class JapaneseOCR:
    """Re-read fragmented kana buttons using a tight crop, preserving input coordinates."""
    def __init__(self, base):
        self.base=base

    def __getattr__(self, name):
        return getattr(self.base,name)

    def __call__(self,image,*args,**kwargs):
        rows,timing=self.base(image,*args,**kwargs)
        if (not hasattr(image,"shape") or args or kwargs or not rows
            or not any(len(row)==3 and str(row[1]) in ("-","ー","ワ-","一","プ") for row in rows)):
            return rows,timing
        import cv2
        import numpy as np
        h,w=image.shape[:2]
        if h<50 or w<100 or image.ndim!=3:
            return rows,timing
        for line in rows:
            if str(line[1]) not in ("-","ー","ワ-","一","プ"):
                continue
            center=np.mean(line[0],axis=0)
            parts=[r for r in rows if len(r)==3 and abs(np.mean(r[0],axis=0)[1]-center[1])<28
                   and abs(np.mean(r[0],axis=0)[0]-center[0])<215]
            if len(parts)<2 or len(parts)>5:
                continue
            points=np.asarray([p for r in parts for p in r[0]],dtype=int)
            x,y=points.min(axis=0)
            right,bottom=points.max(axis=0)
            if h<=110 and w<=320:
                x,y,right,bottom=0,0,w,h
            gray=cv2.cvtColor(image[y:bottom,x:right],cv2.COLOR_BGR2GRAY)
            if not gray.size or gray.std()<8:
                continue
            _,mask=cv2.threshold(gray,0,255,cv2.THRESH_BINARY+cv2.THRESH_OTSU)
            if np.mean(mask)>127:
                mask=255-mask
            u,v,bw,bh=cv2.boundingRect(mask)
            if bh<10 or not 1.7<bw/bh<8:
                continue
            x1,y1=max(0,int(x+u)-4),max(0,int(y+v)-4)
            x2,y2=min(w,int(x+u+bw)+4),min(h,int(y+v+bh)+4)
            raw,_=self.base.text_rec.engine([image[y1:y2,x1:x2]])
            if raw and raw[0][0] in ("ワープ","テレポート") and raw[0][1]>=.95:
                rest=[r for r in rows if r not in parts]
                rest.append([[[x1,y1],[x2,y1],[x2,y2],[x1,y2]],"传送",float(raw[0][1])])
                return rest,timing
        return rows,timing
