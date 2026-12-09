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
  #define OutSub "Для Windows с шифрованием Lite"
  #define Suffix "-HTTPS"
#else
  #define Scheme "http"
  #define OutSub "Для Windows без шифрования Lite"
  #define Suffix ""
#endif
; 10.12.2026: версия Pro (база PostgreSQL) — отдельная программа рядом с Lite: своя папка, данные, службы, ярлыки
#ifdef Pro
  #define AppTitle "CRM СТО Pro"
  #define DirName "CRM-STO-Pro"
  #define SvcId "CRM-STO-Pro"
  #define FwName "CRM СТО Pro"
  #undef OutSub
  #define OutSub "Для Windows 10-11 Pro"
  #define OutName "CRM-STO-Pro-Setup-" + AppVer + "-" + Target
  #define AppGuid "{{A3F4D2B1-7C6E-4E1D-9A55-2B7E0D4C9F02}"
#else
  #define AppTitle "CRM СТО"
  #define DirName "CRM-STO"
  #define SvcId "CRM-STO"
  #define FwName "CRM СТО"
  #define OutName "CRM-STO-Setup-" + AppVer + "-" + Target + Suffix
  #define AppGuid "{{6E1B7C52-3D0F-4C8A-9B1E-5A1C0C7D2E01}"
#endif

