use std::collections::HashMap;
use std::io::{BufRead, BufReader, Write};
use std::path::PathBuf;
use std::process::{Child, ChildStdin, Command, Stdio};
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::{Duration, Instant};

use tauri::{AppHandle, Emitter, Manager};

use crate::db::current_game_day_bjt;
use crate::models::LivePositionSnapshot;
use crate::AppState;

pub struct TrackerManager {
    child: Mutex<Option<Child>>,
    stdin: Mutex<Option<ChildStdin>>,
    latest: Arc<Mutex<LivePositionSnapshot>>,
}

impl TrackerManager {
    pub fn new() -> Self {
        Self {
            child: Mutex::new(None),
            stdin: Mutex::new(None),
            latest: Arc::new(Mutex::new(LivePositionSnapshot::default())),
        }
    }

    pub fn snapshot(&self) -> LivePositionSnapshot {
        self.latest
            .lock()
            .map(|g| g.clone())
            .unwrap_or_default()
    }

    fn resolve_engine_paths(app: &AppHandle) -> Result<(PathBuf, PathBuf), String> {
        let script = crate::runtime_paths::resolve_engine_file(Some(app), "live_tracker.py")?;
        let maps = crate::runtime_paths::resolve_engine_dir(Some(app), "maps_cache")?;
        Ok((script, maps))
    }

    pub fn start(&self, app: AppHandle, hwnd: Option<isize>) -> Result<LivePositionSnapshot, String> {
        self.stop();

        let (script_path, maps_dir) = Self::resolve_engine_paths(&app)?;
        let python = crate::runtime_paths::resolve_python_exe(Some(&app));

        let mut cmd = Command::new(&python);
        cmd.arg(&script_path)
            .arg("--maps-dir")
            .arg(&maps_dir)
            .arg("--hwnd")
            .arg(hwnd.unwrap_or(0).to_string())
            .env("PYTHONIOENCODING", "utf-8")
            .env("PYTHONUTF8", "1")
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped());

        #[cfg(windows)]
        {
            use std::os::windows::process::CommandExt;
            const CREATE_NO_WINDOW: u32 = 0x0800_0000;
            cmd.creation_flags(CREATE_NO_WINDOW);
        }

        let mut child = cmd.spawn().map_err(|e| {
            crate::runtime_paths::format_python_spawn_error("启动实时坐标同步引擎", &python, e)
        })?;

        let child_stdin = child.stdin.take();
        let child_stdout = child
            .stdout
            .take()
            .ok_or_else(|| "无法获取定位引擎输出流".to_string())?;
        let child_stderr = child.stderr.take();

        if let Ok(mut guard) = self.child.lock() {
            *guard = Some(child);
        }
        if let Ok(mut guard) = self.stdin.lock() {
            *guard = child_stdin;
        }

        if let Some(stderr_pipe) = child_stderr {
            let latest_err_ref = Arc::clone(&self.latest);
            let app_err = app.clone();
            thread::spawn(move || {
                let reader = BufReader::new(stderr_pipe);
                let mut last_err = String::new();
                for line in reader.lines().map_while(Result::ok) {
                    let trimmed = line.trim();
                    if !trimmed.is_empty() {
                        last_err = trimmed.to_string();
                    }
                }
                if !last_err.is_empty() {
                    if let Ok(mut guard) = latest_err_ref.lock() {
                        if guard.state != "tracking" {
                            guard.message = format!("定位引擎诊断: {last_err}");
                            let _ = app_err.emit("live-position-update", &*guard);
                        }
                    }
                }
            });
        }

        let initial = LivePositionSnapshot {
            running: true,
            state: "starting".to_string(),
            message: "正在初始化小地图定位引擎...".to_string(),
            capture_mode: "WGC".to_string(),
            ..LivePositionSnapshot::default()
        };
        if let Ok(mut guard) = self.latest.lock() {
            *guard = initial.clone();
        }
        let _ = app.emit("live-position-update", &initial);

