<#
.SYNOPSIS
  Construit l'installeur Windows de ZLCompta : dist\ZLCompta-<version>-Windows-x64-Setup.exe

.DESCRIPTION
  Prérequis (sur un PC Windows 10/11 x64) : Python 3.12, Node.js 22+, Inno Setup 6+
  (winget install JRSoftware.InnoSetup), 7-Zip (winget install 7zip.7zip). Le script crée backend\.venv-win si besoin.

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File packaging\windows\build_windows.ps1
#>
param(
  [string]$Version = $(if ($env:ZLCOMPTA_VERSION) { $env:ZLCOMPTA_VERSION } else { (Get-Content "$PSScriptRoot\..\..\backend\VERSION" -Raw).Trim() }),
  [string]$Python = "python",
  [switch]$SkipFrontend
)
$ErrorActionPreference = "Stop"
$Root = (Resolve-Path "$PSScriptRoot\..\..").Path
$Win = "$Root\packaging\windows"
$Build = "$Root\build\windows"
$Dist = "$Root\dist"
$Venv = "$Root\backend\.venv-win"
New-Item -ItemType Directory -Force -Path $Build, $Dist | Out-Null

function Step($n, $msg) { Write-Host "==> [$n/6] $msg" -ForegroundColor Green }
# Signature facultative : ZLCOMPTA_CERT_SHA1 = empreinte d'un certificat de signature installé dans Windows (magasin, clé USB…)
$Signtool = $null
if ($env:ZLCOMPTA_CERT_SHA1) {
  $Signtool = Get-ChildItem "${env:ProgramFiles(x86)}\Windows Kits\10\bin\*\x64\signtool.exe" -ErrorAction SilentlyContinue |
    Sort-Object FullName -Descending | Select-Object -First 1 -ExpandProperty FullName
  if (-not $Signtool) { throw "signtool.exe introuvable : installez le SDK Windows" }
}
function Sign([string[]]$Files) {
  if (-not $Signtool) { return }
  & $Signtool sign /sha1 $env:ZLCOMPTA_CERT_SHA1 /fd SHA256 /tr http://timestamp.digicert.com /td SHA256 $Files; Check "Signature"
  & $Signtool verify /pa $Files; Check "Vérification de la signature"
}
function Check($what) { if ($LASTEXITCODE -ne 0) { throw "$what a échoué (code $LASTEXITCODE)" } }

Step 1 "Build production du frontend React/Vite..."
if (-not $SkipFrontend) {
  Push-Location "$Root\frontend"
  npm ci; Check "npm ci"
  npm run build; Check "npm run build"
  Pop-Location
}

Step 2 "Environnement Python de build..."
if (-not (Test-Path "$Venv\Scripts\python.exe")) { & $Python -m venv $Venv; Check "venv" }
$Py = "$Venv\Scripts\python.exe"
& $Py -m pip install --upgrade pip --quiet; Check "pip"
& $Py -m pip install -r "$Root\backend\requirements.txt" -r "$Win\requirements-windows.txt" --quiet; Check "pip install"

Step 3 "Icône et composant WebView2..."
& $Py "$Win\generate_ico.py" "$Build\zlcompta.ico"; Check "icône"
$Wv2 = "$Build\MicrosoftEdgeWebview2Setup.exe"
if (-not (Test-Path $Wv2)) {
  Invoke-WebRequest -Uri "https://go.microsoft.com/fwlink/p/?LinkId=2124703" -OutFile $Wv2
}

Step 4 "Empaquetage PyInstaller (ZLCompta.exe + zlcompta-backend.exe)..."
& $Py -m PyInstaller --noconfirm --clean `
  --distpath "$Build\pyinstaller-dist" --workpath "$Build\pyinstaller-work" `
  "$Win\zlcompta-windows.spec"; Check "PyInstaller"

$App = "$Dist\ZLCompta"
if (Test-Path $App) { Remove-Item -Recurse -Force $App }
Copy-Item -Recurse "$Build\pyinstaller-dist\ZLCompta" $App
New-Item -ItemType Directory -Force -Path "$App\frontend", "$App\bundled_data\millesimes" | Out-Null
Copy-Item -Recurse -Force "$Root\frontend\dist\*" "$App\frontend\"
if (Test-Path "$Root\backend\data\millesimes") {
  Copy-Item -Recurse -Force "$Root\backend\data\millesimes\*" "$App\bundled_data\millesimes\"
}
if (Test-Path "$Root\backend\data\edi") {
  New-Item -ItemType Directory -Force -Path "$App\bundled_data\edi" | Out-Null
  Copy-Item -Recurse -Force "$Root\backend\data\edi\*" "$App\bundled_data\edi\"
}
& $Py "$Win\bundle_tesseract.py" "$Build\tesseract"; Check "Moteur de lecture des scans"
Copy-Item -Recurse -Force "$Build\tesseract" "$App\tesseract"
Copy-Item "$Root\packaging\cle-publication.txt" "$App\cle-publication.txt"
Set-Content -Path "$App\VERSION" -Value $Version -Encoding ascii -NoNewline
Sign "$App\ZLCompta.exe", "$App\zlcompta-backend.exe"

