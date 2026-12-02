"""02.12.2026 (брат, архивы — шаг 10): «Данные и восстановление» — все архивы на одном экране, «Обновить всё»,
«Скачать всё», «Проверить → Восстановить всё» по порядку (настройки → люди → клиенты → склад → разбор → инструмент →
работа СТО → журнал → фото)."""
import zipfile
from io import BytesIO

from sqlalchemy import select

from app.db import SessionLocal, current_branch_id
from app.models import Branch, Brand
from app.models.orders import Notification
from app.models.tools import Tool
from app.services import archive_all as al

from .conftest import login
from .test_step3 import _create


def test_restore_everything(client):
    login(client, "irina", "irina123")
    _create(client, scenario="B", photos=1, mechanic_id="", plate="КА 0212 ВС", phone="0630212011")
    client.post("/logout")
    login(client, "admin", "admin123")
    with SessionLocal() as db:
        b = db.scalars(select(Branch)).first()
        current_branch_id.set(b.id)
        br = Brand(branch_id=b.id, name="Всё-АРХ")
        tl = Tool(branch_id=b.id, inv_no="И-ВСЁ", name="Ключ всё-архив", category="to")
        db.add_all([br, tl])
        db.commit()
        ids = {"br": br.id, "tl": tl.id}

    assert "Данные и восстановление" in client.get("/settings").text
    client.post("/settings/data/run")
    page = client.get("/settings/data").text
    for title, _ in [s for s in al.STEPS]:
        assert title in page
    z = client.get("/settings/data/zip")
    assert z.status_code == 200
    names = zipfile.ZipFile(BytesIO(z.content)).namelist()
    assert any(n.startswith("Склад/") for n in names) and any(n.startswith("journal/") for n in names)
    assert any(n.startswith("clients/") for n in names)

    with SessionLocal() as db:
        db.execute(Brand.__table__.delete().where(Brand.id == ids["br"]))
        db.execute(Tool.__table__.delete().where(Tool.id == ids["tl"]))
        n_before = db.scalar(select(Notification.id).limit(1))
        db.commit()

    r = client.post("/settings/data/restore", data={})
    assert "Добавится" in r.text and "Склад" in r.text and "Инструмент" in r.text
    r = client.post("/settings/data/restore", data={"go": "1"})
    assert "Восстановлено" in r.text
    with SessionLocal() as db:
        assert db.get(Brand, ids["br"]) is not None and db.get(Tool, ids["tl"]) is not None
    # Повторно — ничего не добавится
    r = client.post("/settings/data/restore", data={})
    assert "Всё из архива уже есть в CRM" in r.text

    # «КОПИИ — КАК УСТРОЕНО»: файл в папке архива и та же страница в CRM (только владелец)
    with SessionLocal() as db:
        from app.services import client_archive as ca
        f = ca.root(db, b.id) / al.HOWTO_NAME
    assert f.exists() and "ЕСЛИ ЧТО-ТО СЛОМАЛОСЬ" in f.read_text(encoding="utf-8")
    h = client.get("/settings/data/howto")
    assert h.status_code == 200 and "Восстановить всё" in h.text and "Пароли и PIN" in h.text
    client.post("/logout")
    login(client, "irina", "irina123")
    assert client.get("/settings/data/howto").status_code == 403
