"""Места для копий (05.12.2026, брат): второе, третье… место, куда CRM сама кладёт КОПИЮ всех данных.

Основное место — внутри папки программы (data/: база, фото, архивы, копии) — не меняется и не переносится.
Места 2, 3… — второй диск, флешка, сетевая папка: туда только КОПИЯ, в папку «CRM-СТО копия»:
  База/            — копии базы, сжатые (crm-ГГГГ-ММ-ДД.zip): 14 последних дней + по одной на неделю за 2 месяца +
                     по одной на месяц за год (keep_dates); лишние удаляются сами;
  Архивы/          — то же, что папка архивов CRM (клиенты, разделы, «Бухгалтерия», журнал);
  Копия фото/      — то же, что копия фото CRM (data/backups: photos, media, photos.json);
  КОПИИ — КАК УСТРОЕНО.txt, _место.json (когда и что скопировано).
Переписывается только изменившееся (размер и время файла). Когда: каждую ночь после архивов (nightly.py) и кнопкой.
Защита: диска нет (флешку вынули) — пропускаем, мало места — не пишем (предупреждение), ошибка одного места не мешает
остальным. Напоминание («!» админу) — если копии нет дольше, чем выбрано у места (2 / 8 / 14 / 30 дней), или была ошибка,
или места хватит меньше чем на год. Список мест — настройка copy_places (только этой установки, в архив не идёт).
"""
import json
import logging
import os
import shutil
import sqlite3
import tempfile
import uuid
import zipfile
from datetime import date, datetime, timedelta
from pathlib import Path

from sqlalchemy.orm import Session

from ..config import DATA_DIR, ROOT
from . import settings as st

log = logging.getLogger("crm.copy_places")
KEY = "copy_places"
FOLDER = "CRM-СТО копия"
DB_DIR, ARCH_DIR, PHOTO_DIR = "База", "Архивы", "Копия фото"
INFO = "_место.json"
REMIND = {2: "2 дня — диск подключён всегда", 8: "8 дней — флешка раз в неделю", 14: "14 дней — флешка реже",
          30: "30 дней — флешка раз в месяц"}
DEFAULT_REMIND = 14
RESERVE = 1024 ** 3          # оставляем на диске свободным хотя бы 1 ГБ
KEEP_DAYS, KEEP_WEEKS, KEEP_MONTHS = 14, 8, 12


# ---------- Список мест ----------
def places(db: Session, bid) -> list[dict]:
    return list(st.get(db, bid, KEY).get("places") or [])


def _save(db: Session, bid, lst: list[dict]):
    st.put(db, bid, KEY, {"places": lst})


def _find(lst, pid):
    return next((p for p in lst if p.get("id") == pid), None)


def main_path() -> Path:
    return DATA_DIR.resolve()


def _drive(p: Path) -> str:
    """Диск папки: на Windows буква (C:), иначе устройство (по ближайшей существующей папке)."""
    p = Path(p)
    if p.drive:
        return p.drive.upper()
    q = p
    while not q.exists() and q.parent != q:
        q = q.parent
    try:
        return str(os.stat(q).st_dev)
    except OSError:
        return ""


def check_path(path: str, lst: list[dict], skip_id: str = "") -> tuple[str, Path | None]:
    """Можно ли сюда класть копию. Ошибка (текст) или ''."""
    raw = (path or "").strip().strip('"')
    if not raw:
        return "Впишите папку, например D:\\CRM-копия или E:\\", None
    p = Path(raw)
    if not p.is_absolute():
        return "Нужен полный адрес папки — с буквой диска, например D:\\CRM-копия", None
    rp = p.resolve()
    for base in (ROOT.resolve(), DATA_DIR.resolve()):
        if rp == base or base in rp.parents:
            return "Это папка самой программы — копию нужно класть в другое место (лучше на другой диск)", None
    for x in lst:
        if x.get("id") != skip_id and Path(x.get("path", "")).resolve() == rp:
            return "Это место уже есть в списке", None
    return "", p


