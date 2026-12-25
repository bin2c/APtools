//! Star-map markers, dated snapshot metadata and safe snapshot-file access.

use crate::db::current_game_day_bjt;
use crate::models::{StarCalendarSnapshot, StarMapMarker, StarSnapshotDirInfo};
use crate::AppState;
use base64::Engine as _;
use serde_json::Value;
use std::path::{Path, PathBuf};
use tauri::{AppHandle, Emitter, Manager, State};

fn default_snapshot_root(state: &AppState) -> PathBuf {
    state.data_dir.join("star_snapshots")
}

fn snapshot_root(state: &AppState) -> PathBuf {
    if let Some(custom) = state.db.get_star_snapshot_dir() {
        let p = PathBuf::from(custom);
        if p.is_absolute() {
            return p;
        }
    }
    default_snapshot_root(state)
}

fn string_field(value: &Value, key: &str) -> String {
    value.get(key).and_then(Value::as_str).unwrap_or("").trim().to_string()
}

fn number_field(value: &Value, key: &str) -> Option<f64> {
    value.get(key).and_then(Value::as_f64).filter(|n| n.is_finite())
}

/// Resolve a requested snapshot path and prove it stays inside the snapshot root.
pub fn resolve_snapshot_path(root: &Path, file_path: &str) -> Result<PathBuf, String> {
    if file_path.trim().is_empty() {
        return Err("快照路径不能为空".into());
    }
    let root_canon = std::fs::canonicalize(root).map_err(|_| "快照目录不存在".to_string())?;
    let requested = Path::new(file_path);
    let candidate = if requested.is_absolute() { requested.to_path_buf() } else { root_canon.join(requested) };
    let canonical = std::fs::canonicalize(&candidate).map_err(|_| "快照文件不存在".to_string())?;
    if !canonical.starts_with(&root_canon) {
        return Err("快照路径无效".into());
    }
    if !canonical.is_file() {
        return Err("快照路径不是文件".into());
    }
    let is_png = canonical
        .extension()
        .and_then(|ext| ext.to_str())
        .map(|ext| ext.eq_ignore_ascii_case("png"))
        .unwrap_or(false);
    if !is_png {
        return Err("仅支持读取星彩地图快照".into());
    }
    Ok(canonical)
}

pub fn read_snapshot_data_url_at(root: &Path, file_path: &str) -> Result<String, String> {
    let canonical = resolve_snapshot_path(root, file_path)?;
    let bytes = std::fs::read(&canonical).map_err(|err| format!("读取快照失败: {err}"))?;
    if bytes.is_empty() {
        return Err("快照文件为空".into());
    }
    Ok(format!("data:image/png;base64,{}", base64::engine::general_purpose::STANDARD.encode(bytes)))
}

#[tauri::command]
pub fn list_star_map_markers(
    state: State<'_, AppState>,
    game_day: Option<String>,
) -> Result<Vec<StarMapMarker>, String> {
    let uid = state.db.get_active_uid();
    let day = game_day.as_deref().map(str::trim).filter(|s| !s.is_empty());
    let today = current_game_day_bjt();
    let mut markers = state.db.list_star_map_markers_for_uid(&uid, day).map_err(|e| e.to_string())?;
    markers.retain(|marker| marker.game_day == today);
    Ok(markers)
}

#[tauri::command]
pub fn clear_star_map_markers(
    state: State<'_, AppState>,
    game_day: Option<String>,
) -> Result<u32, String> {
    let uid = state.db.get_active_uid();
    let day = game_day.as_deref().map(str::trim).filter(|s| !s.is_empty());
    state
        .db
        .clear_star_map_markers_for_uid(&uid, day)
        .map(|count| count.min(u32::MAX as usize) as u32)
        .map_err(|e| e.to_string())
}

#[tauri::command]
pub fn restore_star_map_markers(
    app: AppHandle,
    state: State<'_, AppState>,
    markers: Vec<StarMapMarker>,
) -> Result<u32, String> {
    let uid = state.db.get_active_uid();
    let restored = state
        .db
        .restore_star_map_markers_for_uid(&uid, &markers)
        .map(|count| count.min(u32::MAX as usize) as u32)
        .map_err(|e| e.to_string())?;
    let _ = app.emit("star-map-markers-updated", serde_json::json!({ "restored": restored }));
    Ok(restored)
}

