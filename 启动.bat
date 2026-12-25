@echo off
chcp 936 >nul
setlocal EnableExtensions
set ROOT=%~dp0
set "PY="
if defined FIT_OVERLAY_PYTHON set "PY=%FIT_OVERLAY_PYTHON%"
if not defined PY if exist "%ROOT%.venv\Scripts\python.exe" set "PY=%ROOT%.venv\Scripts\python.exe"
if not defined PY if exist "%USERPROFILE%\.workbuddy\binaries\python\envs\default\Scripts\python.exe" set "PY=%USERPROFILE%\.workbuddy\binaries\python\envs\default\Scripts\python.exe"
if not defined PY for /f "delims=" %%i in ('py -3 -c "import sys;print(sys.executable)" 2^>nul') do set "PY=%%i"
if not defined PY for /f "delims=" %%i in ('python -c "import sys;print(sys.executable)" 2^>nul') do set "PY=%%i"
if not defined PY (
    echo.
    echo [错误] 未找到 Python，请安装 Python 3.10+ 并加入 PATH，
    echo        或在本目录创建 .venv 虚拟环境后重试。
    echo.
    pause
    exit /b 1
)
set PYTHONUTF8=1
set PYTHONPATH=%ROOT%src;%PYTHONPATH%
cd /d "%ROOT%"

if not "%~1"=="" (
    "%PY%" -m fit_overlay %*
    echo.
    pause
    exit /b
)

:GUI
"%PY%" -m fit_overlay --project "%ROOT%" gui
goto MENU
:MENU
set "choice="
cls
echo ====================================================
echo    fit-overlay   跑步视频数据叠加工具
echo ====================================================
echo    [1] 图形界面（推荐：文件选择 / 实时预览 / 一键处理）
echo    [2] 一键全流程（对齐 + 图层 + 进度条 + 字幕 + 合成）
echo    [3] 仅对齐校验（视频 + FIT，出校验帧）
echo    [4] 仅数据图层（视频 + FIT，透明 mov）
echo    [5] 仅字幕（视频，SRT / ASS）
echo    [6] 仅进度条（视频，透明 mov）
echo    [7] 合成（视频 + 图层 mov）
echo    [0] 退出
echo ----------------------------------------------------
set "choice="
set /p choice=请选择:
if errorlevel 1 exit /b
if "%choice%"=="1" goto GUI
if "%choice%"=="2" goto ALL
if "%choice%"=="3" goto ALIGN
if "%choice%"=="4" goto OVERLAY
if "%choice%"=="5" goto SUBS
if "%choice%"=="6" goto PROGRESS
if "%choice%"=="7" goto COMPOSITE
if "%choice%"=="0" exit /b
echo 无效选择，请重新输入
pause
goto MENU

:ASKV
set "VID="
set /p VID=视频文件名（放在 视频\ 目录，如 run.mp4）:
if errorlevel 1 exit /b
if "%VID%"=="" goto MENU
set "VID=%VID:"=%"
exit /b

:ASKVF
call :ASKV
set "FIT="
set /p FIT=FIT 文件名（放在 数据\ 目录，如 run.fit）:
if errorlevel 1 exit /b
if "%FIT%"=="" goto MENU
set "FIT=%FIT:"=%"
exit /b

:ALL
call :ASKVF
set "OFF="
set /p OFF=偏移秒数（留空 = 自动对齐）:
if errorlevel 1 exit /b
if not "%OFF%"=="" set "OFF=--offset %OFF:"=%"
set "SC="
set /p SC=生成字幕？(y/N):
if errorlevel 1 exit /b
if /i "%SC%"=="y" (set SC=--subs) else (set SC=)
set "PG="
set /p PG=加进度条？(y/N):
if errorlevel 1 exit /b
if /i "%PG%"=="y" (set PG=--progress --progress-mode distance) else (set PG=)
"%PY%" -m fit_overlay --project "%ROOT%" all "%VID%" "%FIT%" %OFF% %SC% %PG%
echo.
pause
goto MENU

:ALIGN
call :ASKVF
"%PY%" -m fit_overlay --project "%ROOT%" align "%VID%" "%FIT%" --preview 60
echo.
pause
goto MENU

:OVERLAY
call :ASKVF
"%PY%" -m fit_overlay --project "%ROOT%" overlay "%VID%" "%FIT%" --fps 1
echo.
pause
goto MENU

:SUBS
call :ASKV
"%PY%" -m fit_overlay --project "%ROOT%" subs "%VID%"
echo.
pause
goto MENU

:PROGRESS
call :ASKV
set "FIT="
set /p FIT=FIT 文件名（留空 = 时间模式进度条）:
if errorlevel 1 exit /b
if "%FIT%"=="" goto PROGT
set "FIT=%FIT:"=%"
"%PY%" -m fit_overlay --project "%ROOT%" progress "%VID%" --fit "%FIT%" --mode distance --label distance
echo.
pause
goto MENU
:PROGT
"%PY%" -m fit_overlay --project "%ROOT%" progress "%VID%" --mode time
echo.
pause
goto MENU

:COMPOSITE
call :ASKV
set "LAYERS="
set /p LAYERS=图层文件名（可多个，空格分隔，放在 图层\ 目录）:
if errorlevel 1 exit /b
if "%LAYERS%"=="" goto MENU
set "OUT="
set /p OUT=输出文件名（放在 素材\ 目录，如 final.mp4）:
if errorlevel 1 exit /b
if "%OUT%"=="" goto MENU
set "OUT=%OUT:"=%"
set "BS="
set /p BS=烧录字幕的 ASS 文件（留空跳过）:
if errorlevel 1 exit /b
if not "%BS%"=="" set "BS=--burn-subs %BS:"=%"
"%PY%" -m fit_overlay --project "%ROOT%" composite "%VID%" --layers %LAYERS% --out "%OUT%" %BS%
echo.
pause
goto MENU
