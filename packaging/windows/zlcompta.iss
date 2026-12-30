; Installeur Windows de ZLCompta (Inno Setup 6 ou 7).
; Compilé par packaging/windows/build_windows.ps1 :
;   iscc /DAppVersion=1.2.3 /DSourceDir=...\dist\ZLCompta /DOutputDir=...\dist zlcompta.iss
;
; Installation par utilisateur (pas de droits administrateur) dans
; %LOCALAPPDATA%\Programs\ZLCompta ; les données restent dans %LOCALAPPDATA%\ZLCompta
; et ne sont jamais supprimées par la désinstallation.

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#ifndef SourceDir
  #define SourceDir "..\..\dist\ZLCompta"
#endif
#ifndef OutputDir
  #define OutputDir "..\..\dist"
#endif
#ifndef IconFile
  #define IconFile "..\..\build\windows\zlcompta.ico"
#endif
#ifndef WebView2Bootstrapper
  #define WebView2Bootstrapper "..\..\build\windows\MicrosoftEdgeWebview2Setup.exe"
#endif

[Setup]
AppId={{6F1E9C2A-3B7D-4C5E-9A10-2D8F4B6C7E31}
AppName=ZLCompta
AppVersion={#AppVersion}
AppVerName=ZLCompta {#AppVersion}
AppPublisher=ZLCompta
AppPublisherURL=https://github.com/zadio205/zlcompta
AppSupportURL=https://github.com/zadio205/zlcompta/issues
AppUpdatesURL=https://github.com/zadio205/zlcompta/releases
DefaultDirName={localappdata}\Programs\ZLCompta
DefaultGroupName=ZLCompta
DisableProgramGroupPage=yes
DisableDirPage=auto
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.17763
OutputDir={#OutputDir}
OutputBaseFilename=ZLCompta-{#AppVersion}-Windows-x64-Setup
SetupIconFile={#IconFile}
UninstallDisplayIcon={app}\ZLCompta.exe
UninstallDisplayName=ZLCompta {#AppVersion}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes
RestartApplications=no
LicenseFile=..\..\LICENSE
VersionInfoVersion={#AppVersion}
VersionInfoProductName=ZLCompta
VersionInfoDescription=ZLCompta - Suite Comptable & Fiscale

[Languages]
Name: "french"; MessagesFile: "compiler:Languages\French.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "{#IconFile}"; DestDir: "{app}"; DestName: "zlcompta.ico"; Flags: ignoreversion
Source: "README_INSTALL.txt"; DestDir: "{app}"; DestName: "LISEZ-MOI.txt"; Flags: ignoreversion isreadme
Source: "{#WebView2Bootstrapper}"; DestDir: "{tmp}"; Flags: deleteafterinstall; Check: NeedsWebView2

[InstallDelete]
; Une mise à jour remplace entièrement le programme (jamais les données utilisateur).
Type: filesandordirs; Name: "{app}\_internal"
Type: filesandordirs; Name: "{app}\frontend"
Type: filesandordirs; Name: "{app}\tesseract"

[Icons]
Name: "{autoprograms}\ZLCompta"; Filename: "{app}\ZLCompta.exe"; IconFilename: "{app}\zlcompta.ico"
Name: "{autodesktop}\ZLCompta"; Filename: "{app}\ZLCompta.exe"; IconFilename: "{app}\zlcompta.ico"; Tasks: desktopicon

[Run]
Filename: "{tmp}\MicrosoftEdgeWebview2Setup.exe"; Parameters: "/silent /install"; StatusMsg: "Installation du composant Microsoft Edge WebView2..."; Check: NeedsWebView2; Flags: waituntilterminated
Filename: "{app}\ZLCompta.exe"; Description: "Lancer ZLCompta"; Flags: nowait postinstall

[Code]
// Edge WebView2 est déjà présent sur Windows 11 et sur la plupart des Windows 10 à jour.
function WebView2Installed(): Boolean;
var
  Version: String;
begin
  Result :=
    RegQueryStringValue(HKLM, 'SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}', 'pv', Version) or
    RegQueryStringValue(HKLM, 'SOFTWARE\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}', 'pv', Version) or
    RegQueryStringValue(HKCU, 'Software\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}', 'pv', Version);
  if Result then
    Result := (Version <> '') and (Version <> '0.0.0.0');
end;

function NeedsWebView2(): Boolean;
begin
  Result := not WebView2Installed();
end;
