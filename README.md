# WebApp «Учет клиентов -> МойСклад» — форк (Python)

## Архитектура
- **Сервер**: Python 3.10+ / FastAPI / uvicorn — `webapp/server.py`, порт **8088**, только localhost.
  Полностью асинхронный: обход МойСклада и конвертации не блокируют запросы. Swagger: `http://127.0.0.1:8088/docs`.
- **Операции МойСклад/SQL**: `webapp/ms_ops.py` — Python-порт всех скриптов moysklad-production:
  sync (создать/обновить), create, серийники, комментарий+ОЛ, комплектация (добавить/удалить),
  сборка опросного листа (картинки/PDF/doc через LibreOffice/архивы через 7-Zip -> один PDF).
- **Встроенные модули**: проливные (`proliv.py`), Modbus СКЭ (`modbus.py`) — работают внутри процесса,
  без спавна python.exe на каждый опрос.
- **PowerShell остался только там, где без него нельзя**: печать этикеток Brother (COM b-PAC)
  — `print_labels*.ps1`, `printer-query.ps1`, статус принтера (в zk/skills).

## Состав
- `webapp/` — сервер, интерфейс (index.html), ms_ops, proliv, modbus, печать Brother (PS)
- `zk/skills/` — owen-logic (патчер/конвертер/идентификатор ПР200 + репликаторы ske01),
  moysklad (token.txt — локальный файл, в git не входит), moysklad-production (build_pdf.py и PS-оригиналы как справочник),
  brother-ptouch-print
- `zk/labels/` — шаблоны .lbx
- `run.cmd` — запуск (поднять сервер + открыть браузер); ярлык «WebApp (форк)» на рабочем столе

## Установка на новый компьютер
1. Распаковать в любое место (путь без пробелов и кириллицы).
2. Python 3.10+ в PATH -> `install-python.bat` (зависимости: fastapi, uvicorn, httpx, pymssql,
   xlrd, pypdf, pillow, pikepdf, minimalmodbus, pyserial).
3. Внешнее ПО (по используемым функциям):
   - LibreOffice (ОЛ doc->pdf) — `LO_HOME` при нестандартном пути;
   - 7-Zip (архивы ОЛ) — `SEVENZIP`;
   - Brother b-PAC 3.1 SDK (64-бит) + драйвер PT-P710BT — печать этикеток.
4. Сеть: SQL 192.168.100.212, диск Z:, api.moysklad.ru.
5. Проливные: каталоги в `webapp/proliv.py` или переменная `PROLIV_ROOTS` (`;`).
6. Секреты (вне git): `webapp/config_local.py` (SQL-логин/пароль, путь токена) и
   `zk/skills/moysklad/token.txt` (токен МойСклада). Шаблон — `webapp/config_local.example.py`;
   править можно и через 🛠 «Настройки» в интерфейсе.
7. Запуск: `run.cmd` (или ярлык) -> http://127.0.0.1:8088

## Самообновление
Кнопка **⟳ Обновить** в шапке интерфейса: сервер сверяет локальную ветку `main` с
`origin/main` на GitHub (git fetch) и, если вышла новая версия, делает `git reset --hard origin/main`,
ставит зависимости из `requirements.txt` и перезапускается; страница перезагружается сама.
Незапушенные локальные коммиты блокируют обновление (защита от потери правок).
`config_local.py` и `token.txt` в git не входят и обновлением не затрагиваются.
Внимание: локальные правки отслеживаемых файлов при обновлении сбрасываются.

## Разница с основной версией (PowerShell, порт 8087)
| | Основная (PS) | Форк (Python) |
|---|---|---|
| Сервер | HttpListener, однопоточный | FastAPI, асинхронный |
| SQL | SqlClient | pymssql |
| МойСклад | curl.exe (костыли Accept/gzip) | httpx |
| Операции МС | подпроцессы .ps1 | в процессе (ms_ops.py) |
| Проливные/Modbus | подпроцессы python | встроены |
| Печать Brother | PS-скрипты | PS-скрипты (без изменений) |

## Разработка
- git-репозиторий: коммиты по шагам портирования (`git log --oneline`).
- Секреты (SQL-пароль, токен) пока в коде — TODO: вынести в конфиг вне git.
- Оригиналы PS-скриптов МойСклада лежат в `zk/skills/moysklad-production/scripts` как справочник.
