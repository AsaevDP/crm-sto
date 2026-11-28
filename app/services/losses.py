"""«Списания и недостачи» (28.11.2026, брат).

Раньше кладовщик сам списывал деталь («разбилась») и сам уменьшал остаток инвентаризацией — руководство об этом не
узнавало. Теперь кладовщик только ПРОСИТ:
- «Попросить списать» (деталь разбора): сколько, причина, фото по желанию — kind="writeoff";
- «Инвентаризация»: на полке МЕНЬШЕ, чем в CRM — недостача, kind="shortage". Больше («нашлась») — проходит сразу,
  руководству только сообщение «для сведения».
Пока просьба ждёт — количество отложено (движение reserve с loss_id): продать, отложить покупателю, взять в наряд нельзя.
Решают директор, зам, админ (право stock.loss) на экране «Списания и недостачи» (`/stock/losses`):
- «Утвердить» — резерв снят, остаток уменьшен (writeoff / adjust); можно сразу «удержать с сотрудника» — строка
  удержания в его зарплате (PayrollAccrual, kind="deduction");
- «Отказать» с причиной — резерв снят, деталь снова свободна, кладовщику ответ.
Кружки: руководству 🔴 «утвердить списание», кладовщику 🟣 «ждёт директора», 🔴 «отказано — посмотреть причину».
"""
from datetime import date
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..db import now
from ..models import PartCatalog, PayrollAccrual, StockItem, StockLoss, StockMovement, User
from . import notify
from . import stock as ssvc

KINDS = {"writeoff": "Списание", "shortage": "Недостача"}
STATUS = {"pending": "Ждёт решения", "approved": "Утверждено", "declined": "Отказано"}


def deciders(db: Session, branch_id) -> list:
    """Кто решает: у кого право stock.loss (директор, зам; админ — всё)."""
    from ..permissions import effective_permissions
    return [u.id for u in db.scalars(select(User).where(User.branch_id == branch_id, User.active.is_(True)))
            if "stock.loss" in effective_permissions(db, u)]


def is_used(db: Session, item: StockItem) -> bool:
    c = db.get(PartCatalog, item.catalog_id)
    return bool(c and c.kind == "used")


def name_of(db: Session, item: StockItem) -> str:
    c = db.get(PartCatalog, item.catalog_id)
    return ((item.code + " · ") if item.code else "") + (c.name if c else "деталь")


def item_url(db: Session, item: StockItem) -> str:
    return f"/razbor/parts/{item.id}" if is_used(db, item) else f"/stock/items/{item.id}"


def pending_for(db: Session, item_id) -> list[StockLoss]:
    return db.scalars(select(StockLoss).where(StockLoss.stock_item_id == item_id, StockLoss.status == "pending")
                      .order_by(StockLoss.created_at)).all()


def last_declined(db: Session, item_id) -> StockLoss | None:
    return db.scalar(select(StockLoss).where(StockLoss.stock_item_id == item_id, StockLoss.status == "declined",
                                             StockLoss.seen_at.is_(None))
                     .order_by(StockLoss.decided_at.desc()).limit(1))


def _create(db: Session, item: StockItem, kind: str, qty: Decimal, reason: str, user, photo: str = "") -> StockLoss:
    loss = StockLoss(stock_item_id=item.id, kind=kind, qty=qty, reason=reason.strip()[:1000], photo=photo,
                     unit_cost=item.cost or 0, unit_price=(item.sale_price or 0) if is_used(db, item) else 0)
    db.add(loss)
    db.flush()
    db.add(StockMovement(type="reserve", stock_item_id=item.id, qty=qty, loss_id=loss.id,
                         comment=f"{KINDS[kind]}: ждёт решения директора — {reason.strip()[:200]}"))
    who = user.short_name if user else "кладовщик"
    notify.send(db, deciders(db, item.branch_id), "loss_ask",
                f"{KINDS[kind]}: {name_of(db, item)} — {qty.normalize():f} шт",
                f"{who}: {reason.strip()[:200]}", f"/stock/losses?v=wait#loss-{loss.id}",
                skip=user.id if user else None)
    return loss


