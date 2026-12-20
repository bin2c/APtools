//! Safe, reversible per-user performance checks and one-click optimizations for Azur Promilia.
//!
//! Only modifies reversible HKCU keys, power schemes, and user shader caches.
//! Never touches system binaries, kernel settings, or game memory/files.

use serde::{Deserialize, Serialize};
use std::path::{Path, PathBuf};

#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct PerfStatus {
    pub game_exe_path: Option<String>,
    pub power_plan: String,
    pub power_plan_label: String,
    pub game_mode_enabled: bool,
    pub game_dvr_disabled: bool,
    pub gpu_high_perf: bool,
    pub fullscreen_opt_disabled: bool,
    pub hags_enabled: Option<bool>,
    pub dx_cache_mb: f64,
    pub launcher_running: Vec<String>,
    pub os_label: String,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct PerfActionResult {
    pub ok: bool,
    pub message: String,
    pub status: PerfStatus,
}

#[cfg(windows)]
fn hidden_cmd(program: &str) -> std::process::Command {
    use std::os::windows::process::CommandExt;
    let mut cmd = std::process::Command::new(program);
    cmd.creation_flags(0x0800_0000); // CREATE_NO_WINDOW
    cmd
}

#[cfg(not(windows))]
fn hidden_cmd(program: &str) -> std::process::Command {
    std::process::Command::new(program)
}

fn reg_query_value(key: &str, name: &str) -> Option<String> {
    let output = hidden_cmd("reg")
        .args(["query", key, "/v", name])
        .output()
        .ok()?;
    if !output.status.success() {
        return None;
    }
    let text = String::from_utf8_lossy(&output.stdout);
    for line in text.lines() {
        let trimmed = line.trim();
        if trimmed.starts_with(name) {
            let parts: Vec<&str> = trimmed.splitn(3, char::is_whitespace).filter(|s| !s.is_empty()).collect();
            if parts.len() >= 3 {
                return Some(parts[2].trim().to_string());
            }
        }
    }
    None
}

fn reg_set_dword(key: &str, name: &str, val: u32) -> Result<(), String> {
    let output = hidden_cmd("reg")
        .args(["add", key, "/v", name, "/t", "REG_DWORD", "/d", &val.to_string(), "/f"])
        .output()
        .map_err(|e| format!("无法执行系统设置命令: {}", e))?;
    if output.status.success() {
        Ok(())
    } else {
        Err(String::from_utf8_lossy(&output.stderr).trim().to_string())
    }
}

fn reg_set_sz(key: &str, name: &str, val: &str) -> Result<(), String> {
    let output = hidden_cmd("reg")
        .args(["add", key, "/v", name, "/t", "REG_SZ", "/d", val, "/f"])
        .output()
        .map_err(|e| format!("无法执行系统设置命令: {}", e))?;
    if output.status.success() {
        Ok(())
    } else {
        Err(String::from_utf8_lossy(&output.stderr).trim().to_string())
    }
}

fn reg_delete_value(key: &str, name: &str) -> Result<(), String> {
    let _ = hidden_cmd("reg")
        .args(["delete", key, "/v", name, "/f"])
        .output()
        .map_err(|e| format!("无法执行系统设置命令: {}", e))?;
    Ok(())
}

fn detect_power_plan() -> (String, String) {
    let Ok(output) = hidden_cmd("powercfg").args(["/getactivescheme"]).output() else {
        return ("unknown".into(), "未知".into());
    };
    let text = String::from_utf8_lossy(&output.stdout).to_lowercase();
    if text.contains("8c5e7fda-e8bf-4a96-9a85-a6e23a8c635c") || text.contains("高性能") || text.contains("high performance") {
        ("high".into(), "高性能".into())
    } else if text.contains("e9a42b02-d5df-448d-aa00-03f14749eb61") || text.contains("卓越") || text.contains("ultimate") {
        ("ultimate".into(), "卓越性能".into())
    } else if text.contains("a1841308-3541-4fab-bc81-f71556f20b4a") || text.contains("节能") || text.contains("power saver") {
        ("saver".into(), "节能".into())
    } else if text.contains("381b4222-f694-41f0-9685-ff5bb260df2e") || text.contains("平衡") || text.contains("balanced") {
        ("balanced".into(), "平衡".into())
    } else {
        ("custom".into(), "自定义".into())
    }
}

