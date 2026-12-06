"""Доплаты к зарплате (03.12.2026, брат): мотивационные строки СВЕРХ основной зарплаты.

Основная зарплата (по умолчанию или своя схема — «вместо умолчания») не меняется. Доплата — небольшая доля от
заработка СТО, у каждого сотрудника своя (и у директора). Решения брата:
- работы: база «прибыль» = доля СТО = сумма работы (после скидки) минус ОСНОВНАЯ зарплата мастера за неё;
- запчасти в наряде: прибыль = (цена − закупка) × кол-во после скидки минус основная зарплата запчастиста за деталь;
  у б/у закупки нет — прибыль = цена;
- продажа разбора (б/у): прибыль = цена продажи; продажа новых на сторону: цена − закупка;
- чужие доплаты базу не уменьшают (все считают от одной и той же доли СТО);
- начисляется вместе с основной (наряд оплачен / продажа «продано»); отмена наряда, возврат продажи — отменяется;
- задним числом не пересчитываем: доплата действует с «valid_from»; прошлое — только пример «сколько было бы».
"""
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import (PartCatalog, PartGroupItem, PayBonus, PayrollAccrual, StockItem, UsedSale, User, WoPart, WoWork,
                      WorkOrder)

D0 = Decimal(0)
SOURCES = {
    "works_repair": "работы ремонта",
    "works_wash": "мойка и детейлинг",
    "parts_new": "новые запчасти в нарядах",
    "parts_used": "б/у запчасти в нарядах",
    "razbor_sale": "продажи разбора (б/у)",
    "side_sale": "продажи новых на сторону",
    "order_all": "весь наряд",
    "fixed": "твёрдая сумма (надбавка)",   # 06.12.2026: надбавка старшего и т. п. — не от заработка
}
CALCS = {"profit": "от прибыли", "sum": "от суммы", "unit": "₴ за штуку", "week": "₴ в неделю", "month": "₴ в месяц"}
FIXED = "fixed"
FIXED_CALCS = ("week", "month")
SCOPES = {"all": "всё по СТО", "own": "только его"}
SECTIONS = {"": "любой раздел", "to": "ТО", "repair": "Запчасти"}
PART_SOURCES = {"": "любые", "from_stock": "взял со склада", "purchased": "закупил под наряд"}
# Где у источника есть «деталь» — показываем фильтры раздела / категории / группы / детали
PART_LIKE = {"parts_new", "parts_used", "razbor_sale", "side_sale"}
# «Только его» — что это значит у каждого источника
OWN_HINT = {"works_repair": "его работы", "works_wash": "его работы", "parts_new": "подобрал он",
            "parts_used": "подобрал он", "razbor_sale": "продал он", "side_sale": "продал он",
            "order_all": "наряды, которые он ведёт"}
WASH_ROLES = {"washer", "detailer"}
KIND = "addon"   # PayrollAccrual.kind у доплаты


def money(v) -> Decimal:
    return Decimal(v or 0).quantize(Decimal("0.01"))


@dataclass
class Item:
    """Одна «единица заработка» СТО: работа, деталь, наряд целиком или продажа."""
    source: str
    name: str
    sum: Decimal
    profit: Decimal
    qty: Decimal
    day: date
    owner_id: object = None
    work_order_id: object = None
    wo_work_id: object = None
    wo_part_id: object = None
    used_sale_id: object = None
    catalog_id: object = None
    section: str = ""
    category: str = ""
    part_source: str = ""
    groups: set = field(default_factory=set)


def _local_day(dt) -> date | None:
    from .payroll import _local_day as ld
    return ld(dt)


def _main_pay(db: Session, wo_id, col, ref_id) -> Decimal | None:
    """Основная зарплата, уже начисленная за работу / деталь (без доплат и отменённого)."""
    rows = db.scalars(select(PayrollAccrual.amount).where(PayrollAccrual.work_order_id == wo_id, col == ref_id,
                                                          PayrollAccrual.kind != KIND,
                                                          PayrollAccrual.status != "cancelled")).all()
    return sum((Decimal(a) for a in rows), D0) if rows else None


