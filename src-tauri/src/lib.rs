mod auto_task;
mod child_session;
mod cloud_player;
mod child_queue;
mod db;
mod egg_pickup;
mod gacha_ocr;
mod hotkeys;
mod kibo_codex_ocr;
mod kibo_resume;
mod map_overlay;
mod models;
mod perf_optimizer;
mod post_actions;
mod runtime_paths;
mod session_commands;
mod task_cli;
mod session_ffi;
mod session_mgr;
mod session_pipe;
mod session_routes;
mod session_types;
mod session_win;
mod stamina_watcher;
mod star_snapshots;
mod wiki_data;
mod star_watcher;
mod task_hud;
mod tracker;
mod updater;
mod window_mgr;
mod display_fit;

use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};

use base64::Engine as _;
use tauri::menu::{Menu, MenuItem};
use tauri::tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent};
use tauri::{AppHandle, Emitter, Manager, RunEvent, State, WindowEvent};

use crate::auto_task::AutoTaskManager;
use crate::db::{current_game_day_bjt, current_game_week_bjt, Database};
use crate::gacha_ocr::GachaOcrManager;
use crate::kibo_codex_ocr::KiboCodexOcrManager;
use crate::map_overlay::{MapOverlayManager, MapOverlayState};
use crate::models::{
    AccountProfileSummary, AlarmRule, AppSettings, AutoTaskCheckpoint, AutoTaskStatus, CoverageStroke, CustomRouteMap,
    DiagnosticExportResult, ExportMapResult, GachaAccountSummary, GachaHelperInfo, GachaImportResult,
    GachaOcrStatus, GachaRecord, GameLauncherOption, GameWindowInfo, KiboCodexScanStatus,
    KiboProgressEntry, LivePositionSnapshot, LocalBackupFile, MapCoverageData,
    ResourceUpdateResult, ScheduleTask, StaminaProfile, StaminaSyncStatus, StarCalendarDayEntry,
    StarMonitorState, UpdateCheckResult, WeeklyResourceSnapshot, WindowStatusSnapshot,
};
use crate::stamina_watcher::StaminaWatcherManager;
use crate::star_watcher::StarWatcherManager;
use crate::task_hud::{TaskHudManager, TaskHudPayload};
use crate::tracker::TrackerManager;

pub struct AppState {
    pub db: Database,
    pub bound_hwnd: Mutex<Option<isize>>,
    pub star_monitor: Mutex<StarMonitorState>,
    pub star_auto_record: AtomicBool,
    pub tracker: TrackerManager,
    star_watcher: StarWatcherManager,
    stamina_watcher: StaminaWatcherManager,
    gacha_ocr: GachaOcrManager,
    kibo_codex_ocr: KiboCodexOcrManager,
    automation_transition: Mutex<()>,
    auto_task: AutoTaskManager,
    pub task_hud: TaskHudManager,
    pub star_hud: TaskHudManager,
    pub map_overlay: MapOverlayManager,
    resource_updater_pid: Mutex<Option<u32>>,
    resource_updater_aborted: Arc<AtomicBool>,
    close_to_tray: AtomicBool,
    data_dir: PathBuf,
}

impl AppState {
    fn automation_start_permit(&self) -> Result<std::sync::MutexGuard<'_, ()>, String> {
        self.automation_transition.try_lock().map_err(|_| "正在处理自动任务，请稍后重试".into())
    }
}

#[tauri::command]
async fn game_health_check(app: AppHandle, active: bool) -> Result<serde_json::Value, String> {
    tauri::async_runtime::spawn_blocking(move || {
        let state = app.state::<AppState>();
        let _permit = if active { Some(state.automation_start_permit()?) } else { None };
        if session_commands::has_active_automation() || state.auto_task.status().running || state.gacha_ocr.status().running {
            return Err("请在自动任务结束后体检".into());
        }
        let hwnd = state.bound_hwnd.lock().ok().and_then(|v| *v)
            .ok_or("请先在顶栏绑定游戏窗口")?;
        let snap = window_mgr::inspect_window(hwnd);
        if !snap.is_alive || snap.is_minimized {
            return Err("请恢复游戏窗口并检查顶栏绑定".into());
        }
        let script = runtime_paths::resolve_engine_file(Some(&app), "game_health.py")?;
        let mut cmd = std::process::Command::new(runtime_paths::resolve_python_exe(Some(&app)));
        #[cfg(windows)]
        {
            use std::os::windows::process::CommandExt;
            cmd.creation_flags(0x08000000);
        }
        cmd.args(["-I", "-B"]).arg(script).arg(hwnd.to_string())
            .arg(if active { "active" } else { "passive" })
            .stdout(std::process::Stdio::piped()).stderr(std::process::Stdio::piped());
        let mut child = cmd.spawn().map_err(|e| e.to_string())?;
        let start = std::time::Instant::now();
        while child.try_wait().map_err(|e| e.to_string())?.is_none() {
            if start.elapsed().as_secs() > 35 {
                let _ = child.kill();
                let _ = child.wait();
                return Err("体检超时，请检查游戏画面后重试".into());
            }
            std::thread::sleep(std::time::Duration::from_millis(80));
        }
        let out = child.wait_with_output().map_err(|e| e.to_string())?;
        if !out.status.success() {
            return Err(format!("体检未完成，{}", String::from_utf8_lossy(&out.stderr).lines().last().unwrap_or("请检查截图权限")));
        }
        serde_json::from_str(String::from_utf8_lossy(&out.stdout).lines().last().unwrap_or(""))
            .map_err(|e| format!("体检结果异常 {e}"))
    }).await.map_err(|e| e.to_string())?
}

#[tauri::command]
fn list_game_windows(include_all: Option<bool>) -> Vec<GameWindowInfo> {
    window_mgr::list_windows_with_options(include_all.unwrap_or(false))
}

#[tauri::command]
async fn bind_game_window(
    app: AppHandle,
    hwnd: Option<isize>,
) -> Result<WindowStatusSnapshot, String> {
    tauri::async_runtime::spawn_blocking(move || {
        let state = app
            .try_state::<AppState>()
            .ok_or_else(|| "应用状态未初始化".to_string())?;
        {
            let mut guard = state
                .bound_hwnd
                .lock()
                .map_err(|_| "Failed to lock window binding state".to_string())?;
            *guard = hwnd;
        }
        state.tracker.rebind_hwnd(hwnd);
        // Binding is cheap. Only an explicit monitoring action starts a capture process.
        state.star_watcher.rebind_hwnd(hwnd);
        state.stamina_watcher.rebind_hwnd(hwnd);
        match hwnd {
            Some(h) => Ok(window_mgr::inspect_window(h)),
            None => Ok(WindowStatusSnapshot {
                bound: false,
                hwnd: None,
                title: None,
                process_name: None,
                width: 0,
                height: 0,
                is_alive: false,
                is_minimized: false,
            }),
        }
    })
    .await
    .map_err(|e| format!("绑定窗口任务异常: {e}"))?
}

#[tauri::command]
fn get_bound_window_status(state: State<'_, AppState>) -> Result<WindowStatusSnapshot, String> {
    let hwnd = *state
        .bound_hwnd
        .lock()
        .map_err(|_| "Failed to lock window binding state".to_string())?;
    match hwnd {
        Some(h) => Ok(window_mgr::inspect_window(h)),
        None => Ok(WindowStatusSnapshot {
            bound: false,
            hwnd: None,
            title: None,
            process_name: None,
            width: 0,
            height: 0,
            is_alive: false,
            is_minimized: false,
        }),
    }
}

#[tauri::command]
fn quit_from_titlebar(app: AppHandle) {
    let app_quit = app.clone();
    std::thread::spawn(move || {
        if let Some(state) = app_quit.try_state::<AppState>() {
            state.tracker.stop();
            state.star_watcher.stop();
            state.stamina_watcher.stop();
            state.gacha_ocr.stop(None);
            state.kibo_codex_ocr.stop(None);
            state.auto_task.stop_silent();
            let _ = stop_resource_updater_if_running(&state);
        }
        app_quit.exit(0);
    });
}

#[tauri::command]
fn set_main_window_opacity(app: AppHandle, opacity: f64) -> Result<(), String> {
    let win = app
        .get_window("main")
        .ok_or_else(|| "Main window not found".to_string())?;
    #[cfg(windows)]
    {
        let hwnd = win.hwnd().map_err(|e| e.to_string())?;
        window_mgr::apply_window_opacity(hwnd.0 as isize, opacity)?;
    }
    #[cfg(not(windows))]
    {
        let _ = (win, opacity);
    }
    Ok(())
}

#[tauri::command]
async fn detect_game_launchers(
    state: State<'_, AppState>,
) -> Result<Vec<GameLauncherOption>, String> {
    let custom_path = state
        .db
        .load_settings()
        .map(|s| s.custom_launcher_path)
        .unwrap_or_default();
    tauri::async_runtime::spawn_blocking(move || window_mgr::detect_game_launchers(&custom_path))
        .await
        .map_err(|e| format!("扫描启动器失败: {e}"))
}

#[tauri::command]
async fn launch_game(
    target: Option<String>,
    state: State<'_, AppState>,
) -> Result<String, String> {
    let custom_path = state
        .db
        .load_settings()
        .map(|s| s.custom_launcher_path)
        .unwrap_or_default();
    tauri::async_runtime::spawn_blocking(move || {
        let chosen = target
            .map(|s| s.trim().to_string())
            .filter(|s| !s.is_empty())
            .or_else(|| window_mgr::resolve_preferred_game_target(&custom_path))
            .ok_or_else(|| {
                "未找到游戏客户端，请在下拉菜单选择平台或浏览 AzurPromilia.exe".to_string()
            })?;
        window_mgr::launch_target(&chosen)?;
        Ok(chosen)
    })
    .await
    .map_err(|e| format!("启动游戏异常: {e}"))?
}

#[tauri::command]
fn focus_game_window(hwnd: Option<isize>, state: State<'_, AppState>) -> Result<(), String> {
    let target_hwnd = hwnd
        .or_else(|| state.bound_hwnd.lock().ok().and_then(|g| *g))
        .or_else(|| window_mgr::list_windows().into_iter().next().map(|w| w.hwnd))
        .ok_or_else(|| "未找到已运行的《蓝色星原》窗口".to_string())?;
    window_mgr::focus_window(target_hwnd)
}

