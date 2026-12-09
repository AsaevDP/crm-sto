; 09.12.2026 (брат): установщик CRM СТО для Windows (маленькая СТО, 1–2 компьютера, без сервера).
; Собирает installer/build.py (он же подставляет версию). Внутри — всё: Python, библиотеки, CRM, служба Windows.
; Программа — C:\Program Files\CRM-STO (при обновлении заменяется), данные — C:\ProgramData\CRM-STO (не трогаются).
; Варианты (build.py): Windows 10/11 или 7/8 (Win7), без шифрования или с шифрованием (Https).
#ifndef AppVer
  #define AppVer "1.0.0"
#endif
#ifndef BuildDir
  #define BuildDir "build\win10\CRM-STO"
#endif
#ifndef Target
  #define Target "Win10-11"
#endif
#ifdef Https
  #define Scheme "https"
  #define OutSub "Для Windows с шифрованием"
  #define Suffix "-HTTPS"
#else
  #define Scheme "http"
  #define OutSub "Для Windows без шифрования"
  #define Suffix ""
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
#ifndef Win7
; Windows 10/11 — 64-разрядный Python
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
#endif
; запускается на 7 SP1 и новее; «не та Windows» — понятное сообщение в InitializeSetup
MinVersion=6.1sp1
OutputDir=out\{#OutSub}
OutputBaseFilename=CRM-STO-Setup-{#AppVer}-{#Target}{#Suffix}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
UninstallDisplayName=CRM СТО {#AppVer}
UninstallDisplayIcon={app}\service\crm.ico
SetupIconFile={#BuildDir}\service\crm.ico
CloseApplications=no

[Languages]
Name: "ru"; MessagesFile: "compiler:Languages\Russian.isl"

[Dirs]
Name: "{commonappdata}\CRM-STO"; Flags: uninsneveruninstall

[Files]
; при обновлении старые файлы программы убираются целиком (кроме данных — они не здесь)
#ifdef Win7
Source: "{#BuildDir}\*"; DestDir: "{app}"; Excludes: "winsw-*.exe"; Flags: ignoreversion recursesubdirs createallsubdirs
; служба: в Windows 8 / 8.1 есть .NET 4.5, в Windows 7 — 3.5 — ставим подходящую
Source: "{#BuildDir}\service\winsw-net4.exe"; DestDir: "{app}\service"; DestName: "CRM-STO-service.exe"; Flags: ignoreversion; Check: HasNet4
Source: "{#BuildDir}\service\winsw-net2.exe"; DestDir: "{app}\service"; DestName: "CRM-STO-service.exe"; Flags: ignoreversion; Check: not HasNet4
#else
Source: "{#BuildDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
#endif

[InstallDelete]
Type: filesandordirs; Name: "{app}\app"
Type: filesandordirs; Name: "{app}\python"

[Icons]
Name: "{group}\CRM СТО — открыть"; Filename: "{#Scheme}://localhost:{code:GetPort}"; IconFilename: "{app}\service\crm.ico"
Name: "{commondesktop}\CRM СТО"; Filename: "{#Scheme}://localhost:{code:GetPort}"; IconFilename: "{app}\service\crm.ico"
Name: "{group}\Папка с данными и копиями"; Filename: "{commonappdata}\CRM-STO"
#ifdef Https
Name: "{group}\Сертификат для телефонов и компьютеров"; Filename: "{commonappdata}\CRM-STO\tls"
#endif
Name: "{group}\Откатить обновление"; Filename: "{app}\service\rollback.bat"
Name: "{group}\Удалить программу (данные останутся)"; Filename: "{uninstallexe}"

[Run]
; служба: вписываем выбранный порт и шифрование, заново регистрируем (на случай обновления), разрешаем вход с телефонов
; по Wi-Fi, запускаем
Filename: "{app}\service\CRM-STO-service.exe"; Parameters: "uninstall"; Flags: runhidden waituntilterminated; BeforeInstall: WriteSettings
Filename: "{app}\service\CRM-STO-service.exe"; Parameters: "install"; Flags: runhidden waituntilterminated; StatusMsg: "Регистрирую службу CRM СТО…"
Filename: "{sys}\netsh.exe"; Parameters: "advfirewall firewall delete rule name=""CRM СТО"""; Flags: runhidden waituntilterminated
Filename: "{sys}\netsh.exe"; Parameters: "advfirewall firewall add rule name=""CRM СТО"" dir=in action=allow protocol=TCP localport={code:GetPort} profile=private,domain"; Flags: runhidden waituntilterminated; StatusMsg: "Разрешаю вход с телефонов по Wi-Fi…"
Filename: "{app}\service\CRM-STO-service.exe"; Parameters: "start"; Flags: runhidden waituntilterminated; StatusMsg: "Запускаю CRM…"; AfterInstall: WaitForCrm
#ifdef Https
; корневой сертификат СТО — в доверенные этого компьютера (браузеры здесь сразу с «замком»)
Filename: "{sys}\certutil.exe"; Parameters: "-addstore -f Root ""{commonappdata}\CRM-STO\tls\ca.crt"""; Flags: runhidden waituntilterminated; StatusMsg: "Добавляю сертификат СТО на этот компьютер…"
#endif
Filename: "{#Scheme}://localhost:{code:GetPort}"; Description: "Открыть CRM СТО"; Flags: postinstall shellexec nowait skipifsilent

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

// Цифры после метки Mark в строке T (пусто — метки нет)
function DigitsAfter(T, Mark: String): String;
var
  I: Integer;
begin
  Result := '';
  I := Pos(Mark, T);
  if I = 0 then
    Exit;
  I := I + Length(Mark);
  while (I <= Length(T)) and (T[I] >= '0') and (T[I] <= '9') do
  begin
    Result := Result + T[I];
    I := I + 1;
  end;
end;

// На каком порту работает уже установленная CRM (из настроек её службы); нет — пусто
function InstalledPort: String;
var
  S: AnsiString;
  T: String;
begin
  Result := '';
  if not LoadStringFromFile(ExpandConstant('{autopf}\CRM-STO\service\CRM-STO-service.xml'), S) then
    Exit;
  T := String(S);
  Result := DigitsAfter(T, 'name="PORT" value="');   // с 1.1.0
  if Result = '' then
    Result := DigitsAfter(T, '--port ');             // 1.0.x
end;

// Порт кто-то слушает? netstat есть во всех Windows (PowerShell-команды для этого в Windows 7 нет); строка
// «TCP 0.0.0.0:8810 0.0.0.0:0 …» — порт слушают (слово LISTENING в русской Windows другое, поэтому по адресам)
function PortBusy(Port: String): Boolean;
var
  Code: Integer;
begin
  Result := False;
  if Exec(ExpandConstant('{cmd}'), '/C netstat -an -p tcp | findstr /R /C:"TCP  *[0-9.]*:' + Port + '  *0\.0\.0\.0:0 "',
          '', SW_HIDE, ewWaitUntilTerminated, Code) then
    Result := (Code = 0);
end;

function HasNet4: Boolean;
begin
  Result := IsDotNetInstalled(net45, 0);
end;

#ifdef Win7
// Windows 7: Python нужен «SetDefaultDllDirectories» из обновления KB2533623 / KB3063858 — есть ли он в Windows
function GetModuleHandleW(Name: String): THandle; external 'GetModuleHandleW@kernel32.dll stdcall';
function GetProcAddress(Module: THandle; Name: AnsiString): THandle; external 'GetProcAddress@kernel32.dll stdcall';

function HasDllDirsUpdate: Boolean;
begin
  Result := GetProcAddress(GetModuleHandleW('kernel32.dll'), 'SetDefaultDllDirectories') <> 0;
end;
#endif

// 09.12.2026: два установщика — запустили не тот, понятно сказать, какой нужен
function InitializeSetup: Boolean;
var
  V: TWindowsVersion;
begin
  Result := True;
  GetWindowsVersionEx(V);
#ifdef Win7
  if not HasDllDirsUpdate then
  begin
    MsgBox('Для CRM в Windows 7 нужно одно обновление Windows (KB3063858).' + #13#10 + #13#10 +
           'Оно лежит на флешке рядом с этим установщиком:' + #13#10 +
           '  «Обновление-Windows7-32-бит-KB3063858.msu» — для 32-разрядной Windows,' + #13#10 +
           '  «Обновление-Windows7-64-бит-KB3063858.msu» — для 64-разрядной.' + #13#10 +
           '(Разрядность: Пуск → правой кнопкой «Компьютер» → Свойства → «Тип системы».)' + #13#10 + #13#10 +
           'Установите его двойным щелчком, перезагрузите компьютер и запустите этот установщик снова.',
           mbError, MB_OK);
    Result := False;
    Exit;
  end;
  if V.Major >= 10 then
  begin
    MsgBox('Этот установщик — для старых Windows 7 и 8.' + #13#10 + #13#10 +
           'У вас Windows 10 или 11 — запустите установщик с «Win10-11» в названии.', mbError, MB_OK);
    Result := False;
  end;
#else
  if V.Major < 10 then
  begin
    MsgBox('Этот установщик — для Windows 10 и 11.' + #13#10 + #13#10 +
           'У вас Windows 7 или 8 — запустите установщик с «Win7-8» в названии.', mbError, MB_OK);
    Result := False;
  end;
#endif
end;

procedure InitializeWizard;
begin
  PortPage := CreateInputQueryPage(wpWelcome, 'Адрес CRM (порт)',
    'На каком «номере двери» (порту) компьютера будет работать CRM',
    'Обычно — 8810, его и оставьте. Другой номер нужен, только если 8810 уже занят другой программой — ' +
    'тогда установщик скажет об этом. Адрес CRM будет {#Scheme}://localhost:<порт>.');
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

// Вписать порт и шифрование в настройки службы (вызывается перед её регистрацией)
procedure WriteSettings;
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
#ifdef Https
    StringChangeEx(U, '__HTTPS__', '1', True);
#else
    StringChangeEx(U, '__HTTPS__', '0', True);
#endif
    SaveStringToFile(F, AnsiString(U), False);
  end;
  SaveStringToFile(ExpandConstant('{commonappdata}\CRM-STO\port.txt'), AnsiString(GetPort('')), False);
end;

procedure CurPageChanged(CurPageID: Integer);
begin
  if CurPageID = wpFinished then
    WizardForm.FinishedLabel.Caption := 'CRM СТО установлена и работает.' + #13#10 + #13#10 +
      'На этом компьютере: {#Scheme}://localhost:' + GetPort('') + ' (ярлык «CRM СТО» на рабочем столе).' + #13#10 +
#ifdef Https
      'Шифрование включено. Телефоны и другие компьютеры: в CRM — «Настройки → Подключить телефон или компьютер».' + #13#10 + #13#10 +
#else
      'Другие компьютеры и телефоны в Wi-Fi СТО — адрес внизу «Настроек» CRM.' + #13#10 + #13#10 +
#endif
      'Данные и копии: C:\ProgramData\CRM-STO — при обновлении и удалении программы они остаются.';
end;

// 09.12.2026: браузер открывался раньше, чем CRM успевала запуститься («Не удаётся получить доступ к сайту»).
// Ждём, пока CRM ответит (до 2 минут; с шифрованием первый запуск ещё и делает сертификат), потом «Готово».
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
      Http.Option[4] := 13056;   // свой сертификат СТО ещё не в доверенных — не проверять
      Http.Open('GET', '{#Scheme}://localhost:' + GetPort('') + '/login', False);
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
