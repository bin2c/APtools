"""Foreground labour management. Frame coordinates normalized to 2560x1440."""
import json
import os
import re
import time
from dataclasses import asdict, dataclass

import cv2
import numpy as np

from game_view import GameView
from homestead_plan import PIONEER, PIONEER_PRIORITY, SLOTS, JOBS, Pet, normalize_job, plan, Shortlist, skill_level

FILTER_BOXES = [(x, y) for x in (950, 1610) for y in (514, 600, 686, 773, 858)
                if (x, y) != (1610, 858)]
FILTER = {"伐木": (950, 600), "元素": (1610, 600), "耕作": (950, 686),
          "浇水": (1610, 686), "采矿": (950, 773), "照料": (1610, 773), "锻造": (950, 858)}
COLUMNS = (142, 334, 527, 720)
STEP = 196.4
FIRST_Y = 270
LAST_Y = 1210


def more_rows(frame, offset, next_row):
    """Look for a clipped sprite BELOW the last row already visited."""
    y = round(FIRST_Y + STEP*next_row - offset)
    top = max(1160, y-68)
    if top >= 1255:
        return False
    for x in COLUMNS:
        strip = frame[top:1272, x-68:x+68]
        edges = cv2.Canny(strip, 55, 115)
        if cv2.countNonZero(edges) > max(105, strip.shape[0]*3):
            return True
    return False



def minus_buttons(frame):
    """Match a dark horizontal bar surrounded by the circular cream button."""
    result = []
    for x in (1769, 1957, 2145):
        strip = cv2.cvtColor(frame[445:1178, x-18:x+18], cv2.COLOR_BGR2GRAY)
        ink = (strip[:, 11:25] < 100).all(axis=1)
        for start in np.where(ink & ~np.roll(ink, 1))[0]:
            if start < 11 or start+16 >= len(strip):
                continue
            block = strip[start-10:start+15]
            if (block[:6, 6:30].mean() > 207 and block[-5:, 6:30].mean() > 207
                    and block[10:13, 10:26].mean() < 110
                    and block[:, :4].mean() > 180 and block[:, -4:].mean() > 180):
                result.append((x, int(start+447)))
    return result


def filter_state(f):
    boxes = FILTER_BOXES
    if f[391:456, 920:1780].mean() < 180 or f[75:174, 995:1190].mean() > 165:
        return None
    values = [f[y-14:y+14, x-28:x+28].mean() for x,y in boxes]
    if sum(value > 185 for value in values) < 5:
        return None
    return {pt for pt, value in zip(boxes, values) if value < 150}


