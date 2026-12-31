//! Host state, runner command construction and Tauri commands for automation sessions.

use crate::session_mgr::{
    new_session_id, CapabilityReport, LaunchSpec, SessionInfo, SessionManager,
};
use crate::AppState;
use serde::Deserialize;
use serde_json::Value;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, OnceLock};
use std::thread;
use std::time::Duration;
use tauri::Manager;

static GLOBAL: OnceLock<Arc<SessionManager>> = OnceLock::new();
static WATCHDOG_STARTED: AtomicBool = AtomicBool::new(false);

pub(crate) fn app_data_dir(app: &tauri::AppHandle) -> PathBuf {
    app.path().app_data_dir().unwrap_or_else(|_| PathBuf::from("aptools_data"))
}

fn session_progress(message: &Value) -> Option<String> {
    let is_paused = message.get("state").and_then(Value::as_str) == Some("paused")
        || message.get("breakpointPaused").and_then(Value::as_bool) == Some(true);
    if is_paused {
        return None;
    }
    if let (Some(index), Some(total)) = (
        message.get("waypoint").and_then(Value::as_u64),
        message.get("totalWaypoints").and_then(Value::as_u64),
    ) {
        let round = message.get("round").and_then(Value::as_u64).unwrap_or(1);
        return Some(format!("第 {round} 轮 · 路点 {}/{total}", index.saturating_add(1).min(total)));
    }
    if message.get("type").and_then(Value::as_str) == Some("checkpoint") {
        let step = message.get("stepIndex")?.as_u64()?;
        let total = message.get("totalSteps")?.as_u64()?;
        return Some(format!("已保存进度 {step}/{total}"));
    }
    None
}

pub const MAX_LOG_DIR_BYTES: u64 = 100 * 1024 * 1024;

const PLAIN_LOG_FILES: &[&str] = &[
    "auto_boss.log",
    "star_watcher.log",
    "codex_scan.log",
    "kibo_ranch.log",
    "child_session/events.log",
];

fn dir_files_size(dir: &Path) -> u64 {
    let Ok(entries) = std::fs::read_dir(dir) else {
        return 0;
    };
    let mut total = 0u64;
    for entry in entries.flatten() {
        let p = entry.path();
        if let Ok(meta) = entry.metadata() {
            if meta.is_file() {
                total = total.saturating_add(meta.len());
            } else if meta.is_dir() {
                total = total.saturating_add(dir_files_size(&p));
            }
        }
    }
    total
}

fn clear_dir_files(dir: &Path) {
    let Ok(entries) = std::fs::read_dir(dir) else {
        return;
    };
    for entry in entries.flatten() {
        let p = entry.path();
        if p.is_file() {
            let _ = std::fs::remove_file(&p);
        } else if p.is_dir() {
            let _ = std::fs::remove_dir_all(&p);
        }
    }
}

/// Automatically clears APtools log files when their combined size reaches `limit_bytes` (default 100 MB).
/// Never touches database, star snapshots, routes, or other user data.
pub fn prune_logs_if_over_limit(data_dir: &Path, limit_bytes: u64) -> bool {
    let auto_logs = data_dir.join("automation_logs");
    let mut total = dir_files_size(&auto_logs);
    for rel in PLAIN_LOG_FILES {
        if let Ok(meta) = std::fs::metadata(data_dir.join(rel)) {
            if meta.is_file() {
                total = total.saturating_add(meta.len());
            }
        }
    }
    if total < limit_bytes {
        return false;
    }
    clear_dir_files(&auto_logs);
    for rel in PLAIN_LOG_FILES {
        let p = data_dir.join(rel);
        if p.is_file() {
            let _ = std::fs::OpenOptions::new()
                .write(true)
                .truncate(true)
                .open(&p);
        }
    }
    true
}

