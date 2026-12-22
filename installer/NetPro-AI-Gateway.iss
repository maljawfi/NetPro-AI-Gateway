; ============================================================
;  NetPro AI Gateway - Inno Setup 7 installer script
;  Packages the full Tauri desktop application (netpro-desktop.exe)
;  together with its gateway sidecar (netpro-gateway.exe) and the
;  required documentation. No runtime data/secrets are included.
;
;  Main application source directory:
;    ..\edge-frontend\src-tauri\target\release
;
;  Usage (normally invoked by scripts\build-release.ps1):
;    ISCC.exe /DAppVersion=3.0.0 NetPro-AI-Gateway.iss
; ============================================================

#ifndef AppVersion
  #define AppVersion "3.0.0"
#endif

; Tauri release output directory (relative to this .iss file).
#ifndef AppReleaseDir
  #define AppReleaseDir "..\edge-frontend\src-tauri\target\release"
#endif

[Setup]
AppId={{8F3B6C2E-4D5A-4E7B-9C1D-2A3B4C5D6E7F}
AppName=NetPro AI Gateway
AppVersion={#AppVersion}
AppVerName=NetPro AI Gateway {#AppVersion}
AppPublisher=NetPro AI Gateway contributors
AppPublisherURL=https://github.com/maljawfi/NetPro-AI-Gateway
AppSupportURL=https://github.com/maljawfi/NetPro-AI-Gateway/issues
AppUpdatesURL=https://github.com/maljawfi/NetPro-AI-Gateway/releases
VersionInfoVersion={#AppVersion}
VersionInfoCompany=NetPro AI Gateway contributors
VersionInfoDescription=NetPro AI Gateway Desktop Setup
VersionInfoProductName=NetPro AI Gateway
VersionInfoProductVersion={#AppVersion}

; Per-user installation under Local AppData (no admin required).
PrivilegesRequired=lowest
DefaultDirName={autopf}\NetPro AI Gateway
DefaultGroupName=NetPro AI Gateway
DisableProgramGroupPage=yes
AllowNoIcons=yes

; Output: ..\dist\NetPro-AI-Gateway-3.0.0-win64-setup.exe
OutputDir=..\dist
OutputBaseFilename=NetPro-AI-Gateway-{#AppVersion}-win64-setup
Compression=lzma2/ultra64
SolidCompression=yes
WizardStyle=modern
SetupLogging=yes

ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible

LicenseFile=..\LICENSE
SetupIconFile=..\edge-frontend\src-tauri\icons\icon.ico
UninstallDisplayIcon={app}\netpro-desktop.exe
UninstallDisplayName=NetPro AI Gateway {#AppVersion}

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Additional shortcuts:"; Flags: unchecked

[Files]
; --- Tauri desktop application + gateway sidecar (release binaries only) ---
Source: "{#AppReleaseDir}\netpro-desktop.exe"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#AppReleaseDir}\netpro-gateway.exe"; DestDir: "{app}"; Flags: ignoreversion

; --- Required documentation, license & safe reference config ---
Source: "..\README.md"; DestDir: "{app}"; Flags: isreadme ignoreversion
Source: "..\README.en.md"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\LICENSE"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\NOTICE"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\gateway-config.example.json"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{userprograms}\NetPro AI Gateway\NetPro AI Gateway"; Filename: "{app}\netpro-desktop.exe"; WorkingDir: "{app}"
Name: "{userprograms}\NetPro AI Gateway\README"; Filename: "{app}\README.en.md"
Name: "{userdesktop}\NetPro AI Gateway"; Filename: "{app}\netpro-desktop.exe"; WorkingDir: "{app}"; Tasks: desktopicon

[Run]
Filename: "{app}\netpro-desktop.exe"; Description: "Launch NetPro AI Gateway now"; Flags: nowait postinstall skipifsilent
