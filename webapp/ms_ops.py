# -*- coding: utf-8 -*-
"""
Операции с МойСкладом и SQL «Учет клиентов» (порт PS-скриптов moysklad-production).
Функции возвращают (exit_code, output) для совместимости с /api/op/*.

- sync_task: создать задание или обновить (серийники + комментарий)
- add_serials: заменить серийники на существующем задании
- add_kompl / remove_kompl: комплектация в «Учет клиентов»
- update_comment_ol: комментарий + опросный лист
- build_ol_pdf: сборка одного PDF из источников (SQL -> build_pdf.py)
"""
import base64
import json
import re
import subprocess

CREATE_NO_WINDOW = 0x08000000  # дочерние процессы без консольного окна (сервер работает в фоне)
import sys
import uuid
from datetime import datetime
from pathlib import Path

import httpx
import pymssql

ROOT = Path(__file__).parent.absolute()
ZK = Path(__import__("os").environ.get("ZK_HOME", r"C:\Users\user\.zcode"))
TOKEN_FILE = ZK / "skills" / "moysklad" / "token.txt"
BUILD_PDF = ZK / "skills" / "moysklad-production" / "scripts" / "build_pdf.py"
API = "https://api.moysklad.ru/api/remap/1.2"

# секреты (SQL-пароль, токен) живут в config_local.py — файл в .gitignore
try:
    import config_local as _cfg
    SQL = dict(_cfg.SQL)
    _MS_TOKEN_FILE = _cfg.MS_TOKEN_FILE
    _MS_TOKEN = getattr(_cfg, "MS_TOKEN", "")
except ImportError:
    raise SystemExit("Нет webapp/config_local.py - скопируй config_local.example.py и заполни секреты")

TOKEN_FILE = _MS_TOKEN_FILE
_TOKEN_INLINE = _MS_TOKEN

# константы аккаунта (из create_pt.ps1)
ORG = "organization/330438e2-3c79-11f0-0a80-087e000d0623"
STORE_MAT = "store/013e366c-4078-11f0-0a80-06fb001045cf"
STORE_PROD = "store/3eeb2532-572c-11f0-0a80-1ab2000bb4b8"
STATE_PLAN = "productiontask/metadata/states/22fb7136-572d-11f0-0a80-01cc000b4e89"

PAT_VEP = "Вторичный электронный прибор"
PAT_KS = "Кабель соединительный"


class Out:
    def __init__(self):
        self.lines = []

    def w(self, s=""):
        self.lines.append(str(s))

    @property
    def text(self):
        return "\n".join(self.lines)


def db():
    return pymssql.connect(**SQL, charset="utf8")


def ms_client():
    token = _TOKEN_INLINE or (ROOT.parent / TOKEN_FILE).read_text(encoding="utf-8").strip()
    return httpx.Client(
        timeout=30,
        headers={"Authorization": f"Bearer {token}",
                 "Accept": "application/json;charset=utf-8",
                 "Content-Type": "application/json; charset=utf-8",
                 "User-Agent": "webapp-fork"})


def ms_all(cli, entity):
    rows, off = [], 0
    while True:
        r = cli.get(f"{API}/entity/{entity}", params={"limit": 100, "offset": off})
        if r.status_code != 200:
            raise RuntimeError(f"list {entity}: HTTP {r.status_code} {r.text[:200]}")
        d = r.json()
        rows += d.get("rows", [])
        if not d.get("meta", {}).get("nextHref"):
            return rows
        off += 100


def attach_file(cli, out, doc_id, path: Path):
    b64 = base64.b64encode(path.read_bytes()).decode()
    r = cli.post(f"{API}/entity/productiontask/{doc_id}/files",
                 json={"filename": path.name, "content": b64})
    if r.status_code == 200:
        out.w(f"FILE attached: {path.name}")
    else:
        out.w(f"ERROR attaching {path.name} : HTTP {r.status_code}")
        out.w(r.text[:300])


# ---------------------------------------------------------------- SQL helpers

