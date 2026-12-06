@echo off
chcp 65001 >nul
cd /d "%~dp0"

REM 零 Key 演示模式：固定 3 个演示岗位，不访问模型和真实搜索。
REM 普通模式请继续使用 start.bat。
set "DEMO_MODE=1"
call "%~dp0start.bat"