#[tauri::command]
async fn browse_launcher_file() -> Result<Option<String>, String> {
    #[cfg(windows)]
    {
        return tauri::async_runtime::spawn_blocking(|| {
            use std::os::windows::process::CommandExt;
            use std::process::Command;
            const CREATE_NO_WINDOW: u32 = 0x0800_0000;
            let script = r#"
Add-Type -AssemblyName System.Windows.Forms
$dlg = New-Object System.Windows.Forms.OpenFileDialog
$dlg.Title = '选择游戏客户端或启动器 (.exe / .lnk / .url)'
$dlg.Filter = '启动器与程序 (*.exe;*.lnk;*.url;*.bat)|*.exe;*.lnk;*.url;*.bat|所有文件 (*.*)|*.*'
if ($dlg.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) {
    [Console]::OutputEncoding = [System.Text.Encoding]::UTF8
    Write-Output $dlg.FileName
}
"#;
            let out = Command::new("powershell")
                .args(["-NoProfile", "-Sta", "-Command", script])
                .creation_flags(CREATE_NO_WINDOW)
                .output()
                .map_err(|e| format!("打开文件选择框失败: {e}"))?;
            let path = String::from_utf8_lossy(&out.stdout).trim().to_string();
            if path.is_empty() {
                Ok(None)
            } else {
                Ok(Some(path))
            }
        })
        .await
        .map_err(|e| format!("文件选择任务异常: {e}"))?;
    }
    #[cfg(not(windows))]
    {
        Ok(None)
    }
}

#[tauri::command]
fn game_region(app: AppHandle, region: Option<String>) -> Result<String, String> {
    let path = app.path().app_data_dir().map_err(|e| e.to_string())?.join("game-region.txt");
    let code = match region.as_deref() {
        None if !path.exists() => return Ok("cn".into()),
        None => std::fs::read_to_string(&path).map_err(|e| e.to_string())?,
        Some(value) => value.to_owned(),
    };
    if !matches!(code.as_str(), "cn" | "tw" | "jp") { return Err("无效区服".into()); }
    if region.is_some() { std::fs::write(path, &code).map_err(|e| e.to_string())?; }
    Ok(code)
}

#[tauri::command]
fn load_app_settings(state: State<'_, AppState>) -> Result<AppSettings, String> {
    state.db.load_settings().map_err(|e| e.to_string())
}

#[tauri::command]
fn save_app_settings(
    app: AppHandle,
    settings: AppSettings,
    state: State<'_, AppState>,
) -> Result<AppSettings, String> {
    let prev_uid = state.db.get_active_uid();
    state.db.save_settings(&settings).map_err(|e| e.to_string())?;
    hotkeys::configure(&settings.hotkey_emergency_stop);
    let _ = app.emit("pause-key-changed", &settings.hotkey_emergency_stop);
    state
        .close_to_tray
        .store(settings.close_to_tray, Ordering::Relaxed);
    let next_uid = state.db.get_active_uid();
    if let Some(win) = app.get_window("main") {
        let _ = win.set_always_on_top(settings.always_on_top);
        let _ = win.set_ignore_cursor_events(settings.click_through);
        #[cfg(windows)]
        if let Ok(hwnd) = win.hwnd() {
            window_mgr::apply_window_chrome(hwnd.0 as isize, settings.theme == "dark");
            let _ = window_mgr::apply_window_opacity(hwnd.0 as isize, settings.window_opacity);
        }
    }
    if next_uid != prev_uid {
        let saved = state.db.load_settings().unwrap_or(settings);
        let today = current_game_day_bjt();
        let today_count = state.db.count_star_detections_for_day(&today).unwrap_or(0);
        if let Ok(mut guard) = state.star_monitor.lock() {
            guard.today_count = today_count;
            let _ = app.emit("star-alert-triggered", &*guard);
        }
        let _ = app.emit("active-account-changed", &saved);
        return Ok(saved);
    }
    Ok(settings)
}

#[tauri::command]
fn list_aptools_accounts(state: State<'_, AppState>) -> Result<Vec<AccountProfileSummary>, String> {
    state.db.list_accounts().map_err(|e| e.to_string())
}

#[tauri::command]
fn switch_active_account(
    app: AppHandle,
    uid: String,
    label: Option<String>,
    state: State<'_, AppState>,
) -> Result<AppSettings, String> {
    let settings = state
        .db
        .set_active_uid(&uid, label.as_deref())
        .map_err(|e| e.to_string())?;
    let today = current_game_day_bjt();
    let today_count = state.db.count_star_detections_for_day(&today).unwrap_or(0);
    if let Ok(mut guard) = state.star_monitor.lock() {
        guard.today_count = today_count;
        guard.alert_active = false;
        let _ = app.emit("star-alert-triggered", &*guard);
    }
    if let Ok(stamina) = state.db.load_stamina_profile() {
        let _ = app.emit("stamina-profile-updated", &stamina);
    }
    let week = current_game_week_bjt();
    if let Ok(weekly) = state.db.load_weekly_resources(&week) {
        let _ = app.emit("weekly-resources-updated", &weekly);
    }
    let _ = app.emit("active-account-changed", &settings);
    Ok(settings)
}

#[tauri::command]
fn rename_aptools_account(
    uid: String,
    label: String,
    state: State<'_, AppState>,
) -> Result<Vec<AccountProfileSummary>, String> {
    state
        .db
        .rename_account(&uid, &label)
        .map_err(|e| e.to_string())?;
    state.db.list_accounts().map_err(|e| e.to_string())
}

#[tauri::command]
fn delete_aptools_account(
    app: AppHandle,
    uid: String,
    state: State<'_, AppState>,
) -> Result<AppSettings, String> {
    let prev_uid = state.db.get_active_uid();
    let settings = state.db.delete_account(&uid).map_err(|e| e.to_string())?;
    if prev_uid != settings.active_uid {
        let today = current_game_day_bjt();
        let today_count = state.db.count_star_detections_for_day(&today).unwrap_or(0);
        if let Ok(mut guard) = state.star_monitor.lock() {
            guard.today_count = today_count;
            let _ = app.emit("star-alert-triggered", &*guard);
        }
        let _ = app.emit("active-account-changed", &settings);
    }
    Ok(settings)
}

#[tauri::command]
fn list_alarm_rules(state: State<'_, AppState>) -> Result<Vec<AlarmRule>, String> {
    state.db.list_alarm_rules().map_err(|e| e.to_string())
}

#[tauri::command]
fn upsert_alarm_rule(rule: AlarmRule, state: State<'_, AppState>) -> Result<Vec<AlarmRule>, String> {
    state.db.upsert_alarm_rule(&rule).map_err(|e| e.to_string())?;
    state.db.list_alarm_rules().map_err(|e| e.to_string())
}

#[tauri::command]
fn delete_alarm_rule(id: String, state: State<'_, AppState>) -> Result<Vec<AlarmRule>, String> {
    state.db.delete_alarm_rule(&id).map_err(|e| e.to_string())?;
    state.db.list_alarm_rules().map_err(|e| e.to_string())
}

#[tauri::command]
fn get_star_monitor_state(state: State<'_, AppState>) -> Result<StarMonitorState, String> {
    let mut guard = state
        .star_monitor
        .lock()
        .map_err(|_| "Failed to lock star monitor state".to_string())?;
    let today = current_game_day_bjt();
    guard.today_count = state
        .db
        .count_star_detections_for_day(&today)
        .unwrap_or(guard.today_count);
    Ok(guard.clone())
}

#[tauri::command]
async fn set_star_monitor_enabled(
    app: AppHandle,
    enabled: bool,
) -> Result<StarMonitorState, String> {
    tauri::async_runtime::spawn_blocking(move || {
        let state = app
            .try_state::<AppState>()
            .ok_or_else(|| "应用状态未初始化".to_string())?;
        if enabled {
            let hwnd = state.bound_hwnd.lock().ok().and_then(|g| *g);
            let settings = state.db.load_settings().unwrap_or_default();
            state.star_watcher.ensure_started(
                app.clone(),
                hwnd,
                settings.star_monitor_threshold,
                settings.star_monitor_cooldown_sec,
            )?;
            if !state.tracker.snapshot().running {
                if let Err(err) = state.tracker.start(app.clone(), hwnd) {
                    eprintln!("星彩地图定位启动失败: {err}");
                }
            }
        } else {
            state.star_watcher.stop();
            state.star_hud.hide_all(&app);
        }
        let mut guard = state
            .star_monitor
            .lock()
            .map_err(|_| "Failed to lock star monitor state".to_string())?;
        guard.enabled = enabled;
        if !enabled {
            guard.alert_active = false;
        }
        Ok(guard.clone())
    })
    .await
    .map_err(|e| format!("切换星彩监控异常: {e}"))?
}

pub(crate) fn dismiss_star_alert_internal(app: &AppHandle) -> Option<StarMonitorState> {
    let state = app.try_state::<AppState>()?;
    state.star_hud.hide_for_key(app, "star_alert");
    let snap = {
        let mut guard = state.star_monitor.lock().ok()?;
        let was_active = guard.alert_active;
        guard.alert_active = false;
        if !was_active {
            return Some(guard.clone());
        }
        guard.clone()
    };
    let _ = app.emit("star-alert-triggered", &snap);
    Some(snap)
}

#[tauri::command]
fn trigger_test_star_alert(
    app: AppHandle,
    region: Option<String>,
    confidence: Option<f64>,
    state: State<'_, AppState>,
) -> Result<StarMonitorState, String> {
    let conf = confidence.unwrap_or(0.94);
    let mut guard = state
        .star_monitor
        .lock()
        .map_err(|_| "Failed to lock star monitor state".to_string())?;
    guard.alert_active = true;
    guard.last_confidence = Some(conf);
    guard.last_region = region.or_else(|| Some("xysg".to_string()));
    guard.last_detected_at = Some(chrono::Utc::now().to_rfc3339());
    let snap = guard.clone();
    drop(guard);
    let hwnd = state.bound_hwnd.lock().ok().and_then(|g| *g);
    state.star_hud.show(&app, hwnd, "star_alert", "星彩提醒测试", "点击确定关闭测试提醒");
    Ok(snap)
}

#[tauri::command]
fn acknowledge_star_alert(
    app: AppHandle,
    state: State<'_, AppState>,
) -> Result<StarMonitorState, String> {
    state.star_hud.hide_for_key(&app, "star_alert");
    let mut guard = state
        .star_monitor
        .lock()
        .map_err(|_| "Failed to lock star monitor state".to_string())?;
    guard.alert_active = false;
    let snap = guard.clone();
    drop(guard);
    let _ = app.emit("star-alert-triggered", &snap);
    Ok(snap)
}

