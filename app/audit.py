"""Автоматический журнал действий.

Перед каждой записью в БД смотрим, какие строки создаются, меняются и удаляются,
и пишем это в audit_log. Тут же проставляем created_by и branch_id,
чтобы не делать это вручную в каждом экране.
"""
import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import event, inspect
from sqlalchemy.orm import Session

from .db import Entity, acting_admin_id, current_branch_id, current_user_id
from .models import AuditLog

# Эти поля в журнал не пишем (только отметку, что поменялись)
SECRET_FIELDS = {"password_hash", "pin_hash"}
SKIP_FIELDS = {"updated_at", "created_at", "activity_at", "activity_by"}

# 18.11.2026: изменения в этих таблицах — «действие по наряду»: у наряда обновляется activity_at (плитки — свежие сверху)
ORDER_TABLES = {"wo_works", "wo_parts", "wo_findings", "wo_photos", "payments", "issue_requests", "order_messages",
                "order_masters", "order_handovers", "tool_requests", "chem_requests", "wash_queue_requests", "part_leftovers"}
# номер крючка ставит программа сама — это не действие человека; место в очереди мойки (19.11.2026) переписывается у всех
# машин сразу, когда менеджер двигает одну, — свежесть остальных нарядов от этого не меняется
NOT_ACTION = {"key_slot", "queue_rank"}


def _touch_orders(session: Session):
    """Наряды, по которым в этой записи что-то поменялось, — время последнего действия = сейчас."""
    from .db import now
    from .models import WorkOrder
    ids = set()
    for obj in [*session.new, *session.dirty, *session.deleted]:
        if not isinstance(obj, Entity) or isinstance(obj, AuditLog):
            continue
        if isinstance(obj, WorkOrder):
            if obj in session.new:
                continue   # новый наряд — activity_at по умолчанию
            st = inspect(obj)
            if any(a.history.has_changes() for a in st.attrs if a.key not in SKIP_FIELDS and a.key not in NOT_ACTION
                   and hasattr(obj.__table__.c, a.key)):
                ids.add(obj.id)
        elif obj.__tablename__ in ORDER_TABLES:
            wid = getattr(obj, "work_order_id", None)
            if wid:
                ids.add(wid)
    if not ids:
        return
    t, uid = now(), current_user_id.get()
    with session.no_autoflush:
        for wid in ids:
            wo = session.get(WorkOrder, wid)
            if wo is not None:
                wo.activity_at, wo.activity_by = t, uid


def _sync_appointments(session: Session):
    """29.11.2026 (брат, Tucson АХ3354КО): запись клиента идёт за ведущим мастером наряда. Записали к мотористу, а при
    приёмке (или передачей) мастером наряда стал другой — запись переходит к нему (у него 🟣 «Новые записи»), иначе у
    моториста висело «Приехали — начните работу» с «Открыть наряд» → «Нет доступа». Где бы мастера ни меняли."""
    from .models import Appointment, WorkOrder
    pairs = []   # (наряд, мастер) — сменился мастер наряда или запись привязали к наряду
    for obj in [*session.new, *session.dirty]:
        if isinstance(obj, WorkOrder) and obj not in session.new and inspect(obj).attrs.mechanic_id.history.has_changes():
            pairs.append((obj.id, obj.mechanic_id))
        elif isinstance(obj, Appointment) and obj.work_order_id and inspect(obj).attrs.work_order_id.history.has_changes():
            with session.no_autoflush:
                wo = session.get(WorkOrder, obj.work_order_id)
            if wo is not None:
                pairs.append((wo.id, wo.mechanic_id))
    if not pairs:
        return
    from sqlalchemy import select
    from .models import OrderMaster, WoWork
    with session.no_autoflush:
        for wid, mid in pairs:
            if not mid:
                continue   # мастер ещё не назначен — запись оставляем как была
            extra = set(session.scalars(select(OrderMaster.user_id).where(OrderMaster.work_order_id == wid,
                                                                          OrderMaster.active.is_(True))))
            extra |= {o.user_id for o in session.new if isinstance(o, OrderMaster) and o.work_order_id == wid
                      and o.active is not False}   # новая строка: active ещё None (значение по умолчанию — при записи)
            extra |= set(session.scalars(select(WoWork.mechanic_id).where(WoWork.work_order_id == wid,
                                                                          WoWork.mechanic_id.is_not(None))))
            appts = [*session.scalars(select(Appointment).where(Appointment.work_order_id == wid)),
                     *(a for a in session.new if isinstance(a, Appointment) and a.work_order_id == wid)]
            for a in appts:
                # мастер записи остался в наряде (добавленный мастер — детейлер, электрик) — запись его
                if a.mechanic_id != mid and a.mechanic_id not in extra:
                    a.mechanic_id = mid


