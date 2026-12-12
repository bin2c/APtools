// Subscribe first to avoid a gap. Events take precedence over a late initial read.
export function subscribeSnapshot<T>(
  subscribe: (receive: (value: T) => void) => Promise<() => void>,
  read: () => Promise<T | undefined>,
  apply: (value: T) => void,
) {
  let disposed = false;
  let received = false;
  let off: (() => void) | undefined;

  async function start() {
    try {
      off = await subscribe(value => {
        if (disposed) return;
        received = true;
        apply(value);
      });
    } catch (error) {
      console.warn("订阅窗口事件失败", error);
    }
    if (disposed) return off?.();
    if (received) return;
    const initial = await read();
    if (!disposed && !received && initial !== undefined) apply(initial);
  }

  void start().catch(error => console.warn("读取窗口初始状态失败", error));
  return () => {
    disposed = true;
    off?.();
  };
}
