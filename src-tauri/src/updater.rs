//! 内置更新器。
//!
//! 负责四件事：
//! 1. 从 CNB / GitHub / 自定义镜像读取 `version.json` 版本清单；
//! 2. 比较版本并返回更新说明、下载直链、大小与 SHA256；
//! 3. 下载更新包到应用数据目录 `updates/`，边下边发进度事件，完成后校验大小与哈希；
//! 4. 生成并启动替换脚本：等待本进程退出 → 解压 → robocopy 覆盖 → 重新启动。

use std::fs;
use std::io::Read;
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::time::{Duration, Instant};

use serde::{Deserialize, Serialize};
use tauri::{AppHandle, Emitter, Manager};

use crate::models::{AppSettings, UpdateCheckResult, UpdateDownloadResult};

pub const CNB_REPO: &str = "https://cnb.cool/ao1sora/APtools";

/// 只允许从这几个域名下载更新包，避免被篡改的清单指向任意地址。
const ALLOWED_DOWNLOAD_HOSTS: &[&str] = &[
    "github.com",
    "objects.githubusercontent.com",
    "release-assets.githubusercontent.com",
    "raw.githubusercontent.com",
    "cnb.cool",
];

/// GitHub Release 国内加速镜像前缀（仅在有 64 位 SHA256 强校验时启用，确保任何字节篡改都会被拒绝）。
const GITHUB_RELEASE_MIRRORS: &[(&str, &str)] = &[
    ("CDN 镜像", "https://cdn.gh-proxy.org/"),
    ("GHProxy 镜像", "https://gh-proxy.org/"),
    ("香港镜像", "https://hk.gh-proxy.org/"),
    ("EdgeOne 镜像", "https://edgeone.gh-proxy.org/"),
];

const GITHUB_RELEASE_PREFIX: &str = "https://github.com/bin2c/APtools/releases/download/";

const DOWNLOAD_PROGRESS_EVENT: &str = "update-download-progress";

#[derive(Debug, Clone, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct UpdateManifest {
    pub version: String,
    #[serde(default)]
    pub notes: String,
    #[serde(default)]
    pub url: String,
    #[serde(default)]
    pub size: u64,
    #[serde(default)]
    pub sha256: String,
    #[serde(default)]
    pub min_version: String,
    #[serde(default)]
    pub published_at: String,
    #[serde(default)]
    pub data_pack_version: String,
    #[serde(default)]
    pub patch: Option<PatchManifest>,
    #[serde(default)]
    pub deltas: Vec<PatchManifest>,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct PatchManifest {
    pub from_version: String,
    #[serde(default)]
    pub url: String,
    #[serde(default)]
    pub size: u64,
    #[serde(default)]
    pub sha256: String,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
struct DownloadProgress {
    downloaded: u64,
    total: u64,
    percent: f64,
    retrying: bool,
}

/// 临时 .ps1 文件，离开作用域自动删除。
struct TempScript(PathBuf);

impl Drop for TempScript {
    fn drop(&mut self) {
        let _ = fs::remove_file(&self.0);
    }
}

fn write_temp_ps1(script: &str) -> Result<TempScript, String> {
    let nanos = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| d.as_nanos())
        .unwrap_or(0);
    let path = std::env::temp_dir().join(format!(
        "aptools-ps-{}-{nanos}.ps1",
        std::process::id()
    ));
    let mut bytes = vec![0xEF, 0xBB, 0xBF];
    bytes.extend_from_slice(script.as_bytes());
    fs::write(&path, bytes).map_err(|e| format!("写入临时 PowerShell 脚本失败：{e}"))?;
    Ok(TempScript(path))
}

fn powershell_file_command(script: &TempScript) -> Command {
    // 必须走 -File：实测把脚本作为 -Command 参数时，某些脚本会 exit 0 但没有任何输出。
    let mut cmd = Command::new("powershell");
    cmd.args([
        "-NoProfile",
        "-NonInteractive",
        "-ExecutionPolicy",
        "Bypass",
        "-File",
    ])
    .arg(&script.0);
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        const CREATE_NO_WINDOW: u32 = 0x0800_0000;
        cmd.creation_flags(CREATE_NO_WINDOW);
    }
    cmd
}

fn escape_ps_single_quote(value: &str) -> String {
    value.replace('\'', "''")
}

fn clean_powershell_error(stderr: &str, stdout: &str) -> String {
    let raw = if stderr.trim().is_empty() { stdout } else { stderr };
    let line = raw
        .lines()
        .rev()
        .map(str::trim)
        .find(|l| !l.is_empty())
        .unwrap_or("PowerShell 执行失败");
    let line = line
        .trim_start_matches("Invoke-WebRequest : ")
        .trim_start_matches("Invoke-RestMethod : ");
    line.chars().take(240).collect()
}

fn run_powershell(script: &str, timeout: Duration) -> Result<String, String> {
    let script_file = write_temp_ps1(script)?;
    let mut cmd = powershell_file_command(&script_file);
    cmd.stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());
    let mut child = cmd
        .spawn()
        .map_err(|e| format!("无法启动 PowerShell：{e}"))?;
    let started = Instant::now();
    loop {
        match child.try_wait() {
            Ok(Some(status)) => {
                let mut out = String::new();
                if let Some(mut stream) = child.stdout.take() {
                    let _ = stream.read_to_string(&mut out);
                }
                let mut err = String::new();
                if let Some(mut stream) = child.stderr.take() {
                    let _ = stream.read_to_string(&mut err);
                }
                if !status.success() {
                    return Err(clean_powershell_error(&err, &out));
                }
                if out.trim().is_empty() {
                    return Err(format!(
                        "PowerShell 返回空结果（exit={:?}，stderr={}）",
                        status.code(),
                        err.trim()
                    ));
                }
                return Ok(out.trim().to_string());
            }
            Ok(None) => {
                if started.elapsed() > timeout {
                    let _ = child.kill();
                    let _ = child.wait();
                    return Err("请求超时，请检查网络后重试".to_string());
                }
                std::thread::sleep(Duration::from_millis(60));
            }
            Err(err) => return Err(format!("等待 PowerShell 失败：{err}")),
        }
    }
}

fn curl_get_text(url: &str, timeout_secs: u64) -> Result<String, String> {
    let connect_timeout = timeout_secs.clamp(4, 10).to_string();
    let max_time = timeout_secs.clamp(6, 20).to_string();
    let mut cmd = Command::new("curl.exe");
    cmd.args([
        "-sS",
        "-L",
        "--fail",
        "--connect-timeout",
        &connect_timeout,
        "--max-time",
        &max_time,
        "-A",
        "APtools-Updater",
        url,
    ]);
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        const CREATE_NO_WINDOW: u32 = 0x0800_0000;
        cmd.creation_flags(CREATE_NO_WINDOW);
    }
    cmd.stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());
    let output = cmd
        .output()
        .map_err(|e| format!("无法启动 curl.exe：{e}"))?;
    if !output.status.success() {
        let err = String::from_utf8_lossy(&output.stderr);
        let line = err
            .lines()
            .rev()
            .map(str::trim)
            .find(|l| !l.is_empty())
            .unwrap_or("curl 请求失败");
        return Err(line.chars().take(180).collect());
    }
    let text = String::from_utf8_lossy(&output.stdout).trim().to_string();
    if text.is_empty() {
        return Err("返回空内容".to_string());
    }
    Ok(text)
}

fn http_get_text(url: &str, timeout_secs: u64) -> Result<String, String> {
    // 优先用系统自带 curl.exe（无需 PowerShell 冷启动，支持 TLS 1.3 / HTTP2，耗时 <1s）；
    // 仅在 curl.exe 失败时回退 PowerShell（兼容某些仅配置了 IE/WinINET 系统代理的企业网络）。
    if let Ok(text) = curl_get_text(url, timeout_secs) {
        return Ok(text);
    }
    // 国内机器经常是「环境变量里有代理、但 IE/系统代理没设」。
    // 只走 Invoke-WebRequest 默认代理会直连 GitHub 被拦成 HTML；这里先试环境变量代理，再退回直连。
    //
    // 结果写到临时文件再由 Rust 读取：PowerShell 5.1 把含中文的 JSON 写到
    // 重定向 stdout 时会出现空输出（实测），走文件最稳。
    let nanos = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| d.as_nanos())
        .unwrap_or(0);
    let out_path = std::env::temp_dir().join(format!("aptools-fetch-{nanos}.json"));

    let script = r#"$ProgressPreference='SilentlyContinue'
