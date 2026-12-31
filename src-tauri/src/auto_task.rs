use std::io::{BufRead, BufReader, Write};
use std::path::PathBuf;
use std::process::{Child, ChildStdin, Command, Stdio};
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::{Arc, Mutex};
use std::thread;

use tauri::{AppHandle, Emitter, Manager};

use crate::models::{AutoTaskCheckpoint, AutoTaskStatus};
use crate::AppState;

pub struct AutoTaskManager {
    generation: Arc<AtomicU64>,
    child: Mutex<Option<Child>>,
    stdin: Mutex<Option<ChildStdin>>,
    status: Arc<Mutex<AutoTaskStatus>>,
    restore_window_flag: Arc<AtomicBool>,
    paused: Arc<AtomicBool>,
    active_hwnd: Arc<Mutex<Option<isize>>>,
    active_hud_title: Arc<Mutex<String>>,
}

impl AutoTaskManager {
    pub fn new() -> Self {
        Self {
            generation: Arc::new(AtomicU64::new(0)),
            child: Mutex::new(None),
            stdin: Mutex::new(None),
            status: Arc::new(Mutex::new(AutoTaskStatus::default())),
            restore_window_flag: Arc::new(AtomicBool::new(false)),
            paused: Arc::new(AtomicBool::new(false)),
            active_hwnd: Arc::new(Mutex::new(None)),
            active_hud_title: Arc::new(Mutex::new(String::new())),
        }
    }

    pub fn status(&self) -> AutoTaskStatus {
        self.status
            .lock()
            .map(|g| g.clone())
            .unwrap_or_default()
    }

    fn resolve_script_path(app: &AppHandle) -> Result<PathBuf, String> {
        crate::runtime_paths::resolve_engine_file(Some(app), "auto_task_runner.py")
    }

