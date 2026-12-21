# check.ps1: the ONE command that runs every check for this project.
# Agents run this instead of assembling commands. Mirrors the Python job in .github/workflows/ci.yml.
$ErrorActionPreference = "Continue"
$script:failed = $false

function Step([string]$Name, [scriptblock]$Cmd) {
  Write-Host "== $Name"
  $global:LASTEXITCODE = 0
  & $Cmd
  if ($LASTEXITCODE -ne 0) { Write-Host "FAILED: $Name"; $script:failed = $true }
}

$py = if (Test-Path ".\venv\Scripts\python.exe") { ".\venv\Scripts\python.exe" } else { "python" }
$oldDb = $env:CLIPBOARD_DB_PATH
$env:CLIPBOARD_DB_PATH = Join-Path $env:TEMP "aura_check.db"

try {
  Step "lint" { & $py -m ruff check . }
  Step "backend tests" { & $py -m pytest -q }
}
finally {
  if ($null -eq $oldDb) { Remove-Item Env:CLIPBOARD_DB_PATH -ErrorAction SilentlyContinue } else { $env:CLIPBOARD_DB_PATH = $oldDb }
}

if ($script:failed) { Write-Host "CHECKS FAILED"; exit 1 }
Write-Host "ALL CHECKS PASSED"
