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
    pub nvidia_gpu_name: Option<String>,
    pub nvidia_driver_version: Option<String>,
    pub nvidia_smooth_motion_supported: bool,
    pub nvidia_smooth_motion_enabled: bool,
    pub nvidia_smooth_motion_reason: Option<String>,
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
    let nv_sm = nvapi_smooth_motion::query_status(game_exe_path.as_deref());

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
        nvidia_gpu_name: nv_sm.gpu_name,
        nvidia_driver_version: nv_sm.driver_version,
        nvidia_smooth_motion_supported: nv_sm.supported,
        nvidia_smooth_motion_enabled: nv_sm.enabled,
        nvidia_smooth_motion_reason: nv_sm.reason,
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
        "smooth_motion_on" => nvapi_smooth_motion::set_enabled(true, exe),
        "smooth_motion_off" => nvapi_smooth_motion::set_enabled(false, exe),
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

mod nvapi_smooth_motion {
    use std::path::Path;

    #[derive(Clone, Debug, Default)]
    pub struct SmoothMotionStatus {
        pub gpu_name: Option<String>,
        pub driver_version: Option<String>,
        pub supported: bool,
        pub enabled: bool,
        pub reason: Option<String>,
    }

    #[cfg(not(windows))]
    pub fn query_status(_exe: Option<&str>) -> SmoothMotionStatus {
        SmoothMotionStatus {
            reason: Some("仅支持 Windows 平台 NVIDIA 显卡".into()),
            ..Default::default()
        }
    }

    #[cfg(not(windows))]
    pub fn set_enabled(_enable: bool, _exe: Option<&str>) -> Result<String, String> {
        Err("仅支持 Windows 平台 NVIDIA 显卡".into())
    }

    #[cfg(windows)]
    mod win {
        use super::{Path, SmoothMotionStatus};
        use crate::perf_optimizer::hidden_cmd;
        use std::ffi::c_void;

        const NVAPI_UNICODE_STRING_MAX: usize = 2048;
        const NVAPI_BINARY_DATA_MAX: usize = 4096;
        const DRS_ID_SMOOTH_MOTION_ENABLE: u32 = 0xB0D3_84C0;
        const DRS_ID_SMOOTH_MOTION_APIS: u32 = 0xB0CC_0875;

        const FN_INITIALIZE: u32 = 0x0150_E828;
        const FN_SYS_GET_DRIVER_VER: u32 = 0x2926_AAAD;
        const FN_DRS_CREATE_SESSION: u32 = 0x0694_D52E;
        const FN_DRS_DESTROY_SESSION: u32 = 0xDAD9_CFF8;
        const FN_DRS_LOAD_SETTINGS: u32 = 0x375D_BD6B;
        const FN_DRS_SAVE_SETTINGS: u32 = 0xFCBC_7E14;
        const FN_DRS_FIND_APP_BY_NAME: u32 = 0xEEE5_66B2;
        const FN_DRS_FIND_PROFILE_BY_NAME: u32 = 0x7E4A_9A0B;
        const FN_DRS_CREATE_PROFILE: u32 = 0xCC17_6068;
        const FN_DRS_CREATE_APPLICATION: u32 = 0x4347_A9DE;
        const FN_DRS_GET_SETTING_EX: u32 = 0xEA99_498D;
        const FN_DRS_GET_SETTING: u32 = 0x73BF_8338;
        const FN_DRS_SET_SETTING_EX: u32 = 0x8A2C_F5F5;
        const FN_DRS_SET_SETTING: u32 = 0x577D_D202;
        const FN_DRS_DELETE_SETTING_EX: u32 = 0xD20D_29DF;
        const FN_DRS_DELETE_SETTING: u32 = 0xE4A2_6362;

        #[link(name = "kernel32")]
        extern "system" {
            fn LoadLibraryA(lp_lib_file_name: *const u8) -> *mut c_void;
            fn GetProcAddress(h_module: *mut c_void, lp_proc_name: *const u8) -> *mut c_void;
            fn FreeLibrary(h_lib_module: *mut c_void) -> i32;
        }

        #[repr(C)]
        #[derive(Copy, Clone)]
        struct NvDrsBinarySetting {
            value_length: u32,
            value_data: [u8; NVAPI_BINARY_DATA_MAX],
        }

        #[repr(C)]
        #[derive(Copy, Clone)]
        union NvDrsSettingUnion {
            u32_value: u32,
            binary_value: NvDrsBinarySetting,
            wsz_value: [u16; NVAPI_UNICODE_STRING_MAX],
        }

