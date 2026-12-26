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
; Already installed: no folder or start-menu questions, the same place is used (owner, 8 Dec 2026).
DisableDirPage=auto
DisableReadyPage=yes
UsePreviousAppDir=yes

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
const
  UninstallKey = 'Software\Microsoft\Windows\CurrentVersion\Uninstall\{8C5E2F4A-6B1D-4C3E-9A7F-2D4B6E8F1A3C}_is1';

// The T-Play version already on this computer, or '' (installed for this user or for all users).
function InstalledVersion: String;
begin
  Result := '';
  if not RegQueryStringValue(HKCU, UninstallKey, 'DisplayVersion', Result) then
    if not RegQueryStringValue(HKLM, UninstallKey, 'DisplayVersion', Result) then
      Result := '';
end;

// When T-Play is already installed, ask to update it (owner, 8 Dec 2026: "if the app already install asking
// for the update"). Settings, playlists, schedule and recordings are kept: they are not in the program folder.
function InitializeSetup: Boolean;
var
  Installed, Question: String;
begin
  Result := True;
  if WizardSilent then
    exit;                                  // automatic updates from T-Play itself ask nothing
  Installed := InstalledVersion;
  if Installed = '' then
    exit;
  if Installed = '{#MyAppVersion}' then
    Question := 'T-Play {#MyAppVersion} is already installed on this computer.' + #13#10#13#10 +
                'Install it again (repair)? Your settings, music and schedule are kept.'
  else
    Question := 'T-Play ' + Installed + ' is installed on this computer.' + #13#10#13#10 +
                'Update it to T-Play {#MyAppVersion}? T-Play closes for a moment and starts again; ' +
                'your settings, music and schedule are kept.';
  Result := MsgBox(Question, mbConfirmation, MB_YESNO) = IDYES;
end;

// Uninstalling: the "open when I log in" entries of the zones ("T-Play (Lobby)", ...) go too; they would point at a
// program that is no longer there and fail at every login. (An all-users uninstall run as an administrator
// clears that administrator's HKCU, not another user's: those entries stay.) ("T-Play" itself is removed by [Registry] above.)
procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  Names: TArrayOfString;
  I: Integer;
  RunKey: String;
begin
  if CurUninstallStep <> usUninstall then
    exit;
  RunKey := 'Software\Microsoft\Windows\CurrentVersion\Run';
  if RegGetValueNames(HKCU, RunKey, Names) then
    for I := 0 to GetArrayLength(Names) - 1 do
      if Pos('T-Play (', Names[I]) = 1 then
        RegDeleteValue(HKCU, RunKey, Names[I]);
end;

function ShouldRelaunch: Boolean;
begin
  Result := WizardSilent and (ExpandConstant('{param:RELAUNCH|0}') = '1');
end;

// T-Play*.exe copied on its own into a Startup folder cannot start (it needs the _internal folder beside it:
// "Failed to load Python DLL ...\_internal\python312.dll" at every login). Removed here, but only where there is no
// _internal folder beside the exe (a whole working copy is left alone). Shortcuts (.lnk) are not touched.
// {autostartup} is the all-users Startup folder for an all-users install and the user's own for a per-user install.
procedure RemoveBrokenStartupCopies(Folder: String);
var
  Find: TFindRec;
begin
  if DirExists(Folder + '\_internal') then
    exit;
  if FindFirst(Folder + '\T-Play*.exe', Find) then
  begin
    try
      repeat
        if Find.Attributes and FILE_ATTRIBUTE_DIRECTORY = 0 then
          DeleteFile(Folder + '\' + Find.Name);
      until not FindNext(Find);
    finally
      FindClose(Find);
    end;
  end;
end;

// A copy of one settings.json in its backups folder, named as T-Play names its own backups.
procedure BackUpSettings(Folder: String);
begin
  if not FileExists(Folder + '\settings.json') then
    exit;
  ForceDirectories(Folder + '\backups');
  FileCopy(Folder + '\settings.json', Folder + '\backups\settings-' +
           GetDateTimeString('yyyymmdd-hhnnss', #0, #0) + '-before-update.json', False);
end;

// Before any program file is replaced: a copy of the settings of the main window and of every zone, so an
// update can always be undone in T-Play › Settings › Backups.
procedure CurStepChanged(CurStep: TSetupStep);
var
  Base: String;
  Find: TFindRec;
begin
  if CurStep <> ssInstall then
    exit;
  RemoveBrokenStartupCopies(ExpandConstant('{userstartup}'));
  RemoveBrokenStartupCopies(ExpandConstant('{autostartup}'));
  Base := ExpandConstant('{userappdata}\T-Play');
  BackUpSettings(Base);
  if FindFirst(Base + '\zones\*', Find) then
  begin
    try
      repeat
        if (Find.Attributes and FILE_ATTRIBUTE_DIRECTORY <> 0) and (Find.Name <> '.') and (Find.Name <> '..') then
          BackUpSettings(Base + '\zones\' + Find.Name);
      until not FindNext(Find);
    finally
      FindClose(Find);
    end;
  end;
end;
