"""Версия базы и безопасное обновление (09.12.2026, брат: «как будем обновлять»).

В базе хранится номер версии CRM, которая последней с ней работала (таблица crm_meta, ключ version).
При запуске (до любых изменений базы, `before_start`):
- база новая (пустая) — ничего не делаем;
- база от более СТАРОЙ версии (поставили обновление) — отдельная копия «перед обновлением»
  data/backups/updates/crm-до-<новая>-с-<старая>-ГГГГ-ММ-ДД_ЧЧ-ММ.db (эти копии сами не удаляются — по ним откат);
- база от более НОВОЙ версии (поставили старую программу поверх новой) — CRM НЕ запускается: старая программа
  могла бы испортить новую базу. Откат — только вместе с копией базы «перед обновлением» (`restore_last`).
После запуска (структура базы дополнена — create_all, add_missing_columns, разовые исправления) — `stamp` пишет
текущую версию.

Почему не Alembic: все изменения CRM — новые таблицы и колонки, их уже 40+ раз безопасно добавляют create_all +
add_missing_columns на рабочей базе. 09.12.2026 (версия Pro) проверено: тот же способ работает и на PostgreSQL
(351 тест на PostgreSQL). Alembic подключим, когда понадобится первое изменение, которое так не сделать
(переименовать / сменить тип колонки), — с текущей версией как исходной точкой. Копия «перед обновлением» есть всегда."""
import logging
import shutil
import sqlite3
from datetime import datetime
from pathlib import Path

from ..config import DATA_DIR, DATABASE_URL
from ..version import VERSION
from . import pgtools

# 09.12.2026 (версия Pro): на PostgreSQL то же самое — копия pg_dump (.dump), откат — pg_restore
PG = pgtools.is_pg()
EXT = pgtools.SUFFIX if PG else ".db"

log = logging.getLogger("crm.version")


class NewerDatabase(RuntimeError):
    pass


def _path() -> Path | None:
    if not DATABASE_URL.startswith("sqlite:///"):
        return None
    return Path(DATABASE_URL.removeprefix("sqlite:///"))


def parse(v: str) -> tuple:
    try:
        return tuple(int(x) for x in str(v).strip().split("."))
    except ValueError:
        return (0,)


def folder() -> Path:
    return DATA_DIR / "backups" / "updates"


def read(con) -> str:
    con.execute("CREATE TABLE IF NOT EXISTS crm_meta (key TEXT PRIMARY KEY, value TEXT)")
    row = con.execute("SELECT value FROM crm_meta WHERE key = 'version'").fetchone()
    return row[0] if row else ""


