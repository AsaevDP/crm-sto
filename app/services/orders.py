"""Наряды: создание при приёмке, видимость по ролям, фото, поиск клиентов."""
import re
import secrets
import uuid
from dataclasses import dataclass, field

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from ..config import DATA_DIR
from ..models import Client, Lift, User, Vehicle, WoPhoto, WorkOrder, WoStatusHistory, WoWork
from ..models.orders import FUEL_LEVELS, INTAKE_ITEMS, WO_ACTIVE
from . import numbering

PHOTO_DIR = DATA_DIR / "photos"   # не в /media: фото отдаются только через проверку прав
MAX_PHOTOS = 20
MAX_PHOTO_BYTES = 8 * 1024 * 1024

# ---------- Нормализация ----------
# 05.12.2026 (брат): телефон и госномер — по «Настройки → Страна и форматы» (services/regional.py).
# Госномер храним кириллицей там, где латиница похожа: «AA1234BC» и «АА 1234 ВС» — один номер.
from .regional import fmt_phone, fmt_plate, norm_phone, norm_plate, phone_ok  # noqa: E402,F401


# ---------- Видимость ----------
def access_until(db: Session, user_id):
    """До какого времени менеджеру разрешено видеть все наряды (None — не разрешено)."""
    from datetime import datetime, timezone
    from ..models import OrderAccess
    a = db.scalar(select(OrderAccess).where(OrderAccess.user_id == user_id, OrderAccess.status == "approved")
                  .order_by(OrderAccess.until.desc()))
    if a and a.until:
        until = a.until if a.until.tzinfo else a.until.replace(tzinfo=timezone.utc)
        if until > datetime.now(timezone.utc):
            return until
    return None


def sees_all_orders(ctx) -> bool:
    """Все наряды видят: админ, директор, зам, кладовщик и т.п. (orders.view_all). Менеджер (12.11.2026) — только свои,
    ко всем — если админ / директор / зам разрешили на срок."""
    cached = getattr(ctx, "_sees_all", None)
    if cached is not None:
        return cached
    # 08.12.2026 (брат): главный менеджер (маленькая / средняя СТО) видит и меняет ВСЕ наряды — ограничение только у
    # обычного менеджера (код "manager"; раньше role_is включал и главного)
    res = ctx.can("orders.view_all") and (ctx.user.role.code != "manager" or access_until(ctx.db, ctx.user.id) is not None)
    try:
        ctx._sees_all = res
    except AttributeError:
        pass
    return res


# 12.11.2026 (брат): менеджер видит своих клиентов и их наряды, пока машина у нас, и ещё RECENT_DAYS дня после выдачи.
# Потом — только через поиск при приёмке или по доступу, который дали директор / зам / админ.
RECENT_DAYS = 3


def manager_limited(ctx) -> bool:
    """Менеджер без временного доступа ко всем нарядам — видит только своё (главный менеджер — всё)."""
    return bool(ctx.user.role) and ctx.user.role.code == "manager" and not sees_all_orders(ctx)


def senior_manager(ctx) -> bool:
    """08.12.2026 (брат): старший менеджер (большая СТО) — видит наряды ВСЕХ менеджеров по тому же правилу, что свои
    (открытые и 3 дня после выдачи), но только смотрит: менять — устно через ведущего менеджера или передачей наряда."""
    return bool(ctx.user.role) and ctx.user.role.code == "manager" and bool(ctx.user.senior)


def senior_view(ctx, wo: WorkOrder) -> bool:
    """Старший менеджер смотрит чужой наряд — только просмотр (кнопки скрыты, изменения не принимаются)."""
    me = ctx.user.id
    return (manager_limited(ctx) and senior_manager(ctx) and wo.manager_id not in (None, me)
            and me not in (wo.partsman_id, wo.mechanic_id) and wo.client_id not in granted_client_ids(ctx)
            and (wo.status in WO_ACTIVE or _recent(wo)))


def _cut():
    from datetime import datetime, timedelta, timezone
    return datetime.now(timezone.utc) - timedelta(days=RECENT_DAYS)


def granted_client_ids(ctx) -> set:
    """Клиенты, к которым менеджеру дали доступ на срок (директор / зам / админ)."""
    cached = getattr(ctx, "_granted_clients", None)
    if cached is not None:
        return cached
    from datetime import datetime, timezone
    from ..models import ClientAccess
    res = set(ctx.db.scalars(select(ClientAccess.client_id).where(
        ClientAccess.user_id == ctx.user.id, ClientAccess.status == "approved", ClientAccess.client_id.is_not(None),
        ClientAccess.until > datetime.now(timezone.utc))))
    try:
        ctx._granted_clients = res
    except AttributeError:
        pass
    return res


def _mine_recent_cond(ctx):
    return _recent_cond(WorkOrder.manager_id == ctx.user.id)


def _seen_cond(ctx):
    """Свои наряды по правилу «у нас + 3 дня»; старшему менеджеру — наряды всех менеджеров по тому же правилу."""
    return _recent_cond(WorkOrder.manager_id.is_not(None) if senior_manager(ctx) else WorkOrder.manager_id == ctx.user.id)


def _recent_cond(who):
    from sqlalchemy import and_
    cut = _cut()
    # Выданный — по дате выдачи (closed_at); отменённый — по последнему изменению (отмена — это и есть последнее изменение)
    return and_(who,
                or_(WorkOrder.status.in_(WO_ACTIVE),
                    and_(WorkOrder.status == "closed", WorkOrder.closed_at >= cut),
                    and_(WorkOrder.status == "cancel", WorkOrder.updated_at >= cut)))


def _recent(wo: WorkOrder) -> bool:
    from datetime import timezone
    t = wo.closed_at if wo.status == "closed" else (wo.updated_at if wo.status == "cancel" else None)
    return bool(t and (t if t.tzinfo else t.replace(tzinfo=timezone.utc)) >= _cut())


def visible_client_ids(ctx) -> set | None:
    """None — видит всех клиентов; иначе — id клиентов, которых видит менеджер."""
    if not manager_limited(ctx):
        return None
    ids = set(ctx.db.scalars(select(WorkOrder.client_id).where(WorkOrder.branch_id == ctx.branch.id, _seen_cond(ctx))))
    return ids | granted_client_ids(ctx)


def can_see_client(ctx, client_id) -> bool:
    ids = visible_client_ids(ctx)
    return ids is None or client_id in ids


def visible_orders_query(ctx):
    """Кто видит все — все; остальные — где они назначены (менеджер ведёт, слесарь, запчастист).
    Менеджер (12.11.2026): свои — пока машина у нас и 3 дня после выдачи, плюс наряды клиентов, к которым дали доступ."""
    q = select(WorkOrder).where(WorkOrder.branch_id == ctx.branch.id)
    if manager_limited(ctx):
        me = ctx.user.id
        conds = [WorkOrder.partsman_id == me, WorkOrder.mechanic_id == me, _seen_cond(ctx)]
        granted = granted_client_ids(ctx)
        if granted:
            conds.append(WorkOrder.client_id.in_(granted))
        return q.where(or_(*conds))
    if not sees_all_orders(ctx):
        me = ctx.user.id
        # слесарь видит и наряды, где ему дали отдельную работу (второй слесарь) или добавили мастером (13.11.2026)
        from ..models import OrderMaster
        q = q.where(or_(WorkOrder.partsman_id == me, WorkOrder.mechanic_id == me, WorkOrder.manager_id == me,
                        WorkOrder.id.in_(select(WoWork.work_order_id).where(WoWork.mechanic_id == me)),
                        WorkOrder.id.in_(select(OrderMaster.work_order_id).where(OrderMaster.user_id == me,
                                                                                OrderMaster.active.is_(True)))))
        # 25.11.2026 (брат): клиент приехал по записи, приёмка не оформлена — мастер и запчастист наряд не видят
        q = q.where(or_(WorkOrder.intake_pending.is_(None), WorkOrder.intake_pending.is_(False),
                        WorkOrder.manager_id == me))
    return q


# 18.11.2026 (брат): плитки нарядов — свежие сверху: по последнему действию (activity_at), у старых — по дате приёмки
FRESH = func.coalesce(WorkOrder.activity_at, WorkOrder.created_at).desc()
# 21.11.2026 (брат): в списках-выборах наряда («Попросить под наряд», химия, инструмент, подбор, сообщение) — по номеру,
# от большего к меньшему. Номер «СТО1-ГГГГ-000032» с нулями — по строке сортируется как число.
BY_NUMBER = WorkOrder.number.desc()


def fresh_key(wo: WorkOrder):
    """Для сортировки уже загруженных нарядов в Python: последнее действие (или приёмка)."""
    return wo.activity_at or wo.created_at


def activity_label(wo: WorkOrder, who=None) -> str:
    """Подпись на плитке: «изм. 14:32 · Демченко» (сегодня), «изм. вчера 18:05», «изм. 17.11 09:10»."""
    from datetime import datetime, timedelta
    from .attendance import _aware, local_tz
    at = wo.activity_at or wo.created_at
    if not at:
        return ""
    t = _aware(at).astimezone(local_tz())
    today = datetime.now(local_tz()).date()
    when = (t.strftime("%H:%M") if t.date() == today else
            "вчера " + t.strftime("%H:%M") if t.date() == today - timedelta(days=1) else t.strftime("%d.%m %H:%M"))
    return f"изм. {when}" + (f" · {who.short_name}" if who else "")


