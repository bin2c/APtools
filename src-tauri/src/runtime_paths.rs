use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::OnceLock;
use std::time::{Duration, Instant};
use tauri::{AppHandle, Manager};

static CACHED_PYTHON_EXE: OnceLock<String> = OnceLock::new();

fn is_real_python(path: &Path) -> bool {
    if !path.is_file() {
        return false;
    }
    let lower = path.to_string_lossy().to_ascii_lowercase();
    // Windows 10/11 places a zero-byte App Execution Alias under WindowsApps that launches Microsoft Store.
    !lower.contains("windowsapps")
}

fn python_has_core_deps(path: &Path) -> bool {
    let mut cmd = Command::new(path);
    cmd.arg("-c")
        .arg("import cv2, numpy, PIL, windows_capture")
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null());
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        const CREATE_NO_WINDOW: u32 = 0x0800_0000;
        cmd.creation_flags(CREATE_NO_WINDOW);
    }
    let Ok(mut child) = cmd.spawn() else {
        return false;
    };
    let deadline = Instant::now() + Duration::from_secs(3);
    loop {
        match child.try_wait() {
            Ok(Some(status)) => return status.success(),
            Ok(None) => {
                if Instant::now() >= deadline {
                    let _ = child.kill();
                    let _ = child.wait();
                    return false;
                }
                std::thread::sleep(Duration::from_millis(25));
            }
            Err(_) => return false,
        }
    }
}

/// Gracefully wait for a child process to exit (giving it time to release keys / close OCR workers),
/// then force-kill with a bounded wait so shutdown or stop commands never deadlock.
pub fn stop_child_gracefully(mut child: Child, grace_ms: u64) {
    let deadline = Instant::now() + Duration::from_millis(grace_ms);
    loop {
        match child.try_wait() {
            Ok(Some(_)) => return,
            Ok(None) => {
                if Instant::now() >= deadline {
                    break;
                }
                std::thread::sleep(Duration::from_millis(25));
            }
            Err(_) => break,
        }
    }
    let _ = child.kill();
    let kill_deadline = Instant::now() + Duration::from_millis(350);
    loop {
        match child.try_wait() {
            Ok(Some(_)) | Err(_) => return,
            Ok(None) => {
                if Instant::now() >= kill_deadline {
                    return;
                }
                std::thread::sleep(Duration::from_millis(20));
            }
        }
    }
}

fn scan_versioned_python_dirs(parent: &Path, out: &mut Vec<PathBuf>) {
    let Ok(entries) = std::fs::read_dir(parent) else {
        return;
    };
    let mut dirs: Vec<PathBuf> = entries
        .flatten()
        .map(|e| e.path())
        .filter(|p| {
            p.is_dir()
                && p.file_name()
                    .and_then(|n| n.to_str())
                    .map(|n| n.to_ascii_lowercase().starts_with("python"))
                    .unwrap_or(false)
        })
        .collect();
    dirs.sort_by(|a, b| b.cmp(a));
    for dir in dirs {
        out.push(dir.join("python.exe"));
    }
}

