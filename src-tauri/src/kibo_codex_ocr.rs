use std::collections::HashMap;
use std::io::{BufRead, BufReader, Write};
use std::path::PathBuf;
use std::process::{Child, ChildStdin, Command, Stdio};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::thread;

use tauri::{AppHandle, Emitter, Manager};

use crate::models::{KiboCodexScanStatus, KiboProgressEntry};
use crate::AppState;

pub struct KiboCodexOcrManager {
    child: Mutex<Option<Child>>,
    stdin: Mutex<Option<ChildStdin>>,
    status: Arc<Mutex<KiboCodexScanStatus>>,
    restore_window_flag: Arc<AtomicBool>,
}

impl KiboCodexOcrManager {
    pub fn new() -> Self {
        Self {
            child: Mutex::new(None),
            stdin: Mutex::new(None),
            status: Arc::new(Mutex::new(KiboCodexScanStatus::default())),
            restore_window_flag: Arc::new(AtomicBool::new(false)),
        }
    }

    fn restore_main_window(app: &AppHandle, flag: &AtomicBool) {
        if let Some(st) = app.try_state::<AppState>() {
            st.task_hud.hide_for_key(app, "kibo_codex");
        }
        crate::task_hud::TaskHudManager::restore_main_if_needed(app, flag);
    }

    pub fn status(&self) -> KiboCodexScanStatus {
        self.status
            .lock()
            .map(|g| g.clone())
            .unwrap_or_default()
    }

    const EMBEDDED_KIBO_CATALOG_JSON: &'static str =
        include_str!("../../public/kibo-assets/kibo-catalog.json");

    fn resolve_paths(app: &AppHandle) -> Result<(PathBuf, Option<PathBuf>), String> {
        let script = crate::runtime_paths::resolve_engine_file(Some(app), "kibo_codex_scanner.py")?;
        let catalog = crate::wiki_data::cached_kibo_catalog(app).or_else(|| {
            crate::runtime_paths::resolve_public_asset_or_write(
                Some(app),
                "kibo-assets/kibo-catalog.json",
                Self::EMBEDDED_KIBO_CATALOG_JSON,
            ).ok()
        });
        Ok((script, catalog))
    }

    fn load_catalog_lookup(
        catalog_path: Option<PathBuf>,
    ) -> (HashMap<String, String>, HashMap<String, String>) {
        let mut codex_map = HashMap::new();
        let mut name_map = HashMap::new();
        let raw = catalog_path
            .and_then(|path| std::fs::read_to_string(path).ok())
            .unwrap_or_else(|| Self::EMBEDDED_KIBO_CATALOG_JSON.to_string());
        let Ok(val) = serde_json::from_str::<serde_json::Value>(&raw) else {
            return (codex_map, name_map);
        };
        if let Some(items) = val.get("items").and_then(|v| v.as_array()) {
            for item in items {
                let Some(id) = item.get("id").and_then(|v| v.as_str()).map(|s| s.trim()) else {
                    continue;
                };
                if id.is_empty() {
                    continue;
                }
                if let Some(codex_no) = item.get("codexNo").and_then(|v| v.as_str()) {
                    let norm_codex = codex_no.trim().to_uppercase();
                    if !norm_codex.is_empty() {
                        codex_map.insert(norm_codex, id.to_string());
                    }
                }
                if let Some(name) = item.get("name").and_then(|v| v.as_str()) {
                    let trimmed_name = name.trim().to_string();
                    if !trimmed_name.is_empty() {
                        name_map.entry(trimmed_name).or_insert_with(|| id.to_string());
                    }
                }
            }
        }
        (codex_map, name_map)
    }

