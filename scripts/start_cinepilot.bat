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

REM ---------- Local release mode: one backend process serves the built UI ----------
if not exist "%FRONTEND_DIR%\dist\index.html" goto dev_mode

netstat -ano | findstr /R /C:":8000 .*LISTENING" >nul
if not errorlevel 1 (
    powershell -NoProfile -Command "try { $h = Invoke-RestMethod -Uri 'http://127.0.0.1:8000/api/v1/health' -TimeoutSec 2; $p = Invoke-WebRequest -UseBasicParsing -Uri 'http://127.0.0.1:8000/' -TimeoutSec 2; if ($h.service -eq 'cinepilot-api' -and $p.Content -match '/assets/') { exit 0 } } catch {}; exit 1" >nul 2>&1
    if not errorlevel 1 (
        powershell -NoProfile -ExecutionPolicy Bypass -File "%ROOT%\scripts\check_cinepilot_backend.ps1" >nul 2>&1
        if errorlevel 1 goto stale_backend
        echo [1/2] CinePilot local service is already running - reusing it.
        goto local_release_ready
    )
    echo       Port 8000 is occupied by another service; switching to development mode.
    goto dev_mode
)

echo [1/2] Checking local database schema...
pushd "%BACKEND_DIR%" >nul
"%PY%" -m alembic upgrade head
if errorlevel 1 (
    popd >nul
    echo [ERROR] Database migration failed. Your database was not intentionally removed.
    popd >nul & pause & exit /b 1
)
popd >nul

echo       Launching CinePilot local service - http://127.0.0.1:8000 ...
start "CinePilot Local" /D "%BACKEND_DIR%" cmd /c ""%PY%" -m app.serve --host 127.0.0.1 --port 8000"

:local_release_ready
echo [2/2] Waiting for CinePilot to become ready...
set /a LOCAL_TRIES=0

:local_release_wait
set /a LOCAL_TRIES+=1
powershell -NoProfile -Command "try { $r = Invoke-WebRequest -UseBasicParsing -Uri 'http://127.0.0.1:8000/' -TimeoutSec 2; if ($r.StatusCode -eq 200) { exit 0 } } catch {}; exit 1" >nul 2>&1
if not errorlevel 1 goto local_release_open
if %LOCAL_TRIES% GEQ 30 (
    echo [ERROR] CinePilot did not become ready. Check the CinePilot Local window.
    popd >nul & pause & exit /b 1
)
timeout /t 1 /nobreak >nul
goto local_release_wait

:local_release_open
echo       Opening http://127.0.0.1:8000 ...
start "" "http://127.0.0.1:8000"
echo.
echo  CinePilot is running locally. Use stop_cinepilot.bat or the UI to stop it safely.
echo  Local generation still requires your own ComfyUI or tela installation.
echo.
popd >nul
endlocal
exit /b 0

:dev_mode
echo       No built UI found; starting the development servers.

REM ---------- 1. Backend uvicorn (:8000) ----------
netstat -ano | findstr /R /C:":8000 .*LISTENING" >nul
if not errorlevel 1 (
    powershell -NoProfile -ExecutionPolicy Bypass -File "%ROOT%\scripts\check_cinepilot_backend.ps1" >nul 2>&1
    if errorlevel 1 goto stale_backend
    echo [1/3] Port 8000 is already listening - reusing existing backend.
    goto backend_done
)

echo [1/3] Checking database schema - alembic upgrade head...
pushd "%BACKEND_DIR%" >nul
"%PY%" -m alembic upgrade head
popd >nul

echo       Launching FastAPI backend in a separate window - http://127.0.0.1:8000 ...
start "CinePilot Backend 8000" /D "%BACKEND_DIR%" cmd /c ""%PY%" -m app.serve --host 127.0.0.1 --port 8000"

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
echo  Done! Use stop_cinepilot.bat to stop the backend; close the frontend window separately.
echo  For video generation, start ComfyUI LTX-2.5 or tela H3 inside the UI page.
echo.
popd >nul
endlocal
exit /b 0

:stale_backend
echo [ERROR] Port 8000 is occupied by an older or incompatible backend.
echo Stop the original CinePilot backend in its console with Ctrl+C, then run this launcher again.
popd >nul
pause
exit /b 1
