# -*- coding: utf-8 -*-
"""
Веб-приложение «Учет клиентов -> МойСклад»: Python-версия сервера (форк).
Заменяет PS HttpListener: async (FastAPI/uvicorn), SQL через pymssql,
МойСклад через httpx (gzip + строгий Accept), проливные/Modbus встроены.

Запуск: python -m uvicorn server:app --host 127.0.0.1 --port 8088
"""
import asyncio
import json
import os
import sys
import re
import subprocess
import threading
import time
from datetime import datetime, date
from pathlib import Path

import httpx
import pymssql
from fastapi import FastAPI, Query, Request, Response
from fastapi.responses import FileResponse, PlainTextResponse

ROOT = Path(__file__).parent.absolute()
CREATE_NO_WINDOW = 0x08000000  # запуск дочерних процессов без консольного окна
ZK = Path(os.environ.get("ZK_HOME", r"C:\Users\user\.zcode"))
SCRIPTS = ZK / "skills" / "moysklad-production" / "scripts"
OWEN = ZK / "skills" / "owen-logic"
PRINTER_SKILL = ZK / "skills" / "brother-ptouch-print" / "scripts"
SOFFICE = os.environ.get(
    "LO_HOME", r"C:\Program Files\LibreOffice"
) + r"\program\soffice.exe"

# секреты (SQL-пароль, токен) живут в config_local.py — файл в .gitignore
try:
    import config_local as _cfg
    SQL = dict(_cfg.SQL)
    _MS_TOKEN_FILE = _cfg.MS_TOKEN_FILE
    _MS_TOKEN = getattr(_cfg, "MS_TOKEN", "")
except ImportError:
    raise SystemExit("Нет webapp/config_local.py - скопируй config_local.example.py и заполни секреты")

def ms_token():
    if _MS_TOKEN:
        return _MS_TOKEN
    return (ROOT.parent / _MS_TOKEN_FILE).read_text(encoding="utf-8").strip()

app = FastAPI(title="webapp-fork", docs_url="/docs")

from settings_api import router as settings_router
app.include_router(settings_router)

# ---------------------------------------------------------------- self-update (GitHub)

REPO = ROOT.parent
GITHUB_REPO = "magner35/webapp-fork"

def _git_version():
    try:
        p = subprocess.run(["git", "-C", str(REPO), "log", "-1", "--format=%h|%cd",
                            "--date=format:%d.%m.%Y %H:%M"], capture_output=True, timeout=10,
                           creationflags=CREATE_NO_WINDOW)
        s = p.stdout.decode("utf-8", errors="replace").strip()
        if s:
            return s
    except Exception:
        pass
    # без git - маркер последнего архивного обновления (.update_sha в корне)
    try:
        return (REPO / ".update_sha").read_text(encoding="utf-8").strip() or "unknown"
    except Exception:
        return "unknown"

APP_VERSION = _git_version()
_upd_cache = {"ts": 0.0, "data": None}
_upd_busy = False
_git_ok_cache = None

def _git_ok():
    """Есть ли git в системе (кэшируется). Нет - обновление идёт ZIP-архивом с GitHub."""
    global _git_ok_cache
    if _git_ok_cache is None:
        try:
            subprocess.run(["git", "--version"], capture_output=True, timeout=10,
                           creationflags=CREATE_NO_WINDOW)
            _git_ok_cache = True
        except Exception:
            _git_ok_cache = False
    return _git_ok_cache

def _git(*args, timeout=120):
    return subprocess.run(["git", "-C", str(REPO), *args], capture_output=True, timeout=timeout,
                          creationflags=CREATE_NO_WINDOW)

@app.get("/api/version")
def api_version():
    return dict(ok=True, version=APP_VERSION)

def _latest_commit_info():
    """(sha40, сообщение, дата) последнего коммита main.
    Источник - Atom-лента коммитов (без лимитов GitHub API); резерв - API.
    Lимит API: 60 запросов/час с IP - потому лента основная."""
    import re as _re
    try:
        r = httpx.get(f"https://github.com/{GITHUB_REPO}/commits/main.atom",
                      headers={"User-Agent": "webapp-fork"}, timeout=15, follow_redirects=True)
        if r.status_code == 200 and "Grit::Commit" in r.text:
            m = _re.search(r"Grit::Commit/([0-9a-f]{40})", r.text)
            if m:
                titles = _re.findall(r"<title[^>]*>([^<]+)</title>", r.text)
                msg = titles[1] if len(titles) > 1 else (titles[0] if titles else "")
                u = _re.search(r"<updated>([^<]+)</updated>", r.text)
                date = ""
                if u:
                    try:
                        date = datetime.fromisoformat(u.group(1).replace("Z", "+00:00")).strftime("%d.%m.%Y %H:%M")
                    except Exception:
                        date = u.group(1)[:10]
                return m.group(1), msg, date
    except Exception:
        pass
    r = httpx.get(f"https://api.github.com/repos/{GITHUB_REPO}/commits/main",
                  headers={"Accept": "application/vnd.github+json", "User-Agent": "webapp-fork"},
                  timeout=15, follow_redirects=True)
    d = r.json()
    if "sha" not in d:
        raise RuntimeError((d.get("message") or "GitHub недоступен")[:200])
    return (d["sha"], ((d.get("commit") or {}).get("message") or "").split("\n")[0],
            ((d.get("commit") or {}).get("author") or {}).get("date", ""))

@app.get("/api/update-check")
def api_update_check(refresh: str = ""):
    # сверка РАБОТАЮЩЕЙ версии с последним коммитом на GitHub (Atom-лента, без лимитов API),
    # кэш 15 минут; refresh=1 - игнорировать кэш (кнопка «Проверить»).
    # Обновление всегда применяется ZIP-архивом, git не требуется.
    now = time.time()
    if not refresh and _upd_cache["data"] and now - _upd_cache["ts"] < 900:
        return _upd_cache["data"]
    cur = APP_VERSION.split("|")[0]
    try:
        sha, msg, date = _latest_commit_info()
        remote = sha[:7]
        ahead = 0
        if _git_ok():
            # защита каталога-разработки: незапушенные коммиты блокируют обновление
            ahead = int(_git("rev-list", "--count", "origin/main..HEAD").stdout.decode().strip() or 0)
        info = dict(ok=True, mode="zip", current=cur, remote=remote,
                    message=msg, date=date,
                    update=bool(remote) and remote != cur and ahead == 0,
                    unpushed=ahead > 0)
    except Exception as e:
        info = dict(ok=False, current=cur, error=str(e)[:200])
    _upd_cache.update(ts=now, data=info)
    return info

def _update_via_zip():
    """Обновление: скачать ZIP-архив main с GitHub (codeload, без API и лимитов),
    распаковать и скопировать поверх каталога приложения.
    Возвращает (sha, число скопированных файлов)."""
    import shutil
    import zipfile
    sha40, _msg, _date = _latest_commit_info()
    sha = sha40[:7]
    if not sha:
        raise RuntimeError("не удалось определить последний коммит на GitHub")
    # «уже последняя версия» - по РАБОТАЮЩЕЙ версии (как в update-check), не по маркеру
    marker = REPO / ".update_sha"
    cur = APP_VERSION.split("|")[0]
    if cur == "unknown":
        cur = marker.read_text(encoding="utf-8").strip() if marker.exists() else "unknown"
    if sha == cur:
        raise RuntimeError("обновления нет - уже последняя версия")
    zr = httpx.get(f"https://codeload.github.com/{GITHUB_REPO}/zip/refs/heads/main",
                   headers={"User-Agent": "webapp-fork"}, timeout=300, follow_redirects=True)
    zr.raise_for_status()
    tmp = Path(os.environ.get("TEMP", ".")) / "webapp_update"
    if tmp.exists():
        shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True)
    (tmp / "update.zip").write_bytes(zr.content)
    with zipfile.ZipFile(zf := (tmp / "update.zip")) as z:
        root = z.namelist()[0].split("/")[0]
        z.extractall(tmp)
    src_root = tmp / root
    n_files = 0
    for dirpath, dirnames, filenames in os.walk(src_root):
        for fn in filenames:
            s = Path(dirpath) / fn
            rel = s.relative_to(src_root)
            d = REPO / rel
            d.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(s, d)
            n_files += 1
    marker.write_text(sha, encoding="utf-8")
    shutil.rmtree(tmp, ignore_errors=True)
    return sha, n_files

