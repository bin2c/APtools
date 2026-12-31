//! Graded background session manager core (types re-exported from `session_types`).
//! Tauri commands live in `session_commands` / `session_routes`; unit tests live in `session_mgr_tests.rs`.

use serde_json::{json, Value};
use std::collections::HashMap;
use std::fs;
use std::path::PathBuf;
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::Duration;

pub use crate::session_types::*;

const MAX_RESTARTS: u32 = 2;

struct SessionRecord {
    info: SessionInfo,
    spec: LaunchSpec,
    desktop_handle: Option<usize>,
    pipe: Option<Arc<dyn PipeEndpoint>>,
    manually_stopped: bool,
    breakpoint_paused: bool,
    restarts: u32,
    backoff_until_ms: u64,
    hung_since_ms: Option<u64>,
}

pub struct SessionManager {
    ops: Arc<dyn PlatformOps>,
    data_dir: PathBuf,
    helper_script: Option<PathBuf>,
    sessions: Mutex<HashMap<String, SessionRecord>>,
    event_sink: Mutex<Option<ManagerEventSink>>,
}

impl SessionManager {
    pub fn new(ops: Arc<dyn PlatformOps>, data_dir: PathBuf, helper_script: Option<PathBuf>) -> Arc<Self> {
        Arc::new(Self {
            ops, data_dir, helper_script,
            sessions: Mutex::new(HashMap::new()),
            event_sink: Mutex::new(None),
        })
    }

    pub fn sessions_dir(&self) -> PathBuf { self.data_dir.join("automation_sessions") }

    pub fn set_event_sink(&self, sink: ManagerEventSink) {
        *self.event_sink.lock().unwrap() = Some(sink);
    }

    fn emit(&self, payload: Value) {
        let sink = self.event_sink.lock().unwrap().clone();
        if let Some(sink) = sink { sink(payload); }
    }

    fn emit_session(&self, info: &SessionInfo) {
        self.emit(json!({ "type": "session", "session": info }));
    }
    // -- capabilities ----------------------------------------------------
    fn load_probe_report(&self) -> Option<Value> {
        let mut candidates = vec![self.data_dir.join("bg_probe_report.json")];
        if let Ok(cwd) = std::env::current_dir() { candidates.push(cwd.join("bg_probe_report.json")); }
        if let Ok(exe) = std::env::current_exe() {
            if let Some(parent) = exe.parent() { candidates.push(parent.join("bg_probe_report.json")); }
        }
        candidates.iter().find_map(|path| fs::read_to_string(path).ok())
            .and_then(|text| serde_json::from_str::<Value>(&text).ok())
    }

    /// A background level is only auto-recommended when the real-machine probe explicitly
    /// confirms it works for the game. Without a report the safe default is always L0.
    pub fn capabilities(&self) -> CapabilityReport {
        let env = self.ops.env_info();
        let probe = self.load_probe_report();
        let probe_flag = |level: &str| -> bool {
            probe.as_ref()
                .and_then(|value| value.pointer(&format!("/compatibility/{}/available", level)))
                .and_then(Value::as_bool)
                .unwrap_or(false)
        };
        let l1_available = probe_flag("L1");
        let l1_source = match &probe {
            None => "尚未找到后台兼容性探针报告，默认使用前台托管；在实机探针中通过后才会自动推荐后台方式".to_string(),
            Some(_) if l1_available => "实机探针确认窗口级软后台可用".to_string(),
            Some(_) => "实机探针尚未确认窗口级软后台可用".to_string(),
        };
        let l2_supported = self.ops.l2_supported();
        let helper_file = self.helper_script.as_ref().map(|p| p.is_file()).unwrap_or(false);
        let helper_ok = helper_file && self.ops.helper_available();
        let l3_eligible = env.is_admin && env.virtual_display && l2_supported && helper_ok && env.build >= 18362;
        let l3_reason = if l3_eligible {
            "已满足管理员、虚拟显示器与助手脚本条件；实机探针确认后可自动推荐，也可手动选择，失败自动回退".to_string()
        } else {
            let mut missing = Vec::new();
            if !env.is_admin { missing.push("需要管理员权限"); }
            if !env.virtual_display { missing.push("未检测到虚拟显示器"); }
            if !l2_supported { missing.push("独立桌面不可用"); }
            if !helper_ok { missing.push("子会话助手未就绪"); }
            if env.build < 18362 { missing.push("系统版本过低"); }
            format!("暂不可用（{}），自动回退", missing.join("、"))
        };
        let l2_verified = probe_flag("L2") && l2_supported;
        let l3_verified = probe_flag("L3") && l3_eligible;
        let recommended = if l3_verified { "L3" } else if l2_verified { "L2" } else if l1_available { "L1" } else { "L0" };
        let l2_reason = if l2_verified {
            "实机探针已确认隔离桌面可用".to_string()
        } else if l2_supported {
            "标准系统接口可用；实机探针尚未确认对《蓝色星原》有效，默认不会自动推荐，可手动选择".to_string()
        } else {
            "当前系统不支持".to_string()
        };
        let levels = vec![
            LevelCapability { level: "L0".into(), available: true, label: "前台托管".into(), reason: "全版本 Windows 保底，无需管理员".into() },
            LevelCapability { level: "L1".into(), available: l1_available, label: "窗口级软后台".into(), reason: l1_source.clone() },
            LevelCapability { level: "L2".into(), available: l2_supported, label: "隔离桌面".into(), reason: l2_reason },
            LevelCapability { level: "L3".into(), available: l3_eligible, label: "独立子会话".into(), reason: l3_reason.clone() },
        ];
        CapabilityReport { env, l1_available, l1_source, l2_supported, l3_eligible, l3_reason, levels, recommended_level: recommended.to_string() }
    }
    // -- manifests & orphan recovery ------------------------------------
    fn manifest_path(&self, id: &str) -> PathBuf { self.sessions_dir().join(format!("{}.json", id)) }