def _catalogs(db: Session, ids) -> dict:
    ids = {i for i in ids if i}
    if not ids:
        return {}
    return {c.id: c for c in db.scalars(select(PartCatalog).where(PartCatalog.id.in_(ids)))}


def _groups(db: Session, ids) -> dict:
    out = {}
    ids = {i for i in ids if i}
    if ids:
        for gid, cid in db.execute(select(PartGroupItem.group_id, PartGroupItem.catalog_id)
                                   .where(PartGroupItem.catalog_id.in_(ids))):
            out.setdefault(cid, set()).add(gid)
    return out


def order_items(db: Session, wo: WorkOrder, estimate: bool = False) -> list[Item]:
    """Все единицы заработка по оплаченному наряду. estimate — для примера «сколько было бы»: основную зарплату,
    если её не начисляли, считаем по схеме сотрудника."""
    from . import payroll as psvc
    from .money import payroll_factor
    factor, factor_p = payroll_factor(wo, works=True), payroll_factor(wo, works=False)
    today = date.today()
    pay_day = _local_day(wo.paid_at) or today
    out: list[Item] = []
    works = db.scalars(select(WoWork).where(WoWork.work_order_id == wo.id, WoWork.status == "done")).all()
    uids = {w.mechanic_id or wo.mechanic_id for w in works} - {None}
    users = {u.id: u for u in db.scalars(select(User).where(User.id.in_(uids)))} if uids else {}
    w_sum = w_profit = D0
    for w in works:
        uid = w.mechanic_id or wo.mechanic_id
        base = money(Decimal(w.price or 0) * factor)
        main = _main_pay(db, wo.id, PayrollAccrual.wo_work_id, w.id)
        if main is None:
            main = D0
            u = users.get(uid)
            line = psvc._best(psvc.active_lines(db, u), {"works"}, None, set()) if u else None
            if line:
                main = money(base * line.rate / 100) if line.kind == "percent" else money(line.rate * Decimal(w.qty or 1))
        u = users.get(uid)
        wash = bool(w.wash_service_id) or bool(u and u.role and u.role.code in WASH_ROLES)
        profit = max(base - main, D0)
        w_sum += base
        w_profit += profit
        out.append(Item("works_wash" if wash else "works_repair", w.name, base, profit, Decimal(w.qty or 1),
                        _local_day(w.done_at) or pay_day, owner_id=uid, work_order_id=wo.id, wo_work_id=w.id))
    parts = db.scalars(select(WoPart).where(WoPart.work_order_id == wo.id,
                                            WoPart.status.in_(("issued", "installed")))).all()
    cats = _catalogs(db, [p.catalog_id for p in parts])
    grps = _groups(db, cats)
    pickers = {u.id: u for u in db.scalars(select(User).where(User.id.in_({p.picked_by for p in parts} - {None})))} \
        if parts else {}
    for p in parts:
        c = cats.get(p.catalog_id)
        used = bool(c and c.kind == "used")
        qty = Decimal(p.qty or 1)
        total = money(Decimal(p.price or 0) * qty * factor_p)
        margin = total if used else money(max((Decimal(p.price or 0) - Decimal(p.cost or 0)) * qty, D0) * factor_p)
        main = _main_pay(db, wo.id, PayrollAccrual.wo_part_id, p.id)
        if main is None:
            main = D0
            u = pickers.get(p.picked_by)
            line = psvc._best(psvc.active_lines(db, u), {"parts_margin", "parts_sale"}, p, grps.get(p.catalog_id, set())) \
                if (u and estimate) else None
            if line:
                if line.kind == "per_unit":
                    main = money(line.rate * qty)
                else:
                    raw = (Decimal(p.price) - Decimal(p.cost)) * qty if line.base == "parts_margin" else Decimal(p.price) * qty
                    main = money(money(max(raw, D0) * factor_p) * line.rate / 100)
        profit = max(margin - main, D0)
        w_sum += total
        w_profit += profit
        out.append(Item("parts_used" if used else "parts_new", p.name, total, profit, qty, pay_day,
                        owner_id=p.picked_by, work_order_id=wo.id, wo_part_id=p.id, catalog_id=p.catalog_id,
                        section=(c.section if c else "") or "", category=(c.category if c else "") or "",
                        part_source=p.source or "", groups=grps.get(p.catalog_id, set())))
    if works or parts:
        out.append(Item("order_all", f"Наряд {wo.number}", w_sum, w_profit, Decimal(1), pay_day,
                        owner_id=wo.manager_id, work_order_id=wo.id))
    return out


