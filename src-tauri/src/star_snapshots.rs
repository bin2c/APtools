//! Star-map markers, dated snapshot metadata and safe snapshot-file access.

use crate::db::current_game_day_bjt;
use crate::models::{StarCalendarSnapshot, StarMapMarker, StarSnapshotDirInfo};
use crate::AppState;
use base64::Engine as _;
use serde_json::Value;
use std::path::{Path, PathBuf};
use std::sync::atomic::Ordering;
use tauri::{AppHandle, Emitter, Manager, State};

fn default_snapshot_root(state: &AppState) -> PathBuf {
    state.data_dir.join("star_snapshots")
}

pub(crate) fn snapshot_root(state: &AppState) -> PathBuf {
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
    let trimmed = file_path.trim();
    if trimmed.is_empty() {
        return Err("快照路径不能为空".into());
    }
    let normalized = trimmed.strip_prefix(r"\\?\").unwrap_or(trimmed);
    let root_canon = std::fs::canonicalize(root).map_err(|_| "快照目录不存在".to_string())?;
    let requested = Path::new(normalized);
    // Reject explicit parent traversal components up front.
    if requested
        .components()
        .any(|c| matches!(c, std::path::Component::ParentDir))
    {
        return Err("快照路径无效".into());
    }
    let candidate = if requested.is_absolute() {
        if requested.exists() {
            requested.to_path_buf()
        } else if let Some(fname) = requested.file_name() {
            // If user moved/renamed the snapshot directory, recover matching PNG inside current root.
            let relocated = root_canon.join(fname);
            if relocated.is_file() {
                relocated
            } else {
                requested.to_path_buf()
            }
        } else {
            requested.to_path_buf()
        }
    } else {
        root_canon.join(requested)
    };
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
    markers.retain(|marker| !marker.route_id.starts_with("egg:") || marker.game_day == today);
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
pub fn delete_star_map_marker(
    app: AppHandle,
    state: State<'_, AppState>,
    marker_id: i64,
) -> Result<bool, String> {
    let uid = state.db.get_active_uid();
    let removed = state
        .db
        .delete_star_map_marker_for_uid(&uid, marker_id)
        .map_err(|e| e.to_string())?;
    if removed {
        let _ = app.emit("star-map-markers-updated", serde_json::json!({ "deletedId": marker_id }));
    }
    Ok(removed)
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
pub fn get_star_auto_record(state: State<'_, AppState>) -> bool {
    state.star_auto_record.load(Ordering::Relaxed)
}

#[tauri::command]
pub fn set_star_auto_record(
    app: AppHandle,
    state: State<'_, AppState>,
    enabled: bool,
) -> Result<bool, String> {
    state.db.set_star_auto_record(enabled).map_err(|e| e.to_string())?;
    state.star_auto_record.store(enabled, Ordering::Relaxed);
    let _ = app.emit("star-auto-record-changed", serde_json::json!({ "enabled": enabled }));
    Ok(enabled)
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

#[derive(Debug, Clone, serde::Serialize)]
#[serde(rename_all = "camelCase")]
pub struct StarSnapshotStorageStats {
    pub file_count: u64,
    pub total_bytes: u64,
}

#[derive(Debug, Clone, serde::Serialize)]
#[serde(rename_all = "camelCase")]
pub struct StarSnapshotCleanupResult {
    pub removed_records: u64,
    pub removed_files: u64,
    pub freed_bytes: u64,
}

fn dir_storage_stats(dir: &Path) -> (u64, u64) {
    let Ok(entries) = std::fs::read_dir(dir) else {
        return (0, 0);
    };
    let mut files = 0u64;
    let mut bytes = 0u64;
    for entry in entries.flatten() {
        let p = entry.path();
        if let Ok(meta) = entry.metadata() {
            if meta.is_file() {
                files += 1;
                bytes = bytes.saturating_add(meta.len());
            } else if meta.is_dir() {
                let (sf, sb) = dir_storage_stats(&p);
                files += sf;
                bytes = bytes.saturating_add(sb);
            }
        }
    }
    (files, bytes)
}

fn remove_file_and_count(path: &Path) -> (u64, u64) {
    if !path.is_file() {
        return (0, 0);
    }
    let sz = std::fs::metadata(path).map(|m| m.len()).unwrap_or(0);
    if std::fs::remove_file(path).is_ok() {
        (1, sz)
    } else {
        (0, 0)
    }
}

/// Safely delete a snapshot PNG and its companion files (.thumb.png / .raw.png / .meta.json) inside `roots`.
fn remove_snapshot_files_in_roots(roots: &[&Path], file_path: &str) -> (u64, u64) {
    let mut removed_files = 0u64;
    let mut freed_bytes = 0u64;
    for root in roots {
        if let Ok(canonical) = resolve_snapshot_path(root, file_path) {
            let (rf, fb) = remove_file_and_count(&canonical);
            removed_files += rf;
            freed_bytes = freed_bytes.saturating_add(fb);
            if let Some(stem) = canonical.file_stem().and_then(|s| s.to_str()) {
                let parent = canonical.parent().unwrap_or(root);
                for suffix in [".thumb.png", ".raw.png", ".meta.json"] {
                    let companion = parent.join(format!("{stem}{suffix}"));
                    let (cf, cb) = remove_file_and_count(&companion);
                    removed_files += cf;
                    freed_bytes = freed_bytes.saturating_add(cb);
                }
            }
            break;
        }
    }
    (removed_files, freed_bytes)
}

fn purge_orphan_snapshot_files(dir: &Path) -> (u64, u64) {
    let Ok(entries) = std::fs::read_dir(dir) else {
        return (0, 0);
    };
    let mut removed_files = 0u64;
    let mut freed_bytes = 0u64;
    for entry in entries.flatten() {
        let p = entry.path();
        if p.is_file() {
            let ext = p.extension().and_then(|e| e.to_str()).unwrap_or("");
            if ext.eq_ignore_ascii_case("png")
                || ext.eq_ignore_ascii_case("jpg")
                || ext.eq_ignore_ascii_case("jpeg")
                || ext.eq_ignore_ascii_case("webp")
                || ext.eq_ignore_ascii_case("json")
            {
                let (rf, fb) = remove_file_and_count(&p);
                removed_files += rf;
                freed_bytes = freed_bytes.saturating_add(fb);
            }
        }
    }
    (removed_files, freed_bytes)
}

#[tauri::command]
pub fn get_star_snapshot_storage_stats(
    state: State<'_, AppState>,
) -> Result<StarSnapshotStorageStats, String> {
    let primary = snapshot_root(&state);
    let (file_count, total_bytes) = dir_storage_stats(&primary);
    Ok(StarSnapshotStorageStats { file_count, total_bytes })
}

#[tauri::command]
pub fn cleanup_star_calendar_snapshots(
    app: AppHandle,
    state: State<'_, AppState>,
    mode: String,
    game_day: Option<String>,
    keep_days: Option<u32>,
    snapshot_id: Option<i64>,
) -> Result<StarSnapshotCleanupResult, String> {
    let uid = state.db.get_active_uid();
    let mode_clean = mode.trim().to_ascii_lowercase();
    let (filter_id, filter_day, filter_before) = match mode_clean.as_str() {
        "single" => {
            let sid = snapshot_id.ok_or_else(|| "缺少要删除的快照 ID".to_string())?;
            (Some(sid), None, None)
        }
        "day" => {
            let day = game_day
                .as_deref()
                .map(str::trim)
                .filter(|s| !s.is_empty())
                .ok_or_else(|| "缺少要清理的日期".to_string())?
                .to_string();
            (None, Some(day), None)
        }
        "older_than_days" => {
            let days = keep_days.unwrap_or(7).max(1) as i64;
            let today_str = current_game_day_bjt();
            let cutoff = chrono::NaiveDate::parse_from_str(&today_str, "%Y-%m-%d")
                .map(|d| (d - chrono::Duration::days(days)).format("%Y-%m-%d").to_string())
                .unwrap_or(today_str);
            (None, None, Some(cutoff))
        }
        "all" => (None, None, None),
        _ => return Err(format!("不支持的清理模式: {mode}")),
    };

    let removed = state
        .db
        .delete_star_calendar_snapshots_for_uid(
            &uid,
            filter_id,
            filter_day.as_deref(),
            filter_before.as_deref(),
        )
        .map_err(|e| format!("清理快照记录失败: {e}"))?;

    let primary = snapshot_root(&state);
    let fallback = default_snapshot_root(&state);
    let roots: Vec<&Path> = if fallback != primary {
        vec![primary.as_path(), fallback.as_path()]
    } else {
        vec![primary.as_path()]
    };

    let mut removed_files = 0u64;
    let mut freed_bytes = 0u64;
    for snap in &removed {
        let (rf, fb) = remove_snapshot_files_in_roots(&roots, &snap.file_path);
        removed_files += rf;
        freed_bytes = freed_bytes.saturating_add(fb);
    }

    if mode_clean == "all" {
        // Also remove orphaned snapshot image files not referenced in DB.
        let (of, ob) = purge_orphan_snapshot_files(&primary);
        removed_files += of;
        freed_bytes = freed_bytes.saturating_add(ob);
    }

    let removed_records = removed.len() as u64;
    let _ = app.emit(
        "star-calendar-snapshots-updated",
        serde_json::json!({ "cleaned": removed_records, "mode": mode_clean }),
    );
    Ok(StarSnapshotCleanupResult {
        removed_records,
        removed_files,
        freed_bytes,
    })
}

#[derive(Debug, Clone, serde::Serialize, serde::Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct StarFalsePositiveRule {
    pub id: String,
    pub created_at: String,
    pub game_day: String,
    pub region: String,
    pub map_x: Option<f64>,
    pub map_y: Option<f64>,
    pub nx: Option<f64>,
    pub ny: Option<f64>,
    pub patch_file: String,
    pub source_file: String,
    pub route_name: String,
}

#[derive(Debug, Clone, serde::Serialize, serde::Deserialize, Default)]
#[serde(rename_all = "camelCase")]
struct StarFalsePositiveStore {
    pub version: u32,
    pub rules: Vec<StarFalsePositiveRule>,
}

#[derive(Debug, Clone, serde::Serialize)]
#[serde(rename_all = "camelCase")]
pub struct StarFalsePositiveSummary {
    pub count: usize,
    pub regions: Vec<String>,
}

#[derive(Debug, Clone, serde::Serialize)]
#[serde(rename_all = "camelCase")]
pub struct StarFalsePositiveReportResult {
    pub rule_count: usize,
    pub removed_snapshot_id: i64,
    pub game_day: String,
    pub region: String,
    pub reinforced_map_zone: bool,
    pub reinforced_screen_zone: bool,
}

fn false_positive_root(state: &AppState) -> PathBuf {
    state.data_dir.join("star_false_positives")
}

fn load_false_positive_store(root: &Path) -> StarFalsePositiveStore {
    let idx = root.join("index.json");
    if let Ok(raw) = std::fs::read_to_string(&idx) {
        let trimmed = raw.trim_start_matches('\u{feff}');
        if let Ok(store) = serde_json::from_str::<StarFalsePositiveStore>(trimmed) {
            return store;
        }
    }
    StarFalsePositiveStore { version: 1, rules: Vec::new() }
}

fn save_false_positive_store(root: &Path, store: &StarFalsePositiveStore) -> Result<(), String> {
    std::fs::create_dir_all(root).map_err(|e| format!("创建误报强化目录失败: {e}"))?;
    let body = serde_json::to_string_pretty(store).map_err(|e| format!("序列化误报规则失败: {e}"))?;
    std::fs::write(root.join("index.json"), body.as_bytes())
        .map_err(|e| format!("写入误报强化规则失败: {e}"))
}

#[tauri::command]
pub fn get_star_false_positive_summary(
    state: State<'_, AppState>,
) -> Result<StarFalsePositiveSummary, String> {
    let store = load_false_positive_store(&false_positive_root(&state));
    let mut regions: Vec<String> = store
        .rules
        .iter()
        .map(|r| r.region.clone())
        .filter(|r| !r.is_empty())
        .collect();
    regions.sort();
    regions.dedup();
    Ok(StarFalsePositiveSummary { count: store.rules.len(), regions })
}

#[tauri::command]
pub fn clear_star_false_positives(state: State<'_, AppState>) -> Result<u32, String> {
    let root = false_positive_root(&state);
    let store = load_false_positive_store(&root);
    let prev = store.rules.len() as u32;
    let patches_dir = root.join("patches");
    if patches_dir.is_dir() {
        let _ = std::fs::remove_dir_all(&patches_dir);
    }
    save_false_positive_store(&root, &StarFalsePositiveStore { version: 1, rules: Vec::new() })?;
    Ok(prev)
}

#[tauri::command]
pub fn report_star_false_positive(
    app: AppHandle,
    state: State<'_, AppState>,
    snapshot_id: i64,
) -> Result<StarFalsePositiveReportResult, String> {
    let uid = state.db.get_active_uid();
    let deleted = state
        .db
        .delete_star_calendar_snapshot_and_linked_for_uid(&uid, snapshot_id)
        .map_err(|e| format!("删除误报快照失败: {e}"))?;
    let Some((snap, db_map_pos, new_day_count)) = deleted else {
        return Err("未找到对应的星彩快照记录".into());
    };

    let fp_root = false_positive_root(&state);
    let patches_dir = fp_root.join("patches");
    std::fs::create_dir_all(&patches_dir).map_err(|e| format!("创建负样本目录失败: {e}"))?;

    let now_ms = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| d.as_millis())
        .unwrap_or(0);
    let rule_id = format!("fp_{}_{}", snap.id, now_ms);

    // Resolve snapshot path safely and inspect optional companion .meta.json & .raw.png
    let primary = snapshot_root(&state);
    let fallback = default_snapshot_root(&state);
    let canonical = resolve_snapshot_path(&primary, &snap.file_path)
        .or_else(|_| resolve_snapshot_path(&fallback, &snap.file_path))
        .ok();

    let mut map_x = db_map_pos.map(|p| p.0);
    let mut map_y = db_map_pos.map(|p| p.1);
    let mut nx: Option<f64> = None;
    let mut ny: Option<f64> = None;
    let mut patch_rel = String::new();
    let mut source_name = Path::new(&snap.file_path)
        .file_name()
        .and_then(|s| s.to_str())
        .unwrap_or("")
        .to_string();

    if let Some(ref src_path) = canonical {
        if let Some(name) = src_path.file_name().and_then(|s| s.to_str()) {
            source_name = name.to_string();
        }
        let meta_path = src_path.with_extension("meta.json");
        if let Ok(meta_text) = std::fs::read_to_string(&meta_path) {
            if let Ok(v) = serde_json::from_str::<Value>(meta_text.trim_start_matches('\u{feff}')) {
                nx = number_field(&v, "nx");
                ny = number_field(&v, "ny");
                if map_x.is_none() {
                    map_x = number_field(&v, "mapX");
                }
                if map_y.is_none() {
                    map_y = number_field(&v, "mapY");
                }
            }
        }
        let raw_patch_src = src_path.with_extension("raw.png");
        let copy_src = if raw_patch_src.is_file() { &raw_patch_src } else { src_path };
        let dst_name = format!("{rule_id}.png");
        let dst_path = patches_dir.join(&dst_name);
        if std::fs::copy(copy_src, &dst_path).is_ok() {
            patch_rel = format!("patches/{dst_name}");
        }
    }

    let mut store = load_false_positive_store(&fp_root);
    store.version = 1;
    store.rules.push(StarFalsePositiveRule {
        id: rule_id,
        created_at: chrono::Utc::now().to_rfc3339(),
        game_day: snap.game_day.clone(),
        region: snap.region.clone(),
        map_x,
        map_y,
        nx,
        ny,
        patch_file: patch_rel,
        source_file: source_name,
        route_name: snap.route_name.clone(),
    });
    // Keep up to 200 most recent rules so scanning stays instant
    if store.rules.len() > 200 {
        let drop_n = store.rules.len() - 200;
        store.rules.drain(0..drop_n);
    }
    save_false_positive_store(&fp_root, &store)?;

    let today = current_game_day_bjt();
    if snap.game_day == today {
        if let Ok(mut mon) = state.star_monitor.lock() {
            mon.today_count = new_day_count;
        }
        let _ = app.emit("star-monitor-count-updated", new_day_count);
    }
    let _ = app.emit("star-calendar-snapshots-updated", serde_json::json!({ "removedId": snapshot_id }));
    let _ = app.emit("star-map-markers-updated", serde_json::json!({ "removedEvidence": snap.file_path }));

    Ok(StarFalsePositiveReportResult {
        rule_count: store.rules.len(),
        removed_snapshot_id: snapshot_id,
        game_day: snap.game_day,
        region: snap.region,
        reinforced_map_zone: map_x.is_some() && map_y.is_some(),
        reinforced_screen_zone: nx.is_some() && ny.is_some(),
    })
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
    if !state.star_auto_record.load(Ordering::Relaxed) {
        return;
    }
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
        // Relocated snapshot fallback: stale absolute path from old folder recovers matching file in root.
        let relocated = resolve_snapshot_path(&root, r"Z:\old_moved_dir\2026-12-18_xysg_120000.png");
        assert!(relocated.is_ok());
        // Windows verbatim prefix \\?\ is handled seamlessly.
        let verbatim = format!(r"\\?\{}", inside.display());
        assert!(resolve_snapshot_path(&root, &verbatim).is_ok());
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
        let flyby_near = db
            .insert_star_map_marker_for_uid(
                "default", "xysg", 1280.0, 2040.0, 0.95, "r1", "路线一", "2026-12-18T19:30:45Z",
            )
            .unwrap();
        assert!(flyby_near.is_none());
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
        assert!(db.delete_star_map_marker_for_uid("default", first.id).unwrap());
        assert!(!db.delete_star_map_marker_for_uid("default", first.id).unwrap());
        assert_eq!(db.list_star_map_markers_for_uid("default", Some("2026-12-18")).unwrap().len(), 2);
        assert_eq!(db.clear_star_map_markers_for_uid("default", Some("2026-12-18")).unwrap(), 2);
        assert_eq!(db.list_star_map_markers_for_uid("default", None).unwrap().len(), 1);
    }

    #[test]
    fn purge_expired_star_map_markers_clears_old_eggs_and_ancient_stars() {
        let db = Database::open_in_memory().expect("open db");
        // Ancient star (10 days old) -> purged
        db.insert_star_map_marker_for_uid(
            "default", "fls", 1000.0, 1000.0, 0.95, "r1", "路线", "2026-12-19T12:00:00Z",
        )
        .unwrap();
        // Yesterday's star (1 day old) -> kept for optional history toggle
        db.insert_star_map_marker_for_uid(
            "default", "fls", 2000.0, 2000.0, 0.95, "r1", "路线", "2026-12-29T12:00:00Z",
        )
        .unwrap();
        // Yesterday's egg -> purged immediately on day rollover
        db.insert_star_map_marker_for_uid(
            "default", "fls", 3000.0, 3000.0, 0.90, "egg:r1", "路线", "2026-12-29T12:00:00Z",
        )
        .unwrap();
        // Today's egg -> kept
        db.insert_star_map_marker_for_uid(
            "default", "fls", 4000.0, 4000.0, 0.90, "egg:r1", "路线", "2026-12-30T01:00:00Z",
        )
        .unwrap();

        let purged = db.purge_expired_star_map_markers("2026-12-30").unwrap();
        assert_eq!(purged, 2);
        let remaining = db.list_star_map_markers_for_uid("default", None).unwrap();
        assert_eq!(remaining.len(), 2);
        assert!(remaining.iter().any(|m| m.game_day == "2026-12-29" && !m.route_id.starts_with("egg:")));
        assert!(remaining.iter().any(|m| m.game_day == "2026-12-30" && m.route_id.starts_with("egg:")));
    }

    #[test]
    fn egg_markers_dedup_flyby_and_same_day_revisit_while_keeping_multi_egg_slots() {
        let db = Database::open_in_memory().expect("open db");
        // First egg spotted while flying past at t=0s
        let first = db
            .insert_star_map_marker_for_uid(
                "default", "xysg", 3419.0, 5555.8, 0.936, "egg:monitor", "特殊奇波监控", "2026-12-25T05:52:46Z",
            )
            .unwrap();
        assert!(first.is_some());
        // Same egg spotted 5s and 10s later (~182u and ~301u away) -> MUST be deduped!
        let second_flyby = db
            .insert_star_map_marker_for_uid(
                "default", "xysg", 3472.4, 5381.6, 0.953, "egg:monitor", "特殊奇波监控", "2026-12-25T05:52:51Z",
            )
            .unwrap();
        assert!(second_flyby.is_none());
        let third_flyby = db
            .insert_star_map_marker_for_uid(
                "default", "xysg", 3558.1, 5287.5, 0.888, "egg:monitor", "特殊奇波监控", "2026-12-25T05:52:56Z",
            )
            .unwrap();
        assert!(third_flyby.is_none());
        // Revisiting the same egg nest 40 minutes later (~60u away) -> MUST also be deduped!
        let revisit = db
            .insert_star_map_marker_for_uid(
                "default", "xysg", 3460.0, 5520.0, 0.91, "egg:hzr_xysg_part1", "新芽山谷", "2026-12-25T06:32:46Z",
            )
            .unwrap();
        assert!(revisit.is_none());
        // Genuinely simultaneous second egg on screen uses egg:2: slot -> MUST be kept!
        let second_slot = db
            .insert_star_map_marker_for_uid(
                "default", "xysg", 3419.0, 5555.8, 0.90, "egg:2:monitor", "特殊奇波监控", "2026-12-25T05:52:46Z",
            )
            .unwrap();
        assert!(second_slot.is_some());
        assert_eq!(db.list_star_map_markers_for_uid("default", Some("2026-12-25")).unwrap().len(), 2);
    }

    #[test]
    fn star_monitor_detects_nearby_same_day_star_already_found_by_route_scan() {
        let db = Database::open_in_memory().expect("open db");
        // Auto-route discovered a star (even in shiny:2: slot) earlier today
        db.insert_star_map_marker_for_uid(
            "default",
            "xysg",
            4074.0,
            2508.0,
            0.929,
            "shiny:2:hzr_xysg_part1,hzr_xysg_part2,hzr_xysg_part3",
            "新芽山谷 · 全部 3 条子路线",
            "2026-12-25T05:21:51Z",
        )
        .unwrap()
        .expect("route star");

        // Later, star monitor spots the same star from 330u away -> must recognize as same star
        assert!(
            db.has_nearby_star_marker_for_uid("default", "xysg", 4053.9, 2178.5, "2026-12-25", 450.0)
                .unwrap()
        );
        // Far away in the same region -> NOT duplicate
        assert!(
            !db.has_nearby_star_marker_for_uid("default", "xysg", 1200.0, 6500.0, "2026-12-25", 450.0)
                .unwrap()
        );
        // Different region -> NOT duplicate
        assert!(
            !db.has_nearby_star_marker_for_uid("default", "fls", 4053.9, 2178.5, "2026-12-25", 450.0)
                .unwrap()
        );
        // Egg marker at same spot must NOT suppress a real star detection
        db.insert_star_map_marker_for_uid(
            "default",
            "xysg",
            1200.0,
            6500.0,
            0.91,
            "egg:monitor",
            "特殊奇波监控",
            "2026-12-25T05:30:00Z",
        )
        .unwrap();
        assert!(
            !db.has_nearby_star_marker_for_uid("default", "xysg", 1200.0, 6500.0, "2026-12-25", 450.0)
                .unwrap()
        );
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

    #[test]
    fn snapshot_cleanup_deletes_targeted_files_and_preserves_daily_counts() {
        let tmp = std::env::temp_dir().join(format!(
            "aptools_star_cleanup_test_{}",
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap()
                .as_nanos()
        ));
        std::fs::create_dir_all(&tmp).unwrap();
        let old_png = tmp.join("old_evidence.png");
        let old_thumb = tmp.join("old_evidence.thumb.png");
        let old_meta = tmp.join("old_evidence.meta.json");
        let new_png = tmp.join("new_evidence.png");
        let orphan_png = tmp.join("orphan.png");
        std::fs::write(&old_png, vec![1u8; 500]).unwrap();
        std::fs::write(&old_thumb, vec![2u8; 100]).unwrap();
        std::fs::write(&old_meta, b"{}").unwrap();
        std::fs::write(&new_png, vec![3u8; 400]).unwrap();
        std::fs::write(&orphan_png, vec![4u8; 250]).unwrap();

        let db = Database::open_in_memory().expect("open db");
        db.upsert_star_calendar_snapshot_for_uid(
            "default", "2026-12-01", "xysg", 1, &old_png.to_string_lossy(), "路线一", "2026-12-01T10:00:00+08:00",
        )
        .unwrap();
        db.upsert_star_calendar_snapshot_for_uid(
            "default", "2026-12-29", "fls", 2, &new_png.to_string_lossy(), "路线二", "2026-12-29T10:00:00+08:00",
        )
        .unwrap();

        // Storage stats count all 5 files
        let (fc, tb) = dir_storage_stats(&tmp);
        assert_eq!(fc, 5);
        assert_eq!(tb, 500 + 100 + 2 + 400 + 250);

        // Delete older than 2026-12-22 -> removes old_png + companions, keeps new_png
        let removed = db
            .delete_star_calendar_snapshots_for_uid("default", None, None, Some("2026-12-22"))
            .unwrap();
        assert_eq!(removed.len(), 1);
        let (rf, fb) = remove_snapshot_files_in_roots(&[tmp.as_path()], &removed[0].file_path);
        assert_eq!(rf, 3);
        assert_eq!(fb, 602);
        assert!(!old_png.exists() && !old_thumb.exists() && !old_meta.exists());
        assert!(new_png.exists());
        assert_eq!(db.list_star_calendar_snapshots_for_uid("default", None).unwrap().len(), 1);

        // Purge remaining + orphan
        let removed_all = db
            .delete_star_calendar_snapshots_for_uid("default", None, None, None)
            .unwrap();
        assert_eq!(removed_all.len(), 1);
        let _ = remove_snapshot_files_in_roots(&[tmp.as_path()], &removed_all[0].file_path);
        let (of, ob) = purge_orphan_snapshot_files(&tmp);
        assert_eq!(of, 1);
        assert_eq!(ob, 250);
        assert_eq!(dir_storage_stats(&tmp), (0, 0));

        let _ = std::fs::remove_dir_all(&tmp);
    }
}
