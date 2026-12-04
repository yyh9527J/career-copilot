@echo off
chcp 65001 >nul
setlocal

REM ===== Career Copilot Web 启动脚本 =====
REM 使用前请先：pip install -r requirements.txt 和 pip install -e .
REM 并复制 .env.example 为 .env 填入密钥

cd /d "%~dp0"

REM 检查 .env 是否存在
if not exist ".env" (
    echo [警告] 未找到 .env 文件，正在从 .env.example 复制...
    copy .env.example .env
    echo [提示] 请编辑 .env 填写 API Key 后重新运行
    pause
    exit /b 1
)

REM 检查 uvicorn 是否安装
where uvicorn >nul 2>&1
if errorlevel 1 (
    echo [错误] 未找到 uvicorn，请先运行: pip install -r requirements.txt
    pause
    exit /b 1
)

REM 从 .env 读取端口（默认 8010）
for /f "tokens=1,2 delims==" %%a in ('findstr /b "APP_PORT" .env') do set "APP_PORT=%%b"
if "%APP_PORT%"=="" set "APP_PORT=8010"

echo ========================================
echo   Career Copilot - Web 模式启动中...
echo   访问地址: http://127.0.0.1:%APP_PORT%
echo   按 Ctrl+C 停止服务
echo ========================================
echo.

uvicorn web.main:app --host 127.0.0.1 --port %APP_PORT% --reload

pause