#[tauri::command]
fn set_star_today_count(
    count: u32,
    state: State<'_, AppState>,
) -> Result<StarMonitorState, String> {
    let today = current_game_day_bjt();
    let updated = state
        .db
        .set_star_detections_for_day(&today, count)
        .map_err(|e| e.to_string())?;
    let mut guard = state
        .star_monitor
        .lock()
        .map_err(|_| "Failed to lock star monitor state".to_string())?;
    guard.today_count = updated;
    Ok(guard.clone())
}

#[tauri::command]
fn list_star_calendar_days(state: State<'_, AppState>) -> Result<Vec<StarCalendarDayEntry>, String> {
    state.db.list_star_calendar_days().map_err(|e| e.to_string())
}

#[tauri::command]
fn set_star_day_count(
    game_day: String,
    count: u32,
    state: State<'_, AppState>,
) -> Result<Vec<StarCalendarDayEntry>, String> {
    let updated = state
        .db
        .set_star_detections_for_day(&game_day, count)
        .map_err(|e| e.to_string())?;
    if game_day == current_game_day_bjt() {
        if let Ok(mut guard) = state.star_monitor.lock() {
            guard.today_count = updated;
        }
    }
    state.db.list_star_calendar_days().map_err(|e| e.to_string())
}

#[tauri::command]
async fn start_live_tracker(app: AppHandle) -> Result<LivePositionSnapshot, String> {
    tauri::async_runtime::spawn_blocking(move || {
        let state = app
            .try_state::<AppState>()
            .ok_or_else(|| "应用状态未初始化".to_string())?;
        let hwnd = state.bound_hwnd.lock().ok().and_then(|g| *g);
        state.tracker.start(app.clone(), hwnd)
    })
    .await
    .map_err(|e| format!("启动实时定位异常: {e}"))?
}

#[tauri::command]
async fn stop_live_tracker(app: AppHandle) -> LivePositionSnapshot {
    tauri::async_runtime::spawn_blocking(move || {
        if let Some(state) = app.try_state::<AppState>() {
            state.tracker.stop();
            return state.tracker.snapshot();
        }
        LivePositionSnapshot::default()
    })
    .await
    .unwrap_or_default()
}

#[tauri::command]
fn get_live_position(state: State<'_, AppState>) -> LivePositionSnapshot {
    state.tracker.snapshot()
}

#[tauri::command]
async fn set_map_overlay_enabled(app: AppHandle, enabled: bool) -> Result<MapOverlayState, String> {
    tauri::async_runtime::spawn_blocking(move || {
        let state = app
            .try_state::<AppState>()
            .ok_or_else(|| "应用状态未初始化".to_string())?;
        state.map_overlay.set_enabled(&app, enabled);
        Ok(state.map_overlay.snapshot())
    })
    .await
    .map_err(|e| format!("切换小地图覆盖模式异常: {e}"))?
}

#[tauri::command]
fn update_map_overlay_data(
    app: AppHandle,
    payload: serde_json::Value,
    state: State<'_, AppState>,
) -> Result<(), String> {
    state.map_overlay.update_data(&app, payload);
    Ok(())
}

#[tauri::command]
fn get_map_overlay_state(state: State<'_, AppState>) -> MapOverlayState {
    state.map_overlay.snapshot()
}

#[tauri::command]
fn list_custom_route_maps(state: State<'_, AppState>) -> Result<Vec<CustomRouteMap>, String> {
    state.db.list_custom_route_maps().map_err(|e| e.to_string())
}

#[tauri::command]
fn save_custom_route_map(
    map: CustomRouteMap,
    state: State<'_, AppState>,
) -> Result<Vec<CustomRouteMap>, String> {
    state.db.save_custom_route_map(&map).map_err(|e| e.to_string())?;
    state.db.list_custom_route_maps().map_err(|e| e.to_string())
}

#[tauri::command]
fn rename_custom_route_map(
    id: String,
    name: String,
    state: State<'_, AppState>,
) -> Result<Vec<CustomRouteMap>, String> {
    state
        .db
        .rename_custom_route_map(&id, &name)
        .map_err(|e| e.to_string())?;
    state.db.list_custom_route_maps().map_err(|e| e.to_string())
}

#[tauri::command]
fn delete_custom_route_map(
    id: String,
    state: State<'_, AppState>,
) -> Result<Vec<CustomRouteMap>, String> {
    state
        .db
        .delete_custom_route_map(&id)
        .map_err(|e| e.to_string())?;
    state.db.list_custom_route_maps().map_err(|e| e.to_string())
}

#[tauri::command]
fn load_map_coverage(region: String, state: State<'_, AppState>) -> Result<MapCoverageData, String> {
    let today = current_game_day_bjt();
    state
        .db
        .load_map_coverage(&region, &today)
        .map_err(|e| e.to_string())
}

#[tauri::command]
fn save_map_coverage(
    region: String,
    mount_radius: f64,
    strokes: Vec<CoverageStroke>,
    game_day: String,
    state: State<'_, AppState>,
) -> Result<(), String> {
    // An in-flight save from the previous day must never repopulate the new day's coverage.
    if game_day != current_game_day_bjt() {
        return Ok(());
    }
    state
        .db
        .save_map_coverage(&region, &game_day, mount_radius, &strokes)
        .map_err(|e| e.to_string())
}

#[tauri::command]
fn clear_map_coverage(region: String, state: State<'_, AppState>) -> Result<(), String> {
    state.db.clear_map_coverage(&region).map_err(|e| e.to_string())
}

fn sanitize_filename(raw: &str) -> String {
    let cleaned: String = raw
        .chars()
        .map(|c| match c {
            '<' | '>' | ':' | '"' | '/' | '\\' | '|' | '?' | '*' => '_',
            _ => c,
        })
        .collect();
    let trimmed = cleaned.trim();
    if trimmed.is_empty() {
        "aptools-map-export".to_string()
    } else {
        trimmed.to_string()
    }
}

#[tauri::command]
fn export_map_bundle(
    base_name: String,
    png_base64: String,
    routes_json: Option<String>,
    state: State<'_, AppState>,
) -> Result<ExportMapResult, String> {
    let export_dir = state.data_dir.join("exports");
    std::fs::create_dir_all(&export_dir).map_err(|e| format!("创建导出目录失败: {e}"))?;

    let safe_name = sanitize_filename(&base_name);
    let stamp = chrono::Local::now().format("%Y%m%d-%H%M%S");
    let stem = format!("{safe_name}_{stamp}");
    let png_path = export_dir.join(format!("{stem}.png"));

    let stripped = png_base64
        .split_once(',')
        .map(|(_, b64)| b64)
        .unwrap_or(png_base64.as_str());
    let bytes = base64::engine::general_purpose::STANDARD
        .decode(stripped)
        .map_err(|e| format!("PNG 数据解码失败: {e}"))?;
    std::fs::write(&png_path, bytes).map_err(|e| format!("写入 PNG 文件失败: {e}"))?;

    let json_path = if let Some(json_str) = routes_json {
        let jp = export_dir.join(format!("{stem}-routes.json"));
        std::fs::write(&jp, json_str.as_bytes()).map_err(|e| format!("写入 JSON 失败: {e}"))?;
        Some(jp.to_string_lossy().to_string())
    } else {
        None
    };

    Ok(ExportMapResult {
        png_path: png_path.to_string_lossy().to_string(),
        json_path,
        export_dir: export_dir.to_string_lossy().to_string(),
    })
}

#[tauri::command]
async fn check_for_updates(app: AppHandle) -> Result<UpdateCheckResult, String> {
    tauri::async_runtime::spawn_blocking(move || {
        let state = app.state::<AppState>();
        let settings = state.db.load_settings().unwrap_or_default();
        updater::check(&settings)
    })
    .await
    .map_err(|err| format!("检查更新任务异常：{err}"))
}

#[tauri::command]
fn get_data_dir_path(state: State<'_, AppState>) -> String {
    state.data_dir.to_string_lossy().to_string()
}

#[tauri::command]
fn list_gacha_accounts(state: State<'_, AppState>) -> Result<Vec<GachaAccountSummary>, String> {
    state.db.list_gacha_accounts().map_err(|e| e.to_string())
}

#[tauri::command]
fn load_gacha_records(uid: String, state: State<'_, AppState>) -> Result<Vec<GachaRecord>, String> {
    state.db.load_gacha_records(&uid).map_err(|e| e.to_string())
}

#[tauri::command]
fn import_gacha_records(
    records: Vec<GachaRecord>,
    state: State<'_, AppState>,
) -> Result<GachaImportResult, String> {
    state
        .db
        .import_gacha_records(&records)
        .map_err(|e| e.to_string())
}

#[tauri::command]
fn delete_gacha_account(uid: String, state: State<'_, AppState>) -> Result<(), String> {
    state
        .db
        .delete_gacha_account(&uid)
        .map_err(|e| e.to_string())
}

fn helper_backup_dir() -> Option<PathBuf> {
    let local_app_data = std::env::var_os("LOCALAPPDATA")?;
    Some(PathBuf::from(local_app_data).join("BlueStarHelper").join("Backups"))
}

/// 小助手只从固定安装位置查找，不接受前端传入任意路径，避免变成任意程序启动器。
fn blue_star_helper_exe() -> Option<PathBuf> {
    let local_app_data = PathBuf::from(std::env::var_os("LOCALAPPDATA")?);
    [
        local_app_data.join("蓝色星原小助手").join("blue-star-helper.exe"),
        local_app_data.join("Programs").join("蓝色星原小助手").join("blue-star-helper.exe"),
        local_app_data.join("BlueStarHelper").join("blue-star-helper.exe"),
    ]
    .into_iter()
    .find(|path| path.is_file())
}

#[tauri::command]
fn find_gacha_helper() -> GachaHelperInfo {
    let exe = blue_star_helper_exe();
    GachaHelperInfo {
        installed: exe.is_some(),
        exe_path: exe
            .as_ref()
            .map(|path| path.to_string_lossy().to_string())
            .unwrap_or_default(),
        backup_dir: helper_backup_dir()
            .map(|path| path.to_string_lossy().to_string())
            .unwrap_or_default(),
    }
}

