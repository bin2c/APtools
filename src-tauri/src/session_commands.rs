//! Host state, runner command construction and Tauri commands for automation sessions.

use crate::session_mgr::{
    new_session_id, CapabilityReport, LaunchSpec, SessionInfo, SessionManager,
};
use crate::AppState;
use serde::Deserialize;
use serde_json::Value;
use std::path::PathBuf;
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

pub fn init(app: tauri::AppHandle) {
    let data_dir = app_data_dir(&app);
    let helper = crate::runtime_paths::resolve_engine_file(Some(&app), "automation/session_launcher.py").ok();
    let manager = GLOBAL.get_or_init(|| {
        let manager = SessionManager::new(Arc::new(crate::session_win::RealWindowsOps::new()), data_dir.clone(), helper);
        let app_for_events = app.clone();
        manager.set_event_sink(Arc::new(move |payload: Value| {
            use tauri::Emitter;
            crate::star_snapshots::handle_automation_event(&app_for_events, &payload);
            if let Some(st) = app_for_events.try_state::<AppState>() {
                if let Some(message) = payload.get("message") {
                    if let Some(progress) = session_progress(message) {
                        st.task_hud.update_detail_if_active(&app_for_events, "automation", &progress);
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
                        let label = match task_name {
                            "shiny" => "刷闪任务运行中",
                            "boss" => "首领任务运行中",
                            "record" => "正在录制路线",
                            _ => "跑图任务运行中",
                        };
                        let level = payload.pointer("/session/level").and_then(Value::as_str);
                        let detail = match state_str {
                            "paused" => "已暂停",
                            "starting" => "正在启动",
                            _ => match level {
                                Some("L3") => "独立子会话",
                                Some("L2") => "独立桌面",
                                Some("L1") => "窗口后台",
                                _ => "前台托管",
                            },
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

#[derive(Clone, Debug, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct StartRequest {
    pub task: String,
    #[serde(default)] pub route_id: Option<String>,
    #[serde(default)] pub queue: Option<String>,
    #[serde(default)] pub class_slots: Option<String>,
    #[serde(default)] pub max_rounds: Option<u32>,
    #[serde(default)] pub timeout: Option<f64>,
    #[serde(default)] pub level: Option<String>,
    #[serde(default)] pub hwnd: Option<u64>,
    #[serde(default)] pub input_backend: Option<String>,
    #[serde(default)] pub send_message: Option<bool>,
    #[serde(default)] pub shiny_mode: Option<String>,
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
    if !matches!(task, "route" | "boss" | "shiny" | "record") { return Err("未知的自动化任务类型".into()); }
    let python = crate::runtime_paths::resolve_python_exe(Some(app));
    let runner = crate::runtime_paths::resolve_engine_file(Some(app), "automation/runner.py")
        .map_err(|e| format!("找不到自动化引擎入口: {}", e))?;
    let data_dir = app_data_dir(app);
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
    if let Some(queue) = request.queue.as_deref().filter(|s| !s.trim().is_empty()) { args.push("--queue".into()); args.push(queue.trim().to_string()); }
    if let Some(slots) = request.class_slots.as_deref().filter(|s| !s.trim().is_empty()) { args.push("--class-slots".into()); args.push(slots.trim().to_string()); }
    if let Some(rounds) = request.max_rounds { if rounds > 0 { args.push("--max-rounds".into()); args.push(rounds.to_string()); } }
    if let Some(timeout) = request.timeout { if timeout > 0.0 { args.push("--timeout".into()); args.push(timeout.to_string()); } }
    if let Some(hwnd) = request.hwnd { if hwnd > 0 { args.push("--hwnd".into()); args.push(hwnd.to_string()); } }
    if let Some(backend) = request.input_backend.as_deref() {
        if backend == "background" { args.push("--input-backend".into()); args.push("background".into()); }
        else if backend == "foreground" { args.push("--input-backend".into()); args.push("foreground".into()); }
    }
    if request.send_message.unwrap_or(false) { args.push("--send-message".into()); }
    if let Some(mode) = request.shiny_mode.as_deref() {
        if matches!(mode, "fast" | "clear") { args.push("--shiny-mode".into()); args.push(mode.to_string()); }
    }
    if let Some(mount) = request.mount_mode.as_deref() {
        if matches!(mount, "walk" | "mount" | "fly") { args.push("--mount-mode".into()); args.push(mount.to_string()); }
    }
    if let Some(tp_id) = request.start_teleport_id.as_deref().filter(|s| !s.trim().is_empty()) {
        args.push("--start-teleport-id".into());
        args.push(tp_id.trim().to_string());
    }
    if request.auto_switch_team.unwrap_or(false) { args.push("--auto-switch-team".into()); }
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