def _has_data(con) -> bool:
    if PG:
        return bool(con.execute("SELECT to_regclass('public.branches')").fetchone()[0])
    return bool(con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='branches'").fetchone())


def _connect():
    """Соединение с базой: SQLite-файл или PostgreSQL. None — базы (файла) ещё нет."""
    if PG:
        return pgtools.connect()
    p = _path()
    if not p or not p.exists():
        return None
    return sqlite3.connect(str(p), timeout=30)


def _write_version(con):
    q = ("INSERT INTO crm_meta (key, value) VALUES ('version', {0}) "
         "ON CONFLICT(key) DO UPDATE SET value = excluded.value").format("%s" if PG else "?")
    con.execute(q, (VERSION,))


def before_start() -> dict:
    """До изменений базы. Возвращает {"old": версия базы, "new": версия программы, "backup": путь копии или ""}."""
    out = {"old": "", "new": VERSION, "backup": ""}
    con = _connect()
    if con is None:
        return out
    try:
        old = read(con)
        con.commit()
        fresh = not _has_data(con)
    finally:
        con.close()
    out["old"] = old
    if fresh:
        return out
    if old and parse(old) > parse(VERSION):
        raise NewerDatabase(
            f"База от более новой версии CRM ({old}), а запущена версия {VERSION}. Старая программа может испортить "
            f"новую базу, поэтому CRM не запущена. Поставьте версию {old} или верните копию базы «перед обновлением» "
            f"(папка {folder()}).")
    if parse(old or "0") < parse(VERSION):
        # обновление (или первая версия с номером): отдельная копия, которая сама не удаляется
        folder().mkdir(parents=True, exist_ok=True)
        dst = folder() / f"crm-до-{VERSION}-с-{old or 'без-номера'}-{datetime.now():%Y-%m-%d_%H-%M-%S}{EXT}"
        if PG:
            pgtools.dump(dst)
            out["backup"] = str(dst)
            log.warning("Обновление CRM %s → %s, копия базы: %s", old or "—", VERSION, dst)
            return out
        src = sqlite3.connect(str(_path()), timeout=30)
        try:
            to = sqlite3.connect(str(dst))
            try:
                src.backup(to)
            finally:
                to.close()
        finally:
            src.close()
        out["backup"] = str(dst)
        log.warning("Обновление CRM %s → %s, копия базы: %s", old or "—", VERSION, dst)
    return out


def stamp():
    """Структура базы дополнена — записать версию программы."""
    con = _connect() if PG or _path() else None
    if con is None and not PG and _path():
        con = sqlite3.connect(str(_path()), timeout=30)
    if con is None:
        return
    try:
        read(con)
        _write_version(con)
        con.commit()
    finally:
        con.close()


def db_version() -> str:
    con = _connect()
    if con is None:
        return ""
    try:
        return read(con)
    finally:
        con.close()


def last_backup() -> Path | None:
    files = sorted(folder().glob("crm-до-*" + EXT), key=lambda f: f.stat().st_mtime, reverse=True) if folder().exists() else []
    return files[0] if files else None


def restore_last() -> Path | None:
    """Откат: вернуть базу из последней копии «перед обновлением». CRM должна быть ОСТАНОВЛЕНА (вызывает
    установщик / `python -m app.rollback`). Текущая база сохраняется рядом: crm-после-неудачного-обновления-….db."""
    if PG:
        return _restore_last_pg()
    p, src = _path(), last_backup()
    if not p or not src:
        return None
    # 09.12.2026: первая версия вернула базу, пока CRM ещё закрывалась, — закрываясь, CRM дописала свои изменения
    # в возвращённую базу. Теперь: база должна быть свободна (никто не держит файл), иначе — ничего не трогаем.
    if not db_free(p):
        raise RuntimeError("CRM ещё работает (файл базы занят) — откат не сделан, ничего не изменено")
    if p.exists():
        keep = folder() / f"crm-после-неудачного-обновления-{datetime.now():%Y-%m-%d_%H-%M-%S}.db"
        src_con = sqlite3.connect(str(p), timeout=30)   # вместе с тем, что ещё в -wal
        try:
            to = sqlite3.connect(str(keep))
            try:
                src_con.backup(to)
            finally:
                to.close()
        finally:
            src_con.close()
    for extra in (p.with_name(p.name + "-wal"), p.with_name(p.name + "-shm")):
        if extra.exists():
            extra.unlink()
    shutil.copyfile(src, p)
    # проверка: в базе та же версия, что в копии
    want = _version_of(src)
    if _version_of(p) != want:
        raise RuntimeError(f"После возврата в базе не та версия (ждали {want}) — сообщите разработчику")
    return src


def _version_of(path: Path) -> str:
    con = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
    try:
        row = con.execute("SELECT value FROM crm_meta WHERE key = 'version'").fetchone()
        return row[0] if row else ""
    except sqlite3.Error:
        return ""
    finally:
        con.close()


def db_free(p: Path) -> bool:
    """Файл базы никто не держит открытым (Windows не даёт переименовать занятый файл)."""
    if not p.exists():
        return True
    tmp = p.with_name(p.name + ".check")
    try:
        p.rename(tmp)
    except OSError:
        return False
    tmp.rename(p)
    return True


def _restore_last_pg() -> Path | None:
    """Откат на PostgreSQL: база должна быть свободна (CRM остановлена); текущая — в копию «после неудачного обновления»."""
    src = last_backup()
    if not src:
        return None
    if pgtools.other_connections():
        raise RuntimeError("CRM ещё работает (к базе подключены) — откат не сделан, ничего не изменено")
    pgtools.dump(folder() / f"crm-после-неудачного-обновления-{datetime.now():%Y-%m-%d_%H-%M-%S}{EXT}")
    pgtools.restore(src)
    return src


def is_free() -> bool:
    """CRM отпустила базу: SQLite — файл никто не держит, PostgreSQL — к базе никто не подключён."""
    if PG:
        return pgtools.other_connections() == 0
    p = _path()
    return not p or db_free(p)
