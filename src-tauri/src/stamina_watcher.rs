use std::io::{BufRead, BufReader, Write};
use std::path::PathBuf;
use std::process::{Child, ChildStdin, Command, Stdio};
use std::sync::{Arc, Mutex};
use std::thread;

use tauri::{AppHandle, Emitter, Manager};

use crate::models::StaminaSyncStatus;
use crate::AppState;

pub struct StaminaWatcherManager {
    child: Mutex<Option<Child>>,
    stdin: Mutex<Option<ChildStdin>>,
    status: Arc<Mutex<StaminaSyncStatus>>,
}

impl StaminaWatcherManager {
    pub fn new() -> Self {
        Self {
            child: Mutex::new(None),
            stdin: Mutex::new(None),
            status: Arc::new(Mutex::new(StaminaSyncStatus::default())),
        }
    }

    pub fn snapshot(&self) -> StaminaSyncStatus {
        self.status
            .lock()
            .map(|g| g.clone())
            .unwrap_or_default()
    }

    fn resolve_script_path(app: &AppHandle) -> Result<PathBuf, String> {
        crate::runtime_paths::resolve_engine_file(Some(app), "stamina_watcher.py")
    }

    pub fn ensure_started(&self, app: AppHandle, hwnd: Option<isize>) -> Result<StaminaSyncStatus, String> {
        if let Ok(mut g) = self.child.lock() {
            if let Some(child) = g.as_mut() {
                if child.try_wait().ok().flatten().is_none() {
                    drop(g);
                    self.rebind_hwnd(hwnd);
                    return Ok(self.snapshot());
                }
            }
        }
        self.start(app, hwnd)
    }

    pub fn start(&self, app: AppHandle, hwnd: Option<isize>) -> Result<StaminaSyncStatus, String> {
        self.stop();
        let script = Self::resolve_script_path(&app)?;
        let python = crate::runtime_paths::resolve_python_exe(Some(&app));

        let mut cmd = Command::new(&python);
        cmd.arg(&script)
            .arg("--hwnd")
            .arg(hwnd.unwrap_or(0).to_string())
            .env("PYTHONIOENCODING", "utf-8")
            .env("PYTHONUTF8", "1")
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::null());

        #[cfg(windows)]
        {
            use std::os::windows::process::CommandExt;
            const CREATE_NO_WINDOW: u32 = 0x0800_0000;
            cmd.creation_flags(CREATE_NO_WINDOW);
        }

        let mut child = cmd.spawn().map_err(|e| {
            crate::runtime_paths::format_python_spawn_error(
                "启动体力自动校准引擎",
                &python,
                e,
            )
        })?;

        let child_stdin = child.stdin.take();
        let child_stdout = child
            .stdout
            .take()
            .ok_or_else(|| "无法获取体力自动校准输出流".to_string())?;

        if let Ok(mut g) = self.child.lock() {
            *g = Some(child);
        }
        if let Ok(mut g) = self.stdin.lock() {
            *g = child_stdin;
        }
        if let Ok(mut g) = self.status.lock() {
            g.running = true;
            g.state = "watching".to_string();
            g.message = "正在监听游戏窗口以自动校准体力...".to_string();
        }

