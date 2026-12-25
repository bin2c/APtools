"""Regression tests for the AzurAssistant-inspired runtime, teleport, kibo-loop & calibration upgrades."""

from __future__ import annotations

import os
from pathlib import Path
import sqlite3
import sys
from types import SimpleNamespace

import numpy as np

ENGINE_DIR = Path(__file__).resolve().parents[2]
if str(ENGINE_DIR) not in sys.path:
    sys.path.insert(0, str(ENGINE_DIR))

from engine.automation.core.runtime_guard import (
    FailureScreenshotStore,
    ForegroundInterruptionGuard,
    enforce_retention,
)
from engine.automation.core.teleport_v2 import TeleportController
from engine.automation.core.turn_calibration import TurnCalibrationStore


def test_foreground_interruption_guard_releases_keys_and_requires_reobserve():
    now = [100.0]
    released = []
    pauses = []
    resumes = []
    focus_seq = iter([False, False, True, True, True])

    class _FakeBackend:
        def __init__(self):
            self.keyguard = SimpleNamespace(release_all=lambda: released.append(True))

        def is_foreground(self):
            return next(focus_seq, True)

    guard = ForegroundInterruptionGuard(
        poll_sec=0.05,
        clear_confirm_frames=2,
        clock=lambda: now[0],
        sleep=lambda dt: now.__setitem__(0, now[0] + dt),
    )
    status = guard.check(
        _FakeBackend(),
        on_pause=lambda r: pauses.append(r),
        on_resume=lambda dt, r: resumes.append((round(dt, 2), r)),
    )
    assert released == [True]
    assert pauses == ["window_unfocused"]
    assert len(resumes) == 1 and resumes[0][1] == "window_unfocused"
    assert status.state == "running"
    assert status.reobserve_required is True
    assert status.paused_sec > 0.0
    assert guard.recovery_count == 1


def test_failure_screenshot_store_and_retention_never_deletes_db(tmp_path):
    store = FailureScreenshotStore(tmp_path / "fail", max_age_days=7, max_bytes=2 * 1024 * 1024)
    img = np.full((720, 1280, 3), 90, dtype=np.uint8)
    saved = store.save(img, "teleport", "card_mismatch", detail="xysg:灰石遗迹")
    assert saved is not None and saved.is_file() and saved.suffix == ".jpg"

    # Age & size retention test + DB protection
    old_log = tmp_path / "old.log"
    new_log = tmp_path / "new.log"
    db_file = tmp_path / "aptools.db"
    old_log.write_bytes(b"x" * 2048)
    new_log.write_bytes(b"y" * 2048)
    db_file.write_bytes(b"z" * 4096)
    very_old = 1_000_000.0
    os.utime(old_log, (very_old, very_old))
    os.utime(db_file, (very_old, very_old))

    res = enforce_retention(tmp_path, max_age_days=7, max_bytes=3000, extensions=(".log",), now_ts=very_old + 10 * 86400)
    assert res["deleted"] == 1
    assert not old_log.exists()
    assert new_log.exists()
    assert db_file.exists()


def test_teleport_overlap_selection_exact_and_unique_substitute():
    # 1) Exact match wins even with overlapping quest & mob rows
    options = [
        {"text": "日常委托·清剿", "x": 0.65, "y": 0.50, "score": 0.96},
        {"text": "灰石遗迹", "x": 0.65, "y": 0.56, "score": 0.95},
        {"text": "风灵仔奇波点", "x": 0.65, "y": 0.62, "score": 0.92},
    ]
    picked, mode = TeleportController.select_overlap_row(options, TeleportController._label("灰石遗迹"))
    assert mode == "exact" and picked is not None and picked["text"] == "灰石遗迹"

    # 2) Unique teleport substitute when OCR mangled target name but only one beacon row exists
    options2 = [
        {"text": "主线任务追踪", "x": 0.65, "y": 0.50, "score": 0.96},
        {"text": "幽湾白陵信标", "x": 0.65, "y": 0.56, "score": 0.93},
        {"text": "奇波宝箱", "x": 0.65, "y": 0.62, "score": 0.90},
    ]
    picked2, mode2 = TeleportController.select_overlap_row(
        options2,
        TeleportController._label("完全不同的目标"),
        known_beacon_labels={TeleportController._label("幽湾白陵")},
    )
    assert mode2 == "unique_substitute" and picked2 is not None and picked2["text"] == "幽湾白陵信标"

    # 3) Ambiguous multi-beacon overlap must NOT guess
    options3 = [
        {"text": "灰石遗迹信标", "x": 0.65, "y": 0.50, "score": 0.95},
        {"text": "幽湾白陵信标", "x": 0.65, "y": 0.56, "score": 0.95},
    ]
    picked3, mode3 = TeleportController.select_overlap_row(options3, TeleportController._label("无匹配目标"))
    assert picked3 is None and mode3 == "no_match"


