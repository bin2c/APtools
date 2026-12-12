import { afterEach, expect, it, vi } from "vitest";
import { nativeBridge } from "@/services/nativeBridge";
import { useAppStore } from "./useAppStore";

const empty = useAppStore.getState().boundWindow;
const bound = { ...empty, bound: true, hwnd: 42, isAlive: true };
afterEach(() => {
  vi.restoreAllMocks();
  useAppStore.setState({ initialized: false, boundWindow: empty });
});

it("shares concurrent polls and skips unchanged snapshots", async () => {
  useAppStore.setState({ initialized: true, boundWindow: bound });
  const check = vi.spyOn(nativeBridge, "getBoundWindowStatus").mockResolvedValue({ ...bound });
  const store = useAppStore.getState();
  await Promise.all([store.pollBoundWindow(), store.pollBoundWindow()]);
  expect(check).toHaveBeenCalledTimes(1);
  expect(useAppStore.getState()).toBe(store);
  await store.pollBoundWindow();
  expect(check).toHaveBeenCalledTimes(2);
});

it("ignores stale status after manual unbind and resumes polling on rebind", async () => {
  useAppStore.setState({ initialized: true, boundWindow: bound });
  const store = useAppStore.getState();
  let finish!: () => void;
  const check = vi.spyOn(nativeBridge, "getBoundWindowStatus")
    .mockResolvedValue(bound)
    .mockImplementationOnce(() => new Promise(resolve => { finish = () => resolve(bound); }));
  vi.spyOn(nativeBridge, "bindGameWindow").mockResolvedValueOnce(empty).mockResolvedValue(bound);
  const discover = vi.spyOn(nativeBridge, "listGameWindows").mockResolvedValue([]);
  const originalNotify = store.notify;
  useAppStore.setState({ notify: vi.fn() });
  try {
    const pending = store.pollBoundWindow();
    await store.bindWindow(null);
    finish();
    await pending;
    expect(useAppStore.getState().boundWindow.bound).toBe(false);
    await store.pollBoundWindow();
    expect(discover).not.toHaveBeenCalled();
    await store.bindWindow(42);
    await store.pollBoundWindow();
    expect(check).toHaveBeenCalledTimes(2);
  } finally {
    useAppStore.setState({ notify: originalNotify });
  }
});
