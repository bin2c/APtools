"""Bounded OCR recovery. Coordinates always refer to the original crop."""
import re
import subprocess
import unicodedata

import cv2
import numpy as np


def stamina_value(text, maximum=300):
    text = unicodedata.normalize("NFKC", text or "").replace("\\", "/")
    digits = str.maketrans("OoIl", "0011")
    hits = set()
    for a, b in re.findall(r"(?<![0-9A-Za-z])([0-9OoIl]{1,3})\s*[/|]\s*([0-9OoIl]{3})(?![0-9A-Za-z])", text):
        if int(b.translate(digits)) == maximum:
            hits.add(int(a.translate(digits)))
    return hits.pop() if len(hits) == 1 else None


def enhance(image):
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    lo, hi = np.percentile(gray, (2, 98))
    if hi - lo >= 15:
        gray = np.clip((gray.astype(np.float32) - lo) * (255 / (hi - lo)), 0, 255).astype(np.uint8)
    if gray.mean() < 110:
        gray = 255 - gray
    return cv2.cvtColor(gray, cv2.COLOR_GRAY2BGR)


def rapid_lines(engine, image):
    rows, _ = engine(np.ascontiguousarray(image))
    lines = []
    for box, text, score in rows or []:
        if not text.strip() or not 0 <= float(score) <= 1:
            continue
        xs, ys = zip(*box)
        lines.append(dict(text=text.strip(), score=float(score), x=float(min(xs)),
                          y=float(min(ys)), w=float(max(xs)-min(xs)), h=float(max(ys)-min(ys))))
    return lines


def read_crop(image, scale, detect, *, retry=True):
    if image is None or not image.size or min(image.shape[:2]) < 2:
        return []
    h, w = image.shape[:2]
    if not np.isfinite(scale) or scale <= 0:
        raise ValueError("OCR 缩放比例无效")
    small = h <= 180 and w <= 1400
    if small:
        scale = max(scale, min(3, 48 / h))
    scale = min(scale, 4096 / max(w, h))

    def run(src, factor):
        width, height = max(2, round(w * factor)), max(2, round(h * factor))
        if (width, height) != (w, h):
            src = cv2.resize(src, (width, height), interpolation=cv2.INTER_AREA if factor < 1 else cv2.INTER_CUBIC)
        lines = detect(src)
        for line in lines:
            for box in [line, *line.get("words", [])]:
                for k, ratio in (("x", w/width), ("w", w/width), ("y", h/height), ("h", h/height)):
                    box[k] *= ratio
        return lines

    first = run(image, scale)
    # Whole tables use their own row-level recovery. Avoid retrying blank panels.
    if retry and small and (not first or (len(first) == 1 and first[0].get("score", 1) < .80)):
        if image[::2, ::2].mean(axis=2).std() >= 5:
            other = run(enhance(image), min(4096 / w, scale * 1.35))
            if other and (not first or min(x.get("score", 1) for x in other) > first[0]["score"]):
                first = other
    lines = [line for line in first if line.get("score", 1) >= .55]
    if small and 2 <= len(lines) <= 4 and all(x["text"].isdigit() for x in lines):
        ordered = sorted(lines, key=lambda x: x["x"])
        # Split glyphs from one number. Never concatenate separate columns or rows.
        for left, right in zip(ordered, ordered[1:]):
            gap = right["x"] - left["x"] - left["w"]
            dy = right["y"] + right["h"]/2 - left["y"] - left["h"]/2
            if (abs(dy) > .2 * min(left["h"], right["h"])
                    or gap < -.35 * min(left["w"], right["w"])
                    or gap > .12 * min(left["h"], right["h"])):
                return lines
        x = ordered[0]["x"]
        y = min(a["y"] for a in lines)
        return [dict(text="".join(a["text"] for a in ordered), x=x, y=y,
                     w=max(a["x"]+a["w"] for a in lines)-x,
                     h=max(a["y"]+a["h"] for a in lines)-y,
                     words=[word for a in ordered for word in a.get("words", [])],
                     **({"score": min(a["score"] for a in lines)} if all("score" in a for a in lines) else {}))]
    return lines


def batch_texts(rec, frame, boxes):
    out = [""] * len(boxes)
    crops = {}
    height, width = frame.shape[:2]
    for i, (x, y, w, h) in enumerate(boxes):
        if x < 0 or y < 0 or x+w > width or y+h > height or min(w, h) < 2:
            continue
        crops[i] = np.ascontiguousarray(frame[y:y+h, x:x+w])

    def infer(samples):
        if not samples:
            return []
        rows, _ = rec(list(samples.values()))
        if len(rows) != len(samples):
            raise RuntimeError("OCR 输出数量与裁剪框不符，已停止以避免错位")
        return rows

    retry = {}
    uncertain = {}
    for i, (text, score) in zip(crops, infer(crops)):
        if score >= .88 and text.strip():
            out[i] = text.strip()
        elif crops[i].mean(axis=2).std() >= 5:
            uncertain[i] = (text.strip(), score)
            retry[i] = enhance(crops[i])
    for i, (text, score) in zip(retry, infer(retry)):
        before, confidence = uncertain[i]
        if ((text.strip() == before and min(confidence, score) >= .62 and max(confidence, score) >= .75)
                or (not before and score >= .90)):
            out[i] = text.strip()
    return out


def close_worker(proc):
    if proc is None:
        return
    try:
        proc.communicate("__EXIT__\n", timeout=1.5)
    except (OSError, ValueError, TimeoutError, subprocess.TimeoutExpired):
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=1.5)
    finally:
        for stream in (proc.stdin, proc.stdout, proc.stderr):
            if stream is not None:
                try:
                    stream.close()
                except OSError:
                    pass
