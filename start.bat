@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

where bash >nul 2>nul
if errorlevel 1 (
  echo [Gether] bash not found. Install Git for Windows first.
  pause
  exit /b 1
)

if not exist ".run" mkdir ".run"

rem Always run a LF copy, so CRLF checkouts can never break bash.
bash -c "tr -d '\r' < scripts/start_all.sh > .run/start_all.lf.sh"
if errorlevel 1 (
  echo [Gether] Failed to prepare the start script.
  pause
  exit /b 1
)

bash .run/start_all.lf.sh %*
if errorlevel 1 (
  echo.
  echo [Gether] Start failed. See .run\logs and docker logs gether-gov-test.
  pause
  exit /b 1
)

if /i "%1"=="check" exit /b 0
if /i "%1"=="status" exit /b 0
if /i "%1"=="stop" exit /b 0

echo.
echo [Gether] Started. Browser: http://localhost:5173
echo   Stop: bash scripts/start_all.sh stop
pause
