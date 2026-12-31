"""One action per HUD tick. Hold times are provisional seconds, not frame detections."""
from typing import NamedTuple


class Action(NamedTuple):
    key: str
    hold: float
    gap: float


# Lowercase names are mouse holds. Numbers after A are individual clicks.
HOLDS = {"heavy": .65, "charge": .85, "spear": 1.15, "bow": 1.40,
         "flash": .72, "fire": 1.0, "kick": .65, "fan": .8}
PLANS = {
    "morwyn": "E! A3 Q R E! A3",
    "minamoto_chiyo": "Q R charge A2 fast4 A2 charge E",
    "tushan_xiaoyu": "Q R A E A fan",
    "shalle": "Q E spear R spear",
    "ruby": "Q R " + "fire " * 10,
    "terara": "Q R heavy E A5 heavy",
    "mitty": "E bow Q R",
    "metsa": "R E heavy Q",
    "han_youyou": "R E charge Q",
    "maple": "R E E Q",
    "starborn": "Q E R",
    "cathbelle": "E charge R Q",
    "lan_xiangzi": "E R Q",
    "abby": "Q E A3 heavy R",
    "luruka": "E charge R Q",
    "anais": "E R Q",
    "faridah": "Q E! A3 R A3",
    "katalua": "R E Q",
    "lily": "R Q E",
    "nono": "E! A R! A",
    "peipei": "Q E flash flash flash R flash flash",
    "pengpeng": "A3 kick E Q",
    "symphoria": "Q R E A5",
}
NO_ULT = {
    "ruby": "Q heavy E A12", "minamoto_chiyo": "Q E charge A2 fast4 A2 charge",
    "shalle": "Q E spear", "maple": "heavy E E Q", "katalua": "heavy E Q",
    "tushan_xiaoyu": "Q E fan", "morwyn": "E! A3 Q A5",
    "terara": "Q E A5 heavy", "nono": "E! A", "peipei": "Q E flash flash flash",
}


def sequence(spec, team, ult):
    name = spec.removeprefix("char:")
    if not spec.startswith("char:") or name not in PLANS:
        return None
    main = team[0]
    plan = PLANS[name] if ult else NO_ULT.get(name, PLANS[name])
    if main == "char:shalle" and name == "abby":
        plan = "Q E heavy"  # reserve water
    elif main == "char:shalle" and name == "luruka":
        plan = "E charge Q"
    elif main == "char:ruby" and name == "faridah":
        plan = "E! A3 R Q"
    elif name == "faridah" and main != spec:
        plan = "Q E! A3 R"
    elif main == "char:ruby" and name == "ruby" and ult and "char:cathbelle" in team:
        plan = "R Q " + "fire " * 10
    elif main == "char:tushan_xiaoyu" and "char:lily" in team and name in ("lily", "maple"):
        plan = "Q " + plan.replace("Q", "")
    return [key for key in plan.split() if ult or key.rstrip("!") != "R"]


def next_action(spec, team, used, skills, ult_allowed, q_allowed, light):
    # Freeze the branch at entry. R darkening after cast must not change the tail.
    if "plan" not in used:
        used.add("plan")
        if ult_allowed and skills.get("r_ready", True):
            used.add("ult_plan")
    tokens = sequence(spec, team, "ult_plan" in used)
    if tokens is None:
        return None
    index = 0
    for token in tokens:
        quick = token.startswith("fast")
        attack = quick or token.startswith("A")
        count = int(token[4 if quick else 1:] or 1) if attack else 1
        for _ in range(count):
            mark = f"step{index}"
            index += 1
            if mark in used:
                continue
            if token == "Q" and (not q_allowed or not skills.get("q_ready", True)):
                used.add(mark)
                continue
            if attack:
                action = Action("A", light, .11 if quick else .26 if spec == "char:minamoto_chiyo" else .16)
            elif token in HOLDS:
                action = Action("H", HOLDS[token], .02 if token == "fire" else .45 if token == "spear" else .28)
            else:
                key = token.rstrip("!")
                gap = .10 if token.endswith("!") else {"R": .92, "Q": .27, "E": .36}[key]
                action = Action(key, .08, gap)
            return mark, action
    return None


MAIN_FILLER_ATTACKS = 8


def generic_step(used, skills, e_ok, r_ok, q_ok, light, *, slot):
    """Only the main slot can fill gaps with normal attacks."""
    used.add("plan")
    keys = [key for key, allowed in (("E", e_ok), ("R", r_ok), ("Q", q_ok))
            if allowed and key not in used and skills.get(key.lower() + "_ready", True)]
    if not keys:
        if slot != 1:
            return None
        count = sum(mark.startswith("filler:") for mark in used)
        if count >= MAIN_FILLER_ATTACKS:
            return None
        return f"filler:{count}", Action("A", light, .18), count + 1 == MAIN_FILLER_ATTACKS
    key = keys[0]
    last = slot != 1 and len(keys) == 1
    gap = .06 if last else (.45 if key == "R" else .25)
    return key, Action(key, .06, gap), last
