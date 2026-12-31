"""Household dispatch planner. No game input or capture dependencies."""
from dataclasses import dataclass
from collections import Counter

JOBS = ("采矿", "照料", "伐木", "耕作", "浇水", "元素", "锻造")
SLOTS = ([("采矿", "采矿")] * 5 + [("照料", "牧场"), ("照料", "投食点")]
         + [("照料", "孵化")] * 3 + [("伐木", "伐木"), ("耕作", "最高分"),
            ("耕作", "技能位"), ("浇水", "浇水"), ("元素", "元素"), ("锻造", "锻造")])
SCORE_ROLES = {"牧场", "最高分", "锻造"}
SKILLS = {"投食点": ("狩猎先锋", "狩猎直觉"), "孵化": ("促进孵化",), "技能位": ("种植先锋",)}


def normalize_job(label):
    return {"种植": "耕作", "孵化": "照料", "牧场": "照料", "投食点": "照料", "投食物点": "照料",
            "采伐": "伐木", "铁匠": "锻造"}.get(label, label)


@dataclass
class Pet:
    name: str
    level: int
    scores: dict
    talents: dict
    size: str

    def key(self):
        return self.name, self.level, tuple(sorted(self.scores.items()))


def efficiency(curve, pet, job, role):
    score = pet.scores[job]
    group = {"耕作": "耕作", "浇水": "浇水", "元素": "采集与牧场", "锻造": "锻造"}.get(job, "采集与牧场")
    if job == "照料":
        group = "孵化" if role == "孵化" else "采集与牧场"
    row = curve[score].get(group) or curve[score]["采集与牧场"]
    rate = 1 + float(row["ui"]) if row["shorten"] is None else 1 / (1 - float(row["shorten"]))
    talent, percent = pet.talents.get(job, ("", 0))
    if role in SCORE_ROLES or talent not in SKILLS.get(role, (talent,)):
        return rate
    if talent=="促进孵化" and percent>50:
        # 固定减秒（900/1350/1800秒）：按标准 4 小时(14400s) 孵蛋结合评分缩减计算真实等效倍率
        base_sec = 14400.0
        shorten = float(row["shorten"]) if row["shorten"] is not None else 0.0
        effective_sec = max(120.0, base_sec * (1.0 - shorten) - float(percent))
        return base_sec / effective_sec
    if job=="元素":
        # Elemental stone processing does not apply to the altar.
        return rate*(1+percent/100) if talent.endswith("能手") else rate
    ratio = percent / 100
    if talent.endswith("直觉"):
        return rate * (1 + ratio)
    if talent.endswith("先锋") or talent == "促进孵化":
        return rate / (1 - ratio)
    return rate


def assign(weights):
    """Rectangular Hungarian assignment with one dummy column per vacancy."""
    n = len(weights)
    m = len(weights[0]) + n
    u, v, match, prev = [0]*(n+1), [0]*(m+1), [0]*(m+1), [0]*(m+1)
    for i in range(1,n+1):
        match[0] = i
        j = 0
        best, used = [float("inf")]*(m+1), set()
        while match[j]:
            used.add(j)
            a = match[j]
            for b in range(1, m+1):
                if b in used:
                    continue
                value = weights[a-1][b-1] if b <= m-n else 0
                cost = -value - u[a] - v[b]
                if cost < best[b]:
                    best[b], prev[b] = cost, j
            delta, nxt = min((best[b], b) for b in range(1, m+1) if b not in used)
            for b in range(m+1):
                if b in used:
                    u[match[b]] += delta
                    v[b] -= delta
                else:
                    best[b] -= delta
            j = nxt
        while j:
            match[j] = match[prev[j]]
            j = prev[j]
    return {match[b]-1: b-1 for b in range(1, m-n+1) if match[b]}


def plan(data, records, slots=SLOTS, bounds=None):
    if not slots:
        return []
    curve = {r["score"]: r for r in data["curve"]}
    # Preserve identical siblings within each filter. The same individual can
    # appear in multiple job lists, so match occurrences across filters.
    indices = {}
    options = {}
    for job in JOBS:
        counts = Counter()
        for record in records.get(job, []):
            pet = record["pet"]
            key = pet.key()
            counts[key] += 1
            col = indices.setdefault((key, counts[key]), len(indices))
            options[job, col] = record
    weights = []
    for job, role in slots:
        row = []
        for col in range(len(indices)):
            entry = options.get((job, col))
            if not entry:
                row.append(-1)
                continue
            row.append(weight(curve, entry["pet"], job, role))
        weights.append(row)
    if bounds:
        # Only resume a paused filter if an optimistic unseen candidate
        # actually improves the global assignment after resolving shared pets.
        base=assign(weights)
        score=sum(weights[i][j] for i,j in base.items())
        extended=[row+[bounds.get(slot,-1) if i==j else -1 for j in range(len(slots))]
                  for i,(row,slot) in enumerate(zip(weights,slots))]
        alt=assign(extended)
        if sum(extended[i][j] for i,j in alt.items())>score+1e-8:
            return {slots[i][0] for i,j in alt.items() if j>=len(indices)}
        return set()
    result = assign(weights)
    chosen = []
    for i, (job, role) in enumerate(slots):
        if i not in result:
            chosen.append(dict(job=job, role=role, pet=None))
            continue
        record = options[job, result[i]]
        chosen.append(dict(**record, job=job, role=role,
                           rate=efficiency(curve, record["pet"], job, role)))
    return chosen

