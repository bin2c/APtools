param([string]$OutFile = "public/character-profiles.json")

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

function Get-Lines([string]$Id) {
  $file = Join-Path $cacheDir "$Id.html"
  if (-not (Test-Path $file)) {
    $uri = "https://azurpromiliawiki.net/zh-cn/c/$Id/"
    $headers = @{ "User-Agent" = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36" }
    $html = (Invoke-WebRequest -Uri $uri -Headers $headers -TimeoutSec 40).Content
    $html | Out-File $file -Encoding utf8
    Start-Sleep -Milliseconds 250
  } else {
    $html = Get-Content $file -Raw -Encoding UTF8
  }
  $t = [regex]::Replace($html, '(?s)<script.*?</script>', '')
  $t = [regex]::Replace($t, '(?s)<style.*?</style>', '')
  $t = [regex]::Replace($t, '<[^>]+>', "`n")
  $t = [System.Net.WebUtility]::HtmlDecode($t)
  return , @($t -split "`n" | ForEach-Object { $_.Trim() } | Where-Object { $_ -ne '' })
}

function Get-Section([string[]]$Lines, [string]$Start, [string[]]$Stops) {
  $i = [Array]::IndexOf($Lines, $Start)
  if ($i -lt 0) { return , @() }
  $end = $Lines.Count
  foreach ($s in $Stops) {
    $j = [Array]::IndexOf($Lines, $s, $i + 1)
    if ($j -gt 0 -and $j -lt $end) { $end = $j }
  }
  return , @($Lines[($i + 1)..($end - 1)])
}

$result = [ordered]@{
  updatedAt  = (Get-Date).ToString("yyyy-MM-dd")
  source     = "azurpromiliawiki.net 角色页「技能 / 培养推荐」"
  characters = [ordered]@{}
}

foreach ($c in $chars) {
  $lines = Get-Lines $c.id
  $team = Get-Section $lines '推荐队伍' @('推荐奇波', '推荐灵子')
  $kibo = Get-Section $lines '推荐奇波' @('推荐灵子', '定弦推荐')
  $spirit = Get-Section $lines '推荐灵子' @('定弦推荐', '紫装・中期推荐', '金装・后期推荐')
  $charm = Get-Section $lines '定弦推荐' @('紫装・中期推荐', '金装・后期推荐', '星赐升阶')

  # 队伍：主攻 A 辅助 B C
  $main = ''; $supports = @()
  $ti = [Array]::IndexOf($team, '主攻')
  if ($ti -ge 0) { $main = $team[$ti + 1] }
  $ai = [Array]::IndexOf($team, '辅助')
  if ($ai -ge 0) { $supports = @($team[($ai + 1)..($team.Count - 1)] | Where-Object { $_ -notmatch '^★' }) }

  # 定弦：名称 + 星级
  $charms = @()
  for ($i = 0; $i -lt $charm.Count; $i++) {
    if ($charm[$i] -match '弦$' -and $i + 1 -lt $charm.Count -and $charm[$i + 1] -match '^★+$') {
      $charms += [pscustomobject]@{ name = $charm[$i]; stars = $charm[$i + 1].Length }
    }
  }

  $result.characters[$c.id] = [ordered]@{
    name     = $c.name
    teamMain = $main
    teamSupports = $supports
    kibos    = @($kibo | Where-Object { $_ -notmatch '^★' -and $_ -notmatch '^【' })
    spirit   = ($spirit | Where-Object { $_ -notmatch '^★' } | Select-Object -First 1)
    charms   = $charms
  }
  Write-Host ("{0}: main={1} sup={2} kibo={3} spirit={4}" -f $c.name, $main, ($supports -join ','), ($kibo -join ','), $result.characters[$c.id].spirit)
}

[System.IO.File]::WriteAllText((Join-Path $RepoRoot $OutFile), ($result | ConvertTo-Json -Depth 6), (New-Object System.Text.UTF8Encoding($false)))
Write-Host "written: $OutFile"
