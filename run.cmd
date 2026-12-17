@echo off
chcp 1251 >nul
title WebApp fork (Python/FastAPI, порт 8088)

echo === WebApp fork: проверка окружения ===
echo.

rem --- 1. Python ---
where python >nul 2>nul
if errorlevel 1 (
    echo [ОШИБКА] Python не найден в PATH.
    echo    Установи Python 3.10+ с python.org и отметь галочку "Add python.exe to PATH".
    echo    После установки запусти install-python.bat из этой папки.
    goto :fail
)
for /f "tokens=*" %%v in ('python --version 2^>^&1') do echo [OK] %%v

rem --- 2. Библиотеки ---
python -c "import fastapi, uvicorn, httpx, pymssql, xlrd, pypdf, PIL, pikepdf, minimalmodbus, serial" >nul 2>nul
if errorlevel 1 (
    echo [ОШИБКА] Не хватает библиотек Python.
    echo    Запусти install-python.bat из этой папки и посмотри, какая установка падает.
    echo    Или вручную: python -m pip install -r "%~dp0requirements.txt"
    goto :fail
)
echo [OK] Библиотеки Python на месте

rem --- 3. Секреты SQL ---
if not exist "%~dp0webapp\config_local.py" (
    echo [ОШИБКА] Нет файла webapp\config_local.py - там пароль SQL и настройки.
    echo    Файл хранится в git. Восстанови его:
    echo       git checkout -- webapp/config_local.py
    echo    ^(или скопируй из шаблона webapp\config_local.example.py и заполни^).
    echo    После этого запусти этот файл снова.
    goto :fail
)
echo [OK] config_local.py на месте

rem --- 4. Токен МойСклад ---
if not exist "%~dp0zk\skills\moysklad\token.txt" (
    echo [ВНИМАНИЕ] Нет zk\skills\moysklad\token.txt - токен МойСклад.
    echo    МойСклад работать не будет ^(остальное - да^).
    echo    Токен: МойСклад - Настройки - Интеграции - API, или попроси у коллег.
    echo    Вставить токен можно и позже через меню "Настройки" в интерфейсе.
)

rem --- 5. Переменные окружения ---
set "ZK_HOME=%~dp0zk"
if "%LO_HOME%"=="" set "LO_HOME=C:\Program Files\LibreOffice"
if "%SEVENZIP%"=="" set "SEVENZIP=C:\Program Files\7-Zip\7z.exe"
echo [OK] ZK_HOME=%ZK_HOME%

rem --- 6. Запуск сервера ---
cd /d "%~dp0webapp"

rem --- освобождение порта 8088: завершить старый сервер автоматически ---
set FOUND=0
for /f "tokens=5" %%p in ('netstat -ano ^| findstr /C:":8088 " ^| findstr "LISTENING"') do (
    set /a FOUND+=1
    echo [OK] Порт 8088 занят процессом PID %%p - завершаю его и запускаю сервер заново...
    taskkill /F /T /PID %%p >nul 2>nul
)
if %FOUND% GTR 0 (
    rem пауза, чтобы сокет успел освободиться
    ping -n 2 127.0.0.1 >nul
)
echo Запуск сервера в фоне - без окна...
wscript //nologo "%~dp0webapp\server_bg.vbs"

echo Ожидание старта сервера...
ping -n 9 127.0.0.1 >nul
set UP=0
netstat -ano | findstr /C:":8088 " | findstr "LISTENING" >nul 2>nul
if not errorlevel 1 set UP=1

if "%UP%"=="1" (
    echo [OK] Сервер работает в фоне: http://127.0.0.1:8088
    echo Лог сервера: %TEMP%\webapp_fork.log
    echo Остановить: stop.cmd.  Обновление: кнопка "Обновить" в интерфейсе
    start "" "http://127.0.0.1:8088/"
    ping -n 6 127.0.0.1 >nul
) else (
    echo [ОШИБКА] Сервер не поднялся за 8 секунд. Последние строки лога:
    echo ------------------------------------------------------------
    powershell -NoProfile -Command "Get-Content \"$env:TEMP\webapp_fork.log\" -Tail 15"
    echo ------------------------------------------------------------
    pause
)
goto :end

:fail
echo.
pause

:end
rem окно закрывается само; сервер продолжает работать в фоне
