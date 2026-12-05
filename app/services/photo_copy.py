"""Копия фото (02.12.2026, брат, архивы — шаг 1 из 12).

Зачем: копия базы (backup.py) хранит всё, кроме файлов фото. Фото лежат в data/photos (наряды, машины, разбор, склад,
инструмент, списания) и в media (логотип, значок) — здесь мы держим их полную копию.

Куда: data/backups/photos и data/backups/media. Вторая папка (флешка / второй диск) — при установке на СТО (шаг 8).
Как:
- sync(): дописывает новые и изменённые файлы (сравнение по размеру и времени). Каждую ночь (nightly.py) и кнопкой
  «Обновить копию сейчас». Первый раз копируются все фото.
- Фото удалили из CRM (чистка старых, «Удалить» в «Фотоархиве») — в копии оно хранится ещё GONE_DAYS дней («на всякий
  случай»), потом убирается. Пропало сразу много (больше половины, папку стёрли, диск сломался) — копия НИЧЕГО не
  удаляет и показывает предупреждение: нужно «Восстановить фото».
- restore(): возвращает в CRM только недостающие файлы. Что есть — не трогаем. Фото, удалённое из CRM нарочно (в базе
  на него ссылки нет), обратно не возвращается; если базу вернули из копии и она на него ссылается — возвращается.
Список файлов копии и отметки — data/backups/photos.json.
Работает одинаково на любой базе (SQLite / PostgreSQL): база нужна только чтобы узнать, на какие файлы есть ссылки.
"""
import json
import logging
import shutil
from datetime import datetime, timedelta
from pathlib import Path

from ..config import DATA_DIR, MEDIA_DIR

log = logging.getLogger("crm.photo_copy")
GONE_DAYS = 30
# Что копируем: (имя в копии, папка CRM)
SOURCES = (("photos", lambda: DATA_DIR / "photos"), ("media", lambda: MEDIA_DIR))
# Колонки с путями к файлам внутри data/photos (во всех таблицах — новые таблицы с такими полями учтутся сами)
FILE_COLUMNS = ("file", "thumb", "photo", "photo_thumb")


def root() -> Path:
    return DATA_DIR / "backups"


def _manifest_path() -> Path:
    return root() / "photos.json"


def _load(base: Path | None = None) -> dict:
    """base — папка копии фото в другом месте («Места для копий» → «Копия фото»); пусто — своя (data/backups)."""
    p = (base / "photos.json") if base is not None else _manifest_path()
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save(m: dict):
    root().mkdir(parents=True, exist_ok=True)
    tmp = _manifest_path().with_suffix(".tmp")
    tmp.write_text(json.dumps(m, ensure_ascii=False), encoding="utf-8")
    tmp.replace(_manifest_path())


def _scan(folder: Path) -> dict[str, tuple[int, int]]:
    """Файлы папки: путь внутри неё (через /) → (размер, время изменения в секундах)."""
    out = {}
    if not folder.exists():
        return out
    for f in folder.rglob("*"):
        if f.is_file():
            try:
                s = f.stat()
            except OSError:
                continue
            out[f.relative_to(folder).as_posix()] = (s.st_size, int(s.st_mtime))
    return out


def _safe(base: Path, rel: str) -> Path | None:
    p = (base / rel).resolve()
    return p if base.resolve() in p.parents else None


