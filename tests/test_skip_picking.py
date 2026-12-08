"""08.12.2026 (брат): приёмка без диагностики — работы уходят на подбор сами. Деталей не нужно — пока запчастист ничего
не добавил, менеджер жмёт «Запчасти не нужны — сразу к звонку клиенту»: подбор пропускается, запчастисту «Подбирать не нужно»."""
import uuid

from sqlalchemy import select

from app.db import SessionLocal
from app.models import Notification, User, WorkOrder
from app.services import orders as osvc

from .test_step3 import _create
from .test_step6 import _as


def _new(client, plate, phone):
    _as(client, "irina")
    url = _create(client, scenario="A", photos=1, plate=plate, phone=phone).json()["url"]
    return url, uuid.UUID(url.rsplit("/", 1)[1])


def test_manager_skips_picking_when_nothing_picked(client):
    url, wid = _new(client, "АА 0812 НЗ", "0670812101")
    with SessionLocal() as db:
        wo = db.get(WorkOrder, wid)
        assert osvc.approve_phase(wo) == "picking" and osvc.can_skip_picking(db, wo)
    page = client.get(url).text
    assert "Запчасти не нужны — сразу к звонку клиенту" in page
    client.post(f"{url}/works-sent", data={"no_parts": "1"})
    with SessionLocal() as db:
        wo = db.get(WorkOrder, wid)
        assert wo.works_no_parts and osvc.approve_phase(wo) == "call"
        assert db.scalar(select(Notification).where(Notification.work_order_id == wid, Notification.kind == "works_no_parts"))
    assert "Запчасти не нужны — сразу к звонку клиенту" not in client.get(url).text


def test_no_skip_after_partsman_added(client):
    url, wid = _new(client, "АА 0812 НП", "0670812102")
    with SessionLocal() as db:
        pm = db.get(User, db.get(WorkOrder, wid).partsman_id).login
    _as(client, pm)
    client.post(f"{url}/parts", data={"name": "Ремень", "article": "6PK", "brand": "Gates", "qty": "1", "cost": "500",
                                      "markup_pct": "30", "action": "order"})
    with SessionLocal() as db:
        assert not osvc.can_skip_picking(db, db.get(WorkOrder, wid))
    _as(client, "irina")
    assert "Запчасти не нужны — сразу к звонку клиенту" not in client.get(url).text
    r = client.post(f"{url}/works-sent", data={"no_parts": "1"})
    assert "Работы уже отправлены на подбор" in r.text
    with SessionLocal() as db:
        assert not db.get(WorkOrder, wid).works_no_parts
