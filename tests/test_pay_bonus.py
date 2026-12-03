"""Доплаты к зарплате (03.12.2026, брат): мотивация сверх основной.
- основная (по умолчанию / своя) не меняется, доплата начисляется сверху;
- работы: от доли СТО = сумма работы − основная зарплата мастера; чужие доплаты базу не уменьшают;
- запчасти: цена − закупка − основная запчастиста; б/у и продажи разбора — цена продажи;
- «всё по СТО» / «только его», фильтры (категория, группа, деталь), «с какого числа»;
- отмена наряда и возврат продажи — доплаты отменяются; повторно не начисляется."""
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.db import SessionLocal, current_branch_id
from app.models import (Client, PartCatalog, PayBonus, PayrollAccrual, StockItem, UsedSale, User, Vehicle, WoPart,
                        WoWork, WorkOrder)
from app.services import pay_bonus as bsvc
from app.services import payroll as psvc

from .test_pay_modes import _user
from .test_step6 import _as

T0 = date(2026, 1, 1)


@pytest.fixture(autouse=True)
def _bonuses_off_after():
    """Доплаты «всё по СТО» сработали бы в чужих тестах (база общая) — после каждого теста выключаем свои."""
    yield
    with SessionLocal() as db:
        for b in db.scalars(select(PayBonus).where(PayBonus.active.is_(True))):
            current_branch_id.set(b.branch_id)
            b.active = False
        db.commit()


def _order(db, bid, mech, partsman, manager=None, work_price="1000", part=("500", "300", "2"), cat_kind="new",
           category="Масла"):
    c = Client(branch_id=bid, full_name="Доплата", phone=uuid.uuid4().hex[:10])
    db.add(c)
    db.flush()
    v = Vehicle(branch_id=bid, client_id=c.id, plate=uuid.uuid4().hex[:8].upper())
    db.add(v)
    db.flush()
    wo = WorkOrder(branch_id=bid, number="B-" + uuid.uuid4().hex[:10], client_id=c.id, vehicle_id=v.id, status="ready",
                   mechanic_id=mech.id, manager_id=manager.id if manager else None)
    db.add(wo)
    db.flush()
    db.add(WoWork(work_order_id=wo.id, name="Замена ремня", pricing="fixed", price=Decimal(work_price), qty=1,
                  mechanic_id=mech.id, status="done", done_at=datetime.now(timezone.utc)))
    cat = PartCatalog(name=f"Масло {uuid.uuid4().hex[:4]}", kind=cat_kind, section="to", category=category)
    db.add(cat)
    db.flush()
    price, cost, qty = part
    db.add(WoPart(work_order_id=wo.id, catalog_id=cat.id, name=cat.name, qty=Decimal(qty), price=Decimal(price),
                  cost=Decimal(cost), status="issued", picked_by=partsman.id, source="from_stock"))
    wo.paid_at = datetime.now(timezone.utc)
    db.flush()
    return wo, cat


def _bonus(db, u, source, rate, calc="profit", scope="all", **kw):
    b = PayBonus(user_id=u.id, source=source, calc=calc, rate=Decimal(rate), scope=scope, valid_from=kw.pop("valid_from", T0),
                 active=True, **kw)
    db.add(b)
    db.flush()
    return b


def _addons(db, u, wo=None):
    q = select(PayrollAccrual).where(PayrollAccrual.user_id == u.id, PayrollAccrual.kind == "addon",
                                     PayrollAccrual.status != "cancelled")
    if wo is not None:
        q = q.where(PayrollAccrual.work_order_id == wo.id)
    return db.scalars(q).all()


def _main(db, wo, col, ref):
    return sum((a.amount for a in db.scalars(select(PayrollAccrual).where(
        PayrollAccrual.work_order_id == wo.id, col == ref, PayrollAccrual.kind != "addon"))), Decimal(0))


