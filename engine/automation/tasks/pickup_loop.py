"""Expanding vortex spiral pickup search and [F] glyph verification."""
# Legacy short square (kept for backward compatibility with minimal tap-only mocks).
PICKUP_STEPS = "WDSSAAWWDS"
STEP_HOLD = .15
STEP_SETTLE = .12

# Compact 2-ring spiral (small ~0.6m -> medium ~1.3m).
# Driven in short step-stop pulses so the character stays tightly around the chest/egg spot
# and brakes the instant [F] appears.
PICKUP_SPIRAL: tuple[tuple[str, float], ...] = (
    ("W", 0.12), ("D", 0.12), ("S", 0.24), ("A", 0.24), ("W", 0.24),
    ("D", 0.36), ("S", 0.36), ("A", 0.36), ("W", 0.36),
)


def use_pickup_loop(route, chest, egg):
    return bool(egg or chest)

def _matches_f_shape(mask_patch) -> bool:
    import cv2
    import numpy as np
    g = cv2.resize(mask_patch.astype(np.float32), (12, 16))
    return bool(
        g[:, :5].mean() > .38
        and g[:5, 6:].mean() > .22
        and g[6:11, 5:10].mean() > .16
        and g[11:, 7:].mean() < .24
    )


def f_glyph(image, hint):
    """Verify an F letter glyph in either HUD style:
    1) Legacy white square keycap with a dark F stem + two right arms;
    2) Current dark circular (F) badge with a bright white F stem + two right arms.
    """
    import cv2
    import numpy as np
    x, y = hint.norm_x, hint.norm_y
    h, w = image.shape[:2]
    cx, cy, r = round(x * w), round(y * h), max(12, round(.032 * h))
    y1, y2 = max(0, cy - r), min(h, cy + r + 1)
    x1, x2 = max(0, cx - r), min(w, cx + r + 1)
    patch = image[y1:y2, x1:x2, :3]
    if not patch.size:
        return False
    rcx, rcy = cx - x1, cy - y1
    hsv = cv2.cvtColor(patch, cv2.COLOR_BGR2HSV)

    # Style 1: Legacy white square keycap containing dark F
    white = cv2.inRange(hsv, (0, 0, 180), (179, 75, 255))
    contours, _ = cv2.findContours(white, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    for c in contours:
        u, v, a, b = cv2.boundingRect(c)
        if abs(u + a / 2 - rcx) > a * .22 or abs(v + b / 2 - rcy) > b * .22 or min(a, b) < 8:
            continue
        gray = cv2.cvtColor(patch[v:v + b, u:u + a], cv2.COLOR_BGR2GRAY)
        dark = (gray < float(np.percentile(gray, 80)) * .72).astype(np.uint8)
        for gx, gy, gw, gh, area in cv2.connectedComponentsWithStats(dark)[2][1:]:
            if not (.14 * a <= gw <= .65 * a and .30 * b <= gh <= .80 * b
                    and abs(gx + gw / 2 - a / 2) <= .19 * a and abs(gy + gh / 2 - b / 2) <= .19 * b):
                continue
            if _matches_f_shape(dark[gy:gy + gh, gx:gx + gw]):
                return True

    # Style 2: Current translucent dark circular (F) badge containing bright white F.
    # Local-contrast extraction isolates the white F strokes inside the grey circle even on
    # bright white marble floors or green grass.
    pgray = cv2.cvtColor(patch, cv2.COLOR_BGR2GRAY)
    if float((pgray < 170).mean()) >= 0.05:
        ksize = max(11, (int(round(r * 0.7)) | 1))
        local_bg = cv2.GaussianBlur(pgray.astype(np.float32), (ksize, ksize), 0)
        bright = (
            ((pgray.astype(np.float32) - local_bg) >= 16.0)
            & (pgray >= 150)
            & (hsv[:, :, 1] <= 85)
        ).astype(np.uint8)
        for gx, gy, gw, gh, area in cv2.connectedComponentsWithStats(bright)[2][1:]:
            if area < 12 or gw < 3 or gh < 6 or gh < gw * 0.95:
                continue
            if gw > r * 1.1 or gh > r * 1.3:
                continue
            if abs(gx + gw / 2 - rcx) > r * 0.45 or abs(gy + gh / 2 - rcy) > r * 0.45:
                continue
            if _matches_f_shape(bright[gy:gy + gh, gx:gx + gw] > 0):
                return True
    return False
