import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { EggClicks } from "./eggClicks";

beforeEach(() => { vi.useFakeTimers(); vi.stubGlobal("window", globalThis); });
afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals(); });

it("opens tracking only on single clicks", () => {
  const clicks = new EggClicks(), menu = vi.fn(), picked = vi.fn();
  clicks.press(2, 1, menu, picked);
  expect(menu).not.toHaveBeenCalled();
  vi.advanceTimersByTime(310);
  expect(menu).toHaveBeenCalledOnce();
  expect(picked).not.toHaveBeenCalled();
});

it("double click toggles once without a pending menu", () => {
  const clicks = new EggClicks(), menu = vi.fn(), picked = vi.fn();
  clicks.press(4, 1, menu, picked);
  clicks.press(4, 2, menu, picked);
  vi.runAllTimers();
  expect(picked).toHaveBeenCalledOnce();
  expect(menu).not.toHaveBeenCalled();
});

it("different eggs and map changes do not toggle pickup", () => {
  const clicks = new EggClicks(), menu = vi.fn(), picked = vi.fn();
  clicks.press(4, 1, menu, picked);
  clicks.press(5, 2, menu, picked);
  vi.runAllTimers();
  expect(menu).toHaveBeenCalledOnce();
  clicks.press(8, 1, menu, picked);
  clicks.cancel();
  vi.runAllTimers();
  expect(menu).toHaveBeenCalledOnce();
  expect(picked).not.toHaveBeenCalled();
});
