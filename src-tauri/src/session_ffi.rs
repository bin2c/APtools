//! Raw Win32 FFI and environment probing for the background session manager.

#![allow(non_snake_case)]

use crate::session_types::EnvInfo;
use std::ffi::c_void;
pub(crate) type Handle = *mut c_void;

pub(crate) const PIPE_ACCESS_DUPLEX: u32 = 0x0000_0003;
pub(crate) const PIPE_TYPE_BYTE: u32 = 0x0000_0000;
pub(crate) const PIPE_READMODE_BYTE: u32 = 0x0000_0000;
pub(crate) const PIPE_WAIT: u32 = 0x0000_0000;
pub(crate) const INVALID_HANDLE_VALUE: isize = -1;
pub(crate) const ERROR_PIPE_CONNECTED: u32 = 535;


pub(crate) fn wide(text: &str) -> Vec<u16> {
    text.encode_utf16().chain(std::iter::once(0)).collect()
}

#[cfg(windows)]
pub(crate) mod ffi {
    use super::*;

    #[repr(C)]
    pub struct StartupInfoW {
        pub cb: u32,
        pub lp_reserved: *mut u16,
        pub lp_desktop: *mut u16,
        pub lp_title: *mut u16,
        pub dw_x: u32,
        pub dw_y: u32,
        pub dw_x_size: u32,
        pub dw_y_size: u32,
        pub dw_x_count_chars: u32,
        pub dw_y_count_chars: u32,
        pub dw_fill_attribute: u32,
        pub dw_flags: u32,
        pub w_show_window: u16,
        pub cb_reserved2: u16,
        pub lp_reserved2: *mut u8,
        pub h_std_input: Handle,
        pub h_std_output: Handle,
        pub h_std_error: Handle,
    }

    #[repr(C)]
    pub struct ProcessInformation {
        pub h_process: Handle,
        pub h_thread: Handle,
        pub dw_process_id: u32,
        pub dw_thread_id: u32,
    }

    #[repr(C)]
    pub struct OsVersionInfoW {
        pub dw_os_version_info_size: u32,
        pub dw_major_version: u32,
        pub dw_minor_version: u32,
        pub dw_build_number: u32,
        pub dw_platform_id: u32,
        pub sz_csd_version: [u16; 128],
    }

    #[repr(C)]
    pub struct DisplayDeviceW {
        pub cb: u32,
        pub device_name: [u16; 32],
        pub device_string: [u16; 128],
        pub state_flags: u32,
        pub device_id: [u16; 128],
        pub device_key: [u16; 128],
    }

    #[link(name = "user32")]
    extern "system" {
        pub fn CreateDesktopW(name: *const u16, device: *const u16, devmode: *mut c_void, flags: u32, access: u32, sa: *mut c_void) -> Handle;
        pub fn CloseDesktop(desktop: Handle) -> i32;
        pub fn OpenDesktopW(name: *const u16, flags: u32, inherit: i32, access: u32) -> Handle;
        pub fn GetSystemMetrics(index: i32) -> i32;
        pub fn GetDpiForSystem() -> u32;
        pub fn EnumDisplayDevicesW(device: *const u16, index: u32, data: *mut DisplayDeviceW, flags: u32) -> i32;
        pub fn IsWindowVisible(hwnd: Handle) -> i32;
        pub fn IsIconic(hwnd: Handle) -> i32;
        pub fn GetWindowThreadProcessId(hwnd: Handle, pid: *mut u32) -> u32;
        pub fn EnumWindows(callback: Option<unsafe extern "system" fn(Handle, isize) -> i32>, lparam: isize) -> i32;
        pub fn ShowWindow(hwnd: Handle, cmd: i32) -> i32;
        pub fn SetForegroundWindow(hwnd: Handle) -> i32;
        pub fn BringWindowToTop(hwnd: Handle) -> i32;
        pub fn AllowSetForegroundWindow(pid: u32) -> i32;
    }