#[tauri::command]
fn launch_gacha_helper() -> Result<String, String> {
    let exe = blue_star_helper_exe()
        .ok_or_else(|| "未检测到「蓝色星原小助手」，请先安装后再试".to_string())?;
    let path = exe.to_string_lossy().to_string();
    let mut command = std::process::Command::new(&exe);
    if let Some(dir) = exe.parent() {
        command.current_dir(dir);
    }
    match command.spawn() {
        Ok(_) => Ok(path),
        Err(err) if err.raw_os_error() == Some(740) => {
            // 小助手需要管理员权限（WinDivert 驱动）。用 runas 拉起 UAC，而不是静默失败。
            use std::os::windows::ffi::OsStrExt;
            use windows::core::PCWSTR;
            use windows::Win32::UI::Shell::ShellExecuteW;
            use windows::Win32::UI::WindowsAndMessaging::SW_SHOWNORMAL;
            let wide = |value: &std::ffi::OsStr| -> Vec<u16> {
                value.encode_wide().chain(std::iter::once(0)).collect()
            };
            let verb = wide(std::ffi::OsStr::new("runas"));
            let file = wide(exe.as_os_str());
            let dir = exe
                .parent()
                .map(|p| wide(p.as_os_str()))
                .unwrap_or_else(|| wide(std::ffi::OsStr::new("")));
            let launched = unsafe {
                ShellExecuteW(
                    None,
                    PCWSTR(verb.as_ptr()),
                    PCWSTR(file.as_ptr()),
                    PCWSTR::null(),
                    PCWSTR(dir.as_ptr()),
                    SW_SHOWNORMAL,
                )
            };
            if launched.0 as isize > 32 {
                Ok(path)
            } else {
                Err("启动小助手被取消或失败：需要管理员权限（UAC）".to_string())
            }
        }
        Err(err) => Err(format!("启动小助手失败: {err}")),
    }
}

#[tauri::command]
fn scan_local_helper_backups() -> Vec<LocalBackupFile> {
    let mut found = Vec::new();
    let Ok(local_app_data) = std::env::var("LOCALAPPDATA") else {
        return found;
    };
    let backup_dir = PathBuf::from(local_app_data)
        .join("BlueStarHelper")
        .join("Backups");
    let Ok(entries) = std::fs::read_dir(&backup_dir) else {
        return found;
    };
    for entry in entries.flatten() {
        let path = entry.path();
        if path.extension().and_then(|e| e.to_str()) != Some("json") {
            continue;
        }
        let Ok(meta) = entry.metadata() else { continue };
        let modified_at = meta
            .modified()
            .ok()
            .map(|st| {
                let dt: chrono::DateTime<chrono::Local> = st.into();
                dt.format("%Y-%m-%d %H:%M:%S").to_string()
            })
            .unwrap_or_default();
        found.push(LocalBackupFile {
            file_name: entry.file_name().to_string_lossy().to_string(),
            full_path: path.to_string_lossy().to_string(),
            size_bytes: meta.len(),
            modified_at,
        });
    }
    found.sort_by(|a, b| b.modified_at.cmp(&a.modified_at));
    found
}

#[tauri::command]
fn read_local_helper_backup(file_name: String) -> Result<String, String> {
    if file_name.contains("..") || file_name.contains('/') || file_name.contains('\\') {
        return Err("非法文件名".to_string());
    }
    let local_app_data =
        std::env::var("LOCALAPPDATA").map_err(|_| "未找到 LOCALAPPDATA 环境变量".to_string())?;
    let path = PathBuf::from(local_app_data)
        .join("BlueStarHelper")
        .join("Backups")
        .join(&file_name);
    std::fs::read_to_string(&path).map_err(|e| format!("读取本地备份失败: {e}"))
}

#[tauri::command]
fn read_gacha_json_file(path: String) -> Result<String, String> {
    let trimmed = path.trim();
    if trimmed.is_empty() {
        return Err("文件路径为空".to_string());
    }
    let p = PathBuf::from(trimmed);
    let ext = p
        .extension()
        .and_then(|s| s.to_str())
        .unwrap_or("")
        .to_ascii_lowercase();
    if ext != "json" && ext != "txt" {
        return Err("仅支持导入 .json 或 .txt 抽卡记录文件".to_string());
    }
    let meta = std::fs::metadata(&p).map_err(|e| format!("无法访问文件: {e}"))?;
    if meta.len() > 50 * 1024 * 1024 {
        return Err("文件超过 50 MB 限制".to_string());
    }
    std::fs::read_to_string(&p).map_err(|e| format!("读取 JSON 文件失败: {e}"))
}

#[tauri::command]
fn export_star_calendar_csv(
    uid: String,
    csv_content: String,
    state: State<'_, AppState>,
) -> Result<String, String> {
    let export_dir = state.data_dir.join("exports");
    std::fs::create_dir_all(&export_dir).map_err(|e| format!("创建导出目录失败: {e}"))?;
    let safe_uid = sanitize_filename(&uid);
    let stamp = chrono::Local::now().format("%Y%m%d-%H%M%S");
    let out_path = export_dir.join(format!("APtools_star_calendar_{safe_uid}_{stamp}.csv"));
    std::fs::write(&out_path, csv_content.as_bytes()).map_err(|e| format!("写入 CSV 文件失败: {e}"))?;
    Ok(out_path.to_string_lossy().to_string())
}

#[tauri::command]
fn export_gacha_backup(
    uid: String,
    json_content: String,
    state: State<'_, AppState>,
) -> Result<String, String> {
    let export_dir = state.data_dir.join("exports");
    std::fs::create_dir_all(&export_dir).map_err(|e| format!("创建导出目录失败: {e}"))?;
    let safe_uid = sanitize_filename(&uid);
    let stamp = chrono::Local::now().format("%Y%m%d-%H%M%S");
    let out_path = export_dir.join(format!("APtools_gacha_{safe_uid}_{stamp}.json"));
    std::fs::write(&out_path, json_content.as_bytes()).map_err(|e| format!("写入文件失败: {e}"))?;
    Ok(out_path.to_string_lossy().to_string())
}

#[tauri::command]
async fn start_gacha_ocr_scan(
    app: AppHandle,
    uid: String,
    gacha_type: i32,
    pool_name: String,
    incremental: Option<bool>,
) -> Result<GachaOcrStatus, String> {
    tauri::async_runtime::spawn_blocking(move || {
        let state = app
            .try_state::<AppState>()
            .ok_or_else(|| "应用状态未初始化".to_string())?;
        let _permit = state.automation_start_permit()?;
        let hwnd = state
            .bound_hwnd
            .lock()
            .ok()
            .and_then(|g| *g)
            .ok_or_else(|| "请先在全局顶栏选择并绑定游戏窗口，再启动自动采集".to_string())?;
        let cutoffs_json = if incremental.unwrap_or(true) {
            let cutoffs = state
                .db
                .get_latest_gacha_unix_by_pool(&uid)
                .unwrap_or_default();
            serde_json::to_string(&cutoffs).unwrap_or_else(|_| "{}".to_string())
        } else {
            "{}".to_string()
        };
        let diag_dir = state.data_dir.join("diagnostics");
        state.gacha_ocr.start(
            app.clone(),
            hwnd,
            uid,
            gacha_type,
            pool_name,
            cutoffs_json,
            diag_dir,
        )
    })
    .await
    .map_err(|e| format!("启动抽卡采集异常: {e}"))?
}

#[tauri::command]
async fn stop_gacha_ocr_scan(app: AppHandle) -> GachaOcrStatus {
    tauri::async_runtime::spawn_blocking(move || {
        if let Some(state) = app.try_state::<AppState>() {
            state.gacha_ocr.stop(Some(&app));
            return state.gacha_ocr.status();
        }
        GachaOcrStatus::default()
    })
    .await
    .unwrap_or_default()
}

#[tauri::command]
fn get_gacha_ocr_status(state: State<'_, AppState>) -> GachaOcrStatus {
    state.gacha_ocr.status()
}

#[tauri::command]
async fn list_kibo_progress(app: AppHandle) -> Result<Vec<KiboProgressEntry>, String> {
    tauri::async_runtime::spawn_blocking(move || {
        let state = app
            .try_state::<AppState>()
            .ok_or_else(|| "应用状态未初始化".to_string())?;
        state.db.list_kibo_progress().map_err(|e| e.to_string())
    })
    .await
    .map_err(|e| format!("读取奇波图鉴进度异常: {e}"))?
}

#[tauri::command]
fn upsert_kibo_progress(
    entry: KiboProgressEntry,
    state: State<'_, AppState>,
) -> Result<Vec<KiboProgressEntry>, String> {
    state
        .db
        .upsert_kibo_progress(&entry)
        .map_err(|e| e.to_string())?;
    state.db.list_kibo_progress().map_err(|e| e.to_string())
}

#[tauri::command]
fn batch_upsert_kibo_progress(
    entries: Vec<KiboProgressEntry>,
    state: State<'_, AppState>,
) -> Result<Vec<KiboProgressEntry>, String> {
    state
        .db
        .batch_upsert_kibo_progress(&entries)
        .map_err(|e| e.to_string())?;
    state.db.list_kibo_progress().map_err(|e| e.to_string())
}

#[tauri::command]
fn export_kibo_progress_backup(
    json_content: String,
    state: State<'_, AppState>,
) -> Result<String, String> {
    let export_dir = state.data_dir.join("exports");
    std::fs::create_dir_all(&export_dir).map_err(|e| format!("创建导出目录失败: {e}"))?;
    let stamp = chrono::Local::now().format("%Y%m%d-%H%M%S");
    let out_path = export_dir.join(format!("APtools_kibo_progress_{stamp}.json"));
    std::fs::write(&out_path, json_content.as_bytes()).map_err(|e| format!("写入备份失败: {e}"))?;
    Ok(out_path.to_string_lossy().to_string())
}

#[tauri::command]
async fn start_kibo_codex_scan(
    app: AppHandle,
    hwnd: Option<isize>,
    mode: Option<String>,
    max_cards: Option<u32>,
) -> Result<KiboCodexScanStatus, String> {
    tauri::async_runtime::spawn_blocking(move || {
        let state = app
            .try_state::<AppState>()
            .ok_or_else(|| "应用状态未初始化".to_string())?;
        let _permit = state.automation_start_permit()?;
        let target_hwnd = if let Some(h) = hwnd {
            h
        } else if let Some(bound) = state.bound_hwnd.lock().ok().and_then(|g| *g) {
            bound
        } else {
            window_mgr::list_windows()
                .into_iter()
                .next()
                .map(|w| w.hwnd)
                .ok_or_else(|| "请先在顶部选择并绑定《蓝色星原》游戏窗口".to_string())?
        };
        state.kibo_codex_ocr.start(
            app.clone(),
            target_hwnd,
            mode.unwrap_or_else(|| "enter_and_scan".to_string()),
            max_cards.unwrap_or(260),
        )
    })
    .await
    .map_err(|e| format!("启动奇波图鉴扫描异常: {e}"))?
}

