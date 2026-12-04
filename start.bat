@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

where bash >nul 2>nul
if errorlevel 1 (
  echo [Gether] 未找到 bash，请先安装 Git for Windows。
  echo          安装后再双击本文件，或在 Git Bash 执行：bash scripts/start_all.sh
  pause
  exit /b 1
)

bash -c "sed -i 's/\r$//' scripts/*.sh .githooks/* 2>/dev/null"
bash scripts/start_all.sh %*
if errorlevel 1 (
  echo.
  echo [Gether] 启动失败，请查看上面的错误信息。
  pause
  exit /b 1
)

if /i "%1"=="check" exit /b 0
if /i "%1"=="status" exit /b 0
if /i "%1"=="stop" exit /b 0

echo.
echo [Gether] 启动完成，浏览器已打开。关闭本窗口不会停止服务。
echo   停止服务: bash scripts/start_all.sh stop
pause