    fn write_manifest(&self, info: &SessionInfo) {
        let dir = self.sessions_dir();
        let _ = fs::create_dir_all(&dir);
        let manifest = SessionManifest {
            id: info.id.clone(), pid: info.pid, helper_pid: info.helper_pid,
            desktop_name: info.desktop_name.clone(), pipe_name: info.pipe_name.clone(),
            level: info.level.clone(), created_at_ms: info.created_at_ms, owner_pid: std::process::id(),
        };
        let path = self.manifest_path(&info.id);
        let tmp = path.with_extension("json.tmp");
        if let Ok(text) = serde_json::to_string_pretty(&manifest) {
            if fs::write(&tmp, text).is_ok() {
                let _ = fs::rename(&tmp, &path);
            }
        }
    }

    fn remove_manifest(&self, id: &str) {
        let _ = fs::remove_file(self.manifest_path(id));
    }

    /// Recover sessions left by a previous crash of the host process.
    pub fn recover_orphans(&self) -> usize {
        let dir = self.sessions_dir();
        let Ok(entries) = fs::read_dir(&dir) else { return 0; };
        let mut recovered = 0;
        for entry in entries.flatten() {
            let path = entry.path();
            if path.extension().and_then(|e| e.to_str()) != Some("json") { continue; }
            let Ok(text) = fs::read_to_string(&path) else { continue; };
            let Ok(manifest) = serde_json::from_str::<SessionManifest>(&text) else { let _ = fs::remove_file(&path); continue; };
            if manifest.owner_pid == std::process::id() {
                // Still owned by this live host process: never touch it.
                continue;
            }
            if let Some(pid) = manifest.pid { if self.ops.is_alive(pid) { let _ = self.ops.terminate(pid); } }
            if let Some(helper) = manifest.helper_pid { if self.ops.is_alive(helper) { let _ = self.ops.terminate(helper); } }
            if let Some(desktop) = &manifest.desktop_name { let _ = self.ops.close_desktop_by_name(desktop); }
            recovered += 1;
            let _ = fs::remove_file(&path);
        }
        recovered
    }
    // -- sync helpers ----------------------------------------------------
    fn sync_from_pipe(record: &mut SessionRecord) {
        let Some(pipe) = &record.pipe else { return; };
        if let Some(status) = pipe.last_status() {
            record.info.last_status = Some(status.clone());
            let state = status.get("state").and_then(|v| v.as_str()).unwrap_or("");
            let reason = status.get("reason").and_then(|v| v.as_str()).unwrap_or("");
            if !matches!(record.info.state, SessionState::Stopping | SessionState::Stopped | SessionState::Finished | SessionState::Error | SessionState::Manual) {
                match state {
                    "finished" => {
                        record.breakpoint_paused = false;
                        record.info.state = SessionState::Finished;
                    }
                    "error" => {
                        record.breakpoint_paused = false;
                        record.info.state = SessionState::Error;
                        record.info.error = status.get("message").and_then(|v| v.as_str()).map(|s| s.to_string());
                    }
                    "paused" | "awaiting_takeover" => {
                        // Ignore stale pre-resume breakpoint_pause heartbeats after user already pressed F8 to resume.
                        if record.breakpoint_paused || reason != "breakpoint_pause" {
                            record.info.state = SessionState::Paused;
                        }
                    }
                    "recovering" => {
                        if !record.breakpoint_paused {
                            record.info.state = SessionState::Recovering;
                        }
                    }
                    _ => {
                        if record.breakpoint_paused {
                            record.info.state = SessionState::Paused;
                        } else if record.info.state == SessionState::Starting || record.info.state == SessionState::Recovering {
                            record.info.state = SessionState::Running;
                        }
                    }
                }
            } else if record.info.state == SessionState::Manual && state == "following" {
                record.info.state = SessionState::Running;
            }
            record.info.updated_at_ms = now_ms();
        }
        if let Some(cp) = pipe.last_checkpoint() {
            record.info.last_checkpoint = Some(cp);
            if let Some(pipe) = &record.pipe {
                if !record.breakpoint_paused
                    && matches!(record.info.state, SessionState::Starting | SessionState::Recovering)
                    && pipe.result().is_none()
                {
                    record.info.state = SessionState::Running;
                }
            }
        }
    }

