use serde::{Deserialize, Serialize};

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct GameWindowInfo {
    pub hwnd: isize,
    pub title: String,
    pub process_name: String,
    pub pid: u32,
    pub width: i32,
    pub height: i32,
    pub is_minimized: bool,
    pub is_recommended: bool,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct WindowStatusSnapshot {
    pub bound: bool,
    pub hwnd: Option<isize>,
    pub title: Option<String>,
    pub process_name: Option<String>,
    pub width: i32,
    pub height: i32,
    pub is_alive: bool,
    pub is_minimized: bool,
}

fn default_active_uid() -> String {
    "default".to_string()
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct AppSettings {
    pub theme: String,
    pub always_on_top: bool,
    pub window_opacity: f64,
    pub click_through: bool,
    pub low_power_mode: bool,
    pub close_to_tray: bool,
    #[serde(default)]
    pub remember_close_choice: bool,
    #[serde(default = "default_true")]
    pub auto_check_update: bool,
    #[serde(default = "default_true")]
    pub auto_update: bool,
    pub update_channel: String,
    pub update_mirror: String,
    pub gitee_mirror_url: String,
    pub capture_backend: String,
    pub star_monitor_threshold: f64,
    pub star_monitor_cooldown_sec: u32,
    pub alarm_volume: u8,
    pub quiet_hours_enabled: bool,
    pub quiet_hours_start: String,
    pub quiet_hours_end: String,
    pub hotkey_overlay: String,
    pub hotkey_follow: String,
    pub hotkey_emergency_stop: String,
    #[serde(default)]
    pub custom_launcher_path: String,
    #[serde(default = "default_active_uid")]
    pub active_uid: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct GameLauncherOption {
    pub id: String,
    pub name: String,
    pub kind: String,
    pub target: String,
    pub source: String,
    pub exists: bool,
}

impl Default for AppSettings {
    fn default() -> Self {
        Self {
            theme: "light".to_string(),
            always_on_top: false,
            window_opacity: 1.0,
            click_through: false,
            low_power_mode: false,
            close_to_tray: true,
            remember_close_choice: false,
            auto_check_update: true,
            auto_update: true,
            update_channel: "stable".to_string(),
            update_mirror: "auto".to_string(),
            gitee_mirror_url: String::new(),
            capture_backend: "wgc".to_string(),
            star_monitor_threshold: 0.83,
            star_monitor_cooldown_sec: 15,
            alarm_volume: 80,
            quiet_hours_enabled: false,
            quiet_hours_start: "00:00".to_string(),
            quiet_hours_end: "07:00".to_string(),
            hotkey_overlay: "F10".to_string(),
            hotkey_follow: "F9".to_string(),
            hotkey_emergency_stop: "F12".to_string(),
            custom_launcher_path: String::new(),
            active_uid: default_active_uid(),
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct AccountProfileSummary {
    pub uid: String,
    pub label: String,
    pub is_active: bool,
    pub kibo_count: usize,
    pub gacha_count: usize,
    pub star_count: u32,
    pub stamina_value: Option<i32>,
    pub updated_at: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct AlarmRule {
    pub id: String,
    pub name: String,
    pub category: String,
    pub enabled: bool,
    pub trigger_value: String,
    pub sound_file: String,
    pub repeat_count: u8,
    pub volume: u8,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct StarMonitorState {
    pub enabled: bool,
    pub alert_active: bool,
    pub today_count: u32,
    pub last_detected_at: Option<String>,
    pub last_confidence: Option<f64>,
    pub last_region: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct UpdateCheckResult {
    pub current_version: String,
    pub latest_version: String,
    pub has_update: bool,
    pub source: String,
    pub data_pack_version: String,
    pub checked_at: String,
    pub notes: String,
    pub channel: String,
    pub download_url: String,
    pub download_size: u64,
    pub sha256: String,
    pub published_at: String,
    pub min_version: String,
    /// 是否提供从当前版本出发的增量包
    pub patch_available: bool,
    pub patch_from_version: String,
    pub patch_url: String,
    pub patch_size: u64,
    pub patch_sha256: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct UpdateDownloadResult {
    pub path: String,
    pub bytes: u64,
    pub sha256: String,
    /// 清单里带了 sha256 且校验通过时为 true。
    pub verified: bool,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct MinimapCircleInfo {
    pub cx_norm: f64,
    pub cy_norm: f64,
    pub r_norm_x: f64,
    pub r_norm_y: f64,
    pub world_radius: f64,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct BigMapViewInfo {
    pub open: bool,
    #[serde(default)]
    pub region: Option<String>,
    #[serde(default)]
    pub center_x: Option<f64>,
    #[serde(default)]
    pub center_y: Option<f64>,
    #[serde(default)]
    pub world_span_x: Option<f64>,
    #[serde(default)]
    pub world_span_y: Option<f64>,
    #[serde(default)]
    pub inliers: Option<u32>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct LivePositionSnapshot {
    pub running: bool,
    pub state: String,
    pub message: String,
    pub capture_mode: String,
    pub region: Option<String>,
    pub x: Option<f64>,
    pub y: Option<f64>,
    pub heading: Option<f64>,
    pub confidence: Option<f64>,
    pub sampled_at: Option<f64>,
    #[serde(default)]
    pub hwnd: Option<isize>,
    #[serde(default)]
    pub minimap: Option<MinimapCircleInfo>,
    #[serde(default)]
    pub big_map: Option<BigMapViewInfo>,
}

impl Default for LivePositionSnapshot {
    fn default() -> Self {
        Self {
            running: false,
            state: "idle".to_string(),
            message: "未开启坐标同步".to_string(),
            capture_mode: String::new(),
            region: None,
            x: None,
            y: None,
            heading: None,
            confidence: None,
            sampled_at: None,
            hwnd: None,
            minimap: None,
            big_map: None,
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct RouteLine {
    pub id: String,
    pub color: String,
    pub points: Vec<[f64; 2]>,
    #[serde(default)]
    pub recorded: bool,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct CustomRouteMap {
    pub id: String,
    pub name: String,
    pub region: String,
    pub routes: Vec<RouteLine>,
    pub updated_at: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct CoverageStroke {
    pub x: f64,
    pub y: f64,
    pub radius_m: f64,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct MapCoverageData {
    pub region: String,
    pub game_day: String,
    pub mount_radius: f64,
    pub strokes: Vec<CoverageStroke>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct ExportMapResult {
    pub png_path: String,
    pub json_path: Option<String>,
    pub export_dir: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct GachaRecord {
    pub uid: String,
    pub record_id: String,
    pub reward_index: i32,
    pub gacha_type: i32,
    pub pool_id: i32,
    pub pool_name: String,
    pub item_type: i32,
    pub item_id: i32,
    pub item_name: String,
    pub stars: i32,
    pub pulled_at_unix: i64,
    pub display_time_utc8: String,
    pub source: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct GachaAccountSummary {
    pub uid: String,
    pub total_count: usize,
    pub five_star_count: usize,
    pub latest_time_utc8: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct GachaImportResult {
    pub uid: String,
    pub inserted: usize,
    pub skipped: usize,
    pub total_in_account: usize,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct LocalBackupFile {
    pub file_name: String,
    pub full_path: String,
    pub size_bytes: u64,
    pub modified_at: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct GachaHelperInfo {
    pub installed: bool,
    pub exe_path: String,
    pub backup_dir: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct GachaOcrStatus {
    pub running: bool,
    pub state: String,
    pub page: u32,
    pub collected: usize,
    pub message: String,
}

impl Default for GachaOcrStatus {
    fn default() -> Self {
        Self {
            running: false,
            state: "idle".to_string(),
            page: 0,
            collected: 0,
            message: "未开启 OCR 采集".to_string(),
        }
    }
}

fn default_true() -> bool {
    true
}

fn default_fifty() -> u32 {
    50
}

fn default_five() -> u32 {
    5
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct KiboProgressEntry {
    pub kibo_id: String,
    pub skill_casts: u32,
    pub target_casts: u32,
    pub shiny_owned: bool,
    pub pinned: bool,
    #[serde(default)]
    pub codex_no: String,
    #[serde(default)]
    pub name: String,
    #[serde(default)]
    pub rank_label: String,
    #[serde(default = "default_true")]
    pub unlocked: bool,
    #[serde(default = "default_fifty")]
    pub skill_mission_target: u32,
    #[serde(default)]
    pub star_bond_count: u32,
    #[serde(default = "default_five")]
    pub star_bond_target: u32,
    #[serde(default)]
    pub level_current: u32,
    #[serde(default)]
    pub level_target: u32,
    #[serde(default)]
    pub potential_count: u32,
    #[serde(default)]
    pub potential_target: u32,
    #[serde(default)]
    pub potential_rank: String,
    #[serde(default)]
    pub updated_at: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct KiboCodexScanStatus {
    pub running: bool,
    pub state: String,
    pub scanned: usize,
    pub message: String,
}

impl Default for KiboCodexScanStatus {
    fn default() -> Self {
        Self {
            running: false,
            state: "idle".to_string(),
            scanned: 0,
            message: "待命".to_string(),
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct StaminaProfile {
    pub current_value: i32,
    pub max_value: i32,
    pub regen_seconds: i32,
    pub anchor_utc_ms: i64,
    pub alert_threshold: i32,
    pub lead_minutes: i32,
    pub alert_enabled: bool,
}

impl Default for StaminaProfile {
    fn default() -> Self {
        Self {
            current_value: 150,
            max_value: 300,
            regen_seconds: 360,
            anchor_utc_ms: chrono::Utc::now().timestamp_millis(),
            alert_threshold: 280,
            lead_minutes: 30,
            alert_enabled: true,
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct StaminaSyncStatus {
    pub running: bool,
    pub state: String, // idle | waiting | watching | calibrated | error
    pub message: String,
    pub capture_mode: String,
    pub last_detected_value: Option<i32>,
    pub max_value: i32,
    pub last_raw_text: Option<String>,
    pub calibrated_at_ms: Option<i64>,
}

impl Default for StaminaSyncStatus {
    fn default() -> Self {
        Self {
            running: false,
            state: "idle".to_string(),
            message: "等待检测到游戏窗口后自动校准体力".to_string(),
            capture_mode: String::new(),
            last_detected_value: None,
            max_value: 300,
            last_raw_text: None,
            calibrated_at_ms: None,
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct WeeklyResourceSnapshot {
    pub week_key: String,
    pub remnant_remaining: i32,
    pub remnant_total: i32,
    pub blue_keystones: i32,
    pub gold_keystones: i32,
    pub commission_hotkey: String,
    pub updated_at_ms: i64,
    pub last_note: String,
    #[serde(default)]
    pub account_name: Option<String>,
    pub account_level: Option<i32>,
    pub account_exp: Option<i32>,
    pub account_exp_max: Option<i32>,
    pub home_level: Option<i32>,
}

impl WeeklyResourceSnapshot {
    pub fn default_for_week(week_key: &str) -> Self {
        Self {
            week_key: week_key.to_string(),
            remnant_remaining: 3,
            remnant_total: 3,
            blue_keystones: 0,
            gold_keystones: 0,
            commission_hotkey: "F1".to_string(),
            updated_at_ms: 0,
            last_note: String::new(),
            account_name: None,
            account_level: None,
            account_exp: None,
            account_exp_max: None,
            home_level: None,
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct ResourceUpdateResult {
    pub ok: bool,
    pub message: String,
    pub stamina_profile: StaminaProfile,
    pub weekly_resources: WeeklyResourceSnapshot,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct ScheduleTask {
    pub id: String,
    pub title: String,
    pub cadence: String, // "daily" | "weekly"
    pub completed_period: Option<String>,
    pub sort_order: i32,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct AutoTaskCheckpoint {
    pub task_id: String,
    pub task_name: String,
    pub step_index: u32,
    pub total_steps: u32,
    pub state: String,
    pub detail: String,
    pub updated_at: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct AutoTaskStatus {
    pub running: bool,
    pub fsm_state: String, // IDLE | PREFLIGHT | RUNNING | L1_RETRY | L2_RECOVER | SUSPENDED_CHECKPOINT | DONE | ERROR
    pub active_task_id: Option<String>,
    pub active_task_name: Option<String>,
    pub step_index: u32,
    pub total_steps: u32,
    pub retry_count: u32,
    pub recovery_count: u32,
    pub background_mode: bool,
    pub message: String,
    pub last_screenshot_path: Option<String>,
    pub logs: Vec<String>,
}

impl Default for AutoTaskStatus {
    fn default() -> Self {
        Self {
            running: false,
            fsm_state: "IDLE".to_string(),
            active_task_id: None,
            active_task_name: None,
            step_index: 0,
            total_steps: 0,
            retry_count: 0,
            recovery_count: 0,
            background_mode: true,
            message: "就绪".to_string(),
            last_screenshot_path: None,
            logs: Vec::new(),
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct DiagnosticExportResult {
    pub file_path: String,
    pub dir_path: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct StarCalendarDayEntry {
    pub game_day: String,
    pub count: u32,
    pub auto_count: u32,
    pub manual_count: u32,
    pub last_region: Option<String>,
    pub last_detected_at: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct StarMapMarker {
    pub id: i64,
    pub uid: String,
    pub game_day: String,
    pub region: String,
    pub x: f64,
    pub y: f64,
    pub score: f64,
    pub route_id: String,
    pub route_name: String,
    pub detected_at: String,
    #[serde(default)]
    pub evidence_path: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct StarSnapshotDirInfo {
    pub path: String,
    pub default_path: String,
    pub is_custom: bool,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct StarCalendarSnapshot {
    pub id: i64,
    pub uid: String,
    pub game_day: String,
    pub region: String,
    pub marker_count: u32,
    pub file_path: String,
    pub route_name: String,
    pub created_at: String,
}