def fill_activity(db: Session) -> int:
    """При запуске: нарядам без времени последнего действия — время из журнала (наряд и всё по нему, кроме номера
    крючка, который ставит программа). Так порядок сразу совпадает с «Лентой действий»."""
    from ..audit import NOT_ACTION, ORDER_TABLES
    from ..models import AuditLog
    from ..db import Base
    rows = db.scalars(select(WorkOrder).where(or_(WorkOrder.activity_at.is_(None), WorkOrder.activity_by.is_(None)))).all()
    if not rows:
        return 0
    need = {str(w.id): w for w in rows}
    last = {}

    def bump(wid, at, who=None):
        if wid in need and at and (wid not in last or at > last[wid][0]):
            last[wid] = (at, who)

    for r in db.execute(select(AuditLog.record_id, AuditLog.created_at, AuditLog.changes, AuditLog.created_by)
                        .where(AuditLog.table == "work_orders", AuditLog.record_id.in_(list(need)))):
        if r.changes and set(r.changes) <= NOT_ACTION:
            continue
        bump(r.record_id, r.created_at, r.created_by)
    tables = {t.name: t for t in Base.metadata.sorted_tables}
    for name in ORDER_TABLES:
        t = tables.get(name)
        if t is None or "work_order_id" not in t.c:
            continue
        child = {str(i): str(w) for i, w in db.execute(select(t.c.id, t.c.work_order_id)
                                                       .where(t.c.work_order_id.is_not(None))) if str(w) in need}
        if not child:
            continue
        for rid, at, who in db.execute(select(AuditLog.record_id, AuditLog.created_at, AuditLog.created_by).where(
                AuditLog.table == name, AuditLog.record_id.in_(list(child)))):
            bump(child[rid], at, who)
    for wid, wo in need.items():
        wo.activity_at, wo.activity_by = last.get(wid, (wo.activity_at or wo.created_at, wo.created_by))
    db.flush()
    return len(rows)


def work_owner(wo: WorkOrder, w: WoWork):
    """Кто отмечает работу «Начал / Выполнено» (12.11.2026): её исполнитель, а без исполнителя — ведущий мастер."""
    return w.mechanic_id or wo.mechanic_id


AGAIN_FROM = ("work", "instock", "waiting", "picking", "ready")


def approve_round(db: Session, wo: WorkOrder) -> dict:
    """Текущий круг согласования: откуда наряд пришёл и когда. again=True — во время ремонта нашли новую проблему
    (машина уже была в работе / ждала запчасти). {"prev", "entered", "again"}."""
    if wo.status != "approve":
        return {"prev": None, "entered": None, "again": False}
    last = db.scalar(select(WoStatusHistory).where(WoStatusHistory.work_order_id == wo.id, WoStatusHistory.to_status == "approve")
                     .order_by(WoStatusHistory.created_at.desc()).limit(1))
    prev, entered = (last.from_status, last.created_at) if last else (None, None)
    return {"prev": prev, "entered": entered, "again": prev in AGAIN_FROM}


def can_start_work(db: Session, wo: WorkOrder, w: WoWork) -> bool:
    """Можно ли нажимать «Начал / Пауза / Выполнено» по этой работе (12.11.2026, живой прогон).
    Наряд «В работе» — да. Пока ждём запчасти ведущего мастера, второй мастер (мойщик, электрик…) может делать свою
    работу, если под неё запчасти не нужны или уже выданы.
    22.11.2026 (брат): во время ремонта нашли новую проблему — наряд снова «Согласование», но мастера продолжают уже
    согласованные работы (как будто наряд там, откуда пришёл). Работы из новой проблемы — только после согласования."""
    from ..models import WoPart
    if wo.status == "approve":
        r = approve_round(db, wo)
        if not r["again"] or (r["entered"] and w.created_at and w.created_at >= r["entered"]):
            return False
        prev = r["prev"]
        if prev in ("work", "ready"):
            return True
        status = prev
    else:
        status = wo.status
    if status == "work":
        return True
    if status not in ("picking", "waiting", "instock"):
        return False
    lead = not w.mechanic_id or w.mechanic_id == wo.mechanic_id
    if lead:
        # 19.11.2026 (брат): часть запчастей пришла и выдана — ведущий мастер начинает с тем, что есть (запчасти ещё
        # едут). Только после согласования (не «Подбор»), и если что-то уже выдано. Последнюю работу не завершить,
        # пока не выдано всё (`unfinished_parts_block`).
        if status == "picking" or db.scalar(select(WoPart.id).where(
                WoPart.work_order_id == wo.id, WoPart.status.in_(("issued", "installed"))).limit(1)) is None:
            return False
    return db.scalar(select(WoPart.id).where(WoPart.wo_work_id == w.id, WoPart.status.in_(
        ("need", "ordered", "arrived", "reserved", "option"))).limit(1)) is None


def pending_parts(db: Session, wo: WorkOrder) -> list:
    """Запчасти наряда, которых у мастера ещё нет: едут, не приняты или лежат на складе невыданными."""
    from ..models import WoPart
    return db.scalars(select(WoPart).where(WoPart.work_order_id == wo.id,
                                           WoPart.status.in_(("need", "ordered", "arrived", "reserved")))).all()


def last_work_block(db: Session, wo: WorkOrder, w: WoWork) -> str:
    """19.11.2026 (брат): пока не все запчасти выданы, последнюю невыполненную работу закрыть нельзя — у менеджера не
    должно выглядеть «всё сделано», пока детали едут. Отдельные работы закрывать можно. Ошибка или ''."""
    left = [x for x in db.scalars(select(WoWork).where(WoWork.work_order_id == wo.id)) if x.status != "done" and x.id != w.id]
    if left:
        return ""
    from . import messages as msg   # 20.11.2026 (брат, наряд 60): мастер просит со склада — ждём решения менеджера
    asks = msg.pending_for_order(db, wo.id)
    if asks:
        from ..models import PartCatalog
        names = ", ".join(c.name for m in asks[:3] if (c := db.get(PartCatalog, m.catalog_id)))
        return f"Это последняя работа, а менеджер ещё не решил по запросу со склада ({names}). Завершить наряд можно после его ответа"
    pend = pending_parts(db, wo)
    if not pend:
        from . import receipt as rsvc   # 20.11.2026: выдали, но мастер не подтвердил «Получил»
        if rsvc.unreceived(db, wo.id):
            return "Это последняя работа, а получение запчастей не подтверждено — нажмите «✓ Получил» у блока «Запчасти»"
        return ""
    names = ", ".join(p.name for p in pend[:3]) + (" …" if len(pend) > 3 else "")
    return f"Это последняя работа, а запчасти ещё не все у вас ({names}). Завершить наряд можно, когда их выдадут"


def history_order(ctx, wo: WorkOrder) -> bool:
    """История клиента (12.11.2026, решение брата): менеджер, который сейчас работает с клиентом, видит ВСЕ его прошлые
    визиты — и у других менеджеров (выданные / отменённые наряды), и ремонты его машин при прошлых владельцах.
    Чужие открытые наряды — нет (там работает другой менеджер)."""
    if wo.status in WO_ACTIVE:
        return False
    ids = visible_client_ids(ctx)
    if ids is None or wo.client_id in ids:
        return True
    v = ctx.db.get(Vehicle, wo.vehicle_id) if wo.vehicle_id else None
    return bool(v and v.client_id in ids)


def history_only(ctx, wo: WorkOrder) -> bool:
    """Наряд открыт менеджером только как история клиента (чужой прошлый визит) — смотреть можно, деньги не трогаем."""
    return (manager_limited(ctx) and wo.manager_id != ctx.user.id and ctx.user.id not in (wo.partsman_id, wo.mechanic_id)
            and wo.client_id not in granted_client_ids(ctx) and not senior_view(ctx, wo))


def client_orders_query(ctx, client_id, vehicle_ids):
    """Наряды в карточке клиента: всё, что видно по обычным правилам, плюс вся история визитов (history_order)."""
    own = or_(WorkOrder.client_id == client_id, WorkOrder.vehicle_id.in_(list(vehicle_ids)))
    if not manager_limited(ctx) or not can_see_client(ctx, client_id):
        return visible_orders_query(ctx).where(own)
    seen = visible_orders_query(ctx).where(own).with_only_columns(WorkOrder.id)
    return select(WorkOrder).where(WorkOrder.branch_id == ctx.branch.id, own,
                                   or_(WorkOrder.id.in_(seen), WorkOrder.status.not_in(WO_ACTIVE)))


def can_view(ctx, wo: WorkOrder) -> bool:
    if wo.branch_id != ctx.branch.id:
        return False
    if sees_all_orders(ctx):
        return True
    if not ctx.can("orders.view_own", "orders.view_all"):
        return False
    if manager_limited(ctx):   # 12.11.2026: свой — пока у нас и 3 дня после выдачи; чужой — по доступу к клиенту
        if wo.manager_id == ctx.user.id and (wo.status in WO_ACTIVE or _recent(wo)):
            return True
        if senior_manager(ctx) and wo.manager_id and (wo.status in WO_ACTIVE or _recent(wo)):   # 08.12.2026
            return True
        from . import handover as hsvc   # 13.11.2026: передал другому менеджеру — 3 дня только посмотреть
        return (wo.client_id in granted_client_ids(ctx) or ctx.user.id in (wo.partsman_id, wo.mechanic_id)
                or history_order(ctx, wo) or wo.id in set(hsvc.handed_out(ctx.db, ctx.branch.id, ctx.user.id)))
    if wo.intake_pending and ctx.user.id != wo.manager_id:   # 25.11.2026: приёмка не оформлена — только ведущему
        return False
    if ctx.user.id in (wo.partsman_id, wo.mechanic_id, wo.manager_id):
        return True
    from ..permissions import WASHERS   # 18.11.2026: мойщик видит все машины в очереди мойки (берёт следующую)
    if (wo.kind or "") == "wash" and wo.status in WO_ACTIVE and ctx.user.role.code in WASHERS:
        return True
    from ..models import OrderMaster   # 13.11.2026: ещё мастер на машине (электрик, моторист…)
    if ctx.db.scalar(select(OrderMaster.id).where(OrderMaster.work_order_id == wo.id, OrderMaster.user_id == ctx.user.id,
                                                  OrderMaster.active.is_(True)).limit(1)):
        return True
    return ctx.db.scalar(select(WoWork.id).where(WoWork.work_order_id == wo.id, WoWork.mechanic_id == ctx.user.id)
                         .limit(1)) is not None


