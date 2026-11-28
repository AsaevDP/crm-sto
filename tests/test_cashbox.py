"""28.11.2026 (брат): две кассы (СТО и разбор) и сдача кассы: кассир «Сдать кассу» (факт наличных и терминала, размен,
причина разницы) → бухгалтер / директор / зам «Принял» (не сам кассир) → недостача — директор «Списать» или «Удержать
с кассира»; новые запчасти, проданные разбором, — в кассе разбора, но выручка СТО."""
import uuid
from datetime import timedelta
from decimal import Decimal

from sqlalchemy import select

from app.db import SessionLocal, current_branch_id, now
from app.models import CashHandover, Donor, Payment, PayrollAccrual, User, UsedSale
from app.services import cashbox

from .conftest import approve_razbor, login
from .test_stock_losses import _item

FETCH = {"x-requested-with": "fetch"}


def _as(c, who):
    c.post("/logout")
    login(c, who, who + "123")


def _user(lg):
    with SessionLocal() as db:
        return db.scalar(select(User).where(User.login == lg))


def test_two_desks_handover_and_shortage(client):
    from .test_step3 import _create
    _as(client, "irina")
    url = _create(client, scenario="A", photos=1, plate="КА 8801 КС", phone="0508801000").json()["url"]
    wid = uuid.UUID(url.rsplit("/", 1)[1])
    with SessionLocal() as db:
        bid = db.get(__import__("app.models", fromlist=["WorkOrder"]).WorkOrder, wid).branch_id
        current_branch_id.set(bid)
        db.add(Payment(work_order_id=wid, amount=Decimal("1000"), method="cash", purpose="prepay"))
        db.add(Payment(work_order_id=wid, amount=Decimal("400"), method="terminal", purpose="extra"))
        db.commit()
        cur = cashbox.current(db, bid, "sto")
        db.commit()
    assert cur["sums"]["cash"] >= 1000 and cur["sums"]["terminal"] >= 400
    page = client.get("/cash?v=sto").text
    assert "Касса СТО" in page and "Сдать кассу" in page and "Касса разбора" not in page.split("cash-tiles")[1][:2000]
    exp = cur["exp_cash"]
    # разница без причины — нельзя; с причиной — сдано, ждёт приёма
    with SessionLocal() as db:
        n0 = len(db.scalars(select(CashHandover).where(CashHandover.desk == "sto")).all())
    client.post("/cash/sto/hand", data={"fact_cash": str(exp - 100), "fact_terminal": str(cur["sums"]["terminal"]), "float_left": "200"})
    with SessionLocal() as db:
        assert len(db.scalars(select(CashHandover).where(CashHandover.desk == "sto")).all()) == n0
    client.post("/cash/sto/hand", data={"fact_cash": str(exp - 100), "fact_terminal": str(cur["sums"]["terminal"]),
                                        "float_left": "200", "reason": "Сдачу дал больше"})
    with SessionLocal() as db:
        h = db.scalar(select(CashHandover).where(CashHandover.desk == "sto").order_by(CashHandover.closed_at.desc()))
        assert h.status == "handed" and h.diff == Decimal("-100") and h.float_left == 200
        hid = h.id
        nxt = cashbox.current(db, bid, "sto")
        assert nxt["opening"] == 200 and not nxt["rows"]   # новая смена — с размена
    # кассир сам не принимает
    assert client.post(f"/cash/handovers/{hid}/accept", follow_redirects=False).status_code == 403
    # бухгалтер принимает → недостача ждёт директора
    _as(client, "buh")
    b = client.get("/api/notify", headers=FETCH).json()["badges"].get("/cash", [])
    assert any("принять" in g["t"] for x in b for g in x["go"])
    client.post(f"/cash/handovers/{hid}/accept")
    with SessionLocal() as db:
        h = db.get(CashHandover, hid)
        assert h.status == "accepted" and h.short_state == "pending"
    assert client.post(f"/cash/handovers/{hid}/short", data={"action": "charge"}, follow_redirects=False).status_code == 403
    _as(client, "director")
    assert "Удержать" in client.get("/cash?v=short").text
    client.post(f"/cash/handovers/{hid}/short", data={"action": "charge"})
    with SessionLocal() as db:
        h = db.get(CashHandover, hid)
        a = db.get(PayrollAccrual, h.accrual_id)
        assert h.short_state == "charge" and a.user_id == _user("irina").id and a.amount == Decimal("-100")

    # касса разбора: б/у — разбор, новая запчасть с сайта — выручка СТО
    _as(client, "dmitro")
    client.post("/razbor/donors", data={"make": "Mazda (касса)", "model": "6", "year": "2015"})
    with SessionLocal() as db:
        d = db.scalar(select(Donor).where(Donor.make == "Mazda (касса)"))
    for nm in ("Фара (касса)", "Зеркало (касса)"):
        client.post(f"/razbor/donors/{d.id}/parts", data={"name": nm, "price": "800", "qty": "1", "catsub": "Оптика||Фары"})
    approve_razbor()
    for nm in ("Фара (касса)", "Зеркало (касса)"):
        it = _item(nm)
        client.post(f"/razbor/parts/{it.id}/sell", data={"action": "reserve", "price": "800", "qty": "1", "delivery": "pickup",
                                                         "buyer_name": "Касса тест"})
        with SessionLocal() as db:
            s = db.scalar(select(UsedSale).where(UsedSale.stock_item_id == it.id))
        client.post(f"/razbor/sales/{s.id}", data={"action": "sold", "pay_method": "cash"})
        if nm == "Зеркало (касса)":
            with SessionLocal() as db:
                current_branch_id.set(bid)
                db.get(UsedSale, s.id).site_new_id = uuid.uuid4()   # как будто новая запчасть с сайта
                db.commit()
    with SessionLocal() as db:
        cur = cashbox.current(db, bid, "razbor")
        db.commit()
        split = cashbox.period_split(db, bid, now() - timedelta(hours=1), now() + timedelta(hours=1))
    assert cur["sums"]["cash"] >= 1600 and cur["sums"]["side_sto"] >= 800
    assert split["dir_sto"] >= split["sto"]["total"] + 800
    page = client.get("/cash?v=razbor").text
    assert "Касса разбора" in page and "новые запчасти (выручка СТО)" in page
    _as(client, "director")
    assert "Касса разбора" in client.get("/money").text
    # «Кабинет»: СТО и разбор отдельно; новая запчасть с сайта — в выручке СТО
    from datetime import date
    from app.services import reports
    with SessionLocal() as db:
        dd = reports.directions(db, bid, date.today(), date.today())
    assert dd["sto"]["side"] >= 800 and dd["razbor"]["sales"] >= 800
    assert dd["all"]["revenue"] == dd["sto"]["revenue"] + dd["razbor"]["sales"]
    page = client.get("/reports?tab=accounting&p=day").text   # 28.11.2026: общая таблица — в «Бухгалтерии»
    assert "СТО и разбор" in page and "Прибыль" in page
    assert 'id="dirs"' not in client.get("/reports?tab=overview&p=day").text
    _as(client, "deputy")   # без прибыли: третий раздел — «Итоги»
    page = client.get("/reports?tab=accounting&p=day").text
    assert "Итоги" in page
    assert "СТО и разбор" in page and "Прибыль" not in page.split('id="dirs"')[1].split("</section>")[0]
    client.post("/logout")
