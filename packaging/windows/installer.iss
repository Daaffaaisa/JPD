; Just Press Download (JPD) - Windows Per-User Installer Script (Inno Setup 6)
; Zero Administrator privileges required (`PrivilegesRequired=lowest`).
; Collects initial preferences (language, default download folder, browser integration,
; startup/tray behavior) and delegates atomically to `JustPressDownloadHost.exe --installer-apply`.

#ifndef AppVersion
  #define AppVersion "1.0.0"
#endif

#ifndef StageDir
  #define StageDir "..\..\dist\installer_stage"
#endif

#ifndef OutputDirPath
  #define OutputDirPath "..\..\dist"
#endif

[Setup]
AppId={{8F4C7B2E-9D1A-4E63-B5C8-2F1E6A9D4C0B}
AppName=Just Press Download
AppVersion={#AppVersion}
AppVerName=Just Press Download {#AppVersion}
AppPublisher=Daaffaaisa
AppPublisherURL=https://github.com/Daaffaaisa/JPD
AppSupportURL=https://github.com/Daaffaaisa/JPD/issues
AppUpdatesURL=https://github.com/Daaffaaisa/JPD/releases
DefaultDirName={localappdata}\Programs\JustPressDownload
DefaultGroupName=Just Press Download
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
LicenseFile=..\..\LICENSE
SetupIconFile=..\..\icon.ico
UninstallDisplayIcon={app}\JustPressDownload.exe
UninstallDisplayName=Just Press Download
OutputDir={#OutputDirPath}
OutputBaseFilename=JustPressDownload-Setup-{#AppVersion}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes
CloseApplicationsFilter=JustPressDownload.exe,JustPressDownloadHost.exe
RestartApplications=no

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Files]
Source: "{#StageDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\Just Press Download"; Filename: "{app}\JustPressDownload.exe"; IconFilename: "{app}\icon.ico"
Name: "{autodesktop}\Just Press Download"; Filename: "{app}\JustPressDownload.exe"; IconFilename: "{app}\icon.ico"; Tasks: desktopicon

[Run]
Filename: "{app}\JustPressDownloadHost.exe"; Parameters: "{code:GetInstallerApplyParams}"; Flags: runhidden waituntilterminated; StatusMsg: "Applying initial settings and registering browser integration..."
Filename: "{app}\JustPressDownload.exe"; Description: "{cm:LaunchProgram,Just Press Download}"; Flags: nowait postinstall skipifsilent

[UninstallRun]
Filename: "{app}\JustPressDownloadHost.exe"; Parameters: "--installer-uninstall --install-dir=""{code:GetCleanAppDir}"""; Flags: runhidden waituntilterminated; RunOnceId: "JPDUnregisterHost"

[UninstallDelete]
Type: files; Name: "{app}\manifests\com.justpressdownload.host.json"
Type: files; Name: "{app}\manifests\com.justpressdownload.host.moz.json"
Type: dirifempty; Name: "{app}\manifests"

[Code]
var
  LangPage: TInputOptionWizardPage;
  DlDirPage: TInputDirWizardPage;
  BrowserPage: TInputOptionWizardPage;
  BehaviorPage: TInputOptionWizardPage;

function GetDefaultDownloadsFolder(): String;
var
  UserProf: String;
begin
  UserProf := GetEnv('USERPROFILE');
  if UserProf <> '' then
    Result := AddBackslash(UserProf) + 'Downloads'
  else
    Result := ExpandConstant('{userdocs}');
end;

procedure InitializeWizard();
begin
  { 1. App Language selection }
  LangPage := CreateInputOptionPage(
    wpSelectDir,
    'App Language / Bahasa Aplikasi',
    'Choose the display language for Just Press Download.',
    'You can change this anytime later in Settings -> General.',
    True,
    False
  );
  LangPage.Add('Bahasa Indonesia');
  LangPage.Add('English');
  LangPage.SelectedValueIndex := 0;

  { 2. Default Download Folder }
  DlDirPage := CreateInputDirPage(
    LangPage.ID,
    'Default Download Folder',
    'Where should Just Press Download save your downloaded files?',
    'Category folders (Video, Music, Documents, etc.) will be created on demand inside your chosen location.',
    False,
    'Downloads'
  );
  DlDirPage.Add('Default folder:');
  DlDirPage.Values[0] := GetDefaultDownloadsFolder();

  { 3. Browser Integration }
  BrowserPage := CreateInputOptionPage(
    DlDirPage.ID,
    'Browser Integration',
    'Select which browsers should connect to Just Press Download.',
    'Registers per-user Native Messaging Hosts (no admin rights needed). You can toggle these anytime in Settings.',
    False,
    False
  );
  BrowserPage.Add('Google Chrome');
  BrowserPage.Add('Microsoft Edge');
  BrowserPage.Add('Brave Browser');
  BrowserPage.Add('Mozilla Firefox');
  BrowserPage.Add('Opera Browser');
  BrowserPage.Add('Other Chromium browsers (Vivaldi, Arc, etc.)');
  BrowserPage.Values[0] := True;
  BrowserPage.Values[1] := True;
  BrowserPage.Values[2] := True;
  BrowserPage.Values[3] := True;
  BrowserPage.Values[4] := False;
  BrowserPage.Values[5] := True;

  { 4. Startup & Initial App Behavior }
  BehaviorPage := CreateInputOptionPage(
    BrowserPage.ID,
    'Startup & Behavior',
    'Configure initial desktop behavior for Just Press Download.',
    'All options below can be changed anytime inside Settings -> General.',
    False,
    False
  );
  BehaviorPage.Add('Minimize to system tray when closing the window');
  BehaviorPage.Add('Ask for confirmation before removing downloads');
  BehaviorPage.Add('Start Just Press Download automatically when Windows starts');
  BehaviorPage.Add('Start minimized in system tray');
  BehaviorPage.Add('Register justpressdownload:// protocol handler');
  BehaviorPage.Values[0] := True;
  BehaviorPage.Values[1] := True;
  BehaviorPage.Values[2] := False;
  BehaviorPage.Values[3] := False;
  BehaviorPage.Values[4] := True;
end;

function GetCleanAppDir(Param: String): String;
begin
  Result := RemoveBackslashUnlessRoot(ExpandConstant('{app}'));
end;

function BoolToFlag(Val: Boolean): String;
begin
  if Val then
    Result := '1'
  else
    Result := '0';
end;

function GetInstallerApplyParams(Param: String): String;
var
  LangCode, DlDir, Browsers, AppDir: String;
  BrowserKeys: array[0..5] of String;
  I: Integer;
begin
  if LangPage.SelectedValueIndex = 1 then
    LangCode := 'en'
  else
    LangCode := 'id';

  DlDir := RemoveBackslashUnlessRoot(Trim(DlDirPage.Values[0]));
  AppDir := RemoveBackslashUnlessRoot(ExpandConstant('{app}'));

  BrowserKeys[0] := 'chrome';
  BrowserKeys[1] := 'edge';
  BrowserKeys[2] := 'brave';
  BrowserKeys[3] := 'firefox';
  BrowserKeys[4] := 'opera';
  BrowserKeys[5] := 'other_chromium';

  Browsers := '';
  for I := 0 to 5 do
  begin
    if BrowserPage.Values[I] then
    begin
      if Browsers <> '' then
        Browsers := Browsers + ',';
      Browsers := Browsers + BrowserKeys[I];
    end;
  end;
  if Browsers = '' then
    Browsers := 'none';

  Result := '--installer-apply'
    + ' --install-dir="' + AppDir + '"'
    + ' --lang=' + LangCode
    + ' --download-dir="' + DlDir + '"'
    + ' --browsers=' + Browsers
    + ' --close-to-tray=' + BoolToFlag(BehaviorPage.Values[0])
    + ' --confirm-delete=' + BoolToFlag(BehaviorPage.Values[1])
    + ' --autostart=' + BoolToFlag(BehaviorPage.Values[2])
    + ' --start-minimized=' + BoolToFlag(BehaviorPage.Values[3])
    + ' --register-protocol=' + BoolToFlag(BehaviorPage.Values[4]);
end;
