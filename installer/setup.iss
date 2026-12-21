; Per-User-Setup ohne UAC. Benutzerdaten unter %LOCALAPPDATA%\PoE2ExpeditionOverlay bleiben beim Deinstallieren erhalten.

#define AppName "PoE2 Expedition pricing"
#define AppVersion "1.2.1"
#define AppVersionInfo "1.2.1.0"
#define AppPublisher "DIISTRICT"
#define AppExe "PoE2Overlay.exe"
#define AppMutex "PoE2ExpeditionOverlay"

[Setup]
AppId={{8F3A1C72-6B14-4E5D-9A20-7C1E4B8D2F90}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher={#AppPublisher}
AppMutex={#AppMutex}
DefaultDirName={autopf}\PoE2ExpeditionOverlay
PrivilegesRequired=lowest
CloseApplications=yes
RestartApplications=no
OutputDir=..\dist\release
OutputBaseFilename=PoE2Overlay-Setup
SetupIconFile=..\assets\icon.ico
UninstallDisplayIcon={app}\{#AppExe}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
DisableProgramGroupPage=yes
VersionInfoVersion={#AppVersionInfo}
VersionInfoCompany={#AppPublisher}
VersionInfoDescription=PoE2 Expedition pricing Setup
VersionInfoProductName={#AppName}
VersionInfoProductVersion={#AppVersion}

[Tasks]
Name: desktopicon; Description: "Desktop-Verknüpfung erstellen"; GroupDescription: "Zusätzliche Aufgaben:"; Flags: unchecked

[Files]
Source: "..\dist\PoE2Overlay\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppExe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExe}"; Description: "{#AppName} jetzt starten"; Flags: nowait postinstall skipifsilent
Filename: "{app}\{#AppExe}"; WorkingDir: "{app}"; Flags: nowait; Check: ShouldRestartApp

[Code]
function ShouldRestartApp: Boolean;
begin
  Result := ExpandConstant('{param:RESTARTAPP|0}') = '1';
end;