[Net.ServicePointManager]::SecurityProtocol=[Net.SecurityProtocolType]::Tls12
$url='__URL__'
$out='__OUT__'
$proxy=$env:HTTPS_PROXY
if (-not $proxy) { $proxy=$env:ALL_PROXY }
$attempts=@()
if ($proxy) { $attempts += @{ Proxy = $proxy } }
$attempts += @{}
$last=''
$ok=$false
foreach ($opt in $attempts) {
  try {
    $p=@{ UseBasicParsing=$true; TimeoutSec=__TIMEOUT__; Uri=$url }
    foreach ($k in $opt.Keys) { $p[$k]=$opt[$k] }
    $r=Invoke-WebRequest @p
    [IO.File]::WriteAllText($out, $r.Content, (New-Object Text.UTF8Encoding($false)))
    $ok=$true
    break
  } catch { $last=$_.Exception.Message }
}
if (-not $ok) { Write-Error $last; exit 1 }
Write-Output 'saved'"#
    .replace("__URL__", &escape_ps_single_quote(url))
    .replace("__OUT__", &escape_ps_single_quote(&out_path.to_string_lossy()))
    .replace("__TIMEOUT__", &timeout_secs.to_string());

    let run_result = run_powershell(&script, Duration::from_secs(timeout_secs + 12));
    let text_result = fs::read_to_string(&out_path);
    let _ = fs::remove_file(&out_path);
    run_result?;
    let text = text_result.map_err(|e| format!("读取版本清单失败：{e}"))?;
    Ok(text.trim().to_string())
}

pub fn version_gt(latest: &str, current: &str) -> bool {
    let parse = |value: &str| -> Vec<u64> {
        value
            .trim()
            .trim_start_matches('v')
            .split('.')
            .map(|part| {
                part.chars()
                    .take_while(|c| c.is_ascii_digit())
                    .collect::<String>()
                    .parse::<u64>()
                    .unwrap_or(0)
            })
            .collect()
    };
    let (a, b) = (parse(latest), parse(current));
    for index in 0..a.len().max(b.len()) {
        let left = *a.get(index).unwrap_or(&0);
        let right = *b.get(index).unwrap_or(&0);
        if left != right {
            return left > right;
        }
    }
    false
}

fn manifest_file_name(settings: &AppSettings) -> &'static str {
    if settings.update_channel == "beta" {
        "version-beta.json"
    } else {
        "version.json"
    }
}

fn normalize_custom_url(raw: &str, file_name: &str) -> String {
    let trimmed = raw.trim();
    if trimmed.ends_with(".json") {
        trimmed.to_string()
    } else {
        format!("{}/{}", trimmed.trim_end_matches('/'), file_name)
    }
}

/// 按设置决定候选源：auto 并发竞速 CNB / Fastly CDN / GHProxy / GitHub，秒级返回最新版本。
fn manifest_candidates(settings: &AppSettings) -> Vec<(String, String)> {
    let file_name = manifest_file_name(settings);
    // CNB 的文件直链格式是 /-/git/raw/，不是 /-/raw/。
    let cnb = format!("{CNB_REPO}/-/git/raw/main/{file_name}");
    let fastly = format!("https://fastly.jsdelivr.net/gh/bin2c/APtools@main/{file_name}");
    let ghproxy = format!(
        "https://gh-proxy.org/https://raw.githubusercontent.com/bin2c/APtools/main/{file_name}"
    );
    let github = format!("https://raw.githubusercontent.com/bin2c/APtools/main/{file_name}");
    let custom = settings.gitee_mirror_url.trim();
    let auto = || {
        vec![
            ("CNB（国内直连）".to_string(), cnb.clone()),
            ("Fastly CDN（国内加速）".to_string(), fastly.clone()),
            ("GHProxy 镜像".to_string(), ghproxy.clone()),
            ("GitHub".to_string(), github.clone()),
        ]
    };
    match settings.update_mirror.as_str() {
        "cnb" => vec![
            ("CNB（国内直连）".to_string(), cnb),
            ("Fastly CDN（国内加速）".to_string(), fastly),
        ],
        "github" => vec![
            ("GitHub".to_string(), github),
            ("GHProxy 镜像".to_string(), ghproxy),
        ],
        // `custom` 是新值；`gitee` 是旧版本遗留值，有地址就按自定义镜像处理。
        "custom" | "gitee" => {
            if custom.is_empty() {
                auto()
            } else {
                vec![(
                    "自定义镜像".to_string(),
                    normalize_custom_url(custom, file_name),
                )]
            }
        }
        _ => auto(),
    }
}

fn parse_manifest(body: &str, label: &str) -> Result<UpdateManifest, String> {
    let trimmed = body.trim_start_matches('\u{feff}').trim();
    if !trimmed.starts_with('{') {
        let head: String = trimmed.chars().take(80).collect();
        return Err(format!(
            "{label} 返回的是网页而不是版本清单（通常是 404 或仓库还没初始化；开头：{head}）"
        ));
    }
    serde_json::from_str::<UpdateManifest>(trimmed)
        .map_err(|err| format!("{label} 版本清单格式错误：{err}"))
}

#[derive(Debug, Clone, Deserialize)]
#[serde(rename_all = "camelCase")]
struct HotPatchVersion {
    version: String,
    #[serde(default)]
    base_exe_version: String,
}

/// 读取当前实际运行版本：若存在与当前 EXE 基线一致且版本号更高的 `hotpatch_version.json`
/// （用于纯 Python/路线/资源热补丁，无需重编 38MB EXE），则返回热补丁版本号；否则返回编译期版本号。
fn resolve_current_version(exe_dir: Option<&Path>, compiled: &str) -> String {
    let base = compiled.trim().trim_start_matches('v');
    if let Some(dir) = exe_dir {
        let marker = dir.join("hotpatch_version.json");
        if let Ok(raw) = fs::read_to_string(&marker) {
            let clean = raw.trim_start_matches('\u{feff}').trim();
            if let Ok(hp) = serde_json::from_str::<HotPatchVersion>(clean) {
                let hp_ver = hp.version.trim().trim_start_matches('v');
                let hp_base = hp.base_exe_version.trim().trim_start_matches('v');
                if !hp_ver.is_empty() && hp_base == base && version_gt(hp_ver, base) {
                    return hp_ver.to_string();
                }
            }
        }
    }
    base.to_string()
}

pub fn current_app_version() -> String {
    let exe_dir = std::env::current_exe()
        .ok()
        .and_then(|p| p.parent().map(|d| d.to_path_buf()));
    resolve_current_version(exe_dir.as_deref(), env!("CARGO_PKG_VERSION"))
}

fn fetch_manifest(settings: &AppSettings) -> Result<(UpdateManifest, String), String> {
    let candidates = manifest_candidates(settings);
    let total = candidates.len();
    if total == 0 {
        return Err("没有可用的更新源".to_string());
    }
    let (tx, rx) = std::sync::mpsc::channel::<Result<(UpdateManifest, String), String>>();
    for (label, url) in candidates {
        let tx = tx.clone();
        std::thread::spawn(move || {
            let res = match http_get_text(&url, 10) {
                Ok(body) => parse_manifest(&body, &label).map(|m| (m, label)),
                Err(err) => Err(format!("{label}：{err}")),
            };
            let _ = tx.send(res);
        });
    }
    drop(tx);

    let current = current_app_version();
    let mut failures: Vec<String> = Vec::new();
    let mut best: Option<(UpdateManifest, String)> = None;
    let mut first_ok_at: Option<Instant> = None;

    for _ in 0..total {
        // 一旦拿到第一个有效清单，最多再等 1.5s 看其余更快/更新的源（例如 GitHub 比 CDN 新），
        // 绝不再因为单个被墙源傻等 20 秒！
        let wait_timeout = match first_ok_at {
            Some(t) => Duration::from_millis(1500).saturating_sub(t.elapsed()),
            None => Duration::from_secs(14),
        };
        if first_ok_at.is_some() && wait_timeout.is_zero() {
            break;
        }
        match rx.recv_timeout(wait_timeout) {
            Ok(Ok((manifest, label))) => {
                if first_ok_at.is_none() {
                    first_ok_at = Some(Instant::now());
                }
                let better = best.as_ref().map_or(true, |(old, _)| {
                    version_gt(&manifest.version, &old.version)
                        || (manifest.version == old.version
                            && select_patch(old, &current, true).is_none()
                            && select_patch(&manifest, &current, true).is_some())
                });
                if better {
                    best = Some((manifest, label));
                }
            }
            Ok(Err(err)) => failures.push(err),
            Err(_) => break,
        }
    }
    best.ok_or_else(|| {
        if failures.is_empty() {
            "检查更新超时，请检查网络连接或切换更新源".to_string()
        } else {
            failures.join("；")
        }
    })
}

