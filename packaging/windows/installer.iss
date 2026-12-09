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
CloseApplications=force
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
Filename: "{app}\JustPressDownloadHost.exe"; Parameters: "{code:GetInstallerApplyParams}"; Flags: runhidden waituntilterminated; StatusMsg: "Applying initial settings and registering browser integration..."; Check: ShouldRunInitialApply
Filename: "{app}\JustPressDownload.exe"; Description: "{cm:LaunchProgram,Just Press Download}"; Flags: nowait postinstall skipifsilent
Filename: "{app}\JustPressDownload.exe"; Flags: nowait postinstall; Check: IsAutoUpdate

[UninstallRun]
Filename: "{app}\JustPressDownloadHost.exe"; Parameters: "{code:GetInstallerUninstallParams}"; Flags: runhidden waituntilterminated; RunOnceId: "JPDUnregisterHost"

[UninstallDelete]
Type: filesandordirs; Name: "{app}\bin"
Type: filesandordirs; Name: "{app}\manifests"
Type: filesandordirs; Name: "{app}\_internal"
Type: filesandordirs; Name: "{app}\extensions"
Type: filesandordirs; Name: "{app}\docs"
Type: files; Name: "{app}\*.log"
Type: dirifempty; Name: "{app}"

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
  LaunchCheck: TNewCheckBox;

  UninstallRemoveUserData: Boolean;
  UninstallWasVerySilent: Boolean;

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

procedure LaunchCheckOnClick(Sender: TObject);
begin
  if WizardForm.RunList.Items.Count > 0 then
    WizardForm.RunList.Checked[0] := LaunchCheck.Checked;
end;

procedure CurPageChanged(CurPageID: Integer);
begin
  { Replace Inno Setup's owner-drawn RunList (TNewCheckListBox) on wpFinished with a
    DPI-safe native Win32 TNewCheckBox so "Launch Just Press Download" never clips. }
  if (CurPageID = wpFinished) and (WizardForm.RunList.Items.Count > 0) then
  begin
    WizardForm.RunList.Visible := False;
    if LaunchCheck = nil then
    begin
      LaunchCheck := TNewCheckBox.Create(WizardForm);
      LaunchCheck.Parent := WizardForm.FinishedPage;
      LaunchCheck.Color := clWindow;
      LaunchCheck.Left := WizardForm.RunList.Left + ScaleX(4);
      LaunchCheck.Top := WizardForm.RunList.Top;
      LaunchCheck.Width := WizardForm.RunList.Width - ScaleX(8);
      LaunchCheck.Height := ScaleY(24);
      LaunchCheck.Caption := WizardForm.RunList.ItemCaption[0];
      LaunchCheck.Checked := WizardForm.RunList.Checked[0];
      LaunchCheck.OnClick := @LaunchCheckOnClick;
    end;
    LaunchCheck.Visible := True;
  end;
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

procedure CurStepChanged(CurStep: TSetupStep);
var
  UninsKey, UninsCmd: String;
begin
  { Append /SILENT to Windows Installed Apps UninstallString so clicking Uninstall
    opens our custom Uninstaller Options window directly without Inno Setup's
    duplicate legacy Yes/No confirmation prompt (while keeping the progress bar). }
  if CurStep = ssPostInstall then
  begin
    UninsKey := 'Software\Microsoft\Windows\CurrentVersion\Uninstall\{8F4C7B2E-9D1A-4E63-B5C8-2F1E6A9D4C0B}_is1';
    if RegQueryStringValue(HKEY_AUTO, UninsKey, 'UninstallString', UninsCmd) then
    begin
      if Pos('/SILENT', Uppercase(UninsCmd)) = 0 then
        RegWriteStringValue(HKEY_AUTO, UninsKey, 'UninstallString', UninsCmd + ' /SILENT');
    end;
  end;
end;

function HasCmdLineSwitch(const SwitchName: String): Boolean;
var
  I: Integer;
begin
  Result := False;
  for I := 1 to ParamCount do
  begin
    if CompareText(ParamStr(I), SwitchName) = 0 then
    begin
      Result := True;
      Exit;
    end;
  end;
end;

function IsAutoUpdate(): Boolean;
begin
  Result := HasCmdLineSwitch('/AUTOUPDATE');
end;

function ShouldRunInitialApply(): Boolean;
begin
  Result := not IsAutoUpdate();
end;

function ShowCustomUninstallDialog(var RemoveUserData: Boolean): Boolean;
var
  Form: TSetupForm;
  HeaderPanel: TPanel;
  TitleLabel, SubTitleLabel: TNewStaticText;
  HeaderBevel, FooterBevel: TBevel;
  RadioAppOnly, RadioCleanAll: TNewRadioButton;
  DescAppOnly, DescCleanAll, NoteLabel: TNewStaticText;
  UninstallBtn, CancelBtn: TNewButton;