    pub fn start(
        &self,
        app: AppHandle,
        task_id: String,
        hwnd: Option<isize>,
        start_step: u32,
        dry_run: bool,
        diag_dir: PathBuf,
    ) -> Result<AutoTaskStatus, String> {
        if task_id.starts_with("kibo_duel") { return Err("此任务已移除".into()); }
        if self.status().running || crate::session_commands::has_active_automation() {
            return Err("已有自动探索或自动任务正在运行，请先停止当前任务".into());
        }
        // A fresh user start resets only the retry budget; watchdog restarts keep the persisted budget.
        if let Ok(data_dir) = app.path().app_data_dir() {
            let _ = std::fs::remove_file(data_dir.join("automation").join("round005_retry_budget.json"));
        }
        let dispatch = matches!(
            task_id.as_str(),
            "homestead_dispatch"
                | "homestead_preview"
                | "homestead_apply"
                | "homestead_dispatch_full"
                | "homestead_preview_full"
        );
        let catalog = if dispatch {
            if hwnd.unwrap_or_default() == 0 {
                return Err("请先绑定游戏窗口".into());
            }
            Some(crate::runtime_paths::resolve_public_asset_or_write(
                Some(&app), "homestead-kibos.json", include_str!("../../public/homestead-kibos.json"),
            )?)
        } else { None };
        // Clean up only a stale exited handle; never kill a running task to steal its window.
        if !self.status().running {
            self.stop_silent();
        }

        let script = Self::resolve_script_path(&app)?;
        let python = crate::runtime_paths::resolve_python_exe(Some(&app));

        // For 奇波循环 (silver_farm), minimize APtools on single-monitor setups and bring game to foreground
        // so Codex's proven KiboLoop engine can immediately capture and send inputs.
        let mut codex_targets_path: Option<PathBuf> = None;
        if task_id.starts_with("silver_farm") && !dry_run {
            let use_codex_filter = !task_id.contains(":nocodex");
            if use_codex_filter {
                if let Some(app_state) = app.try_state::<AppState>() {
                    if let Ok(entries) = app_state.db.list_kibo_progress() {
                        let mut pending_names: Vec<String> = Vec::new();
                        let mut completed_names: Vec<String> = Vec::new();
                        let mut remaining_map = serde_json::Map::new();
                        for e in entries {
                            if !e.unlocked || e.name.trim().is_empty() {
                                continue;
                            }
                            let name = e.name.trim().to_string();
                            let target = e.target_casts.max(50);
                            if e.skill_casts >= target {
                                if !completed_names.contains(&name) {
                                    completed_names.push(name);
                                }
                            } else {
                                let rem = target.saturating_sub(e.skill_casts).max(1);
                                if !pending_names.contains(&name) {
                                    pending_names.push(name.clone());
                                }
                                remaining_map.insert(name, serde_json::Value::from(rem));
                            }
                        }
                        if !pending_names.is_empty() || !completed_names.is_empty() {
                            let _ = std::fs::create_dir_all(&diag_dir);
                            let out = diag_dir.join("codex_skill_targets.json");
                            let payload = serde_json::json!({
                                "enabled": true,
                                "pendingNames": pending_names,
                                "completedNames": completed_names,
                                "remainingCasts": remaining_map,
                            });
                            if let Ok(text) = serde_json::to_string_pretty(&payload) {
                                if std::fs::write(&out, text).is_ok() {
                                    codex_targets_path = Some(out);
                                }
                            }
                        }
                    }
                }
            }

            if let Some(app_state) = app.try_state::<AppState>() {
                let did_min = app_state.task_hud.minimize_main_if_needed(&app, hwnd);
                self.restore_window_flag.store(did_min, Ordering::SeqCst);
            }
            if let Some(h) = hwnd.filter(|&v| v != 0) {
                let _ = crate::window_mgr::focus_window(h);
            }
        } else if (dispatch || task_id.starts_with("map_boss")) && !dry_run {
            if let Some(app_state) = app.try_state::<AppState>() {
                let did_min = app_state.task_hud.minimize_main_if_needed(&app, hwnd);
                self.restore_window_flag.store(did_min, Ordering::SeqCst);
            }
            if let Some(h) = hwnd.filter(|&v| v != 0) {
                let _ = crate::window_mgr::focus_window(h);
            }
        } else {
            self.restore_window_flag.store(false, Ordering::SeqCst);
        }

        // Map-boss resume must carry the persisted queue-signature detail to Python; the engine
        // verifies account/target/order/rounds/version before accepting any historical progress.
        let resume_checkpoint: Option<String> = if task_id.starts_with("map_boss") && start_step > 0 {
            app.try_state::<AppState>()
                .and_then(|state| state.db.list_auto_task_checkpoints().ok())
                .and_then(|rows| rows.into_iter().find(|row| row.task_id == "map_boss"))
                .map(|row| row.detail)
                .filter(|detail| !detail.trim().is_empty())
        } else {
            None
        };

        let _ = crate::session_commands::prune_logs_if_over_limit(
            &crate::session_commands::app_data_dir(&app),
            crate::session_commands::MAX_LOG_DIR_BYTES,
        );

        let mut cmd = Command::new(&python);
        cmd.env("APTOOLS_MANAGED_HOTKEY", "1");
        if task_id.starts_with("map_boss") {
            if let Some(state) = app.try_state::<AppState>() {
                cmd.env("APTOOLS_BOSS_ACCOUNT", state.db.get_active_uid());
            }
        }
        cmd.arg(&script)
            .arg("--task-id")
            .arg(&task_id)
            .arg("--hwnd")
            .arg(hwnd.unwrap_or(0).to_string())
            .arg("--start-step")
            .arg(start_step.to_string())
            .arg("--diag-dir")
            .arg(&diag_dir);
        if let Some(detail) = resume_checkpoint.as_deref() {
            cmd.arg("--resume-checkpoint").arg(detail);
        }
        if let Some(path) = catalog {
            cmd.arg("--homestead-catalog").arg(path);
        }
        if let Some(ref targets_file) = codex_targets_path {
            cmd.arg("--codex-targets").arg(targets_file);
        }
        if dry_run {
            cmd.arg("--dry-run");
        }
        cmd.env("PYTHONIOENCODING", "utf-8")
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
            crate::runtime_paths::format_python_spawn_error("启动后台自动化引擎", &python, e)
        })?;

        let child_stdin = child.stdin.take();
        let child_stdout = child
            .stdout
            .take()
            .ok_or_else(|| "无法获取自动化引擎输出流".to_string())?;
        let child_stderr = child.stderr.take();

        if let Ok(mut g) = self.child.lock() {
            *g = Some(child);
        }
        if let Ok(mut g) = self.stdin.lock() {
            *g = child_stdin;
        }

        let generation = self.generation.fetch_add(1, Ordering::SeqCst) + 1;
        let current = self.generation.clone();
        if let Some(stderr_pipe) = child_stderr {
            let current = current.clone();
            let status_err_ref = Arc::clone(&self.status);
            let app_err = app.clone();
            thread::spawn(move || {
                let reader = BufReader::new(stderr_pipe);
                for line in reader.lines().map_while(Result::ok) {
                    let trimmed = line.trim();
                    if trimmed.is_empty() {
                        continue;
                    }
                    if let Ok(mut g) = status_err_ref.lock() {
                        if current.load(Ordering::SeqCst) != generation { break; }
                        let stamp = chrono::Local::now().format("%H:%M:%S");
                        g.logs.push(format!("[{stamp}] [STDERR] {trimmed}"));
                        if g.logs.len() > 1000 {
                            let excess = g.logs.len() - 1000;
                            g.logs.drain(0..excess);
                        }
                        if trimmed.contains("Error") || trimmed.contains("Exception") {
                            g.message = format!("引擎异常: {trimmed}");
                        }
                        let _ = app_err.emit("auto-task-update", &*g);
                    }
                }
            });
        }

        let init = AutoTaskStatus {
            running: true,
            fsm_state: "PREFLIGHT".to_string(),
            active_task_id: Some(task_id.clone()),
            active_task_name: Some(task_id.clone()),
            step_index: start_step,
            total_steps: 0,
            retry_count: 0,
            recovery_count: 0,
            background_mode: !dry_run && !dispatch,
            message: "正在初始化后台任务状态机...".to_string(),
            last_screenshot_path: None,
            logs: vec![format!(
                "[{}] 启动后台任务引擎（断点起始步：{}）",
                chrono::Local::now().format("%H:%M:%S"),
                start_step + 1
            )],
        };
        if let Ok(mut g) = self.status.lock() {
            *g = init.clone();
        }
        let _ = app.emit("auto-task-update", &init);

        let fallback_hud_title = if task_id.starts_with("homestead_preview") {
            "正在选出最优家园奇波".to_string()
        } else if task_id.starts_with("homestead_apply") {
            "正在一键派入已选奇波".to_string()
        } else if dispatch {
            "家园奇波派驻".to_string()
        } else if task_id.starts_with("silver_farm") {
            "正在刷奇波技能次数".to_string()
        } else if task_id.starts_with("map_boss") || task_id.starts_with("boss_farm") {
            "自动刷地图Boss 正在执行中".to_string()
        } else {
            "后台自动任务正在执行中".to_string()
        };
        self.paused.store(false, Ordering::SeqCst);
        if let Ok(mut g) = self.active_hwnd.lock() {
            *g = hwnd;
        }
        if let Ok(mut g) = self.active_hud_title.lock() {
            *g = fallback_hud_title.clone();
        }
        if let Some(app_state) = app.try_state::<AppState>() {
            app_state.task_hud.show(&app, hwnd, "auto_task", &fallback_hud_title, &init.message);
        }

        let status_ref = Arc::clone(&self.status);
        let restore_flag_reader = Arc::clone(&self.restore_window_flag);
        let paused_reader = Arc::clone(&self.paused);
        thread::spawn(move || {
            let reader = BufReader::new(child_stdout);
            for line in reader.lines().map_while(Result::ok) {
                let Ok(val) = serde_json::from_str::<serde_json::Value>(&line) else {
                    continue;
                };
                let msg_type = val.get("type").and_then(|v| v.as_str()).unwrap_or("state");
                let fsm_state = val
                    .get("fsmState")
                    .and_then(|v| v.as_str())
                    .unwrap_or("RUNNING")
                    .to_string();
                let task_id_val = val.get("taskId").and_then(|v| v.as_str()).map(String::from);
                let task_name_val = val
                    .get("taskName")
                    .and_then(|v| v.as_str())
                    .map(String::from);
                let step_index = val.get("stepIndex").and_then(|v| v.as_u64()).unwrap_or(0) as u32;
                let total_steps = val.get("totalSteps").and_then(|v| v.as_u64()).unwrap_or(0) as u32;
                let retry_count = val.get("retryCount").and_then(|v| v.as_u64()).unwrap_or(0) as u32;
                let recovery_count =
                    val.get("recoveryCount").and_then(|v| v.as_u64()).unwrap_or(0) as u32;
                let message = val
                    .get("message")
                    .and_then(|v| v.as_str())
                    .unwrap_or("")
                    .to_string();
                let screenshot_path = val
                    .get("screenshotPath")
                    .and_then(|v| v.as_str())
                    .map(String::from);

                let still_running = matches!(
                    fsm_state.as_str(),
                    "PREFLIGHT" | "RUNNING" | "PAUSED" | "L1_RETRY" | "L2_RECOVER"
                );

                let structured_checkpoint = checkpoint_detail_from_event(&val);
                // Persist L3 checkpoint to SQLite or clear on DONE
                if let Some(app_state) = app.try_state::<AppState>() {
                    if let Some(tid) = task_id_val.as_deref() {
                        if msg_type == "checkpoint" || fsm_state == "SUSPENDED_CHECKPOINT" {
                            let _ = app_state.db.save_auto_task_checkpoint(&AutoTaskCheckpoint {
                                task_id: tid.to_string(),
                                task_name: task_name_val
                                    .clone()
                                    .unwrap_or_else(|| tid.to_string()),
                                step_index,
                                total_steps,
                                state: fsm_state.clone(),
                                detail: structured_checkpoint
                                    .unwrap_or_else(|| message.clone()),
                                updated_at: String::new(),
                            });
                        } else if fsm_state == "DONE" {
                            let _ = app_state.db.clear_auto_task_checkpoint(tid);
                        }
                    }
                }

                if let Ok(mut g) = status_ref.lock() {
                    if current.load(Ordering::SeqCst) != generation { return; }
                    g.running = still_running;
                    g.fsm_state = fsm_state.clone();
                    if task_id_val.is_some() {
                        g.active_task_id = task_id_val;
                    }
                    if task_name_val.is_some() {
                        g.active_task_name = task_name_val.clone();
                    }
                    g.step_index = step_index;
                    g.total_steps = total_steps;
                    g.retry_count = retry_count;
                    g.recovery_count = recovery_count;
                    g.message = message.clone();
                    if screenshot_path.is_some() {
                        g.last_screenshot_path = screenshot_path;
                    }
                    let stamp = chrono::Local::now().format("%H:%M:%S");
                    g.logs.push(format!("[{stamp}] [{fsm_state}] {message}"));
                    if g.logs.len() > 1000 {
                        let excess = g.logs.len() - 1000;
                        g.logs.drain(0..excess);
                    }
                    let _ = app.emit("auto-task-update", &*g);
                    let is_silver = g
                        .active_task_id
                        .as_deref()
                        .map(|id| id.starts_with("silver_farm"))
                        .unwrap_or(false);
                    if is_silver && (message.contains("技能回写") || fsm_state == "DONE") {
                        let _ = app.emit(
                            "kibo-progress-updated",
                            serde_json::json!({ "source": "silver_farm" }),
                        );
                    }
                    let is_homestead = g
                        .active_task_id
                        .as_deref()
                        .map(|id| id.starts_with("homestead_"))
                        .unwrap_or(false);
                    if is_homestead && (fsm_state == "DONE" || fsm_state == "ERROR") {
                        let _ = app.emit(
                            "homestead-plan-updated",
                            serde_json::json!({ "fsmState": fsm_state }),
                        );
                    }
                    let is_boss = g
                        .active_task_id
                        .as_deref()
                        .map(|id| id.starts_with("map_boss"))
                        .unwrap_or(false);
                    if is_boss
                        && (message.contains("剩余")
                            || message.contains("结案核对")
                            || message.contains("已确认击杀")
                            || fsm_state == "DONE")
                    {
                        let _ = app.emit(
                            "boss-daily-counts-updated",
                            serde_json::json!({ "fsmState": fsm_state }),
                        );
                    }
                }
                if let Some(app_state) = app.try_state::<AppState>() {
                    if still_running {
                        let detail = if paused_reader.load(Ordering::SeqCst) || fsm_state == "PAUSED" {
                            "已断点暂停 · 按 F8 继续".to_string()
                        } else if total_steps > 0 && !message.starts_with('[') {
                            format!("{step_index}/{total_steps} · {message}")
                        } else {
                            message.clone()
                        };
                        app_state.task_hud.show(&app, hwnd, "auto_task", &fallback_hud_title, &detail);
                    } else {
                        paused_reader.store(false, Ordering::SeqCst);
                        app_state.task_hud.hide_for_key(&app, "auto_task");
                    }
                }
            }

            if current.load(Ordering::SeqCst) != generation { return; }
            paused_reader.store(false, Ordering::SeqCst);
            if let Some(app_state) = app.try_state::<AppState>() {
                app_state.task_hud.hide_for_key(&app, "auto_task");
            }
            crate::task_hud::TaskHudManager::restore_main_if_needed(&app, &restore_flag_reader);
            if let Ok(mut g) = status_ref.lock() {
                if current.load(Ordering::SeqCst) != generation { return; }
                if g.running {
                    g.running = false;
                    g.fsm_state = "IDLE".to_string();
                    let _ = app.emit("auto-task-update", &*g);
                    if g.active_task_id
                        .as_deref()
                        .map(|id| id.starts_with("silver_farm"))
                        .unwrap_or(false)
                    {
                        let _ = app.emit(
                            "kibo-progress-updated",
                            serde_json::json!({ "source": "silver_farm" }),
                        );
                    }
                }
            }
        });

        Ok(init)
    }

    pub fn toggle_pause(&self, app: &AppHandle) -> Option<bool> {
        if !self.status().running {
            return None;
        }
        let next_paused = !self.paused.load(Ordering::SeqCst);
        let cmd_line = if next_paused { "{\"cmd\":\"pause\"}" } else { "{\"cmd\":\"resume\"}" };
        let sent = self
            .stdin
            .lock()
            .ok()
            .and_then(|mut g| {
                g.as_mut().map(|stdin| {
                    writeln!(stdin, "{cmd_line}").is_ok() && stdin.flush().is_ok()
                })
            })
            .unwrap_or(false);
        if !sent {
            return None;
        }
        self.paused.store(next_paused, Ordering::SeqCst);
        let hwnd = self.active_hwnd.lock().ok().and_then(|g| *g);
        let title = self
            .active_hud_title
            .lock()
            .ok()
            .map(|g| g.clone())
            .filter(|s| !s.is_empty())
            .unwrap_or_else(|| "后台自动任务".to_string());
        if !next_paused {
            if let Some(h) = hwnd.filter(|&v| v != 0) {
                let _ = crate::window_mgr::focus_window(h);
            }
        }
        let msg = if next_paused {
            "已断点暂停（按 F8 继续，此时可自由切窗口）"
        } else {
            "已从断点恢复，继续执行"
        };
        if let Ok(mut g) = self.status.lock() {
            let state_label = if next_paused { "PAUSED" } else { "RUNNING" };
            g.fsm_state = state_label.to_string();
            g.message = msg.to_string();
            let stamp = chrono::Local::now().format("%H:%M:%S");
            g.logs.push(format!("[{stamp}] [{state_label}] {msg}"));
            if g.logs.len() > 1000 {
                let excess = g.logs.len() - 1000;
                g.logs.drain(0..excess);
            }
            let _ = app.emit("auto-task-update", &*g);
        }
        if let Some(app_state) = app.try_state::<AppState>() {
            let detail = if next_paused { "已断点暂停 · 按 F8 继续" } else { "已从断点恢复" };
            app_state.task_hud.show(app, hwnd, "auto_task", &title, detail);
        }
        Some(next_paused)
    }

    pub fn emergency_stop(&self, app: &AppHandle) -> AutoTaskStatus {
        self.paused.store(false, Ordering::SeqCst);
        if let Some(app_state) = app.try_state::<AppState>() {
            app_state.task_hud.hide_for_key(app, "auto_task");
        }
        if let Ok(mut g) = self.stdin.lock() {
            if let Some(mut stdin) = g.take() {
                let _ = writeln!(stdin, "{{\"cmd\":\"stop\"}}");
                let _ = stdin.flush();
            }
        }
        // Give worker up to 600ms to release combat keys & save L3 checkpoint before hard kill
        let child_opt = self.child.lock().ok().and_then(|mut g| g.take());
        if let Some(child) = child_opt {
            crate::runtime_paths::stop_child_gracefully(child, 600);
        }
        self.generation.fetch_add(1, Ordering::SeqCst);
        if let Ok(mut g) = self.status.lock() {
            if g.running {
                g.running = false;
                g.fsm_state = "SUSPENDED_CHECKPOINT".to_string();
                let stamp = chrono::Local::now().format("%H:%M:%S");
                let stop_msg = "已触发全局急停，安全释放按键并保留断点".to_string();
                g.message = stop_msg.clone();
                g.logs.push(format!("[{stamp}] [STOP] {stop_msg}"));
                let _ = app.emit("auto-task-update", &*g);
            }
            return g.clone();
        }
        AutoTaskStatus::default()
    }

    pub fn stop_silent(&self) {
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
    }
}

