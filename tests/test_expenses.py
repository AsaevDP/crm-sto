"""Расходы СТО и архив «Бухгалтерия» (03.12.2026, брат).
- «＋ Добавить расход», «Убрать» (с причиной) / «Вернуть», «Повторить»; проверки суммы, даты, «Другое» без названия;
- расход входит в прибыль «Кабинета» (по направлению) и в «Деньги» (money_for);
- наличными из кассы — касса ждёт на столько меньше; из сданной смены убрать нельзя;
- архив «Бухгалтерия»: Excel с листами по месяцам / оплаты / … / расходы; стёрли расход — восстановился;
- права: директор, зам, бухгалтер, админ; менеджеру — нет."""
from datetime import date, timedelta
from decimal import Decimal

from openpyxl import load_workbook
from sqlalchemy import delete, select

from app.db import SessionLocal, current_branch_id
from app.models import Branch, CashHandover, Expense, User
from app.services import cashbox
from app.services import data_archive as da
from app.services import expenses as esvc
from app.services import reports as rsvc

from .test_step6 import _as


def _mine(db, title):
    return db.scalar(select(Expense).where(Expense.title == title))


def test_add_remove_repeat_and_profit(client):
    _as(client, "buh")
    today = date.today()
    with SessionLocal() as db:
        bid = db.scalar(select(Branch.id))
        before = rsvc.directions(db, bid, today, today)
    r = client.post("/expenses", data={"amount": "12 000,50", "spent_on": today.isoformat(), "category": "rent",
                                       "title": "Аренда тест", "direction": "sto", "method": "transfer"},
                    follow_redirects=False)
    assert r.status_code == 303
    client.post("/expenses", data={"amount": "800", "category": "utilities", "title": "Свет разбор", "direction": "razbor",
                                   "method": "card"})
    # Проверки
    bad = [{"amount": "0", "category": "rent"}, {"amount": "100", "category": "other", "title": ""},
           {"amount": "100", "category": "rent", "spent_on": (today + timedelta(days=1)).isoformat()},
           {"amount": "100", "category": "rent", "method": "cash", "from_desk": "sto",
            "spent_on": (today - timedelta(days=2)).isoformat()}]
    for d in bad:
        client.post("/expenses", data=d)
    with SessionLocal() as db:
        e = _mine(db, "Аренда тест")
        assert e.amount == Decimal("12000.50") and e.direction == "sto" and not e.from_desk
        assert db.scalar(select(Expense).where(Expense.amount == Decimal("100"))) is None
        after = rsvc.directions(db, bid, today, today)
        assert after["sto"]["expenses"] - before["sto"]["expenses"] == Decimal("12000.50")
        assert after["razbor"]["expenses"] - before["razbor"]["expenses"] == Decimal("800.00")
        assert before["sto"]["profit"] - after["sto"]["profit"] == Decimal("12000.50")
        assert rsvc.money_for(db, bid, today, today).expenses == after["all"]["expenses"]
        eid = e.id
    page = client.get("/expenses").text
    assert "Расходы СТО" in page and "＋ Добавить расход" in page and "Аренда тест" in page
    # Повторить — копия сегодняшним числом
    client.post(f"/expenses/{eid}/repeat")
    with SessionLocal() as db:
        assert len(db.scalars(select(Expense).where(Expense.title == "Аренда тест")).all()) == 2
    # Убрать без причины — нельзя; с причиной — в «Убранные», в прибыль не идёт; «Вернуть»
    client.post(f"/expenses/{eid}/remove", data={"reason": ""})
    with SessionLocal() as db:
        assert db.get(Expense, eid).removed_at is None
    client.post(f"/expenses/{eid}/remove", data={"reason": "Записали дважды"})
    with SessionLocal() as db:
        x = db.get(Expense, eid)
        assert x.removed_at and x.removed_reason == "Записали дважды"
        assert all(e.id != eid for e in esvc.rows(db, bid, today, today))
    assert "Записали дважды" in client.get("/expenses?v=removed").text
    client.post(f"/expenses/{eid}/restore")
    with SessionLocal() as db:
        assert db.get(Expense, eid).removed_at is None
    # В «Кабинете» строка расходов
    _as(client, "director")
    assert "Расходы СТО" in client.get("/reports?tab=accounting").text
    # Менеджеру раздел закрыт
    _as(client, "irina")
    assert client.get("/expenses").status_code == 403


