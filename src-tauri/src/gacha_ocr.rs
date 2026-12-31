use std::io::{BufRead, BufReader, Write};
use std::path::PathBuf;
use std::process::{Child, ChildStdin, Command, Stdio};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::thread;

use tauri::{AppHandle, Emitter, Manager};

use crate::models::{GachaOcrStatus, GachaRecord};
use crate::AppState;

pub struct GachaOcrManager {
    child: Mutex<Option<Child>>,
    stdin: Mutex<Option<ChildStdin>>,
    status: Arc<Mutex<GachaOcrStatus>>,
    restore_window_flag: Arc<AtomicBool>,
}

impl GachaOcrManager {
    pub fn new() -> Self {
        Self {
            child: Mutex::new(None),
            stdin: Mutex::new(None),
            status: Arc::new(Mutex::new(GachaOcrStatus::default())),
            restore_window_flag: Arc::new(AtomicBool::new(false)),
        }
    }

    fn restore_main_window(app: &AppHandle, flag: &AtomicBool) {
        if let Some(st) = app.try_state::<AppState>() {
            st.task_hud.hide_for_key(app, "gacha_ocr");
        }
        crate::task_hud::TaskHudManager::restore_main_if_needed(app, flag);
    }

    pub fn status(&self) -> GachaOcrStatus {
        self.status
            .lock()
            .map(|g| g.clone())
            .unwrap_or_default()
    }

    const EMBEDDED_MAPPINGS_JSON: &'static str = include_str!("../../public/gacha-assets/mappings.json");

    fn resolve_paths(app: &AppHandle) -> Result<(PathBuf, PathBuf), String> {
        let script = crate::runtime_paths::resolve_engine_file(Some(app), "gacha_ocr_scanner.py")?;
        let mappings = crate::runtime_paths::resolve_public_asset_or_write(
            Some(app),
            "gacha-assets/mappings.json",
            Self::EMBEDDED_MAPPINGS_JSON,
        )?;
        Ok((script, mappings))
    }

