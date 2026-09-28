@echo off
rem === WebApp fork: start server (if needed) + open browser ===
set "ZK_HOME=%~dp0zk"
curl -s -o nul -m 2 http://127.0.0.1:8088/
if errorlevel 1 (
  start "" /min cmd /c "cd /d %~dp0webapp && python -m uvicorn server:app --host 127.0.0.1 --port 8088"
  timeout /t 3 /nobreak >nul
)
start "" http://127.0.0.1:8088/
