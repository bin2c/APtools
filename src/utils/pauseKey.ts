import { listen } from "@tauri-apps/api/event";
import { nativeBridge } from "@/services/nativeBridge";
import { subscribeSnapshot } from "./subscribeSnapshot";

// Overlay windows have their own React store. Read once and follow saved changes.
export function subscribePauseKey(apply: (key: string) => void) {
  return subscribeSnapshot<string>(
    receive => listen<string>("pause-key-changed", ev => receive(ev.payload)),
    async () => (await nativeBridge.loadSettings()).hotkeyEmergencyStop,
    apply,
  );
}