pub fn init(app: tauri::AppHandle) {
    let data_dir = app_data_dir(&app);
    let prune_dir = data_dir.clone();
    thread::spawn(move || {
        let _ = prune_logs_if_over_limit(&prune_dir, MAX_LOG_DIR_BYTES);
    });
    let helper = crate::runtime_paths::resolve_engine_file(Some(&app), "automation/session_launcher.py").ok();
    let manager = GLOBAL.get_or_init(|| {
        let manager = SessionManager::new(Arc::new(crate::session_win::RealWindowsOps::new()), data_dir.clone(), helper);
        let app_for_events = app.clone();
        manager.set_event_sink(Arc::new(move |payload: Value| {
            use tauri::Emitter;
            crate::star_snapshots::handle_automation_event(&app_for_events, &payload);
            if let Some(st) = app_for_events.try_state::<AppState>() {
                let sid = payload
                    .get("sessionId")
                    .or_else(|| payload.get("session").and_then(|s| s.get("id")))
                    .and_then(|v| v.as_str())
                    .unwrap_or("");
                let session_is_paused = GLOBAL
                    .get()
                    .map(|m| m.is_session_paused(sid))
                    .unwrap_or(false);
                if let Some(message) = payload.get("message") {
                    if !session_is_paused {
                        if let Some(progress) = session_progress(message) {
                            st.task_hud.update_detail_if_active(&app_for_events, "automation", &progress);
                        }
                    }
                }
                let state_str = payload
                    .get("state")
                    .or_else(|| payload.get("session").and_then(|s| s.get("state")))
                    .and_then(|v| v.as_str())
                    .unwrap_or("");
                let hwnd_opt = payload
                    .get("hwnd")
                    .or_else(|| payload.get("session").and_then(|s| s.get("hwnd")))
                    .and_then(|v| v.as_i64())
                    .map(|h| h as isize);
                match state_str {
                    "starting" | "running" | "paused" => {
                        let task_name = payload
                            .get("task")
                            .or_else(|| payload.get("session").and_then(|s| s.get("task")))
                            .and_then(|v| v.as_str())
                            .unwrap_or("route");
                        let paused_now = state_str == "paused" || session_is_paused;
                        let label = if paused_now {
                            match task_name {
                                "shiny" => "刷闪任务已暂停",
                                "boss" => "首领任务已暂停",
                                "eggs" => "智能捡蛋已暂停",
                                "survey" => "一键探测已暂停",
                                "record" => "正在录制路线",
                                _ => "跑图任务已暂停",
                            }
                        } else {
                            match task_name {
                                "shiny" => "刷闪任务运行中",
                                "boss" => "首领任务运行中",
                                "eggs" => "智能捡蛋运行中",
                                "survey" => "一键探测全图奇波运行中",
                                "record" => "正在录制路线",
                                _ => "跑图任务运行中",
                            }
                        };
                        let level = payload.pointer("/session/level").and_then(Value::as_str);
                        let detail = if paused_now {
                            "已断点暂停 · 按 F8 继续"
                        } else if state_str == "starting" {
                            "正在启动"
                        } else {
                            match level {
                                Some("L3") => "独立子会话",
                                Some("L2") => "独立桌面",
                                Some("L1") => "窗口后台",
                                _ => "前台托管",
                            }
                        };
                        st.task_hud.show(&app_for_events, hwnd_opt, "automation", label, detail);
                    }
                    "stopped" | "finished" | "error" | "crashed" | "manual" => {
                        if !has_active_automation() {
                            st.task_hud.hide_for_key(&app_for_events, "automation");
                        }
                    }
                    _ => {}
                }
            }
            let _ = app_for_events.emit("automation-session-event", payload);
        }));
        manager
    });
    let _ = manager.recover_orphans();
    if !WATCHDOG_STARTED.swap(true, Ordering::SeqCst) {
        let manager = manager.clone();
        thread::Builder::new().name("automation-watchdog".into()).spawn(move || {
            loop {
                thread::sleep(Duration::from_millis(500));
                manager.watchdog_tick();
            }
        }).ok();
    }
}

