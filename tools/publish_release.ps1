<#
.SYNOPSIS
  Build and publish an APtools release (portable zip + version.json + GitHub/CNB release).

.DESCRIPTION
  Steps:
    1. bump version in package.json / Cargo.toml / tauri.conf.json
    2. build the Tauri binary and refresh the portable folder
    3. zip the portable folder and compute size + SHA256
    4. write version.json (read by the in-app updater)
    5. commit + tag + push to GitHub (and CNB when a token is stored)
    6. create/refresh the GitHub release and upload the zip
    7. best-effort CNB release upload

  CNB token: store it once with
    "protocol=https`nhost=cnb.cool`nusername=cnb`npassword=<TOKEN>`n" | git credential approve
  Git then supplies it automatically.

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File tools\publish_release.ps1 -Version 0.2.0 -Notes "更新器落地"

.EXAMPLE
  # Only rebuild the manifest/zip, do not touch git or releases
  powershell -ExecutionPolicy Bypass -File tools\publish_release.ps1 -Version 0.2.0 -SkipBuild -SkipPush -SkipGithubRelease -SkipCnbRelease
#>
[CmdletBinding()]
param(
  [Parameter(Mandatory = $true)]
  [string]$Version,
  [string]$Notes = "",
  # Windows PowerShell 5.1 会把命令行里的中文参数按 ANSI 解码；中文说明请写 UTF-8 文件后用这个参数传入。
  [string]$NotesFile = "",
  [string]$Channel = "stable",
  [string]$MinVersion = "0.1.0",
  [string]$DataPackVersion = "",
  [switch]$SkipBuild,
  [switch]$SkipPortable,
  [switch]$SkipZip,
  [switch]$SkipManifest,
  [switch]$SkipPush,
  [switch]$SkipGithubRelease,
  [switch]$SkipCnbRelease
)

$ErrorActionPreference = "Stop"
# Windows PowerShell 5.1 默认可能仍用 TLS 1.0，GitHub / CNB API 会直接挂起。
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$ProgressPreference = "SilentlyContinue"
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
Set-Location $RepoRoot

$Version = $Version.Trim().TrimStart("v")
if (-not $Version) { throw "Version is required" }
if ($NotesFile) {
  if (-not (Test-Path $NotesFile)) { throw "NotesFile not found: $NotesFile" }
  $Notes = (Get-Content -LiteralPath $NotesFile -Raw -Encoding UTF8).Trim()
}
if (-not $Notes) { $Notes = "APtools v$Version" }
if (-not $DataPackVersion) { $DataPackVersion = (Get-Date -Format "yyyy.MM.dd") }

$GitHubRepo = "bin2c/APtools"
$CnbRepo = "ao1sora/APtools"
$Tag = "v$Version"
$ZipName = "APtools-v$Version-win64-portable.zip"
# 运行中的 APtools.exe 会锁住 release_portable\APtools，所以发布时复制到独立暂存目录再打包。
$PortableSourceDir = Join-Path $RepoRoot "release_portable\APtools"
$StagingRoot = Join-Path $RepoRoot "release_portable\_staging"
$PortableDir = Join-Path $StagingRoot "APtools"
$ZipPath = Join-Path $RepoRoot "release_portable\$ZipName"
$ManifestPath = Join-Path $RepoRoot "version.json"
$DownloadUrl = "https://github.com/$GitHubRepo/releases/download/$Tag/$ZipName"

function Write-Step([string]$Message) {
  Write-Host ""
  Write-Host "==> $Message" -ForegroundColor Cyan
}

function Write-Utf8NoBom([string]$Path, [string]$Text) {
  $utf8 = New-Object System.Text.UTF8Encoding($false)
  [System.IO.File]::WriteAllText($Path, $Text, $utf8)
}

function Get-GitToken([string]$HostName) {
  # 缺少凭据时 GCM 可能弹窗等待，脚本在后台跑就会永久挂起；这里强制非交互。
  $oldGcm = $env:GCM_INTERACTIVE
  $oldPrompt = $env:GIT_TERMINAL_PROMPT
  $env:GCM_INTERACTIVE = "Never"
  $env:GIT_TERMINAL_PROMPT = "0"
  try {
    $payload = "protocol=https`nhost=$HostName`n`n"
    $output = $payload | git credential fill 2>$null
    if ($LASTEXITCODE -ne 0) { return $null }
    $line = $output | Where-Object { $_ -like "password=*" } | Select-Object -First 1
    if (-not $line) { return $null }
    return ($line -replace "^password=", "")
  } catch {
    return $null
  } finally {
    $env:GCM_INTERACTIVE = $oldGcm
    $env:GIT_TERMINAL_PROMPT = $oldPrompt
  }
}

