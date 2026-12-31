//! 8192 waypoint route file validation and persistence commands.

use serde_json::Value;
use std::collections::HashSet;
use std::fs;

fn point_valid(point: &Value) -> bool {
    let (x, y) = if let Some(obj) = point.as_object() {
        (obj.get("x").and_then(|v| v.as_f64()), obj.get("y").and_then(|v| v.as_f64()))
    } else if let Some(arr) = point.as_array() {
        (arr.first().and_then(|v| v.as_f64()), arr.get(1).and_then(|v| v.as_f64()))
    } else { (None, None) };
    matches!((x, y), (Some(x), Some(y)) if (0.0..=8192.0).contains(&x) && (0.0..=8192.0).contains(&y))
}

fn validate_point_list(points: &Value, id: &str, field: &str, min_len: usize) -> Result<(), String> {
    let array = points.as_array().ok_or_else(|| format!("路线 {} 的 {} 必须是数组", id, field))?;
    if array.len() < min_len { return Err(format!("路线 {} 的 {} 至少需要 {} 个路点", id, field, min_len)); }
    for (index, point) in array.iter().enumerate() {
        if !point_valid(point) { return Err(format!("路线 {} 的 {} 第 {} 个路点无效或超出 8192 画布", id, field, index + 1)); }
    }
    Ok(())
}

fn validate_segment(route_id: &str, segment: &Value, index: usize) -> Result<(), String> {
    let obj = segment.as_object().ok_or_else(|| format!("路线 {} 第 {} 段不是对象", route_id, index + 1))?;
    if !obj.get("index").map(|v| v.as_i64().is_some()).unwrap_or(false) {
        return Err(format!("路线 {} 第 {} 段缺少整数 index", route_id, index + 1));
    }
    let mode = obj.get("mode").and_then(|v| v.as_str()).unwrap_or("");
    if !matches!(mode, "walk" | "mount" | "fly") { return Err(format!("路线 {} 第 {} 段 mode 不合法: {}", route_id, index + 1, mode)); }
    let action = obj.get("action").and_then(|v| v.as_str()).unwrap_or("");
    if !matches!(action, "move" | "scan_only" | "scan_and_fight" | "collect" | "boss_engage") {
        return Err(format!("路线 {} 第 {} 段 action 不合法: {}", route_id, index + 1, action));
    }
    let points = obj.get("waypoints").ok_or_else(|| format!("路线 {} 第 {} 段缺少 waypoints", route_id, index + 1))?;
    validate_point_list(points, route_id, &format!("第 {} 段 waypoints", index + 1), 1)?;
    if let Some(events) = obj.get("altitudeEvents") {
        let array = events.as_array().ok_or_else(|| format!("路线 {} 第 {} 段 altitudeEvents 必须是数组", route_id, index + 1))?;
        for (event_index, event) in array.iter().enumerate() {
            let kind = event.get("kind").and_then(|v| v.as_str()).unwrap_or("");
            if !matches!(kind, "takeoff" | "climb" | "descend" | "land") {
                return Err(format!("路线 {} 第 {} 段高度事件 {} kind 不合法", route_id, index + 1, event_index + 1));
            }
            if !point_valid(event) { return Err(format!("路线 {} 第 {} 段高度事件 {} 坐标超出 8192 画布", route_id, index + 1, event_index + 1)); }
            if let Some(at) = event.get("atWaypoint") {
                if at.as_i64().map(|v| v < 0).unwrap_or(true) { return Err(format!("路线 {} 第 {} 段高度事件 atWaypoint 不合法", route_id, index + 1)); }
            }
        }
    }
    if let Some(dirs) = obj.get("scanDirs") {
        if !matches!(dirs.as_i64(), Some(1..=12)) { return Err(format!("路线 {} 第 {} 段 scanDirs 必须在 1..12", route_id, index + 1)); }
    }
    if let Some(timeout) = obj.get("timeoutSec") {
        let value = timeout.as_f64().unwrap_or(0.0);
        if !(0.1..=3600.0).contains(&value) { return Err(format!("路线 {} 第 {} 段 timeoutSec 不合法", route_id, index + 1)); }
    }
    if let Some(jumps) = obj.get("jumpWaypoints") {
        let array = jumps.as_array().ok_or_else(|| format!("路线 {} 第 {} 段 jumpWaypoints 必须是数组", route_id, index + 1))?;
        for item in array {
            if item.as_i64().map(|v| v < 0).unwrap_or(true) {
                return Err(format!("路线 {} 第 {} 段 jumpWaypoints 包含非法路点序号", route_id, index + 1));
            }
        }
    }
    Ok(())
}

