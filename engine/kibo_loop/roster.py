"""Read the visible roster and identify species from their displayed names."""

from dataclasses import dataclass
from pathlib import Path
import re
import sys
import time

from PIL import Image, ImageChops, ImageStat
import numpy as np

from checkpoint import Checkpoint, Equipped, NAME_SIZE, RATINGS, SLOT_SAMPLE_SIZE
from loop import AfterInputTimeout, RunStopped


COLUMNS = (198, 391, 584, 777, 970)
ROW_HEIGHT = 194.3
TOP = 360
BOTTOM = 1168
SLOTS = ((1708, 737), (1949, 737), (2191, 737))
RATING_OPTIONS = {
    "F": (1232, 513), "E": (1903, 513),
    "D": (1232, 600), "C": (1903, 600),
    "B": (1232, 688), "A": (1903, 688),
    "S": (1232, 775), "SS": (1903, 775),
    "SSS": (1232, 862),
}


@dataclass
class Card:
    name: Image.Image
    x: int
    y: int
    team: int
    label_y: int = 0


def mask_from(image):
    return image.convert("L").point(lambda value: 255 if value >= 186 else 0, "1")


def same_name(first, second):
    union = ImageChops.logical_or(first, second).histogram()[255]
    if union == 0 or abs(first.histogram()[255] - second.histogram()[255]) > union * 0.33:
        return False
    return any(ImageChops.logical_xor(first, ImageChops.offset(second, x, y)).histogram()[255]
               <= union * 0.34 for x, y in ((0, 0), (1, 0), (-1, 0), (0, 1), (0, -1),
                                            (1, 1), (-1, -1), (1, -1), (-1, 1)))