function Invoke-JsonRequest {
  param(
    [string]$Uri,
    [string]$Method = "Get",
    [hashtable]$Headers,
    [object]$Body
  )
  $params = @{
    Uri         = $Uri
    Method      = $Method
    Headers     = $Headers
    TimeoutSec  = 120
    ErrorAction = "Stop"
  }
  if ($null -ne $Body) {
    # PS 5.1 直接把字符串当 body 会按 ANSI 编码，中文会破坏 JSON；显式发 UTF-8 字节。
    $json = $Body | ConvertTo-Json -Depth 6
    $params.ContentType = "application/json; charset=utf-8"
    $params.Body = [System.Text.Encoding]::UTF8.GetBytes($json)
  }
  return Invoke-RestMethod @params
}

# ---------------------------------------------------------------------------
# 1. bump versions
# ---------------------------------------------------------------------------
Write-Step "Bump version to $Version"
& npm version $Version --no-git-tag-version --allow-same-version | Out-Null
if ($LASTEXITCODE -ne 0) { throw "npm version failed" }

$cargoPath = Join-Path $RepoRoot "src-tauri\Cargo.toml"
$cargo = Get-Content $cargoPath -Raw -Encoding UTF8
$cargo = [regex]::Replace($cargo, '(?m)^version = "[^"]+"', "version = `"$Version`"", 1)
Write-Utf8NoBom $cargoPath $cargo

$tauriPath = Join-Path $RepoRoot "src-tauri\tauri.conf.json"
# 必须显式 UTF8：PS 5.1 的默认 Get-Content 会把中文文件名按 ANSI 解码，写回后资源路径就坏了。
$tauri = Get-Content $tauriPath -Raw -Encoding UTF8
$tauri = [regex]::Replace($tauri, '"version": "[^"]+"', "`"version`": `"$Version`"", 1)
Write-Utf8NoBom $tauriPath $tauri

# ---------------------------------------------------------------------------
# 2. build
# ---------------------------------------------------------------------------
if (-not $SkipBuild) {
  Write-Step "Build Tauri release binary"
  & npm run tauri build -- --no-bundle
  if ($LASTEXITCODE -ne 0) { throw "tauri build failed" }
}

if (-not $SkipPortable) {
  Write-Step "Stage portable folder (release_portable\_staging\APtools)"
  if (Test-Path $StagingRoot) { Remove-Item $StagingRoot -Recurse -Force }
  New-Item -ItemType Directory -Path $PortableDir -Force | Out-Null

  # 复制现有便携目录（含内嵌 Python 与依赖），跳过被占用的 exe 与缓存
  $null = robocopy $PortableSourceDir $PortableDir /E /XD __pycache__ /XF "APtools.exe" "APtools.exe.new" "APtools.exe.bak-old" /NFL /NDL /NJH /NJS /R:2 /W:1
  if ($LASTEXITCODE -ge 8) { throw "robocopy portable copy failed: $LASTEXITCODE" }

  $builtExe = Join-Path $RepoRoot "src-tauri\target\release\aptools.exe"
  if (-not (Test-Path $builtExe)) { throw "Release binary not found: $builtExe (run without -SkipBuild first)" }
  Copy-Item -Force $builtExe (Join-Path $PortableDir "APtools.exe")

  # 用仓库里的 engine 覆盖，确保脚本与模板是最新的
  $null = robocopy (Join-Path $RepoRoot "engine") (Join-Path $PortableDir "engine") /E /XD __pycache__ /XF "*.log" /NFL /NDL /NJH /NJS /R:2 /W:1
  if ($LASTEXITCODE -ge 8) { throw "robocopy engine failed: $LASTEXITCODE" }

  # 启动器 / 环境自检 / 使用说明固定从 tools\packaging 取，保证每次打包一致
  $packagingDir = Join-Path $RepoRoot "tools\packaging"
  if (Test-Path $packagingDir) {
    Copy-Item -Path (Join-Path $packagingDir "*") -Destination $PortableDir -Force
  }
}

$exePath = Join-Path $PortableDir "APtools.exe"
if (-not (Test-Path $exePath)) { throw "Portable exe not found: $exePath" }

# 防止再把缺少内嵌 Python 的残缺包发出去
foreach ($required in @("APtools.exe", "python\python.exe", "engine\live_tracker.py", "engine\requirements.txt")) {
  if (-not (Test-Path (Join-Path $PortableDir $required))) {
    throw "Portable staging is missing '$required'. Check the robocopy step above."
  }
}

# ---------------------------------------------------------------------------
# 3. zip + hash
# ---------------------------------------------------------------------------
Add-Type -AssemblyName System.IO.Compression.FileSystem