class Reader:
    def __init__(self, data):
        from rapidocr_onnxruntime import RapidOCR
        engine = RapidOCR(intra_op_num_threads=2, inter_op_num_threads=1)
        self.rec = getattr(engine, "text_rec", None) or getattr(engine, "text_recognizer", None)
        if not callable(self.rec):
            raise RuntimeError("当前 RapidOCR 缺少批量文字识别接口，请检查运行包")
        self.engine = engine
        self.catalog = data["kibos"]

    def texts(self, f, boxes):
        from ocr_core import batch_texts
        return batch_texts(self.rec, f, boxes)

    def title(self, f):
        known = ("家园中枢", "建筑管理", "劳作管理", "奇波管理")
        got = (self.texts(f, [(117, 39, 151, 47)])[0] or "").replace(" ", "").strip()
        if any(k in got for k in known):
            for k in known:
                if k in got:
                    return k
            return got
        # 浅底白字（如「建筑管理」/「劳作管理」）在 rec-only 阈值 0.88 下易返回空，回退到左上角全检
        top_lines = self.lines(f, (40, 20, 360, 90))
        joined = "".join(line["text"].replace(" ", "") for line in top_lines if line.get("score", 0) >= 0.55)
        for k in known:
            if k in joined:
                return k
        return got or joined

    def lines(self, f, box):
        """OCR one region and return lines with frame-global coordinates."""
        x, y, w, h = box
        crop = np.ascontiguousarray(f[y:y+h, x:x+w])
        rows, _ = self.engine(crop)
        found = []
        for points, text, score in rows or []:
            if not text.strip():
                continue
            xs = [p[0] for p in points]
            ys = [p[1] for p in points]
            found.append({
                "text": text.strip(),
                "score": float(score),
                "x": x + min(xs),
                "y": y + min(ys),
                "w": max(xs) - min(xs),
                "h": max(ys) - min(ys),
            })
        return found

    def find_text(self, f, target, box, min_score=.55):
        for line in self.lines(f, box):
            if target in line["text"] and line["score"] >= min_score:
                return line
        return None

    def count(self, f):
        # The numerator is right aligned. A fixed crop loses the narrow 1
        # in the dotted leader, especially when 11 turns into a single 1.
        gray=cv2.cvtColor(f[368:390,2226:2254],cv2.COLOR_BGR2GRAY)
        stats=cv2.connectedComponentsWithStats((gray>180).astype(np.uint8))[2][1:]
        glyphs=sorted((int(x),int(w)) for x,y,w,h,area in stats
                      if 12<=h<=21 and 3<=w<=15 and area>=24)
        boxes=[(117,39,151,47),(2225,366,66,26),(2215,365,79,28)]
        if len(glyphs) in (1,2):
            left=2226+glyphs[0][0]
            boxes.extend((left-pad,365,2297-left+pad,28) for pad in (3,6,9))
        title,*readings=self.texts(f,boxes)
        if "劳作管理" not in title:
            fallback_title = self.title(f)
            if "劳作管理" not in fallback_title:
                return None
        votes=[]
        capacities=[]
        for raw in readings:
            match=re.search(r"(\d{0,2})/(\d{1,2})$",raw.replace(" ","").replace("／","/"))
            if not match:
                continue
            digits,cap=match.groups()
            cap=int(cap)
            if cap<1:
                continue
            capacities.append(cap)
            if digits and int(digits)<=cap and (not glyphs or len(digits)==len(glyphs)):
                votes.append((int(digits),cap))
        if len(glyphs) in (1,2) and all(w<=8 for _,w in glyphs):
            # Require independent capacity agreement before restoring lost ones.
            ones=1 if len(glyphs)==1 else 11
            for cap in capacities:
                if capacities.count(cap)>=2 and cap>=ones and not any(a!=ones for a,_ in votes):
                    return ones,cap
        if not votes:
            return self._count_from_lines(f)
        best=max(votes,key=votes.count)
        if votes.count(best)>=2 and votes.count(best)*2>len(votes):
            return best
        return self._count_from_lines(f)

    def _count_from_lines(self, f):
        """det+rec 兜底读取「XX/32」：解决 17/32、11/32、0/32 等在 rec-only 0.88 阈值下返回 None 导致撤回中断。"""
        for box in ((2140, 345, 190, 65), (2100, 330, 260, 95)):
            raw_lines = [ln for ln in self.lines(f, box) if ln.get("score", 0) >= 0.45]
            joined = "".join(ln["text"].replace(" ", "").replace("／", "/") for ln in raw_lines)
            for txt in [*(ln["text"].replace(" ", "").replace("／", "/") for ln in raw_lines), joined]:
                m = re.search(r"(\d{1,2})\s*/\s*(\d{1,2})", txt)
                if not m:
                    continue
                a, b = int(m.group(1)), int(m.group(2))
                if b >= 1 and 0 <= a <= b:
                    return a, b
        return None

    @staticmethod
    def _clean_pet_name(raw: str) -> str:
        name = re.sub(r"[^一-鿿]", "", str(raw or ""))
        for pfx in ("星彩", "异色", "闪光", "异化"):
            if name.startswith(pfx) and len(name) > len(pfx):
                name = name[len(pfx):]
                break
        return name

    def _resolve_catalog_name(self, raw_names: list[str], wanted: str) -> tuple[str, str]:
        """返回 (标准奇波名, 体型)；支持去星彩前缀、叠字折叠及新版本未收录奇波兜底。"""
        valid_wanted = {a["name"] for a in self.catalog if wanted in a["scores"]}
        all_names = {a["name"] for a in self.catalog}
        cleaned_list = [self._clean_pet_name(v) for v in raw_names if self._clean_pet_name(v)]
        for cand in cleaned_list:
            if cand in valid_wanted:
                sizes = {a["size"] for a in self.catalog if a["name"] == cand}
                return cand, sizes.pop() if len(sizes) == 1 else "未知"
        for cand in cleaned_list:
            collapsed = [n for n in valid_wanted if re.sub(r"(.)\1", r"\1", n) == cand]
            if len(collapsed) == 1:
                hit = collapsed[0]
                sizes = {a["size"] for a in self.catalog if a["name"] == hit}
                return hit, sizes.pop() if len(sizes) == 1 else "未知"
            if "驮驮龙" in valid_wanted and cand in {"驶龙", "驶驮龙", "驶驶龙"}:
                return "驮驮龙", "大型"
            # 1 字 OCR 误识容错（>=3 字）
            if len(cand) >= 3:
                fuzzy = [n for n in valid_wanted if len(n) == len(cand) and sum(a != b for a, b in zip(n, cand)) == 1]
                if len(fuzzy) == 1:
                    hit = fuzzy[0]
                    sizes = {a["size"] for a in self.catalog if a["name"] == hit}
                    return hit, sizes.pop() if len(sizes) == 1 else "未知"
        for cand in cleaned_list:
            if cand in all_names:
                sizes = {a["size"] for a in self.catalog if a["name"] == cand}
                return cand, sizes.pop() if len(sizes) == 1 else "未知"
        # OCR 截断（如「雷冠牦」只读出「雷冠」）：唯一前缀/包含匹配
        for cand in sorted(cleaned_list, key=len, reverse=True):
            if len(cand) < 2:
                continue
            partial = [n for n in valid_wanted if n.startswith(cand) or cand in n]
            if len(partial) == 1:
                hit = partial[0]
                sizes = {a["size"] for a in self.catalog if a["name"] == hit}
                return hit, sizes.pop() if len(sizes) == 1 else "未知"
        # 新版本未收录进静态表的奇波也直接放行，不丢弃
        for cand in cleaned_list:
            if 2 <= len(cand) <= 6:
                return cand, "未知"
        return "", "未知"

    def _detail_from_lines(self, f, wanted):
        """整块详情面板 det+rec 兜底：避免固定裁剪框或 0.88 阈值导致整页记 0 只。"""
        lines = [ln for ln in self.lines(f, (940, 260, 760, 920)) if ln.get("score", 0) >= 0.50]
        if not lines:
            self.last_detail_miss = "detail_panel_empty"
            return None
        lines.sort(key=lambda ln: (ln["y"], ln["x"]))

        # 1. 顶部区域识别奇波名字与等级（y < 430）
        header_lines = [ln for ln in lines if ln["y"] < 430]
        level_val = None
        name_cands: list[str] = []
        for ln in header_lines:
            txt = ln["text"].replace(" ", "")
            m_lv = re.search(r"(?:Lv\.?|LV\.?|等级)\s*(\d{1,3})", txt)
            if m_lv:
                level_val = int(m_lv.group(1))
                rem = re.sub(r"(?:Lv\.?|LV\.?|等级)\s*\d{1,3}", "", txt)
                if rem:
                    name_cands.append(rem)
                continue
            if re.fullmatch(r"\d{1,3}", txt) and ln["x"] >= 1450:
                level_val = int(txt)
                continue
            cleaned = self._clean_pet_name(txt)
            if cleaned and cleaned not in ("劳作管理", "详情", "属性", "奇波管理"):
                name_cands.append(cleaned)
        if level_val is None:
            # 放宽到全详情区找 Lv.XX
            for ln in lines:
                m_lv = re.search(r"(?:Lv\.?|LV\.?)\s*(\d{1,3})", ln["text"].replace(" ", ""))
                if m_lv:
                    level_val = int(m_lv.group(1))
                    break
        name, size = self._resolve_catalog_name(name_cands, wanted)
        if not name:
            self.last_detail_miss = f"name_miss:{name_cands[:3]}"
            return None
        if level_val is None:
            level_val = 1

        # 2. 识别工种行及其评分（1..100）；新版标签为「工种·采矿」
        job_rows: list[tuple[float, str]] = []
        for ln in lines:
            if ln["y"] < 410:
                continue
            jn = self._job_label(ln["text"])
            if jn and ln["x"] < 1420:
                job_rows.append((ln["y"], jn))
        job_rows.sort(key=lambda item: item[0])

        scores: dict[str, int] = {}
        for jy, job_name in job_rows:
            best_score = None
            best_dist = 999.0
            for ln in lines:
                if ln["x"] < 1420 or abs(ln["y"] - jy) > 38:
                    continue
                m_sc = re.search(r"\b(\d{1,3})\b", ln["text"].replace(" ", ""))
                if not m_sc:
                    continue
                val = int(m_sc.group(1))
                if 1 <= val <= 100 and abs(ln["y"] - jy) < best_dist:
                    best_dist = abs(ln["y"] - jy)
                    best_score = val
            if best_score is not None:
                scores[job_name] = best_score

        if wanted not in scores:
            self.last_detail_miss = f"no_wanted({wanted}):jobs={scores},raw={[l['text'] for l in lines[:8]]}"
            return None

        # 3. 识别每个工种下方的天赋技能与数值
        talents = self._parse_talents_from_lines(lines, job_rows, wanted)

        self.last_detail_miss = ""
        return Pet(name, level_val, scores, talents, size)

    KNOWN_JOBS = {"采矿", "照料", "伐木", "采伐", "耕作", "种植", "浇水", "元素", "孵化", "牧场", "投食点", "燃火", "手工", "锻造"}

    @classmethod
    def _job_label(cls, raw: str) -> str:
        """「工种·采矿」/「今工种·锻造」/「、工种·锻造」/「采矿」→ 标准工种名；非工种行返回空串。"""
        txt = re.sub(r"[^一-鿿]", "", str(raw or ""))
        if "工种" in txt:
            txt = txt.split("工种", 1)[1]
        if txt in cls.KNOWN_JOBS:
            return normalize_job(txt)
        # 左侧工种图标偶尔被 OCR 连带识成 1 个汉字，且「工种」可能残字（如「种锻造」）
        if 2 <= len(txt) <= 5:
            for kj in sorted(cls.KNOWN_JOBS, key=len, reverse=True):
                if txt.endswith(kj):
                    return normalize_job(kj)
        return ""

    @staticmethod
    def _infer_talent_from_text(job_name: str, seg_text: str, raw_title: str = "") -> tuple[str, float] | None:
        """从天赋标题+说明文本稳健解析 (技能名, 数值)，支持标题 1 字误识时的说明词兜底。"""
        text = (seg_text or "").replace(" ", "").replace("特猎", "狩猎")
        title_clean = re.sub(r"[^一-鿿]", "", (raw_title or "").replace("特猎", "狩猎"))
        known_talents = (
            "促进孵化", "狩猎先锋", "狩猎直觉", "种植先锋", "采伐先锋",
            "采伐直觉", "浇水先锋", "采矿先锋", "采矿直觉", "元素先锋", "小胃口的好帮手",
        )
        title = ""
        for cand in (title_clean, text):
            for kt in known_talents:
                if kt in cand:
                    title = kt
                    break
            if title:
                break
        if not title:
            m_elem = re.search(r"([一-鿿]{1,2}元素能手)", title_clean + text)
            if m_elem:
                title = m_elem.group(1)
        if not title and ("小胃口" in text or "饱食" in text or "食物消耗" in text):
            title = "小胃口的好帮手"
        if not title:
            has_interval = ("间隔" in text) or ("缩短" in text and "孵化" not in text)
            has_bonus = ("额外" in text) or ("产出" in text) or ("概率" in text)
            if job_name == "采矿":
                if has_interval:
                    title = "采矿先锋"
                elif has_bonus:
                    title = "采矿直觉"
            elif job_name == "伐木":
                if has_interval:
                    title = "采伐先锋"
                elif has_bonus:
                    title = "采伐直觉"
            elif job_name == "浇水":
                if has_interval:
                    title = "浇水先锋"
            elif job_name == "耕作":
                if has_interval:
                    title = "种植先锋"
            elif job_name == "照料":
                if "孵化" in text and ("秒" in text or "缩短" in text):
                    title = "促进孵化"
                elif ("投食" in text or "狩猎" in text) and has_interval:
                    title = "狩猎先锋"
                elif ("投食" in text or "狩猎" in text) and has_bonus:
                    title = "狩猎直觉"
            elif job_name == "元素":
                if "能手" in text or ("祭场" in text and has_bonus):
                    title = "元素能手"
                elif "石炉" in text or "加工" in text:
                    title = "元素先锋"
        if not title:
            return None

        if title == "促进孵化":
            seconds = re.search(r"(900|1350|1800)\s*秒", text)
            if seconds:
                return title, float(seconds.group(1))
        pct = re.search(r"(\d{1,2}(?:\.\d+)?)\s*[%％]", text)
        if not pct:
            pct = re.search(r"(?:缩短|提升|增加|降低|减少|[-－—一+＋])\s*(\d{1,2}(?:\.\d+)?)", text)
        amount = float(pct.group(1)) if pct else 0.0
        if title == "促进孵化":
            return title, amount if amount > 0 else 0.0
        # 游戏内非孵化天赋档位恒为 3%/5%/10%，超过 10.5% 必为误抓（如基础效率或残字），绝不污染 Top-K 剪枝
        return title, amount if 0 < amount <= 10.5 else 0.0

    @staticmethod
    def _is_talent_box_line(ln: dict) -> bool:
        """基础工种效率行左对齐在 x≈1020~1040（照料3行/耕作元素2行/采矿1行）；天赋卡片因左侧图标缩进至 x≥1110。"""
        if float(ln.get("x", 0)) < 1110.0:
            return False
        txt = str(ln.get("text", ""))
        if ("效率提升" in txt or "时间缩短" in txt) and "派驻" not in txt:
            return False
        return True

    def _parse_talents_from_lines(self, lines: list[dict], job_rows: list[tuple[float, str]], wanted: str) -> dict[str, tuple[str, float]]:
        talents: dict[str, tuple[str, float]] = {}
        if job_rows:
            for idx_j, (jy, job_name) in enumerate(job_rows):
                next_y = job_rows[idx_j + 1][0] if idx_j + 1 < len(job_rows) else 1200.0
                seg_lines = [ln for ln in lines if jy + 22 < ln["y"] < next_y - 8 and self._is_talent_box_line(ln)]
                if not seg_lines:
                    continue
                seg_text = "".join(ln["text"].replace(" ", "") for ln in seg_lines)
                parsed = self._infer_talent_from_text(job_name, seg_text)
                if parsed is not None:
                    talents[job_name] = parsed
            return talents

        # 若工种标题行本身在 det 中漏检（如深底低对比），直接从天赋框区域为目标工种提取天赋
        body_text = "".join(
            ln["text"].replace(" ", "") for ln in lines
            if ln["y"] >= 450 and self._is_talent_box_line(ln)
        )
        parsed = self._infer_talent_from_text(wanted, body_text)
        if parsed is not None:
            talents[wanted] = parsed
        return talents

    def _rescue_talents(self, f, wanted: str, known_scores: dict[str, int]) -> dict[str, tuple[str, float]]:
        """当 _detail_fast 已读出名字与评分但漏读天赋时，直接扫天赋区域补齐，不因重读名字/分数失败而丢弃。"""
        lines = [ln for ln in self.lines(f, (940, 400, 760, 780)) if ln.get("score", 0) >= 0.48]
        if not lines:
            return {}
        lines.sort(key=lambda ln: (ln["y"], ln["x"]))
        job_rows: list[tuple[float, str]] = []
        for ln in lines:
            jn = self._job_label(ln["text"])
            if jn and ln["x"] < 1420:
                job_rows.append((ln["y"], jn))
        job_rows.sort(key=lambda item: item[0])
        # 若只有单个工种或找不到对应工种行，则允许整段兜底提取 wanted 的天赋
        if job_rows and not any(jn == wanted for _, jn in job_rows) and len(known_scores) == 1:
            job_rows = []
        return self._parse_talents_from_lines(lines, job_rows, wanted)

    def detail(self, f, wanted):
        self.last_detail_miss = ""
        pet = self._detail_fast(f, wanted)
        if pet is None:
            return self._detail_from_lines(f, wanted)
        # 快速框读到了名字和分数，但漏读或读出 0% 的天赋时，直接补救天赋区域
        if wanted not in pet.talents or float(pet.talents[wanted][1] or 0) <= 0:
            rescued = self._rescue_talents(f, wanted, pet.scores)
            if wanted in rescued and float(rescued[wanted][1] or 0) > 0:
                merged_talents = dict(pet.talents)
                merged_talents.update(rescued)
                return Pet(pet.name, pet.level, pet.scores, merged_talents, pet.size)
        return pet

    def _detail_fast(self, f, wanted):
        dark = (f[450:1130,1020:1600].mean(2) < 155).mean(1) > .65
        idx = np.where(dark)[0]
        if not idx.size:
            return None
        rows = [int(np.mean(g))+450 for g in np.split(idx, np.where(np.diff(idx)>1)[0]+1)
                if 26 <= len(g) <= 58]
        if not rows or len(rows)>3:
            return None
        boxes = [(1200,333,260,51), (1535,338,89,42)]
        for y in rows:
            boxes.extend([(1145,y-20,64,40), (1538,y-20,56,40), (1535,y-21,62,42)])
        name, lv, *parts = self.texts(f, boxes)
        name = self._clean_pet_name(name)
        level = re.search(r"\d{1,3}", lv)
        scores = {}
        talents = {}
        if not level:
            return None
        if not any(a["name"] == name and wanted in a["scores"] for a in self.catalog):
            names = self.texts(f, [(1203,334,w,48) for w in (154,193,225)])
            resolved, _sz = self._resolve_catalog_name([name, *names], wanted)
            if not resolved:
                return None
            name = resolved
        for i,y in enumerate(rows):
            job, score, check = parts[3*i:3*i+3]
            job = normalize_job(job)
            if score != check or not score.isdigit():
                readings = [score, check] + self.texts(f, [(1533,y-22,65,44),(1540,y-19,54,38),(1536,y-18,59,36)])
                valid = [v for v in readings if v.isdecimal() and readings.count(v)>=3]
                if not valid:
                    return None
                score = valid[0]
            if not score.isdecimal() or not 1 <= int(score) <= 100:
                return None
            scores[job] = int(score)
            # Each description line moves the talent panel down ~38px.
            lines={"照料":3,"耕作":2,"元素":2}.get(job,1)
            start=y+100+38*(lines-1)
            if i+1<len(rows) and rows[i+1]<start+90:
                continue
            title,alternate,line,extra=self.texts(f,[(1154,start,150,45),(1154,start,124,45),
                (1154,start+48,452,42),(1154,start+88,452,42)])
            titles=[re.sub(r"[^一-鿿]","",v) for v in (title,alternate)]
            known={"促进孵化","狩猎先锋","狩猎直觉","种植先锋","采伐先锋","采伐直觉","浇水先锋","采矿先锋","采矿直觉"}
            title=next((v for v in titles if v in known or v.endswith("元素能手")),titles[0])
            if job=="照料" and title not in known:
                # Rescue the title from a second crop before rejecting a skill.
                more=self.texts(f,[(1154,start+dy,160,44) for dy in (-5,5)])
                title=next((k for k in ("狩猎先锋","狩猎直觉","促进孵化")
                            if any(k in v.replace("特猎","狩猎") for v in more)),title)
            if title.startswith("小胃口"):
                title="小胃口的好帮手"
            desc=(line+extra).replace(" ","")
            parsed = self._infer_talent_from_text(job, title + desc, raw_title=title)
            if parsed is not None:
                talents[job] = parsed
                continue
            if title!="小胃口的好帮手" and not re.fullmatch(r"[一-鿿]{4,6}",title):
                continue
            pct=re.search(r"(\d{1,2}(?:\.\d+)?)[%％]",desc)
            amount=float(pct[1]) if pct else 0
            if title=="促进孵化":
                seconds=re.search(r"(900|1350|1800)秒",desc)
                amount=float(seconds[1]) if seconds else 0
            talents[job]=(title,amount if title=="促进孵化" or 0<amount<=50 else 0)
        if wanted not in scores:
            return None
        candidates = [a for a in self.catalog if a["name"] == name]
        sizes = {row["size"] for row in candidates}
        return Pet(name, int(level[0]), scores, talents, sizes.pop() if len(sizes) == 1 else "未知")


