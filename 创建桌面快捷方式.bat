@echo off
chcp 936 >nul
setlocal EnableExtensions
for %%I in ("%~dp0.") do set "ROOT=%%~fI"
set "PY=%ROOT%\.venv\Scripts\python.exe"
if not exist "%PY%" set "PY="
if not defined PY for /f "delims=" %%i in ('py -3 -c "import sys;print(sys.executable)" 2^>nul') do set "PY=%%i"
if not defined PY for /f "delims=" %%i in ('python -c "import sys;print(sys.executable)" 2^>nul') do set "PY=%%i"
if not defined PY (
    echo.
    echo [错误] 未找到 Python，请先按 README「安装」一节创建 .venv 环境。
    echo.
    pause
    exit /b 1
)
cd /d "%ROOT%"
"%PY%" -m fit_overlay --project "%ROOT%" shortcut
echo.
pause
