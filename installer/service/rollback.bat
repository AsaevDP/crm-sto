@echo off
chcp 65001 >nul
rem 09.12.2026: «Пуск → CRM СТО → Откатить обновление». Останавливает CRM и возвращает базу из копии
rem «перед обновлением». После этого поставьте ПРЕЖНЮЮ версию (её CRM-STO-Setup-….exe) — она запустит CRM.
net session >nul 2>&1
if errorlevel 1 (
  powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -Verb RunAs"
  exit /b
)
cd /d "%~dp0.."
echo.
echo  Откат обновления CRM СТО
echo  1) CRM будет остановлена
echo  2) база вернётся из копии «перед обновлением» (текущая база тоже сохранится)
echo  3) потом поставьте прежнюю версию программы — она запустит CRM
echo.
choice /c YN /n /m "Продолжить? Y = да, N = нет: "
if errorlevel 2 exit /b
"%~dp0CRM-STO-service.exe" stop
sc config CRM-STO start= demand >nul
set CRM_PROD=1
set CRM_DATA_DIR=%ProgramData%\CRM-STO
"%~dp0..\python\python.exe" -m app.rollback
echo.
echo  Готово. Теперь запустите установщик ПРЕЖНЕЙ версии (CRM-STO-Setup-....exe).
pause
