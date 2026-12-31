import { describe, expect, it } from "vitest";
import { ASCENSION_STAGES, CHARACTER_GUIDES } from "./characterGuides";

const KNOWN_AVATAR_IDS = new Set([
  "10021", "10032", "10037", "10071", "10076", "10083", "10122", "10146", "10147",
  "10154", "10164", "10196", "10218", "10219", "10220", "10221", "10237", "10238", "10239",
  "10240", "10241", "10255", "101003", "101007", "101008", "101010", "101014",
  "102001", "103002", "104001", "107001", "107002", "107003", "108001", "108002", "108003",
  "108005", "109001", "109002", "111001", "112001", "112002", "199001", "199002",
  "199003", "199008",
]);

describe("characterGuides data integrity", () => {
  it("contains unique character entries with valid avatar IDs, sets, domains, and kibos", () => {
    expect(CHARACTER_GUIDES.length).toBeGreaterThanOrEqual(20);
    expect(ASCENSION_STAGES.length).toBe(4);
    const seen = new Set<string>();
    for (const ch of CHARACTER_GUIDES) {
      expect(seen.has(ch.id)).toBe(false);
      seen.add(ch.id);
      expect(KNOWN_AVATAR_IDS.has(ch.id)).toBe(true);
      expect(ch.elements.length).toBeGreaterThan(0);
      expect(ch.primarySet.domains.length).toBeGreaterThan(0);
      expect(ch.sigils.length).toBeGreaterThan(0);
      for (const sg of ch.sigils) {
        if (sg.iconId) {
          expect(KNOWN_AVATAR_IDS.has(sg.iconId)).toBe(true);
        }
      }
      expect(ch.kibos.length).toBe(ch.id === "199001" ? 0 : 4 + Number(ch.kibos.some(k => k.tier === "固定奇波")));
      expect(ch.dpsTierNote.trim().length).toBeGreaterThan(0);
      expect(ch.teammates.length).toBeGreaterThanOrEqual(2);
      for (const tm of ch.teammates) {
        expect(KNOWN_AVATAR_IDS.has(tm.characterId)).toBe(true);
        expect(tm.kiboLoadout.length).toBe(CHARACTER_GUIDES.find(c => c.id === tm.characterId)?.kibos.length ?? 0);
      }
    }
  });

  it("keeps sourced weapon and popularity data valid when provided", () => {
    const withWeapon = CHARACTER_GUIDES.filter((ch) => ch.weapon);
    expect(withWeapon.length).toBe(23);
    for (const ch of withWeapon) {
      const weapon = ch.weapon!;
      expect(weapon.name.trim().length).toBeGreaterThan(0);
      expect(weapon.note.trim().length).toBeGreaterThan(0);
      expect([4, 5]).toContain(weapon.rarity);
      if (weapon.fallback) {
        expect(weapon.fallback.trim().length).toBeGreaterThan(0);
      }
    }

    const ranked = CHARACTER_GUIDES.filter((ch) => (ch.popularity ?? 0) > 0).sort(
      (a, b) => (b.popularity ?? 0) - (a.popularity ?? 0),
    );
    expect(ranked.length).toBeGreaterThanOrEqual(8);
    expect(ranked[0].name).toBe("涂山小玉");
    expect(ranked.every((ch) => (ch.gearSource ?? "").trim().length > 0)).toBe(true);
  });
});