#[tauri::command]
pub fn list_star_calendar_snapshots(
    state: State<'_, AppState>,
    game_day: Option<String>,
) -> Result<Vec<StarCalendarSnapshot>, String> {
    let uid = state.db.get_active_uid();
    let day = game_day.as_deref().map(str::trim).filter(|s| !s.is_empty());
    state.db.list_star_calendar_snapshots_for_uid(&uid, day).map_err(|e| e.to_string())
}

#[tauri::command]
pub fn read_star_snapshot_data_url(
    state: State<'_, AppState>,
    file_path: String,
) -> Result<String, String> {
    let primary = snapshot_root(&state);
    if let Ok(url) = read_snapshot_data_url_at(&primary, &file_path) {
        return Ok(url);
    }
    let fallback = default_snapshot_root(&state);
    if fallback != primary {
        if let Ok(url) = read_snapshot_data_url_at(&fallback, &file_path) {
            return Ok(url);
        }
    }
    read_snapshot_data_url_at(&primary, &file_path)
}

#[tauri::command]
pub fn get_star_snapshot_dir(state: State<'_, AppState>) -> Result<StarSnapshotDirInfo, String> {
    let default_dir = default_snapshot_root(&state);
    let custom = state.db.get_star_snapshot_dir();
    let is_custom = custom.is_some();
    let active = snapshot_root(&state);
    Ok(StarSnapshotDirInfo {
        path: active.to_string_lossy().to_string(),
        default_path: default_dir.to_string_lossy().to_string(),
        is_custom,
    })
}

#[tauri::command]
pub fn set_star_snapshot_dir(
    state: State<'_, AppState>,
    dir_path: Option<String>,
) -> Result<StarSnapshotDirInfo, String> {
    let cleaned = dir_path.as_deref().map(str::trim).filter(|s| !s.is_empty());
    if let Some(p) = cleaned {
        let candidate = PathBuf::from(p);
        if !candidate.is_absolute() {
            return Err("请输入完整的绝对文件夹路径（例如 D:\\APtools_Snapshots）".into());
        }
        std::fs::create_dir_all(&candidate).map_err(|err| format!("无法创建目标文件夹: {err}"))?;
    }
    state.db.set_star_snapshot_dir(cleaned).map_err(|e| e.to_string())?;
    get_star_snapshot_dir(state)
}

#[tauri::command]
pub fn pick_star_snapshot_dir(state: State<'_, AppState>) -> Result<Option<StarSnapshotDirInfo>, String> {
    #[cfg(windows)]
    {
        let current = snapshot_root(&state).to_string_lossy().replace('\'', "''");
        let ps = format!(
            "Add-Type -AssemblyName System.Windows.Forms; \
             $dlg = New-Object System.Windows.Forms.FolderBrowserDialog; \
             $dlg.Description = '选择星彩日历快照存放文件夹'; \
             $dlg.SelectedPath = '{}'; \
             if ($dlg.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) {{ Write-Output $dlg.SelectedPath }}",
            current
        );
        let out = std::process::Command::new("powershell")
            .args(["-NoProfile", "-STA", "-Command", &ps])
            .output()
            .map_err(|err| format!("打开文件夹选择器失败: {err}"))?;
        let chosen = String::from_utf8_lossy(&out.stdout).trim().to_string();
        if chosen.is_empty() {
            return Ok(None);
        }
        let info = set_star_snapshot_dir(state, Some(chosen))?;
        return Ok(Some(info));
    }
    #[cfg(not(windows))]
    {
        let _ = state;
        Ok(None)
    }
}

