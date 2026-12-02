"""02.12.2026 (брат, архивы — шаг 3): архив раздела «Склад» (Excel + JSON + фото) и восстановление —
остатки по каждой позиции те же; связь с донором (раздел «Разбор») дозаполняется, когда донор появится."""
import uuid
from decimal import Decimal

from openpyxl import load_workbook
from sqlalchemy import delete, select

from app.db import SessionLocal, current_branch_id
from app.models import AuditLog, Brand, Branch, Donor, Location, PartCatalog, StockCategory, StockItem, StockMovement, StockPhoto
from app.services import data_archive as da
from app.services import stock as ssvc
from app.services.orders import PHOTO_DIR

from .conftest import login


def _as(c, who):
    c.post("/logout")
    login(c, who, who + "123")


def test_stock_archive_restore(client):
    _as(client, "admin")
    with SessionLocal() as db:
        b = db.scalars(select(Branch)).first()
        current_branch_id.set(b.id)   # журнал без запроса — филиал
        donor = Donor(branch_id=b.id, code="Д-999", make="Audi", model="A6")
        loc = Location(branch_id=b.id, rack="Z", shelf="9", label="Z / 9")
        cat = PartCatalog(branch_id=b.id, name="Фильтр архивный", article="ARX-1", kind="new")
        db.add_all([donor, loc, cat])
        db.flush()
        item = StockItem(branch_id=b.id, catalog_id=cat.id, location_id=loc.id, cost=Decimal("150.00"), code="Т-ARX",
                         donor_id=donor.id)
        db.add(item)
        db.flush()
        db.add_all([StockMovement(branch_id=b.id, type="in", stock_item_id=item.id, qty=Decimal("5")),
                    StockMovement(branch_id=b.id, type="reserve", stock_item_id=item.id, qty=Decimal("2")),
                    StockMovement(branch_id=b.id, type="issue", stock_item_id=item.id, qty=Decimal("1"))])
        rel = "razbor/arx-test.jpg"
        (PHOTO_DIR / "razbor").mkdir(parents=True, exist_ok=True)
        (PHOTO_DIR / rel).write_bytes(b"fake-jpeg")
        db.add(StockPhoto(branch_id=b.id, stock_item_id=item.id, file=rel))
        br = Brand(branch_id=b.id, name="АрхивБренд")
        kp = StockCategory(branch_id=b.id, section="to", name="АрхивКат")
        db.add_all([br, kp])
        db.flush()
        kc = StockCategory(branch_id=b.id, section="to", name="Под", parent_id=kp.id)
        db.add(kc)
        db.commit()
        ids = dict(item=item.id, cat=cat.id, loc=loc.id, donor=donor.id)
        arch_brand, arch_cats = br.id, {kp.id, kc.id}
        before = {k: dict(v) for k, v in ssvc.balances(db, b.id).items()}

    # Менеджеру закрыто
    _as(client, "irina")
    assert client.get("/settings/data-archive").status_code == 403
    _as(client, "admin")
    assert "Архивы разделов" in client.get("/settings").text
    client.post("/settings/data-archive/stock/run")
    with SessionLocal() as db:
        base = da.folder(db, b.id, "stock")
    assert (base / da.JSON_NAME).exists() and (base / "фото" / rel).exists()
    wb = load_workbook(base / "Склад.xlsx", read_only=True)
    assert wb.sheetnames[0] == "Остатки"
    rows = [r for r in wb["Остатки"].iter_rows(values_only=True)]
    wb.close()
    mine = next(r for r in rows if r and r[0] == "Т-ARX")
    assert mine[2] == "Фильтр архивный" and mine[5] == "Z / 9" and mine[6] == 4 and mine[7] == 2 and mine[8] == 2
    # Лист «Остатки» считает так же, как сам склад
    bal = before[ids["item"]]
    assert (mine[6], mine[7], mine[8]) == (float(bal["on_hand"]), float(bal["reserved"]), float(bal["free"]))
    page = client.get("/settings/data-archive").text
    assert "Склад" in page and "⬇ Склад.xlsx" in page

    # Повторно без изменений — файл не переписывается
    with SessionLocal() as db:
        assert da.export_section(db, b.id, "stock")["changed"] is False

    # Стёрли позицию, движения, фото, ячейку, справочник и донора (донор — другой раздел)
    with SessionLocal() as db:
        db.execute(delete(StockPhoto).where(StockPhoto.stock_item_id == ids["item"]))
        db.execute(delete(StockMovement).where(StockMovement.stock_item_id == ids["item"]))
        db.execute(delete(StockItem).where(StockItem.id == ids["item"]))
        db.execute(delete(PartCatalog).where(PartCatalog.id == ids["cat"]))
        db.execute(delete(Location).where(Location.id == ids["loc"]))
        db.execute(delete(Donor).where(Donor.id == ids["donor"]))
        db.commit()
    (PHOTO_DIR / rel).unlink()
    # Как после переустановки: бренд из архива пропал, а CRM сама завела такой же с новым номером
    with SessionLocal() as db:
        db.execute(delete(StockCategory).where(StockCategory.id.in_(list(arch_cats)), StockCategory.parent_id.is_not(None)))
        db.execute(delete(StockCategory).where(StockCategory.id.in_(list(arch_cats))))
        np_ = StockCategory(branch_id=b.id, section="to", name="АрхивКат")
        db.add(np_)
        db.flush()
        db.add(StockCategory(branch_id=b.id, section="to", name="Под", parent_id=np_.id))
        db.execute(delete(Brand).where(Brand.id == arch_brand))
        db.add(Brand(branch_id=b.id, name="АрхивБренд"))
        db.commit()

    r = client.post("/settings/data-archive/stock/restore", data={})
    assert "Добавится" in r.text and "Движение склада" in r.text
    client.post("/settings/data-archive/stock/restore", data={"go": "1"})
    with SessionLocal() as db:
        after = {k: dict(v) for k, v in ssvc.balances(db, b.id).items()}
        assert after == before                               # остатки по каждой позиции те же
        it = db.get(StockItem, ids["item"])
        assert it is not None and it.location_id == ids["loc"] and it.donor_id is None   # донора ещё нет
        assert db.scalar(select(AuditLog).where(AuditLog.table == "data_archive", AuditLog.action == "restore"))
        # Двойника нет: остался бренд с прежним номером
        same = db.scalars(select(Brand).where(Brand.name == "АрхивБренд")).all()
        assert [x.id for x in same] == [arch_brand]
        cats = db.scalars(select(StockCategory).where(StockCategory.name.in_(["АрхивКат", "Под"]))).all()
        assert {x.id for x in cats} == arch_cats
    assert (PHOTO_DIR / rel).exists()

    # Донора вернули (раздел «Разбор») — повторное восстановление склада дозаполняет связь
    with SessionLocal() as db:
        db.add(Donor(id=ids["donor"], branch_id=b.id, code="Д-999", make="Audi", model="A6"))
        db.commit()
        doc, err, folder = da.read_doc(base, "stock")
        r = da.restore(db, doc, b.id, None, base=folder)
        assert r["total"] == 0 and r["relinked"] >= 1
        db.expire_all()
        assert db.get(StockItem, ids["item"]).donor_id == ids["donor"]
        # Третий раз — ничего
        r = da.restore(db, doc, b.id, None, dry=True)
        assert r["total"] == 0 and r["relinked"] == 0