@app.post("/api/update-run")
async def api_update_run():
    # обновление всегда ZIP-архивом с GitHub (без git и авторизации) + перезапуск сервера.
    # Отказ, если в каталоге-разработке есть незапушенные коммиты (иначе их потеряем).
    global _upd_busy
    if _upd_busy:
        return dict(ok=False, error="update already running")
    _upd_busy = True

    def work():
        global _upd_busy
        sha = ""
        try:
            if _git_ok():
                ahead = int(_git("rev-list", "--count", "origin/main..HEAD").stdout.decode().strip() or 0)
                if ahead > 0:
                    raise RuntimeError(f"есть незапушенные локальные коммиты ({ahead}) - обновление отклонено")
            sha, n = _update_via_zip()
            print(f"UPDATE(zip): {sha}, файлов {n}", flush=True)
            # helper-скрипт: ждёт завершения этого процесса, затем поднимает сервер заново
            host, port = "127.0.0.1", "8088"
            for i, a in enumerate(sys.argv):
                if a == "--port" and i + 1 < len(sys.argv):
                    port = sys.argv[i + 1]
                if a == "--host" and i + 1 < len(sys.argv):
                    host = sys.argv[i + 1]
            upd_py = Path(os.environ.get("TEMP", ".")) / "webapp_selfupdate.py"
            upd_py.write_text(
                "import subprocess, sys, time, os\n"
                f"pid, host, port, cwd = {os.getpid()}, {host!r}, {port!r}, {str(ROOT)!r}\n"
                "for _ in range(120):\n"
                "    r = subprocess.run(['tasklist', '/FI', f'PID eq {pid}'], capture_output=True)\n"
                "    if b'No tasks' in r.stdout or b'INFO:' in r.stdout: break\n"
                "    time.sleep(0.5)\n"
                "req = os.path.join(cwd, 'requirements.txt')\n"
                "if os.path.isfile(req):\n"
                "    subprocess.run([sys.executable, '-m', 'pip', 'install', '-q', '-r', req], cwd=cwd)\n"
                "log = open(os.path.join(os.environ.get('TEMP', '.'), 'webapp_fork.log'), 'ab')\n"
                "subprocess.Popen([sys.executable, '-m', 'uvicorn', 'server:app', "
                "'--host', host, '--port', port], cwd=cwd, stdout=log, stderr=subprocess.STDOUT, "
                "creationflags=0x00000008 | 0x00000200)\n",
                encoding="utf-8")
            subprocess.Popen([sys.executable, str(upd_py)], cwd=str(ROOT),
                             creationflags=0x00000008 | 0x00000200,  # DETACHED_PROCESS | NEW_PROCESS_GROUP
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except Exception as e:
            return dict(ok=False, error=str(e)[:300])
        finally:
            # при отказах флаг освобождается; при успехе процесс всё равно завершится
            _upd_busy = False
        threading.Timer(1.5, lambda: os._exit(0)).start()
        return dict(ok=True, restarting=True, output=f"zip-обновление применено ({sha}), сервер перезапускается")

    return await asyncio.to_thread(work)

# ---------------------------------------------------------------- helpers

def db():
    return pymssql.connect(**SQL, charset="utf8")

def rows_dict(cur):
    cols = [d[0] for d in cur.description]
    return [dict(zip(cols, r)) for r in cur.fetchall()]

def jdate(v):
    return v.strftime("%d.%m.%Y") if isinstance(v, (datetime, date)) else ""

def read_json_store(p: Path, default):
    try:
        return json.loads(p.read_text(encoding="utf-8-sig"))  # sig: PS-written files carry a BOM
    except Exception:
        return default

def write_json_store(p: Path, data):
    p.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")

def run_ps(script: Path, args=None, timeout=900):
    """Запуск PS-скрипта. Обёртка -Command ставит [Console]::OutputEncoding=UTF8,
    иначе PowerShell пишет консольную кодировку (cp866) и русский вывод ломается."""
    ps_parts = ["[Console]::OutputEncoding = [Text.Encoding]::UTF8; & '" + str(script) + "'"]
    for a in (args or []):
        a = str(a)
        # имена параметров (-TaskId) и простые значения - без кавычек;
        # кавычки нужны только строкам с пробелами/спецсимволами/кириллицей
        if re.fullmatch(r"-[A-Za-z][A-Za-z0-9]*", a) or re.fullmatch(r"[A-Za-z0-9_,:.\/]+", a):
            ps_parts.append(a)
        else:
            ps_parts.append("'" + a.replace("'", "''") + "'")
    cmd = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", " ".join(ps_parts)]
    env = {**os.environ, "SQL_PASSWORD": SQL["password"]}
    p = subprocess.run(cmd, capture_output=True, timeout=timeout, cwd=str(ROOT), env=env,
                       creationflags=0x08000000)  # CREATE_NO_WINDOW
    out = (p.stdout or b"").decode("utf-8", errors="replace")
    err = (p.stderr or b"").decode("utf-8", errors="replace")
    return p.returncode, (out + (chr(10) + err if err.strip() else "")).strip()

# ---------------------------------------------------------------- static

@app.get("/help")
def help_page():
    return FileResponse(ROOT / "help" / "index.html", media_type="text/html")


@app.get("/help/{fname}")
def help_file(fname: str):
    p = ROOT / "help" / fname
    if not p.exists() or ".." in fname:
        return PlainTextResponse("not found", status_code=404)
    mime = "image/png" if fname.endswith(".png") else "text/html"
    return Response(p.read_bytes(), media_type=mime)


@app.get("/")
def index():
    return FileResponse(ROOT / "index.html", media_type="text/html")

# ---------------------------------------------------------------- tasks

TASKS_EXCLUDE = ("аннулир",)  # скрыты только аннулированные; отгруженные видны (фильтр)

@app.get("/api/tasks")
def api_tasks():
    with db() as conn, conn.cursor(as_dict=True) as cur:
        cur.execute(
            "SELECT ID, ConfigID, ClientName, Status, Coment, DelyveryBefoDate FROM qdfConfigEquipment "
            "WHERE (Status IS NULL OR Status NOT LIKE %s) ORDER BY ID DESC",
            ("%" + TASKS_EXCLUDE[0] + "%",))
        t = cur.fetchall()
        cur.execute(
            "SELECT DISTINCT Status FROM qdfConfigEquipment WHERE Status IS NOT NULL "
            "AND Status NOT LIKE %s ORDER BY Status",
            ("%" + TASKS_EXCLUDE[0] + "%",))
        statuses = [r["Status"] for r in cur.fetchall()]
        cur.execute("SELECT DISTINCT Status FROM qdfConfigEquipment WHERE Status IS NOT NULL ORDER BY Status")
        all_statuses = [r["Status"] for r in cur.fetchall()]
        cur.execute(
            "SELECT ProduktConfigID, ProduktShifrCalc, COUNT(*) AS N FROM qdfProduktConfigTable "
            "WHERE (ProduktNameCalc LIKE %s OR ProduktNameCalc LIKE %s OR ProduktNameCalc LIKE %s) "
            "GROUP BY ProduktConfigID, ProduktShifrCalc",
            ("%Вторич%", "%Кабел%", "%Датчик%"))
        comp = {}
        for r in cur.fetchall():
            comp.setdefault(r["ProduktConfigID"], []).append(f"{r['ProduktShifrCalc']} ×{r['N']}")
        cur.execute("SELECT DISTINCT ProduktConfigID FROM qdfProduktConfigTable "
                    "WHERE Ol IS NOT NULL AND LTRIM(RTRIM(Ol)) <> ''")
        ol = {r["ProduktConfigID"] for r in cur.fetchall()}
    out = []
    for r in t:
        if r["ConfigID"] is None:
            continue
        out.append(dict(
            id=r["ID"], cfg=r["ConfigID"], client=r["ClientName"] or "",
            status=r["Status"] or "", coment=(r["Coment"] or "").strip(),
            ship=jdate(r["DelyveryBefoDate"]),
            comp=", ".join(comp.get(r["ConfigID"], [])),
            hasOl=r["ConfigID"] in ol))
    return dict(ok=True, tasks=out, statuses=statuses, allStatuses=all_statuses)

def get_task_data(task_id: int):
    with db() as conn, conn.cursor(as_dict=True) as cur:
        cur.execute("SELECT ConfigID, ClientName, Coment, DelyveryBefoDate, Status "
                    "FROM qdfConfigEquipment WHERE ID = %d", task_id)
        head = cur.fetchone()
        if not head:
            return None
        cfg = head["ConfigID"]
        cur.execute(
            "SELECT k.ProduktNameCalc AS name, k.ProduktShifrCalc AS shifr, k.SerialNamberCalc AS ser1, "
            "k.PIPSerN AS ser2, k.Ol AS ol, pi.Kalibr AS kalibr, pi.DataAcceptance AS dacc, k.WHItemID AS wh, "
            "k.Coment AS coment "
            "FROM qdfProduktConfigTable k LEFT JOIN tblProduktItem pi ON k.WHItemID = pi.ID "
            "WHERE k.ProduktConfigID = %d ORDER BY k.ID", cfg)
        raw = cur.fetchall()
    items, gVEP, gKS = [], {}, {}
    for r in raw:
        name = (r["name"] or "").strip()
        shifr = (r["shifr"] or "").strip()
        ser = (r["ser1"] or "").strip() or (r["ser2"] or "").strip()
        is_vep = "Вторичн" in name
        is_ks = "Кабел" in name
        if is_vep and shifr: gVEP[shifr] = gVEP.get(shifr, 0) + 1
        if is_ks and shifr: gKS[shifr] = gKS.get(shifr, 0) + 1
        kal = r["kalibr"]
        items.append(dict(
            name=name, shifr=shifr, serial=ser, ol=bool((r["ol"] or "").strip()),
            vep=is_vep, ks=is_ks,
            dctl=kal.strftime("%d.%m.%Y") if isinstance(kal, (datetime, date)) and kal.year > 1900 else "",
            acc=r["dacc"] is not None, bound=r["wh"] is not None,
            coment=(r["coment"] or "").strip()))
    groups = {**gVEP, **gKS}
    return dict(
        header=dict(cfg=cfg, client=head["ClientName"] or "", coment=(head["Coment"] or "").strip(),
                    ship=jdate(head["DelyveryBefoDate"]), status=head["Status"] or ""),
        items=items, groups=groups)

@app.get("/api/task/{task_id}")
def api_task(task_id: int):
    data = get_task_data(task_id)
    if not data:
        return dict(ok=False, error="task not found")
    return dict(ok=True, **data)

ALLOWED_STATUSES = ["0_В разработке", "1_В производстве", "3_На ОТК"]

@app.post("/api/status/{task_id}")
async def api_status(task_id: int, request: Request):
    body = await request.json()
    new_status = (body.get("status") or "").strip()
    if new_status not in ALLOWED_STATUSES or re.search(r"[<>]", new_status):
        return dict(ok=False, error="status not allowed: " + new_status)
    with db() as conn, conn.cursor() as cur:
        cur.execute("UPDATE tblConfigEquipment SET Status = %s WHERE ID = %d", (new_status, task_id))
        cur.execute("INSERT INTO tblUpdatesHistory (UpdateTime, TableName, FieldName, OldValue, NewValue, KeyFieldID) "
                    "VALUES (GETDATE(), 'tblConfigEquipment', 'Status', '', %s, %d)", (new_status, task_id))
        conn.commit()
    return dict(ok=True)

@app.get("/api/findbycfg/{num}")
def api_findbycfg(num: int):
    with db() as conn, conn.cursor(as_dict=True) as cur:
        cur.execute("SELECT TOP 1 ID, ConfigID, ClientName FROM qdfConfigEquipment "
                    "WHERE ConfigID = %d ORDER BY ID", num)
        r = cur.fetchone()
    if not r:
        return dict(ok=False, error="not found")
    return dict(ok=True, id=r["ID"], cfg=r["ConfigID"], client=r["ClientName"] or "")

@app.get("/api/findbyserial/{ser}")
def api_findbyserial(ser: str):
    ser = ser.strip()
    with db() as conn, conn.cursor(as_dict=True) as cur:
        cur.execute(
            "SELECT TOP 1 ce.ID, ce.ConfigID, ce.ClientName FROM qdfProduktConfigTable k "
            "JOIN qdfConfigEquipment ce ON ce.ConfigID = k.ProduktConfigID "
            "WHERE k.SerialNamberCalc = %s OR k.PIPSerN = %s ORDER BY ce.ID", (ser, ser))
        r = cur.fetchone()
        src = "komplektaciya" if r else None
        if not r:
            cur.execute(
                "SELECT TOP 1 ce.ID, ce.ConfigID, ce.ClientName FROM tblProduktItem i "
                "JOIN tblProduktConfigTable k ON k.WHItemID = i.ID "
                "JOIN qdfConfigEquipment ce ON ce.ConfigID = k.ProduktConfigID "
                "WHERE i.SerialNamber = %s ORDER BY ce.ID", ser)
            r = cur.fetchone()
            src = "sklad" if r else None
    if not r:
        return dict(ok=False, error="не найден")
    return dict(ok=True, id=r["ID"], cfg=r["ConfigID"], client=r["ClientName"] or "", source=src)

# ---------------------------------------------------------------- МойСклад statuses

_ms_cache = {"t": 0.0, "map": {}}
_ms_lock = threading.Lock()

def fetch_ms_map():
    token = ms_token()
    result = {}
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/json;charset=utf-8"}
    with httpx.Client(timeout=25, headers=headers) as cli:
        off = 0
        for _ in range(10):
            r = cli.get("https://api.moysklad.ru/api/remap/1.2/entity/productiontask",
                        params={"limit": 100, "offset": off, "expand": "state"})
            r.raise_for_status()
            d = r.json()
            for pt in d.get("rows", []):
                st = pt.get("state") or {}
                pe = pt.get("productionEnd") or ""
                result[str(pt.get("name"))] = {"st": st.get("name", ""), "col": str(st.get("color", "")), "pe": pe[:10], "msid": pt.get("id", "")}
            if not d.get("meta", {}).get("nextHref"):
                break
            off += 100
    return result

@app.get("/api/msstatus")
def api_msstatus():
    with _ms_lock:
        if time.time() - _ms_cache["t"] < 10:
            return dict(ok=True, map=_ms_cache["map"])
    try:
        m = fetch_ms_map()
        with _ms_lock:
            _ms_cache.update(t=time.time(), map=m)
        return dict(ok=True, map=m)
    except Exception as e:
        return dict(ok=False, error=f"moysklad unavailable: {e}")

# Заказы на производство (processingorder): имя = ID партии датчика
_ms_po_cache = {"t": 0.0, "map": {}}
_ms_po_lock = threading.Lock()

def fetch_ms_po_map():
    token = ms_token()
    result = {}
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/json;charset=utf-8"}
    with httpx.Client(timeout=25, headers=headers) as cli:
        off = 0
        for _ in range(10):
            r = cli.get("https://api.moysklad.ru/api/remap/1.2/entity/processingorder",
                        params={"limit": 100, "offset": off, "expand": "state"})
            r.raise_for_status()
            d = r.json()
            for po in d.get("rows", []):
                st = po.get("state") or {}
                result[str(po.get("name"))] = {"st": st.get("name", ""),
                                               "col": str(st.get("color", "")),
                                               "msid": po.get("id", "")}
            if not d.get("meta", {}).get("nextHref"):
                break
            off += 100
    return result

@app.get("/api/msporder")
def api_msporder(refresh: str = ""):
    with _ms_po_lock:
        if not refresh and time.time() - _ms_po_cache["t"] < 60:
            return dict(ok=True, map=_ms_po_cache["map"])
    try:
        m = fetch_ms_po_map()
        with _ms_po_lock:
            _ms_po_cache.update(t=time.time(), map=m)
        return dict(ok=True, map=m)
    except Exception as e:
        return dict(ok=False, error=f"moysklad unavailable: {e}")

# ---------------------------------------------------------------- план производства

PLAN_NAMES = ("Вторичный электронный прибор", "Кабель соединительный", "Датчик")

@app.get("/api/plan")
def api_plan(all: str = ""):
    q = ("SELECT m.ID, m.ProduktNameCalc AS name, m.KDIDCalc AS kd, m.ProduktShifrCalc AS shifr, "
         "m.PartProduktCount AS cnt, ISNULL(m.PartStatus,'') AS status, m.PartDataFinish AS fin, "
         "m.AddTime AS added, m.PartDataQC AS qc FROM qdfMain m WHERE m.ProduktNameCalc IN (%s,%s,%s) ")
    args = PLAN_NAMES
    if all != "1":
        q += "AND ISNULL(m.PartStatus,'') <> '4_Завершено' "
    q += "ORDER BY m.ID DESC"
    with db() as conn, conn.cursor(as_dict=True) as cur:
        cur.execute(q, args)
        raw = cur.fetchall()
        if raw:
            ids = ",".join(str(r["ID"]) for r in raw)
            cur.execute("SELECT PurtNamber AS p, COUNT(*) AS n FROM tblProduktItem "
                        "WHERE PurtNamber IN (%s) GROUP BY PurtNamber" % ids)
            items_cnt = {r["p"]: r["n"] for r in cur.fetchall()}
            cur.execute("SELECT PurtNamber AS p, COUNT(*) AS n FROM tblProduktItem "
                        "WHERE PurtNamber IN (%s) AND ItemStatus = N'0_в плане производства' "
                        "GROUP BY PurtNamber" % ids, ())
            plan_cnt = {r["p"]: r["n"] for r in cur.fetchall()}
    out = []
    for r in raw:
        out.append(dict(id=r["ID"], name=r["name"], kd=str(r["kd"] or ""), shifr=r["shifr"],
                        cnt=r["cnt"], status=r["status"], add=jdate(r["added"]), qc=jdate(r["qc"]),
                        items=items_cnt.get(r["ID"], 0), plancnt=plan_cnt.get(r["ID"], 0)))
    return dict(ok=True, items=out)

@app.get("/api/plan/{batch_id}")
def api_plan_items(batch_id: int):
    with db() as conn, conn.cursor(as_dict=True) as cur:
        cur.execute(
            "SELECT i.ID AS id, ISNULL(NULLIF(p.ProduktShifr,''), m.ProduktShifrCalc) AS shifr, "
            "ISNULL(k.ProduktConfigID,'') AS inv, ISNULL(i.ItemStatus,'') AS status, "
            "ISNULL(NULLIF(p.Produkt,''), m.ProduktNameCalc) AS name, i.DeliveryDate AS ship, "
            "i.ReportingPeriod AS period, i.DataAcceptance AS acc, i.DateControl AS dtest, "
            "(SELECT MAX(h.UpdateTime) FROM tblUpdatesHistory h "
            " JOIN tblConfigEquipment ce ON ce.ID = h.KeyFieldID "
            " JOIN tblProduktConfigTable pct2 ON pct2.ProduktConfigID = ce.ConfigID "
            " WHERE pct2.WHItemID = i.ID AND h.TableName='tblConfigEquipment' "
            " AND h.FieldName='Status' AND h.NewValue LIKE N'%отгруж%') AS fact "
            "FROM tblProduktItem i "
            "LEFT JOIN qdfMain m ON i.PurtNamber = m.ID "
            "LEFT JOIN tblProducts p ON i.UNKDProductID = p.ID "
            "LEFT JOIN tblProduktConfigTable k ON i.ID = k.WHItemID "
            "WHERE i.PurtNamber = %d ORDER BY i.ID", batch_id)
        raw = cur.fetchall()
    return dict(ok=True, items=[dict(
        id=r["id"], shifr=r["shifr"] or "", inv=str(r["inv"] or ""), status=r["status"],
        name=r["name"] or "", ship=jdate(r["ship"]), period=jdate(r["period"]),
        acc=jdate(r["acc"]), dtest=jdate(r["dtest"]), fact=jdate(r["fact"])) for r in raw])

@app.get("/api/planshifrs")
def api_planshifrs(withoch: str = ""):
    with db() as conn, conn.cursor(as_dict=True) as cur:
        if withoch == "1":
            # + ответная часть датчика (для комплектации заданий)
            cur.execute("SELECT ID, ProduktShifr FROM qdfProducts WHERE "
                        "(Produkt = N'Датчик' OR ProduktShifr = N'ОЧ-ДИЭ') "
                        "AND StatusLifeTimeProdukt = N'Действует' ORDER BY ProduktShifr")
        else:
            cur.execute("SELECT ID, ProduktShifr FROM qdfProducts "
                        "WHERE Produkt = N'Датчик' AND StatusLifeTimeProdukt = N'Действует' ORDER BY ProduktShifr")
        raw = cur.fetchall()
    return dict(ok=True, items=[dict(id=r["ID"], shifr=r["ProduktShifr"]) for r in raw])

@app.post("/api/planadd")
async def api_planadd(request: Request):
    b = await request.json()
    shifr, cnt = (b.get("shifr") or "").strip(), int(b.get("count") or 0)
    if not shifr or cnt < 1:
        return dict(ok=False, error="shifr and count required")
    with db() as conn, conn.cursor() as cur:
        cur.execute("SELECT TOP 1 ID FROM qdfProducts WHERE ProduktShifr = %s "
                    "AND StatusLifeTimeProdukt = N'Действует' ORDER BY ID", shifr)
        row = cur.fetchone()
        if not row:
            return dict(ok=False, error=f"shifr not found or not active: {shifr}")
        pid = row[0]
        cur.execute("INSERT INTO tblMain (PartProduktCount, PartLost, PurtProduktID, ProductGroup, "
                    "WorkCenter, AddTime, Favorites, Dead, UserName) "
                    "OUTPUT INSERTED.ID VALUES (%d, %d, %d, N'ВЭП', N'Электро', GETDATE(), 0, 0, 'webapp')",
                    (cnt, cnt, pid))
        new_id = cur.fetchone()[0]
        for _ in range(cnt):
            cur.execute("INSERT INTO tblProduktItem (PurtNamber, ItemStatus, DataAdd, UNKDProductID, "
                        "InvoiceLinkID, UserName) VALUES (%d, N'0_в плане производства', GETDATE(), %d, 0, 'webapp')",
                        (new_id, pid))
        conn.commit()
    return dict(ok=True, id=new_id, count=cnt, shifr=shifr)

ST_PRINYAT = "2_принят"
ST_PLAN = "0_в плане производства"
ST_SHIPPED_PREFIX = "4_отгружен"

def batch_is_allowed(cur, batch_id):
    cur.execute("SELECT COUNT(*) FROM qdfMain WHERE ID = %d AND ProduktNameCalc IN (%s,%s,%s)",
                (batch_id,) + PLAN_NAMES)
    return cur.fetchone()[0] > 0

@app.post("/api/planaccept")
async def api_planaccept(request: Request):
    b = await request.json()
    bid = int(b.get("id") or 0)
    finish = b.get("finish") is True
    date_mode = (b.get("date") or "").strip()
    force = b.get("force") is True
    silent = b.get("silent") is True
    if not re.fullmatch(r"|fact|\d{4}-\d{2}-\d{2}", date_mode):
        return dict(ok=False, error="bad date")
    if bid < 1:
        return dict(ok=False, error="id required")
    fact_expr = ("(SELECT MAX(h.UpdateTime) FROM tblUpdatesHistory h "
                 "JOIN tblConfigEquipment ce ON ce.ID = h.KeyFieldID "
                 "JOIN tblProduktConfigTable pct ON pct.ProduktConfigID = ce.ConfigID "
                 "WHERE pct.WHItemID = tblProduktItem.ID AND h.TableName='tblConfigEquipment' "
                 "AND h.FieldName='Status' AND h.NewValue LIKE N'%отгруж%')")
    if date_mode == "fact":
        date_set = fact_expr
        extra = f" AND {fact_expr} IS NOT NULL AND (ItemStatus IS NULL OR ItemStatus NOT LIKE '{ST_SHIPPED_PREFIX}%')"
    elif date_mode:
        date_set = f"'{date_mode}'"
        extra = ""
    else:
        date_set = "GETDATE()"
        extra = ""
    guard = "" if force else f" AND (ItemStatus IS NULL OR ItemStatus <> N'{ST_PRINYAT}')"
    user_set = "" if (silent or date_mode) else ", UserName = 'webapp'"
    with db() as conn, conn.cursor() as cur:
        if not batch_is_allowed(cur, bid):
            return dict(ok=False, error="webapp can only modify VEP/Datchik/Kabel batches")
        cur.execute(f"UPDATE tblProduktItem SET ItemStatus = N'{ST_PRINYAT}', "
                    f"DataAcceptance = {date_set}, ReportingPeriod = {date_set}, "
                    f"LocationID = 3{user_set} WHERE PurtNamber = %d{guard}{extra}", bid)
        n_items = cur.rowcount
        cur.execute("SELECT COUNT(*) FROM tblProduktItem WHERE PurtNamber = %d", bid)
        n_total = cur.fetchone()[0]
        if date_mode == "fact":
            qc_set = f"({fact_expr.replace('tblProduktItem.ID', 'i3.ID')})".replace(
                "MAX(h.UpdateTime)",
                "MAX(h.UpdateTime)")  # см. ниже: отдельный подзапрос по партии
            qc_set = ("(SELECT CAST(MAX(h.UpdateTime) AS date) FROM tblUpdatesHistory h "
                      "JOIN tblConfigEquipment ce ON ce.ID = h.KeyFieldID "
                      "JOIN tblProduktConfigTable pct3 ON pct3.ProduktConfigID = ce.ConfigID "
                      "JOIN tblProduktItem i3 ON pct3.WHItemID = i3.ID "
                      "WHERE i3.PurtNamber = %d AND h.TableName='tblConfigEquipment' "
                      "AND h.FieldName='Status' AND h.NewValue LIKE N'%%отгруж%%')" % bid)
        elif date_mode:
            qc_set = f"CAST('{date_mode}' AS date)"
        else:
            qc_set = "CAST(GETDATE() AS date)"
        if date_mode:
            cur.execute(f"UPDATE tblMain SET PartDataQC = {qc_set} WHERE ID = %d", bid)
        else:
            st_fin = "4_Завершено" if finish else "3_На приемке"
            cur.execute(f"UPDATE tblMain SET PartStatus = N'{st_fin}', PartDataQC = {qc_set} WHERE ID = %d", bid)
        conn.commit()
    return dict(ok=True, items=n_items, total=n_total)

@app.post("/api/planunaccept")
async def api_planunaccept(request: Request):
    b = await request.json()
    bid = int(b.get("id") or 0)
    silent = b.get("silent") is True
    user_set = "" if silent else ", UserName = 'webapp'"
    with db() as conn, conn.cursor() as cur:
        if not batch_is_allowed(cur, bid):
            return dict(ok=False, error="webapp can only modify VEP/Datchik/Kabel batches")
        cur.execute(f"UPDATE tblProduktItem SET ItemStatus = N'{ST_PLAN}', DataAcceptance = NULL, "
                    f"LocationID = NULL{user_set} WHERE PurtNamber = %d AND ItemStatus = N'{ST_PRINYAT}'", bid)
        n = cur.rowcount
        cur.execute("UPDATE tblMain SET PartStatus = '', PartDataQC = NULL WHERE ID = %d", bid)
        conn.commit()
    return dict(ok=True, items=n)

@app.post("/api/plandel")
async def api_plandel(request: Request):
    b = await request.json()
    bid = int(b.get("id") or 0)
    force = b.get("force") is True
    with db() as conn, conn.cursor() as cur:
        if not force:
            cur.execute("SELECT p.Produkt FROM tblMain m JOIN qdfProducts p ON m.PurtProduktID = p.ID "
                        "WHERE m.ID = %d", bid)
            row = cur.fetchone()
            if not row or row[0] != "Датчик":
                return dict(ok=False, error=f"only Datchik batches can be deleted (this is: {row[0] if row else '?'})")
        if not batch_is_allowed(cur, bid):
            return dict(ok=False, error="webapp can only modify VEP/Datchik/Kabel batches")
        cur.execute("SELECT COUNT(*) FROM tblProduktConfigTable WHERE WHItemID IN "
                    "(SELECT ID FROM tblProduktItem WHERE PurtNamber = %d)", bid)
        bound = cur.fetchone()[0]
        if bound:
            return dict(ok=False, error=f"batch has {bound} item(s) bound to tasks")
        cur.execute("DELETE FROM tblProduktItem WHERE PurtNamber = %d", bid)
        cur.execute("DELETE FROM tblMain WHERE ID = %d", bid)
        conn.commit()
    return dict(ok=True, deleted=1)

def _item_ids(b):
    ids = []
    for x in (b.get("ids") or []):
        try:
            v = int(x)
            if v > 0:
                ids.append(v)
        except (TypeError, ValueError):
            pass
    return sorted(set(ids))

@app.post("/api/planacceptitems")
async def api_planacceptitems(request: Request):
    # приёмка выбранных изделий партии на склад ГП (дата приёмки - сегодня)
    b = await request.json()
    ids = _item_ids(b)
    if not ids:
        return dict(ok=False, error="ids required")
    idl = ",".join(map(str, ids))
    guard = "" if b.get("force") is True else \
        f" AND (ItemStatus IS NULL OR ItemStatus <> N'{ST_PRINYAT}')"
    with db() as conn, conn.cursor() as cur:
        cur.execute("SELECT DISTINCT PurtNamber FROM tblProduktItem WHERE ID IN (%s)" % idl)
        for (bid,) in cur.fetchall():
            if not batch_is_allowed(cur, bid):
                return dict(ok=False, error=f"batch {bid} not allowed")
        cur.execute(f"UPDATE tblProduktItem SET ItemStatus = N'{ST_PRINYAT}', "
                    f"DataAcceptance = GETDATE(), ReportingPeriod = GETDATE(), LocationID = 3, "
                    f"UserName = 'webapp' WHERE ID IN ({idl}){guard}")
        n = cur.rowcount
        conn.commit()
    return dict(ok=True, items=n, skipped=len(ids) - n)

@app.post("/api/planunacceptitems")
async def api_planunacceptitems(request: Request):
    # отмена приёмки выбранных изделий: возврат в план производства
    b = await request.json()
    ids = _item_ids(b)
    if not ids:
        return dict(ok=False, error="ids required")
    idl = ",".join(map(str, ids))
    with db() as conn, conn.cursor() as cur:
        cur.execute("SELECT DISTINCT PurtNamber FROM tblProduktItem WHERE ID IN (%s)" % idl)
        for (bid,) in cur.fetchall():
            if not batch_is_allowed(cur, bid):
                return dict(ok=False, error=f"batch {bid} not allowed")
        cur.execute(f"UPDATE tblProduktItem SET ItemStatus = N'{ST_PLAN}', DataAcceptance = NULL, "
                    f"LocationID = NULL, UserName = 'webapp' "
                    f"WHERE ID IN ({idl}) AND ItemStatus = N'{ST_PRINYAT}'")
        n = cur.rowcount
        conn.commit()
    return dict(ok=True, items=n, skipped=len(ids) - n)

@app.post("/api/planadditem")
async def api_planadditem(request: Request):
    # добавить в партию однотипные изделия (тот же шифр, что у партии)
    b = await request.json()
    bid = int(b.get("id") or 0)
    cnt = int(b.get("count") or 1)
    if bid < 1 or cnt < 1 or cnt > 500:
        return dict(ok=False, error="id and count 1..500 required")
    with db() as conn, conn.cursor() as cur:
        if not batch_is_allowed(cur, bid):
            return dict(ok=False, error="webapp can only modify VEP/Datchik/Kabel batches")
        cur.execute("SELECT PurtProduktID FROM tblMain WHERE ID = %d", bid)
        row = cur.fetchone()
        if not row:
            return dict(ok=False, error="batch not found")
        pid = int(row[0])
        for _ in range(cnt):
            cur.execute("INSERT INTO tblProduktItem (PurtNamber, ItemStatus, DataAdd, UNKDProductID, "
                        "InvoiceLinkID, UserName) VALUES (%d, N'0_в плане производства', GETDATE(), %d, 0, 'webapp')",
                        (bid, pid))
        cur.execute("UPDATE tblMain SET PartProduktCount = PartProduktCount + %d WHERE ID = %d", (cnt, bid))
        conn.commit()
    return dict(ok=True, added=cnt)

@app.post("/api/plandelitems")
async def api_plandelitems(request: Request):
    # удалить выбранные изделия из партии (привязанные к заданиям и отгруженные нельзя)
    b = await request.json()
    ids = _item_ids(b)
    if not ids:
        return dict(ok=False, error="ids required")
    idl = ",".join(map(str, ids))
    with db() as conn, conn.cursor() as cur:
        cur.execute("SELECT DISTINCT PurtNamber FROM tblProduktItem WHERE ID IN (%s)" % idl)
        batches = [r[0] for r in cur.fetchall()]
        for bid in batches:
            if not batch_is_allowed(cur, bid):
                return dict(ok=False, error=f"batch {bid} not allowed")
        cur.execute("SELECT COUNT(*) FROM tblProduktConfigTable WHERE WHItemID IN (%s)" % idl)
        bound = cur.fetchone()[0]
        if bound:
            return dict(ok=False, error=f"{bound} изделие(й) привязано к заданиям - сначала убери из комплектации")
        cur.execute(f"SELECT COUNT(*) FROM tblProduktItem WHERE ID IN ({idl}) "
                    f"AND ItemStatus LIKE N'{ST_SHIPPED_PREFIX}%'")
        shipped = cur.fetchone()[0]
        if shipped:
            return dict(ok=False, error=f"{shipped} изделие(й) отгружено - удалять нельзя")
        cur.execute(f"SELECT PurtNamber, COUNT(*) FROM tblProduktItem WHERE ID IN ({idl}) GROUP BY PurtNamber")
        per = cur.fetchall()
        cur.execute(f"DELETE FROM tblProduktItem WHERE ID IN ({idl})")
        n = cur.rowcount
        for pbid, pcount in per:
            cur.execute("UPDATE tblMain SET PartProduktCount = CASE WHEN PartProduktCount >= %d "
                        "THEN PartProduktCount - %d ELSE 0 END WHERE ID = %d", (pcount, pcount, pbid))
        conn.commit()
    return dict(ok=True, deleted=n)

@app.post("/api/planotk")
async def api_planotk(request: Request):
    # ОТК для выбранных изделий: DateControl = сегодня; cancel=1 - очистить дату испытаний
    b = await request.json()
    ids = _item_ids(b)
    if not ids:
        return dict(ok=False, error="ids required")
    idl = ",".join(map(str, ids))
    with db() as conn, conn.cursor() as cur:
        cur.execute("SELECT DISTINCT PurtNamber FROM tblProduktItem WHERE ID IN (%s)" % idl)
        for (bid,) in cur.fetchall():
            if not batch_is_allowed(cur, bid):
                return dict(ok=False, error=f"batch {bid} not allowed")
        if b.get("cancel") is True:
            cur.execute(f"UPDATE tblProduktItem SET DateControl = NULL, UserName = 'webapp' "
                        f"WHERE ID IN ({idl}) AND DateControl IS NOT NULL")
        else:
            cur.execute(f"UPDATE tblProduktItem SET DateControl = GETDATE(), UserName = 'webapp' "
                        f"WHERE ID IN ({idl}) AND DateControl IS NULL")
        n = cur.rowcount
        conn.commit()
    return dict(ok=True, items=n, skipped=len(ids) - n)

@app.post("/api/planstatus")
async def api_planstatus(request: Request):
    b = await request.json()
    bid, status = int(b.get("id") or 0), (b.get("status") or "").strip()
    if status and not re.fullmatch(r"\d+(\.\d+)?_.*", status):
        return dict(ok=False, error="bad status")
    if len(status) > 100:
        return dict(ok=False, error="bad status")
    with db() as conn, conn.cursor() as cur:
        cur.execute("UPDATE tblMain SET PartStatus = %s WHERE ID = %d", (status, bid))
        conn.commit()
    return dict(ok=True)

@app.post("/api/planfixperiod")
async def api_planfixperiod(request: Request):
    b = await request.json()
    bid = int(b.get("id") or 0)
    with db() as conn, conn.cursor() as cur:
        if not batch_is_allowed(cur, bid):
            return dict(ok=False, error="webapp can only modify VEP/Datchik/Kabel batches")
        cur.execute("UPDATE tblProduktItem SET ReportingPeriod = DataAcceptance "
                    "WHERE PurtNamber = %d AND DataAcceptance IS NOT NULL", bid)
        n = cur.rowcount
        conn.commit()
    return dict(ok=True, items=n)

@app.get("/api/planstats")
def api_planstats(to: str = "2100-01-01", pip: str = "",
                  from_: str = Query("2000-01-01", alias="from")):
    names = PLAN_NAMES + (("Первичный измерительный преобразователь",) if pip == "1" else ())
    ph = ",".join(["%s"] * len(names))
    with db() as conn, conn.cursor(as_dict=True) as cur:
        cur.execute(f"SELECT m.ProduktNameCalc AS name, m.ProduktShifrCalc AS shifr, COUNT(*) AS cnt "
                    f"FROM tblProduktItem i JOIN qdfMain m ON i.PurtNamber = m.ID "
                    f"WHERE i.DataAcceptance IS NOT NULL AND i.DataAcceptance >= %s AND i.DataAcceptance < %s "
                    f"AND m.ProduktNameCalc IN ({ph}) "
                    f"GROUP BY m.ProduktNameCalc, m.ProduktShifrCalc ORDER BY m.ProduktNameCalc, COUNT(*) DESC",
                    (from_, to) + names)
        raw = cur.fetchall()
    return dict(ok=True, items=[dict(name=r["name"], shifr=r["shifr"], cnt=r["cnt"]) for r in raw],
                **{"from": from_, "to": to})

# приёмка связанных изделий задания
@app.post("/api/acceptlinked/{task_id}")
def api_acceptlinked(task_id: int):
    with db() as conn, conn.cursor() as cur:
        cur.execute("SELECT ConfigID FROM qdfConfigEquipment WHERE ID = %d", task_id)
        row = cur.fetchone()
        if not row:
            return dict(ok=False, error="task not found")
        cfg = row[0]
        name_ph = ",".join(["%s"] * 3)
        cur.execute(f"UPDATE tblProduktItem SET ItemStatus = N'{ST_PRINYAT}', DataAcceptance = GETDATE(), "
                    f"ReportingPeriod = GETDATE(), LocationID = 3, UserName = 'webapp' "
                    f"WHERE ID IN (SELECT WHItemID FROM tblProduktConfigTable "
                    f"WHERE ProduktConfigID = %s AND WHItemID IS NOT NULL) "
                    f"AND (ItemStatus IS NULL OR ItemStatus <> N'{ST_PRINYAT}') "
                    f"AND (ItemStatus IS NULL OR ItemStatus NOT LIKE '{ST_SHIPPED_PREFIX}%') "
                    f"AND EXISTS (SELECT 1 FROM tblProduktItem i2 "
                    f"LEFT JOIN tblProducts p ON p.ID = i2.UNKDProductID "
                    f"LEFT JOIN qdfMain m ON m.ID = i2.PurtNamber WHERE i2.ID = tblProduktItem.ID "
                    f"AND (p.Produkt IN ({name_ph}) OR m.ProduktNameCalc IN ({name_ph})))",
                    (cfg,) + PLAN_NAMES + PLAN_NAMES)
        n_items = cur.rowcount
        cur.execute(f"UPDATE tblMain SET PartDataQC = CAST(GETDATE() AS date), PartStatus = N'3_На приемке' "
                    f"WHERE ID IN (SELECT DISTINCT i.PurtNamber FROM tblProduktItem i "
                    f"WHERE i.ID IN (SELECT WHItemID FROM tblProduktConfigTable "
                    f"WHERE ProduktConfigID = %s AND WHItemID IS NOT NULL) AND i.PurtNamber IS NOT NULL) "
                    f"AND ISNULL(PartStatus,'') <> N'4_Завершено'", (cfg,))
        n_batches = cur.rowcount
        conn.commit()
    return dict(ok=True, items=n_items, batches=n_batches, cfg=cfg)

@app.post("/api/planorder/{batch_id}")
def api_planorder(batch_id: int):
    """Заказ на производство в МС по партии (кнопка «Создать заказ» во вкладке план)."""
    import ms_ops
    try:
        code, out = ms_ops.create_production_order(batch_id)
    except Exception as e:
        return dict(ok=False, exit=1, output=f"ms_ops error: {e}")
    return dict(ok=code == 0, exit=code, output=out)


# ---------------------------------------------------------------- проливные (встроено)

@app.get("/api/proliv/{serial}")
def api_proliv(serial: str, refresh: str = ""):
    sys.path.insert(0, str(ROOT))
    import proliv
    store = ROOT / "proliv_data" / f"{serial}.json"
    if refresh != "1":
        if store.exists():
            return json.loads(store.read_text(encoding="utf-8"))
        return dict(found=False, serial=serial, path="", nocache=True)
    files = proliv.load_index()
    hits = [p for p in files if serial in os.path.basename(p)]
    rev = [p for p in hits if "обратное" in os.path.basename(p).lower()]
    main = [p for p in hits if p not in rev]
    result = dict(found=False, serial=serial, path="")
    pick = sorted(main, key=lambda p: (0 if " - ОК" in os.path.basename(p) else 1, p))
    if pick:
        result.update(found=True, path=pick[0], **proliv.parse(pick[0]))
    if rev:
        pickr = sorted(rev, key=lambda p: (0 if " - ОК" in os.path.basename(p) else 1, p))
        result["reverse"] = dict(found=True, path=pickr[0], **proliv.parse(pickr[0]))
    else:
        result["reverse"] = dict(found=False, path="")
    store.parent.mkdir(exist_ok=True)
    store.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
    return result

@app.get("/api/prolivpdf/{serial}")
def api_prolivpdf(serial: str, rev: str = ""):
    store = ROOT / "proliv_data" / f"{serial}.json"
    pdf = ROOT / "proliv_data" / (f"{serial}{'_rev' if rev == '1' else ''}.pdf")
    src = ""
    if store.exists():
        d = json.loads(store.read_text(encoding="utf-8"))
        src = (d.get("reverse") or {}).get("path", "") if rev == "1" else d.get("path", "")
    if not src or not os.path.exists(src):
        return dict(ok=False, error="proliv not found")
    if not pdf.exists():
        subprocess.run([SOFFICE, "--headless", "--convert-to", "pdf", "--outdir",
                        str(ROOT / "proliv_data"), src], capture_output=True, timeout=120,
                       creationflags=CREATE_NO_WINDOW)
        made = ROOT / "proliv_data" / (Path(src).stem + ".pdf")
        if made.exists():
            made.replace(pdf)
    if pdf.exists():
        return Response(pdf.read_bytes(), media_type="application/pdf")
    return dict(ok=False, error="conversion failed")

def _parse_proliv_sheet(sh):
    import proliv
    out = {}
    for key, ref in proliv.CELLS.items():
        r, c = proliv.cell_ref(ref)
        try:
            v = sh.cell_value(r, c)
            if isinstance(v, float) and v == int(v):
                v = int(v)
        except Exception:
            v = None
        out[key] = v
    return out

def _serial_from_proliv(cells, path_or_name):
    """Серийник ПИП: ячейка «номер» (D3), затем ПИП (B3, если число),
    затем имя файла (_N_16570_ или отдельное число 5-7 цифр)."""
    import re as _re
    for key in ("num", "pip"):
        m = _re.search(r"(\d{4,8})", str(cells.get(key) or ""))
        if m:
            return m.group(1)
    base = os.path.basename(path_or_name)
    m = re.search(r"_N[_ ](\d{3,8})(?=\D|$)", base)
    if m:
        return m.group(1)
    m = re.search(r"(?<![\d._])(\d{5,7})(?![\d._])", base)
    if m:
        return m.group(1)
    return ""

@app.get("/api/proliv-file")
def api_proliv_file(path: str = ""):
    # произвольный файл проливной по пути (для прошивки без поиска по Z:)
    import proliv
    p = (path or "").strip().strip('"')
    if not p or not os.path.isfile(p):
        return dict(ok=False, error="файл не найден: " + p)
    try:
        import xlrd
        sh = xlrd.open_workbook(p).sheet_by_index(0)
        cells = _parse_proliv_sheet(sh)
        return dict(ok=True, found=True, path=p,
                    serial=_serial_from_proliv(cells, p), **cells)
    except Exception as e:
        return dict(ok=False, error=f"не удалось разобрать файл: {e}")

@app.post("/api/proliv-file")
async def api_proliv_file_upload(request: Request, name: str = ""):
    # проливной файл, выбранный в браузере: сырые байты -> xlrd из памяти;
    # name - имя файла (для извлечения серийника из имени)
    data = await request.body()
    if not data:
        return dict(ok=False, error="пустой файл")
    try:
        import xlrd
        sh = xlrd.open_workbook(file_contents=data).sheet_by_index(0)
        cells = _parse_proliv_sheet(sh)
        return dict(ok=True, found=True, path=name or "(выбранный файл)",
                    serial=_serial_from_proliv(cells, name), **cells)
    except Exception as e:
        return dict(ok=False, error=f"не удалось разобрать файл: {e}")

# ---------------------------------------------------------------- op/* -> PS scripts

@app.post("/api/op/{op}/{task_id}")
async def api_op(op: str, task_id: int, request: Request):
    body = {}
    try:
        body = await request.json()
    except Exception:
        pass
    import ms_ops
    direct = {
        "create": lambda: ms_ops.sync_task(task_id),
        "serials": lambda: ms_ops.add_serials(task_id),
        "update": lambda: ms_ops.update_comment_ol(task_id),
    }
    # ms_ops блокирующие (SQL + МойСклад, до минуты): запускать в threadpool,
    # иначе event loop встаёт и весь сервер не отвечает на время операции
    if op in direct:
        try:
            code, out = await asyncio.to_thread(direct[op])
            return dict(ok=code == 0, exit=code, output=out)
        except Exception as e:
            return dict(ok=False, exit=1, output=f"ms_ops error: {e}")
    if op == "kompl":
        shifr, cnt = body.get("shifr", "").strip(), int(body.get("count") or 0)
        if not shifr or cnt < 1:
            return dict(ok=False, exit=1, output="shifr and count are required")
        try:
            code, out = await asyncio.to_thread(ms_ops.add_kompl, task_id, shifr, cnt)
        except Exception as e:
            return dict(ok=False, exit=1, output=f"ms_ops error: {e}")
        return dict(ok=code == 0, exit=code, output=out)
    if op == "remove":
        shifr, empty = body.get("shifr", "").strip(), body.get("empty") is True
        try:
            code, out = await asyncio.to_thread(ms_ops.remove_kompl, task_id, shifr or None, empty)
        except Exception as e:
            return dict(ok=False, exit=1, output=f"ms_ops error: {e}")
        return dict(ok=code == 0, exit=code, output=out)
    mapping = {
        "labels": (None, None),
    }
    if op == "labels":
        templates = [t for t in (body.get("templates") or []) if t in ("ske01", "die")]
        if not templates:
            return dict(ok=False, exit=1, output="pick at least one template (ske01, die)")
        code, out = run_ps(ROOT / "print_labels.ps1", ["-TaskId", str(task_id), "-Templates", "|".join(templates)])
        return dict(ok=code == 0, exit=code, output=out)
    if op == "kompl":
        shifr, cnt = body.get("shifr", "").strip(), int(body.get("count") or 0)
        if not shifr or cnt < 1:
            return dict(ok=False, exit=1, output="shifr and count are required")
        code, out = run_ps(SCRIPTS / "add_kompl.ps1", ["-TaskId", str(task_id), "-Shifr", shifr, "-Count", str(cnt)])
        return dict(ok=code == 0, exit=code, output=out)
    if op == "remove":
        shifr, empty = body.get("shifr", "").strip(), body.get("empty") is True
        args = ["-TaskId", str(task_id)]
        if empty:
            args.append("-Empty")
        else:
            if not shifr:
                return dict(ok=False, exit=1, output="shifr is required")
            args += ["-Shifr", shifr]
        code, out = run_ps(SCRIPTS / "remove_kompl.ps1", args)
        return dict(ok=code == 0, exit=code, output=out)
    if op not in mapping:
        return dict(ok=False, exit=1, output=f"unknown op {op}")
    script, args = mapping[op]
    code, out = run_ps(SCRIPTS / script, args)
    return dict(ok=code == 0, exit=code, output=out)

# ---------------------------------------------------------------- прошивка СКЭ

flash_state = {"busy": False, "file": None}

@app.post("/api/flash-ske")
async def api_flash_ske(request: Request):
    b = await request.json()
    serial = (b.get("serial") or "").strip()
    version = (b.get("version") or "").strip()
    port = (b.get("port") or "").strip()
    lm = b.get("lm") is True
    prol = b.get("proliv") or {}
    if not serial or not version or not prol.get("found"):
        return dict(ok=False, error="serial, version and proliv data required")
    volt = "220V"
    ident = ""
    if b.get("volt24") is True:
        volt = "24V"  # форс: патч 24V без подключённого прибора
    elif port:
        p = subprocess.run(["python", str(OWEN / "identify_pr200.py"), port, "--json"],
                           capture_output=True, timeout=30, env={**os.environ, "PYTHONIOENCODING": "utf-8"},
                           creationflags=CREATE_NO_WINDOW)
        try:
            ident = json.loads(p.stdout.decode("utf-8", errors="replace"))
            volt = {"PR200DCA": "24V", "PR200ACA": "220V"}.get(ident.get("model", ""), "220V")
        except Exception:
            pass
    # нативный мастер варианта питания (правильный FirmwareStream для прибора);
    # fallback на 220V + convert_supply - только если нативного 24V нет
    src = OWEN / "ske01" / f"V2.02.{version}_{volt}_replicator.exe"
    if not src.exists():
        src = OWEN / "ske01" / f"V2.02.{version}_220V_replicator.exe"
    out_dir = Path(os.environ.get("TEMP", ".")) / "ske_flash"
    out_dir.mkdir(exist_ok=True)
    stamp = datetime.now().strftime("%H%M%S")
    out_exe = out_dir / f"SKE_{version}_{volt}_{serial}_{stamp}.exe"
    q20 = prol["q_lm"] if lm else prol["q_m3h"]
    lines = [f"_InZn={serial}", "_In4mA=0", f"_In20mA={q20}"]
    npoints = 10 if version == "064" else 6
    for i in range(1, npoints + 1):
        kv = prol.get(f'K{i}')
        if kv is None or kv == '':
            lines.append(f"_InK{i}=0")  # точки 7..10 без пролива - ноль
            continue
        lines.append(f"_InK{i}={round(float(kv), 3)}")
        try:
            lines.append(f"_InFk{i}={int(float(prol[f'F{i}']))}")
        except (TypeError, ValueError):
            lines.append(f"_InFk{i}={prol[f'F{i}']}")
    lines.append(f"_InМаксРасход-лмин={prol['q_lm']}")
    lines.append(f"_IN-Мкуб_or_Л={'0' if lm else '1'}")  # 0=л/мин, 1=м3/час
    # 065 (РЕВ): реверсивные калибровки _InK1Р.. из обратной проливной;
    # нет обратной или поле пусто -> из основной таблицы (паритет с PS-версией)
    if version == "065":
        R = chr(0x420)  # Cyrillic uppercase Er
        rev = prol.get("reverse") if isinstance(prol.get("reverse"), dict) else None
        def to_d(v, fb):
            try:
                s = str(v).strip()
                return float(s) if s else fb
            except (TypeError, ValueError):
                return fb
        src_note = "REVERSE" if (rev and rev.get("found")) else "MAIN"
        for i in range(1, 7):
            lines.append(f"_InK{i}{R}={round(to_d(rev.get(f'K{i}') if rev else None, float(prol[f'K{i}'])), 3)}")
            # F-импульсы целочисленные: форматировать без .0 (патчер ждёт int)
            fv = to_d(rev.get(f'F{i}') if rev else None, float(prol[f'F{i}']))
            lines.append(f"_InFk{i}{R}={int(fv)}")
        print(f"REV: reverse coeffs source = {src_note}", flush=True)
    varfile = out_dir / "vars.txt"
    varfile.write_text("\n".join(lines), encoding="utf-8")
    p = subprocess.run(["python", str(ROOT / "flash_ske.py"), str(src), str(out_exe), str(varfile)],
                       capture_output=True, timeout=60, env={**os.environ, "PYTHONIOENCODING": "utf-8"},
                       creationflags=CREATE_NO_WINDOW)
    patch_out = p.stdout.decode("utf-8", errors="replace") + p.stderr.decode("utf-8", errors="replace")
    if p.returncode != 0 or not out_exe.exists():
        return dict(ok=False, error="patch failed", output=patch_out.strip())
    # 24V из 220V-мастера: convert кадров + замена FirmwareStream/DevTag по содержимому
    # (FirmwareStream одинакового размера - точечная замена без перестройки блоба)
    if volt == "24V":
        conv = out_dir / ("conv_" + out_exe.name)
        p2 = subprocess.run(["python", str(OWEN / "convert_supply.py"), str(out_exe), str(conv), "24V"],
                            capture_output=True, timeout=60, env={**os.environ, "PYTHONIOENCODING": "utf-8"},
                            creationflags=CREATE_NO_WINDOW)
        if p2.returncode == 0 and conv.exists():
            out_exe.unlink()
            conv.replace(out_exe)
        else:
            return dict(ok=False, error="24V conversion failed", output=patch_out + chr(10) + (p2.stdout or b"").decode("utf-8", errors="replace"))
        # FirmwareStream 220V -> 24V по содержимому (через ResourceReader)
        dumpfw = ROOT / "ms_dumpfw.ps1"
        fw220 = out_dir / "fw220.bin"
        fw24 = out_dir / "fw24.bin"
        # fw220 из out_exe (уже конвертирован и переименован), fw24 из нативного 24V-мастера
        subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
                        "-File", str(dumpfw), "-ExePath", str(out_exe), "-OutPath", str(fw220)], timeout=60,
                       creationflags=CREATE_NO_WINDOW)
        # донор FirmwareStream: нативный 24V-мастер той же версии, иначе любой 24V
        # (прошивка прибора ПР200-24 не зависит от версии проекта)
        native24 = OWEN / "ske01" / f"V2.02.{version}_24V_replicator.exe"
        if not native24.exists():
            candidates = sorted((OWEN / "ske01").glob("*_24V_replicator.exe"))
            if not candidates:
                return dict(ok=False, error="no 24V master in ske01 for FW transplant")
            native24 = candidates[0]
        subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
                        "-File", str(dumpfw), "-ExePath", str(native24), "-OutPath", str(fw24)], timeout=60,
                       creationflags=CREATE_NO_WINDOW)
        if not fw220.exists() or not fw24.exists() or fw220.stat().st_size != fw24.stat().st_size:
            return dict(ok=False, error="FW transplant skipped: size mismatch or dump failed")
        exe_bytes = bytearray(out_exe.read_bytes())
        pos = exe_bytes.find(fw220.read_bytes())
        if pos < 0:
            return dict(ok=False, error="FW220 bytes not found in converted exe")
        fw24b = fw24.read_bytes()
        exe_bytes[pos:pos + len(fw24b)] = fw24b
        # DevTag: PR200ACA -> PR200DCA (одинаковая длина)
        exe_bytes = bytearray(exe_bytes.replace(b"PR200ACA", b"PR200DCA"))
        out_exe.write_bytes(exe_bytes)
        patch_out += chr(10) + "[24V] FirmwareStream/DevTag заменены на 24V по содержимому"
    if not port:
        return dict(ok=True, output=patch_out + " (выбери порт ПР200 для прошивки)", exe=str(out_exe), flashed=False, started=False)

    def worker():
        flash_state["busy"] = True
        outf = out_dir / "flash_output.txt"
        outf.write_text("", encoding="utf-8")
        flash_state["file"] = outf
        with outf.open("a", encoding="utf-8") as f:
            subprocess.run([str(out_exe), f"-PORTNAME:{port}", "-ADDRESS:16", "-silent"],
                           stdout=f, stderr=subprocess.STDOUT, timeout=600,
                           creationflags=CREATE_NO_WINDOW)
        flash_state["busy"] = False

    threading.Thread(target=worker, daemon=True).start()
    return dict(ok=True, output=patch_out, exe=str(out_exe), flashed=True, started=True,
                ident=ident if isinstance(ident, str) else "", volt=volt)