def add(db: Session, bid, path: str, remind: int, user=None) -> str:
    lst = places(db, bid)
    err, p = check_path(path, lst)
    if err:
        return err
    lst.append({"id": uuid.uuid4().hex[:12], "path": str(p), "active": True,
                "remind": remind if remind in REMIND else DEFAULT_REMIND, "added_at": _now(), "last_at": "",
                "last_error": "", "hist": []})
    _save(db, bid, lst)
    return ""


def change(db: Session, bid, pid: str, path: str) -> str:
    """Сменить папку: на новом месте копия делается заново (полная), старая остаётся где была."""
    lst = places(db, bid)
    x = _find(lst, pid)
    if not x:
        return "Место не найдено"
    err, p = check_path(path, lst, skip_id=pid)
    if err:
        return err
    x.update(path=str(p), last_at="", last_error="", hist=[], changed_at=_now())
    _save(db, bid, lst)
    return ""


def update(db: Session, bid, pid: str, **kw) -> str:
    lst = places(db, bid)
    x = _find(lst, pid)
    if not x:
        return "Место не найдено"
    if "active" in kw:
        x["active"] = bool(kw["active"])
    if "remind" in kw and kw["remind"] in REMIND:
        x["remind"] = kw["remind"]
    _save(db, bid, lst)
    return ""


def remove(db: Session, bid, pid: str) -> str:
    """Убрать из списка. Файлы на диске НЕ удаляются."""
    lst = places(db, bid)
    if not _find(lst, pid):
        return "Место не найдено"
    _save(db, bid, [p for p in lst if p.get("id") != pid])
    return ""


def _now() -> str:
    return datetime.now().isoformat(timespec="minutes")


# ---------- Копирование ----------
def target(place: dict) -> Path:
    return Path(place["path"]) / FOLDER


def available(place: dict) -> bool:
    """Диск на месте: папка есть или есть куда её создать (флешку вынули — нет)."""
    p = Path(place["path"])
    try:
        if not _mounted(p):
            return False
        return p.exists() or (p.parent.exists() and p.parent != p)
    except OSError:
        return False


def _mounted(p: Path) -> bool:
    """10.12.2026 (сервер Linux): диск подключается в папку /mnt/… или /media/…. Диск вынули — папка остаётся пустой
    на системном диске, и копия молча легла бы туда (а не на второй диск). Поэтому место под /mnt и /media считаем
    доступным, только если там действительно другой диск (не тот же, что «/»). На Windows — всегда да (буква диска)."""
    return _mounted_posix(p.as_posix()) if os.name != "nt" else True


def _mounted_posix(s: str, stat=None, exists=None) -> bool:
    stat, exists = stat or os.stat, exists or os.path.exists   # подмена — только в тестах
    if not s.startswith(("/mnt/", "/media/")):
        return True
    q = s.rstrip("/")
    while q not in ("", "/") and not exists(q):
        q = q.rsplit("/", 1)[0] or "/"
    return stat(q or "/").st_dev != stat("/").st_dev


def disk(place: dict) -> dict:
    """Свободно / всего на диске места (по ближайшей существующей папке)."""
    q = Path(place["path"])
    while not q.exists() and q.parent != q:
        q = q.parent
    try:
        u = shutil.disk_usage(q)
        return {"free": u.free, "total": u.total}
    except OSError:
        return {"free": 0, "total": 0}


def _scan(folder: Path) -> dict[str, tuple[int, int]]:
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


def _plan(src: Path, dst: Path) -> tuple[list[str], list[str], int]:
    """Что скопировать (новое и изменённое), что убрать (нет в CRM), сколько байт перенести."""
    a, b = _scan(src), _scan(dst)
    todo = [r for r, (size, mt) in a.items() if r not in b or b[r][0] != size or b[r][1] < mt]
    gone = [r for r in b if r not in a]
    return todo, gone, sum(a[r][0] for r in todo)


