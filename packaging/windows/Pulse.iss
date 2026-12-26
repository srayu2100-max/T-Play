; Windows installer for Pulse (Inno Setup 6). Built by .github/workflows/build.yml:
;   iscc /DMyAppVersion=0.3.1 packaging\windows\Pulse.iss
; Paths are relative to this file. Expects the app in dist\Pulse and the icon in build\icon.ico.
; AppId stays the same as before the app was renamed (it was called T-Play): it is how this setup finds and updates
; a copy installed earlier (same uninstall entry, same folder through UsePreviousAppDir).

#ifndef MyAppVersion
  #define MyAppVersion "0.0.0"
#endif

[Setup]
AppId={{8C5E2F4A-6B1D-4C3E-9A7F-2D4B6E8F1A3C}
AppName=Pulse
AppVersion={#MyAppVersion}
AppVerName=Pulse {#MyAppVersion}
AppPublisher=Max (Aitthiphol Kamolsatian)
DefaultDirName={autopf}\Pulse
DefaultGroupName=Pulse
DisableProgramGroupPage=yes
; Installs for the current user without needing an administrator; the first page offers "all users" too.
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
OutputDir=..\..\installer
OutputBaseFilename=Pulse-Windows-Setup
SetupIconFile=..\..\build\icon.ico
UninstallDisplayIcon={app}\Pulse.exe
UninstallDisplayName=Pulse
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

[InstallDelete]
; The old Start menu shortcut is replaced by Pulse's. T-Play.exe is NOT deleted (see the [Files] line below), and
; neither is a desktop shortcut called T-Play: it still works, and a silent update must not remove it without
; making a new one. Settings are in the user's own T-Play or Pulse folder, not here.
Type: files; Name: "{autoprograms}\T-Play.lnk"

[Files]
Source: "..\..\dist\Pulse\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
; A copy installed before the rename is started as T-Play.exe by Startup-folder shortcuts, taskbar pins, scheduled
; tasks and the login entries of other Windows accounts. So where T-Play.exe was installed, the new program is
; also installed under that name, over the old one (it is replaced, never deleted first). Uninstalling removes it.
Source: "..\..\dist\Pulse\Pulse.exe"; DestDir: "{app}"; DestName: "T-Play.exe"; Flags: ignoreversion; Check: HadTPlay

[Icons]
Name: "{autoprograms}\Pulse"; Filename: "{app}\Pulse.exe"
Name: "{autodesktop}\Pulse"; Filename: "{app}\Pulse.exe"; Tasks: desktopicon

[Registry]
; Not written by the installer. Uninstalling removes Pulse's "open when I log in" entry if the app set one.
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueName: "Pulse"; ValueType: none; Flags: uninsdeletevalue dontcreatekey
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueName: "T-Play"; ValueType: none; Flags: uninsdeletevalue dontcreatekey

[Run]
Filename: "{app}\Pulse.exe"; Description: "{cm:LaunchProgram,Pulse}"; Flags: nowait postinstall skipifsilent
; After an automatic update (silent, /RELAUNCH=1), start Pulse again and resume the music.
Filename: "{app}\Pulse.exe"; Parameters: "--autoplay"; Flags: nowait runasoriginaluser; Check: ShouldRelaunch

[Code]
const
  UninstallKey = 'Software\Microsoft\Windows\CurrentVersion\Uninstall\{8C5E2F4A-6B1D-4C3E-9A7F-2D4B6E8F1A3C}_is1';

// The Pulse version already on this computer, or '' (installed for this user or for all users).
function InstalledVersion: String;
begin
  Result := '';
  if not RegQueryStringValue(HKCU, UninstallKey, 'DisplayVersion', Result) then
    if not RegQueryStringValue(HKLM, UninstallKey, 'DisplayVersion', Result) then
      Result := '';
end;

// When Pulse is already installed, ask to update it (owner, 8 Dec 2026: "if the app already install asking
// for the update"). Settings, playlists, schedule and recordings are kept: they are not in the program folder.
function InitializeSetup: Boolean;
var
  Installed, Question: String;
begin
  Result := True;
  if WizardSilent then
    exit;                                  // automatic updates from Pulse itself ask nothing
  Installed := InstalledVersion;
  if Installed = '' then
    exit;
  if Installed = '{#MyAppVersion}' then
    Question := 'Pulse {#MyAppVersion} is already installed on this computer.' + #13#10#13#10 +
                'Install it again (repair)? Your settings, music and schedule are kept.'
  else
    Question := 'Pulse ' + Installed + ' is installed on this computer.' + #13#10#13#10 +
                'Update it to Pulse {#MyAppVersion}? Pulse closes for a moment and starts again; ' +
                'your settings, music and schedule are kept.';
  Result := MsgBox(Question, mbConfirmation, MB_YESNO) = IDYES;
end;

// Uninstalling: the "open when I log in" entries of the zones ("Pulse (Lobby)", or "T-Play (Lobby)" made before
// the rename, ...) go too; they would point at a program that is no longer there and fail at every login. (An all-users uninstall run as an administrator
// clears that administrator's HKCU, not another user's: those entries stay.) ("Pulse" itself is removed by [Registry] above.)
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
      if (Pos('Pulse (', Names[I]) = 1) or (Pos('T-Play (', Names[I]) = 1) then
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
procedure DeleteExeCopies(Folder, Pattern: String);
var
  Find: TFindRec;
begin
  if FindFirst(Folder + '\' + Pattern, Find) then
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

procedure RemoveBrokenStartupCopies(Folder: String);
begin
  if DirExists(Folder + '\_internal') then
    exit;
  // Only the old T-Play names. A lone Pulse.exe is left to the app, which asks first and moves it (it cannot be
  // told here from another company's "Pulse..." program).
  DeleteExeCopies(Folder, 'T-Play*.exe');
end;

// A copy of one settings.json in its backups folder, named as Pulse names its own backups.
procedure BackUpSettings(Folder: String);
begin
  if not FileExists(Folder + '\settings.json') then
    exit;
  ForceDirectories(Folder + '\backups');
  FileCopy(Folder + '\settings.json', Folder + '\backups\settings-' +
           GetDateTimeString('yyyymmdd-hhnnss', #0, #0) + '-before-update.json', False);
end;

// A settings folder and the folders of its zones: a copy of each settings.json.
procedure BackUpFolderAndZones(Base: String);
var
  Find: TFindRec;
begin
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

// True when the login command Value starts with Exe (quoted or not, any letter case); Rest is what follows it.
function CommandStartsWith(Value, Exe: String; var Rest: String): Boolean;
var
  Low, LowExe: String;
begin
  Result := False;
  Low := Lowercase(Value);
  LowExe := Lowercase(Exe);
  if Pos('"' + LowExe + '"', Low) = 1 then
  begin
    Rest := Copy(Value, Length(Exe) + 3, Length(Value));
    Result := True;
  end
  else if (Pos(LowExe, Low) = 1) and ((Length(Value) = Length(Exe)) or (Copy(Value, Length(Exe) + 1, 1) = ' ')) then
  begin
    Rest := Copy(Value, Length(Exe) + 1, Length(Value));
    Result := True;
  end;
end;

// "Open when I log in" entries made before the rename are called "T-Play" or "T-Play (Lobby)". Those that start
// THIS installation's T-Play.exe are written again under the Pulse name with Pulse.exe, and the old one is removed.
// Entries for any other copy (a portable folder, another drive) are not touched, and an entry that is already
// called Pulse is never overwritten (the old one then keeps working through T-Play.exe, and the app tidies it).
procedure MoveLoginEntries;
var
  Names: TArrayOfString;
  I: Integer;
  RunKey, Value, NewName, OldExe, NewExe, Rest: String;
begin
  RunKey := 'Software\Microsoft\Windows\CurrentVersion\Run';
  OldExe := ExpandConstant('{app}\T-Play.exe');
  NewExe := ExpandConstant('{app}\Pulse.exe');
  if not RegGetValueNames(HKCU, RunKey, Names) then
    exit;
  for I := 0 to GetArrayLength(Names) - 1 do
    if (Names[I] = 'T-Play') or (Pos('T-Play (', Names[I]) = 1) then
    begin
      NewName := 'Pulse' + Copy(Names[I], Length('T-Play') + 1, Length(Names[I]));
      if RegValueExists(HKCU, RunKey, NewName) then
        continue;
      if RegQueryStringValue(HKCU, RunKey, Names[I], Value) and CommandStartsWith(Value, OldExe, Rest) then
      begin
        if Pos('"', Value) = 1 then
          Value := '"' + NewExe + '"' + Rest
        else
          Value := NewExe + Rest;
        RegWriteStringValue(HKCU, RunKey, NewName, Value);
        RegDeleteValue(HKCU, RunKey, Names[I]);
      end;
    end;
end;

var
  TPlayExeKnown, TPlayExeWas: Boolean;

// Whether this installation has a T-Play.exe (from before the rename). Answered once, before any file is copied.
function HadTPlay: Boolean;
begin
  if not TPlayExeKnown then
  begin
    try
      TPlayExeWas := FileExists(ExpandConstant('{app}\T-Play.exe'));
      TPlayExeKnown := True;
    except
      TPlayExeWas := False;
    end;
  end;
  Result := TPlayExeWas;
end;

// Before any program file is replaced: a copy of the settings of the main window and of every zone, so an
// update can always be undone in Pulse > Settings > Backups. The settings are in the T-Play folder on a computer
// installed before the rename, in the Pulse folder on a new one: whichever exists is backed up.
procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep = ssPostInstall then
  begin
    MoveLoginEntries;
    exit;
  end;
  if CurStep <> ssInstall then
    exit;
  HadTPlay;
  RemoveBrokenStartupCopies(ExpandConstant('{userstartup}'));
  RemoveBrokenStartupCopies(ExpandConstant('{autostartup}'));
  BackUpFolderAndZones(ExpandConstant('{userappdata}\T-Play'));
  BackUpFolderAndZones(ExpandConstant('{userappdata}\Pulse'));
end;
