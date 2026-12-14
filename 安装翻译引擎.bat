@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

where python >nul 2>nul
if errorlevel 1 (
  echo.
  echo 未找到 Python。请先安装 Python 3.10 或更高版本，再运行本脚本。
  echo 下载地址：https://www.python.org/downloads/
  echo.
  pause
  exit /b 1
)

if not exist "%~dp0.venv\Scripts\python.exe" (
  echo 正在创建独立的运行环境...
  python -m venv "%~dp0.venv"
  if errorlevel 1 (
    echo.
    echo 创建运行环境失败。
    pause
    exit /b 1
  )
)

echo 正在安装本地翻译运行库（ONNX Runtime）...
"%~dp0.venv\Scripts\python.exe" -m pip install --upgrade pip
"%~dp0.venv\Scripts\python.exe" -m pip install -r "%~dp0requirements.txt"
if errorlevel 1 (
  echo.
  echo 安装失败。请检查网络后重试。
  pause
  exit /b 1
)

echo.
echo 安装完成。现在可以双击「启动声笺.bat」开始使用。
echo.
pause
