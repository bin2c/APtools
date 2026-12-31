import { expect, it, vi } from "vitest";
import { subscribeSnapshot } from "./subscribeSnapshot";

it("does not overwrite events with a late snapshot", async () => {
  let emit!: (n: number) => void;
  let finish!: (n: number) => void;
  const apply = vi.fn();
  const off = vi.fn();
  const stop = subscribeSnapshot<number>(
    async fn => { emit = fn; return off; },
    () => new Promise(resolve => { finish = resolve; }),
    apply,
  );
  await Promise.resolve();
  emit(2);
  finish(1);
  await Promise.resolve();
  stop();
  emit(3);
  expect(apply.mock.calls).toEqual([[2]]);
  expect(off).toHaveBeenCalledTimes(1);
});

it("releases a listener that registered after unmount", async () => {
  const off = vi.fn();
  const read = vi.fn();
  const stop = subscribeSnapshot(async () => off, read, vi.fn());
  stop();
  await Promise.resolve();
  expect(off).toHaveBeenCalledTimes(1);
  expect(read).not.toHaveBeenCalled();
});
