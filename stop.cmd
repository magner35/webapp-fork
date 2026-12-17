@echo off
chcp 1251 >nul
title Остановка WebApp (порт 8088)
set FOUND=0
for /f "tokens=5" %%p in ('netstat -ano ^| findstr /C:":8088 " ^| findstr "LISTENING"') do (
    set /a FOUND+=1
    echo Завершаю процесс сервера PID %%p ...
    taskkill /F /T /PID %%p >nul 2>nul
)
if %FOUND%==0 echo Сервер не запущен ^(порт 8088 свободен^).
if %FOUND% GTR 0 echo [OK] Сервер остановлен.
ping -n 4 127.0.0.1 >nul