def test_order_bonuses_from_sto_share(client):
    with SessionLocal() as db:
        mech = _user(db, "pb_mech", "mechanic", T0)                 # по умолчанию
        pm = _user(db, "pb_parts", "partsman", T0)
        boss = _user(db, "pb_boss", "director", T0)
        mgr = _user(db, "pb_mgr", "manager", T0)
        bid = mech.branch_id
        current_branch_id.set(bid)
        b_works = _bonus(db, boss, "works_repair", "5")
        b_own = _bonus(db, mech, "works_repair", "3", scope="own")
        b_parts = _bonus(db, boss, "parts_new", "1", filter_category="масла")      # регистр не важен
        b_unit = _bonus(db, boss, "order_all", "20", calc="unit")
        b_mgr = _bonus(db, mgr, "order_all", "2", scope="own")
        _bonus(db, boss, "parts_new", "10", filter_category="Фильтры")            # не та категория
        _bonus(db, boss, "works_wash", "10")                                       # мойки нет
        _bonus(db, boss, "works_repair", "10", scope="own")                        # директор не делал работу
        _bonus(db, boss, "parts_new", "10", valid_from=date.today() + timedelta(days=5))   # ещё не действует
        wo, _cat = _order(db, bid, mech, pm, manager=mgr)
        lines_before = psvc.active_lines(db, mech)
        psvc.accrue_for_order(db, wo)
        db.commit()
        w = db.scalar(select(WoWork).where(WoWork.work_order_id == wo.id))
        p = db.scalar(select(WoPart).where(WoPart.work_order_id == wo.id))
        main_w = _main(db, wo, PayrollAccrual.wo_work_id, w.id)
        main_p = _main(db, wo, PayrollAccrual.wo_part_id, p.id)
        # Основная не изменилась от доплат: процент по умолчанию от 1000
        assert main_w == psvc.money(Decimal(1000) * lines_before[0].rate / 100) and main_w > 0
        share = Decimal(1000) - main_w
        boss_rows = {a.pay_bonus_id: a for a in _addons(db, boss, wo)}
        assert boss_rows[b_works.id].amount == psvc.money(share * 5 / 100)
        assert boss_rows[b_works.id].base_amount == share
        profit_p = Decimal(400) - main_p          # (500 − 300) × 2 − основная запчастиста
        assert boss_rows[b_parts.id].amount == psvc.money(profit_p / 100)
        assert boss_rows[b_unit.id].amount == Decimal("20.00")
        assert len(boss_rows) == 3                 # остальные доплаты директора не подошли
        # Своя доплата мастера — от той же доли СТО (доплата директора её не уменьшает)
        own = _addons(db, mech, wo)
        assert [a.amount for a in own] == [psvc.money(share * 3 / 100)] and own[0].pay_bonus_id == b_own.id
        # Менеджер: «только его» — наряды, которые он ведёт: 2 % от прибыли наряда
        m = _addons(db, mgr, wo)
        assert [a.amount for a in m] == [psvc.money((share + profit_p) * 2 / 100)] and m[0].pay_bonus_id == b_mgr.id
        # Повторно — ничего не добавляется, основная тоже
        n = len(db.scalars(select(PayrollAccrual).where(PayrollAccrual.work_order_id == wo.id)).all())
        psvc.accrue_for_order(db, wo)
        db.commit()
        assert len(db.scalars(select(PayrollAccrual).where(PayrollAccrual.work_order_id == wo.id)).all()) == n
        # «Доплаты» — отдельная колонка; наряды директора не считаются его нарядами
        s = psvc.summary(db, [boss, mech], date.today(), date.today())
        assert s[boss.id]["addon"] == sum((a.amount for a in boss_rows.values()), Decimal(0))
        assert s[boss.id]["n_orders"] == 0 and s[mech.id]["n_orders"] == 1
        # Отмена наряда — доплаты отменены
        psvc.cancel_for_order(db, wo)
        db.commit()
        assert not _addons(db, boss, wo) and not _addons(db, mech, wo)


