"""02.12.2026 (брат, архивы — шаг 5): архив раздела «Разбор и сайт» — листы «Доноры» (окупаемость как в CRM) и
«Продажи»; восстановление: донор, продажи, цены вернулись, связь детали с донором дозаполняется архивом склада."""
from decimal import Decimal

from openpyxl import load_workbook
from sqlalchemy import delete, select, update

from app.db import SessionLocal, current_branch_id
from app.models import Branch, Donor, PartCatalog, StockItem, StockMovement, UsedSale
from app.models.razbor import Carrier, RazborMake, RazborModel, RazborPrice
from app.services import data_archive as da
from app.services import razbor as rz

from .conftest import login


def _as(c, who):
    c.post("/logout")
    login(c, who, who + "123")


def _eco(db, b, did):
    e = rz.economy(db, b.id, db.get(Donor, did))
    return (e.invested, e.sold, e.used_in_orders, e.on_shelf, e.parts_total, e.parts_left)


def test_razbor_archive_restore(client):
    _as(client, "admin")
    with SessionLocal() as db:
        b = db.scalars(select(Branch)).first()
        current_branch_id.set(b.id)
        d = Donor(branch_id=b.id, code="Д-АРХ", make="BMW", model="X5", purchase_price=Decimal("100000"),
                  expenses=Decimal("5000"))
        cat = PartCatalog(branch_id=b.id, name="Фара левая", kind="used")
        car = Carrier(branch_id=b.id, name="Доставка АРХ", kind="post")
        db.add_all([d, cat, car])
        db.flush()
        it1 = StockItem(branch_id=b.id, catalog_id=cat.id, donor_id=d.id, code="Р-АРХ1", sale_price=Decimal("8000"))
        it2 = StockItem(branch_id=b.id, catalog_id=cat.id, donor_id=d.id, code="Р-АРХ2", sale_price=Decimal("3000"))
        db.add_all([it1, it2])
        db.flush()
        db.add_all([StockMovement(branch_id=b.id, type="in", stock_item_id=it1.id, qty=Decimal("1")),
                    StockMovement(branch_id=b.id, type="in", stock_item_id=it2.id, qty=Decimal("1")),
                    StockMovement(branch_id=b.id, type="sale", stock_item_id=it1.id, qty=Decimal("1")),
                    UsedSale(branch_id=b.id, stock_item_id=it1.id, price=Decimal("7500"), buyer_name="Покупатель АРХ",
                             delivery="np", carrier_id=car.id, ttn="20450000000001", status="sold"),
                    RazborPrice(branch_id=b.id, stock_item_id=it2.id, price=Decimal("3000"), status="approved")])
        mk = RazborMake(branch_id=b.id, name="АрхМарка")
        db.add(mk)
        db.flush()
        md = RazborModel(branch_id=b.id, make_id=mk.id, name="АрхМодель")
        db.add(md)
        db.commit()
        did, items = d.id, [it1.id, it2.id]
        arch_mm = {mk.id, md.id}
        eco_before = _eco(db, b, did)
        assert eco_before[1] == Decimal("7500.00")

    client.post("/settings/data-archive/stock/run")
    client.post("/settings/data-archive/razbor/run")
    with SessionLocal() as db:
        base = da.folder(db, b.id, "razbor")
        stock_base = da.folder(db, b.id, "stock")
    wb = load_workbook(base / "Разбор и сайт.xlsx", read_only=True)
    assert wb.sheetnames[:2] == ["Доноры", "Продажи"]
    don = next(r for r in wb["Доноры"].iter_rows(values_only=True) if r and r[0] == "Д-АРХ")
    sale = next(r for r in wb["Продажи"].iter_rows(values_only=True) if r and len(r) > 4 and r[4] == "Покупатель АРХ")
    wb.close()
    assert don[8] == 105000 and don[9] == 7500 and don[14] == 2
    assert sale[3] == 7500 and sale[6] == "Нова Пошта" and sale[7] == "Доставка АРХ" and sale[9] == "Продано"

    # Пропал разбор: донор, продажа, цена, служба доставки (у деталей связь с донором пустая)
    with SessionLocal() as db:
        db.execute(delete(UsedSale).where(UsedSale.stock_item_id.in_(items)))
        db.execute(delete(RazborPrice).where(RazborPrice.stock_item_id.in_(items)))
        db.execute(update(StockItem).where(StockItem.id.in_(items)).values(donor_id=None))
        db.execute(delete(Donor).where(Donor.id == did))
        db.execute(delete(Carrier).where(Carrier.name == "Доставка АРХ"))
        db.execute(delete(RazborModel).where(RazborModel.id.in_(list(arch_mm))))
        db.execute(delete(RazborMake).where(RazborMake.id.in_(list(arch_mm))))
        # как после переустановки: CRM сама завела ту же марку и модель с новыми номерами
        nm = RazborMake(branch_id=b.id, name="АрхМарка")
        db.add(nm)
        db.flush()
        db.add(RazborModel(branch_id=b.id, make_id=nm.id, name="АрхМодель"))
        db.commit()
    r = client.post("/settings/data-archive/razbor/restore", data={})
    assert "Добавится" in r.text and "Донор" in r.text
    client.post("/settings/data-archive/razbor/restore", data={"go": "1"})
    # Повторное восстановление склада дозаполняет связь «деталь → донор»
    client.post("/settings/data-archive/stock/restore", data={"go": "1"})
    with SessionLocal() as db:
        assert all(db.get(StockItem, i).donor_id == did for i in items)
        assert _eco(db, b, did) == eco_before                       # окупаемость сошлась
        s = db.scalar(select(UsedSale).where(UsedSale.stock_item_id == items[0]))
        assert s and s.status == "sold" and s.carrier_id is not None and db.get(Carrier, s.carrier_id).name == "Доставка АРХ"
        # Двойников марки и модели нет — остались прежние
        got = {x.id for x in db.scalars(select(RazborMake).where(RazborMake.name == "АрхМарка"))} | \
              {x.id for x in db.scalars(select(RazborModel).where(RazborModel.name == "АрхМодель"))}
        assert got == arch_mm
