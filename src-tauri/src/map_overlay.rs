use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::time::Duration;

use serde::{Deserialize, Serialize};
use tauri::{AppHandle, Emitter, Manager, PhysicalPosition, PhysicalSize, WebviewUrl, WebviewWindowBuilder};

use crate::window_mgr;

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct MapOverlayState {
    pub enabled: bool,
    pub data: serde_json::Value,
}

impl Default for MapOverlayState {
    fn default() -> Self {
        Self {
            enabled: false,
            data: serde_json::json!({}),
        }
    }
}

// Physical pixel rectangles, relative to the game client. No mouse hooks.
type HitAreas = Arc<Mutex<(std::time::Instant, Vec<[f64; 4]>)>>;

#[tauri::command]
pub fn set_map_hit_areas(window: tauri::WebviewWindow, state: tauri::State<'_, crate::AppState>, areas: Vec<[f64; 4]>) {
    if window.label() != "map-overlay" { return; }
    if let Ok(mut hits) = state.map_overlay.hits.lock() {
        *hits = (std::time::Instant::now(), areas);
    }
}

#[cfg(windows)]
fn hit_test(hits: &HitAreas, game: isize, left: i32, top: i32, previous: bool) -> (bool, bool) {
    #[link(name = "user32")]
    extern "system" {
        fn GetCursorPos(point: *mut [i32; 2]) -> i32;
        fn GetForegroundWindow() -> isize;
        fn GetAsyncKeyState(key: i32) -> i16;
    }
    let Ok(data) = hits.lock() else { return (false, false) };
    if data.1.is_empty() || data.0.elapsed() > Duration::from_millis(1400) { return (false, false); }
    let mut pt = [0i32; 2];
    unsafe {
        if GetForegroundWindow() != game || GetCursorPos(&mut pt) == 0 { return (false, true); }
        // A drag that started in the game remains with the game.
        if GetAsyncKeyState(1) < 0 || GetAsyncKeyState(2) < 0 { return (previous, true); }
    }
    let x = (pt[0] - left) as f64;
    let y = (pt[1] - top) as f64;
    (data.1.iter().any(|[l,t,r,b]| x >= *l && x <= *r && y >= *t && y <= *b), true)
}

pub struct MapOverlayManager {
    hits: HitAreas,
    enabled: Arc<AtomicBool>,
    data: Arc<Mutex<serde_json::Value>>,
    follower_running: Arc<AtomicBool>,
}

impl MapOverlayManager {
    pub fn new() -> Self {
        Self {
            hits: Arc::new(Mutex::new((std::time::Instant::now(), Vec::new()))),
            enabled: Arc::new(AtomicBool::new(false)),
            data: Arc::new(Mutex::new(serde_json::json!({}))),
            follower_running: Arc::new(AtomicBool::new(false)),
        }
    }

    /// Pre-create the hidden transparent click-through overlay window during `setup()`
    /// so showing it later never triggers the Windows WebView2 COM STA deadlock.
    pub fn precreate_hidden(app: &AppHandle) {
        if app.get_webview_window("map-overlay").is_some() {
            return;
        }
        if let Ok(win) = WebviewWindowBuilder::new(
            app,
            "map-overlay",
            WebviewUrl::App("index.html#/map-overlay".into()),
        )
        .title("APtools 小地图覆盖模式")
        .decorations(false)
        .transparent(true)
        .always_on_top(true)
        .skip_taskbar(true)
        .resizable(false)
        .focusable(false)
        .shadow(false)
        .inner_size(1280.0, 720.0)
        .visible(false)
        .build()
        {
            let _ = win.set_ignore_cursor_events(true);
        }
    }

    pub fn destroy(app: &AppHandle) {
        if let Some(win) = app.get_webview_window("map-overlay") {
            let _ = win.destroy();
        }
    }

    pub fn is_enabled(&self) -> bool {
        self.enabled.load(Ordering::Relaxed)
    }

    pub fn snapshot(&self) -> MapOverlayState {
        let data = self
            .data
            .lock()
            .map(|g| g.clone())
            .unwrap_or_else(|_| serde_json::json!({}));
        MapOverlayState {
            enabled: self.enabled.load(Ordering::Relaxed),
            data,
        }
    }

    pub fn update_data(&self, app: &AppHandle, payload: serde_json::Value) {
        if let Ok(mut g) = self.data.lock() {
            *g = payload.clone();
        }
        let _ = app.emit("map-overlay-data", &payload);
    }

