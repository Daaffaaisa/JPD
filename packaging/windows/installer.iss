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

[Files]
Source: "{#StageDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\Just Press Download"; Filename: "{app}\JustPressDownload.exe"; IconFilename: "{app}\icon.ico"
Name: "{autodesktop}\Just Press Download"; Filename: "{app}\JustPressDownload.exe"; IconFilename: "{app}\icon.ico"; Check: ShouldCreateDesktopIcon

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
  LangPage: TWizardPage;
  LangRadioId: TNewRadioButton;
  LangRadioEn: TNewRadioButton;

  DlDirPage: TInputDirWizardPage;

  BrowserPage: TWizardPage;
  BrowserChecks: array[0..5] of TNewCheckBox;
  BrowserKeys: array[0..5] of String;
  BrowserLabels: array[0..5] of String;

  BehaviorPage: TWizardPage;
  BehaviorCloseToTray: TNewCheckBox;
  BehaviorConfirmDelete: TNewCheckBox;
  BehaviorAutostart: TNewCheckBox;
  BehaviorStartMinimized: TNewCheckBox;
  BehaviorRegisterProtocol: TNewCheckBox;
  BehaviorDesktopIcon: TNewCheckBox;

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

function CreatePageSubCaption(Page: TWizardPage; const Text: String): TNewStaticText;
begin
  Result := TNewStaticText.Create(Page);
  Result.Parent := Page.Surface;
  Result.Left := 0;
  Result.Top := 0;
  Result.Width := Page.SurfaceWidth;
  Result.AutoSize := False;
  Result.WordWrap := True;
  Result.Caption := Text;
  Result.Height := ScaleY(36);
end;

function CreateNativeRadio(Page: TWizardPage; const Caption: String; TopPos: Integer; Checked: Boolean): TNewRadioButton;
begin
  Result := TNewRadioButton.Create(Page);
  Result.Parent := Page.Surface;
  Result.Left := ScaleX(4);
  Result.Top := TopPos;
  Result.Width := Page.SurfaceWidth - ScaleX(8);
  Result.Height := ScaleY(22);
  Result.Caption := Caption;
  Result.Checked := Checked;
end;

function CreateNativeCheck(Page: TWizardPage; const Caption: String; TopPos: Integer; Checked: Boolean): TNewCheckBox;
begin
  Result := TNewCheckBox.Create(Page);
  Result.Parent := Page.Surface;
  Result.Left := ScaleX(4);
  Result.Top := TopPos;
  Result.Width := Page.SurfaceWidth - ScaleX(8);
  Result.Height := ScaleY(22);
  Result.Caption := Caption;
  Result.Checked := Checked;
end;

procedure InitializeWizard();
var
  I, RowTop, RowStep: Integer;
  BrowserDefaults: array[0..5] of Boolean;