@app.get("/api/flash-events")
async def api_flash_events():
    """SSE-стрим статуса прошивки: без клиентского опроса."""
    import asyncio
    from fastapi.responses import StreamingResponse

    async def gen():
        while True:
            f = flash_state.get("file")
            output = f.read_text(encoding="utf-8", errors="replace") if (f and f.exists()) else ""
            pvs = re.findall(r"progressValue=([0-9]+)", output)
            pms = re.findall(r"progressMaxValue=([0-9]+)", output)
            done = not flash_state.get("busy", False)
            exit_code = 0
            if done and output:
                if not (re.search(r"progressValue=100$", output, re.M) and "progressValue=150" in output):
                    exit_code = 1
            st = dict(running=not done, done=done, exitCode=exit_code, output=output,
                      progress=int(pvs[-1]) if pvs else 0,
                      progressMax=int(pms[-1]) if pms else 0)
            yield "data: " + json.dumps(st, ensure_ascii=False) + chr(10) + chr(10)

            if done:
                break
            await asyncio.sleep(0.2)
    return StreamingResponse(gen(), media_type="text/event-stream")


@app.get("/api/flash-status")
def api_flash_status():
    f = flash_state.get("file")
    output = f.read_text(encoding="utf-8", errors="replace") if (f and f.exists()) else ""
    pvs = re.findall(r"progressValue=([0-9]+)", output)
    pms = re.findall(r"progressMaxValue=([0-9]+)", output)
    done = not flash_state.get("busy", False)
    exit_code = 0
    if done and output:
        # success pattern (owen-logic skill): progressValue=150 seen + final 100 at line end
        if not (re.search(r"progressValue=100$", output, re.M) and "progressValue=150" in output):
            exit_code = 1
    return dict(running=not done, done=done, exitCode=exit_code, output=output,
                progress=int(pvs[-1]) if pvs else 0,
                progressMax=int(pms[-1]) if pms else 0)

