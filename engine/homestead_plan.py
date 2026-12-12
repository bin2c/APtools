"""Household dispatch planner. No game input or capture dependencies."""
from dataclasses import dataclass
from collections import Counter

JOBS = ("采矿", "照料", "伐木", "耕作", "浇水", "元素")
SLOTS = ([("采矿", "采矿")] * 5 + [("照料", "牧场"), ("照料", "投食点")]
         + [("照料", "孵化")] * 3 + [("伐木", "伐木"), ("耕作", "最高分"),
            ("耕作", "技能位"), ("浇水", "浇水"), ("元素", "元素")])
SCORE_ROLES = {"牧场", "最高分"}
SKILLS = {"投食点": ("狩猎先锋", "狩猎直觉"), "孵化": ("促进孵化",), "技能位": ("种植先锋",)}


def normalize_job(label):
    return {"种植": "耕作", "孵化": "照料", "牧场": "照料", "投食点": "照料", "投食物点": "照料",
            "采伐": "伐木"}.get(label, label)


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
    group = {"耕作": "耕作", "浇水": "浇水", "元素": "采集与牧场"}.get(job, "采集与牧场")
    if job == "照料":
        group = "孵化" if role == "孵化" else "采集与牧场"
    row = curve[score][group]
    rate = 1 + float(row["ui"]) if row["shorten"] is None else 1 / (1 - float(row["shorten"]))
    talent, percent = pet.talents.get(job, ("", 0))
    if role in SCORE_ROLES or talent not in SKILLS.get(role, (talent,)):
        return rate
    if talent=="促进孵化" and percent>50:
        return rate  # Flat time reduction is not a percentage.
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

PIONEER={"伐木":"采伐先锋","采矿":"采矿先锋"}
PIONEER_PRIORITY=1000


def weight(curve, pet, job, role):
    if role == "孵化" and pet.size not in ("小型", "中型"):
        return -1
    skill = pet.talents.get(job, ("", 0))[0]
    if role in SKILLS and skill not in SKILLS[role]:
        return -1
    rate = efficiency(curve, pet, job, role)
    if job in PIONEER and skill==PIONEER[job] and pet.talents[job][1]==10:
        rate+=PIONEER_PRIORITY
    if role=="孵化" and pet.talents[job][1]>50:
        rate+=pet.talents[job][1]*1e-9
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
                for skill in SKILLS.get(role, ("能手",) if job=="元素" else (PIONEER.get(job,"先锋"),)):
                    hypothetical = Pet("", 1, {job:score}, {job:(skill,10)}, "小型")
                    peak = max(peak, weight(self.curve, hypothetical, job, role))
                self.ceiling[role,score] = peak

    def add(self, pet):
        if self.fallback:
            return False
        job = self.job
        score = pet.scores[job]
        if self.previous is not None and score > self.previous:
            self.fallback = "分数未按降序排列"
        if pet.talents.get(job, ("",0))[1] > 10:
            self.fallback = "天赋加成超过 10%"
        if self.fallback:
            return False
        self.previous = score
        self.seen += 1
        n = len(self.roles)
        if len(set(self.roles)) == 1:
            role=self.roles[0]
            self.best.append(weight(self.curve,pet,job,role))
            self.best.sort(reverse=True)
            del self.best[n:]
            return len(self.best)==n and self.best[-1]>=self.ceiling[role,score]

        # Allow shared pets locally. The global bound check detects contention.
        self.candidates.append([weight(self.curve,pet,job,r) for r in self.roles])
        if len(self.candidates) < n:
            return False
        rows = [list(row) for row in zip(*self.candidates)]
        selected = assign(rows)
        if len(selected) != n:
            return False
        baseline = sum(rows[i][j] for i,j in selected.items())
        optimistic = [row + [self.ceiling[role,score]] * n
                      for row,role in zip(rows,self.roles)]
        result = assign(optimistic)
        return sum(optimistic[i][j] for i,j in result.items()) <= baseline + 1e-8