#[tauri::command]
async fn stop_kibo_codex_scan(app: AppHandle) -> KiboCodexScanStatus {
    tauri::async_runtime::spawn_blocking(move || {
        if let Some(state) = app.try_state::<AppState>() {
            state.kibo_codex_ocr.stop(Some(&app));
            return state.kibo_codex_ocr.status();
        }
        KiboCodexScanStatus::default()
    })
    .await
    .unwrap_or_default()
}

#[tauri::command]
fn get_kibo_codex_scan_status(state: State<'_, AppState>) -> KiboCodexScanStatus {
    state.kibo_codex_ocr.status()
}

#[tauri::command]
fn load_stamina_profile(state: State<'_, AppState>) -> Result<StaminaProfile, String> {
    state.db.load_stamina_profile().map_err(|e| e.to_string())
}

#[tauri::command]
fn save_stamina_profile(
    profile: StaminaProfile,
    state: State<'_, AppState>,
) -> Result<StaminaProfile, String> {
    state
        .db
        .save_stamina_profile(&profile)
        .map_err(|e| e.to_string())?;
    Ok(profile)
}

#[tauri::command]
async fn start_stamina_auto_sync(app: AppHandle) -> Result<StaminaSyncStatus, String> {
    tauri::async_runtime::spawn_blocking(move || {
        let state = app
            .try_state::<AppState>()
            .ok_or_else(|| "应用状态未初始化".to_string())?;
        let hwnd = *state
            .bound_hwnd
            .lock()
            .map_err(|_| "Failed to lock window binding state".to_string())?;
        state.stamina_watcher.ensure_started(app.clone(), hwnd)
    })
    .await
    .map_err(|e| format!("启动体力校准异常: {e}"))?
}

#[tauri::command]
async fn stop_stamina_auto_sync(app: AppHandle) -> StaminaSyncStatus {
    tauri::async_runtime::spawn_blocking(move || {
        if let Some(state) = app.try_state::<AppState>() {
            state.stamina_watcher.stop();
            return state.stamina_watcher.snapshot();
        }
        StaminaSyncStatus::default()
    })
    .await
    .unwrap_or_default()
}

#[tauri::command]
fn get_stamina_sync_status(state: State<'_, AppState>) -> StaminaSyncStatus {
    state.stamina_watcher.snapshot()
}

#[tauri::command]
async fn trigger_stamina_scan_now(app: AppHandle) -> Result<StaminaSyncStatus, String> {
    tauri::async_runtime::spawn_blocking(move || {
        let state = app
            .try_state::<AppState>()
            .ok_or_else(|| "应用状态未初始化".to_string())?;
        let hwnd = *state
            .bound_hwnd
            .lock()
            .map_err(|_| "Failed to lock window binding state".to_string())?;
        let snap = state.stamina_watcher.ensure_started(app.clone(), hwnd)?;
        state.stamina_watcher.scan_now();
        Ok(snap)
    })
    .await
    .map_err(|e| format!("触发体力扫描异常: {e}"))?
}

#[tauri::command]
fn load_weekly_resources(state: State<'_, AppState>) -> Result<WeeklyResourceSnapshot, String> {
    let week = current_game_week_bjt();
    state.db.load_weekly_resources(&week).map_err(|e| e.to_string())
}

#[tauri::command]
fn save_weekly_resources(
    snapshot: WeeklyResourceSnapshot,
    state: State<'_, AppState>,
) -> Result<WeeklyResourceSnapshot, String> {
    state
        .db
        .save_weekly_resources(&snapshot)
        .map_err(|e| e.to_string())?;
    Ok(snapshot)
}

struct TempMinimizeGuard {
    app: AppHandle,
    did_minimize: Arc<AtomicBool>,
}

impl TempMinimizeGuard {
    fn minimize_if_needed(app: &AppHandle, game_hwnd: Option<isize>) -> Self {
        let mut minimized_here = false;
        if let Some(st) = app.try_state::<AppState>() {
            minimized_here = st.task_hud.minimize_main_if_needed(app, game_hwnd);
            st.task_hud.show(
                app,
                game_hwnd,
                "resource_update",
                "体力与周常更新任务正在执行中",
                "正在读取日常委托体力与周常数据...",
            );
        }
        Self {
            app: app.clone(),
            did_minimize: Arc::new(AtomicBool::new(minimized_here)),
        }
    }
}

impl Drop for TempMinimizeGuard {
    fn drop(&mut self) {
        if let Some(st) = self.app.try_state::<AppState>() {
            st.task_hud.hide_for_key(&self.app, "resource_update");
        }
        TaskHudManager::restore_main_if_needed(&self.app, &self.did_minimize);
    }
}

#[tauri::command]
async fn run_resource_auto_update(
    app: AppHandle,
    hotkey: Option<String>,
    state: State<'_, AppState>,
) -> Result<ResourceUpdateResult, String> {
    let hwnd = *state
        .bound_hwnd
        .lock()
        .map_err(|_| "Failed to lock window binding state".to_string())?;
    let script = crate::runtime_paths::resolve_engine_file(Some(&app), "resource_updater.py")?;
    let python = crate::runtime_paths::resolve_python_exe(Some(&app));
    let chosen_hotkey = hotkey.unwrap_or_else(|| "F1".to_string());
    let _minimize_guard = TempMinimizeGuard::minimize_if_needed(&app, hwnd);

    let app_clone = app.clone();
    let result_json: serde_json::Value = tauri::async_runtime::spawn_blocking(move || {
        use std::io::{BufRead, BufReader};
        use std::process::{Command, Stdio};

        let mut cmd = Command::new(&python);
        cmd.arg(&script)
            .arg("--hwnd")
            .arg(hwnd.unwrap_or(0).to_string())
            .arg("--hotkey")
            .arg(&chosen_hotkey)
            .env("PYTHONIOENCODING", "utf-8")
            .stdout(Stdio::piped())
            .stderr(Stdio::piped());

        #[cfg(windows)]
        {
            use std::os::windows::process::CommandExt;
            const CREATE_NO_WINDOW: u32 = 0x0800_0000;
            cmd.creation_flags(CREATE_NO_WINDOW);
        }

        let host = app_clone.state::<AppState>();
        let permit = host.automation_start_permit()?;
        if host.resource_updater_pid.lock().map_err(|_| "无法读取更新状态")?.is_some() {
            return Err("体力与周常更新尚未结束".to_string());
        }
        let mut child = cmd.spawn().map_err(|e| {
            crate::runtime_paths::format_python_spawn_error("启动更新脚本", &python, e)
        })?;
        let pid = child.id();
        if let Some(st) = app_clone.try_state::<AppState>() {
            st.resource_updater_aborted.store(false, Ordering::SeqCst);
            if let Ok(mut g) = st.resource_updater_pid.lock() {
                *g = Some(pid);
            }
        }
        drop(permit);
        #[cfg(windows)]
        {
            use windows::Win32::UI::WindowsAndMessaging::AllowSetForegroundWindow;
            let _ = unsafe { AllowSetForegroundWindow(pid) };
        }
        let stdout = child
            .stdout
            .take()
            .ok_or_else(|| "无法读取更新脚本输出".to_string())?;

        let stderr = child.stderr.take().map(|pipe| {
            std::thread::spawn(move || {
                let mut bytes = Vec::new();
                let _ = std::io::Read::read_to_end(&mut BufReader::new(pipe), &mut bytes);
                String::from_utf8_lossy(&bytes).trim().to_string()
            })
        });
        let mut final_val = serde_json::json!({
            "ok": false,
            "message": "更新未返回结果"
        });
        let reader = BufReader::new(stdout);
        for line in reader.lines().map_while(Result::ok) {
            if let Ok(v) = serde_json::from_str::<serde_json::Value>(&line) {
                let kind = v.get("type").and_then(|x| x.as_str()).unwrap_or("");
                if kind == "progress" {
                    let _ = app_clone.emit("resource-update-progress", &v);
                    if let Some(st) = app_clone.try_state::<AppState>() {
                        if let Some(msg) = v.get("message").and_then(|m| m.as_str()) {
                            st.task_hud
                                .update_detail_if_active(&app_clone, "resource_update", msg);
                        }
                    }
                } else if kind == "result" || kind == "error" {
                    final_val = v;
                }
            }
        }
        let exit = child.wait().map_err(|e| format!("等待更新脚本失败：{e}"))?;
        let was_aborted = app_clone
            .try_state::<AppState>()
            .map(|st| {
                if let Ok(mut g) = st.resource_updater_pid.lock() {
                    if *g == Some(pid) {
                        *g = None;
                    }
                }
                st.resource_updater_aborted.swap(false, Ordering::SeqCst)
            })
            .unwrap_or(false);
        if was_aborted {
            return Err("已暂停资源与周常自动更新".to_string());
        }
        let stderr = stderr.and_then(|reader| reader.join().ok()).unwrap_or_default();
        if !exit.success() && final_val.get("type").is_none() {
            let detail = stderr.lines().last().unwrap_or("脚本未提供详细错误");
            return Err(format!("更新脚本退出（{exit}）：{detail}"));
        }
        Ok::<serde_json::Value, String>(final_val)
    })
    .await
    .map_err(|e| format!("更新任务异常: {e}"))??;

    let now_ms = chrono::Utc::now().timestamp_millis();
    let week = current_game_week_bjt();
    let mut target_uid = state.db.get_active_uid();
    if let Some(detected) = result_json
        .get("detectedUid")
        .and_then(|v| v.as_str())
        .map(str::trim)
        .filter(|s| !s.is_empty())
    {
        if detected != target_uid {
            if let Ok(updated_settings) = state.db.set_active_uid(detected, None) {
                target_uid = updated_settings.active_uid.clone();
                let _ = app.emit("active-account-changed", &updated_settings);
            }
        }
    }
    let mut stamina = state
        .db
        .load_stamina_profile_for_uid(&target_uid)
        .unwrap_or_default();
    let mut weekly = state
        .db
        .load_weekly_resources_for_uid(&target_uid, &week)
        .unwrap_or_else(|_| WeeklyResourceSnapshot::default_for_week(&week));

    if let Some(st) = result_json.get("stamina").and_then(|v| v.as_i64()) {
        stamina.current_value = st.clamp(0, 999) as i32;
        stamina.max_value = 300;
        stamina.regen_seconds = 360;
        let sampled_at = result_json["staminaSampledAtMs"].as_i64()
            .filter(|timestamp| (now_ms - 120_000..=now_ms).contains(timestamp))
            .unwrap_or(now_ms);
        stamina.anchor_utc_ms = sampled_at;
        if stamina.current_value < stamina.max_value {
            let interval = i64::from(stamina.regen_seconds);
            let points_remaining = i64::from(stamina.max_value - stamina.current_value);
            if let Some(next) = result_json["staminaNextSeconds"].as_i64()
                .filter(|next| (0..=interval).contains(next))
            {
                let expected_full = (points_remaining - 1) * interval + next;
                let consistent = result_json["staminaFullSeconds"].as_i64()
                    .map(|full| (0..60).contains(&(expected_full - full)))
                    .unwrap_or(true);
                if consistent {
                    stamina.anchor_utc_ms -= (interval - next.max(1)) * 1000;
                }
            }
        }
        let _ = state.db.save_stamina_profile_for_uid(&target_uid, &stamina);
        let _ = app.emit("stamina-profile-updated", &stamina);
    }

    let mut weekly_changed = false;
    if let Some(rem) = result_json.get("remnantRemaining").and_then(|v| v.as_i64()) {
        weekly.remnant_remaining = rem.clamp(0, 3) as i32;
        weekly.remnant_total = 3;
        weekly_changed = true;
    }
    if let Some(bk) = result_json.get("blueKeystones").and_then(|v| v.as_i64()) {
        weekly.blue_keystones = bk.max(0) as i32;
        weekly_changed = true;
    }
    if let Some(gk) = result_json.get("goldKeystones").and_then(|v| v.as_i64()) {
        weekly.gold_keystones = gk.max(0) as i32;
        weekly_changed = true;
    }
    if let Some(name) = result_json
        .get("accountName")
        .and_then(|v| v.as_str())
        .map(str::trim)
        .filter(|s| !s.is_empty())
    {
        weekly.account_name = Some(name.to_string());
        weekly_changed = true;
    }
    if let Some(lv) = result_json.get("accountLevel").and_then(|v| v.as_i64()) {
        weekly.account_level = Some(lv.clamp(1, 200) as i32);
        weekly_changed = true;
    }
    if let Some(exp) = result_json.get("accountExp").and_then(|v| v.as_i64()) {
        weekly.account_exp = Some(exp.max(0) as i32);
        weekly_changed = true;
    }
    if let Some(exp_max) = result_json.get("accountExpMax").and_then(|v| v.as_i64()) {
        if exp_max > 0 {
            weekly.account_exp_max = Some(exp_max as i32);
            weekly_changed = true;
        }
    }
    if let Some(hl) = result_json.get("homeLevel").and_then(|v| v.as_i64()) {
        weekly.home_level = Some(hl.clamp(1, 200) as i32);
        weekly_changed = true;
    }

    let ok = result_json.get("ok").and_then(|v| v.as_bool()).unwrap_or(false);
    let msg = result_json
        .get("message")
        .and_then(|v| v.as_str())
        .unwrap_or("更新完成")
        .to_string();

    if weekly_changed || ok {
        weekly.updated_at_ms = now_ms;
        weekly.last_note = msg.clone();
        let _ = state
            .db
            .save_weekly_resources_for_uid(&target_uid, &weekly);
        let _ = app.emit("weekly-resources-updated", &weekly);
    }

    Ok(ResourceUpdateResult {
        ok,
        message: msg,
        stamina_profile: stamina,
        weekly_resources: weekly,
    })
}