# ---------- Справочники для формы ----------
def staff_by_role(db: Session, branch_id, role_code) -> list[User]:
    """Сотрудники роли. role_code — код или список кодов; "masters" — все мастера (слесарь, автоэлектрик, моторист,
    мойщик, детейлер — 12.11.2026)."""
    from ..models import Role
    from ..permissions import MASTERS, role_codes
    codes = list(MASTERS) if role_code == "masters" else ([role_code] if isinstance(role_code, str) else list(role_code))
    codes = list(dict.fromkeys(c2 for c in codes for c2 in role_codes(c)))   # 06.12.2026: + главный менеджер
    return db.scalars(select(User).join(Role, User.role_id == Role.id)
                      .where(User.branch_id == branch_id, User.active.is_(True), Role.code.in_(codes))
                      .order_by(User.full_name)).all()


def lifts_with_load(db: Session, branch_id) -> list[tuple[Lift, WorkOrder | None]]:
    """Рабочие места (включённые) и что на них сейчас стоит (последний активный наряд). 21.11.2026: по видам —
    подъёмники, электрики, мотористы, мойка, детейлинг; внутри вида по номеру."""
    from .places import sort_key
    lifts = sorted(db.scalars(select(Lift).where(Lift.branch_id == branch_id, Lift.active.is_(True))).all(), key=sort_key)
    busy = {}
    for wo in db.scalars(select(WorkOrder).where(WorkOrder.branch_id == branch_id, WorkOrder.lift_id.is_not(None),
                                                 WorkOrder.status.in_(WO_ACTIVE)).order_by(WorkOrder.created_at)):
        busy[wo.lift_id] = wo
    return [(l, busy.get(l.id)) for l in lifts]


def lift_busy(db: Session, lift: Lift | None, wo: WorkOrder | None = None) -> WorkOrder | None:
    """На подъёмнике уже стоит другая машина (активный наряд)? Одна машина — один подъёмник (отчёт тестировщика)."""
    if not lift:
        return None
    q = select(WorkOrder).where(WorkOrder.lift_id == lift.id, WorkOrder.status.in_(WO_ACTIVE))
    if wo is not None:
        q = q.where(WorkOrder.id != wo.id)
    return db.scalar(q.order_by(WorkOrder.created_at).limit(1))


def search_clients(db: Session, branch_id, q: str, limit: int = 8) -> list[dict]:
    """Поиск по телефону, госномеру, имени, VIN. Возвращает клиента и его авто."""
    q = (q or "").strip()
    if len(q) < 2:
        return []
    # 25.11.2026 (брат): номер клиента «К-12», телефон в любом виде (все номера карточки), имя, госномер, VIN
    from .clients_card import search_ids
    ids = search_ids(db, branch_id, q)
    return _client_items(db, db.scalars(select(Client).where(Client.id.in_(list(ids) or [uuid.uuid4()]),
                                                            Client.merged_into.is_(None))
                                        .order_by(Client.full_name).limit(limit)))


def search_clients_recent(db: Session, branch_id, limit: int = 30) -> list[dict]:
    return _client_items(db, db.scalars(select(Client).where(Client.branch_id == branch_id)
                                        .order_by(Client.updated_at.desc()).limit(limit)))


def _client_items(db: Session, clients) -> list[dict]:
    out = []
    for c in clients:
        vehicles = db.scalars(select(Vehicle).where(Vehicle.client_id == c.id).order_by(Vehicle.created_at)).all()
        out.append({
            "id": str(c.id), "name": c.full_name, "phone": c.phone, "phone_fmt": fmt_phone(c.phone), "code": c.code,
            "vehicles": [{"id": str(v.id), "plate": v.plate, "plate_fmt": fmt_plate(v.plate), "make": v.make,
                          "model": v.model, "year": v.year, "vin": v.vin, "mileage": v.mileage} for v in vehicles],
        })
    return out


def known_makes(db: Session, branch_id) -> list[str]:
    popular = ["Toyota", "Volkswagen", "Skoda", "Renault", "Hyundai", "Kia", "BMW", "Mercedes-Benz", "Audi",
               "Nissan", "Ford", "Opel", "Mazda", "Honda", "Mitsubishi", "Chevrolet", "Peugeot", "Citroen",
               "Lexus", "Volvo", "Subaru", "Daewoo", "ЗАЗ", "ВАЗ (Lada)"]
    mine = [m for m in db.scalars(select(Vehicle.make).where(Vehicle.branch_id == branch_id).distinct()) if m]
    return sorted(set(popular) | set(mine), key=str.lower)


# ---------- Фото ----------
def _is_image(data: bytes) -> str | None:
    if data[:3] == b"\xff\xd8\xff":
        return "jpg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return None


def save_photo(db: Session, wo: WorkOrder, data: bytes, thumb: bytes | None, stage: str = "intake",
               finding_id=None) -> WoPhoto | None:
    """Сохранить фото на диск. Проверяем «по содержимому», а не по имени файла."""
    ext = _is_image(data)
    if not ext or len(data) > MAX_PHOTO_BYTES:
        return None
    folder = PHOTO_DIR / str(wo.id)
    folder.mkdir(parents=True, exist_ok=True)
    name = secrets.token_hex(8)
    (folder / f"{name}.{ext}").write_bytes(data)
    thumb_rel = ""
    if thumb and (t_ext := _is_image(thumb)) and len(thumb) < 1024 * 1024:
        (folder / f"{name}_t.{t_ext}").write_bytes(thumb)
        thumb_rel = f"{wo.id}/{name}_t.{t_ext}"
    p = WoPhoto(work_order_id=wo.id, file=f"{wo.id}/{name}.{ext}", thumb=thumb_rel, stage=stage, finding_id=finding_id)
    db.add(p)
    return p


# ---------- Создание наряда ----------
@dataclass
class IntakeForm:
    client_id: str = ""
    vehicle_id: str = ""
    phone: str = ""
    name: str = ""
    plate: str = ""
    make: str = ""
    model: str = ""
    year: str = ""
    vin: str = ""
    mileage: str = ""
    scenario: str = "B"
    complaint: str = ""
    works: str = ""            # для сценария А: по одной работе на строку
    partsman_id: str = ""
    mechanic_id: str = ""
    lift_id: str = ""
    fuel_level: str = ""
    intake_items: list = field(default_factory=list)
    intake_note: str = ""
    # 25.11.2026 (брат): машина уже есть у другой карточки, а телефон другой — «same» (тот же клиент, новый номер),
    # «new» (новый владелец — машина переходит). По умолчанию — тот же клиент
    same_owner: str = "same"

    def errors(self, n_photos: int) -> list[str]:
        e = []
        if not phone_ok(norm_phone(self.phone)):
            e.append("Телефон клиента")
        if not self.name.strip():
            e.append("Имя клиента")
        if not norm_plate(self.plate):
            e.append("Госномер")
        if not self.make.strip() or not self.model.strip():
            e.append("Марка и модель")
        if n_photos < 1:
            e.append("Хотя бы одно фото")
        if _int(self.mileage) is None:
            e.append("Пробег")
        if self.scenario == "A":
            if not self.work_lines():
                e.append("Работы (сценарий А — что делаем)")
            if not self.partsman_id:
                e.append("Запчастист (сценарий А)")
        elif not self.complaint.strip():
            e.append("Жалоба клиента — что беспокоит")
        return e

    def problems(self, db: Session, branch_id) -> list[str]:
        """Проверки по базе: пробег меньше прошлого. (Занятый подъёмник — не ошибка: машина встаёт в очередь.)"""
        e = []
        v, _ = find_vehicle(db, branch_id, self)
        mileage = _int(self.mileage)
        if v and mileage is not None and v.mileage and mileage < v.mileage:
            e.append(f"Пробег {mileage:,} км меньше прошлого ({v.mileage:,} км) — проверьте цифры".replace(",", " "))
        return e

    def work_lines(self) -> list[str]:
        return [w.strip(" -•\t") for w in self.works.splitlines() if w.strip(" -•\t")]


def _uuid(v: str):
    try:
        return uuid.UUID(v) if v else None
    except ValueError:
        return None


def _int(v: str):
    try:
        return int(str(v).replace(" ", "")) if str(v).strip() else None
    except ValueError:
        return None


def _hour_rate(db: Session, branch_id):
    from decimal import Decimal
    from . import settings as st
    return Decimal(str(st.get(db, branch_id, "pricing")["hour_rate"]))


def set_status(db: Session, wo: WorkOrder, new: str, comment: str = ""):
    db.add(WoStatusHistory(work_order_id=wo.id, from_status=wo.status if wo.status != new else "", to_status=new,
                           comment=comment))
    if new == "approve" and wo.status != "approve":
        wo.picked_at, wo.picked_by = None, None   # 13.11.2026: снова на согласование — подбор заново
        # 23.11.2026 (брат): и шаг «Работы» заново — менеджер пишет работы к новому, потом подбор, потом звонок
        wo.works_sent_at, wo.works_sent_by, wo.works_no_parts = None, None, False
    reopened = new in WO_ACTIVE and wo.status in ("closed", "cancel")
    wo.status = new
    if reopened:   # 18.11.2026: машина снова на станции — новый крючок для ключей (старый мог занять другой)
        from . import keys
        keys.assign(db, wo)


def find_vehicle(db: Session, bid, f: IntakeForm) -> tuple[Vehicle | None, bool]:
    """Какая это машина. Возвращает (машина, сменился ли госномер у той же машины).
    Правила (отчёт тестировщика 11.11.2026):
      • выбрали машину и вписали другой номер → это другая машина, у старой номер НЕ меняем
        (исключение: тот же VIN — машину перерегистрировали, номер обновляем и пишем в историю);
      • VIN — главный признак машины: одинаковый VIN = та же машина, даже у другого владельца;
      • тот же госномер в базе (у кого угодно) = та же машина."""
    plate, vin = norm_plate(f.plate), (f.vin or "").strip().upper()[:32]
    chosen = db.get(Vehicle, _uuid(f.vehicle_id)) if f.vehicle_id and _uuid(f.vehicle_id) else None
    if chosen and chosen.branch_id != bid:
        chosen = None
    if chosen and chosen.plate == plate:
        return chosen, False
    if chosen and vin and chosen.vin == vin:
        return chosen, True
    if vin:
        v = db.scalar(select(Vehicle).where(Vehicle.branch_id == bid, Vehicle.vin == vin).order_by(Vehicle.updated_at.desc()))
        if v:
            return v, v.plate != plate
    v = db.scalar(select(Vehicle).where(Vehicle.branch_id == bid, Vehicle.plate == plate).order_by(Vehicle.updated_at.desc()))
    return v, False


