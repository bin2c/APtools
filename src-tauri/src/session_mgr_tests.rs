//! Unit tests for the graded session manager (included by `session_mgr.rs`).

use super::*;
use serde_json::json;
use std::sync::atomic::{AtomicBool, AtomicU32, AtomicUsize, Ordering};
use std::sync::{Arc, Mutex};

#[derive(Clone)]
struct MockPipe {
    sent: Arc<Mutex<Vec<String>>>,
    status: Arc<Mutex<Option<Value>>>,
    checkpoint: Arc<Mutex<Option<Value>>>,
    result: Arc<Mutex<Option<String>>>,
    event_ms: Arc<Mutex<u64>>,
    closed: Arc<AtomicBool>,
    pip: Arc<Mutex<Option<String>>>,
}

impl PipeEndpoint for MockPipe {
    fn send_line(&self, line: &str) -> bool { self.sent.lock().unwrap().push(line.to_string()); true }
    fn latest_pip(&self) -> Option<String> { self.pip.lock().unwrap().clone() }
    fn last_status(&self) -> Option<Value> { self.status.lock().unwrap().clone() }
    fn last_checkpoint(&self) -> Option<Value> { self.checkpoint.lock().unwrap().clone() }
    fn result(&self) -> Option<String> { self.result.lock().unwrap().clone() }
    fn last_event_ms(&self) -> u64 { *self.event_ms.lock().unwrap() }
    fn close(&self) { self.closed.store(true, Ordering::SeqCst); }
}

struct MockOps {
    env: Mutex<EnvInfo>,
    l2: AtomicBool,
    helper: AtomicBool,
    fail_desktop: AtomicBool,
    fail_launch: AtomicBool,
    desktop_seq: AtomicUsize,
    desktops: Mutex<HashMap<usize, String>>,
    closed_desktops: Mutex<Vec<String>>,
    launched: Mutex<Vec<LaunchSpec>>,
    terminated: Mutex<Vec<u32>>,
    alive: Mutex<HashMap<u32, bool>>,
    next_pid: AtomicU32,
    pipes: Mutex<Vec<Arc<MockPipe>>>,
    foreground: Mutex<Vec<Option<u64>>>,
}

impl MockOps {
    fn new() -> Arc<Self> {
        Arc::new(Self {
            env: Mutex::new(EnvInfo { os_label: "Windows 11 Pro".into(), edition: "Pro".into(), build: 22631, is_admin: true, screen_width: 1920, screen_height: 1080, dpi_scale: 1.0, virtual_display: true, virtual_devices: vec!["虚拟显示".into()], monitor_count: 1 }),
            l2: AtomicBool::new(true), helper: AtomicBool::new(true), fail_desktop: AtomicBool::new(false), fail_launch: AtomicBool::new(false),
            desktop_seq: AtomicUsize::new(1), desktops: Mutex::new(HashMap::new()), closed_desktops: Mutex::new(Vec::new()),
            launched: Mutex::new(Vec::new()), terminated: Mutex::new(Vec::new()), alive: Mutex::new(HashMap::new()), next_pid: AtomicU32::new(1000),
            pipes: Mutex::new(Vec::new()), foreground: Mutex::new(Vec::new()),
        })
    }
    fn last_pipe(&self) -> Arc<MockPipe> { self.pipes.lock().unwrap().last().unwrap().clone() }
    fn spec() -> LaunchSpec {
        LaunchSpec { program: "python".into(), args: vec!["--task".into(), "shiny".into()], cwd: ".".into(), ..Default::default() }
    }
    fn set_alive(&self, pid: u32, alive: bool) { self.alive.lock().unwrap().insert(pid, alive); }
}

