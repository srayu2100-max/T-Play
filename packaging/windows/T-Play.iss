; Windows installer for T-Play (Inno Setup 6). Built by .github/workflows/build.yml:
;   iscc /DMyAppVersion=0.3.1 packaging\windows\T-Play.iss
; Paths are relative to this file. Expects the app in dist\T-Play and the icon in build\icon.ico.

#ifndef MyAppVersion
  #define MyAppVersion "0.0.0"
#endif

[Setup]
AppId={{8C5E2F4A-6B1D-4C3E-9A7F-2D4B6E8F1A3C}
AppName=T-Play
AppVersion={#MyAppVersion}
AppVerName=T-Play {#MyAppVersion}
AppPublisher=Max (Aitthiphol Kamolsatian)
DefaultDirName={autopf}\T-Play
DefaultGroupName=T-Play
DisableProgramGroupPage=yes
; Installs for the current user without needing an administrator; the first page offers "all users" too.
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
OutputDir=..\..\installer
OutputBaseFilename=T-Play-Windows-Setup
SetupIconFile=..\..\build\icon.ico
UninstallDisplayIcon={app}\T-Play.exe
UninstallDisplayName=T-Play
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
CloseApplications=yes

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Files]
Source: "..\..\dist\T-Play\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\T-Play"; Filename: "{app}\T-Play.exe"
Name: "{autodesktop}\T-Play"; Filename: "{app}\T-Play.exe"; Tasks: desktopicon

[Registry]
; Not written by the installer. Uninstalling removes T-Play's "open when I log in" entry if the app set one.
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueName: "T-Play"; ValueType: none; Flags: uninsdeletevalue dontcreatekey

[Run]
Filename: "{app}\T-Play.exe"; Description: "{cm:LaunchProgram,T-Play}"; Flags: nowait postinstall skipifsilent
; After an automatic update (silent, /RELAUNCH=1), start T-Play again and resume the music.
Filename: "{app}\T-Play.exe"; Parameters: "--autoplay"; Flags: nowait runasoriginaluser; Check: ShouldRelaunch

[Code]
function ShouldRelaunch: Boolean;
begin
  Result := WizardSilent and (ExpandConstant('{param:RELAUNCH|0}') = '1');
end;
