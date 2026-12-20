//! Duplex named-pipe channel: `<name>-up` events and `<name>-down` commands.

use crate::session_ffi::{ffi, wide, Handle, ERROR_PIPE_CONNECTED, INVALID_HANDLE_VALUE, PIPE_ACCESS_DUPLEX, PIPE_READMODE_BYTE, PIPE_TYPE_BYTE, PIPE_WAIT};
use crate::session_types::{now_ms, EventSink, PipeEndpoint};
use serde_json::Value;
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::{Arc, Mutex};
use std::thread::{self, JoinHandle};
use std::time::Duration;
#[cfg(windows)]

// ---------------------------------------------------------------------------
// Named Pipe channel (server side)
// ---------------------------------------------------------------------------
struct PipeShared {
    name: String,
    handle: Mutex<Option<isize>>,
    stop: AtomicBool,
    latest_pip: Mutex<Option<String>>,
    last_status: Mutex<Option<Value>>,
    last_checkpoint: Mutex<Option<Value>>,
    last_result: Mutex<Option<String>>,
    last_event_ms: AtomicU64,
}

impl PipeShared {
    fn handle_message(&self, msg: &Value, on_event: &EventSink) {
        let kind = msg.get("type").and_then(|v| v.as_str()).unwrap_or("").to_string();
        match kind.as_str() {
            "status" => {
                if let Some(state) = msg.get("state").and_then(|v| v.as_str()) {
                    if state == "finished" { *self.last_result.lock().unwrap() = Some("finished".into()); }
                    else if state == "error" { *self.last_result.lock().unwrap() = Some("error".into()); }
                }
                *self.last_status.lock().unwrap() = Some(msg.clone());
            }
            "checkpoint" => *self.last_checkpoint.lock().unwrap() = Some(msg.clone()),
            "pip" => {
                if let Some(data) = msg.get("data").and_then(|v| v.as_str()) {
                    *self.latest_pip.lock().unwrap() = Some(data.to_string());
                }
            }
            "result" => {
                let status = msg.get("status").and_then(|v| v.as_str()).unwrap_or("finished").to_string();
                *self.last_result.lock().unwrap() = Some(status);
                *self.last_status.lock().unwrap() = Some(msg.clone());
            }
            _ => {}
        }
        on_event(&kind, msg.clone());
    }
}

pub(crate) struct RealPipeChannel {
    shared: Arc<PipeShared>,
    threads: Mutex<Vec<JoinHandle<()>>>,
}

impl RealPipeChannel {
    pub(crate) fn start(name: &str, on_event: EventSink) -> Result<Arc<Self>, String> {
        let shared = Arc::new(PipeShared {
            name: name.to_string(),
            handle: Mutex::new(None),
            stop: AtomicBool::new(false),
            latest_pip: Mutex::new(None),
            last_status: Mutex::new(None),
            last_checkpoint: Mutex::new(None),
            last_result: Mutex::new(None),
            last_event_ms: AtomicU64::new(0),
        });
        // Worker -> host events travel on `<name>-up`; host -> worker commands on
        // `<name>-down`. Separate handles avoid Windows synchronous-pipe I/O
        // serialization that would otherwise block an emergency stop write
        // behind a pending read on the same handle.
        let up_shared = shared.clone();
        let up_event = on_event.clone();
        let up = thread::Builder::new()
            .name(format!("pipe-up-{}", name))
            .spawn(move || upstream_loop(up_shared, up_event))
            .map_err(|e| format!("启动上行通道线程失败: {}", e))?;
        let down_shared = shared.clone();
        let down = thread::Builder::new()
            .name(format!("pipe-down-{}", name))
            .spawn(move || downstream_loop(down_shared))
            .map_err(|e| format!("启动下行通道线程失败: {}", e))?;
        Ok(Arc::new(Self { shared, threads: Mutex::new(vec![up, down]) }))
    }
}

