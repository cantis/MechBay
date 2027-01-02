; Builds the MechBay installer. Run through Build-Installer.ps1, which passes AppVersion.
; Running a newer installer updates the existing install, found by AppId. Never change AppId.

#ifndef AppVersion
  #error AppVersion is not defined. Build with Build-Installer.ps1.
#endif
#ifndef SourceDir
  #define SourceDir "..\dist\MechBay"
#endif
; AppId, AppName and DataDir can be overridden to test the installer beside a real install.
#ifndef AppId
  #define AppId "{{8E0C6F1B-5B7D-4C55-9C0A-3F6D2A1B7E94}"
#endif
#ifndef AppName
  #define AppName "MechBay"
#endif
#ifndef DataDir
  #define DataDir "{userappdata}\MechBay"
#endif

[Setup]
AppId={#AppId}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher=Evan A. Young
AppPublisherURL=https://github.com/cantis/MechBay
VersionInfoVersion={#AppVersion}
; Per-user install, so neither installing nor updating needs administrator rights.
PrivilegesRequired=lowest
DefaultDirName={localappdata}\Programs\{#AppName}
DisableProgramGroupPage=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
; A running MechBay is closed so its files can be replaced.
CloseApplications=force
RestartApplications=no
UninstallDisplayIcon={app}\MechBay.exe
OutputDir=..\dist
OutputBaseFilename={#AppName}-Setup-{#AppVersion}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; Flags: unchecked

[InstallDelete]
; Remove the previous version's libraries so none are left behind.
Type: filesandordirs; Name: "{app}\_internal"
Type: files; Name: "{app}\.env.example"

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\MechBay.exe"; WorkingDir: "{app}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\MechBay.exe"; WorkingDir: "{app}"; Tasks: desktopicon

[Run]
Filename: "{app}\MechBay.exe"; Description: "Start {#AppName}"; WorkingDir: "{app}"; Flags: nowait postinstall skipifsilent

[Code]
// Keep a copy of the database as it was before this version first touches it. A non-empty
// result stops the install, before any file is changed.
function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  Database, Backup: String;
begin
  Result := '';
  Database := ExpandConstant('{#DataDir}\mechbay.db');
  Backup := Database + '.before-{#AppVersion}';
  if FileExists(Database) and not FileExists(Backup) then
  begin
    if not CopyFile(Database, Backup, True) then
      Result := 'Could not back up your database to ' + Backup + '. Nothing was changed. '
        + 'Free some disk space or check the folder, then run the installer again.';
  end;
end;