def shifted(old, new):
    # Track several overlapping strips. Hover animation or an empty last row
    # must not make a moving list appear stationary.
    a,b = [cv2.cvtColor(f[188:1240,35:796],cv2.COLOR_BGR2GRAY) for f in (old,new)]
    votes = []
    for start in (850, 790, 715, 641, 490, 330):
        patch = a[start:start+190]
        if patch.std() < 13:
            continue
        score, _, pos, _ = cv2.minMaxLoc(cv2.matchTemplate(
            b[:start+190], patch, cv2.TM_SQDIFF_NORMED))
        if score < .12:
            votes.append((start-pos[1],score))
    if not votes:
        if cv2.absdiff(a,b).mean() < 4:
            return 0
        raise RuntimeError("无法确认滚动距离，已停止以免漏扫")
    def support(v):
        return sum(abs(v[0]-d)<=5 for d,_ in votes)
    best = min(votes, key=lambda v: (-support(v), v[1]))
    if len(votes)>1 and support(best)==1 and best[1]>.045:
        raise RuntimeError("列表定位不一致，未将当前页当作末页")
    return best[0] if best[0] >= 12 else 0


def summary(r):
    pet = r["pet"]
    job, role = r["job"], r["role"]
    label = job if role == job else job+"·"+role
    if not pet:
        return label+" 缺符合条件的个体"
    skill, pct = pet.talents.get(job, ("", 0))
    return f"{label} {pet.name} Lv.{pet.level} {pet.scores[job]}分 {skill}"+(
        f" {pct:g}秒" if skill=="促进孵化" and pct>50 else f" {pct:g}%" if pct else "")+f" ≈{r['rate']:.3f}倍"