# ---------------------------------------------------------------- serials stores

def _serial_store(name):
    return ROOT / name

@app.get("/api/flashserials")
def api_flashserials():
    # the frontend expects the bare {serial: value} object (PS version served the file as-is)
    return read_json_store(_serial_store("flash_serials.json"), {})

@app.post("/api/flashserial")
async def api_flashserial(request: Request):
    b = await request.json()
    p = _serial_store("flash_serials.json")
    data = read_json_store(p, {})
    serials = b.get("serials") or ([b["serial"]] if b.get("serial") else [])
    ts = datetime.now().strftime("%d.%m.%Y")
    if b.get("clear"):
        for s in serials:
            data.pop(s, None)
    else:
        for s in serials:
            data[s] = ts
    write_json_store(p, data)
    return dict(ok=True)

@app.get("/api/labelserials")
def api_labelserials():
    return read_json_store(_serial_store("label_serials.json"), {})

@app.post("/api/labelserial")
async def api_labelserial(request: Request):
    b = await request.json()
    p = _serial_store("label_serials.json")
    data = read_json_store(p, {})
    serials = b.get("serials") or ([b["serial"]] if b.get("serial") else [])
    ts = datetime.now().strftime("%d.%m.%Y")
    if b.get("clear"):
        for s in serials:
            data.pop(s, None)
    else:
        for s in serials:
            data[s] = ts
    write_json_store(p, data)
    return dict(ok=True)

