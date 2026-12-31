import pytest
from engine.automation.core.character_rotation import PLANS, next_action


def run(name, ult=True, main=None, q=True):
    spec = "char:" + name
    used = set()
    keys = ""
    for _ in range(40):
        step = next_action(spec, ["char:" + (main or name), spec], used,
                           {"r_ready": ult and "R" not in keys, "q_ready": q}, True, True, .06)
        if step is None:
            return keys
        mark, action = step
        assert 0 < action.hold <= 1.5 and action.gap > 0
        used.add(mark)
        keys += action.key
    pytest.fail("rotation did not end")


@pytest.mark.parametrize("name", sorted(PLANS))
def test_both_branches_terminate(name):
    assert len(PLANS) == 23
    assert run(name)
    normal = run(name, False, q=False)
    assert normal and "R" not in normal and "Q" not in normal


def test_dependencies():
    assert run("shalle") == "QEHRH"
    assert run("shalle", False) == "QEH"
    assert run("morwyn") == "EAAAQREAAA"
    assert run("maple", False) == "HEEQ"
    assert run("nono") == "EARA"
    assert run("ruby", False) == "QHE" + "A"*12
    assert run("abby", main="shalle") == "QEH"
    assert run("faridah", main="ruby") == "EAAARQ"
    assert run("pengpeng") == "AAAHEQ"


def test_failed_switch_never_casts():
    from types import SimpleNamespace
    from unittest.mock import Mock
    from engine.automation.core.shiny_combat import ShinyMobCombatEngine
    backend = Mock()
    eng = ShinyMobCombatEngine(hub=None, backend=backend, class_slots_raw="char:ruby,char:mitty,char:metsa")
    for i in range(6):
        eng._dispatch_rotation(3, "char:metsa", [3,2,1], None, i, .65, .06, SimpleNamespace(active_slot=1))
    assert eng.simple_idx == 1
    assert [c.args[0] for c in backend.tap_key.call_args_list] == ["3"]*3
    backend.click.assert_not_called()


@pytest.mark.parametrize("spec", ["auto", "support", "onslaught", "burst", "break", "amplify"])
@pytest.mark.parametrize("keys", ["ERQ", "ER", "E", "Q", "R", ""])
def test_generic_switch_on_next_tick(spec, keys, clock):
    from types import SimpleNamespace
    from unittest.mock import Mock
    import numpy as np
    from engine.automation.core.shiny_combat import ShinyMobCombatEngine
    backend = Mock()
    hud = Mock(rotation_cfg={})
    hud.detect.return_value = SimpleNamespace(
        active_slot=3, loading=False, death=False, wipe={}, boss={},
        party={"alive_slots": [1, 2, 3], "alive_slots_raw": [1, 2, 3]},
        skills={k.lower()+"_ready": k in keys for k in "ERQ"})
    eng = ShinyMobCombatEngine(hub=None, backend=backend, hud=hud, clock=clock,
                               class_slots_raw="auto,auto,"+spec, auto_dodge_flash=False)
    eng.begin_encounter(clock())
    eng._detect_portraits_if_needed = Mock()
    frame = SimpleNamespace(image=np.zeros((360,640,3),np.uint8), seq=1, ts=clock())
    for _ in range(len(keys)+1):
        clock.advance(.5)
        eng.step(frame, clock(), locked=True)
    if not keys:
        # Allow the initial slot change to settle before evaluating the empty HUD.
        clock.advance(.19)
        eng.step(frame, clock(), locked=True)
    clock.advance(.07)
    eng.step(frame, clock(), locked=True)
    assert [c.args[0] for c in backend.tap_key.call_args_list] == ["3", *keys, "2"]
    backend.click.assert_not_called()


@pytest.mark.parametrize("slot", [1, 2, 3])
@pytest.mark.parametrize("ready", [True, False])
def test_generic_filler_is_exclusive_to_main(slot, ready):
    from engine.automation.core.character_rotation import generic_step
    used, actions = set(), []
    skills = {k + "_ready": ready for k in "erq"}
    for _ in range(15):
        result = generic_step(used, skills, True, True, True, .06, slot=slot)
        if result is None:
            break
        mark, action, last = result
        used.add(mark)
        actions.append(action.key)
        if last:
            break
    assert "".join(actions) == ("ERQ" if ready else "") + ("A"*8 if slot == 1 else "")
