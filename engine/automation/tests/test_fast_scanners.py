"""Regression tests for the upgraded fast batch/pipelined Kibo Codex & Gacha OCR scanners."""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np

ENGINE_DIR = Path(__file__).resolve().parents[2]
if str(ENGINE_DIR) not in sys.path:
    sys.path.insert(0, str(ENGINE_DIR))


def test_kibo_codex_inspect_detail_uses_single_batch_and_canonical_name():
    import kibo_codex_scanner as kc

    batch_calls = []
    recognize_calls = []

    class _FakeOcr:
        has_batch_rec = True

        def recognize_batch(self, crops):
            batch_calls.append(len(crops))
            # [lock_hint, rank_header, level_num, pot_num, star_bond]
            return [
                ("", 0.0),
                ("合星II", 0.96),
                ("30/40", 0.95),
                ("4/6", 0.94),
                ("星结奖励已全部领取完成", 0.97),
            ]

        def recognize(self, crop, scale=1.0):
            recognize_calls.append(scale)
            # 1st call: row1_bgr (skill casts), 2nd call: row3_bgr (potential rank)
            if len(recognize_calls) == 1:
                return {"text": "释放主动战斗技能 25/50", "lines": []}
            return {"text": "六维潜能全部提升至A级 4/6", "lines": []}

    frame = np.full((720, 1280, 3), 240, dtype=np.uint8)
    # Pass minor typo "莱鸡" for NO.13 -> should snap to canonical "菜鸡" from kibo-catalog.json if present
    item = kc.inspect_detail_frame(frame, _FakeOcr(), title_text="NO.13 莱鸡")

    assert len(batch_calls) == 1 and batch_calls[0] == 5
    # Only 2 targeted recognize calls (skill row1 + pot row3), ZERO redundant 3x bond votes or row2 calls!
    assert len(recognize_calls) == 2
    assert item["codexNo"] == "NO.13"
    assert item["unlocked"] is True
    assert item["rankLabel"] == "合星II"
    assert item["skillCasts"] == 25
    assert item["starBondCount"] == 5
    assert item["levelCurrent"] == 30 and item["levelTarget"] == 40
    assert item["potentialCount"] == 4 and item["potentialTarget"] == 6 and item["potentialRank"] == "A级"


def test_kibo_codex_locked_card_short_circuits_with_zero_extra_ocr():
    import kibo_codex_scanner as kc

    recognize_calls = []

    class _FakeOcr:
        has_batch_rec = True

        def recognize_batch(self, crops):
            return [("在世界中与奇波相遇解锁该条目", 0.95)] + [("", 0.0)] * (len(crops) - 1)

        def recognize(self, crop, scale=1.0):
            recognize_calls.append(scale)
            return {"text": "", "lines": []}

    frame = np.full((720, 1280, 3), 240, dtype=np.uint8)
    item = kc.inspect_detail_frame(frame, _FakeOcr(), title_text="NO.13A ???")
    assert item["unlocked"] is False
    assert item["lockedConfirmed"] is True
    assert recognize_calls == []


