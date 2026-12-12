use std::io::{BufRead, BufReader, Write};
use std::process::{Command, Stdio};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use std::thread;

use tauri::{AppHandle, Emitter, Manager};

/// 家园助手：把 engine 下的执行器包成 App 内的按钮。
pub struct HomeTaskManager {
    running: Arc<AtomicBool>,
    cancelled: Arc<AtomicBool>,
}

impl HomeTaskManager {
    pub fn new() -> Self {
        Self {
            running: Arc::new(AtomicBool::new(false)),
            cancelled: Arc::new(AtomicBool::new(false)),
        }
    }

    pub fn is_running(&self) -> bool {
        self.running.load(Ordering::SeqCst)
    }

    pub fn start(
        &self,
        app: AppHandle,
        action: String,
        dry_run: bool,
        items: String,
    ) -> Result<(), String> {
        if self.running.swap(true, Ordering::SeqCst) {
            return Err("已有家园任务在运行".into());
        }

        self.cancelled.store(false, Ordering::SeqCst);
        let (script_name, extra) = match action.as_str() {
            "collect" | "egg" | "sell" | "mill" => ("home_quick.py", vec![action.as_str()]),
            "shop" => ("home_quick.py", vec!["shop", "--items", items.as_str()]),
            other => {
                self.running.store(false, Ordering::SeqCst);
                return Err(format!("未知任务: {other}"));
            }
        };

        let script = crate::runtime_paths::resolve_engine_file(Some(&app), script_name)
            .inspect_err(|_| {
                self.running.store(false, Ordering::SeqCst);
            })?;
        let python = crate::runtime_paths::resolve_python_exe(Some(&app));

        let mut cmd = Command::new(&python);
        cmd.arg("-X").arg("utf8").arg(&script);
        for arg in extra {
            cmd.arg(arg);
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

        if script_name == "home_quick.py" {
            cmd.env("APTOOLS_HOME_PIPE", "1");
        }
        let mut child = cmd.spawn().map_err(|e| {
            self.running.store(false, Ordering::SeqCst);
            format!("启动家园任务失败：{e}")
        })?;
        if let Some(state) = app.try_state::<crate::AppState>() {
            let hwnd = state.bound_hwnd.lock().ok().and_then(|g| *g);
            let title = match action.as_str() {
                "collect" => "家园 · 收菜",
                "egg" => "家园 · 收蛋孵蛋",
                "shop" => "家园 · 栗栗花采购",
                "mill" => "家园 · 磨坊",
                "sell" => "家园 · 出售涨价料理",
                _ => "一键家园",
            };
            state.task_hud.show(&app, hwnd, "home_task", title, "正在启动");
        }
        let cancelled = Arc::clone(&self.cancelled);
        let cooperative = script_name == "home_quick.py";
        let stdout = child.stdout.take();
        let stderr = child.stderr.take();
        let flag = Arc::clone(&self.running);
        let app_for_thread = app.clone();

        thread::spawn(move || {
            let reader_app = app_for_thread.clone();
            let reader = thread::spawn(move || {
                if let Some(out) = stdout {
                    for line in BufReader::new(out).lines().map_while(Result::ok) {
                        if let Some(state) = reader_app.try_state::<crate::AppState>() {
                            state.task_hud.update_detail_if_active(&reader_app, "home_task", &line);
                        }
                        let _ = reader_app.emit(
                            "home-task-log",
                            serde_json::json!({ "line": line, "error": false }),
                        );
                    }
                }
            });
            let error_app = app_for_thread.clone();
            let errors = thread::spawn(move || {
                if let Some(err) = stderr {
                    for line in BufReader::new(err).lines().map_while(Result::ok) {
                        if !line.trim().is_empty() {
                            let _ = error_app.emit(
                                "home-task-log",
                                serde_json::json!({ "line": line, "error": true }),
                            );
                        }
                    }
                }
            });
            let mut ticks = 0;
            loop {
                match child.try_wait() {
                    Ok(None) => (),
                    _ => break,
                }
                if cancelled.load(Ordering::SeqCst) {
                    if ticks == 0 && cooperative {
                        if let Some(mut pipe) = child.stdin.take() {
                            let _ = pipe.write_all(b"stop\n");
                        }
                    }
                    if !cooperative || ticks >= 40 {
                        let _ = child.kill();
                        break;
                    }
                    ticks += 1;
                }
                thread::sleep(std::time::Duration::from_millis(40));
            }
            let status = child.wait();
            let _ = reader.join();
            let _ = errors.join();
            let code = status.ok().and_then(|s| s.code());
            if let Some(state) = app_for_thread.try_state::<crate::AppState>() {
                state.task_hud.hide_for_key(&app_for_thread, "home_task");
            }
            let stopped = cancelled.load(Ordering::SeqCst);
            flag.store(false, Ordering::SeqCst);
            let _ = app_for_thread.emit(
                "home-task-done",
                serde_json::json!({
                    "success": !stopped && code == Some(0),
                    "unconfirmed": !stopped && cooperative && code == Some(2),
                }),
            );
        });

        Ok(())
    }

    pub fn stop(&self) {
        self.cancelled.store(true, Ordering::SeqCst);
    }
}

#[tauri::command]
pub fn start_home_task(
    app: AppHandle,
    state: tauri::State<'_, crate::AppState>,
    action: String,
    dry_run: Option<bool>,
    items: Option<String>,
) -> Result<(), String> {
    let task = state.auto_task.status();
    if task.running {
        return Err("请先停止其他自动任务".into());
    }
    state.home_task.start(
        app,
        action,
        dry_run.unwrap_or(false),
        items.unwrap_or_default(),
    )
}

#[tauri::command]
pub fn home_task_status(state: tauri::State<'_, crate::AppState>) -> Result<bool, String> {
    Ok(state.home_task.is_running())
}
