import { afterEach, expect, it, vi } from "vitest";
import {
  DEFAULT_AUTO_COMBAT_CONFIG,
  DEFAULT_SHINY_COMBAT_CONFIG,
  FIRST_SLOT_MODES,
  buildMapBossPayload,
  combatSlots,
  loadAutoCombatConfig,
  loadShinyCombatConfig,
  resolveEffectiveShinyCombat,
  saveAutoCombatConfig,
  saveShinyCombatConfig,
} from "./autoCombatConfig";

afterEach(() => vi.unstubAllGlobals());

it("preserves the lineup across solo selection and reload", () => {
  const storage = new Map<string,string>();
  vi.stubGlobal("localStorage", { getItem: (k:string) => storage.get(k), setItem: (k:string,v:string) => storage.set(k,v) });
  expect(loadAutoCombatConfig().firstSlotOnly).toBe(false);
  for (const {value} of FIRST_SLOT_MODES) {
    saveAutoCombatConfig({...DEFAULT_AUTO_COMBAT_CONFIG,slotClasses:["char:ruby","auto","auto"],firstSlotOnly:true,firstSlotMode:value});
    const cfg = loadAutoCombatConfig();
    expect(combatSlots(cfg)).toBe(`solo:${value}`);
    expect(buildMapBossPayload("test",cfg)).toContain(`|classes=solo:${value}|`);
    expect(combatSlots(saveAutoCombatConfig({...cfg,firstSlotOnly:false}))).toBe("char:ruby,auto,auto");
  }
});

it("keeps shiny combat strategy isolated from global default auto-combat config", () => {
  const storage = new Map<string, string>();
  vi.stubGlobal("localStorage", {
    getItem: (k: string) => storage.get(k) ?? null,
    setItem: (k: string, v: string) => storage.set(k, v),
  });

  // Global default uses full 3-slot team
  const globalCfg = saveAutoCombatConfig({
    ...DEFAULT_AUTO_COMBAT_CONFIG,
    enabled: true,
    firstSlotOnly: false,
    slotClasses: ["char:ruby", "char:han_youyou", "char:anais"],
  });

  // By default, shiny inherits global default
  expect(loadShinyCombatConfig().useGlobalDefault).toBe(true);
  expect(combatSlots(resolveEffectiveShinyCombat(globalCfg, loadShinyCombatConfig()))).toBe(
    "char:ruby,char:han_youyou,char:anais",
  );

  // Overriding shiny strategy to first-slot basic attack MUST NOT mutate global default
  saveShinyCombatConfig({
    ...DEFAULT_SHINY_COMBAT_CONFIG,
    useGlobalDefault: false,
    enabled: true,
    firstSlotOnly: true,
    firstSlotMode: "basic",
  });
  expect(combatSlots(resolveEffectiveShinyCombat(loadAutoCombatConfig(), loadShinyCombatConfig()))).toBe("solo:basic");
  expect(loadAutoCombatConfig().firstSlotOnly).toBe(false);
  expect(combatSlots(loadAutoCombatConfig())).toBe("char:ruby,char:han_youyou,char:anais");
});