def _mirror(src: Path, dst: Path, todo: list[str], gone: list[str]) -> dict:
    """Копия папки: новое и изменённое — дописать, пропавшее из CRM — убрать. Пропало больше половины — это поломка
    в CRM, а не чистка: в копии НИЧЕГО не удаляем."""
    res = {"copied": 0, "removed": 0, "kept": False}
    for rel in todo:
        t = (dst / rel)
        t.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src / rel, t)
        res["copied"] += 1
    total = len(_scan(dst))
    if gone and (len(gone) > total / 2 and total >= 20 or not src.exists() or not any(src.iterdir())):
        res["kept"] = True
        return res
    for rel in gone:
        try:
            (dst / rel).unlink()
            res["removed"] += 1
        except OSError:
            pass
    return res


def _db_file() -> Path | None:
    from ..config import DATABASE_URL
    if not DATABASE_URL.startswith("sqlite:///"):
        return None
    p = Path(DATABASE_URL.removeprefix("sqlite:///"))
    return p if p.exists() else None


def _db_copy(folder: Path, force: bool) -> Path | None:
    """Копия базы на сегодня: снимок встроенным способом SQLite (с тем, что ещё в -wal) → zip. Сегодняшняя уже есть —
    только по кнопке (force) переписываем."""
    from . import pgtools
    pg = pgtools.is_pg()   # 09.12.2026 (версия Pro): внутри zip — crm.dump (pg_dump) вместо crm.db
    src = None if pg else _db_file()
    if src is None and not pg:
        return None
    folder.mkdir(parents=True, exist_ok=True)
    out = folder / f"crm-{date.today():%Y-%m-%d}.zip"
    if out.exists() and not force:
        return out
    with tempfile.TemporaryDirectory(dir=folder) as tmpd:
        snap = Path(tmpd) / ("crm.dump" if pg else "crm.db")
        if pg:
            pgtools.dump(snap)
        else:
            con = sqlite3.connect(str(src), timeout=30)
            try:
                o = sqlite3.connect(str(snap))
                try:
                    con.backup(o)
                finally:
                    o.close()
            finally:
                con.close()
        tmpzip = Path(tmpd) / "crm.zip"
        with zipfile.ZipFile(tmpzip, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as z:
            z.write(snap, snap.name)
        shutil.move(str(tmpzip), str(out))
    return out


def _zip_date(p: Path) -> date | None:
    try:
        return date.fromisoformat(p.stem.removeprefix("crm-")[:10])
    except ValueError:
        return None


def keep_dates(dates: list[date], today: date | None = None) -> set[date]:
    """Какие копии базы оставить: 14 последних дней, самая свежая в каждой неделе за 8 недель, в каждом месяце за год."""
    today = today or date.today()
    ds = sorted(set(dates), reverse=True)
    keep = {d for d in ds if d > today - timedelta(days=KEEP_DAYS)}
    weeks, months = {}, {}
    for d in ds:   # от свежих к старым — первая встреченная в неделе / месяце и есть самая свежая
        if d > today - timedelta(weeks=KEEP_WEEKS):
            weeks.setdefault(d.isocalendar()[:2], d)
        mi = (today.year - d.year) * 12 + today.month - d.month
        if mi < KEEP_MONTHS:
            months.setdefault((d.year, d.month), d)
    return keep | set(weeks.values()) | set(months.values())


def prune(folder: Path, today: date | None = None) -> int:
    if not folder.exists():
        return 0
    files = {p: _zip_date(p) for p in folder.glob("crm-*.zip")}
    keep = keep_dates([d for d in files.values() if d], today)
    n = 0
    for p, d in files.items():
        if d and d not in keep:
            try:
                p.unlink()
                n += 1
            except OSError:
                pass
    return n


def db_copies(place: dict) -> list[dict]:
    f = target(place) / DB_DIR
    if not f.exists():
        return []
    out = [{"name": p.name, "date": _zip_date(p), "size": p.stat().st_size} for p in f.glob("crm-*.zip")]
    return sorted([x for x in out if x["date"]], key=lambda x: x["date"], reverse=True)


def _folder_size(p: Path) -> int:
    return sum(v[0] for v in _scan(p).values())


def copy_one(db: Session, bid, place: dict, force: bool = False) -> dict:
    """Сделать копию в одно место. Не бросает ошибок — пишет их в место (last_error)."""
    from . import client_archive as ca
    from . import photo_copy as pc
    res = {"ok": False, "copied": 0, "removed": 0, "error": ""}
    try:
        if not available(place):
            res["error"] = "Диск не подключён (флешку вынули или диск недоступен)"
            return res
        base = target(place)
        jobs = [(ca.root(db, bid), base / ARCH_DIR), (pc.root(), base / PHOTO_DIR)]
        plans = [(s, d, *_plan(s, d)) for s, d in jobs if s.exists()]
        need = sum(p[4] for p in plans)
        dbf = _db_file()
        if dbf is not None:
            need += dbf.stat().st_size // 3   # сжатая копия базы — примерно треть (с запасом)
        free = disk(place)["free"]
        if free - need < RESERVE:
            res["error"] = (f"Мало места на диске: свободно {_gb(free)}, а нужно {_gb(need)} и ещё 1 ГБ запаса. "
                            "Освободите место или выберите другую папку")
            return res
        base.mkdir(parents=True, exist_ok=True)
        _db_copy(base / DB_DIR, force)
        prune(base / DB_DIR)
        for s, d, todo, gone, _n in plans:
            r = _mirror(s, d, todo, gone)
            res["copied"] += r["copied"]
            res["removed"] += r["removed"]
        from . import archive_all
        text = archive_all.howto_text(ca.root(db, bid).resolve(), DATA_DIR.resolve(),
                                      [p["path"] for p in places(db, bid) if p.get("active", True)])
        (base / archive_all.HOWTO_NAME).write_text(text, encoding="utf-8")
        res["ok"] = True
        res["size"] = _folder_size(base)
        (base / INFO).write_text(json.dumps({"last_at": _now(), "size": res["size"], "copied": res["copied"]},
                                            ensure_ascii=False), encoding="utf-8")
    except Exception as e:   # копия не должна ломать CRM
        log.exception("Копия в место %s не удалась", place.get("path"))
        res["error"] = f"Не удалось сделать копию: {e}"
    return res


def run(db: Session, bid, pid: str = "", force: bool = False) -> list[dict]:
    """Копия во все включённые места (или в одно — pid). Отметки о результате пишутся в настройку."""
    lst = places(db, bid)
    out = []
    for x in lst:
        if (pid and x.get("id") != pid) or (not pid and not x.get("active", True)):
            continue
        r = copy_one(db, bid, x, force=force or bool(pid))
        x["last_try"] = _now()
        if r["ok"]:
            x["last_at"], x["last_error"] = _now(), ""
            hist = [h for h in x.get("hist", []) if h[0] != date.today().isoformat()]
            hist.append([date.today().isoformat(), r["size"]])
            x["hist"] = hist[-120:]
        else:
            x["last_error"] = r["error"]
        out.append({"place": x, **r})
    _save(db, bid, lst)
    db.commit()
    return out


def _gb(n) -> str:
    n = float(n or 0)
    if n >= 1024 ** 4:
        return f"{n / 1024 ** 4:.1f} ТБ".replace(".", ",")
    if n >= 1024 ** 3:
        return f"{n / 1024 ** 3:.1f} ГБ".replace(".", ",")
    return f"{n / 1024 ** 2:.0f} МБ"


# ---------- Состояние для экрана и «!» ----------
def years_left(place: dict, free: int) -> float | None:
    """На сколько лет хватит места: по росту копии за последние дни (нужна неделя наблюдений)."""
    h = place.get("hist") or []
    if len(h) < 2:
        return None
    try:
        d0, d1 = date.fromisoformat(h[0][0]), date.fromisoformat(h[-1][0])
    except ValueError:
        return None
    days = (d1 - d0).days
    if days < 7:
        return None
    grow = (h[-1][1] - h[0][1]) / days
    if grow <= 0:
        return 99.0
    return free / grow / 365


def state(place: dict, with_disk: bool = True) -> dict:
    """ok / wait (флешка не вставлена, срок ещё не вышел) / bad (нужно внимание) / off (выключено)."""
    out = {"days": None, "last": None, "avail": available(place), "free": 0, "total": 0, "years": None,
           "same_disk": _drive(Path(place["path"]).resolve()) == _drive(DATA_DIR.resolve())}
    if place.get("last_at"):
        try:
            out["last"] = datetime.fromisoformat(place["last_at"])
            out["days"] = (datetime.now() - out["last"]).days
        except ValueError:
            pass
    if with_disk and out["avail"]:
        d = disk(place)
        out.update(free=d["free"], total=d["total"])
        out["years"] = years_left(place, d["free"])
    remind = int(place.get("remind") or DEFAULT_REMIND)
    late = out["days"] is None or out["days"] > remind
    since = place.get("changed_at") or place.get("added_at") or ""
    try:   # только что добавили — даём сутки на первую копию
        fresh = out["days"] is None and (datetime.now() - datetime.fromisoformat(since)) < timedelta(days=1)
    except ValueError:
        fresh = False
    if not place.get("active", True):
        out.update(st="off", text="выключено — копия сюда не делается")
    elif place.get("last_error") and out["avail"]:
        out.update(st="bad", text=place["last_error"])
    elif not out["avail"]:
        if late and not fresh:
            out.update(st="bad", text=f"Диск не подключён, копии нет больше {remind} дн. — вставьте флешку / подключите диск")
        else:
            out.update(st="wait", text="Диск не подключён — копия сделается, когда подключите")
    elif late and not fresh:
        out.update(st="bad", text=("Копии ещё не было" if out["days"] is None else f"Копии нет {out['days']} дн.")
                   + " — нажмите «Сделать копию сейчас»")
    elif out["years"] is not None and out["years"] < 1:
        out.update(st="bad", text=f"Места на диске хватит меньше чем на год (≈ {out['years'] * 12:.0f} мес.)")
    else:
        out.update(st="ok", text="Копия в порядке")
    return out


def alerts(db: Session, bid) -> list[dict]:
    """Места, которым нужно внимание админа (для «!» у «Настроек»). Без подсчёта размеров — быстро."""
    out = []
    for x in places(db, bid):
        s = state(x, with_disk=False)
        if s["st"] == "bad":
            out.append({"place": x, **s})
        elif s["st"] == "ok" and x.get("hist"):   # «хватит меньше чем на год» — по свободному месту
            s2 = state(x)
            if s2["st"] == "bad":
                out.append({"place": x, **s2})
    return out


def overview(db: Session, bid) -> dict:
    """Для экрана: основное место и все места для копий с состоянием."""
    from . import client_archive as ca
    from . import photo_copy as pc
    main = {"path": str(main_path()), "archive": str(ca.root(db, bid).resolve()), "copies": str(pc.root().resolve()),
            "free": 0, "total": 0}
    try:
        u = shutil.disk_usage(main_path())
        main.update(free=u.free, total=u.total)
    except OSError:
        pass
    lst = []
    for i, x in enumerate(places(db, bid), start=2):
        s = state(x)
        lst.append({"n": i, "p": x, "s": s, "dbs": db_copies(x) if s["avail"] else [],
                    "size": _folder_size(target(x)) if s["avail"] and target(x).exists() else 0})
    return {"main": main, "places": lst}


def find_backup(db: Session, bid, pid: str, name: str) -> Path | None:
    x = _find(places(db, bid), pid)
    if not x:
        return None
    f = (target(x) / DB_DIR / name).resolve()
    base = (target(x) / DB_DIR).resolve()
    return f if base in f.parents and f.exists() and f.suffix == ".zip" else None
