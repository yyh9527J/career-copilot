@echo off
chcp 65001 >nul
setlocal

REM ===== Career Copilot CLI 启动脚本 =====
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

REM 检查是否安装
where career-copilot >nul 2>&1
if errorlevel 1 (
    echo [提示] 未检测到 career-copilot 命令，直接用 python 运行 cli.py
    set "CMD=python cli.py"
) else (
    set "CMD=career-copilot"
)

echo ========================================
echo   Career Copilot - CLI 模式
echo.
echo   用法示例：
echo     %CMD% "想找广州的 Java 后端校招" --profile profile.txt
echo     %CMD% "Python 后端实习" --profile profile.txt --json
echo.
echo   参数说明：
echo     --profile       用户背景文本文件（必填）
echo     --projects      项目地址列表（可选）
echo     --template      简历模板文件（可选）
echo     --keywords      已确认关键词（可选，跳过自动解读）
echo     --limit         搜索结果条数（可选）
echo     --freshness     时间范围 noLimit/oneDay/oneWeek/oneMonth/oneYear
echo     --output        输出目录（默认 exports/cli）
echo     --json          以 JSON 输出完整结果
echo ========================================
echo.

if "%~1"=="" (
    echo 请传入求职描述作为第一个参数
    echo.
    echo 示例: %CMD% "想找广州的 Java 后端校招" --profile profile.txt
    pause
    exit /b 1
)

%CMD% %*

pause
