import { describe, expect, it } from "vitest";
import {
  QUEUE_SHINY_WARN_SUPPRESS_KEY,
  isQueueShinyWarnSuppressed,
  setQueueShinyWarnSuppressed,
} from "./TaskQueuePanel";

function createMemoryStorage() {
  const data = new Map<string, string>();
  return {
    getItem: (key: string) => data.get(key) ?? null,
    setItem: (key: string, value: string) => {
      data.set(key, value);
    },
    removeItem: (key: string) => {
      data.delete(key);
    },
  };
}

describe("Queue shiny reminder preference", () => {
  it("defaults to reminding every time (每次都提醒)", () => {
    const store = createMemoryStorage();
    expect(isQueueShinyWarnSuppressed(store)).toBe(false);
  });

  it("persists 不再提醒 and can be re-enabled", () => {
    const store = createMemoryStorage();
    setQueueShinyWarnSuppressed(true, store);
    expect(store.getItem(QUEUE_SHINY_WARN_SUPPRESS_KEY)).toBe("1");
    expect(isQueueShinyWarnSuppressed(store)).toBe(true);

    setQueueShinyWarnSuppressed(false, store);
    expect(store.getItem(QUEUE_SHINY_WARN_SUPPRESS_KEY)).toBeNull();
    expect(isQueueShinyWarnSuppressed(store)).toBe(false);
  });
});