    fn cleanup_resources(&self, record: &mut SessionRecord) {
        if let Some(helper) = record.info.helper_pid.take() {
            if self.ops.is_alive(helper) { let _ = self.ops.terminate(helper); }
        }
        if let Some(pid) = record.info.pid.take() {
            if self.ops.is_alive(pid) { let _ = self.ops.terminate(pid); }
        }
        if let Some(handle) = record.desktop_handle.take() { self.ops.close_desktop(handle); }
        if let Some(name) = record.info.desktop_name.take() { let _ = self.ops.close_desktop_by_name(&name); }
        if let Some(pipe) = record.pipe.take() { pipe.close(); }
        self.remove_manifest(&record.info.id);
    }
    // -- launch ----------------------------------------------------------
    #[allow(dead_code)]
    pub fn launch(&self, spec: LaunchSpec, requested_level: &str, task: &str, hwnd: Option<u64>) -> Result<SessionInfo, String> {
        let id = new_session_id();
        let pipe_name = format!("aptools-auto-{}", id);
        self.launch_with_id(spec, requested_level, task, hwnd, id, &pipe_name)
    }

    pub fn list_sessions(&self) -> Vec<SessionInfo> {
        let mut sessions = self.sessions.lock().unwrap();
        for record in sessions.values_mut() { Self::sync_from_pipe(record); }
        let mut list: Vec<SessionInfo> = sessions.values().map(|r| r.info.clone()).collect();
        list.sort_by(|a, b| b.created_at_ms.cmp(&a.created_at_ms));
        list
    }

    /// True when any automation session still owns a running/held game window.
    /// Stopped/finished/error/crashed processes are not active owners.
    pub fn has_active_sessions(&self) -> bool {
        let mut sessions = self.sessions.lock().unwrap();
        for record in sessions.values_mut() { Self::sync_from_pipe(record); }
        sessions.values().any(|record| !matches!(
            record.info.state,
            SessionState::Stopped | SessionState::Finished | SessionState::Error | SessionState::Crashed
        ))
    }

    #[allow(dead_code)]
    pub fn get_session(&self, id: &str) -> Option<SessionInfo> {
        let mut sessions = self.sessions.lock().unwrap();
        let record = sessions.get_mut(id)?;
        Self::sync_from_pipe(record);
        Some(record.info.clone())
    }

    /// True when the specified session (or any active session if `id` is empty) is currently paused.
    pub fn is_session_paused(&self, id: &str) -> bool {
        let Ok(sessions) = self.sessions.lock() else { return false; };
        if !id.is_empty() {
            return sessions
                .get(id)
                .map(|r| r.breakpoint_paused || matches!(r.info.state, SessionState::Paused | SessionState::Manual))
                .unwrap_or(false);
        }
        sessions.values().any(|r| {
            r.breakpoint_paused || matches!(r.info.state, SessionState::Paused | SessionState::Manual)
        })
    }

