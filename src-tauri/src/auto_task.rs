use std::io::{BufRead, BufReader, Write};
use std::path::PathBuf;
use std::process::{Child, ChildStdin, Command, Stdio};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::thread;

use tauri::{AppHandle, Emitter, Manager};

use crate::models::{AutoTaskCheckpoint, AutoTaskStatus};
use crate::AppState;

pub struct AutoTaskManager {
    child: Mutex<Option<Child>>,
    stdin: Mutex<Option<ChildStdin>>,
    status: Arc<Mutex<AutoTaskStatus>>,
    restore_window_flag: Arc<AtomicBool>,
}

impl AutoTaskManager {
    pub fn new() -> Self {
        Self {
            child: Mutex::new(None),
            stdin: Mutex::new(None),
            status: Arc::new(Mutex::new(AutoTaskStatus::default())),
            restore_window_flag: Arc::new(AtomicBool::new(false)),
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
        self.emergency_stop(&app);

        let script = Self::resolve_script_path(&app)?;
        let python = crate::runtime_paths::resolve_python_exe(Some(&app));

        // For 奇波循环 (silver_farm), minimize APtools on single-monitor setups and bring game to foreground
        // so Codex's proven KiboLoop engine can immediately capture and send inputs.
        let mut codex_targets_path: Option<PathBuf> = None;
        let mut ranch_config_path: Option<PathBuf> = None;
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
        } else if task_id.starts_with("map_boss") && !dry_run {
            if let Some(app_state) = app.try_state::<AppState>() {
                let did_min = app_state.task_hud.minimize_main_if_needed(&app, hwnd);
                self.restore_window_flag.store(did_min, Ordering::SeqCst);
            }
            if let Some(h) = hwnd.filter(|&v| v != 0) {
                let _ = crate::window_mgr::focus_window(h);
            }
        } else if task_id.starts_with("kibo_ranch:") && !dry_run {
            if let Some(app_state) = app.try_state::<AppState>() {
                let uid = app_state.db.get_active_uid();
                if let Ok(Some(cfg_json)) = app_state
                    .db
                    .load_kv_json_for_uid("kibo_ranch_config_v1", &uid)
                {
                    let _ = std::fs::create_dir_all(&diag_dir);
                    let out = diag_dir.join("kibo_ranch_config.json");
                    if std::fs::write(&out, cfg_json.as_bytes()).is_ok() {
                        ranch_config_path = Some(out);
                    }
                }
                let did_min = app_state.task_hud.minimize_main_if_needed(&app, hwnd);
                self.restore_window_flag.store(did_min, Ordering::SeqCst);
            }
            if let Some(h) = hwnd.filter(|&v| v != 0) {
                let _ = crate::window_mgr::focus_window(h);
            }
        } else {
            self.restore_window_flag.store(false, Ordering::SeqCst);
        }

        let mut cmd = Command::new(&python);
        cmd.arg(&script)
            .arg("--task-id")
            .arg(&task_id)
            .arg("--hwnd")
            .arg(hwnd.unwrap_or(0).to_string())
            .arg("--start-step")
            .arg(start_step.to_string())
            .arg("--diag-dir")
            .arg(&diag_dir);
        if let Some(ref targets_file) = codex_targets_path {
            cmd.arg("--codex-targets").arg(targets_file);
        }
        if let Some(ref ranch_file) = ranch_config_path {
            cmd.arg("--ranch-config").arg(ranch_file);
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

        if let Some(stderr_pipe) = child_stderr {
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
                        let stamp = chrono::Local::now().format("%H:%M:%S");
                        g.logs.push(format!("[{stamp}] [STDERR] {trimmed}"));
                        if g.logs.len() > 80 {
                            let excess = g.logs.len() - 80;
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
            background_mode: !dry_run,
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

        let fallback_hud_title = if task_id.starts_with("silver_farm") {
            "奇波循环自动任务正在执行中".to_string()
        } else if task_id.starts_with("map_boss") || task_id.starts_with("boss_farm") {
            "大世界 Boss 自动讨伐正在执行中".to_string()
        } else if task_id == "kibo_ranch:sort" {
            "奇波小屋自动整理正在执行中".to_string()
        } else {
            "后台自动任务正在执行中".to_string()
        };
        if let Some(app_state) = app.try_state::<AppState>() {
            if app_state.task_hud.is_main_backgrounded(&app, hwnd) {
                app_state.task_hud.show(
                    &app,
                    hwnd,
                    "auto_task",
                    &fallback_hud_title,
                    &init.message,
                );
            }
        }

        let status_ref = Arc::clone(&self.status);
        let hud_fallback_title = fallback_hud_title;
        let restore_flag_reader = Arc::clone(&self.restore_window_flag);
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
                    "PREFLIGHT" | "RUNNING" | "L1_RETRY" | "L2_RECOVER"
                );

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
                                detail: message.clone(),
                                updated_at: String::new(),
                            });
                        } else if fsm_state == "DONE" {
                            let _ = app_state.db.clear_auto_task_checkpoint(tid);
                        }
                    }
                }

                if let Ok(mut g) = status_ref.lock() {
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
                    if g.logs.len() > 80 {
                        let excess = g.logs.len() - 80;
                        g.logs.drain(0..excess);
                    }
                    let _ = app.emit("auto-task-update", &*g);
                }
                if let Some(app_state) = app.try_state::<AppState>() {
                    if still_running {
                        let _ = &hud_fallback_title;
                        app_state
                            .task_hud
                            .update_detail_if_active(&app, "auto_task", &message);
                    } else {
                        app_state.task_hud.hide_for_key(&app, "auto_task");
                    }
                }
            }

            if let Some(app_state) = app.try_state::<AppState>() {
                app_state.task_hud.hide_for_key(&app, "auto_task");
            }
            crate::task_hud::TaskHudManager::restore_main_if_needed(&app, &restore_flag_reader);
            if let Ok(mut g) = status_ref.lock() {
                if g.running {
                    g.running = false;
                    g.fsm_state = "IDLE".to_string();
                    let _ = app.emit("auto-task-update", &*g);
                }
            }
        });

        Ok(init)
    }

    pub fn emergency_stop(&self, app: &AppHandle) -> AutoTaskStatus {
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