#[tauri::command]
fn list_schedule_tasks(state: State<'_, AppState>) -> Result<Vec<ScheduleTask>, String> {
    state.db.list_schedule_tasks().map_err(|e| e.to_string())
}

#[tauri::command]
fn upsert_schedule_task(
    task: ScheduleTask,
    state: State<'_, AppState>,
) -> Result<Vec<ScheduleTask>, String> {
    state
        .db
        .upsert_schedule_task(&task)
        .map_err(|e| e.to_string())?;
    state.db.list_schedule_tasks().map_err(|e| e.to_string())
}

#[tauri::command]
fn delete_schedule_task(id: String, state: State<'_, AppState>) -> Result<Vec<ScheduleTask>, String> {
    state
        .db
        .delete_schedule_task(&id)
        .map_err(|e| e.to_string())?;
    state.db.list_schedule_tasks().map_err(|e| e.to_string())
}

fn stop_resource_updater_if_running(state: &AppState) -> bool {
    let pid_opt = state
        .resource_updater_pid
        .lock()
        .ok()
        .and_then(|g| *g);
    // The owner clears the PID only after child.wait() confirms exit.
    let Some(pid) = pid_opt else {
        return false;
    };
    state.resource_updater_aborted.store(true, Ordering::SeqCst);
    #[cfg(windows)]
    unsafe {
        use windows::Win32::Foundation::CloseHandle;
        use windows::Win32::System::Threading::{
            OpenProcess, TerminateProcess, PROCESS_TERMINATE,
        };
        if let Ok(handle) = OpenProcess(PROCESS_TERMINATE, false, pid) {
            let _ = TerminateProcess(handle, 1);
            let _ = CloseHandle(handle);
        }
    }
    #[cfg(not(windows))]
    let _ = pid;
    true
}

fn toggle_breakpoint_pause_internal(app: &AppHandle) -> Option<bool> {
    if session_commands::is_recording_active() {
        return None;
    }
    if let Some(state) = app.try_state::<AppState>() {
        if let Some(paused) = state.auto_task.toggle_pause(app) {
            return Some(paused);
        }
    }
    session_commands::toggle_pause_active(app)
}

fn pause_all_tasks_internal(app: &AppHandle) -> Vec<String> {
    let mut paused = Vec::new();
    let Some(state) = app.try_state::<AppState>() else {
        return paused;
    };
    // Wait for any in-progress start to register its worker before stopping tasks.
    let _transition = state.automation_transition.lock().unwrap_or_else(|err| err.into_inner());
    if session_commands::has_active_automation() {
        session_commands::shutdown();
        paused.push("自动探索".to_string());
    }
    if state.auto_task.status().running {
        state.auto_task.emergency_stop(app);
        paused.push("自动任务".to_string());
    }
    if state.kibo_codex_ocr.status().running {
        state.kibo_codex_ocr.stop(Some(app));
        paused.push("奇波图鉴扫描".to_string());
    }
    if state.gacha_ocr.status().running {
        state.gacha_ocr.stop(Some(app));
        paused.push("抽卡自动采集".to_string());
    }
    if stop_resource_updater_if_running(&state) {
        paused.push("体力与周常更新".to_string());
    }
    if state.map_overlay.snapshot().enabled {
        state.map_overlay.set_enabled(app, false);
        paused.push("小地图覆盖模式".to_string());
    }
    state.task_hud.hide_all(app);
    if !paused.is_empty() {
        if let Some(win) = app.get_window("main") {
            let _ = win.unminimize();
            let _ = win.show();
            let _ = win.set_focus();
        }
    }
    paused
}

#[tauri::command]
async fn pause_all_running_tasks(app: AppHandle) -> Vec<String> {
    tauri::async_runtime::spawn_blocking(move || pause_all_tasks_internal(&app))
        .await
        .unwrap_or_default()
}

#[tauri::command]
fn get_task_hud_state(window: tauri::WebviewWindow, state: State<'_, AppState>) -> TaskHudPayload {
    if window.label() == "star-hud" {
        state.star_hud.snapshot()
    } else {
        state.task_hud.snapshot()
    }
}

#[tauri::command]
fn get_auto_task_status(state: State<'_, AppState>) -> AutoTaskStatus {
    state.auto_task.status()
}

#[tauri::command]
async fn start_auto_task(
    app: AppHandle,
    task_id: String,
    start_step: u32,
    dry_run: bool,
) -> Result<AutoTaskStatus, String> {
    tauri::async_runtime::spawn_blocking(move || {
        let state = app
            .try_state::<AppState>()
            .ok_or_else(|| "应用状态未初始化".to_string())?;
        let _permit = state.automation_start_permit()?;
        let hwnd = state.bound_hwnd.lock().ok().and_then(|g| *g);
        let diag_dir = state.data_dir.join("diagnostics");
        state
            .auto_task
            .start(app.clone(), task_id, hwnd, start_step, dry_run, diag_dir)
    })
    .await
    .map_err(|e| format!("启动自动任务异常: {e}"))?
}

#[tauri::command]
async fn emergency_stop_auto_task(app: AppHandle) -> AutoTaskStatus {
    tauri::async_runtime::spawn_blocking(move || {
        if let Some(state) = app.try_state::<AppState>() {
            return state.auto_task.emergency_stop(&app);
        }
        AutoTaskStatus::default()
    })
    .await
    .unwrap_or_default()
}

#[tauri::command]
fn get_kibo_resume(state: State<'_, AppState>) -> Result<Option<kibo_resume::KiboResume>, String> {
    kibo_resume::read(&state.data_dir.join("kibo_loop"))
}

#[tauri::command]
fn list_auto_task_checkpoints(state: State<'_, AppState>) -> Result<Vec<AutoTaskCheckpoint>, String> {
    state
        .db
        .list_auto_task_checkpoints()
        .map_err(|e| e.to_string())
}

#[tauri::command]
fn clear_auto_task_checkpoint(
    task_id: String,
    state: State<'_, AppState>,
) -> Result<Vec<AutoTaskCheckpoint>, String> {
    state
        .db
        .clear_auto_task_checkpoint(&task_id)
        .map_err(|e| e.to_string())?;
    state
        .db
        .list_auto_task_checkpoints()
        .map_err(|e| e.to_string())
}

#[tauri::command]
fn get_homestead_dispatch_plan(
    state: State<'_, AppState>,
) -> Result<Option<serde_json::Value>, String> {
    let path = state
        .data_dir
        .join("diagnostics")
        .join("homestead_latest_plan.json");
    if !path.is_file() {
        return Ok(None);
    }
    let raw = std::fs::read_to_string(&path).map_err(|e| format!("读取已选方案失败: {e}"))?;
    let val: serde_json::Value =
        serde_json::from_str(&raw).map_err(|e| format!("解析已选方案失败: {e}"))?;
    Ok(Some(val))
}