def test_gacha_read_history_rows_fast_accepts_realistic_confidence_and_recovers_single_row(monkeypatch):
    import gacha_ocr_scanner as gs

    frame = np.full((1440, 2560, 3), 245, dtype=np.uint8)
    # Paint dark text ink in first 3 rows so row_has_content returns True for rows 0, 1, 2
    for i in range(3):
        y = int((0.415 + i * 0.049 + 0.015) * 1440)
        frame[y:y + 18, int(0.35 * 2560):int(0.80 * 2560)] = 20

    lookup = [
        {"itemType": 1, "itemId": 1001, "itemName": "源千代", "cleanName": "源千代", "stars": 5},
        {"itemType": 1, "itemId": 1002, "itemName": "涂山小玉", "cleanName": "涂山小玉", "stars": 5},
        {"itemType": 9, "itemId": 2001, "itemName": "森境之灵", "cleanName": "森境之灵", "stars": 3},
    ]

    monkeypatch.setattr(gs, "quick_tier", lambda _cell: None)
    monkeypatch.setattr(gs, "clearly_blue", lambda _cell: False)
    monkeypatch.setattr(gs, "gray_three", lambda _cell: False)

    calls = [0]

    def _fake_rec(batch):
        calls[0] += 1
        if calls[0] == 1:
            # Row 0: clean 0.90 timestamp & 0.86 name (previously rejected by 0.95 threshold!)
            # Row 1: clean 0.88 timestamp & 0.84 name
            # Row 2: misses first pass -> will be recovered via single-row recovery instead of discarding rows 0 & 1!
            return (
                [
                    ("2026-12-24 22:10:05", 0.90), ("源千代(5星)", 0.86),
                    ("2026-12-24 22:09:12", 0.88), ("涂山小玉(5星)", 0.84),
                    ("2026-12-24", 0.50), ("模糊", 0.40),
                ],
                None,
            )
        # Retry pass for row 2 still low -> triggers single-row recovery
        return ([("2026-12-24", 0.55), ("模糊", 0.45)], None)

    class _FakeGachaOcr:
        _rapid = SimpleNamespace(text_rec=_fake_rec)

        def recognize_lines(self, img):
            # name_crop has aspect ratio ~8.5 vs time_crop ~6.6
            if img.shape[1] / max(1, img.shape[0]) > 7.5:
                return [{"text": "森境之灵(3星)", "x": 0, "y": 0, "w": 10, "h": 10}]
            return [{"text": "2026-12-24 22:08:00", "x": 0, "y": 0, "w": 10, "h": 10}]

    rows = gs.read_history_rows_fast(frame, _FakeGachaOcr(), lookup, "14156901709", 1, "弦定观测")
    assert rows is not None
    assert len(rows) == 3
    assert [r["itemName"] for r in rows] == ["源千代", "涂山小玉", "森境之灵"]


def test_kibo_parse_star_bond_supports_boss_and_normal_targets():
    import kibo_codex_scanner as kc

    dummy = np.zeros((24, 120, 3), dtype=np.uint8)
    assert kc.parse_star_bond_bar("星结奖励已全部领取完成", dummy) == (5, 5, True)
    assert kc.parse_star_bond_bar("还可获取 1 次数奖励", dummy) == (4, 5, False)
    assert kc.parse_star_bond_bar("星结 3/5", dummy) == (3, 5, False)
    assert kc.parse_star_bond_bar("星结 1/1", dummy) == (1, 1, True)
    assert kc.parse_star_bond_bar("星结 0/1", dummy) == (0, 1, False)