        let status_ref = Arc::clone(&self.status);
        thread::spawn(move || {
            let reader = BufReader::new(child_stdout);
            for line in reader.lines().map_while(Result::ok) {
                let Ok(val) = serde_json::from_str::<serde_json::Value>(&line) else {
                    continue;
                };
                let ev_type = val.get("type").and_then(|v| v.as_str()).unwrap_or("");
                if ev_type == "calibrated" {
                    let cur = val
                        .get("current")
                        .and_then(|v| v.as_i64())
                        .unwrap_or(0)
                        .clamp(0, 999) as i32;
                    let max_val = val
                        .get("max")
                        .and_then(|v| v.as_i64())
                        .unwrap_or(300) as i32;
                    let raw_text = val
                        .get("rawText")
                        .and_then(|v| v.as_str())
                        .map(|s| s.to_string());
                    let capture_mode = val
                        .get("captureMode")
                        .and_then(|v| v.as_str())
                        .unwrap_or("WGC 后台窗口捕获")
                        .to_string();
                    let now_ms = chrono::Utc::now().timestamp_millis();

                    if let Some(state) = app.try_state::<AppState>() {
                        let mut profile = state.db.load_stamina_profile().unwrap_or_default();
                        let elapsed_ms = now_ms.saturating_sub(profile.anchor_utc_ms).max(0);
                        let interval_ms = i64::from(profile.regen_seconds.max(1)) * 1000;
                        let projected = (i64::from(profile.current_value) + elapsed_ms / interval_ms)
                            .min(i64::from(profile.max_value));
                        if projected != i64::from(cur) || profile.max_value != max_val {
                            profile.current_value = cur;
                            profile.max_value = max_val;
                            profile.regen_seconds = 360;
                            profile.anchor_utc_ms = now_ms;
                            let _ = state.db.save_stamina_profile(&profile);
                            let _ = app.emit("stamina-profile-updated", &profile);
                        }
                    }

                    if let Ok(mut g) = status_ref.lock() {
                        g.running = true;
                        g.state = "calibrated".to_string();
                        g.last_detected_value = Some(cur);
                        g.max_value = max_val;
                        g.last_raw_text = raw_text;
                        g.capture_mode = capture_mode;
                        g.calibrated_at_ms = Some(now_ms);
                        g.message = format!("已自动校准体力：{cur} / {max_val}");
                        let _ = app.emit("stamina-sync-status", &*g);
                    }
                } else if ev_type == "status" {
                    if let Ok(mut g) = status_ref.lock() {
                        g.running = true;
                        g.state = val
                            .get("state")
                            .and_then(|v| v.as_str())
                            .unwrap_or("watching")
                            .to_string();
                        g.message = val
                            .get("message")
                            .and_then(|v| v.as_str())
                            .unwrap_or("")
                            .to_string();
                        if let Some(cm) = val.get("captureMode").and_then(|v| v.as_str()) {
                            g.capture_mode = cm.to_string();
                        }
                        let _ = app.emit("stamina-sync-status", &*g);
                    }
                }
            }

            if let Ok(mut g) = status_ref.lock() {
                if g.running {
                    g.running = false;
                    if g.state != "error" {
                        g.state = "idle".to_string();
                        g.message = "体力自动识别已停止".to_string();
                    }
                    let _ = app.emit("stamina-sync-status", &*g);
                }
            }
        });

        Ok(self.snapshot())
    }

    pub fn rebind_hwnd(&self, hwnd: Option<isize>) {
        if let Ok(mut g) = self.stdin.lock() {
            if let Some(stdin) = g.as_mut() {
                let cmd = serde_json::json!({ "cmd": "bind", "hwnd": hwnd.unwrap_or(0) });
                let _ = writeln!(stdin, "{cmd}");
                let _ = stdin.flush();
            }
        }
    }

    pub fn scan_now(&self) {
        if let Ok(mut g) = self.stdin.lock() {
            if let Some(stdin) = g.as_mut() {
                let _ = writeln!(stdin, "{{\"cmd\":\"scan_now\"}}");
                let _ = stdin.flush();
            }
        }
    }

    pub fn stop(&self) {
        if let Ok(mut g) = self.stdin.lock() {
            if let Some(mut stdin) = g.take() {
                let _ = writeln!(stdin, "{{\"cmd\":\"stop\"}}");
                let _ = stdin.flush();
            }
        }
        let child_opt = self.child.lock().ok().and_then(|mut g| g.take());
        if let Some(child) = child_opt {
            crate::runtime_paths::stop_child_gracefully(child, 400);
        }
        if let Ok(mut g) = self.status.lock() {
            g.running = false;
            g.state = "idle".to_string();
            g.message = "未开启自动校准".to_string();
        }
    }
}

impl Drop for StaminaWatcherManager {
    fn drop(&mut self) {
        self.stop();
    }
}