#[tauri::command]
fn clear_homestead_dispatch_plan(state: State<'_, AppState>) -> Result<(), String> {
    let path = state
        .data_dir
        .join("diagnostics")
        .join("homestead_latest_plan.json");
    if path.is_file() {
        let _ = std::fs::remove_file(&path);
    }
    Ok(())
}

#[tauri::command]
fn get_boss_daily_counts(
    state: State<'_, AppState>,
) -> Result<Option<serde_json::Value>, String> {
    let path = state.data_dir.join("boss_daily_counts.json");
    if !path.is_file() {
        return Ok(None);
    }
    let raw = match std::fs::read_to_string(&path) {
        Ok(text) => text,
        Err(_) => return Ok(None),
    };
    let val = match serde_json::from_str::<serde_json::Value>(&raw) {
        Ok(v) => v,
        Err(_) => return Ok(None),
    };
    Ok(Some(val))
}

#[tauri::command]
fn reset_boss_daily_counts(state: State<'_, AppState>) -> Result<(), String> {
    let path = state.data_dir.join("boss_daily_counts.json");
    if path.is_file() {
        let _ = std::fs::remove_file(&path);
    }
    Ok(())
}

#[tauri::command]
fn backup_database_snapshot(state: State<'_, AppState>) -> Result<String, String> {
    let src = state.data_dir.join("aptools.db");
    let backup_dir = state.data_dir.join("backups");
    std::fs::create_dir_all(&backup_dir).map_err(|e| format!("创建备份目录失败: {e}"))?;
    let stamp = chrono::Local::now().format("%Y%m%d-%H%M%S");
    let dst = backup_dir.join(format!("aptools-backup-{stamp}.db"));
    std::fs::copy(&src, &dst).map_err(|e| format!("复制数据库快照失败: {e}"))?;
    Ok(dst.to_string_lossy().to_string())
}

#[tauri::command]
fn export_diagnostic_bundle(state: State<'_, AppState>) -> Result<DiagnosticExportResult, String> {
    let diag_dir = state.data_dir.join("diagnostics");
    std::fs::create_dir_all(&diag_dir).map_err(|e| format!("创建诊断目录失败: {e}"))?;
    let stamp = chrono::Local::now().format("%Y%m%d-%H%M%S");
    let file_path = diag_dir.join(format!("APtools-diagnostic-{stamp}.json"));

    let settings = state.db.load_settings().unwrap_or_default();
    let accounts_count = state.db.list_gacha_accounts().map(|a| a.len()).unwrap_or(0);
    let kibo_tracked = state.db.list_kibo_progress().map(|k| k.len()).unwrap_or(0);
    let custom_maps = state.db.list_custom_route_maps().map(|m| m.len()).unwrap_or(0);
    let checkpoints = state.db.list_auto_task_checkpoints().unwrap_or_default();

    let payload = serde_json::json!({
        "appVersion": env!("CARGO_PKG_VERSION"),
        "os": std::env::consts::OS,
        "arch": std::env::consts::ARCH,
        "generatedAt": chrono::Utc::now().to_rfc3339(),
        "settings": settings,
        "summary": {
            "gachaAccounts": accounts_count,
            "kiboProgressTracked": kibo_tracked,
            "customRouteMaps": custom_maps,
        },
        "trackerStatus": state.tracker.snapshot(),
        "autoTaskStatus": state.auto_task.status(),
        "pendingCheckpoints": checkpoints,
    });

    std::fs::write(
        &file_path,
        serde_json::to_string_pretty(&payload).unwrap_or_default(),
    )
    .map_err(|e| format!("写入诊断包失败: {e}"))?;

    Ok(DiagnosticExportResult {
        file_path: file_path.to_string_lossy().to_string(),
        dir_path: diag_dir.to_string_lossy().to_string(),
    })
}

