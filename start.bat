@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

set "VENV_PYTHON=.venv\Scripts\python.exe"
set "INSTALL_DEPS="

if not exist "%VENV_PYTHON%" (
    echo [初始化] 正在创建 Python 虚拟环境...
    where python >nul 2>&1
    if errorlevel 1 (
        echo [错误] 未找到 Python，请先安装 Python 3.11 或更高版本。
        goto :error
    )
    python -m venv .venv
    if errorlevel 1 (
        echo [错误] 虚拟环境创建失败。
        goto :error
    )
    set "INSTALL_DEPS=1"
)

"%VENV_PYTHON%" -c "import sys; raise SystemExit(sys.version_info < (3, 11))" >nul 2>&1
if errorlevel 1 (
    echo [错误] Career Copilot 需要 Python 3.11 或更高版本。
    goto :error
)

if not defined INSTALL_DEPS (
    "%VENV_PYTHON%" -c "import fastapi, uvicorn, langchain_core, langchain_openai, langgraph, openpyxl, docx, pdfplumber, reportlab" >nul 2>&1
    if errorlevel 1 set "INSTALL_DEPS=1"
)

if defined INSTALL_DEPS (
    echo [初始化] 正在安装或补齐项目依赖...
    "%VENV_PYTHON%" -m pip install -r requirements.txt
    if errorlevel 1 (
        echo [错误] 依赖安装失败，请检查网络和 pip 输出。
        goto :error
    )
)

if not exist ".env" (
    copy /y ".env.example" ".env" >nul
    echo [提示] 已生成 .env。未配置密钥时将使用离线演示数据，可稍后在页面右上角填写。
)

set "APP_HOST="
set "APP_PORT="
for /f "tokens=1,2 delims==" %%a in ('findstr /b /i "APP_HOST=" .env') do set "APP_HOST=%%b"
for /f "tokens=1,2 delims==" %%a in ('findstr /b /i "APP_PORT=" .env') do set "APP_PORT=%%b"
if not defined APP_HOST set "APP_HOST=127.0.0.1"
if not defined APP_PORT set "APP_PORT=8010"

set "RELOAD="
if /i "%~1"=="--reload" set "RELOAD=--reload"

set "BROWSER_HOST=%APP_HOST%"
if "%APP_HOST%"=="0.0.0.0" set "BROWSER_HOST=127.0.0.1"
set "BROWSER_URL=http://%BROWSER_HOST%:%APP_PORT%"

echo ========================================
echo   Career Copilot Web
echo   访问地址: %BROWSER_URL%
echo   按 Ctrl+C 停止服务
echo ========================================
echo.
echo   正在打开浏览器... 若未自动弹出，请手动复制上面的地址到浏览器访问。
echo.

rem 等待服务起来后自动打开默认浏览器（后台执行，不阻塞日志窗口）
start "" /b powershell -NoProfile -WindowStyle Hidden -Command "Start-Sleep -Seconds 3; Start-Process '%BROWSER_URL%'"

"%VENV_PYTHON%" -m uvicorn web.main:app --host "%APP_HOST%" --port "%APP_PORT%" %RELOAD%
if errorlevel 1 goto :error
exit /b 0

:error
echo.
pause
exit /b 1
