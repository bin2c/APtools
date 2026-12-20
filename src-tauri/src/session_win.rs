//! Windows platform operations for the graded session manager (desktop/process/foreground).

use crate::session_ffi::{env_info_impl, ffi, wide, Handle};
use crate::session_pipe::RealPipeChannel;
use crate::session_types::{now_ms, EnvInfo, EventSink, LaunchSpec, PipeEndpoint, PlatformOps};
#[cfg(windows)]
use std::fs::OpenOptions;
#[cfg(windows)]
use std::os::windows::process::CommandExt;
#[cfg(windows)]
use std::path::Path;
#[cfg(windows)]
use std::process::{Command, Stdio};
#[cfg(windows)]
use std::sync::Arc;

// ---------------------------------------------------------------------------
// Real Windows platform operations
// ---------------------------------------------------------------------------
pub struct RealWindowsOps;

impl RealWindowsOps {
    pub fn new() -> Self { Self }
}

unsafe extern "system" fn enum_game_proc(hwnd: Handle, lparam: isize) -> i32 {
    #[cfg(windows)]
    unsafe {
        let found = &mut *(lparam as *mut Option<Handle>);
        if ffi::IsWindowVisible(hwnd) == 0 || ffi::IsIconic(hwnd) != 0 {
            return 1;
        }
        let mut pid: u32 = 0;
        ffi::GetWindowThreadProcessId(hwnd, &mut pid);
        if pid == 0 { return 1; }
        let process = ffi::OpenProcess(0x1000, 0, pid);
        if process.is_null() { return 1; }
        let mut buf = [0u16; 520];
        let mut size: u32 = buf.len() as u32;
        let ok = ffi::QueryFullProcessImageNameW(process, 0, buf.as_mut_ptr(), &mut size) != 0;
        ffi::CloseHandle(process);
        if !ok { return 1; }
        let path = String::from_utf16_lossy(&buf[..size as usize]).to_lowercase();
        let name = path.rsplit(['\\', '/']).next().unwrap_or("");
        if matches!(name, "azurpromilia.exe" | "azurpromilia_win64.exe" | "azurpromilia-win64-shipping.exe") {
            *found = Some(hwnd);
            return 0;
        }
    }
    let _ = (hwnd, lparam);
    1
}

impl PlatformOps for RealWindowsOps {
    fn env_info(&self) -> EnvInfo { env_info_impl() }
    fn l2_supported(&self) -> bool { cfg!(windows) }
    fn helper_available(&self) -> bool { cfg!(windows) }

    fn create_desktop(&self, name: &str) -> Result<usize, String> {
        #[cfg(windows)]
        unsafe {
            let w = wide(name);
            let handle = ffi::CreateDesktopW(w.as_ptr(), std::ptr::null(), std::ptr::null_mut(), 0, 0x1000_0000, std::ptr::null_mut());
            if handle.is_null() {
                return Err(format!("创建独立桌面失败 (error={})", ffi::GetLastError()));
            }
            Ok(handle as usize)
        }
        #[cfg(not(windows))]
        {
            let _ = name;
            Err("仅支持 Windows".into())
        }
    }

    fn close_desktop(&self, handle: usize) {
        #[cfg(windows)]
        unsafe { if handle != 0 { ffi::CloseDesktop(handle as Handle); } }
        #[cfg(not(windows))]
        let _ = handle;
    }

    fn close_desktop_by_name(&self, name: &str) -> bool {
        #[cfg(windows)]
        unsafe {
            let w = wide(name);
            let handle = ffi::OpenDesktopW(w.as_ptr(), 0, 0, 0x1000_0000);
            if handle.is_null() { return false; }
            let ok = ffi::CloseDesktop(handle) != 0;
            ok
        }
        #[cfg(not(windows))]
        {
            let _ = name;
            false
        }
    }

