#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

#[cfg(windows)]
mod elevation {
    use windows::core::PCWSTR;
    use windows::Win32::Foundation::{CloseHandle, HANDLE};
    use windows::Win32::Security::{
        GetTokenInformation, TokenElevation, TOKEN_ELEVATION, TOKEN_QUERY,
    };
    use windows::Win32::System::Threading::{
        GetCurrentProcess, GetCurrentProcessId, OpenProcessToken, WaitForSingleObject, INFINITE,
    };
    use windows::Win32::UI::Shell::{
        ShellExecuteExW, SEE_MASK_NOCLOSEPROCESS, SHELLEXECUTEINFOW,
    };
    use windows::Win32::UI::WindowsAndMessaging::SW_SHOWNORMAL;

    #[link(name = "kernel32")]
    extern "system" {
        fn ProcessIdToSessionId(dwProcessId: u32, pSessionId: *mut u32) -> i32;
        fn WTSGetActiveConsoleSessionId() -> u32;
    }

    pub fn current_session_id() -> u32 {
        let mut sid = 0u32;
        let ok = unsafe { ProcessIdToSessionId(GetCurrentProcessId(), &mut sid) } != 0;
        if ok { sid } else { 0 }
    }

    pub fn is_child_session() -> bool {
        let cur = current_session_id();
        let console = unsafe { WTSGetActiveConsoleSessionId() };
        cur != 0 && console != 0xFFFF_FFFF && cur != console
    }

    pub fn is_process_elevated() -> bool {
        unsafe {
            let mut token = HANDLE::default();
            if OpenProcessToken(GetCurrentProcess(), TOKEN_QUERY, &mut token).is_err() {
                return false;
            }
            let mut elevation = TOKEN_ELEVATION::default();
            let mut ret_len = 0u32;
            let ok = GetTokenInformation(
                token,
                TokenElevation,
                Some(&mut elevation as *mut _ as *mut core::ffi::c_void),
                core::mem::size_of::<TOKEN_ELEVATION>() as u32,
                &mut ret_len,
            )
            .is_ok();
            let _ = CloseHandle(token);
            ok && elevation.TokenIsElevated != 0
        }
    }

    fn to_wide_null(s: &str) -> Vec<u16> {
        s.encode_utf16().chain(core::iter::once(0)).collect()
    }

    fn quote_windows_arg(arg: &str) -> String {
        if !arg.is_empty() && !arg.chars().any(|c| c == ' ' || c == '\t' || c == '"') {
            return arg.to_string();
        }
        let mut out = String::from("\"");
        let mut backslashes = 0usize;
        for ch in arg.chars() {
            if ch == '\\' {
                backslashes += 1;
            } else if ch == '"' {
                out.extend(std::iter::repeat_n('\\', backslashes * 2 + 1));
                out.push('"');
                backslashes = 0;
            } else {
                out.extend(std::iter::repeat_n('\\', backslashes));
                out.push(ch);
                backslashes = 0;
            }
        }
        out.extend(std::iter::repeat_n('\\', backslashes * 2));
        out.push('"');
        out
    }

    /// Returns `true` when caller should continue launching the app in this process,
    /// or `false` when an elevated child process was spawned cleanly.
    pub fn ensure_admin_or_relaunch() -> bool {
        if std::env::var_os("APTOOLS_NO_ELEVATE").is_some()
            || std::env::var_os("AZPR_NO_ELEVATE").is_some()
            || is_child_session()
            || is_process_elevated()
        {
            return true;
        }

        let Ok(exe_path) = std::env::current_exe() else {
            return true;
        };
        let args: Vec<String> = std::env::args().skip(1).map(|a| quote_windows_arg(&a)).collect();
        let params = args.join(" ");
        let cwd = std::env::current_dir()
            .ok()
            .map(|p| p.to_string_lossy().to_string())
            .unwrap_or_default();

        let verb_w = to_wide_null("runas");
        let file_w = to_wide_null(&exe_path.to_string_lossy());
        let params_w = if params.is_empty() {
            None
        } else {
            Some(to_wide_null(&params))
        };
        let dir_w = if cwd.is_empty() {
            None
        } else {
            Some(to_wide_null(&cwd))
        };

        let mut sei = SHELLEXECUTEINFOW {
            cbSize: core::mem::size_of::<SHELLEXECUTEINFOW>() as u32,
            fMask: if cfg!(debug_assertions) {
                SEE_MASK_NOCLOSEPROCESS
            } else {
                0
            },
            lpVerb: PCWSTR(verb_w.as_ptr()),
            lpFile: PCWSTR(file_w.as_ptr()),
            lpParameters: params_w
                .as_ref()
                .map_or(PCWSTR::null(), |v| PCWSTR(v.as_ptr())),
            lpDirectory: dir_w
                .as_ref()
                .map_or(PCWSTR::null(), |v| PCWSTR(v.as_ptr())),
            nShow: SW_SHOWNORMAL.0,
            ..Default::default()
        };

        let launched = unsafe { ShellExecuteExW(&mut sei) }.is_ok();
        if launched {
            if cfg!(debug_assertions) && !sei.hProcess.is_invalid() {
                unsafe {
                    let _ = WaitForSingleObject(sei.hProcess, INFINITE);
                    let _ = CloseHandle(sei.hProcess);
                }
            }
            return false;
        }

        // User cancelled UAC (ERROR_CANCELLED = 1223 -> 0x800704C7); avoid duplicate window
        true
    }
}

fn main() {
    #[cfg(windows)]
    {
        if !elevation::ensure_admin_or_relaunch() {
            return;
        }
    }
    #[cfg(windows)]
    {
        let in_child_session = elevation::is_child_session();
        let is_task_cli = std::env::args().nth(1).as_deref() == Some("--task");
        let session_id = elevation::current_session_id();
        let exe = std::env::current_exe().ok();
        let portable_runtime = exe
            .as_ref()
            .map(|p| p.with_file_name("WebView2"))
            .filter(|dir| dir.join("msedgewebview2.exe").is_file());

        if let Some(root) = std::env::var_os("LOCALAPPDATA") {
            let base = std::path::PathBuf::from(root).join("com.aptools.desktop");
            if is_task_cli {
                // Isolate headless --task CLI WebView2 profile per PID so it never collides
                // with an already-running desktop or child-session APtools instance.
                let profile = base.join(format!("webview-cli-{}", std::process::id()));
                std::env::set_var("WEBVIEW2_USER_DATA_FOLDER", profile);
            } else if in_child_session {
                // Windows Child Sessions (e.g. OK Manager) cannot share EBWebView's SingletonLock
                // with the main desktop session (causes WebView2 exit code -3 / init failure).
                let profile = base.join(format!("webview-session-{session_id}"));
                std::env::set_var("WEBVIEW2_USER_DATA_FOLDER", profile);
            } else if portable_runtime.is_some() {
                // WebView2 cannot share a profile with an already running Evergreen browser.
                let profile = base.join("portable-webview");
                std::env::set_var("WEBVIEW2_USER_DATA_FOLDER", profile);
            }
        }
        if let Some(runtime) = portable_runtime {
            std::env::set_var("WEBVIEW2_BROWSER_EXECUTABLE_FOLDER", runtime);
        }
    }
    aptools_lib::run()
}
