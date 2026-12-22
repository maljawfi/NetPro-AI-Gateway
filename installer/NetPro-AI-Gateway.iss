; ============================================================
;  NetPro AI Gateway - Inno Setup 7 installer script
;  Builds a clean Windows installer containing only production
;  runtime files and required documentation (no secrets/user data).
;
;  Usage (normally invoked by scripts\build-release.ps1):
;    ISCC.exe /DAppVersion=3.0.0 /DStageDir=<abs path to stage package> NetPro-AI-Gateway.iss
; ============================================================

#ifndef AppVersion
  #define AppVersion "3.0.0"
#endif

#ifndef StageDir
  #define StageDir "..\dist\stage\NetPro-AI-Gateway-" + AppVersion + "-win64"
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
VersionInfoDescription=NetPro AI Gateway Setup
VersionInfoProductName=NetPro AI Gateway
VersionInfoProductVersion={#AppVersion}

; Per-user installation under Local AppData (no admin required) so the gateway
; can write its local runtime config next to the executable.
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
UninstallDisplayIcon={app}\edge-gateway\edge-gateway.exe
UninstallDisplayName=NetPro AI Gateway {#AppVersion}

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Additional shortcuts:"; Flags: unchecked

[Files]
; --- Required documentation & license ---
Source: "{#StageDir}\README.md"; DestDir: "{app}"; Flags: isreadme ignoreversion
Source: "{#StageDir}\README.en.md"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#StageDir}\LICENSE"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#StageDir}\NOTICE"; DestDir: "{app}"; Flags: ignoreversion

; --- Production gateway (Rust engine + Python gateway) ---
Source: "{#StageDir}\edge-gateway\edge-gateway.exe"; DestDir: "{app}\edge-gateway"; Flags: ignoreversion
Source: "{#StageDir}\ai-gateway.py"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#StageDir}\gateway-config.example.json"; DestDir: "{app}"; Flags: ignoreversion

; --- Production dashboard (Next.js build) ---
Source: "{#StageDir}\edge-frontend\*"; DestDir: "{app}\edge-frontend"; Excludes: "*.map,node_modules,node_modules\*,__pycache__\*,gateway-config.json,gateway-users.json,gateway-usage.json,gateway-requests.log,gateway-projects,gateway-projects\*,gateway-chats*.json,gateway-projects*.json,gateway-memory.json,.env,.env.*"; Flags: recursesubdirs createallsubdirs ignoreversion

; --- Production launchers / process manager ---
Source: "{#StageDir}\scripts\windows\manage.ps1"; DestDir: "{app}\scripts\windows"; Flags: ignoreversion
Source: "{#StageDir}\scripts\windows\manage.bat"; DestDir: "{app}\scripts\windows"; Flags: ignoreversion
Source: "{#StageDir}\start-stack.bat"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#StageDir}\stop-stack.bat"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#StageDir}\restart-stack.bat"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#StageDir}\status-stack.bat"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#StageDir}\watch-stack.bat"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#StageDir}\start-gateway.bat"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#StageDir}\start-gateway-silent.vbs"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#StageDir}\stop-gateway.bat"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#StageDir}\start.bat"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#StageDir}\stop.bat"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{userprograms}\NetPro AI Gateway\NetPro AI Gateway"; Filename: "{app}\start-stack.bat"; WorkingDir: "{app}"; IconFilename: "{app}\edge-gateway\edge-gateway.exe"
Name: "{userprograms}\NetPro AI Gateway\Stop NetPro AI Gateway"; Filename: "{app}\stop-stack.bat"; WorkingDir: "{app}"; IconFilename: "{app}\edge-gateway\edge-gateway.exe"
Name: "{userprograms}\NetPro AI Gateway\README"; Filename: "{app}\README.en.md"
Name: "{userdesktop}\NetPro AI Gateway"; Filename: "{app}\start-stack.bat"; WorkingDir: "{app}"; IconFilename: "{app}\edge-gateway\edge-gateway.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\start-stack.bat"; Description: "Launch NetPro AI Gateway now"; Flags: nowait postinstall skipifsilent shellexec
