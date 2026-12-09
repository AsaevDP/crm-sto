@echo off
rem 10.12.2026: Start menu "CRM STO -> Vernut kopiyu bazy". ONLY ASCII in this file (cmd.exe breaks on Russian
rem letters in .bat). Russian text and questions are in app/restore_db.py. Needs Windows administrator rights.
net session >nul 2>&1
if errorlevel 1 (
  powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -Verb RunAs"
  exit /b
)
cd /d "%~dp0.."
set CRM_PROD=1
set "CRM_DATA_DIR=%ProgramData%\CRM-STO"
set PYTHONUTF8=1
set PYTHONIOENCODING=utf-8
"%~dp0..\python\python.exe" -m app.restore_db --service "%~dp0CRM-STO-service.exe"
pause
