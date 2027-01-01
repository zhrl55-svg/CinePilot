@echo off
setlocal

powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0backup_cinepilot.ps1" -ProjectRoot "%~dp0.."
if errorlevel 1 (
    echo.
    echo Backup did not finish. Review the message above.
    pause
    exit /b 1
)

pause
endlocal
