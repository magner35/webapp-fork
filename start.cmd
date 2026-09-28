@echo off
rem === WebApp fork (Python/FastAPI, port 8088) ===
set "ZK_HOME=%~dp0zk"
rem set "LO_HOME=C:\Program Files\LibreOffice"
rem set "SEVENZIP=C:\Program Files\7-Zip\7z.exe"
rem set "PROLIV_ROOTS=Z:\Dir1;Z:\Dir2"
cd /d "%~dp0webapp"
python -m uvicorn server:app --host 127.0.0.1 --port 8088
pause
