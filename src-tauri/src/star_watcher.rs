use std::io::{BufRead, BufReader, Write};
use std::path::PathBuf;
use std::process::{Child, ChildStdin, Command, Stdio};
use std::sync::Mutex;
use std::thread;

use tauri::{AppHandle, Emitter, Manager};

use crate::db::current_game_day_bjt;
use crate::models::LivePositionSnapshot;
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

fn detection_map_position(
    live: LivePositionSnapshot,
    detection_hwnd: Option<isize>,
    event_seconds: f64,
) -> Option<(String, f64, f64)> {
    if live.state != "tracking"
        || detection_hwnd.is_none()
        || live.hwnd != detection_hwnd
        || !live.sampled_at.is_some_and(|at| (at - event_seconds).abs() <= 2.0)
    {
        return None;
    }
    match (live.region.as_deref(), live.x, live.y) {
        (Some(region @ ("xysg" | "fls" | "xll")), Some(x), Some(y)) if x.is_finite() && y.is_finite() => {
            Some((region.to_string(), x, y))
        }
        _ => None,
    }
}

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
            let mut pending: Option<(String, String, String, String, String, PathBuf)> = None;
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
                if msg_type == "snapshot" || msg_type == "snapshot_error" {
                    let Some((id, uid, day, region, at, root)) = pending.take() else { continue };
                    if val["captureId"].as_str() != Some(id.as_str()) { continue; }
                    if let Some(state) = app.try_state::<AppState>() {
                        let saved = val["filePath"].as_str()
                            .and_then(|file| crate::star_snapshots::resolve_snapshot_path(&root, file).ok())
                            .and_then(|path| {
                                let clean = path
                                    .to_string_lossy()
                                    .strip_prefix(r"\\?\")
                                    .map(|s| s.to_string())
                                    .unwrap_or_else(|| path.to_string_lossy().to_string());
                                state.db.upsert_star_calendar_snapshot_for_uid(
                                    &uid, &day, &region, 1, &clean, "[扫图] 特殊奇波监控 · 星彩证据截图", &at
                                ).ok()
                            });
                        if let Some(snapshot) = saved {
                            let _ = app.emit("star-calendar-snapshots-updated", serde_json::json!({"snapshot": snapshot}));
                        } else {
                            eprintln!("星彩截图未保存，请检查快照目录写入权限和磁盘空间");
                        }
                    }
                    continue;
                }
                if msg_type == "error" {
                    if let Some(state) = app.try_state::<AppState>() {
                        if let Ok(mut mon) = state.star_monitor.lock() {
                            mon.enabled = false;
                            let _ = app.emit("star-alert-triggered", &*mon);
                        }
                    }
                    break;
                }
                if msg_type == "alert" || msg_type == "egg" {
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
                        if already_active && msg_type == "alert" {
                            continue;
                        }
                        let event_time = chrono::Utc::now();
                        let event_seconds = event_time.timestamp_millis() as f64 / 1000.0;
                        let detection_hwnd = val.get("hwnd").and_then(|v| v.as_i64()).map(|hwnd| hwnd as isize);
                        // Give a newly started tracker time to produce a fix for this game window.
                        let position_deadline = std::time::Instant::now() + std::time::Duration::from_secs(2);
                        let position = loop {
                            let live = state.tracker.snapshot();
                            let running = live.running;
                            if let Some(position) = detection_map_position(live, detection_hwnd, event_seconds) {
                                break Some(position);
                            }
                            if !running || std::time::Instant::now() >= position_deadline {
                                break None;
                            }
                            thread::sleep(std::time::Duration::from_millis(100));
                        };
                        let auto_record = state
                            .star_auto_record
                            .load(std::sync::atomic::Ordering::Relaxed);
                        if msg_type == "egg" {
                            if !auto_record {
                                continue;
                            }
                            if let Some((region, x, y)) = position {
                                let scores = val.get("scores").and_then(|scores| scores.as_array());
                                let scores = scores
                                    .map(|items| items.iter().filter_map(|score| score.as_f64()).collect())
                                    .unwrap_or_else(|| vec![conf]);
                                for (index, score) in scores.into_iter().take(9).enumerate() {
                                    let slot = index + 1;
                                    let route = if slot == 1 {
                                        "egg:monitor".to_string()
                                    } else {
                                        format!("egg:{slot}:monitor")
                                    };
                                    crate::star_snapshots::handle_shiny_alert(&app, state.inner(), &serde_json::json!({
                                        "region": region, "mapX": x, "mapY": y, "score": score,
                                        "routeId": route, "routeName": "特殊奇波监控",
                                        "detectedAt": event_time.to_rfc3339(),
                                    }));
                                }
                            } else {
                                eprintln!("已识别奇波蛋，未取得同一游戏窗口的地图位置");
                            }
                            continue;
                        }
                        let today = current_game_day_bjt();
                        if auto_record {
                            if let Some((region, x, y)) = &position {
                                if state
                                    .db
                                    .has_nearby_star_marker_for_day(region, *x, *y, &today, 650.0)
                                    .unwrap_or(false)
                                {
                                    eprintln!(
                                        "星彩监控：({region} {:.0},{:.0}) 与今日已发现的星彩为同一位置，跳过重复记录",
                                        x, y
                                    );
                                    continue;
                                }
                            }
                        }
                        if auto_record {
                            if let Some(id) = val["captureId"].as_str() {
                                let root = crate::star_snapshots::snapshot_root(&state);
                                let region = position.as_ref().map(|p| p.0.as_str()).unwrap_or("unknown");
                                let msg = serde_json::json!({
                                    "cmd": "save_star", "captureId": id, "region": region,
                                    "directory": root, "day": today,
                                    "mapX": position.as_ref().map(|p| p.1),
                                    "mapY": position.as_ref().map(|p| p.2),
                                });
                                if let Ok(mut guard) = state.star_watcher.stdin.lock() {
                                    if let Some(stdin) = guard.as_mut() {
                                        if writeln!(stdin, "{msg}").and_then(|_| stdin.flush()).is_ok() {
                                            pending = Some((id.to_owned(), state.db.get_active_uid(), today.clone(),
                                                            region.to_owned(), event_time.to_rfc3339(), root));
                                        }
                                    }
                                }
                            }
                        }
                        let count = if auto_record {
                            state
                                .db
                                .record_star_detection(
                                    position.as_ref().map(|(region, _, _)| region.as_str()),
                                    position.as_ref().map(|(_, x, _)| *x),
                                    position.as_ref().map(|(_, _, y)| *y),
                                    conf,
                                    &today,
                                )
                                .unwrap_or(1)
                        } else {
                            state
                                .star_monitor
                                .lock()
                                .map(|m| m.today_count)
                                .unwrap_or(0)
                        };
                        if let Ok(mut mon) = state.star_monitor.lock() {
                            mon.enabled = true;
                            mon.alert_active = true;
                            mon.today_count = count;
                            mon.last_confidence = Some(conf);
                            mon.last_region = position.as_ref().map(|(region, _, _)| region.clone());
                            mon.last_detected_at = Some(event_time.to_rfc3339());
                            let _ = app.emit("star-alert-triggered", &*mon);
                        }
                        if auto_record {
                            if let Some((region, x, y)) = position {
                                crate::star_snapshots::handle_shiny_alert(&app, state.inner(), &serde_json::json!({
                                    "region": region,
                                    "mapX": x,
                                    "mapY": y,
                                    "score": conf,
                                    "routeName": "特殊奇波监控",
                                    "detectedAt": event_time.to_rfc3339(),
                                }));
                            }
                        }
                        play_native_star_chime();
                        let game_hwnd = state.bound_hwnd.lock().ok().and_then(|g| *g);
                        let detail = if auto_record {
                            format!(
                                "置信度 {:.0}% · 今日累计 {} 只 · 点确定或恢复跑图后关闭",
                                conf * 100.0,
                                count
                            )
                        } else {
                            format!(
                                "置信度 {:.0}% · 仅提醒（自动记录已关闭，不计数量）",
                                conf * 100.0
                            )
                        };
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

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn detection_requires_a_fresh_position_from_the_same_game_window() {
        let position = LivePositionSnapshot {
            state: "tracking".into(),
            hwnd: Some(123),
            sampled_at: Some(100.0),
            region: Some("fls".into()),
            x: Some(300.0),
            y: Some(400.0),
            ..LivePositionSnapshot::default()
        };
        assert_eq!(
            detection_map_position(position.clone(), Some(123), 100.5),
            Some(("fls".into(), 300.0, 400.0))
        );
        assert!(detection_map_position(position.clone(), Some(456), 100.5).is_none());
        assert!(detection_map_position(position, Some(123), 103.0).is_none());
    }
}
