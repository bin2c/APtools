use std::io::{BufRead, BufReader, Write};
use std::path::PathBuf;
use std::process::{Child, ChildStdin, Command, Stdio};
use std::sync::Mutex;
use std::thread;

use tauri::{AppHandle, Emitter, Manager};

use crate::db::current_game_day_bjt;
use crate::AppState;

#[cfg(windows)]
fn play_native_star_chime() {
    thread::spawn(|| {
        use windows::Win32::System::Diagnostics::Debug::Beep;
        unsafe {
            let _ = Beep(880, 110);
            let _ = Beep(1175, 110);
            let _ = Beep(1568, 220);
        }
    });
}

#[cfg(not(windows))]
fn play_native_star_chime() {}

pub struct StarWatcherManager {
    child: Mutex<Option<Child>>,
    stdin: Mutex<Option<ChildStdin>>,
}

impl StarWatcherManager {
    pub fn new() -> Self {
        Self {
            child: Mutex::new(None),
            stdin: Mutex::new(None),
        }
    }

    fn resolve_paths(app: &AppHandle) -> Result<(PathBuf, PathBuf), String> {
        let script = crate::runtime_paths::resolve_engine_file(Some(app), "star_watcher.py")?;
        let marker = crate::runtime_paths::resolve_engine_file(
            Some(app),
            &PathBuf::from("markers")
                .join("rare-starcolor-lavender.png")
                .to_string_lossy(),
        )?;
        Ok((script, marker))
    }

    pub fn is_running(&self) -> bool {
        if let Ok(mut g) = self.child.lock() {
            if let Some(child) = g.as_mut() {
                return matches!(child.try_wait(), Ok(None));
            }
        }
        false
    }

    pub fn ensure_started(
        &self,
        app: AppHandle,
        hwnd: Option<isize>,
        threshold: f64,
        cooldown_sec: u32,
    ) -> Result<(), String> {
        if self.is_running() {
            self.rebind_hwnd(hwnd);
            return Ok(());
        }
        self.start(app, hwnd, threshold, cooldown_sec)
    }

    pub fn start(
        &self,
        app: AppHandle,
        hwnd: Option<isize>,
        threshold: f64,
        cooldown_sec: u32,
    ) -> Result<(), String> {
        self.stop();
        let (script, marker) = Self::resolve_paths(&app)?;
        let python = crate::runtime_paths::resolve_python_exe(Some(&app));

        let mut cmd = Command::new(&python);
        cmd.arg(&script)
            .arg("--marker")
            .arg(&marker)
            .arg("--hwnd")
            .arg(hwnd.unwrap_or(0).to_string())
            .arg("--threshold")
            .arg(format!("{threshold:.2}"))
            .arg("--cooldown")
            .arg(cooldown_sec.to_string())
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
                "启动特殊奇波后台监控引擎",
                &python,
                e,
            )
        })?;

        let child_stdin = child.stdin.take();
        let child_stdout = child
            .stdout
            .take()
            .ok_or_else(|| "无法获取特殊奇波监控引擎输出流".to_string())?;

        if let Ok(mut g) = self.child.lock() {
            *g = Some(child);
        }
        if let Ok(mut g) = self.stdin.lock() {
            *g = child_stdin;
        }

        thread::spawn(move || {
            let mut reader = BufReader::new(child_stdout);
            let mut buf = Vec::new();
            loop {
                buf.clear();
                match reader.read_until(b'\n', &mut buf) {
                    Ok(0) | Err(_) => break,
                    Ok(_) => {}
                }
                let line = String::from_utf8_lossy(&buf);
                let Ok(val) = serde_json::from_str::<serde_json::Value>(line.trim()) else {
                    continue;
                };
                let msg_type = val.get("type").and_then(|v| v.as_str()).unwrap_or("");
                if msg_type == "error" {
                    if let Some(state) = app.try_state::<AppState>() {
                        if let Ok(mut mon) = state.star_monitor.lock() {
                            mon.enabled = false;
                            let _ = app.emit("star-alert-triggered", &*mon);
                        }
                    }
                    break;
                }
                if msg_type == "alert" {
                    let conf = val
                        .get("confidence")
                        .and_then(|v| v.as_f64())
                        .unwrap_or(0.92);
                    if let Some(state) = app.try_state::<AppState>() {
                        // Do not re-count or re-alert until the user clicks "确定" on the current alert
                        let already_active = state
                            .star_monitor
                            .lock()
                            .map(|m| m.alert_active)
                            .unwrap_or(false);
                        if already_active {
                            continue;
                        }
                        let live = state.tracker.snapshot();
                        let today = current_game_day_bjt();
                        let count = state
                            .db
                            .record_star_detection(
                                live.region.as_deref(),
                                live.x,
                                live.y,
                                conf,
                                &today,
                            )
                            .unwrap_or(1);
                        if let Ok(mut mon) = state.star_monitor.lock() {
                            mon.enabled = true;
                            mon.alert_active = true;
                            mon.today_count = count;
                            mon.last_confidence = Some(conf);
                            mon.last_region = live.region.or_else(|| Some("unknown".to_string()));
                            mon.last_detected_at = Some(chrono::Utc::now().to_rfc3339());
                            let _ = app.emit("star-alert-triggered", &*mon);
                        }
                        play_native_star_chime();
                        let game_hwnd = state.bound_hwnd.lock().ok().and_then(|g| *g);
                        let detail = format!(
                            "置信度 {:.0}% · 今日累计 {} 只 · 点确定后再记下一只",
                            conf * 100.0,
                            count
                        );
                        state.star_hud.show(
                            &app,
                            game_hwnd,
                            "star_alert",
                            "发现特殊奇波（星彩）！",
                            &detail,
                        );
                    }
                }
            }
        });

        Ok(())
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

    pub fn stop(&self) {
        if let Ok(mut g) = self.stdin.lock() {
            if let Some(mut stdin) = g.take() {
                let _ = writeln!(stdin, "{{\"cmd\":\"stop\"}}");
                let _ = stdin.flush();
            }
        }
        let child_opt = self.child.lock().ok().and_then(|mut g| g.take());
        if let Some(child) = child_opt {
            crate::runtime_paths::stop_child_gracefully(child, 300);
        }
    }
}

impl Drop for StarWatcherManager {
    fn drop(&mut self) {
        self.stop();
    }
}
