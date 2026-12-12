# Called by updater.rs in a hidden Windows PowerShell process.
param([string]$Url, [string]$Destination, [string]$Expected, [long]$Size)
$ErrorActionPreference = 'Stop'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$part = "$Destination.$Expected.part"

function Test-Package([string]$path) {
  if (![IO.File]::Exists($path)) { return $false }
  if ($Size -gt 0 -and [IO.FileInfo]::new($path).Length -ne $Size) { return $false }
  # A parent process may have a PSModulePath without Get-FileHash.
  $sha = [Security.Cryptography.SHA256]::Create()
  $stream = [IO.File]::OpenRead($path)
  try {
    $script:hash = [BitConverter]::ToString($sha.ComputeHash($stream)).Replace('-', '').ToLowerInvariant()
  } finally { $stream.Dispose(); $sha.Dispose() }
  return (!$Expected -or $script:hash -eq $Expected)
}

function Receive-Package([long]$offset, [string]$proxy) {
  $request = [Net.HttpWebRequest]::Create($Url)
  $request.UserAgent = 'APtools-Updater'
  $request.Timeout = 20000
  $request.ReadWriteTimeout = 30000
  if ($proxy) { $request.Proxy = [Net.WebProxy]::new($proxy) }
  if ($offset) { $request.AddRange($offset) }
  $response = $request.GetResponse()
  try {
    if ($response.ResponseUri.Scheme -ne 'https') { throw 'insecure redirect' }
    $mode = [IO.FileMode]::Create
    if ([int]$response.StatusCode -eq 206) {
      $range = $response.Headers['Content-Range']
      if (!$offset -or $range -ne "bytes $offset-$($Size-1)/$Size") { throw 'unexpected Content-Range' }
      $mode = [IO.FileMode]::Append
    } elseif ([int]$response.StatusCode -ne 200) {
      throw 'unexpected download status'
    }
    # Servers that ignore Range return 200. Truncate instead of appending twice.
    $file = [IO.File]::Open($part, $mode, [IO.FileAccess]::Write, [IO.FileShare]::Read)
    try { $response.GetResponseStream().CopyTo($file, 262144) }
    finally { $file.Dispose() }
  } finally { $response.Dispose() }
}

if ($Expected -and (Test-Package $Destination)) {
  [Console]::Out.WriteLine($hash)
  exit 0
}
$proxy = $env:HTTPS_PROXY
if (!$proxy) { $proxy = $env:ALL_PROXY }
$restart = $false
for ($attempt = 0; $attempt -lt 3; $attempt++) {
  $offset = 0L
  if (!$restart -and $Expected -and $Size -gt 0 -and [IO.File]::Exists($part)) {
    $offset = [IO.FileInfo]::new($part).Length
    if ($offset -gt $Size) { $offset = 0L }
  }
  $restart = $false
  try {
    if (!$offset -or $offset -ne $Size) { Receive-Package $offset $proxy }
    if (Test-Package $part) {
      # ReplaceFile requires ACL privileges that may be missing for an old cache.
      # Only discard the stale destination after the new file has passed verification.
      if ([IO.File]::Exists($Destination)) { [IO.File]::Delete($Destination) }
      [IO.File]::Move($part, $Destination)
      [Console]::Out.WriteLine($hash)
      exit 0
    }
    if ($Size -gt 0 -and [IO.FileInfo]::new($part).Length -lt $Size) {
      throw 'incomplete download'
    }
    [IO.File]::Delete($part)
    throw 'SHA256 or size mismatch'
  } catch {
    if ($attempt -eq 2) { throw }
    if ($offset -and ($_.Exception.Message -match '416|Content-Range')) { $restart = $true }
    $proxy = $null
    [Threading.Thread]::Sleep(250)
  }
}
