<#
.SYNOPSIS
  Build a self-contained portable Windows folder for APtools (including an embedded Python runtime + engine + dependencies)
  so the folder can be copied to any clean Windows 10/11 PC and run with identical functionality.

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File tools\bundle_portable_release.ps1
#>
[CmdletBinding()]
param(
  [string]$PythonVersion = "3.12.9",
  [string]$OutDir = "release_portable\APtools",
  [switch]$SkipTauriBuild,
  [switch]$IncludeRapidOcr
)

$ErrorActionPreference = "Stop"
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$TargetDir = Join-Path $RepoRoot $OutDir

if (-not $SkipTauriBuild) {
  Write-Host "[1/4] Building APtools release binary..." -ForegroundColor Cyan
  Push-Location $RepoRoot
  try {
    npm run tauri build
    if ($LASTEXITCODE -ne 0) { throw "tauri build failed with exit code $LASTEXITCODE" }
  } finally {
    Pop-Location
  }
}

$ExePath = Join-Path $RepoRoot "src-tauri\target\release\aptools.exe"
if (-not (Test-Path $ExePath)) {
  throw "Release binary not found at $ExePath. Run without -SkipTauriBuild first."
}

Write-Host "[2/4] Staging APtools.exe and engine assets -> $TargetDir" -ForegroundColor Cyan
New-Item -ItemType Directory -Force -Path $TargetDir | Out-Null
Copy-Item -Force $ExePath (Join-Path $TargetDir "APtools.exe")

$EngineDst = Join-Path $TargetDir "engine"
New-Item -ItemType Directory -Force -Path $EngineDst | Out-Null
Copy-Item -Force (Join-Path $RepoRoot "engine\*.py") $EngineDst
Copy-Item -Force (Join-Path $RepoRoot "engine\requirements.txt") $EngineDst
Copy-Item -Force (Join-Path $RepoRoot "engine\README.md") $EngineDst
foreach ($sub in @("maps_cache", "markers", "home_loop")) {
  $srcSub = Join-Path $RepoRoot "engine\$sub"
  if (Test-Path $srcSub) {
    Copy-Item -Recurse -Force $srcSub (Join-Path $EngineDst $sub)
  }
}

$KiboDst = Join-Path $EngineDst "kibo_loop"
New-Item -ItemType Directory -Force -Path $KiboDst | Out-Null
Copy-Item -Force (Join-Path $RepoRoot "engine\kibo_loop\*.py") $KiboDst
Copy-Item -Force (Join-Path $RepoRoot "engine\kibo_loop\*.png") $KiboDst
$Playbook = Join-Path $RepoRoot "engine\kibo_loop\日渡尘影.json"
if (Test-Path $Playbook) {
  Copy-Item -Force $Playbook $KiboDst
}

Write-Host "[3/4] Preparing embedded Python $PythonVersion (64-bit)..." -ForegroundColor Cyan
$PyDir = Join-Path $TargetDir "python"
$PyExe = Join-Path $PyDir "python.exe"
if (-not (Test-Path $PyExe)) {
  New-Item -ItemType Directory -Force -Path $PyDir | Out-Null
  $ZipUrl = "https://www.python.org/ftp/python/$PythonVersion/python-$PythonVersion-embed-amd64.zip"
  $ZipPath = Join-Path $env:TEMP "python-$PythonVersion-embed-amd64.zip"
  Invoke-WebRequest -Uri $ZipUrl -OutFile $ZipPath
  Expand-Archive -Force -Path $ZipPath -DestinationPath $PyDir

  # Enable site-packages & bundled engine import paths in embeddable python._pth
  $PthFile = Get-ChildItem $PyDir -Filter "python*._pth" | Select-Object -First 1
  if ($PthFile) {
    $content = Get-Content $PthFile.FullName
    $content = $content -replace "^#import site", "import site"
    $contentList = @($content | Where-Object { $_ -ne "..\engine" -and $_ -ne "..\engine\kibo_loop" })
    $idxSite = [Array]::IndexOf($contentList, "import site")
    if ($idxSite -ge 0) {
      $newContent = @()
      if ($idxSite -gt 0) { $newContent += $contentList[0..($idxSite - 1)] }
      $newContent += "..\engine"
      $newContent += "..\engine\kibo_loop"
      $newContent += $contentList[$idxSite..($contentList.Length - 1)]
      $contentList = $newContent
    } else {
      $contentList += "..\engine"
      $contentList += "..\engine\kibo_loop"
    }
    Set-Content -Path $PthFile.FullName -Value $contentList -Encoding ASCII
  }

  $GetPip = Join-Path $env:TEMP "get-pip.py"
  Invoke-WebRequest -Uri "https://bootstrap.pypa.io/get-pip.py" -OutFile $GetPip
  & $PyExe $GetPip --no-warn-script-location
}

Write-Host "[4/4] Installing Python dependencies into bundled runtime..." -ForegroundColor Cyan
& $PyExe -m pip install --upgrade pip --no-warn-script-location
& $PyExe -m pip install -r (Join-Path $EngineDst "requirements.txt") --no-warn-script-location
if ($IncludeRapidOcr) {
  & $PyExe -m pip install rapidocr-onnxruntime --no-warn-script-location
}

& $PyExe -c "import cv2, numpy, PIL, windows_capture; print('Portable Python verification OK')"
if ($LASTEXITCODE -ne 0) { throw "Portable Python dependency verification failed" }

Write-Host "`nPortable bundle ready at: $TargetDir" -ForegroundColor Green
Write-Host "You can zip and copy this entire folder to any Windows 10/11 (1903+) PC." -ForegroundColor Green