fn global() -> Arc<SessionManager> {
    GLOBAL.get().cloned().expect("session_commands::init 尚未调用")
}

pub fn shutdown() {
    if let Some(manager) = GLOBAL.get() { manager.shutdown(); }
}

/// Cross-host guard: the map-boss/auto-task host must not start while an automation session owns input.
pub fn has_active_automation() -> bool {
    GLOBAL.get().map(|manager| manager.has_active_sessions()).unwrap_or(false)
}

/// True when a route-recording session is currently active (F8 stays bound to split-segment).
pub fn is_recording_active() -> bool {
    let Some(manager) = GLOBAL.get() else { return false; };
    manager.list_sessions().into_iter().any(|s| {
        s.task == "record"
            && matches!(
                s.state,
                crate::session_types::SessionState::Starting
                    | crate::session_types::SessionState::Running
                    | crate::session_types::SessionState::Paused
                    | crate::session_types::SessionState::Manual
            )
    })
}

/// Toggle F8 breakpoint pause/resume on the active non-recording automation session.
pub fn toggle_pause_active(app: &tauri::AppHandle) -> Option<bool> {
    use crate::session_types::SessionState;
    let manager = GLOBAL.get()?;
    let target = manager.list_sessions().into_iter().find(|s| {
        s.task != "record"
            && matches!(
                s.state,
                SessionState::Starting
                    | SessionState::Running
                    | SessionState::Paused
                    | SessionState::Manual
            )
    })?;
    let label_running = match target.task.as_str() {
        "shiny" => "刷闪任务运行中",
        "boss" => "首领任务运行中",
        "eggs" => "智能捡蛋运行中",
        "survey" => "一键探测全图奇波运行中",
        _ => "跑图任务运行中",
    };
    let label_paused = match target.task.as_str() {
        "shiny" => "刷闪任务已暂停",
        "boss" => "首领任务已暂停",
        "eggs" => "智能捡蛋已暂停",
        "survey" => "一键探测已暂停",
        _ => "跑图任务已暂停",
    };
    let hwnd_opt = target.hwnd.map(|h| h as isize);
    match target.state {
        SessionState::Paused | SessionState::Manual => {
            if manager.resume(&target.id).is_ok() {
                let _ = crate::dismiss_star_alert_internal(app);
                if let Some(st) = app.try_state::<AppState>() {
                    st.task_hud.show(app, hwnd_opt, "automation", label_running, "已从断点恢复");
                }
                return Some(false);
            }
            None
        }
        SessionState::Starting | SessionState::Running => {
            if manager.breakpoint_pause(&target.id).is_ok() {
                if let Some(st) = app.try_state::<AppState>() {
                    st.task_hud.show(app, hwnd_opt, "automation", label_paused, "已断点暂停 · 按 F8 继续");
                }
                return Some(true);
            }
            None
        }
        _ => None,
    }
}

#[derive(Clone, Debug, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct StartRequest {
    pub task: String,
    #[serde(default)] pub route_id: Option<String>,
    #[serde(default)] pub egg_options: Option<String>,
    #[serde(default)] pub queue: Option<String>,
    #[serde(default)] pub class_slots: Option<String>,
    #[serde(default)] pub max_rounds: Option<u32>,
    #[serde(default)] pub timeout: Option<f64>,
    #[serde(default)] pub level: Option<String>,
    #[serde(default)] pub hwnd: Option<u64>,
    #[serde(default)] pub input_backend: Option<String>,
    #[serde(default)] pub send_message: Option<bool>,
    #[serde(default)] pub pause_queue_on_shiny: Option<bool>,
    #[serde(default)] pub shiny_mode: Option<String>,
    #[serde(default)] pub ignore_shiny: Option<bool>,
    #[serde(default)] pub mount_mode: Option<String>,
    #[serde(default)] pub start_teleport_id: Option<String>,
    #[serde(default)] pub auto_switch_team: Option<bool>,
    #[serde(default)] pub fresh_start: Option<bool>,
    #[serde(default)] pub route_name: Option<String>,
    #[serde(default)] pub route_type: Option<String>,
    #[serde(default)] pub region: Option<String>,
}

