"""Расходы СТО (03.12.2026, брат): аренда, коммуналка, налоги, хозтовары — всё, что не закупка запчастей и не зарплата.

- «＋ Добавить расход»: дата, сумма, категория, на что, СТО или разбор, как платили; наличными — можно «из кассы»
  (тогда касса при сдаче ждёт на эту сумму меньше); фото чека по желанию.
- «Убрать» — с причиной; расход больше не идёт в прибыль и кассу, но виден в «Убранных» (можно «Вернуть»).
  Наличные из кассы, которую уже сдали, убрать нельзя — касса уже посчитана (поправьте новым расходом).
- «Повторить» — тот же расход сегодняшним числом (аренда, интернет каждый месяц).
- Прибыль «Кабинета»: строка «Расходы СТО» по направлению; архив «Бухгалтерия» — лист «Расходы».
Записывают и убирают: директор, зам, бухгалтер, админ (право expenses.manage).
"""
import secrets
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal, InvalidOperation

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import now
from ..models import CashHandover, Expense
from . import orders as osvc

D0 = Decimal(0)
CATEGORIES = {
    "rent": "Аренда",
    "utilities": "Коммунальные (свет, вода, газ, отопление)",
    "internet": "Связь и интернет",
    "taxes": "Налоги и сборы",
    "bank": "Банк, терминал, эквайринг",
    "household": "Хозтовары и расходники",
    "equipment": "Оборудование и инструмент",
    "repair": "Ремонт и обслуживание помещения",
    "ads": "Реклама",
    "transport": "Транспорт, доставка, топливо",
    "food": "Вода, кофе, питание",
    "office": "Канцелярия, программы, услуги",
    "other": "Другое",
}
METHODS = {"cash": "Наличные", "card": "Карта / терминал", "transfer": "Перевод со счёта"}
DIRECTIONS = {"sto": "СТО", "razbor": "Разбор"}
DESKS = {"": "не из кассы", "sto": "из кассы СТО", "razbor": "из кассы разбора"}
PHOTO_DIR = osvc.PHOTO_DIR / "expenses"
LOCAL = datetime.now().astimezone().tzinfo


def money(v) -> Decimal | None:
    try:
        return Decimal(str(v or "").replace(",", ".").replace(" ", "").replace(" ", "")).quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError):
        return None


def save_photo(data: bytes) -> str:
    ext = osvc._is_image(data)
    if not ext or len(data) > osvc.MAX_PHOTO_BYTES:
        return ""
    PHOTO_DIR.mkdir(parents=True, exist_ok=True)
    name = f"{secrets.token_hex(8)}.{ext}"
    (PHOTO_DIR / name).write_bytes(data)
    return f"expenses/{name}"


def _at(d: date) -> datetime:
    """Дата расхода → момент: сегодня — сейчас (чтобы попасть в текущую смену кассы), другой день — полдень."""
    if d == date.today():
        return now()
    return datetime.combine(d, time(12, 0), tzinfo=LOCAL).astimezone(timezone.utc)


def add(db: Session, *, spent_on: date, amount, category: str, title: str, direction: str, method: str,
        from_desk: str = "", note: str = "", photo: str = "") -> tuple[str, Expense | None]:
    """Новый расход. Ошибка (текст) или ''."""
    a = money(amount)
    if a is None or a <= 0:
        return "Впишите сумму больше нуля", None
    if spent_on > date.today():
        return "Дата расхода не может быть в будущем", None
    if category not in CATEGORIES:
        category = "other"
    if category == "other" and not (title or "").strip():
        return "«Другое» — напишите, на что потратили", None
    if method not in METHODS:
        method = "cash"
    if direction not in DIRECTIONS:
        direction = "sto"
    desk = from_desk if (method == "cash" and from_desk in DESKS) else ""
    if desk and spent_on != date.today():
        return "Из кассы — только сегодняшним числом (касса считается по сменам)", None
    if desk:
        from ..db import current_branch_id
        from . import cashbox
        have = cashbox.current(db, current_branch_id.get(), desk)["exp_cash"]
        if a > have:
            return (f"В кассе сейчас {have:,.2f} ₴ наличными — взять {a:,.2f} ₴ нельзя. "
                    "Выберите «не из кассы» или проверьте сумму".replace(",", " ")), None
    e = Expense(spent_on=_at(spent_on), amount=a, category=category, title=(title or "").strip()[:200],
                direction=direction, method=method, from_desk=desk, note=(note or "").strip()[:300], photo=photo or "")
    db.add(e)
    db.flush()
    return "", e