    #[link(name = "kernel32")]
    extern "system" {
        pub fn CreateProcessW(
            app: *const u16, cmdline: *mut u16, proc_attr: *mut c_void, thread_attr: *mut c_void,
            inherit: i32, flags: u32, env: *mut c_void, cwd: *const u16,
            startup: *mut StartupInfoW, info: *mut ProcessInformation,
        ) -> i32;
        pub fn TerminateProcess(process: Handle, code: u32) -> i32;
        pub fn OpenProcess(access: u32, inherit: i32, pid: u32) -> Handle;
        pub fn GetExitCodeProcess(process: Handle, code: *mut u32) -> i32;
        pub fn CloseHandle(handle: Handle) -> i32;
        pub fn GetLastError() -> u32;
        pub fn QueryFullProcessImageNameW(process: Handle, flags: u32, name: *mut u16, size: *mut u32) -> i32;
        pub fn CreateNamedPipeW(
            name: *const u16, open_mode: u32, pipe_mode: u32, instances: u32,
            out_size: u32, in_size: u32, timeout: u32, sa: *mut c_void,
        ) -> Handle;
        pub fn ConnectNamedPipe(pipe: Handle, overlapped: *mut c_void) -> i32;
        pub fn DisconnectNamedPipe(pipe: Handle) -> i32;
        pub fn ReadFile(handle: Handle, buffer: *mut u8, len: u32, read: *mut u32, overlapped: *mut c_void) -> i32;
        pub fn WriteFile(handle: Handle, buffer: *const u8, len: u32, written: *mut u32, overlapped: *mut c_void) -> i32;
        pub fn CreateFileW(
            name: *const u16, access: u32, share: u32, sa: *mut c_void, disposition: u32,
            flags: u32, template: *mut c_void,
        ) -> Handle;
        pub fn PeekNamedPipe(pipe: Handle, buffer: *mut c_void, size: u32, read: *mut u32, avail: *mut u32, left: *mut u32) -> i32;
    }

    #[link(name = "shell32")]
    extern "system" {
        pub fn IsUserAnAdmin() -> i32;
    }

    #[link(name = "ntdll")]
    extern "system" {
        pub fn RtlGetVersion(info: *mut OsVersionInfoW) -> i32;
    }

    #[link(name = "advapi32")]
    extern "system" {
        pub fn RegOpenKeyExW(key: isize, subkey: *const u16, options: u32, sam: u32, result: *mut isize) -> i32;
        pub fn RegQueryValueExW(key: isize, name: *const u16, reserved: *mut u32, kind: *mut u32, data: *mut u8, size: *mut u32) -> i32;
        pub fn RegCloseKey(key: isize) -> i32;
    }
}

fn read_registry(subkey: &str, value: &str) -> Option<Vec<u8>> {
    #[cfg(not(windows))]
    {
        let _ = (subkey, value);
        return None;
    }
    #[cfg(windows)]
    unsafe {
        let key_w = wide(subkey);
        let mut key: isize = 0;
        // HKEY_LOCAL_MACHINE = 0x80000002, KEY_READ = 0x20019
        if ffi::RegOpenKeyExW(0x8000_0002u32 as i32 as isize, key_w.as_ptr(), 0, 0x20019, &mut key) != 0 {
            return None;
        }
        let name_w = wide(value);
        let mut kind: u32 = 0;
        let mut size: u32 = 0;
        let status = ffi::RegQueryValueExW(key, name_w.as_ptr(), std::ptr::null_mut(), &mut kind, std::ptr::null_mut(), &mut size);
        if status != 0 || size == 0 {
            ffi::RegCloseKey(key);
            return None;
        }
        let mut data = vec![0u8; size as usize + 2];
        let status = ffi::RegQueryValueExW(key, name_w.as_ptr(), std::ptr::null_mut(), &mut kind, data.as_mut_ptr(), &mut size);
        ffi::RegCloseKey(key);
        if status != 0 {
            return None;
        }
        data.truncate(size as usize);
        Some(data)
    }
}

fn reg_string(subkey: &str, value: &str) -> Option<String> {
    let bytes = read_registry(subkey, value)?;
    let units: Vec<u16> = bytes.chunks_exact(2).map(|c| u16::from_le_bytes([c[0], c[1]])).collect();
    let end = units.iter().position(|c| *c == 0).unwrap_or(units.len());
    Some(String::from_utf16_lossy(&units[..end]))
}

fn reg_number(subkey: &str, value: &str) -> Option<u32> {
    let bytes = read_registry(subkey, value)?;
    if bytes.len() >= 4 {
        Some(u32::from_le_bytes([bytes[0], bytes[1], bytes[2], bytes[3]]))
    } else if let Some(text) = reg_string(subkey, value) {
        text.trim().parse::<u32>().ok()
    } else {
        None
    }
}

