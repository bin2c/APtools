//! Check a small reward region only after an in-game F press.
use std::sync::atomic::{AtomicBool, Ordering};
use std::time::Duration;

use serde_json::Value;
use tauri::{AppHandle, Emitter, Manager};

use crate::window_mgr;

const EGG_PICKUP_TRIGGER_RADIUS_M: f64 = 65.0;
const ROI_X0: f64 = 0.41;
const ROI_X1: f64 = 0.59;
const ROI_Y0: f64 = 0.50;
const ROI_Y1: f64 = 0.78;

static CHECK_IN_FLIGHT: AtomicBool = AtomicBool::new(false);

struct InFlightGuard;
impl Drop for InFlightGuard {
    fn drop(&mut self) {
        CHECK_IN_FLIGHT.store(false, Ordering::SeqCst);
    }
}

fn region_map_meters(region: &str) -> f64 {
    match region {
        "xysg" => 2100.0,
        "fls" => 2500.0,
        "xll" => 1400.0,
        _ => 2500.0,
    }
}

/// Find the closest unpicked egg discovery in `overlay_data["discoveries"]`
/// within `max_radius_m` of `(px, py)` in `region`.
#[cfg(test)]
pub fn find_nearest_unpicked_egg(
    overlay_data: &Value,
    region: &str,
    px: f64,
    py: f64,
    max_radius_m: f64,
) -> Option<(i64, f64, f64, f64)> {
    let list = overlay_data.get("discoveries")?.as_array()?;
    let px_per_m = 8192.0 / region_map_meters(region);
    let mut best: Option<(f64, i64, f64, f64)> = None;
    for item in list {
        if !item.get("egg").and_then(Value::as_bool).unwrap_or(false) {
            continue;
        }
        if item.get("done").and_then(Value::as_bool).unwrap_or(false) {
            continue;
        }
        if item.get("region").and_then(Value::as_str) != Some(region) {
            continue;
        }
        let (Some(id), Some(mx), Some(my)) = (
            item.get("id").and_then(Value::as_i64),
            item.get("x").and_then(Value::as_f64),
            item.get("y").and_then(Value::as_f64),
        ) else {
            continue;
        };
        let dist_m = ((mx - px).powi(2) + (my - py).powi(2)).sqrt() / px_per_m;
        if dist_m <= max_radius_m && best.map_or(true, |(bd, _, _, _)| dist_m < bd) {
            best = Some((dist_m, id, mx, my));
        }
    }
    best.map(|(dist_m, id, mx, my)| (id, mx, my, dist_m))
}

