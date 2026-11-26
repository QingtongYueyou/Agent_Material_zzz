@echo off
setlocal
if not exist "%~dp0.venv\Scripts\python.exe" (
    echo Demo environment missing. Please follow demo/README.md first.
    pause
    exit /b 1
)
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0start.ps1" %*
if errorlevel 1 pause
endlocal
