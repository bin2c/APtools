export class EggClicks {
  private pending?: { id: number; timer: number };
  private last?: number;

  cancel() {
    if (this.pending) window.clearTimeout(this.pending.timer);
    this.pending = undefined;
    this.last = undefined;
  }

  press(id: number, detail: number, single: () => void, double: () => void) {
    const twice = this.pending?.id === id || (this.last === id && detail > 1 && detail % 2 === 0);
    this.cancel();
    if (twice) {
      double();
      return;
    }
    this.last = id;
    this.pending = { id, timer: window.setTimeout(() => {
      this.pending = undefined;
      single();
    }, 300) };
  }
}

export const trackingKey = (eggKey: string) => "map_tracking:" + eggKey;
export function readTracking(key: string) {
  const raw = localStorage.getItem(trackingKey(key));
  return raw === null ? null : Number(raw);
}
export function writeTracking(key: string, id: number | null) {
  if (id === null) localStorage.removeItem(trackingKey(key));
  else localStorage.setItem(trackingKey(key), String(id));
}
