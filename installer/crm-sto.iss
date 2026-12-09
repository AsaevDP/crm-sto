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
Name: "{group}\CRM СТО — открыть"; Filename: "http://localhost:8810"; IconFilename: "{app}\service\crm.ico"
Name: "{commondesktop}\CRM СТО"; Filename: "http://localhost:8810"; IconFilename: "{app}\service\crm.ico"
Name: "{group}\Папка с данными и копиями"; Filename: "{commonappdata}\CRM-STO"
Name: "{group}\Откатить обновление"; Filename: "{app}\service\rollback.bat"
Name: "{group}\Удалить программу (данные останутся)"; Filename: "{uninstallexe}"

[Run]
; служба: заново регистрируем (на случай обновления), разрешаем вход с телефонов по Wi-Fi (порт 8810), запускаем
Filename: "{app}\service\CRM-STO-service.exe"; Parameters: "uninstall"; Flags: runhidden waituntilterminated
Filename: "{app}\service\CRM-STO-service.exe"; Parameters: "install"; Flags: runhidden waituntilterminated; StatusMsg: "Регистрирую службу CRM СТО…"
Filename: "{sys}\netsh.exe"; Parameters: "advfirewall firewall delete rule name=""CRM СТО"""; Flags: runhidden waituntilterminated
Filename: "{sys}\netsh.exe"; Parameters: "advfirewall firewall add rule name=""CRM СТО"" dir=in action=allow protocol=TCP localport=8810 profile=private,domain"; Flags: runhidden waituntilterminated; StatusMsg: "Разрешаю вход с телефонов по Wi-Fi…"
Filename: "{app}\service\CRM-STO-service.exe"; Parameters: "start"; Flags: runhidden waituntilterminated; StatusMsg: "Запускаю CRM…"; AfterInstall: WaitForCrm
Filename: "http://localhost:8810"; Description: "Открыть CRM СТО"; Flags: postinstall shellexec nowait skipifsilent

[UninstallRun]
Filename: "{app}\service\CRM-STO-service.exe"; Parameters: "stop"; Flags: runhidden waituntilterminated; RunOnceId: "StopSvc"
Filename: "{app}\service\CRM-STO-service.exe"; Parameters: "uninstall"; Flags: runhidden waituntilterminated; RunOnceId: "DelSvc"
Filename: "{sys}\netsh.exe"; Parameters: "advfirewall firewall delete rule name=""CRM СТО"""; Flags: runhidden waituntilterminated; RunOnceId: "DelFw"

[Messages]
ru.FinishedLabel=CRM СТО установлена и работает.%n%nНа этом компьютере: http://localhost:8810 (ярлык «CRM СТО» на рабочем столе).%nДругие компьютеры и телефоны в Wi-Fi СТО — адрес внизу «Настроек» CRM.%n%nДанные и копии: C:\ProgramData\CRM-STO — при обновлении и удалении программы они остаются.

[Code]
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
      Http.Open('GET', 'http://localhost:8810/login', False);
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