fn build_runner_spec(app: &tauri::AppHandle, request: &StartRequest, session_id: &str, pipe_name: &str) -> Result<LaunchSpec, String> {
    let task = request.task.as_str();
    if !matches!(task, "route" | "boss" | "shiny" | "survey" | "eggs" | "record") { return Err("未知的自动化任务类型".into()); }
    let python = crate::runtime_paths::resolve_python_exe(Some(app));
    let runner = crate::runtime_paths::resolve_engine_file(Some(app), "automation/runner.py")
        .map_err(|e| format!("找不到自动化引擎入口: {}", e))?;
    let data_dir = app_data_dir(app);
    let _ = prune_logs_if_over_limit(&data_dir, MAX_LOG_DIR_BYTES);
    let db_path = data_dir.join("aptools.db");
    let log_path = data_dir.join("automation_logs").join(format!("{}.jsonl", session_id));
    let cwd = runner.parent().and_then(|p| p.parent()).and_then(|p| p.parent()).map(|p| p.to_path_buf()).unwrap_or_else(|| std::env::current_dir().unwrap_or_else(|_| PathBuf::from(".")));
    let mut args = vec![
        "-X".to_string(), "utf8".to_string(), runner.to_string_lossy().to_string(),
        "--task".into(), task.to_string(),
        "--session-id".into(), session_id.to_string(),
        "--pipe".into(), pipe_name.to_string(),
        "--db-path".into(), db_path.to_string_lossy().to_string(),
        "--log-file".into(), log_path.to_string_lossy().to_string(),
    ];
    if let Some(route) = request.route_id.as_deref().filter(|s| !s.trim().is_empty()) { args.push("--route-id".into()); args.push(route.trim().to_string()); }
    if task == "eggs" {
        if let Some(config) = request.egg_options.as_deref() {
            args.push("--egg-options".into());
            args.push(config.to_owned());
        }
    }
    if let Some(queue) = request.queue.as_deref().filter(|s| !s.trim().is_empty()) { args.push("--queue".into()); args.push(queue.trim().to_string()); }
    if let Some(slots) = request.class_slots.as_deref().filter(|s| !s.trim().is_empty()) { args.push("--class-slots".into()); args.push(slots.trim().to_string()); }
    if let Some(rounds) = request.max_rounds { if rounds > 0 { args.push("--max-rounds".into()); args.push(rounds.to_string()); } }
    if let Some(timeout) = request.timeout { if timeout > 0.0 { args.push("--timeout".into()); args.push(timeout.to_string()); } }
    if let Some(hwnd) = request.hwnd { if hwnd > 0 { args.push("--hwnd".into()); args.push(hwnd.to_string()); } }
    if let Some(backend) = request.input_backend.as_deref() {
        if backend == "cloud" {
            if task == "record" { return Err("云游戏暂不支持录制".into()); }
            args.extend(["--input-backend".into(), "cloud".into(), "--cloud-channel".into(), crate::cloud_player::channel(app)?]);
        } else if backend == "background" { args.push("--input-backend".into()); args.push("background".into()); }
        else if backend == "foreground" { args.push("--input-backend".into()); args.push("foreground".into()); }
    }
    if request.send_message.unwrap_or(false) { args.push("--send-message".into()); }
    if request.pause_queue_on_shiny.unwrap_or(false) { args.push("--pause-queue-on-shiny".into()); }
    if let Some(mode) = request.shiny_mode.as_deref() {
        if matches!(mode, "fast" | "clear") { args.push("--shiny-mode".into()); args.push(mode.to_string()); }
    }
    if request.ignore_shiny.unwrap_or(false) { args.push("--ignore-shiny".into()); }
    if let Some(mount) = request.mount_mode.as_deref() {
        if matches!(mount, "walk" | "mount" | "fly") { args.push("--mount-mode".into()); args.push(mount.to_string()); }
    }
    if let Some(tp_id) = request.start_teleport_id.as_deref().filter(|s| !s.trim().is_empty()) {
        args.push("--start-teleport-id".into());
        args.push(tp_id.trim().to_string());
    }
    if task == "route" && request.auto_switch_team.unwrap_or(false) { args.push("--auto-switch-team".into()); }
    if request.fresh_start.unwrap_or(false) { args.push("--fresh-start".into()); }
    let user_routes = data_dir.join("automation").join("routes.json");
    if task == "record" || user_routes.is_file() {
        args.push("--routes-file".into());
        args.push(user_routes.to_string_lossy().to_string());
    }
    if task == "record" {
        let seed = crate::runtime_paths::resolve_engine_file(Some(app), "automation/config/routes.json")
            .map_err(|e| format!("找不到默认路线配置: {}", e))?;
        args.push("--seed-routes-file".into());
        args.push(seed.to_string_lossy().to_string());
        if let Some(name) = request.route_name.as_deref().filter(|s| !s.trim().is_empty()) { args.push("--route-name".into()); args.push(name.trim().to_string()); }
        if let Some(kind) = request.route_type.as_deref().filter(|s| matches!(*s, "route" | "shiny" | "boss")) { args.push("--route-type".into()); args.push(kind.to_string()); }
        if let Some(region) = request.region.as_deref().filter(|s| matches!(*s, "xysg" | "fls" | "xll")) { args.push("--region".into()); args.push(region.to_string()); }
    }
    Ok(LaunchSpec {
        program: python, args, cwd: cwd.to_string_lossy().to_string(),
        desktop: None, subsession: false, helper_script: None, pid_file: None,
        log_path: Some(log_path.to_string_lossy().to_string()),
    })
}

