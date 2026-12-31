//! Serve only cached public wiki images and run the bundled data refresher.
use crate::AppState;
use serde_json::{Map, Value};
use std::path::{Path, PathBuf};
use std::process::Command;
use std::sync::Mutex;
use tauri::{http, AppHandle, Manager, State};

static REFRESH: Mutex<()> = Mutex::new(());
static EVENTS_REFRESH: Mutex<()> = Mutex::new(());
const SCOPES: [&str; 5] = ["character", "equipment", "kibo", "mount", "map"];

fn directory(state: &AppState) -> PathBuf {
    state.data_dir.join("wiki-data")
}

pub(crate) fn cached_kibo_catalog(app: &AppHandle) -> Option<PathBuf> {
    let state = app.try_state::<AppState>()?;
    let path = directory(&state).join("kibo-catalog.json");
    path.is_file().then_some(path)
}

fn load_json(path: &Path) -> Option<Value> {
    serde_json::from_slice(&std::fs::read(path).ok()?).ok()
}

#[tauri::command]
pub fn get_wiki_data(state: State<'_, AppState>) -> Value {
    let dir = directory(&state);
    let mut data = Map::new();
    for scope in SCOPES {
        if let Some(snapshot) = load_json(&dir.join(format!("{scope}.json"))) {
            data.insert(scope.to_string(), snapshot);
        }
    }
    if let Some(catalog) = load_json(&dir.join("kibo-catalog.json")) {
        data.insert("kiboCatalog".into(), catalog);
    }
    if let Some(homestead) = load_json(&dir.join("homestead-kibos.json")) {
        data.insert("homestead".into(), homestead);
    }
    if let Some(mounts) = load_json(&dir.join("mounts.json")) {
        data.insert("mounts".into(), mounts);
    }
    if let Some(events) = load_json(&dir.join("events.json")) {
        data.insert("events".into(), events);
    }
    Value::Object(data)
}

#[tauri::command]
pub async fn refresh_game_events(app: AppHandle) -> Result<Value, String> {
    tauri::async_runtime::spawn_blocking(move || {
        let state = app.state::<AppState>();
        let out_dir = directory(&state);
        let _guard = match EVENTS_REFRESH.try_lock() {
            Ok(g) => g,
            Err(_) => {
                if let Some(cached) = load_json(&out_dir.join("events.json")) {
                    return Ok(cached);
                }
                return Err("活动提醒正在更新中".into());
            }
        };
        let script = crate::runtime_paths::resolve_engine_file(Some(&app), "wiki_data_refresh.py")?;
        let python = crate::runtime_paths::resolve_python_exe(Some(&app));
        let mut command = Command::new(&python);
        command
            .arg(script)
            .arg("--scope")
            .arg("events")
            .arg("--out")
            .arg(&out_dir)
            .env("PYTHONIOENCODING", "utf-8")
            .env("PYTHONUTF8", "1");
        #[cfg(windows)]
        {
            use std::os::windows::process::CommandExt;
            command.creation_flags(0x0800_0000);
        }
        let output = command.output().map_err(|err| {
            crate::runtime_paths::format_python_spawn_error("启动活动提醒同步", &python, err)
        })?;
        if !output.status.success() {
            let error = String::from_utf8_lossy(&output.stderr);
            let reason = error
                .lines()
                .rev()
                .find(|line| !line.trim().is_empty())
                .unwrap_or("活动提醒获取失败");
            return Err(reason.to_string());
        }
        serde_json::from_slice(&output.stdout).map_err(|err| format!("活动数据格式错误：{err}"))
    })
    .await
    .map_err(|err| err.to_string())?
}