def test_kibo_walk_strip_confirms_row_first_card_before_clicking_slot2(monkeypatch):
    import threading
    from concurrent.futures import ThreadPoolExecutor
    import kibo_codex_scanner as kc

    events = []
    emitted_items = []
    frame0 = np.full((720, 1280, 3), 210, dtype=np.uint8)
    frame_fresh = np.full((720, 1280, 3), 225, dtype=np.uint8)
    frame_slot2 = np.full((720, 1280, 3), 240, dtype=np.uint8)

    class _FakeCap:
        latest = (1e12, frame_fresh)

        def wait_frame(self, timeout=0.5):
            return frame_fresh

        def input_rect(self, rect):
            return rect

    class _FakeOcr:
        def recognize(self, crop, scale=1.0):
            return {"text": "NO.1 小芽狐", "lines": []}

    inspect_calls = {"NO.1": 0}

    def _fake_inspect(img, detail_ocr, title_text=None):
        code, name = kc.parse_title_text(title_text or "")
        if code == "NO.1":
            inspect_calls["NO.1"] += 1
            if inspect_calls["NO.1"] == 1:
                # Simulate right-side detail UI still fading in on frame 1!
                return {
                    "codexNo": "NO.1", "name": "小芽狐", "unlocked": True, "lockedConfirmed": False,
                    "rankLabel": "", "skillCasts": None, "skillMissionTarget": 50, "targetCasts": 50,
                    "starBondCount": None, "starBondTarget": 5, "levelCurrent": 0, "levelTarget": 0,
                    "potentialCount": 0, "potentialTarget": 0, "potentialRank": "",
                }
            return {
                "codexNo": "NO.1", "name": "小芽狐", "unlocked": True, "lockedConfirmed": False,
                "rankLabel": "满星", "skillCasts": 50, "skillMissionTarget": 50, "targetCasts": 50,
                "starBondCount": 5, "starBondTarget": 5, "levelCurrent": 40, "levelTarget": 40,
                "potentialCount": 6, "potentialTarget": 6, "potentialRank": "S级",
            }
        return {
            "codexNo": code, "name": name or "蓬尾狐", "unlocked": True, "lockedConfirmed": False,
            "rankLabel": "满星", "skillCasts": 10, "skillMissionTarget": 50, "targetCasts": 50,
            "starBondCount": 5, "starBondTarget": 5, "levelCurrent": 20, "levelTarget": 40,
            "potentialCount": 0, "potentialTarget": 0, "potentialRank": "",
        }

    def _fake_emit(payload):
        if payload.get("type") == "item":
            events.append(("emit", payload["item"]["codexNo"], payload.get("slot")))
            emitted_items.append(payload)

    def _fake_tap(rect, x, y):
        events.append(("tap_slot2", round(x, 3)))

    monkeypatch.setattr(kc, "inspect_detail_frame", _fake_inspect)
    monkeypatch.setattr(kc, "emit", _fake_emit)
    monkeypatch.setattr(kc, "_panel_page", lambda f: None)
    monkeypatch.setattr(kc, "_catalog_codes", lambda: ["NO.1", "NO.2"])
    monkeypatch.setattr(kc, "_check_focus", lambda cap, hwnd, stop_flag: (0, 0, 1280, 720))
    monkeypatch.setattr(kc, "_tap_card", _fake_tap)
    monkeypatch.setattr(kc, "_fresh_frame", lambda cap, since, deadline, stop_flag: frame_fresh)
    monkeypatch.setattr(kc, "_read_changed_card", lambda cap, ocr, prev, stop_flag, timeout: (frame_slot2, "NO.2 蓬尾狐"))
    monkeypatch.setattr(kc, "_DETECTED_PANEL_PAGES", 1)
    monkeypatch.setattr(kc, "ROW_ORDER", (0,))

    stop_flag = threading.Event()
    scanned = []
    with ThreadPoolExecutor(max_workers=1) as pool:
        kc._walk_strip(_FakeCap(), _FakeOcr(), 123, frame0, "enter_and_scan", 2, set(), stop_flag, scanned, pool, _FakeOcr())

    # NO.1 must have retried in-place and been emitted at slot 0 BEFORE tapping slot 2!
    assert inspect_calls["NO.1"] == 2
    assert [it["item"]["codexNo"] for it in emitted_items] == ["NO.1", "NO.2"]
    assert emitted_items[0]["slot"] == 0
    assert emitted_items[1]["slot"] == 1
    emit_no1_idx = next(i for i, e in enumerate(events) if e == ("emit", "NO.1", 0))
    tap_slot2_idx = next(i for i, e in enumerate(events) if e[0] == "tap_slot2")
    assert emit_no1_idx < tap_slot2_idx


def test_gacha_incremental_skips_one_time_novice_pool():
    import gacha_ocr_scanner as gs

    assert gs._should_skip_novice_pool(8, {1: 1797481380}, False) is True
    assert gs._should_skip_novice_pool(8, {8: 1795666000}, False) is True
    assert gs._should_skip_novice_pool(8, {}, False) is False
    assert gs._should_skip_novice_pool(8, {1: 1797481380}, True) is False
    assert gs._should_skip_novice_pool(1, {1: 1797481380}, False) is False
    assert gs._should_skip_novice_pool(9, {9: 1797481380}, False) is False