begin
  RowStep := ScaleY(26);

  { 1. App Language selection (native Win32 radio buttons - DPI-safe) }
  LangPage := CreateCustomPage(
    wpSelectDir,
    'App Language / Bahasa Aplikasi',
    'Choose the display language for Just Press Download.'
  );
  CreatePageSubCaption(LangPage, 'You can change this anytime later in Settings -> General.');
  RowTop := ScaleY(44);
  LangRadioId := CreateNativeRadio(LangPage, 'Bahasa Indonesia', RowTop, True);
  LangRadioEn := CreateNativeRadio(LangPage, 'English', RowTop + RowStep, False);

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

  { 3. Browser Integration (native Win32 checkboxes - DPI-safe) }
  BrowserPage := CreateCustomPage(
    DlDirPage.ID,
    'Browser Integration',
    'Select which browsers should connect to Just Press Download.'
  );
  CreatePageSubCaption(
    BrowserPage,
    'Registers per-user Native Messaging Hosts (no admin rights needed). You can toggle these anytime in Settings.'
  );

  BrowserKeys[0] := 'chrome';
  BrowserKeys[1] := 'edge';
  BrowserKeys[2] := 'brave';
  BrowserKeys[3] := 'firefox';
  BrowserKeys[4] := 'opera';
  BrowserKeys[5] := 'other_chromium';

  BrowserLabels[0] := 'Google Chrome';
  BrowserLabels[1] := 'Microsoft Edge';
  BrowserLabels[2] := 'Brave Browser';
  BrowserLabels[3] := 'Mozilla Firefox';
  BrowserLabels[4] := 'Opera Browser';
  BrowserLabels[5] := 'Other Chromium browsers (Vivaldi, Arc, etc.)';

  BrowserDefaults[0] := True;
  BrowserDefaults[1] := True;
  BrowserDefaults[2] := True;
  BrowserDefaults[3] := True;
  BrowserDefaults[4] := False;
  BrowserDefaults[5] := True;

  RowTop := ScaleY(44);
  for I := 0 to 5 do
    BrowserChecks[I] := CreateNativeCheck(BrowserPage, BrowserLabels[I], RowTop + (I * RowStep), BrowserDefaults[I]);

  { 4. Startup & Initial App Behavior (native Win32 checkboxes - DPI-safe) }
  BehaviorPage := CreateCustomPage(
    BrowserPage.ID,
    'Startup & Behavior',
    'Configure initial desktop behavior for Just Press Download.'
  );
  CreatePageSubCaption(
    BehaviorPage,
    'All options below can be changed anytime inside Settings -> General.'
  );

  RowTop := ScaleY(44);
  BehaviorCloseToTray := CreateNativeCheck(
    BehaviorPage, 'Minimize to system tray when closing the window', RowTop, True
  );
  BehaviorConfirmDelete := CreateNativeCheck(
    BehaviorPage, 'Ask for confirmation before removing downloads', RowTop + RowStep, True
  );
  BehaviorAutostart := CreateNativeCheck(
    BehaviorPage, 'Start Just Press Download automatically when Windows starts', RowTop + (RowStep * 2), False
  );
  BehaviorStartMinimized := CreateNativeCheck(
    BehaviorPage, 'Start minimized in system tray', RowTop + (RowStep * 3), False
  );
  BehaviorRegisterProtocol := CreateNativeCheck(
    BehaviorPage, 'Register justpressdownload:// protocol handler', RowTop + (RowStep * 4), True
  );
  BehaviorDesktopIcon := CreateNativeCheck(
    BehaviorPage, 'Create a desktop shortcut', RowTop + (RowStep * 5), True
  );
end;

function ShouldCreateDesktopIcon(): Boolean;
begin
  Result := BehaviorDesktopIcon.Checked;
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

function GetSelectedBrowsersSummary(): String;
var
  I: Integer;
begin
  Result := '';
  for I := 0 to 5 do
  begin
    if BrowserChecks[I].Checked then
    begin
      if Result <> '' then
        Result := Result + ', ';
      Result := Result + BrowserLabels[I];
    end;
  end;
  if Result = '' then
    Result := 'None';
end;

function UpdateReadyMemo(Space, NewLine, MemoUserInfoInfo, MemoDirInfo, MemoTypeInfo,
  MemoComponentsInfo, MemoGroupInfo, MemoTasksInfo: String): String;
var
  S, LangLabel: String;
begin
  S := '';
  if MemoDirInfo <> '' then
    S := S + MemoDirInfo + NewLine + NewLine;

  if LangRadioEn.Checked then
    LangLabel := 'English'
  else
    LangLabel := 'Bahasa Indonesia';

  S := S + 'Initial Configuration:' + NewLine;
  S := S + Space + 'App language: ' + LangLabel + NewLine;
  S := S + Space + 'Download folder: ' + RemoveBackslashUnlessRoot(Trim(DlDirPage.Values[0])) + NewLine;
  S := S + Space + 'Browser integration: ' + GetSelectedBrowsersSummary() + NewLine;
  if BehaviorDesktopIcon.Checked then
    S := S + Space + 'Desktop shortcut: Yes' + NewLine
  else
    S := S + Space + 'Desktop shortcut: No' + NewLine;

  Result := S;
end;

function GetInstallerApplyParams(Param: String): String;
var
  LangCode, DlDir, Browsers, AppDir: String;
  I: Integer;
begin
  if LangRadioEn.Checked then
    LangCode := 'en'
  else
    LangCode := 'id';

  DlDir := RemoveBackslashUnlessRoot(Trim(DlDirPage.Values[0]));
  AppDir := RemoveBackslashUnlessRoot(ExpandConstant('{app}'));

  Browsers := '';
  for I := 0 to 5 do
  begin
    if BrowserChecks[I].Checked then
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
    + ' --close-to-tray=' + BoolToFlag(BehaviorCloseToTray.Checked)
    + ' --confirm-delete=' + BoolToFlag(BehaviorConfirmDelete.Checked)
    + ' --autostart=' + BoolToFlag(BehaviorAutostart.Checked)
    + ' --start-minimized=' + BoolToFlag(BehaviorStartMinimized.Checked)
    + ' --register-protocol=' + BoolToFlag(BehaviorRegisterProtocol.Checked);
end;