        let latest_ref = Arc::clone(&self.latest);
        thread::spawn(move || {
            let reader = BufReader::new(child_stdout);
            let mut silent_buf: HashMap<String, Vec<(f64, f64)>> = HashMap::new();
            let mut silent_last: HashMap<String, (f64, f64)> = HashMap::new();
            let mut silent_pending = 0usize;
            let mut silent_flushed_at = Instant::now();
            let flush_silent = |app_handle: &AppHandle, buf: &mut HashMap<String, Vec<(f64, f64)>>| {
                if buf.is_empty() {
                    return;
                }
                if let Some(state) = app_handle.try_state::<AppState>() {
                    let today = current_game_day_bjt();
                    for (reg, pts) in buf.drain() {
                        if !pts.is_empty() {
                            let _ = state.db.append_silent_egg_track_points(&reg, &today, &pts);
                        }
                    }
                } else {
                    buf.clear();
                }
            };
            for line in reader.lines().map_while(Result::ok) {
                let Ok(val) = serde_json::from_str::<serde_json::Value>(&line) else {
                    continue;
                };
                let msg_type = val.get("type").and_then(|v| v.as_str()).unwrap_or("");
                if msg_type == "minimap_egg" {
                    if let Some(state) = app.try_state::<AppState>() {
                        crate::star_snapshots::handle_shiny_alert(&app, state.inner(), &val);
                    }
                    continue;
                }
                if msg_type == "fix" || msg_type == "status" || msg_type == "error" {
                    let mut snap = latest_ref
                        .lock()
                        .map(|g| g.clone())
                        .unwrap_or_default();
                    snap.running = msg_type != "error";
                    snap.state = val
                        .get("state")
                        .and_then(|v| v.as_str())
                        .unwrap_or(if msg_type == "error" { "error" } else { "searching" })
                        .to_string();
                    snap.message = val
                        .get("message")
                        .and_then(|v| v.as_str())
                        .unwrap_or("")
                        .to_string();
                    if let Some(mode) = val.get("captureMode").and_then(|v| v.as_str()) {
                        snap.capture_mode = mode.to_string();
                    }
                    if msg_type == "fix" {
                        snap.region = val.get("region").and_then(|v| v.as_str()).map(String::from);
                        snap.x = val.get("x").and_then(|v| v.as_f64());
                        snap.y = val.get("y").and_then(|v| v.as_f64());
                        snap.heading = val.get("heading").and_then(|v| v.as_f64());
                        snap.confidence = val.get("confidence").and_then(|v| v.as_f64());
                        snap.minimap = val.get("minimap")
                            .and_then(|mm| serde_json::from_value(mm.clone()).ok());
                        if let (Some(reg), Some(px), Some(py)) = (snap.region.as_deref(), snap.x, snap.y) {
                            let conf = snap.confidence.unwrap_or(0.0);
                            if conf >= 0.35
                                && px.is_finite()
                                && py.is_finite()
                                && matches!(reg, "xysg" | "fls" | "xll")
                            {
                                let should_add = match silent_last.get(reg) {
                                    Some(&(lx, ly)) => (px - lx).hypot(py - ly) >= 32.0,
                                    None => true,
                                };
                                if should_add {
                                    silent_last.insert(reg.to_string(), (px, py));
                                    silent_buf.entry(reg.to_string()).or_default().push((px, py));
                                    silent_pending += 1;
                                }
                            }
                        }
                        if silent_pending >= 12
                            || (silent_pending > 0 && silent_flushed_at.elapsed() >= Duration::from_secs(3))
                        {
                            flush_silent(&app, &mut silent_buf);
                            silent_pending = 0;
                            silent_flushed_at = Instant::now();
                        }
                    } else {
                        snap.heading = None;
                        snap.minimap = None;
                    }
                    snap.big_map = val.get("bigMap")
                        .and_then(|bm| serde_json::from_value(bm.clone()).ok());
                    snap.sampled_at = val.get("sampledAt").and_then(|v| v.as_f64());
                    snap.hwnd = val.get("hwnd").and_then(|v| v.as_i64()).map(|hwnd| hwnd as isize);

                    if let Ok(mut guard) = latest_ref.lock() {
                        *guard = snap.clone();
                    }
                    let _ = app.emit("live-position-update", &snap);
                }
            }
            flush_silent(&app, &mut silent_buf);

            let stopped = LivePositionSnapshot {
                running: false,
                state: "idle".to_string(),
                message: "坐标同步已停止".to_string(),
                ..LivePositionSnapshot::default()
            };
            if let Ok(mut guard) = latest_ref.lock() {
                if guard.running {
                    *guard = stopped.clone();
                    let _ = app.emit("live-position-update", &stopped);
                }
            }
        });

        Ok(initial)
    }

    pub fn rebind_hwnd(&self, hwnd: Option<isize>) {
        if let Ok(mut guard) = self.stdin.lock() {
            if let Some(stdin) = guard.as_mut() {
                let cmd = serde_json::json!({ "cmd": "bind", "hwnd": hwnd.unwrap_or(0) });
                let _ = writeln!(stdin, "{cmd}");
                let _ = stdin.flush();
            }
        }
    }

    pub fn stop(&self) {
        if let Ok(mut guard) = self.stdin.lock() {
            if let Some(mut stdin) = guard.take() {
                let _ = writeln!(stdin, "{{\"cmd\":\"stop\"}}");
                let _ = stdin.flush();
            }
        }
        let child_opt = self.child.lock().ok().and_then(|mut guard| guard.take());
        if let Some(child) = child_opt {
            crate::runtime_paths::stop_child_gracefully(child, 300);
        }
        if let Ok(mut guard) = self.latest.lock() {
            *guard = LivePositionSnapshot::default();
        }
    }
}

impl Drop for TrackerManager {
    fn drop(&mut self) {
        self.stop();
    }
}