impl PlatformOps for MockOps {
    fn env_info(&self) -> EnvInfo { self.env.lock().unwrap().clone() }
    fn l2_supported(&self) -> bool { self.l2.load(Ordering::SeqCst) }
    fn helper_available(&self) -> bool { self.helper.load(Ordering::SeqCst) }
    fn create_desktop(&self, name: &str) -> Result<usize, String> {
        if self.fail_desktop.load(Ordering::SeqCst) { return Err("独立桌面创建失败".into()); }
        let handle = self.desktop_seq.fetch_add(1, Ordering::SeqCst);
        self.desktops.lock().unwrap().insert(handle, name.to_string());
        Ok(handle)
    }
    fn close_desktop(&self, handle: usize) {
        if let Some(name) = self.desktops.lock().unwrap().remove(&handle) { self.closed_desktops.lock().unwrap().push(name); }
    }
    fn close_desktop_by_name(&self, name: &str) -> bool {
        self.closed_desktops.lock().unwrap().push(name.to_string());
        true
    }
    fn launch(&self, spec: &LaunchSpec) -> Result<u32, String> {
        if self.fail_launch.load(Ordering::SeqCst) { return Err("启动进程失败".into()); }
        let pid = self.next_pid.fetch_add(1, Ordering::SeqCst);
        self.alive.lock().unwrap().insert(pid, true);
        self.launched.lock().unwrap().push(spec.clone());
        Ok(pid)
    }
    fn terminate(&self, pid: u32) -> Result<(), String> {
        self.terminated.lock().unwrap().push(pid);
        self.alive.lock().unwrap().insert(pid, false);
        Ok(())
    }
    fn is_alive(&self, pid: u32) -> bool { *self.alive.lock().unwrap().get(&pid).unwrap_or(&false) }
    fn open_pipe(&self, _name: &str, _on_event: EventSink) -> Result<Arc<dyn PipeEndpoint>, String> {
        let pipe = Arc::new(MockPipe {
            sent: Arc::new(Mutex::new(Vec::new())), status: Arc::new(Mutex::new(None)), checkpoint: Arc::new(Mutex::new(None)),
            result: Arc::new(Mutex::new(None)), event_ms: Arc::new(Mutex::new(now_ms())), closed: Arc::new(AtomicBool::new(false)),
            pip: Arc::new(Mutex::new(Some("ZmFrZQ==".into()))),
        });
        self.pipes.lock().unwrap().push(pipe.clone());
        Ok(pipe)
    }
    fn bring_to_foreground(&self, hwnd: Option<u64>) -> Result<bool, String> { self.foreground.lock().unwrap().push(hwnd); Ok(true) }
}

fn temp_dir(tag: &str) -> PathBuf {
    let dir = std::env::temp_dir().join(format!("aptools_session_test_{}_{}_{}", tag, std::process::id(), now_ms()));
    let _ = fs::create_dir_all(&dir);
    dir
}

fn manager_with(ops: Arc<MockOps>, dir: &std::path::Path, helper_exists: bool) -> Arc<SessionManager> {
    let helper = dir.join("engine_session_helper.py");
    if helper_exists { let _ = fs::write(&helper, "# helper"); }
    SessionManager::new(ops, dir.to_path_buf(), Some(helper))
}

fn write_probe(dir: &std::path::Path, l1: Option<bool>, l2: Option<bool>, l3: Option<bool>) {
    let mut compat = serde_json::Map::new();
    for (key, value) in [("L1", l1), ("L2", l2), ("L3", l3)] {
        if let Some(available) = value { compat.insert(key.into(), json!({"available": available})); }
    }
    fs::write(dir.join("bg_probe_report.json"), serde_json::to_string(&json!({"compatibility": compat})).unwrap()).unwrap();
}

#[test]
fn default_recommendation_is_conservative_foreground_without_probe() {
    let ops = MockOps::new();
    let dir = temp_dir("default_l0");
    let manager = manager_with(ops.clone(), &dir, true);
    let caps = manager.capabilities();
    // System supports desktop/subsession preconditions, but no probe report exists.
    assert!(caps.l2_supported && caps.l3_eligible);
    assert!(!caps.l1_available);
    assert_eq!(caps.recommended_level, "L0");
    assert!(caps.levels.iter().any(|l| l.level == "L2" && l.available));
    // Manual selection still works even though auto recommendation stays on foreground.
    assert_eq!(resolve_candidates("L2", &caps).0, vec![Level::L2, Level::L0]);
    assert_eq!(resolve_candidates("L3", &caps).0, vec![Level::L3, Level::L2, Level::L0]);
    let _ = fs::remove_dir_all(&dir);
}