def request_writeoff(db: Session, item: StockItem, qty, reason: str, user, photo: str = "") -> str:
    """«Попросить списать» (разбилась, не годится). Ошибка или ''."""
    from . import razbor_price
    if razbor_price.blocked(item):
        return razbor_price.block_error(item)
    qty = Decimal(qty or 1)
    if qty <= 0:
        return "Сколько списать?"
    if not reason.strip():
        return "Напишите причину списания"
    b = ssvc.balances(db, item.branch_id, [item.id])[item.id]
    if b["free"] < qty:
        return "Столько свободных нет — снимите резерв или проверьте остаток"
    _create(db, item, "writeoff", qty, reason, user, photo)
    return ""


def inventory(db: Session, item: StockItem, fact: Decimal, reason: str, user) -> tuple[str, str]:
    """Инвентаризация. Больше — сразу (+, руководству «для сведения»); меньше — просьба (недостача).
    Возвращает (ошибка, что сделано)."""
    if not reason.strip():
        return "Укажите причину корректировки", ""
    b = ssvc.balances(db, item.branch_id, [item.id])[item.id]
    if fact < 0:
        return "Остаток по факту не может быть меньше нуля", ""
    pend = sum((x.qty for x in pending_for(db, item.id)), Decimal(0))   # уже ждёт решения — с полки «ушло»
    if fact < b["reserved"] - pend:   # иначе «свободно» уходит в минус — резерв под наряды висит на пустом месте
        return (f"На полке меньше, чем в резерве под наряды ({(b['reserved'] - pend).normalize():f} шт). "
                "Сначала снимите резерв в нарядах (убрать позицию или отменить наряд)"), ""
    diff = fact - (b["on_hand"] - pend)
    if diff == 0:
        return "", "Совпадает — исправлять нечего"
    if diff > 0:
        ssvc.move(db, "adjust", item, diff, comment=f"Инвентаризация: {reason.strip()}")
        who = user.short_name if user else "кладовщик"
        notify.send(db, deciders(db, item.branch_id), "loss_found", f"Нашлось при инвентаризации: {name_of(db, item)}",
                    f"+{diff.normalize():f} шт · {who}: {reason.strip()[:200]}", item_url(db, item),
                    skip=user.id if user else None)
        return "", f"Остаток исправлен на +{diff.normalize():f}"
    _create(db, item, "shortage", -diff, reason, user)
    return "", f"Недостача {(-diff).normalize():f} шт — отправлено директору, остаток изменится после решения"


def _unreserve(db: Session, loss: StockLoss):
    left = sum((m.qty if m.type == "reserve" else -m.qty) for m in db.scalars(
        select(StockMovement).where(StockMovement.loss_id == loss.id, StockMovement.type.in_(("reserve", "unreserve")))))
    if left > 0:
        db.add(StockMovement(type="unreserve", stock_item_id=loss.stock_item_id, qty=left, loss_id=loss.id,
                             comment=f"{KINDS[loss.kind]}: решение принято"))


def approve(db: Session, loss: StockLoss, user, charge_user: User | None = None, charge: Decimal | None = None) -> str:
    if loss.status != "pending":
        return "Уже решено"
    item = db.get(StockItem, loss.stock_item_id)
    charge = Decimal(charge or 0).quantize(Decimal("0.01"))
    if charge_user is not None and charge <= 0:
        return "Впишите сумму удержания"
    if charge > 0 and charge_user is None:
        return "Выберите, с кого удержать"
    _unreserve(db, loss)
    db.flush()
    text = f"{KINDS[loss.kind]} утверждено ({user.short_name}): {loss.reason[:200]}"
    if loss.kind == "writeoff":
        db.add(StockMovement(type="writeoff", stock_item_id=item.id, qty=loss.qty, loss_id=loss.id, comment="Списано: " + text))
    else:
        db.add(StockMovement(type="adjust", stock_item_id=item.id, qty=-loss.qty, loss_id=loss.id,
                             comment="Инвентаризация: " + text))
    if charge_user is not None and charge > 0:
        a = PayrollAccrual(user_id=charge_user.id, base_amount=charge, rate=0, amount=-charge, on_date=date.today(),
                           kind="deduction",
                           note=f"{KINDS[loss.kind]}: {name_of(db, item)} — {loss.reason[:120]}"[:300])
        db.add(a)
        db.flush()
        loss.charge_user_id, loss.charge, loss.accrual_id = charge_user.id, charge, a.id
        notify.send(db, [charge_user.id], "loss_charge", f"Удержание {charge} ₴: {name_of(db, item)}",
                    f"{KINDS[loss.kind]} · решил {user.short_name}", "/payroll/my", skip=user.id)
    loss.status, loss.decided_by, loss.decided_at = "approved", user.id, now()
    notify.send(db, [loss.created_by], "loss_ok", f"{KINDS[loss.kind]} утверждено: {name_of(db, item)}",
                f"Решил {user.short_name}", f"/stock/losses?v=done#loss-{loss.id}", skip=user.id)
    return ""