/// Pure pixel-feature check on the BGRA center ROI `[0.435..0.565 W, 0.525..0.708 H]`.
///
/// Verified against real game captures:
/// - Egg reward modals: `pill_white ~0.63-0.68`, `pill_dark ~0.07-0.11`,
///   `grass_green ~0.52-0.53`, `above_white ~0.27-0.38`.
/// - Normal gameplay / chests / dialogs: `pill_white <= 0.08`, `above_white <= 0.03`.
pub fn is_egg_reward_roi_bgra(bgra: &[u8], width: usize, height: usize) -> bool {
    if width < 24 || height < 24 || bgra.len() < width * height * 4 {
        return false;
    }

    let grass_y0 = 0usize;
    let grass_y1 = ((height as f64 * 0.437).round() as usize).clamp(1, height);
    let grass_x0 = ((width as f64 * 0.154).round() as usize).min(width.saturating_sub(1));
    let grass_x1 = ((width as f64 * 0.846).round() as usize).clamp(grass_x0 + 1, width);

    let above_y0 = ((height as f64 * 0.546).round() as usize).min(height.saturating_sub(1));
    let above_y1 = ((height as f64 * 0.683).round() as usize).clamp(above_y0 + 1, height);

    let pill_y0 = ((height as f64 * 0.765).round() as usize).min(height.saturating_sub(1));
    let pill_y1 = height;

    let mut grass_hits = 0usize;
    let mut grass_total = 0usize;
    for y in grass_y0..grass_y1 {
        let row = y * width * 4;
        for x in grass_x0..grass_x1 {
            let off = row + x * 4;
            let b = bgra[off] as i32;
            let g = bgra[off + 1] as i32;
            let r = bgra[off + 2] as i32;
            grass_total += 1;
            if g >= 135 && (g - b) >= 55 && (g - r) >= 10 {
                grass_hits += 1;
            }
        }
    }
    let grass_ratio = grass_hits as f64 / grass_total.max(1) as f64;
    if grass_ratio < 0.30 {
        return false;
    }

    let mut above_hits = 0usize;
    let mut above_total = 0usize;
    for y in above_y0..above_y1 {
        let row = y * width * 4;
        for x in 0..width {
            let off = row + x * 4;
            let b = bgra[off];
            let g = bgra[off + 1];
            let r = bgra[off + 2];
            above_total += 1;
            if b.min(g).min(r) > 230 {
                above_hits += 1;
            }
        }
    }
    let above_ratio = above_hits as f64 / above_total.max(1) as f64;
    if above_ratio < 0.12 {
        return false;
    }

    let mut pill_white = 0usize;
    let mut pill_dark = 0usize;
    let mut pill_total = 0usize;
    for y in pill_y0..pill_y1 {
        let row = y * width * 4;
        for x in 0..width {
            let off = row + x * 4;
            let b = bgra[off];
            let g = bgra[off + 1];
            let r = bgra[off + 2];
            let mn = b.min(g).min(r);
            let mx = b.max(g).max(r);
            pill_total += 1;
            if mn > 220 && (mx - mn) < 25 {
                pill_white += 1;
            }
            if mx < 150 {
                pill_dark += 1;
            }
        }
    }
    let white_ratio = pill_white as f64 / pill_total.max(1) as f64;
    let dark_ratio = pill_dark as f64 / pill_total.max(1) as f64;
    white_ratio >= 0.45 && (0.03..=0.25).contains(&dark_ratio)
}

#[cfg(windows)]
fn capture_center_roi_bgra(
    client_left: i32,
    client_top: i32,
    client_w: i32,
    client_h: i32,
) -> Option<(Vec<u8>, usize, usize)> {
    use windows::Win32::Foundation::HWND;
    use windows::Win32::Graphics::Gdi::{
        BitBlt, CreateCompatibleBitmap, CreateCompatibleDC, DeleteDC, DeleteObject, GetDC,
        GetDIBits, ReleaseDC, SelectObject, BITMAPINFO, BITMAPINFOHEADER, BI_RGB, DIB_RGB_COLORS,
        SRCCOPY,
    };

    if client_w < 320 || client_h < 240 {
        return None;
    }
    let rx0 = (client_w as f64 * ROI_X0).round() as i32;
    let rx1 = (client_w as f64 * ROI_X1).round() as i32;
    let ry0 = (client_h as f64 * ROI_Y0).round() as i32;
    let ry1 = (client_h as f64 * ROI_Y1).round() as i32;
    let rw = (rx1 - rx0).max(1);
    let rh = (ry1 - ry0).max(1);
    let src_x = client_left + rx0;
    let src_y = client_top + ry0;

    unsafe {
        let screen_dc = GetDC(HWND(std::ptr::null_mut()));
        if screen_dc.is_invalid() {
            return None;
        }
        let mem_dc = CreateCompatibleDC(screen_dc);
        if mem_dc.is_invalid() {
            ReleaseDC(HWND(std::ptr::null_mut()), screen_dc);
            return None;
        }
        let bmp = CreateCompatibleBitmap(screen_dc, rw, rh);
        if bmp.is_invalid() {
            let _ = DeleteDC(mem_dc);
            ReleaseDC(HWND(std::ptr::null_mut()), screen_dc);
            return None;
        }
        let old = SelectObject(mem_dc, bmp);
        let blt_ok = BitBlt(mem_dc, 0, 0, rw, rh, screen_dc, src_x, src_y, SRCCOPY).is_ok();
        SelectObject(mem_dc, old);
        let mut buf = vec![0u8; (rw as usize) * (rh as usize) * 4];
        let mut copied = 0i32;
        if blt_ok {
            let mut bmi = BITMAPINFO {
                bmiHeader: BITMAPINFOHEADER {
                    biSize: std::mem::size_of::<BITMAPINFOHEADER>() as u32,
                    biWidth: rw,
                    biHeight: -rh, // top-down DIB
                    biPlanes: 1,
                    biBitCount: 32,
                    biCompression: BI_RGB.0,
                    ..Default::default()
                },
                ..Default::default()
            };
            copied = GetDIBits(
                mem_dc,
                bmp,
                0,
                rh as u32,
                Some(buf.as_mut_ptr() as *mut _),
                &mut bmi,
                DIB_RGB_COLORS,
            );
        }
        let _ = DeleteObject(bmp);
        let _ = DeleteDC(mem_dc);
        ReleaseDC(HWND(std::ptr::null_mut()), screen_dc);

        if blt_ok && copied == rh {
            Some((buf, rw as usize, rh as usize))
        } else {
            None
        }
    }
}