    pub fn pip_frame(&self, id: &str) -> Option<String> {
        let sessions = self.sessions.lock().unwrap();
        let record = sessions.get(id)?;
        Self::sync_from_pipe_ro(record)
    }

    fn sync_from_pipe_ro(record: &SessionRecord) -> Option<String> {
        record.pipe.as_ref().and_then(|p| p.latest_pip())
    }
    // -- control ---------------------------------------------------------
    pub fn emergency_stop_all(&self) -> usize {
        let sessions = self.sessions.lock().unwrap();
        let line = json!({ "cmd": "emergency_stop", "ts": now_ms() }).to_string();
        let mut sent = 0;
        for record in sessions.values() {
            if matches!(record.info.state, SessionState::Stopped | SessionState::Finished | SessionState::Error) { continue; }
            if let Some(pipe) = &record.pipe {
                if pipe.send_line(&line) { sent += 1; continue; }
            }
            if let Some(pid) = record.info.pid {
                if self.ops.is_alive(pid) { let _ = self.ops.terminate(pid); sent += 1; }
            }
        }
        sent
    }

    pub fn takeover(&self, id: &str) -> Result<SessionInfo, String> {
        let (pipe, hwnd) = {
            let mut sessions = self.sessions.lock().unwrap();
            let record = sessions.get_mut(id).ok_or_else(|| "任务不存在".to_string())?;
            Self::sync_from_pipe(record);
            (record.pipe.clone(), record.info.hwnd)
        };
        let _ = self.ops.bring_to_foreground(hwnd);
        let sent = pipe.as_ref().map(|p| p.send_line(&json!({ "cmd": "takeover", "ts": now_ms() }).to_string())).unwrap_or(false);
        let mut sessions = self.sessions.lock().unwrap();
        let record = sessions.get_mut(id).ok_or_else(|| "任务不存在".to_string())?;
        if sent && !record.manually_stopped && record.pipe.is_some() { record.info.state = SessionState::Manual; }
        record.info.updated_at_ms = now_ms();
        let info = record.info.clone();
        drop(sessions);
        self.emit_session(&info);
        Ok(info)
    }

    pub fn breakpoint_pause(&self, id: &str) -> Result<SessionInfo, String> {
        let mut sessions = self.sessions.lock().unwrap();
        let record = sessions.get_mut(id).ok_or_else(|| "任务不存在".to_string())?;
        Self::sync_from_pipe(record);
        let sent = record
            .pipe
            .as_ref()
            .map(|p| p.send_line(&json!({ "cmd": "pause", "ts": now_ms() }).to_string()))
            .unwrap_or(false);
        if !sent {
            return Err("任务当前没有可用的控制通道".into());
        }
        if !record.manually_stopped {
            record.breakpoint_paused = true;
            record.info.state = SessionState::Paused;
        }
        record.hung_since_ms = None;
        record.info.updated_at_ms = now_ms();
        let info = record.info.clone();
        drop(sessions);
        self.emit_session(&info);
        Ok(info)
    }

    pub fn resume(&self, id: &str) -> Result<SessionInfo, String> {
        let (pipe, hwnd, was_paused) = {
            let mut sessions = self.sessions.lock().unwrap();
            let record = sessions.get_mut(id).ok_or_else(|| "任务不存在".to_string())?;
            Self::sync_from_pipe(record);
            (
                record.pipe.clone(),
                record.info.hwnd,
                record.breakpoint_paused || record.info.state == SessionState::Paused,
            )
        };
        if was_paused {
            let _ = self.ops.bring_to_foreground(hwnd);
        }
        let sent = pipe
            .as_ref()
            .map(|p| p.send_line(&json!({ "cmd": "resume", "ts": now_ms() }).to_string()))
            .unwrap_or(false);
        if !sent { return Err("任务当前没有可用的控制通道".into()); }
        let mut sessions = self.sessions.lock().unwrap();
        let record = sessions.get_mut(id).ok_or_else(|| "任务不存在".to_string())?;
        record.breakpoint_paused = false;
        record.hung_since_ms = None;
        record.info.state = SessionState::Running;
        record.info.updated_at_ms = now_ms();
        let info = record.info.clone();
        drop(sessions);
        self.emit_session(&info);
        Ok(info)
    }

