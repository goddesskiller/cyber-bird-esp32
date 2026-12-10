@echo off
chcp 65001 >nul
cd /d "%~dp0\.."
echo ============================================
echo   赛博鸟叫 BirdNET HTTP 后端服务 (端口 8000)
echo ============================================
echo.
echo 正在启动服务，请保持本窗口开启...
echo 浏览器可打开 http://127.0.0.1:8000 进行测试
echo.
.\.venv\Scripts\python.exe -m uvicorn server.birdnet_server:app --host 0.0.0.0 --port 8000
pause