def create_order(db: Session, ctx, f: IntakeForm) -> WorkOrder:
    bid = ctx.branch.id
    # Клиент: выбран из поиска или новый (если такой телефон уже есть — берём его).
    # Имя существующего клиента при приёмке НЕ меняем — для этого «Изменить» в карточке клиента.
    # 25.11.2026 (брат): ОДНА карточка на клиента — совпал телефон (любой из его номеров), госномер или VIN — это он.
    # Машина у другой карточки, а телефон другой — решает менеджер: «тот же клиент» (номер добавляется, карточки
    # объединяются) или «новый владелец» (машина и её история переходят).
    from . import clients_card as ccsvc
    phone = norm_phone(f.phone)
    chosen = db.get(Client, _uuid(f.client_id)) if f.client_id and _uuid(f.client_id) else None
    chosen = ccsvc.alive(db, chosen) if chosen is not None and chosen.branch_id == bid else None
    by_ph = ccsvc.by_phone(db, bid, phone)
    client = by_ph or chosen
    plate = norm_plate(f.plate)
    vehicle, replated = find_vehicle(db, bid, f)
    owner = ccsvc.alive(db, db.get(Client, vehicle.client_id)) if vehicle is not None else None
    same = (f.same_owner or "same") != "new"
    if client is None and owner is not None and same:
        client = owner                       # та же машина — тот же клиент, просто новый номер телефона
    if client is None:
        client = Client(full_name=f.name.strip()[:160], phone=phone)
        db.add(client)
        db.flush()
    elif owner is not None and owner.id != client.id and same:
        keep, drop = sorted((client, owner), key=lambda c: (c.created_at, c.number or 0))
        ccsvc.merge(db, keep, drop, ctx.user, why="при приёмке: та же машина, тот же клиент")
        client = keep
    if phone and not ccsvc.by_phone(db, bid, phone):
        ccsvc.add_phone(db, client, phone)   # новый номер — в карточку (основной не меняем)
    if vehicle is not None and vehicle.client_id != client.id:
        # Смена владельца: машина (и вся её история ремонтов) переходит новому владельцу
        old = db.get(Client, vehicle.client_id)
        event(db, None, "note", f"Автомобиль {fmt_plate(vehicle.plate)} перешёл другому владельцу: {client.full_name}",
              client_id=vehicle.client_id, vehicle_id=vehicle.id)
        vehicle.client_id = client.id
        db.flush()
        event(db, None, "note", f"Автомобиль {fmt_plate(vehicle.plate)} — от прошлого владельца"
                                  f"{': ' + old.full_name if old else ''}. История ремонтов — в карточке",
              client_id=client.id, vehicle_id=vehicle.id)
    if vehicle is None:
        vehicle = Vehicle(client_id=client.id, plate=plate, make=f.make.strip()[:60], model=f.model.strip()[:60])
        db.add(vehicle)
    elif replated:
        event(db, None, "note", f"Госномер изменён: {fmt_plate(vehicle.plate)} → {fmt_plate(plate)}",
              client_id=client.id, vehicle_id=vehicle.id)
        vehicle.plate = plate
    # У известной машины дополняем только пустое (правка — через «Изменить» в карточке клиента)
    vehicle.make = vehicle.make or f.make.strip()[:60]
    vehicle.model = vehicle.model or f.model.strip()[:60]
    vehicle.year = vehicle.year or _int(f.year)
    vehicle.vin = vehicle.vin or (f.vin.strip().upper()[:32])
    mileage = _int(f.mileage)
    if mileage and mileage >= (vehicle.mileage or 0):
        vehicle.mileage = mileage
    db.flush()

    def staff(v, role):
        u = db.get(User, _uuid(v)) if v else None
        from ..permissions import MASTERS
        from ..permissions import role_codes
        ok = u and u.branch_id == bid and u.active and (u.role.code in MASTERS if role == "masters" else u.role.code in role_codes(role))
        return u.id if ok else None

    lift = db.get(Lift, _uuid(f.lift_id)) if f.lift_id and _uuid(f.lift_id) else None
    if lift and (lift.branch_id != bid or not lift.active):   # 21.11.2026: выключенное место — без места (очередь)
        lift = None
    # Подъёмник занят — машину всё равно принимаем, она ждёт в очереди (решение брата 11.11.2026).
    # На подъёмник её ставят, когда он освободится («Кто и где» в наряде). Слесарь поста — тот же.
    queue_for = lift if lift and lift_busy(db, lift) else None
    fuel = _int(f.fuel_level)
    mechanic = staff(f.mechanic_id, "masters") or (lift.mechanic_id if lift else None)
    wo = WorkOrder(
        number=numbering.next_number(db, bid), client_id=client.id, vehicle_id=vehicle.id,
        status="created", scenario="A" if f.scenario == "A" else "B", manager_id=ctx.user.id,
        partsman_id=staff(f.partsman_id, "partsman"), mechanic_id=mechanic,
        lift_id=lift.id if lift and not queue_for else None,
        mileage_in=mileage, complaint=f.complaint.strip(),
        fuel_level=fuel if fuel in FUEL_LEVELS else None,
        intake_items=[i for i in f.intake_items if i in INTAKE_ITEMS], intake_note=f.intake_note.strip(),
    )
    db.add(wo)
    db.flush()
    from . import keys   # 18.11.2026: номер крючка для ключей — сам, по кругу; все заняты — «Без ячейки»
    keys.assign(db, wo)
    db.add(WoStatusHistory(work_order_id=wo.id, from_status="", to_status="created",
                           comment=f"Приёмка · в очереди на место «{queue_for.label}»" if queue_for else "Приёмка"))
    wo.queued_for = queue_for.label if queue_for else None   # для сообщения после приёмки (в базу не пишется)
    event(db, wo, "order", f"Приёмка. {wo.complaint or ''}".strip())
    if wo.scenario == "A":
        rate = _hour_rate(db, bid)
        for name in f.work_lines()[:50]:
            db.add(WoWork(work_order_id=wo.id, name=name[:200], mechanic_id=wo.mechanic_id, pricing="hours", rate=rate,
                          approval="pending"))   # 23.11.2026: клиент ещё не согласовал
    return wo


def fill_draft(db: Session, ctx, wo: WorkOrder, f: IntakeForm):
    """25.11.2026 (брат): приёмка наряда «клиент приехал по записи» — записать то, что заполнено (можно не всё).
    Клиент и машина уже в наряде: у машины дополняем только пустое (марка, модель, год, VIN), пробег — если больше."""
    from ..permissions import MASTERS
    bid = ctx.branch.id
    v = db.get(Vehicle, wo.vehicle_id)
    if v is not None:
        v.make = v.make or f.make.strip()[:60]
        v.model = v.model or f.model.strip()[:60]
        v.year = v.year or _int(f.year)
        v.vin = v.vin or f.vin.strip().upper()[:32]
    mileage = _int(f.mileage)
    wo.mileage_in = mileage
    if v is not None and mileage and mileage >= (v.mileage or 0):
        v.mileage = mileage
    wo.complaint = f.complaint.strip()
    wo.scenario = "A" if f.scenario == "A" else "B"

    def staff(val, kind):
        u = db.get(User, _uuid(val)) if val and _uuid(val) else None
        from ..permissions import role_codes
        ok = u and u.branch_id == bid and u.active and (u.role.code in MASTERS if kind == "masters" else u.role.code in role_codes(kind))
        return u.id if ok else None

    lift = db.get(Lift, _uuid(f.lift_id)) if f.lift_id and _uuid(f.lift_id) else None
    if lift and (lift.branch_id != bid or not lift.active):
        lift = None
    queue_for = lift if lift and lift_busy(db, lift, wo) else None
    wo.partsman_id = staff(f.partsman_id, "partsman")
    wo.mechanic_id = staff(f.mechanic_id, "masters") or (lift.mechanic_id if lift else None)
    wo.lift_id = lift.id if lift and not queue_for else None
    wo.queued_for = queue_for.label if queue_for else None
    fuel = _int(f.fuel_level)
    wo.fuel_level = fuel if fuel in FUEL_LEVELS else None
    wo.intake_items = [i for i in f.intake_items if i in INTAKE_ITEMS]
    wo.intake_note = f.intake_note.strip()
    # Сценарий А — работы из приёмки (черновик: пересоздаём при каждом сохранении)
    for w in db.scalars(select(WoWork).where(WoWork.work_order_id == wo.id)).all():
        db.delete(w)
    if wo.scenario == "A":
        rate = _hour_rate(db, bid)
        for name in f.work_lines()[:50]:
            db.add(WoWork(work_order_id=wo.id, name=name[:200], mechanic_id=wo.mechanic_id, pricing="hours", rate=rate,
                          approval="pending"))


def route_after_intake(db: Session, wo: WorkOrder):
    """Сразу после приёмки: А → согласование (запчастист подбирает, менеджер ставит цены работ, потом звонит клиенту),
    Б → диагностика (если назначен слесарь).
    23.11.2026 (брат): в сценарии А работы менеджер вписал при приёмке — шаг «Работы» пройден сразу, запчастист
    подбирает (🔴 и окошко)."""
    if wo.scenario == "A" and wo.partsman_id:
        set_status(db, wo, "approve", "Сценарий А: без диагностики — подбор и согласование")
        db.flush()
        if db.scalar(select(WoWork.id).where(WoWork.work_order_id == wo.id).limit(1)):
            send_works(db, wo, None, auto=True)
    elif wo.scenario == "B" and wo.mechanic_id:
        set_status(db, wo, "diag", "Сценарий Б: на диагностику")