    pub fn set_fps(&self, id: &str, fps: u32) -> Result<(), String> {
        let sessions = self.sessions.lock().unwrap();
        let record = sessions.get(id).ok_or_else(|| "任务不存在".to_string())?;
        let ok = record.pipe.as_ref().map(|p| p.send_line(&json!({ "cmd": "set_fps", "fps": fps.clamp(5, 60) }).to_string())).unwrap_or(false);
        if ok { Ok(()) } else { Err("无法发送帧率指令".into()) }
    }

    /// Forward one host -> worker command line (e.g. route recorder controls) over the control pipe.
    pub fn send_pipe_command(&self, id: &str, message: &Value) -> Result<bool, String> {
        let sessions = self.sessions.lock().unwrap();
        let record = sessions.get(id).ok_or_else(|| "任务不存在".to_string())?;
        let ok = record.pipe.as_ref().map(|p| p.send_line(&message.to_string())).unwrap_or(false);
        if ok { Ok(true) } else { Err("任务当前没有可用的控制通道".into()) }
    }

    pub fn stop(&self, id: &str, grace_ms: u64) -> Result<SessionInfo, String> {
        let (pipe, pid) = {
            let mut sessions = self.sessions.lock().unwrap();
            let record = sessions.get_mut(id).ok_or_else(|| "任务不存在".to_string())?;
            record.manually_stopped = true;
            record.breakpoint_paused = false;
            if matches!(record.info.state, SessionState::Stopped | SessionState::Finished | SessionState::Error) && record.info.pid.is_none() {
                return Ok(record.info.clone());
            }
            record.info.state = SessionState::Stopping;
            record.info.updated_at_ms = now_ms();
            (record.pipe.clone(), record.info.pid)
        };
        if let Some(pipe) = &pipe { pipe.send_line(&json!({ "cmd": "stop", "ts": now_ms() }).to_string()); }
        if let Some(pid) = pid {
            let deadline = std::time::Instant::now() + Duration::from_millis(grace_ms);
            while std::time::Instant::now() < deadline {
                if !self.ops.is_alive(pid) { break; }
                thread::sleep(Duration::from_millis(10));
            }
        }
        let mut sessions = self.sessions.lock().unwrap();
        let record = sessions.get_mut(id).ok_or_else(|| "任务不存在".to_string())?;
        self.cleanup_resources(record);
        record.info.state = SessionState::Stopped;
        record.info.updated_at_ms = now_ms();
        let info = record.info.clone();
        drop(sessions);
        self.emit_session(&info);
        Ok(info)
    }

