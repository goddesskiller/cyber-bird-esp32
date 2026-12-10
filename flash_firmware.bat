@echo off
chcp 65001 >nul
cd /d "%~dp0\esp32-perch"
set GIT_CONFIG_COUNT=2
set GIT_CONFIG_KEY_0=http.proxy
set GIT_CONFIG_VALUE_0=
set GIT_CONFIG_KEY_1=https.proxy
set GIT_CONFIG_VALUE_1=

echo ========================================================
echo   赛博鸟叫（PERCH 双模式版）一键编译并烧录到 ESP32-S3
echo ========================================================
echo.
echo 请先确认：
echo   1. 已在 esp32-perch\include\perch_user_config.h 中填好 iPhone 热点和后端地址
echo   2. 已用支持数据传输的 Type-C 线将微雪 2.16 开发板连接到电脑
echo   3. 若自动烧录失败，请按住板子上的 BOOT 键重新插拔 USB 再松开
echo.
..\.venv\Scripts\pio.exe run -e waveshare-amoled-2-16 -t upload
echo.
if %errorlevel% equ 0 (
    echo [成功] 固件烧录完成！可按下面提示查看串口日志，或直接关闭窗口。
) else (
    echo [失败] 请检查数据线、驱动或是否已进入 BOOT 下载模式。
)
pause