pub fn validate_routes(value: &Value) -> Result<(), String> {
    let root = value.as_object().ok_or("路线文件必须是 JSON 对象")?;
    if root.get("version").and_then(|v| v.as_u64()) != Some(1) { return Err("路线文件 version 必须为 1".into()); }
    if root.get("canvas").and_then(|v| v.as_u64()) != Some(8192) { return Err("路线画布必须为 8192".into()); }
    let routes = root.get("routes").and_then(|v| v.as_array()).ok_or("缺少 routes 数组")?;
    let mut seen = HashSet::new();
    for (index, route) in routes.iter().enumerate() {
        let obj = route.as_object().ok_or_else(|| format!("第 {} 条路线不是对象", index + 1))?;
        let id = obj.get("id").and_then(|v| v.as_str()).ok_or_else(|| format!("第 {} 条路线缺少 id", index + 1))?;
        if id.is_empty() || id.len() > 64 || !id.chars().all(|c| c.is_ascii_alphanumeric() || c == '_' || c == '-') {
            return Err(format!("路线 id 不合法: {}", id));
        }
        if !seen.insert(id.to_string()) { return Err(format!("路线 id 重复: {}", id)); }
        let name = obj.get("name").and_then(|v| v.as_str()).unwrap_or("");
        if name.trim().is_empty() || name.chars().count() > 80 { return Err(format!("路线 {} 名称不能为空或过长", id)); }
        let region = obj.get("region").and_then(|v| v.as_str()).unwrap_or("");
        if !matches!(region, "xysg" | "fls" | "xll") { return Err(format!("路线 {} 的地区不合法: {}", id, region)); }
        if let Some(route_type) = obj.get("type") {
            if !matches!(route_type.as_str(), Some("shiny" | "boss" | "route")) {
                return Err(format!("路线 {} 的 type 不合法", id));
            }
        }
        if let Some(start) = obj.get("startTeleportId") {
            if !start.is_null() && start.as_str().map(|s| s.is_empty()).unwrap_or(true) {
                return Err(format!("路线 {} 的 startTeleportId 不合法", id));
            }
        }
        let has_legacy = obj.contains_key("waypoints") || obj.contains_key("points");
        let has_segments = obj.contains_key("segments");
        if !has_legacy && !has_segments { return Err(format!("路线 {} 缺少 segments 或 waypoints/points", id)); }
        if has_segments {
            let segments = obj.get("segments").and_then(|v| v.as_array()).ok_or_else(|| format!("路线 {} 的 segments 必须是数组", id))?;
            if segments.is_empty() { return Err(format!("路线 {} 的 segments 不能为空", id)); }
            for (seg_index, segment) in segments.iter().enumerate() { validate_segment(id, segment, seg_index)?; }
        }
        if let Some(points) = obj.get("waypoints") {
            validate_point_list(points, id, "waypoints", 2)?;
        }
        if let Some(points) = obj.get("points") {
            validate_point_list(points, id, "points", 2)?;
        }
    }
    Ok(())
}

// These ship as editable starter routes. Only seed them when creating a new library.
fn editable_starter(id: &str) -> bool {
    matches!(id, "xysg_butterfly_shiny" | "xysg_bat_112_shiny" | "xysg_bat_butterfly_9_shiny")
}

fn merge_missing_packaged_routes(user: &mut Value, packaged: &Value) -> bool {
    let Some(user_routes) = user.get_mut("routes").and_then(|v| v.as_array_mut()) else {
        return false;
    };
    let Some(pkg_routes) = packaged.get("routes").and_then(|v| v.as_array()) else {
        return false;
    };
    let existing: HashSet<String> = user_routes
        .iter()
        .filter_map(|item| item.get("id").and_then(|v| v.as_str()).map(|s| s.to_string()))
        .collect();
    let mut changed = false;
    for item in pkg_routes {
        if let Some(id) = item.get("id").and_then(|v| v.as_str()) {
            if !existing.contains(id) && !editable_starter(id) {
                user_routes.push(item.clone());
                changed = true;
            } else if id.starts_with("hzr_") {
                let pkg_segs = item
                    .get("segments")
                    .and_then(|v| v.as_array())
                    .map(|a| a.len())
                    .unwrap_or(0);
                if pkg_segs > 0 {
                    if let Some(dst) = user_routes
                        .iter_mut()
                        .find(|r| r.get("id").and_then(|v| v.as_str()) == Some(id))
                    {
                        let user_segs = dst
                            .get("segments")
                            .and_then(|v| v.as_array())
                            .map(|a| a.len())
                            .unwrap_or(0);
                        if pkg_segs > user_segs {
                            *dst = item.clone();
                            changed = true;
                        }
                    }
                }
            }
        }
    }
    changed
}

#[tauri::command]
pub fn automation_get_routes(app: tauri::AppHandle) -> Result<Value, String> {
    let user_path = crate::session_commands::app_data_dir(&app).join("automation").join("routes.json");
    let packaged_path = crate::runtime_paths::resolve_engine_file(Some(&app), "automation/config/routes.json").ok();
    if user_path.is_file() {
        let text = fs::read_to_string(&user_path).map_err(|e| format!("读取路线失败: {}", e))?;
        let mut value: Value = serde_json::from_str(&text).map_err(|e| format!("路线文件格式错误: {}", e))?;
        validate_routes(&value)?;
        if let Some(packaged) = packaged_path.as_ref() {
            if let Ok(pkg_text) = fs::read_to_string(packaged) {
                if let Ok(pkg_val) = serde_json::from_str::<Value>(&pkg_text) {
                    if merge_missing_packaged_routes(&mut value, &pkg_val) && validate_routes(&value).is_ok() {
                        let tmp = user_path.with_extension("json.merge.tmp");
                        if let Ok(out) = serde_json::to_string_pretty(&value) {
                            if fs::write(&tmp, out).is_ok() {
                                let _ = fs::rename(&tmp, &user_path);
                            }
                        }
                    }
                }
            }
        }
        return Ok(value);
    }
    let packaged = packaged_path
        .ok_or_else(|| "找不到默认路线配置".to_string())?;
    let text = fs::read_to_string(&packaged).map_err(|e| format!("读取默认路线失败: {}", e))?;
    serde_json::from_str(&text).map_err(|e| format!("默认路线格式错误: {}", e))
}

