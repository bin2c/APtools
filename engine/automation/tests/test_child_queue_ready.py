from pathlib import Path
import cv2
import numpy as np
import pytest
from engine.child_session import queue_ready as q


@pytest.mark.parametrize("number", range(1, 14))
def test_world(number):
    frames = Path(__file__).resolve().parents[3] / "tools/replay_tests/real_frames"
    path = next(frames.glob(f"{number:02}_*.jpg"), None)
    if path is None:
        pytest.skip("local game replay missing")
    image = cv2.imread(str(path))
    hud = q.CombatHud()
    for w, h in [(1280, 720), (1920, 1080)]:
        frame = cv2.resize(image, (w,h), interpolation=cv2.INTER_AREA)
        assert q.in_world(frame, hud) == (number not in (11, 12))


def test_blank():
    hud = q.CombatHud()
    for value in (0, 255):
        assert not q.in_world(np.full((720,1280,3),value,np.uint8), hud)


@pytest.mark.parametrize("text,score,ok", [
    ("点击进入游戏", .97, True), ("进入游戏", .6, False),
    ("登录", .99, False), ("确认", .99, False), ("点击任意位置继续", .99, False),
])
def test_enter_prompt(text, score, ok):
    image = np.zeros((1000,1000,3), np.uint8)
    def ocr(_):
        return [([[260,180],[340,180],[340,220],[260,220]], text, score)], None
    assert (q.enter_prompt(image,ocr) is not None) == ok


def test_cancel_blocks_click(tmp_path):
    import sqlite3
    import json
    db = tmp_path / "aptools.db"
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE kv_settings (key TEXT,value_json TEXT)")
    for state in ["claimed","cancelled","started"]:
        conn.execute("DELETE FROM kv_settings")
        conn.execute("INSERT INTO kv_settings VALUES (?,?)", ("child_queue_once_v1",
                     json.dumps(dict(id="a", phase=state, expires=q.time.time()+60))))
        conn.commit()
        assert q.still_active(db, "a") == (state == "claimed")
        assert not q.still_active(db, "b")
    conn.close()
