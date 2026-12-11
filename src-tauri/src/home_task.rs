use std::io::{BufRead, BufReader};
use std::process::{Command, Stdio};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use std::thread;

use tauri::{AppHandle, Emitter};

/// 家园助手：把 engine 下的四个执行器包成 App 内的按钮。
pub struct HomeTaskManager {
    running: Arc<AtomicBool>,
}

impl HomeTaskManager {
    pub fn new() -> Self {
        Self {
            running: Arc::new(AtomicBool::new(false)),
        }
    }

    pub fn is_running(&self) -> bool {
        self.running.load(Ordering::SeqCst)
    }

    pub fn start(&self, app: AppHandle, action: String, dry_run: bool) -> Result<(), String> {
        if self.running.swap(true, Ordering::SeqCst) {
            return Err("已有家园任务在运行".into());
        }

        let (script_name, extra) = match action.as_str() {
            "collect" => ("home_runner.py", vec!["--collect"]),
            "egg" => ("egg_runner.py", vec![]),
            "mill" => ("mill_runner.py", vec![]),
            "sell" => ("sell_runner.py", vec![]),
            other => {
                self.running.store(false, Ordering::SeqCst);
                return Err(format!("未知任务: {other}"));
            }
        };

        let script = crate::runtime_paths::resolve_engine_file(Some(&app), script_name)?;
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
            .stdin(Stdio::null())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped());

        #[cfg(windows)]
        {
            use std::os::windows::process::CommandExt;
            const CREATE_NO_WINDOW: u32 = 0x0800_0000;
            cmd.creation_flags(CREATE_NO_WINDOW);
        }

        let mut child = cmd
            .spawn()
            .map_err(|e| format!("启动家园任务失败：{e}"))?;
        let stdout = child.stdout.take();
        let stderr = child.stderr.take();
        let flag = Arc::clone(&self.running);
        let app_for_thread = app.clone();

        thread::spawn(move || {
            if let Some(out) = stdout {
                for line in BufReader::new(out).lines().map_while(Result::ok) {
                    let _ = app_for_thread.emit(
                        "home-task-log",
                        serde_json::json!({ "line": line, "error": false }),
                    );
                }
            }
            if let Some(err) = stderr {
                for line in BufReader::new(err).lines().map_while(Result::ok) {
                    if !line.trim().is_empty() {
                        let _ = app_for_thread.emit(
                            "home-task-log",
                            serde_json::json!({ "line": line, "error": true }),
                        );
                    }
                }
            }
            let status = child.wait();
            flag.store(false, Ordering::SeqCst);
            let _ = app_for_thread.emit(
                "home-task-done",
                serde_json::json!({
                    "success": status.map(|s| s.success()).unwrap_or(false),
                }),
            );
        });

        Ok(())
    }

    pub fn stop(&self) {
        // 执行器都是短任务，这里只复位标志位；需要立即中止时由前台关闭游戏窗口即可。
        self.running.store(false, Ordering::SeqCst);
    }
}

#[tauri::command]
pub fn start_home_task(
    app: AppHandle,
    state: tauri::State<'_, crate::AppState>,
    action: String,
    dry_run: Option<bool>,
) -> Result<(), String> {
    state.home_task.start(app, action, dry_run.unwrap_or(false))
}

#[tauri::command]
pub fn home_task_status(state: tauri::State<'_, crate::AppState>) -> Result<bool, String> {
    Ok(state.home_task.is_running())
}