#[tauri::command]
pub fn open_star_snapshots_dir(state: State<'_, AppState>) -> Result<String, String> {
    let dir = snapshot_root(&state);
    std::fs::create_dir_all(&dir).map_err(|err| format!("创建快照目录失败: {err}"))?;
    #[cfg(windows)]
    {
        std::process::Command::new("explorer")
            .arg(&dir)
            .spawn()
            .map_err(|err| format!("打开快照目录失败: {err}"))?;
    }
    Ok(dir.to_string_lossy().to_string())
}

pub fn start_record_expiry_timer(app: AppHandle) {
    std::thread::spawn(move || {
        let mut last_game_day = String::new();
        loop {
            let Some(state) = app.try_state::<AppState>() else {
                break;
            };
            let today = current_game_day_bjt();
            if today != last_game_day
                && state.db.clear_stale_map_coverage(&today).is_ok()
                && state.db.purge_expired_star_map_markers(&today).is_ok()
            {
                if let Ok(mut monitor) = state.star_monitor.lock() {
                    if let Ok(count) = state.db.count_star_detections_for_day(&today) {
                        monitor.today_count = count;
                        let _ = app.emit("star-monitor-count-updated", count);
                        let _ = app.emit("map-coverage-day-changed", &today);
                        let _ = app.emit("star-map-markers-updated", ());
                        last_game_day = today;
                    }
                }
            }
            std::thread::sleep(std::time::Duration::from_secs(2));
        }
    });
}