if (-not $SkipZip) {
  Write-Step "Create flat $ZipName (解压后即一个目录)"
  if (Test-Path $ZipPath) { Remove-Item $ZipPath -Force }
  # 关键：includeBaseDirectory=false。zip 根目录直接是 APtools.exe / engine / python，
  # 用户解压到任意空文件夹后，这一层就是完整的运行目录，不会再出现嵌套或两个根目录。
  [System.IO.Compression.ZipFile]::CreateFromDirectory(
    $PortableDir,
    $ZipPath,
    [System.IO.Compression.CompressionLevel]::Optimal,
    $false
  )
} else {
  Write-Step "Reuse existing $ZipName"
  if (-not (Test-Path $ZipPath)) { throw "Zip not found: $ZipPath (run without -SkipZip first)" }
}

# 防止回归：必须是扁平包，且必需文件都在根目录
$zipCheck = [System.IO.Compression.ZipFile]::OpenRead($ZipPath)
try {
  $zipNames = @($zipCheck.Entries | ForEach-Object { ($_.FullName -replace '\\', '/') })
  foreach ($requiredEntry in @("APtools.exe", "engine/live_tracker.py", "python/python.exe", "启动APtools.bat", "检查运行环境.bat")) {
    if (-not ($zipNames -contains $requiredEntry)) {
      throw "Zip root is missing '$requiredEntry'. The package would not run after extraction."
    }
  }
  if ($zipNames | Where-Object { $_ -like 'APtools/*' }) {
    throw "Zip still has a nested 'APtools/' root. Refusing to publish a two-folder package."
  }
} finally {
  $zipCheck.Dispose()
}
$zipSize = (Get-Item $ZipPath).Length
$zipSha = (Get-FileHash -Algorithm SHA256 -LiteralPath $ZipPath).Hash.ToLower()
Write-Host ("    size: {0:N1} MB" -f ($zipSize / 1MB))
Write-Host "    sha256: $zipSha"

# ---------------------------------------------------------------------------
# 4. version.json
# ---------------------------------------------------------------------------
if (-not $SkipManifest) {
  Write-Step "Write version.json"
  $manifest = [ordered]@{
    version          = $Version
    channel          = $Channel
    notes            = $Notes
    url              = $DownloadUrl
    size             = $zipSize
    sha256           = $zipSha
    minVersion       = $MinVersion
    publishedAt      = (Get-Date).ToString("o")
    dataPackVersion  = $DataPackVersion
  }
  $manifestJson = $manifest | ConvertTo-Json -Depth 4
  Write-Utf8NoBom $ManifestPath $manifestJson
  Get-Content $ManifestPath
} else {
  Write-Step "Reuse existing version.json"
  if (-not (Test-Path $ManifestPath)) { throw "Manifest not found: $ManifestPath" }
}

# ---------------------------------------------------------------------------
# 5. commit + tag + push
# ---------------------------------------------------------------------------
if (-not $SkipPush) {
  Write-Step "Commit and tag"
  git add -A
  git diff --cached --quiet
  if ($LASTEXITCODE -eq 0) {
    Write-Host "    nothing to commit"
  } else {
    git commit -m "release: v$Version" | Out-Null
  }
  git tag -f $Tag | Out-Null

  Write-Step "Push to GitHub"
  git push github main
  if ($LASTEXITCODE -ne 0) { throw "git push github failed" }
  git push github "refs/tags/$Tag" --force
  if ($LASTEXITCODE -ne 0) { throw "git push github tag failed" }

  $cnbToken = $null
  if (-not $SkipCnbRelease) { $cnbToken = Get-GitToken "cnb.cool" }
  $cnbRemote = git remote | Where-Object { $_ -eq "cnb" }
  if ($cnbToken -and $cnbRemote) {
    Write-Step "Push to CNB"
    git push cnb main
    if ($LASTEXITCODE -eq 0) {
      git push cnb "refs/tags/$Tag" --force
    } else {
      Write-Warning "CNB push failed; continuing with GitHub only"
    }
  } else {
    Write-Warning "CNB token/remote not available; skipped CNB git push"
  }
}