    pub fn shutdown(&self) {
        let ids: Vec<String> = self.sessions.lock().unwrap().keys().cloned().collect();
        for id in ids { let _ = self.stop(&id, 250); }
    }
    // -- watchdog --------------------------------------------------------
    pub fn watchdog_tick(&self) {
        let now = now_ms();
        let stale_ms: u64 = 5000;
        // HUD listeners query active sessions. Never call them under the sessions mutex.
        let mut notifications = Vec::new();
        let mut sessions = self.sessions.lock().unwrap();
        let ids: Vec<String> = sessions.keys().cloned().collect();
        for id in ids {
            let Some(record) = sessions.get_mut(&id) else { continue; };
            if matches!(record.info.state, SessionState::Stopped | SessionState::Finished | SessionState::Error) {
                if record.info.pid.is_some() || record.desktop_handle.is_some() || record.pipe.is_some() { self.cleanup_resources(record); }
                continue;
            }
            Self::sync_from_pipe(record);
            if let Some(result) = record.pipe.as_ref().and_then(|p| p.result()) {
                if result == "finished" { record.info.state = SessionState::Finished; }
                else if result == "error" { record.info.state = SessionState::Error; record.info.error.get_or_insert_with(|| "自动化任务异常结束".into()); }
                else { record.info.state = SessionState::Stopped; }
                record.info.updated_at_ms = now;
                self.cleanup_resources(record);
                notifications.push(record.info.clone());
                continue;
            }
            if record.manually_stopped || record.info.state == SessionState::Stopping { continue; }
            let alive = record.info.pid.map(|p| self.ops.is_alive(p)).unwrap_or(false);
            let now = now_ms();
            // Never let watchdog recovery take control away from a player catching a shiny
            // or from a user-initiated F8 breakpoint pause.
            if record.breakpoint_paused
                || record.info.state == SessionState::Paused
                || record.info.last_status.as_ref().and_then(|s| s.get("queueShinyPaused")).and_then(|v| v.as_bool()) == Some(true)
            {
                record.hung_since_ms = None;
                if !alive {
                    record.breakpoint_paused = false;
                    record.info.state = SessionState::Error;
                    record.info.error = Some(if record.info.last_status.as_ref().and_then(|s| s.get("queueShinyPaused")).and_then(|v| v.as_bool()) == Some(true) {
                        "捕捉星彩期间进程已退出，保留断点，请手动启动".into()
                    } else {
                        "断点暂停期间任务进程已退出，保留断点，请手动启动".into()
                    });
                    notifications.push(record.info.clone());
                }
                continue;
            }
            if !alive {
                record.info.state = SessionState::Crashed;
                record.info.error = Some("任务进程意外退出，正在尝试断点续跑".into());
                record.info.updated_at_ms = now;
                notifications.push(record.info.clone());
                if record.restarts < MAX_RESTARTS && now >= record.backoff_until_ms {
                    let reason = "进程退出";
                    if let Err(err) = self.restart_record(record, reason) { record.info.state = SessionState::Error; record.info.error = Some(err); }
                    notifications.push(record.info.clone());
                } else if record.restarts >= MAX_RESTARTS {
                    record.info.state = SessionState::Error;
                }
                continue;
            }
            let last_event = record.pipe.as_ref().map(|p| p.last_event_ms()).unwrap_or(0);
            let up_ms = now.saturating_sub(record.info.created_at_ms);
            if last_event > 0 && now.saturating_sub(last_event) > stale_ms && up_ms > stale_ms {
                if record.hung_since_ms.is_none() {
                    record.hung_since_ms = Some(now);
                    record.info.state = SessionState::Recovering;
                    record.info.error = Some("任务心跳超时，正在重启续跑".into());
                    record.info.updated_at_ms = now;
                    if record.restarts < MAX_RESTARTS {
                        if let Err(err) = self.restart_record(record, "心跳超时") { record.info.state = SessionState::Error; record.info.error = Some(err); }
                        notifications.push(record.info.clone());
                    } else {
                        record.info.state = SessionState::Error;
                    }
                }
            } else {
                record.hung_since_ms = None;
            }
        }
        drop(sessions);
        for info in notifications { self.emit_session(&info); }
    }

    fn restart_record(&self, record: &mut SessionRecord, reason: &str) -> Result<(), String> {
        let old_pid = record.info.pid.take();
        let old_helper = record.info.helper_pid.take();
        if let Some(pid) = old_pid { if self.ops.is_alive(pid) { let _ = self.ops.terminate(pid); } }
        if let Some(helper) = old_helper { if self.ops.is_alive(helper) { let _ = self.ops.terminate(helper); } }
        if let Some(handle) = record.desktop_handle.take() { self.ops.close_desktop(handle); }
        // For L2 a fresh desktop with the same name is created below.
        record.spec.desktop = if record.info.level == "L2" { Some(format!("APtoolsAuto_{}", record.info.id)) } else { None };
        if record.info.level == "L2" {
            let name = record.spec.desktop.clone().unwrap_or_default();
            match self.ops.create_desktop(&name) {
                Ok(handle) => record.desktop_handle = Some(handle),
                Err(err) => return Err(format!("{}重启时重建独立桌面失败: {}", reason, err)),
            }
        }
        let new_pid = match self.ops.launch(&record.spec) {
            Ok(pid) => pid,
            Err(err) => return Err(format!("{}后重启失败: {}", reason, err)),
        };
        record.restarts += 1;
        record.hung_since_ms = None;
        record.info.pid = Some(new_pid);
        record.info.helper_pid = if record.info.level == "L3" { Some(new_pid) } else { None };
        record.info.restart_count = record.restarts;
        record.info.state = SessionState::Recovering;
        record.info.error = Some(format!("已从{}恢复（第 {} 次）", reason, record.restarts));
        record.info.updated_at_ms = now_ms();
        record.backoff_until_ms = record.info.updated_at_ms + 200 * record.restarts as u64;
        self.write_manifest(&record.info);
        Ok(())
    }

