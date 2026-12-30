@echo off
setlocal EnableExtensions

REM ============================================================
REM  CinePilot One-Click Launcher (Backend :8000 + Frontend :5173)
REM  Works from D:\CinePilot\scripts\ or copied directly to Desktop.
REM  ComfyUI / tela are NOT started automatically; start them inside UI.
REM ============================================================

set "ROOT=%~dp0.."
if not exist "%ROOT%\backend\app\main.py" set "ROOT=D:\CinePilot"
pushd "%ROOT%" >nul 2>&1
if errorlevel 1 (
    echo [ERROR] CinePilot folder not found: D:\CinePilot
    pause
    exit /b 1
)
set "ROOT=%CD%"
set "BACKEND_DIR=%ROOT%\backend"
set "FRONTEND_DIR=%ROOT%\frontend"
set "PY=%BACKEND_DIR%\.venv\Scripts\python.exe"

echo.
echo  ====================================================
echo    CinePilot AI Director Studio - Starting up...
echo  ====================================================
echo  Project root: %ROOT%

if not exist "%PY%" (
    echo [ERROR] Backend venv python not found: %PY%
    echo Please create .venv in backend and install requirements.txt first.
    popd >nul & pause & exit /b 1
)

REM ---------- 1. Backend uvicorn (:8000) ----------
netstat -ano | findstr /R /C:":8000 .*LISTENING" >nul
if not errorlevel 1 (
    echo [1/3] Port 8000 is already listening - reusing existing backend.
    goto backend_done
)

echo [1/3] Checking database schema - alembic upgrade head...
pushd "%BACKEND_DIR%" >nul
"%PY%" -m alembic upgrade head
popd >nul

echo       Launching FastAPI backend in a separate window - http://127.0.0.1:8000 ...
start "CinePilot Backend 8000" /D "%BACKEND_DIR%" cmd /k ""%PY%" -m uvicorn app.main:app --host 127.0.0.1 --port 8000"

:backend_done

REM ---------- 2. Frontend Vite (:5173) ----------
netstat -ano | findstr /R /C:":5173 .*LISTENING" >nul
if not errorlevel 1 (
    echo [2/3] Port 5173 is already listening - reusing existing frontend.
    goto frontend_done
)

where npm >nul 2>nul
if errorlevel 1 (
    echo [ERROR] npm was not found in PATH. Please install Node.js first.
    popd >nul & pause & exit /b 1
)

if exist "%FRONTEND_DIR%\node_modules" goto npm_ready
echo       First run: installing frontend packages - npm install...
pushd "%FRONTEND_DIR%" >nul
call npm install
popd >nul

:npm_ready
echo       Launching Vite frontend in a separate window - http://127.0.0.1:5173 ...
start "CinePilot Frontend 5173" /D "%FRONTEND_DIR%" cmd /k "npm run dev -- --port 5173 --host 127.0.0.1"

:frontend_done

REM ---------- 3. Wait until healthy and open browser ----------
echo [3/3] Waiting for backend and frontend to become ready...
set /a TRIES=0

:wait_loop
set /a TRIES+=1
powershell -NoProfile -Command "try { $r = Invoke-WebRequest -UseBasicParsing -Uri 'http://127.0.0.1:8000/api/v1/health' -TimeoutSec 2; $f = Invoke-WebRequest -UseBasicParsing -Uri 'http://127.0.0.1:5173/' -TimeoutSec 2; if ($r.StatusCode -eq 200 -and $f.StatusCode -eq 200) { exit 0 } } catch {}; exit 1" >nul 2>&1
if not errorlevel 1 goto open_browser
if %TRIES% GEQ 30 (
    echo [WARN] Timed out waiting - opening browser anyway. Refresh the page in a few seconds if needed.
    goto open_browser
)
timeout /t 1 /nobreak >nul
goto wait_loop

:open_browser
echo       Opening browser at http://127.0.0.1:5173 ...
start "" "http://127.0.0.1:5173"
echo.
echo  Done! Close the CinePilot Backend and CinePilot Frontend windows to stop.
echo  For video generation, start ComfyUI LTX-2.5 or tela H3 inside the UI page.
echo.
popd >nul
endlocal
exit /b 0