    pub fn start(
        &self,
        app: AppHandle,
        hwnd: isize,
        uid: String,
        gacha_type: i32,
        pool_name: String,
        pool_cutoffs_json: String,
        diag_dir: PathBuf,
    ) -> Result<GachaOcrStatus, String> {
        self.stop(Some(&app));

        let (script, mappings) = Self::resolve_paths(&app)?;
        let python = crate::runtime_paths::resolve_python_exe(Some(&app));

        // Focus the game window FIRST while APtools still owns OS foreground permission,
        // so Windows reliably surfaces the game above other windows (even on dual monitors).
        let _ = crate::window_mgr::focus_window(hwnd);

        if let Some(st) = app.try_state::<AppState>() {
            let did_minimize = st.task_hud.minimize_main_if_needed(&app, Some(hwnd));
            self.restore_window_flag.store(did_minimize, Ordering::SeqCst);
            if did_minimize {
                // Re-focus game after minimizing main window in case Windows activated another window.
                let _ = crate::window_mgr::focus_window(hwnd);
            }
            st.task_hud.show(
                &app,
                Some(hwnd),
                "gacha_ocr",
                "抽卡记录自动采集任务正在执行中",
                &format!("正在采集 {pool_name}..."),
            );
        } else {
            self.restore_window_flag.store(false, Ordering::SeqCst);
        }

        let mut cmd = Command::new(&python);
        cmd.arg(&script)
            .arg("--hwnd")
            .arg(hwnd.to_string())
            .arg("--uid")
            .arg(&uid)
            .arg("--gacha-type")
            .arg(gacha_type.to_string())
            .arg("--pool-name")
            .arg(&pool_name)
            .arg("--mappings")
            .arg(&mappings)
            .arg("--pool-cutoffs")
            .arg(&pool_cutoffs_json)
            .arg("--diag-dir")
            .arg(&diag_dir)
            .env("APTOOLS_COUNT_THREES", "1")
            .env("PYTHONIOENCODING", "utf-8")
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

        let mut child = match cmd.spawn() {
            Ok(c) => c,
            Err(e) => {
                Self::restore_main_window(&app, &self.restore_window_flag);
                return Err(crate::runtime_paths::format_python_spawn_error(
                    "启动抽卡自动采集引擎",
                    &python,
                    e,
                ));
            }
        };
        #[cfg(windows)]
        {
            use windows::Win32::UI::WindowsAndMessaging::AllowSetForegroundWindow;
            let _ = unsafe { AllowSetForegroundWindow(child.id()) };
        }

        let child_stdin = child.stdin.take();
        let child_stdout = child
            .stdout
            .take()
            .ok_or_else(|| "无法获取采集输出流".to_string())?;
        let child_stderr = child.stderr.take();

        if let Ok(mut g) = self.child.lock() {
            *g = Some(child);
        }
        if let Ok(mut g) = self.stdin.lock() {
            *g = child_stdin;
        }

        if let Some(err_pipe) = child_stderr {
            let err_status_ref = Arc::clone(&self.status);
            let app_err = app.clone();
            thread::spawn(move || {
                let reader = BufReader::new(err_pipe);
                let mut last_err = String::new();
                for line in reader.lines().map_while(Result::ok) {
                    let t = line.trim();
                    if !t.is_empty() {
                        last_err = t.to_string();
                    }
                }
                if !last_err.is_empty() {
                    if let Ok(mut g) = err_status_ref.lock() {
                        if g.state != "done" && g.collected == 0 {
                            g.state = "error".to_string();
                            g.running = false;
                            g.message = format!("采集异常: {last_err}");
                            let _ = app_err.emit("gacha-ocr-progress", &*g);
                        }
                    }
                }
            });
        }

        let init = GachaOcrStatus {
            running: true,
            state: "scanning".to_string(),
            page: 0,
            collected: 0,
            message: "正在初始化自动翻页采集...".to_string(),
        };
        if let Ok(mut g) = self.status.lock() {
            *g = init.clone();
        }
        let _ = app.emit("gacha-ocr-progress", &init);

        let status_ref = Arc::clone(&self.status);
        let restore_flag_reader = Arc::clone(&self.restore_window_flag);
        thread::spawn(move || {
            let reader = BufReader::new(child_stdout);
            let mut inserted = 0usize;
            let mut skipped = 0usize;
            for line in reader.lines().map_while(Result::ok) {
                let Ok(val) = serde_json::from_str::<serde_json::Value>(&line) else {
                    continue;
                };
                let msg_type = val.get("type").and_then(|v| v.as_str()).unwrap_or("");
                if let Some(summary) = val.get("quick") {
                    let _ = app.emit("gacha-quick-result", summary);
                }
                let mut merge_error = None;
                if msg_type == "records" {
                    let result = serde_json::from_value::<Vec<GachaRecord>>(val["records"].clone())
                        .map_err(|e| e.to_string())
                        .and_then(|records| {
                            app.try_state::<AppState>()
                                .ok_or_else(|| "数据库未启动".to_string())?
                                .db.merge_gacha_ocr_records(&records)
                                .map_err(|e| e.to_string())
                        });
                    match result {
                        Ok(result) => {
                            inserted += result.inserted;
                            skipped += result.skipped;
                        }
                        Err(err) => merge_error = Some(format!("记录入库失败：{err}")),
                    }
                }
                let kind = if merge_error.is_some() { "error" } else { msg_type };
                let message = merge_error.unwrap_or_else(|| val["message"].as_str().unwrap_or("").to_string());
                let next = GachaOcrStatus {
                    running: kind == "progress" || kind == "records",
                    state: match kind {
                        "error" => "error".to_string(),
                        "done" => "done".to_string(),
                        _ => "scanning".to_string(),
                    },
                    page: val.get("page").and_then(|v| v.as_u64()).unwrap_or(0) as u32,
                    collected: val.get("collected").and_then(|v| v.as_u64()).unwrap_or(0) as usize,
                    message: if pool_name == "快速统计" {
                        format!("快速统计 · {message}")
                    } else {
                        format!("{message} · 新增 {inserted} 条 · 去重 {skipped} 条")
                    },
                };
                if let Ok(mut g) = status_ref.lock() {
                    *g = next.clone();
                }
                let _ = app.emit("gacha-ocr-progress", &next);
                if let Some(st) = app.try_state::<AppState>() {
                    if next.running {
                        let hud_detail = format!("第 {} 页 · 已采集 {} 条 · {}", next.page, next.collected, next.message);
                        st.task_hud.show(
                            &app,
                            Some(hwnd),
                            "gacha_ocr",
                            "抽卡记录自动采集任务正在执行中",
                            &hud_detail,
                        );
                    }
                }
                if kind == "error" || kind == "done" {
                    Self::restore_main_window(&app, &restore_flag_reader);
                }
                if kind == "error" {
                    break;
                }
            }

            Self::restore_main_window(&app, &restore_flag_reader);

            if let Ok(mut g) = status_ref.lock() {
                if g.running {
                    g.running = false;
                    g.state = "error".to_string();
                    g.message = format!("采集进程提前退出 · 新增 {inserted} 条 · 去重 {skipped} 条");
                    let _ = app.emit("gacha-ocr-progress", &*g);
                }
            }
        });

        Ok(init)
    }

    pub fn stop(&self, app: Option<&AppHandle>) {
        if let Ok(mut g) = self.stdin.lock() {
            if let Some(mut stdin) = g.take() {
                let _ = writeln!(stdin, "{{\"cmd\":\"stop\"}}");
                let _ = stdin.flush();
            }
        }
        let child_opt = self.child.lock().ok().and_then(|mut g| g.take());
        if let Some(child) = child_opt {
            crate::runtime_paths::stop_child_gracefully(child, 500);
        }
        let stopped_snapshot = if let Ok(mut g) = self.status.lock() {
            let was_running = g.running;
            g.running = false;
            if g.state == "scanning" {
                g.state = "stopped".to_string();
                g.message = "已手动停止采集".to_string();
            }
            if was_running {
                Some(g.clone())
            } else {
                None
            }
        } else {
            None
        };
        if let Some(app_handle) = app {
            if let Some(snap) = stopped_snapshot {
                let _ = app_handle.emit("gacha-ocr-progress", &snap);
            }
            Self::restore_main_window(app_handle, &self.restore_window_flag);
        }
    }
}

impl Drop for GachaOcrManager {
    fn drop(&mut self) {
        self.stop(None);
    }
}