#[tauri::command]
pub async fn refresh_wiki_data(app: AppHandle, scope: String) -> Result<Value, String> {
    if !SCOPES.contains(&scope.as_str()) {
        return Err("无效的资料分类".into());
    }
    tauri::async_runtime::spawn_blocking(move || {
        let _refresh = REFRESH.try_lock().map_err(|_| "资料更新正在进行")?;
        let state = app.state::<AppState>();
        let script = crate::runtime_paths::resolve_engine_file(Some(&app), "wiki_data_refresh.py")?;
        let python = crate::runtime_paths::resolve_python_exe(Some(&app));
        let mut command = Command::new(&python);
        command.arg(script).arg("--scope").arg(&scope).arg("--out").arg(directory(&state))
            .env("PYTHONIOENCODING", "utf-8")
            .env("PYTHONUTF8", "1");
        if scope == "kibo" {
            let bundled = crate::runtime_paths::resolve_public_asset_or_write(
                Some(&app), "kibo-assets/kibo-catalog.json",
                include_str!("../../public/kibo-assets/kibo-catalog.json"),
            )?;
            command.arg("--bundled-kibo").arg(bundled);
            if let Ok(bundled_home) = crate::runtime_paths::resolve_public_asset_or_write(
                Some(&app), "homestead-kibos.json",
                include_str!("../../public/homestead-kibos.json"),
            ) {
                command.arg("--bundled-homestead").arg(bundled_home);
            }
        }
        if scope == "kibo" || scope == "mount" {
            if let Ok(bundled_mounts) = crate::runtime_paths::resolve_public_asset_or_write(
                Some(&app), "mounts.json",
                include_str!("../../public/mounts.json"),
            ) {
                command.arg("--bundled-mounts").arg(bundled_mounts);
            }
        }
        #[cfg(windows)]
        {
            use std::os::windows::process::CommandExt;
            command.creation_flags(0x0800_0000);
        }
        let output = command.output().map_err(|err| {
            crate::runtime_paths::format_python_spawn_error("启动资料更新", &python, err)
        })?;
        if !output.status.success() {
            let error = String::from_utf8_lossy(&output.stderr);
            let reason = error.lines().rev().find(|line| !line.trim().is_empty()).unwrap_or("资料更新失败");
            return Err(reason.to_string());
        }
        serde_json::from_slice(&output.stdout).map_err(|err| format!("更新结果格式错误：{err}"))
    }).await.map_err(|err| err.to_string())?
}

fn image_path(root: &Path, filename: &str) -> Option<(PathBuf, &'static str)> {
    let (key, extension) = filename.split_once('.')?;
    if key.len() != 64 || !key.bytes().all(|b| b.is_ascii_hexdigit()) {
        return None;
    }
    let mime = match extension {
        "png" => "image/png",
        "jpg" => "image/jpeg",
        "webp" => "image/webp",
        _ => return None,
    };
    let root = root.canonicalize().ok()?;
    let path = root.join(filename).canonicalize().ok()?;
    let metadata = path.metadata().ok()?;
    (path.parent() == Some(root.as_path()) && metadata.is_file() && metadata.len() <= 5_000_000)
        .then_some((path, mime))
}

pub(crate) fn serve_image(app: &AppHandle, request: http::Request<Vec<u8>>) -> http::Response<Vec<u8>> {
    let image = app.try_state::<AppState>().and_then(|state| {
        if request.method() != http::Method::GET {
            return None;
        }
        let filename = request.uri().path().strip_prefix('/')?;
        let (path, mime) = image_path(&directory(&state).join("images"), filename)?;
        std::fs::read(path).ok().map(|bytes| (mime, bytes))
    });
    match image {
        Some((mime, bytes)) => http::Response::builder().header("Content-Type", mime)
            .header("Cache-Control", "public, max-age=86400")
            .header("X-Content-Type-Options", "nosniff").body(bytes).unwrap(),
        None => http::Response::builder().status(404).body(Vec::new()).unwrap(),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn image_cache_rejects_traversal_and_non_image_extensions() {
        let dir = std::env::temp_dir().join(format!("aptools-wiki-image-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let filename = format!("{}.png", "a".repeat(64));
        std::fs::write(dir.join(&filename), b"test").unwrap();
        assert_eq!(image_path(&dir, &filename).unwrap().1, "image/png");
        assert!(image_path(&dir, &format!("../{filename}")).is_none());
        assert!(image_path(&dir, &format!("{}.html", "a".repeat(64))).is_none());
        std::fs::remove_file(dir.join(filename)).unwrap();
        std::fs::remove_dir(&dir).unwrap();
    }
}