fn valid_sha256(value: &str) -> bool {
    value.len() == 64 && value.bytes().all(|b| b.is_ascii_hexdigit())
}

fn bundled_python(exe: &Path) -> Option<PathBuf> {
    let python = exe.parent()?.join("python").join("python.exe");
    python.is_file().then_some(python)
}

/// 选择最优增量包：
/// - 优先支持跨版本的纯文件热补丁（`.hotpatch.zip`，不含大 EXE、免 MSDelta、100% 合并成功）
/// - 其次支持 MSDelta 差分包（`.apdelta.zip`，需随包 Python）
/// - 最后回退传统 `patch` 补丁包
fn select_patch<'a>(
    manifest: &'a UpdateManifest,
    current: &str,
    can_expand: bool,
) -> Option<&'a PatchManifest> {
    let matches = |p: &PatchManifest| {
        !p.url.trim().is_empty() && p.from_version.trim().trim_start_matches('v') == current
    };
    let legacy = manifest.patch.as_ref().filter(|p| matches(p));
    manifest
        .deltas
        .iter()
        .filter(|p| {
            let fname = file_name_from_url(&p.url);
            let is_hotpatch = fname.ends_with(".hotpatch.zip");
            let is_delta = fname.ends_with(".apdelta.zip");
            let supported = is_hotpatch || (is_delta && can_expand);
            supported
                && matches(p)
                && p.size > 0
                && (manifest.size == 0 || p.size < manifest.size)
                && legacy.is_none_or(|old| old.size == 0 || p.size <= old.size)
                && valid_sha256(&p.sha256)
                && validate_download_url(&p.url).is_ok()
        })
        .min_by_key(|p| p.size)
        .or(legacy)
}

/// 检查更新。网络失败不返回 Err，而是把原因写进 `source`，让设置页能直接展示。
pub fn check(settings: &AppSettings) -> UpdateCheckResult {
    let current = current_app_version();
    let channel = settings.update_channel.clone();
    match fetch_manifest(settings) {
        Ok((manifest, label)) => {
            let latest = manifest.version.trim().trim_start_matches('v').to_string();
            let has_update = version_gt(&latest, &current);
            let mut notes = if has_update {
                if manifest.notes.trim().is_empty() {
                    format!("发现新版本 v{latest}")
                } else {
                    manifest.notes.clone()
                }
            } else {
                "已是最新版本".to_string()
            };
            if has_update
                && !manifest.min_version.trim().is_empty()
                && version_gt(&manifest.min_version, &current)
            {
                notes = format!(
                    "该版本要求先升级到 v{}。\n{}",
                    manifest.min_version.trim().trim_start_matches('v'),
                    notes
                );
            }
            // 只有「清单提供补丁 + 补丁正好从当前版本出发」才走增量。
            let patch = if has_update {
                let can_expand = std::env::current_exe()
                    .ok()
                    .and_then(|exe| bundled_python(&exe))
                    .is_some();
                select_patch(&manifest, &current, can_expand)
            } else {
                None
            };
            let (patch_available, patch_from_version, patch_url, patch_size, patch_sha256) =
                match patch {
                    Some(patch) => (
                        true,
                        patch.from_version.clone(),
                        patch.url.clone(),
                        patch.size,
                        patch.sha256.clone(),
                    ),
                    None => (false, String::new(), String::new(), 0, String::new()),
                };
            UpdateCheckResult {
                current_version: current,
                latest_version: latest,
                has_update,
                source: label,
                data_pack_version: if manifest.data_pack_version.trim().is_empty() {
                    "内置".to_string()
                } else {
                    manifest.data_pack_version.clone()
                },
                checked_at: chrono::Utc::now().to_rfc3339(),
                notes,
                channel,
                download_url: manifest.url,
                download_size: manifest.size,
                sha256: manifest.sha256,
                published_at: manifest.published_at,
                min_version: manifest.min_version,
                patch_available,
                patch_from_version,
                patch_url,
                patch_size,
                patch_sha256,
            }
        }
        Err(err) => UpdateCheckResult {
            current_version: current.clone(),
            latest_version: current,
            has_update: false,
            source: format!("检查失败：{err}"),
            data_pack_version: "内置".to_string(),
            checked_at: chrono::Utc::now().to_rfc3339(),
            notes: "无法获取版本清单。可以切换更新源，或稍后重试。".to_string(),
            channel,
            download_url: String::new(),
            download_size: 0,
            sha256: String::new(),
            published_at: String::new(),
            min_version: String::new(),
            patch_available: false,
            patch_from_version: String::new(),
            patch_url: String::new(),
            patch_size: 0,
            patch_sha256: String::new(),
        },
    }
}

fn updates_dir(app: &AppHandle) -> Result<PathBuf, String> {
    let base = app
        .path()
        .app_data_dir()
        .map_err(|err| format!("无法定位应用数据目录：{err}"))?;
    Ok(base.join("updates"))
}

fn validate_download_url(url: &str) -> Result<(), String> {
    let trimmed = url.trim();
    let lower = trimmed.to_ascii_lowercase();
    if !lower.starts_with("https://") {
        return Err("更新包地址必须是 https".to_string());
    }
    let rest = &lower["https://".len()..];
    let authority = rest.split(['/', '?', '#']).next().unwrap_or("");
    // 防止 https://github.com@evil.example 这类 userinfo 伪装
    let host = authority.rsplit('@').next().unwrap_or(authority);
    let host = host.split(':').next().unwrap_or(host);
    let allowed = ALLOWED_DOWNLOAD_HOSTS
        .iter()
        .any(|allowed| host == *allowed || host.ends_with(&format!(".{allowed}")));
    if !allowed {
        return Err(format!("更新包域名不在白名单内：{host}"));
    }
    Ok(())
}

fn sanitize_file_name(name: &str) -> String {
    let cleaned: String = name
        .chars()
        .map(|c| match c {
            '/' | '\\' | ':' | '*' | '?' | '"' | '<' | '>' | '|' => '_',
            other => other,
        })
        .collect();
    let cleaned = cleaned.trim().trim_start_matches('.');
    if cleaned.is_empty() {
        "aptools-update.zip".to_string()
    } else {
        cleaned.to_string()
    }
}

fn file_name_from_url(url: &str) -> String {
    let no_query = url.split(['?', '#']).next().unwrap_or(url);
    let name = no_query
        .rsplit('/')
        .next()
        .filter(|part| !part.trim().is_empty())
        .unwrap_or("aptools-update.zip");
    sanitize_file_name(name)
}

/// Use the helper embedded in this build, never a script supplied by the update.
fn expand_delta(package: &Path, hash: &str) -> Result<PathBuf, String> {
    let exe = std::env::current_exe().map_err(|e| e.to_string())?;
    let python = bundled_python(&exe).ok_or("缺少便携版 Python，请改用完整包")?;
    let ready = package.with_extension("ready.zip");
    let mut cmd = Command::new(python);
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        cmd.creation_flags(0x0800_0000);
    }
    let output = cmd
        .args([
            "-I",
            "-B",
            "-c",
            include_str!("../../tools/update_delta.py"),
            "expand",
        ])
        .arg(exe)
        .arg(package)
        .arg(&ready)
        .arg(hash)
        .output()
        .map_err(|e| format!("启动差分合并失败：{e}"))?;
    if !output.status.success() || !ready.is_file() {
        let detail = String::from_utf8_lossy(&output.stderr);
        let reason = detail.lines().last().unwrap_or("合并失败");
        return Err(format!(
            "差分补丁无法合并，原程序未改动，请改下完整包（{reason}）"
        ));
    }
    Ok(ready)
}

