; Inno Setup script; used through packaging/build.py
; Installs for the current user only, so no administrator password is needed.

[Setup]
AppId={{7E0B5C52-6C0E-4B0B-9C39-5C1C5F0D7A11}
AppName=SyncMyTunes
AppVersion={#Version}
AppPublisher=SyncMyTunes
DefaultDirName={autopf}\SyncMyTunes
DisableProgramGroupPage=yes
DisableDirPage=auto
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.17763
OutputDir={#Output}
OutputBaseFilename=SyncMyTunes-{#Version}-setup
SetupIconFile={#Icon}
UninstallDisplayIcon={app}\SyncMyTunes.exe
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
CloseApplications=force

[Tasks]
Name: desktopicon; Description: "Create a &desktop shortcut"; Flags: unchecked

[InstallDelete]
; files of an older version
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "{#Source}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\SyncMyTunes"; Filename: "{app}\SyncMyTunes.exe"
Name: "{autodesktop}\SyncMyTunes"; Filename: "{app}\SyncMyTunes.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\SyncMyTunes.exe"; Description: "Open SyncMyTunes"; Flags: nowait postinstall skipifsilent

[Registry]
; "Start with the computer" is switched on inside the app; uninstalling removes it
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueName: "SyncMyTunes"; ValueType: none; Flags: uninsdeletevalue

[UninstallRun]
Filename: "{cmd}"; Parameters: "/C taskkill /IM SyncMyTunes.exe /F"; Flags: runhidden; RunOnceId: "CloseApp"
; Settings, history and sign-ins stay, so a new installation continues where this one stopped.
