//! Single-use queue handoff between APtools processes sharing the user database.
use crate::{db::Database, AppState};
use serde::{Deserialize, Serialize};
use serde_json::Value;
use tauri::State;

const KEY: &str = "child_queue_once_v1";

#[derive(Serialize, Deserialize, Clone, Debug)]
pub struct Ticket {
    id: String,
    sid: u32,
    expires: i64,
    phase: String,
    message: String,
    payload: Option<Value>,
}

#[cfg(windows)]
fn sessions() -> (u32, u32) {
    #[link(name = "Wtsapi32")]
    extern "system" {
        fn WTSGetChildSessionId(id: *mut u32) -> i32;
    }
    #[link(name = "Kernel32")]
    extern "system" {
        fn ProcessIdToSessionId(pid: u32, id: *mut u32) -> i32;
    }
    let (mut current, mut child) = (0, 0);
    unsafe {
        if ProcessIdToSessionId(std::process::id(), &mut current) == 0
            || WTSGetChildSessionId(&mut child) == 0
        {
            return (0, 0);
        }
    }
    (current, child)
}
#[cfg(not(windows))]
fn sessions() -> (u32, u32) {
    (0, 0)
}

#[tauri::command]
pub fn child_queue_role() -> bool {
    let (me, child) = sessions();
    me != 0 && me == child
}

#[tauri::command]
pub fn child_queue_exchange(
    state: State<'_, AppState>,
    action: String,
    id: Option<String>,
    sid: Option<u32>,
    payload: Option<Value>,
    message: Option<String>,
) -> Result<Option<Ticket>, String> {
    exchange(
        &state.db,
        sessions(),
        &action,
        id.unwrap_or_default(),
        sid.unwrap_or_default(),
        payload,
        message.unwrap_or_default(),
        chrono::Utc::now().timestamp(),
    )
}

fn exchange(
    db: &Database,
    (me, child): (u32, u32),
    action: &str,
    id: String,
    sid: u32,
    payload: Option<Value>,
    message: String,
    now: i64,
) -> Result<Option<Ticket>, String> {
    let raw = db.load_kv_json(KEY).map_err(|e| e.to_string())?;
    let old: Option<Ticket> = raw
        .as_deref()
        .map(serde_json::from_str)
        .transpose()
        .map_err(|e| e.to_string())?;
    let is_child = me != 0 && me == child;
    let active = |t: &Ticket| t.expires > now && matches!(t.phase.as_str(), "pending" | "claimed");
    let mut ticket = if action == "submit" {
        if me == 0 || is_child || sid == 0 || sid != child || id.is_empty() || payload.is_none() {
            return Err("子会话尚未就绪".into());
        }
        if old.as_ref().is_some_and(|t| active(t) && t.sid == sid) {
            return Err("已有子会话队列正在启动".into());
        }
        Ticket {
            id,
            sid,
            expires: now + 90,
            phase: "pending".into(),
            message: "等待子会话中的 APtools 接收队列".into(),
            payload,
        }
    } else {
        let Some(mut t) = old else { return Ok(None) };
        if action == "claim" {
            if !is_child || child != t.sid || t.phase != "pending" || !active(&t) {
                return Ok(None);
            }
            t.phase = "claimed".into();
            t.expires = now + 300;
            t.message = "正在检查子会话中的游戏".into();
        } else {
            if t.id != id {
                return Ok(None);
            }
            t.payload = None;
            if action == "status" {
                if t.expires <= now && matches!(t.phase.as_str(), "pending" | "claimed") {
                    return Err("子会话启动超时，请检查 APtools 版本、登录状态和游戏画面".into());
                }
                return Ok(Some(t));
            }
            if !active(&t) {
                return Err("启动请求已取消或过期".into());
            }
            if action == "cancel" && !is_child {
                t.phase = "cancelled".into();
            } else if is_child && t.sid == child && t.phase == "claimed" {
                match action {
                    "progress" => (),
                    "started" | "failed" => t.phase = action.into(),
                    _ => return Err("无效的队列操作".into()),
                }
            } else {
                return Err("子会话已变化".into());
            }
            t.message = message;
        }
        t
    };
    let mut saved = ticket.clone();
    if action != "submit" {
        saved.payload = None
    } else {
        ticket.payload = None
    }
    let json = serde_json::to_string(&saved).map_err(|e| e.to_string())?;
    if !db
        .replace_child_ticket(KEY, raw.as_deref(), &json)
        .map_err(|e| e.to_string())?
    {
        return Err("子会话请求状态已变化".into());
    }
    Ok(Some(ticket))
}