[Setup]
AppId={#AppGuid}
AppName={#AppTitle}
AppVersion={#AppVer}
AppVerName={#AppTitle} {#AppVer}
AppPublisher=CRM СТО
DefaultDirName={autopf}\{#DirName}
DefaultGroupName={#AppTitle}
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
OutputBaseFilename={#OutName}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
UninstallDisplayName={#AppTitle} {#AppVer}
UninstallDisplayIcon={app}\service\crm.ico
SetupIconFile={#BuildDir}\service\crm.ico
CloseApplications=no

[Languages]
Name: "ru"; MessagesFile: "compiler:Languages\Russian.isl"

[Dirs]
Name: "{commonappdata}\{#DirName}"; Flags: uninsneveruninstall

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
#ifdef Pro
Type: filesandordirs; Name: "{app}\pgsql"
#endif

[Icons]
Name: "{group}\{#AppTitle} — открыть"; Filename: "{#Scheme}://localhost:{code:GetPort}"; IconFilename: "{app}\service\crm.ico"
Name: "{commondesktop}\{#AppTitle}"; Filename: "{#Scheme}://localhost:{code:GetPort}"; IconFilename: "{app}\service\crm.ico"
Name: "{group}\Папка с данными и копиями"; Filename: "{commonappdata}\{#DirName}"
#ifdef Https
Name: "{group}\Сертификат для телефонов и компьютеров"; Filename: "{commonappdata}\{#DirName}\tls"
#endif
Name: "{group}\Откатить обновление"; Filename: "{app}\service\rollback.bat"
#ifdef Pro
Name: "{group}\Вернуть копию базы"; Filename: "{app}\service\restore.bat"
#endif
Name: "{group}\Сбросить пароль админа"; Filename: "{app}\service\reset-admin.bat"
Name: "{group}\Удалить программу (данные останутся)"; Filename: "{uninstallexe}"

[Run]
; служба: вписываем выбранный порт и шифрование, заново регистрируем (на случай обновления), разрешаем вход с телефонов
; по Wi-Fi, запускаем. Pro: перед этим — база PostgreSQL (своя служба) и, если выбрали, переезд из Lite (WriteSettings)
Filename: "{app}\service\CRM-STO-service.exe"; Parameters: "uninstall"; Flags: runhidden waituntilterminated; BeforeInstall: WriteSettings
Filename: "{app}\service\CRM-STO-service.exe"; Parameters: "install"; Flags: runhidden waituntilterminated; StatusMsg: "Регистрирую службу {#AppTitle}…"
Filename: "{sys}\netsh.exe"; Parameters: "advfirewall firewall delete rule name=""{#FwName}"""; Flags: runhidden waituntilterminated
Filename: "{sys}\netsh.exe"; Parameters: "advfirewall firewall add rule name=""{#FwName}"" dir=in action=allow protocol=TCP localport={code:GetPort} profile=private,domain"; Flags: runhidden waituntilterminated; StatusMsg: "Разрешаю вход с телефонов по Wi-Fi…"
Filename: "{app}\service\CRM-STO-service.exe"; Parameters: "start"; Flags: runhidden waituntilterminated; StatusMsg: "Запускаю CRM…"; AfterInstall: WaitForCrm
#ifdef Https
; корневой сертификат СТО — в доверенные этого компьютера (браузеры здесь сразу с «замком»)
Filename: "{sys}\certutil.exe"; Parameters: "-addstore -f Root ""{commonappdata}\{#DirName}\tls\ca.crt"""; Flags: runhidden waituntilterminated; StatusMsg: "Добавляю сертификат СТО на этот компьютер…"
#endif
Filename: "{#Scheme}://localhost:{code:GetPort}"; Description: "Открыть {#AppTitle}"; Flags: postinstall shellexec nowait skipifsilent

[UninstallRun]
Filename: "{app}\service\CRM-STO-service.exe"; Parameters: "stop"; Flags: runhidden waituntilterminated; RunOnceId: "StopSvc"
Filename: "{app}\service\CRM-STO-service.exe"; Parameters: "uninstall"; Flags: runhidden waituntilterminated; RunOnceId: "DelSvc"
Filename: "{sys}\netsh.exe"; Parameters: "advfirewall firewall delete rule name=""{#FwName}"""; Flags: runhidden waituntilterminated; RunOnceId: "DelFw"
#ifdef Pro
; база PostgreSQL: остановить (net stop ждёт до конца) и снять службу; сама база (папка pgdata) остаётся в данных
Filename: "{sys}\net.exe"; Parameters: "stop CRM-STO-PG"; Flags: runhidden waituntilterminated; RunOnceId: "StopPg"
Filename: "{app}\pgsql\bin\pg_ctl.exe"; Parameters: "unregister -N CRM-STO-PG"; Flags: runhidden waituntilterminated; RunOnceId: "DelPg"
#endif

[Code]
// 09.12.2026 (брат): порт. По умолчанию 8810 (при обновлении — прежний). Занят другой программой — ошибка
// «порт занят, введите другой», установка не идёт дальше, пока не введут свободный.
var
  PortPage: TInputQueryWizardPage;
  DataPage: TInputOptionWizardPage;    // 09.12.2026: нашлись данные прошлой установки — продолжить или начать чисто
  AdminPage: TInputQueryWizardPage;    // 09.12.2026: админ (владелец) — только при новой установке
  IsUpgrade, HasOldData: Boolean;
#ifdef Pro
  MovePage: TInputOptionWizardPage;    // 10.12.2026: рядом стоит CRM Lite — перенести её данные в Pro
  HasLite: Boolean;
  LitePort, LiteVer: String;
  ProOk: Boolean;
#endif

function DataDir: String;
begin
  Result := ExpandConstant('{commonappdata}\{#DirName}');
end;

function CleanStart: Boolean;
begin
  Result := HasOldData and (DataPage.SelectedValueIndex = 1);
end;

// Предлагать перенос из Lite: Lite с базой есть, а переноса ещё не было (и при повторной установке поверх неудачной;
// если в базе Pro уже есть данные, переносчик сам откажет и Lite запустится снова)
function LiteOffer: Boolean;
begin
#ifdef Pro
  Result := HasLite and not FileExists(DataDir + '\moved-from-lite.txt');
#else
  Result := False;
#endif
end;

function MoveLite: Boolean;
begin
#ifdef Pro
  // 10.12.2026: и когда остались данные прошлой Pro (неудачная установка) — переносчик сам откажет, если в базе Pro
  // уже есть данные, и Lite запустится снова
  Result := LiteOffer and (MovePage.SelectedValueIndex = 0);
#else
  Result := False;
#endif
end;

function NeedAdmin: Boolean;
begin
  Result := (not IsUpgrade) and ((not HasOldData) or CleanStart) and (not MoveLite);
end;

function JsonEsc(S: String): String;
begin
  Result := S;
  StringChangeEx(Result, '\', '\\', True);
  StringChangeEx(Result, '"', '\"', True);
end;

function LoginOk(L: String): Boolean;
var
  I: Integer;
begin
  Result := (Length(L) >= 3) and (Length(L) <= 30);
  for I := 1 to Length(L) do
    if Pos(L[I], 'abcdefghijklmnopqrstuvwxyz0123456789._-') = 0 then
      Result := False;
end;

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

// На каком порту работает установленная CRM (из настроек её службы); нет — пусто
function PortOfInstall(Dir: String): String;
var
  S: AnsiString;
  T: String;
begin
  Result := '';
  if not LoadStringFromFile(ExpandConstant('{autopf}\') + Dir + '\service\CRM-STO-service.xml', S) then
    Exit;
  T := String(S);
  Result := DigitsAfter(T, 'name="PORT" value="');   // с 1.1.0
  if Result = '' then
    Result := DigitsAfter(T, '--port ');             // 1.0.x
end;

function InstalledPort: String;
begin
  Result := PortOfInstall('{#DirName}');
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

#ifdef Pro
// Свободный порт для базы PostgreSQL (только этот компьютер): 5440, 5441, …
function FreePgPort: String;
var
  P: Integer;
begin
  Result := '5440';
  for P := 5440 to 5480 do
    if not PortBusy(IntToStr(P)) then
    begin
      Result := IntToStr(P);
      Exit;
    end;
end;

function ReadLiteVersion: String;
var
  S: AnsiString;
begin
  Result := '';
  if LoadStringFromFile(ExpandConstant('{autopf}\CRM-STO\VERSION'), S) then
    Result := Trim(String(S));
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
#ifdef Pro
    MsgBox('CRM СТО Pro работает только на Windows 10 и 11.' + #13#10 + #13#10 +
           'На Windows 7 и 8 ставьте CRM Lite (папка «… Lite», установщик с «Win7-8» в названии).', mbError, MB_OK);
#else
    MsgBox('Этот установщик — для Windows 10 и 11.' + #13#10 + #13#10 +
           'У вас Windows 7 или 8 — запустите установщик с «Win7-8» в названии.', mbError, MB_OK);
#endif
    Result := False;
  end;
#endif
end;

procedure InitializeWizard;
var
  After: Integer;
begin
  After := wpWelcome;
  IsUpgrade := InstalledPort <> '';
#ifdef Pro
  // папку базы видно и тогда, когда внутрь не заглянуть (права) — поэтому сама папка, а не файл в ней
  HasOldData := (not IsUpgrade) and DirExists(DataDir + '\pgdata');
  HasLite := FileExists(ExpandConstant('{commonappdata}\CRM-STO\crm.db'));
  LitePort := PortOfInstall('CRM-STO');
  LiteVer := ReadLiteVersion;
  MovePage := CreateInputOptionPage(wpWelcome, 'Перенести данные из CRM Lite',
    'На этом компьютере есть CRM Lite с базой: клиенты, наряды, склад, деньги, сотрудники',
    'Перенести всё в Pro? CRM Lite остановится и больше не будет запускаться сама, но НЕ удалится — ' +
    'её база останется как была. Фото, архивы и сертификат СТО тоже перенесутся (телефоны подключать заново ' +
    'не нужно). После переноса CRM сама сверит количество записей и суммы денег.', True, False);
  MovePage.Add('Перенести всё из CRM Lite (советуем)');
  MovePage.Add('Не переносить — начать Pro с пустой базой (Lite продолжит работать)');
  MovePage.SelectedValueIndex := 0;
  After := MovePage.ID;
#else
  HasOldData := (not IsUpgrade) and FileExists(DataDir + '\crm.db');
#endif
  PortPage := CreateInputQueryPage(After, 'Адрес CRM (порт)',
    'На каком «номере двери» (порту) компьютера будет работать CRM',
    'Обычно — 8810, его и оставьте. Другой номер нужен, только если 8810 уже занят другой программой — ' +
    'тогда установщик скажет об этом. Адрес CRM будет {#Scheme}://localhost:<порт>.');
  PortPage.Add('Порт:', False);
  // обновление — тот порт, на котором CRM уже работает; новая установка — 8810
  PortPage.Values[0] := InstalledPort;
  if PortPage.Values[0] = '' then
    PortPage.Values[0] := GetPreviousData('Port', '8810');

  DataPage := CreateInputOptionPage(PortPage.ID, 'Найдены данные прошлой установки',
    'На этом компьютере уже была {#AppTitle} — её база, сотрудники и фото остались в ' + DataDir,
    'Что сделать с ними?', True, False);
  DataPage.Add('Продолжить с этими данными (сотрудники, наряды, логин и пароль админа — прежние)');
  DataPage.Add('Начать с чистой базы (прежние данные не удаляются — переложу в папку «{#DirName}-старые-<дата>»)');
  DataPage.SelectedValueIndex := 0;

  AdminPage := CreateInputQueryPage(DataPage.ID, 'Админ (владелец)',
    'Главный вход в CRM — у него все права',
    'Логин и пароль понадобятся при каждом входе. Запишите их и храните в надёжном месте: пароль потом нельзя ' +
    'подсмотреть, только задать новый (Пуск → {#AppTitle} → «Сбросить пароль админа»). Название СТО и страну спросит ' +
    'сама CRM при первом открытии.');
  AdminPage.Add('Имя и фамилия:', False);
  AdminPage.Add('Логин (латиница и цифры, например ivan):', False);
  AdminPage.Add('Пароль (не короче 8 знаков):', True);
  AdminPage.Add('Пароль ещё раз:', True);
end;

function ShouldSkipPage(PageID: Integer): Boolean;
begin
  Result := False;
  if PageID = DataPage.ID then
    Result := not HasOldData;
  if PageID = AdminPage.ID then
    Result := not NeedAdmin;
#ifdef Pro
  if PageID = MovePage.ID then
    Result := not LiteOffer;
#endif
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
#ifdef Pro
  if (CurPageID = MovePage.ID) and MoveLite then
  begin
    if (LiteVer <> '') and (LiteVer <> '{#AppVer}') then
    begin
      MsgBox('CRM Lite на этом компьютере — версии ' + LiteVer + ', а Pro — {#AppVer}.' + #13#10 + #13#10 +
             'Переносить можно только между одинаковыми версиями. Сначала обновите CRM Lite до {#AppVer} ' +
             '(установщик Lite той же версии поверх), запустите её один раз и потом снова запустите этот установщик.' + #13#10 + #13#10 +
             'Или выберите «Не переносить».', mbError, MB_OK);
      Result := False;
      Exit;
    end;
    // перенос — Pro встаёт на адрес Lite: закладки и значки на телефонах продолжат работать
    if LitePort <> '' then
      PortPage.Values[0] := LitePort;
  end;
#endif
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
#ifdef Pro
    // переезд: порт занят CRM Lite, она остановится перед запуском Pro
    if MoveLite and (IntToStr(N) = LitePort) then
      Exit;
#endif
    if PortBusy(IntToStr(N)) then
    begin
      MsgBox('Порт ' + IntToStr(N) + ' уже занят другой программой на этом компьютере.' + #13#10 + #13#10 +
             'Введите другой порт, например ' + IntToStr(N + 2) + ', и нажмите «Далее».', mbError, MB_OK);
      Result := False;
    end;
  end;
  if CurPageID = AdminPage.ID then
  begin
    AdminPage.Values[0] := Trim(AdminPage.Values[0]);
    AdminPage.Values[1] := Lowercase(Trim(AdminPage.Values[1]));
    if AdminPage.Values[0] = '' then
      P := 'Впишите имя и фамилию админа.'
    else if not LoginOk(AdminPage.Values[1]) then
      P := 'Логин — латиница, цифры, точка, дефис; от 3 до 30 знаков (например ivan).'
    else if Length(AdminPage.Values[2]) < 8 then
      P := 'Пароль — не короче 8 знаков.'
    else if AdminPage.Values[2] <> AdminPage.Values[3] then
      P := 'Пароли не совпадают — впишите ещё раз.'
    else if (Lowercase(AdminPage.Values[2]) = 'admin123') or (AdminPage.Values[2] = '12345678') or
            (Lowercase(AdminPage.Values[2]) = 'password') or (Lowercase(AdminPage.Values[2]) = AdminPage.Values[1]) then
      P := 'Слишком простой пароль — придумайте другой.'
    else
      P := '';
    if P <> '' then
    begin
      MsgBox(P, mbError, MB_OK);
      Result := False;
    end;
  end;
end;

// Админа из окна установщика — в файл для CRM. Файл видят только SYSTEM и администраторы Windows; CRM при запуске
// превращает пароль в «отпечаток» и сразу удаляет файл.
procedure WriteAdmin;
var
  F: String;
  Lines: TArrayOfString;
  Code: Integer;
begin
  if not NeedAdmin then
    Exit;
  F := DataDir + '\admin-setup.json';
  SetArrayLength(Lines, 1);
  Lines[0] := '';
  SaveStringsToUTF8File(F, Lines, False);
  Exec(ExpandConstant('{sys}\icacls.exe'), '"' + F + '" /inheritance:r /grant:r *S-1-5-18:F *S-1-5-32-544:F',
       '', SW_HIDE, ewWaitUntilTerminated, Code);
  Lines[0] := '{"name": "' + JsonEsc(AdminPage.Values[0]) + '", "login": "' + JsonEsc(AdminPage.Values[1]) +
              '", "password": "' + JsonEsc(AdminPage.Values[2]) + '"}';
  SaveStringsToUTF8File(F, Lines, False);
end;

#ifdef Pro
// 10.12.2026: база PostgreSQL (служба CRM-STO-PG, пароли, .env) и переезд из Lite — делает app.pro_setup
// (весь русский текст и журнал — там: <данные>\logs\pro-setup.log)
procedure ProSetup;
var
  Py, Base, Code: String;
  RC: Integer;
begin
  ProOk := False;
  Py := ExpandConstant('{app}\python\python.exe');
  Base := ' --data "' + DataDir + '" --pgbin "' + ExpandConstant('{app}\pgsql\bin') + '"';
  WizardForm.StatusLabel.Caption := 'Готовлю базу PostgreSQL…';
  if not Exec(Py, '-m app.pro_setup init' + Base + ' --pgport ' + FreePgPort, ExpandConstant('{app}'),
              SW_HIDE, ewWaitUntilTerminated, RC) or (RC <> 0) then
  begin
    MsgBox('Не получилось подготовить базу PostgreSQL.' + #13#10 + #13#10 +
           'Что произошло — в файле ' + DataDir + '\logs\pro-setup.log' + #13#10 +
           'Пришлите его разработчику. CRM Lite (если есть) не тронута.', mbError, MB_OK);
    Exit;
  end;
  ProOk := True;
  if not MoveLite then
    Exit;
  WizardForm.StatusLabel.Caption := 'Переношу данные из CRM Lite… (обычно меньше минуты)';
  Code := '-m app.pro_setup move-lite' + Base + ' --lite "' + ExpandConstant('{commonappdata}\CRM-STO') + '"';
  if Exec(Py, Code, ExpandConstant('{app}'), SW_HIDE, ewWaitUntilTerminated, RC) and (RC = 0) then
    MsgBox('Данные из CRM Lite перенесены, всё сверено — совпало.' + #13#10 + #13#10 +
           'Отчёт: ' + DataDir + '\Переезд из Lite — <дата>.txt' + #13#10 +
           'CRM Lite остановлена (не удалена). Вход в Pro — тем же логином и паролем, что в Lite.', mbInformation, MB_OK)
  else
    MsgBox('Перенести данные из CRM Lite не получилось — CRM Lite запущена снова, как была.' + #13#10 +
           'CRM Pro установится с пустой базой (админа спросит сама при первом открытии).' + #13#10 + #13#10 +
           'Что произошло — в файле ' + DataDir + '\logs\pro-setup.log', mbError, MB_OK);
end;
#endif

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
  SaveStringToFile(DataDir + '\port.txt', AnsiString(GetPort('')), False);
  WriteAdmin;
#ifdef Pro
  ProSetup;
#endif
end;

procedure CurPageChanged(CurPageID: Integer);
begin
  if CurPageID = wpFinished then
    WizardForm.FinishedLabel.Caption := '{#AppTitle} установлена и работает.' + #13#10 + #13#10 +
      'На этом компьютере: {#Scheme}://localhost:' + GetPort('') + ' (ярлык «{#AppTitle}» на рабочем столе).' + #13#10 +
#ifdef Https
      'Шифрование включено. Телефоны и другие компьютеры: в CRM — «Настройки → Подключить телефон или компьютер».' + #13#10 + #13#10 +
#else
      'Другие компьютеры и телефоны в Wi-Fi СТО — адрес внизу «Настроек» CRM.' + #13#10 + #13#10 +
#endif
      'Данные и копии: ' + DataDir + ' — при обновлении и удалении программы они остаются.';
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
// Программа из папки CRM ещё работает? PowerShell 2.0 из Windows 7 тоже умеет Get-WmiObject.
// Mask — например '*\CRM-STO\python\python*.exe' (у Pro — '*\CRM-STO-Pro\…')
function ProcRunning(Mask: String): Boolean;
var
  Code: Integer;
begin
  Result := False;
  if Exec('powershell.exe', '-NoProfile -NonInteractive -Command "if (Get-WmiObject Win32_Process | Where-Object { ' +
          '$_.ExecutablePath -like ''' + Mask + ''' }) { exit 1 } else { exit 0 }"',
          '', SW_HIDE, ewWaitUntilTerminated, Code) then
    Result := (Code = 1);
end;

function CrmRunning: Boolean;
begin
  Result := ProcRunning('*\{#DirName}\python\python*.exe');
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  Code, I: Integer;
  Old: String;
begin
  if CurStep <> ssInstall then
    Exit;
  if FileExists(ExpandConstant('{app}\service\CRM-STO-service.exe')) then
  begin
    WizardForm.StatusLabel.Caption := 'Останавливаю работающую CRM…';
    Exec(ExpandConstant('{app}\service\CRM-STO-service.exe'), 'stop', '', SW_HIDE, ewWaitUntilTerminated, Code);
    // 09.12.2026: ждём, пока CRM ПОЛНОСТЬЮ закроется (раньше ждали 2 с — файл libcrypto-3.dll ещё был занят)
    for I := 1 to 60 do
    begin
      if not CrmRunning then
        Break;
      WizardForm.StatusLabel.Caption := 'Жду, пока CRM закроется… ' + IntToStr(I) + ' с';
      Sleep(1000);
    end;
  end;
#ifdef Pro
  // обновление Pro: файлы PostgreSQL тоже заменяются — базу останавливаем (net stop ждёт до конца) и ждём её программы
  if FileExists(ExpandConstant('{app}\pgsql\bin\pg_ctl.exe')) then
  begin
    WizardForm.StatusLabel.Caption := 'Останавливаю базу PostgreSQL…';
    Exec(ExpandConstant('{sys}\net.exe'), 'stop CRM-STO-PG', '', SW_HIDE, ewWaitUntilTerminated, Code);
    for I := 1 to 60 do
    begin
      if not ProcRunning('*\{#DirName}\pgsql\bin\*.exe') then
        Break;
      WizardForm.StatusLabel.Caption := 'Жду, пока база закроется… ' + IntToStr(I) + ' с';
      Sleep(1000);
    end;
  end;
#endif
  // 09.12.2026: «Начать с чистой базы» — прежние данные не удаляем, а перекладываем в отдельную папку
  if CleanStart then
  begin
    Old := DataDir + '-старые-' + GetDateTimeString('yyyy-mm-dd_hh-nn', #0, #0);
    if RenameFile(DataDir, Old) then
      ForceDirectories(DataDir)
    else
      MsgBox('Не получилось переложить прежние данные в «' + Old + '». Установка продолжится с прежними данными.',
             mbError, MB_OK);
  end;
end;
