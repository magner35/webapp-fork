# -*- coding: utf-8 -*-
"""Настройки вебаппа: токен МойСклада и авторизация SQL.
Отдельный роутер, подключается в server.py. Секреты хранит в config_local.py
(в .gitignore), применяет в рантайме без перезапуска."""
import json
from pathlib import Path

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

router = APIRouter()

NL = chr(10)
ROOT = Path(__file__).parent.absolute()


def _mask(s):
    s = str(s or "")
    return (s[:6] + "…" + s[-4:]) if len(s) > 14 else ("•" * len(s))


def _cfg():
    import server
    return server


def _write_config_local(sql: dict, token_file: str):
    lines = [
        "# Локальные секреты приложения. Файл в .gitignore - не коммитить!",
        "SQL = dict(",
        f"    server={sql['server']!r},",
        f"    user={sql['user']!r},",
        f"    password={sql['password']!r},",
        f"    database={sql['database']!r},",
        "    login_timeout=15,",
        "    timeout=120,",
        ")",
        "# Токен МойСклада можно держать файлом или вписать сюда напрямую",
        f"MS_TOKEN_FILE = {token_file!r}",
        "",
        'MS_TOKEN = ""  # если непусто - используется вместо файла',
    ]
    (ROOT / "config_local.py").write_text(NL.join(lines) + NL, encoding="utf-8")


@router.get("/api/settings")
def api_settings_get():
    srv = _cfg()
    try:
        tok = srv.ms_token()
    except Exception:
        tok = ""
    sql_masked = {k: (_mask(v) if k == "password" else v) for k, v in srv.SQL.items()}
    return JSONResponse(dict(ok=True, sql=sql_masked,
                             tokenMasked=_mask(tok) if tok else "",
                             tokenFile=srv._MS_TOKEN_FILE))


@router.post("/api/settings")
async def api_settings_post(request: Request):
    srv = _cfg()
    import ms_ops
    b = await request.json()
    new_sql = dict(srv.SQL)
    for k in ("server", "user", "password", "database"):
        v = (b.get(k) or "").strip()
        if v and ("•" not in v) and ("…" not in v):
            new_sql[k] = v
    token = (b.get("token") or "").strip()
    token_file = (b.get("tokenFile") or srv._MS_TOKEN_FILE).strip()
    _write_config_local(new_sql, token_file)
    # применить в рантайме без перезапуска
    srv.SQL.clear()
    srv.SQL.update(new_sql)
    ms_ops.SQL.clear()
    ms_ops.SQL.update(new_sql)
    ms_ops._TOKEN_INLINE = ""
    tok_show = ""
    if token:
        tf = ROOT.parent / token_file
        tf.parent.mkdir(parents=True, exist_ok=True)
        tf.write_text(token, encoding="utf-8")
        tok_show = _mask(token)
    sql_masked = {k: (_mask(v) if k == "password" else v) for k, v in srv.SQL.items()}
    return JSONResponse(dict(ok=True, sql=sql_masked,
                             tokenMasked=tok_show or _mask(srv.ms_token())))
