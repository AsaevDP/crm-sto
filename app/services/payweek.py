"""Недельная зарплата (11.11.2026).

Неделя — с понедельника по воскресенье. Работа попадает в неделю по дню «выполнено» (слесарь отметил),
начисление появляется, когда наряд закрыт (оплачен). Выполненные работы по незакрытым нарядам видны отдельно
как «ждут закрытия наряда» — с прикидкой суммы, чтобы бухгалтер понимал, что ещё придёт.

Путь недели: идёт → проверена бухгалтером (payroll.check) → утверждена (payroll.edit — админ или кому он дал) →
выдача в понедельник (payroll.pay): по каждому сотруднику отметка «выдано», способ и карта/счёт.
Исправлять начисления, добавлять премии и штрафы — только payroll.edit. Всё пишется в журнал (audit_log).
"""
from datetime import date, datetime, timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import now
from ..models import PayrollAccrual, PayrollPayout, PayWeek, PayWeekPerson, User, WoWork, WorkOrder
from . import payroll as psvc

D0 = Decimal(0)
COLS = {"works": "Работы", "parts": "Запчасти", "addon": "Доплаты", "salary": "Оклад", "other": "Премии и прочее",
        "deduction": "Удержания"}


def monday(d: date) -> date:
    return d - timedelta(days=d.weekday())


def pay_day(start: date) -> date:
    """День выплаты — понедельник следующей недели."""
    return start + timedelta(days=7)


def get_week(db: Session, branch_id, start: date, create: bool = False) -> PayWeek | None:
    w = db.scalar(select(PayWeek).where(PayWeek.branch_id == branch_id, PayWeek.week_start == start))
    if w is None and create:
        w = PayWeek(branch_id=branch_id, week_start=start, status="open")
        db.add(w)
        db.flush()
    return w


def _pending(db: Session, users, start: date, end: date) -> dict:
    """Выполненные за неделю работы, по которым ещё нет начисления (наряд не закрыт): {uid: [(work, wo, сумма)]}."""
    from .attendance import day_bounds
    t1, t2 = day_bounds(start)[0], day_bounds(end)[0] + timedelta(days=1)
    ids = [u.id for u in users]
    accrued = set(db.scalars(select(PayrollAccrual.wo_work_id).where(PayrollAccrual.wo_work_id.is_not(None),
                                                                     PayrollAccrual.kind != "addon",
                                                                     PayrollAccrual.status != "cancelled")))
    out = {}
    by_id = {u.id: u for u in users}
    for w in db.scalars(select(WoWork).where(WoWork.status == "done", WoWork.done_at >= t1, WoWork.done_at < t2)):
        wo = db.get(WorkOrder, w.work_order_id)
        uid = w.mechanic_id or (wo.mechanic_id if wo else None)
        if uid not in ids or w.id in accrued or not wo or wo.status == "cancel":
            continue
        u = by_id[uid]
        line = psvc._best(psvc.active_lines(db, u), {"works"}, None, set())
        est = D0
        if line:
            base = Decimal(w.price or 0)
            est = psvc.money(base * line.rate / 100) if line.kind == "percent" else psvc.money(line.rate * Decimal(w.qty or 1))
        out.setdefault(uid, []).append((w, wo, est))
    return out