def center_name(label):
    width, height = NAME_SIZE
    normalized = Image.new("1", NAME_SIZE)
    bounds = label.getbbox()
    if bounds:
        label = label.crop(bounds)
        normalized.paste(label, ((width - label.width) // 2, (height - label.height) // 2))
    return normalized


def normalize_variant(label, prefix):
    bounds = label.getbbox()
    if not bounds or prefix is None:
        return center_name(label)
    label = label.crop(bounds)
    if label.width < prefix.width + 26:
        return center_name(label)
    head = label.crop((0, 0, prefix.width, label.height))
    if same_name(center_name(head), center_name(prefix)):
        label = label.crop((prefix.width, 0, label.width, label.height))
    return center_name(label)


def label_has_text(pixels, x, bottom):
    sample = range(x - 24, x + 25, 6)
    dark_base = sum(max(pixels[px, bottom]) < 145 for px in sample)
    light_edge = sum(min(pixels[px, bottom + 4]) > 154 for px in sample)
    bright_glyph = sum(min(pixels[px, bottom - 11]) > 178 for px in sample)
    return dark_base >= 7 and light_edge >= 5 and bright_glyph >= 1


def valid_name_mask(label):
    bounds = label.getbbox()
    if bounds is None:
        return False
    left, top, right, bottom = bounds
    ink = label.histogram()[255]
    width, height = right - left, bottom - top
    if width < 14 or height < 12 or not 28 <= ink <= 0.58 * width * height:
        return False
    rows = label.crop(bounds).convert("L").tobytes()
    solid_span = b"\xff" * 24
    return all(solid_span not in rows[start:start + width] for start in range(0, len(rows), width))


def read_name(frame, pixels, x, y, prefix):
    left = right = x
    while left > x - 59 and max(pixels[left, y + 1]) < 151:
        left -= 1
    while right < x + 59 and max(pixels[right, y + 1]) < 151:
        right += 1
    if right - left < 35:
        return None
    label = mask_from(frame.crop((left + 3, y - 20, right - 3, y - 2)))
    if not valid_name_mask(label):
        return None
    start, _, end, _ = label.getbbox()
    if abs(left + 3 + (start + end) / 2 - x) > 10:
        return None
    return normalize_variant(label, prefix)


def team_at(frame, x, y, markers):
    # Rescaling the game window can move the badge a few pixels within the card.
    badges = [
        frame.crop((x - 74 + dx, y - 75 + dy, x - 51 + dx, y - 51 + dy)).convert("L")
        for dx in (0, -2, 2, -4, 4) for dy in range(-8, 9, 2)
    ]
    distances = [min(ImageStat.Stat(ImageChops.difference(badge, reference)).mean[0]
                     for badge in badges) for reference in markers]
    return 0 if min(distances, default=100) > 25 else distances.index(min(distances)) + 1


def read_roster(frame, markers, prefix=None):
    pixels = frame.load()
    scores = {y: sum(label_has_text(pixels, x, y) for x in COLUMNS)
              for y in range(TOP, BOTTOM + 1)}
    def row_positions(base):
        return [base + round(index * ROW_HEIGHT) for index in range(5)
                if base + round(index * ROW_HEIGHT) <= BOTTOM]

    base = max(range(TOP, TOP + round(ROW_HEIGHT)),
               key=lambda y: sum(max(scores.get(row + offset, 0) for offset in (-1, 0, 1))
                                 for row in row_positions(y)))
    result = []
    for row in row_positions(base):
        for x in COLUMNS:
            possible = [row + offset for offset in range(-4, 5)
                        if label_has_text(pixels, x, row + offset)]
            possible.sort(key=lambda line: sum(max(pixels[px, line]) < 150
                                                for px in range(x - 35, x + 36)), reverse=True)
            for y in possible:
                name = read_name(frame, pixels, x, y, prefix)
                if name is not None:
                    card_y = y - 72
                    result.append(Card(name, x, card_y, team_at(frame, x, card_y, markers), y))
                    break
    return result


def choose_card(cards, completed, unavailable):
    for card in cards:
        if card.team or any(same_name(card.name, name) for name in (*completed, *unavailable)):
            continue
        return card
    return None


def slot_box(slot):
    x, y = SLOTS[slot]
    return x - 31, y - 20, x + 31, y + 24


def slot_sample(frame, slot):
    return frame.crop(slot_box(slot)).convert("RGB").resize(SLOT_SAMPLE_SIZE, Image.Resampling.BOX)


def same_slot(frame, slot, saved, *, allow_lighting_change=False):
    current = slot_sample(frame, slot)
    difference = ImageChops.difference(current, saved)
    if max(ImageStat.Stat(difference).mean) <= 22:
        return True
    if not allow_lighting_change:
        return False

    for current_channel, saved_channel in zip(current.split(), saved.split()):
        differences = [actual - expected
                       for actual, expected in zip(current_channel.getdata(), saved_channel.getdata())]
        offset = sum(differences) / len(differences)
        remaining_error = sum(abs(value - offset) for value in differences) / len(differences)
        if abs(offset) > 34 or remaining_error > 22:
            return False
    return True


def slot_changed(before, after, slot):
    box = slot_box(slot)
    difference = ImageChops.difference(before.crop(box), after.crop(box)).convert("L")
    return sum(difference.histogram()[34:]) >= 235


def swap_confirmed(before, after, slot, selected, markers):
    return (team_at(before, selected.x, selected.y, markers) == 0 and
            team_at(after, selected.x, selected.y, markers) == 1 and
            (slot_changed(before, after, slot) or
             all(same_slot(after, other, slot_sample(before, other))
                 for other in range(len(SLOTS)) if other != slot)))


def option_selected(frame, point):
    x, y = point
    check = frame.crop((x - 8, y - 8, x + 9, y + 9))
    return sum(blue >= red + 23 and green >= red + 8
               for red, green, blue in check.getdata()) >= 12


class Inventory:
    def __init__(self, game, profile_directory, report, checkpoint=None, codex_targets=None, slot_range=None):
        self.game = game
        self.desktop = game.desktop
        self.report = report
        self.checkpoint = checkpoint if checkpoint is not None else Checkpoint(1)
        self._slot_range: tuple[int, int] | None = None
        self._next_range_pos: int = 1
        if slot_range is not None:
            s_pos = max(1, int(slot_range[0]))
            e_pos = max(s_pos, int(slot_range[1]))
            self._slot_range = (s_pos, e_pos)
            self._next_range_pos = s_pos
        self.markers = []
        for name in ("上半队标记.png", "下半队标记.png"):
            with Image.open(profile_directory / name) as image:
                self.markers.append(image.convert("L"))
        with Image.open(profile_directory / "星彩前缀.png") as image:
            self.prefix = image.convert("1")

        # Optional Kibo Codex unfinished-skill targeting
        self._codex_enabled = bool(codex_targets and codex_targets.get("enabled"))
        self._pending_names = {
            re.sub(r"\s+", "", str(n))
            for n in (codex_targets or {}).get("pendingNames", [])
            if str(n).strip()
        }
        self._completed_names = {
            re.sub(r"\s+", "", str(n))
            for n in (codex_targets or {}).get("completedNames", [])
            if str(n).strip()
        }
        self._remaining_casts = {
            re.sub(r"\s+", "", str(k)): max(0, int(v))
            for k, v in dict((codex_targets or {}).get("remainingCasts", {})).items()
            if str(k).strip()
        }
        self._ocr = None
        self._rapid_rec = None
        self._rapid_rec_checked = False
        self._ocr_cache: dict[bytes, str] = {}
        self._last_selected_name: str = ""
        self.equipped_names = [item.label for item in self.checkpoint.equipped]
        self._last_scan_stats: dict = {}
        self._filter_reset_done: bool = False
        self._active_rating: str | None = None

    def close(self):
        if self._ocr is not None:
            try:
                self._ocr.close()
            except Exception:
                pass
            self._ocr = None
        self._rapid_rec = None

    def _get_rapid_rec(self):
        if not self._rapid_rec_checked:
            self._rapid_rec_checked = True
            try:
                import sys
                if str(Path(__file__).resolve().parents[1]) not in sys.path:
                    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
                from region_ocr import RapidOCR  # type: ignore

                engine = RapidOCR(intra_op_num_threads=2, inter_op_num_threads=1)
                self._rapid_rec = getattr(engine, "text_recognizer", None)
            except Exception:
                self._rapid_rec = None
        return self._rapid_rec

    def _get_ocr(self):
        if self._ocr is None:
            engine_dir = str(Path(__file__).resolve().parent.parent)
            if engine_dir not in sys.path:
                sys.path.insert(0, engine_dir)
            from resource_updater import BoxOcrWorker  # type: ignore

            self._ocr = BoxOcrWorker()
        return self._ocr

    @staticmethod
    def _mask_to_tight_bgr(mask_img: Image.Image) -> np.ndarray:
        """把 1-bit 奇波名字掩膜裁紧并转成高对比白底黑字 BGR 图（供 RapidOCR 单行识别）。"""
        mask = mask_img.convert("L")
        inv = mask.point(lambda value: 0 if value > 128 else 255).convert("RGB")
        arr = np.asarray(inv)[:, :, ::-1]
        ys, xs = np.where(arr[:, :, 0] < 200)
        if ys.size > 0 and xs.size > 0:
            y0, y1 = max(0, int(ys.min()) - 3), min(arr.shape[0], int(ys.max()) + 4)
            x0, x1 = max(0, int(xs.min()) - 6), min(arr.shape[1], int(xs.max()) + 7)
            tight = arr[y0:y1, x0:x1]
        else:
            tight = arr
        return np.pad(tight, ((4, 4), (8, 8), (0, 0)), constant_values=255)

    @staticmethod
    def _card_label_bgr(frame: Image.Image, card: Card) -> np.ndarray:
        ly = card.label_y or (card.y + 72)
        x1 = max(0, card.x - 74)
        y1 = max(0, ly - 26)
        x2 = min(frame.width, card.x + 74)
        y2 = min(frame.height, ly + 4)
        crop_rgb = np.array(frame.crop((x1, y1, x2, y2)).convert("RGB"))
        return crop_rgb[:, :, ::-1].copy()

    @staticmethod
    def _clean_ocr_name(raw: str) -> str:
        cleaned = re.sub(r"[^一-龥]", "", str(raw or ""))
        for pfx in ("星彩", "异色", "闪光", "异化"):
            if cleaned.startswith(pfx) and len(cleaned) > len(pfx):
                cleaned = cleaned[len(pfx):]
                break
        return cleaned

    @staticmethod
    def _match_known_name(cleaned: str, known: set[str]) -> str:
        if not cleaned or not known:
            return ""
        if cleaned in known:
            return cleaned
        # 1) 兼容图鉴旧扫描可能带 1-2 字尾巴噪声（如「三角蜥岭屮」对应「三角蜥」）
        if len(cleaned) >= 2:
            prefix_hits = [k for k in known if k.startswith(cleaned) and len(k) <= len(cleaned) + 2]
            if len(prefix_hits) == 1:
                return prefix_hits[0]
            sub_hits = [k for k in known if cleaned.startswith(k) and len(k) >= 2 and len(cleaned) <= len(k) + 2]
            if len(sub_hits) == 1:
                return sub_hits[0]
        # 2) 等长 1 字 OCR 误识容错（>=3 字）
        if len(cleaned) >= 3:
            fuzzy = [
                k for k in known
                if len(k) == len(cleaned) and sum(a != b for a, b in zip(k, cleaned)) == 1
            ]
            if len(fuzzy) == 1:
                return fuzzy[0]
        return ""

    def _prefill_ocr_batch(self, frame: Image.Image, cards: list[Card]) -> None:
        """用 RapidOCR 单行识别一次批量识别整页卡片名字（20 张仅 ~80ms，远快于且准于 WinRT）。"""
        rec = self._get_rapid_rec()
        if rec is None or not cards:
            return
        todo = [c for c in cards if c.name.tobytes() not in self._ocr_cache]
        if not todo:
            return
        known = self._pending_names | self._completed_names
        # 先跑一轮彩色原图裁剪 + 干净二值掩膜（两者放同一 batch 里，一次推理全出）
        imgs: list[np.ndarray] = []
        for c in todo:
            imgs.append(self._card_label_bgr(frame, c))
            imgs.append(self._mask_to_tight_bgr(c.name))
        try:
            res, _ = rec(imgs)
        except Exception:
            return
        if not res or len(res) != len(imgs):
            return
        for idx, card in enumerate(todo):
            key = card.name.tobytes()
            color_raw = str(res[idx * 2][0] or "")
            mask_raw = str(res[idx * 2 + 1][0] or "")
            c_clean = self._clean_ocr_name(color_raw)
            m_clean = self._clean_ocr_name(mask_raw)
            chosen = ""
            for cand in (c_clean, m_clean):
                matched = self._match_known_name(cand, known)
                if matched:
                    chosen = matched
                    break
            if not chosen and not self._pending_names:
                chosen = c_clean or m_clean
            if chosen:
                self._ocr_cache[key] = chosen
            elif c_clean or m_clean:
                sample = c_clean or m_clean
                samples = self._last_scan_stats.setdefault("rawSamples", [])
                if len(samples) < 6 and sample not in samples:
                    samples.append(sample)

    def _ocr_card_name(self, frame, card: Card) -> str:
        key = card.name.tobytes()
        if key in self._ocr_cache:
            return self._ocr_cache[key]
        try:
            known = self._pending_names | self._completed_names
            rec = self._get_rapid_rec()
            if rec is not None:
                c_bgr = self._card_label_bgr(frame, card)
                m_bgr = self._mask_to_tight_bgr(card.name)
                try:
                    res, _ = rec([c_bgr, m_bgr])
                except Exception:
                    res = []
                last_cleaned = ""
                for item in res or []:
                    cleaned = self._clean_ocr_name(str(item[0] or ""))
                    if cleaned:
                        last_cleaned = last_cleaned or cleaned
                    matched = self._match_known_name(cleaned, known)
                    if matched:
                        self._ocr_cache[key] = matched
                        return matched
                if last_cleaned and not self._pending_names:
                    self._ocr_cache[key] = last_cleaned
                    return last_cleaned
                if last_cleaned:
                    samples = self._last_scan_stats.setdefault("rawSamples", [])
                    if len(samples) < 6 and last_cleaned not in samples:
                        samples.append(last_cleaned)
                return ""

            # 仅当本机无 RapidOCR 时才回退到 BoxOcrWorker (WinRT)
            crop_bgr = self._card_label_bgr(frame, card)
            previous = None
            last_cleaned = ""
            for scale in (2.4, 3.4):
                raw = self._get_ocr().recognize(crop_bgr, scale=scale).get("text", "")
                cleaned = self._clean_ocr_name(raw)
                if cleaned:
                    last_cleaned = cleaned
                matched = self._match_known_name(cleaned, known)
                if matched:
                    self._ocr_cache[key] = matched
                    return matched
                if cleaned and not self._pending_names and cleaned == previous:
                    self._ocr_cache[key] = cleaned
                    return cleaned
                previous = cleaned
            if last_cleaned:
                samples = self._last_scan_stats.setdefault("rawSamples", [])
                if len(samples) < 6 and last_cleaned not in samples:
                    samples.append(last_cleaned)
            return ""
        except Exception as exc:
            raise RunStopped(f"奇波名称识别失败，已暂停筛选：{exc}") from exc

    def _choose_card_with_codex(self, frame, cards, completed, unavailable):
        stats = self._last_scan_stats
        stats["cardsSeen"] = stats.get("cardsSeen", 0) + len(cards)
        if not self._codex_enabled or (not self._pending_names and not self._completed_names):
            card = choose_card(cards, completed, unavailable)
            if card is not None:
                try:
                    self._last_selected_name = self._ocr_card_name(frame, card)
                except Exception:
                    self._last_selected_name = ""
            return card

        eligible = []
        for card in cards:
            if card.team:
                stats["inTeam"] = stats.get("inTeam", 0) + 1
                continue
            if any(same_name(card.name, name) for name in (*completed, *unavailable)):
                stats["inRunDone"] = stats.get("inRunDone", 0) + 1
                continue
            eligible.append(card)
        if eligible:
            self._prefill_ocr_batch(frame, eligible)

        for card in eligible:
            cname = self._ocr_card_name(frame, card)
            if not cname:
                stats["ocrMiss"] = stats.get("ocrMiss", 0) + 1
                continue
            if cname in self._completed_names:
                stats["codexDone"] = stats.get("codexDone", 0) + 1
                samples = stats.setdefault("doneSamples", [])
                if len(samples) < 4 and cname not in samples:
                    samples.append(cname)
                continue
            if self._pending_names and cname not in self._pending_names:
                stats["notPending"] = stats.get("notPending", 0) + 1
                continue
            self._last_selected_name = cname
            return card
        return None

    def require(self, *anchors, timeout=6):
        self.game.wait(list(anchors), [], timeout, "未识别到「" + "、".join(anchors) + "」")

    def open(self):
        frame = self.desktop.capture()
        if self.game.book.matches(frame, "圜影遗响提示") or self.game._is_entry_popup(frame):
            self.game.wait_for_entry(14, dismiss=True)
            frame = self.desktop.capture()
        if self.game._is_battle_hud(frame):
            self.game.leave()
            frame = self.desktop.capture()
        if self.game.book.matches(frame, "时序暂停"):
            self.game.perform("打开编队调整", self.game.book.data["steps"]["formation"])
        elif self.game.book.matches(frame, "调整编队确认标题"):
            self.game.perform("继续编队调整", self.game.book.data["steps"]["formation"][1:])
        elif self.game.book.matches(frame, "筛选弹窗"):
            self.desktop.click(2238, 338)
        elif not self.game.book.matches(frame, "奇波候选栏"):
            self._active_rating = None
            self.game.perform("打开奇波候选栏", self.game.book.data["steps"]["open_candidates"])
        self.require("奇波候选栏")

    def select_rating(self, rating):
        self.require("奇波候选栏")
        if self._filter_reset_done and self._active_rating == rating:
            self.scroll_to_top()
            return
        self.report(f"打开左下角评分筛选，选择 {rating} 级")
        self.desktop.click(165, 1261)
        self.require("筛选弹窗")
        # 仅第一次点击重置；之后只取消上一个评分并勾选新评分，不再反复点重置
        if not self._filter_reset_done:
            self.desktop.click(1525, 1166)
            self.desktop.pause(0.25)
            self.require("筛选弹窗")
            self._filter_reset_done = True
        self.desktop.scroll(1050, 880, 18)
        self.desktop.pause(0.40)
        if self._active_rating and self._active_rating != rating:
            prev_pt = RATING_OPTIONS.get(self._active_rating)
            if prev_pt is not None:
                for _ in range(3):
                    self.require("筛选弹窗", "奇波评分区域")
                    if not option_selected(self.desktop.capture(), prev_pt):
                        break
                    self.desktop.click(prev_pt[0] - 280, prev_pt[1])
                    self.desktop.pause(0.40)
        point = RATING_OPTIONS[rating]
        for attempt in range(4):
            self.require("筛选弹窗", "奇波评分区域")
            if option_selected(self.desktop.capture(), point):
                break
            if attempt == 3:
                raise AfterInputTimeout(f"没有确认「{rating}」评分已选中")
            self.desktop.click(point[0] - 280, point[1])
            self.desktop.pause(0.55)
        self.desktop.click(1919, 1166)
        self.require("奇波候选栏")
        self._active_rating = rating
        self.scroll_to_top()
        self.report(f"已筛选 {rating} 级奇波")

    def scroll_to_top(self):
        self.desktop.scroll(700, 751, 30)
        self.desktop.move(1100, 1140)
        self.desktop.pause(0.42)

    def cards(self):
        self.require("奇波候选栏")
        frame = self.desktop.capture()
        return frame, read_roster(frame, self.markers, self.prefix)

    def find(self, *, equipped_name=None):
        progress = self.checkpoint
        unavailable = [item.name for item in progress.equipped]
        self._last_scan_stats = {}
        frame, before = self.cards()
        still = 0
        for _ in range(240):
            if equipped_name is None:
                match = self._choose_card_with_codex(frame, before, progress.completed, unavailable)
            else:
                match = next((card for card in before if card.team == 1 and
                              same_name(card.name, equipped_name)), None)
            if match is not None:
                return match
            self.desktop.scroll(760, 812, -1)
            self.desktop.move(1100, 1140)
            self.desktop.pause(0.38)
            frame, after = self.cards()
            unchanged = (len(before) == len(after) and
                         all(a.x == b.x and abs(a.y - b.y) < 4 and same_name(a.name, b.name)
                             for a, b in zip(before, after)))
            still = still + 1 if unchanged else 0
            if still == 2:
                return None
            before = after
        raise RunStopped("奇波列表滚动次数超出上限")

    @staticmethod
    def _group_cards_into_rows(cards: list[Card]) -> list[list[Card]]:
        """Group visible roster cards into visual rows ordered top-to-bottom, left-to-right."""
        rows: list[list[Card]] = []
        for card in sorted(cards, key=lambda c: (c.y, c.x)):
            if rows and abs(card.y - rows[-1][0].y) < ROW_HEIGHT * 0.45:
                rows[-1].append(card)
            else:
                rows.append([card])
        for row in rows:
            row.sort(key=lambda c: c.x)
        return rows

    @staticmethod
    def _same_roster_row(first: list[Card], second: list[Card]) -> bool:
        if len(first) != len(second):
            return False
        return all(abs(a.x - b.x) <= 24 and same_name(a.name, b.name) for a, b in zip(first, second))

    def _find_card_at_ordinal(self, target_pos: int):
        """Scroll the current hut from top and return (frame, card) at 1-based ordinal position `target_pos`."""
        self.require("奇波候选栏")
        self.scroll_to_top()
        frame, visible = self.cards()
        seen_rows = self._group_cards_into_rows(visible)
        total_seen = sum(len(r) for r in seen_rows)
        if total_seen >= target_pos:
            idx = 0
            for row in seen_rows:
                for card in row:
                    idx += 1
                    if idx == target_pos:
                        return frame, card
        still = 0
        before = visible
        for _ in range(240):
            self.desktop.scroll(760, 812, -1)
            self.desktop.move(1100, 1140)
            self.desktop.pause(0.38)
            frame, after = self.cards()
            unchanged = (
                len(before) == len(after)
                and all(
                    a.x == b.x and abs(a.y - b.y) < 4 and same_name(a.name, b.name)
                    for a, b in zip(before, after)
                )
            )
            still = still + 1 if unchanged else 0
            if still >= 2:
                return None, None
            before = after
            cur_rows = self._group_cards_into_rows(after)
            if not cur_rows:
                continue
            # Find largest overlap suffix of seen_rows matching prefix of cur_rows
            overlap = 0
            max_ov = min(len(seen_rows), len(cur_rows))
            for k in range(max_ov, 0, -1):
                if all(
                    self._same_roster_row(seen_rows[len(seen_rows) - k + i], cur_rows[i])
                    for i in range(k)
                ):
                    overlap = k
                    break
            new_rows = cur_rows[overlap:]
            seen_rows.extend(new_rows)
            total_seen = sum(len(r) for r in seen_rows)
            if total_seen >= target_pos:
                # Target lies inside newly appended visible rows!
                base_idx = total_seen - sum(len(r) for r in cur_rows)
                idx = base_idx
                for row in cur_rows:
                    for card in row:
                        idx += 1
                        if idx == target_pos:
                            return frame, card
        return None, None

    def _assign_from_slot_range(self, slot: int) -> bool:
        """Equip the next eligible card within `self._slot_range` into team slot `slot`."""
        assert self._slot_range is not None
        start_pos, end_pos = self._slot_range
        progress = self.checkpoint
        unavailable = [item.name for item in progress.equipped]
        self.require("奇波候选栏")
        self.desktop.click(*SLOTS[slot])
        self.desktop.pause(0.30)
        self.require("奇波候选栏")
        while self._next_range_pos <= end_pos:
            pos = self._next_range_pos
            self._next_range_pos += 1
            frame, card = self._find_card_at_ordinal(pos)
            if card is None:
                self._next_range_pos = end_pos + 1
                self.report(f"当前小屋第 {pos} 位起已无更多奇波（设定区间 {start_pos}–{end_pos}）")
                return False
            if card.team or any(same_name(card.name, n) for n in (*progress.completed, *unavailable)):
                self.report(f"跳过当前小屋第 {pos} 位（已在队中或本轮已刷）")
                continue
            cname = ""
            try:
                cname = self._ocr_card_name(frame, card)
            except Exception:
                cname = ""
            if self._codex_enabled and cname:
                if cname in self._completed_names:
                    self.report(f"跳过当前小屋第 {pos} 位「{cname}」（图鉴技能已满）")
                    continue
                if self._pending_names and cname not in self._pending_names:
                    self.report(f"跳过当前小屋第 {pos} 位「{cname}」（非图鉴待刷目标）")
                    continue
            before = self.desktop.capture()
            label_tag = f"小屋#{pos}"
            self.checkpoint.pending_swap = Equipped(card.name, slot_sample(before, slot), cname, label_tag)
            self.checkpoint.save()
            self.desktop.click(card.x, card.y)
            self.desktop.pause(0.25)
            self.desktop.move(1100, 1140)
            deadline = time.monotonic() + 4
            matching_frames = 0
            while time.monotonic() < deadline:
                after = self.desktop.capture()
                if swap_confirmed(before, after, slot, card, self.markers):
                    matching_frames += 1
                    if matching_frames >= 2:
                        break
                else:
                    matching_frames = 0
                self.desktop.pause(0.20)
            else:
                raise AfterInputTimeout(f"未确认 {slot + 1} 号角色装上第 {pos} 位奇波")
            self.checkpoint.finish_swap(slot_sample(after, slot))
            self.equipped_names = [item.label for item in self.checkpoint.equipped]
            name_disp = f"「{cname}」" if cname else ""
            self.report(f"第 {slot + 1} 槽已换上当前小屋第 {pos} 位{name_disp}（区间 {start_pos}–{end_pos}）")
            return True
        return False

    def prepare(self):
        progress = self.checkpoint
        if self._slot_range is not None:
            if not progress.equipped and self._next_range_pos > self._slot_range[1]:
                return 0
        elif not progress.equipped and progress.rank >= len(RATINGS):
            return 0
        self.open()
        self.desktop.move(1100, 1140)
        self.desktop.pause(0.40)
        frame = self.desktop.capture()
        for attempt in range(4):
            mismatches = [i for i, item in enumerate(progress.equipped)
                          if not same_slot(frame, i, item.sample, allow_lighting_change=True)]
            if not mismatches:
                break
            if attempt == 3:
                if not any(progress.progress.counts):
                    # Zero casts have been made in this batch yet: refresh samples/reselect cleanly
                    # instead of halting on 3D idle-animation lighting differences.
                    self.report("本批尚未开始施放，自动以当前编队重新核对并继续")
                    progress.equipped.clear()
                    progress.ready = False
                    progress.save()
                    self.equipped_names.clear()
                    break
                issues = []
                for i in mismatches:
                    item = progress.equipped[i]
                    rating = f"{item.rating} 级" if item.rating else ""
                    label = f"「{item.label}」" if item.label else "（见任务页原阵容）"
                    issues.append(f"第 {i + 1} 槽应为{rating}{label}")
                counts = "/".join(map(str, progress.progress.counts))
                raise RunStopped(f"第 {progress.progress.batch + 1} 批（{counts}）未通过核对，"
                                 + "、".join(issues) + "。请在编队中按槽放回，再点「开始 / 继续」")
            self.desktop.pause(0.30)
            self.require("奇波候选栏")
            frame = self.desktop.capture()
        if self._slot_range is not None:
            while len(progress.equipped) < len(SLOTS) and self._next_range_pos <= self._slot_range[1]:
                if not self._assign_from_slot_range(len(progress.equipped)):
                    break
            if progress.equipped and not progress.ready:
                progress.ready = True
                progress.save()
            return len(progress.equipped)
        while len(progress.equipped) < len(SLOTS) and progress.rank < len(RATINGS):
            rating = RATINGS[progress.rank]
            if not self.assign(len(progress.equipped), rating):
                progress.rank += 1
                progress.save()
                st = self._last_scan_stats or {}
                seen = int(st.get("cardsSeen", 0))
                if seen == 0:
                    detail = "（列表为空，请确认顶部当前为「所有小屋」）"
                else:
                    parts = [f"共见 {seen} 张"]
                    if st.get("codexDone"):
                        smp = "、".join(st.get("doneSamples", [])[:3])
                        parts.append(f"图鉴已满50次 {st['codexDone']}" + (f"[{smp}]" if smp else ""))
                    if st.get("inTeam"):
                        parts.append(f"已上阵 {st['inTeam']}")
                    if st.get("inRunDone"):
                        parts.append(f"本轮已刷 {st['inRunDone']}")
                    if st.get("ocrMiss"):
                        raw_smp = "、".join(st.get("rawSamples", [])[:4])
                        parts.append(f"未匹配图鉴 {st['ocrMiss']}" + (f"[识得:{raw_smp}]" if raw_smp else ""))
                    if st.get("notPending"):
                        parts.append(f"非待刷 {st['notPending']}")
                    detail = "（" + "，".join(parts) + "）"
                self.report(f"{rating} 级已无可选奇波{detail}，继续下一评分")
        if progress.equipped and not progress.ready:
            progress.ready = True
            progress.save()
        return len(progress.equipped)

    def assign(self, slot, rating):
        self.require("奇波候选栏")
        self.desktop.click(*SLOTS[slot])
        self.desktop.pause(0.30)
        self.require("奇波候选栏")
        self.select_rating(rating)
        pending = self.checkpoint.pending_swap
        if pending is not None:
            if valid_name_mask(pending.name):
                frame = self.desktop.capture()
                if not same_slot(frame, slot, pending.sample, allow_lighting_change=True):
                    if self.find(equipped_name=pending.name) is not None:
                        self.checkpoint.finish_swap(slot_sample(frame, slot))
                        self.equipped_names = [item.label for item in self.checkpoint.equipped]
                        self.report(f"已核对第 {slot + 1} 槽中断前的换装")
                        return True
                    self.scroll_to_top()
            self.checkpoint.finish_swap(None)
            self.report(f"第 {slot + 1} 槽上次换装待核对，正在自动重新挑选")
        card = self.find()
        if card is None:
            return False
        before = self.desktop.capture()
        self.checkpoint.pending_swap = Equipped(card.name, slot_sample(before, slot),
                                                self._last_selected_name, rating)
        self.checkpoint.save()
        self.desktop.click(card.x, card.y)
        self.desktop.pause(0.25)
        self.desktop.move(1100, 1140)
        deadline = time.monotonic() + 4
        matching_frames = 0
        while time.monotonic() < deadline:
            after = self.desktop.capture()
            if swap_confirmed(before, after, slot, card, self.markers):
                matching_frames += 1
                if matching_frames >= 2:
                    break
            else:
                matching_frames = 0
            self.desktop.pause(0.20)
        else:
            raise AfterInputTimeout(f"未确认 {slot + 1} 号角色装上所选奇波")
        self.checkpoint.finish_swap(slot_sample(after, slot))
        self.equipped_names = [item.label for item in self.checkpoint.equipped]
        selected_name = self.equipped_names[slot]
        if selected_name:
            rem = self._remaining_casts.get(selected_name)
            suffix = f"（图鉴待补 {rem} 次）" if rem else ""
            self.report(f"第 {slot + 1} 槽已换上 {rating} 级「{selected_name}」{suffix}")
            self._last_selected_name = ""
        else:
            self.report(f"第 {slot + 1} 槽已换上 {rating} 级奇波")
        return True

    def effective_batch_target(self, base_target: int, slots: int) -> tuple[int, str]:
        """Dynamically shrink per-batch rounds using known Codex remaining casts.

        Absorbed from AzurAssistant's ``KiboFarmAtlasFilter``: if every equipped slot has a
        known species name and remaining count, cap rounds at ``min(base_target, max(remaining))``.
        If any slot's name/remaining is unknown, conservatively keep ``base_target``.
        """
        base = max(1, int(base_target))
        if not self._codex_enabled or slots <= 0 or not self._remaining_casts:
            return base, ""
        names = [self.equipped_names[i] if i < len(self.equipped_names) else "" for i in range(slots)]
        if any(not n or n not in self._remaining_casts for n in names):
            return base, ""
        # If duplicate species share the same batch, all copies contribute casts in parallel.
        per_species_counts: dict[str, int] = {}
        for n in names:
            per_species_counts[n] = per_species_counts.get(n, 0) + 1
        needed = 0
        for n, copies in per_species_counts.items():
            rem = max(0, int(self._remaining_casts.get(n, base)))
            rounds_for_species = (rem + copies - 1) // copies if rem > 0 else 0
            needed = max(needed, rounds_for_species)
        if needed <= 0:
            return 1, ""
        effective = max(1, min(base, needed))
        if effective < base:
            detail = " / ".join(f"{n}还差{self._remaining_casts[n]}次" for n in dict.fromkeys(names))
            return effective, f"图鉴动态减轮：{detail} → 本批仅刷 {effective} 轮（上限 {base} 轮）"
        return base, ""

    def record_batch_casts(self, actual_target: int) -> None:
        """Update in-memory remaining casts after a batch finishes so newly graduated Kibos are skipped."""
        if not self._codex_enabled or actual_target <= 0:
            return
        for name in self.equipped_names:
            if not name or name not in self._remaining_casts:
                continue
            rem = max(0, self._remaining_casts[name] - int(actual_target))
            self._remaining_casts[name] = rem
            if rem == 0:
                self._pending_names.discard(name)
                self._completed_names.add(name)

    def complete(self):
        self.equipped_names.clear()
        self.checkpoint.finish_batch()
