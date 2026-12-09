"""Версия базы и безопасное обновление (09.12.2026): копия «перед обновлением», запрет старой программы на новой
базе, откат из копии."""
import os
import sqlite3

import pytest

# Эти проверки — про файл SQLite (Lite). У PostgreSQL (Pro) свои: tests/test_pro_pg.py
pytestmark = pytest.mark.skipif(bool(os.getenv("CRM_TEST_PG")), reason="только SQLite")

from app.services import dbversion as dv
from app.version import VERSION


def _set(path, v):
    con = sqlite3.connect(str(path))
    dv.read(con)
    con.execute("INSERT INTO crm_meta (key, value) VALUES ('version', ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value", (v,))
    con.commit()
    con.close()


def test_stamp_update_backup_and_newer_refused(client):
    dv.stamp()
    assert dv.db_version() == VERSION
    _set(dv._path(), "0.9.0")                       # «старая версия» базы → обновление
    r = dv.before_start()
    assert r["old"] == "0.9.0" and r["backup"] and f"до-{VERSION}-с-0.9.0" in r["backup"]
    assert dv.last_backup().name in r["backup"]
    _set(dv._path(), "99.0.0")                      # база новее программы — не запускаемся
    with pytest.raises(dv.NewerDatabase):
        dv.before_start()
    dv.stamp()
    assert dv.before_start()["backup"] == ""        # та же версия — копии «перед обновлением» нет


def test_restore_last(tmp_path, monkeypatch):
    db = tmp_path / "crm.db"
    upd = tmp_path / "updates"
    monkeypatch.setattr(dv, "_path", lambda: db)
    monkeypatch.setattr(dv, "folder", lambda: upd)
    con = sqlite3.connect(str(db))
    con.execute("CREATE TABLE branches (id TEXT)")
    con.execute("CREATE TABLE t (x TEXT)")
    con.execute("INSERT INTO t VALUES ('до обновления')")
    con.commit()
    con.close()
    _set(db, "0.9.0")
    assert dv.before_start()["backup"]
    con = sqlite3.connect(str(db))
    con.execute("UPDATE t SET x = 'испорчено'")
    con.commit()
    con.close()
    assert dv.restore_last()
    con = sqlite3.connect(str(db))
    assert con.execute("SELECT x FROM t").fetchone()[0] == "до обновления"
    con.close()
    assert list(upd.glob("crm-после-неудачного-обновления-*.db"))   # испорченная база тоже сохранена


def test_restore_refuses_while_db_open(tmp_path, monkeypatch):
    """09.12.2026: откат, пока CRM ещё держит базу, — нельзя (закрываясь, она дописала бы своё в возвращённую базу)."""
    db = tmp_path / "crm.db"
    upd = tmp_path / "updates"
    monkeypatch.setattr(dv, "_path", lambda: db)
    monkeypatch.setattr(dv, "folder", lambda: upd)
    con = sqlite3.connect(str(db))
    con.execute("CREATE TABLE branches (id TEXT)")
    con.commit()
    con.close()
    _set(db, "0.9.0")
    dv.before_start()
    _set(db, "1.0.2")
    held = sqlite3.connect(str(db))          # «CRM ещё работает»
    held.execute("SELECT 1").fetchone()
    held.execute("BEGIN")
    held.execute("INSERT INTO branches VALUES ('x')")
    try:
        assert not dv.db_free(db)
        with pytest.raises(RuntimeError):
            dv.restore_last()
        assert dv._version_of(db) == "1.0.2"   # ничего не тронуто
    finally:
        held.rollback()
        held.close()
    assert dv.db_free(db)
    dv.restore_last()
    assert dv._version_of(db) == "0.9.0"


def test_rollback_asks_before(tmp_path, monkeypatch, capsys):
    """«Откатить обновление»: без «да» ничего не меняется; клавиша Y на русской раскладке («н») — тоже «да»."""
    from app import rollback
    db = tmp_path / "crm.db"
    upd = tmp_path / "updates"
    monkeypatch.setattr(dv, "_path", lambda: db)
    monkeypatch.setattr(dv, "folder", lambda: upd)
    con = sqlite3.connect(str(db))
    con.execute("CREATE TABLE branches (id TEXT)")
    con.commit()
    con.close()
    _set(db, "0.9.0")
    dv.before_start()
    monkeypatch.setattr("builtins.input", lambda _p="": "n")
    assert rollback.main([]) == 1 and not list(upd.glob("crm-после-*"))
    monkeypatch.setattr("builtins.input", lambda _p="": "н")
    assert rollback.main([]) == 0 and list(upd.glob("crm-после-*"))
    assert "Откат обновления CRM СТО" in capsys.readouterr().out