    fn launch(&self, spec: &LaunchSpec) -> Result<u32, String> {
        #[cfg(not(windows))]
        {
            let _ = spec;
            return Err("仅支持 Windows".into());
        }
        #[cfg(windows)]
        {
            if spec.subsession {
                let helper = spec.helper_script.clone().ok_or_else(|| "独立子会话助手脚本未配置".to_string())?;
                let mut cmd = Command::new(&spec.program);
                cmd.arg(&helper)
                    .arg("--window-station").arg(format!("APtoolsAutoSta{}", now_ms()))
                    .arg("--desktop").arg("Default")
                    .arg("--pid-file").arg(spec.pid_file.clone().unwrap_or_default())
                    .arg("--")
                    .arg(&spec.program)
                    .args(&spec.args)
                    .current_dir(if spec.cwd.is_empty() { "." } else { &spec.cwd })
                    .stdin(Stdio::null());
                if let Some(log) = &spec.log_path {
                    if let Some(parent) = Path::new(log).parent() { let _ = std::fs::create_dir_all(parent); }
                    if let Ok(file) = OpenOptions::new().create(true).append(true).open(log) {
                        if let Ok(clone) = file.try_clone() {
                            cmd.stdout(Stdio::from(file)).stderr(Stdio::from(clone));
                        }
                    }
                } else {
                    cmd.stdout(Stdio::null()).stderr(Stdio::null());
                }
                let receipt = spec.pid_file.as_deref().ok_or("缺少子会话回执路径")?;
                let path = Path::new(receipt);
                if let Some(dir) = path.parent() {
                    std::fs::create_dir_all(dir).map_err(|e| e.to_string())?;
                }
                // A watchdog restart must never reuse a previous worker's receipt.
                std::fs::write(path, "").map_err(|e| format!("准备子会话回执失败：{e}"))?;
                let mut child = cmd.creation_flags(0x0800_0000).spawn().map_err(|e| format!("启动子会话助手失败: {}", e))?;
                let deadline = std::time::Instant::now() + std::time::Duration::from_secs(5);
                loop {
                    let text = std::fs::read_to_string(path).unwrap_or_default();
                    if text.lines().next().and_then(|s| s.parse::<u32>().ok()).is_some_and(|pid| pid > 0) {
                        return Ok(child.id());
                    }
                    if let Some(status) = child.try_wait().map_err(|e| e.to_string())? {
                        let reason = std::fs::read_to_string(path).unwrap_or_default();
                        return Err(format!("子会话未能启动（{status}）{}", reason.trim()));
                    }
                    if std::time::Instant::now() >= deadline {
                        let _ = child.kill();
                        let _ = child.wait();
                        return Err("等待子会话启动回执超时".into());
                    }
                    std::thread::sleep(std::time::Duration::from_millis(40));
                }
            }
            if let Some(desktop) = &spec.desktop {
                let mut cmdline = format!("\"{}\"", spec.program);
                for arg in &spec.args {
                    cmdline.push(' ');
                    if arg.contains(' ') || arg.contains('\t') || arg.is_empty() {
                        cmdline.push('"');
                        cmdline.push_str(&arg.replace('"', "\\\""));
                        cmdline.push('"');
                    } else {
                        cmdline.push_str(arg);
                    }
                }
                let mut app_w = wide(&spec.program);
                let mut cmd_w = wide(&cmdline);
                let cwd_w = wide(if spec.cwd.is_empty() { "." } else { &spec.cwd });
                let desk_w = wide(desktop);
                unsafe {
                    let mut si: ffi::StartupInfoW = std::mem::zeroed();
                    si.cb = std::mem::size_of::<ffi::StartupInfoW>() as u32;
                    si.lp_desktop = desk_w.as_ptr() as *mut u16;
                    let mut pi: ffi::ProcessInformation = std::mem::zeroed();
                    let ok = ffi::CreateProcessW(
                        app_w.as_mut_ptr(), cmd_w.as_mut_ptr(), std::ptr::null_mut(), std::ptr::null_mut(),
                        0, 0x0800_0000, std::ptr::null_mut(), cwd_w.as_ptr(), &mut si, &mut pi,
                    );
                    if ok == 0 {
                        return Err(format!("在独立桌面上启动进程失败 (error={})", ffi::GetLastError()));
                    }
                    let pid = pi.dw_process_id;
                    if !pi.h_thread.is_null() { ffi::CloseHandle(pi.h_thread); }
                    if !pi.h_process.is_null() { ffi::CloseHandle(pi.h_process); }
                    Ok(pid)
                }
            } else {
                let mut cmd = Command::new(&spec.program);
                cmd.args(&spec.args).current_dir(if spec.cwd.is_empty() { "." } else { &spec.cwd });
                cmd.env("PYTHONIOENCODING", "utf-8").env("PYTHONUTF8", "1");
                if let Some(log) = &spec.log_path {
                    if let Some(parent) = Path::new(log).parent() { let _ = std::fs::create_dir_all(parent); }
                    if let Ok(file) = OpenOptions::new().create(true).append(true).open(log) {
                        if let Ok(clone) = file.try_clone() {
                            cmd.stdin(Stdio::null()).stdout(Stdio::from(file)).stderr(Stdio::from(clone));
                        } else {
                            cmd.stdin(Stdio::null()).stdout(Stdio::null()).stderr(Stdio::null());
                        }
                    } else {
                        cmd.stdin(Stdio::null()).stdout(Stdio::null()).stderr(Stdio::null());
                    }
                } else {
                    cmd.stdin(Stdio::null()).stdout(Stdio::null()).stderr(Stdio::null());
                }
                let child = cmd.creation_flags(0x0800_0000).spawn().map_err(|e| format!("启动自动化进程失败: {}", e))?;
                Ok(child.id())
            }
        }
    }