#[cfg(windows)]
fn is_game_foreground(target_hwnd: isize) -> bool {
    #[link(name = "user32")]
    extern "system" {
        fn GetForegroundWindow() -> isize;
    }
    target_hwnd != 0 && unsafe { GetForegroundWindow() } == target_hwnd
}

fn trace(app: &AppHandle, msg: &str) {
    use std::io::Write;
    let path = app.state::<crate::AppState>().data_dir.join("egg_pickup.log");
    if path.metadata().map(|m| m.len()).unwrap_or(0) > 512_000 {
        let _ = std::fs::rename(&path, path.with_extension("old"));
    }
    if let Ok(mut f) = std::fs::OpenOptions::new().create(true).append(true).open(path) {
        let _ = writeln!(f, "{} {}", chrono::Local::now().format("%F %T%.3f"), msg);
    }
}

#[tauri::command]
pub fn egg_storage_result(app: AppHandle, id: i64, saved: bool) {
    trace(&app, &format!("marker={id} saved={saved}"));
}

fn reward_at_scales(buf: &[u8], w: usize, h: usize, cw: i32, ch: i32) -> bool {
    // Compare both viewport-relative and height-based 16:9 HUD layouts.
    for base in [cw as f64, ch as f64 * 16.0 / 9.0] {
        for scale in [1.0, 0.95, 1.05, 0.9, 1.1, 0.85, 1.15] {
            let width = (base * 0.13 * scale).round() as usize;
            let height = (ch as f64 * 0.183 * scale).round() as usize;
            let top = (ch as f64 * 0.025 * scale).round() as usize;
            if width > w || top+height > h { continue; }
            let left = (w-width)/2;
            let mut crop = Vec::with_capacity(width*height*4);
            for y in top..top+height {
                let off = (y*w+left)*4;
                crop.extend_from_slice(&buf[off..off+width*4]);
            }
            if is_egg_reward_roi_bgra(&crop,width,height) { return true; }
        }
    }
    false
}

#[cfg(windows)]
pub fn maybe_trigger_f_key_egg_check(app: &AppHandle) {
    let state = app.state::<crate::AppState>();
    let live = state.tracker.snapshot();
    let bound = state.bound_hwnd.lock().ok().and_then(|g| *g).filter(|h| *h != 0);
    let Some(hwnd) = bound.or(live.hwnd).filter(|h| is_game_foreground(*h)) else { return };
    if !live.running || live.hwnd.is_some_and(|h| h != hwnd) {
        trace(app,"F tracker inactive or window mismatch");
        return;
    }
    let (Some(region),Some(px),Some(py)) = (live.region,live.x,live.y) else {
        trace(app,"F missing pose");
        return;
    };
    if CHECK_IN_FLIGHT.swap(true, Ordering::SeqCst) { return; }
    let app = app.clone();
    std::thread::spawn(move || {
        let _guard = InFlightGuard;
        let state = app.state::<crate::AppState>();
        let uid = state.db.get_active_uid();
        let day = crate::db::current_game_day_bjt();
        let Ok(rows) = state.db.list_star_map_markers_for_uid(&uid,Some(&day)) else {
            trace(&app,"F database error");
            return;
        };
        let nearest = rows.iter().filter(|m| m.region == region && m.route_id.starts_with("egg:"))
            .map(|m| (m.id, (m.x-px).hypot(m.y-py)*region_map_meters(&region)/8192.0))
            .min_by(|a,b| a.1.total_cmp(&b.1));
        let Some((id,dist)) = nearest.filter(|v| v.1 <= EGG_PICKUP_TRIGGER_RADIUS_M) else {
            trace(&app,"F no nearby egg");
            return;
        };
        trace(&app,&format!("F {region} marker={id} distance={dist:.1}m bound={}",bound.is_some()));
        let mut frames = 0;
        for ms in [90u64,90,100,120,140,160,190,230,260,320,400,500,600] {
            std::thread::sleep(Duration::from_millis(ms));
            if !is_game_foreground(hwnd) { trace(&app,"focus lost"); return; }
            let Some(r) = window_mgr::get_client_screen_rect(hwnd) else { continue };
            let Some((buf,w,h)) = capture_center_roi_bgra(r.left,r.top,r.width,r.height) else { continue };
            frames += 1;
            if !reward_at_scales(&buf,w,h,r.width,r.height) { continue; }
            if state.db.get_active_uid()!=uid || crate::db::current_game_day_bjt()!=day { return; }
            let key = format!("aptools_picked_eggs_v1:{uid}:{day}");
            if state.map_overlay.snapshot().data.pointer("/discoveryKeys/eggs").and_then(Value::as_str)==Some(key.as_str()) {
                state.map_overlay.mark_egg_picked(&app,id);
            }
            let sent = app.emit("egg-auto-picked",serde_json::json!({
                "markerId":id,"discoveryKey":key,"distM":dist,"region":region
            })).is_ok();
            trace(&app,&format!("reward frame={frames} marker={id} sent={sent}"));
            return;
        }
        trace(&app,&format!("reward missed frames={frames}"));
    });
}