fn detect_game_exe() -> Option<String> {
    #[cfg(windows)]
    {
        let script = "(Get-Process -Name 'AzurPromilia','AzurPromilia_Win64','AzurPromilia-Win64-Shipping' -ErrorAction SilentlyContinue | Select-Object -First 1 -ExpandProperty Path)";
        if let Ok(output) = hidden_cmd("powershell").args(["-NoProfile", "-Command", script]).output() {
            let p = String::from_utf8_lossy(&output.stdout).trim().to_string();
            if !p.is_empty() && Path::new(&p).is_file() {
                return Some(p);
            }
        }
    }
    let common_roots = [
        r"E:\WeGameApps\rail_apps\蓝色星原：旅谣(2002738)\AzurPromilia.exe",
        r"D:\WeGameApps\rail_apps\蓝色星原：旅谣(2002738)\AzurPromilia.exe",
        r"C:\WeGameApps\rail_apps\蓝色星原：旅谣(2002738)\AzurPromilia.exe",
    ];
    for candidate in common_roots {
        if Path::new(candidate).is_file() {
            return Some(candidate.to_string());
        }
    }
    // Check if an AzurPromilia.exe entry is already saved in DirectX GPU prefs.
    if let Ok(output) = hidden_cmd("reg")
        .args(["query", r"HKCU\Software\Microsoft\DirectX\UserGpuPreferences"])
        .output()
    {
        let text = String::from_utf8_lossy(&output.stdout);
        for line in text.lines() {
            let lower = line.to_lowercase();
            if lower.contains("azurpromilia.exe") {
                if let Some(pos) = line.to_lowercase().find("reg_sz") {
                    let path = line[..pos].trim();
                    if Path::new(path).is_file() {
                        return Some(path.to_string());
                    }
                }
            }
        }
    }
    None
}

fn detect_running_launchers() -> Vec<String> {
    let mut found = Vec::new();
    let Ok(output) = hidden_cmd("tasklist").args(["/FO", "CSV", "/NH"]).output() else {
        return found;
    };
    let text = String::from_utf8_lossy(&output.stdout).to_lowercase();
    for (exe, label) in [
        ("wegame.exe", "WeGame 启动器"),
        ("tgp_daemon.exe", "WeGame 后台服务"),
        ("launcher.exe", "游戏启动器"),
    ] {
        if text.contains(&format!("\"{}\"", exe)) {
            found.push(label.to_string());
        }
    }
    found
}

fn dir_size_bytes(path: &Path) -> u64 {
    let Ok(entries) = std::fs::read_dir(path) else { return 0; };
    let mut total = 0u64;
    for entry in entries.flatten() {
        let p = entry.path();
        if let Ok(meta) = entry.metadata() {
            if meta.is_file() {
                total = total.saturating_add(meta.len());
            } else if meta.is_dir() {
                total = total.saturating_add(dir_size_bytes(&p));
            }
        }
    }
    total
}

fn clear_dir_best_effort(path: &Path) -> u64 {
    let Ok(entries) = std::fs::read_dir(path) else { return 0; };
    let mut freed = 0u64;
    for entry in entries.flatten() {
        let p = entry.path();
        if let Ok(meta) = entry.metadata() {
            if meta.is_file() {
                let len = meta.len();
                if std::fs::remove_file(&p).is_ok() {
                    freed = freed.saturating_add(len);
                }
            } else if meta.is_dir() {
                freed = freed.saturating_add(clear_dir_best_effort(&p));
                let _ = std::fs::remove_dir(&p);
            }
        }
    }
    freed
}

fn shader_cache_dirs() -> Vec<PathBuf> {
    let mut dirs = Vec::new();
    if let Ok(local) = std::env::var("LOCALAPPDATA") {
        let base = PathBuf::from(local);
        dirs.push(base.join("D3DSCache"));
        dirs.push(base.join("NVIDIA").join("DXCache"));
        dirs.push(base.join("NVIDIA").join("GLCache"));
    }
    dirs
}

fn parse_dword_nonzero(val: Option<String>) -> Option<bool> {
    let raw = val?;
    let trimmed = raw.trim().to_lowercase();
    if let Some(hex) = trimmed.strip_prefix("0x") {
        u32::from_str_radix(hex, 16).ok().map(|v| v != 0)
    } else {
        trimmed.parse::<u32>().ok().map(|v| v != 0)
    }
}