class FocusLost(RuntimeError):
    pass


class CountUnconfirmed(RuntimeError):
    pass


class CountUnchanged(RuntimeError):
    pass


class Session:
    slots = SLOTS
    def __init__(self, hwnd, capture, reader, stop, report):
        import resource_updater as win
        self.w = win
        self.hwnd, self.cap, self.reader = hwnd, capture, reader
        self.stop, self.report = stop, report
        self.rect = win.visible_client(hwnd)
        if not self.rect:
            raise RuntimeError("未找到可见的游戏窗口")
        self.view=None
        self.expected = None

    def guard(self):
        w = self.w
        if self.stop.is_set() or (not os.getenv("APTOOLS_MANAGED_HOTKEY") and w.USER32.GetAsyncKeyState(0x7B) & 0x8000):
            raise RuntimeError("已急停")
        if w.visible_client(self.hwnd)!=self.rect:
            raise RuntimeError("游戏窗口位置或大小改变，已停止")
        if w.USER32.GetForegroundWindow()!=self.hwnd:
            raise FocusLost("游戏失去焦点，已停止，请保持游戏在前台")

    def frame(self, delay=.16):
        deadline = time.monotonic()+max(delay, .12)
        while time.monotonic()<deadline+2:
            self.guard()
            if self.cap.latest and self.cap.latest[0]>=deadline:
                f = self.cap.wait_frame()
                if f is not None:
                    if f.shape[:2]!=self.rect[2:][::-1]:
                        raise RuntimeError("截图尺寸与游戏客户区不一致，已暂停以免误点")
                    if self.view is None:
                        self.view=GameView.detect(f)
                        self.report("RUNNING",0,f"窗口 {self.rect[2]}×{self.rect[3]} · 游戏画面 {self.view.width}×{self.view.height}")
                    return self.view.normalize(f)
            self.stop.wait(.035)
        raise RuntimeError("游戏画面没有刷新")

    def move(self,x,y):
        self.guard()
        if self.view is None:
            raise RuntimeError("尚未定位游戏画面")
        pt=self.view.point(self.rect,x,y)
        self.w.USER32.SetCursorPos(*pt)
        return pt

    def input(self, x, y, delta=0):
        import ctypes as ct
        from ctypes import wintypes
        w=self.w
        pt=self.move(x,y)
        self.stop.wait(.09)
        self.guard()
        p=wintypes.POINT()
        if not w.USER32.GetCursorPos(ct.byref(p)) or abs(pt[0]-p.x)+abs(pt[1]-p.y)>6:
            raise RuntimeError("鼠标已移开")
        def mouse(flag,d=0):
            w.send_input(w._Input(0,w._InputUnion(mi=w._MouseInput(0,0,d&0xffffffff,flag,0,0))))
        if delta:
            # Some clients clamp one high-delta event to one notch. Send a
            # short burst, with only one settle/registration pass per page.
            if (x,y) in ((334,760),(527,553),(964,705)):
                for i in range(abs(delta)):
                    if i:
                        self.stop.wait(.045)
                    self.guard()
                    mouse(0x0800,120 if delta>0 else -120)
            else:
                mouse(0x0800,delta*120)
        else:
            mouse(2)
            try:
                self.stop.wait(.075)
            finally:
                mouse(4)

    def _dismiss_blocking_popup(self, f):
        """凌晨 4 点月卡/领奖弹窗遮挡劳作管理页时自动多点关闭，避免报 CountUnconfirmed 中断。"""
        from automation.perception.popup_guard import dismiss_daily_popups
        first = [f]
        def _grab():
            if first[0] is not None:
                img = first[0]
                first[0] = None
                return img
            return self.frame(.25)
        res = dismiss_daily_popups(
            grab_frame=_grab,
            click_norm=lambda nx, ny: self.input(int(round(nx * 2560)), int(round(ny * 1440))),
            clock=time.monotonic,
            sleep=lambda s: self.stop.wait(s),
            stop_check=self.stop.is_set,
            report=lambda msg, _d: self.report("RUNNING", 1, msg),
            ocr=self.reader.engine,
        )
        return self.frame(.45) if res.dismissed else None

    def verify(self,f):
        count=self.reader.count(f)
        if count is None:
            recovered = self._dismiss_blocking_popup(f)
            if recovered is not None:
                f = recovered
                count = self.reader.count(f)
        if count is None:
            current=self.reader.title(f) or "未识别"
            raise CountUnconfirmed(
                f"没有读到劳作管理人数（当前界面：{current}）。"
                "请先回到家园中枢并打开奇波管理后重试"
            )
        if self.expected is not None and count!=self.expected:
            raise CountUnconfirmed(f"劳作管理人数校验失败（预期 {self.expected}，读到 {count}）")
        return count

    def transition(self, change):
        a,b=self.expected
        recent=[]
        for attempt in range(10):
            f=self.frame(.24 if attempt<4 else .4)
            value=self.reader.count(f)
            recent.append(value)
            if value==(a+change,b):
                self.expected=value
                return f
            # A delayed update can skip an intermediate count during withdrawal.
            # Never infer a successful addition, or accept a changed capacity.
            if (change==-1 and value and value[1]==b and 0<=value[0]<a
                    and recent[-2:]==[value,value] and (value[0] or not minus_buttons(f))):
                self.expected=value
                return f
            if attempt==4 and change==-1 and hasattr(self,"report"):
                self.report("RUNNING",1,f"正在复核撤回人数，上次确认 {a}/{b}")
        if change==-1 and recent[-3:]==[self.expected]*3:
            raise CountUnchanged(f"撤回后人数仍为 {a}/{b}")
        raise CountUnconfirmed(f"人数未确认，预期 {a+change}/{b}，最近读数 {recent[-3:]}")

    def enter(self):
        f=self.frame(.5)
        # 若用户启动时已在「劳作管理」页，直接核对人数继续
        if self.reader.count(f) is not None:
            self.expected=self.verify(f)
            if self.expected[1]<len(self.slots):
                raise RuntimeError(f"小屋总容量不足 {len(self.slots)}")
            return f
        # 若停在「建筑管理」页，先点右上角返回「家园中枢」
        if "建筑管理" in (self.reader.title(f) or ""):
            self.report("RUNNING",0,"当前在建筑管理，先返回家园中枢")
            self.input(2490,60)
            f=self.frame(1.5)
        def find_entry(img):
            hit=self.reader.find_text(img,"奇波管理",(2100,1180,460,260))
            if hit is None:
                # UI 改版时入口可能不在右下角，退回全屏查找一次。
                hit=self.reader.find_text(img,"奇波管理",(0,0,2560,1440))
            return hit
        # 用「奇波管理」入口本身判断是否已在家园中枢，避免只靠左上角标题 OCR。
        entry=find_entry(f)
        if entry is None:
            # 允许从 Esc 主菜单直接启动：先点底部「家园中枢」，再等入口出现。
            for attempt in range(2):
                nav=self.reader.find_text(f,"家园中枢",(0,1230,2560,210))
                if nav is None:
                    break
                if attempt==0:
                    self.report("RUNNING",0,"从主菜单进入家园中枢")
                self.input(int(nav["x"]+nav["w"]/2), max(0,int(nav["y"]-32)))
                f=self.frame(1.0)
                for _ in range(15):
                    entry=find_entry(f)
                    if entry is not None:
                        break
                    f=self.frame(.3)
                if entry is not None:
                    break
        if entry is None:
            raise RuntimeError(
                f"当前不在家园中枢（当前界面：{self.reader.title(f) or '未识别'}），"
                "或找不到「奇波管理」入口。请先回到游戏主界面或手动打开家园中枢再启动"
            )
        self.input(int(entry["x"]+entry["w"]/2), max(0,int(entry["y"]-32)))
        f=self.frame(1.5)
        # 承认页面加载时间：最多再等约 3 秒，超时给出可读的当前界面。
        for _ in range(10):
            if self.reader.count(f) is not None:
                break
            f=self.frame(.3)
        if self.reader.count(f) is None:
            raise RuntimeError(
                f"未进入「劳作管理」（当前界面：{self.reader.title(f) or '未识别'}）。"
                "请从家园中枢进入奇波管理后重试"
            )
        self.expected=self.verify(f)
        if self.expected[1]<len(self.slots):
            raise RuntimeError(f"小屋总容量不足 {len(self.slots)}")
        return f

    def withdraw_one(self,x,y):
        a,b=self.expected
        for attempt in range(3):
            if attempt:
                f=self.frame(.25)
                if self.reader.count(f)==(a-1,b):
                    self.expected=(a-1,b)
                    return f
                self.verify(f)
                if not any(abs(px-x)<5 and abs(py-y)<5 for px,py in minus_buttons(f)):
                    raise RuntimeError(f"撤回按钮已变化但人数仍为 {a}/{b}，停止重试")
                self.report("RUNNING",1,f"人数仍为 {a}/{b}，重试撤回 {attempt}/2")
                self.move(x,y)
                self.stop.wait(.22)
            self.input(x,y)
            # Keep the cursor over the button until the game consumes mouse-up.
            self.stop.wait(.22)
            self.move(2010,410)
            try:
                return self.transition(-1)
            except CountUnchanged:
                if attempt==2:
                    raise RuntimeError(f"重复确认后仍为 {a}/{b}，减号未生效，未开始选人")

    def clear(self,f):
        # Empty slots stay in place. Sweep the right-hand list, never the roster.
        direction=-1
        unchanged=turns=scrolls=0
        while True:
            self.verify(f)
            remaining,capacity=self.expected
            points=minus_buttons(f)
            if not remaining:
                if points:
                    raise RuntimeError("人数显示 0 但仍有撤回按钮，停止并保留现场")
                return
            if not points:
                if scrolls>=40 or turns>=3:
                    raise RuntimeError(f"已上下查找，仍有 {remaining}/{capacity} 只未找到减号，未进入选人")
                if scrolls%4==0:
                    self.report("RUNNING",1,f"还剩 {remaining}/{capacity}，正在翻动右侧手册寻找减号")
                self.input(2010,760,direction*2)
                after=self.frame(.55)
                self.verify(after)
                old=f[435:1178,1720:2310]
                new=after[435:1178,1720:2310]
                unchanged=unchanged+1 if cv2.absdiff(old,new).mean()<1.2 else 0
                if unchanged>=2:
                    direction=-direction
                    turns+=1
                    unchanged=0
                scrolls+=1
                f=after
                continue
            x,y=min(points,key=lambda p:(p[1],p[0]))
            f=self.withdraw_one(x,y)
            scrolls=turns=unchanged=0
            self.report("RUNNING",1,f"撤回原派驻，剩余 {self.expected[0]}/{capacity}")

    def _is_filter_open(self, f) -> bool:
        st = filter_state(f)
        if st is None:
            return False
        if "筛选" in (self.reader.texts(f, [(295, 330, 195, 62)])[0] or ""):
            return True
        if self.reader.find_text(f, "筛选", (200, 260, 420, 180)) is not None:
            return True
        if self.reader.find_text(f, "重置", (1300, 1080, 420, 160)) is not None:
            return True
        return False

    def select(self,job):
        cur_f = self.frame()
        if not self._is_filter_open(cur_f):
            self.verify(cur_f)
        # 1. 打开工种筛选弹窗（最多重试 3 次，每次轮询等待动画稳定，避免偶发未响应）
        f = cur_f
        opened = self._is_filter_open(f)
        for attempt in range(3):
            if opened:
                break
            btn_pt = (777, 1363)
            if attempt >= 1:
                hit = self.reader.find_text(f, "筛选", (620, 1290, 320, 140))
                if hit is not None:
                    btn_pt = (int(hit["x"] + hit["w"] / 2), int(hit["y"] + hit["h"] / 2))
            self.input(*btn_pt)
            for wait_s in (0.45, 0.30, 0.30, 0.30):
                f = self.frame(wait_s)
                if self._is_filter_open(f):
                    opened = True
                    break
        if not opened:
            raise RuntimeError("未进入工种筛选（已重试 3 次，请确认当前在劳作管理且筛选按钮未被遮挡）")

        # 2. 仅当当前已有勾选项时点击重置（最多重试 2 次）
        if filter_state(f) != set():
            reset_ok = False
            for _ in range(2):
                self.input(1512, 1165)
                for wait_s in (0.30, 0.25, 0.25):
                    f = self.frame(wait_s)
                    if filter_state(f) == set():
                        reset_ok = True
                        break
                if reset_ok:
                    break
            if not reset_ok:
                raise RuntimeError("筛选未重置")

        # 3. 勾选目标工种（支持 OCR 自动定位对应勾选框并吸附到 9 个标准框坐标，避免新工种如「锻造」坐标错位）
        picked_ok = False
        target_pt = FILTER.get(job)
        # 对锻造或未命中固定坐标的工种，优先 OCR 查找文字并吸附到最近的勾选框
        if target_pt is None or job == "锻造":
            hit = self.reader.find_text(f, job, (780, 450, 1120, 490), min_score=0.50)
            if hit is not None:
                hx = float(hit["x"]) + float(hit["w"]) * 0.5
                hy = float(hit["y"]) + float(hit["h"]) * 0.5
                target_pt = min(FILTER_BOXES, key=lambda pt: abs(pt[0] - hx) * 0.6 + abs(pt[1] - hy))
        if target_pt is None:
            raise RuntimeError("未找到筛选工种：" + job)
        for attempt in range(3):
            click_pt = target_pt
            expected_pt = target_pt
            if attempt >= 1:
                hit = self.reader.find_text(f, job, (780, 450, 1120, 490), min_score=0.48)
                if hit is not None:
                    hx = float(hit["x"]) + float(hit["w"]) * 0.5
                    hy = float(hit["y"]) + float(hit["h"]) * 0.5
                    expected_pt = min(FILTER_BOXES, key=lambda pt: abs(pt[0] - hx) * 0.6 + abs(pt[1] - hy))
                    click_pt = expected_pt if attempt == 1 else (int(round(hx)), int(round(hy)))
            self.input(*click_pt)
            for wait_s in (0.30, 0.25, 0.25):
                f = self.frame(wait_s)
                if filter_state(f) == {expected_pt}:
                    picked_ok = True
                    break
            if picked_ok:
                break
        if not picked_ok:
            raise RuntimeError("工种选择校验失败：" + job)

        # 4. 点击确认并等待弹窗关闭回到劳作管理
        self.input(1910, 1168)
        f = self.frame(.55)
        for _ in range(6):
            if filter_state(f) is None and self.reader.count(f) is not None:
                break
            f = self.frame(.25)
        self.verify(f)
        # Re-selecting a filter can restore its previous scroll position.
        # Keep the cursor inside the grid until the game consumes the wheel.
        for _ in range(100):
            self.input(334,750,8)
            after = self.settled()
            diff = cv2.absdiff(f[195:1230,35:795],after[195:1230,35:795])
            if diff.mean() < 6:
                # A client that ignores the wheel may also retain a previous offset.
                self.drag_grid(up=False)
                top = self.settled()
                if not shifted(top, after):
                    return top
                after = top
            f = after
        raise RuntimeError("无法确认列表已回到顶部")

    def settled(self):
        self.stop.wait(.18)
        self.move(875,1090)
        prior = self.frame(.15)
        for _ in range(8):
            current = self.frame(.12)
            diff = cv2.absdiff(current[195:1230,35:795],prior[195:1230,35:795])
            if diff.mean() < 6:
                self.verify(current)
                return current
            prior = current
        raise RuntimeError("奇波列表仍在滑动，请停止手动操作后重试")

    def drag_grid(self, up=True):
        # Drag vertically in the gap between columns, never on a card or minus.
        w = self.w
        start,delta = (1020,-20) if up else (530,20)
        self.move(238,start)
        self.stop.wait(.12)
        self.guard()
        def button(flag):
            w.send_input(w._Input(0,w._InputUnion(mi=w._MouseInput(0,0,0,flag,0,0))))
        button(2)
        try:
            for step in range(1,21):
                self.move(238,start+delta*step)
                self.stop.wait(.025)
            self.stop.wait(.18)
        finally:
            button(4)

    def advance(self, before, offset, next_row):
        ticks=getattr(self,"pet_ticks",6)
        for x,y in ((334,760),(527,553),(None,None)):
            if x is None:
                self.drag_grid()
            else:
                self.input(x,y,-ticks)
            after = self.settled()
            try:
                dy = shifted(before,after)
                if dy>828:
                    raise RuntimeError("滚动过快")
            except RuntimeError:
                if x is None or ticks<=1:
                    raise
                # Recover overlap on clients with high wheel sensitivity.
                self.input(x,y,ticks//2)
                after=self.settled()
                ticks-=ticks//2
                dy=shifted(before,after)
            if dy:
                if dy>828:
                    raise RuntimeError("列表滚动过快，未能确认相邻行")
                if x is not None:
                    self.pet_ticks=max(1,min(10,ticks+2,round(770*ticks/dy)))
                return dy
        if more_rows(after,offset,next_row):
            raise RuntimeError("下方还有奇波但列表未滚动，本次扫描不完整，停止派驻")
        return 0

    def pages(self,job):
        self.select(job)
        offset = next_row = page = 0
        while next_row < 2000:
            yield page,offset,next_row
            next_row = int((LAST_Y+offset-FIRST_Y)//STEP)+1
            self.move(875,1090)
            before=self.frame(.19)
            self.verify(before)
            dy=self.advance(before,offset,next_row)
            if not dy:
                self.report("RUNNING",2,f"{job} · 已到底，检查至第 {next_row} 行")
                return
            offset+=dy
            page+=1
            self.report("RUNNING",2,f"{job} · 已下滑 {dy} 像素，继续第 {next_row+1} 行")
        raise RuntimeError("列表超出扫描行数限制")

    def hover(self,job,x,y):
        self.move(x,y)
        f=self.frame(.35)
        pet=self.reader.detail(f,job)
        if not pet or ((job=="照料" or job in PIONEER) and job not in pet.talents):
            f=self.frame(.21)
            second=self.reader.detail(f,job)
            if second is not None and (not pet or second.name == pet.name):
                pet=second
        return pet,f

    def _record_miss(self,job,row,x,y,f):
        """把漏识原因与前几张现场帧写入诊断，便于定位「累计记录 0 只」。"""
        reason=getattr(self.reader,"last_detail_miss","") or "fast_and_lines_none"
        sink=getattr(self,"miss_log",None)
        if sink is None:
            return
        per_job=[m for m in sink if m.get("job")==job]
        if len(per_job)>=40:
            return
        item={"job":job,"row":row,"x":x,"y":y,"reason":str(reason)[:400]}
        shot_dir=getattr(self,"miss_dir",None)
        if shot_dir is not None and len(per_job)<4 and f is not None:
            try:
                shot_dir.mkdir(parents=True,exist_ok=True)
                p=shot_dir/f"{job}_r{row}_x{x}.jpg"
                cv2.imencode(".jpg",f,[cv2.IMWRITE_JPEG_QUALITY,88])[1].tofile(str(p))
                item["frame"]=str(p)
            except Exception as exc:
                item["frame_error"]=str(exc)
        sink.append(item)
        persist=getattr(self,"persist",None)
        if persist is not None and len(per_job)<6:
            persist()

    def scan(self,job,data=None,resume=(),on_progress=None):
        cached={(r["row"],r["x"]):r for r in resume}
        shortlist = Shortlist(data,job,self.slots) if data else None
        results=[]
        misses=0
        for page,offset,row in self.pages(job):
            while (y:=round(FIRST_Y+row*STEP-offset))<=LAST_Y:
                row_items = []
                for x in COLUMNS:
                    if (row,x) in cached:
                        rec = cached[row, x]
                        results.append(rec)
                        if shortlist is not None and rec.get("pet") is not None:
                            shortlist.add(rec["pet"])
                        continue
                    pet,f=self.hover(job,x,y)
                    if not pet:
                        # 空格或单张漏识不再销毁 Top-K 剪枝堆栈，避免被迫全表扫完
                        misses+=1
                        self._record_miss(job,row,x,y,f)
                        if misses == 1 and not results and getattr(self.reader, "last_detail_miss", ""):
                            self.report("RUNNING", 2, f"{job} · 详情首卡未识别（{self.reader.last_detail_miss}）")
                        continue
                    results.append(dict(pet=pet,row=row,x=x))
                    sk, sv = pet.talents.get(job, ("", 0))
                    row_items.append(f"{pet.name}{pet.scores.get(job, 0)}({_skill_display(sk, float(sv or 0))})")
                    if shortlist is not None:
                        if shortlist.add(pet):
                            if on_progress is not None:
                                on_progress(results)
                            if not hasattr(self,"bounds"):
                                self.bounds={}
                            for role in shortlist.roles:
                                self.bounds[job,role]=shortlist.ceiling[role,shortlist.previous]
                            note=""
                            if shortlist.best:
                                floor=shortlist.best[-1]-1000000
                                limit=self.bounds[job,shortlist.roles[0]]-1000000
                                note=f" · 栈底效率 {floor:.3f}× ≥ 剩余最高可能 {limit:.3f}×"
                            self.report("RUNNING",2,
                                f"{job} · 已扫 {len(results)} 只，{len(shortlist.roles)} 个最优名额已锁满，跳过后续{note}")
                            return results,misses
                        if shortlist.fallback:
                            self.report("RUNNING",2,f"{job} · {shortlist.fallback}，继续完整扫描")
                            shortlist = None
                if on_progress is not None and results:
                    on_progress(results)
                if row_items:
                    stack_note = ""
                    if shortlist is not None:
                        if shortlist.best and len(shortlist.best) >= len(shortlist.roles):
                            fl = shortlist.best[-1] - 1000000
                            cl = shortlist.ceiling[shortlist.roles[0], shortlist.previous] - 1000000
                            stack_note = f" | Top-{len(shortlist.roles)} 栈底 {fl:.3f}× / 当前上限 {cl:.3f}×"
                        elif shortlist.candidates and shortlist.previous is not None:
                            stack_note = f" | 需 {len(shortlist.roles)} 名额，当前已扫 {len(shortlist.candidates)} 只（当前分 {shortlist.previous}，满额即自动锁定跳过）"
                    self.report("RUNNING", 2, f"{job} · 第 {row+1} 行：{'、'.join(row_items)}{stack_note}")
                row+=1
            self.report("RUNNING",2,f"{job} · 第 {page+1} 屏完成，已扫至第 {row} 行，累计记录 {len(results)} 只")
        return results,misses

    def apply(self,job,targets):
        pending=list(targets)
        for page,offset,row in self.pages(job):
            for rec in list(pending):
                y=round(FIRST_Y+rec["row"]*STEP-offset)
                if y>LAST_Y:
                    continue
                if y<225:
                    raise RuntimeError("重定位时列表偏移")
                x=rec["x"]
                pet,f=self.hover(job,x,y)
                self.verify(f)
                if not pet or pet.key()!=rec["pet"].key() or pet.talents.get(job)!=rec["pet"].talents.get(job):
                    raise RuntimeError(f"{job} 的 {rec['pet'].name} 详情已变化，停止以免误选")
                # Selected cards carry a cream minus badge near their top left.
                # Refuse to toggle an already-used multi-job individual.
                badge = f[y-87:y-39,x-102:x-53]
                gray = cv2.cvtColor(badge,cv2.COLOR_BGR2GRAY)
                for line in range(10, gray.shape[0]-10):
                    if (gray[line,16:32].mean()<105 and gray[line-8,16:32].mean()>210
                            and gray[line+8,16:32].mean()>210):
                        raise RuntimeError(f"{pet.name} 已有派驻标记，停止以免重复")
                self.input(x,y)
                self.transition(1)
                pending.remove(rec)
                self.report("RUNNING",4,f"已派驻 {self.expected[0]} · "+summary(rec))
            if not pending:
                return
        raise RuntimeError(f"{job} 未重新找到全部目标")


def clear_verified(s,f):
    # Only resume withdrawal on a fresh labor screen. Never replay a stale click.
    for recovery in range(4):
        try:
            s.clear(f)
            return s.verify(s.frame(.5))
        except (FocusLost,CountUnconfirmed) as exc:
            if recovery==3:
                raise
            a,b=s.expected
            s.report("RUNNING",1,f"暂停撤回，等待劳作管理恢复（上次 {a}/{b}）")
            previous=None
            for _ in range(45):
                try:
                    fresh=s.frame(.3)
                except FocusLost:
                    s.stop.wait(.35)
                    previous=None
                    continue
                current=s.reader.count(fresh)
                if current and current==previous and current[1]==b and 0<=current[0]<=a:
                    if current[0]==0 and minus_buttons(fresh):
                        continue
                    s.expected=current
                    f=fresh
                    s.report("RUNNING",1,f"已重新核对，继续撤回剩余 {current[0]} 只")
                    break
                previous=current
            else:
                raise RuntimeError(f"未恢复到原劳作管理页，最后确认 {a}/{b}，{exc}") from exc


def prepare(s,preview,log,save):
    from homestead_buildings import discover
    if not preview:
        s.slots=[]
        f=s.enter()
        log["initial"]=s.expected
        save()
        try:
            count=clear_verified(s,f)
        except RuntimeError as exc:
            log.update(last_count=s.expected,withdraw_error=str(exc))
            save()
            raise
        if count[0]!=0:
            raise RuntimeError("小屋未清空，停止扫描")
        log["cleared"]=count
        save()
        s.report("RUNNING",1,f"小屋已清空 0/{count[1]}，开始盘点建筑")
    s.slots,places=discover(s)
    log.update(slots=s.slots, buildings=places, precise=[])
    save()
    s.enter()
    log.setdefault("initial",s.expected)
    save()


def run(hwnd,catalog,diag,stop,report,preview,fast=True):
    from resource_updater import ContinuousWindowCapture, USER32, _proc_name, GAME_EXES
    if not hwnd or _proc_name(hwnd) not in GAME_EXES:
        raise RuntimeError("请先绑定蓝色星原游戏窗口")
    cv2.setNumThreads(2)
    data=json.loads(catalog.read_text(encoding="utf-8-sig"))
    report("PREFLIGHT",0,"加载家园工种表与本地 OCR")
    reader=Reader(data)
    diag.mkdir(exist_ok=True,parents=True)
    path=diag/("homestead-"+str(time.time_ns())+".json")
    log={"fast":fast,"preview":preview,"records":{},"plan":[],"events":[],"misses":[]}
    def save():
        path.write_text(json.dumps(log,ensure_ascii=False,indent=2,default=asdict),encoding="utf8")
    _raw_report=report
    def report(state,step,msg="",*a,**k):
        # 任务日志只在前端内存里，同步留一份到诊断 JSON，事后可复盘。
        log["events"].append(f"{time.strftime('%H:%M:%S')} {state} {msg}")
        if len(log["events"])>600:
            del log["events"][:100]
        return _raw_report(state,step,msg,*a,**k)
    save()
    USER32.SetForegroundWindow(hwnd)
    try:
        with ContinuousWindowCapture(hwnd) as cap:
            s=Session(hwnd,cap,reader,stop,report)
            s.audit=log.setdefault("station_checks",[])
            s.trace=log.setdefault("station_events",[])
            s.persist=save
            s.miss_log=log["misses"]
            s.miss_dir=diag/(path.stem+"_miss")
            prepare(s,preview,log,save)
            from homestead_buildings import place
            places=log["buildings"]
            jobs=[j for j in JOBS if any(job==j for job,_ in s.slots)]
            misses=0
            for job in jobs:
                def _persist_job(partial, _j=job):
                    log["records"][_j] = partial
                    save()
                records,skipped=s.scan(job,data if fast else None,on_progress=_persist_job)
                misses+=skipped
                log["records"][job]=records
                save()
            while getattr(s,"bounds",None):
                needed=plan(data,log["records"],s.slots,s.bounds)
                if not needed:
                    break
                for job in sorted(needed):
                    report("RUNNING",2,f"{job} · 跨工种冲突影响最优分配，从上次停止处补扫")
                    records,_=s.scan(job,resume=log["records"][job])
                    log["records"][job]=records
                    s.bounds={key:v for key,v in s.bounds.items() if key[0]!=job}
                    save()
            chosen=plan(data,log["records"],s.slots)
            care=[r for r in chosen if r["job"]=="照料"]
            if care:
                log["care"]={role:[r["pet"].name if r["pet"] else None
                                    for r in care if r["role"]==role]
                             for role in ("牧场","投食点","孵化")}
                report("RUNNING",3,"照料选人 · "+" · ".join(
                    f"{role} {sum(bool(v) for v in names)}/{len(names)}"
                    for role,names in log["care"].items() if names))
            log["plan"]=chosen
            save()
            for item in chosen:
                report("RUNNING",3,summary(item))
            ready=[r for r in chosen if r["pet"]]
            if not preview:
                for job in jobs:
                    targets=[r for r in ready if r["job"]==job]
                    if targets:
                        s.apply(job,targets)
                s.verify(s.frame())
                if ready:
                    try:
                        for role in place(s,places,ready):
                            log["precise"].append(role)
                            save()
                    except RuntimeError as exc:
                        log["station_error"]=str(exc)
                        save()
                        raise
            result="已选出最优方案（尚未改动当前派驻）" if preview else "精确派驻完成"
            from collections import Counter
            missing=Counter(r["role"] for r in chosen if not r["pet"])
            if not preview:
                missing+=Counter(r["role"] for r in ready)-Counter(log["precise"])
                result=f"已入屋 {len(ready)} 只 · 精确派驻 {len(log['precise'])} 只"
            absent="、".join(missing.elements())
            if absent:
                result+=f" · 缺 {absent}"
            _write_latest_plan(diag, chosen, s.slots, places, fast=fast, applied=not preview, diag_file=path.name)
            if preview:
                report(
                    "DONE",
                    4,
                    f"已选出 {len(ready)}/{len(chosen)} 只最优奇波（未改动当前派驻），请核对清单后决定是否一键派入"
                    + (f" · 缺 {absent}" if absent else ""),
                )
            else:
                report(
                    "DONE" if not absent else "ERROR",
                    4,
                    f"{result} · {len(chosen)-sum(missing.values())}/{len(chosen)} · 空格或未识别 {misses} · 记录 {path.name}",
                )
    except Exception as exc:
        log["error"]=str(exc)
        save()
        raise


def _skill_display(skill: str, pct: float) -> str:
    if not skill:
        return "无专属技能"
    lv = skill_level(skill, pct)
    prefix = f"{lv}级 · " if lv > 0 else ""
    if skill == "促进孵化" and pct > 50:
        return f"{prefix}{skill} -{pct:g}秒"
    if pct:
        return f"{prefix}{skill} {pct:g}%"
    return f"{prefix}{skill}"


def _write_latest_plan(diag, chosen, slots, places, *, fast: bool, applied: bool, diag_file: str) -> None:
    from datetime import datetime

    items = []
    for idx, item in enumerate(chosen, start=1):
        pet = item.get("pet")
        job = str(item.get("job") or "")
        role = str(item.get("role") or job)
        label = job if role == job else f"{job}·{role}"
        if pet is None:
            items.append({
                "index": idx,
                "job": job,
                "role": role,
                "label": label,
                "missing": True,
                "name": "",
                "level": 0,
                "score": 0,
                "skillName": "",
                "skillValue": 0,
                "skillText": "缺符合条件的个体",
                "rate": 0.0,
                "size": "",
            })
            continue
        skill, pct = pet.talents.get(job, ("", 0))
        score_val = int(pet.scores.get(job, 0))
        items.append({
            "index": idx,
            "job": job,
            "role": role,
            "label": label,
            "missing": False,
            "name": pet.name,
            "level": int(pet.level),
            "score": score_val,
            "skillName": skill,
            "skillValue": float(pct or 0),
            "skillText": _skill_display(skill, float(pct or 0)),
            "rate": round(float(item.get("rate") or 0.0), 3),
            "size": str(pet.size or ""),
            "scores": {str(k): int(v) for k, v in pet.scores.items()},
            "talents": {str(k): [str(v[0]), float(v[1])] for k, v in pet.talents.items()},
        })

    payload = {
        "generatedAt": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "fast": bool(fast),
        "applied": bool(applied),
        "totalSlots": len(chosen),
        "selectedCount": sum(1 for x in items if not x["missing"]),
        "diagFile": diag_file,
        "slots": slots,
        "buildings": places,
        "items": items,
    }
    latest_path = diag / "homestead_latest_plan.json"
    latest_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def _match_saved_target(pet: Pet, job: str, targets: list[dict]) -> dict | None:
    """优先按 (品种, 等级, 评分, 技能) 精确匹配已选奇波；其次放宽到 (品种, 等级, 评分)。"""
    p_score = int(pet.scores.get(job, 0))
    p_skill, p_val = pet.talents.get(job, ("", 0))
    for t in targets:
        if (
            pet.name == t["name"]
            and int(pet.level) == int(t["level"])
            and p_score == int(t["score"])
            and str(p_skill) == str(t.get("skillName") or "")
            and abs(float(p_val or 0) - float(t.get("skillValue") or 0)) < 0.01
        ):
            return t
    for t in targets:
        if pet.name == t["name"] and int(pet.level) == int(t["level"]) and p_score == int(t["score"]):
            return t
    return None


def _apply_targets_by_scan(s: Session, job: str, targets: list[dict]) -> list[dict]:
    """清空小屋后按工种扫描列表，直接定位并派入用户已确认的奇波清单。"""
    pending = list(targets)
    applied_records: list[dict] = []
    for _page, offset, row in s.pages(job):
        while (y := round(FIRST_Y + row * STEP - offset)) <= LAST_Y:
            for x in COLUMNS:
                if not pending:
                    return applied_records
                pet, f = s.hover(job, x, y)
                if not pet:
                    continue
                matched = _match_saved_target(pet, job, pending)
                if matched is None:
                    continue
                s.verify(f)
                # 若该奇波已被勾选（左上角有减号），跳过避免误撤回
                badge = f[y - 87 : y - 39, x - 102 : x - 53]
                gray = cv2.cvtColor(badge, cv2.COLOR_BGR2GRAY)
                already_used = False
                for line in range(10, gray.shape[0] - 10):
                    if (
                        gray[line, 16:32].mean() < 105
                        and gray[line - 8, 16:32].mean() > 210
                        and gray[line + 8, 16:32].mean() > 210
                    ):
                        already_used = True
                        break
                if already_used:
                    continue
                s.input(x, y)
                s.transition(1)
                pending.remove(matched)
                rec = {"job": job, "role": matched["role"], "pet": pet, "rate": matched.get("rate", 0.0)}
                applied_records.append(rec)
                s.report("RUNNING", 3, f"已派入 {s.expected[0]} · {summary(rec)}")
            row += 1
        if not pending:
            return applied_records
    return applied_records


def apply_saved(hwnd, catalog, diag, stop, report):
    """按用户已确认的 homestead_latest_plan.json 执行一键派入：
    进入劳作管理 -> 全部撤回原有奇波至 0/N -> 按工种将已选最优奇波全部加入右侧劳作管理手册 -> 结束。
    """
    from resource_updater import ContinuousWindowCapture, USER32, _proc_name, GAME_EXES

    if not hwnd or _proc_name(hwnd) not in GAME_EXES:
        raise RuntimeError("请先绑定蓝色星原游戏窗口")
    latest_path = diag / "homestead_latest_plan.json"
    if not latest_path.is_file():
        raise RuntimeError("还没有已选出的派驻方案，请先点击「扫描并选出最优奇波」")
    saved = json.loads(latest_path.read_text(encoding="utf-8-sig"))
    items = [it for it in (saved.get("items") or []) if not it.get("missing") and it.get("name")]
    if not items:
        raise RuntimeError("已选方案里没有可派入的奇波，请先重新扫描选出")

    cv2.setNumThreads(2)
    data = json.loads(catalog.read_text(encoding="utf-8-sig"))
    report("PREFLIGHT", 0, f"读取已选方案（共 {len(items)} 只），准备清空原派驻并全部派入劳作管理手册")
    reader = Reader(data)
    diag.mkdir(exist_ok=True, parents=True)
    path = diag / ("homestead-apply-" + str(time.time_ns()) + ".json")
    log = {"mode": "apply_saved", "source": saved.get("diagFile"), "applied": [], "events": []}

    def save():
        path.write_text(json.dumps(log, ensure_ascii=False, indent=2, default=asdict), encoding="utf8")

    _raw_report = report
    def report(state, step, msg="", *a, **k):
        log["events"].append(f"{time.strftime('%H:%M:%S')} {state} {msg}")
        if len(log["events"]) > 600:
            del log["events"][:100]
        return _raw_report(state, step, msg, *a, **k)

    save()
    USER32.SetForegroundWindow(hwnd)
    try:
        with ContinuousWindowCapture(hwnd) as cap:
            s = Session(hwnd, cap, reader, stop, report)
            s.slots = []
            s.persist = save
            f = s.enter()
            log["initial"] = s.expected
            save()
            try:
                count = clear_verified(s, f)
            except RuntimeError as exc:
                log.update(last_count=s.expected, withdraw_error=str(exc))
                save()
                raise
            if count[0] != 0:
                raise RuntimeError(f"劳作管理手册未完全清空（当前 {count[0]}/{count[1]}），停止派入")
            log["cleared"] = count
            save()
            report("RUNNING", 1, f"已全部撤回清空 0/{count[1]}，开始将 {len(items)} 只最优奇波加入劳作管理手册")

            jobs = [j for j in JOBS if any(it["job"] == j for it in items)]
            ready: list[dict] = []
            for job in jobs:
                targets = [it for it in items if it["job"] == job]
                report("RUNNING", 2, f"{job} · 正在查找并加入已选的 {len(targets)} 只奇波")
                got = _apply_targets_by_scan(s, job, targets)
                ready.extend(got)
                log["applied"].extend(got)
                save()
            final_count = s.verify(s.frame())
            log["final_count"] = final_count
            save()

            saved["applied"] = True
            latest_path.write_text(json.dumps(saved, ensure_ascii=False, indent=2), encoding="utf-8")
            not_found = len(items) - len(ready)
            msg = f"一键派入完成：已全部撤回并派入 {len(ready)}/{len(items)} 只最优奇波至劳作管理手册（当前 {final_count[0]}/{final_count[1]}）"
            if not_found > 0:
                msg += f"（有 {not_found} 只未在列表复找到，建议重新选出）"
            report("DONE" if not_found == 0 else "ERROR", 4, msg)
    except Exception as exc:
        log["error"] = str(exc)
        save()
        raise