def sale_items(db: Session, s: UsedSale) -> list[Item]:
    """Продажа со склада разбора: б/у — «продажи разбора», новая деталь — «продажи новых на сторону»."""
    item = db.get(StockItem, s.stock_item_id)
    c = db.get(PartCatalog, item.catalog_id) if item else None
    used = bool(c and c.kind == "used") and not s.site_new_id
    qty = Decimal(s.qty or 1)
    total = money(s.price)
    profit = total if used else max(total - money(Decimal(item.cost or 0) * qty) if item else total, D0)
    return [Item("razbor_sale" if used else "side_sale", c.name if c else "Продажа", total, profit, qty,
                 _local_day(s.sold_at) or date.today(), owner_id=s.created_by, used_sale_id=s.id,
                 catalog_id=c.id if c else None, section=(c.section if c else "") or "",
                 category=(c.category if c else "") or "", groups=_groups(db, [c.id] if c else []).get(c.id if c else None, set()))]


def matches(b: PayBonus, it: Item, check_dates: bool = True) -> bool:
    if b.source != it.source:
        return False
    if b.scope == "own" and it.owner_id != b.user_id:
        return False
    if it.source in PART_LIKE:
        if b.filter_catalog_id and b.filter_catalog_id != it.catalog_id:
            return False
        if b.filter_group_id and b.filter_group_id not in it.groups:
            return False
        if b.filter_section and b.filter_section != it.section:
            return False
        if b.filter_category and (b.filter_category or "").strip().lower() != (it.category or "").strip().lower():
            return False
        if b.filter_source and it.source == "parts_new" and b.filter_source != it.part_source:
            return False
    if check_dates:
        if not b.active or it.day < b.valid_from or (b.valid_to and it.day > b.valid_to):
            return False
    return True


def amount(b: PayBonus, it: Item) -> tuple[Decimal, Decimal]:
    """(база, сумма доплаты)."""
    if b.calc == "unit":
        return money(it.qty), money(Decimal(b.rate) * it.qty)
    base = it.sum if b.calc == "sum" else it.profit
    return money(base), money(base * Decimal(b.rate) / 100)


def _bonuses(db: Session, branch_id, sources) -> list[PayBonus]:
    rows = db.scalars(select(PayBonus).join(User, User.id == PayBonus.user_id).where(
        PayBonus.branch_id == branch_id, PayBonus.active.is_(True), PayBonus.source.in_(list(sources)),
        User.active.is_(True))).all()
    return list(rows)


def _accrue(db: Session, branch_id, items: list[Item], done: set):
    if not items:
        return 0
    n = 0
    for b in _bonuses(db, branch_id, {i.source for i in items}):
        for it in items:
            key = (b.id, it.wo_work_id, it.wo_part_id, it.used_sale_id)
            if key in done or not matches(b, it):
                continue
            base, amt = amount(b, it)
            if amt <= 0:
                continue
            db.add(PayrollAccrual(user_id=b.user_id, work_order_id=it.work_order_id, wo_work_id=it.wo_work_id,
                                  wo_part_id=it.wo_part_id, used_sale_id=it.used_sale_id, pay_bonus_id=b.id,
                                  base_amount=base, rate=b.rate, amount=amt, on_date=it.day, kind=KIND,
                                  note=f"Доплата: {SOURCES[b.source]} · {it.name}"[:300]))
            done.add(key)
            n += 1
    return n