    /// Flip `done = true` on `marker_id` inside cached overlay discoveries and broadcast
    /// immediately so M Big Map and 2x Minimap update even if MapAssistantView is inactive.
    pub fn mark_egg_picked(&self, app: &AppHandle, marker_id: i64) -> bool {
        let updated = {
            let Ok(mut g) = self.data.lock() else {
                return false;
            };
            let mut changed = false;
            if let Some(list) = g.get_mut("discoveries").and_then(|v| v.as_array_mut()) {
                for item in list.iter_mut() {
                    if item.get("egg").and_then(|v| v.as_bool()) == Some(true)
                        && item.get("id").and_then(|v| v.as_i64()) == Some(marker_id)
                        && item.get("done").and_then(|v| v.as_bool()) != Some(true)
                    {
                        item["done"] = serde_json::json!(true);
                        changed = true;
                    }
                }
            }
            if changed {
                Some(g.clone())
            } else {
                None
            }
        };
        if let Some(payload) = updated {
            let _ = app.emit("map-overlay-data", &payload);
            return true;
        }
        false
    }

    pub fn set_enabled(&self, app: &AppHandle, enabled: bool) -> bool {
        self.enabled.store(enabled, Ordering::SeqCst);
        let _ = app.emit("map-overlay-state", self.snapshot());
        if !enabled {
            if let Ok(mut hits) = self.hits.lock() { hits.1.clear(); }
            let app_hide = app.clone();
            let _ = app.run_on_main_thread(move || {
                if let Some(win) = app_hide.get_webview_window("map-overlay") {
                    let _ = win.hide();
                }
            });
            return false;
        }

        // Start a single background geometry follower thread while overlay is enabled
        if !self.follower_running.swap(true, Ordering::SeqCst) {
            let hits = self.hits.clone();
            let enabled_flag = Arc::clone(&self.enabled);
            let running_flag = Arc::clone(&self.follower_running);
            let app_handle = app.clone();
            std::thread::spawn(move || {
                let mut last_rect: Option<(i32, i32, i32, i32)> = None;
                let mut is_shown = false;
                let mut interactive = false;
                let mut topmost_tick: u32 = 0;

                while enabled_flag.load(Ordering::SeqCst) {
                    let target_hwnd = app_handle
                        .try_state::<crate::AppState>()
                        .and_then(|st| st.bound_hwnd.lock().ok().and_then(|g| *g))
                        .unwrap_or(0);

                    let mut polling = false;
                    let client_rect = window_mgr::get_client_screen_rect(target_hwnd);
                    match client_rect {
                        Some(r) => {
                            let tuple = (r.left, r.top, r.width, r.height);
                            topmost_tick = topmost_tick.wrapping_add(1);
                            let geometry_changed = !is_shown || last_rect != Some(tuple);
                            #[cfg(windows)]
                            let (accept, fast) = hit_test(&hits, target_hwnd, r.left, r.top, interactive);
                            #[cfg(not(windows))]
                            let (accept, fast) = (false, false);
                            polling = fast;
                            let changed = interactive != accept;
                            interactive = accept;
                            let periodic_topmost = topmost_tick % (if fast { 100 } else { 10 }) == 0;
                            if changed || geometry_changed || periodic_topmost {
                                last_rect = Some(tuple);
                                is_shown = true;
                                let app_ui = app_handle.clone();
                                let _ = app_handle.run_on_main_thread(move || {
                                    if let Some(win) = app_ui.get_webview_window("map-overlay") {
                                        if changed || geometry_changed {
                                            let _ = win.set_ignore_cursor_events(!accept);
                                        }
                                        if geometry_changed {
                                            let _ = win.set_size(PhysicalSize::new(
                                                r.width.max(320) as u32,
                                                r.height.max(180) as u32,
                                            ));
                                            let _ = win.set_position(PhysicalPosition::new(r.left, r.top));
                                            let _ = win.show();
                                        }
                                        #[cfg(windows)]
                                        if let Ok(raw_hwnd) = win.hwnd() {
                                            window_mgr::make_hud_noactivate_topmost(
                                                raw_hwnd.0 as isize,
                                                r.left,
                                                r.top,
                                                r.width,
                                                r.height,
                                                accept,
                                            );
                                        }
                                    }
                                });
                            }
                        }
                        None => {
                            if is_shown {
                                is_shown = false;
                                last_rect = None;
                                let app_ui = app_handle.clone();
                                let _ = app_handle.run_on_main_thread(move || {
                                    if let Some(win) = app_ui.get_webview_window("map-overlay") {
                                        let _ = win.hide();
                                    }
                                });
                            }
                        }
                    }

                    std::thread::sleep(Duration::from_millis(if polling { 12 } else { 120 }));
                }

                // Ensure hidden on exit
                let app_ui = app_handle.clone();
                let _ = app_handle.run_on_main_thread(move || {
                    if let Some(win) = app_ui.get_webview_window("map-overlay") {
                        let _ = win.hide();
                    }
                });
                running_flag.store(false, Ordering::SeqCst);
            });
        }

        true
    }
}