        #[repr(C)]
        struct NvDrsSetting {
            version: u32,
            setting_name: [u16; NVAPI_UNICODE_STRING_MAX],
            setting_id: u32,
            setting_type: u32,
            setting_location: u32,
            is_current_predefined: u32,
            is_predefined_valid: u32,
            predefined: NvDrsSettingUnion,
            current: NvDrsSettingUnion,
        }

        #[repr(C)]
        struct NvDrsApplicationV1 {
            version: u32,
            is_predefined: u32,
            app_name: [u16; NVAPI_UNICODE_STRING_MAX],
            user_friendly_name: [u16; NVAPI_UNICODE_STRING_MAX],
            launcher: [u16; NVAPI_UNICODE_STRING_MAX],
        }

        #[repr(C)]
        struct NvDrsProfile {
            version: u32,
            profile_name: [u16; NVAPI_UNICODE_STRING_MAX],
            gpu_support: u32,
            is_predefined: u32,
            num_of_apps: u32,
            num_of_settings: u32,
        }

        type QueryInterfaceFn = unsafe extern "C" fn(u32) -> *mut c_void;
        type InitFn = unsafe extern "C" fn() -> i32;
        type DriverVerFn = unsafe extern "C" fn(*mut u32, *mut u8) -> i32;
        type CreateSessionFn = unsafe extern "C" fn(*mut *mut c_void) -> i32;
        type SessionFn = unsafe extern "C" fn(*mut c_void) -> i32;
        type FindAppFn = unsafe extern "C" fn(*mut c_void, *const u16, *mut *mut c_void, *mut NvDrsApplicationV1) -> i32;
        type FindProfileFn = unsafe extern "C" fn(*mut c_void, *const u16, *mut *mut c_void) -> i32;
        type CreateProfileFn = unsafe extern "C" fn(*mut c_void, *mut NvDrsProfile, *mut *mut c_void) -> i32;
        type CreateAppFn = unsafe extern "C" fn(*mut c_void, *mut c_void, *mut NvDrsApplicationV1) -> i32;
        type GetSettingExFn = unsafe extern "C" fn(*mut c_void, *mut c_void, u32, *mut NvDrsSetting, *mut u32) -> i32;
        type SetSettingExFn = unsafe extern "C" fn(*mut c_void, *mut c_void, *mut NvDrsSetting, u32, u32) -> i32;
        type DeleteSettingFn = unsafe extern "C" fn(*mut c_void, *mut c_void, u32) -> i32;

        struct NvApi {
            module: *mut c_void,
            get_driver_ver: DriverVerFn,
            create_session: CreateSessionFn,
            destroy_session: SessionFn,
            load_settings: SessionFn,
            save_settings: SessionFn,
            find_app: FindAppFn,
            find_profile: FindProfileFn,
            create_profile: CreateProfileFn,
            create_app: CreateAppFn,
            get_setting: GetSettingExFn,
            set_setting: SetSettingExFn,
            delete_setting: DeleteSettingFn,
        }

        impl Drop for NvApi {
            fn drop(&mut self) {
                if !self.module.is_null() {
                    unsafe {
                        FreeLibrary(self.module);
                    }
                }
            }
        }