def _paint_strip_card(frame: np.ndarray, x_norm: float, *, unlocked: bool) -> None:
    """Paint a realistic bottom-strip card (warm paper header + optional top-right cyan badge)."""
    fh, fw = frame.shape[:2]
    left = int(round(x_norm * fw))
    card_w = int(round((122.0 / 1920.0) * fw))
    top = int(round((881.0 / 1080.0) * fh))
    bot = int(round((1024.0 / 1080.0) * fh))
    # Warm paper header in BGR (R=242, G=232, B=210)
    frame[top:bot, left:left + card_w] = (210, 232, 242)
    if unlocked:
        # Top-right cyan badge in BGR (B=235, G=215, R=70 -> B-R=165 > 20, G-R=145 > 15)
        bw = int(round((40.0 / 1920.0) * fw))
        bh = int(round((38.0 / 1080.0) * fh))
        bx0 = left + card_w - bw + 2
        frame[top:top + bh, bx0:bx0 + bw] = (235, 215, 70)


def test_kibo_detect_bottom_strip_cards_resolution_independent_and_badge_classification():
    import kibo_codex_scanner as kc

    for (fw, fh) in ((1920, 1080), (2560, 1440)):
        frame = np.full((fh, fw, 3), 40, dtype=np.uint8)
        xs = [0.20, 0.30, 0.40, 0.50]
        flags = [True, False, True, False]
        for x0, flg in zip(xs, flags):
            _paint_strip_card(frame, x0, unlocked=flg)
        cards = kc.detect_bottom_strip_cards(frame)
        assert len(cards) == 4
        assert [c["unlocked"] for c in cards] == flags
        for card, x0 in zip(cards, xs):
            expected_cx = x0 + (122.0 / 1920.0) / 2.0
            assert abs(card["centerX"] - expected_cx) < 0.004


def test_kibo_zero_click_guard_protects_clipped_variant_codes():
    import kibo_codex_scanner as kc

    cat = {"NO.12", "NO.12A", "NO.13", "NO.13A", "NO.14"}
    # NO.12 has unseen NO.12A variant -> must NOT zero-click skip NO.12!
    assert kc._is_safe_zero_click_code("NO.12", cat, set(), set()) is False
    # Once NO.12A is already seen or skipped, NO.12 is safe
    assert kc._is_safe_zero_click_code("NO.12", cat, {"NO.12A"}, set()) is True
    # Suffixed variant NO.13A itself is unambiguous and safe
    assert kc._is_safe_zero_click_code("NO.13A", cat, set(), set()) is True
    # NO.14 has no variant -> safe
    assert kc._is_safe_zero_click_code("NO.14", cat, set(), set()) is True