#[test]
fn recommendation_follows_probe_report_and_system_preconditions() {
    let ops = MockOps::new();
    let dir = temp_dir("probe_rec");
    let manager = manager_with(ops.clone(), &dir, true);
    write_probe(&dir, Some(true), Some(false), Some(false));
    let caps = manager.capabilities();
    assert!(caps.l1_available);
    assert_eq!(caps.recommended_level, "L1");
    write_probe(&dir, Some(true), Some(true), None);
    assert_eq!(manager.capabilities().recommended_level, "L2");
    write_probe(&dir, Some(true), Some(true), Some(true));
    assert_eq!(manager.capabilities().recommended_level, "L3");
    // L3 probe true but system preconditions fail -> never recommend it.
    ops.env.lock().unwrap().virtual_display = false;
    let caps = manager.capabilities();
    assert!(!caps.l3_eligible);
    assert_eq!(caps.recommended_level, "L2");
    // L2 probe true but the system cannot create isolated desktops -> fall to L1.
    ops.l2.store(false, Ordering::SeqCst);
    let caps = manager.capabilities();
    assert_eq!(caps.recommended_level, "L1");
    // With L1 not confirmed either, fall back to foreground.
    write_probe(&dir, Some(false), Some(true), None);
    assert_eq!(manager.capabilities().recommended_level, "L0");
    let _ = fs::remove_dir_all(&dir);
}

#[test]
fn user_facing_fallback_text_uses_chinese_display_names_only() {
    let ops = MockOps::new();
    let dir = temp_dir("names");
    let manager = manager_with(ops.clone(), &dir, true);
    let caps = manager.capabilities();
    assert_eq!(Level::L0.display_name(), "前台托管");
    assert_eq!(Level::L1.display_name(), "窗口级软后台");
    assert_eq!(Level::L2.display_name(), "隔离桌面");
    assert_eq!(Level::L3.display_name(), "独立子会话");
    // A requested unavailable level explains the fallback in Chinese without leaking codes.
    ops.env.lock().unwrap().virtual_display = false;
    let caps_off = manager.capabilities();
    let (candidates, reason) = resolve_candidates("L3", &caps_off);
    let reason = reason.expect("fallback reason");
    assert!(reason.contains("独立子会话"));
    assert!(!reason.contains("L3"));
    assert_eq!(candidates[0], Level::L2);
    // Runtime launch failure fallback reasons are also free of raw codes.
    let _ = caps;
    ops.fail_desktop.store(true, Ordering::SeqCst);
    let info = manager.launch(MockOps::spec(), "L2", "boss", None).unwrap();
    assert_eq!(info.level, "L0");
    let text = info.fallback_reason.unwrap_or_default();
    assert!(text.contains("隔离桌面") && text.contains("前台托管"), "unexpected text: {}", text);
    assert!(!text.contains("L2") && !text.contains("L0"), "leaked level code: {}", text);
    manager.stop(&info.id, 50).unwrap();
    let _ = fs::remove_dir_all(&dir);
}

#[test]
fn launch_selects_effective_level_and_cleans_up_on_stop() {
    let ops = MockOps::new();
    let dir = temp_dir("lifecycle");
    let manager = manager_with(ops.clone(), &dir, true);
    let info = manager.launch(MockOps::spec(), "L3", "shiny", Some(42)).unwrap();
    assert_eq!(info.level, "L3");
    {
        let specs = ops.launched.lock().unwrap();
        assert_eq!(specs.len(), 1);
        assert!(specs[0].subsession && specs[0].helper_script.is_some());
        assert!(specs[0].desktop.is_none());
    }
    let manifest = dir.join("automation_sessions").join(format!("{}.json", info.id));
    assert!(manifest.is_file());
    let stopped = manager.stop(&info.id, 50).unwrap();
    assert_eq!(stopped.state, SessionState::Stopped);
    assert!(ops.terminated.lock().unwrap().contains(&info.pid.unwrap()));
    assert!(!manifest.exists());
    assert!(ops.last_pipe().closed.load(Ordering::SeqCst));
    let _ = fs::remove_dir_all(&dir);
}

