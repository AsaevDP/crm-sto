"""02.12.2026 (брат, архивы — шаг 2): архив журнала действий по месяцам (Excel + JSON) и восстановление —
записей в архиве столько же, сколько в базе; стёрли журнал — вернулся и открывается в «Журнале»."""
import json

from openpyxl import load_workbook
from sqlalchemy import delete, func, select

from app.db import SessionLocal
from app.models import AuditLog, Branch
from app.services import audit_archive as aa

from .conftest import login
from .test_step3 import _create


def _as(c, who):
    c.post("/logout")
    login(c, who, who + "123")


def test_audit_archive_export_and_restore(client):
    _as(client, "irina")
    _create(client, scenario="B", photos=1, mechanic_id="", plate="КА 0212 АТ", phone="0630212003")
    # Менеджеру архив журнала закрыт
    assert client.get("/settings/journal-archive").status_code == 403

    _as(client, "admin")
    assert "Архив журнала" in client.get("/settings").text
    client.post("/settings/journal-archive/run")
    with SessionLocal() as db:
        b = db.scalars(select(Branch)).first()
        base = aa.folder(db, b.id)
        files = sorted(base.glob("Журнал *.json"))
        assert files
        in_archive = sum(json.loads(f.read_text(encoding="utf-8"))["count"] for f in files)
        in_db_then = json.loads((base / aa.INDEX).read_text(encoding="utf-8"))["total"]
        assert in_archive == in_db_then
        # Excel читается, в нём записи человеческим языком
        wb = load_workbook(sorted(base.glob("Журнал *.xlsx"))[-1], read_only=True)
        rows = list(wb.active.iter_rows(values_only=True))
        assert rows[1][:2] == ("Дата и время", "Кто") and len(rows) > 2
        assert any("Ирина" in str(r[1]) for r in rows[2:])

    page = client.get("/settings/journal-archive").text
    assert "По месяцам" in page and "⬇ Excel" in page

    # Повторно — без изменений месяц не переписывается
    with SessionLocal() as db:
        r = aa.export_all(db, b.id)
    # (кнопка «Обновить» сама пишет строку в журнал не всегда — допускаем, что текущий месяц переписан)
    assert r["changed"] <= 1

    # Журнал стёрли (на тестовой базе) — восстановили
    with SessionLocal() as db:
        archived_ids = {rr["id"] for f in sorted(base.glob("Журнал *.json"))
                        for rr in json.loads(f.read_text(encoding="utf-8"))["rows"]}
        db.execute(delete(AuditLog))
        db.commit()
        assert db.scalar(select(func.count()).select_from(AuditLog)) == 0
    assert "Добавится" in client.post("/settings/journal-archive/restore", data={}).text
    client.post("/settings/journal-archive/restore", data={"go": "1"})
    with SessionLocal() as db:
        ids = {str(i) for i in db.scalars(select(AuditLog.id))}
        assert archived_ids <= ids
        assert db.scalar(select(AuditLog).where(AuditLog.table == "audit_archive", AuditLog.action == "restore"))
    # Восстановленное видно в «Журнале»
    j = client.get("/audit?p=all")
    assert j.status_code == 200 and "Ирина" in j.text
    # Повторное восстановление ничего не дублирует
    with SessionLocal() as db:
        docs, _ = aa.read_docs(base)
        assert aa.restore(db, docs, b.id, dry=True)["added"] == 0
