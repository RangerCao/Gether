@echo off
setlocal EnableExtensions
cd /d "%~dp0"
set MSYS_NO_PATHCONV=1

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
  echo [Gether] Git Bash not found. Install Git for Windows first.
  pause
  exit /b 1
)

if not exist ".run" mkdir ".run"
"%BASH_EXE%" -c "tr -d '\r' < scripts/start_demo.sh > .run/start_demo.lf.sh"
if errorlevel 1 (
  echo [Gether] Failed to prepare the demo script.
  pause
  exit /b 1
)
"%BASH_EXE%" .run/start_demo.lf.sh start

if errorlevel 1 (
  echo.
  echo [Gether] Start failed. See .run\logs.
)
pause