#[test]
fn l2_uses_isolated_desktop_and_falls_back_to_l0_when_desktop_fails() {
    let ops = MockOps::new();
    let dir = temp_dir("l2");
    let manager = manager_with(ops.clone(), &dir, true);
    let info = manager.launch(MockOps::spec(), "L2", "route", None).unwrap();
    assert_eq!(info.level, "L2");
    {
        let specs = ops.launched.lock().unwrap();
        assert!(specs[0].desktop.as_deref().unwrap().starts_with("APtoolsAuto_"));
        assert!(!specs[0].subsession);
        assert_eq!(info.desktop_name, specs[0].desktop);
    }
    manager.stop(&info.id, 50).unwrap();
    assert!(ops.closed_desktops.lock().unwrap().iter().any(|n| n.starts_with("APtoolsAuto_")));

    ops.fail_desktop.store(true, Ordering::SeqCst);
    let fallback = manager.launch(MockOps::spec(), "L2", "boss", None).unwrap();
    assert_eq!(fallback.level, "L0");
    assert!(fallback.fallback_reason.is_some());
    {
        let specs = ops.launched.lock().unwrap();
        assert!(specs.last().unwrap().desktop.is_none());
    }
    manager.stop(&fallback.id, 50).unwrap();
    let _ = fs::remove_dir_all(&dir);
}

#[test]
fn emergency_stop_takeover_resume_pip_and_checkpoints() {
    let ops = MockOps::new();
    let dir = temp_dir("ipc");
    let manager = manager_with(ops.clone(), &dir, true);
    let info = manager.launch(MockOps::spec(), "L2", "shiny", Some(77)).unwrap();
    let pipe = ops.last_pipe();
    let started = std::time::Instant::now();
    assert_eq!(manager.emergency_stop_all(), 1);
    assert!(started.elapsed() < Duration::from_millis(100));
    manager.takeover(&info.id).unwrap();
    manager.resume(&info.id).unwrap();
    let sent = pipe.sent.lock().unwrap().clone();
    assert!(sent.iter().any(|l| l.contains("emergency_stop")));
    assert!(sent.iter().any(|l| l.contains("takeover")));
    assert!(sent.iter().any(|l| l.contains("resume")));
    assert_eq!(ops.foreground.lock().unwrap().as_slice(), &[Some(77)]);
    assert_eq!(manager.pip_frame(&info.id).as_deref(), Some("ZmFrZQ=="));
    *pipe.checkpoint.lock().unwrap() = Some(json!({"type":"checkpoint","stepIndex":3,"state":"RUNNING"}));
    *pipe.status.lock().unwrap() = Some(json!({"type":"status","state":"paused"}));
    let listed = manager.list_sessions();
    assert_eq!(listed[0].last_checkpoint.as_ref().unwrap()["stepIndex"], 3);
    assert_eq!(listed[0].state, SessionState::Paused);
    manager.stop(&info.id, 50).unwrap();
    let _ = fs::remove_dir_all(&dir);
}

#[test]
fn watchdog_restarts_crashed_process_and_keeps_checkpoint() {
    let ops = MockOps::new();
    let dir = temp_dir("watchdog");
    let manager = manager_with(ops.clone(), &dir, true);
    let info = manager.launch(MockOps::spec(), "L2", "boss", None).unwrap();
    let pipe = ops.last_pipe();
    *pipe.checkpoint.lock().unwrap() = Some(json!({"type":"checkpoint","stepIndex":2,"totalSteps":5,"state":"RUNNING"}));
    *pipe.event_ms.lock().unwrap() = now_ms();
    let pid = info.pid.unwrap();
    ops.set_alive(pid, false);
    manager.watchdog_tick();
    assert_eq!(ops.launched.lock().unwrap().len(), 2, "watchdog should relaunch once");
    let restarted = manager.get_session(&info.id).unwrap();
    assert_eq!(restarted.restart_count, 1);
    assert_eq!(restarted.last_checkpoint.as_ref().unwrap()["stepIndex"], 2);
    assert!(restarted.pid != Some(pid));
    assert!(matches!(restarted.state, SessionState::Recovering | SessionState::Running));
    assert!(ops.closed_desktops.lock().unwrap().len() >= 1);
    manager.stop(&info.id, 50).unwrap();
    let _ = fs::remove_dir_all(&dir);
}

#[test]
fn orphan_manifests_are_cleaned_on_startup() {
    let ops = MockOps::new();
    let dir = temp_dir("orphan");
    let sessions_dir = dir.join("automation_sessions");
    fs::create_dir_all(&sessions_dir).unwrap();
    ops.alive.lock().unwrap().insert(5001, true);
    let manifest = SessionManifest { id: "old".into(), pid: Some(5001), helper_pid: None, desktop_name: Some("APtoolsAuto_old".into()), pipe_name: None, level: "L2".into(), created_at_ms: 1, owner_pid: std::process::id().wrapping_add(1) };
    fs::write(sessions_dir.join("old.json"), serde_json::to_string(&manifest).unwrap()).unwrap();
    let manager = manager_with(ops.clone(), &dir, true);
    assert_eq!(manager.recover_orphans(), 1);
    assert!(ops.terminated.lock().unwrap().contains(&5001));
    assert!(ops.closed_desktops.lock().unwrap().contains(&"APtoolsAuto_old".to_string()));
    assert!(!sessions_dir.join("old.json").exists());
    let _ = fs::remove_dir_all(&dir);
}

