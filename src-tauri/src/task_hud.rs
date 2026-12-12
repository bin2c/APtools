use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};

use serde::{Deserialize, Serialize};
use tauri::{AppHandle, Emitter, Manager, PhysicalPosition, PhysicalSize, WebviewUrl, WebviewWindowBuilder};

use crate::window_mgr;

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
#[serde(rename_all = "camelCase")]
pub struct TaskHudPayload {
    pub visible: bool,
    pub task_key: String,
    pub title: String,
    pub detail: String,
}

#[derive(Debug, Clone)]
struct HudInternalState {
    payload: TaskHudPayload,
    game_hwnd: Option<isize>,
}

impl Default for HudInternalState {
    fn default() -> Self {
        Self {
            payload: TaskHudPayload::default(),
            game_hwnd: None,
        }
    }
}

pub struct TaskHudManager {
    label: &'static str,
    state: Arc<Mutex<HudInternalState>>,
}

impl TaskHudManager {
    pub fn new() -> Self {
        Self::for_window("task-hud")
    }

    pub fn for_window(label: &'static str) -> Self {
        Self {
            label,
            state: Arc::new(Mutex::new(HudInternalState::default())),
        }
    }

    fn event_name(&self) -> &'static str {
        if self.label == "star-hud" { "star-hud-update" } else { "task-hud-update" }
    }

    pub fn snapshot(&self) -> TaskHudPayload {
        self.state
            .lock()
            .map(|g| g.payload.clone())
            .unwrap_or_default()
    }

    /// Pre-create the hidden HUD window during Tauri `setup()` to avoid the Windows WebView2
    /// COM STA deadlock caused by calling `WebviewWindowBuilder::build()` inside IPC / `run_on_main_thread`.
    pub fn precreate_hidden(app: &AppHandle) {
        Self::create_hidden(app, "task-hud", "index.html#/task-hud");
        Self::create_hidden(app, "star-hud", "index.html#/task-hud/star");
    }

    fn create_hidden(app: &AppHandle, label: &'static str, url: &str) {
        if app.get_webview_window(label).is_some() {
            return;
        }
        let _ = WebviewWindowBuilder::new(
            app,
            label,
            WebviewUrl::App(url.into()),
        )
        .title("APtools 任务状态")
        .decorations(false)
        .transparent(true)
        .always_on_top(true)
        .skip_taskbar(true)
        .resizable(false)
        .focusable(false)
        .shadow(false)
        .inner_size(480.0, 56.0)
        .visible(false)
        .build();
    }

    /// Destroy the hidden HUD window when the main window is truly closing so the app exits cleanly.
    pub fn destroy(app: &AppHandle) {
        for label in ["task-hud", "star-hud"] {
            if let Some(hud_win) = app.get_webview_window(label) {
                let _ = hud_win.destroy();
            }
        }
    }

    /// Minimize the main window ONLY when it sits on the same monitor and overlaps the game window.
    /// On dual-monitor setups, leaves APtools visible on the secondary screen.
    pub fn minimize_main_if_needed(&self, app: &AppHandle, game_hwnd: Option<isize>) -> bool {
        let Some(win) = app.get_webview_window("main") else {
            return false;
        };
        if win.is_minimized().unwrap_or(false) {
            return false;
        }
        let app_hwnd = win.hwnd().map(|h| h.0 as isize).unwrap_or(0);
        let target_game = game_hwnd.unwrap_or(0);
        if target_game != 0 && !window_mgr::should_minimize_for_game(app_hwnd, target_game) {
            return false;
        }
        let _ = win.minimize();
        std::thread::sleep(std::time::Duration::from_millis(180));
        true
    }

    pub fn is_main_backgrounded(&self, app: &AppHandle, game_hwnd: Option<isize>) -> bool {
        let Some(win) = app.get_webview_window("main") else {
            return true;
        };
        if win.is_minimized().unwrap_or(false) || !win.is_visible().unwrap_or(true) {
            return true;
        }
        if let Some(gh) = game_hwnd.filter(|&h| h != 0) {
            let app_hwnd = win.hwnd().map(|h| h.0 as isize).unwrap_or(0);
            if window_mgr::should_minimize_for_game(app_hwnd, gh) && !win.is_focused().unwrap_or(false) {
                return true;
            }
        }
        false
    }

    pub fn restore_main_if_needed(app: &AppHandle, flag: &AtomicBool) {
        if flag.swap(false, Ordering::SeqCst) {
            if let Some(win) = app.get_webview_window("main") {
                let _ = win.unminimize();
                let _ = win.show();
                let _ = win.set_focus();
            }
        }
    }

    pub fn show(&self, app: &AppHandle, game_hwnd: Option<isize>, task_key: &str, title: &str, detail: &str) {
        let payload = TaskHudPayload {
            visible: true,
            task_key: task_key.to_string(),
            title: title.to_string(),
            detail: detail.to_string(),
        };
        let mut already_visible_same = false;
        if let Ok(mut g) = self.state.lock() {
            if g.payload.visible
                && g.payload.task_key == task_key
                && g.payload.title == title
                && (game_hwnd.is_none() || g.game_hwnd == game_hwnd)
            {
                already_visible_same = true;
            }
            g.payload = payload.clone();
            if game_hwnd.is_some() {
                g.game_hwnd = game_hwnd;
            }
        }
        let _ = app.emit(self.event_name(), &payload);

        // If the HUD is already shown for this exact task, only update its text via event
        // instead of repeatedly dispatching Win32/WebView2 calls to the main thread.
        if already_visible_same {
            return;
        }

        let label = self.label;
        let app_handle = app.clone();
        let target_hwnd = game_hwnd.unwrap_or(0);
        let interactive = task_key == "star_alert";
        let _ = app.run_on_main_thread(move || {
            let Some(hud_win) = app_handle.get_webview_window(label) else {
                return;
            };
            let work = window_mgr::get_monitor_work_area(target_hwnd);
            // Resolve DPI scale from the monitor that actually contains the game window work area
            let scale = app_handle
                .available_monitors()
                .ok()
                .and_then(|monitors| {
                    monitors.into_iter().find(|m| {
                        let pos = m.position();
                        let size = m.size();
                        let cx = work.left + work.width / 2;
                        let cy = work.top + 40;
                        cx >= pos.x
                            && cx < pos.x + size.width as i32
                            && cy >= pos.y
                            && cy < pos.y + size.height as i32
                    })
                })
                .map(|m| m.scale_factor())
                .or_else(|| {
                    app_handle
                        .get_webview_window("main")
                        .and_then(|w| w.scale_factor().ok())
                })
                .unwrap_or(1.0);
            let logical_w = if interactive { 520.0_f64 } else { 480.0_f64 };
            let logical_h = 56.0_f64;
            let phys_w = (logical_w * scale).round() as i32;
            let phys_h = (logical_h * scale).round() as i32;
            let x = work.left + (work.width - phys_w) / 2;
            // Reserve the first 56 logical pixels plus a gap for task progress.
            let offset = if interactive { 80.0_f64 } else { 10.0_f64 };
            let y = work.top + (offset * scale).round() as i32;

            let _ = hud_win.set_size(PhysicalSize::new(phys_w.max(320) as u32, phys_h.max(44) as u32));
            let _ = hud_win.set_position(PhysicalPosition::new(x, y));
            let _ = hud_win.set_ignore_cursor_events(!interactive);
            let _ = hud_win.show();
            #[cfg(windows)]
            if let Ok(raw_hwnd) = hud_win.hwnd() {
                window_mgr::make_hud_noactivate_topmost(
                    raw_hwnd.0 as isize,
                    x,
                    y,
                    phys_w,
                    phys_h,
                    interactive,
                );
            }
        });
    }

    pub fn update_detail_if_active(&self, app: &AppHandle, task_key: &str, detail: &str) {
        let maybe_payload = {
            let Ok(mut g) = self.state.lock() else {
                return;
            };
            if !g.payload.visible || g.payload.task_key != task_key {
                return;
            }
            g.payload.detail = detail.to_string();
            g.payload.clone()
        };
        let _ = app.emit(self.event_name(), &maybe_payload);
    }

    pub fn hide_for_key(&self, app: &AppHandle, task_key: &str) {
        let should_hide = {
            let Ok(mut g) = self.state.lock() else {
                return;
            };
            if !g.payload.visible || g.payload.task_key != task_key {
                return;
            }
            g.payload.visible = false;
            g.payload.task_key.clear();
            true
        };
        if !should_hide {
            return;
        }
        let hidden = TaskHudPayload::default();
        let _ = app.emit(self.event_name(), &hidden);
        let label = self.label;
        let app_handle = app.clone();
        let _ = app.run_on_main_thread(move || {
            if let Some(hud_win) = app_handle.get_webview_window(label) {
                let _ = hud_win.hide();
            }
        });
    }

    pub fn hide_all(&self, app: &AppHandle) {
        if let Ok(mut g) = self.state.lock() {
            if !g.payload.visible {
                return;
            }
            g.payload = TaskHudPayload::default();
        }
        let hidden = TaskHudPayload::default();
        let _ = app.emit(self.event_name(), &hidden);
        let label = self.label;
        let app_handle = app.clone();
        let _ = app.run_on_main_thread(move || {
            if let Some(hud_win) = app_handle.get_webview_window(label) {
                let _ = hud_win.hide();
            }
        });
    }
}