# ---------------------------------------------------------------------------
# 6. GitHub release
# ---------------------------------------------------------------------------
if (-not $SkipGithubRelease) {
  Write-Step "Publish GitHub release $Tag"
  $token = Get-GitToken "github.com"
  if (-not $token) { throw "GitHub token not found in git credential manager" }
  $ghHeaders = @{
    Authorization          = "token $token"
    Accept                 = "application/vnd.github+json"
    "User-Agent"           = "aptools-release-script"
    "X-GitHub-Api-Version" = "2022-11-28"
  }

  $release = $null
  try {
    $release = Invoke-JsonRequest -Uri "https://api.github.com/repos/$GitHubRepo/releases/tags/$Tag" -Headers $ghHeaders
  } catch {
    $status = $null
    if ($_.Exception.Response) { $status = [int]$_.Exception.Response.StatusCode }
    if ($status -ne 404) { throw }
  }

  if (-not $release) {
    $release = Invoke-JsonRequest -Uri "https://api.github.com/repos/$GitHubRepo/releases" -Method Post -Headers $ghHeaders -Body @{
      tag_name         = $Tag
      target_commitish = "main"
      name             = "APtools v$Version"
      body             = $Notes
      draft            = $false
      prerelease       = ($Channel -eq "beta")
    }
  } else {
    $release = Invoke-JsonRequest -Uri "https://api.github.com/repos/$GitHubRepo/releases/$($release.id)" -Method Patch -Headers $ghHeaders -Body @{
      name = "APtools v$Version"
      body = $Notes
      prerelease = ($Channel -eq "beta")
    }
  }

  $assets = Invoke-JsonRequest -Uri "https://api.github.com/repos/$GitHubRepo/releases/$($release.id)/assets" -Headers $ghHeaders
  foreach ($asset in $assets) {
    if ($asset.name -eq $ZipName) {
      Invoke-JsonRequest -Uri "https://api.github.com/repos/$GitHubRepo/releases/assets/$($asset.id)" -Method Delete -Headers $ghHeaders | Out-Null
    }
  }

  Write-Host "    uploading $ZipName (curl streaming) ..."
  # PS 5.1 的 Invoke-RestMethod -InFile 在 100MB+ 会长时间无进展；curl 流式上传更可靠。
  # 上传单独走直连：本机代理（7890）会把 110MB 上传卡到超时。
  & curl.exe -sS -f --noproxy "*" --retry 3 --retry-delay 5 -X POST `
    -H "Authorization: token $token" `
    -H "Accept: application/vnd.github+json" `
    -H "Content-Type: application/zip" `
    --data-binary "@$ZipPath" `
    "https://uploads.github.com/repos/$GitHubRepo/releases/$($release.id)/assets?name=$ZipName"
  if ($LASTEXITCODE -ne 0) { throw "GitHub asset upload failed (curl exit $LASTEXITCODE)" }
  Write-Host "    GitHub release ready: https://github.com/$GitHubRepo/releases/tag/$Tag" -ForegroundColor Green
}

# ---------------------------------------------------------------------------
# 7. CNB release (best effort)
# ---------------------------------------------------------------------------
if (-not $SkipCnbRelease) {
  Write-Step "Publish CNB release $Tag"
  $cnbToken = Get-GitToken "cnb.cool"
  if (-not $cnbToken) {
    Write-Warning "CNB token not found; skipped CNB release"
  } else {
    try {
      $cnbHeaders = @{
        Authorization = "Bearer $cnbToken"
        Accept        = "application/vnd.cnb.api+json"
      }
      $api = "https://api.cnb.cool/$CnbRepo/-/releases"

      $release = $null
      try {
        $list = Invoke-JsonRequest -Uri $api -Headers $cnbHeaders
        $release = $list | Where-Object { $_.tag_name -eq $Tag } | Select-Object -First 1
      } catch { }

      if (-not $release) {
        $release = Invoke-JsonRequest -Uri $api -Method Post -Headers $cnbHeaders -Body @{
          tag_name         = $Tag
          target_commitish = "main"
          name             = "APtools v$Version"
          body             = $Notes
          draft            = $false
          prerelease       = ($Channel -eq "beta")
          make_latest      = "true"
        }
      }

      $uploadInfo = Invoke-JsonRequest -Uri "$api/$($release.id)/asset-upload-url" -Method Post -Headers $cnbHeaders -Body @{
        asset_name = $ZipName
        overwrite  = $true
        size       = $zipSize
        ttl        = 0
      }

      Write-Host "    uploading to CNB (curl streaming) ..."
      & curl.exe -sS -f --noproxy "*" --retry 3 --retry-delay 5 -X PUT `
        -H "Content-Type: application/octet-stream" `
        --data-binary "@$ZipPath" `
        $uploadInfo.upload_url
      if ($LASTEXITCODE -ne 0) { throw "CNB asset upload failed (curl exit $LASTEXITCODE)" }
      if ($uploadInfo.verify_url) {
        try { Invoke-RestMethod -Uri $uploadInfo.verify_url -Headers $cnbHeaders -TimeoutSec 120 | Out-Null } catch { }
      }
      Write-Host "    CNB release ready: https://cnb.cool/$CnbRepo/-/releases" -ForegroundColor Green
    } catch {
      Write-Warning "CNB release failed: $($_.Exception.Message)"
    }
  }
}

Write-Step "Done"
Write-Host "Version : v$Version"
Write-Host "Zip     : $ZipPath"
Write-Host "Manifest: $ManifestPath"
Write-Host "Download: $DownloadUrl"
