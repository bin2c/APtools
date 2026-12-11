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

pub struct MapOverlayManager {
    enabled: Arc<AtomicBool>,
    data: Arc<Mutex<serde_json::Value>>,
    follower_running: Arc<AtomicBool>,
}

impl MapOverlayManager {
    pub fn new() -> Self {
        Self {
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

    pub fn set_enabled(&self, app: &AppHandle, enabled: bool) -> bool {
        self.enabled.store(enabled, Ordering::SeqCst);
        let _ = app.emit("map-overlay-state", self.snapshot());
        if !enabled {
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
            let enabled_flag = Arc::clone(&self.enabled);
            let running_flag = Arc::clone(&self.follower_running);
            let app_handle = app.clone();
            std::thread::spawn(move || {
                let mut last_rect: Option<(i32, i32, i32, i32)> = None;
                let mut is_shown = false;
                let mut topmost_tick: u32 = 0;

                while enabled_flag.load(Ordering::SeqCst) {
                    let target_hwnd = app_handle
                        .try_state::<crate::AppState>()
                        .and_then(|st| st.bound_hwnd.lock().ok().and_then(|g| *g))
                        .unwrap_or(0);

                    let client_rect = window_mgr::get_client_screen_rect(target_hwnd);
                    match client_rect {
                        Some(r) => {
                            let tuple = (r.left, r.top, r.width, r.height);
                            topmost_tick = topmost_tick.wrapping_add(1);
                            let geometry_changed = !is_shown || last_rect != Some(tuple);
                            let periodic_topmost = topmost_tick % 10 == 0;
                            if geometry_changed || periodic_topmost {
                                last_rect = Some(tuple);
                                is_shown = true;
                                let app_ui = app_handle.clone();
                                let _ = app_handle.run_on_main_thread(move || {
                                    if let Some(win) = app_ui.get_webview_window("map-overlay") {
                                        if geometry_changed {
                                            let _ = win.set_ignore_cursor_events(true);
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
                                                false,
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

                    std::thread::sleep(Duration::from_millis(120));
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