fn utf16_field(buf: &[u16]) -> String {
    let end = buf.iter().position(|c| *c == 0).unwrap_or(buf.len());
    String::from_utf16_lossy(&buf[..end])
}

#[cfg(windows)]
fn windows_env_probe() -> (i32, i32, u32, u32, bool, Vec<String>) {
    unsafe {
        let screen_width = ffi::GetSystemMetrics(0);
        let screen_height = ffi::GetSystemMetrics(1);
        let monitor_count = ffi::GetSystemMetrics(80).max(0) as u32;
        let mut dpi = ffi::GetDpiForSystem();
        if dpi == 0 { dpi = 96; }
        let is_admin = ffi::IsUserAnAdmin() != 0;
        let markers = ["idd", "virtual", "indirect", "parsec", "spacedesk", "usbmmidd", "luminoncore", "vdd", "displaylink"];
        let mut devices = Vec::new();
        for index in 0..32u32 {
            let mut dev: ffi::DisplayDeviceW = std::mem::zeroed();
            dev.cb = std::mem::size_of::<ffi::DisplayDeviceW>() as u32;
            if ffi::EnumDisplayDevicesW(std::ptr::null(), index, &mut dev, 0) == 0 {
                break;
            }
            let attached = (dev.state_flags & 0x1) != 0;
            let description = utf16_field(&dev.device_string);
            let id = utf16_field(&dev.device_id);
            let text = format!("{} {}", description, id).to_lowercase();
            if attached && markers.iter().any(|m| text.contains(m)) {
                devices.push(format!("{} [{}]", description, id));
            }
        }
        (screen_width, screen_height, monitor_count, dpi, is_admin, devices)
    }
}

#[cfg(not(windows))]
fn windows_env_probe() -> (i32, i32, u32, u32, bool, Vec<String>) {
    (0, 0, 0, 96, false, Vec::new())
}

pub(crate) fn env_info_impl() -> EnvInfo {
    let nt = r"SOFTWARE\Microsoft\Windows NT\CurrentVersion";
    let product = reg_string(nt, "ProductName").unwrap_or_else(|| "Windows".into());
    let edition_id = reg_string(nt, "EditionID").unwrap_or_default();
    let mut build = reg_number(nt, "CurrentBuildNumber").unwrap_or(0);
    if build == 0 {
        finalize_build_from_version(&mut build);
    }
    let lower = edition_id.to_lowercase();
    let edition = if lower.contains("professional") || lower == "pro" {
        "Pro".to_string()
    } else if lower.contains("core") || lower.contains("home") {
        "Home".to_string()
    } else if lower.contains("education") {
        "Education".to_string()
    } else if lower.contains("enterprise") {
        "Enterprise".to_string()
    } else if edition_id.is_empty() {
        if product.to_lowercase().contains("pro") { "Pro".to_string() } else { "Home".to_string() }
    } else {
        edition_id.clone()
    };
    let windows11 = build >= 22000;
    let cn = match edition.as_str() { "Home" => "家庭版", "Pro" => "专业版", _ => "" };
    let os_label = format!("Windows {} {}{}", if windows11 { 11 } else { 10 }, edition, if cn.is_empty() { String::new() } else { format!("（{}）", cn) });
    let (screen_width, screen_height, monitor_count, dpi, is_admin, devices) = windows_env_probe();
    EnvInfo {
        os_label, edition, build, is_admin,
        screen_width, screen_height,
        dpi_scale: (dpi as f64 / 96.0 * 1000.0).round() / 1000.0,
        virtual_display: !devices.is_empty(), virtual_devices: devices, monitor_count,
    }
}

#[cfg(windows)]
fn finalize_build_from_version(build: &mut u32) {
    unsafe {
        let mut v: ffi::OsVersionInfoW = std::mem::zeroed();
        v.dw_os_version_info_size = std::mem::size_of::<ffi::OsVersionInfoW>() as u32;
        if ffi::RtlGetVersion(&mut v) == 0 {
            *build = v.dw_build_number;
        }
    }
}

#[cfg(not(windows))]
fn finalize_build_from_version(_build: &mut u32) {}
