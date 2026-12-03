"""Две кассы и сдача кассы (28.11.2026, брат).

Касса СТО — оплаты нарядов и мойки (Payment, в т. ч. возвраты клиенту с минусом); кассир — менеджер (cash.sto).
Касса разбора — продажи разбора (UsedSale «продано»): б/у — выручка разбора, новые запчасти с сайта (site_new_id) —
выручка СТО («Запчасти на сторону»), но деньги физически здесь; кассир — кладовщик разбора, главный кладовщик (cash.razbor).

Смена = от прошлой сдачи кассы до «Сдать кассу». Кассир вписывает факт: наличные (пересчитал) и терминал (чек закрытия
смены), сколько оставил на размен (с этого начнётся следующая смена). Безнал (перевод, наложка) — справочно, сверяет
бухгалтер по выписке. Принимает бухгалтер / директор / зам (cash.accept), не сам кассир. Недостача → директор / зам
(cash.decide): «Списать на СТО» или «Удержать с кассира» (PayrollAccrual). Излишек — только записывается.
Кружки: кассиру 🔴 «сдайте кассу» (через час после конца рабочего дня, если в смене были деньги), принимающему 🔴,
директору 🔴 «недостача».
"""
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import now
from ..models import CashHandover, Payment, PayrollAccrual, StockItem, User, WorkOrder
from ..models.razbor import UsedSale
from . import notify

D0 = Decimal(0)
DESKS = {"sto": "Касса СТО", "razbor": "Касса разбора"}
DESK_PERM = {"sto": "cash.sto", "razbor": "cash.razbor"}
DIRECTIONS = {"sto": "СТО", "razbor": "Разбор"}
LOCAL = datetime.now().astimezone().tzinfo


def direction_of(user: User) -> str:
    """Направление сотрудника: в карточке; пусто — кладовщик разбора → разбор, остальные → СТО."""
    d = (user.direction or "").strip()
    if d in DIRECTIONS:
        return d
    return "razbor" if user.role and user.role.code == "content" else "sto"


def _utc(dt):
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def last(db: Session, bid, desk: str) -> CashHandover | None:
    return db.scalar(select(CashHandover).where(CashHandover.branch_id == bid, CashHandover.desk == desk)
                     .order_by(CashHandover.closed_at.desc()).limit(1))


def start_of(db: Session, bid, desk: str) -> tuple[datetime, Decimal]:
    """Начало текущей смены и размен. Первой сдачи ещё не было — с начала сегодняшнего дня (историю не тащим)."""
    h = last(db, bid, desk)
    if h:
        return _utc(h.closed_at), Decimal(h.float_left or 0)
    from . import settings as st
    cfg = st.get(db, bid, "cash")
    key = f"start_{desk}"
    if not cfg.get(key):
        d0 = datetime.combine(date.today(), time(0), tzinfo=LOCAL).astimezone(timezone.utc)
        st.put(db, bid, "cash", {key: d0.isoformat()})
        return d0, D0
    return datetime.fromisoformat(cfg[key]), D0


def entries(db: Session, bid, desk: str, a: datetime, b: datetime | None = None) -> list[dict]:
    """Деньги кассы за [a, b): что, когда, способ, сумма. side — чья выручка (sto / razbor)."""
    out = []
    if desk == "sto":
        q = select(Payment).where(Payment.branch_id == bid, Payment.created_at >= a)
        if b:
            q = q.where(Payment.created_at < b)
        pays = db.scalars(q.order_by(Payment.created_at)).all()
        wos = {w.id: w for w in db.scalars(select(WorkOrder).where(WorkOrder.id.in_({p.work_order_id for p in pays})))} if pays else {}
        for p in pays:
            w = wos.get(p.work_order_id)
            out.append({"at": p.created_at, "what": ("Возврат клиенту · " if p.amount < 0 else "Оплата наряда · ") + (w.number if w else ""),
                        "url": f"/orders/{p.work_order_id}", "method": p.method, "amount": Decimal(p.amount), "side": "sto",
                        "by": p.created_by})
    else:
        q = select(UsedSale).where(UsedSale.branch_id == bid, UsedSale.status == "sold", UsedSale.sold_at >= a)
        if b:
            q = q.where(UsedSale.sold_at < b)
        sales = db.scalars(q.order_by(UsedSale.sold_at)).all()
        items = {i.id: i for i in db.scalars(select(StockItem).where(StockItem.id.in_({s.stock_item_id for s in sales})))} if sales else {}
        from ..models import PartCatalog
        cats = {c.id: c for c in db.scalars(select(PartCatalog).where(PartCatalog.id.in_({i.catalog_id for i in items.values()})))} if items else {}
        for s in sales:
            i = items.get(s.stock_item_id)
            c = cats.get(i.catalog_id) if i else None
            new = bool(s.site_new_id) or bool(c and c.kind != "used")
            out.append({"at": s.sold_at, "what": ("Новая запчасть (СТО) · " if new else "Б/у · ") + ((i.code + " ") if i and i.code else "")
                        + (c.name if c else ""), "url": f"/razbor/parts/{s.stock_item_id}" if not new else f"/stock/items/{s.stock_item_id}",
                        "method": s.pay_method or "cash", "amount": Decimal(s.price or 0), "side": "sto" if new else "razbor",
                        "by": s.created_by})
    return out