pub(crate) fn handle_shiny_alert(app: &AppHandle, state: &AppState, message: &Value) {
    let region = string_field(message, "region");
    let (Some(x), Some(y)) = (number_field(message, "mapX"), number_field(message, "mapY")) else {
        return;
    };
    if region.is_empty() {
        return;
    }
    let uid = state.db.get_active_uid();
    let score = number_field(message, "score").unwrap_or(0.0);
    let route_id = string_field(message, "routeId");
    let route_name = string_field(message, "routeName");
    let task_type = string_field(message, "taskType");
    let detected_at = string_field(message, "detectedAt");
    let evidence_path = string_field(message, "evidencePath");
    let is_shiny_task = task_type.eq_ignore_ascii_case("shiny")
        || route_id.to_ascii_lowercase().contains("shiny")
        || route_name.contains("刷闪")
        || route_name.contains("灭族");
    match state.db.insert_star_map_marker_with_evidence(
        &uid, &region, x, y, score, &route_id, &route_name, &detected_at, &evidence_path,
    ) {
        Ok(Some(marker)) => {
            if !evidence_path.is_empty() {
                let root = snapshot_root(state);
                let fallback = default_snapshot_root(state);
                if let Ok(canonical) = resolve_snapshot_path(&root, &evidence_path)
                    .or_else(|_| resolve_snapshot_path(&fallback, &evidence_path))
                {
                    let prefix = if is_shiny_task { "[刷闪完成]" } else { "[扫图]" };
                    let label = if route_name.is_empty() {
                        format!("{prefix} 星彩证据截图")
                    } else if route_name.starts_with("[刷闪完成]") || route_name.starts_with("[扫图]") {
                        format!("{route_name} · 星彩证据截图")
                    } else {
                        format!("{prefix} {route_name} · 星彩证据截图")
                    };
                    let path_text = canonical
                        .to_string_lossy()
                        .strip_prefix(r"\\?\")
                        .map(|s| s.to_string())
                        .unwrap_or_else(|| canonical.to_string_lossy().to_string());
                    if let Ok(snapshot) = state.db.upsert_star_calendar_snapshot_for_uid(
                        &uid, &marker.game_day, &region, 1, &path_text, &label, &marker.detected_at,
                    ) {
                        let _ = app.emit("star-calendar-snapshots-updated", serde_json::json!({ "snapshot": snapshot }));
                    }
                }
            }
            let payload = serde_json::json!({
                "gameDay": marker.game_day,
                "marker": marker,
                "region": region,
            });
            let _ = app.emit("star-map-markers-updated", payload);
        }
        Ok(None) => {}
        Err(err) => eprintln!("保存星彩标记失败: {err}"),
    }
}

fn handle_snapshot_event(app: &AppHandle, state: &AppState, message: &Value) {
    let file_path = string_field(message, "filePath");
    if file_path.is_empty() {
        return;
    }
    let root = snapshot_root(state);
    let Ok(canonical) = resolve_snapshot_path(&root, &file_path) else {
        return;
    };
    let uid = state.db.get_active_uid();
    let game_day = string_field(message, "gameDay");
    let region = string_field(message, "region");
    let route_name = string_field(message, "routeName");
    let created_at = string_field(message, "createdAt");
    let marker_count = message
        .get("markerCount")
        .and_then(Value::as_u64)
        .unwrap_or(0)
        .min(u32::MAX as u64) as u32;
    let path_text = canonical
        .to_string_lossy()
        .strip_prefix(r"\\?\")
        .map(|s| s.to_string())
        .unwrap_or_else(|| canonical.to_string_lossy().to_string());
    match state.db.upsert_star_calendar_snapshot_for_uid(
        &uid, &game_day, &region, marker_count, &path_text, &route_name, &created_at,
    ) {
        Ok(snapshot) => {
            let _ = app.emit("star-calendar-snapshots-updated", serde_json::json!({ "snapshot": snapshot }));
        }
        Err(err) => eprintln!("保存星彩地图快照记录失败: {err}"),
    }
}

/// Called from the session event sink for every worker message.
pub fn handle_automation_event(app: &AppHandle, event: &Value) {
    let Some(state) = app.try_state::<AppState>() else {
        return;
    };
    let message = event.get("message").unwrap_or(event);
    let kind = event
        .get("messageType")
        .and_then(Value::as_str)
        .or_else(|| message.get("type").and_then(Value::as_str))
        .unwrap_or("");
    match kind {
        "alert" => {
            if message.get("kind").and_then(Value::as_str) == Some("shiny_found") {
                handle_shiny_alert(app, state.inner(), message);
            }
        }
        "log" if message.get("ev").and_then(Value::as_str) == Some("map_marker") => {
            if let Some(marker) = message.get("marker") {
                // Python may have already committed this marker before sending its event.
                handle_shiny_alert(app, state.inner(), marker);
                let _ = app.emit("star-map-markers-updated", ());
            }
        }
        "star_snapshot" => handle_snapshot_event(app, state.inner(), message),
        _ => {}
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::db::Database;
    use std::sync::atomic::{AtomicU32, Ordering};
    use std::time::{SystemTime, UNIX_EPOCH};

    static TEMP_SEQ: AtomicU32 = AtomicU32::new(1);

    fn temp_dir(label: &str) -> PathBuf {
        let nanos = SystemTime::now().duration_since(UNIX_EPOCH).map(|d| d.as_nanos()).unwrap_or(0);
        let seq = TEMP_SEQ.fetch_add(1, Ordering::Relaxed);
        let dir = std::env::temp_dir().join(format!("aptools_{label}_{}_{}_{}", std::process::id(), nanos, seq));
        std::fs::create_dir_all(&dir).expect("create temp dir");
        dir
    }

    #[test]
    fn snapshot_path_blocks_traversal_and_outside_files() {
        let base = temp_dir("snapshot_security");
        let root = base.join("star_snapshots");
        let outside = base.join("secret.png");
        let sibling = base.join("star_snapshots_evil");
        let inside = root.join("2026-12-18_xysg_120000.png");
        std::fs::create_dir_all(&root).unwrap();
        std::fs::create_dir_all(&sibling).unwrap();
        std::fs::write(&outside, b"\x89PNG\r\n\x1a\noutside").unwrap();
        std::fs::write(sibling.join("evil.png"), b"\x89PNG\r\n\x1a\nsibling").unwrap();
        std::fs::write(&inside, b"\x89PNG\r\n\x1a\ninside").unwrap();

        let parent_escape = root.join("..").join("secret.png");
        let sibling_escape = sibling.join("evil.png");
        assert!(resolve_snapshot_path(&root, parent_escape.to_string_lossy().as_ref()).is_err());
        assert!(resolve_snapshot_path(&root, "../secret.png").is_err());
        assert!(resolve_snapshot_path(&root, outside.to_string_lossy().as_ref()).is_err());
        assert!(resolve_snapshot_path(&root, sibling_escape.to_string_lossy().as_ref()).is_err());
        assert!(resolve_snapshot_path(&root, inside.to_string_lossy().as_ref()).is_ok());
        assert!(resolve_snapshot_path(&root, "missing.png").is_err());

        let url = read_snapshot_data_url_at(&root, "2026-12-18_xysg_120000.png").expect("read inside png");
        assert!(url.starts_with("data:image/png;base64,"));
        assert!(read_snapshot_data_url_at(&root, "../secret.png").is_err());
        let _ = std::fs::remove_dir_all(&base);
    }

    #[test]
    fn marker_db_dedups_by_distance_and_time_and_clears_by_day() {
        let db = Database::open_in_memory().expect("open db");
        let first = db
            .insert_star_map_marker_for_uid(
                "default", "xysg", 1000.0, 2000.0, 0.96, "r1", "路线一", "2026-12-18T19:30:00Z",
            )
            .unwrap()
            .expect("first marker");
        assert_eq!(first.game_day, "2026-12-18");
        let near = db
            .insert_star_map_marker_for_uid(
                "default", "xysg", 1050.0, 2060.0, 0.96, "r1", "路线一", "2026-12-18T19:30:30Z",
            )
            .unwrap();
        assert!(near.is_none());
        let far = db
            .insert_star_map_marker_for_uid(
                "default", "xysg", 1400.0, 2000.0, 0.96, "r1", "路线一", "2026-12-18T19:30:30Z",
            )
            .unwrap();
        assert!(far.is_some());
        let after_window = db
            .insert_star_map_marker_for_uid(
                "default", "xysg", 1000.0, 2000.0, 0.96, "r1", "路线一", "2026-12-18T19:32:00Z",
            )
            .unwrap();
        assert!(after_window.is_some());
        let next_day = db
            .insert_star_map_marker_for_uid(
                "default", "xysg", 3000.0, 3000.0, 0.96, "r1", "路线一", "2026-12-18T20:30:00Z",
            )
            .unwrap()
            .expect("next game day");
        assert_eq!(next_day.game_day, "2026-12-19");

        assert_eq!(db.list_star_map_markers_for_uid("default", Some("2026-12-18")).unwrap().len(), 3);
        assert_eq!(db.list_star_map_markers_for_uid("default", Some("2026-12-19")).unwrap().len(), 1);
        assert_eq!(db.clear_star_map_markers_for_uid("default", Some("2026-12-18")).unwrap(), 3);
        assert_eq!(db.list_star_map_markers_for_uid("default", None).unwrap().len(), 1);
    }

    #[test]
    fn snapshot_metadata_upserts_and_lists_by_game_day() {
        let db = Database::open_in_memory().expect("open db");
        let first = db
            .upsert_star_calendar_snapshot_for_uid(
                "default", "2026-12-18", "xysg", 3, "C:/snap/a.png", "路线一", "2026-12-18T12:00:00+08:00",
            )
            .unwrap();
        assert_eq!(first.marker_count, 3);
        let updated = db
            .upsert_star_calendar_snapshot_for_uid(
                "default", "2026-12-18", "xysg", 4, "C:/snap/a.png", "路线一", "2026-12-18T12:05:00+08:00",
            )
            .unwrap();
        assert_eq!(updated.id, first.id);
        assert_eq!(updated.marker_count, 4);
        let second = db
            .upsert_star_calendar_snapshot_for_uid(
                "default", "2026-12-19", "fls", 1, "C:/snap/b.png", "路线二", "2026-12-19T12:00:00+08:00",
            )
            .unwrap();
        assert_ne!(second.id, first.id);
        let all = db.list_star_calendar_snapshots_for_uid("default", None).unwrap();
        assert_eq!(all.len(), 2);
        let only_day = db.list_star_calendar_snapshots_for_uid("default", Some("2026-12-18")).unwrap();
        assert_eq!(only_day.len(), 1);
        assert_eq!(only_day[0].marker_count, 4);
    }
}
