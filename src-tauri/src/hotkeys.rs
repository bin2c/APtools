use std::sync::atomic::{AtomicU32, Ordering};

// Low byte = virtual key, upper bits = Ctrl, Alt, Shift.
static PAUSE: AtomicU32 = AtomicU32::new(0x7b);

fn parse(value: &str) -> Option<u32> {
    let mut parts = value.split('+').map(str::trim);
    let key = parts.next_back()?.to_ascii_uppercase();
    let mut mask = 0;
    for modifier in parts {
        let bit = match modifier.to_ascii_lowercase().as_str() {
            "ctrl" => 256,
            "alt" => 512,
            "shift" => 1024,
            _ => return None,
        };
        if mask & bit != 0 { return None; }
        mask |= bit;
    }
    let code = match key.as_bytes() {
        [c] if mask != 0 && c.is_ascii_alphanumeric() => *c as u32,
        _ => 0x6f + key.strip_prefix('F')?.parse::<u32>().ok().filter(|n| (1..=12).contains(n))?,
    };
    Some(code | mask)
}

pub fn configure(key: &str) {
    PAUSE.store(parse(key).unwrap_or(0x7b), Ordering::Relaxed);
}

pub fn pressed(down: impl Fn(i32) -> bool) -> bool {
    let key = PAUSE.load(Ordering::Relaxed);
    let has_mods = (key & !255) != 0;
    if !down((key & 255) as i32) || down(0x5b) || down(0x5c) {
        return false;
    }
    if !has_mods {
        // Bare function key (e.g. F12): NEVER let synthetic Shift (sprint) or Ctrl (fly descend)
        // held by the automation engine block emergency stop!
        return true;
    }
    down(0x11) == (key & 256 != 0)
        && down(0x12) == (key & 512 != 0)
        && down(0x10) == (key & 1024 != 0)
}

#[test]
fn pause_binding() {
    assert_eq!(parse("F12"), Some(0x7b));
    assert_eq!(parse("Alt+F8"), Some(512 + 0x77));
    assert_eq!(parse("Ctrl+Shift+P"), Some(1280 + 80));
    for invalid in ["F13", "F0", "A", "Ctrl+Ctrl+B", "Alt+"] {
        assert_eq!(parse(invalid), None);
    }
    configure("Ctrl+Shift+F12");
    assert!(!pressed(|k| k == 0x7b));
    assert!(pressed(|k| [0x11, 0x10, 0x7b].contains(&k)));
    configure("F12");
    // Bare F12 must still fire even when Shift/Ctrl are held by the automation engine.
    assert!(pressed(|k| [0x10, 0x7b].contains(&k)));
    assert!(pressed(|k| [0x11, 0x7b].contains(&k)));
    assert!(!pressed(|k| [0x5b, 0x7b].contains(&k)));
}
