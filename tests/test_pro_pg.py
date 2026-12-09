"""Версия Pro (PostgreSQL), 09.12.2026: копия базы pg_dump, проверка копии, возврат из копии, версия базы,
переезд Lite → Pro. Работает только при запуске тестов на PostgreSQL (CRM_TEST_PG=…), иначе пропускается."""
import os
import sqlite3
import uuid
from datetime import date, datetime, timezone
from decimal import Decimal

import pytest
from sqlalchemy import JSON, Boolean, Date, DateTime, Integer, Numeric, String, Text, Uuid, create_engine

PG = os.getenv("CRM_TEST_PG", "")
pytestmark = pytest.mark.skipif(not PG, reason="только на PostgreSQL")


def _scratch(name: str) -> str:
    """Отдельная чистая база на том же сервере PostgreSQL."""
    import psycopg
    base = PG.replace("postgresql+psycopg://", "postgresql://")
    with psycopg.connect(base, autocommit=True) as c:
        c.execute(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)")
        c.execute(f"CREATE DATABASE {name}")
    return PG.rsplit("/", 1)[0] + "/" + name


def test_backup_is_pg_dump(client):
    from app.services import backup
    p = backup.make("test")
    assert p and p.suffix == ".dump" and p.exists() and backup.check(p)
    assert any(x["name"] == p.name for x in backup.listing())


def test_dump_and_restore_scratch(tmp_path):
    from app.services import pgtools
    url = _scratch("crm_scratch_restore")
    with pgtools.connect(url) as c:
        c.execute("CREATE TABLE t (x text)")
        c.execute("INSERT INTO t VALUES ('до обновления')")
    f = pgtools.dump(tmp_path / "copy.dump", url)
    assert pgtools.check(f)
    with pgtools.connect(url) as c:
        c.execute("UPDATE t SET x = 'испорчено'")
    pgtools.restore(f, url)
    with pgtools.connect(url) as c:
        assert c.execute("SELECT x FROM t").fetchone()[0] == "до обновления"


def test_version_backup_and_newer_refused(client):
    from app.services import dbversion as dv, pgtools
    from app.version import VERSION
    dv.stamp()
    assert dv.db_version() == VERSION
    with pgtools.connect() as c:
        c.execute("UPDATE crm_meta SET value = '0.9.0' WHERE key = 'version'")
    r = dv.before_start()
    assert r["old"] == "0.9.0" and r["backup"].endswith(".dump") and f"до-{VERSION}-с-0.9.0" in r["backup"]
    with pgtools.connect() as c:
        c.execute("UPDATE crm_meta SET value = '99.0.0' WHERE key = 'version'")
    with pytest.raises(dv.NewerDatabase):
        dv.before_start()
    dv.stamp()
    assert dv.before_start()["backup"] == ""
    # CRM работает (к базе подключены) — откат не делается и ничего не меняет
    from app.db import engine
    with engine.connect():
        assert not dv.is_free()
        with pytest.raises(RuntimeError):
            dv.restore_last()
    assert dv.db_version() == VERSION


def test_restore_db_lists_copies_and_waits_for_stop(client):
    """«Вернуть копию базы»: копии видны (свежие сверху); пока CRM подключена к базе — ничего не трогает."""
    from app import restore_db
    from app.db import engine
    from app.services import backup
    p = backup.make("restore-test")
    lst = restore_db.copies()
    assert lst and lst[0] == p
    with engine.connect():
        with pytest.raises(RuntimeError, match="ничего не изменено"):
            restore_db.restore(p)


def _fill_value(col, i):
    t = col.type
    if isinstance(t, Uuid):
        return uuid.uuid4()
    if isinstance(t, (DateTime,)) or t.__class__.__name__ == "UTCDateTime":
        return datetime(2026, 11, 1, 10, i, tzinfo=timezone.utc)
    if isinstance(t, Date):
        return date(2026, 11, 1 + i)
    if isinstance(t, Boolean):
        return bool(i % 2)
    if isinstance(t, Numeric):
        return Decimal("12.34") + i
    if isinstance(t, Integer):
        return 100 + i
    if isinstance(t, JSON):
        return {"n": i, "текст": "проверка"}
    if isinstance(t, (String, Text)):
        # длиннее, чем String(n) в программе — так бывает в старых базах SQLite (длина там не проверяется)
        return f"Значение {i} " + "д" * 30
    return None


def test_lite_to_pro_every_table(tmp_path):
    """В каждую таблицу Lite — по 3 строки со всеми полями; переезд → в PostgreSQL то же число строк и те же суммы."""
    from app import to_pro
    from app.db import Base
    from app.version import VERSION
    src = tmp_path / "crm.db"
    eng = create_engine(f"sqlite:///{src.as_posix()}")
    Base.metadata.create_all(eng)
    with eng.begin() as c:
        for table in Base.metadata.sorted_tables:
            rows = [{col.name: _fill_value(col, i) for col in table.columns} for i in range(3)]
            c.execute(table.insert(), rows)
    eng.dispose()
    con = sqlite3.connect(str(src))
    con.execute("CREATE TABLE crm_meta (key TEXT PRIMARY KEY, value TEXT)")
    con.execute("INSERT INTO crm_meta VALUES ('version', ?)", (VERSION,))
    con.commit()
    con.close()
    url = _scratch("crm_scratch_move")
    rep = to_pro.migrate(src, url, say=lambda *_: None)
    assert rep["ok"], to_pro.report_text(rep, src, url)
    assert all(a == b == 3 for _, a, b in rep["tables"]), rep["tables"]
    assert rep["money"] and all(a == b for _, _, a, b in rep["money"])
    # второй раз в ту же базу — нельзя (данные уже есть)
    with pytest.raises(RuntimeError):
        to_pro.migrate(src, url, say=lambda *_: None)


def test_lite_to_pro_refuses_old_version(tmp_path):
    from app import to_pro
    src = tmp_path / "crm.db"
    con = sqlite3.connect(str(src))
    con.execute("CREATE TABLE crm_meta (key TEXT PRIMARY KEY, value TEXT)")
    con.execute("INSERT INTO crm_meta VALUES ('version', '0.9.0')")
    con.commit()
    con.close()
    with pytest.raises(RuntimeError, match="Сначала обновите"):
        to_pro.migrate(src, _scratch("crm_scratch_old"), say=lambda *_: None)
