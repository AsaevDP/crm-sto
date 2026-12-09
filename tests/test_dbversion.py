"""Версия базы и безопасное обновление (09.12.2026): копия «перед обновлением», запрет старой программы на новой
базе, откат из копии."""
import sqlite3

import pytest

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