def test_expense_from_cash_desk(client):
    _as(client, "director")
    with SessionLocal() as db:
        bid = db.scalar(select(Branch.id))
        current_branch_id.set(bid)
        # Прошлая смена оставила 1000 ₴ на размен — с них начинается текущая
        db.add(CashHandover(desk="sto", closed_at=cashbox.now(), opened_at=cashbox.now(), opening=0, in_cash=1000,
                            fact_cash=1000, float_left=1000, status="accepted"))
        db.commit()
        before = cashbox.current(db, bid, "sto")["exp_cash"]
        db.commit()
    # Больше, чем в кассе, — нельзя
    client.post("/expenses", data={"amount": str(before + 1), "category": "household", "title": "Слишком много",
                                   "direction": "sto", "method": "cash", "from_desk": "sto"})
    with SessionLocal() as db:
        assert _mine(db, "Слишком много") is None
    client.post("/expenses", data={"amount": "350", "category": "household", "title": "Перчатки из кассы",
                                   "direction": "sto", "method": "cash", "from_desk": "sto"})
    with SessionLocal() as db:
        cur = cashbox.current(db, bid, "sto")
        assert before - cur["exp_cash"] == Decimal("350.00")
        e = _mine(db, "Перчатки из кассы")
        assert e.from_desk == "sto"
        eid = e.id
    assert "Расходы из кассы" in client.get("/cash?v=sto").text
    # Кассу сдали — в смене есть расход; убрать его теперь нельзя
    _as(client, "irina")
    with SessionLocal() as db:
        cur = cashbox.current(db, bid, "sto")
        current_branch_id.set(bid)
        irina = db.scalar(select(User).where(User.login == "irina"))
        err, h = cashbox.hand_over(db, bid, "sto", irina, cur["exp_cash"], cur["sums"]["terminal"], 0)
        assert err == "" and h.out_cash >= Decimal("350.00") and h.diff == 0
        db.commit()
    _as(client, "director")
    client.post(f"/expenses/{eid}/remove", data={"reason": "ошибка"})
    with SessionLocal() as db:
        assert db.get(Expense, eid).removed_at is None
        assert esvc.in_handed_shift(db, db.get(Expense, eid))


def test_books_archive(client):
    _as(client, "admin")
    client.post("/expenses", data={"amount": "4321", "category": "internet", "title": "Интернет архив",
                                   "direction": "sto", "method": "transfer"})
    client.post("/settings/data-archive/books/run")
    with SessionLocal() as db:
        bid = db.scalar(select(Branch.id))
        base = da.folder(db, bid, "books")
        eid = _mine(db, "Интернет архив").id
    wb = load_workbook(base / "Бухгалтерия.xlsx", read_only=True)
    assert wb.sheetnames[:7] == ["По месяцам", "Оплаты", "Продажи разбора", "Закупки", "Зарплата по месяцам", "Кассы",
                                 "Расходы"]
    rows = list(wb["Расходы"].iter_rows(values_only=True))
    months = list(wb["По месяцам"].iter_rows(values_only=True))
    wb.close()
    assert any(r and "Интернет архив" in [str(x) for x in r] for r in rows)
    assert len(months) >= 3          # подпись, шапка и хотя бы текущий месяц
    # Стёрли расход — восстановили из архива
    with SessionLocal() as db:
        db.execute(delete(Expense).where(Expense.id == eid))
        db.commit()
    client.post("/settings/data-archive/books/restore", data={"go": "1"})
    with SessionLocal() as db:
        x = db.get(Expense, eid)
        assert x is not None and x.amount == Decimal("4321.00") and x.category == "internet"
    # На экране «Данные и восстановление» есть «Бухгалтерия»
    assert "Бухгалтерия" in client.get("/settings/data").text