def accrue_order(db: Session, wo: WorkOrder) -> int:
    """Доплаты по оплаченному наряду (после основной зарплаты). Повторно не начисляет."""
    db.flush()
    done = {(a.pay_bonus_id, a.wo_work_id, a.wo_part_id, a.used_sale_id) for a in db.scalars(
        select(PayrollAccrual).where(PayrollAccrual.work_order_id == wo.id, PayrollAccrual.kind == KIND,
                                     PayrollAccrual.status != "cancelled"))}
    return _accrue(db, wo.branch_id, order_items(db, wo), done)


def accrue_sale(db: Session, s: UsedSale) -> int:
    """Доплаты по продаже разбора / склада («продано»)."""
    db.flush()
    done = {(a.pay_bonus_id, a.wo_work_id, a.wo_part_id, a.used_sale_id) for a in db.scalars(
        select(PayrollAccrual).where(PayrollAccrual.used_sale_id == s.id, PayrollAccrual.status != "cancelled"))}
    return _accrue(db, s.branch_id, sale_items(db, s), done)


def cancel_sale(db: Session, s: UsedSale):
    """Возврат от покупателя — доплаты по продаже отменяются (выданные не трогаем)."""
    for a in db.scalars(select(PayrollAccrual).where(PayrollAccrual.used_sale_id == s.id,
                                                     PayrollAccrual.status == "accrued")):
        a.status = "cancelled"


# ---------- Экран «Настройки → Зарплата» ----------
def describe(b: PayBonus, groups: dict | None = None, catalogs: dict | None = None) -> str:
    from ..web import num
    if b.source == FIXED:
        return f"{num(b.rate)} {CALCS.get(b.calc, b.calc)} · " + ("надбавка старшего" if b.senior else "твёрдая сумма")
    what = f"{num(b.rate)} ₴ за шт" if b.calc == "unit" else f"{num(b.rate)} % {CALCS[b.calc]}"
    f = [SOURCES.get(b.source, b.source)]
    if b.source in PART_LIKE:
        if b.filter_section:
            f.append(f"раздел «{SECTIONS.get(b.filter_section, b.filter_section)}»")
        if b.filter_category:
            f.append(f"категория «{b.filter_category}»")
        if b.filter_group_id:
            f.append(f"группа «{(groups or {}).get(b.filter_group_id, '?')}»")
        if b.filter_catalog_id:
            f.append(f"деталь «{(catalogs or {}).get(b.filter_catalog_id, '?')}»")
        if b.filter_source and b.source == "parts_new":
            f.append(PART_SOURCES.get(b.filter_source, ""))
    f.append(SCOPES[b.scope] if b.scope == "all" else f"только его — {OWN_HINT.get(b.source, '')}")
    return what + " · " + ", ".join(f)


def period_text(b: PayBonus) -> str:
    s = f"с {b.valid_from:%d.%m.%Y}"
    if b.valid_to:
        s += f" по {b.valid_to:%d.%m.%Y}"
    return s


def sample_items(db: Session, branch_id, days: int = 30) -> list[Item]:
    """Всё, что СТО заработало за последние `days` дней — для примера «сколько было бы»."""
    d2 = date.today()
    d1 = d2 - timedelta(days=days - 1)
    t1 = datetime.combine(d1, time.min).astimezone(timezone.utc)
    t2 = datetime.combine(d2, time.max).astimezone(timezone.utc)
    out: list[Item] = []
    for wo in db.scalars(select(WorkOrder).where(WorkOrder.branch_id == branch_id, WorkOrder.paid_at >= t1,
                                                 WorkOrder.paid_at <= t2, WorkOrder.status.in_(("paid", "closed")))):
        out += order_items(db, wo, estimate=True)
    for s in db.scalars(select(UsedSale).where(UsedSale.branch_id == branch_id, UsedSale.status == "sold",
                                               UsedSale.sold_at >= t1, UsedSale.sold_at <= t2)):
        out += sale_items(db, s)
    return out