def decline(db: Session, loss: StockLoss, user, answer: str) -> str:
    if loss.status != "pending":
        return "Уже решено"
    if not answer.strip():
        return "Напишите причину отказа — кладовщик её увидит"
    item = db.get(StockItem, loss.stock_item_id)
    _unreserve(db, loss)
    loss.status, loss.answer, loss.decided_by, loss.decided_at = "declined", answer.strip()[:1000], user.id, now()
    notify.send(db, [loss.created_by], "loss_no", f"Отказано: {KINDS[loss.kind].lower()} — {name_of(db, item)}",
                f"{user.short_name}: {answer.strip()[:200]}", f"/stock/losses?v=no#loss-{loss.id}", skip=user.id)
    return ""


def mark_seen(db: Session, loss: StockLoss):
    loss.seen_at = now()


# ---------- Экран и цифры ----------
def rows(db: Session, branch_id, view: str, mine_of=None) -> list[StockLoss]:
    q = select(StockLoss).where(StockLoss.branch_id == branch_id)
    if mine_of is not None:
        q = q.where(StockLoss.created_by == mine_of)
    if view == "wait":
        q = q.where(StockLoss.status == "pending").order_by(StockLoss.created_at)
    elif view == "done":
        q = q.where(StockLoss.status == "approved").order_by(StockLoss.decided_at.desc())
    elif view == "no":
        q = q.where(StockLoss.status == "declined").order_by(StockLoss.decided_at.desc())
    else:
        q = q.order_by(StockLoss.created_at.desc())
    return db.scalars(q.limit(300)).all()


def counts(db: Session, branch_id, mine_of=None) -> dict:
    base = select(StockLoss.status, func.count()).where(StockLoss.branch_id == branch_id)
    if mine_of is not None:
        base = base.where(StockLoss.created_by == mine_of)
    c = dict(db.execute(base.group_by(StockLoss.status)).all())
    unseen = select(func.count()).select_from(StockLoss).where(StockLoss.branch_id == branch_id,
                                                               StockLoss.status == "declined", StockLoss.seen_at.is_(None))
    if mine_of is not None:
        unseen = unseen.where(StockLoss.created_by == mine_of)
    return {"wait": c.get("pending", 0), "done": c.get("approved", 0), "no": c.get("declined", 0),
            "all": sum(c.values()), "unseen": db.scalar(unseen) or 0}


def period(db: Session, branch_id, start: date, end: date) -> dict:
    """Отчёт: утверждённые списания и недостачи за период (по дню решения)."""
    from datetime import datetime, time, timedelta, timezone
    tz = datetime.now().astimezone().tzinfo
    a = datetime.combine(start, time(0), tzinfo=tz).astimezone(timezone.utc)
    b = datetime.combine(end + timedelta(days=1), time(0), tzinfo=tz).astimezone(timezone.utc)
    items = db.scalars(select(StockLoss).where(StockLoss.branch_id == branch_id, StockLoss.status == "approved",
                                              StockLoss.decided_at >= a, StockLoss.decided_at < b)
                       .order_by(StockLoss.decided_at)).all()
    out = {"rows": items, "qty": Decimal(0), "cost": Decimal(0), "price": Decimal(0), "charged": Decimal(0)}
    for x in items:
        out["qty"] += x.qty or 0
        out["cost"] += (x.unit_cost or 0) * (x.qty or 0)
        out["price"] += (x.unit_price or 0) * (x.qty or 0)
        out["charged"] += x.charge or 0
    return out