def sql_task_header(cur, task_id):
    cur.execute("SELECT ConfigID, ClientName, Coment, DelyveryBefoDate FROM qdfConfigEquipment WHERE ID = %d", task_id)
    r = cur.fetchone()
    return r  # dict row


def collect_serials(cur, cfg):
    """серийники из комплектации: SerialNamberCalc -> PIPSerN, паддинг до 6, сортировка."""
    cur.execute("SELECT SerialNamberCalc, PIPSerN FROM qdfProduktConfigTable "
                "WHERE ProduktConfigID = %d ORDER BY ID", cfg)
    serials = []
    for r in cur.fetchall():
        ser = (r["SerialNamberCalc"] or "").strip() or (r["PIPSerN"] or "").strip()
        if ser and re.fullmatch(r"\d+", ser) and len(ser) < 6:
            ser = ser.zfill(6)
        if ser:
            serials.append(ser)
    nums = sorted(s for s in serials if re.fullmatch(r"\d+", s))
    rest = sorted(s for s in serials if not re.fullmatch(r"\d+", s))
    return nums + rest


def build_description(task_id, client, coment, cur, cfg):
    """'ID xxxx - Client продукция: SH1 - N шт, ... (Coment)'; ВЭП первыми, кабели в конце."""
    cur.execute("SELECT ProduktNameCalc, ProduktShifrCalc FROM qdfProduktConfigTable "
                "WHERE ProduktConfigID = %d", cfg)
    g_vep, g_ks = {}, {}
    for r in cur.fetchall():
        name = (r["ProduktNameCalc"] or "").strip()
        shifr = (r["ProduktShifrCalc"] or "").strip()
        if not shifr:
            continue
        if PAT_VEP in name:
            g_vep[shifr] = g_vep.get(shifr, 0) + 1
        elif PAT_KS in name:
            g_ks[shifr] = g_ks.get(shifr, 0) + 1
    parts = [f"{s} - {n} шт" for s, n in g_vep.items()] + \
            [f"{s} - {n} шт" for s, n in g_ks.items()]
    descr = f"ID {task_id} - {client}"
    if parts:
        descr += " продукция: " + ", ".join(parts)
    if coment:
        descr += f" ({coment})"
    return descr, g_vep, g_ks


def find_doc(cli, cfg, out=None):
    """задание по имени: точное cfg, затем cfg-N (свежее)."""
    rows = ms_all(cli, "productiontask")
    exact = [r for r in rows if r["name"] == str(cfg)]
    if exact:
        return exact[0]
    cands = [r for r in rows if re.fullmatch(rf"{cfg}(-\d+)?", r["name"])]
    if cands:
        return cands[0]
    return None


SEVENZIP = __import__("os").environ.get("SEVENZIP", r"C:\Program Files-Zipz.exe")
SOFFICE = __import__("os").environ.get(
    "LO_HOME", r"C:\Program Files\LibreOffice") + r"\program\soffice.exe"
IMG_EXT = {".jpg", ".jpeg", ".png", ".bmp", ".gif", ".tif", ".tiff"}
DOC_EXT = {".doc", ".docx", ".rtf", ".odt"}
ARC_EXT = {".zip", ".rar", ".7z"}


def _ol_add_leaf(path: Path, work: Path, ordered: list, out: Out):
    ext = path.suffix.lower()
    if ext in IMG_EXT or ext == ".pdf":
        ordered.append(str(path))
        return
    if ext in DOC_EXT:
        local = work / path.name
        local.write_bytes(path.read_bytes())
        subprocess.run([SOFFICE, "--headless", "--convert-to", "pdf", "--outdir",
                        str(work), str(local)], capture_output=True, timeout=300,
                       creationflags=CREATE_NO_WINDOW)
        pdf = local.with_suffix(".pdf")
        if pdf.exists():
            ordered.append(str(pdf))
        else:
            out.w(f"WARN: no pdf produced from {path}")
        return
    out.w(f"WARN: unsupported skipped: {path}")


