"""02.12.2026 (брат, архивы — шаг 1): копия фото. Ночью / кнопкой дописываются новые фото, «Восстановить фото»
возвращает недостающие; удалённое нарочно обратно не приходит; при массовой пропаже копия ничего не удаляет."""
import shutil
import uuid
from datetime import datetime, timedelta

from sqlalchemy import select

from app.db import SessionLocal
from app.models import AuditLog, WoPhoto, WorkOrder
from app.services import photo_copy as pc
from app.services.orders import PHOTO_DIR

from .conftest import login
from .test_step3 import _create


def _as(c, who):
    c.post("/logout")
    login(c, who, who + "123")


def _photos(url):
    with SessionLocal() as db:
        wo_id = uuid.UUID(url.rsplit("/", 1)[1])
        return db.scalars(select(WoPhoto).where(WoPhoto.work_order_id == wo_id)).all()


def test_photo_copy_restore(client):
    _as(client, "irina")
    url = _create(client, scenario="B", photos=3, mechanic_id="", plate="КА 0212 АР", phone="0630212001").json()["url"]
    ps = _photos(url)
    files = [PHOTO_DIR / p.file for p in ps] + [PHOTO_DIR / p.thumb for p in ps if p.thumb]
    assert all(f.exists() for f in files)

    # Менеджер копию не делает
    assert client.post("/settings/photos/copy").status_code == 403

    _as(client, "admin")
    assert "Копия фото" in client.get("/settings/photos").text
    client.post("/settings/photos/copy")
    for f in files:
        rel = f.relative_to(PHOTO_DIR).as_posix()
        assert (pc.root() / "photos" / rel).exists(), rel
    st = pc.status()
    assert st["n"] >= len(files) and st["missing"] == 0

    # Второй раз — ничего нового
    assert pc.sync()["copied"] == 0

    # Папку фото стёрли целиком — копия ничего не удаляет и предупреждает
    shutil.rmtree(PHOTO_DIR)
    r = pc.sync()
    assert r["warning"] and r["removed"] == 0
    page = client.get("/settings/photos").text
    assert "Не хватает в CRM" in page and "пропало много фото" in page

    client.post("/settings/photos/restore")
    assert all(f.exists() for f in files)
    assert pc.status()["missing"] == 0 and not pc.status()["warning"]
    with SessionLocal() as db:
        assert db.scalar(select(AuditLog).where(AuditLog.table == "photo_copy", AuditLog.action == "restore"))

    # Одно фото стёрли с диска случайно (в базе оно есть) — возвращается
    files[0].unlink()
    pc.sync()
    assert pc.restore(SessionLocal())["restored"] == 1 and files[0].exists()


def test_photo_copy_deleted_on_purpose(client):
    _as(client, "irina")
    url = _create(client, scenario="B", photos=2, mechanic_id="", plate="КА 0212 АС", phone="0630212002").json()["url"]
    ps = _photos(url)
    _as(client, "admin")
    pc.sync()
    gone = PHOTO_DIR / ps[0].file
    rel = gone.relative_to(PHOTO_DIR).as_posix()
    # Админ удалил фото в «Фотоархиве» — в базе ссылки нет, «Восстановить» его не возвращает
    client.post("/settings/photos/delete", data={"kind": "wo", "pid": str(ps[0].id)})
    assert not gone.exists()
    pc.sync()
    with SessionLocal() as db:
        assert pc.restore(db)["restored"] == 0
    assert not gone.exists()
    assert (pc.root() / "photos" / rel).exists()          # в копии ещё хранится
    # Через 30 дней из копии убирается
    pc.sync(now=datetime.now() + timedelta(days=pc.GONE_DAYS + 1))
    assert not (pc.root() / "photos" / rel).exists()
    # Остальные фото наряда — на месте и в копии
    with SessionLocal() as db:
        left = db.scalars(select(WoPhoto).where(WoPhoto.work_order_id == ps[1].work_order_id)).all()
    assert left and all((pc.root() / "photos" / p.file).exists() for p in left)
