"""28.11.2026 (брат): «Списания и недостачи» — кладовщик сам не списывает: «Попросить списать» и недостача при
инвентаризации уходят директору; пока ждут — деталь отложена; директор «Утвердить» (можно удержать с сотрудника) или
«Отказать» с причиной; «нашлось» при инвентаризации — сразу; отчёт «Кабинет → Списания»."""
from decimal import Decimal

from sqlalchemy import select

from app.db import SessionLocal
from app.models import Donor, PartCatalog, PayrollAccrual, StockItem, StockLoss, User
from app.services import stock as ssvc

from .conftest import approve_razbor, login

FETCH = {"x-requested-with": "fetch"}


def _item(name):
    with SessionLocal() as db:
        return db.scalar(select(StockItem).join(PartCatalog, PartCatalog.id == StockItem.catalog_id)
                         .where(PartCatalog.name == name))


def _bal(iid):
    with SessionLocal() as db:
        i = db.get(StockItem, iid)
        return ssvc.balances(db, i.branch_id, [iid])[iid]


def _loss(iid, status="pending"):
    with SessionLocal() as db:
        return db.scalar(select(StockLoss).where(StockLoss.stock_item_id == iid, StockLoss.status == status)
                         .order_by(StockLoss.created_at.desc()))


def _badges(client, href):
    return {b["c"]: b["n"] for b in client.get("/api/notify", headers=FETCH).json()["badges"].get(href, [])}


def _as(c, who):
    c.post("/logout")
    login(c, who, who + "123")


def test_writeoff_and_inventory_need_director(client):
    _as(client, "dmitro")
    client.post("/razbor/donors", data={"make": "Opel (списание)", "model": "Insignia", "year": "2014"})
    with SessionLocal() as db:
        d = db.scalar(select(Donor).where(Donor.make == "Opel (списание)"))
    client.post(f"/razbor/donors/{d.id}/parts", data={"name": "Стеклоподъёмник (списание)", "price": "1100", "qty": "2",
                                                      "catsub": "Кузов||Двери"})
    approve_razbor()
    it = _item("Стеклоподъёмник (списание)")
    assert _bal(it.id)["on_hand"] == 2

    # без причины — нельзя; с причиной — просьба, деталь отложена, остаток прежний
    client.post(f"/razbor/parts/{it.id}/writeoff", data={"qty": "1", "reason": ""})
    assert _loss(it.id) is None
    client.post(f"/razbor/parts/{it.id}/writeoff", data={"qty": "1", "reason": "Разбилась при переноске"})
    x = _loss(it.id)
    assert x and x.qty == 1 and x.unit_price == 1100
    b = _bal(it.id)
    assert b["on_hand"] == 2 and b["free"] == 1
    assert "ждёт решения директора" in client.get(f"/razbor/parts/{it.id}").text
    assert _badges(client, "/stock/losses").get("purple") == 1
    # решать сам не может
    assert client.post(f"/stock/losses/{x.id}/decide", data={"action": "ok"}, follow_redirects=False).status_code == 403

    # директор: 🔴, отказ без причины — нельзя, с причиной — деталь снова свободна
    _as(client, "director")
    assert _badges(client, "/stock/losses").get("red", 0) >= 1
    page = client.get("/stock/losses?v=wait").text
    assert "Стеклоподъёмник (списание)" in page and "Разбилась при переноске" in page
    client.post(f"/stock/losses/{x.id}/decide", data={"action": "no", "answer": ""})
    assert _loss(it.id) is not None
    client.post(f"/stock/losses/{x.id}/decide", data={"action": "no", "answer": "Склеить и продать дешевле"})
    assert _loss(it.id) is None and _bal(it.id)["free"] == 2

    # кладовщику 🔴 «отказано», «✓ Понятно» гасит
    _as(client, "dmitro")
    assert _badges(client, "/stock/losses").get("red") == 1
    assert "Склеить и продать дешевле" in client.get(f"/razbor/parts/{it.id}").text
    client.post(f"/stock/losses/{x.id}/seen", data={"back": "/stock/losses?v=no"})
    assert not _badges(client, "/stock/losses").get("red")

    # снова просит — директор утверждает и удерживает с кладовщика 500 ₴
    client.post(f"/razbor/parts/{it.id}/writeoff", data={"qty": "1", "reason": "Треснул корпус"})
    x2 = _loss(it.id)
    with SessionLocal() as db:
        dmitro = db.scalar(select(User).where(User.login == "dmitro"))
    _as(client, "director")
    client.post(f"/stock/losses/{x2.id}/decide", data={"action": "charge", "charge_user": str(dmitro.id), "charge": "500"})
    b = _bal(it.id)
    assert b["on_hand"] == 1 and b["reserved"] == 0
    with SessionLocal() as db:
        done = db.get(StockLoss, x2.id)
        assert done.status == "approved" and done.charge == 500
        a = db.get(PayrollAccrual, done.accrual_id)
        assert a.user_id == dmitro.id and a.amount == Decimal("-500")

    # инвентаризация: «нашлась» — сразу; меньше — недостача ждёт директора
    _as(client, "dmitro")
    client.post(f"/stock/items/{it.id}/adjust", data={"actual": "2", "reason": "Нашлась на соседней полке"})
    assert _bal(it.id)["on_hand"] == 2
    client.post(f"/stock/items/{it.id}/adjust", data={"actual": "1", "reason": "Нет на полке"})
    s = _loss(it.id)
    assert s and s.kind == "shortage" and s.qty == 1 and _bal(it.id)["on_hand"] == 2
    client.post(f"/stock/items/{it.id}/adjust", data={"actual": "1", "reason": "Пересчитал ещё раз"})
    with SessionLocal() as db:   # повторный пересчёт не плодит вторую недостачу
        assert len(db.scalars(select(StockLoss).where(StockLoss.stock_item_id == it.id,
                                                      StockLoss.status == "pending")).all()) == 1
    _as(client, "director")
    client.post(f"/stock/losses/{s.id}/decide", data={"action": "ok"})
    assert _bal(it.id)["on_hand"] == 1

    # отчёт «Кабинет → Списания» и Excel
    page = client.get("/reports?tab=rzlosses&p=month").text   # 28.11.2026: б/у — в разделе «Разбор»
    assert "Стеклоподъёмник (списание)" in page and "Треснул корпус" in page
    assert "Стеклоподъёмник" not in client.get("/reports?tab=losses&p=month").text.split('class="cab-groups"')[-1]
    assert client.get("/reports/export.xlsx?tab=rzlosses&p=month").status_code == 200
    client.post("/logout")