        impl NvApi {
            fn load() -> Result<Self, String> {
                unsafe {
                    let module = LoadLibraryA(b"nvapi64.dll\0".as_ptr());
                    if module.is_null() {
                        return Err("未检测到 nvapi64.dll（请确认已安装 NVIDIA 显卡驱动）".into());
                    }
                    let qi_ptr = GetProcAddress(module, b"nvapi_QueryInterface\0".as_ptr());
                    if qi_ptr.is_null() {
                        FreeLibrary(module);
                        return Err("nvapi64.dll 缺少 nvapi_QueryInterface".into());
                    }
                    let qi: QueryInterfaceFn = std::mem::transmute(qi_ptr);
                    let resolve = |id: u32, fallback: Option<u32>| -> Result<*mut c_void, String> {
                        let p = qi(id);
                        if !p.is_null() {
                            return Ok(p);
                        }
                        if let Some(fb) = fallback {
                            let p2 = qi(fb);
                            if !p2.is_null() {
                                return Ok(p2);
                            }
                        }
                        Err(format!("NVAPI 接口 0x{:08X} 不可用", id))
                    };
                    let init_fn: InitFn = match resolve(FN_INITIALIZE, None) {
                        Ok(p) => std::mem::transmute(p),
                        Err(e) => {
                            FreeLibrary(module);
                            return Err(e);
                        }
                    };
                    let st = init_fn();
                    if st != 0 {
                        FreeLibrary(module);
                        return Err(format!("NvAPI_Initialize 失败 ({})", st));
                    }
                    let build = || -> Result<Self, String> {
                        Ok(Self {
                            module,
                            get_driver_ver: std::mem::transmute(resolve(FN_SYS_GET_DRIVER_VER, None)?),
                            create_session: std::mem::transmute(resolve(FN_DRS_CREATE_SESSION, None)?),
                            destroy_session: std::mem::transmute(resolve(FN_DRS_DESTROY_SESSION, None)?),
                            load_settings: std::mem::transmute(resolve(FN_DRS_LOAD_SETTINGS, None)?),
                            save_settings: std::mem::transmute(resolve(FN_DRS_SAVE_SETTINGS, None)?),
                            find_app: std::mem::transmute(resolve(FN_DRS_FIND_APP_BY_NAME, None)?),
                            find_profile: std::mem::transmute(resolve(FN_DRS_FIND_PROFILE_BY_NAME, None)?),
                            create_profile: std::mem::transmute(resolve(FN_DRS_CREATE_PROFILE, None)?),
                            create_app: std::mem::transmute(resolve(FN_DRS_CREATE_APPLICATION, None)?),
                            get_setting: std::mem::transmute(resolve(FN_DRS_GET_SETTING_EX, Some(FN_DRS_GET_SETTING))?),
                            set_setting: std::mem::transmute(resolve(FN_DRS_SET_SETTING_EX, Some(FN_DRS_SET_SETTING))?),
                            delete_setting: std::mem::transmute(resolve(FN_DRS_DELETE_SETTING_EX, Some(FN_DRS_DELETE_SETTING))?),
                        })
                    };
                    match build() {
                        Ok(api) => Ok(api),
                        Err(e) => {
                            FreeLibrary(module);
                            Err(e)
                        }
                    }
                }
            }

            fn driver_version(&self) -> (u32, Option<String>) {
                let mut ver: u32 = 0;
                let mut branch = [0u8; 64];
                let st = unsafe { (self.get_driver_ver)(&mut ver, branch.as_mut_ptr()) };
                if st == 0 && ver > 0 {
                    (ver, Some(format!("{}.{:02}", ver / 100, ver % 100)))
                } else {
                    (0, None)
                }
            }
        }

        fn to_wide_fixed(text: &str) -> [u16; NVAPI_UNICODE_STRING_MAX] {
            let mut buf = [0u16; NVAPI_UNICODE_STRING_MAX];
            for (i, ch) in text.encode_utf16().take(NVAPI_UNICODE_STRING_MAX - 1).enumerate() {
                buf[i] = ch;
            }
            buf
        }

        fn detect_nvidia_gpu_name() -> Option<String> {
            let script = "(Get-CimInstance Win32_VideoController | Where-Object { $_.Name -match 'NVIDIA' } | Select-Object -First 1 -ExpandProperty Name)";
            let out = hidden_cmd("powershell")
                .args(["-NoProfile", "-Command", script])
                .output()
                .ok()?;
            if !out.status.success() {
                return None;
            }
            let s = String::from_utf8_lossy(&out.stdout).trim().to_string();
            if s.is_empty() { None } else { Some(s) }
        }

        fn parse_rtx_series(gpu_name: &str) -> Option<u32> {
            let upper = gpu_name.to_uppercase();
            let pos = upper.find("RTX")?;
            let digits: String = upper[pos + 3..]
                .chars()
                .skip_while(|c| !c.is_ascii_digit())
                .take_while(|c| c.is_ascii_digit())
                .collect();
            if digits.len() >= 4 {
                digits[..4].parse::<u32>().ok()
            } else {
                None
            }
        }

        fn evaluate_support(gpu_name: Option<&str>, drv_num: u32) -> (bool, Option<String>) {
            let Some(name) = gpu_name else {
                return (false, Some("未检测到 NVIDIA 独立显卡".into()));
            };
            let Some(model) = parse_rtx_series(name) else {
                return (false, Some(format!("{} 不支持 Smooth Motion（需 RTX 40/50 系）", name)));
            };
            if model < 4000 {
                return (false, Some(format!("{} 不支持 Smooth Motion（需 RTX 40/50 系）", name)));
            }
            let min_drv = if model >= 5000 { 57186 } else { 58000 };
            if drv_num > 0 && drv_num < min_drv {
                let need = if model >= 5000 { "571.86+" } else { "580.00+" };
                return (
                    false,
                    Some(format!(
                        "驱动版本过低（当前 {}.{:02}，需 {}）",
                        drv_num / 100,
                        drv_num % 100,
                        need
                    )),
                );
            }
            (true, None)
        }

