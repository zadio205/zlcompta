# Installe la dernière version publiée, y crée des dossiers, puis installe par-dessus celle qui vient d'être construite.
# Usage : essai-maj-windows.ps1 -Ancien <Setup.exe> -Nouveau <Setup.exe>     (sur un poste sans données ZLCompta)
param([Parameter(Mandatory)][string]$Ancien, [Parameter(Mandatory)][string]$Nouveau)
$ErrorActionPreference = "Stop"
$dir = "$env:RUNNER_TEMP\ZLComptaMaj"
$data = "$env:LOCALAPPDATA\ZLCompta"
$url = "http://127.0.0.1:18420"
$env:ZLCOMPTA_DISABLE_UPDATES = "1"
if (Test-Path "$data\zlcompta.db") { throw "Des données ZLCompta existent sur ce poste : essai annulé" }

function Stop-App {
  Get-Process ZLCompta, zlcompta-backend -ErrorAction SilentlyContinue | Stop-Process -Force
  Start-Sleep 3
}
function Install-App($setup) {
  $p = Start-Process $setup -ArgumentList "/VERYSILENT","/SUPPRESSMSGBOXES","/NORESTART","/DIR=$dir" -PassThru
  if (-not $p.WaitForExit(300000)) { throw "Installeur bloqué : $setup" }
  if ($p.ExitCode -ne 0) { throw "Installeur : code $($p.ExitCode)" }
  Stop-App   # l'installeur peut lancer l'application
}
function Open-App {
  Start-Process "$dir\ZLCompta.exe" | Out-Null
  for ($i = 0; $i -lt 180; $i++) {
    Start-Sleep -Milliseconds 500
    try { return (Invoke-RestMethod "$url/api/health" -TimeoutSec 2).status } catch { }
  }
  Get-Content "$data\logs\*.log" -Tail 40 -ErrorAction SilentlyContinue
  throw "L'application ne démarre pas"
}
function Read-Base {
  $code = "import sqlite3,sys; c=sqlite3.connect(sys.argv[1]); q=lambda s: c.execute(s).fetchone()[0]; print(q('SELECT count(*) FROM companies'), q('SELECT count(*) FROM journal_entries'), q('PRAGMA integrity_check'), q('PRAGMA user_version'))"
  $line = python -c $code "$data\zlcompta.db"
  if ($LASTEXITCODE -ne 0) { throw "Base illisible" }
  return $line.Split(" ")
}

Write-Host "--- Version publiée"
Install-App $Ancien
Open-App | Out-Null
Invoke-RestMethod -Method Post "$url/api/system/seed-demo" -TimeoutSec 120 | Out-Null
Stop-App
$before = Read-Base
Write-Host "$before"
if ([int]$before[0] -lt 1) { throw "Aucun dossier créé" }

Write-Host "--- Version construite, par-dessus"
Install-App $Nouveau
$state = Open-App
if ($state -ne "ok") { throw "Démarrage : $state" }
Stop-App
$after = Read-Base
Write-Host "$after"
if ("$($after[0..2])" -ne "$($before[0..2])") { throw "Des données ont changé" }
if ([int]$after[3] -lt [int]$before[3]) { throw "Base pas mise à jour" }
if (-not (Test-Path "$data\millesimes\.livres")) { throw "Paramètres fiscaux pas mis à jour" }

$p = Start-Process "$dir\unins000.exe" -ArgumentList "/VERYSILENT","/SUPPRESSMSGBOXES","/NORESTART" -PassThru
if (-not $p.WaitForExit(120000)) { throw "Désinstalleur bloqué" }
if (-not (Test-Path "$data\zlcompta.db")) { throw "La désinstallation a effacé les données" }
Write-Host "Mise à jour réussie, données conservées."
