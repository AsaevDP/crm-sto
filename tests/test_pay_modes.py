"""Как платим и оклад в день / неделю / месяц (03.12.2026, брат).
- «Как платим»: процент + оклад / только процент / только оклад (User.pay_mode, payroll.active_lines);
- оклад «в неделю» — целиком за неделю (принят посреди недели — доля рабочих дней);
- оклад «в месяц» — частями по неделям: рабочих дней недели ÷ рабочих дней месяца (неделя на стыке — две строки);
- разовая «Оплата за день / неделю / месяц» вручную в «Зарплате сотрудников»;
- цена часа для удержаний от недельного оклада."""
import calendar
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import select

from app.db import SessionLocal, current_branch_id
from app.models import PayrollAccrual, PayScheme, PaySchemeLine, Role, User, UserPayScheme
from app.security import hash_secret
from app.services import lateness as ls
from app.services import payroll as psvc
from app.services import payweek as wsvc

from .test_step6 import _as

MON = date(2031, 6, 2)          # понедельник
EDGE = date(2031, 6, 30)        # понедельник, неделя 30.06–06.07 — на стыке месяцев


def _user(db, login_, role_code, hired, lines=(), mode=""):
    u = db.scalar(select(User).where(User.login == login_))
    if u:
        return u
    role = db.scalar(select(Role).where(Role.code == role_code))
    current_branch_id.set(role.branch_id)
    u = User(full_name=f"Тест {login_}", login=login_, role_id=role.id, password_hash=hash_secret(login_ + "123"),
             hired_on=hired, pay_mode=mode)
    db.add(u)
    db.flush()
    s = PayScheme(name=f"Схема {login_}")
    db.add(s)
    db.flush()
    for kind, period, rate in lines:
        db.add(PaySchemeLine(scheme_id=s.id, kind=kind, salary_period=period, base="works" if kind == "percent" else None,
                             rate=Decimal(rate)))
    db.add(UserPayScheme(user_id=u.id, scheme_id=s.id, valid_from=hired))
    db.flush()
    return u


def _sal(db, u, d1, d2):
    return db.scalars(select(PayrollAccrual).where(PayrollAccrual.user_id == u.id, PayrollAccrual.kind == "salary",
                                                   PayrollAccrual.on_date >= d1, PayrollAccrual.on_date <= d2,
                                                   PayrollAccrual.status != "cancelled")).all()


def _work_days(y, m, off):
    return sum(1 for k in range(1, calendar.monthrange(y, m)[1] + 1) if date(y, m, k).weekday() not in off)


def test_week_and_month_salary(client):
    with SessionLocal() as db:
        wk = _user(db, "pm_week", "mechanic", MON - timedelta(days=30), [("salary", "week", "7000")])
        mid = _user(db, "pm_mid", "mechanic", MON + timedelta(days=2), [("salary", "week", "7000")])   # с среды
        mo = _user(db, "pm_month", "manager", MON - timedelta(days=30), [("salary", "month", "22000")])
        bid = wk.branch_id
        off = wsvc._days_off(db, bid)
        work = [MON + timedelta(days=k) for k in range(7) if (MON + timedelta(days=k)).weekday() not in off]
        wsvc.accrue_week_salary(db, bid, MON, [wk, mid, mo])
        db.commit()
        assert [a.amount for a in _sal(db, wk, MON, MON + timedelta(days=6))] == [Decimal("7000.00")]
        mine = [d for d in work if d >= MON + timedelta(days=2)]
        assert [a.amount for a in _sal(db, mid, MON, MON + timedelta(days=6))] == \
            [psvc.money(Decimal(7000) * len(mine) / len(work))]
        jun = _work_days(2031, 6, off)
        assert [a.amount for a in _sal(db, mo, MON, MON + timedelta(days=6))] == \
            [psvc.money(Decimal(22000) * len(work) / jun)]
        # Повторно — ничего не добавляется
        assert wsvc.accrue_week_salary(db, bid, MON, [wk, mid, mo]) == 0

        # Неделя на стыке июня и июля — две строки, каждая по своему месяцу
        wsvc.accrue_week_salary(db, bid, EDGE, [mo])
        db.commit()
        rows = sorted(_sal(db, mo, EDGE, EDGE + timedelta(days=6)), key=lambda a: a.on_date)
        days = [EDGE + timedelta(days=k) for k in range(7)]
        n_jun = sum(1 for d in days if d.month == 6 and d.weekday() not in off)
        n_jul = sum(1 for d in days if d.month == 7 and d.weekday() not in off)
        assert [a.amount for a in rows] == [psvc.money(Decimal(22000) * n_jun / jun),
                                            psvc.money(Decimal(22000) * n_jul / _work_days(2031, 7, off))]
        assert "июня" in rows[0].note and "июля" in rows[1].note