def sync(now: datetime | None = None) -> dict:
    """Дописать в копию новые и изменённые фото. Возвращает: сколько скопировано, всего, пропало, предупреждение."""
    now = now or datetime.now()
    m = _load()
    files_m = m.setdefault("files", {})
    gone_m = m.setdefault("gone", {})
    res = {"copied": 0, "removed": 0, "n": 0, "size": 0, "missing": 0, "warning": False}
    for name, src_fn in SOURCES:
        src, dst = src_fn(), root() / name
        cur = _scan(src)
        known = files_m.setdefault(name, {})
        gone = gone_m.setdefault(name, {})
        for rel, (size, mt) in cur.items():
            if known.get(rel) == [size, mt] and (dst / rel).exists():
                gone.pop(rel, None)
                continue
            target = _safe(dst, rel)
            if target is None:
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            try:
                shutil.copy2(src / rel, target)
            except OSError:
                log.exception("Не скопировано фото %s", rel)
                continue
            known[rel] = [size, mt]
            gone.pop(rel, None)
            res["copied"] += 1
        # Пропавшие из CRM. Пропало больше половины — это поломка, а не чистка: ничего не удаляем.
        lost = [r for r in known if r not in cur]
        mass = bool(lost) and (not cur or (len(known) >= 20 and len(lost) > len(known) / 2))
        if mass:
            res["warning"] = True
        for rel in lost:
            if mass:
                continue
            since = gone.setdefault(rel, now.isoformat(timespec="minutes"))
            try:
                old = datetime.fromisoformat(since) < now - timedelta(days=GONE_DAYS)
            except ValueError:
                old = False
            if old:
                p = _safe(dst, rel)
                if p is not None:
                    try:
                        p.unlink()
                    except OSError:
                        pass
                known.pop(rel, None)
                gone.pop(rel, None)
                res["removed"] += 1
        res["missing"] += len(lost)
        res["n"] += len(known)
        res["size"] += sum(v[0] for v in known.values())
    m["last"] = now.isoformat(timespec="minutes")
    m["last_copied"] = res["copied"]
    m["warning"] = res["warning"]
    _save(m)
    return res


def _referenced(db) -> set[str]:
    """Пути фото (внутри data/photos), на которые есть ссылки в базе — во всех таблицах с полями фото."""
    from sqlalchemy import select
    from .. import models  # noqa: F401 — все таблицы в Base.metadata
    from ..db import Base
    out = set()
    for t in Base.metadata.sorted_tables:
        cols = [c for c in t.columns if c.name in FILE_COLUMNS]
        for c in cols:
            for v in db.scalars(select(c).where(c.is_not(None), c != "")):
                out.add(str(v).replace("\\", "/"))
    return out


def plan(db=None, base: Path | None = None) -> dict:
    """Что вернёт «Восстановить фото»: недостающие файлы по папкам (без удалённых нарочно). base — копия в другом месте."""
    m = _load(base)
    ref = _referenced(db) if db is not None else set()
    out = {"files": [], "n": 0, "size": 0}
    for name, src_fn in SOURCES:
        src, dst = src_fn(), (base or root()) / name
        known = m.get("files", {}).get(name, {})
        gone = m.get("gone", {}).get(name, {})
        # Удалённое нарочно: пропало давно (отмечено «пропало») и в базе на него ссылки нет.
        # При массовой пропаже отметки не ставятся — возвращается всё.
        for rel, (size, _mt) in known.items():
            if (src / rel).exists() or not (dst / rel).exists():
                continue
            if rel in gone and not m.get("warning") and not (name == "photos" and rel in ref):
                continue
            out["files"].append((name, rel))
            out["n"] += 1
            out["size"] += size
    return out


def restore(db=None, base: Path | None = None) -> dict:
    """Вернуть недостающие фото из копии (base — из другого места). Существующие файлы не трогаем."""
    p = plan(db, base)
    done = 0
    for name, rel in p["files"]:
        src_fn = dict(SOURCES)[name]
        target = _safe(src_fn(), rel)
        if target is None or target.exists():
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            shutil.copy2((base or root()) / name / rel, target)
            done += 1
        except OSError:
            log.exception("Не восстановлено фото %s", rel)
    if done:
        sync()   # отметки «пропало» у вернувшихся снимаются
    return {"restored": done, "size": p["size"]}


def status(db=None) -> dict:
    """Для экрана: когда обновлялась копия, сколько файлов в копии и в CRM, сколько вернёт «Восстановить»."""
    m = _load()
    n_copy = size_copy = n_crm = 0
    for name, src_fn in SOURCES:
        known = m.get("files", {}).get(name, {})
        n_copy += len(known)
        size_copy += sum(v[0] for v in known.values())
        n_crm += len(_scan(src_fn()))
    p = plan(db)
    missing, missing_size = p["n"], p["size"]
    kept = sum(len(g) for g in m.get("gone", {}).values())
    last = None
    if m.get("last"):
        try:
            last = datetime.fromisoformat(m["last"])
        except ValueError:
            pass
    return {"last": last, "n": n_copy, "size": size_copy, "crm": n_crm, "missing": missing,
            "missing_size": missing_size, "kept": kept,
            "warning": bool(m.get("warning")), "last_copied": m.get("last_copied", 0), "days": GONE_DAYS,
            "folder": root()}