def sums(rows: list[dict]) -> dict:
    out = {"cash": D0, "terminal": D0, "card": D0, "total": D0, "side_sto": D0}
    for r in rows:
        m = r["method"] if r["method"] in ("cash", "terminal", "card") else "card"
        out[m] += r["amount"]
        out["total"] += r["amount"]
        if r["side"] == "sto":
            out["side_sto"] += r["amount"]
    return out


def current(db: Session, bid, desk: str) -> dict:
    a, opening = start_of(db, bid, desk)
    rows = entries(db, bid, desk, a)
    s = sums(rows)
    # 03.12.2026: расходы СТО наличными из этой кассы — в кассе должно быть на столько меньше
    from . import expenses as esvc
    spent = esvc.desk_spent(db, bid, desk, a)
    out_cash = sum((Decimal(e.amount) for e in spent), D0)
    return {"desk": desk, "start": a, "opening": opening, "rows": rows, "sums": s, "spent": spent, "out_cash": out_cash,
            "exp_cash": opening + s["cash"] - out_cash}


def _day_end(db: Session, bid) -> int:
    from . import lateness
    return int(lateness.params(db, bid)["end_h"])


def overdue(db: Session, bid, desk: str, cur: dict | None = None) -> bool:
    """«Сдайте кассу»: в смене были деньги, и день смены закончился (через час после конца рабочего дня)."""
    cur = cur or current(db, bid, desk)
    if not cur["rows"]:
        return False
    # (расходы из кассы сами по себе «сдайте кассу» не зажигают — только деньги, которые пришли)
    first = min(_utc(r["at"]) for r in cur["rows"]).astimezone(LOCAL)
    deadline = datetime.combine(first.date(), time(_day_end(db, bid)), tzinfo=LOCAL) + timedelta(hours=1)
    return datetime.now(LOCAL) >= deadline


def cashiers(db: Session, bid, desk: str) -> list:
    from ..permissions import effective_permissions
    return [u.id for u in db.scalars(select(User).where(User.branch_id == bid, User.active.is_(True)))
            if u.role and u.role.code != "admin" and DESK_PERM[desk] in effective_permissions(db, u)]


def _who(db: Session, bid, perm: str) -> list:
    from ..permissions import effective_permissions
    return [u.id for u in db.scalars(select(User).where(User.branch_id == bid, User.active.is_(True)))
            if perm in effective_permissions(db, u)]


def money(x) -> Decimal:
    try:
        return Decimal(str(x or "0").replace(",", ".").replace(" ", "")).quantize(Decimal("0.01"))
    except Exception:
        return Decimal("-1")


def hand_over(db: Session, bid, desk: str, user: User, fact_cash, fact_terminal, float_left, reason: str = "") -> tuple[str, CashHandover | None]:
    """«Сдать кассу». Ошибка или ''."""
    fc, ft, fl = money(fact_cash), money(fact_terminal), money(float_left)
    if min(fc, ft, fl) < 0:
        return "Суммы не могут быть меньше нуля", None
    if fl > fc:
        return "На размен нельзя оставить больше, чем наличных в кассе", None
    cur = current(db, bid, desk)
    s = cur["sums"]
    h = CashHandover(desk=desk, opened_at=cur["start"], closed_at=now(), opening=cur["opening"], in_cash=s["cash"],
                     in_terminal=s["terminal"], in_card=s["card"], side_sto=s["side_sto"] if desk == "razbor" else D0,
                     fact_cash=fc, fact_terminal=ft, float_left=fl, reason=reason.strip()[:500],
                     out_cash=cur["out_cash"])
    if h.diff != 0 and not h.reason:
        return (f"Разница {h.diff:+.2f} ₴ — напишите причину (пересчитайте ещё раз; если так и есть — что случилось)"), None
    db.add(h)
    db.flush()
    t = f"{DESKS[desk]}: сдал {user.short_name}"
    d = f"Наличные {fc:.2f} ₴, терминал {ft:.2f} ₴" + (f" · разница {h.diff:+.2f} ₴" if h.diff else "")
    notify.send(db, _who(db, bid, "cash.accept"), "cash_hand", t, d, f"/cash?v=accept#h-{h.id}", skip=user.id)
    return "", h