    pub fn launch_with_id(&self, spec: LaunchSpec, requested_level: &str, task: &str, hwnd: Option<u64>, forced_id: String, forced_pipe: &str) -> Result<SessionInfo, String> {
        let caps = self.capabilities();
        let (mut candidates, mut fallback_reason) = resolve_candidates(requested_level, &caps);
        let id = forced_id;
        let pipe_name = forced_pipe.to_string();
        let sink = self.event_sink.lock().unwrap().clone();
        let event_session_id = id.clone();
        let on_event: EventSink = Arc::new(move |kind: &str, message: Value| {
            if let Some(sink) = &sink {
                sink(json!({ "type": "message", "sessionId": event_session_id, "messageType": kind, "message": message }));
            }
        });
        let mut pipe_opt: Option<Arc<dyn PipeEndpoint>> = match self.ops.open_pipe(&pipe_name, on_event) {
            Ok(p) => Some(p),
            Err(err) => {
                fallback_reason = Some(format!("跨会话指令通道不可用（{}），使用前台模式", err));
                candidates.clear();
                candidates.push(Level::L0);
                None
            }
        };
        let mut errors: Vec<String> = Vec::new();
        let first_level = candidates.first().copied().unwrap_or(Level::L0);
        for level in candidates {
            if level != Level::L0 && pipe_opt.is_none() { errors.push(format!("{}无法建立控制通道", level.display_name())); continue; }
            if level == Level::L3 && !caps.l3_eligible { errors.push(format!("{}条件不满足", level.display_name())); continue; }
            let mut attempt = spec.clone();
            attempt.subsession = level == Level::L3;
            attempt.desktop = if level == Level::L2 { Some(format!("APtoolsAuto_{}", id)) } else { None };
            if level == Level::L3 {
                attempt.helper_script = self.helper_script.as_ref().map(|p| p.to_string_lossy().to_string());
                attempt.pid_file = Some(self.sessions_dir().join(format!("{}.helper.pid", id)).to_string_lossy().to_string());
            } else { attempt.helper_script = None; attempt.pid_file = None; }
            let desktop_handle = if level == Level::L2 {
                match self.ops.create_desktop(attempt.desktop.as_deref().unwrap_or("")) {
                    Ok(handle) => Some(handle),
                    Err(err) => { errors.push(format!("{}：{}", level.display_name(), err)); continue; }
                }
            } else { None };
            match self.ops.launch(&attempt) {
                Ok(pid) => {
                    let now = now_ms();
                    if level != first_level && fallback_reason.is_none() {
                        fallback_reason = Some(format!("{}启动失败，已自动降级到 {}（{}）", first_level.display_name(), level.display_name(), errors.join("；")));
                    }
                    let info = SessionInfo {
                        id: id.clone(), task: task.to_string(), state: SessionState::Starting,
                        level: level.as_str().to_string(), requested_level: requested_level.to_string(),
                        pid: Some(pid), helper_pid: if level == Level::L3 { Some(pid) } else { None },
                        hwnd, desktop_name: attempt.desktop.clone(),
                        pipe_name: if pipe_opt.is_some() { Some(pipe_name.clone()) } else { None },
                        created_at_ms: now, updated_at_ms: now, restart_count: 0,
                        last_status: None, last_checkpoint: None, error: None, fallback_reason: fallback_reason.clone(),
                    };
                    let record = SessionRecord { info: info.clone(), spec: attempt, desktop_handle, pipe: pipe_opt.take(), manually_stopped: false, breakpoint_paused: false, restarts: 0, backoff_until_ms: 0, hung_since_ms: None };
                    self.sessions.lock().unwrap().insert(id.clone(), record);
                    self.write_manifest(&info);
                    self.emit_session(&info);
                    return Ok(info);
                }
                Err(err) => {
                    if let Some(handle) = desktop_handle { self.ops.close_desktop(handle); }
                    errors.push(format!("{}：{}", level.display_name(), err));
                }
            }
        }
        if let Some(pipe) = pipe_opt.take() { pipe.close(); }
        let reason = format!("{}{}", fallback_reason.unwrap_or_default(), if errors.is_empty() { String::new() } else { format!("（{}）", errors.join("; ")) });
        Err(format!("无法启动自动化任务：{}", reason))
    }
}

impl Drop for SessionManager {
    fn drop(&mut self) {
        self.shutdown();
    }
}
#[cfg(test)]
#[path = "session_mgr_tests.rs"]
mod tests;
