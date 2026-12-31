"""NPC counts per tier. Unknown maps keep the original scan bounds."""
import json
from pathlib import Path

COUNTS = json.loads((Path(__file__).parents[1] / "config" / "duel_roster.json").read_text(encoding="utf8"))


def valid_slot(region, tier, slot):
    counts = COUNTS.get(region) or [7]*9
    return region in COUNTS and 0 <= tier < len(counts) and 0 <= slot < (counts[tier] or 7)
