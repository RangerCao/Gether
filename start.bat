@echo off
chcp 65001 >nul
setlocal EnableExtensions
cd /d "%~dp0"

rem Never trust "where bash": WindowsApps\bash.exe is the WSL launcher.
set "BASH_EXE="
for %%B in (
  "%ProgramFiles%\Git\bin\bash.exe"
  "%ProgramFiles(x86)%\Git\bin\bash.exe"
  "%LOCALAPPDATA%\Programs\Git\bin\bash.exe"
  "D:/Program Files/Git/bin/bash.exe"
) do (
  if not defined BASH_EXE if exist "%%~B" set "BASH_EXE=%%~B"
)
if not defined BASH_EXE (
  for /f "delims=" %%B in ('where bash 2^>nul ^| findstr /v /i "WindowsApps System32"') do (
    if not defined BASH_EXE set "BASH_EXE=%%~B"
  )
)
if not defined BASH_EXE (
  echo [Gether] Git Bash not found. Install Git for Windows first:
  echo          https://git-scm.com/download/win
  pause
  exit /b 1
)

if not exist ".run" mkdir ".run"

rem Always run a LF copy, so CRLF checkouts can never break bash.
"%BASH_EXE%" -c "tr -d '\r' < scripts/start_all.sh > .run/start_all.lf.sh"
if errorlevel 1 (
  echo [Gether] Failed to prepare the start script.
  pause
  exit /b 1
)

echo [Gether] Git Bash: %BASH_EXE%
"%BASH_EXE%" .run/start_all.lf.sh %*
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