def paired_partsman(db: Session, manager_id, partsmen: list):
    """Запчастист «в паре» с менеджером (11.11.2026). Если их несколько — у кого меньше открытых нарядов.
    06.12.2026: главный менеджер — сам себе запчастист."""
    from ..permissions import HEAD_MANAGER
    me = next((p for p in partsmen if p.id == manager_id and p.role and p.role.code == HEAD_MANAGER), None)
    if me:
        return me
    mine = [p for p in partsmen if p.works_with_id == manager_id]
    if not mine:
        # 06.12.2026 (брат): маленькая СТО — у обычного менеджера своего запчастиста нет, подбирает главный менеджер
        heads = [p for p in partsmen if p.role and p.role.code == HEAD_MANAGER]
        return heads[0] if heads else None
    # 08.12.2026 (брат): «свой» запчастист с меньшей загрузкой — по нарядам И позициям (services/assign_load), среди всех
    from . import assign_load
    load = assign_load.partsmen(db, mine[0].branch_id, partsmen)
    return min(mine, key=lambda p: (load.get(p.id, {}).get("pct", 0), p.full_name))


# ---------- Шаги наряда и «что сделать сейчас» (11.11.2026) ----------
# 22.11.2026 (брат): подбор запчастей идёт ВНУТРИ согласования (цена клиенту — сразу с запчастями), а шаг 4 — это
# заказ у поставщика и привоз на склад. Подписи шагов — по тому, что на них на самом деле происходит.
# 23.11.2026 (брат): «Подбор и согласование» разделён на три шага — Работы (менеджер) → Подбор (запчастист) →
# Согласование (звонок клиенту). Шагов стало 8.
STEPS = [("Приём", "blue"), ("Проблемы", "purple"), ("Работы", "indigo"), ("Подбор", "yellow"), ("Согласование", "orange"),
         ("Заказ и привоз", "yellow"), ("Ремонт", "teal"), ("Выдача", "green")]
STEP_OF = {"created": 0, "diag": 1, "approve": 2, "picking": 5, "waiting": 5, "instock": 5, "work": 6,
           "ready": 7, "paid": 7, "closed": 8}
PHASE_STEP = {"works": 2, "picking": 3, "call": 4}


def step_of(wo: WorkOrder) -> int:
    if wo.status == "approve":
        return PHASE_STEP[approve_phase(wo)]
    return STEP_OF.get(wo.status, -1)


def flow(wo: WorkOrder, mech: str = "", partsman: str = "", n_find: int = 0, n_works: int = 0, n_done: int = 0,
         options_open: int = 0, on_wash: dict | None = None, again: bool = False, to_order: int = 0,
         diag_to_mgr: bool = False) -> dict:
    """Полоса шагов наверху наряда и подсказка: что сейчас сделать и кому."""
    if (wo.kind or "") == "wash":
        return _wash_flow(wo, mech, n_works, n_done)
    cur = step_of(wo)
    skip = {1} if wo.scenario == "A" and not n_find else set()   # 13.11.2026: согласование есть и в сценарии А
    if wo.works_no_parts:   # 23.11.2026: «Работы записаны — запчасти не нужны» — подбор пропущен
        skip.add(3)
    steps = [{"n": i + 1, "label": label, "color": color,
              "state": "skip" if i in skip else ("done" if i < cur else ("now" if i == cur else "todo"))}
             for i, (label, color) in enumerate(STEPS)]
    mech, partsman = mech or "слесарь", partsman or "запчастист"
    s = wo.status
    phase = approve_phase(wo)
    if s == "cancel":
        title, text, color = "Наряд отменён", wo.cancel_reason or "", "red"
    elif s == "created" and wo.scenario == "B":
        title, text, color = ("Что с машиной?", "Запишите проблемы со слов клиента — или отправьте машину слесарю на диагностику.",
                              "purple")
    elif s == "created":
        title, text, color = "Назначьте запчастиста", "Работы уже известны (без диагностики) — запчастист подберёт запчасти.", "blue"
    elif s == "diag" and diag_to_mgr:   # 23.11.2026: мастер продиктовал — проблемы вписывает менеджер
        title, text, color = ("Диагностика готова — менеджер вписывает проблемы",
                              "Мастера закончили диагностику. Менеджер вписывает проблемы с их слов и жмёт «Проблемы "
                              "записаны → согласование».", "red")
    elif s == "diag":
        title, text, color = (f"Диагностика · {mech}", "Слесарь записывает проблемы с фото. Закончит — «Диагностика готова», "
                              "и наряд придёт менеджеру на согласование.", "purple")
    # 23.11.2026 (брат): согласование по шагам — Работы (менеджер) → Подбор (запчастист) → Звонок клиенту (менеджер).
    # Новая проблема во время ремонта — тот же круг, мастера продолжают уже согласованное.
    elif s == "approve" and phase == "works":
        pre = "Новая проблема — " if again else ""
        title, text, color = (f"{pre}менеджер пишет работы" if pre else "Менеджер пишет работы",
                              ("Мастера продолжают уже согласованные работы. " if again else "Проблемы записаны. ")
                              + "Менеджер составляет работы и цены к " + ("новому" if again else "проблемам")
                              + " и жмёт «Работы записаны → на подбор»"
                              + ("" if wo.partsman_id else " (запчастист не назначен — назначьте в «Кто и где»)")
                              + ". Если запчасти не нужны — «Работы записаны — запчасти не нужны».", "indigo")
    elif s == "approve" and phase == "picking":
        title, text, color = (f"Подбор{' к новому' if again else ''} · {partsman}",
                              f"Менеджер записал работы. {partsman.capitalize()} подбирает запчасти (со склада, заказать, "
                              "варианты фирм) и жмёт «Подбор завершён» — тогда менеджер звонит клиенту.", "yellow")
    elif s == "approve":
        title, text, color = (("Новое — согласуйте с клиентом" if again else "Звоните клиенту — согласуйте"),
                              "Работы и запчасти готовы. По каждой работе и каждой запчасти — ✓ Да / ✕ Клиент отказался, "
                              "варианты фирм — «Выбрать». Когда отмечено всё, появится «Согласовал с клиентом» (блок "
                              "«Запчасти») — запчасти уйдут в заказ.",
                              "orange")
    elif s == "picking" and options_open:
        title, text, color = ("Клиент выбирает запчасти", f"Ждут выбора: {options_open}. Отметьте вариант клиента кнопкой «Выбрать».",
                              "orange")
    elif s == "picking":
        title, text, color = (f"Подбор запчастей · {partsman}", "Со склада или под заказ. Закончит — «Подбор завершён».", "orange")
    elif s == "waiting" and to_order:   # 22.11.2026: в черновике — поставщику ещё не заказано
        title, text, color = (f"Заказ запчастей · {partsman}",
                              f"Ещё не заказано у поставщика: {to_order} поз. {partsman.capitalize()} заказывает в «Моих "
                              "заказах» и ставит дату привоза.", "orange")
    elif s == "waiting":
        title, text, color = "Ждём запчасти от поставщика", "Придут на склад — наряд сам перейдёт дальше.", "orange"
    elif s == "instock":
        title, text, color = "Запчасти на складе", f"{mech.capitalize()} просит выдачу и начинает ремонт.", "teal"
    elif s == "work" and on_wash is not None:   # 20.11.2026: мастера закончили, осталась мойка
        where = (f"Моет {on_wash['who']}." if on_wash.get("who") else
                 f"В очереди мойки №{on_wash['pos']} — мойщик возьмёт по очереди." if on_wash.get("pos") else "Ждёт мойщика.")
        title, text, color = ("Ремонт закончен — машина на мойке",
                              f"Работы мастеров сделаны ({n_done} из {n_works}). {where} Помоют — наряд станет «Готов к выдаче».",
                              "teal")
    elif s == "work":
        title, text, color = f"Ремонт · {mech}", f"Выполнено работ: {n_done} из {n_works}.", "teal"
    elif s == "ready":
        title, text, color = "Машина готова", "Позвоните клиенту, примите оплату и выдайте машину.", "green"
    elif s == "paid":
        title, text, color = "Оплачено — выдайте машину", "Заполните акт выдачи в блоке «Деньги и выдача».", "green"
    else:
        title = "Выдан клиенту"
        text = wo.closed_at.astimezone().strftime("%d.%m.%Y %H:%M") if wo.closed_at else ""
        color = "green"
    tab = "main" if cur <= 1 else ("diag" if cur <= 6 else "hist")   # 23.11.2026: работы и запчасти — вкладка «diag»
    return {"steps": steps, "cur": cur, "title": title, "text": text, "color": color, "tab": tab}