@app.post("/api/labelcustom")
async def api_labelcustom(request: Request):
    b = await request.json()
    serials = [s.strip() for s in (b.get("serials") or []) if s.strip()]
    if not serials and (b.get("serial") or "").strip():
        serials = [b["serial"].strip()]
    if not serials:
        return dict(ok=False, output="нет серийных номеров")
    templates = [t for t in (b.get("templates") or []) if t in ("ske01", "die")]
    outputs = []
    code_all = 0
    # скрипт принимает один -Serial за вызов: печатаем по очереди
    for s in serials:
        code, out = run_ps(ROOT / "print_labels_custom.ps1", ["-Serial", s, "-Templates", "|".join(templates)])
        outputs.append(out)
        if code != 0:
            code_all = code
            break
    return dict(ok=code_all == 0, output=chr(10).join(outputs))

@app.get("/api/labelprint/{task_id}")
def api_labelprint(task_id: int):
    code, out = run_ps(ROOT / "print_labels.ps1", ["-TaskId", str(task_id)])
    return dict(ok=code == 0, output=out)

# ---------------------------------------------------------------- Modbus / OWEN / printer

@app.get("/api/modbus/ports")
def api_modbus_ports():
    sys.path.insert(0, str(ROOT))
    import modbus
    return dict(ports=modbus.list_ports())