def build_ol(task_id, cfg, cur, out):
    """один многостраничный PDF из всех Ol (картинки/pdf/doc/архивы 7z); Path|None."""
    cur.execute("SELECT DISTINCT Ol FROM qdfProduktConfigTable WHERE ProduktConfigID = %d "
                "AND Ol IS NOT NULL AND LTRIM(RTRIM(Ol)) <> ''", cfg)
    sources = [(r["Ol"] or "").strip() for r in cur.fetchall()]
    sources = [p for p in sources if Path(p).exists()]
    if not sources:
        return None
    import tempfile
    work = Path(tempfile.gettempdir()) / f"olpdf_{uuid.uuid4().hex}"
    work.mkdir(exist_ok=True)
    ordered = []
    for src in sources:
        p = Path(src)
        ext = p.suffix.lower()
        if ext in ARC_EXT:
            exdir = work / f"ex_{uuid.uuid4().hex}"
            exdir.mkdir(exist_ok=True)
            subprocess.run([SEVENZIP, "x", "-y", f"-o{exdir}", str(p)],
                           capture_output=True, timeout=300, creationflags=CREATE_NO_WINDOW)
            for inner in sorted(exdir.rglob("*")):
                if inner.is_file():
                    if inner.suffix.lower() in ARC_EXT:
                        out.w(f"WARN: nested archive skipped: {inner.name}")
                    else:
                        _ol_add_leaf(inner, work, ordered, out)
        else:
            _ol_add_leaf(p, work, ordered, out)
    if not ordered:
        out.w("ERROR: nothing to build pdf from")
        return None
    pdf = work / f"ID {task_id} - {cfg} опросный лист.pdf"
    out.w(f"OL: building single pdf from {len(ordered)} part(s)")
    env = {**__import__("os").environ, "PYTHONIOENCODING": "utf-8"}
    p = subprocess.run([sys.executable, str(BUILD_PDF), str(pdf), *ordered],
                       capture_output=True, timeout=600, env=env,
                       creationflags=CREATE_NO_WINDOW)
    for line in (p.stdout or b"").decode("utf-8", errors="replace").splitlines():
        if line.strip():
            out.w("  " + line.strip())
    return pdf if pdf.exists() else None


# ---------------------------------------------------------------- operations

