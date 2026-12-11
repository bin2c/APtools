param(
  [string]$OutFile = "public/character-materials.json",
  [int]$DelayMs = 2200,
  [switch]$UseCache
)

$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
Set-Location $RepoRoot

$cacheDir = Join-Path $PSScriptRoot ".cache\bwiki"
New-Item -ItemType Directory -Path $cacheDir -Force | Out-Null

$src = Get-Content "src\data\characterGuides.ts" -Raw -Encoding UTF8
$matches = [regex]::Matches($src, '(?s)id: "(\d+)",\s*\r?\n\s*name: "([^"]+)"')
$chars = @()
foreach ($m in $matches) {
  $chars += [pscustomobject]@{ id = $m.Groups[1].Value; name = $m.Groups[2].Value }
}
Write-Host "characters: $($chars.Count)"

function Get-PageHtml([string]$Name) {
  $file = Join-Path $cacheDir ("$Name.html")
  if ($UseCache -and (Test-Path $file) -and ((Get-Item $file).Length -gt 50000)) {
    return Get-Content $file -Raw -Encoding UTF8
  }
  $uri = "https://wiki.biligame.com/ap/" + [uri]::EscapeDataString($Name)
  $headers = @{
    "User-Agent" = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"
    "Referer"    = "https://wiki.biligame.com/ap/"
  }
  $html = $null
  for ($i = 0; $i -lt 3; $i++) {
    try {
      $html = (Invoke-WebRequest -Uri $uri -Headers $headers -TimeoutSec 45).Content
      break
    } catch {
      Write-Warning "fetch $Name failed (try $($i + 1)): $($_.Exception.Message)"
      Start-Sleep -Seconds (8 + 6 * $i)
    }
  }
  if (-not $html) { return $null }
  $html | Out-File $file -Encoding utf8
  Start-Sleep -Milliseconds $DelayMs
  return $html
}

$result = [ordered]@{
  updatedAt = (Get-Date).ToString("yyyy-MM-dd")
  source    = "BWIKI 角色页「材料汇总」"
  note      = "只保留尤尼与突破/首领素材；已排除元素微粒、天赋书（·荧/·烁/·辉/·煌）与杂项。"
  characters = [ordered]@{}
}

foreach ($c in $chars) {
  $html = Get-PageHtml $c.name
  if (-not $html) { Write-Warning "skip $($c.name): no page"; continue }

  $blocks = [regex]::Matches($html, '(?s)<div class="ap-hero-talent-material-sum[^"]*"[^>]*>(.*?)</div>')
  if ($blocks.Count -eq 0) { Write-Warning "skip $($c.name): no 材料汇总"; continue }

  # 最后一个材料汇总块是“总计”，前面的可能是天赋分页
  $block = $blocks[$blocks.Count - 1].Groups[1].Value
  $items = [regex]::Matches($block, 'title="([^"]+)"[^>]*>[^<]*</a>&#160;×&#160;([\d]+)')
  $totals = @()
  foreach ($it in $items) {
    $name = $it.Groups[1].Value
    $count = [int]$it.Groups[2].Value
    if ($name -match '元素微粒') { continue }
    if ($name -match '·(荧|烁|辉|煌)$') { continue }
    if ($name -in @('纯粹忆痕', '清莹的星脉结晶', '捏捏竹宝')) { continue }
    $totals += [pscustomobject]@{ name = $name; count = $count }
  }

  if ($totals.Count -eq 0) { Write-Warning "skip $($c.name): empty after filter"; continue }

  $result.characters[$c.id] = [ordered]@{
    name   = $c.name
    totals = $totals
  }
  Write-Host ("{0} [{1}]: {2}" -f $c.name, $c.id, (($totals | ForEach-Object { "$($_.name)x$($_.count)" }) -join ", "))
}

$json = $result | ConvertTo-Json -Depth 6
$utf8 = New-Object System.Text.UTF8Encoding($false)
[System.IO.File]::WriteAllText((Join-Path $RepoRoot $OutFile), $json, $utf8)
Write-Host "written: $OutFile ($($result.characters.Count) characters)"
