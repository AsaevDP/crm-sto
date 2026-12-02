"""Архив журнала действий (02.12.2026, брат, архивы — шаг 2 из 12).

Журнал (AuditLog) — «кто, когда, что сделал» по всей CRM. Здесь — его копия по месяцам:
  <папка архива>/journal/Журнал 2026-11.xlsx — прочитать глазами: дата, кто, через админа, раздел, что сделал, изменения;
  <папка архива>/journal/Журнал 2026-11.json — точные строки журнала, по ним CRM восстанавливает.
Папка архива — та же, что у архива клиентов (по умолчанию data/archive, можно указать другую).
Обновляется каждую ночь (nightly.py) и кнопкой «Обновить сейчас»; месяц переписывается, только если в нём что-то
изменилось (_index.json: сколько записей и последняя). Прошлые месяцы обычно не меняются — переписывается только текущий.
Восстановление добавляет только отсутствующие записи (по id), повторно — без дублей; перед этим — копия базы.
Работает на любой базе (SQLite / PostgreSQL): строки берём через программу.
"""
import json
import uuid
from datetime import date, datetime, time, timezone
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import AuditLog, User
from . import client_archive as ca

FORMAT = "crm-sto-audit-archive"
VERSION = 1
INDEX = "_index.json"
CHUNK = 2000


def folder(db: Session, branch_id) -> Path:
    return ca.root(db, branch_id) / "journal"


def _tz():
    from .attendance import local_tz
    return local_tz()


def _bounds(month: str) -> tuple[datetime, datetime]:
    """Месяц «ГГГГ-ММ» по местному времени → границы в UTC [начало, начало следующего)."""
    y, m = int(month[:4]), int(month[5:7])
    a = datetime.combine(date(y, m, 1), time.min, tzinfo=_tz())
    b = datetime.combine(date(y + (m == 12), m % 12 + 1, 1), time.min, tzinfo=_tz())
    return a.astimezone(timezone.utc), b.astimezone(timezone.utc)


def months(db: Session, branch_id) -> list[str]:
    """Все месяцы от первой записи журнала до сегодня (ГГГГ-ММ)."""
    first = db.scalar(select(func.min(AuditLog.created_at)).where(AuditLog.branch_id == branch_id))
    if first is None:
        return []
    d = first.astimezone(_tz()).date().replace(day=1)
    today = datetime.now(_tz()).date()
    out = []
    while d <= today:
        out.append(d.strftime("%Y-%m"))
        d = date(d.year + (d.month == 12), d.month % 12 + 1, 1)
    return out


def _month_q(branch_id, month: str):
    a, b = _bounds(month)
    return (AuditLog.branch_id == branch_id, AuditLog.created_at >= a, AuditLog.created_at < b)


def _load_index(base: Path) -> dict:
    try:
        return json.loads((base / INDEX).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _names(month: str) -> tuple[str, str]:
    return f"Журнал {month}.json", f"Журнал {month}.xlsx"


def _write_xlsx(db: Session, rows: list, path: Path, month: str):
    from openpyxl import Workbook
    from openpyxl.styles import Font
    from . import audit_view as av
    wb = Workbook(write_only=True)
    ws = wb.create_sheet("Журнал")
    for i, w in enumerate((17, 24, 18, 14, 10, 22, 30, 80), start=1):
        ws.column_dimensions[chr(64 + i)].width = w
    head = ["Дата и время", "Кто", "Через админа", "Раздел", "Действие", "Что", "Объект", "Изменения"]
    from openpyxl.cell import WriteOnlyCell
    ws.append([WriteOnlyCell(ws, value=f"Журнал действий CRM за {month[5:]}.{month[:4]} · записей: {len(rows)}")])
    cells = []
    for h in head:
        c = WriteOnlyCell(ws, value=h)
        c.font = Font(bold=True)
        cells.append(c)
    ws.append(cells)
    tz = _tz()
    for i in range(0, len(rows), CHUNK):
        for it in av.describe(db, rows[i:i + CHUNK]):
            r = it.row
            ws.append([r.created_at.astimezone(tz).strftime("%d.%m.%Y %H:%M:%S")]
                      + [x or "" for x in (it.who, it.via, it.section, it.verb, it.what, it.target, av.changes_text(it))])
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    wb.save(tmp)
    from .data_archive import replace_file
    replace_file(tmp, path)   # открыт в Excel — сохранится рядом «(новый …)»


def export_month(db: Session, branch_id, month: str, base: Path) -> int:
    rows = db.scalars(select(AuditLog).where(*_month_q(branch_id, month)).order_by(AuditLog.created_at)).all()
    uids = {r.created_by for r in rows if r.created_by} | {r.via_admin_id for r in rows if r.via_admin_id}
    people = {str(u.id): u.full_name for u in db.scalars(select(User).where(User.id.in_(list(uids))))} if uids else {}
    data = {"format": FORMAT, "version": VERSION, "month": month, "count": len(rows), "people": people,
            "rows": [ca._row(r) for r in rows]}
    js, xl = _names(month)
    base.mkdir(parents=True, exist_ok=True)
    tmp = base / (js + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, default=str), encoding="utf-8")
    tmp.replace(base / js)
    _write_xlsx(db, rows, base / xl, month)
    return len(rows)