impl Drop for AutoTaskManager {
    fn drop(&mut self) {
        self.stop_silent();
    }
}

/// Serialize the engine's structured checkpoint object for SQLite persistence.
/// Legacy plain-text events fall back to the human message in the reader loop.
fn checkpoint_detail_from_event(val: &serde_json::Value) -> Option<String> {
    val.get("checkpoint")
        .filter(|value| !value.is_null())
        .map(|value| value.to_string())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn sample_event() -> serde_json::Value {
        serde_json::json!({
            "type": "checkpoint",
            "fsmState": "SUSPENDED_CHECKPOINT",
            "taskId": "map_boss",
            "stepIndex": 1,
            "totalSteps": 3,
            "message": "已经确认 1/3 轮",
            "checkpoint": {
                "version": "bossq-v1",
                "account": "uid-A",
                "targets": "boss:菜鸡:2;boss:雷雷云:1",
                "signature": "0123456789abcdef",
                "completed": 1,
                "total": 3,
                "cycle": 0
            }
        })
    }

    #[test]
    fn structured_checkpoint_detail_is_persisted_as_json() {
        let value = sample_event();
        let detail = checkpoint_detail_from_event(&value).expect("structured detail");
        let parsed: serde_json::Value = serde_json::from_str(&detail).expect("valid detail json");
        assert_eq!(parsed["signature"], "0123456789abcdef");
        assert_eq!(parsed["completed"], 1);
        assert_eq!(parsed["total"], 3);
        assert_eq!(value["totalSteps"], 3);
        assert_eq!(value["stepIndex"], 1);
    }

    #[test]
    fn legacy_message_without_structured_detail_returns_none() {
        let value = serde_json::json!({"type": "checkpoint", "message": "旧版断点"});
        assert!(checkpoint_detail_from_event(&value).is_none());
    }
}