def test_skill_sync_load_codex_targets_and_kibo_loop_dynamic_round_reduction(tmp_path):
    import skill_sync

    db_path = tmp_path / "aptools.db"
    con = sqlite3.connect(str(db_path))
    con.execute(
        "CREATE TABLE kibo_progress_v4 ("
        "uid TEXT, kibo_id TEXT, name TEXT, unlocked INTEGER, skill_casts INTEGER, target_casts INTEGER)"
    )
    con.executemany(
        "INSERT INTO kibo_progress_v4 VALUES (?, ?, ?, ?, ?, ?)",
        [
            ("10001", "k1", "小芽狐", 1, 50, 50),  # graduated -> completed
            ("10001", "k2", "蓬尾狐", 1, 47, 50),  # remaining 3
            ("10001", "k3", "菜鸡", 1, 44, 50),    # remaining 6
            ("10001", "k4", "未解锁怪", 0, 0, 50),  # locked -> excluded
        ],
    )
    con.commit()
    con.close()

    targets = skill_sync.load_codex_targets(db_path=str(db_path))
    assert targets is not None and targets["enabled"] is True
    assert targets["completedNames"] == ["小芽狐"]
    assert targets["pendingNames"] == ["菜鸡", "蓬尾狐"]
    assert targets["remainingCasts"] == {"蓬尾狐": 3, "菜鸡": 6}

    # Test Inventory.effective_batch_target & record_batch_casts without launching game
    kibo_dir = ENGINE_DIR / "kibo_loop"
    if str(kibo_dir) not in sys.path:
        sys.path.insert(0, str(kibo_dir))
    import roster

    inv = object.__new__(roster.Inventory)
    inv._codex_enabled = True
    inv._pending_names = set(targets["pendingNames"])
    inv._completed_names = set(targets["completedNames"])
    inv._remaining_casts = dict(targets["remainingCasts"])
    inv.equipped_names = ["蓬尾狐", "菜鸡"]

    eff, reason = inv.effective_batch_target(25, 2)
    assert eff == 6
    assert "动态减轮" in reason

    # Duplicate species in same batch halve the required rounds: 2x 菜鸡 needing 6 casts -> 3 rounds!
    inv.equipped_names = ["菜鸡", "菜鸡"]
    eff_dup, _ = inv.effective_batch_target(25, 2)
    assert eff_dup == 3

    # Unknown slot name conservatively preserves base target
    inv.equipped_names = ["蓬尾狐", ""]
    eff_unk, _ = inv.effective_batch_target(25, 2)
    assert eff_unk == 25

    # In-memory decrement promotes newly graduated Kibos immediately
    inv.equipped_names = ["蓬尾狐", "菜鸡"]
    inv.record_batch_casts(6)
    assert inv._remaining_casts["蓬尾狐"] == 0
    assert inv._remaining_casts["菜鸡"] == 0
    assert "蓬尾狐" in inv._completed_names and "菜鸡" in inv._completed_names
    assert not inv._pending_names


def test_turn_calibration_store_persists_and_clamps(tmp_path):
    store = TurnCalibrationStore(tmp_path / "turn_cal.json")
    default_g = store.load()
    assert 0.05 < default_g < 0.12
    updated = store.update(0.11)
    assert abs(store.load() - updated) < 1e-6
    assert updated > default_g
    # Out-of-range bogus reading must be ignored
    ignored = store.update(5.0)
    assert abs(ignored - updated) < 1e-6
