use crate::models::{GameLauncherOption, GameWindowInfo, WindowStatusSnapshot};

#[derive(Debug, Clone, Copy)]
pub struct MonitorWorkRect {
    pub left: i32,
    pub top: i32,
    pub width: i32,
    pub height: i32,
}

#[cfg(windows)]
mod imp {
    use std::collections::HashSet;
    use std::ffi::OsString;
    use std::os::windows::ffi::{OsStrExt, OsStringExt};
    use std::path::{Path, PathBuf};

    use windows::core::{PCWSTR, PWSTR};
    use windows::Win32::Foundation::{BOOL, CloseHandle, HWND, LPARAM, POINT, RECT};
    use windows::Win32::Graphics::Dwm::{
        DwmSetWindowAttribute, DWMWA_USE_IMMERSIVE_DARK_MODE, DWMWA_WINDOW_CORNER_PREFERENCE,
        DWMWCP_ROUND,
    };
    use windows::Win32::Graphics::Gdi::{
        ClientToScreen, GetMonitorInfoW, MonitorFromWindow, MONITORINFO,
        MONITOR_DEFAULTTONEAREST, MONITOR_DEFAULTTOPRIMARY,
    };
    use windows::Win32::System::Registry::{
        RegCloseKey, RegEnumKeyExW, RegOpenKeyExW, RegQueryValueExW, HKEY, HKEY_CURRENT_USER,
        HKEY_LOCAL_MACHINE, KEY_READ, REG_SZ,
    };
    use windows::Win32::System::Threading::{
        CreateProcessW, OpenProcess, QueryFullProcessImageNameW, CREATE_BREAKAWAY_FROM_JOB,
        CREATE_NEW_PROCESS_GROUP, PROCESS_INFORMATION, PROCESS_NAME_WIN32,
        PROCESS_QUERY_LIMITED_INFORMATION, STARTUPINFOW,
    };
    use windows::Win32::UI::Shell::ShellExecuteW;
    use windows::Win32::UI::WindowsAndMessaging::{
        EnumWindows, GetClientRect, GetSystemMetrics, GetWindowLongW, GetWindowRect,
        GetWindowTextLengthW, GetWindowTextW, GetWindowThreadProcessId, IsIconic, IsWindow,
        IsWindowVisible, SetForegroundWindow, SetLayeredWindowAttributes, SetWindowLongW,
        SetWindowPos, ShowWindow, GWL_EXSTYLE, HWND_TOPMOST, LWA_ALPHA, SM_CXSCREEN,
        SM_CYSCREEN, SWP_NOACTIVATE, SWP_SHOWWINDOW, SW_RESTORE, SW_SHOWNORMAL, WS_EX_LAYERED,
        WS_EX_NOACTIVATE, WS_EX_TOOLWINDOW, WS_EX_TOPMOST, WS_EX_TRANSPARENT,
    };

    use super::{GameLauncherOption, GameWindowInfo, MonitorWorkRect, WindowStatusSnapshot};

    pub(crate) fn is_cloud_game_window(title: &str, process_name: &str) -> bool {
        let t = title.trim().to_lowercase();
        let p = process_name.trim().to_lowercase();
        if t.is_empty() {
            return false;
        }
        let excluded_self = [
            "aptools",
            "azprtools",
            "azpr-tools",
            "crashhandler",
            "crashreport",
            "updater",
            "uninstall",
            "installer",
        ];
        if excluded_self.iter().any(|k| t.contains(k) || p.contains(k)) {
            return false;
        }

        // Known cloud-gaming clients (NetEase Cloud Game, Tencent START, Migu, SuiLeYou, CaiJi, JingYun, ShunWang, etc.)
        const CLOUD_PROCESS_HINTS: &[&str] = &[
            "neteasecloudgame",
            "cg_client",
            "cloudgame",
            "start.exe",
            "startcloud",
            "migugame",
            "suileyoo",
            "caiji",
            "jingyun",
            "shunwang",
            "haimacloud",
            "gloud",
            "yunyou",
        ];
        if CLOUD_PROCESS_HINTS.iter().any(|k| p.contains(k)) {
            return true;
        }

        const CLOUD_TITLE_HINTS: &[&str] = &[
            "网易云游戏",
            "腾讯start",
            "start云游戏",
            "咪咕快游",
            "随乐游",
            "菜鸡云游戏",
            "鲸云漫游",
            "顺网云玩",
            "云·蓝色星原",
            "云蓝色星原",
            "cg.163.com",
        ];
        if CLOUD_TITLE_HINTS.iter().any(|k| t.contains(k)) {
            return true;
        }

        // Browser tab / webview running Azur Promilia cloud gaming
        const BROWSER_EXES: &[&str] = &[
            "chrome.exe",
            "msedge.exe",
            "firefox.exe",
            "brave.exe",
            "opera.exe",
            "vivaldi.exe",
            "qqbrowser.exe",
            "360se.exe",
            "360chrome.exe",
            "sogouexplorer.exe",
            "quark.exe",
        ];
        if BROWSER_EXES.contains(&p.as_str())
            && (t.contains("蓝色星原") || t.contains("azur promilia") || t.contains("azurpromilia"))
        {
            return true;
        }

        false
    }

    pub(crate) fn is_bindable_generic_window(title: &str, process_name: &str) -> bool {
        let t = title.trim().to_lowercase();
        let p = process_name.trim().to_lowercase();
        if t.is_empty() {
            return false;
        }
        const SYSTEM_EXCLUDED: &[&str] = &[
            "aptools.exe",
            "azpr-tools.exe",
            "explorer.exe",
            "taskmgr.exe",
            "applicationframehost.exe",
            "textinputhost.exe",
            "searchhost.exe",
            "shellexperiencehost.exe",
            "startmenuexperiencehost.exe",
            "lockapp.exe",
        ];
        if SYSTEM_EXCLUDED.contains(&p.as_str()) {
            return false;
        }
        !t.contains("aptools") && !t.contains("azprtools")
    }