fn upstream_loop(shared: Arc<PipeShared>, on_event: EventSink) {
    while !shared.stop.load(Ordering::SeqCst) {
        let full_name = format!(r"\\.\pipe\{}-up", shared.name);
        let full_w = wide(&full_name);
        #[cfg(windows)]
        let handle = unsafe {
            ffi::CreateNamedPipeW(
                full_w.as_ptr(), PIPE_ACCESS_DUPLEX, PIPE_TYPE_BYTE | PIPE_READMODE_BYTE | PIPE_WAIT,
                1, 1024 * 1024, 1024 * 1024, 0, std::ptr::null_mut(),
            )
        };
        #[cfg(not(windows))]
        let handle: isize = INVALID_HANDLE_VALUE;
        if handle as isize == INVALID_HANDLE_VALUE || handle.is_null() {
            thread::sleep(Duration::from_millis(40));
            continue;
        }
        #[cfg(windows)]
        let connected = unsafe {
            let ok = ffi::ConnectNamedPipe(handle, std::ptr::null_mut()) != 0;
            ok || ffi::GetLastError() == ERROR_PIPE_CONNECTED
        };
        #[cfg(not(windows))]
        let connected = false;
        if !connected {
            #[cfg(windows)]
            unsafe { ffi::CloseHandle(handle); }
            continue;
        }
        shared.last_event_ms.store(now_ms(), Ordering::Relaxed);
        let mut acc: Vec<u8> = Vec::new();
        let mut buf = [0u8; 8192];
        loop {
            if shared.stop.load(Ordering::SeqCst) { break; }
            #[cfg(windows)]
            let (ok, read) = unsafe {
                let mut read: u32 = 0;
                let ok = ffi::ReadFile(handle, buf.as_mut_ptr(), buf.len() as u32, &mut read, std::ptr::null_mut()) != 0;
                (ok, read)
            };
            #[cfg(not(windows))]
            let (ok, read) = (false, 0u32);
            if !ok || read == 0 { break; }
            shared.last_event_ms.store(now_ms(), Ordering::Relaxed);
            acc.extend_from_slice(&buf[..read as usize]);
            while let Some(pos) = acc.iter().position(|b| *b == b'\n') {
                let line: Vec<u8> = acc.drain(..=pos).collect();
                let text = String::from_utf8_lossy(&line[..line.len().saturating_sub(1)]);
                if let Ok(msg) = serde_json::from_str::<Value>(text.trim()) {
                    shared.handle_message(&msg, &on_event);
                }
            }
            if acc.len() > 8 * 1024 * 1024 { acc.clear(); }
        }
        #[cfg(windows)]
        unsafe {
            ffi::DisconnectNamedPipe(handle);
            ffi::CloseHandle(handle);
        }
    }
}

fn downstream_loop(shared: Arc<PipeShared>) {
    while !shared.stop.load(Ordering::SeqCst) {
        let full_name = format!(r"\\.\pipe\{}-down", shared.name);
        let full_w = wide(&full_name);
        #[cfg(windows)]
        let handle = unsafe {
            ffi::CreateNamedPipeW(
                full_w.as_ptr(), PIPE_ACCESS_DUPLEX, PIPE_TYPE_BYTE | PIPE_READMODE_BYTE | PIPE_WAIT,
                1, 1024 * 1024, 1024 * 1024, 0, std::ptr::null_mut(),
            )
        };
        #[cfg(not(windows))]
        let handle: isize = INVALID_HANDLE_VALUE;
        if handle as isize == INVALID_HANDLE_VALUE || handle.is_null() {
            thread::sleep(Duration::from_millis(40));
            continue;
        }
        #[cfg(windows)]
        let connected = unsafe {
            let ok = ffi::ConnectNamedPipe(handle, std::ptr::null_mut()) != 0;
            ok || ffi::GetLastError() == ERROR_PIPE_CONNECTED
        };
        #[cfg(not(windows))]
        let connected = false;
        if !connected {
            #[cfg(windows)]
            unsafe { ffi::CloseHandle(handle); }
            continue;
        }
        *shared.handle.lock().unwrap() = Some(handle as isize);
        // Keep the host->worker write handle open while a worker is connected.
        // PeekNamedPipe detects a closed worker (for watchdog restarts) without reading.
        loop {
            if shared.stop.load(Ordering::SeqCst) { break; }
            #[cfg(windows)]
            let alive = unsafe {
                let mut avail: u32 = 0;
                ffi::PeekNamedPipe(handle, std::ptr::null_mut(), 0, std::ptr::null_mut(), &mut avail, std::ptr::null_mut()) != 0
            };
            #[cfg(not(windows))]
            let alive = false;
            if !alive { break; }
            thread::sleep(Duration::from_millis(60));
        }
        {
            let mut guard = shared.handle.lock().unwrap();
            if *guard == Some(handle as isize) { *guard = None; }
        }
        #[cfg(windows)]
        unsafe {
            ffi::DisconnectNamedPipe(handle);
            ffi::CloseHandle(handle);
        }
    }
}

impl PipeEndpoint for RealPipeChannel {
    fn send_line(&self, line: &str) -> bool {
        let mut guard = self.shared.handle.lock().unwrap();
        let Some(raw) = *guard else { return false; };
        let mut payload = line.as_bytes().to_vec();
        payload.push(b'\n');
        #[cfg(windows)]
        unsafe {
            let mut written: u32 = 0;
            let ok = ffi::WriteFile(raw as Handle, payload.as_ptr(), payload.len() as u32, &mut written, std::ptr::null_mut()) != 0;
            if ok && written as usize == payload.len() {
                true
            } else {
                // Broken downstream pipe: let the acceptor create a fresh instance for a restarted worker.
                *guard = None;
                false
            }
        }
        #[cfg(not(windows))]
        {
            let _ = (raw, payload);
            false
        }
    }

