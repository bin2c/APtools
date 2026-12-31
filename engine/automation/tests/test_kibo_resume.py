"""Read / write compatibility and roster guarding without a live game."""
from pathlib import Path
import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest


KIBO = Path(__file__).resolve().parents[2] / "kibo_loop"


@pytest.fixture
def saved(monkeypatch, tmp_path):
    monkeypatch.syspath_prepend(str(KIBO))
    import checkpoint as cp
    progress = cp.Checkpoint(25, tmp_path / "progress.json")
    progress.progress.batch = 10
    for name, rating in [("林蓬蓬", "C"), ("兔耳鳐", "C"), ("球飞鼠", "B")]:
        sample = cp.Image.new("RGB", cp.SLOT_SAMPLE_SIZE)
        progress.pending_swap = cp.Equipped(cp.Image.new("1", cp.NAME_SIZE), sample, name, rating)
        progress.save()
        progress = cp.Checkpoint(25, progress.path)
        assert progress.pending_swap.label == name
        progress.finish_swap(sample)
    progress.ready = True
    progress.progress.counts = [1, 1, 0]
    progress.save()
    return cp.Checkpoint(25, progress.path)


def test_new_names_in_order_and_cleared_on_next_batch(saved):
    from roster import Inventory
    inv = Inventory(Mock(), KIBO, Mock(), saved)
    assert inv.equipped_names == ["林蓬蓬", "兔耳鳐", "球飞鼠"]
    assert [item.rating for item in saved.equipped] == ["C", "C", "B"]
    assert saved.progress.counts == [1, 1, 0]
    inv.complete()
    data = json.loads(saved.path.read_text("utf8"))
    assert not data["equipped"] and "equipped_info" not in data
    assert not inv.equipped_names


def test_old_images_round_trip_without_fabricated_names(saved):
    from checkpoint import Checkpoint
    data = json.loads(saved.path.read_text("utf8"))
    del data["equipped_info"]
    saved.path.write_text(json.dumps(data), encoding="utf8")
    loaded = Checkpoint(25, saved.path)
    assert all(not item.label for item in loaded.equipped)
    loaded.save()
    assert json.loads(saved.path.read_text("utf8")) == data


def test_mismatch_shows_each_expected_slot_and_does_not_transfer_progress(saved, monkeypatch):
    import roster
    from loop import RunStopped
    inv = roster.Inventory(Mock(), KIBO, Mock(), saved)
    inv.open = Mock()
    before = saved.path.read_bytes()
    monkeypatch.setattr(roster, "same_slot", lambda frame, i, *a, **kw: i == 1)
    with pytest.raises(RunStopped) as error:
        inv.prepare()
    msg = str(error.value)
    assert "第 11 批" in msg and "第 1 槽应为C 级「林蓬蓬」" in msg
    assert "第 3 槽应为B 级「球飞鼠」" in msg and "第 2 槽" not in msg
    assert saved.path.read_bytes() == before
    inv.desktop.click.assert_not_called()


def test_resume_cast_skips_slots_already_counted(saved):
    from loop import cast_rounds
    calls = []
    def cast(i, before_cast):
        calls.append(i)
        before_cast()
    cast_rounds(SimpleNamespace(cast=cast), 1, 3, saved.progress, Mock(), checkpoint=saved)
    assert calls == [2]
    assert saved.progress.counts == [1, 1, 1]
