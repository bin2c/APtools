// Concurrent callers share one attempt. Both success and failure allow a retry.
export function singleFlight(task: () => Promise<void>) {
  let pending: Promise<void> | undefined;
  return () => {
    pending ??= task().finally(() => {
      pending = undefined;
    });
    return pending;
  };
}