def create_task(task_id, dry_run=False):
    out = Out()
    with db() as conn, conn.cursor(as_dict=True) as cur:
        head = sql_task_header(cur, task_id)
        if not head:
            out.w(f"ERROR: no task with ID {task_id}")
            return 1, out.text
        cfg = head["ConfigID"]
        client = head["ClientName"] or ""
        coment = (head["Coment"] or "").strip()
        ship = head["DelyveryBefoDate"]
        description, g_vep, g_ks = build_description(task_id, client, coment, cur, cfg)
        serials = collect_serials(cur, cfg)
        cur.execute("SELECT ProduktNameCalc, ProduktShifrCalc, SerialNamberCalc, PIPSerN "
                    "FROM qdfProduktConfigTable WHERE ProduktConfigID = %d", cfg)
        rows_raw = cur.fetchall()
    shifr_order = list(g_vep.keys()) + list(g_ks.keys())
    if not shifr_order:
        out.w(f"ERROR: no VEP/Kabel positions found in komplektation of zadanie {cfg}")
        return 1, out.text

    with ms_client() as cli:
        # уникальное имя: cfg, cfg-1, cfg-2...
        names = {r["name"].lower() for r in ms_all(cli, "productiontask")}
        doc_name, i = str(cfg), 0
        while doc_name.lower() in names:
            i += 1
            doc_name = f"{cfg}-{i}"
        if doc_name != str(cfg):
            out.w(f"NOTE: name {cfg} already taken, using {doc_name} instead")

        # техкарты: "SHIFR (Weipu)" приоритетно, затем точный "SHIFR"
        plan_by_name = {r["name"].lower(): r["id"] for r in ms_all(cli, "processingplan")}
        prod_rows, missing = [], []
        for shifr in shifr_order:
            cnt = g_vep.get(shifr, g_ks.get(shifr))
            plan_id = None
            for cand in (f"{shifr} (Weipu)", shifr):
                if cand.lower() in plan_by_name:
                    plan_id = plan_by_name[cand.lower()]
                    out.w(f"ROW: {shifr} x{cnt} -> plan '{cand}'")
                    break
            if not plan_id:
                missing.append(shifr)
                continue
            prod_rows.append({
                "processingPlan": {"meta": {"href": f"{API}/entity/processingplan/{plan_id}",
                                            "type": "processingplan", "mediaType": "application/json"}},
                "productionVolume": cnt})
        if missing:
            out.w("ERROR: no processing plan for shifr: " + ", ".join(missing))
            return 1, out.text

        payload = {
            "name": doc_name,
            "description": description,
            "reserve": True,
            "organization": {"meta": {"href": f"{API}/entity/{ORG}", "type": "organization",
                                      "mediaType": "application/json"}},
            "materialsStore": {"meta": {"href": f"{API}/entity/{STORE_MAT}", "type": "store",
                                        "mediaType": "application/json"}},
            "productsStore": {"meta": {"href": f"{API}/entity/{STORE_PROD}", "type": "store",
                                       "mediaType": "application/json"}},
            "productionRows": prod_rows,
            "state": {"meta": {"href": f"{API}/entity/{STATE_PLAN}", "type": "state",
                               "mediaType": "application/json"}},
        }
        if isinstance(ship, (datetime,)):
            payload["deliveryPlannedMoment"] = ship.strftime("%Y-%m-%d %H:%M:%S")
        out.w("PAYLOAD:")
        out.w(json.dumps(payload, ensure_ascii=False, indent=1))
        if dry_run:
            out.w("SERIALS: " + ", ".join(serials))
            out.w("DryRun: nothing created")
            return 0, out.text

        r = cli.post(f"{API}/entity/productiontask", json=payload)
        if r.status_code != 200:
            out.w(f"ERROR creating: HTTP {r.status_code}")
            out.w(r.text[:500])
            return 1, out.text
        doc = r.json()
        out.w(f"CREATED id={doc['id']} name={doc['name']} reserve={doc.get('reserve')}")

        with db() as conn, conn.cursor(as_dict=True) as cur:
            ol_pdf = build_ol(task_id, cfg, cur, out)
        if ol_pdf:
            attach_file(cli, out, doc["id"], ol_pdf)

        if serials:
            txt_name = f"ID {task_id} - {cfg} серийные номера.txt"
            tmp = Path(__import__("tempfile").gettempdir()) / f"ser_{uuid.uuid4().hex}" / txt_name
            tmp.parent.mkdir(exist_ok=True)
            tmp.write_bytes("\r\n".join(serials).encode("ascii"))
            out.w(f"SERIALS: {len(serials)} -> {txt_name}")
            attach_file(cli, out, doc["id"], tmp)
        else:
            out.w("WARN: no serial numbers in komplektation")
        out.w(f"LINK: https://online.moysklad.ru/app/#productiontask/edit?id={doc['id']}")
    return 0, out.text


def add_serials(task_id):
    out = Out()
    with db() as conn, conn.cursor(as_dict=True) as cur:
        head = sql_task_header(cur, task_id)
        if not head:
            out.w(f"ERROR: no task with ID {task_id}")
            return 1, out.text
        cfg = head["ConfigID"]
        serials = collect_serials(cur, cfg)
    if not serials:
        out.w(f"WARN: no serial numbers in komplektation of zadanie {cfg}, nothing to add")
        return 0, out.text
    with ms_client() as cli:
        doc = find_doc(cli, cfg, out)
        if not doc:
            out.w(f"ERROR: no production task named {cfg} (or {cfg}-N) found")
            return 1, out.text
        out.w(f"TARGET: name={doc['name']} id={doc['id']}")
        rf = cli.get(f"{API}/entity/productiontask/{doc['id']}/files")
        for f in rf.json().get("rows", []):
            if (f.get("filename") or "").endswith(".txt"):
                cli.delete(f["meta"]["href"])
                out.w(f"DELETED old {f['filename']}")
        txt_name = f"ID {task_id} - {cfg} серийные номера.txt"
        tmp = Path(__import__("tempfile").gettempdir()) / txt_name
        tmp.write_bytes("\r\n".join(serials).encode("ascii"))
        b64 = base64.b64encode(tmp.read_bytes()).decode()
        r = cli.post(f"{API}/entity/productiontask/{doc['id']}/files",
                     json={"filename": txt_name, "content": b64})
        if r.status_code == 200:
            out.w(f"ATTACHED: {txt_name} ({len(serials)} numbers)")
        else:
            out.w(f"ERROR attaching: HTTP {r.status_code}")
            return 1, out.text
        out.w("SERIALS: " + ", ".join(serials))
        out.w(f"LINK: https://online.moysklad.ru/app/#productiontask/edit?id={doc['id']}")
    return 0, out.text


