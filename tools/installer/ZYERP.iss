#ifndef MyAppVersion
  #define MyAppVersion "1.3.12"
#endif
#ifndef StageDir
  #define StageDir "..\..\dist\installer_build\app"
#endif
#ifndef OutputDir
  #define OutputDir "..\..\dist\installer"
#endif
#ifndef IconFile
  #define IconFile "ZYERP.ico"
#endif
#ifndef LanguageFile
  #define LanguageFile "ChineseSimplified.isl"
#endif
#ifndef SignThumbprint
  #define SignThumbprint ""
#endif

[Setup]
AppId={{7B2F4E2A-9D3C-4C6E-9A1B-3E5F6A7B8C9D}
AppName=志盈米业 ERP
AppVersion={#MyAppVersion}
AppVerName=志盈米业 ERP {#MyAppVersion}
AppPublisher=光辉龙鑫电脑
AppPublisherURL=http://192.168.5.120:8000/login
DefaultDirName={localappdata}\Programs\ZYERP
DefaultGroupName=志盈米业 ERP
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=6.1sp1
OutputDir={#OutputDir}
OutputBaseFilename=ZYERP_Setup_{#MyAppVersion}
SetupIconFile={#IconFile}
UninstallDisplayIcon={app}\ZYERP.ico
UninstallDisplayName=志盈米业 ERP {#MyAppVersion}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes
RestartApplications=no
SetupLogging=yes
#ifdef SignedBuild
SignTool=zyerp
SignedUninstaller=yes
#endif
UsePreviousAppDir=yes
UsePreviousTasks=yes
VersionInfoVersion={#MyAppVersion}.0
VersionInfoCompany=光辉龙鑫电脑
VersionInfoDescription=志盈米业进销存 ERP 安装程序
VersionInfoProductName=志盈米业 ERP
VersionInfoProductVersion={#MyAppVersion}
VersionInfoProductTextVersion={#MyAppVersion}

[Languages]
Name: "chinesesimplified"; MessagesFile: "{#LanguageFile}"

[Tasks]
Name: "desktopicon"; Description: "创建桌面快捷方式"; GroupDescription: "附加任务："; Flags: checkedonce

[Files]
Source: "validate_cert.ps1"; Flags: dontcopy noencryption
Source: "{#StageDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "{#IconFile}"; DestDir: "{app}"; DestName: "ZYERP.ico"; Flags: ignoreversion

[Icons]
Name: "{group}\志盈米业 ERP"; Filename: "{app}\ZYERP.exe"; WorkingDir: "{app}"; IconFilename: "{app}\ZYERP.ico"; AppUserModelID: "GuangHuiLongXin.ZYERP.Desktop"
Name: "{group}\卸载志盈米业 ERP"; Filename: "{uninstallexe}"
Name: "{autodesktop}\志盈米业 ERP"; Filename: "{app}\ZYERP.exe"; WorkingDir: "{app}"; IconFilename: "{app}\ZYERP.ico"; AppUserModelID: "GuangHuiLongXin.ZYERP.Desktop"; Tasks: desktopicon

[Run]
Filename: "{app}\ZYERP.exe"; WorkingDir: "{app}"; Description: "立即启动志盈米业 ERP"; Flags: nowait postinstall skipifsilent

[Code]
function CertificateIsValid(Thumb: String): Boolean;
var
  PowerShell, ScriptFile: String;
  ResultCode: Integer;
begin
  Result := False;
  try
    ExtractTemporaryFile('validate_cert.ps1');
  except
    Exit;
  end;
  PowerShell := ExpandConstant('{sys}\WindowsPowerShell\v1.0\powershell.exe');
  ScriptFile := ExpandConstant('{tmp}\validate_cert.ps1');
  if not FileExists(PowerShell) then
    Exit;
  if not Exec(PowerShell, '-NoProfile -NonInteractive -ExecutionPolicy Bypass -File "' + ScriptFile + '" -Thumbprint ' + Thumb, '', SW_HIDE, ewWaitUntilTerminated, ResultCode) then
    Exit;
  Result := (ResultCode = 0);
end;

function InitializeSetup(): Boolean;
var
  Thumb: String;
begin
  Result := True;
  Thumb := '{#SignThumbprint}';
  if Thumb <> '' then
  begin
    if not CertificateIsValid(Thumb) then
    begin
      SuppressibleMsgBox('没有安装证书', mbError, MB_OK, IDOK);
      Result := False;
    end;
  end;
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  PidFile, TmpFile, PidStr, OutStr: String;
  PidText, OutText: AnsiString;
  Pid, ResultCode: Integer;
begin
  Result := '';
  PidFile := ExpandConstant('{app}\data\server.pid');
  if not FileExists(PidFile) then
    Exit;
  if not LoadStringFromFile(PidFile, PidText) then
    Exit;
  PidStr := Trim(PidText);
  Pid := StrToIntDef(PidStr, 0);
  if Pid <= 0 then
    Exit;
  TmpFile := ExpandConstant('{tmp}\zyerp_old_process.txt');
  Exec('cmd.exe', '/C tasklist /FI "PID eq ' + IntToStr(Pid) + '" /FO CSV /NH > "' + TmpFile + '"', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
  if FileExists(TmpFile) then
  begin
    if LoadStringFromFile(TmpFile, OutText) then
    begin
      OutStr := LowerCase(OutText);
      if (Pos('pythonw.exe', OutStr) > 0) or (Pos('python.exe', OutStr) > 0) then
      begin
        Exec('taskkill.exe', '/PID ' + IntToStr(Pid) + ' /T /F', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
        Sleep(1200);
      end;
    end;
    DeleteFile(TmpFile);
  end;
end;