use std::path::PathBuf;
use std::process::{Command, Stdio};
use serde::{de::DeserializeOwned, Deserialize, Serialize};
use tauri::{AppHandle, State};

use crate::runtime_paths::resolve_python_exe;
use crate::window_mgr;
use crate::AppState;

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct ChildSessionStatus {
    pub os_label: String,
    pub edition: String,
    pub supported_edition: bool,
    pub is_admin: bool,
    pub child_sessions_enabled: bool,
    pub mstscax_available: bool,
    pub csc_available: bool,
    pub active_child_session_id: u32,
    #[serde(default)]
    pub current_session_id: u32,
    #[serde(default)]
    pub running_in_child_session: bool,
    pub host_running: bool,
    pub connected: bool,
    pub host_pid: u32,
    pub host_hwnd: i64,
    pub width: u32,
    pub height: u32,
    pub pip: bool,
    pub topmost: bool,
    pub readonly: bool,
    pub fullscreen: bool,
    #[serde(default)]
    pub background: bool,
    pub aptools_running_in_child: bool,
    pub state: String,
    pub error: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct ChildSessionDiagCheck {
    pub id: String,
    pub label: String,
    pub ok: bool,
    pub detail: String,
    pub fixable: bool,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct ChildSessionAccountInfo {
    #[serde(default)]
    pub username: String,
    #[serde(default)]
    pub domain: String,
    #[serde(default)]
    pub account_type: String,
    #[serde(default)]
    pub account_label: String,
    #[serde(default)]
    pub login_hint: String,
    #[serde(default = "default_true")]
    pub blank_password_restricted: bool,
    #[serde(default)]
    pub passwordless_hello_only: bool,
    #[serde(default)]
    pub saved_localhost_cred: bool,
}

fn default_true() -> bool {
    true
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct ChildSessionDiagReport {
    pub ok: bool,
    pub passed: usize,
    pub total: usize,
    pub fixable_count: usize,
    pub checks: Vec<ChildSessionDiagCheck>,
    pub status: ChildSessionStatus,
    pub repaired_actions: Vec<String>,
    #[serde(default)]
    pub reboot_recommended: bool,
    #[serde(default)]
    pub reboot_reasons: Vec<String>,
    #[serde(default)]
    pub account_info: Option<ChildSessionAccountInfo>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct ChildSessionLogEntry {
    pub ts: f64,
    pub time: String,
    pub source: String,
    pub level: String,
    pub message: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct ChildSessionExitResult {
    pub logged_off: bool,
    pub in_child_session: bool,
    pub session_id: u32,
    pub message: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct ChildSessionLogFeed {
    pub session_id: u32,
    pub host_running: bool,
    pub connected: bool,
    pub game_running_in_child: bool,
    pub aptools_running_in_child: bool,
    pub active_python_workers: usize,
    pub last_activity_seconds_ago: i64,
    pub entries: Vec<ChildSessionLogEntry>,
}

fn resolve_manager_script(app: &AppHandle) -> Result<PathBuf, String> {
    crate::runtime_paths::resolve_engine_file(Some(app), "child_session/manager.py")
}

fn run_manager_json<T: DeserializeOwned>(app: &AppHandle, args: &[String]) -> Result<T, String> {
    let script = resolve_manager_script(app)?;
    let python = resolve_python_exe(Some(app));
    let mut cmd = Command::new(&python);
    cmd.arg("-X")
        .arg("utf8")
        .arg(&script)
        .args(args)
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        const CREATE_NO_WINDOW: u32 = 0x0800_0000;
        cmd.creation_flags(CREATE_NO_WINDOW);
    }
    let output = cmd
        .output()
        .map_err(|e| format!("调用子会话管理器失败：{e}"))?;
    let stdout = String::from_utf8_lossy(&output.stdout).trim().to_string();
    let stderr = String::from_utf8_lossy(&output.stderr).trim().to_string();
    if !output.status.success() {
        if let Ok(val) = serde_json::from_str::<serde_json::Value>(&stderr) {
            if let Some(msg) = val.get("error").and_then(|v| v.as_str()) {
                return Err(msg.to_string());
            }
        }
        return Err(if !stderr.is_empty() {
            stderr
        } else {
            format!("子会话命令执行失败（退出码 {:?}）", output.status.code())
        });
    }
    serde_json::from_str::<T>(&stdout)
        .map_err(|e| format!("解析子会话输出失败：{e} ({stdout})"))
}

fn run_manager(app: &AppHandle, args: &[String]) -> Result<ChildSessionStatus, String> {
    run_manager_json::<ChildSessionStatus>(app, args)
}

#[tauri::command]
pub async fn child_session_diagnose(app: AppHandle) -> Result<ChildSessionDiagReport, String> {
    tauri::async_runtime::spawn_blocking(move || {
        run_manager_json::<ChildSessionDiagReport>(&app, &["diagnose".to_string()])
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
pub async fn child_session_repair(app: AppHandle) -> Result<ChildSessionDiagReport, String> {
    tauri::async_runtime::spawn_blocking(move || {
        run_manager_json::<ChildSessionDiagReport>(&app, &["repair".to_string()])
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
pub async fn child_session_restore_defaults(
    app: AppHandle,
) -> Result<ChildSessionDiagReport, String> {
    tauri::async_runtime::spawn_blocking(move || {
        run_manager_json::<ChildSessionDiagReport>(&app, &["restore_defaults".to_string()])
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
pub async fn child_session_logs(
    app: AppHandle,
    limit: Option<usize>,
) -> Result<ChildSessionLogFeed, String> {
    let lim = limit.unwrap_or(1000).clamp(10, 2000);
    tauri::async_runtime::spawn_blocking(move || {
        run_manager_json::<ChildSessionLogFeed>(
            &app,
            &["logs".to_string(), "--limit".to_string(), lim.to_string()],
        )
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
pub async fn child_session_status(app: AppHandle) -> Result<ChildSessionStatus, String> {
    tauri::async_runtime::spawn_blocking(move || run_manager(&app, &["status".to_string()]))
        .await
        .map_err(|e| e.to_string())?
}

#[tauri::command]
pub async fn child_session_enable(app: AppHandle) -> Result<ChildSessionStatus, String> {
    tauri::async_runtime::spawn_blocking(move || run_manager(&app, &["enable".to_string()]))
        .await
        .map_err(|e| e.to_string())?
}

#[tauri::command]
pub async fn child_session_start(
    app: AppHandle,
    width: Option<u32>,
    height: Option<u32>,
    auto_launch_aptools: Option<bool>,
    mute_audio: Option<bool>,
) -> Result<ChildSessionStatus, String> {
    let w = width.unwrap_or(1920).clamp(1024, 3840);
    let h = height.unwrap_or(1080).clamp(600, 2160);
    let auto_open = auto_launch_aptools.unwrap_or(true);
    let mute = mute_audio.unwrap_or(true);
    let aptools_exe = std::env::current_exe()
        .ok()
        .map(|p| p.to_string_lossy().to_string())
        .unwrap_or_default();
    tauri::async_runtime::spawn_blocking(move || {
        let mut args = vec![
            "start".to_string(),
            "--width".to_string(),
            w.to_string(),
            "--height".to_string(),
            h.to_string(),
        ];
        if !aptools_exe.is_empty() {
            args.push("--aptools-exe".to_string());
            args.push(aptools_exe);
        }
        if auto_open {
            args.push("--auto-launch-aptools".to_string());
        }
        if !mute {
            args.push("--audio-on".to_string());
        }
        run_manager(&app, &args)
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
pub async fn child_session_stop(app: AppHandle) -> Result<ChildSessionStatus, String> {
    tauri::async_runtime::spawn_blocking(move || run_manager(&app, &["stop".to_string()]))
        .await
        .map_err(|e| e.to_string())?
}

#[tauri::command]
pub async fn child_session_command(
    app: AppHandle,
    command: String,
) -> Result<ChildSessionStatus, String> {
    let args: Vec<String> = match command.as_str() {
        "focus"
        | "pip"
        | "pip_on"
        | "pip_off"
        | "topmost"
        | "topmost_on"
        | "topmost_off"
        | "readonly"
        | "readonly_on"
        | "readonly_off"
        | "fullscreen"
        | "fullscreen_on"
        | "fullscreen_off"
        | "background"
        | "background_on"
        | "background_off"
        | "show_cursor"
        | "stop_tasks"
        | "logoff"
        | "stop" => vec![command],
        "pop_aptools" => {
            let exe = std::env::current_exe()
                .ok()
                .map(|p| p.to_string_lossy().to_string())
                .unwrap_or_default();
            if exe.is_empty() {
                vec!["pop_aptools".to_string()]
            } else {
                vec!["pop_aptools".to_string(), "--exe".to_string(), exe]
            }
        }
        _ => return Err(format!("不支持的子会话指令：{command}")),
    };
    tauri::async_runtime::spawn_blocking(move || run_manager(&app, &args))
        .await
        .map_err(|e| e.to_string())?
}

#[tauri::command]
pub async fn child_session_launch_app(
    app: AppHandle,
    state: State<'_, AppState>,
    kind: String,
    custom_exe: Option<String>,
) -> Result<ChildSessionStatus, String> {
    let custom_launcher = state
        .db
        .load_settings()
        .map(|s| s.custom_launcher_path)
        .unwrap_or_default();
    if kind == "aptools" {
        let exe = std::env::current_exe()
            .map_err(|e| format!("无法获取 APtools 路径：{e}"))?
            .to_string_lossy()
            .to_string();
        return tauri::async_runtime::spawn_blocking(move || {
            run_manager(&app, &["pop_aptools".to_string(), "--exe".to_string(), exe])
        })
        .await
        .map_err(|e| e.to_string())?;
    }
    let target = match kind.as_str() {
        "game" => window_mgr::resolve_preferred_game_target(&custom_launcher)
            .ok_or_else(|| "未检测到游戏客户端，请先在右上角配置 AzurPromilia.exe 路径".to_string())?,
        _ => custom_exe
            .map(|s| s.trim().to_string())
            .filter(|s| !s.is_empty())
            .ok_or_else(|| "请提供要启动的程序路径".to_string())?,
    };
    let launch_args = window_mgr::direct_game_launch_args(&target).unwrap_or("");
    tauri::async_runtime::spawn_blocking(move || {
        let mut cmd_args = vec!["launch".to_string(), "--exe".to_string(), target];
        if !launch_args.is_empty() {
            cmd_args.push("--args".to_string());
            cmd_args.push(launch_args.to_string());
        }
        run_manager(&app, &cmd_args)
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
pub async fn child_session_append_log(
    app: AppHandle,
    message: String,
    level: Option<String>,
    source: Option<String>,
) -> Result<(), String> {
    let lvl = level.unwrap_or_else(|| "info".to_string());
    let src = source.unwrap_or_else(|| "总结报告".to_string());
    tauri::async_runtime::spawn_blocking(move || {
        let _ = run_manager_json::<serde_json::Value>(
            &app,
            &[
                "append_log".to_string(),
                "--source".to_string(),
                src,
                "--level".to_string(),
                lvl,
                "--message".to_string(),
                message,
            ],
        )?;
        Ok(())
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
pub async fn child_session_exit_if_child(app: AppHandle) -> Result<ChildSessionExitResult, String> {
    tauri::async_runtime::spawn_blocking(move || {
        run_manager_json::<ChildSessionExitResult>(&app, &["exit_if_child".to_string()])
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
pub async fn child_session_set_blank_password(
    app: AppHandle,
    allow: bool,
) -> Result<ChildSessionDiagReport, String> {
    let flag = if allow { "--allow" } else { "--restrict" }.to_string();
    tauri::async_runtime::spawn_blocking(move || {
        run_manager_json::<ChildSessionDiagReport>(
            &app,
            &["set_blank_password".to_string(), flag],
        )
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
pub async fn child_session_open_settings(
    app: AppHandle,
    page: String,
) -> Result<(), String> {
    let normalized = match page.trim().to_lowercase().as_str() {
        "signin" | "activation" | "rdp" => page.trim().to_lowercase(),
        _ => return Err(format!("不支持的系统设置页面：{page}")),
    };
    tauri::async_runtime::spawn_blocking(move || {
        let _ = run_manager_json::<serde_json::Value>(
            &app,
            &[
                "open_settings".to_string(),
                "--page".to_string(),
                normalized,
            ],
        )?;
        Ok(())
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
pub async fn child_session_clear_credentials(
    app: AppHandle,
) -> Result<ChildSessionDiagReport, String> {
    tauri::async_runtime::spawn_blocking(move || {
        run_manager_json::<ChildSessionDiagReport>(&app, &["clear_credentials".to_string()])
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
pub async fn child_session_prime_msa_cache(
    app: AppHandle,
) -> Result<ChildSessionDiagReport, String> {
    tauri::async_runtime::spawn_blocking(move || {
        run_manager_json::<ChildSessionDiagReport>(&app, &["prime_msa_cache".to_string()])
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
pub async fn child_session_reboot(app: AppHandle) -> Result<(), String> {
    tauri::async_runtime::spawn_blocking(move || {
        let _ = run_manager_json::<serde_json::Value>(&app, &["reboot".to_string()])?;
        Ok(())
    })
    .await
    .map_err(|e| e.to_string())?
}