def test_kibo_fast_detail_strip_sweep_zero_click_skips_locked_and_graduated_with_zero_panel_opens(monkeypatch):
    import threading
    from concurrent.futures import ThreadPoolExecutor
    import kibo_codex_scanner as kc

    frame_page1 = np.full((1080, 1920, 3), 40, dtype=np.uint8)
    _paint_strip_card(frame_page1, 0.20, unlocked=True)   # NO.1 (current)
    _paint_strip_card(frame_page1, 0.30, unlocked=False)  # NO.2 (locked -> zero-click!)
    _paint_strip_card(frame_page1, 0.40, unlocked=True)   # NO.3 (graduated in skip_set -> zero-click!)
    _paint_strip_card(frame_page1, 0.50, unlocked=True)   # NO.4 (unlocked -> click real centerX!)

    frame_page2 = np.full((1080, 1920, 3), 40, dtype=np.uint8)
    _paint_strip_card(frame_page2, 0.20, unlocked=True)   # NO.4 (already seen)
    _paint_strip_card(frame_page2, 0.30, unlocked=True)   # NO.5 (unlocked -> click!)

    tapped_xs = []
    emitted_items = []
    panel_opens = []

    class _FakeCap:
        def wait_frame(self, timeout=0.5):
            return frame_page1

        def input_rect(self, rect):
            return rect

    class _FakeOcr:
        def recognize(self, crop, scale=1.0):
            return {"text": "NO.1 小芽狐", "lines": []}

    def _fake_read_strip(f, ocr):
        cards = kc.detect_bottom_strip_cards(f)
        codes = ["NO.1", "NO.2", "NO.3", "NO.4"] if f is frame_page1 else ["NO.4", "NO.5"]
        for c, code in zip(cards, codes):
            c["code"] = code
        return cards

    def _fake_inspect(img, detail_ocr, title_text=None):
        code, name = kc.parse_title_text(title_text or "")
        return {
            "codexNo": code, "name": name or "测试奇波", "unlocked": True, "lockedConfirmed": False,
            "rankLabel": "满星", "skillCasts": 50, "skillMissionTarget": 50, "targetCasts": 50,
            "starBondCount": 5, "starBondTarget": 5, "levelCurrent": 40, "levelTarget": 40,
            "potentialCount": 6, "potentialTarget": 6, "potentialRank": "S级",
        }

    def _fake_tap(rect, x, y):
        tapped_xs.append(round(x, 3))

    click_targets = iter([(frame_page1, "NO.4 焰哞哞"), (frame_page2, "NO.5 焰牛牛")])
    adv_calls = [0]

    def _fake_advance(cap, ocr, hwnd, f, stop_flag):
        adv_calls[0] += 1
        if adv_calls[0] == 1:
            return True, frame_page2
        return False, frame_page2

    monkeypatch.setattr(kc, "read_visible_strip_cards", _fake_read_strip)
    monkeypatch.setattr(kc, "inspect_detail_frame", _fake_inspect)
    monkeypatch.setattr(kc, "emit", lambda p: emitted_items.append(p) if p.get("type") == "item" else None)
    monkeypatch.setattr(kc, "_panel_page", lambda f: None)
    monkeypatch.setattr(kc, "_catalog_codes", lambda: ["NO.1", "NO.2", "NO.3", "NO.4", "NO.5"])
    monkeypatch.setattr(kc, "_check_focus", lambda cap, hwnd, stop_flag: (0, 0, 1920, 1080))
    monkeypatch.setattr(kc, "_tap_card", _fake_tap)
    monkeypatch.setattr(kc, "_read_changed_card", lambda cap, ocr, prev, stop_flag, timeout: next(click_targets, None))
    monkeypatch.setattr(kc, "_advance_bottom_strip", _fake_advance)
    monkeypatch.setattr(kc, "_open_panel", lambda *a, **kw: panel_opens.append(1) or (0, None))

    stop_flag = threading.Event()
    scanned = []
    with ThreadPoolExecutor(max_workers=1) as pool:
        kc._walk_strip(_FakeCap(), _FakeOcr(), 123, frame_page1, "update_scan", 50, {"NO.3"}, stop_flag, scanned, pool, _FakeOcr())

    # ZERO panel opens!
    assert panel_opens == []
    # Only NO.4 (cx~0.532) and NO.5 (cx~0.332) were clicked; NO.2 (locked) & NO.3 (graduated) took 0 clicks!
    assert len(tapped_xs) == 2
    assert abs(tapped_xs[0] - (0.50 + 122.0 / 1920.0 / 2.0)) < 0.005
    assert abs(tapped_xs[1] - (0.30 + 122.0 / 1920.0 / 2.0)) < 0.005
    # Emitted items: NO.1 (unlocked), NO.2 (zero-click locked), NO.4 (unlocked), NO.5 (unlocked); NO.3 skipped cleanly
    assert [(it["item"]["codexNo"], it["item"]["unlocked"]) for it in emitted_items] == [
        ("NO.1", True),
        ("NO.2", False),
        ("NO.4", True),
        ("NO.5", True),
    ]