#[test]
fn master_shutdown_clears_held_windows_and_prevents_watchdog_restart() {
    let ops = MockOps::new();
    let dir = temp_dir("master-stop");
    let manager = manager_with(ops.clone(), &dir, true);
    let info = manager.launch(MockOps::spec(), "L2", "shiny", Some(77)).unwrap();
    manager.takeover(&info.id).unwrap();
    assert!(manager.has_active_sessions());
    manager.shutdown();
    manager.watchdog_tick();
    assert!(!manager.has_active_sessions());
    assert!(manager.resume(&info.id).is_err());
    assert!(manager.get_session(&info.id).unwrap().pid.is_none());
    let next = manager.launch(MockOps::spec(), "L2", "shiny", Some(77)).unwrap();
    manager.stop(&next.id, 10).unwrap();
    let _ = fs::remove_dir_all(&dir);
}

#[test]
fn session_callbacks_can_query_sessions_without_deadlock() {
    let ops = MockOps::new();
    let dir = temp_dir("hud-reentry");
    let manager = manager_with(ops.clone(), &dir, true);
    let weak = Arc::downgrade(&manager);
    manager.set_event_sink(Arc::new(move |_| {
        if let Some(mgr) = weak.upgrade() {
            assert!(mgr.sessions.try_lock().is_ok(), "session event under mutex");
            let _ = mgr.has_active_sessions();
        }
    }));
    let info = manager.launch(MockOps::spec(), "L2", "route", Some(77)).unwrap();
    manager.takeover(&info.id).unwrap();
    manager.resume(&info.id).unwrap();
    ops.set_alive(info.pid.unwrap(), false);
    manager.watchdog_tick();
    manager.stop(&info.id, 0).unwrap();
}


#[test]
fn breakpoint_pause_survives_running_heartbeats_and_stale_watchdog_until_resumed() {
    let ops = MockOps::new();
    let dir = temp_dir("breakpoint-pause-hold");
    let manager = manager_with(ops.clone(), &dir, true);
    let info = manager.launch(MockOps::spec(), "L0", "shiny", Some(88)).unwrap();
    let pipe = ops.last_pipe();

    // Enter F8 breakpoint pause
    let paused = manager.breakpoint_pause(&info.id).unwrap();
    assert_eq!(paused.state, SessionState::Paused);
    assert!(manager.is_session_paused(&info.id));

    // In-flight running heartbeat ("follow") arriving after F8 pause MUST NOT flip state back to Running
    *pipe.status.lock().unwrap() = Some(json!({
        "type": "status",
        "state": "follow",
        "waypoint": 18,
        "totalWaypoints": 314,
        "heartbeat": true
    }));
    let synced = manager.get_session(&info.id).unwrap();
    assert_eq!(synced.state, SessionState::Paused);
    assert!(manager.is_session_paused(&info.id));

    // Watchdog MUST NOT kill or restart a breakpoint-paused session even if heartbeat goes stale
    *pipe.event_ms.lock().unwrap() = 1;
    manager.watchdog_tick();
    let after_wd = manager.get_session(&info.id).unwrap();
    assert_eq!(after_wd.state, SessionState::Paused);
    assert_eq!(after_wd.restart_count, 0);

    // Press F8 again to resume: state flips to Running and stale breakpoint_pause heartbeat cannot re-pause it
    let resumed = manager.resume(&info.id).unwrap();
    assert_eq!(resumed.state, SessionState::Running);
    assert!(!manager.is_session_paused(&info.id));
    *pipe.status.lock().unwrap() = Some(json!({
        "type": "status",
        "state": "paused",
        "reason": "breakpoint_pause",
        "heartbeat": true
    }));
    let after_stale = manager.get_session(&info.id).unwrap();
    assert_eq!(after_stale.state, SessionState::Running);

    manager.stop(&info.id, 0).unwrap();
    let _ = fs::remove_dir_all(&dir);
}