def in_handed_shift(db: Session, e: Expense) -> bool:
    """Расход наличными из кассы уже попал в сданную смену."""
    if not e.from_desk:
        return False
    at = e.spent_on if e.spent_on.tzinfo else e.spent_on.replace(tzinfo=timezone.utc)
    return bool(db.scalar(select(CashHandover.id).where(CashHandover.branch_id == e.branch_id,
                                                        CashHandover.desk == e.from_desk,
                                                        CashHandover.opened_at <= at, CashHandover.closed_at > at)
                          .limit(1)))


def remove(db: Session, e: Expense, user, reason: str) -> str:
    if e.removed_at:
        return "Расход уже убран"
    if not (reason or "").strip():
        return "Напишите, почему убираете (ошиблись суммой, записали дважды…)"
    if in_handed_shift(db, e):
        return "Этот расход из кассы, которую уже сдали — убрать нельзя. Если ошиблись — добавьте исправление новым расходом"
    e.removed_at, e.removed_by, e.removed_reason = now(), user.id, reason.strip()[:300]
    return ""


def restore(db: Session, e: Expense) -> str:
    if not e.removed_at:
        return ""
    if e.from_desk:
        return "Расход из кассы вернуть нельзя — добавьте его заново сегодняшним числом"
    e.removed_at, e.removed_by, e.removed_reason = None, None, ""
    return ""


def repeat(db: Session, e: Expense) -> tuple[str, Expense | None]:
    """Тот же расход сегодняшним числом (не из кассы — кассу выберите заново при необходимости)."""
    return add(db, spent_on=date.today(), amount=e.amount, category=e.category, title=e.title, direction=e.direction,
               method=e.method if e.method != "cash" else "cash", from_desk="", note=e.note or "")


def _range(d1: date, d2: date):
    a = datetime.combine(d1, time.min, tzinfo=LOCAL).astimezone(timezone.utc)
    b = datetime.combine(d2 + timedelta(days=1), time.min, tzinfo=LOCAL).astimezone(timezone.utc)
    return a, b


def rows(db: Session, bid, d1: date, d2: date, removed: bool = False, category: str = "", direction: str = "") -> list[Expense]:
    a, b = _range(d1, d2)
    q = select(Expense).where(Expense.branch_id == bid, Expense.spent_on >= a, Expense.spent_on < b)
    q = q.where(Expense.removed_at.is_not(None) if removed else Expense.removed_at.is_(None))
    if category in CATEGORIES:
        q = q.where(Expense.category == category)
    if direction in DIRECTIONS:
        q = q.where(Expense.direction == direction)
    return db.scalars(q.order_by(Expense.spent_on.desc(), Expense.created_at.desc())).all()


def total_by_direction(db: Session, bid, d1: date, d2: date) -> dict:
    """{"sto": сумма, "razbor": сумма} за период (убранные не считаются) — для прибыли «Кабинета»."""
    out = {"sto": D0, "razbor": D0}
    for e in rows(db, bid, d1, d2):
        out[e.direction if e.direction in out else "sto"] += Decimal(e.amount)
    return out


def by_category(items: list[Expense]) -> list[dict]:
    agg: dict = {}
    for e in items:
        g = agg.setdefault(e.category, {"k": e.category, "t": CATEGORIES.get(e.category, e.category), "sum": D0, "n": 0})
        g["sum"] += Decimal(e.amount)
        g["n"] += 1
    return sorted(agg.values(), key=lambda g: -g["sum"])


def desk_spent(db: Session, bid, desk: str, a: datetime, b: datetime | None = None) -> list[Expense]:
    """Наличные расходы из кассы за смену [a, b) — касса при сдаче ждёт на эту сумму меньше."""
    q = select(Expense).where(Expense.branch_id == bid, Expense.from_desk == desk, Expense.removed_at.is_(None),
                              Expense.spent_on >= a)
    if b:
        q = q.where(Expense.spent_on < b)
    return db.scalars(q.order_by(Expense.spent_on)).all()
