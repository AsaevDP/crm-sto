; 09.12.2026 (брат): установщик CRM СТО для Windows (маленькая СТО, 1–2 компьютера, без сервера).
; Собирает installer/build.py (он же подставляет версию). Внутри — всё: Python, библиотеки, CRM, служба Windows.
; Программа — C:\Program Files\CRM-STO (при обновлении заменяется), данные — C:\ProgramData\CRM-STO (не трогаются).
#ifndef AppVer
  #define AppVer "1.0.0"
#endif
#ifndef BuildDir
  #define BuildDir "build\CRM-STO"
#endif

[Setup]
AppId={{6E1B7C52-3D0F-4C8A-9B1E-5A1C0C7D2E01}
AppName=CRM СТО
AppVersion={#AppVer}
AppVerName=CRM СТО {#AppVer}
AppPublisher=CRM СТО
DefaultDirName={autopf}\CRM-STO
DefaultGroupName=CRM СТО
DisableProgramGroupPage=yes
DisableDirPage=yes
PrivilegesRequired=admin
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
OutputDir=out
OutputBaseFilename=CRM-STO-Setup-{#AppVer}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
UninstallDisplayName=CRM СТО {#AppVer}
UninstallDisplayIcon={app}\service\crm.ico
SetupIconFile=build\CRM-STO\service\crm.ico
CloseApplications=no

[Languages]
Name: "ru"; MessagesFile: "compiler:Languages\Russian.isl"

[Dirs]
Name: "{commonappdata}\CRM-STO"; Flags: uninsneveruninstall

[Files]
; при обновлении старые файлы программы убираются целиком (кроме данных — они не здесь)
Source: "{#BuildDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[InstallDelete]
Type: filesandordirs; Name: "{app}\app"
Type: filesandordirs; Name: "{app}\python"

[Icons]
Name: "{group}\CRM СТО — открыть"; Filename: "http://localhost:{code:GetPort}"; IconFilename: "{app}\service\crm.ico"
Name: "{commondesktop}\CRM СТО"; Filename: "http://localhost:{code:GetPort}"; IconFilename: "{app}\service\crm.ico"
Name: "{group}\Папка с данными и копиями"; Filename: "{commonappdata}\CRM-STO"
Name: "{group}\Откатить обновление"; Filename: "{app}\service\rollback.bat"
Name: "{group}\Удалить программу (данные останутся)"; Filename: "{uninstallexe}"

[Run]
; служба: вписываем выбранный порт, заново регистрируем (на случай обновления), разрешаем вход с телефонов по Wi-Fi, запускаем
Filename: "{app}\service\CRM-STO-service.exe"; Parameters: "uninstall"; Flags: runhidden waituntilterminated; BeforeInstall: WritePort
Filename: "{app}\service\CRM-STO-service.exe"; Parameters: "install"; Flags: runhidden waituntilterminated; StatusMsg: "Регистрирую службу CRM СТО…"
Filename: "{sys}\netsh.exe"; Parameters: "advfirewall firewall delete rule name=""CRM СТО"""; Flags: runhidden waituntilterminated
Filename: "{sys}\netsh.exe"; Parameters: "advfirewall firewall add rule name=""CRM СТО"" dir=in action=allow protocol=TCP localport={code:GetPort} profile=private,domain"; Flags: runhidden waituntilterminated; StatusMsg: "Разрешаю вход с телефонов по Wi-Fi…"
Filename: "{app}\service\CRM-STO-service.exe"; Parameters: "start"; Flags: runhidden waituntilterminated; StatusMsg: "Запускаю CRM…"; AfterInstall: WaitForCrm
Filename: "http://localhost:{code:GetPort}"; Description: "Открыть CRM СТО"; Flags: postinstall shellexec nowait skipifsilent

[UninstallRun]
Filename: "{app}\service\CRM-STO-service.exe"; Parameters: "stop"; Flags: runhidden waituntilterminated; RunOnceId: "StopSvc"
Filename: "{app}\service\CRM-STO-service.exe"; Parameters: "uninstall"; Flags: runhidden waituntilterminated; RunOnceId: "DelSvc"
Filename: "{sys}\netsh.exe"; Parameters: "advfirewall firewall delete rule name=""CRM СТО"""; Flags: runhidden waituntilterminated; RunOnceId: "DelFw"

[Code]
// 09.12.2026 (брат): порт. По умолчанию 8810 (при обновлении — прежний). Занят другой программой — ошибка
// «порт занят, введите другой», установка не идёт дальше, пока не введут свободный.
var
  PortPage: TInputQueryWizardPage;

function GetPort(Param: String): String;
begin
  Result := Trim(PortPage.Values[0]);
end;

// На каком порту работает уже установленная CRM (из настроек её службы: «--port 8810»); нет — пусто
function InstalledPort: String;
var
  S: AnsiString;
  T: String;
  I: Integer;
begin
  Result := '';
  if not LoadStringFromFile(ExpandConstant('{autopf}\CRM-STO\service\CRM-STO-service.xml'), S) then
    Exit;
  T := String(S);
  I := Pos('--port ', T);
  if I = 0 then
    Exit;
  I := I + 7;
  while (I <= Length(T)) and (T[I] >= '0') and (T[I] <= '9') do
  begin
    Result := Result + T[I];
    I := I + 1;
  end;
end;

// Порт кто-то слушает? (PowerShell: Get-NetTCPConnection понимает и русскую Windows)
function PortBusy(Port: String): Boolean;
var
  Code: Integer;
begin
  Result := False;
  if Exec('powershell.exe', '-NoProfile -NonInteractive -Command "if (Get-NetTCPConnection -State Listen -LocalPort ' + Port +
          ' -ErrorAction SilentlyContinue) { exit 1 } else { exit 0 }"', '', SW_HIDE, ewWaitUntilTerminated, Code) then
    Result := (Code = 1);
end;

procedure InitializeWizard;
begin
  PortPage := CreateInputQueryPage(wpWelcome, 'Адрес CRM (порт)',
    'На каком «номере двери» (порту) компьютера будет работать CRM',
    'Обычно — 8810, его и оставьте. Другой номер нужен, только если 8810 уже занят другой программой — ' +
    'тогда установщик скажет об этом. Адрес CRM будет http://localhost:<порт>.');
  PortPage.Add('Порт:', False);
  // обновление — тот порт, на котором CRM уже работает; новая установка — 8810
  PortPage.Values[0] := InstalledPort;
  if PortPage.Values[0] = '' then
    PortPage.Values[0] := GetPreviousData('Port', '8810');
end;

procedure RegisterPreviousData(PreviousDataKey: Integer);
begin
  SetPreviousData(PreviousDataKey, 'Port', GetPort(''));
end;

function NextButtonClick(CurPageID: Integer): Boolean;
var
  P: String;
  N: Integer;
begin
  Result := True;
  if CurPageID = PortPage.ID then
  begin
    P := GetPort('');
    N := StrToIntDef(P, 0);
    if (N < 1024) or (N > 65535) then
    begin
      MsgBox('Порт — число от 1024 до 65535. Обычно 8810.', mbError, MB_OK);
      Result := False;
      Exit;
    end;
    PortPage.Values[0] := IntToStr(N);
    // при обновлении этот порт занят нашей же CRM — это нормально (перед заменой файлов она остановится)
    if IntToStr(N) = InstalledPort then
      Exit;
    if PortBusy(IntToStr(N)) then
    begin
      MsgBox('Порт ' + IntToStr(N) + ' уже занят другой программой на этом компьютере.' + #13#10 + #13#10 +
             'Введите другой порт, например ' + IntToStr(N + 2) + ', и нажмите «Далее».', mbError, MB_OK);
      Result := False;
    end;
  end;
end;

// Вписать выбранный порт в настройки службы (вызывается перед её регистрацией)
procedure WritePort;
var
  F: String;
  S: AnsiString;
  U: String;
begin
  F := ExpandConstant('{app}\service\CRM-STO-service.xml');
  if LoadStringFromFile(F, S) then
  begin
    U := String(S);
    StringChangeEx(U, '__PORT__', GetPort(''), True);
    SaveStringToFile(F, AnsiString(U), False);
  end;
  SaveStringToFile(ExpandConstant('{commonappdata}\CRM-STO\port.txt'), AnsiString(GetPort('')), False);
end;

procedure CurPageChanged(CurPageID: Integer);
begin
  if CurPageID = wpFinished then
    WizardForm.FinishedLabel.Caption := 'CRM СТО установлена и работает.' + #13#10 + #13#10 +
      'На этом компьютере: http://localhost:' + GetPort('') + ' (ярлык «CRM СТО» на рабочем столе).' + #13#10 +
      'Другие компьютеры и телефоны в Wi-Fi СТО — адрес внизу «Настроек» CRM.' + #13#10 + #13#10 +
      'Данные и копии: C:\ProgramData\CRM-STO — при обновлении и удалении программы они остаются.';
end;

// 09.12.2026: браузер открывался раньше, чем CRM успевала запуститься («Не удаётся получить доступ к сайту»).
// Ждём, пока CRM ответит (до 2 минут), и только потом показываем «Готово» и открываем браузер.
procedure WaitForCrm;
var
  Http: Variant;
  I: Integer;
begin
  for I := 1 to 120 do
  begin
    WizardForm.StatusLabel.Caption := 'Запускаю CRM… ' + IntToStr(I) + ' с';
    try
      Http := CreateOleObject('WinHttp.WinHttpRequest.5.1');
      Http.SetTimeouts(1000, 1000, 1000, 2000);
      Http.Open('GET', 'http://localhost:' + GetPort('') + '/login', False);
      Http.Send('');
      if Http.Status = 200 then
        Exit;
    except
    end;
    Sleep(1000);
  end;
end;

// Обновление: перед заменой файлов останавливаем работающую CRM (копию базы «перед обновлением» CRM сделает сама
// при первом запуске новой версии).
procedure CurStepChanged(CurStep: TSetupStep);
var
  Code: Integer;
begin
  if (CurStep = ssInstall) and FileExists(ExpandConstant('{app}\service\CRM-STO-service.exe')) then
  begin
    WizardForm.StatusLabel.Caption := 'Останавливаю работающую CRM…';
    Exec(ExpandConstant('{app}\service\CRM-STO-service.exe'), 'stop', '', SW_HIDE, ewWaitUntilTerminated, Code);
    Sleep(2000);
  end;
end;
