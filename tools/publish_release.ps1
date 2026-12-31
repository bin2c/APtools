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
  [switch]$HotPatch,
  [int]$MaxDeltas = 6,
  [switch]$SkipBuild,
  [switch]$SkipPortable,
  [switch]$SkipZip,
  [switch]$SkipManifest,
  [switch]$SkipPush,
  [switch]$SkipGithubRelease,
  [switch]$SkipCnbRelease
)

$ErrorActionPreference = "Stop"
if ($HotPatch) { $SkipBuild = $true }
# Windows PowerShell 5.1 默认可能仍用 TLS 1.0，GitHub / CNB API 会直接挂起。
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$ProgressPreference = "SilentlyContinue"
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
Set-Location $RepoRoot

$Version = $Version.Trim().TrimStart("v")
if (-not $Version) { throw "Version is required" }

# 增量补丁需要上一版作为基线；先读旧 version.json（后面 npm version 会改写它）。
$PreviousVersion = ""
$existingManifest = Join-Path $RepoRoot "version.json"
if (Test-Path $existingManifest) {
  try {
    $PreviousVersion = [string]((Get-Content $existingManifest -Raw -Encoding UTF8 | ConvertFrom-Json).version)
  } catch { $PreviousVersion = "" }
}
if ($NotesFile) {
  if (-not (Test-Path $NotesFile)) { throw "NotesFile not found: $NotesFile" }
  $Notes = (Get-Content -LiteralPath $NotesFile -Raw -Encoding UTF8).Trim()
}
if (-not $Notes) { $Notes = "APtools v$Version" }
if (-not $DataPackVersion) { $DataPackVersion = (Get-Date -Format "yyyy.MM.dd") }

$GitHubRepo = "bin2c/APtools"
$CnbRepo = "ao1sora/APtools"
$Tag = "v$Version"
$ZipName = "APtools-v$Version-win64-lite.zip"
# 运行中的 APtools.exe 会锁住 release_portable\APtools，所以发布时复制到独立暂存目录再打包。
$PortableSourceDir = Join-Path $RepoRoot "release_portable\_baseline_$PreviousVersion\APtools"
if (-not $SkipPortable) {
  $previousZip = Join-Path $RepoRoot "release_portable\APtools-v$PreviousVersion-win64-lite.zip"
  $previousHash = (Get-Content $existingManifest -Raw -Encoding UTF8 | ConvertFrom-Json).sha256
  if (!$PreviousVersion -or !$previousHash -or (Get-FileHash $previousZip).Hash -ne $previousHash) { throw "Missing or invalid previous lite release" }
  if (!(Test-Path "$PortableSourceDir\python\python.exe")) {
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    [System.IO.Compression.ZipFile]::ExtractToDirectory($previousZip, $PortableSourceDir)
    Set-Content "$PortableSourceDir\..\version.txt" $PreviousVersion -Encoding ascii
  }
}
$StagingRoot = Join-Path $RepoRoot "release_portable\_staging_$Version"
$PortableDir = Join-Path $StagingRoot "APtools"
$ZipPath = Join-Path $RepoRoot "release_portable\$ZipName"
$ManifestPath = Join-Path $RepoRoot "version.json"
$DownloadUrl = "https://github.com/$GitHubRepo/releases/download/$Tag/$ZipName"

# 增量补丁：与上一版逐文件比 SHA256，只打包变化/新增文件 + 删除清单。
$PatchName = if ($PreviousVersion) { "APtools-v$Version-patch-from-v$PreviousVersion.zip" } else { "" }
$PatchPath = if ($PatchName) { Join-Path $RepoRoot "release_portable\$PatchName" } else { "" }
$PatchUrl = if ($PatchName) { "https://github.com/$GitHubRepo/releases/download/$Tag/$PatchName" } else { "" }
$BaselineRoot = Join-Path $RepoRoot "release_portable\_baseline_$PreviousVersion"
$BaselineApp = Join-Path $BaselineRoot "APtools"
$BaselineVersionFile = Join-Path $BaselineRoot "version.txt"

function Write-Step([string]$Message) {
  Write-Host ""
  Write-Host "==> $Message" -ForegroundColor Cyan
}

function Write-Utf8NoBom([string]$Path, [string]$Text) {
  $utf8 = New-Object System.Text.UTF8Encoding($false)
  [System.IO.File]::WriteAllText($Path, $Text, $utf8)
}