def stage_label(db: Session, o: WorkOrder, mech: str = "", partsman: str = "", prog: dict | None = None,
                viewer=None) -> str:
    """23.11.2026 (брат): подпись на плашке наряда — чья очередь и что сделать («Менеджер: согласовать с клиентом»,
    «Подбор · Савчук», «Ждём запчасти · 24.11 к 14:00»). Пусто — показать обычное название этапа."""
    if (o.kind or "") == "wash" or o.status in ("closed", "cancel"):
        return ""
    s = o.status
    if o.intake_pending:   # 25.11.2026 (брат): приехал по записи — сначала оформить приёмку
        return "Клиент приехал — оформить приёмку"
    if s == "created":
        return "Менеджер: назначить запчастиста" if o.scenario == "A" else "Менеджер: проблемы или на диагностику"
    if s == "diag":
        from . import handover as hsvc
        state = hsvc.diag_state(db, o)
        if o.problems_by_manager and all(x["done"] for x in state):
            return "Менеджер: вписать проблемы"
        left = [x["user"].short_name for x in state if not x["done"] and x["user"]]   # кого ещё ждём
        who = ", ".join(left) or mech
        return f"Диагностика · {who}" if who else "Диагностика"
    if s == "approve":   # 23.11.2026 (брат): по шагам — Работы → Подбор → Звонок
        again = approve_round(db, o)["again"]
        phase = approve_phase(o)
        if phase == "works":
            return "Новое: менеджер вписывает работы" if again else "Менеджер: вписать работы"
        if phase == "picking":
            return f"Подбор к новому · {partsman}" if again else f"Подбор · {partsman}"
        return "Новое: согласовать с клиентом" if again else "Менеджер: согласовать с клиентом"
    if s == "picking":
        return f"Подбор · {partsman}" if partsman else "Подбор запчастей"
    if s in ("waiting", "instock", "work"):
        # 23.11.2026 (брат, наряд 25): выдали запчасти / инструмент — пока мастер не нажал «Получил», это первое дело
        from ..models import ToolRequest
        from . import receipt
        who = set()
        for r in receipt.unreceived(db, o.id):
            who |= receipt.owners(db, o, r)
        who |= set(db.scalars(select(ToolRequest.user_id).where(
            ToolRequest.work_order_id == o.id, ToolRequest.kind == "issue", ToolRequest.status == "done",
            ToolRequest.received_at.is_(None))))
        # 24.11.2026 (брат, наряд 23): первым — дело того, кто смотрит. Мастеру — «Подтвердить получение» (если это он),
        # остальным — «Пришли запчасти — запросить выдачу», если в наряде пришло и выдачу не просили
        from .notify import arrived_parts
        recv = ""
        if who:
            names = [u.short_name for u in db.scalars(select(User).where(User.id.in_(who)))]
            recv = "Подтвердить получение · " + ", ".join(sorted(names))
        if recv and viewer is not None and viewer.id in who:
            return recv
        if arrived_parts(db, o.branch_id, None, "ask", wo_id=o.id):
            return "Пришли запчасти — запросить выдачу"
        if recv:
            return recv
    if s == "waiting":
        from ..models import Purchase, PurchaseLine, WoPart
        from . import stock as ssvc
        part_ids = [p for p in db.scalars(select(WoPart.id).where(WoPart.work_order_id == o.id, WoPart.status == "ordered"))]
        if ssvc.draft_part_ids(db, part_ids):
            return "Запчастист: заказать"
        ps = db.scalars(select(Purchase).join(PurchaseLine, PurchaseLine.purchase_id == Purchase.id).where(
            PurchaseLine.wo_part_id.in_(part_ids), Purchase.status.in_(("ordered", "partial")))).all() if part_ids else []
        dated = sorted((p for p in ps if p.expected_on), key=lambda p: ssvc.expected_dt(p), reverse=True)
        if dated:
            late = any(ssvc.is_late(p) for p in ps)
            return f"Ждём запчасти · {ssvc.expected_label(dated[0])}" + (" — опаздывает" if late else "")
        return "Ждём запчасти · срок не указан" if ps else "Ждём запчасти"
    if s == "instock":
        return "На складе — выдать мастеру"
    if s == "work":
        t = f" {prog['done']} из {prog['total']}" if prog and prog.get("total") else ""
        return f"В работе · {mech}{t}" if mech else f"В работе{t}"
    if s == "ready":
        return "Готово — позвонить, оплата"
    if s == "paid":
        return "Оплачено — выдать авто"
    return ""


WASH_STEPS = [("Приём", "blue"), ("Мойка", "teal"), ("Выдача", "green")]
WASH_STEP_OF = {"created": 0, "work": 1, "ready": 2, "paid": 2, "closed": 3}


def _wash_flow(wo: WorkOrder, mech: str, n_works: int, n_done: int) -> dict:
    """Быстрый наряд мойки (18.11.2026): шаги «Приём → Мойка → Выдача», без диагностики и запчастей."""
    cur = WASH_STEP_OF.get(wo.status, -1)
    steps = [{"n": i + 1, "label": label, "color": color,
              "state": "done" if i < cur else ("now" if i == cur else "todo")} for i, (label, color) in enumerate(WASH_STEPS)]
    s = wo.status
    if s == "cancel":
        title, text, color = "Наряд отменён", wo.cancel_reason or "", "red"
    elif s == "work" and not n_done and not mech:
        title, text, color = "В очереди на мойку", "Мойщик возьмёт машину кнопкой «Взять следующую».", "teal"
    elif s == "work":
        title, text, color = f"Мойка · {mech or 'мойщик'}", f"Готово услуг: {n_done} из {n_works}.", "teal"
    elif s == "ready":
        title, text, color = "Машина помыта", "Позвоните клиенту, примите оплату и выдайте машину.", "green"
    elif s == "paid":
        title, text, color = "Оплачено — выдайте машину", "Блок «Деньги и выдача».", "green"
    else:
        title = "Выдан клиенту"
        text = wo.closed_at.astimezone().strftime("%d.%m.%Y %H:%M") if wo.closed_at else ""
        color = "green"
    return {"steps": steps, "cur": cur, "title": title, "text": text, "color": color,
            "tab": "diag" if cur <= 1 else "hist", "wash": True}


def reopen(db: Session, wo: WorkOrder) -> str:
    """Открыть заново закрытый / отменённый наряд (по одобренному запросу). Возвращает новый статус.
    Выданный: → «Готово» — можно добавить работы, оформить возврат, снова выдать; невыплаченная зарплата по нему
    снимается и начислится заново при оплате. Отменённый: → туда, где остановились (запчасти подбираются заново)."""
    from ..models import WoPart
    from ..models.orders import PART_OFF
    if wo.status == "closed":
        from . import payroll
        payroll.cancel_for_order(db, wo)
        to = "ready"
        wo.closed_at = None
    else:
        prev = db.scalar(select(WoStatusHistory.from_status).where(WoStatusHistory.work_order_id == wo.id,
                                                                   WoStatusHistory.to_status == "cancel")
                         .order_by(WoStatusHistory.created_at.desc()).limit(1)) or "created"
        parts = db.scalars(select(WoPart).where(WoPart.work_order_id == wo.id, WoPart.status.notin_(PART_OFF))).all()
        works = db.scalars(select(WoWork).where(WoWork.work_order_id == wo.id)).all()
        if prev in ("created", "diag", "approve"):
            to = prev
        elif parts:
            to = "picking"
        elif works and all(w.status == "done" for w in works):
            to = "ready"
        elif works:
            to = "work"
        else:
            to = "created"
        wo.cancel_reason = ""
    set_status(db, wo, to, "Открыт заново по запросу")
    event(db, wo, "status", "Наряд открыт заново")
    return to


# ---------- Хронология клиента ----------
def event(db: Session, wo: WorkOrder | None, kind: str, text: str = "", client_id=None, vehicle_id=None,
          finding=None, urgency: str = ""):
    """Запись в карту клиента. Всё важное по клиенту пишется сюда (см. BRIEF 8а)."""
    from ..models import ClientEvent
    db.add(ClientEvent(client_id=client_id or wo.client_id, vehicle_id=vehicle_id or (wo.vehicle_id if wo else None),
                       work_order_id=wo.id if wo else None, finding_id=finding.id if finding else None,
                       kind=kind, text=text[:1000], urgency=urgency))


# ---------- Диагностика и согласование ----------
def add_finding(db: Session, wo: WorkOrder, text: str, urgency: str):
    from ..models import WoFinding
    from ..models.orders import URGENCY
    f = WoFinding(work_order_id=wo.id, text=text.strip()[:2000], urgency=urgency if urgency in URGENCY else "soon")
    db.add(f)
    db.flush()
    return f


def finish_diagnosis(db: Session, wo: WorkOrder, n_findings: int, user=None):
    """Слесарь закончил диагностику (или нашёл новое во время работы) → на согласование.
    23.11.2026 (брат): первый шаг согласования — менеджер пишет работы (🔴 и окошко «Впишите работы»)."""
    note = f"Найдено проблем: {n_findings}" if n_findings else "Проблем не найдено"
    set_status(db, wo, "approve", note)
    event(db, wo, "status", f"Диагностика завершена. {note}")
    notify_works_todo(db, wo, user)


# ---------- Согласование по шагам (23.11.2026, брат): Работы → Подбор → Звонок клиенту ----------
def approve_phase(wo: WorkOrder) -> str:
    """Шаг внутри «Согласования»: works — менеджер пишет работы и цены; picking — запчастист подбирает; call —
    менеджер звонит клиенту и согласует каждую работу. Не на согласовании — ''."""
    if wo.status != "approve":
        return ""
    if not wo.works_sent_at:
        return "works"
    if wo.partsman_id and not wo.works_no_parts and not wo.picked_at:
        return "picking"
    return "call"


def new_work_approval(wo: WorkOrder) -> str:
    """Работа, добавленная до согласования с клиентом, ждёт его ответа; после — сразу «да» (мойка — всегда «да»)."""
    return "pending" if wo.status in ("created", "diag", "approve") and (wo.kind or "") != "wash" else "yes"


def round_works(db: Session, wo: WorkOrder) -> list:
    """Работы текущего круга согласования: обычно все, а если новая проблема во время ремонта — только новые."""
    works = db.scalars(select(WoWork).where(WoWork.work_order_id == wo.id).order_by(WoWork.created_at)).all()
    r = approve_round(db, wo)
    if r["again"] and r["entered"]:
        return [w for w in works if w.created_at and w.created_at >= r["entered"]]
    return list(works)


def new_since(db: Session, wo: WorkOrder):
    """С какого момента работы и запчасти — «Новое» (новая проблема во время ремонта): время последнего возврата
    наряда на согласование из ремонта. Не было такого — None. В документах и базе это обычный общий список."""
    h = db.scalar(select(WoStatusHistory).where(WoStatusHistory.work_order_id == wo.id, WoStatusHistory.to_status == "approve",
                                                WoStatusHistory.from_status.in_(AGAIN_FROM))
                  .order_by(WoStatusHistory.created_at.desc()).limit(1))
    return h.created_at if h else None


PART_GONE = ("returned", "archived")


