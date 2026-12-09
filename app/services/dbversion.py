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

Почему не Alembic сейчас: на SQLite все изменения CRM — новые таблицы и колонки, их уже 40+ раз безопасно
добавляют create_all + add_missing_columns на рабочей базе. Alembic (пошаговые миграции) понадобится для
переезда на PostgreSQL (этап 3) — подключим тогда, начиная с этой версии как исходной точки."""
import logging
import shutil
import sqlite3
from datetime import datetime
from pathlib import Path

from ..config import DATA_DIR, DATABASE_URL
from ..version import VERSION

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
    return bool(con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='branches'").fetchone())


def before_start() -> dict:
    """До изменений базы. Возвращает {"old": версия базы, "new": версия программы, "backup": путь копии или ""}."""
    p = _path()
    out = {"old": "", "new": VERSION, "backup": ""}
    if not p or not p.exists():
        return out
    con = sqlite3.connect(str(p), timeout=30)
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
        dst = folder() / f"crm-до-{VERSION}-с-{old or 'без-номера'}-{datetime.now():%Y-%m-%d_%H-%M-%S}.db"
        src = sqlite3.connect(str(p), timeout=30)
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
    p = _path()
    if not p:
        return
    con = sqlite3.connect(str(p), timeout=30)
    try:
        read(con)
        con.execute("INSERT INTO crm_meta (key, value) VALUES ('version', ?) "
                    "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (VERSION,))
        con.commit()
    finally:
        con.close()


def db_version() -> str:
    p = _path()
    if not p or not p.exists():
        return ""
    con = sqlite3.connect(str(p), timeout=30)
    try:
        return read(con)
    finally:
        con.close()


def last_backup() -> Path | None:
    files = sorted(folder().glob("crm-до-*.db"), key=lambda f: f.stat().st_mtime, reverse=True) if folder().exists() else []
    return files[0] if files else None


def restore_last() -> Path | None:
    """Откат: вернуть базу из последней копии «перед обновлением». CRM должна быть ОСТАНОВЛЕНА (вызывает
    установщик / `python -m app.rollback`). Текущая база сохраняется рядом: crm-после-неудачного-обновления-….db."""
    p, src = _path(), last_backup()
    if not p or not src:
        return None
    if p.exists():
        keep = folder() / f"crm-после-неудачного-обновления-{datetime.now():%Y-%m-%d_%H-%M-%S}.db"
        shutil.copy2(p, keep)
    for extra in (p.with_name(p.name + "-wal"), p.with_name(p.name + "-shm")):
        if extra.exists():
            extra.unlink()
    shutil.copy2(src, p)
    return src