def week_data(db: Session, branch_id, start: date, users) -> dict:
    """Ведомость недели: по каждому сотруднику колонки, начислено, выдано, к выдаче, наряды, ожидание."""
    end = start + timedelta(days=6)
    week = get_week(db, branch_id, start)
    ids = [u.id for u in users]
    rows = {uid: {**{k: D0 for k in COLS}, "accrued": D0, "paid": D0, "due": D0, "items": [], "payouts": [],
                  "orders": set(), "pending": [], "pending_sum": D0} for uid in ids}
    for a in psvc.accruals(db, ids, start, end):
        r = rows[a.user_id]
        col = psvc.column_of(a)
        r[col if col in COLS else "other"] += a.amount
        r["accrued"] += a.amount
        r["items"].append(a)
        if a.work_order_id and a.kind != "addon":
            r["orders"].add(a.work_order_id)
    pays = db.scalars(select(PayrollPayout).where(PayrollPayout.user_id.in_(ids), PayrollPayout.week_id == week.id)
                      .order_by(PayrollPayout.created_at)).all() if (ids and week) else []
    for p in pays:
        rows[p.user_id]["paid"] += p.amount
        rows[p.user_id]["payouts"].append(p)
    for uid, lst in _pending(db, users, start, end).items():
        rows[uid]["pending"] = lst
        rows[uid]["pending_sum"] = sum((x[2] for x in lst), D0)
    persons = _persons(db, week)
    for uid, r in rows.items():
        r["due"] = r["accrued"] - r["paid"]
        r["items"].sort(key=lambda a: (a.on_date, a.created_at))
        r["pst"] = person_status(week, persons, uid)
        r["prow"] = persons.get(uid)
        r["active"] = bool(r["accrued"] or r["paid"] or r["pending"])
        r["state"] = ("paid" if r["accrued"] > 0 and r["due"] <= 0 else r["pst"]) if r["active"] else "none"
        _group_by_order(r)
    tot = {k: sum((r[k] for r in rows.values()), D0) for k in (*COLS, "accrued", "paid", "due", "pending_sum")}
    tot["unpaid_people"] = sum(1 for r in rows.values() if r["due"] > 0)
    act = [r for r in rows.values() if r["accrued"] > 0 or r["paid"]]
    tot["people"] = len(act)
    tot["n_checked"] = sum(1 for r in act if r["pst"] in ("checked", "approved") or r["state"] == "paid")
    tot["n_approved"] = sum(1 for r in act if r["pst"] == "approved" or r["state"] == "paid")
    tot["n_paid"] = sum(1 for r in act if r["state"] == "paid")
    tot["tool_charges"] = -sum((a.amount for r in rows.values() for a in r["items"] if a.tool_line_id), D0)
    return {"week": week, "start": start, "end": end, "rows": rows, "tot": tot, "pay_day": pay_day(start)}


def _group_by_order(r: dict):
    """Сначала список нарядов (сумма по каждому), внутри — работы и запчасти. Оклад, премии, удержания — отдельно."""
    by = {}
    for a in r["items"]:
        if not a.work_order_id or a.kind == "addon":
            continue
        g = by.setdefault(a.work_order_id, {"lines": [], "pending": [], "sum": D0, "est": D0, "day": a.on_date})
        g["lines"].append(a)
        g["sum"] += a.amount
        g["day"] = min(g["day"], a.on_date)
    for w, wo, est in r["pending"]:
        day = w.done_at.astimezone().date() if w.done_at else date.today()
        g = by.setdefault(wo.id, {"lines": [], "pending": [], "sum": D0, "est": D0, "day": day})
        g["pending"].append((w, est))
        g["est"] += est
        g["day"] = min(g["day"], day)
    r["groups"] = sorted(by.items(), key=lambda kv: kv[1]["day"])
    r["extra"] = [a for a in r["items"] if not a.work_order_id and a.kind != "addon"]
    # Доплаты (03.12.2026): по каждой строке доплаты — сумма и список, отдельно от нарядов сотрудника
    ad = {}
    for a in r["items"]:
        if a.kind == "addon":
            g = ad.setdefault(a.pay_bonus_id, {"lines": [], "sum": D0})
            g["lines"].append(a)
            g["sum"] += a.amount
    r["addons"] = list(ad.items())


# ---------- По каждому сотруднику отдельно (11.11.2026) ----------
def _persons(db: Session, week) -> dict:
    if not week:
        return {}
    return {p.user_id: p for p in db.scalars(select(PayWeekPerson).where(PayWeekPerson.week_id == week.id))}


def person_status(week, persons: dict, uid) -> str:
    """Статус сотрудника в неделе. Старые недели (утверждали целиком) — берём статус недели."""
    p = persons.get(uid)
    if p:
        return p.status
    st = week.status if week else "open"
    return "approved" if st in ("approved", "paid") else ("checked" if st == "checked" else "open")


