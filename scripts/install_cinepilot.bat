@echo off
setlocal

echo Preparing CinePilot local environment...
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0install_cinepilot.ps1" -ProjectRoot "%~dp0.."
if errorlevel 1 (
    echo.
    echo Setup did not finish. Review the message above and fix the reported item.
    pause
    exit /b 1
)

echo.
echo Setup is ready. You can now run start_cinepilot.bat.
pause
endlocal