def test_pay_mode_filters_lines(client):
    with SessionLocal() as db:
        both = [("percent", None, "30"), ("salary", "week", "5500")]
        p = _user(db, "pm_only_pct", "mechanic", MON, both, mode="percent")
        s = _user(db, "pm_only_sal", "mechanic", MON, both, mode="salary")
        m = _user(db, "pm_mix", "mechanic", MON, both)
        assert {l.kind for l in psvc.active_lines(db, p)} == {"percent"}
        assert {l.kind for l in psvc.active_lines(db, s)} == {"salary"}
        assert {l.kind for l in psvc.active_lines(db, m)} == {"percent", "salary"}
        # Только процент — оклад за неделю не начисляется; удержаний за время нет (не на окладе)
        wsvc.accrue_week_salary(db, m.branch_id, MON, [p, s])
        db.commit()
        assert not _sal(db, p, MON, MON + timedelta(days=6)) and _sal(db, s, MON, MON + timedelta(days=6))
        assert ls.hour_rate(db, p.branch_id, p, MON) is None
        # Цена часа от недельного оклада: 5500 ÷ рабочих дней недели ÷ часов в дне
        prm = ls.params(db, s.branch_id)
        per_day = Decimal(5500) / (7 - len(prm["days_off"]))
        assert ls.hour_rate(db, s.branch_id, s, MON) == (per_day / (prm["end_h"] - prm["start_h"])).quantize(Decimal("0.01"))


def test_mode_screen_and_manual_pay(client):
    with SessionLocal() as db:
        u = _user(db, "pm_screen", "mechanic", MON, [("percent", None, "30")])
        db.commit()
        uid = u.id
    _as(client, "admin")
    page = client.get("/settings/payroll?role=mechanic").text
    assert "Как платим" in page and "Только оклад" in page and "в неделю" in page
    r = client.post(f"/settings/payroll/{uid}/mode", data={"pay_mode": "salary"}, follow_redirects=False)
    assert r.status_code == 303
    with SessionLocal() as db:
        assert db.get(User, uid).pay_mode == "salary"
    assert "не действует" in client.get("/settings/payroll?role=mechanic").text   # процент зачёркнут
    # Оклад в неделю добавляется из формы
    client.post(f"/settings/payroll/{uid}/lines", data={"kind": "salary", "salary_period": "week", "rate": "6000"})
    assert "₴ в неделю" in client.get("/settings/payroll?role=mechanic").text

    # Разовая оплата вручную: 2 дня × 600 ₴
    r = client.post(f"/payroll/weeks/{MON}/adjust", data={"user_id": str(uid), "kind": "day", "amount": "600", "qty": "2",
                                                         "note": "Вышел в субботу"}, follow_redirects=False)
    assert r.status_code == 303
    client.post(f"/payroll/weeks/{MON}/adjust", data={"user_id": str(uid), "kind": "month", "amount": "20000",
                                                     "note": "Оклад за май — договорились"})
    with SessionLocal() as db:
        rows = {a.amount: a for a in _sal(db, db.get(User, uid), MON, MON + timedelta(days=6))}
        assert Decimal("1200.00") in rows and "оплата за день" in rows[Decimal("1200.00")].note
        assert Decimal("20000.00") in rows and "оплата за месяц" in rows[Decimal("20000.00")].note

    # Не админ — «Как платим» не меняет, вручную не начисляет
    _as(client, "buh")
    assert client.post(f"/settings/payroll/{uid}/mode", data={"pay_mode": ""}).status_code == 403
    assert client.post(f"/payroll/weeks/{MON}/adjust", data={"user_id": str(uid), "kind": "day", "amount": "1",
                                                            "note": "x"}).status_code == 403