function Get-RelativeHashMap([string]$Root) {
  $map = @{}
  Get-ChildItem -LiteralPath $Root -Recurse -File | ForEach-Object {
    $rel = $_.FullName.Substring($Root.Length + 1)
    $map[$rel] = (Get-FileHash -Algorithm SHA256 -LiteralPath $_.FullName).Hash
  }
  return $map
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
$BaseExeVersion = ""
if ($HotPatch) {
  # Pure-Python / asset hotpatch: keep compiled Cargo/tauri EXE version intact and record
  # hotpatch_version.json so APtools.exe binary hash stays 100% identical (zero MSDelta needed).
  $cargoText = Get-Content (Join-Path $RepoRoot "src-tauri\Cargo.toml") -Raw -Encoding UTF8
  if ($cargoText -match '(?m)^version = "([^"]+)"') { $BaseExeVersion = $Matches[1] }
  if (-not $BaseExeVersion) { throw "Cannot determine BaseExeVersion from src-tauri\Cargo.toml" }
  Write-Host "    -HotPatch mode: reusing compiled APtools.exe v$BaseExeVersion -> hotpatch v$Version" -ForegroundColor Yellow
} else {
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
}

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

  # Never copy the working portable folder wholesale: it may contain backups and private state.
  foreach ($runtime in @("python")) {
    $null = robocopy (Join-Path $PortableSourceDir $runtime) (Join-Path $PortableDir $runtime) /E /XD __pycache__ /XF "*.log" "*.pyc" "*.bak" /NFL /NDL /NJH /NJS /R:2 /W:1
    if ($LASTEXITCODE -ge 8) { throw "Missing or unreadable runtime: $runtime" }
  }

  if ($HotPatch) {
    $baselineExe = Join-Path $PortableSourceDir "APtools.exe"
    if (-not (Test-Path $baselineExe)) { throw "HotPatch baseline APtools.exe not found: $baselineExe" }
    Copy-Item -Force $baselineExe (Join-Path $PortableDir "APtools.exe")
    $hpJson = ([ordered]@{ version = $Version; baseExeVersion = $BaseExeVersion } | ConvertTo-Json -Compress)
    Write-Utf8NoBom (Join-Path $PortableDir "hotpatch_version.json") $hpJson
  } else {
    $builtExe = Join-Path $RepoRoot "src-tauri\target\release\aptools.exe"
    if (-not (Test-Path $builtExe)) { throw "Release binary not found: $builtExe (run without -SkipBuild first)" }
    Copy-Item -Force $builtExe (Join-Path $PortableDir "APtools.exe")
  }

  # Ship only engine files in the index, excluding local checkpoints and logs.
  $files = git -C $RepoRoot -c core.quotePath=false ls-files -- engine public/map-assets/teleports.json public/map-assets/overview public/character-guides.json public/character-materials.json public/gacha-assets/avatars
  if ($LASTEXITCODE -ne 0) { throw "Cannot enumerate release files" }
  foreach ($rel in $files) {
    if ($rel -notmatch '^public/map-assets/teleports\.json$|^engine/(automation/config|boss_presets|markers)/.+\.(json|onnx|txt)$|\.(py|cs|png|jpg|webp|npz|npy)$|/(requirements\.txt|日渡尘影\.json|character-guides\.json|character-materials\.json)$') { continue }
    $target = Join-Path $PortableDir $rel
    New-Item -ItemType Directory -Force -Path (Split-Path $target) | Out-Null
    Copy-Item -LiteralPath (Join-Path $RepoRoot $rel) -Destination $target -Force
  }
  & (Join-Path $PortableDir "python\python.exe") -I -B -c "import cv2,numpy,PIL,windows_capture;from rapidocr_onnxruntime import RapidOCR;RapidOCR(intra_op_num_threads=2,inter_op_num_threads=1)"
  if ($LASTEXITCODE -ne 0) { throw "Portable OCR dependencies failed verification" }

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
  foreach ($requiredEntry in @("public/map-assets/teleports.json", "public/map-assets/overview/xysg.webp", "public/map-assets/overview/fls.webp", "public/map-assets/overview/xll.webp", "APtools.exe", "engine/live_tracker.py", "engine/game_view.py", "engine/child_session/manager.py", "engine/child_session/ChildSessionHost.cs", "python/python.exe", "启动APtools.bat", "检查运行环境.bat")) {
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
# 3.5 incremental patch (changed files + delete list, flat zip)
# ---------------------------------------------------------------------------
$patchSize = 0
$patchSha = ""
$patchBuilt = $false

if ($PreviousVersion -and -not $SkipZip) {
  $prevZip = Join-Path $RepoRoot "release_portable\APtools-v$PreviousVersion-win64-lite.zip"
  $baselineReady = (Test-Path $BaselineVersionFile) -and
    ((Get-Content $BaselineVersionFile -Raw).Trim() -eq $PreviousVersion) -and
    (Test-Path (Join-Path $BaselineApp 'APtools.exe'))

  if (-not $baselineReady -and (Test-Path $prevZip)) {
    Write-Step "Prepare incremental baseline v$PreviousVersion"
    if (Test-Path $BaselineRoot) { Remove-Item $BaselineRoot -Recurse -Force }
    $extract = Join-Path $BaselineRoot "_extract"
    New-Item -ItemType Directory -Path $extract -Force | Out-Null
    Expand-Archive -LiteralPath $prevZip -DestinationPath $extract -Force
    $baseSrc = Join-Path $extract "APtools"
    if (-not (Test-Path (Join-Path $baseSrc 'APtools.exe'))) { $baseSrc = $extract }
    New-Item -ItemType Directory -Path $BaselineApp -Force | Out-Null
    $null = robocopy $baseSrc $BaselineApp /E /NFL /NDL /NJH /NJS /R:2 /W:1
    if ($LASTEXITCODE -ge 8) { throw "baseline copy failed: $LASTEXITCODE" }
    Remove-Item $extract -Recurse -Force
    Write-Utf8NoBom $BaselineVersionFile $PreviousVersion
    $baselineReady = $true
  }

  if ($baselineReady) {
    Write-Step "Build incremental patch v$PreviousVersion -> v$Version"
    $currentMap = Get-RelativeHashMap $PortableDir
    $baseMap = Get-RelativeHashMap $BaselineApp
    $changed = @($currentMap.Keys | Where-Object {
      -not $baseMap.ContainsKey($_) -or $baseMap[$_] -ne $currentMap[$_]
    } | Sort-Object)
    $deleted = @($baseMap.Keys | Where-Object { -not $currentMap.ContainsKey($_) } | Sort-Object)

    if ($changed.Count -gt 0 -or $deleted.Count -gt 0) {
      $patchStage = Join-Path $StagingRoot "patch"
      if (Test-Path $patchStage) { Remove-Item $patchStage -Recurse -Force }
      New-Item -ItemType Directory -Path $patchStage -Force | Out-Null
      foreach ($rel in $changed) {
        $dest = Join-Path $patchStage $rel
        $parent = Split-Path $dest -Parent
        if (-not (Test-Path $parent)) { New-Item -ItemType Directory -Path $parent -Force | Out-Null }
        Copy-Item -LiteralPath (Join-Path $PortableDir $rel) -Destination $dest -Force
      }
      if ($deleted.Count -gt 0) {
        Write-Utf8NoBom (Join-Path $patchStage "_delete.txt") (($deleted -join "`r`n") + "`r`n")
      }
      if (Test-Path $PatchPath) { Remove-Item $PatchPath -Force }
      [System.IO.Compression.ZipFile]::CreateFromDirectory(
        $patchStage,
        $PatchPath,
        [System.IO.Compression.CompressionLevel]::Optimal,
        $false
      )
      $patchSize = (Get-Item $PatchPath).Length
      $patchSha = (Get-FileHash -Algorithm SHA256 -LiteralPath $PatchPath).Hash.ToLower()
      $patchBuilt = $true
      Write-Host ("    patch: {0} changed, {1} deleted, {2:N1} MB" -f $changed.Count, $deleted.Count, ($patchSize / 1MB))
      Write-Host "    patch sha256: $patchSha"
      Remove-Item $patchStage -Recurse -Force
    } else {
      Write-Host "    no file changes; patch skipped"
    }
  } else {
    Write-Warning "Previous portable zip not found; incremental patch skipped"
  }
} elseif ($SkipZip) {
  if ($SkipManifest) {
    $saved = Get-Content -LiteralPath $ManifestPath -Raw -Encoding UTF8 | ConvertFrom-Json
    if ($saved.version -ne $Version -or $saved.sha256 -ne $zipSha) { throw "Release archive mismatch" }
    if ($saved.patch) {
      $PatchName = Split-Path -Leaf ([string]$saved.patch.url)
      if ($PatchName -ne "APtools-v$Version-patch-from-v$($saved.patch.fromVersion).zip") { throw "Unexpected patch name" }
      $PatchPath = Join-Path $RepoRoot "release_portable\$PatchName"
      if ((Get-FileHash -LiteralPath $PatchPath).Hash -ne $saved.patch.sha256) { throw "Patch hash mismatch" }
      $patchBuilt = $true
    }
  }
}

# ---------------------------------------------------------------------------
# Direct deltas use the exact released ZIPs, including non-executable changes
# and deletions since each base. When APtools.exe is unchanged (e.g. -HotPatch),
# emit ultra-fast .hotpatch.zip (10-50 KB, zero MSDelta needed!).
$deltas = @()
$deltaPython = Join-Path $PortableDir 'python\python.exe'
$currentExeSha = (Get-FileHash -Algorithm SHA256 -LiteralPath (Join-Path $PortableDir 'APtools.exe')).Hash.ToLowerInvariant()
if (!$SkipManifest -and !$SkipZip -and (Test-Path -LiteralPath $deltaPython) -and $Version -match '^\d+\.\d+\.\d+$') {
  $history = @(Get-ChildItem -LiteralPath (Split-Path $ZipPath) -Filter 'APtools-v*-win64-lite.zip' -File |
    ForEach-Object {
      if ($_.Name -match '^APtools-v(\d+\.\d+\.\d+)-win64-lite\.zip$' -and [version]$Matches[1] -lt [version]$Version) {
        [pscustomobject]@{ Version = $Matches[1]; Path = $_.FullName }
      }
    } | Sort-Object { [version]$_.Version } -Descending)
  if ($MaxDeltas -gt 0 -and $history.Count -gt $MaxDeltas) {
    $history = $history | Select-Object -First $MaxDeltas
  }
  foreach ($base in $history) {
    $sameExe = $false
    $zBase = [System.IO.Compression.ZipFile]::OpenRead($base.Path)
    try {
      $exeEntry = $zBase.GetEntry('APtools.exe')
      if ($exeEntry) {
        $s = $exeEntry.Open()
        try {
          $shaAlg = [System.Security.Cryptography.SHA256]::Create()
          try {
            $baseExeHash = ([BitConverter]::ToString($shaAlg.ComputeHash($s)) -replace '-', '').ToLowerInvariant()
            $sameExe = ($baseExeHash -eq $currentExeSha)
          } finally { $shaAlg.Dispose() }
        } finally { $s.Dispose() }
      }
    } finally { $zBase.Dispose() }

    if ($sameExe) {
      $name = "APtools-v$Version-from-v$($base.Version).hotpatch.zip"
      $path = Join-Path (Split-Path $ZipPath) $name
      Write-Step "Build pure hotpatch (zero MSDelta) from v$($base.Version)"
      $hpTmp = Join-Path $StagingRoot ("hp_base_" + $base.Version)
      if (Test-Path $hpTmp) { Remove-Item $hpTmp -Recurse -Force }
      [System.IO.Compression.ZipFile]::ExtractToDirectory($base.Path, $hpTmp)
      $curMap = Get-RelativeHashMap $PortableDir
      $oldMap = Get-RelativeHashMap $hpTmp
      $hpChanged = @($curMap.Keys | Where-Object { -not $oldMap.ContainsKey($_) -or $oldMap[$_] -ne $curMap[$_] } | Sort-Object)
      $hpDeleted = @($oldMap.Keys | Where-Object { -not $curMap.ContainsKey($_) } | Sort-Object)
      $hpOutDir = Join-Path $StagingRoot ("hp_out_" + $base.Version)
      if (Test-Path $hpOutDir) { Remove-Item $hpOutDir -Recurse -Force }
      New-Item -ItemType Directory -Path $hpOutDir -Force | Out-Null
      foreach ($rel in $hpChanged) {
        $dest = Join-Path $hpOutDir $rel
        $parent = Split-Path $dest -Parent
        if (-not (Test-Path $parent)) { New-Item -ItemType Directory -Path $parent -Force | Out-Null }
        Copy-Item -LiteralPath (Join-Path $PortableDir $rel) -Destination $dest -Force
      }
      if ($hpDeleted.Count -gt 0) {
        Write-Utf8NoBom (Join-Path $hpOutDir "_delete.txt") (($hpDeleted -join "`r`n") + "`r`n")
      }
      if (Test-Path $path) { Remove-Item $path -Force }
      [System.IO.Compression.ZipFile]::CreateFromDirectory($hpOutDir, $path, [System.IO.Compression.CompressionLevel]::Optimal, $false)
      Remove-Item $hpTmp,$hpOutDir -Recurse -Force -ErrorAction SilentlyContinue
      $length = (Get-Item -LiteralPath $path).Length
      $deltas += [ordered]@{
        fromVersion = $base.Version
        url = "https://github.com/$GitHubRepo/releases/download/$Tag/$name"
        size = $length
        sha256 = (Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash.ToLowerInvariant()
      }
      Write-Host "    $name ($length bytes, $($hpChanged.Count) changed)" -ForegroundColor Green
      continue
    }

    if ($HotPatch) { continue }

    $name = "APtools-v$Version-from-v$($base.Version).apdelta.zip"
    $path = Join-Path (Split-Path $ZipPath) $name
    Write-Step "Build direct delta from v$($base.Version)"
    & $deltaPython -I -B (Join-Path $PSScriptRoot 'update_delta.py') build $base.Path $ZipPath $path
    if ($LASTEXITCODE -ne 0) {
      Write-Warning "Cannot build $name, keeping standard update"
      continue
    }
    $length = (Get-Item -LiteralPath $path).Length
    if ($length -ge $zipSize -or ($patchBuilt -and $length -ge $patchSize -and $base.Version -eq $PreviousVersion)) { continue }
    $deltas += [ordered]@{
      fromVersion = $base.Version
      url = "https://github.com/$GitHubRepo/releases/download/$Tag/$name"
      size = $length
      sha256 = (Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash.ToLowerInvariant()
    }
    Write-Host "    $name ($length bytes)"
  }
}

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
  if ($patchBuilt) {
    $manifest.patch = [ordered]@{
      fromVersion = $PreviousVersion
      url         = $PatchUrl
      size        = $patchSize
      sha256      = $patchSha
    }
  }
  if ($deltas.Count) { $manifest.deltas = $deltas }
  $manifestJson = $manifest | ConvertTo-Json -Depth 5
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
  git add -- version.json package.json package-lock.json src-tauri/Cargo.toml src-tauri/Cargo.lock src-tauri/tauri.conf.json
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
    Write-Step "Push to CNB (direct, no proxy)"
    $oldHttps = $env:HTTPS_PROXY
    $oldHttp = $env:HTTP_PROXY
    $oldAll = $env:ALL_PROXY
    $oldPrompt = $env:GIT_TERMINAL_PROMPT
    $oldGcm = $env:GCM_INTERACTIVE
    $env:HTTPS_PROXY = ""
    $env:HTTP_PROXY = ""
    $env:ALL_PROXY = ""
    $env:GIT_TERMINAL_PROMPT = "0"
    $env:GCM_INTERACTIVE = "Never"
    try {
      git -c http.lowSpeedLimit=1000 -c http.lowSpeedTime=30 push cnb main
      if ($LASTEXITCODE -eq 0) {
        git -c http.lowSpeedLimit=1000 -c http.lowSpeedTime=30 push cnb "refs/tags/$Tag" --force
      } else {
        Write-Warning "CNB push failed; continuing with GitHub only"
      }
    } finally {
      $env:HTTPS_PROXY = $oldHttps
      $env:HTTP_PROXY = $oldHttp
      $env:ALL_PROXY = $oldAll
      $env:GIT_TERMINAL_PROMPT = $oldPrompt
      $env:GCM_INTERACTIVE = $oldGcm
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

  $uploadAssets = @(@{ Name = $ZipName; Path = $ZipPath })
  if ($patchBuilt -and $PatchPath -and (Test-Path $PatchPath)) {
    $uploadAssets += @{ Name = $PatchName; Path = $PatchPath }
  }
  # Also handle -SkipManifest retries. Only upload files matching the manifest.
  $published = Get-Content -LiteralPath $ManifestPath -Raw -Encoding UTF8 | ConvertFrom-Json
  foreach ($delta in $published.deltas) {
    $name = Split-Path -Leaf ([string]$delta.url)
    if ($name -notmatch '^APtools-v[\d.]+-from-v[\d.]+\.(apdelta|hotpatch)\.zip$') { throw "Invalid delta name: $name" }
    $path = Join-Path (Split-Path $ZipPath) $name
    if ((Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash -ne $delta.sha256) { throw "Delta hash mismatch: $name" }
    $uploadAssets += @{ Name = $name; Path = $path }
  }

  $assets = Invoke-JsonRequest -Uri "https://api.github.com/repos/$GitHubRepo/releases/$($release.id)/assets" -Headers $ghHeaders
  foreach ($asset in $assets) {
    foreach ($upload in $uploadAssets) {
      if ($asset.name -eq $upload.Name) {
        Invoke-JsonRequest -Uri "https://api.github.com/repos/$GitHubRepo/releases/assets/$($asset.id)" -Method Delete -Headers $ghHeaders | Out-Null
      }
    }
  }

  foreach ($upload in $uploadAssets) {
    Write-Host "    uploading $($upload.Name) (curl streaming) ..."
    # PS 5.1 的 Invoke-RestMethod -InFile 在 100MB+ 会长时间无进展；curl 流式上传更可靠。
    # 上传单独走直连：本机代理（7890）会把 110MB 上传卡到超时。
    & curl.exe -sS -f --noproxy "*" --retry 3 --retry-delay 5 -X POST `
      -H "Authorization: token $token" `
      -H "Accept: application/vnd.github+json" `
      -H "Content-Type: application/zip" `
      --data-binary "@$($upload.Path)" `
      "https://uploads.github.com/repos/$GitHubRepo/releases/$($release.id)/assets?name=$($upload.Name)"
    if ($LASTEXITCODE -ne 0) { throw "GitHub asset upload failed for $($upload.Name) (curl exit $LASTEXITCODE)" }
  }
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

      $cnbAssets = @(@{ Name = $ZipName; Path = $ZipPath })
      if ($patchBuilt -and $PatchPath -and (Test-Path $PatchPath)) {
        $cnbAssets += @{ Name = $PatchName; Path = $PatchPath }
      }
      $cnbManifest = Get-Content -LiteralPath $ManifestPath -Raw -Encoding UTF8 | ConvertFrom-Json
      foreach ($delta in $cnbManifest.deltas) {
        $dName = Split-Path -Leaf ([string]$delta.url)
        $dPath = Join-Path (Split-Path $ZipPath) $dName
        if (Test-Path $dPath) { $cnbAssets += @{ Name = $dName; Path = $dPath } }
      }

      foreach ($cAsset in $cnbAssets) {
        $cSize = (Get-Item -LiteralPath $cAsset.Path).Length
        $uploadInfo = Invoke-JsonRequest -Uri "$api/$($release.id)/asset-upload-url" -Method Post -Headers $cnbHeaders -Body @{
          asset_name = $cAsset.Name
          overwrite  = $true
          size       = $cSize
          ttl        = 0
        }
        Write-Host "    uploading $($cAsset.Name) to CNB (curl streaming) ..."
        & curl.exe -sS -f --noproxy "*" --retry 3 --retry-delay 5 -X PUT `
          -H "Content-Type: application/octet-stream" `
          --data-binary "@$($cAsset.Path)" `
          $uploadInfo.upload_url
        if ($LASTEXITCODE -ne 0) { throw "CNB asset upload failed for $($cAsset.Name) (curl exit $LASTEXITCODE)" }
        if ($uploadInfo.verify_url) {
          try { Invoke-RestMethod -Uri $uploadInfo.verify_url -Headers $cnbHeaders -TimeoutSec 120 | Out-Null } catch { }
        }
      }
      Write-Host "    CNB release ready: https://cnb.cool/$CnbRepo/-/releases" -ForegroundColor Green
    } catch {
      Write-Warning "CNB release failed: $($_.Exception.Message)"
    }
  }
}

# 记录本版作为下一版的增量基线
if (-not $SkipPush -and (Test-Path $PortableDir)) {
  Write-Step "Update incremental baseline to v$Version"
  if (Test-Path $BaselineRoot) { Remove-Item $BaselineRoot -Recurse -Force }
  New-Item -ItemType Directory -Path $BaselineApp -Force | Out-Null
  $null = robocopy $PortableDir $BaselineApp /E /NFL /NDL /NJH /NJS /R:2 /W:1
  if ($LASTEXITCODE -ge 8) { throw "baseline update failed: $LASTEXITCODE" }
  Write-Utf8NoBom $BaselineVersionFile $Version
  Write-Host "    baseline: $BaselineApp (v$Version)"
}

Write-Step "Done"
Write-Host "Version : v$Version"
Write-Host "Zip     : $ZipPath"
Write-Host "Manifest: $ManifestPath"
Write-Host "Download: $DownloadUrl"
if ($patchBuilt) { Write-Host "Patch   : $PatchPath ($([math]::Round($patchSize / 1MB, 1)) MB)" }