def sample(b: PayBonus, items: list[Item]) -> tuple[Decimal, int]:
    """Сколько было бы по доплате за прошлые 30 дней (даты действия не учитываются) и сколько позиций."""
    if b.source == FIXED:   # твёрдая сумма: за 30 дней
        return money(Decimal(b.rate) * (Decimal(30) / 7 if b.calc == "week" else 1)), 0
    tot, n = D0, 0
    for it in items:
        if matches(b, it, check_dates=False):
            tot += amount(b, it)[1]
            n += 1
    return money(tot), n


# ---------- Твёрдая сумма (06.12.2026): начисляется в неделю зарплаты вместе с окладом ----------
def accrue_fixed(db: Session, u: User, start: date, off: set) -> Decimal:
    """Твёрдые доплаты сотрудника за неделю `start`: «в неделю» — доля рабочих дней недели, когда доплата действовала
    и человек работал; «в месяц» — ставка × такие дни ÷ рабочих дней месяца. Повторно за неделю не начисляет."""
    from .payweek import _employed, _month_work_days
    total = D0
    days = [start + timedelta(days=k) for k in range(7)]
    work = [d for d in days if d.weekday() not in off]
    for b in db.scalars(select(PayBonus).where(PayBonus.user_id == u.id, PayBonus.source == FIXED,
                                               PayBonus.active.is_(True))):
        if b.calc not in FIXED_CALCS or (b.rate or 0) <= 0:
            continue
        on = [d for d in work if _employed(u, d) and b.valid_from <= d and (b.valid_to is None or d <= b.valid_to)]
        if not on or db.scalar(select(PayrollAccrual.id).where(
                PayrollAccrual.pay_bonus_id == b.id, PayrollAccrual.on_date >= days[0], PayrollAccrual.on_date <= days[-1],
                PayrollAccrual.status != "cancelled").limit(1)):
            continue
        what = "Надбавка старшего" if b.senior else "Доплата"
        if b.calc == "week":
            amt = money(Decimal(b.rate) * len(on) / (len(work) or 1))
            parts = [(max(on), amt, f"{what}: {num_s(b.rate)} ₴ в неделю" + ("" if len(on) == len(work) else
                                                                            f" · {len(on)} из {len(work)} раб. дн."))]
        else:
            by_m = {}
            for d in on:
                by_m.setdefault((d.year, d.month), []).append(d)
            parts = []
            for (y, m), ds in by_m.items():
                wd = _month_work_days(y, m, off)
                parts.append((max(ds), money(Decimal(b.rate) * len(ds) / wd),
                              f"{what}: {num_s(b.rate)} ₴ в месяц · {len(ds)} из {wd} раб. дн."))
        for day, amt, note in parts:
            if amt <= 0:
                continue
            db.add(PayrollAccrual(user_id=u.id, pay_bonus_id=b.id, base_amount=Decimal(len(on)), rate=b.rate,
                                  amount=amt, on_date=day, kind=KIND, note=note[:300]))
            total += amt
    return total


def num_s(v) -> str:
    from ..web import num
    return num(v)


def end_senior(db: Session, u: User):
    """Сняли «старшего» — надбавки старшего действуют по сегодня (неделя досчитается в свою часть)."""
    today = date.today()
    for b in db.scalars(select(PayBonus).where(PayBonus.user_id == u.id, PayBonus.senior.is_(True),
                                               PayBonus.active.is_(True))):
        if b.valid_to is None or b.valid_to > today:
            b.valid_to = max(today, b.valid_from)