        fn candidate_exe_names(exe_path: Option<&str>) -> Vec<String> {
            let mut names = Vec::new();
            if let Some(p) = exe_path {
                if let Some(base) = Path::new(p).file_name().and_then(|s| s.to_str()) {
                    let b = base.trim();
                    if !b.is_empty() {
                        names.push(b.to_string());
                    }
                }
            }
            for def in [
                "AzurPromilia.exe",
                "AzurPromilia_Win64.exe",
                "AzurPromilia-Win64-Shipping.exe",
            ] {
                if !names.iter().any(|x| x.eq_ignore_ascii_case(def)) {
                    names.push(def.to_string());
                }
            }
            names
        }

        unsafe fn find_or_create_profile(
            nv: &NvApi,
            h_session: *mut c_void,
            exe_path: Option<&str>,
            create: bool,
        ) -> Result<(Option<*mut c_void>, String), String> {
            let names = candidate_exe_names(exe_path);
            let app_ver = (std::mem::size_of::<NvDrsApplicationV1>() as u32) | (1 << 16);
            for exe_name in &names {
                let mut h_prof: *mut c_void = std::ptr::null_mut();
                let mut app: Box<NvDrsApplicationV1> = Box::new(std::mem::zeroed());
                app.version = app_ver;
                let wide = to_wide_fixed(exe_name);
                if (nv.find_app)(h_session, wide.as_ptr(), &mut h_prof, &mut *app) == 0 && !h_prof.is_null() {
                    return Ok((Some(h_prof), exe_name.clone()));
                }
            }
            if !create {
                return Ok((None, names[0].clone()));
            }
            let mut h_prof: *mut c_void = std::ptr::null_mut();
            let prof_name_wide = to_wide_fixed("Azur Promilia");
            if (nv.find_profile)(h_session, prof_name_wide.as_ptr(), &mut h_prof) != 0 || h_prof.is_null() {
                let mut prof: Box<NvDrsProfile> = Box::new(std::mem::zeroed());
                prof.version = (std::mem::size_of::<NvDrsProfile>() as u32) | (1 << 16);
                prof.profile_name = prof_name_wide;
                let st = (nv.create_profile)(h_session, &mut *prof, &mut h_prof);
                if st != 0 || h_prof.is_null() {
                    return Err(format!("创建 NVIDIA 游戏配置文件失败 (NVAPI={})", st));
                }
            }
            let target_exe = names[0].clone();
            let mut app: Box<NvDrsApplicationV1> = Box::new(std::mem::zeroed());
            app.version = app_ver;
            app.is_predefined = 0;
            app.app_name = to_wide_fixed(&target_exe);
            app.user_friendly_name = to_wide_fixed("蓝色星原：旅谣");
            let st = (nv.create_app)(h_session, h_prof, &mut *app);
            if st != 0 && st != -166 {
                return Err(format!("绑定 {} 到 NVIDIA 配置文件失败 (NVAPI={})", target_exe, st));
            }
            Ok((Some(h_prof), target_exe))
        }

        unsafe fn read_u32(nv: &NvApi, h_session: *mut c_void, h_prof: *mut c_void, setting_id: u32) -> Option<u32> {
            let mut setting: Box<NvDrsSetting> = Box::new(std::mem::zeroed());
            setting.version = (std::mem::size_of::<NvDrsSetting>() as u32) | (1 << 16);
            let mut x: u32 = 0;
            if (nv.get_setting)(h_session, h_prof, setting_id, &mut *setting, &mut x) == 0 {
                Some(setting.current.u32_value)
            } else {
                None
            }
        }

        unsafe fn write_u32(
            nv: &NvApi,
            h_session: *mut c_void,
            h_prof: *mut c_void,
            setting_id: u32,
            value: u32,
        ) -> Result<(), String> {
            let mut setting: Box<NvDrsSetting> = Box::new(std::mem::zeroed());
            setting.version = (std::mem::size_of::<NvDrsSetting>() as u32) | (1 << 16);
            setting.setting_id = setting_id;
            setting.setting_type = 0; // NVDRS_DWORD_TYPE
            setting.setting_location = 0;
            setting.is_current_predefined = 0;
            setting.current.u32_value = value;
            let st = (nv.set_setting)(h_session, h_prof, &mut *setting, 0, 0);
            if st != 0 {
                return Err(format!("写入 NVIDIA AI 插帧配置失败 (NVAPI={})", st));
            }
            Ok(())
        }