@app.post("/api/modbus/read")
async def api_modbus_read(request: Request):
    b = await request.json()
    sys.path.insert(0, str(ROOT))
    import modbus
    return modbus.read_reg(b["port"], int(b.get("baud", 9600)), int(b.get("addr", 1)),
                           int(b.get("reg", 512)), int(b.get("count", 1)))

@app.post("/api/identify-pr200")
async def api_identify_pr200(request: Request):
    b = await request.json()
    port = (b.get("port") or "").strip()
    if not port:
        return dict(error="port required")
    p = subprocess.run(["python", str(OWEN / "identify_pr200.py"), port, "--json"],
                       capture_output=True, timeout=30, env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    try:
        return json.loads(p.stdout.decode("utf-8", errors="replace"))
    except Exception:
        return dict(error=p.stderr.decode("utf-8", errors="replace")[:200])

# --- printer: event-driven (no polling) ---
# Windows сама сообщает об изменении дерева USB-устройств (WMI Win32_DeviceChangeEvent).
# Фоновый поток ждёт событие -> debounce -> снимок статуса -> push всем SSE-подписчикам.
_printer_state = {"snap": None, "t": 0.0}
_printer_subs = set()
_printer_lock = threading.Lock()
_printer_loop = None

WATCHER_PS = """
$q = New-Object System.Management.WqlEventQuery 'SELECT * FROM Win32_DeviceChangeEvent'
$w = New-Object System.Management.ManagementEventWatcher $q
$null = $w.WaitForNextEvent()
Write-Output 'dev'
"""

def printer_snapshot():
    code, out = run_ps(PRINTER_SKILL / "printer-status.ps1", timeout=90)
    snap = dict(ok=code == 0, raw=out)
    with _printer_lock:
        _printer_state.update(snap=snap, t=time.time())
    return snap

def printer_push(snap):
    with _printer_lock:
        subs = list(_printer_subs)
    loop = _printer_loop
    if loop is None:
        return
    for q in subs:
        try:
            loop.call_soon_threadsafe(q.put_nowait, snap)
        except Exception:
            pass

WATCHER_MARKER = "webapp-fork-usb-watcher"
_watcher_proc = None

def kill_orphan_watchers():
    """Убить наблюдатели, утёкшие от прошлых запусков сервера (маркер в командной строке)."""
    out = subprocess.run(
        ["powershell", "-NoProfile", "-Command",
         "Get-CimInstance Win32_Process -Filter \"Name='powershell.exe'\" | "
         "Where-Object { $_.CommandLine -like '*" + WATCHER_MARKER + "*' } | "
         "ForEach-Object { Stop-Process -Id $_.ProcessId -Force }"],
        capture_output=True, timeout=30, creationflags=CREATE_NO_WINDOW)

def wait_usb_change():
    """Блокируется до первого изменения дерева устройств (любое USB и т.п.)."""
    global _watcher_proc
    try:
        _watcher_proc = subprocess.Popen(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command",
             WATCHER_MARKER + "; " + WATCHER_PS],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            creationflags=0x08000000)  # CREATE_NO_WINDOW - не показывать консоль наблюдателя
        _watcher_proc.wait(timeout=3600)
    except Exception:
        time.sleep(5)  # ворчер упал — подождать и перезапуститься
    finally:
        if _watcher_proc:
            try:
                _watcher_proc.kill()
            except Exception:
                pass
            _watcher_proc = None