def set_person(db: Session, week: PayWeek, uid, status: str, actor: User) -> PayWeekPerson:
    persons = _persons(db, week)
    p = persons.get(uid)
    if p is None:
        p = PayWeekPerson(week_id=week.id, user_id=uid, status=person_status(week, persons, uid))
        db.add(p)
    p.status = status
    if status == "checked":
        p.checked_by, p.checked_at = actor.id, now()
    elif status == "approved":
        p.approved_by, p.approved_at = actor.id, now()
    elif status == "open":
        p.checked_by = p.checked_at = p.approved_by = p.approved_at = None
    db.flush()
    return p


def history(db: Session, branch_id, users, before: date, n: int = 8) -> list[dict]:
    """Прошлые недели: начислено / выдано / статус — для списка внизу и «долга прошлых недель»."""
    out = []
    for k in range(1, n + 1):
        s = before - timedelta(days=7 * k)
        d = week_data(db, branch_id, s, users)
        out.append({"start": s, "end": d["end"], "week": d["week"], "accrued": d["tot"]["accrued"], "paid": d["tot"]["paid"],
                    "due": d["tot"]["due"]})
    return out


def set_status(db: Session, week: PayWeek, status: str, user: User):
    week.status = status
    if status == "checked":
        week.checked_by, week.checked_at = user.id, now()
    elif status == "approved":
        week.approved_by, week.approved_at = user.id, now()
    elif status == "open":
        week.checked_by = week.checked_at = week.approved_by = week.approved_at = None


def pay(db: Session, week: PayWeek, user: User, amount: Decimal, method: str, account: str, note: str = "") -> PayrollPayout:
    end = week.week_start + timedelta(days=6)
    p = PayrollPayout(user_id=user.id, period_from=week.week_start, period_to=end, amount=psvc.money(amount),
                      paid_on=date.today(), method=method, account=(account or "")[:80], note=note[:300], week_id=week.id)
    db.add(p)
    db.flush()
    return p


def refresh_paid(db: Session, week: PayWeek, users):
    """Статус недели — сводка по людям: все проверены → «проверена», все утверждены → «утверждена»,
    всем выдано → «выплачена». Сначала закрепляем статус каждого (старые недели утверждали целиком)."""
    persons = _persons(db, week)
    d = week_data(db, week.branch_id, week.week_start, users)
    for uid, r in d["rows"].items():
        if (r["accrued"] > 0 or r["paid"]) and uid not in persons:
            db.add(PayWeekPerson(week_id=week.id, user_id=uid, status=r["pst"]))
    db.flush()
    t = d["tot"]
    if not t["people"]:
        return
    if t["n_paid"] == t["people"]:
        week.status = "paid"
    elif t["n_approved"] == t["people"]:
        week.status = "approved"
    elif t["n_checked"] == t["people"]:
        week.status = "checked"
    else:
        week.status = "open"


sync_week = refresh_paid


def days_present(db: Session, branch_id, user_id, start: date, end: date) -> int:
    """Сколько дней сотрудник был на месте (по табелю) с start по end."""
    from .attendance import compute_days, day_bounds, events_between
    t1, t2 = day_bounds(start)[0], day_bounds(end)[0] + timedelta(days=1)
    days = compute_days(events_between(db, branch_id, t1, t2, user_id=user_id))
    return sum(1 for d in days if start <= d <= end)


MONTHS_GEN = ["января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября", "октября",
              "ноября", "декабря"]


def _days_off(db: Session, branch_id) -> set:
    from . import settings as st
    return set(st.get(db, branch_id, "schedule").get("days_off", [5, 6]))


def _employed(u: User, d: date) -> bool:
    return u.hired_date <= d and (u.dismissed_on is None or d <= u.dismissed_on)


def _month_work_days(y: int, m: int, off: set) -> int:
    import calendar
    n = calendar.monthrange(y, m)[1]
    return sum(1 for k in range(1, n + 1) if date(y, m, k).weekday() not in off) or 1


def _has(db: Session, uid, line_id, d1: date, d2: date) -> bool:
    return bool(db.scalar(select(PayrollAccrual.id).where(
        PayrollAccrual.user_id == uid, PayrollAccrual.kind == "salary", PayrollAccrual.scheme_line_id == line_id,
        PayrollAccrual.on_date >= d1, PayrollAccrual.on_date <= d2, PayrollAccrual.status != "cancelled")))