    fn latest_pip(&self) -> Option<String> { self.shared.latest_pip.lock().unwrap().clone() }
    fn last_status(&self) -> Option<Value> { self.shared.last_status.lock().unwrap().clone() }
    fn last_checkpoint(&self) -> Option<Value> { self.shared.last_checkpoint.lock().unwrap().clone() }
    fn result(&self) -> Option<String> { self.shared.last_result.lock().unwrap().clone() }
    fn last_event_ms(&self) -> u64 { self.shared.last_event_ms.load(Ordering::Relaxed) }

    fn close(&self) {
        self.shared.stop.store(true, Ordering::SeqCst);
        // Connecting dummy clients unblocks ConnectNamedPipe/ReadFile on both pipes.
        #[cfg(windows)]
        unsafe {
            for suffix in ["-up", "-down"] {
                let full_w = wide(&format!(r"\\.\pipe\{}{}", self.shared.name, suffix));
                let dummy = ffi::CreateFileW(full_w.as_ptr(), 0xC000_0000, 0, std::ptr::null_mut(), 3, 0, std::ptr::null_mut());
                if dummy as isize != INVALID_HANDLE_VALUE && !dummy.is_null() {
                    ffi::CloseHandle(dummy);
                }
            }
        }
        let threads: Vec<JoinHandle<()>> = self.threads.lock().unwrap().drain(..).collect();
        for handle in threads {
            let _ = handle.join();
        }
    }
}

#[cfg(all(test, windows))]
mod pipe_tests {
    use super::*;
    use crate::session_types::PlatformOps;
    use crate::session_win::RealWindowsOps;
    use std::path::Path;
    use std::process::{Command, Stdio};

    #[test]
    fn real_named_pipe_roundtrip_with_python_bridge() {
        let python = std::env::var("APTOOLS_TEST_PYTHON").unwrap_or_else(|_| r"G:\python3.13\python.exe".to_string());
        if !Path::new(&python).is_file() {
            eprintln!("skip: python interpreter not found at {}", python);
            return;
        }
        let ops = RealWindowsOps::new();
        let name = format!("aptools_rs_pipe_test_{}_{}", std::process::id(), now_ms());
        let events = Arc::new(Mutex::new(Vec::<(String, Value)>::new()));
        let events_clone = events.clone();
        let sink: EventSink = Arc::new(move |kind: &str, message: Value| {
            events_clone.lock().unwrap().push((kind.to_string(), message));
        });
        let channel = ops.open_pipe(&name, sink).expect("open pipe");
        let root = Path::new(env!("CARGO_MANIFEST_DIR")).parent().unwrap().to_path_buf();
        let code = "import sys; from engine.automation.backends.session_bridge import SessionBridge\n\
def dbg(x): sys.stderr.write(x + '\\n'); sys.stderr.flush()\n\
dbg('start')\n\
b = SessionBridge(pipe_name=sys.argv[1], config={'session': {'pipe_connect_timeout_sec': 5}})\n\
dbg('connecting')\n\
b.connect()\n\
dbg('connected')\n\
ok = b.send_status('running', task='pipe-test', message='hello-from-python')\n\
dbg('sent ' + str(ok))\n\
cmd = b.poll_command(3.0)\n\
dbg('COMMAND ' + repr(cmd))\n\
b.close()\n\
sys.exit(0 if cmd and cmd.get('cmd') == 'resume' else 3)\n";
        let mut child = Command::new(&python)
            .args(["-X", "utf8", "-c", code, &name])
            .current_dir(&root)
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .spawn()
            .expect("spawn python client");
        let deadline = std::time::Instant::now() + Duration::from_secs(8);
        while std::time::Instant::now() < deadline {
            if channel.last_status().is_some() { break; }
            thread::sleep(Duration::from_millis(30));
        }
        let status = match channel.last_status() {
            Some(status) => status,
            None => {
                let _ = child.kill();
                let output = child.wait_with_output().unwrap();
                channel.close();
                panic!("no status from python bridge; stdout={} stderr={}",
                    String::from_utf8_lossy(&output.stdout), String::from_utf8_lossy(&output.stderr));
            }
        };
        assert_eq!(status["state"], "running");
        assert_eq!(status["message"], "hello-from-python");
        assert!(channel.send_line("{\"cmd\":\"resume\",\"ts\":1}"));
        let deadline = std::time::Instant::now() + Duration::from_secs(8);
        let mut exited = None;
        while std::time::Instant::now() < deadline {
            if let Some(status) = child.try_wait().unwrap() { exited = Some(status); break; }
            thread::sleep(Duration::from_millis(30));
        }
        if exited.is_none() { let _ = child.kill(); }
        let output = child.wait_with_output().unwrap();
        channel.close();
        assert!(exited.map(|s| s.success()).unwrap_or(false),
            "python bridge roundtrip failed: stdout={} stderr={}",
            String::from_utf8_lossy(&output.stdout), String::from_utf8_lossy(&output.stderr));
        assert!(events.lock().unwrap().iter().any(|(kind, _)| kind == "status"));
    }
}