def update_comment_ol(task_id, with_ol=True):
    out = Out()
    with db() as conn, conn.cursor(as_dict=True) as cur:
        head = sql_task_header(cur, task_id)
        if not head:
            out.w(f"ERROR: no task {task_id}")
            return 1, out.text
        cfg = head["ConfigID"]
        description, _, _ = build_description(task_id, head["ClientName"] or "",
                                              (head["Coment"] or "").strip(), cur, cfg)
        ol_pdf = build_ol(task_id, cfg, cur, out) if with_ol else None
    with ms_client() as cli:
        doc = find_doc(cli, cfg, out)
        if not doc:
            out.w(f"ERROR: no production task named {cfg}")
            return 1, out.text
        out.w(f"TARGET: name={doc['name']} id={doc['id']}")
        full = cli.get(f"{API}/entity/productiontask/{doc['id']}").json()
        payload = {
            "name": full["name"],
            "description": description,
            "reserve": full.get("reserve"),
            "applicable": full.get("applicable"),
            "organization": {"meta": {"href": full["organization"]["meta"]["href"],
                                      "type": "organization", "mediaType": "application/json"}},
            "materialsStore": {"meta": {"href": full["materialsStore"]["meta"]["href"],
                                        "type": "store", "mediaType": "application/json"}},
            "productsStore": {"meta": {"href": full["productsStore"]["meta"]["href"],
                                       "type": "store", "mediaType": "application/json"}},
        }
        # productionRows сознательно не передаются (см. скилл: ошибка 26108)
        if full.get("deliveryPlannedMoment"):
            payload["deliveryPlannedMoment"] = full["deliveryPlannedMoment"]
        if full.get("state"):
            payload["state"] = {"meta": {"href": full["state"]["meta"]["href"],
                                         "type": "state", "mediaType": "application/json"}}
        r = cli.put(f"{API}/entity/productiontask/{doc['id']}", json=payload)
        out.w(f"PUT: HTTP {r.status_code}")
        if r.status_code != 200:
            out.w(r.text[:300])
            return 1, out.text
        if with_ol:
            rf = cli.get(f"{API}/entity/productiontask/{doc['id']}/files")
            for f in rf.json().get("rows", []):
                fn = f.get("filename") or ""
                if fn.endswith(".pdf") or fn.endswith(".jpg"):
                    cli.delete(f["meta"]["href"])
                    out.w(f"DELETED {fn}")
            if ol_pdf:
                attach_file(cli, out, doc["id"], ol_pdf)
            else:
                out.w("WARN: no OL sources in komplektation")
    return 0, out.text


def sync_task(task_id):
    """создать ИЛИ обновить: нет задания -> create; есть -> серийники + комментарий."""
    out = Out()
    with db() as conn, conn.cursor(as_dict=True) as cur:
        head = sql_task_header(cur, task_id)
        if not head:
            out.w(f"ERROR: no task with ID {task_id}")
            return 1, out.text
        cfg = head["ConfigID"]
    with ms_client() as cli:
        doc = find_doc(cli, cfg)
    if not doc:
        out.w(f"MODE: create (no task named {cfg})")
        code, text = create_task(task_id)
        return code, out.text + "\n" + text
    out.w(f"MODE: update (task named {cfg} exists, id={doc['id']})")
    c1, t1 = add_serials(task_id)
    c2, t2 = update_comment_ol(task_id, with_ol=False)
    return (0 if (c1 == 0 and c2 == 0) else 1), out.text + "\n" + t1 + "\n" + t2