/// 把进程退出状态格式化成可诊断文本（十进制 + 十六进制），便于用户日志里区分
/// 0xC0000022（拒绝访问 / 被安全软件拦截）、0xC0000135（缺依赖）、0xC0000005（崩溃）等。
fn describe_exit_status(status: &std::process::ExitStatus) -> String {
    match status.code() {
        Some(code) => format!("退出码 {code}（0x{:08X}）", code as u32),
        None => "无退出码".to_string(),
    }
}

fn sha256_file(path: &Path) -> Result<String, String> {
    use sha2::{Digest, Sha256};
    let mut file = fs::File::open(path).map_err(|err| format!("读取文件失败：{err}"))?;
    let mut hasher = Sha256::new();
    let mut buf = vec![0u8; 1 << 20];
    loop {
        let n = file
            .read(&mut buf)
            .map_err(|err| format!("读取文件失败：{err}"))?;
        if n == 0 {
            break;
        }
        hasher.update(&buf[..n]);
    }
    let digest = hasher.finalize();
    let mut hex = String::with_capacity(digest.len() * 2);
    for b in digest.iter() {
        use std::fmt::Write as _;
        let _ = write!(hex, "{:02x}", b);
    }
    Ok(hex)
}

fn file_len(path: &Path) -> u64 {
    fs::metadata(path).map(|m| m.len()).unwrap_or(0)
}

#[derive(Default)]
struct TransferProgress {
    peak: u64,
}

impl TransferProgress {
    fn sample(&mut self, bytes: u64, total: u64) -> DownloadProgress {
        let current = if total == 0 { bytes } else { bytes.min(total) };
        self.peak = self.peak.max(current);
        DownloadProgress {
            downloaded: current,
            total,
            percent: if total > 0 {
                (self.peak as f64 / total as f64 * 100.0).min(99.0)
            } else { 0.0 },
            retrying: current < self.peak,
        }
    }
}

/// 用 PowerShell 脚本下载并校验，Ok 返回实际 SHA256（小写）。
/// 无法启动、非零退出、空输出都返回带诊断信息的错误文本，由调用方决定是否回退 curl.exe。
fn download_with_powershell(
    progress: &mut TransferProgress,
    app: &AppHandle,
    script_file: &TempScript,
    url: &str,
    final_path: &Path,
    expected: &str,
    size: u64,
    part_path: &Path,
) -> Result<String, String> {
    let mut cmd = powershell_file_command(script_file);
    cmd.arg(url)
        .arg(final_path)
        .arg(expected)
        .arg(size.to_string());
    cmd.stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());
    let mut child = cmd
        .spawn()
        .map_err(|err| format!("无法启动 PowerShell：{err}"))?;

    let started = Instant::now();
    let mut last_emit = started - Duration::from_secs(1);
    loop {
        match child.try_wait() {
            Ok(Some(status)) => {
                let mut out = String::new();
                if let Some(mut stream) = child.stdout.take() {
                    let _ = stream.read_to_string(&mut out);
                }
                let mut err = String::new();
                if let Some(mut stream) = child.stderr.take() {
                    let _ = stream.read_to_string(&mut err);
                }
                if !status.success() {
                    return Err(format!(
                        "PowerShell {}：{}",
                        describe_exit_status(&status),
                        clean_powershell_error(&err, &out)
                    ));
                }
                return Ok(out.trim().to_ascii_lowercase());
            }
            Ok(None) => {
                if last_emit.elapsed() >= Duration::from_millis(400) {
                    let _ = app.emit(DOWNLOAD_PROGRESS_EVENT, progress.sample(file_len(part_path), size));
                    last_emit = Instant::now();
                }
                if started.elapsed() > Duration::from_secs(1800) {
                    let _ = child.kill();
                    let _ = child.wait();
                    return Err("下载超时（30 分钟），请检查网络后重试".to_string());
                }
                std::thread::sleep(Duration::from_millis(120));
            }
            Err(err) => {
                return Err(format!("等待 PowerShell 下载进程失败：{err}"));
            }
        }
    }
}

/// 为 GitHub Release 资产构建多镜像候选下载链（仅当具备有效 SHA256 校验时启用国内镜像加速）。
/// 优先级：CNB 国内原生直连 → CDN/GHProxy 国内加速镜像 → GitHub 直连。
fn build_download_candidates(url: &str, expected_sha256: &str) -> Vec<(String, String)> {
    let mut out: Vec<(String, String)> = Vec::new();
    let trimmed = url.trim();
    if valid_sha256(expected_sha256) {
        if let Some(rel) = trimmed.strip_prefix(GITHUB_RELEASE_PREFIX) {
            out.push((
                "CNB 国内直连".to_string(),
                format!("{CNB_REPO}/-/releases/download/{rel}"),
            ));
            for (label, prefix) in GITHUB_RELEASE_MIRRORS {
                out.push(((*label).to_string(), format!("{prefix}{trimmed}")));
            }
        }
    }
    out.push(("直连源".to_string(), trimmed.to_string()));
    out
}

/// 优先使用系统自带 curl.exe 下载（支持 HTTP/2、TLS 1.3、低速自动熔断切换镜像与断点续传）。
fn download_with_curl(
    progress: &mut TransferProgress,
    app: &AppHandle,
    url: &str,
    final_path: &Path,
    expected: &str,
    size: u64,
    allow_resume: bool,
) -> Result<String, String> {
    let curl_part = final_path.with_extension(format!("curl.{expected}.part"));
    if !allow_resume {
        let _ = fs::remove_file(&curl_part);
    }

    let mut cmd = Command::new("curl.exe");
    let mut args: Vec<&str> = vec![
        "-L",
        "--fail",
        "--silent",
        "--show-error",
        "--retry",
        "2",
        "--retry-delay",
        "1",
        "--connect-timeout",
        "12",
        // 若连续 12 秒速度低于 20 KB/s，立刻中断并切换下一个加速镜像，杜绝死等 30 分钟
        "--speed-limit",
        "20480",
        "--speed-time",
        "12",
        "-A",
        "APtools-Updater",
    ];
    if allow_resume && file_len(&curl_part) > 0 && (size == 0 || file_len(&curl_part) < size) {
        args.push("-C");
        args.push("-");
    }
    args.push("-o");
    cmd.args(&args).arg(&curl_part).arg(url);
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        const CREATE_NO_WINDOW: u32 = 0x0800_0000;
        cmd.creation_flags(CREATE_NO_WINDOW);
    }
    cmd.stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::piped());
    let mut child = cmd
        .spawn()
        .map_err(|err| format!("无法启动 curl.exe：{err}"))?;

    let started = Instant::now();
    let mut last_emit = started - Duration::from_secs(1);
    loop {
        match child.try_wait() {
            Ok(Some(status)) => {
                let mut err = String::new();
                if let Some(mut stream) = child.stderr.take() {
                    let _ = stream.read_to_string(&mut err);
                }
                if !status.success() {
                    let _ = fs::remove_file(&curl_part);
                    let line = err
                        .lines()
                        .rev()
                        .map(str::trim)
                        .find(|l| !l.is_empty())
                        .unwrap_or("curl.exe 执行失败");
                    let line: String = line.chars().take(240).collect();
                    return Err(format!(
                        "curl.exe {}：{}",
                        describe_exit_status(&status),
                        line
                    ));
                }
                break;
            }
            Ok(None) => {
                if last_emit.elapsed() >= Duration::from_millis(350) {
                    let _ = app.emit(DOWNLOAD_PROGRESS_EVENT, progress.sample(file_len(&curl_part), size));
                    last_emit = Instant::now();
                }
                if started.elapsed() > Duration::from_secs(900) {
                    let _ = child.kill();
                    let _ = child.wait();
                    let _ = fs::remove_file(&curl_part);
                    return Err("curl.exe 下载超时（15 分钟）".to_string());
                }
                std::thread::sleep(Duration::from_millis(100));
            }
            Err(err) => {
                let _ = fs::remove_file(&curl_part);
                return Err(format!("等待 curl.exe 失败：{err}"));
            }
        }
    }

    let bytes = file_len(&curl_part);
    if size > 0 && bytes != size {
        let _ = fs::remove_file(&curl_part);
        return Err(format!(
            "更新包大小校验失败：期望 {size} 字节，实际 {bytes} 字节"
        ));
    }
    let actual_sha = sha256_file(&curl_part)?;
    if !valid_sha256(&actual_sha) || (!expected.is_empty() && actual_sha != expected) {
        let _ = fs::remove_file(&curl_part);
        return Err("SHA256 校验失败，请重新下载".to_string());
    }
    for attempt in 0..=4 {
        match fs::rename(&curl_part, final_path) {
            Ok(()) => break,
            Err(err) if attempt < 4 && matches!(err.raw_os_error(), Some(32 | 33)) => {
                std::thread::sleep(Duration::from_millis(100 << attempt));
            }
            Err(err) => return Err(format!("替换更新包失败：{err}")),
        }
    }
    Ok(actual_sha)
}

