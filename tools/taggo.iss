; Windows installer for Taggo (Inno Setup 6 or 7). Built by tools\build-windows.ps1, which passes:
;   /DAppVersion=1.2.3  /DAppDir=<dist-win\Taggo>  /DRoot=<project folder>  /DOutDir=<dist-win>
; Installs for the current user only (AppData\Local\Programs\Taggo): no administrator rights, and the
; program can later replace itself on update. Settings and data (%APPDATA%\Taggo) stay on uninstall.

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif

[Setup]
AppId={{44E28604-5862-4422-BE52-C00AE7D1FFED}
AppName=Taggo
AppVersion={#AppVersion}
AppVerName=Taggo {#AppVersion}
AppPublisher=Gnar1yBastard
AppPublisherURL=https://github.com/Gnar1yBastard/Taggo
AppSupportURL=https://github.com/Gnar1yBastard/Taggo/issues
AppUpdatesURL=https://github.com/Gnar1yBastard/Taggo/releases
PrivilegesRequired=lowest
DefaultDirName={autopf}\Taggo
DisableProgramGroupPage=yes
DisableDirPage=auto
DisableReadyPage=yes
UninstallDisplayIcon={app}\Taggo.exe
UninstallDisplayName=Taggo
SetupIconFile={#Root}\resources\Taggo.ico
OutputDir={#OutDir}
OutputBaseFilename=Taggo-{#AppVersion}-setup
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
CloseApplications=yes
RestartApplications=no
VersionInfoVersion={#AppVersion}
VersionInfoProductName=Taggo

[Languages]
Name: "russian"; MessagesFile: "compiler:Languages\Russian.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[InstallDelete]
; a new version brings a whole new _internal: drop the old one so no stale files stay behind
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "{#AppDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\Taggo"; Filename: "{app}\Taggo.exe"
Name: "{autodesktop}\Taggo"; Filename: "{app}\Taggo.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\Taggo.exe"; Description: "{cm:LaunchProgram,Taggo}"; Flags: nowait postinstall skipifsilent
