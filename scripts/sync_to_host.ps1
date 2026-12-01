# sync_to_host.ps1
# ---------------------------------------------------------------------------
# Salin app.html (branch UC1, repo IKAWAL) ke repo hosting GitHub Pages
# (AisyahUsin/ikawal-app) sebagai index.html, kemudian commit + push.
#
# Guna:
#   powershell -ExecutionPolicy Bypass -File .\sync_to_host.ps1
#
# Nota:
#   - app.html ialah satu fail tunggal (CSS/JS/imej inline) — hanya app.html
#     perlu disalin.
#   - Guna git credential sedia ada (Git Credential Manager).
#   - Selamat dijalankan berulang kali: kalau tiada perubahan, ia berhenti
#     tanpa commit.
# ---------------------------------------------------------------------------
[CmdletBinding()]
param(
  [string]$Source,
  [string]$HostRepo = 'https://github.com/AisyahUsin/ikawal-app.git',
  [string]$WorkDir,
  [string]$Branch   = 'main',
  [string]$CommitName  = 'AisyahUsin',
  [string]$CommitEmail = 'usinaisyah@gmail.com'
)

$ErrorActionPreference = 'Continue'
$env:GIT_TERMINAL_PROMPT = '0'

$scriptDir = $PSScriptRoot
if (-not $scriptDir) { $scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path }
if (-not $Source)  { $Source  = Join-Path $scriptDir '..\app\static\app.html' }
if (-not $WorkDir) { $WorkDir = Join-Path $env:TEMP 'ikawal-app-host' }

function Step($m) { Write-Host "[sync] $m" }

if (-not (Test-Path $Source)) { throw "Sumber tidak dijumpai: $Source" }

# 1. Sediakan klon kerja hosting
if (-not (Test-Path (Join-Path $WorkDir '.git'))) {
  Step "Clone $HostRepo -> $WorkDir"
  & git clone $HostRepo $WorkDir
  if ($LASTEXITCODE -ne 0) { throw "git clone gagal ($LASTEXITCODE)" }
} else {
  Step "Fetch $WorkDir"
  & git -C $WorkDir fetch origin --prune 2>$null
  if ($LASTEXITCODE -ne 0) { throw "git fetch gagal ($LASTEXITCODE)" }
}
& git -C $WorkDir checkout $Branch 2>$null
if ($LASTEXITCODE -ne 0) { throw "git checkout $Branch gagal ($LASTEXITCODE)" }
& git -C $WorkDir reset --hard "origin/$Branch" 2>$null
if ($LASTEXITCODE -ne 0) { throw "git reset gagal ($LASTEXITCODE)" }

# 2. Salin app.html -> index.html
Step "Copy app.html -> index.html"
Copy-Item $Source (Join-Path $WorkDir 'index.html') -Force

# 3. Pastikan .nojekyll wujud (elak Jekyll memproses fail)
if (-not (Test-Path (Join-Path $WorkDir '.nojekyll'))) {
  New-Item -ItemType File -Path (Join-Path $WorkDir '.nojekyll') | Out-Null
}

# 4. Commit + push kalau ada perubahan
& git -C $WorkDir add -A
$status = ((& git -C $WorkDir status --porcelain) -join '')
if (-not $status) { Step 'Tiada perubahan untuk disync. Selesai.'; return }

Step 'Commit + push'
& git -C $WorkDir -c "user.name=$CommitName" -c "user.email=$CommitEmail" commit -m "Sync index.html from UC1 app.html"
if ($LASTEXITCODE -ne 0) { throw "git commit gagal ($LASTEXITCODE)" }
& git -C $WorkDir push origin $Branch
if ($LASTEXITCODE -ne 0) { throw "git push gagal ($LASTEXITCODE)" }
Step "Selesai. Hosting dikemas kini: $HostRepo ($Branch)"