def round_parts(db: Session, wo: WorkOrder) -> list:
    """25.11.2026 (брат): запчасти текущего круга согласования — обычно все, а если новая проблема во время ремонта —
    только новые (старые клиент уже согласовал)."""
    from ..models import WoPart
    parts = db.scalars(select(WoPart).where(WoPart.work_order_id == wo.id, WoPart.status.notin_(PART_GONE))
                       .order_by(WoPart.created_at)).all()
    r = approve_round(db, wo)
    if r["again"] and r["entered"]:
        return [p for p in parts if p.created_at and p.created_at >= r["entered"]]
    return list(parts)


def part_groups(parts) -> dict:
    """Варианты на выбор: {группа: [детали]} (только группы, где 2+ варианта или есть статус option/declined)."""
    g: dict = {}
    for p in parts:
        if p.option_group:
            g.setdefault(p.option_group, []).append(p)
    return g


def group_open(items) -> bool:
    """Клиент ещё не выбрал вариант и не отказался от всех."""
    return all(p.status == "option" for p in items) and not any(p.approval == "no" for p in items)


def approval_left(db: Session, wo: WorkOrder) -> dict:
    """25.11.2026 (брат, наряд 39): что ещё не отмечено на шаге «Звонок клиенту». «Согласовал с клиентом» появляется,
    когда всё по нулям: works — работы без «Да / Нет», parts — запчасти без «Да / Нет», groups — варианты без выбора."""
    works = [w for w in round_works(db, wo) if w.approval == "pending"]
    parts = round_parts(db, wo)
    groups = [items[0].name for items in part_groups(parts).values() if group_open(items)]
    plain = [p for p in parts if not p.option_group and p.approval == "pending"]
    return {"works": len(works), "parts": [p.name for p in plain], "groups": groups,
            "n": len(works) + len(plain) + len(groups), "n_parts": len(plain) + len(groups),
            "has_parts": bool(parts)}


def refuse_parts_on_approval(db: Session, wo: WorkOrder, user_id=None) -> int:
    """«Согласовал с клиентом»: запчасти «✕ Клиент отказался» и группы «отказался от всех» → архив наряда (в счёт и
    бумаги не идут) + в карту клиента «Отказался от запчастей» (kind part_refused). Невыбранный вариант — не отказ."""
    from ..models import PartCatalog
    from . import stock as ssvc
    n, seen = 0, set()
    for p in round_parts(db, wo):
        if p.approval != "no":
            continue
        group_all = bool(p.option_group) and p.status in ("option", "declined")
        c = db.get(PartCatalog, p.catalog_id) if p.catalog_id else None
        ssvc.archive_part(db, p, user_id, tell=False)
        p.refuse_reason = p.refuse_reason or "Клиент отказался при согласовании"
        if group_all:
            if p.option_group in seen:
                continue   # «отказался от всех вариантов» — одна строка на группу
            seen.add(p.option_group)
            text = f"{p.name} (все варианты)"
        else:
            q = p.qty.normalize() if p.qty else 1
            text = f"{p.name}{' · ' + c.brand if c and c.brand else ''} · {q:f} шт"
        event(db, wo, "part_refused", f"{text} · наряд №{wo.number[-6:].lstrip('0')}")
        n += 1
    db.flush()
    return n


def fill_parts_pending(db: Session):
    """Один раз (25.11.2026): наряды на согласовании — их запчасти текущего круга ждут ответа клиента."""
    from ..db import current_branch_id
    from ..models import Branch
    from . import settings as st
    for br in db.scalars(select(Branch)):
        if st.get(db, br.id, "grants_once").get("approve.parts_pending"):
            continue
        current_branch_id.set(br.id)
        for wo in db.scalars(select(WorkOrder).where(WorkOrder.branch_id == br.id,
                                                     WorkOrder.status.in_(("created", "diag", "approve")))):
            if (wo.kind or "") == "wash":
                continue
            for p in round_parts(db, wo):
                if p.status not in ("declined",):
                    p.approval = "pending"
        st.put(db, br.id, "grants_once", {"approve.parts_pending": True})
    db.commit()


def notify_works_todo(db: Session, wo: WorkOrder, user=None):
    """Наряд пришёл на шаг «Работы» — менеджеру окошко «Впишите работы» (если это сделал не он сам)."""
    from . import notify
    notify.send(db, [wo.manager_id], "works_todo", f"Впишите работы и цены · {wo.number}",
                f"{notify.car(db, wo)} · проблемы записаны — составьте работы и отправьте запчастисту на подбор",
                f"/orders/{wo.id}#works", wo, skip=user.id if user else None)


def send_works(db: Session, wo: WorkOrder, user, no_parts: bool = False, auto: bool = False) -> str:
    """«Работы записаны → на подбор» (или «— запчасти не нужны»). Запчастисту 🔴 и окошко «Подберите запчасти».
    Ошибка — текст, иначе ''."""
    from ..db import now
    if no_parts and can_skip_picking(db, wo):
        # 08.12.2026 (брат): работы ушли на подбор сами (приёмка без диагностики), а деталей не нужно — пока запчастист
        # ничего не добавил, менеджер отменяет подбор: шаг «Подбор» пропускается, запчастисту — «Подбирать не нужно»
        wo.works_no_parts = True
        event(db, wo, "status", "Запчасти не нужны — подбор отменён (запчастист ещё ничего не добавил)")
        if wo.partsman_id:
            from . import notify
            notify.send(db, [wo.partsman_id], "works_no_parts", f"Подбирать не нужно · {wo.number}",
                        f"{notify.car(db, wo)} · менеджер отметил: запчасти не нужны", f"/orders/{wo.id}", wo,
                        skip=user.id if user else None)
        db.flush()
        return ""
    if wo.status != "approve" or wo.works_sent_at:
        return "Работы уже отправлены на подбор"
    r = approve_round(db, wo)
    if not round_works(db, wo) and not r["again"]:
        return "Добавьте хотя бы одну работу — что будем делать и за сколько"
    if not no_parts and not wo.partsman_id:
        return ("Запчастист не назначен — назначьте его в «Кто и где» или нажмите «Работы записаны — запчасти не нужны»")
    wo.works_sent_at, wo.works_sent_by, wo.works_no_parts = now(), user.id if user else None, bool(no_parts)
    who = user.short_name if user else "менеджер"
    event(db, wo, "status", "Работы записаны" + (" — запчасти не нужны" if no_parts else " — на подбор запчастей"))
    if not no_parts:
        from . import notify
        n = len(round_works(db, wo))
        notify.send(db, [wo.partsman_id], "works_sent", f"Подберите запчасти · {wo.number}",
                    f"{notify.car(db, wo)} · работ: {n} · записал {who}", f"/orders/{wo.id}#parts", wo,
                    skip=user.id if user else None)
    db.flush()
    return ""


def can_skip_picking(db: Session, wo: WorkOrder) -> bool:
    """Работы уже на подборе, запчастист ещё не завершил и в этом круге ничего не добавил — можно «запчасти не нужны»."""
    return (wo.status == "approve" and bool(wo.works_sent_at) and not wo.works_no_parts and not wo.picked_at
            and not round_parts(db, wo))


def fill_works_sent(db: Session):
    """Один раз (23.11.2026): наряды, которые уже были на согласовании, — шаг «Работы» считаем пройденным, работы
    текущего круга ждут ответа клиента (менеджер отметит «Да / Нет» по работам)."""
    from ..db import current_branch_id, now
    from ..models import Branch
    from . import settings as st
    for br in db.scalars(select(Branch)):
        if st.get(db, br.id, "grants_once").get("approve.works_steps"):
            continue
        current_branch_id.set(br.id)
        for wo in db.scalars(select(WorkOrder).where(WorkOrder.branch_id == br.id, WorkOrder.status == "approve")):
            ws = round_works(db, wo)
            if ws:
                wo.works_sent_at = wo.works_sent_at or now()
                for w in ws:
                    w.approval = "pending"
        for w in db.scalars(select(WoWork).join(WorkOrder, WorkOrder.id == WoWork.work_order_id).where(
                WorkOrder.branch_id == br.id, WorkOrder.status.in_(("created", "diag")))):
            w.approval = "pending"
        st.put(db, br.id, "grants_once", {"approve.works_steps": True})
    db.commit()


def new_problem_notify(db: Session, wo: WorkOrder, f, user):
    """23.11.2026 (брат): после согласования нашли новое — круг заново: Работы → Подбор → Звонок. Сейчас — менеджеру
    «Впишите работы к новому» (запчастисту — 🟠 «скоро подбор», окошко придёт, когда менеджер отправит работы)."""
    from . import notify
    car = notify.car(db, wo)
    notify.send(db, [wo.manager_id], "new_problem", f"Новая проблема — впишите работы · {wo.number}",
                f"{car} · «{f.text[:120]}» · записал(а) {user.short_name}", f"/orders/{wo.id}#works", wo, skip=user.id)


def work_for_finding(db: Session, wo: WorkOrder, f, yes: bool):
    """13.11.2026 (брат): «✓ Да» по проблеме — сразу работа в наряде (менеджер ставит цену и мастера, пока запчастист
    подбирает); «✕ Нет» — работа убирается, если её ещё не начинали."""
    w = db.scalar(select(WoWork).where(WoWork.work_order_id == wo.id, WoWork.finding_id == f.id))
    if yes and w is None:
        db.add(WoWork(work_order_id=wo.id, finding_id=f.id, name=f.text[:200], mechanic_id=wo.mechanic_id,
                      pricing="hours", rate=_hour_rate(db, wo.branch_id), approval=new_work_approval(wo)))
    elif not yes and w is not None and w.status == "todo" and not w.done_by:
        from ..models import WoPart
        for p in db.scalars(select(WoPart).where(WoPart.wo_work_id == w.id)):
            p.wo_work_id = None
        db.delete(w)
    db.flush()