def add_kompl(task_id, shifr, count, dry_run=False):
    out = Out()
    with db() as conn, conn.cursor(as_dict=True) as cur:
        cur.execute("SELECT ConfigID FROM qdfConfigEquipment WHERE ID = %d", task_id)
        row = cur.fetchone()
        if not row:
            out.w(f"ERROR: no task with ID {task_id}")
            return 1, out.text
        cfg = row["ConfigID"]
        out.w(f"TASK: ID {task_id} -> zadanie {cfg}")
        cur.execute("SELECT COUNT(*) AS n FROM qdfProduktItem pi "
                    "WHERE pi.AutoInvoiceIDCalc IS NULL AND pi.ProduktShifrCalc = %s", shifr)
        free = cur.fetchone()["n"]
        if free == 0:
            out.w(f"SKIP: [{shifr}] no free items at all (requested {count})")
            return 0, out.text
        if free < count:
            out.w(f"WARN: [{shifr}] requested {count}, free only {free} -> continuing with available {free}")
        take = min(count, free)
        # приоритет: сначала принятые на склад (2_принят), потом остальные по ID
        cur.execute("SELECT TOP %d pi.ID AS id, pi.SerialNamber AS ser, pi.ProduktShifrCalc AS sh, "
                    "pi.ItemStatus AS st FROM qdfProduktItem pi "
                    "WHERE pi.AutoInvoiceIDCalc IS NULL AND pi.ProduktShifrCalc = %s "
                    "ORDER BY CASE WHEN pi.ItemStatus = N'2_принят' THEN 0 ELSE 1 END, pi.ID",
                    (take, shifr))
        items = cur.fetchall()
        acc = sum(1 for r in items if r["st"] == "2_принят")
        if acc:
            out.w(f"PRIOR: принятых среди добавляемых: {acc} из {len(items)}")
        added = 0
        for r in items:
            if dry_run:
                out.w(f"WOULD ADD: zadanie {cfg} <- item id={r['id']} [{r['sh']}] ser=[{r['ser']}] status=[{r['st']}]")
                continue
            cur.execute("INSERT INTO tblProduktConfigTable (ProduktConfigID, ItemID, WHItemID) "
                        "VALUES (%d, %d, %d)", (cfg, r["id"], r["id"]))
            out.w(f"ADDED: kompl row <- item id={r['id']} [{r['sh']}] ser=[{r['ser']}] status=[{r['st']}]")
            added += 1
        if dry_run:
            out.w("DryRun: nothing inserted")
            return 0, out.text
        if added == 0:
            conn.rollback()
            out.w("ERROR: nothing added")
            return 1, out.text
        cur.execute("UPDATE tblConfigEquipment SET DateTrueElectro = CAST(GETDATE() AS DATE) "
                    "WHERE ConfigID = %d", cfg)
        conn.commit()
        cur.execute("SELECT CONVERT(varchar, DateTrueElectro, 120) AS d FROM qdfConfigEquipment "
                    "WHERE ConfigID = %d", cfg)
        out.w(f"UPDATED soglasovanie elektronnoy chasti (DateTrueElectro) = {cur.fetchone()['d']}")
        cur.execute("SELECT ID, ProduktNameCalc, ProduktShifrCalc, SerialNamberCalc FROM "
                    "qdfProduktConfigTable WHERE ProduktConfigID = %d ORDER BY ID", cfg)
        rows = cur.fetchall()
        out.w(f"=== komplektaciya of zadanie {cfg} ({len(rows)} rows) ===")
        for r in rows:
            out.w(f"  {r['ID']} | {r['ProduktNameCalc']} | {r['ProduktShifrCalc']} | ser=[{r['SerialNamberCalc']}]")
    return 0, out.text


