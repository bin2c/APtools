let activeAudioCtx: AudioContext | null = null;
let stopTimer: number | null = null;

function getAudioContext(): AudioContext | null {
  if (typeof window === "undefined") return null;
  const Ctx = window.AudioContext || (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
  if (!Ctx) return null;
  if (!activeAudioCtx || activeAudioCtx.state === "closed") {
    activeAudioCtx = new Ctx();
  }
  if (activeAudioCtx.state === "suspended") {
    void activeAudioCtx.resume();
  }
  return activeAudioCtx;
}

export function stopAlarmSound(): void {
  if (stopTimer !== null) {
    window.clearTimeout(stopTimer);
    stopTimer = null;
  }
}

export function playBuiltinSound(
  soundId: string,
  volumePercent = 80,
  repeatCount = 1,
): void {
  const ctx = getAudioContext();
  if (!ctx) return;
  stopAlarmSound();

  const gainLevel = Math.max(0.05, Math.min(1, volumePercent / 100)) * 0.25;
  const patterns: Record<string, number[]> = {
    "builtin:rare-alert": [880, 1174.66, 1567.98, 1760],
    "builtin:chime": [659.25, 880, 1046.5],
    "builtin:soft-bell": [523.25, 659.25],
  };
  const notes = patterns[soundId] ?? patterns["builtin:chime"];
  const cycles = Math.max(1, Math.min(5, repeatCount));

  const playCycle = (cycleIndex: number) => {
    const now = ctx.currentTime;
    notes.forEach((freq, idx) => {
      const osc = ctx.createOscillator();
      const gain = ctx.createGain();
      osc.type = soundId === "builtin:rare-alert" ? "triangle" : "sine";
      osc.frequency.setValueAtTime(freq, now + idx * 0.11);

      gain.gain.setValueAtTime(0.0001, now + idx * 0.11);
      gain.gain.exponentialRampToValueAtTime(gainLevel, now + idx * 0.11 + 0.02);
      gain.gain.exponentialRampToValueAtTime(0.0001, now + idx * 0.11 + 0.34);

      osc.connect(gain);
      gain.connect(ctx.destination);
      osc.start(now + idx * 0.11);
      osc.stop(now + idx * 0.11 + 0.36);
    });

    if (cycleIndex + 1 < cycles) {
      stopTimer = window.setTimeout(() => playCycle(cycleIndex + 1), 620);
    }
  };

  playCycle(0);
}
