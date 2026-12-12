import { expect, test } from "vitest";
import { matchesKey, shortcutError } from "./hotkeys";

test("exact modifiers and no repeat", () => {
  const e = { code: "KeyP", ctrlKey: true, shiftKey: true } as KeyboardEvent;
  expect(matchesKey(e, "Ctrl+Shift+P")).toBe(true);
  expect(matchesKey(e, "Ctrl+P")).toBe(false);
  expect(matchesKey({ ...e, repeat: true } as KeyboardEvent, "Ctrl+Shift+P")).toBe(false);
});
test("reject duplicates and reserved keys", () => {
  expect(shortcutError(["F9", "F9", "F11"])).toBeTruthy();
  expect(shortcutError(["Ctrl+S"])).toBeTruthy();
  expect(shortcutError(["F10", "F9", "Ctrl+Shift+F12"])).toBe("");
});