def remove_kompl(task_id, shifr=None, empty=False, dry_run=False):
    out = Out()
    with db() as conn, conn.cursor(as_dict=True) as cur:
        cur.execute("SELECT ConfigID FROM qdfConfigEquipment WHERE ID = %d", task_id)
        row = cur.fetchone()
        if not row:
            out.w(f"ERROR: no task with ID {task_id}")
            return 1, out.text
        cfg = row["ConfigID"]
        out.w(f"TASK: ID {task_id} -> zadanie {cfg}")
        if empty:
            cur.execute("SELECT k.ID AS kid, k.WHItemID AS wh, pi.SerialNamber AS ser, "
                        "pi.ItemStatus AS st, k.ProduktNameCalc AS name FROM qdfProduktConfigTable k "
                        "LEFT JOIN tblProduktItem pi ON k.WHItemID = pi.ID "
                        "WHERE k.ProduktConfigID = %d AND (k.ProduktShifrCalc IS NULL "
                        "OR LTRIM(RTRIM(k.ProduktShifrCalc)) = '') ORDER BY k.ID", cfg)
        else:
            cur.execute("SELECT k.ID AS kid, k.WHItemID AS wh, pi.SerialNamber AS ser, "
                        "pi.ItemStatus AS st, k.ProduktNameCalc AS name FROM qdfProduktConfigTable k "
                        "LEFT JOIN tblProduktItem pi ON k.WHItemID = pi.ID "
                        "WHERE k.ProduktConfigID = %d AND k.ProduktShifrCalc = %s ORDER BY k.ID",
                        (cfg, shifr))
        rows = cur.fetchall()
        what = "empty shifr" if empty else f"shifr [{shifr}]"
        if not rows:
            out.w(f"WARN: zadanie {cfg} has no positions with {what} - nothing to delete")
            return 0, out.text
        for r in rows:
            out.w(f"ROW: kompl {r['kid']} (item {r['wh']}) name=[{r['name']}] ser=[{r['ser']}] status=[{r['st']}]")
        if dry_run:
            out.w("DryRun: nothing deleted")
            return 0, out.text
        for r in rows:
            cur.execute("DELETE FROM tblProduktConfigTable WHERE ID = %d", r["kid"])
            out.w(f"DELETED kompl row {r['kid']} (item {r['wh']} is free again)")
        conn.commit()
        cur.execute("SELECT ID, ProduktNameCalc, ProduktShifrCalc FROM qdfProduktConfigTable "
                    "WHERE ProduktConfigID = %d ORDER BY ID", cfg)
        rows = cur.fetchall()
        out.w(f"=== komplektaciya of zadanie {cfg} ({len(rows)} rows left) ===")
        for r in rows:
            out.w(f"  {r['ID']} | {r['ProduktNameCalc']} | {r['ProduktShifrCalc']}")
    return 0, out.text


