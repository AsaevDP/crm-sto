"""02.12.2026 (брат, архивы — шаг 9): карта данных. Каждая таблица CRM есть в одном из архивов (или явно «не храним»
с причиной). Появилась новая таблица и её забыли добавить в архив — этот тест падает и называет её.

Как чинить, если упал: добавить имя таблицы в подходящий раздел `app/services/data_archive.py: SECTIONS` (или в
архив клиентов `client_archive.MODELS`), а если хранить её незачем — в `NOT_ARCHIVED` с причиной."""
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from app.db import SessionLocal, current_branch_id
from app.models import Branch, User, WorkOrder
from app.models.orders import Notification, OrderMessage
from app.models.schedule import Appointment
from app.services import data_archive as da

from .conftest import login


def test_every_table_is_archived():
    cov = da.coverage()
    missing = [t for t, where in cov.items() if not where]
    assert not missing, f"Таблицы без архива: {missing} — добавьте их в data_archive.SECTIONS или NOT_ARCHIVED"
    # одна таблица — в одном разделе (иначе восстановится дважды)
    seen: dict = {}
    for k, s in da.SECTIONS.items():
        for t in s["tables"]:
            assert t not in seen, f"Таблица {t} в двух разделах: {seen[t]} и {k}"
            seen[t] = k


def test_work_section_restore(client):
    login(client, "admin", "admin123")
    with SessionLocal() as db:
        b = db.scalars(select(Branch)).first()
        current_branch_id.set(b.id)
        me = db.scalars(select(User).where(User.login == "admin")).first()
        mech = db.scalars(select(User).where(User.login == "andrey")).first()
        wo = db.scalars(select(WorkOrder)).first()
        ap = Appointment(branch_id=b.id, start_at=datetime.now(timezone.utc) + timedelta(days=3), client_name="Запись АРХ",
                         phone="0630000009", work="ТО", mechanic_id=mech.id)
        msg = OrderMessage(branch_id=b.id, work_order_id=wo.id, text="Сообщение АРХ", to_ids=[str(mech.id)]) if wo else None
        nt = Notification(branch_id=b.id, user_id=me.id, title="Окошко АРХ")
        db.add_all([x for x in (ap, msg, nt) if x is not None])
        db.commit()
        ids = {"ap": ap.id, "nt": nt.id, "msg": msg.id if msg else None}

    page = client.get("/settings/data-archive").text
    assert "Работа СТО" in page and "Карта данных" in page and "НЕТ В АРХИВЕ" not in page
    client.post("/settings/data-archive/work/run")
    with SessionLocal() as db:
        db.execute(Appointment.__table__.delete().where(Appointment.id == ids["ap"]))
        db.execute(Notification.__table__.delete().where(Notification.id == ids["nt"]))
        if ids["msg"]:
            db.execute(OrderMessage.__table__.delete().where(OrderMessage.id == ids["msg"]))
        db.commit()
    client.post("/settings/data-archive/work/restore", data={"go": "1"})
    with SessionLocal() as db:
        a = db.get(Appointment, ids["ap"])
        assert a is not None and a.client_name == "Запись АРХ" and a.mechanic_id == mech.id
        assert db.get(Notification, ids["nt"]) is not None
        if ids["msg"]:
            m = db.get(OrderMessage, ids["msg"])
            assert m is not None and m.to_ids == [str(mech.id)]