#[test]
fn single_consumer_and_expiry() {
    let db = Database::open_in_memory().unwrap();
    let call = |me, action: &str, now| {
        exchange(
            &db,
            (me, 7),
            action,
            "test".into(),
            7,
            Some(serde_json::json!({"items":[1]})),
            String::new(),
            now,
        )
    };
    assert!(call(1, "submit", 0).unwrap().unwrap().payload.is_none());
    assert!(call(1, "claim", 1).unwrap().is_none());
    assert!(call(7, "claim", 1).unwrap().unwrap().payload.is_some());
    assert!(call(7, "claim", 2).unwrap().is_none());
    assert!(call(1, "submit", 3).is_err());
    assert!(call(1, "started", 4).is_err());
    call(1, "cancel", 5).unwrap();
    assert!(call(7, "started", 6).is_err());
    call(1, "submit", 7).unwrap();
    assert!(call(7, "claim", 98).unwrap().is_none());
    call(1, "submit", 99).unwrap();
    call(7, "claim", 100).unwrap();
    call(7, "started", 101).unwrap();
    assert_eq!(call(1, "status", 102).unwrap().unwrap().phase, "started");
}

#[tauri::command]
pub async fn child_queue_ready(
    app: tauri::AppHandle,
    state: State<'_, AppState>,
    hwnd: isize,
    id: String,
    new_client: bool,
) -> Result<String, String> {
    let db_path = state.data_dir.join("aptools.db");
    if !child_queue_role()
        || !crate::window_mgr::list_windows().iter().any(|w| {
            w.hwnd == hwnd
                && matches!(
                    w.process_name.to_ascii_lowercase().as_str(),
                    "azurpromilia.exe" | "azurpromiliajp.exe" | "azurpromiliatw.exe"
                )
        })
    {
        return Err("子会话游戏窗口已失效".into());
    }
    tauri::async_runtime::spawn_blocking(move || {
        let script =
            crate::runtime_paths::resolve_engine_file(Some(&app), "child_session/queue_ready.py")?;
        let mut cmd =
            std::process::Command::new(crate::runtime_paths::resolve_python_exe(Some(&app)));
        #[cfg(windows)]
        {
            use std::os::windows::process::CommandExt;
            cmd.creation_flags(0x08000000);
        }
        cmd.args(["-X", "utf8", "-B"])
            .arg(script)
            .arg(hwnd.to_string());
        if new_client {
            cmd.arg(db_path).arg(id);
        }
        let mut probe = cmd
            .stdout(std::process::Stdio::null())
            .stderr(std::process::Stdio::piped())
            .spawn()
            .map_err(|e| e.to_string())?;
        let deadline = std::time::Instant::now() + std::time::Duration::from_secs(30);
        while probe.try_wait().map_err(|e| e.to_string())?.is_none() {
            if std::time::Instant::now() >= deadline {
                let _ = probe.kill();
                let _ = probe.wait();
                return Err("游戏画面检测超时".into());
            }
            std::thread::sleep(std::time::Duration::from_millis(100));
        }
        let out = probe.wait_with_output().map_err(|e| e.to_string())?;
        match out.status.code() {
            Some(0) => Ok("ready".into()),
            Some(2) => Ok("waiting".into()),
            Some(3) => Ok("entered".into()),
            _ => Err(format!(
                "游戏画面检测失败：{}",
                String::from_utf8_lossy(&out.stderr)
            )),
        }
    })
    .await
    .map_err(|e| e.to_string())?
}