def duplicate_parts(db: Session, wo: WorkOrder) -> list[dict]:
    """19.11.2026 (брат): одна и та же деталь в наряде несколько раз (как в наряде 39: колодки TRW со склада + Jurid +
    Toyota) — перед «Согласовал с клиентом» спрашиваем, берёт ли клиент все. [{name, items: [«TRW · на складе», …]}]."""
    from ..models import PartCatalog, WoPart
    from ..models.orders import PART_OFF
    parts = [p for p in db.scalars(select(WoPart).where(WoPart.work_order_id == wo.id, WoPart.status.notin_(PART_OFF)))
             if p.approval != "no"]   # 25.11.2026: от чего клиент уже отказался — не дубль
    groups: dict = {}
    for p in parts:
        groups.setdefault(" ".join((p.name or "").lower().replace("ё", "е").split()), []).append(p)
    out = []
    for items in groups.values():
        if len(items) < 2:
            continue
        labels = []
        for p in items:
            c = db.get(PartCatalog, p.catalog_id) if p.catalog_id else None
            where = "на складе" if p.status == "reserved" else "под заказ"
            labels.append(f"{c.brand if c and c.brand else 'без бренда'} · {where}")
        out.append({"name": items[0].name, "items": labels})
    return out


def finish_approval(db: Session, wo: WorkOrder, no_parts: bool = False, dups_ok: bool = False) -> str:
    """«Согласовал с клиентом» (13.11.2026, брат): работы и запчасти — разом, после того как запчастист закончил подбор.
    Только теперь запчасти заказываются. Возвращает текст ошибки или ''.
    23.11.2026 (брат): клиент согласует РАБОТЫ (✓ Да / ✕ Нет у каждой), проблемы — только запись диагностики.
    «Нет» → работа уходит в рекомендации карты клиента. Шаги: сначала «Работы записаны», потом «Подбор завершён»
    (или «запчасти не нужны»), потом звонок. no_parts — старая кнопка «Согласовал — запчасти не нужны»."""
    from ..models import WoFinding, WoPart
    if no_parts and wo.status == "approve" and not wo.works_sent_at:
        err = send_works(db, wo, None, no_parts=True)
        if err:
            return err
    if not wo.works_sent_at:
        return "Сначала впишите работы и нажмите «Работы записаны → на подбор»"
    if approve_phase(wo) == "picking" and not no_parts:
        return "Запчастист ещё не закончил подбор — дождитесь «Подбор завершён»"
    all_works = db.scalars(select(WoWork).where(WoWork.work_order_id == wo.id)).all()
    if any(w.approval == "pending" for w in all_works):
        return "Отметьте по каждой работе: клиент согласен (✓ Да) или отказался (✕ Нет)"
    left = approval_left(db, wo)   # 25.11.2026 (брат, наряд 39): запчасти — тоже «Да / Нет», варианты — выбрать
    if left["groups"]:
        return (f"Клиент ещё не выбрал вариант: «{'», «'.join(left['groups'])}» — нажмите «Выбрать» у нужной фирмы "
                "или «Клиент отказался от всех вариантов»")
    if left["parts"]:
        return f"Отметьте по каждой запчасти: клиент берёт (✓ Да) или отказался (✕ Нет) — осталось {len(left['parts'])}"
    this_round = round_works(db, wo)
    yes = [w for w in this_round if w.approval == "yes"]
    no = [w for w in this_round if w.approval == "no"]
    parts = db.scalars(select(WoPart).where(WoPart.work_order_id == wo.id,
                                            WoPart.status.notin_(("returned", "declined", "archived")))).all()
    summary = f"Согласовано работ: {len(yes)}, отказ: {len(no)}"
    r = approve_round(db, wo)
    prev, entered, again = r["prev"], r["entered"], r["again"]
    fresh = [p for p in parts if p.status in ("need", "option") or (entered and p.created_at >= entered)]
    works = [w for w in all_works if w.approval != "no"]
    if (works or parts) and not (again and not yes and not fresh):
        if not wo.partsman_id and parts:
            return "Назначьте запчастиста — согласованное уйдёт ему в заказ"
    if works and not dups_ok and not (again and not yes and not fresh):   # 19.11.2026: клиент точно берёт все?
        d = duplicate_parts(db, wo)
        if d:
            return (f"«{d[0]['name']}» в наряде {len(d[0]['items'])} раза ({', '.join(d[0]['items'])}). "
                    "Если клиент берёт все — отметьте «Да, клиент берёт все», иначе уберите лишнее")
    # Ошибок нет — отказанные запчасти в архив наряда и в карту клиента; работы — в рекомендации
    if refuse_parts_on_approval(db, wo):
        parts = [p for p in parts if p.status not in ("returned", "declined", "archived")]
        fresh = [p for p in parts if p.status in ("need", "option") or (entered and p.created_at >= entered)]
    findings ={f.id: f for f in db.scalars(select(WoFinding).where(WoFinding.work_order_id == wo.id))}
    for w in no:
        f = findings.get(w.finding_id)
        event(db, wo, "recommendation", w.name, finding=f, urgency=f.urgency if f else "")
        if w.status == "todo" and not w.done_by:
            for p in db.scalars(select(WoPart).where(WoPart.wo_work_id == w.id)):
                p.wo_work_id = None
            db.delete(w)
    db.flush()
    works = db.scalars(select(WoWork).where(WoWork.work_order_id == wo.id)).all()
    # 12.11.2026 (живой прогон): новая находка во время ремонта, клиент от неё отказался — машина возвращается туда,
    # где была (обычно «В работе»), а не в подбор: иначе мастер не может закончить работы.
    if again and not yes and not fresh:
        event(db, wo, "approval", summary)
        back = "ready" if prev == "work" and works and all(w.status == "done" for w in works) else prev
        set_status(db, wo, back, summary + ". Новое не согласовано — продолжаем, где остановились")
        if back == "ready":   # 22.11.2026: всё уже оплачено заранее — сразу «Оплачено» (как после последней работы)
            from . import money
            money.mark_paid_if_settled(db, wo)
        return ""
    event(db, wo, "approval", summary)
    if not works:
        from . import stock as ssvc
        for p in parts:   # клиент отказался от всего — подобранное в архив (резерв снимается)
            ssvc.archive_part(db, p, None)
        set_status(db, wo, "ready", summary + ". Ремонт не нужен или клиент отказался")
        return ""
    from . import stock as ssvc
    set_status(db, wo, "picking", summary + ". Согласовано с клиентом — запчасти в заказ")
    err = ssvc.after_approval(db, wo)
    if not err:   # 23.11.2026 (брат): кладовщику — «Подготовьте к выдаче» то, что лежит в резерве под наряд
        from . import keeper_watch
        keeper_watch.notify_prepare(db, wo)
    return err


# ---------- Выполнение работ (полоска на карточке машины) ----------
def progress_level(done: int, total: int) -> str:
    """23.11.2026 (брат): цвет полоски «Запчасти» / «Работы». none — нечего считать (0 из 0, серая пустая),
    empty — ничего ещё нет / не начато (серая пустая), zero — меньше половины (красная), part — половина и больше
    (оранжевая), all — всё (зелёная)."""
    if not total:
        return "none"
    if not done:
        return "empty"
    if done >= total:
        return "all"
    return "part" if done * 2 >= total else "zero"


def work_progress(db: Session, order_ids) -> dict:
    """{наряд: {"done": n, "total": n, "pct": 0..100, "level": none/zero/part/all}}.
    zero — ничего не сделано (красный), part — частично (оранжевый), all — всё готово (зелёный)."""
    from sqlalchemy import func
    ids = [i for i in order_ids if i]
    out = {i: {"done": 0, "total": 0, "pct": 0, "level": "none"} for i in ids}
    if not ids:
        return out
    rows = db.execute(select(WoWork.work_order_id, WoWork.status, func.count()).where(WoWork.work_order_id.in_(ids))
                      .group_by(WoWork.work_order_id, WoWork.status)).all()
    for oid, status, n in rows:
        out[oid]["total"] += n
        if status == "done":
            out[oid]["done"] += n
    for p in out.values():
        if p["total"]:
            p["pct"] = round(100 * p["done"] / p["total"])
            p["level"] = progress_level(p["done"], p["total"])
    return out


def parts_progress(db: Session, order_ids) -> dict:
    """23.11.2026 (брат): полоска «Запчасти» на плитке наряда — сколько деталей уже у нас (на складе в резерве, выдана
    или установлена) из всех деталей наряда (варианты, «не выбран», архив, возврат не считаются). Формат — как у работ."""
    from sqlalchemy import func
    from ..models import WoPart
    from ..models.orders import PART_OFF
    ids = [i for i in order_ids if i]
    out = {i: {"done": 0, "total": 0, "pct": 0, "level": "none"} for i in ids}
    if not ids:
        return out
    rows = db.execute(select(WoPart.work_order_id, WoPart.status, func.count()).where(
        WoPart.work_order_id.in_(ids), WoPart.status.not_in(PART_OFF)).group_by(WoPart.work_order_id, WoPart.status)).all()
    for oid, status, n in rows:
        out[oid]["total"] += n
        if status in ("reserved", "issued", "installed"):
            out[oid]["done"] += n
    for p in out.values():
        if p["total"]:
            p["pct"] = round(100 * p["done"] / p["total"])
            p["level"] = progress_level(p["done"], p["total"])
    return out


def master_done_orders(db: Session, branch_id, user) -> list:
    """20.11.2026 (брат, наряд 20): открытые наряды, где у мастера есть работы и ВСЕ они сделаны, а машина ещё у нас
    (ждёт мойки, другого мастера или выдачи). У мастера — плитка «Сделал», из «В работе» уходят."""
    rows = db.execute(select(WoWork.work_order_id, WoWork.status).join(WorkOrder, WorkOrder.id == WoWork.work_order_id).where(
        WorkOrder.branch_id == branch_id, WorkOrder.status.in_(("picking", "waiting", "instock", "work")),
        or_(WoWork.mechanic_id == user.id, (WoWork.mechanic_id.is_(None)) & (WorkOrder.mechanic_id == user.id)))).all()
    by = {}
    for wid, st_ in rows:
        by.setdefault(wid, []).append(st_)
    return [wid for wid, sts in by.items() if all(s == "done" for s in sts)]