#[tauri::command]
pub fn automation_save_routes(app: tauri::AppHandle, routes: Value) -> Result<(), String> {
    validate_routes(&routes)?;
    let dir = crate::session_commands::app_data_dir(&app).join("automation");
    fs::create_dir_all(&dir).map_err(|e| format!("创建路线目录失败: {}", e))?;
    let path = dir.join("routes.json");
    let tmp = dir.join("routes.json.tmp");
    let text = serde_json::to_string_pretty(&routes).map_err(|e| format!("序列化路线失败: {}", e))?;
    fs::write(&tmp, text).map_err(|e| format!("写入路线失败: {}", e))?;
    fs::rename(&tmp, &path).map_err(|e| format!("保存路线失败: {}", e))?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn deleted_starters_stay_deleted_and_edits_survive() {
        let mut user = json!({"routes":[{"id":"xysg_butterfly_shiny","name":"edited"}]});
        let pkg = json!({"routes":[{"id":"xysg_butterfly_shiny"},{"id":"xysg_bat_112_shiny"},
            {"id":"xysg_bat_butterfly_9_shiny"},{"id":"hzr_fls_part1"}]});
        assert!(merge_missing_packaged_routes(&mut user, &pkg));
        assert_eq!(user["routes"].as_array().unwrap().len(), 2);
        assert_eq!(user["routes"][0]["name"], "edited");
        assert!(!merge_missing_packaged_routes(&mut user, &pkg));
    }

    #[test]
    fn route_json_validation_accepts_canvas_points_and_rejects_out_of_bounds() {
        let valid = json!({"version":1,"canvas":8192,"routes":[{"id":"r1","name":"测试路线","region":"xysg","loop":false,"waypoints":[{"x":0,"y":0},{"x":8192,"y":4096}]}]});
        assert!(validate_routes(&valid).is_ok());
        let mut bad = valid.clone();
        bad["routes"][0]["waypoints"][1]["x"] = json!(9000);
        assert!(validate_routes(&bad).unwrap_err().contains("8192"));
        let mut dup = valid.clone();
        dup["routes"].as_array_mut().unwrap().push(valid["routes"][0].clone());
        assert!(validate_routes(&dup).unwrap_err().contains("重复"));
        let mut too_short = valid.clone();
        too_short["routes"][0]["waypoints"] = json!([{"x":1,"y":2}]);
        assert!(validate_routes(&too_short).is_err());
    }

    #[test]
    fn route_v2_segments_altitude_and_legacy_points_are_accepted() {
        let v2 = json!({"version":1,"canvas":8192,"routes":[{
            "id":"xysg_shiny_v2","name":"刷闪环线","region":"xysg","type":"shiny","loop":true,"startTeleportId":"tp_xysg_06",
            "segments":[
                {"index":0,"mode":"fly","action":"move","waypoints":[[3120,4050],[3280,4120]],
                 "altitudeEvents":[{"kind":"takeoff","x":3120,"y":4050},{"kind":"climb","x":3280,"y":4120,"atWaypoint":1}],
                 "scanDirs":4,"timeoutSec":45},
                {"index":1,"mode":"walk","action":"scan_and_fight","waypoints":[{"x":3350,"y":4180}],"scanDirs":4,"timeoutSec":90}
            ]}]});
        assert!(validate_routes(&v2).is_ok());
        let legacy_points = json!({"version":1,"canvas":8192,"routes":[{"id":"old","name":"旧路线","region":"xysg","points":[[10,20],[110,20]]}]});
        assert!(validate_routes(&legacy_points).is_ok());
        for (path, bad_value) in [("mode", json!("teleport")), ("action", json!("dance"))] {
            let mut bad = v2.clone();
            bad["routes"][0]["segments"][0][path] = bad_value;
            assert!(validate_routes(&bad).is_err());
        }
        let mut bad_event = v2.clone();
        bad_event["routes"][0]["segments"][0]["altitudeEvents"][0]["kind"] = json!("dive");
        assert!(validate_routes(&bad_event).is_err());
        let mut bad_point = legacy_points.clone();
        bad_point["routes"][0]["points"][0] = json!([9000, 20]);
        assert!(validate_routes(&bad_point).unwrap_err().contains("8192"));
        let mut no_shape = json!({"version":1,"canvas":8192,"routes":[{"id":"none","name":"空","region":"xysg"}]});
        assert!(validate_routes(&no_shape).is_err());
        let _ = &mut no_shape;
    }
}