def _val(v):
    if isinstance(v, (uuid.UUID, Decimal)):
        return str(v)
    if isinstance(v, (datetime, date)):
        return v.isoformat()
    return v


def _snapshot(obj) -> dict:
    out = {}
    for col in obj.__table__.columns:
        if col.key in SKIP_FIELDS:
            continue
        v = getattr(obj, col.key, None)
        out[col.key] = "•••" if col.key in SECRET_FIELDS and v else _val(v)
    return out


def write(session: Session, table: str, record_id, action: str, changes: dict | None = None):
    """Ручная запись в журнал (вход/выход и т.п.)."""
    session.add(AuditLog(table=table, record_id=str(record_id), action=action, changes=changes or {},
                         via_admin_id=acting_admin_id.get()))


@event.listens_for(Session, "before_flush")
def _before_flush(session: Session, flush_context, instances):
    uid = current_user_id.get()
    bid = current_branch_id.get()
    logs = []
    _touch_orders(session)
    _sync_appointments(session)
    if session.new or session.dirty or session.deleted:
        # 27.11.2026: что-то изменилось — дела сотрудников у руководства пересчитать (кэш кружков)
        from .services import badges as _bd
        _bd._CACHE.clear()

    for obj in list(session.new):
        if not isinstance(obj, Entity):
            continue
        if obj.id is None:
            obj.id = uuid.uuid4()
        if getattr(obj, "created_by", None) is None and uid:
            obj.created_by = uid
        if getattr(obj, "branch_id", None) is None and bid:
            obj.branch_id = bid
        if isinstance(obj, AuditLog):
            continue
        logs.append(AuditLog(table=obj.__tablename__, record_id=str(obj.id), action="create",
                             changes=_snapshot(obj)))

    for obj in list(session.dirty):
        if not isinstance(obj, Entity) or isinstance(obj, AuditLog) or not session.is_modified(obj):
            continue
        diff = {}
        for attr in inspect(obj).attrs:
            if attr.key in SKIP_FIELDS or not hasattr(obj.__table__.c, attr.key):
                continue
            h = attr.history
            if h.has_changes():
                old = h.deleted[0] if h.deleted else None
                new = h.added[0] if h.added else None
                if attr.key in SECRET_FIELDS:
                    diff[attr.key] = ["•••", "••• (изменён)"]
                else:
                    diff[attr.key] = [_val(old), _val(new)]
        if diff:
            logs.append(AuditLog(table=obj.__tablename__, record_id=str(obj.id), action="update", changes=diff))

    for obj in list(session.deleted):
        if isinstance(obj, Entity) and not isinstance(obj, AuditLog):
            logs.append(AuditLog(table=obj.__tablename__, record_id=str(obj.id), action="delete",
                                 changes=_snapshot(obj)))

    via = acting_admin_id.get()
    for log in logs:
        log.id = uuid.uuid4()
        log.created_by = uid
        log.branch_id = bid
        log.via_admin_id = via      # админ работал «глазами сотрудника»
        session.add(log)