    pub fn start(
        &self,
        app: AppHandle,
        hwnd: isize,
        mode: String,
        max_cards: u32,
    ) -> Result<KiboCodexScanStatus, String> {
        self.stop(Some(&app));

        let mut initial_uid = app
            .try_state::<AppState>()
            .map(|st| st.db.get_active_uid())
            .unwrap_or_else(|| "default".to_string());

        const CHECKPOINT: &str = "kibo_codex_scan_v1";
        let resuming = mode == "resume";
        let mut checkpoint = if resuming {
            let raw = app.state::<AppState>().db
                .load_kv_json_for_uid(CHECKPOINT, &initial_uid)
                .map_err(|e| format!("读取图鉴断点失败：{e}"))?
                .ok_or("当前账号没有扫描断点，请先开始扫描")?;
            let saved: serde_json::Value = serde_json::from_str(&raw)
                .map_err(|_| "扫描断点损坏，请重新全扫")?;
            if !saved["slots"].as_object().is_some_and(|slots| !slots.is_empty()) {
                return Err("当前账号没有未完成的扫描断点".into());
            }
            saved
        } else {
            serde_json::json!({"mode": mode, "slots": {}})
        };
        let (script, catalog_path) = Self::resolve_paths(&app)?;
        let (codex_map, name_map) = Self::load_catalog_lookup(catalog_path.clone());
        let python = crate::runtime_paths::resolve_python_exe(Some(&app));

        if let Some(st) = app.try_state::<AppState>() {
            let did_minimize = st.task_hud.minimize_main_if_needed(&app, Some(hwnd));
            self.restore_window_flag.store(did_minimize, Ordering::SeqCst);
            st.task_hud.show(
                &app,
                Some(hwnd),
                "kibo_codex",
                "奇波图鉴自动扫描任务正在执行中",
                "正在进入星临图志并读取进度...",
            );
        } else {
            self.restore_window_flag.store(false, Ordering::SeqCst);
        }

        let scan_mode = if resuming {
            "resume"
        } else if mode == "current_view" {
            "current_view"
        } else if mode == "update_scan" {
            "update_scan"
        } else {
            "enter_and_scan"
        };

        // In update_scan mode, collect all codexNo whose tasks are already fully completed
        // (星结满 + 主动技能满 + 等级满 + 六维潜能6S满) so the scanner skips clicking them.
        let mut skip_codes: Vec<String> = Vec::new();
        if checkpoint["mode"] == "update_scan" {
            if let Some(st) = app.try_state::<AppState>() {
                if let Ok(entries) = st.db.list_kibo_progress() {
                    for e in entries {
                        let code = e.codex_no.trim().to_uppercase();
                        if code.is_empty() || !e.unlocked {
                            continue;
                        }
                        let bond_done = e.star_bond_count >= e.star_bond_target.max(5);
                        let skill_done = e.skill_casts >= e.target_casts.max(50);
                        let level_done = e.level_target == 0 || e.level_current >= e.level_target;
                        let pot_done = e.potential_target == 0
                            || (e.potential_count >= e.potential_target
                                && e.potential_rank.to_uppercase().starts_with('S'));
                        if bond_done && skill_done && level_done && pot_done {
                            skip_codes.push(code);
                        }
                    }
                }
            }
        }

        let mut cmd = Command::new(&python);
        if let Some(parent) = script.parent() {
            cmd.current_dir(parent);
        }
        cmd.arg(&script)
            .arg("--hwnd")
            .arg(hwnd.to_string())
            .arg("--mode")
            .arg(scan_mode)
            .arg("--max-cards")
            .arg(max_cards.clamp(1, 300).to_string());
        cmd.env("APTOOLS_SCAN_UID", &initial_uid);
        if resuming {
            cmd.env("APTOOLS_SCAN_CHECKPOINT", checkpoint.to_string());
        }
        if let Some(path) = catalog_path {
            cmd.env("APTOOLS_CODEX_CATALOG", path);
        }
        if !skip_codes.is_empty() {
            cmd.arg("--skip-codes").arg(skip_codes.join(","));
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

        let mut child = match cmd.spawn() {
            Ok(c) => c,
            Err(e) => {
                Self::restore_main_window(&app, &self.restore_window_flag);
                return Err(crate::runtime_paths::format_python_spawn_error(
                    "启动星临图志自动扫描引擎",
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
            .ok_or_else(|| "无法获取图志扫描输出流".to_string())?;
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
            let restore_err = Arc::clone(&self.restore_window_flag);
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
                        if g.state != "done" && g.state != "error" {
                            g.state = "error".to_string();
                            g.running = false;
                            g.message = format!("扫描异常: {last_err}");
                            let _ = app_err.emit("kibo-codex-scan-progress", &*g);
                        }
                    }
                    Self::restore_main_window(&app_err, &restore_err);
                }
            });
        }

        let restored = checkpoint["slots"].as_object().map_or(0, |slots| slots.len());
        let init = KiboCodexScanStatus {
            running: true,
            state: "scanning".to_string(),
            scanned: restored,
            message: "正在初始化星临图志自动扫描...".to_string(),
        };
        if let Ok(mut g) = self.status.lock() {
            *g = init.clone();
        }
        let _ = app.emit("kibo-codex-scan-progress", &init);

        let status_ref = Arc::clone(&self.status);
        let restore_flag_reader = Arc::clone(&self.restore_window_flag);
        thread::spawn(move || {
            let reader = BufReader::new(child_stdout);
            let mut count = restored;
            for line in reader.lines().map_while(Result::ok) {
                let Ok(val) = serde_json::from_str::<serde_json::Value>(&line) else {
                    continue;
                };
                let msg_type = val.get("type").and_then(|v| v.as_str()).unwrap_or("");
                if msg_type == "uid" {
                    if let Some(detected_uid) = val.get("uid").and_then(|v| v.as_str()).map(str::trim) {
                        if !detected_uid.is_empty() && detected_uid != initial_uid {
                            initial_uid = detected_uid.to_string();
                            if let Some(state) = app.try_state::<AppState>() {
                                if let Ok(updated_settings) = state.db.set_active_uid(&initial_uid, None) {
                                    let _ = app.emit("active-account-changed", &updated_settings);
                                }
                            }
                        }
                    }
                    continue;
                }
                let mut save_error = None;
                if msg_type == "item" {
                    let item = &val["item"];
                    let codex_no = item.get("codexNo").and_then(|v| v.as_str()).unwrap_or("").trim().to_string();
                    let name = item.get("name").and_then(|v| v.as_str()).unwrap_or("").trim().to_string();
                    let unlocked = item.get("unlocked").and_then(|v| v.as_bool()).unwrap_or(false);
                    let rank_label = item.get("rankLabel").and_then(|v| v.as_str()).unwrap_or("").trim().to_string();
                    let skill_reading = item.get("skillCasts").and_then(|v| v.as_u64())
                        .filter(|&n| n <= 50).map(|n| n as u32);
                    let skill_mission_target = item.get("skillMissionTarget").and_then(|v| v.as_u64()).unwrap_or(50) as u32;
                    let target_casts = item.get("targetCasts").and_then(|v| v.as_u64()).unwrap_or(50) as u32;
                    let bond_reading = item.get("starBondCount").and_then(|v| v.as_u64())
                        .filter(|&n| n <= 5).map(|n| n as u32);
                    let star_bond_target = item.get("starBondTarget").and_then(|v| v.as_u64()).unwrap_or(5) as u32;
                    let level_current = item.get("levelCurrent").and_then(|v| v.as_u64()).unwrap_or(0) as u32;
                    let level_target = item.get("levelTarget").and_then(|v| v.as_u64()).unwrap_or(0) as u32;
                    let potential_count = item.get("potentialCount").and_then(|v| v.as_u64()).unwrap_or(0) as u32;
                    let potential_target = item.get("potentialTarget").and_then(|v| v.as_u64()).unwrap_or(0) as u32;
                    let potential_rank = item.get("potentialRank").and_then(|v| v.as_str()).unwrap_or("").trim().to_string();

                    if !codex_no.is_empty() || (unlocked && !name.is_empty()) {
                        let norm_codex = codex_no.to_uppercase();
                        let kibo_id = codex_map
                            .get(&norm_codex)
                            .or_else(|| name_map.get(&name))
                            .cloned()
                            .unwrap_or_else(|| {
                                if !norm_codex.is_empty() {
                                    format!("codex:{norm_codex}")
                                } else {
                                    format!("codex:{name}")
                                }
                            });

                        if let Some(state) = app.try_state::<AppState>() {
                            let existing = state
                                .db
                                .get_kibo_progress_entry_for_uid(&initial_uid, &kibo_id)
                                .ok()
                                .flatten();
                            let effective_unlocked = unlocked
                                || existing.as_ref().map(|e| e.unlocked).unwrap_or(false);
                            let effective_name = if !name.is_empty() {
                                name
                            } else {
                                existing
                                    .as_ref()
                                    .map(|e| e.name.clone())
                                    .unwrap_or_default()
                            };
                            let entry = KiboProgressEntry {
                                kibo_id,
                                skill_casts: if unlocked {
                                    skill_reading.or_else(|| existing.as_ref().map(|e| e.skill_casts)).unwrap_or(0)
                                } else {
                                    existing.as_ref().map(|e| e.skill_casts).unwrap_or(0)
                                },
                                target_casts: target_casts.max(50),
                                shiny_owned: existing.as_ref().map(|e| e.shiny_owned).unwrap_or(false),
                                pinned: existing.as_ref().map(|e| e.pinned).unwrap_or(false),
                                codex_no,
                                name: effective_name,
                                rank_label: if !rank_label.is_empty() {
                                    rank_label
                                } else {
                                    existing.as_ref().map(|e| e.rank_label.clone()).unwrap_or_default()
                                },
                                unlocked: effective_unlocked,
                                skill_mission_target: if unlocked && skill_reading.is_some() {
                                    skill_mission_target
                                } else {
                                    existing.as_ref().map(|e| e.skill_mission_target).unwrap_or(50)
                                },
                                star_bond_count: if unlocked {
                                    bond_reading.or_else(|| existing.as_ref().map(|e| e.star_bond_count)).unwrap_or(0)
                                } else {
                                    existing.as_ref().map(|e| e.star_bond_count).unwrap_or(0)
                                },
                                star_bond_target: if unlocked && bond_reading.is_some() {
                                    star_bond_target.max(1)
                                } else {
                                    existing.as_ref().map(|e| e.star_bond_target).unwrap_or(5)
                                },
                                level_current: if unlocked {
                                    level_current
                                } else {
                                    existing.as_ref().map(|e| e.level_current).unwrap_or(0)
                                },
                                level_target: if unlocked {
                                    level_target
                                } else {
                                    existing.as_ref().map(|e| e.level_target).unwrap_or(0)
                                },
                                potential_count: if unlocked {
                                    potential_count
                                } else {
                                    existing.as_ref().map(|e| e.potential_count).unwrap_or(0)
                                },
                                potential_target: if unlocked {
                                    potential_target
                                } else {
                                    existing.as_ref().map(|e| e.potential_target).unwrap_or(0)
                                },
                                potential_rank: if unlocked && !potential_rank.is_empty() {
                                    potential_rank
                                } else {
                                    existing.as_ref().map(|e| e.potential_rank.clone()).unwrap_or_default()
                                },
                                updated_at: String::new(),
                            };
                            if let Err(e) = state.db.upsert_kibo_progress_for_uid(&initial_uid, &entry) {
                                save_error = Some(format!("写入图鉴进度失败：{e}"));
                            }
                        }
                    }
                    if save_error.is_none() {
                        if let Some(slot) = val["slot"].as_u64() {
                            checkpoint["slots"][slot.to_string()] = item["codexNo"].clone();
                            checkpoint["startPage"] = val["startPage"].clone();
                        }
                        count += 1;
                    }
                }
                let finished = msg_type == "complete" && val["verified"] == true;
                if save_error.is_none() && (msg_type == "item" || finished) {
                    let data = if finished { "null".to_owned() } else { checkpoint.to_string() };
                    if let Err(e) = app.state::<AppState>().db
                        .save_kv_json_for_uid(CHECKPOINT, &initial_uid, &data)
                    {
                        save_error = Some(format!("保存图鉴断点失败：{e}"));
                    }
                }
                let msg_type = if save_error.is_some() { "error" } else { msg_type };
                let message = val
                    .get("message")
                    .and_then(|v| v.as_str())
                    .unwrap_or("")
                    .to_string();

                let message = save_error.unwrap_or(message);
                let next = KiboCodexScanStatus {
                    running: msg_type == "status" || msg_type == "item",
                    state: match msg_type {
                        "error" => "error".to_string(),
                        "complete" => "done".to_string(),
                        _ => "scanning".to_string(),
                    },
                    scanned: count,
                    message,
                };
                if let Ok(mut g) = status_ref.lock() {
                    *g = next.clone();
                }
                let _ = app.emit("kibo-codex-scan-progress", &next);
                if let Some(st) = app.try_state::<AppState>() {
                    if next.running {
                        let hud_detail = format!("已扫 {} 条 · {}", next.scanned, next.message);
                        st.task_hud.show(
                            &app,
                            Some(hwnd),
                            "kibo_codex",
                            "奇波图鉴自动扫描任务正在执行中",
                            &hud_detail,
                        );
                    }
                }
                if msg_type == "error" || msg_type == "complete" {
                    Self::restore_main_window(&app, &restore_flag_reader);
                }
                if msg_type == "error" {
                    break;
                }
            }

            Self::restore_main_window(&app, &restore_flag_reader);

            if let Ok(mut g) = status_ref.lock() {
                if g.running {
                    g.running = false;
                    g.state = "error".to_string();
                    g.message = format!("扫描中断，已读取 {} 条，可从断点继续", g.scanned);
                    let _ = app.emit("kibo-codex-scan-progress", &*g);
                }
            }
        });

        Ok(init)
    }

    pub fn stop(&self, app: Option<&AppHandle>) {
        if let Ok(mut g) = self.stdin.lock() {
            if let Some(mut stdin) = g.take() {
                let _ = writeln!(stdin, "STOP");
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
                g.message = format!("已停止图志扫描（已保存 {} 条）", g.scanned);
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
                let _ = app_handle.emit("kibo-codex-scan-progress", &snap);
            }
            Self::restore_main_window(app_handle, &self.restore_window_flag);
        }
    }
}

impl Drop for KiboCodexOcrManager {
    fn drop(&mut self) {
        self.stop(None);
    }
}