fn collect_status(hint_exe: Option<&str>) -> PerfStatus {
    let game_exe_path = hint_exe
        .filter(|s| !s.trim().is_empty() && Path::new(s).is_file())
        .map(|s| s.to_string())
        .or_else(detect_game_exe);

    let (power_plan, power_plan_label) = detect_power_plan();
    let game_mode_enabled = parse_dword_nonzero(reg_query_value(
        r"HKCU\Software\Microsoft\GameBar",
        "AutoGameModeEnabled",
    ))
    .unwrap_or(true);

    let dvr_val = reg_query_value(r"HKCU\System\GameConfigStore", "GameDVR_Enabled");
    let game_dvr_disabled = matches!(parse_dword_nonzero(dvr_val), Some(false));

    let gpu_high_perf = game_exe_path
        .as_deref()
        .and_then(|exe| reg_query_value(r"HKCU\Software\Microsoft\DirectX\UserGpuPreferences", exe))
        .map(|v| v.contains("GpuPreference=2"))
        .unwrap_or(false);

    let fullscreen_opt_disabled = game_exe_path
        .as_deref()
        .and_then(|exe| {
            reg_query_value(
                r"HKCU\Software\Microsoft\Windows NT\CurrentVersion\AppCompatFlags\Layers",
                exe,
            )
        })
        .map(|v| v.to_uppercase().contains("DISABLEDXMAXIMIZEDWINDOWEDMODE"))
        .unwrap_or(false);

    let hags_enabled = reg_query_value(
        r"HKLM\SYSTEM\CurrentControlSet\Control\GraphicsDrivers",
        "HwSchMode",
    )
    .and_then(|raw| {
        let t = raw.trim().to_lowercase();
        if let Some(hex) = t.strip_prefix("0x") {
            u32::from_str_radix(hex, 16).ok()
        } else {
            t.parse::<u32>().ok()
        }
    })
    .map(|v| v == 2);

    let cache_bytes: u64 = shader_cache_dirs().iter().map(|d| dir_size_bytes(d)).sum();
    let dx_cache_mb = (cache_bytes as f64 / (1024.0 * 1024.0) * 10.0).round() / 10.0;
    let os_label = reg_query_value(r"HKLM\SOFTWARE\Microsoft\Windows NT\CurrentVersion", "ProductName")
        .unwrap_or_else(|| "Windows".into());

    PerfStatus {
        game_exe_path,
        power_plan,
        power_plan_label,
        game_mode_enabled,
        game_dvr_disabled,
        gpu_high_perf,
        fullscreen_opt_disabled,
        hags_enabled,
        dx_cache_mb,
        launcher_running: detect_running_launchers(),
        os_label,
    }
}