    fn terminate(&self, pid: u32) -> Result<(), String> {
        #[cfg(windows)]
        unsafe {
            let process = ffi::OpenProcess(0x0001, 0, pid);
            if process.is_null() { return Ok(()); }
            let ok = ffi::TerminateProcess(process, 0);
            ffi::CloseHandle(process);
            if ok != 0 { Ok(()) } else { Err(format!("结束进程失败 (pid={}, error={})", pid, ffi::GetLastError())) }
        }
        #[cfg(not(windows))]
        {
            let _ = pid;
            Ok(())
        }
    }

    fn is_alive(&self, pid: u32) -> bool {
        #[cfg(windows)]
        unsafe {
            let process = ffi::OpenProcess(0x1000, 0, pid);
            if process.is_null() { return false; }
            let mut code: u32 = 0;
            let ok = ffi::GetExitCodeProcess(process, &mut code) != 0;
            ffi::CloseHandle(process);
            ok && code == 259 // STILL_ACTIVE
        }
        #[cfg(not(windows))]
        {
            let _ = pid;
            false
        }
    }

    fn open_pipe(&self, name: &str, on_event: EventSink) -> Result<Arc<dyn PipeEndpoint>, String> {
        let channel = RealPipeChannel::start(name, on_event)?;
        Ok(channel)
    }

    fn bring_to_foreground(&self, hwnd: Option<u64>) -> Result<bool, String> {
        #[cfg(windows)]
        unsafe {
            // See `enum_game_proc`; non-Windows builds compile the fallback below.
            let target = if let Some(h) = hwnd.filter(|h| *h != 0) {
                h as Handle
            } else {
                let mut found: Option<Handle> = None;
                ffi::EnumWindows(Some(enum_game_proc), &mut found as *mut Option<Handle> as isize);
                match found { Some(h) => h, None => return Ok(false) }
            };
            ffi::AllowSetForegroundWindow(0xFFFF_FFFF);
            if ffi::IsIconic(target) != 0 { ffi::ShowWindow(target, 9); }
            ffi::BringWindowToTop(target);
            let mut ok = ffi::SetForegroundWindow(target) != 0;
            if !ok {
                let _ = ffi::ShowWindow(target, 5);
                ok = ffi::SetForegroundWindow(target) != 0;
            }
            Ok(ok)
        }
        #[cfg(not(windows))]
        {
            let _ = hwnd;
            Ok(false)
        }
    }
}