Step 5 "Test de fumée du moteur..."
$env:ZLCOMPTA_DATA_DIR = "$Build\smoke-data"
$env:ZLCOMPTA_STATIC_DIR = "$App\frontend"
$env:ZLCOMPTA_BUNDLED_DATA_DIR = "$App\bundled_data"
$env:ZLCOMPTA_PORT = "18499"
if (Test-Path $env:ZLCOMPTA_DATA_DIR) { Remove-Item -Recurse -Force $env:ZLCOMPTA_DATA_DIR }
$proc = Start-Process -FilePath "$App\zlcompta-backend.exe" -PassThru -WindowStyle Hidden `
  -RedirectStandardOutput "$Build\smoke-stdout.log" -RedirectStandardError "$Build\smoke-stderr.log"
$ok = $false
for ($i = 0; $i -lt 120 -and -not $ok; $i++) {
  Start-Sleep -Milliseconds 500
  try {
    $h = Invoke-WebRequest -UseBasicParsing "http://127.0.0.1:18499/api/health" -TimeoutSec 2
    $root = Invoke-WebRequest -UseBasicParsing "http://127.0.0.1:18499/" -TimeoutSec 2
    $ok = ($h.StatusCode -eq 200) -and ($root.Content -match "<div id=")
  } catch { }
  if ($proc.HasExited) { break }
}
if ($ok) {
  $ocr = (Invoke-RestMethod "http://127.0.0.1:18499/api/ai/ocr-status" -TimeoutSec 10).active_scan_engine
  if ($ocr -ne "tesseract_fra") { Stop-Process -Id $proc.Id -Force; throw "Le moteur packagé ne lit pas les scans ($ocr)" }
}
Stop-Process -Id $proc.Id -Force -ErrorAction SilentlyContinue
Remove-Item Env:ZLCOMPTA_DATA_DIR, Env:ZLCOMPTA_STATIC_DIR, Env:ZLCOMPTA_BUNDLED_DATA_DIR, Env:ZLCOMPTA_PORT
if (-not $ok) {
  Get-Content "$Build\smoke-stdout.log", "$Build\smoke-stderr.log" -ErrorAction SilentlyContinue | Select-Object -Last 60
  throw "Le moteur packagé ne répond pas sur /api/health"
}
Write-Host "    Moteur OK (/api/health + interface servie)"

Step 6 "Compilation de l'installeur Inno Setup..."
$Iscc = (Get-Command iscc.exe -ErrorAction SilentlyContinue).Source
if (-not $Iscc) {
  $Iscc = @("${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe", "$env:ProgramFiles\Inno Setup 6\ISCC.exe",
            "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe", "${env:ProgramFiles(x86)}\Inno Setup 7\ISCC.exe",
            "$env:ProgramFiles\Inno Setup 7\ISCC.exe") | Where-Object { Test-Path $_ } | Select-Object -First 1
}
if (-not $Iscc) { throw "Inno Setup (ISCC.exe) introuvable : winget install JRSoftware.InnoSetup" }
Push-Location $Win
& $Iscc "/DAppVersion=$Version" "/DSourceDir=$App" "/DOutputDir=$Dist" `
  "/DIconFile=$Build\zlcompta.ico" "/DWebView2Bootstrapper=$Wv2" "zlcompta.iss"; Check "ISCC"
Pop-Location

$Setup = "$Dist\ZLCompta-$Version-Windows-x64-Setup.exe"
Sign $Setup
$Hash = (Get-FileHash -Algorithm SHA256 $Setup).Hash.ToLower()
Set-Content -Path "$Setup.sha256" -Value "$Hash  $(Split-Path $Setup -Leaf)" -Encoding ascii
Write-Host ""
Write-Host "============================================================"
Write-Host "Build Windows terminé !"
Write-Host "  Version      : $Version"
Write-Host "  Installeur   : $Setup"
Write-Host "  Empreinte    : $Setup.sha256"
Write-Host "============================================================"
