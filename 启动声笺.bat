@echo off
rem 启动本机服务并自动用 Microsoft Edge 打开声笺。
cd /d "%~dp0"

if exist "%~dp0.venv\Scripts\pythonw.exe" (
  start "" "%~dp0.venv\Scripts\pythonw.exe" "%~dp0server.py"
  exit /b
)

where pythonw >nul 2>nul
if errorlevel 1 (
  start "" msedge "%~dp0index.html"
  exit /b
)

start "" pythonw "%~dp0server.py"
