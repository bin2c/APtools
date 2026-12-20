//! Public data contracts and capability resolution for the graded session manager.

use serde::{Deserialize, Serialize};
use serde_json::Value;
use std::sync::atomic::{AtomicU32, Ordering};
use std::sync::Arc;
use std::time::{SystemTime, UNIX_EPOCH};

pub type EventSink = Arc<dyn Fn(&str, Value) + Send + Sync>;
pub type ManagerEventSink = Arc<dyn Fn(Value) + Send + Sync>;

pub fn now_ms() -> u64 {
    SystemTime::now().duration_since(UNIX_EPOCH).map(|d| d.as_millis() as u64).unwrap_or(0)
}

static ID_SEQ: AtomicU32 = AtomicU32::new(1);
pub fn new_session_id() -> String {
    format!("{}-{}", now_ms(), ID_SEQ.fetch_add(1, Ordering::Relaxed))
}

#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct EnvInfo {
    pub os_label: String,
    pub edition: String,
    pub build: u32,
    pub is_admin: bool,
    pub screen_width: i32,
    pub screen_height: i32,
    pub dpi_scale: f64,
    pub virtual_display: bool,
    pub virtual_devices: Vec<String>,
    pub monitor_count: u32,
}

#[derive(Clone, Debug, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct LevelCapability {
    pub level: String,
    pub available: bool,
    pub label: String,
    pub reason: String,
}

#[derive(Clone, Debug, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct CapabilityReport {
    pub env: EnvInfo,
    pub l1_available: bool,
    pub l1_source: String,
    pub l2_supported: bool,
    pub l3_eligible: bool,
    pub l3_reason: String,
    pub levels: Vec<LevelCapability>,
    pub recommended_level: String,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord, Serialize, Deserialize)]
pub enum Level {
    L0,
    L1,
    L2,
    L3,
}

impl Level {
    pub fn as_str(self) -> &'static str {
        match self { Level::L0 => "L0", Level::L1 => "L1", Level::L2 => "L2", Level::L3 => "L3" }
    }
    /// Plain Chinese display name; all user-facing messages must use this instead of the code.
    pub fn display_name(self) -> &'static str {
        match self {
            Level::L0 => "前台托管",
            Level::L1 => "窗口级软后台",
            Level::L2 => "隔离桌面",
            Level::L3 => "独立子会话",
        }
    }
    pub fn parse(text: &str) -> Option<Level> {
        match text.trim().to_ascii_uppercase().as_str() {
            "L0" | "0" => Some(Level::L0),
            "L1" | "1" => Some(Level::L1),
            "L2" | "2" => Some(Level::L2),
            "L3" | "3" => Some(Level::L3),
            _ => None,
        }
    }
    pub fn next_lower(self) -> Option<Level> {
        match self { Level::L3 => Some(Level::L2), Level::L2 => Some(Level::L1), Level::L1 => Some(Level::L0), Level::L0 => None }
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub enum SessionState {
    Starting,
    Running,
    Paused,
    Manual,
    Stopping,
    Stopped,
    Finished,
    Crashed,
    Recovering,
    Error,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", default)]
pub struct LaunchSpec {
    pub program: String,
    pub args: Vec<String>,
    pub cwd: String,
    pub desktop: Option<String>,
    pub subsession: bool,
    pub helper_script: Option<String>,
    pub pid_file: Option<String>,
    pub log_path: Option<String>,
}

impl Default for LaunchSpec {
    fn default() -> Self {
        Self { program: String::new(), args: Vec::new(), cwd: String::new(), desktop: None, subsession: false, helper_script: None, pid_file: None, log_path: None }
    }
}

#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct SessionInfo {
    pub id: String,
    pub task: String,
    pub state: SessionState,
    pub level: String,
    pub requested_level: String,
    pub pid: Option<u32>,
    pub helper_pid: Option<u32>,
    pub hwnd: Option<u64>,
    pub desktop_name: Option<String>,
    pub pipe_name: Option<String>,
    pub created_at_ms: u64,
    pub updated_at_ms: u64,
    pub restart_count: u32,
    pub last_status: Option<Value>,
    pub last_checkpoint: Option<Value>,
    pub error: Option<String>,
    pub fallback_reason: Option<String>,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct SessionManifest {
    pub id: String,
    pub pid: Option<u32>,
    pub helper_pid: Option<u32>,
    pub desktop_name: Option<String>,
    pub pipe_name: Option<String>,
    pub level: String,
    pub created_at_ms: u64,
    pub owner_pid: u32,
}

pub trait PipeEndpoint: Send + Sync {
    fn send_line(&self, line: &str) -> bool;
    fn latest_pip(&self) -> Option<String>;
    fn last_status(&self) -> Option<Value>;
    fn last_checkpoint(&self) -> Option<Value>;
    fn result(&self) -> Option<String>;
    fn last_event_ms(&self) -> u64;
    fn close(&self);
}

pub trait PlatformOps: Send + Sync {
    fn env_info(&self) -> EnvInfo;
    fn l2_supported(&self) -> bool { true }
    fn helper_available(&self) -> bool { false }
    fn create_desktop(&self, name: &str) -> Result<usize, String>;
    fn close_desktop(&self, handle: usize);
    fn close_desktop_by_name(&self, name: &str) -> bool { let _ = name; false }
    fn launch(&self, spec: &LaunchSpec) -> Result<u32, String>;
    fn terminate(&self, pid: u32) -> Result<(), String>;
    fn is_alive(&self, pid: u32) -> bool;
    fn open_pipe(&self, name: &str, on_event: EventSink) -> Result<Arc<dyn PipeEndpoint>, String>;
    fn bring_to_foreground(&self, hwnd: Option<u64>) -> Result<bool, String> { let _ = hwnd; Ok(false) }
}

/// Resolve requested/auto level to an ordered candidate list (highest first).
/// All user-facing fallback reasons use Chinese display names, never internal codes.
pub fn resolve_candidates(requested: &str, caps: &CapabilityReport) -> (Vec<Level>, Option<String>) {
    let trimmed = requested.trim();
    let auto = trimmed.is_empty() || trimmed.eq_ignore_ascii_case("auto");
    let desired = if auto {
        Level::parse(&caps.recommended_level).unwrap_or(Level::L0)
    } else {
        Level::parse(trimmed).unwrap_or_else(|| Level::parse(&caps.recommended_level).unwrap_or(Level::L0))
    };
    let available = |level: Level| -> bool {
        match level {
            Level::L0 => true,
            Level::L1 => caps.l1_available,
            Level::L2 => caps.l2_supported,
            Level::L3 => caps.l3_eligible,
        }
    };
    let mut out = Vec::new();
    let mut current = Some(desired);
    let mut reason = None;
    if !auto && !available(desired) {
        reason = Some(format!("{} 当前不可用，已自动降级", desired.display_name()));
    }
    while let Some(level) = current {
        // Keep every lower available level as a runtime fallback candidate.
        if available(level) { out.push(level); }
        current = level.next_lower();
    }
    if out.is_empty() { out.push(Level::L0); }
    (out, reason)
}