def test_sale_bonuses_and_return(client):
    with SessionLocal() as db:
        keeper = _user(db, "pb_keeper", "storekeeper", T0)
        boss = _user(db, "pb_boss2", "director", T0)
        bid = keeper.branch_id
        current_branch_id.set(bid)
        b_used = _bonus(db, boss, "razbor_sale", "2")
        b_side = _bonus(db, boss, "side_sale", "10")
        cu = PartCatalog(name="Фара б/у", kind="used", category="Оптика")
        cn = PartCatalog(name="Фильтр новый", kind="new", section="to", category="Фильтры")
        db.add_all([cu, cn])
        db.flush()
        iu = StockItem(catalog_id=cu.id, code="Р-PB" + uuid.uuid4().hex[:4], sale_price=Decimal("3000"))
        inn = StockItem(catalog_id=cn.id, cost=Decimal("120"))
        db.add_all([iu, inn])
        db.flush()
        su = UsedSale(stock_item_id=iu.id, qty=1, price=Decimal("3000"), status="sold",
                      sold_at=datetime.now(timezone.utc))
        sn = UsedSale(stock_item_id=inn.id, qty=2, price=Decimal("400"), status="sold",
                      sold_at=datetime.now(timezone.utc))
        db.add_all([su, sn])
        db.flush()
        bsvc.accrue_sale(db, su)
        bsvc.accrue_sale(db, sn)
        bsvc.accrue_sale(db, su)          # повторно — не добавляется
        db.commit()
        rows = {a.pay_bonus_id: a for a in _addons(db, boss)}
        assert rows[b_used.id].amount == Decimal("60.00")                    # 2 % от 3000 (б/у — цена продажи)
        assert rows[b_side.id].amount == Decimal("16.00")                    # 10 % от (400 − 120 × 2)
        assert len(_addons(db, boss)) == 2
        bsvc.cancel_sale(db, su)          # возврат от покупателя
        db.commit()
        assert [a.pay_bonus_id for a in _addons(db, boss)] == [b_side.id]


def test_bonus_screen(client):
    with SessionLocal() as db:
        u = _user(db, "pb_screen", "mechanic", T0)
        db.commit()
        uid = u.id
    _as(client, "admin")
    page = client.get("/settings/payroll?role=mechanic").text
    assert "Основная зарплата" in page and "Доплаты" in page and "＋ Добавить доплату" in page
    r = client.post(f"/settings/payroll/{uid}/bonuses", data={"source": "parts_new", "calc": "profit", "rate": "1.5",
                                                            "scope": "all", "filter_category": "Масла",
                                                            "valid_from": "2020-01-01", "note": "за рост продаж"},
                    follow_redirects=False)
    assert r.status_code == 303
    with SessionLocal() as db:
        b = db.scalar(select(PayBonus).where(PayBonus.user_id == uid))
        assert b.rate == Decimal("1.5") and b.filter_category == "Масла"
        assert b.valid_from == date.today()          # задним числом — нельзя, с сегодня
        bid_ = b.id
    page = client.get("/settings/payroll?role=mechanic").text
    assert "1,5 % от прибыли · новые запчасти в нарядах, категория «Масла», всё по СТО" in page
    assert "За последние 30 дней было бы" in page
    # Своя основная — пометка «вместо умолчания»
    client.post(f"/settings/payroll/{uid}/lines", data={"kind": "percent", "base": "works", "rate": "60"})
    assert "своя — вместо умолчания" in client.get("/settings/payroll?role=mechanic").text
    # Ставка, выключить, удалить
    client.post(f"/settings/payroll/bonuses/{bid_}", data={"rate": "2"})
    client.post(f"/settings/payroll/bonuses/{bid_}/toggle")
    with SessionLocal() as db:
        b = db.get(PayBonus, bid_)
        assert b.rate == Decimal("2") and not b.active
    client.post(f"/settings/payroll/bonuses/{bid_}/delete")
    with SessionLocal() as db:
        assert db.get(PayBonus, bid_) is None
    # Не админ — нельзя
    _as(client, "buh")
    assert client.post(f"/settings/payroll/{uid}/bonuses", data={"source": "works_repair", "rate": "1"}).status_code == 403