        pub fn query_status(exe_path: Option<&str>) -> SmoothMotionStatus {
            let gpu_name = detect_nvidia_gpu_name();
            let nv = match NvApi::load() {
                Ok(api) => api,
                Err(err) => {
                    return SmoothMotionStatus {
                        gpu_name: gpu_name.clone(),
                        driver_version: None,
                        supported: false,
                        enabled: false,
                        reason: Some(if gpu_name.is_some() { err } else { "未检测到 NVIDIA 独立显卡".into() }),
                    };
                }
            };
            let (drv_num, drv_str) = nv.driver_version();
            let (supported, reason) = evaluate_support(gpu_name.as_deref(), drv_num);
            let mut enabled = false;
            unsafe {
                let mut h_session: *mut c_void = std::ptr::null_mut();
                if (nv.create_session)(&mut h_session) == 0 && !h_session.is_null() {
                    if (nv.load_settings)(h_session) == 0 {
                        if let Ok((Some(h_prof), _)) = find_or_create_profile(&nv, h_session, exe_path, false) {
                            enabled = read_u32(&nv, h_session, h_prof, DRS_ID_SMOOTH_MOTION_ENABLE) == Some(1);
                        }
                    }
                    (nv.destroy_session)(h_session);
                }
            }
            SmoothMotionStatus {
                gpu_name,
                driver_version: drv_str,
                supported,
                enabled,
                reason,
            }
        }

        pub fn set_enabled(enable: bool, exe_path: Option<&str>) -> Result<String, String> {
            let gpu_name = detect_nvidia_gpu_name();
            let nv = NvApi::load()?;
            let (drv_num, drv_str) = nv.driver_version();
            let (supported, reason) = evaluate_support(gpu_name.as_deref(), drv_num);
            if enable && !supported {
                return Err(reason.unwrap_or_else(|| "当前显卡或驱动不支持 NVIDIA Smooth Motion AI 插帧".into()));
            }
            let matched_app = unsafe {
                let mut h_session: *mut c_void = std::ptr::null_mut();
                let st = (nv.create_session)(&mut h_session);
                if st != 0 || h_session.is_null() {
                    return Err(format!("无法打开 NVIDIA 驱动配置会话 (NVAPI={})", st));
                }
                let res = (|| -> Result<String, String> {
                    let st_load = (nv.load_settings)(h_session);
                    if st_load != 0 {
                        return Err(format!("无法读取 NVIDIA 驱动配置 (NVAPI={})", st_load));
                    }
                    let (h_prof_opt, app_name) = find_or_create_profile(&nv, h_session, exe_path, enable)?;
                    if enable {
                        let h_prof = h_prof_opt.ok_or_else(|| "无法获取游戏 NVIDIA 配置文件".to_string())?;
                        write_u32(&nv, h_session, h_prof, DRS_ID_SMOOTH_MOTION_ENABLE, 1)?;
                        // Leaving 0xB0CC0875 unset allows all APIs (DX12+DX11+Vulkan); clear any blacklist.
                        let _ = (nv.delete_setting)(h_session, h_prof, DRS_ID_SMOOTH_MOTION_APIS);
                    } else if let Some(h_prof) = h_prof_opt {
                        let del_st = (nv.delete_setting)(h_session, h_prof, DRS_ID_SMOOTH_MOTION_ENABLE);
                        if del_st != 0 && del_st != -160 {
                            write_u32(&nv, h_session, h_prof, DRS_ID_SMOOTH_MOTION_ENABLE, 0)?;
                        }
                        let _ = (nv.delete_setting)(h_session, h_prof, DRS_ID_SMOOTH_MOTION_APIS);
                    }
                    let st_save = (nv.save_settings)(h_session);
                    if st_save != 0 {
                        return Err(format!("保存 NVIDIA 驱动配置失败 (NVAPI={})，请确认已以管理员权限运行 APtools", st_save));
                    }
                    Ok(app_name)
                })();
                (nv.destroy_session)(h_session);
                res?
            };
            let after = query_status(exe_path);
            if enable && !after.enabled {
                return Err("写入 NVIDIA AI 插帧后复核未生效，请检查驱动或 NVIDIA App 设置".into());
            }
            if enable {
                let drv_tag = drv_str.as_deref().unwrap_or("已就绪");
                Ok(format!(
                    "已为 {} 开启英伟达 AI 插帧（Smooth Motion · 驱动 {}），重启游戏生效",
                    matched_app, drv_tag
                ))
            } else {
                Ok(format!(
                    "已关闭 {} 的英伟达 AI 插帧（恢复驱动默认，重启游戏生效）",
                    matched_app
                ))
            }
        }
    }

    #[cfg(windows)]
    pub use win::{query_status, set_enabled};
}
