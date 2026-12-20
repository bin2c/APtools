from engine.automation.tasks.homestead_capture import capture_one, capture_outcome, capture_prompt_matches


def test_capture_requires_exact_target_and_visible_binding():
    assert capture_prompt_matches("蓝宝刺", ["Lv.32 蓝宝刺"], ["星结奇波", "G"])
    assert not capture_prompt_matches("蓝宝刺", ["Lv.32 蓝角刺"], ["星结奇波", "G"])
    assert not capture_prompt_matches("蓝宝刺", ["Lv.32 蓝宝刺"], ["G", "交互"])
    assert not capture_prompt_matches("蓝宝刺", ["Lv.32 蓝宝刺"], ["星结奇波"])


def test_capture_result_does_not_match_tips():
    assert capture_outcome(["星结成功！"]) == "success"
    assert capture_outcome(["星结失败"]) == "failed"
    assert capture_outcome(["提高奇波星结成功率"]) is None


def test_capture_taps_once_and_waits_for_success(monkeypatch):
    from threading import Event
    from unittest.mock import Mock

    from engine.automation.tasks import homestead_capture

    reads = iter([["蓝宝刺"], ["星结奇波 G"], ["蓝宝刺"], ["星结奇波 G"], [], [], ["星结成功"]])
    monkeypatch.setattr(homestead_capture, "_read", lambda *_: next(reads))
    backend = Mock()
    report = Mock()
    capture_one(target="蓝宝刺", cap=Mock(), ocr=Mock(), backend=backend,
                stop_event=Event(), report=report)
    backend.tap_key.assert_called_once_with("G", hold=0.08)
    assert report.call_args.args == ("DONE", 3, "蓝宝刺 星结成功")