def create_production_order(batch_id):
    """Заказ на производство в МойСкладе по партии: имя = ID партии,
    техкарта = шифр (приоритет "(Weipu)"), объём = количество партии.
    Склад не передаём — используется склад по умолчанию (не менять его)."""
    out = Out()
    with db() as conn, conn.cursor(as_dict=True) as cur:
        cur.execute("SELECT m.PartProduktCount AS cnt, p.ProduktShifr AS shifr "
                    "FROM qdfMain m JOIN tblProducts p ON m.PurtProduktID = p.ID "
                    "WHERE m.ID = %d", batch_id)
        r = cur.fetchone()
        if not r:
            out.w(f"ERROR: no batch {batch_id}")
            return 1, out.text
        cnt, shifr = r["cnt"], r["shifr"]
    if not shifr:
        out.w(f"ERROR: batch {batch_id} has no shifr")
        return 1, out.text
    with ms_client() as cli:
        # защита от дублей: заказ с таким именем уже есть -> отказ
        existing = cli.get(f"{API}/entity/processingorder",
                           params={"limit": 10, "filter": f"name={batch_id}"}).json().get("rows", [])
        if existing:
            ex = existing[0]
            out.w(f"ERROR: заказ на производство name={batch_id} уже существует "
                  f"(id={ex['id']}, qty={ex.get('quantity')})")
            out.w(f"LINK: https://online.moysklad.ru/app/#processingorder/edit?id={ex['id']}")
            return 1, out.text
        plan = None
        for cand in (f"{shifr} (Weipu)", shifr):
            rows = cli.get(f"{API}/entity/processingplan",
                           params={"limit": 100, "filter": f"name={cand}"}).json().get("rows", [])
            if rows:
                plan = rows[0]
                out.w(f"PLAN: {cand} -> {plan['name']}")
                break
        if not plan:
            out.w(f"ERROR: no processing plan for shifr {shifr} (tried '(Weipu)' suffix)")
            return 1, out.text
        # статус нового заказа: "Планируется" (если такой статус заведён в МойСкладе)
        state_meta = None
        try:
            mstates = cli.get(f"{API}/entity/processingorder/metadata").json().get("states", [])
            for st in mstates:
                nm = (st.get("name") or "").strip().lower()
                if nm == "планируется" or nm.startswith("планир"):
                    state_meta = {"meta": {"href": st["meta"]["href"], "type": "state",
                                           "mediaType": "application/json"}}
                    break
            if not state_meta:
                out.w("WARN: статус 'Планируется' не найден в МойСкладе - заказ создастся со статусом по умолчанию")
        except Exception as e:
            out.w(f"WARN: не удалось получить статусы заказов: {e}")
        # материалы из техкарты: positions с пересчётом количества на объём партии + резерв
        # (API не автозаполняет материалы из карты и не даёт дописать их позже -
        # только одним куском в момент создания; reserve - поле каждой позиции)
        plan_mats = cli.get(f"{API}/entity/processingplan/{plan['id']}/materials").json().get("rows", [])
        positions = []
        for m in plan_mats:
            q = round(m.get("quantity", 0) * cnt, 4)
            positions.append({"assortment": {"meta": m["assortment"]["meta"]},
                              "quantity": q, "reserve": q})
        payload = {
            "name": str(batch_id),
            "quantity": cnt,
            "processingPlan": {"meta": {"href": plan["meta"]["href"], "type": "processingplan",
                                        "mediaType": "application/json"}},
            "organization": {"meta": {"href": f"{API}/entity/{ORG}", "type": "organization",
                                      "mediaType": "application/json"}},
            "positions": positions,
            # склад НЕ передаём сознательно: остаётся склад по умолчанию (из карты/настроек)
        }
        if state_meta:
            payload["state"] = state_meta
        r = cli.post(f"{API}/entity/processingorder", json=payload)
        if r.status_code != 200:
            out.w(f"ERROR creating: HTTP {r.status_code}")
            out.w(r.text[:400])
            return 1, out.text
        d = r.json()
        saved = cli.get(f"{API}/entity/processingorder/{d['id']}/positions").json().get("rows", [])
        out.w(f"CREATED заказ name={d['name']} qty={d.get('quantity')} plan={plan['name']} "
              f"materials={len(saved)} (зарезервировано)")
        out.w(f"LINK: https://online.moysklad.ru/app/#processingorder/edit?id={d['id']}")
    return 0, out.text


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("op", choices=["sync", "create", "serials", "update", "add_kompl", "remove_kompl"])
    ap.add_argument("-TaskId", type=int, required=True)
    ap.add_argument("-Shifr")
    ap.add_argument("-Count", type=int, default=1)
    ap.add_argument("-Empty", action="store_true")
    ap.add_argument("-DryRun", action="store_true")
    a = ap.parse_args()
    ops = dict(
        sync=lambda: sync_task(a.TaskId),
        create=lambda: create_task(a.TaskId, a.DryRun),
        serials=lambda: add_serials(a.TaskId),
        update=lambda: update_comment_ol(a.TaskId),
        add_kompl=lambda: add_kompl(a.TaskId, a.Shifr or "", a.Count, a.DryRun),
        remove_kompl=lambda: remove_kompl(a.TaskId, a.Shifr, a.Empty, a.DryRun),
    )
    code, text = ops[a.op]()
    print(text)
    sys.exit(code)