/// Resolve a usable Python interpreter across portable bundles, standard Windows installs, and dev machines.
pub fn resolve_python_exe(app: Option<&AppHandle>) -> String {
    if let Ok(explicit) = std::env::var("APTOOLS_PYTHON_EXE")
        .or_else(|_| std::env::var("AZPR_PYTHON_EXE"))
    {
        let candidate = PathBuf::from(explicit.trim());
        if is_real_python(&candidate) {
            return candidate.to_string_lossy().to_string();
        }
    }

    if let Some(cached) = CACHED_PYTHON_EXE.get() {
        if Path::new(cached).is_file() {
            return cached.clone();
        }
    }

    let mut candidates: Vec<PathBuf> = Vec::new();
    let mut push_unique = |p: PathBuf| {
        if !candidates.iter().any(|existing| existing == &p) {
            candidates.push(p);
        }
    };

    if let Ok(exe) = std::env::current_exe() {
        if let Some(dir) = exe.parent() {
            push_unique(dir.join("python").join("python.exe"));
            push_unique(dir.join("runtime").join("python").join("python.exe"));
            push_unique(dir.join("resources").join("python").join("python.exe"));
        }
    }

    if let Some(app_handle) = app {
        if let Ok(res_dir) = app_handle.path().resource_dir() {
            push_unique(res_dir.join("python").join("python.exe"));
            push_unique(res_dir.join("runtime").join("python").join("python.exe"));
        }
    }

    if let Some(path_os) = std::env::var_os("PATH") {
        for dir in std::env::split_paths(&path_os) {
            push_unique(dir.join("python.exe"));
        }
    }

    if let Ok(local_app) = std::env::var("LOCALAPPDATA") {
        let local_root = PathBuf::from(local_app);
        let mut scanned = Vec::new();
        scan_versioned_python_dirs(&local_root.join("Programs").join("Python"), &mut scanned);
        for p in scanned {
            push_unique(p);
        }
        push_unique(local_root.join("miniconda3").join("python.exe"));
        push_unique(local_root.join("anaconda3").join("python.exe"));
    }

    if let Ok(prog_files) = std::env::var("ProgramFiles") {
        let mut scanned = Vec::new();
        scan_versioned_python_dirs(&PathBuf::from(prog_files), &mut scanned);
        for p in scanned {
            push_unique(p);
        }
    }

    {
        let mut scanned = Vec::new();
        scan_versioned_python_dirs(Path::new(r"C:\"), &mut scanned);
        for p in scanned {
            push_unique(p);
        }
    }

    let real_candidates: Vec<PathBuf> = candidates
        .into_iter()
        .filter(|c| is_real_python(c))
        .collect();

    // Prefer an interpreter that already has the core vision dependencies installed.
    for candidate in &real_candidates {
        if python_has_core_deps(candidate) {
            let resolved = candidate.to_string_lossy().to_string();
            let _ = CACHED_PYTHON_EXE.set(resolved.clone());
            return resolved;
        }
    }

    if let Some(first) = real_candidates.first() {
        let resolved = first.to_string_lossy().to_string();
        let _ = CACHED_PYTHON_EXE.set(resolved.clone());
        return resolved;
    }

    if let Ok(win_dir) = std::env::var("WINDIR") {
        let py_launcher = PathBuf::from(win_dir).join("py.exe");
        if py_launcher.is_file() {
            return py_launcher.to_string_lossy().to_string();
        }
    }

    "python".to_string()
}

pub fn candidate_roots(app: Option<&AppHandle>) -> Vec<PathBuf> {
    let mut roots: Vec<PathBuf> = Vec::new();
    let mut push_unique = |p: PathBuf| {
        if !roots.iter().any(|existing| existing == &p) {
            roots.push(p);
        }
    };

    #[cfg(debug_assertions)]
    {
        if let Some(workspace_root) = Path::new(env!("CARGO_MANIFEST_DIR")).parent() {
            push_unique(workspace_root.to_path_buf());
        }
    }

    if let Some(app_handle) = app {
        if let Ok(res_dir) = app_handle.path().resource_dir() {
            push_unique(res_dir.clone());
            push_unique(res_dir.join("_up_"));
        }
    }

    if let Ok(exe) = std::env::current_exe() {
        let mut cur = exe.parent();
        for _ in 0..5 {
            if let Some(dir) = cur {
                push_unique(dir.to_path_buf());
                push_unique(dir.join("resources"));
                push_unique(dir.join("resources").join("_up_"));
                push_unique(dir.join("_up_"));
                cur = dir.parent();
            }
        }
    }

    if let Ok(cwd) = std::env::current_dir() {
        push_unique(cwd.clone());
        push_unique(cwd.join("APtools"));
        push_unique(cwd.join("AzPrTools"));
        if let Some(parent) = cwd.parent() {
            push_unique(parent.to_path_buf());
        }
    }

    roots
}

pub fn resolve_engine_file(app: Option<&AppHandle>, rel: &str) -> Result<PathBuf, String> {
    for root in candidate_roots(app) {
        let direct_engine = root.join("engine").join(rel);
        if direct_engine.is_file() {
            return Ok(direct_engine);
        }
        let direct_root = root.join(rel);
        if direct_root.is_file() {
            return Ok(direct_root);
        }
    }
    Err(format!(
        "未找到内置引擎文件 engine/{rel}（请确认压缩包或安装目录完整，勿仅复制单个 exe）"
    ))
}

pub fn resolve_engine_dir(app: Option<&AppHandle>, rel: &str) -> Result<PathBuf, String> {
    for root in candidate_roots(app) {
        let direct_engine = root.join("engine").join(rel);
        if direct_engine.is_dir() {
            return Ok(direct_engine);
        }
        let direct_root = root.join(rel);
        if direct_root.is_dir() {
            return Ok(direct_root);
        }
    }
    Err(format!(
        "未找到内置引擎资源目录 engine/{rel}（请确认安装包或压缩包资源完整）"
    ))
}

/// Find a public asset file on disk, or materialize the compile-time embedded JSON into app_data_dir/runtime_assets.
pub fn resolve_public_asset_or_write(
    app: Option<&AppHandle>,
    sub_rel: &str,
    embedded_content: &str,
) -> Result<PathBuf, String> {
    for root in candidate_roots(app) {
        let under_public = root.join("public").join(sub_rel);
        if under_public.is_file() {
            return Ok(under_public);
        }
        let direct = root.join(sub_rel);
        if direct.is_file() {
            return Ok(direct);
        }
    }

    let base_dir = app
        .and_then(|a| a.path().app_data_dir().ok())
        .unwrap_or_else(|| std::env::temp_dir().join("APtools"));
    let target_dir = base_dir.join("runtime_assets");
    std::fs::create_dir_all(&target_dir).map_err(|e| format!("创建运行资源目录失败: {e}"))?;

    let file_name = Path::new(sub_rel)
        .file_name()
        .and_then(|n| n.to_str())
        .unwrap_or("asset.json");
    let target_file = target_dir.join(file_name);

    let needs_write = match std::fs::read_to_string(&target_file) {
        Ok(existing) => existing != embedded_content,
        Err(_) => true,
    };
    if needs_write {
        std::fs::write(&target_file, embedded_content.as_bytes())
            .map_err(|e| format!("写入内置资源 {file_name} 失败: {e}"))?;
    }
    Ok(target_file)
}

pub fn format_python_spawn_error(action_label: &str, python_exe: &str, err: std::io::Error) -> String {
    if err.kind() == std::io::ErrorKind::NotFound || python_exe == "python" {
        format!(
            "{action_label}失败（未检测到 Python 运行环境：{err}）。请安装 Python 3.11+ 并执行 pip install -r engine/requirements.txt，或在发行压缩包同目录放置 python/python.exe"
        )
    } else {
        format!("{action_label}失败（{python_exe}）：{err}")
    }
}