begin
  Result := False;
  RemoveUserData := False;

  { Match WizardForm's exact unscaled base size (497x360) with KeepSizeX/Y=False;
    Inno Setup 6.6+ CreateCustomForm applies DPI + WizardSizePercent scaling automatically. }
  Form := CreateCustomForm(497, 360, False, False);
  try
    Form.Caption := 'Uninstall Just Press Download {#AppVersion}';
    Form.BorderStyle := bsDialog;
    Form.Position := poScreenCenter;

    { Top white header band (matches Setup wizard modern style) }
    HeaderPanel := TPanel.Create(Form);
    HeaderPanel.Parent := Form;
    HeaderPanel.Left := 0;
    HeaderPanel.Top := 0;
    HeaderPanel.Width := Form.ClientWidth;
    HeaderPanel.Height := ScaleY(66);
    HeaderPanel.BevelOuter := bvNone;
    HeaderPanel.ParentBackground := False;
    HeaderPanel.Color := clWindow;

    TitleLabel := TNewStaticText.Create(Form);
    TitleLabel.Parent := HeaderPanel;
    TitleLabel.Left := ScaleX(24);
    TitleLabel.Top := ScaleY(12);
    TitleLabel.Width := Form.ClientWidth - ScaleX(48);
    TitleLabel.Color := clWindow;
    TitleLabel.Font.Style := [fsBold];
    TitleLabel.Font.Size := 10;
    TitleLabel.Caption := 'Uninstall Just Press Download';

    SubTitleLabel := TNewStaticText.Create(Form);
    SubTitleLabel.Parent := HeaderPanel;
    SubTitleLabel.Left := ScaleX(24);
    SubTitleLabel.Top := ScaleY(34);
    SubTitleLabel.Width := Form.ClientWidth - ScaleX(48);
    SubTitleLabel.Color := clWindow;
    SubTitleLabel.Caption := 'Choose how you want to remove Just Press Download from your computer.';

    HeaderBevel := TBevel.Create(Form);
    HeaderBevel.Parent := Form;
    HeaderBevel.Left := 0;
    HeaderBevel.Top := HeaderPanel.Height;
    HeaderBevel.Width := Form.ClientWidth;
    HeaderBevel.Height := ScaleY(2);
    HeaderBevel.Shape := bsTopLine;

    { Option 1: App only (default safe option) }
    RadioAppOnly := TNewRadioButton.Create(Form);
    RadioAppOnly.Parent := Form;
    RadioAppOnly.Left := ScaleX(28);
    RadioAppOnly.Top := ScaleY(92);
    RadioAppOnly.Width := Form.ClientWidth - ScaleX(56);
    RadioAppOnly.Height := ScaleY(24);
    RadioAppOnly.Font.Style := [fsBold];
    RadioAppOnly.Caption := 'Uninstall app only (Keep settings && download history)';
    RadioAppOnly.Checked := True;

    DescAppOnly := TNewStaticText.Create(Form);
    DescAppOnly.Parent := Form;
    DescAppOnly.Left := ScaleX(48);
    DescAppOnly.Top := ScaleY(118);
    DescAppOnly.Width := Form.ClientWidth - ScaleX(76);
    DescAppOnly.AutoSize := False;
    DescAppOnly.WordWrap := True;
    DescAppOnly.Height := ScaleY(44);
    DescAppOnly.Caption := 'Removes program files, shortcuts, and browser registrations. Keeps your settings and download list in case you reinstall later.';

    { Option 2: Complete clean uninstall }
    RadioCleanAll := TNewRadioButton.Create(Form);
    RadioCleanAll.Parent := Form;
    RadioCleanAll.Left := ScaleX(28);
    RadioCleanAll.Top := ScaleY(176);
    RadioCleanAll.Width := Form.ClientWidth - ScaleX(56);
    RadioCleanAll.Height := ScaleY(24);
    RadioCleanAll.Font.Style := [fsBold];
    RadioCleanAll.Caption := 'Complete uninstall (Remove app, settings, and all app data)';
    RadioCleanAll.Checked := False;

    DescCleanAll := TNewStaticText.Create(Form);
    DescCleanAll.Parent := Form;
    DescCleanAll.Left := ScaleX(48);
    DescCleanAll.Top := ScaleY(202);
    DescCleanAll.Width := Form.ClientWidth - ScaleX(76);
    DescCleanAll.AutoSize := False;
    DescCleanAll.WordWrap := True;
    DescCleanAll.Height := ScaleY(56);
    DescCleanAll.Caption := 'Cleanly removes everything: program files, shortcuts, browser Native Messaging Hosts, protocol handler, startup entry, plus all settings, history, and %LOCALAPPDATA%\JustPressDownload.';

    { Reassurance note }
    NoteLabel := TNewStaticText.Create(Form);
    NoteLabel.Parent := Form;
    NoteLabel.Left := ScaleX(28);
    NoteLabel.Top := ScaleY(274);
    NoteLabel.Width := Form.ClientWidth - ScaleX(56);
    NoteLabel.AutoSize := False;
    NoteLabel.WordWrap := True;
    NoteLabel.Height := ScaleY(40);
    NoteLabel.Caption := 'Note: Your downloaded files (videos, documents, archives, etc.) in your Downloads folder will NOT be deleted.';

    FooterBevel := TBevel.Create(Form);
    FooterBevel.Parent := Form;
    FooterBevel.Left := 0;
    FooterBevel.Top := Form.ClientHeight - ScaleY(52);
    FooterBevel.Width := Form.ClientWidth;
    FooterBevel.Height := ScaleY(2);
    FooterBevel.Shape := bsTopLine;

    UninstallBtn := TNewButton.Create(Form);
    UninstallBtn.Parent := Form;
    UninstallBtn.Width := ScaleX(96);
    UninstallBtn.Height := ScaleY(26);
    UninstallBtn.Left := Form.ClientWidth - ScaleX(212);
    UninstallBtn.Top := Form.ClientHeight - ScaleY(38);
    UninstallBtn.Caption := '&Uninstall';
    UninstallBtn.ModalResult := mrOk;
    UninstallBtn.Default := True;

    CancelBtn := TNewButton.Create(Form);
    CancelBtn.Parent := Form;
    CancelBtn.Width := ScaleX(96);
    CancelBtn.Height := ScaleY(26);
    CancelBtn.Left := Form.ClientWidth - ScaleX(108);
    CancelBtn.Top := Form.ClientHeight - ScaleY(38);
    CancelBtn.Caption := 'Cancel';
    CancelBtn.ModalResult := mrCancel;
    CancelBtn.Cancel := True;

    if Form.ShowModal() = mrOk then
    begin
      RemoveUserData := RadioCleanAll.Checked;
      Result := True;
    end;
  finally
    Form.Free();
  end;