#[cfg(test)]
mod tests {
    use super::*;

    fn make_bgra(w: usize, h: usize, fill: [u8; 4]) -> Vec<u8> {
        SelectObject(mem_dc, old);
        let mut buf = vec![0u8; w * h * 4];
        for px in buf.chunks_exact_mut(4) {
            px.copy_from_slice(&fill);
        }
        buf
    }

    #[test]
    fn recognizes_synthetic_egg_reward_roi_and_rejects_plain_scenes() {
        let (w, h) = (100usize, 100usize);
        // Dark gameplay frame -> rejected
        let dark = make_bgra(w, h, [30, 40, 35, 255]);
        assert!(!is_egg_reward_roi_bgra(&dark, w, h));

        // Synthetic egg reward ROI: green grass top + pale halo middle + white pill with dark text bottom
        let mut reward = make_bgra(w, h, [210, 215, 215, 255]);
        for y in 0..44 {
            for x in 15..85 {
                let off = (y * w + x) * 4;
                reward[off..off + 4].copy_from_slice(&[55, 195, 120, 255]); // lush green BGR
            }
        }
        for y in 54..69 {
            for x in 0..w {
                let off = (y * w + x) * 4;
                reward[off..off + 4].copy_from_slice(&[242, 244, 245, 255]); // pale white halo
            }
        }
        for y in 76..100 {
            for x in 0..w {
                let off = (y * w + x) * 4;
                let is_text = (y % 4 == 0) && (x >= 25 && x < 65);
                let col = if is_text {
                    [50, 50, 50, 255]
                } else {
                    [248, 249, 250, 255]
                };
                reward[off..off + 4].copy_from_slice(&col);
            }
        }
        assert!(is_egg_reward_roi_bgra(&reward, w, h));
    }

    #[test]
    fn selects_nearest_unpicked_egg_and_handles_adjacent_mis_snap() {
        let data = serde_json::json!({
            "discoveries": [
                {"id": 1, "region": "fls", "x": 3224.0, "y": 6447.6, "egg": true, "done": true},
                {"id": 2, "region": "fls", "x": 3175.0, "y": 6429.0, "egg": true, "done": false},
                {"id": 3, "region": "fls", "x": 5000.0, "y": 5000.0, "egg": true, "done": false},
                {"id": 4, "region": "fls", "x": 3224.0, "y": 6447.6, "egg": false, "done": false}
            ]
        });
        // Player stands near nest 1 (done) or 20m away on adjacent nest -> picks unpicked #2
        let hit = find_nearest_unpicked_egg(&data, "fls", 3224.0, 6447.6, 65.0).unwrap();
        assert_eq!(hit.0, 2);
        // Far away in open field -> None
        assert!(find_nearest_unpicked_egg(&data, "fls", 1000.0, 1000.0, 65.0).is_none());
    }
}
