"""«Склад ведёт главный менеджер» (06.12.2026, брат): маленькая СТО без кладовщика.

Переключатель в «Настройки → Склад без кладовщика». Включили — должность «Главный менеджер» получает права склада
(`permissions.SOLO_KEEPER_PERMS`: приход, выдача мастерам, инструмент, химия, заказ на склад, «Всегда в наличии»);
выключили — права снимаются. Запчасть под машину главный менеджер принимает без ячейки — место «у менеджера»
(`HOLD_LABEL`), сразу в резерве под наряд (на полку склада не кладётся).
"""
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Role, RolePermission
from ..permissions import HEAD_MANAGER, SOLO_KEEPER_PERMS
from . import settings as st

KEY = "solo_keeper"
HOLD_LABEL = "У менеджера"   # «ячейка» для запчастей под наряд, которые главный менеджер принял без склада


def is_on(db: Session, branch_id) -> bool:
    return bool(st.get(db, branch_id, KEY).get("on"))


def role_exists(db: Session) -> bool:
    return bool(db.scalar(select(Role.id).where(Role.code == HEAD_MANAGER)))


def set_on(db: Session, branch_id, on: bool):
    st.put(db, branch_id, KEY, {"on": bool(on)})
    for r in db.scalars(select(Role).where(Role.code == HEAD_MANAGER)).all():
        have = {p.permission: p for p in db.scalars(select(RolePermission).where(RolePermission.role_id == r.id))}
        for perm in SOLO_KEEPER_PERMS:
            if on and perm not in have:
                db.add(RolePermission(role_id=r.id, permission=perm, branch_id=r.branch_id))
            elif not on and perm in have:
                db.delete(have[perm])
    db.flush()


def hold_location(db: Session, branch_id):
    """«Ячейка» «У менеджера» — заводится сама один раз (rack «МЕН»)."""
    from ..models import Location
    loc = db.scalar(select(Location).where(Location.branch_id == branch_id, Location.rack == "МЕН",
                                           Location.label == HOLD_LABEL))
    if not loc:
        loc = Location(rack="МЕН", shelf="", place="", label=HOLD_LABEL, branch_id=branch_id)
        db.add(loc)
        db.flush()
    return loc


def solo(ctx) -> bool:
    """Этот сотрудник — главный менеджер, который сам ведёт склад."""
    return bool(ctx.user.role and ctx.user.role.code == HEAD_MANAGER and ctx.can("stock.receive"))