def printer_broadcaster():
    # поток живёт всегда: любое исключение (в т.ч. таймаут PS-скрипта в момент
    # enumeration свежеподключённого устройства) логируется и цикл продолжается
    while True:
        try:
            wait_usb_change()
            time.sleep(4)  # debounce: PnP/драйверы должны осесть
            with _printer_lock:
                if time.time() - _printer_state["t"] < 8:
                    continue  # троттлинг: недавний снимок — событие дубль
            try:
                snap = printer_snapshot()
            except Exception:
                # самый тяжёлый момент (устройство только появилось) — дать время и повторить раз
                time.sleep(10)
                snap = printer_snapshot()
            printer_push(snap)
        except Exception as e:
            print("printer_broadcaster cycle failed:", repr(e), flush=True)
            time.sleep(15)

@app.on_event("startup")
async def _start_printer_broadcaster():
    global _printer_loop
    _printer_loop = asyncio.get_running_loop()
    kill_orphan_watchers()
    threading.Thread(target=printer_broadcaster, daemon=True).start()

@app.on_event("shutdown")
async def _stop_printer_watcher():
    global _watcher_proc
    if _watcher_proc:
        try:
            _watcher_proc.terminate()
        except Exception:
            pass

@app.get("/api/printer-events")
async def api_printer_events():
    import asyncio
    from fastapi.responses import StreamingResponse

    q = asyncio.Queue()
    with _printer_lock:
        _printer_subs.add(q)
        last, t0 = _printer_state["snap"], _printer_state["t"]

    async def gen():
        try:
            # сразу честный плейсхолдер; свежий снимок — в фоне (PS-скрипт занимает секунды)
            if last is not None and time.time() - t0 < 15:
                yield "data: " + json.dumps(last, ensure_ascii=False) + chr(10) + chr(10)
            snap = await asyncio.to_thread(printer_snapshot)
            yield "data: " + json.dumps(snap, ensure_ascii=False) + chr(10) + chr(10)
            while True:
                snap = await q.get()
                yield "data: " + json.dumps(snap, ensure_ascii=False) + chr(10) + chr(10)
        finally:
            with _printer_lock:
                _printer_subs.discard(q)

    return StreamingResponse(gen(), media_type="text/event-stream")