def export_all(db: Session, branch_id, force: bool = False) -> dict:
    """Обновить архив журнала: месяцы, где что-то изменилось (или нет файла)."""
    base = folder(db, branch_id)
    idx = _load_index(base)
    mons = idx.setdefault("months", {})
    changed = total = 0
    for m in months(db, branch_id):
        n, last = db.execute(select(func.count(), func.max(AuditLog.created_at)).where(*_month_q(branch_id, m))).one()
        if not n:
            continue
        total += n
        key = {"n": n, "last": last.isoformat() if last else ""}
        js, xl = _names(m)
        if not force and mons.get(m) == key and (base / js).exists() and (base / xl).exists():
            continue
        export_month(db, branch_id, m, base)
        mons[m] = key
        changed += 1
    idx["last_at"] = datetime.now(_tz()).isoformat(timespec="minutes")
    idx["total"] = total
    base.mkdir(parents=True, exist_ok=True)
    (base / INDEX).write_text(json.dumps(idx, ensure_ascii=False), encoding="utf-8")
    return {"months": len(mons), "changed": changed, "rows": total}


def status(db: Session, branch_id) -> dict:
    base = folder(db, branch_id)
    idx = _load_index(base)
    files = sorted(base.glob("Журнал *.json"), reverse=True) if base.exists() else []
    size = sum(f.stat().st_size for f in base.glob("Журнал *") if f.is_file()) if base.exists() else 0
    in_db = db.scalar(select(func.count()).select_from(AuditLog).where(AuditLog.branch_id == branch_id)) or 0
    last = None
    if idx.get("last_at"):
        try:
            last = datetime.fromisoformat(idx["last_at"])
        except ValueError:
            pass
    mons = [{"month": m, "n": v.get("n", 0)} for m, v in sorted(idx.get("months", {}).items(), reverse=True)]
    return {"folder": str(base), "files": len(files), "size": size, "last": last, "rows": idx.get("total", 0),
            "in_db": in_db, "months": mons}


# ---------- Восстановление ----------
def read_docs(base: Path) -> tuple[list[dict], list[str]]:
    docs, errors = [], []
    if not base.exists():
        return [], [f"Папка не найдена: {base}"]
    files = sorted(base.glob("Журнал *.json")) or sorted(base.rglob("Журнал *.json"))
    for f in files:
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            errors.append(f"Не читается: {f.name}")
            continue
        if d.get("format") != FORMAT:
            errors.append(f"Не архив журнала: {f.name}")
            continue
        docs.append(d)
    return docs, errors


def restore(db: Session, docs: list[dict], branch_id, dry: bool = False) -> dict:
    """Добавить записи журнала, которых нет в базе (по id). Автор, которого нет среди сотрудников, — пусто
    («Система»): сначала восстанавливают людей (шаг «Люди и деньги»), потом журнал."""
    table = AuditLog.__table__
    cols = {c.key: c for c in table.columns}
    rows: dict = {}
    for d in docs:
        for r in d.get("rows", []):
            if r.get("id"):
                rows.setdefault(r["id"], r)
    present = ca._existing(db, table, {uuid.UUID(i) for i in rows})
    users = set(db.scalars(select(User.id)))
    from . import data_archive as da   # сотрудник «тот же логин — другой номер» после переустановки
    ids = da.load_ids(db, branch_id)
    new = []
    for rid, r in rows.items():
        u = uuid.UUID(rid)
        if u in present:
            continue
        vals = {k: da.map_value(cols[k], ca._py(cols[k], v), ids) for k, v in r.items() if k in cols}
        if vals.get("table") == "users" and vals.get("record_id") in ids.get("users", {}):   # входы / выходы
            vals["record_id"] = ids["users"][vals["record_id"]]
        vals["branch_id"] = branch_id
        if vals.get("created_by") not in users:
            vals["created_by"] = None
        new.append(vals)
    if not dry and new:
        for i in range(0, len(new), 500):
            db.execute(table.insert(), new[i:i + 500])
        from ..audit import write
        write(db, "audit_archive", "-", "restore", {"added": len(new)})
        db.commit()
    return {"in_archive": len(rows), "added": len(new), "months": len(docs)}