    pub(crate) fn is_likely_game_window(title: &str, process_name: &str) -> bool {
        let t = title.trim().to_lowercase();
        let p = process_name.trim().to_lowercase();

        // Never list browsers, file managers, editors, terminals, chat/media apps, launchers, or helpers
        const EXCLUDED_EXES: &[&str] = &[
            "chrome.exe",
            "msedge.exe",
            "firefox.exe",
            "brave.exe",
            "opera.exe",
            "vivaldi.exe",
            "qqbrowser.exe",
            "360se.exe",
            "360chrome.exe",
            "sogouexplorer.exe",
            "quark.exe",
            "explorer.exe",
            "cmd.exe",
            "powershell.exe",
            "pwsh.exe",
            "windowsterminal.exe",
            "conhost.exe",
            "taskmgr.exe",
            "applicationframehost.exe",
            "code.exe",
            "cursor.exe",
            "antigravity.exe",
            "devenv.exe",
            "notepad.exe",
            "notepad++.exe",
            "python.exe",
            "pythonw.exe",
            "aptools.exe",
            "azpr-tools.exe",
            "qq.exe",
            "wechat.exe",
            "weixin.exe",
            "discord.exe",
            "telegram.exe",
            "dingtalk.exe",
            "feishu.exe",
            "obs64.exe",
            "obs32.exe",
            "potplayermini64.exe",
            "vlc.exe",
            "bilibili.exe",
            "douyin.exe",
            "wps.exe",
            "winword.exe",
            "excel.exe",
        ];
        if EXCLUDED_EXES.contains(&p.as_str()) {
            return false;
        }

        let excluded_keywords = [
            "helper",
            "crashhandler",
            "crashreport",
            "sdk_browser",
            "webview",
            "launcher",
            "updater",
            "uninstall",
            "setup",
            "installer",
            "aptools",
            "azprtools",
        ];
        if excluded_keywords.iter().any(|k| t.contains(k) || p.contains(k)) {
            return false;
        }

        // Primary match: actual Azur Promilia game executable
        if p.contains("azurpromilia") || p.contains("promilia") {
            return true;
        }

        // Fallback match: exact/short game window title (avoids web pages / folders / long titles)
        matches!(
            t.as_str(),
            "蓝色星原：旅谣" | "蓝色星原:旅谣" | "蓝色星原" | "藍色星原" | "アズールプロミリア" | "azur promilia" | "azurpromilia"
        )
    }