@app.get("/api/printer-status")
def api_printer_status():
    code, out = run_ps(PRINTER_SKILL / "printer-status.ps1", timeout=90)
    return dict(ok=code == 0, raw=out)

@app.post("/api/printer-query")
async def api_printer_query(request: Request):
    code, out = run_ps(ROOT / "printer-query.ps1", timeout=120)
    return dict(ok=code == 0, raw=out)

# ---------------------------------------------------------------- OL pdf / journal

@app.get("/api/olpdf/{task_id}")
def api_olpdf(task_id: int):
    import ms_ops
    ol_dir = ROOT / "ol_cache"
    ol_dir.mkdir(exist_ok=True)
    pdf = ol_dir / f"{task_id}.pdf"
    if not pdf.exists():
        out = ms_ops.Out()
        with ms_ops.db() as conn, conn.cursor(as_dict=True) as cur:
            head = ms_ops.sql_task_header(cur, task_id)
            if not head:
                return dict(ok=False, error="task not found")
            built = ms_ops.build_ol(task_id, head["ConfigID"], cur, out)
        if built:
            built.replace(pdf)
        else:
            return dict(ok=False, error="ol build failed: " + out.text[-300:])
    return Response(pdf.read_bytes(), media_type="application/pdf")

@app.post("/api/log")
async def api_log(request: Request):
    b = await request.json()
    line, tag = b.get("line", ""), b.get("tag", "app")
    if line:
        with open(ROOT / "journal.log", "a", encoding="utf-8") as f:
            f.write(f"[{datetime.now():%Y-%m-%d %H:%M:%S}] [{tag}] {line}\n")
    return dict(ok=True)

# ---------------------------------------------------------------- папки заданий на Z:

TASK_FOLDERS_DIR = os.environ.get(
    "TASK_FOLDERS_DIR", r"Z:\Пр-во_общ\_Задания в производство\SPWR-FACTORY")
_FOLDERS_STORE = ROOT / "task_folders.json"
_folders_cache = {"t": 0.0, "map": {}}
_folders_lock = threading.Lock()
# восстановить кэш с диска (переживает рестарт сервера)
try:
    _d0 = json.loads(_FOLDERS_STORE.read_text(encoding="utf-8-sig"))
    _folders_cache.update(t=_d0.get("t", 0), map=_d0.get("map", {}))
except Exception:
    pass

def scan_task_folders():
    """Обход папки заданий: старшие цифры имени = номер задания (ConfigID).
    Папки приоритетнее файлов, среди папок предпочтение имени без суффикса."""
    base = Path(TASK_FOLDERS_DIR)
    m = {}
    for e in os.scandir(base):
        mnum = re.match(r"^_?(\d+)", e.name)  # _1052 ... и 1052 ...
        if not mnum:
            continue
        num = int(mnum.group(1))
        try:
            is_dir = e.is_dir()
        except OSError:
            continue
        # приоритет: 1) папка 2) имя с "_" в начале (актуальные) 3) без суффикса-пробела
        cur = m.get(num)
        # ранг: 1 = папка с "_" в начале (актуальная), 2 = прочая папка, 3 = файл
        def rank(name, isd):
            if not isd:
                return 3
            return 1 if name.startswith("_") else 2
        better = cur is None or rank(e.name, is_dir) < rank(os.path.basename(cur["path"]), cur["is_dir"])
        if better:
            m[num] = {"path": str(base / e.name), "is_dir": is_dir}
    return m

@app.get("/api/task-folders")
async def api_task_folders(refresh: str = ""):
    with _folders_lock:
        cached = bool(_folders_cache["map"])
    if cached and refresh != "1":
        return dict(ok=True, map=_folders_cache["map"], cached=True)
    try:
        m = await asyncio.to_thread(scan_task_folders)
        with _folders_lock:
            _folders_cache.update(t=time.time(), map=m)
        try:
            _FOLDERS_STORE.write_text(json.dumps(
                {"t": _folders_cache["t"], "map": _folders_cache["map"]}, ensure_ascii=False), encoding="utf-8")
        except Exception:
            pass
        return dict(ok=True, map={str(k): {"path": v["path"], "is_dir": v["is_dir"]} for k, v in m.items()})
    except Exception as e:
        return dict(ok=False, error=f"scan failed: {e}")

@app.post("/api/open-folder")
async def api_open_folder(request: Request):
    b = await request.json()
    path = (b.get("path") or "").strip()
    abspath = os.path.abspath(path)
    if not abspath.lower().startswith(TASK_FOLDERS_DIR.lower()):
        return dict(ok=False, error="path outside task folders dir")
    if not os.path.exists(abspath):
        return dict(ok=False, error="folder not found")
    if os.path.isdir(abspath):
        os.startfile(abspath)  # открыть папку в Проводнике
    else:
        # файл — открыть родительскую папку с выделением
        subprocess.run(["explorer", "/select,", abspath])
    return dict(ok=True)

@app.get("/api/journal")
def api_journal():
    p = ROOT / "journal.log"
    text = p.read_text(encoding="utf-8") if p.exists() else "journal is empty"
    return PlainTextResponse(text, media_type="text/plain; charset=utf-8")

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=8088)