end;

function InitializeUninstall(): Boolean;
begin
  UninstallRemoveUserData := False;
  UninstallWasVerySilent := HasCmdLineSwitch('/VERYSILENT');
  if UninstallWasVerySilent then
  begin
    UninstallRemoveUserData := HasCmdLineSwitch('/REMOVEUSERDATA');
    Result := True;
    Exit;
  end;
  Result := ShowCustomUninstallDialog(UninstallRemoveUserData);
end;

function GetInstallerUninstallParams(Param: String): String;
begin
  Result := '--installer-uninstall'
    + ' --install-dir="' + RemoveBackslashUnlessRoot(ExpandConstant('{app}')) + '"'
    + ' --remove-user-data=' + BoolToFlag(UninstallRemoveUserData);
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  DataDir, AppDir: String;
begin
  if CurUninstallStep = usPostUninstall then
  begin
    AppDir := RemoveBackslashUnlessRoot(ExpandConstant('{app}'));
    if DirExists(AppDir) then
    begin
      if DirExists(AppDir + '\bin') then
        DelTree(AppDir + '\bin', True, True, True);
      if DirExists(AppDir + '\manifests') then
        DelTree(AppDir + '\manifests', True, True, True);
      if DirExists(AppDir + '\_internal') then
        DelTree(AppDir + '\_internal', True, True, True);
      if DirExists(AppDir + '\extensions') then
        DelTree(AppDir + '\extensions', True, True, True);
      if DirExists(AppDir + '\docs') then
        DelTree(AppDir + '\docs', True, True, True);
      RemoveDir(AppDir);
    end;
    if UninstallRemoveUserData then
    begin
      DataDir := ExpandConstant('{localappdata}\JustPressDownload');
      if DirExists(DataDir) then
        DelTree(DataDir, True, True, True);
    end;
    if not UninstallWasVerySilent then
    begin
      if UninstallRemoveUserData then
        MsgBox(
          'Just Press Download has been completely uninstalled, including all settings, download history, and app data.' + #13#10#13#10 +
          'Your downloaded files in your Downloads folder were not modified.',
          mbInformation,
          MB_OK
        )
      else
        MsgBox(
          'Just Press Download has been uninstalled.' + #13#10#13#10 +
          'Your settings and download history were kept in %LOCALAPPDATA%\JustPressDownload in case you reinstall later.',
          mbInformation,
          MB_OK
        );
    end;
  end;
end;
