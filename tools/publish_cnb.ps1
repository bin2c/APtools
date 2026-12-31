#Requires -Version 5.1
<#
.SYNOPSIS
  Publish the current APtools version to CNB (git push + release + asset upload + manifest check).

.DESCRIPTION
  Prerequisite: store a CNB access token once:
    powershell -ExecutionPolicy Bypass -File tools\set_cnb_token.ps1
  Then run:
    powershell -ExecutionPolicy Bypass -File tools\publish_cnb.ps1

  The script reads version.json for version/notes, pushes main + tag to CNB,
  creates (or reuses) the CNB release for that tag, uploads the portable zip,
  and verifies https://cnb.cool/ao1sora/APtools/-/git/raw/main/version.json.
#>
[CmdletBinding()]
param(
  [string]$Version = "",
  [switch]$SkipPush,
  [switch]$SkipUpload
)

$ErrorActionPreference = "Stop"
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$ProgressPreference = "SilentlyContinue"

$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
Set-Location $RepoRoot

$CnbRepo = "ao1sora/APtools"
$ApiBase = "https://api.cnb.cool/$CnbRepo/-/releases"
$ManifestPath = Join-Path $RepoRoot "version.json"

function Get-CnbToken {
  $oldGcm = $env:GCM_INTERACTIVE
  $oldPrompt = $env:GIT_TERMINAL_PROMPT
  $env:GCM_INTERACTIVE = "Never"
  $env:GIT_TERMINAL_PROMPT = "0"
  try {
    $payload = "protocol=https`nhost=cnb.cool`n`n"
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

if (-not (Test-Path $ManifestPath)) { throw "version.json not found: $ManifestPath" }
$manifest = Get-Content $ManifestPath -Raw -Encoding UTF8 | ConvertFrom-Json
if (-not $Version) { $Version = [string]$manifest.version }
$Version = $Version.Trim().TrimStart("v")
if (-not $Version) { throw "Cannot determine version" }

$Tag = "v$Version"
$ZipName = "APtools-v$Version-win64-lite.zip"
if (-not (Test-Path (Join-Path $RepoRoot "release_portable\$ZipName"))) {
  $ZipName = "APtools-v$Version-win64-portable.zip"
}
$ZipPath = Join-Path $RepoRoot "release_portable\$ZipName"
$Notes = [string]$manifest.notes

Write-Host "APtools CNB publish: $Tag" -ForegroundColor Cyan

$token = Get-CnbToken
if (-not $token) {
  Write-Host "CNB token not found." -ForegroundColor Yellow
  Write-Host "Run this once, then retry:" -ForegroundColor Yellow
  Write-Host "  powershell -ExecutionPolicy Bypass -File tools\set_cnb_token.ps1" -ForegroundColor Yellow
  exit 1
}

$headers = @{
  Authorization = "Bearer $token"
  Accept        = "application/vnd.cnb.api+json"
}

# --- git push ---------------------------------------------------------------
$remotes = @(git remote)
if ($remotes -notcontains "cnb") {
  git remote add cnb "https://cnb.cool/$CnbRepo"
  if ($LASTEXITCODE -ne 0) { throw "Failed to add CNB remote" }
}

if (-not $SkipPush) {
  # CNB 是国内站，直连最快。环境变量里的代理（Clash 7890）会让 git push
  # 卡在代理连接上（实测 CloseWait），所以这里临时清空代理并加低速超时。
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
    Write-Host "[1/4] git push cnb main (direct, no proxy)" -ForegroundColor Cyan
    git -c http.lowSpeedLimit=1000 -c http.lowSpeedTime=30 push cnb main
    if ($LASTEXITCODE -ne 0) { throw "git push cnb main failed" }

    $localTag = git tag --list $Tag
    if ($localTag) {
      Write-Host "[1/4] git push cnb $Tag --force (direct, no proxy)" -ForegroundColor Cyan
      git -c http.lowSpeedLimit=1000 -c http.lowSpeedTime=30 push cnb "refs/tags/$Tag" --force
      if ($LASTEXITCODE -ne 0) { throw "git push cnb tag failed" }
    } else {
      Write-Warning "Local tag $Tag not found; pushed main only"
    }
  } finally {
    $env:HTTPS_PROXY = $oldHttps
    $env:HTTP_PROXY = $oldHttp
    $env:ALL_PROXY = $oldAll
    $env:GIT_TERMINAL_PROMPT = $oldPrompt
    $env:GCM_INTERACTIVE = $oldGcm
  }
} else {
  Write-Host "[1/4] git push skipped (-SkipPush)" -ForegroundColor DarkGray
}

# --- release ----------------------------------------------------------------
function Get-ReleaseList {
  try {
    $res = Invoke-RestMethod -Uri $ApiBase -Headers $headers -TimeoutSec 30
    if ($res -is [System.Array]) { return @($res) }
    if ($res -and $res.releases) { return @($res.releases) }
    return @($res)
  } catch {
    Write-Host "    list releases failed: $($_.Exception.Message)" -ForegroundColor DarkGray
    return @()
  }
}

$release = Get-ReleaseList | Where-Object { $_.tag_name -eq $Tag } | Select-Object -First 1

if (-not $release) {
  Write-Host "[2/4] create CNB release $Tag" -ForegroundColor Cyan
  $body = @{
    tag_name         = $Tag
    target_commitish = "main"
    name             = "APtools v$Version"
    body             = $Notes
    draft            = $false
    prerelease       = $false
    make_latest      = "true"
  } | ConvertTo-Json -Depth 4
  try {
    $release = Invoke-RestMethod -Uri $ApiBase -Method Post -Headers $headers `
      -ContentType "application/json; charset=utf-8" `
      -Body ([System.Text.Encoding]::UTF8.GetBytes($body)) -TimeoutSec 60
  } catch {
    Write-Warning "CNB release create failed: $($_.Exception.Message)"
    Write-Warning "The token likely lacks scope 'repo-release:rw'. Git push + CNB manifest are still usable; asset upload is skipped."
    $release = $null
  }
} else {
  Write-Host "[2/4] reuse CNB release $Tag (id=$($release.id))" -ForegroundColor Cyan
}

if ($release -and -not $release.id) { throw "CNB release response has no id" }

# --- upload -----------------------------------------------------------------
if (-not $release) {
  Write-Host "[3/4] upload skipped: token has no repo-release:rw scope" -ForegroundColor Yellow
} elseif ($SkipUpload) {
  Write-Host "[3/4] upload skipped (-SkipUpload)" -ForegroundColor DarkGray
} else {
  $cnbAssets = @(@{ Name = $ZipName; Path = $ZipPath })
  if ($manifest.patch -and $manifest.patch.url) {
    $pName = Split-Path -Leaf ([string]$manifest.patch.url)
    $pPath = Join-Path $RepoRoot "release_portable\$pName"
    if (Test-Path $pPath) { $cnbAssets += @{ Name = $pName; Path = $pPath } }
  }
  foreach ($delta in $manifest.deltas) {
    $dName = Split-Path -Leaf ([string]$delta.url)
    $dPath = Join-Path $RepoRoot "release_portable\$dName"
    if (Test-Path $dPath) { $cnbAssets += @{ Name = $dName; Path = $dPath } }
  }

  foreach ($cAsset in $cnbAssets) {
    $cSize = (Get-Item -LiteralPath $cAsset.Path).Length
    $sha = (Get-FileHash -Algorithm SHA256 -LiteralPath $cAsset.Path).Hash.ToLower()
    Write-Host "[3/4] upload $($cAsset.Name) ($([math]::Round($cSize / 1MB, 2)) MB)" -ForegroundColor Cyan
    Write-Host "    sha256: $sha"

    $uploadBody = @{
      asset_name = $cAsset.Name
      overwrite  = $true
      size       = $cSize
      ttl        = 0
    } | ConvertTo-Json -Depth 3

    $uploadInfo = Invoke-RestMethod -Uri "$ApiBase/$($release.id)/asset-upload-url" -Method Post -Headers $headers `
      -ContentType "application/json; charset=utf-8" `
      -Body ([System.Text.Encoding]::UTF8.GetBytes($uploadBody)) -TimeoutSec 60

    if (-not $uploadInfo.upload_url) { throw "CNB did not return upload_url for $($cAsset.Name)" }

    & curl.exe -sS -f --noproxy "*" --retry 3 --retry-delay 5 -X PUT `
      -H "Content-Type: application/octet-stream" `
      --data-binary "@$($cAsset.Path)" `
      $uploadInfo.upload_url
    if ($LASTEXITCODE -ne 0) { throw "CNB asset upload failed for $($cAsset.Name) (curl exit $LASTEXITCODE)" }

    if ($uploadInfo.verify_url) {
      try { Invoke-RestMethod -Uri $uploadInfo.verify_url -Headers $headers -TimeoutSec 120 | Out-Null } catch { }
    }
  }
}

# --- verify -----------------------------------------------------------------
Write-Host "[4/4] verify CNB manifest" -ForegroundColor Cyan
$rawUrl = "https://cnb.cool/$CnbRepo/-/git/raw/main/version.json"
$verified = $false
for ($i = 0; $i -lt 10; $i++) {
  try {
    $resp = Invoke-WebRequest -Uri $rawUrl -UseBasicParsing -TimeoutSec 20
    $text = $resp.Content.TrimStart([char]0xFEFF).TrimStart()
    if ($text.StartsWith("{")) {
      $json = $text | ConvertFrom-Json
      if ([string]$json.version -eq $Version) {
        Write-Host "    OK: CNB manifest v$($json.version), size=$($json.size)" -ForegroundColor Green
        $verified = $true
        break
      }
    }
  } catch { }
  Start-Sleep -Seconds 3
}
if (-not $verified) {
  Write-Warning "CNB manifest not verified yet. Git push may still be building; check $rawUrl manually."
}

Write-Host ""
Write-Host "CNB release page: https://cnb.cool/$CnbRepo/-/releases" -ForegroundColor Green
Write-Host "CNB raw manifest: $rawUrl" -ForegroundColor Green