def accrue_week_salary(db: Session, branch_id, start: date, users, skip_closed: bool = False) -> Decimal:
    """Оклад за неделю. Повторно за ту же неделю не начисляет.
    - «в день»: ставка × дни по табелю;
    - «в неделю» (03.12.2026): ставка целиком; приняли / уволили посреди недели — доля рабочих дней;
    - «в месяц» (03.12.2026): частями по неделям — ставка × рабочих дней этой недели ÷ рабочих дней месяца
      (неделя на стыке месяцев — две строки, каждая по своему месяцу).
    Учитывается «Как платим» (только процент — оклад не начисляется).
    skip_closed — для ночного начисления: кому неделю уже утвердили или выдали — не трогаем."""
    end = start + timedelta(days=6)
    off = _days_off(db, branch_id)
    week = get_week(db, branch_id, start)
    persons = _persons(db, week)
    total = D0
    for u in users:
        if skip_closed and week and (person_status(week, persons, u.id) == "approved" or db.scalar(
                select(PayrollPayout.id).where(PayrollPayout.week_id == week.id, PayrollPayout.user_id == u.id))):
            continue
        for l in psvc.active_lines(db, u):
            if l.kind != "salary" or not l.id or (l.rate or 0) <= 0:
                continue
            days = [start + timedelta(days=k) for k in range(7)]
            work = [d for d in days if d.weekday() not in off]
            mine = [d for d in work if _employed(u, d)]
            if l.salary_period == "day":
                if _has(db, u.id, l.id, start, end):
                    continue
                n = days_present(db, branch_id, u.id, start, end)
                if n <= 0:
                    continue
                amount = psvc.money(l.rate * n)
                db.add(PayrollAccrual(user_id=u.id, scheme_line_id=l.id, base_amount=Decimal(n), rate=l.rate, amount=amount,
                                      on_date=end, kind="salary", note=f"Оклад за неделю {start:%d.%m}–{end:%d.%m}: {n} дн."))
                total += amount
            elif l.salary_period == "week":
                if _has(db, u.id, l.id, start, end) or not mine:
                    continue
                part = len(mine) == len(work)
                amount = psvc.money(l.rate if part else l.rate * len(mine) / (len(work) or 1))
                note = f"Оклад в неделю {start:%d.%m}–{end:%d.%m}" + ("" if part else f": {len(mine)} из {len(work)} раб. дн.")
                db.add(PayrollAccrual(user_id=u.id, scheme_line_id=l.id, base_amount=Decimal(len(mine)), rate=l.rate,
                                      amount=amount, on_date=min(end, max(mine)), kind="salary", note=note))
                total += amount
            elif l.salary_period == "month":
                by_month = {}
                for d in days:
                    by_month.setdefault((d.year, d.month), []).append(d)
                for (y, m), ds in by_month.items():
                    if _has(db, u.id, l.id, ds[0], ds[-1]):
                        continue
                    n = sum(1 for d in ds if d in mine)
                    if n <= 0:
                        continue
                    wd = _month_work_days(y, m, off)
                    amount = psvc.money(l.rate * n / wd)
                    db.add(PayrollAccrual(user_id=u.id, scheme_line_id=l.id, base_amount=Decimal(n), rate=l.rate,
                                          amount=amount, on_date=ds[-1], kind="salary",
                                          note=f"Оклад в месяц, часть {MONTHS_GEN[m - 1]}: {n} из {wd} раб. дн."))
                    total += amount
        from . import pay_bonus as bsvc   # 06.12.2026: твёрдые доплаты (надбавка старшего) — в ту же неделю
        total += bsvc.accrue_fixed(db, u, start, off)
    return total


def accrue_finished_weeks(db: Session, branch_id) -> Decimal:
    """Ночью: оклад за прошлую неделю начисляется сам (кому ещё не утвердили / не выдали)."""
    from ..db import current_branch_id
    from .staff import staff_for_period
    start = monday(date.today()) - timedelta(days=7)
    token = current_branch_id.set(branch_id)   # ночью нет вошедшего — СТО для новых строк и журнала
    try:
        out = accrue_week_salary(db, branch_id, start, staff_for_period(db, branch_id, start), skip_closed=True)
        db.flush()
        return out
    finally:
        current_branch_id.reset(token)
