@echo off
cd /d "%~dp0"

echo ============================================================
echo   语雀加密文档获取工具
echo   （语雀文档设了密码，且平台禁止下载与复制，
echo     本工具自动帮你获取；不支持多开）
echo ============================================================
echo.

echo [步骤 1/4] 正在检查 Python 环境...
set "PY="
where py >nul 2>nul && set "PY=py"
if not defined PY (
  where python >nul 2>nul && set "PY=python"
)
if not defined PY (
  where python3 >nul 2>nul && set "PY=python3"
)
if not defined PY (
  if exist "%USERPROFILE%\.workbuddy\binaries\python\versions\3.13.12\python.exe" (
    set "PY=%USERPROFILE%\.workbuddy\binaries\python\versions\3.13.12\python.exe"
  )
)
if not defined PY (
  echo [错误] 未找到 Python。请先安装 Python 3.10 以上版本，
  echo        安装时务必勾选 “Add to PATH”。
  echo        下载地址：https://www.python.org/downloads/
  goto :keepopen
)

echo [步骤 2/4] 准备运行环境（虚拟环境）...
if not exist ".venv\Scripts\python.exe" (
  echo   首次运行：正在创建虚拟环境并安装依赖，请稍候（可能需几分钟）...
  "%PY%" -m venv .venv
  call ".venv\Scripts\activate.bat"
  python -m pip install --upgrade pip
  python -m pip install -r requirements.txt
  python -m playwright install chromium
  echo   依赖安装完成。
) else (
  echo   已存在虚拟环境，直接复用。
)

echo [步骤 3/4] 检查是否已在运行（本工具不支持多开）...
set "RUNNING=0"
netstat -ano 2>nul | findstr ":8765" >nul && set "RUNNING=1"
if "%RUNNING%"=="1" (
  echo   检测到已有实例在运行，直接打开已有界面。
  goto :openexisting
)

echo [步骤 4/4] 启动服务并自动打开浏览器界面...
set "YUQUE_AUTOBROWSE=0"
start "" /min cmd /c "ping -n 4 127.0.0.1 >nul & start http://127.0.0.1:8765/"
echo.
echo   服务器已启动，浏览器界面即将自动打开。
echo   本窗口保持打开；需要停止服务时按 Ctrl+C。
echo ============================================================
".venv\Scripts\python.exe" server.py --port 8765
echo 服务已停止。
goto :keepopen

:openexisting
start "" "http://127.0.0.1:8765/"
echo   已为你打开已有的界面窗口。
echo   按任意键关闭本启动窗口（后台服务仍在运行）。
echo ============================================================
goto :keepopen

:keepopen
pause