fn verified_package(path: &Path, hash: &str, size: u64) -> bool {
    valid_sha256(hash) && (size == 0 || file_len(path) == size)
        && sha256_file(path).is_ok_and(|actual| actual == hash)
}

// Windows scanners may allow reading a ZIP but deny rename/delete (sharing violation).
// Copy to a new directory without touching the occupied file, then verify again.
fn recover_package(source: &Path, target: &Path, hash: &str, size: u64) -> Option<PathBuf> {
    if !verified_package(source, hash, size) { return None; }
    let parent = target.parent()?;
    let name = target.file_name()?;
    let stamp = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).ok()?.as_nanos();
    let dir = parent.join(format!("retry-{stamp}"));
    fs::create_dir(&dir).ok()?;
    let output = dir.join(name);
    if fs::copy(source, &output).is_ok() && verified_package(&output, hash, size) {
        let _ = fs::remove_file(source);
        Some(output)
    } else {
        let _ = fs::remove_file(output);
        let _ = fs::remove_dir(dir);
        None
    }
}

#[cfg(windows)]
fn download_lock(dir: &Path) -> Result<fs::File, String> {
    use std::os::windows::fs::OpenOptionsExt;
    fs::OpenOptions::new().create(true).truncate(false).write(true).share_mode(0)
        .open(dir.join("download.lock"))
        .map_err(|err| if err.raw_os_error() == Some(32) {
            "另一 APtools 实例正在下载，请等待下载完成".to_string()
        } else { format!("无法锁定更新目录：{err}") })
}

/// 下载更新包并校验。下载中每 ~400ms 发一次 `update-download-progress` 事件。
fn download_update_blocking(
    app: AppHandle,
    url: String,
    sha256: String,
    size: u64,
) -> Result<UpdateDownloadResult, String> {
    static DOWNLOAD: std::sync::Mutex<()> = std::sync::Mutex::new(());
    let _guard = DOWNLOAD.try_lock().map_err(|_| "已有更新包正在下载，请稍候".to_string())?;
    validate_download_url(&url)?;
    let dir = updates_dir(&app)?;
    fs::create_dir_all(&dir).map_err(|err| format!("创建更新目录失败：{err}"))?;

    let file_name = file_name_from_url(&url);
    #[cfg(windows)]
    let _lock = download_lock(&dir)?;
    let mut final_path = dir.join(&file_name);
    let expected = sha256.trim().to_ascii_lowercase();
    let is_delta = file_name.ends_with(".apdelta.zip");
    if (is_delta || !expected.is_empty()) && !valid_sha256(&expected) {
        return Err("更新清单缺少有效的 SHA256".to_string());
    }
    let part_path = dir.join(format!("{file_name}.{expected}.part"));
    let script_file = write_temp_ps1(include_str!("download_update.ps1"))?;

    let mut progress = TransferProgress::default();
    let curl_part = final_path.with_extension(format!("curl.{expected}.part"));
    let actual_sha = if verified_package(&final_path, &expected, size) {
        expected.clone()
    } else if let Some(saved) = recover_package(&curl_part, &final_path, &expected, size) {
        final_path = saved;
        expected.clone()
    } else if let Some(saved) = recover_package(&part_path, &final_path, &expected, size) {
        final_path = saved;
        expected.clone()
    } else {
        // 1. 优先通过 curl.exe 依次尝试国内加速镜像 + 直连源（每个源带 20KB/s×12s 低速自动切换）
        let candidates = build_download_candidates(&url, &expected);
        let mut errors: Vec<String> = Vec::new();
        let mut downloaded_sha: Option<String> = None;
        for (idx, (label, cand_url)) in candidates.iter().enumerate() {
            match download_with_curl(
                &mut progress,
                &app,
                cand_url,
                &final_path,
                &expected,
                size,
                idx == 0,
            ) {
                Ok(sha) => {
                    downloaded_sha = Some(sha);
                    break;
                }
                Err(err) => {
                    if let Some(saved) = recover_package(&curl_part, &final_path, &expected, size) {
                        final_path = saved;
                        downloaded_sha = Some(expected.clone());
                        break;
                    }
                    errors.push(format!("{label}({err})"));
                }
            }
        }
        // 2. 若所有 curl 镜像均失败（例如企业内网仅配置了 WinINET 系统代理），再回退 PowerShell 下载
        if let Some(sha) = downloaded_sha {
            sha
        } else {
            let mut ps_sha: Option<String> = None;
            for (label, cand_url) in candidates.iter().take(2).chain(candidates.last().into_iter()) {
                match download_with_powershell(
                    &mut progress, &app, &script_file, cand_url, &final_path, &expected, size, &part_path,
                ) {
                    Ok(sha) => {
                        ps_sha = Some(sha);
                        break;
                    }
                    Err(ps_err) => {
                        if let Some(saved) = recover_package(&part_path, &final_path, &expected, size) {
                            final_path = saved;
                            ps_sha = Some(expected.clone());
                            break;
                        }
                        errors.push(format!("PS/{label}({ps_err})"));
                    }
                }
            }
            ps_sha.ok_or_else(|| {
                let tail: Vec<String> = errors.into_iter().rev().take(3).rev().collect();
                format!("多线路下载均失败：{}", tail.join("；"))
            })?
        }
    };
    if !valid_sha256(&actual_sha) || (!expected.is_empty() && actual_sha != expected) {
        return Err("SHA256 校验失败，请重新下载".to_string());
    }
    let bytes = fs::metadata(&final_path)
        .map_err(|err| format!("读取更新包信息失败：{err}"))?
        .len();
    if size > 0 && bytes != size {
        let _ = fs::remove_file(&final_path);
        return Err(format!(
            "更新包大小校验失败：期望 {size} 字节，实际 {bytes} 字节"
        ));
    }

    let install_path = if is_delta {
        expand_delta(&final_path, &expected)?
    } else {
        final_path
    };
    let _ = app.emit(
        DOWNLOAD_PROGRESS_EVENT,
        DownloadProgress {
            downloaded: bytes,
            total: bytes,
            percent: 100.0,
            retrying: false,
        },
    );
    Ok(UpdateDownloadResult {
        path: install_path.to_string_lossy().to_string(),
        bytes,
        sha256: actual_sha,
        verified: !expected.is_empty(),
    })
}

#[tauri::command]
pub async fn download_update(
    app: AppHandle,
    url: String,
    sha256: String,
    size: u64,
) -> Result<UpdateDownloadResult, String> {
    tauri::async_runtime::spawn_blocking(move || download_update_blocking(app, url, sha256, size))
        .await
        .map_err(|err| format!("下载任务异常：{err}"))?
}

