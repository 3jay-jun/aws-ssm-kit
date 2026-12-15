#ifndef PackageDir
  #error PackageDir is required
#endif
#ifndef AppVersion
  #error AppVersion is required
#endif
#ifndef OutputDir
  #error OutputDir is required
#endif
#ifndef OutputName
  #define OutputName "aws-connect-" + AppVersion + "-windows-x64-Setup"
#endif
#define ProductId "9C63A8DF-02D4-4B50-A4F3-63C7E7C31D2D"
[Setup]
AppId={{{#ProductId}}
AppName=AWS-SSM-KIT
AppVersion={#AppVersion}
DefaultDirName={autopf}\AWS-SSM-KIT
DefaultGroupName=AWS-SSM-KIT
DisableDirPage=no
DisableWelcomePage=no
PrivilegesRequired=admin
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir={#OutputDir}
OutputBaseFilename={#OutputName}
Compression=lzma2
SolidCompression=yes
CloseApplications=no
RestartApplications=no
SetupMutex=AWSConnect.Setup,Global\AWSConnect.Setup
UninstallDisplayIcon={app}\aws_connect.exe
SetupIconFile={#PackageDir}\_internal\aws_connect\presentation\gui\assets\logo.ico

[Languages]
Name: "korean"; MessagesFile: "compiler:Languages\Korean.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "바탕화면 바로가기 만들기"; GroupDescription: "바로가기"
Name: "winfspsetup"; Description: "S3 마운트용 WinFsp 설치 (없을 때만 설치)"; GroupDescription: "구성 요소"

[Files]
Source: "{#PackageDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[INI]
Filename: "{app}\INSTALLATION.ini"; Section: "Setup"; Key: "Installed"; String: "1"

[UninstallDelete]
Type: files; Name: "{app}\INSTALLATION.ini"

[Icons]
Name: "{autoprograms}\AWS-SSM-KIT"; Filename: "{app}\aws_connect.exe"; WorkingDir: "{app}"
Name: "{autodesktop}\AWS-SSM-KIT"; Filename: "{app}\aws_connect.exe"; WorkingDir: "{app}"; Tasks: desktopicon

[Code]
const
  SetupVersion = '{#AppVersion}';
  UninstallKey = 'Software\Microsoft\Windows\CurrentVersion\Uninstall\{{#ProductId}}_is1';

var
  RuntimeMessage: String;
  ExistingDir: String;
  ExistingVersion: String;
  SetupAction: String;

function TakeVersionPart(var Value: String; Separator: Char): String;
var
  Separ: Integer;
begin
  Separ := Pos(Separator, Value);
  if Separ = 0 then begin
    Result := Value;
    Value := '';
  end else begin
    Result := Copy(Value, 1, Separ - 1);
    Delete(Value, 1, Separ);
  end;
end;

function CompareSetupVersions(Left, Right: String): Integer;
var
  LeftCore, RightCore, LeftPart, RightPart: String;
  LeftPacked, RightPacked: Int64;
  LeftNumber, RightNumber, BuildSeparator: Integer;
begin
  BuildSeparator := Pos('+', Left);
  if BuildSeparator > 0 then Delete(Left, BuildSeparator, Length(Left));
  BuildSeparator := Pos('+', Right);
  if BuildSeparator > 0 then Delete(Right, BuildSeparator, Length(Right));
  LeftCore := TakeVersionPart(Left, '-');
  RightCore := TakeVersionPart(Right, '-');
  Result := 0;
  if not StrToVersion(LeftCore, LeftPacked) or not StrToVersion(RightCore, RightPacked) then
    Exit;
  Result := ComparePackedVersion(LeftPacked, RightPacked);
  if (Result <> 0) or (Left = Right) then Exit;
  if Left = '' then begin Result := 1; Exit; end;
  if Right = '' then begin Result := -1; Exit; end;
  while (Left <> '') and (Right <> '') do begin
    LeftPart := TakeVersionPart(Left, '.');
    RightPart := TakeVersionPart(Right, '.');
    LeftNumber := StrToIntDef(LeftPart, -1);
    RightNumber := StrToIntDef(RightPart, -1);
    if (LeftNumber >= 0) and (RightNumber >= 0) then
      Result := LeftNumber - RightNumber
    else if LeftNumber >= 0 then
      Result := -1
    else if RightNumber >= 0 then
      Result := 1
    else
      Result := CompareStr(LeftPart, RightPart);
    if Result <> 0 then Exit;
  end;
  if Left <> '' then Result := 1;
  if Right <> '' then Result := -1;
end;

function InitializeSetup(): Boolean;
var
  Order: Integer;
begin
  SetupAction := '설치';
  Result := True;
  if not RegKeyExists(HKLM64, UninstallKey) then Exit;
  if not RegQueryStringValue(HKLM64, UninstallKey, 'InstallLocation', ExistingDir) or
     not RegQueryStringValue(HKLM64, UninstallKey, 'DisplayVersion', ExistingVersion) or
     (Trim(ExistingDir) = '') or (Trim(ExistingVersion) = '') then begin
    SuppressibleMsgBox('기존 설치 경로나 버전을 확인할 수 없습니다.', mbError, MB_OK, IDOK);
    Result := False;
    Exit;
  end;
  ExistingDir := RemoveBackslashUnlessRoot(ExistingDir);
  Order := CompareSetupVersions(SetupVersion, ExistingVersion);
  if Order < 0 then begin
    SuppressibleMsgBox('현재 설치된 ' + ExistingVersion + '보다 이전 버전은 설치할 수 없습니다.',
      mbError, MB_OK, IDOK);
    Result := False;
  end else if Order = 0 then
    SetupAction := '다시 설치'
  else
    SetupAction := '업데이트';
end;

procedure InitializeWizard();
begin
  if ExistingDir = '' then Exit;
  WizardForm.DirEdit.Text := ExistingDir;
  WizardForm.WelcomeLabel1.Caption := 'AWS-SSM-KIT ' + SetupAction;
  WizardForm.WelcomeLabel2.Caption := ExistingVersion + ' → ' + SetupVersion + #13#10 +
    ExistingDir + #13#10#13#10 + '기존 프로필과 설정을 유지합니다.';
end;

function ShouldSkipPage(PageID: Integer): Boolean;
begin
  Result := (ExistingDir <> '') and ((PageID = wpSelectDir) or (PageID = wpSelectTasks));
end;

function AppInUse(): Boolean;
var
  Code: Integer;
  Root: String;
begin
  Root := ExpandConstant('{app}');
  StringChangeEx(Root, '''', '''''', True);
  // Ask Windows which executables are running from the installation directory.
  Code := 0;
  if not Exec(ExpandConstant('{sys}\WindowsPowerShell\v1.0\powershell.exe'),
    '-NoProfile -NonInteractive -Command "' +
    '$env:PSModulePath=Join-Path $PSHOME ''Modules''; $ErrorActionPreference=''Stop''; ' +
    '$root=''' + Root + '''; ' +
    '$p=Get-CimInstance Win32_Process | Where-Object { $_.ExecutablePath -and ' +
    '($_.ExecutablePath.StartsWith($root.TrimEnd(''\'')+''\'',[StringComparison]::OrdinalIgnoreCase)) }; ' +
    'if($p){exit 1}else{exit 0}"', '', SW_HIDE, ewWaitUntilTerminated, Code) then
    Code := 1;
  Result := Code <> 0;
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  Result := '';
  if (ExistingDir <> '') and
     (CompareText(RemoveBackslashUnlessRoot(ExpandConstant('{app}')), ExistingDir) <> 0) then
    Result := '기존 설치 경로에서만 ' + SetupAction + '할 수 있습니다.'
  else if AppInUse() then
    Result := '설치 폴더의 프로그램이 실행 중입니다. 앱에서 완전 종료하고 기존 EC2 터미널을 닫은 뒤 다시 시도하세요.';
end;

function InitializeUninstall(): Boolean;
begin
  Result := not AppInUse();
  if not Result then
    MsgBox('프로그램과 연결이 실행 중입니다. 트레이에서 완전 종료한 뒤 제거하세요.', mbError, MB_OK);
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  Code: Integer;
  Args: String;
begin
  if CurStep = ssPostInstall then begin
    if ExistingDir <> '' then begin
      RuntimeMessage := SetupAction + ' 완료. 기존 프로필과 설정을 유지했습니다.';
      Exit;
    end;
    if not WizardIsTaskSelected('winfspsetup') then begin
      RuntimeMessage := '앱 설치 완료. S3 마운트가 필요하면 앱의 WinFsp 설치 버튼을 사용하세요.';
      Exit;
    end;
    Args := 'runtime winfsp install --output json';
    RuntimeMessage := '앱 설치 완료. S3 마운트의 환경 진단에서 WinFsp 상태를 확인하세요.';
    if Exec(ExpandConstant('{app}\aws_connect_cli.exe'), Args, '', SW_HIDE, ewWaitUntilTerminated, Code) then begin
      if Code = 0 then RuntimeMessage := '앱과 S3 마운트 런타임 준비가 완료되었습니다.'
      else if Code = 3010 then RuntimeMessage := '앱 설치 완료. WinFsp 사용 전 Windows를 재부팅하세요.'
      else RuntimeMessage := '앱 설치 완료 / S3 마운트 구성 필요. 앱의 WinFsp 설치 버튼으로 재시도하세요.';
    end;
  end;
end;

procedure CurPageChanged(CurPageID: Integer);
begin
  if (CurPageID = wpReady) and (ExistingDir <> '') then
    WizardForm.NextButton.Caption := SetupAction;
  if CurPageID = wpFinished then WizardForm.FinishedLabel.Caption := RuntimeMessage;
end;
