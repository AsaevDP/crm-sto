"""02.12.2026 (брат, архивы — шаг 8): фото нарядов в папке клиента («фото нарядов / номер наряда») и фото машины;
удалили наряд вместе с фото — «Восстановить» вернул и наряд, и файлы фото."""
import uuid

from sqlalchemy import delete, select

from app.db import SessionLocal
from app.models import Branch, WoPhoto, WorkOrder
from app.services import client_archive as ca
from app.services.orders import PHOTO_DIR

from .conftest import login
from .test_step3 import _create


def _as(c, who):
    c.post("/logout")
    login(c, who, who + "123")


def test_order_photos_in_client_archive(client):
    _as(client, "irina")
    url = _create(client, scenario="B", photos=2, mechanic_id="", plate="КА 0212 АФ", phone="0630212008").json()["url"]
    wo_id = uuid.UUID(url.rsplit("/", 1)[1])
    with SessionLocal() as db:
        wo = db.get(WorkOrder, wo_id)
        number = wo.number
        ps = db.scalars(select(WoPhoto).where(WoPhoto.work_order_id == wo_id)).all()
        rels = [p.file for p in ps] + [p.thumb for p in ps if p.thumb]
        photo_ids = {p.id for p in ps}
    # фото машины — из фото наряда
    client.post(f"/vehicles/{wo.vehicle_id}/photo", data={"photo_id": str(ps[0].id)})

    _as(client, "admin")
    client.post("/settings/archive/run")
    with SessionLocal() as db:
        b = db.scalars(select(Branch)).first()
        base = ca.root(db, b.id) / "clients"
    folder = next(f.parent for f in base.glob(f"*/{ca.JSON_NAME}")
                  if number in f.read_text(encoding="utf-8"))
    pics = folder / ca.ORDER_PICS / number
    assert pics.is_dir() and all((pics / (PHOTO_DIR / r).name).exists() for r in rels)
    assert any((folder / ca.CAR_PICS).iterdir())

    # Стёрли наряд и его фото (записи и файлы)
    from app.db import Base
    with SessionLocal() as db:
        # всё, что ссылается на наряд (сообщения, записи и т.п.), и сам наряд — как будто его не было
        for t in reversed(Base.metadata.sorted_tables):
            if "work_order_id" in t.c and t.name != "audit_log":
                db.execute(t.delete().where(t.c.work_order_id == wo_id))
        db.execute(delete(WorkOrder).where(WorkOrder.id == wo_id))
        db.commit()
        assert db.get(WorkOrder, wo_id) is None
    for r in rels:
        (PHOTO_DIR / r).unlink(missing_ok=True)
    assert not any((PHOTO_DIR / r).exists() for r in rels)

    # Склад в той же папке архива не мешает: «Не архив CRM» про другие разделы не пишется
    client.post("/settings/data-archive/stock/run")
    r = client.post("/settings/archive/restore", data={})
    assert "фото" in r.text and "Не архив CRM" not in r.text
    client.post("/settings/archive/restore", data={"go": "1"})
    with SessionLocal() as db:
        assert db.get(WorkOrder, wo_id) is not None and db.get(WorkOrder, wo_id).number == number   # наряд вернулся
        assert {p.id for p in db.scalars(select(WoPhoto).where(WoPhoto.work_order_id == wo_id))} == photo_ids
    assert all((PHOTO_DIR / r).exists() for r in rels)                 # файлы фото вернулись
    page = client.get(f"/orders/{wo_id}")
    assert page.status_code == 200
