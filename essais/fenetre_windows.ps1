param($Exe, $Out)
$ErrorActionPreference = "Continue"
# La vraie fenêtre de ZLCompta.exe, pilotée comme le ferait un lecteur d'écran (UI Automation).
[Console]::OutputEncoding = [Text.Encoding]::UTF8
Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes, System.Windows.Forms, System.Drawing
$A = [System.Windows.Automation.AutomationElement]; $DESC = [System.Windows.Automation.TreeScope]::Descendants
$script:ko = 0; $B = "http://127.0.0.1:18420"
function Say($ok, $t) { if ($ok) { Write-Host "  ✓ $t" } else { Write-Host "  ✗ $t"; $script:ko = 1 } }
function Shot($n) {
  $s = [System.Windows.Forms.Screen]::PrimaryScreen.Bounds; $i = New-Object System.Drawing.Bitmap $s.Width, $s.Height
  [System.Drawing.Graphics]::FromImage($i).CopyFromScreen(0, 0, 0, 0, $i.Size); $i.Save("$Out\$n.jpg", [System.Drawing.Imaging.ImageFormat]::Jpeg)
}
function Start-App {
  $env:ZLCOMPTA_DISABLE_UPDATES = "1"; $p = Start-Process $Exe -PassThru; $t = Get-Date
  for ($i = 0; $i -lt 180; $i++) { try { if ((Invoke-WebRequest -UseBasicParsing "$B/api/health" -TimeoutSec 2).StatusCode -eq 200) { break } } catch { }; Start-Sleep -Milliseconds 500 }
  Say ($i -lt 180) "l'application démarre son moteur en $([int]((Get-Date) - $t).TotalSeconds) s"; Start-Sleep 6; $p
}
function Win($p) { $A::RootElement.FindFirst([System.Windows.Automation.TreeScope]::Children, (New-Object System.Windows.Automation.PropertyCondition($A::ProcessIdProperty, $p.Id))) }
function Find($w, $name) {
  $c = New-Object System.Windows.Automation.PropertyCondition($A::NameProperty, $name)
  for ($i = 0; $i -lt 12; $i++) { foreach ($e in $w.FindAll($DESC, $c)) { $o = $null; if ($e.TryGetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern, [ref]$o)) { return $o } }; Start-Sleep -Milliseconds 500 }
}
function Click($w, $name) { $o = Find $w $name; if ($o) { $o.Invoke(); $true } else { $false } }
function Count($w) { $w.FindAll($DESC, (New-Object System.Windows.Automation.PropertyCondition($A::ControlTypeProperty, [System.Windows.Automation.ControlType]::Text))).Count }
$p = Start-App; $w = Win $p; Write-Host "fenêtre :" $w.Current.Name; Shot "windows-0-accueil"
$wp = $w.GetCurrentPattern([System.Windows.Automation.WindowPattern]::Pattern); $wp.SetWindowVisualState("Maximized"); Start-Sleep 2
$btn = [System.Windows.Automation.PropertyCondition]::new($A::ControlTypeProperty, [System.Windows.Automation.ControlType]::Button)
$d = $w.FindAll($DESC, $btn) | Where-Object { $_.Current.Name -like "Charger les dossiers*" } | Select-Object -First 1
if ($d) { $d.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern).Invoke(); for ($i = 0; $i -lt 60; $i++) { Start-Sleep 1; if ((Invoke-RestMethod "$B/api/companies").Count -ge 2) { break } } }
Say ((Invoke-RestMethod "$B/api/companies").Count -ge 2) "dossiers de démonstration chargés depuis la fenêtre"
Start-Sleep 5; Shot "windows-1-demo"; $n = 0
foreach ($l in (Get-Content essais/ecrans.txt -Encoding UTF8)) {
  $n++; $ok = Click $w $l; Start-Sleep -Milliseconds 1500; $nb = Count $w
  Say ($ok -and $nb -gt 12) "écran « $l » ($nb textes)"; if ($n -in 2, 9, 17) { Start-Sleep 5; Shot "windows-ecran-$n" }
}
# Téléchargement depuis la fenêtre
$dl = "$env:USERPROFILE\Downloads"; New-Item -ItemType Directory -Force $dl | Out-Null; $before = (Get-ChildItem $dl).Name
[void](Click $w "Banque & Règles"); Start-Sleep 2; $c = Click $w "Rapprochement PDF"; Start-Sleep 5; Shot "windows-telechargement"
[System.Windows.Forms.SendKeys]::SendWait("{ENTER}"); Start-Sleep 5
$new = Get-ChildItem $dl, "$env:USERPROFILE\Desktop", "$env:USERPROFILE\Documents" -ErrorAction SilentlyContinue | Where-Object { $_.Name -like "*rapprochement*" }
Say ($c -and $new) "téléchargement d'un PDF depuis la fenêtre : $($new.FullName) $($new.Length)"
# Pièce PDF ouverte dans la GED
$co = (Invoke-RestMethod "$B/api/companies")[0]; $fy = ($co.fiscal_years | Where-Object millesime -eq 2026).id
curl.exe -s -o NUL -w "dépôt GED : %{http_code}`n" -F "file=@essais/pieces/facture-scannée.pdf;type=application/pdf;filename=essai-ged.pdf" "$B/api/companies/$($co.id)/v3/ged/upload?fiscal_year_id=$fy&category=ACHATS"
[void](Click $w "OCR Factures & GED"); Start-Sleep 3
$e = $w.FindFirst($DESC, (New-Object System.Windows.Automation.PropertyCondition($A::NameProperty, "essai-ged.pdf"))); Shot "windows-ged-liste"
if ($e) { try { $r = $e.Current.BoundingRectangle; Add-Type 'using System.Runtime.InteropServices; public class M { [DllImport("user32.dll")] public static extern bool SetCursorPos(int x, int y); [DllImport("user32.dll")] public static extern void mouse_event(uint f, uint a, uint b, uint c, int d); }'
  [void][M]::SetCursorPos([int]($r.X + 10), [int]($r.Y + $r.Height / 2)); [M]::mouse_event(2, 0, 0, 0, 0); [M]::mouse_event(4, 0, 0, 0, 0); Start-Sleep 4; Shot "windows-ged"
  $txt = ($w.FindAll($DESC, (New-Object System.Windows.Automation.PropertyCondition($A::ControlTypeProperty, [System.Windows.Automation.ControlType]::Text))) | ForEach-Object { $_.Current.Name }) -join " | "
  Say ($txt -notmatch "Impossible de générer") "aperçu d'une pièce PDF dans la GED"; [regex]::Matches($txt, ".{0,80}(Aperçu|lecture|OCR).{0,120}") | Select-Object -First 6 | ForEach-Object { Write-Host "     $($_.Value)" } } catch { Write-Host $_ } } else { Say $false "pièce absente de la liste" }
$p2 = Start-Process $Exe -PassThru; Start-Sleep 4; Shot "windows-deuxieme-lancement"; Say ((Get-Process zlcompta-backend).Count -eq 1) "un second lancement n'ouvre pas de deuxième moteur"; Stop-Process -Id $p2.Id -Force -ErrorAction SilentlyContinue
[void]$p.CloseMainWindow(); Start-Sleep 7
Say (-not (Get-Process ZLCompta -ErrorAction SilentlyContinue)) "fermeture de la fenêtre"; Say (-not (Get-Process zlcompta-backend -ErrorAction SilentlyContinue)) "le moteur s'arrête avec l'application"
$p = Start-App; Say ((Invoke-RestMethod "$B/api/companies").Count -ge 2) "réouverture : dossiers conservés"; [void]$p.CloseMainWindow(); Start-Sleep 5
if ($script:ko) { Write-Host "DES VÉRIFICATIONS ONT ÉCHOUÉ" } else { Write-Host "FENÊTRE WINDOWS : TOUT EST VÉRIFIÉ" }; exit 0