#[tauri::command]
pub fn automation_capabilities() -> Result<CapabilityReport, String> { Ok(global().capabilities()) }

#[tauri::command]
pub fn automation_capabilities_refresh() -> Result<CapabilityReport, String> { Ok(global().capabilities()) }

#[tauri::command]
pub fn automation_list_sessions() -> Vec<SessionInfo> { global().list_sessions() }

#[tauri::command]
pub fn automation_start(app: tauri::AppHandle, request: StartRequest) -> Result<SessionInfo, String> {
    let host = app.state::<AppState>();
    let _permit = host.automation_start_permit()?;
    init(app.clone());
    let manager = global();
    if manager.has_active_sessions() {
        return Err("已有自动探索任务正在运行，请先停止当前任务".into());
    }
    if let Some(state) = app.try_state::<AppState>() {
        if state.auto_task.status().running {
            return Err("已有地图首领或其他自动任务正在运行，请先停止当前任务".into());
        }
    }
    let id = new_session_id();
    let pipe_name = format!("aptools-auto-{}", id);
    let spec = build_runner_spec(&app, &request, &id, &pipe_name)?;
    // Explicit user start gets a fresh per-run retry budget; watchdog restarts do not call this command.
    let _ = std::fs::remove_file(app_data_dir(&app).join("automation").join("round005_retry_budget.json"));
    let requested = request.level.clone().unwrap_or_else(|| "auto".into());
    let res = manager.launch_with_id(spec, &requested, &request.task, request.hwnd, id, &pipe_name);
    if res.is_ok() {
        let label = match request.task.as_str() {
            "shiny" => "刷闪任务运行中",
            "boss" => "首领任务运行中",
            "eggs" => "智能捡蛋运行中",
            "survey" => "一键探测全图奇波运行中",
            "record" => "正在录制路线",
            _ => "跑图任务运行中",
        };
        host.task_hud.show(&app, request.hwnd.map(|h| h as isize), "automation", label, "正在启动");
    }
    res
}