fn build_install_script(
    zip: &Path,
    install_dir: &Path,
    exe: &Path,
    log: &Path,
    is_patch: bool,
) -> String {
    // Windows PowerShell 5.1 Expand-Archive cannot reliably handle verbatim paths.
    let quote = |value: &Path| {
        let raw = value.to_string_lossy();
        if let Some(share) = raw.strip_prefix(r"\\?\UNC\") {
            return escape_ps_single_quote(&format!(r"\\{share}"));
        }
        escape_ps_single_quote(raw.strip_prefix(r"\\?\").unwrap_or(&raw))
    };
    let is_patch_literal = if is_patch { "$true" } else { "$false" };
    format!(
        r#"$ErrorActionPreference = 'Stop'
$Host.UI.RawUI.WindowTitle = 'APtools 自动更新程序'
$zip = '{zip}'
$install = '{install}'
$exe = '{exe}'
$log = '{log}'
$isPatch = {is_patch}
function Write-Log([string]$message) {{
  $line = "[" + (Get-Date -Format 'HH:mm:ss') + "] " + $message
  Write-Host $line -ForegroundColor Cyan
  ("[" + (Get-Date -Format 'yyyy-MM-dd HH:mm:ss') + "] " + $message) | Out-File -FilePath $log -Encoding utf8 -Append
}}
Write-Host "==================================================" -ForegroundColor DarkCyan
Write-Host "  APtools 自动更新（用户数据保存在独立目录，不会丢失）" -ForegroundColor White
Write-Host "==================================================" -ForegroundColor DarkCyan
try {{
  Write-Log "[1/5] 等待 APtools 主程序退出..."
  for ($i = 0; $i -lt 40; $i++) {{
    $running = $false
    foreach ($p in @(Get-Process -Name 'APtools' -ErrorAction SilentlyContinue)) {{
      try {{ if ($p.Path -eq $exe) {{ $running = $true }} }} catch {{ $running = $true }}
    }}
    if (-not $running) {{ break }}
    Start-Sleep -Milliseconds 300
  }}
  # 若等待 12 秒后旧进程仍未退出，强制结束同路径旧进程以防止永久锁死
  foreach ($p in @(Get-Process -Name 'APtools' -ErrorAction SilentlyContinue)) {{
    try {{
      if ($p.Path -eq $exe) {{
        Write-Log ("旧主程序未及时退出，正在结束 PID=" + $p.Id)
        Stop-Process -Id $p.Id -Force -ErrorAction SilentlyContinue
      }}
    }} catch {{}}
  }}
  # 清理同安装目录下残留的随包 python.exe 子进程，避免锁住 engine/python 导致覆盖失败
  $installPrefix = $install.TrimEnd('\') + '\'
  foreach ($py in @(Get-Process -Name 'python' -ErrorAction SilentlyContinue)) {{
    try {{
      if ($py.Path -and $py.Path.StartsWith($installPrefix, [StringComparison]::OrdinalIgnoreCase)) {{
        Write-Log ("结束残留子进程 python.exe PID=" + $py.Id)
        Stop-Process -Id $py.Id -Force -ErrorAction SilentlyContinue
      }}
    }} catch {{}}
  }}
  Start-Sleep -Milliseconds 300

  $tmp = Join-Path $env:TEMP ('aptools-update-' + [guid]::NewGuid().ToString('N'))
  Write-Log "[2/5] 高速解压更新包..."
  try {{
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    [System.IO.Compression.ZipFile]::ExtractToDirectory($zip, $tmp)
  }} catch {{
    Write-Log ("ZipFile 解压回退 Expand-Archive：" + $_.Exception.Message)
    Expand-Archive -LiteralPath $zip -DestinationPath $tmp -Force
  }}
  if ($isPatch) {{
    Write-Log "[3/5] 准备应用增量补丁..."
    $src = $tmp
    $deleteFile = Join-Path $tmp '_delete.txt'
    if (Test-Path $deleteFile) {{
      Get-Content -LiteralPath $deleteFile -Encoding UTF8 | ForEach-Object {{
        $rel = $_.Trim()
        if ($rel -and $rel -notmatch '(^|[\\/])\.\.([\\/]|$)') {{
          Remove-Item -LiteralPath (Join-Path $install $rel) -Force -ErrorAction SilentlyContinue
        }}
      }}
    }}
  }} else {{
    $src = Join-Path $tmp 'APtools'
    if (-not (Test-Path (Join-Path $src 'APtools.exe'))) {{ $src = $tmp }}
    if (-not (Test-Path (Join-Path $src 'APtools.exe'))) {{ throw '更新包内未找到 APtools.exe' }}
  }}

  # 清理旧版手动 bat / 旧升级脚本，避免更新后残留
  foreach ($legacy in @('一键收菜.bat', '自动出售.bat', '自动孵化.bat', '自动孵化（演练·不点击）.bat', '自动磨坊.bat', '查看图鉴技能进度.bat', '更新并启动.bat', '验证说明-定位重写.txt', 'APtools.exe.new')) {{
    Remove-Item -LiteralPath (Join-Path $install $legacy) -Force -ErrorAction SilentlyContinue
  }}

  # 若本次更新包含新 APtools.exe，清理旧热补丁标记并把旧 exe 移走为 .bak-old（避开杀软/句柄锁死）
  $newExe = Join-Path $src 'APtools.exe'
  if (Test-Path $newExe) {{
    if (-not (Test-Path (Join-Path $src 'hotpatch_version.json'))) {{
      Remove-Item -LiteralPath (Join-Path $install 'hotpatch_version.json') -Force -ErrorAction SilentlyContinue
    }}
  }}
  if ((Test-Path $newExe) -and (Test-Path $exe)) {{
    $bak = $exe + '.bak-old'
    for ($try = 0; $try -lt 10; $try++) {{
      try {{
        if (Test-Path $bak) {{ Remove-Item -LiteralPath $bak -Force -ErrorAction SilentlyContinue }}
        Move-Item -LiteralPath $exe -Destination $bak -Force
        break
      }} catch {{
        Start-Sleep -Milliseconds 400
      }}
    }}
  }}

  Write-Log "[4/5] 覆盖安装到 $install ..."
  $null = robocopy $src $install /E /XF '_delete.txt' '_patch.json' /NFL /NDL /NJH /NJS /R:8 /W:2
  if ($LASTEXITCODE -ge 8) {{ throw "robocopy 失败，退出码 $LASTEXITCODE" }}

  # 若 APtools.exe 在更新包中，核对已落盘的新 exe 大小一致，防止静默退回旧版
  if (Test-Path $newExe) {{
    $wantLen = (Get-Item -LiteralPath $newExe).Length
    $gotLen = if (Test-Path $exe) {{ (Get-Item -LiteralPath $exe).Length }} else {{ -1 }}
    if ($gotLen -ne $wantLen) {{
      Copy-Item -LiteralPath $newExe -Destination $exe -Force
    }}
  }}

  Remove-Item -LiteralPath $tmp -Recurse -Force -ErrorAction SilentlyContinue
  if ($isPatch -and $zip.EndsWith('.apdelta.ready.zip')) {{
    Remove-Item -LiteralPath $zip -Force -ErrorAction SilentlyContinue
  }}
  Write-Log "[5/5] 更新完成！正在启动新版本 APtools..."
  Write-Host "更新成功！窗口将在 2 秒后自动关闭。" -ForegroundColor Green
  Start-Process -FilePath $exe
  Start-Sleep -Seconds 2
}} catch {{
  $errMsg = $_.Exception.Message
  Write-Log ("安装失败：" + ($_ | Out-String))
  Write-Host ""
  Write-Host ("更新安装失败：" + $errMsg) -ForegroundColor Red
  Write-Host ("已自动回滚到旧版本；若被杀毒软件拦截，请在 APtools 设置页点击「加入 Defender 信任区」后重试。") -ForegroundColor Yellow
  Write-Host ("详细日志：" + $log) -ForegroundColor DarkGray
  $bak = $exe + '.bak-old'
  if ((-not (Test-Path $exe)) -and (Test-Path $bak)) {{
    Move-Item -LiteralPath $bak -Destination $exe -Force -ErrorAction SilentlyContinue
  }}
  if (Test-Path $exe) {{ Start-Process -FilePath $exe }}
  Start-Sleep -Seconds 6
}}
"#,
        zip = quote(zip),
        install = quote(install_dir),
        exe = quote(exe),
        log = quote(log),
        is_patch = is_patch_literal,
    )
}

/// 启动替换脚本并退出当前进程。脚本会等进程结束后再覆盖文件。
fn install_update_blocking(
    app: AppHandle,
    zip_path: String,
    is_patch: bool,
) -> Result<String, String> {
    let dir = updates_dir(&app)?;
    let zip = PathBuf::from(zip_path.trim());
    let canonical_zip = zip
        .canonicalize()
        .map_err(|_| "更新包不存在，请重新下载".to_string())?;
    let canonical_dir = dir.canonicalize().map_err(|err| format!("更新目录不可用：{err}"))?;
    if !canonical_zip.starts_with(&canonical_dir) {
        return Err("更新包路径不在更新目录内，已拒绝安装".to_string());
    }
    if !canonical_zip.is_file() {
        return Err("更新包不是有效文件".to_string());
    }

    let exe = std::env::current_exe().map_err(|err| format!("无法定位当前程序：{err}"))?;
    let install_dir = exe
        .parent()
        .ok_or_else(|| "无法定位安装目录".to_string())?
        .to_path_buf();
    let script_path = dir.join("apply_update.ps1");
    let log_path = dir.join("apply_update.log");
    let script = build_install_script(&canonical_zip, &install_dir, &exe, &log_path, is_patch);
    let mut bytes = vec![0xEF, 0xBB, 0xBF];
    bytes.extend_from_slice(script.as_bytes());
    fs::write(&script_path, bytes).map_err(|err| format!("写入安装脚本失败：{err}"))?;

    // 打开独立可见进度窗，让用户清楚看到每步覆盖进度与错误回滚原因
    let mut cmd = Command::new("powershell");
    cmd.args([
        "-NoProfile",
        "-ExecutionPolicy",
        "Bypass",
        "-File",
    ])
    .arg(&script_path)
    .stdin(Stdio::null());
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        const CREATE_NEW_CONSOLE: u32 = 0x0000_0010;
        cmd.creation_flags(CREATE_NEW_CONSOLE);
    }
    cmd.spawn().map_err(|err| format!("启动安装脚本失败：{err}"))?;

    let handle = app.clone();
    std::thread::spawn(move || {
        std::thread::sleep(Duration::from_millis(1200));
        handle.exit(0);
    });

    Ok("已打开自动更新进度窗，应用即将关闭并自动重启".to_string())
}

#[tauri::command]
pub async fn install_update(
    app: AppHandle,
    zip_path: String,
    is_patch: bool,
) -> Result<String, String> {
    tauri::async_runtime::spawn_blocking(move || install_update_blocking(app, zip_path, is_patch))
        .await
        .map_err(|err| format!("安装任务异常：{err}"))?
}

#[tauri::command]
pub fn open_update_folder(app: AppHandle) -> Result<String, String> {
    let dir = updates_dir(&app)?;
    fs::create_dir_all(&dir).map_err(|err| format!("创建更新目录失败：{err}"))?;
    Command::new("explorer")
        .arg(&dir)
        .spawn()
        .map_err(|err| format!("打开更新目录失败：{err}"))?;
    Ok(dir.to_string_lossy().to_string())
}

/// 一键将 APtools 安装目录与更新缓存目录加入 Windows Defender 排除项，
/// 从根源避免更新替换/编译子会话宿主时被杀软短暂锁死或误报。
#[tauri::command]
pub async fn add_defender_exclusion(app: AppHandle) -> Result<String, String> {
    let exe = std::env::current_exe().map_err(|e| format!("无法定位当前程序：{e}"))?;
    let install_dir = exe
        .parent()
        .ok_or_else(|| "无法定位安装目录".to_string())?
        .to_path_buf();
    let update_dir = updates_dir(&app)?;
    let _ = fs::create_dir_all(&update_dir);
    let data_dir = update_dir.parent().unwrap_or(&update_dir).to_path_buf();

    tauri::async_runtime::spawn_blocking(move || {
        let clean = |p: &Path| {
            let s = p.to_string_lossy();
            escape_ps_single_quote(s.strip_prefix(r"\\?\").unwrap_or(&s))
        };
        let p1 = clean(&install_dir);
        let p2 = clean(&data_dir);
        let inner = format!(
            "$ErrorActionPreference='Stop'; Add-MpPreference -ExclusionPath '{p1}','{p2}'"
        );
        // 若当前已是管理员直接执行；否则通过 Start-Process -Verb RunAs 请求一次 UAC 提权执行。
        let script = format!(
            r#"$isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if ($isAdmin) {{
  {inner}
  Write-Output 'ok'
}} else {{
  $p = Start-Process powershell -Verb RunAs -PassThru -Wait -WindowStyle Hidden -ArgumentList '-NoProfile','-ExecutionPolicy','Bypass','-Command',"{inner_dq}"
  if ($p.ExitCode -ne 0) {{ Write-Error ("Add-MpPreference 退出码 " + $p.ExitCode); exit 1 }}
  Write-Output 'ok'
}}"#,
            inner = inner,
            inner_dq = inner.replace('"', "`\""),
        );
        run_powershell(&script, Duration::from_secs(45))?;
        Ok(format!(
            "已将以下目录加入 Windows Defender 信任区：\n• {}\n• {}",
            install_dir.display(),
            data_dir.display()
        ))
    })
    .await
    .map_err(|e| format!("任务执行异常：{e}"))?
}

#[tauri::command]
pub fn get_app_version() -> String {
    current_app_version()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn compares_versions_numerically() {
        assert!(version_gt("0.10.0", "0.9.9"));
        assert!(version_gt("v1.2.3", "1.2.2"));
        assert!(!version_gt("1.2.3", "1.2.3"));
        assert!(!version_gt("1.2.3", "1.3.0"));
    }

    #[test]
    #[ignore]
    fn live_http_get() {
        match http_get_text(
            "https://raw.githubusercontent.com/bin2c/APtools/main/version.json",
            20,
        ) {
            Ok(text) => {
                let head: String = text.chars().take(80).collect();
                println!("len={} head={head:?}", text.len());
            }
            Err(err) => println!("err={err}"),
        }
    }

    /// Live check against the published manifest. Ignored by default so offline
    /// builds stay green; run with:
    ///   cargo test --lib live_manifest_check -- --ignored --nocapture
    #[test]
    #[ignore]
    fn live_manifest_check() {
        let settings = AppSettings::default();
        let result = check(&settings);
        println!(
            "source={} current={} latest={} has_update={} url={} data_pack={}",
            result.source,
            result.current_version,
            result.latest_version,
            result.has_update,
            result.download_url,
            result.data_pack_version
        );
        assert!(
            result.source.contains("GitHub") || result.source.contains("CNB"),
            "unexpected source: {}",
            result.source
        );
        assert!(!result.latest_version.is_empty());
        assert!(!result.download_url.is_empty());
        assert!(result.download_size > 0);
        assert_eq!(result.sha256.len(), 64);
    }

    #[test]
    fn rejects_html_manifest() {
        let err = parse_manifest("<html>404</html>", "CNB").unwrap_err();
        assert!(err.contains("网页"));
    }

    #[test]
    fn parses_manifest_fields() {
        let manifest = parse_manifest(
            r#"{"version":"0.2.0","notes":"n","url":"https://github.com/x/y.zip","size":12,"sha256":"AB","dataPackVersion":"2026.12.11"}"#,
            "test",
        )
        .unwrap();
        assert_eq!(manifest.version, "0.2.0");
        assert_eq!(manifest.size, 12);
        assert_eq!(manifest.data_pack_version, "2026.12.11");
        assert!(manifest.patch.is_none());
    }

    #[test]
    fn parses_patch_manifest() {
        let manifest = parse_manifest(
            r#"{"version":"0.2.6","url":"https://github.com/x/full.zip","size":100,"patch":{"fromVersion":"0.2.5","url":"https://github.com/x/patch.zip","size":30,"sha256":"CD"}}"#,
            "test",
        )
        .unwrap();
        let patch = manifest.patch.expect("patch should parse");
        assert_eq!(patch.from_version, "0.2.5");
        assert_eq!(patch.size, 30);
        assert_eq!(patch.sha256, "CD");
    }

    #[test]
    fn direct_delta_must_be_smaller_verified_and_compatible() {
        let body = r#"{"version":"1.3.0","size":100,
            "patch":{"fromVersion":"1.2.0","url":"https://github.com/old.zip","size":80},
            "deltas":[{"fromVersion":"1.0.0","url":"https://github.com/a.apdelta.zip","size":30},
                      {"fromVersion":"1.2.0","url":"https://github.com/b.apdelta.zip","size":10}]}"#;
        let mut m = parse_manifest(body, "test").unwrap();
        assert!(select_patch(&m, "1.0.0", true).is_none());
        for p in &mut m.deltas {
            p.sha256 = "ab".repeat(32);
        }
        assert_eq!(select_patch(&m, "1.0.0", true).unwrap().size, 30);
        assert_eq!(select_patch(&m, "1.2.0", true).unwrap().size, 10);
        assert_eq!(select_patch(&m, "1.2.0", false).unwrap().size, 80);
        assert!(select_patch(&m, "1.1.0", true).is_none());
        m.deltas[1].size = 90;
        assert_eq!(select_patch(&m, "1.2.0", true).unwrap().size, 80);
        m.deltas[0].url = "https://example.org/b.apdelta.zip".into();
        assert!(select_patch(&m, "1.0.0", true).is_none());
    }

    #[test]
    #[cfg(windows)]
    fn verified_partial_replaces_bad_cache_then_reuses_it_offline() {
        let hash = "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad";
        let script = write_temp_ps1(include_str!("download_update.ps1")).unwrap();
        let dest = script.0.with_extension("zip");
        let part = dest.with_extension(format!("zip.{hash}.part"));
        fs::write(&dest, b"bad").unwrap();
        fs::write(&part, b"abc").unwrap();
        for _ in 0..2 {
            let result = powershell_file_command(&script)
                .arg("https://invalid.invalid/no-network")
                .arg(&dest)
                .args([hash, "3"])
                .output()
                .unwrap();
            assert!(result.status.success(), "{:?}", result);
            assert_eq!(String::from_utf8_lossy(&result.stdout).trim(), hash);
            assert_eq!(fs::read(&dest).unwrap(), b"abc");
            assert!(!part.exists());
        }
        fs::remove_file(dest).unwrap();
    }

    #[test]
    #[cfg(windows)]
    fn locked_zip_recovered_without_overwriting_active_download() {
        use std::os::windows::fs::OpenOptionsExt;
        let script = write_temp_ps1("test").unwrap();
        let dir = script.0.with_extension("test-dir");
        fs::create_dir(&dir).unwrap();
        let lock = download_lock(&dir).unwrap();
        assert!(download_lock(&dir).is_err());
        drop(lock);
        drop(download_lock(&dir).unwrap());
        let target = dir.join("test.apdelta.zip");
        let source = dir.join("test.part");
        fs::write(&target, b"old").unwrap();
        fs::write(&source, b"abc").unwrap();
        let hash = sha256_file(&source).unwrap();
        let held = fs::OpenOptions::new().read(true).share_mode(1).open(&target).unwrap();
        let held_part = fs::OpenOptions::new().read(true).share_mode(1).open(&source).unwrap();
        assert_eq!(fs::rename(&source, &target).unwrap_err().raw_os_error(), Some(32));
        assert!(recover_package(&source, &target, &hash, 5).is_none());
        assert!(recover_package(&source, &target, &"0".repeat(64), 3).is_none());
        let saved = recover_package(&source, &target, &hash, 3).unwrap();
        assert_eq!(saved.file_name(), target.file_name());
        assert_eq!(fs::read(saved).unwrap(), b"abc");
        assert_eq!(fs::read(target).unwrap(), b"old");
        drop((held, held_part));
        fs::remove_dir_all(dir).unwrap();
    }

    #[test]
    fn progress_survives_restart_and_waits_for_verification() {
        let mut p = TransferProgress::default();
        for (actual, visible, retry) in [(18,18,false), (0,18,true), (6,18,true), (50,50,false),
                                         (100,99,false), (0,99,true)] {
            let event = p.sample(actual, 100);
            assert_eq!(event.downloaded, actual);
            assert_eq!(event.percent.round() as u64, visible);
            assert_eq!(event.retrying, retry);
        }
        assert_eq!(TransferProgress::default().sample(2, 100).percent, 2.0);
    }

    #[test]
    fn install_script_covers_replace_and_restart() {
        let script = build_install_script(
            Path::new(r"C:\Temp\aptools.zip"),
            Path::new(r"C:\Apps\APtools"),
            Path::new(r"C:\Apps\APtools\APtools.exe"),
            Path::new(r"C:\Temp\apply_update.log"),
            false,
        );
        assert!(script.contains("Expand-Archive"));
        assert!(script.contains("robocopy $src $install"));
        assert!(script.contains("Start-Process -FilePath $exe"));
        assert!(script.contains(r"C:\Apps\APtools\APtools.exe"));
        assert!(script.contains("一键收菜.bat"));
        assert!(script.contains("更新并启动.bat"));
        assert!(script.contains("$isPatch = $false"));

        let patch_script = build_install_script(
            Path::new(r"\\?\C:\Temp\aptools-patch.zip"),
            Path::new(r"C:\Apps\APtools"),
            Path::new(r"C:\Apps\APtools\APtools.exe"),
            Path::new(r"C:\Temp\apply_update.log"),
            true,
        );
        assert!(patch_script.contains(r"$zip = 'C:\Temp\aptools-patch.zip'"));
        assert!(patch_script.contains("$isPatch = $true"));
        assert!(patch_script.contains("_delete.txt"));
        assert!(patch_script.contains(".apdelta.ready.zip"));
        assert!(patch_script.contains(r"$src = $tmp"));
    }

    #[test]
    fn only_allows_https_and_known_hosts() {
        assert!(validate_download_url("https://github.com/bin2c/APtools/releases/download/v1/a.zip").is_ok());
        assert!(validate_download_url("https://cnb.cool/ao1sora/APtools/-/releases/1/a.zip").is_ok());
        assert!(validate_download_url("http://github.com/a.zip").is_err());
        assert!(validate_download_url("https://github.com@evil.example/a.zip").is_err());
        assert!(validate_download_url("https://evil.example/a.zip").is_err());
    }

    #[test]
    fn builds_mirrors_only_for_verified_github_releases() {
        let gh = "https://github.com/bin2c/APtools/releases/download/v1.0.3/a.apdelta.zip";
        let sha = "a".repeat(64);
        let with_sha = build_download_candidates(gh, &sha);
        assert!(with_sha.len() >= 5);
        assert!(with_sha[0].1.starts_with("https://cnb.cool/ao1sora/APtools/-/releases/download/"));
        assert!(with_sha[1].1.starts_with("https://cdn.gh-proxy.org/"));
        assert_eq!(with_sha.last().unwrap().1, gh);

        // Without valid SHA256, never route through third-party mirrors
        let no_sha = build_download_candidates(gh, "");
        assert_eq!(no_sha.len(), 1);
        assert_eq!(no_sha[0].1, gh);

        // Non-GitHub URLs stay direct
        let cnb = "https://cnb.cool/ao1sora/APtools/-/releases/1/a.zip";
        let cnb_list = build_download_candidates(cnb, &sha);
        assert_eq!(cnb_list.len(), 1);
        assert_eq!(cnb_list[0].1, cnb);
    }

    #[test]
    fn resolves_hotpatch_version_only_when_base_exe_matches() {
        let dir = std::env::temp_dir().join(format!("aptools-hp-test-{}", std::process::id()));
        let _ = fs::remove_dir_all(&dir);
        fs::create_dir_all(&dir).unwrap();
        fs::write(
            dir.join("hotpatch_version.json"),
            r#"{"version":"1.0.4","baseExeVersion":"1.0.3"}"#,
        )
        .unwrap();
        assert_eq!(resolve_current_version(Some(&dir), "1.0.3"), "1.0.4");
        // Newer compiled EXE ignores stale hotpatch marker
        assert_eq!(resolve_current_version(Some(&dir), "1.0.5"), "1.0.5");
        assert_eq!(resolve_current_version(Some(&dir), "1.0.4"), "1.0.4");
        let _ = fs::remove_dir_all(&dir);
    }

    #[test]
    fn select_patch_accepts_hotpatch_zip_without_python() {
        let sha = "b".repeat(64);
        let body = format!(
            r#"{{"version":"1.0.4","url":"https://github.com/bin2c/APtools/releases/download/v1.0.4/full.zip","size":100000,"deltas":[{{"fromVersion":"1.0.3","url":"https://github.com/bin2c/APtools/releases/download/v1.0.4/APtools-v1.0.4-from-v1.0.3.hotpatch.zip","size":15000,"sha256":"{sha}"}}]}}"#
        );
        let manifest = parse_manifest(&body, "test").unwrap();
        let chosen = select_patch(&manifest, "1.0.3", false).expect("hotpatch should not need python");
        assert!(chosen.url.ends_with(".hotpatch.zip"));
    }
}