fn apply_single(action: &str, exe: Option<&str>) -> Result<String, String> {
    match action {
        "power_high" => {
            let out = hidden_cmd("powercfg")
                .args(["/setactive", "8c5e7fda-e8bf-4a96-9a85-a6e23a8c635c"])
                .output()
                .map_err(|e| format!("无法切换电源计划: {}", e))?;
            if out.status.success() {
                Ok("已将电源计划切换为「高性能」".into())
            } else {
                Err("当前系统未内置高性能电源计划，可在系统电源选项中手动选择".into())
            }
        }
        "power_balanced" => {
            let _ = hidden_cmd("powercfg")
                .args(["/setactive", "381b4222-f694-41f0-9685-ff5bb260df2e"])
                .output();
            Ok("已恢复电源计划为「平衡」".into())
        }
        "game_mode_on" => {
            reg_set_dword(r"HKCU\Software\Microsoft\GameBar", "AutoGameModeEnabled", 1)?;
            reg_set_dword(r"HKCU\Software\Microsoft\GameBar", "AllowAutoGameMode", 1)?;
            Ok("已开启 Windows 游戏模式".into())
        }
        "game_mode_off" => {
            reg_set_dword(r"HKCU\Software\Microsoft\GameBar", "AutoGameModeEnabled", 0)?;
            Ok("已关闭 Windows 游戏模式".into())
        }
        "game_dvr_off" => {
            reg_set_dword(r"HKCU\System\GameConfigStore", "GameDVR_Enabled", 0)?;
            reg_set_dword(r"HKCU\Software\Microsoft\Windows\CurrentVersion\GameDVR", "AppCaptureEnabled", 0)?;
            Ok("已关闭后台录屏与游戏栏捕获".into())
        }
        "game_dvr_on" => {
            reg_set_dword(r"HKCU\System\GameConfigStore", "GameDVR_Enabled", 1)?;
            reg_set_dword(r"HKCU\Software\Microsoft\Windows\CurrentVersion\GameDVR", "AppCaptureEnabled", 1)?;
            Ok("已恢复默认游戏栏捕获设置".into())
        }
        "gpu_high_perf" => {
            let target = exe.ok_or_else(|| "未检测到游戏程序，请先运行一次游戏或手动绑定".to_string())?;
            reg_set_sz(r"HKCU\Software\Microsoft\DirectX\UserGpuPreferences", target, "GpuPreference=2;")?;
            Ok("已将游戏设为「高性能独立显卡」优先（重启游戏生效）".into())
        }
        "gpu_default" => {
            if let Some(target) = exe {
                reg_delete_value(r"HKCU\Software\Microsoft\DirectX\UserGpuPreferences", target)?;
            }
            Ok("已恢复游戏默认显卡偏好".into())
        }
        "disable_fso" => {
            let target = exe.ok_or_else(|| "未检测到游戏程序，请先运行一次游戏或手动绑定".to_string())?;
            reg_set_sz(
                r"HKCU\Software\Microsoft\Windows NT\CurrentVersion\AppCompatFlags\Layers",
                target,
                "~ DISABLEDXMAXIMIZEDWINDOWEDMODE",
            )?;
            Ok("已禁用全屏优化（重启游戏生效）".into())
        }
        "enable_fso" => {
            if let Some(target) = exe {
                reg_delete_value(
                    r"HKCU\Software\Microsoft\Windows NT\CurrentVersion\AppCompatFlags\Layers",
                    target,
                )?;
            }
            Ok("已恢复默认全屏优化".into())
        }
        "clear_shader_cache" => {
            let freed: u64 = shader_cache_dirs().iter().map(|d| clear_dir_best_effort(d)).sum();
            let mb = (freed as f64 / (1024.0 * 1024.0) * 10.0).round() / 10.0;
            Ok(format!("已清理着色器临时缓存约 {} MB（下次进游戏首次加载会重建）", mb))
        }
        "open_graphics_settings" => {
            let _ = hidden_cmd("cmd").args(["/C", "start", "", "ms-settings:display-advancedgraphics"]).spawn();
            Ok("已打开系统图形设置".into())
        }
        "open_gamemode_settings" => {
            let _ = hidden_cmd("cmd").args(["/C", "start", "", "ms-settings:gaming-gamemode"]).spawn();
            Ok("已打开系统游戏模式设置".into())
        }
        "open_task_manager" => {
            let _ = hidden_cmd("taskmgr.exe").spawn();
            Ok("已打开任务管理器".into())
        }
        "apply_all_safe" => {
            let mut done = Vec::new();
            if apply_single("power_high", exe).is_ok() { done.push("高性能电源"); }
            if apply_single("game_mode_on", exe).is_ok() { done.push("游戏模式"); }
            if apply_single("game_dvr_off", exe).is_ok() { done.push("关闭后台录制"); }
            if exe.is_some() {
                if apply_single("gpu_high_perf", exe).is_ok() { done.push("独显优先"); }
                if apply_single("disable_fso", exe).is_ok() { done.push("禁用全屏优化"); }
            }
            Ok(format!("已完成一键优化：{}", done.join("、")))
        }
        _ => Err("不支持的优化项".into()),
    }
}

#[tauri::command]
pub fn perf_get_status(game_exe_path: Option<String>) -> PerfStatus {
    collect_status(game_exe_path.as_deref())
}

#[tauri::command]
pub fn perf_apply_action(action: String, game_exe_path: Option<String>) -> Result<PerfActionResult, String> {
    let exe_owned = game_exe_path
        .filter(|s| !s.trim().is_empty() && Path::new(s).is_file())
        .or_else(detect_game_exe);
    let msg = apply_single(action.trim(), exe_owned.as_deref())?;
    let status = collect_status(exe_owned.as_deref());
    Ok(PerfActionResult { ok: true, message: msg, status })
}
