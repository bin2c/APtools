param(
  [string]$OutFile = "public/character-materials.json",
  [int]$DelayMs = 250
)

$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$cacheDir = Join-Path $PSScriptRoot ".cache\apwiki"
New-Item -ItemType Directory -Path $cacheDir -Force | Out-Null

$src = Get-Content (Join-Path $RepoRoot "src\data\characterGuides.ts") -Raw -Encoding UTF8
$chars = @()
foreach ($m in [regex]::Matches($src, '(?s)id: "(\d+)",\s*\r?\n\s*name: "([^"]+)"')) {
  $chars += [pscustomobject]@{ id = $m.Groups[1].Value; name = $m.Groups[2].Value }
}
Write-Host "characters: $($chars.Count)"

function Get-Lines([string]$Id) {
  $file = Join-Path $cacheDir "$Id.html"
  if ((Test-Path $file) -and ((Get-Item $file).Length -gt 20000)) {
    $html = Get-Content $file -Raw -Encoding UTF8
  } else {
    $uri = "https://azurpromiliawiki.net/zh-cn/c/$Id/"
    $headers = @{ "User-Agent" = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36" }
    $html = (Invoke-WebRequest -Uri $uri -Headers $headers -TimeoutSec 40).Content
    $html | Out-File $file -Encoding utf8
    Start-Sleep -Milliseconds $DelayMs
  }
  $t = [regex]::Replace($html, '(?s)<script.*?</script>', '')
  $t = [regex]::Replace($t, '<[^>]+>', "`n")
  $t = [System.Net.WebUtility]::HtmlDecode($t)
  return , @($t -split "`n" | ForEach-Object { $_.Trim() } | Where-Object { $_ -ne '' })
}

function Convert-Count([string]$s) {
  return [int](($s -replace '[×,\s]', ''))
}

$result = [ordered]@{
  updatedAt  = (Get-Date).ToString("yyyy-MM-dd")
  source     = "azurpromiliawiki.net 角色页「往厄残影素材 / 升满 12 阶所需素材总计」"
  note       = "周本素材与升满总计均为官方网站数据；总计中已排除元素微粒。"
  characters = [ordered]@{}
}

foreach ($c in $chars) {
  try {
    $lines = Get-Lines $c.id
  } catch {
    Write-Warning "skip $($c.name): $($_.Exception.Message)"
    continue
  }

  $wi = [Array]::IndexOf($lines, '往厄残影（周本）素材')
  $ti = [Array]::IndexOf($lines, '升满 12 阶所需素材总计')
  if ($wi -lt 0 -or $ti -lt 0) { Write-Warning "skip $($c.name): markers not found"; continue }

  # 周本：item / ×N / 往厄残影 / boss
  $weeklyItem = $lines[$wi + 2]
  $weeklyCount = Convert-Count $lines[$wi + 3]
  $boss = $lines[$wi + 5]

  # 总计：从 ti+1 到下一个「临阶」条目
  $totals = @()
  $i = $ti + 1
  while ($i -lt $lines.Count -and $lines[$i] -notmatch '^临阶\s') {
    $name = $lines[$i]
    $countLine = $lines[$i + 1]
    if ($countLine -match '^×[\d,]+$') {
      if ($name -notmatch '元素微粒') {
        $totals += [pscustomobject]@{ name = $name; count = (Convert-Count $countLine) }
      }
      $i += 2
    } else {
      $i += 1
    }
  }

  $result.characters[$c.id] = [ordered]@{
    name   = $c.name
    weekly = [ordered]@{ item = $weeklyItem; count = $weeklyCount; boss = $boss }
    totals = $totals
  }
  Write-Host ("{0}: 周本 {1}x{2} ({3}) | 总计 {4}" -f $c.name, $weeklyItem, $weeklyCount, $boss, (($totals | ForEach-Object { "$($_.name)x$($_.count)" }) -join ", "))
}

$json = $result | ConvertTo-Json -Depth 6
[System.IO.File]::WriteAllText((Join-Path $RepoRoot $OutFile), $json, (New-Object System.Text.UTF8Encoding($false)))
Write-Host "written: $OutFile ($($result.characters.Count) characters)"
