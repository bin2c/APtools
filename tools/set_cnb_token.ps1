<#
.SYNOPSIS
  Store a CNB access token in the Windows Git credential manager.

.DESCRIPTION
  CNB uses HTTPS + access token for git. Username is always `cnb`; the token is the password.
  Create a token at https://cnb.cool/profile/token (scope: this repository, read/write).
  The token is read with Read-Host -AsSecureString and never printed.

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File tools\set_cnb_token.ps1

.EXAMPLE
  # Store the token and immediately push/publish the current version to CNB
  powershell -ExecutionPolicy Bypass -File tools\set_cnb_token.ps1 -Publish
#>
param(
  [switch]$Publish
)

$ErrorActionPreference = "Stop"

Write-Host "CNB access token -> https://cnb.cool/profile/token" -ForegroundColor Cyan
Write-Host "Scope: repository read/write (ao1sora/APtools)" -ForegroundColor DarkGray
$secure = Read-Host "Paste token (input hidden)" -AsSecureString

$bstr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)
try {
  $token = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($bstr)
} finally {
  [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr)
}

$token = $token.Trim()
if (-not $token) { throw "Empty token, nothing stored." }

$payload = "protocol=https`nhost=cnb.cool`nusername=cnb`npassword=$token`n`n"
$payload | git credential approve
if ($LASTEXITCODE -ne 0) { throw "git credential approve failed." }

$check = "protocol=https`nhost=cnb.cool`n`n" | git credential fill 2>$null
if ($check -match "(?m)^password=.+") {
  Write-Host "OK: CNB token stored in git credential manager." -ForegroundColor Green
} else {
  Write-Warning "Token was sent to the helper but read-back failed. Check `git config --get credential.helper`."
}

Remove-Variable token, payload, check -ErrorAction SilentlyContinue

if ($Publish) {
  Write-Host "Starting CNB publish..." -ForegroundColor Cyan
  & (Join-Path $PSScriptRoot "publish_cnb.ps1")
  exit $LASTEXITCODE
}
