@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo ============================================
echo  夏以昼 · 聊天页
echo  本窗口不要关，关了页面就打不开了
echo ============================================
echo.
echo 配置会被记住：设置里填一次，存在 config.json
echo.
start "" http://127.0.0.1:8123/index.html
python proxy.py --port 8123
pause