PIONEER = {
    "伐木": "采伐先锋",
    "采矿": "采矿先锋",
    "浇水": "浇水先锋",
}
PIONEER_PRIORITY = 0


def skill_level(skill: str, amount: float) -> int:
    """将游戏内家园天赋数值映射为 1/2/3 级（游戏内百分比挡位为 3%/5%/10%，孵化为 900/1350/1800秒）。"""
    if not skill or amount <= 0:
        return 0
    if skill == "促进孵化" and amount > 50:
        if amount >= 1700:
            return 3
        if amount >= 1300:
            return 2
        return 1
    if amount >= 9.9:
        return 3
    if amount >= 4.9:
        return 2
    return 1


def weight(curve, pet, job, role):
    """纯按真实综合转换效率倍率排序（评分查表基础倍率 × 技能真实倍率），不做死板强行加权。

    同分同级时，减间隔技能（rate / (1 - r)）天然高于增产技能（rate * (1 + r)）；
    高分（如 80 分 3 级直觉 1.476x）也能自然战胜低分（如 60 分 3 级先锋 1.377x）。
    """
    if role == "孵化" and pet.size not in ("小型", "中型"):
        return -1
    skill, _amount = pet.talents.get(job, ("", 0))
    if role in SKILLS and skill not in SKILLS[role]:
        return -1
    rate = efficiency(curve, pet, job, role)
    return (1000000 + (100 * pet.scores[job] if role in SCORE_ROLES else 0)
            + rate + (0.000001 if skill else 0))


class Shortlist:
    """Stop only when an optimistic unseen pet cannot improve any slot."""
    def __init__(self, data, job, slots=SLOTS):
        self.slots = slots
        self.job = job
        self.roles = [r for j,r in slots if j == job]
        self.curve = {r["score"]:r for r in data["curve"]}
        self.previous = None
        self.fallback = ""
        self.seen = 0
        self.best = []
        self.candidates = []
        # Prefix maxima also cover plateaus and rounding in the game table.
        self.ceiling = {}
        for role in set(self.roles):
            peak = -1
            for score in sorted(self.curve):
                if role == "孵化":
                    samples = [("促进孵化", 1800), ("促进孵化", 10)]
                elif role in SCORE_ROLES:
                    samples = [("", 0)]
                elif job == "元素":
                    samples = [("火元素能手", 10)]
                else:
                    pref = PIONEER.get(job) or (SKILLS[role][0] if role in SKILLS else "先锋")
                    samples = [(pref, 10)]
                for skill, val in samples:
                    hypothetical = Pet("", 1, {job: score}, {job: (skill, val)}, "小型")
                    peak = max(peak, weight(self.curve, hypothetical, job, role))
                self.ceiling[role, score] = peak

    def add(self, pet):
        if self.fallback:
            return False
        job = self.job
        score = pet.scores[job]
        if self.previous is not None and score > self.previous + 1:
            self.fallback = "分数未按降序排列"
        skill_name, skill_val = pet.talents.get(job, ("", 0))
        if skill_name == "促进孵化":
            if float(skill_val or 0) > 1800:
                self.fallback = "促进孵化数值超过上限"
        elif float(skill_val or 0) > 10:
            self.fallback = "天赋加成超过 10%"
        if self.fallback:
            return False
        self.previous = score if self.previous is None else min(self.previous, score)
        self.seen += 1
        n = len(self.roles)
        if len(set(self.roles)) == 1:
            role = self.roles[0]
            self.best.append(weight(self.curve, pet, job, role))
            self.best.sort(reverse=True)
            del self.best[n:]
            return len(self.best) == n and self.best[-1] >= self.ceiling[role, self.previous] - 1e-8

        # Allow shared pets locally. The global bound check detects contention.
        self.candidates.append([weight(self.curve, pet, job, r) for r in self.roles])
        if len(self.candidates) < n:
            return False
        rows = [list(row) for row in zip(*self.candidates)]
        selected = assign(rows)
        if len(selected) != n:
            return False
        baseline = sum(rows[i][j] for i, j in selected.items())
        optimistic = [
            row + [self.ceiling[role, self.previous]] * n
            for row, role in zip(rows, self.roles)
        ]
        result = assign(optimistic)
        return sum(optimistic[i][j] for i, j in result.items()) <= baseline + 1e-8
