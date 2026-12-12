#Requires -Version 5.1
<#
.SYNOPSIS
  Verify that a portable zip is a single-folder, runnable APtools package.

.DESCRIPTION
  Checks:
    1. zip root has APtools.exe / engine / python / launcher / checker
    2. no nested 'APtools/' root (which causes the two-folder problem)
    3. optional SHA256 / size comparison against version.json

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File tools\verify_package.ps1
  powershell -ExecutionPolicy Bypass -File tools\verify_package.ps1 -ZipPath release_portable\APtools-v0.2.2-win64-portable.zip
#>
[CmdletBinding()]
param(
  [string]$ZipPath = "",
  [switch]$SkipHash
)

$ErrorActionPreference = "Stop"
Add-Type -AssemblyName System.IO.Compression.FileSystem
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
Set-Location $RepoRoot

$manifestPath = Join-Path $RepoRoot "version.json"
$version = ""
if (Test-Path $manifestPath) {
  $manifest = Get-Content $manifestPath -Raw -Encoding UTF8 | ConvertFrom-Json
  $version = [string]$manifest.version
}

if (-not $ZipPath) {
  if (-not $version) { throw "version.json not found and -ZipPath not provided" }
  $ZipPath = Join-Path $RepoRoot "release_portable\APtools-v$version-win64-portable.zip"
}
if (-not (Test-Path $ZipPath)) { throw "Zip not found: $ZipPath" }

$required = @(
  "APtools.exe",
  "engine/live_tracker.py",
  "engine/ocr_core.py",
  "engine/requirements.txt",
  "python/python.exe",
  "启动APtools.bat",
  "检查运行环境.bat",
  "使用说明.txt"
)

$zip = [System.IO.Compression.ZipFile]::OpenRead($ZipPath)
try {
  $names = @($zip.Entries | ForEach-Object { ($_.FullName -replace '\\', '/') })
} finally {
  $zip.Dispose()
}

$missing = @()
foreach ($item in $required) {
  if (-not ($names -contains $item)) { $missing += $item }
}

$nested = @($names | Where-Object { $_ -like 'APtools/*' })
$roots = @($names | ForEach-Object { $_.Split('/')[0] } | Sort-Object -Unique)

Write-Host "Package : $ZipPath" -ForegroundColor Cyan
Write-Host ("Size    : {0:N1} MB" -f ((Get-Item $ZipPath).Length / 1MB))
Write-Host "Entries : $($names.Count)"
Write-Host "Roots   : $($roots -join ', ')"

$ok = $true
if ($missing.Count -gt 0) {
  $ok = $false
  Write-Host "FAIL: missing root entries: $($missing -join ', ')" -ForegroundColor Red
} else {
  Write-Host "OK: all required root entries exist" -ForegroundColor Green
}

if ($nested.Count -gt 0) {
  $ok = $false
  Write-Host "FAIL: nested 'APtools/' root found ($($nested.Count) entries)" -ForegroundColor Red
} else {
  Write-Host "OK: flat package (no nested APtools/ root)" -ForegroundColor Green
}

if (-not $SkipHash -and $version) {
  $sha = (Get-FileHash -Algorithm SHA256 -LiteralPath $ZipPath).Hash.ToLower()
  Write-Host "SHA256  : $sha"
  if ($manifest -and $manifest.sha256) {
    if ($sha -eq ([string]$manifest.sha256).ToLower()) {
      Write-Host "OK: SHA256 matches version.json" -ForegroundColor Green
    } else {
      $ok = $false
      Write-Host "FAIL: SHA256 does not match version.json" -ForegroundColor Red
    }
  }
  if ($manifest -and $manifest.size -and (Get-Item $ZipPath).Length -ne [long]$manifest.size) {
    $ok = $false
    Write-Host "FAIL: size does not match version.json" -ForegroundColor Red
  }
}

if (-not $ok) { exit 1 }
Write-Host "PASS: package can be extracted into one folder and run." -ForegroundColor Green
exit 0