    fn process_path(pid: u32) -> Option<PathBuf> {
        unsafe {
            let handle = match OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, false, pid) {
                Ok(h) => h,
                Err(_) => return None,
            };
            let mut buf = [0u16; 512];
            let mut size = buf.len() as u32;
            let ok = QueryFullProcessImageNameW(
                handle,
                PROCESS_NAME_WIN32,
                PWSTR(buf.as_mut_ptr()),
                &mut size,
            )
            .is_ok();
            let _ = CloseHandle(handle);
            if !ok || size == 0 {
                return None;
            }
            Some(PathBuf::from(OsString::from_wide(&buf[..size as usize])))
        }
    }

    fn read_process_name(pid: u32) -> String {
        process_path(pid)
            .and_then(|p| p.file_name().map(|n| n.to_string_lossy().into_owned()))
            .unwrap_or_else(|| format!("pid-{pid}"))
    }

    fn read_window_title(hwnd: HWND) -> String {
        unsafe {
            let len = GetWindowTextLengthW(hwnd);
            if len <= 0 {
                return String::new();
            }
            let mut buf = vec![0u16; (len + 1) as usize];
            let copied = GetWindowTextW(hwnd, &mut buf);
            if copied <= 0 {
                return String::new();
            }
            OsString::from_wide(&buf[..copied as usize])
                .to_string_lossy()
                .trim()
                .to_string()
        }
    }

    fn read_client_size(hwnd: HWND) -> (i32, i32) {
        unsafe {
            let mut rect = RECT::default();
            if GetClientRect(hwnd, &mut rect).is_ok() {
                (rect.right - rect.left, rect.bottom - rect.top)
            } else {
                (0, 0)
            }
        }
    }

    struct EnumContext {
        list: Vec<GameWindowInfo>,
        include_all: bool,
    }

    unsafe extern "system" fn enum_callback(hwnd: HWND, lparam: LPARAM) -> BOOL {
        if !IsWindowVisible(hwnd).as_bool() {
            return BOOL(1);
        }
        let title = read_window_title(hwnd);
        if title.is_empty() || title == "APtools" || title == "AzPrTools" || title == "Program Manager" {
            return BOOL(1);
        }
        let is_minimized = IsIconic(hwnd).as_bool();
        let (width, height) = read_client_size(hwnd);
        if !is_minimized && (width < 200 || height < 150) {
            return BOOL(1);
        }

        let mut pid: u32 = 0;
        GetWindowThreadProcessId(hwnd, Some(&mut pid));
        if pid == std::process::id() {
            return BOOL(1);
        }
        // Skip invisible/floating tool windows (HUDs, splashes, overlays)
        let ex_style = GetWindowLongW(hwnd, GWL_EXSTYLE) as u32;
        if (ex_style & WS_EX_TOOLWINDOW.0) != 0 {
            return BOOL(1);
        }
        let process_name = read_process_name(pid);
        let ctx = &mut *(lparam.0 as *mut EnumContext);
        let is_native = is_likely_game_window(&title, &process_name);
        let is_cloud = !is_native && is_cloud_game_window(&title, &process_name);
        if !is_native && !is_cloud {
            if !ctx.include_all
                || (!is_minimized && (width < 320 || height < 200))
                || !is_bindable_generic_window(&title, &process_name)
            {
                return BOOL(1);
            }
        }

        ctx.list.push(GameWindowInfo {
            hwnd: hwnd.0 as isize,
            title,
            process_name,
            pid,
            width,
            height,
            is_minimized,
            is_recommended: is_native,
        });
        BOOL(1)
    }

    pub fn list_windows_with_options(include_all: bool) -> Vec<GameWindowInfo> {
        let mut ctx = EnumContext {
            list: Vec::new(),
            include_all,
        };
        unsafe {
            let ptr = &mut ctx as *mut EnumContext;
            let _ = EnumWindows(Some(enum_callback), LPARAM(ptr as isize));
        }
        ctx.list.sort_by(|a, b| {
            let a_cloud = !a.is_recommended && is_cloud_game_window(&a.title, &a.process_name);
            let b_cloud = !b.is_recommended && is_cloud_game_window(&b.title, &b.process_name);
            b.is_recommended
                .cmp(&a.is_recommended)
                .then_with(|| b_cloud.cmp(&a_cloud))
                .then_with(|| a.title.to_lowercase().cmp(&b.title.to_lowercase()))
        });
        ctx.list
    }

    pub fn list_windows() -> Vec<GameWindowInfo> {
        list_windows_with_options(false)
    }

    pub fn inspect_window(hwnd_raw: isize) -> WindowStatusSnapshot {
        let hwnd = HWND(hwnd_raw as *mut std::ffi::c_void);
        unsafe {
            if !IsWindow(hwnd).as_bool() {
                return WindowStatusSnapshot {
                    bound: false,
                    hwnd: None,
                    title: None,
                    process_name: None,
                    width: 0,
                    height: 0,
                    is_alive: false,
                    is_minimized: false,
                };
            }
            let title = read_window_title(hwnd);
            let mut pid: u32 = 0;
            GetWindowThreadProcessId(hwnd, Some(&mut pid));
            let process_name = read_process_name(pid);
            let (width, height) = read_client_size(hwnd);
            let is_minimized = IsIconic(hwnd).as_bool();
            WindowStatusSnapshot {
                bound: true,
                hwnd: Some(hwnd_raw),
                title: Some(title),
                process_name: Some(process_name),
                width,
                height,
                is_alive: true,
                is_minimized,
            }
        }
    }

    pub fn apply_window_chrome(hwnd_raw: isize, dark: bool) {
        if hwnd_raw == 0 {
            return;
        }
        let hwnd = HWND(hwnd_raw as *mut std::ffi::c_void);
        unsafe {
            let dark_val: i32 = if dark { 1 } else { 0 };
            let _ = DwmSetWindowAttribute(
                hwnd,
                DWMWA_USE_IMMERSIVE_DARK_MODE,
                &dark_val as *const i32 as *const std::ffi::c_void,
                std::mem::size_of::<i32>() as u32,
            );
            let corner = DWMWCP_ROUND.0;
            let _ = DwmSetWindowAttribute(
                hwnd,
                DWMWA_WINDOW_CORNER_PREFERENCE,
                &corner as *const i32 as *const std::ffi::c_void,
                std::mem::size_of::<i32>() as u32,
            );
        }
    }

    pub fn apply_window_opacity(hwnd_raw: isize, opacity: f64) -> Result<(), String> {
        let clamped = opacity.clamp(0.35, 1.0);
        let hwnd = HWND(hwnd_raw as *mut std::ffi::c_void);
        unsafe {
            let ex_style = GetWindowLongW(hwnd, GWL_EXSTYLE);
            if clamped >= 0.995 {
                if (ex_style & WS_EX_LAYERED.0 as i32) != 0 {
                    SetWindowLongW(hwnd, GWL_EXSTYLE, ex_style & !(WS_EX_LAYERED.0 as i32));
                }
                return Ok(());
            }
            let alpha = (clamped * 255.0).round() as u8;
            if (ex_style & WS_EX_LAYERED.0 as i32) == 0 {
                SetWindowLongW(hwnd, GWL_EXSTYLE, ex_style | WS_EX_LAYERED.0 as i32);
            }
            SetLayeredWindowAttributes(hwnd, windows::Win32::Foundation::COLORREF(0), alpha, LWA_ALPHA)
                .map_err(|e| format!("Failed to set window opacity: {e}"))
        }
    }

    pub fn focus_window(hwnd_raw: isize) -> Result<(), String> {
        let hwnd = HWND(hwnd_raw as *mut std::ffi::c_void);
        unsafe {
            if !IsWindow(hwnd).as_bool() {
                return Err("游戏窗口句柄已失效".to_string());
            }
            if IsIconic(hwnd).as_bool() {
                let _ = ShowWindow(hwnd, SW_RESTORE);
            }
            let _ = SetForegroundWindow(hwnd);
        }
        Ok(())
    }

    pub fn should_minimize_for_game(app_hwnd_raw: isize, game_hwnd_raw: isize) -> bool {
        if app_hwnd_raw == 0 || game_hwnd_raw == 0 {
            return true;
        }
        let app_hwnd = HWND(app_hwnd_raw as *mut std::ffi::c_void);
        let game_hwnd = HWND(game_hwnd_raw as *mut std::ffi::c_void);
        unsafe {
            if !IsWindow(app_hwnd).as_bool() || !IsWindow(game_hwnd).as_bool() {
                return true;
            }
            let app_mon = MonitorFromWindow(app_hwnd, MONITOR_DEFAULTTONEAREST);
            let game_mon = MonitorFromWindow(game_hwnd, MONITOR_DEFAULTTONEAREST);
            if !app_mon.is_invalid() && !game_mon.is_invalid() && app_mon != game_mon {
                // Dual-monitor / multi-monitor setup: APtools sits on another display.
                return false;
            }
            let mut app_rect = RECT::default();
            let mut game_rect = RECT::default();
            if GetWindowRect(app_hwnd, &mut app_rect).is_ok()
                && GetWindowRect(game_hwnd, &mut game_rect).is_ok()
            {
                let overlaps = app_rect.left < game_rect.right
                    && app_rect.right > game_rect.left
                    && app_rect.top < game_rect.bottom
                    && app_rect.bottom > game_rect.top;
                return overlaps;
            }
        }
        true
    }

    pub fn get_client_screen_rect(hwnd_raw: isize) -> Option<MonitorWorkRect> {
        if hwnd_raw == 0 {
            return None;
        }
        unsafe {
            let hwnd = HWND(hwnd_raw as *mut std::ffi::c_void);
            if !IsWindow(hwnd).as_bool() || !IsWindowVisible(hwnd).as_bool() || IsIconic(hwnd).as_bool() {
                return None;
            }
            let mut rect = RECT::default();
            if GetClientRect(hwnd, &mut rect).is_err() {
                return None;
            }
            let w = rect.right - rect.left;
            let h = rect.bottom - rect.top;
            if w < 320 || h < 180 {
                return None;
            }
            let mut pt = POINT { x: 0, y: 0 };
            if !ClientToScreen(hwnd, &mut pt).as_bool() {
                return None;
            }
            Some(MonitorWorkRect {
                left: pt.x,
                top: pt.y,
                width: w,
                height: h,
            })
        }
    }

    pub fn get_monitor_work_area(hwnd_raw: isize) -> MonitorWorkRect {
        unsafe {
            let hwnd = if hwnd_raw != 0 {
                HWND(hwnd_raw as *mut std::ffi::c_void)
            } else {
                HWND::default()
            };
            let mon = MonitorFromWindow(hwnd, MONITOR_DEFAULTTOPRIMARY);
            let mut info = MONITORINFO {
                cbSize: std::mem::size_of::<MONITORINFO>() as u32,
                ..Default::default()
            };
            if !mon.is_invalid() && GetMonitorInfoW(mon, &mut info).as_bool() {
                let r = info.rcWork;
                return MonitorWorkRect {
                    left: r.left,
                    top: r.top,
                    width: (r.right - r.left).max(640),
                    height: (r.bottom - r.top).max(400),
                };
            }
            MonitorWorkRect {
                left: 0,
                top: 0,
                width: GetSystemMetrics(SM_CXSCREEN).max(1280),
                height: GetSystemMetrics(SM_CYSCREEN).max(720),
            }
        }
    }

    pub fn make_hud_noactivate_topmost(
        hud_hwnd_raw: isize,
        x: i32,
        y: i32,
        width: i32,
        height: i32,
        interactive: bool,
    ) {
        if hud_hwnd_raw == 0 {
            return;
        }
        let hwnd = HWND(hud_hwnd_raw as *mut std::ffi::c_void);
        unsafe {
            let ex = GetWindowLongW(hwnd, GWL_EXSTYLE);
            let base_flags = (WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW | WS_EX_TOPMOST).0 as i32;
            let transparent_flag = WS_EX_TRANSPARENT.0 as i32;
            let next_ex = if interactive {
                (ex | base_flags) & !transparent_flag
            } else {
                ex | base_flags | transparent_flag
            };
            if next_ex != ex {
                SetWindowLongW(hwnd, GWL_EXSTYLE, next_ex);
            }
            let _ = SetWindowPos(
                hwnd,
                HWND_TOPMOST,
                x,
                y,
                width,
                height,
                SWP_NOACTIVATE | SWP_SHOWWINDOW,
            );
        }
    }

    fn to_wide(s: &str) -> Vec<u16> {
        std::ffi::OsStr::new(s)
            .encode_wide()
            .chain(std::iter::once(0))
            .collect()
    }

    fn read_reg_sz(root: HKEY, subkey: &str, value_name: &str) -> Option<String> {
        unsafe {
            let sub_w = to_wide(subkey);
            let mut hkey = HKEY::default();
            if RegOpenKeyExW(root, PCWSTR(sub_w.as_ptr()), 0, KEY_READ, &mut hkey).is_err() {
                return None;
            }
            let val_w = to_wide(value_name);
            let mut kind = 0u32;
            let mut buf = [0u8; 1024];
            let mut size = buf.len() as u32;
            let ok = RegQueryValueExW(
                hkey,
                PCWSTR(val_w.as_ptr()),
                None,
                Some(&mut kind as *mut u32 as _),
                Some(buf.as_mut_ptr()),
                Some(&mut size),
            )
            .is_ok();
            let _ = RegCloseKey(hkey);
            if !ok || size < 2 || kind != REG_SZ.0 {
                return None;
            }
            let u16_slice = std::slice::from_raw_parts(buf.as_ptr() as *const u16, (size as usize) / 2);
            let trimmed = u16_slice
                .iter()
                .take_while(|&&c| c != 0)
                .copied()
                .collect::<Vec<u16>>();
            let out = OsString::from_wide(&trimmed).to_string_lossy().trim().to_string();
            if out.is_empty() { None } else { Some(out) }
        }
    }

    fn enum_reg_subkeys(root: HKEY, subkey: &str) -> Vec<String> {
        let mut names = Vec::new();
        unsafe {
            let sub_w = to_wide(subkey);
            let mut hkey = HKEY::default();
            if RegOpenKeyExW(root, PCWSTR(sub_w.as_ptr()), 0, KEY_READ, &mut hkey).is_err() {
                return names;
            }
            let mut idx = 0u32;
            loop {
                let mut name_buf = [0u16; 256];
                let mut len = name_buf.len() as u32;
                let res = RegEnumKeyExW(
                    hkey,
                    idx,
                    PWSTR(name_buf.as_mut_ptr()),
                    &mut len,
                    None,
                    PWSTR::null(),
                    None,
                    None,
                );
                if res.is_err() {
                    break;
                }
                names.push(
                    OsString::from_wide(&name_buf[..len as usize])
                        .to_string_lossy()
                        .to_string(),
                );
                idx += 1;
            }
            let _ = RegCloseKey(hkey);
        }
        names
    }

    fn push_unique(
        out: &mut Vec<GameLauncherOption>,
        seen: &mut HashSet<String>,
        id: String,
        name: String,
        kind: &str,
        target: String,
        source: &str,
        exists: bool,
    ) {
        let target = target.trim().trim_matches('"');
        let target = if target.contains("://") { target.to_string() } else { target.replace('/', "\\") };
        let key = target.to_lowercase();
        if key.is_empty() || !seen.insert(key) {
            return;
        }
        out.push(GameLauncherOption {
            id,
            name,
            kind: kind.to_string(),
            target: target.trim().trim_matches('"').to_string(),
            source: source.to_string(),
            exists,
        });
    }

    fn game_name(low: &str) -> bool {
        (low.contains("蓝色星原") || low.contains("azurpromilia") || low.contains("azur promilia"))
            && !excluded_name(low)
    }

    fn excluded_name(low: &str) -> bool {
        ["卸载", "unins", "直播", "投稿", "助手", "helper", "工具", "地图", "atlas",
         "攻略", "编辑器", "redist", "sdk", "crash", "updater", "repair"]
            .iter().any(|k| low.contains(k))
    }

    fn is_direct_game_exe(path: &Path) -> bool {
        path.is_file()
            && path
                .file_name()
                .and_then(|n| n.to_str())
                .map(|n| {
                    n.eq_ignore_ascii_case("AzurPromilia.exe")
                        || n.eq_ignore_ascii_case("AzurPromiliaJP.exe")
                        || n.eq_ignore_ascii_case("AzurPromiliaTW.exe")
                })
                .unwrap_or(false)
    }

    pub fn direct_game_launch_args(target: &str) -> Option<&'static str> {
        let clean = target.trim().trim_matches('"');
        if clean.is_empty() || clean.contains("://") {
            return None;
        }
        if is_direct_game_exe(Path::new(clean)) {
            Some("-start=azurpromilia_launcher")
        } else {
            None
        }
    }

    fn resolve_direct_game_exe_from_path(path: &Path) -> Option<PathBuf> {
        if is_direct_game_exe(path) {
            return Some(path.to_path_buf());
        }
        let start_dir = if path.is_dir() {
            path.to_path_buf()
        } else {
            path.parent()?.to_path_buf()
        };
        let mut roots = vec![start_dir.clone()];
        if let Some(p1) = start_dir.parent() {
            roots.push(p1.to_path_buf());
            if let Some(p2) = p1.parent() {
                roots.push(p2.to_path_buf());
            }
        }
        for root in roots {
            for folder in [root.clone(), root.join("AzurPromilia_Game")] {
                let exe = folder.join("AzurPromilia.exe");
                if exe.is_file() && folder.join("AzurPromilia_Data").is_dir() {
                    return Some(exe);
                }
            }
        }
        None
    }

    fn probe_game_dir(dir: &Path, source: &str, out: &mut Vec<GameLauncherOption>, seen: &mut HashSet<String>) {
        let mut candidate_roots = vec![dir.to_path_buf()];
        if let Some(parent) = dir.parent() {
            if parent.join("AzurPromilia_Game").is_dir() {
                candidate_roots.push(parent.to_path_buf());
            }
        }
        for root in candidate_roots {
            for folder in [root.clone(), root.join("AzurPromilia_Game")] {
                let exe = folder.join("AzurPromilia.exe");
                if !exe.is_file() || !folder.join("AzurPromilia_Data").is_dir()
                    || !folder.join("UnityPlayer.dll").is_file() {
                    continue;
                }
                let channel = if folder.join("rail_files").is_dir() || folder.join("WeGameLauncher").is_dir() {
                    "WeGame 版"
                } else {
                    "独立安装"
                };
                let path = exe.to_string_lossy().into_owned();
                push_unique(out, seen, format!("direct:{path}"),
                    format!("蓝色星原：旅谣（{channel}客户端）"), "direct", path, source, true);
                for sibling in [folder.join("WeGameLauncher/launcher.exe"), folder.join("launcher.exe"), root.join("launcher.exe")] {
                    if sibling.is_file() {
                        let path = sibling.to_string_lossy().into_owned();
                        push_unique(out, seen, format!("launcher:{path}"),
                            format!("蓝色星原：旅谣（{channel}启动器）"), "official", path, source, true);
                    }
                }
                if let Ok(entries) = std::fs::read_dir(&root) {
                    for entry in entries.flatten() {
                        let sub = entry.path();
                        if !sub.is_dir() {
                            continue;
                        }
                        let ver_launcher = sub.join("launcher.exe");
                        if ver_launcher.is_file() {
                            let path = ver_launcher.to_string_lossy().into_owned();
                            push_unique(out, seen, format!("launcher:{path}"),
                                format!("蓝色星原：旅谣（{channel}启动器）"), "official", path, source, true);
                        }
                    }
                }
            }
        }
    }

    fn probe_local_installs(out: &mut Vec<GameLauncherOption>, seen: &mut HashSet<String>) {
        for win in list_windows() {
            if let Some(path) = process_path(win.pid) {
                if let Some(dir) = path.parent() {
                    probe_game_dir(dir, "运行中的游戏", out, seen);
                }
            }
        }
        // Check known layouts only. Avoid recursive searches and mapped network drives.
        #[link(name = "kernel32")]
        extern "system" {
            fn GetDriveTypeW(root: *const u16) -> u32;
        }
        for letter in 'A'..='Z' {
            let root = format!("{letter}:\\");
            if unsafe { GetDriveTypeW(to_wide(&root).as_ptr()) } != 3 {
                continue;
            }
            let drive = Path::new(&root);
            for relative in ["AzurPromilia", "AzurPromilia_Game", "Games/AzurPromilia",
                             "Game/AzurPromilia", "Program Files/AzurPromilia", "蓝色星原：旅谣"] {
                probe_game_dir(&drive.join(relative), "本地游戏目录", out, seen);
            }
            if let Ok(entries) = std::fs::read_dir(drive.join("WeGameApps/rail_apps")) {
                for entry in entries.flatten() {
                    if game_name(&entry.file_name().to_string_lossy().to_lowercase()) {
                        probe_game_dir(&entry.path(), "WeGame 游戏目录", out, seen);
                    }
                }
            }
        }
    }

    fn scan_shortcuts_dir(
        dir: &Path,
        depth: usize,
        out: &mut Vec<GameLauncherOption>,
        seen: &mut HashSet<String>,
    ) {
        if depth > 2 || !dir.is_dir() {
            return;
        }
        let Ok(entries) = std::fs::read_dir(dir) else {
            return;
        };
        for entry in entries.flatten() {
            let p = entry.path();
            if p.is_dir() {
                scan_shortcuts_dir(&p, depth + 1, out, seen);
                continue;
            }
            let ext = p
                .extension()
                .and_then(|s| s.to_str())
                .unwrap_or("")
                .to_lowercase();
            if ext != "lnk" && ext != "url" {
                continue;
            }
            let fname = p.file_stem().and_then(|s| s.to_str()).unwrap_or("").to_string();
            let low = fname.to_lowercase();
            if excluded_name(&low) {
                continue;
            }
            let kind = if game_name(&low) {
                "official"
            } else if matches!(low.as_str(), "bilibili" | "哔哩哔哩" | "taptap" | "wegame" | "steam" | "epic games launcher")
            {
                "platform"
            } else {
                continue;
            };
            push_unique(
                out,
                seen,
                format!("shortcut:{}", p.display()),
                fname.clone(),
                kind,
                p.to_string_lossy().to_string(),
                "桌面 / 开始菜单快捷方式",
                true,
            );
        }
    }

    pub fn detect_game_launchers(custom_path: &str) -> Vec<GameLauncherOption> {
        let mut out = Vec::new();
        let mut seen = HashSet::new();

        // 1. User-saved custom launcher path / URI
        let trimmed_custom = custom_path.trim().trim_matches('"');
        if !trimmed_custom.is_empty() {
            let is_uri = trimmed_custom.contains("://");
            let custom_p = Path::new(trimmed_custom);
            let exists = is_uri || custom_p.is_file();
            if !is_uri {
                if let Some(dir) = custom_p.parent() {
                    probe_game_dir(dir, "本地游戏目录", &mut out, &mut seen);
                }
            }
            let custom_name = if is_direct_game_exe(custom_p) {
                "蓝色星原：旅谣（自定义直启）"
            } else {
                "自定义启动器"
            };
            push_unique(
                &mut out,
                &mut seen,
                "custom".to_string(),
                custom_name.to_string(),
                "custom",
                trimmed_custom.to_string(),
                "手动配置",
                exists,
            );
        }

        // 2. Registry HKCU\Software\AzurPromilia\* (game direct exe + sibling launcher exe)
        for sub in enum_reg_subkeys(HKEY_CURRENT_USER, r"Software\AzurPromilia") {
            let full_sub = format!(r"Software\AzurPromilia\{sub}");
            let Some(install_dir) = read_reg_sz(HKEY_CURRENT_USER, &full_sub, "Path") else {
                continue;
            };
            let dir = Path::new(install_dir.trim_matches('"'));
            probe_game_dir(dir, "游戏注册表路径", &mut out, &mut seen);
            if let Some(name) = read_reg_sz(HKEY_CURRENT_USER, &full_sub, "Exe") {
                let low = name.to_lowercase();
                let exe = dir.join(&name);
                if low.ends_with(".exe") && game_name(&low) && exe.is_file() {
                    push_unique(&mut out, &mut seen, format!("registered:{sub}"),
                        "蓝色星原：旅谣（注册客户端）".into(), "direct",
                        exe.to_string_lossy().into_owned(), "游戏注册表路径", true);
                }
            }
            if let Some(parent) = dir.parent() {
                let launcher = parent.join("Launcher.exe");
                if launcher.is_file() && parent.file_name().is_some_and(|n| game_name(&n.to_string_lossy().to_lowercase())) {
                    push_unique(&mut out, &mut seen, format!("official:{sub}"),
                        "蓝色星原：旅谣（官方启动器）".into(), "official",
                        launcher.to_string_lossy().into_owned(), "游戏注册表路径", true);
                }
            }
        }
        probe_local_installs(&mut out, &mut seen);

        // 3. Uninstall registry keys across all common launchers
        for (root, base_key) in [
            (HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Uninstall"),
            (HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
            (HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
        ] {
            for sub in enum_reg_subkeys(root, base_key) {
                let full = format!(r"{base_key}\{sub}");
                let Some(dname) = read_reg_sz(root, &full, "DisplayName") else {
                    continue;
                };
                let low = dname.to_lowercase();
                if excluded_name(&low) {
                    continue;
                }
                let game = game_name(&low);
                if game {
                    if let Some(location) = read_reg_sz(root, &full, "InstallLocation") {
                        probe_game_dir(Path::new(location.trim_matches('"')), "安装位置", &mut out, &mut seen);
                    }
                    // Some channel installs only register an uninstaller. Use its directory, never the command.
                    if let Some(raw) = read_reg_sz(root, &full, "UninstallString") {
                        let path = raw.trim().trim_start_matches('"');
                        if let Some(end) = path.to_ascii_lowercase().find(".exe") {
                            if let Some(dir) = Path::new(&path[..end + 4]).parent() {
                                probe_game_dir(dir, "安装项所在目录", &mut out, &mut seen);
                            }
                        }
                    }
                } else if !["bilibili", "哔哩", "taptap", "wegame", "steam", "epic games launcher"]
                    .iter().any(|k| low.contains(k)) {
                    continue;
                }
                if let Some(icon_raw) = read_reg_sz(root, &full, "DisplayIcon") {
                    let exe_part = icon_raw.split(',').next().unwrap_or("").trim().trim_matches('"');
                    let path = Path::new(exe_part);
                    let filename = path.file_name().unwrap_or_default().to_string_lossy().to_lowercase();
                    if game {
                        if let Some(dir) = path.parent() {
                            probe_game_dir(dir, "游戏图标路径", &mut out, &mut seen);
                        }
                    }
                    if filename.ends_with(".exe") && !excluded_name(&filename) && path.is_file()
                        && (!game || filename.contains("launcher") || filename.contains("启动器")) {
                        let kind = if game { "official" } else { "platform" };
                        push_unique(
                            &mut out,
                            &mut seen,
                            format!("uninst:{sub}"),
                            dname.clone(),
                            kind,
                            exe_part.to_string(),
                            "系统已安装程序",
                            true,
                        );
                    }
                }
            }
        }

        // 4. Steam & WeGame & TapTap & Bilibili registry quick check
        if let Some(steam_exe) = read_reg_sz(HKEY_CURRENT_USER, r"Software\Valve\Steam", "SteamExe") {
            let normalized = steam_exe.replace('/', "\\");
            if Path::new(&normalized).is_file() {
                push_unique(
                    &mut out,
                    &mut seen,
                    "platform:steam".to_string(),
                    "Steam 启动器".to_string(),
                    "platform",
                    normalized,
                    "Steam 注册表",
                    true,
                );
            }
        }
        if let Some(wegame_dir) = read_reg_sz(HKEY_CURRENT_USER, r"Software\Tencent\WeGame", "Path")
            .or_else(|| read_reg_sz(HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Tencent\WeGame", "InstallPath"))
        {
            let exe = Path::new(&wegame_dir).join("wegame.exe");
            if exe.is_file() {
                push_unique(
                    &mut out,
                    &mut seen,
                    "platform:wegame".to_string(),
                    "WeGame 启动器".to_string(),
                    "platform",
                    exe.to_string_lossy().to_string(),
                    "WeGame 注册表",
                    true,
                );
            }
        }

        // 5. Desktop & Start Menu shortcuts (*.lnk / *.url)
        for env_key in ["USERPROFILE", "PUBLIC", "APPDATA", "ProgramData"] {
            if let Ok(base) = std::env::var(env_key) {
                let candidate = match env_key {
                    "USERPROFILE" | "PUBLIC" => PathBuf::from(base).join("Desktop"),
                    _ => PathBuf::from(base).join("Microsoft\\Windows\\Start Menu\\Programs"),
                };
                scan_shortcuts_dir(&candidate, 0, &mut out, &mut seen);
            }
        }

        out.sort_by_key(|item| match item.kind.as_str() {
            "custom" if item.exists && is_direct_game_exe(Path::new(&item.target)) => 0,
            "direct" => 1,
            "custom" if item.exists => 2,
            "official" => 3,
            "platform" => 4,
            _ => 5,
        });
        out
    }

    pub fn resolve_preferred_game_target(custom_path: &str) -> Option<String> {
        let trimmed = custom_path.trim().trim_matches('"');
        if !trimmed.is_empty() && !trimmed.contains("://") {
            let p = Path::new(trimmed);
            if let Some(direct) = resolve_direct_game_exe_from_path(p) {
                return Some(direct.to_string_lossy().into_owned());
            }
        }
        let candidates = detect_game_launchers(trimmed);
        candidates
            .iter()
            .find(|c| c.exists && (c.kind == "direct" || is_direct_game_exe(Path::new(&c.target))))
            .or_else(|| candidates.iter().find(|c| c.exists && c.kind != "platform"))
            .map(|c| c.target.clone())
    }

    fn build_exe_command_line(exe: &str, args: &str) -> String {
        let trimmed_args = args.trim();
        if trimmed_args.is_empty() {
            format!("\"{exe}\"")
        } else {
            format!("\"{exe}\" {trimmed_args}")
        }
    }

    /// Launch a direct `.exe` while breaking away from any parent Job Object (such as
    /// `tauri dev`) and preserving the caller's exact token (so elevated child sessions
    /// launch `highestAvailable` launchers without triggering an unreachable UAC prompt).
    fn spawn_exe_breakaway(exe: &str, args: &str, working_dir: &str) -> Option<u32> {
        let app_w = to_wide(exe);
        let cmd_line = build_exe_command_line(exe, args);
        let mut cmd_w = to_wide(&cmd_line);
        let dir_w = (!working_dir.is_empty()).then(|| to_wide(working_dir));

        let mut si = STARTUPINFOW::default();
        si.cb = std::mem::size_of::<STARTUPINFOW>() as u32;
        let mut pi = PROCESS_INFORMATION::default();
        let res = unsafe {
            CreateProcessW(
                PCWSTR(app_w.as_ptr()),
                PWSTR(cmd_w.as_mut_ptr()),
                None,
                None,
                false,
                CREATE_BREAKAWAY_FROM_JOB | CREATE_NEW_PROCESS_GROUP,
                None,
                dir_w
                    .as_ref()
                    .map(|v| PCWSTR(v.as_ptr()))
                    .unwrap_or(PCWSTR::null()),
                &si,
                &mut pi,
            )
        };
        if res.is_ok() {
            let pid = pi.dwProcessId;
            unsafe {
                let _ = CloseHandle(pi.hThread);
                let _ = CloseHandle(pi.hProcess);
            }
            return Some(pid);
        }
        None
    }

    pub fn launch_target(target: &str) -> Result<(), String> {
        let clean = target.trim().trim_matches('"');
        if clean.is_empty() {
            return Err("启动目标路径不能为空".to_string());
        }
        let is_uri = clean.contains("://");
        if !is_uri && !Path::new(clean).exists() {
            return Err(format!("找不到启动器或游戏文件：{clean}"));
        }

        let params_str = direct_game_launch_args(clean).unwrap_or("");
        let dir_str = if !is_uri {
            Path::new(clean)
                .parent()
                .map(|p| p.to_string_lossy().to_string())
                .unwrap_or_default()
        } else {
            String::new()
        };

        let is_exe = !is_uri
            && Path::new(clean)
                .extension()
                .and_then(|s| s.to_str())
                .map(|s| s.eq_ignore_ascii_case("exe"))
                .unwrap_or(false);

        // 1. Direct `.exe`: try CreateProcessW with CREATE_BREAKAWAY_FROM_JOB (preserves Admin
        //    token in child sessions and detaches from parent Job Objects when allowed).
        if is_exe && spawn_exe_breakaway(clean, params_str, &dir_str).is_some() {
            return Ok(());
        }

        // 2. Fallback for `.lnk`/`.url`/URIs, UAC elevation (`highestAvailable`/`requireAdministrator`
        //    from a non-elevated caller), or Job Objects that disallow breakaway: direct ShellExecuteW.
        let op_w = to_wide("open");
        let file_w = to_wide(clean);
        let params_w = to_wide(params_str);
        let dir_w = to_wide(&dir_str);

        unsafe {
            let hinst = ShellExecuteW(
                HWND::default(),
                PCWSTR(op_w.as_ptr()),
                PCWSTR(file_w.as_ptr()),
                if params_str.is_empty() {
                    PCWSTR::null()
                } else {
                    PCWSTR(params_w.as_ptr())
                },
                if dir_str.is_empty() {
                    PCWSTR::null()
                } else {
                    PCWSTR(dir_w.as_ptr())
                },
                SW_SHOWNORMAL,
            );
            if (hinst.0 as isize) <= 32 {
                return Err(format!("启动失败（系统返回码 {}），若目标需管理员权限请以管理员身份运行本软件。", hinst.0 as isize));
            }
        }
        Ok(())
    }

    #[cfg(test)]
    mod tests {
        use super::*;

        #[test]
        fn build_exe_command_line_quotes_paths_with_spaces_and_unicode() {
            assert_eq!(
                build_exe_command_line(r"E:\WeGameApps\蓝色星原\AzurPromilia.exe", ""),
                r#""E:\WeGameApps\蓝色星原\AzurPromilia.exe""#
            );
            assert_eq!(
                build_exe_command_line(
                    r"E:\AzurPromilia\AzurPromilia Game\AzurPromilia.exe",
                    "-start=azurpromilia_launcher",
                ),
                r#""E:\AzurPromilia\AzurPromilia Game\AzurPromilia.exe" -start=azurpromilia_launcher"#
            );
        }

        #[test]
        fn spawn_exe_breakaway_rejects_missing_binary_cleanly() {
            assert!(spawn_exe_breakaway(r"C:\nonexistent_aptools_test_bin.exe", "", "").is_none());
        }
    }
}

#[cfg(not(windows))]
mod imp {
    use super::{GameWindowInfo, MonitorWorkRect, WindowStatusSnapshot};

    pub fn list_windows_with_options(_include_all: bool) -> Vec<GameWindowInfo> {
        Vec::new()
    }

    pub fn list_windows() -> Vec<GameWindowInfo> {
        Vec::new()
    }

    pub fn inspect_window(_hwnd_raw: isize) -> WindowStatusSnapshot {
        WindowStatusSnapshot {
            bound: false,
            hwnd: None,
            title: None,
            process_name: None,
            width: 0,
            height: 0,
            is_alive: false,
            is_minimized: false,
        }
    }

    pub fn apply_window_chrome(_hwnd_raw: isize, _dark: bool) {}

    pub fn apply_window_opacity(_hwnd_raw: isize, _opacity: f64) -> Result<(), String> {
        Ok(())
    }

    pub fn focus_window(_hwnd_raw: isize) -> Result<(), String> {
        Ok(())
    }

    pub fn should_minimize_for_game(_app_hwnd_raw: isize, _game_hwnd_raw: isize) -> bool {
        true
    }

    pub fn get_client_screen_rect(_hwnd_raw: isize) -> Option<MonitorWorkRect> {
        None
    }

    pub fn get_monitor_work_area(_hwnd_raw: isize) -> MonitorWorkRect {
        MonitorWorkRect {
            left: 0,
            top: 0,
            width: 1920,
            height: 1080,
        }
    }

    pub fn make_hud_noactivate_topmost(
        _hud_hwnd_raw: isize,
        _x: i32,
        _y: i32,
        _width: i32,
        _height: i32,
        _interactive: bool,
    ) {
    }

    pub fn detect_game_launchers(_custom_path: &str) -> Vec<super::GameLauncherOption> {
        Vec::new()
    }

    pub fn resolve_preferred_game_target(_custom_path: &str) -> Option<String> {
        None
    }

    pub fn direct_game_launch_args(_target: &str) -> Option<&'static str> {
        None
    }

    pub fn launch_target(_target: &str) -> Result<(), String> {
        Err("当前平台不支持 Windows 启动器调用".to_string())
    }
}

pub use imp::{
    apply_window_chrome, apply_window_opacity, detect_game_launchers, direct_game_launch_args,
    focus_window, get_client_screen_rect, get_monitor_work_area, inspect_window, launch_target,
    list_windows, list_windows_with_options, make_hud_noactivate_topmost,
    resolve_preferred_game_target, should_minimize_for_game,
};

#[cfg(all(test, windows))]
mod cloud_window_tests {
    use super::imp::{is_bindable_generic_window, is_cloud_game_window, is_likely_game_window};

    #[test]
    fn recognizes_native_and_cloud_gaming_windows() {
        assert!(is_likely_game_window("蓝色星原：旅谣", "AzurPromilia.exe"));
        assert!(!is_likely_game_window("蓝色星原：旅谣 - 网易云游戏 - Google Chrome", "chrome.exe"));
        assert!(is_cloud_game_window("蓝色星原：旅谣 - 网易云游戏 - Google Chrome", "chrome.exe"));
        assert!(is_cloud_game_window("网易云游戏", "NeteaseCloudGame.exe"));
        assert!(is_cloud_game_window("START云游戏", "START.exe"));
        assert!(is_cloud_game_window("蓝色星原 - Microsoft Edge", "msedge.exe"));
        assert!(!is_cloud_game_window("APtools - 蓝色星原工具箱", "APtools.exe"));
        assert!(is_bindable_generic_window("任意云游戏客户端", "CustomCloud.exe"));
        assert!(!is_bindable_generic_window("APtools", "APtools.exe"));
    }
}
