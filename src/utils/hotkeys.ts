export const modifiers = ["", "Ctrl", "Alt", "Shift", "Ctrl+Alt", "Ctrl+Shift", "Alt+Shift", "Ctrl+Alt+Shift"];
export const functionKeys = Array.from({ length: 12 }, (_, i) => "F" + (i + 1));
export const extraKeys = Array.from("ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789");

export function matchesKey(e: KeyboardEvent, shortcut: string) {
  if (e.metaKey || e.repeat || e.isComposing) return false;
  const key = e.code?.replace(/^(Key|Digit)/, "") || e.key.toUpperCase();
  return [e.ctrlKey && "Ctrl", e.altKey && "Alt", e.shiftKey && "Shift", key]
    .filter(Boolean).join("+").toUpperCase() === shortcut.toUpperCase();
}

export function shortcutError(keys: string[]) {
  if (new Set(keys.map(k => k.toUpperCase())).size !== keys.length) return "快捷键重复，请为每项选择不同按键";
  const blocked = keys.find(k => ["Alt+F4", "Ctrl+S", "Ctrl+Z", "Ctrl+Y", "Ctrl+W", "Ctrl+R", "Ctrl+F4", "Ctrl+Shift+Esc"].includes(k));
  return blocked ? blocked + " 与窗口或地图操作冲突" : "";
}
