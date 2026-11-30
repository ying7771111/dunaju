@echo off
rem 本地启动（SQLite，零依赖）。服务器部署请看 deploy\宝塔部署指南.md
cd /d "%~dp0"
where py >nul 2>nul
if %errorlevel%==0 (
  py -3 server.py --open
) else (
  python server.py --open
)
pause