#[tauri::command]
pub fn automation_stop(id: String) -> Result<SessionInfo, String> { global().stop(&id, 800) }

#[tauri::command]
pub fn automation_emergency_stop() -> Result<usize, String> { Ok(global().emergency_stop_all()) }

#[tauri::command]
pub fn automation_takeover(app: tauri::AppHandle, id: String) -> Result<SessionInfo, String> {
    let state = app.state::<AppState>();
    let _permit = state.automation_start_permit()?;
    global().takeover(&id)
}

#[tauri::command]
pub fn automation_resume(app: tauri::AppHandle, id: String) -> Result<SessionInfo, String> {
    let state = app.state::<AppState>();
    let _permit = state.automation_start_permit()?;
    let _ = crate::dismiss_star_alert_internal(&app);
    global().resume(&id)
}

#[tauri::command]
pub fn automation_set_fps(id: String, fps: u32) -> Result<(), String> { global().set_fps(&id, fps) }

#[tauri::command]
pub fn automation_pip_frame(id: String) -> Option<String> { global().pip_frame(&id) }

#[tauri::command]
pub fn automation_record_command(id: String, action: String, payload: Option<Value>) -> Result<bool, String> {
    let message = serde_json::json!({ "cmd": "record", "action": action, "payload": payload.unwrap_or(Value::Null) });
    global().send_pipe_command(&id, &message)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn prune_logs_clears_only_when_total_reaches_limit() {
        let tmp = std::env::temp_dir().join(format!(
            "aptools_log_prune_test_{}",
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap()
                .as_nanos()
        ));
        let auto_logs = tmp.join("automation_logs");
        let child_dir = tmp.join("child_session");
        std::fs::create_dir_all(&auto_logs).unwrap();
        std::fs::create_dir_all(&child_dir).unwrap();
        std::fs::write(auto_logs.join("run1.jsonl"), vec![b'a'; 600]).unwrap();
        std::fs::write(tmp.join("auto_boss.log"), vec![b'b'; 300]).unwrap();
        std::fs::write(child_dir.join("events.log"), vec![b'c'; 200]).unwrap();
        std::fs::write(tmp.join("aptools.db"), b"keep-db").unwrap();

        // Below limit (1100 < 2000): untouched
        assert!(!prune_logs_if_over_limit(&tmp, 2000));
        assert!(auto_logs.join("run1.jsonl").is_file());

        // At/above limit (1100 >= 1000): logs cleared, db preserved
        assert!(prune_logs_if_over_limit(&tmp, 1000));
        assert!(!auto_logs.join("run1.jsonl").exists());
        assert_eq!(std::fs::metadata(tmp.join("auto_boss.log")).unwrap().len(), 0);
        assert_eq!(std::fs::metadata(child_dir.join("events.log")).unwrap().len(), 0);
        assert_eq!(std::fs::read(tmp.join("aptools.db")).unwrap(), b"keep-db");

        let _ = std::fs::remove_dir_all(&tmp);
    }

    #[test]
    fn session_progress_ignores_paused_heartbeats() {
        let paused_msg = serde_json::json!({
            "type": "status",
            "state": "paused",
            "breakpointPaused": true,
            "round": 1,
            "waypoint": 18,
            "totalWaypoints": 314
        });
        assert!(session_progress(&paused_msg).is_none());

        let running_msg = serde_json::json!({
            "type": "status",
            "state": "follow",
            "breakpointPaused": false,
            "round": 1,
            "waypoint": 18,
            "totalWaypoints": 314
        });
        assert_eq!(
            session_progress(&running_msg).as_deref(),
            Some("第 1 轮 · 路点 19/314")
        );
    }
}