fn setup_tray(app: &AppHandle) -> tauri::Result<()> {
    let show_item = MenuItem::with_id(app, "show", "显示 APtools", true, None::<&str>)?;
    let quit_item = MenuItem::with_id(app, "quit", "完全退出", true, None::<&str>)?;
    let menu = Menu::with_items(app, &[&show_item, &quit_item])?;

    let mut builder = TrayIconBuilder::with_id("main-tray")
        .menu(&menu)
        .tooltip("APtools — 蓝色星原工具箱")
        .show_menu_on_left_click(false)
        .on_menu_event(|app, event| match event.id.as_ref() {
            "show" => {
                if let Some(win) = app.get_window("main") {
                    let _ = win.show();
                    let _ = win.unminimize();
                    let _ = win.set_focus();
                }
            }
            "quit" => {
                quit_from_titlebar(app.clone());
            }
            _ => {}
        })
        .on_tray_icon_event(|tray, event| {
            if let TrayIconEvent::Click {
                button: MouseButton::Left,
                button_state: MouseButtonState::Up,
                ..
            } = event
            {
                if let Some(win) = tray.app_handle().get_window("main") {
                    let _ = win.show();
                    let _ = win.unminimize();
                    let _ = win.set_focus();
                }
            }
        });

    if let Some(icon) = app.default_window_icon() {
        builder = builder.icon(icon.clone());
    }

    builder.build(app)?;
    Ok(())
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    let app = tauri::Builder::default()
        .register_uri_scheme_protocol("wiki-image", |ctx, req| wiki_data::serve_image(ctx.app_handle(), req))
        .plugin(tauri_plugin_opener::init())
        .plugin(tauri_plugin_notification::init())
        .setup(|app| {
            let data_dir = app
                .path()
                .app_data_dir()
                .unwrap_or_else(|_| PathBuf::from("aptools_data"));
            let db_path = data_dir.join("aptools.db");
            // Seamless non-destructive migration from pre-rename AzPrTools data directory
            if !db_path.exists() {
                if let Some(app_root) = data_dir.parent() {
                    for old_id in ["com.azprtools.desktop", "com.azprtools.app"] {
                        let old_dir = app_root.join(old_id);
                        let old_db = old_dir.join("azprtools.db");
                        if old_db.is_file() {
                            let _ = std::fs::create_dir_all(&data_dir);
                            let _ = std::fs::copy(&old_db, &db_path);
                            for suffix in ["-wal", "-shm"] {
                                let old_side = old_dir.join(format!("azprtools.db{suffix}"));
                                if old_side.is_file() {
                                    let _ = std::fs::copy(&old_side, data_dir.join(format!("aptools.db{suffix}")));
                                }
                            }
                            let old_kibo_dir = old_dir.join("kibo_loop");
                            if old_kibo_dir.is_dir() {
                                let new_kibo_dir = data_dir.join("kibo_loop");
                                let _ = std::fs::create_dir_all(&new_kibo_dir);
                                if let Ok(entries) = std::fs::read_dir(&old_kibo_dir) {
                                    for entry in entries.flatten() {
                                        let src = entry.path();
                                        if src.is_file() {
                                            let _ = std::fs::copy(&src, new_kibo_dir.join(entry.file_name()));
                                        }
                                    }
                                }
                            }
                            break;
                        }
                    }
                }
            }
            let db = Database::open(&db_path).expect("failed to initialize SQLite database");
            let initial_settings = db.load_settings().unwrap_or_default();
            hotkeys::configure(&initial_settings.hotkey_emergency_stop);
            let today = current_game_day_bjt();
            let today_count = db.count_star_detections_for_day(&today).unwrap_or(0);

            if let Some(win) = app.get_webview_window("main") {
                let _ = win.set_icon(tauri::include_image!("icons/128x128.png"));
                display_fit::install(&win);
                let _ = win.set_always_on_top(initial_settings.always_on_top);
                #[cfg(windows)]
                if let Ok(hwnd) = win.hwnd() {
                    window_mgr::apply_window_chrome(
                        hwnd.0 as isize,
                        initial_settings.theme == "dark",
                    );
                    let _ = window_mgr::apply_window_opacity(
                        hwnd.0 as isize,
                        initial_settings.window_opacity,
                    );
                }
            }

            let initial_star_auto_record = db.get_star_auto_record();
            app.manage(AppState {
                db,
                bound_hwnd: Mutex::new(None),
                star_monitor: Mutex::new(StarMonitorState {
                    today_count,
                    ..StarMonitorState::default()
                }),
                star_auto_record: AtomicBool::new(initial_star_auto_record),
                tracker: TrackerManager::new(),
                star_watcher: StarWatcherManager::new(),
                stamina_watcher: StaminaWatcherManager::new(),
                gacha_ocr: GachaOcrManager::new(),
                kibo_codex_ocr: KiboCodexOcrManager::new(),
                automation_transition: Mutex::new(()),
                auto_task: AutoTaskManager::new(),
                task_hud: TaskHudManager::new(),
                star_hud: TaskHudManager::for_window("star-hud"),
                map_overlay: MapOverlayManager::new(),
                resource_updater_pid: Mutex::new(None),
                resource_updater_aborted: Arc::new(AtomicBool::new(false)),
                close_to_tray: AtomicBool::new(initial_settings.close_to_tray),
                data_dir,
            });

            star_snapshots::start_record_expiry_timer(app.handle().clone());
            TaskHudManager::precreate_hidden(app.handle());
            MapOverlayManager::precreate_hidden(app.handle());
            session_commands::init(app.handle().clone());
            // In headless/child sessions, explorer tray may be absent; never abort startup.
            let _ = setup_tray(app.handle());

            #[cfg(windows)]
            {
                let app_hotkey = app.handle().clone();
                std::thread::spawn(move || {
                    #[link(name = "user32")]
                    extern "system" {
                        fn GetAsyncKeyState(vKey: i32) -> i16;
                    }
                    let mut was_down = false;
                    let mut last_fire = std::time::Instant::now()
                        - std::time::Duration::from_secs(2);
                    let mut was_f6_down = false;
                    let mut last_f6_fire = std::time::Instant::now()
                        - std::time::Duration::from_secs(2);
                    let mut was_f7_down = false;
                    let mut last_f7_fire = std::time::Instant::now()
                        - std::time::Duration::from_secs(2);
                    let mut was_f8_down = false;
                    let mut last_f8_fire = std::time::Instant::now()
                        - std::time::Duration::from_secs(2);
                    let mut was_f_down = false;
                    let mut last_f_fire = std::time::Instant::now()
                        - std::time::Duration::from_secs(2);
                    loop {
                        let is_down = hotkeys::pressed(|vk| unsafe { GetAsyncKeyState(vk) } < 0);
                        if is_down
                            && !was_down
                            && last_fire.elapsed() >= std::time::Duration::from_millis(450)
                        {
                            last_fire = std::time::Instant::now();
                            let app_stop = app_hotkey.clone();
                            std::thread::spawn(move || {
                                let paused = pause_all_tasks_internal(&app_stop);
                                let _ = app_stop.emit(
                                    "global-pause-hotkey",
                                    serde_json::json!({ "pausedTasks": paused }),
                                );
                            });
                        }
                        was_down = is_down;

                        let no_mods = unsafe {
                            GetAsyncKeyState(0x11) >= 0
                                && GetAsyncKeyState(0x12) >= 0
                                && GetAsyncKeyState(0x10) >= 0
                                && GetAsyncKeyState(0x5b) >= 0
                                && GetAsyncKeyState(0x5c) >= 0
                        };
                        // F8 breakpoint pause must NEVER be blocked by synthetic Shift (sprint) or
                        // Ctrl (fly descend) held by the automation engine; only ignore Alt/Win combos.
                        let no_alt_win = unsafe {
                            GetAsyncKeyState(0x12) >= 0
                                && GetAsyncKeyState(0x5b) >= 0
                                && GetAsyncKeyState(0x5c) >= 0
                        };

                        // Global F6 shortcut: cycle recording preset when Route Recorder is ready.
                        let f6_down = no_mods && unsafe { GetAsyncKeyState(0x75) < 0 };
                        if f6_down
                            && !was_f6_down
                            && last_f6_fire.elapsed() >= std::time::Duration::from_millis(400)
                        {
                            last_f6_fire = std::time::Instant::now();
                            let _ = app_hotkey.emit(
                                "automation-f6-hotkey",
                                serde_json::json!({ "key": "F6" }),
                            );
                        }
                        was_f6_down = f6_down;

                        // Global F7 shortcut: toggle automation start/pause or segment recording inside game.
                        let f7_down = no_mods && unsafe { GetAsyncKeyState(0x76) < 0 };
                        if f7_down
                            && !was_f7_down
                            && last_f7_fire.elapsed() >= std::time::Duration::from_millis(450)
                        {
                            last_f7_fire = std::time::Instant::now();
                            let _ = app_hotkey.emit(
                                "automation-f7-hotkey",
                                serde_json::json!({ "key": "F7" }),
                            );
                        }
                        was_f7_down = f7_down;

                        // Global F8 shortcut: breakpoint pause/resume for active tasks;
                        // when Route Recorder is active (or idle), emit split-segment event instead.
                        let f8_down = no_alt_win && unsafe { GetAsyncKeyState(0x77) < 0 };
                        if f8_down
                            && !was_f8_down
                            && last_f8_fire.elapsed() >= std::time::Duration::from_millis(550)
                        {
                            last_f8_fire = std::time::Instant::now();
                            if let Some(paused) = toggle_breakpoint_pause_internal(&app_hotkey) {
                                let _ = app_hotkey.emit(
                                    "global-breakpoint-pause-hotkey",
                                    serde_json::json!({ "key": "F8", "paused": paused }),
                                );
                            } else {
                                let _ = app_hotkey.emit(
                                    "automation-f8-hotkey",
                                    serde_json::json!({ "key": "F8" }),
                                );
                            }
                        }
                        was_f8_down = f8_down;

                        // Lightweight F-key trigger for automatic Kibo egg pickup marking
                        // (foreground game with a live position).
                        let f_down = no_alt_win && unsafe { GetAsyncKeyState(0x46) < 0 };
                        if f_down
                            && !was_f_down
                            && last_f_fire.elapsed() >= std::time::Duration::from_millis(800)
                        {
                            last_f_fire = std::time::Instant::now();
                            egg_pickup::maybe_trigger_f_key_egg_check(&app_hotkey);
                        }
                        was_f_down = f_down;

                        std::thread::sleep(std::time::Duration::from_millis(12));
                    }
                });
            }

            task_cli::launch(app.handle().clone());
            Ok(())
        })
        .on_window_event(|window, event| {
            if window.label() == "main" {
                if let WindowEvent::CloseRequested { api, .. } = event {
                    let close_to_tray = window
                        .try_state::<AppState>()
                        .map(|s| s.close_to_tray.load(Ordering::Relaxed))
                        .unwrap_or(false);
                    if close_to_tray {
                        api.prevent_close();
                        let _ = window.hide();
                    } else {
                        TaskHudManager::destroy(window.app_handle());
                        MapOverlayManager::destroy(window.app_handle());
                    }
                }
            }
        })
        .invoke_handler(tauri::generate_handler![
            perf_optimizer::perf_get_status,
            perf_optimizer::perf_apply_action,
            post_actions::send_queue_notification,
            post_actions::execute_post_queue_action,
            list_game_windows,
            bind_game_window,
            get_bound_window_status,
            game_health_check,
            set_main_window_opacity,
            quit_from_titlebar,
            detect_game_launchers,
            launch_game,
            focus_game_window,
            browse_launcher_file,
            game_region,
            load_app_settings,
            save_app_settings,
            list_aptools_accounts,
            switch_active_account,
            rename_aptools_account,
            delete_aptools_account,
            list_alarm_rules,
            upsert_alarm_rule,
            delete_alarm_rule,
            get_star_monitor_state,
            set_star_monitor_enabled,
            trigger_test_star_alert,
            acknowledge_star_alert,
            set_star_today_count,
            list_star_calendar_days,
            set_star_day_count,
            start_live_tracker,
            stop_live_tracker,
            get_live_position,
            set_map_overlay_enabled,
            update_map_overlay_data,
            map_overlay::set_map_hit_areas,
            get_map_overlay_state,
            list_custom_route_maps,
            save_custom_route_map,
            rename_custom_route_map,
            delete_custom_route_map,
            load_map_coverage,
            save_map_coverage,
            clear_map_coverage,
            export_map_bundle,
            list_gacha_accounts,
            load_gacha_records,
            import_gacha_records,
            delete_gacha_account,
            scan_local_helper_backups,
            read_local_helper_backup,
            read_gacha_json_file,
            find_gacha_helper,
            launch_gacha_helper,
            export_star_calendar_csv,
            export_gacha_backup,
            start_gacha_ocr_scan,
            stop_gacha_ocr_scan,
            get_gacha_ocr_status,
            list_kibo_progress,
            upsert_kibo_progress,
            batch_upsert_kibo_progress,
            export_kibo_progress_backup,
            start_kibo_codex_scan,
            stop_kibo_codex_scan,
            get_kibo_codex_scan_status,
            load_stamina_profile,
            save_stamina_profile,
            start_stamina_auto_sync,
            stop_stamina_auto_sync,
            get_stamina_sync_status,
            trigger_stamina_scan_now,
            load_weekly_resources,
            save_weekly_resources,
            run_resource_auto_update,
            list_schedule_tasks,
            upsert_schedule_task,
            delete_schedule_task,
            get_auto_task_status,
            start_auto_task,
            emergency_stop_auto_task,
            pause_all_running_tasks,
            get_task_hud_state,
            get_kibo_resume,
            list_auto_task_checkpoints,
            clear_auto_task_checkpoint,
            get_homestead_dispatch_plan,
            clear_homestead_dispatch_plan,
            get_boss_daily_counts,
            reset_boss_daily_counts,
            backup_database_snapshot,
            export_diagnostic_bundle,
            check_for_updates,
            updater::get_app_version,
            updater::download_update,
            updater::install_update,
            updater::open_update_folder,
            updater::add_defender_exclusion,
            get_data_dir_path,
            session_commands::automation_capabilities,
            session_commands::automation_capabilities_refresh,
            session_commands::automation_list_sessions,
            cloud_player::cloud_view,
            session_commands::automation_start,
            session_commands::automation_stop,
            session_commands::automation_emergency_stop,
            session_commands::automation_takeover,
            session_commands::automation_resume,
            session_commands::automation_set_fps,
            session_commands::automation_pip_frame,
            session_commands::automation_record_command,
            session_routes::automation_get_routes,
            session_routes::automation_save_routes,
            wiki_data::get_wiki_data,
            wiki_data::refresh_wiki_data,
            wiki_data::refresh_game_events,
            egg_pickup::egg_storage_result,
            star_snapshots::list_star_map_markers,
            star_snapshots::clear_star_map_markers,
            star_snapshots::delete_star_map_marker,
            star_snapshots::restore_star_map_markers,
            star_snapshots::get_star_auto_record,
            star_snapshots::set_star_auto_record,
            star_snapshots::list_star_calendar_snapshots,
            star_snapshots::report_star_false_positive,
            star_snapshots::get_star_false_positive_summary,
            star_snapshots::clear_star_false_positives,
            star_snapshots::read_star_snapshot_data_url,
            star_snapshots::open_star_snapshots_dir,
            star_snapshots::get_star_snapshot_storage_stats,
            star_snapshots::cleanup_star_calendar_snapshots,


            star_snapshots::get_star_snapshot_dir,


            star_snapshots::set_star_snapshot_dir,


            star_snapshots::pick_star_snapshot_dir,
            child_queue::child_queue_role,
            child_queue::child_queue_exchange,
            child_queue::child_queue_ready,
            child_session::child_session_status,
            child_session::child_session_diagnose,
            child_session::child_session_repair,
            child_session::child_session_restore_defaults,
            child_session::child_session_logs,
            child_session::child_session_enable,
            child_session::child_session_start,
            child_session::child_session_stop,
            child_session::child_session_command,
            child_session::child_session_launch_app,
            child_session::child_session_append_log,
            child_session::child_session_exit_if_child,
            child_session::child_session_set_blank_password,
            child_session::child_session_clear_credentials,
            child_session::child_session_prime_msa_cache,
            child_session::child_session_open_settings,
            child_session::child_session_reboot,
        ])
        .build(tauri::generate_context!())
        .expect("error while building APtools");

    app.run(|app_handle, event| {
        if let RunEvent::Exit = event {
            if let Some(state) = app_handle.try_state::<AppState>() {
                state.tracker.stop();
                state.star_watcher.stop();
                state.stamina_watcher.stop();
                state.gacha_ocr.stop(None);
                state.kibo_codex_ocr.stop(None);
                state.auto_task.stop_silent();
                let _ = stop_resource_updater_if_running(&state);
                state.task_hud.hide_all(app_handle);
                state.star_hud.hide_all(app_handle);
                state.map_overlay.set_enabled(app_handle, false);
                session_commands::shutdown();
            }
        }
    });
}