def accept(db: Session, h: CashHandover, user: User) -> str:
    if h.status != "handed":
        return "Касса уже принята"
    if h.created_by == user.id:
        return "Принять свою кассу нельзя — примет бухгалтер, директор или зам"
    h.status, h.accepted_by, h.accepted_at = "accepted", user.id, now()
    if h.diff < 0:
        h.short_state = "pending"
        notify.send(db, _who(db, h.branch_id, "cash.decide"), "cash_short",
                    f"Недостача в кассе: {abs(h.diff):.2f} ₴", f"{DESKS[h.desk]} · сдал {_name(db, h.created_by)}",
                    f"/cash?v=short#h-{h.id}", skip=user.id)
    notify.send(db, [h.created_by], "cash_ok", f"{DESKS[h.desk]}: кассу принял {user.short_name}",
                (f"Разница {h.diff:+.2f} ₴" if h.diff else "Без разницы"), f"/cash?v=history#h-{h.id}", skip=user.id)
    return ""


def decide_short(db: Session, h: CashHandover, user: User, charge: bool) -> str:
    if h.short_state != "pending":
        return "Уже решено"
    if h.created_by == user.id:
        return "Решать о своей недостаче нельзя"
    amt = abs(h.diff).quantize(Decimal("0.01"))
    h.short_state, h.short_by, h.short_at = ("charge" if charge else "ok"), user.id, now()
    if charge:
        a = PayrollAccrual(user_id=h.created_by, base_amount=amt, rate=0, amount=-amt, on_date=date.today(),
                           kind="deduction", note=f"Недостача в кассе ({DESKS[h.desk]}) {h.closed_at.astimezone(LOCAL):%d.%m}")
        db.add(a)
        db.flush()
        h.charge_user_id, h.charge, h.accrual_id = h.created_by, amt, a.id
    notify.send(db, [h.created_by], "cash_short_dec",
                f"Недостача {amt:.2f} ₴: " + ("удержано из зарплаты" if charge else "списана, без удержания"),
                f"Решил {user.short_name}", "/cash?v=history", skip=user.id)
    return ""


def _name(db: Session, uid) -> str:
    u = db.get(User, uid) if uid else None
    return u.short_name if u else "—"


def handovers(db: Session, bid, view: str = "history", desk: str = "") -> list[CashHandover]:
    q = select(CashHandover).where(CashHandover.branch_id == bid)
    if desk:
        q = q.where(CashHandover.desk == desk)
    if view == "accept":
        q = q.where(CashHandover.status == "handed")
    elif view == "short":
        q = q.where(CashHandover.short_state == "pending")
    return db.scalars(q.order_by(CashHandover.closed_at.desc()).limit(200)).all()


def counts(db: Session, bid) -> dict:
    hs = db.scalars(select(CashHandover).where(CashHandover.branch_id == bid,
                                               (CashHandover.status == "handed") | (CashHandover.short_state == "pending"))).all()
    return {"accept": sum(1 for h in hs if h.status == "handed"), "short": sum(1 for h in hs if h.short_state == "pending")}


def period_split(db: Session, bid, a: datetime, b: datetime) -> dict:
    """Деньги за период по кассам и по направлениям (для «Денег» и «Кабинета»)."""
    out = {}
    for desk in DESKS:
        rows = entries(db, bid, desk, a, b)
        out[desk] = sums(rows)
        out[desk]["rows"] = rows
    out["all"] = {k: out["sto"][k] + out["razbor"][k] for k in ("cash", "terminal", "card", "total")}
    # выручка по направлениям: новые запчасти из кассы разбора — СТО
    out["dir_sto"] = out["sto"]["total"] + out["razbor"]["side_sto"]
    out["dir_razbor"] = out["razbor"]["total"] - out["razbor"]["side_sto"]
    return out
