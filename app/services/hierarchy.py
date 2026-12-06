"""Старшие, подчинение и команды (06.12.2026, брат).

- «Старший …» (`User.senior`) — у мастеров и менеджера, один на должность. Права и меню — как у обычного;
  надбавка — доплатой «твёрдая сумма» (services/pay_bonus). Старшего запчастиста и кладовщика нет: запчастистами руководит
  старший / главный менеджер, кладовщиками — главный кладовщик.
- Кому подчиняется: `User.boss_id` (поставил админ в «Как устроена СТО») или по правилам `default_boss`.
- Команда менеджера: запчастисты и мастера с `works_with_id` = менеджер. Главный менеджер — сам себе запчастист и
  подбирает обычному менеджеру, у которого своего запчастиста нет (маленькая СТО).
"""
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Role, User
from ..permissions import ADMIN_ROLE, HEAD_MANAGER, MASTERS

# Должности, у которых бывает старший (код → как называется старший)
SENIOR_ROLES = ("manager", "mechanic", "electrician", "motorist", "washer", "detailer")
# Нет своего старшего — старший какой должности за ним смотрит
SENIOR_FALLBACK = {"electrician": "mechanic", "motorist": "mechanic", "detailer": "washer", "washer": "detailer"}
# Кто бывает в команде менеджера (works_with_id)
TEAM_ROLES = ("partsman",) + tuple(MASTERS)
LEAD_ROLES = ("deputy", "director")


def can_be_senior(u: User) -> bool:
    return bool(u and u.role and u.role.code in SENIOR_ROLES)


def staff(db: Session, branch_id) -> list[User]:
    """Работающие сотрудники (без админа) — по порядку должностей."""
    return list(db.scalars(select(User).join(Role, User.role_id == Role.id).where(
        User.branch_id == branch_id, User.active.is_(True), Role.code != ADMIN_ROLE).order_by(Role.sort, User.full_name)))


def set_senior(db: Session, u: User, on: bool):
    """Старший — один на должность: назначили нового — с прежнего снимается."""
    if on and not can_be_senior(u):
        return
    if on:
        for o in db.scalars(select(User).where(User.branch_id == u.branch_id, User.role_id == u.role_id,
                                               User.senior.is_(True), User.id != u.id)):
            o.senior = False
    u.senior = bool(on)


class Org:
    """Кто есть в СТО — для правил подчинения."""

    def __init__(self, people: list[User]):
        self.people = people
        self.by_id = {u.id: u for u in people}
        self.by_role: dict[str, list[User]] = {}
        for u in people:
            self.by_role.setdefault(u.role.code, []).append(u)

    def first(self, code, senior=None):
        for u in self.by_role.get(code, []):
            if senior is None or bool(u.senior) == senior:
                return u
        return None

    @property
    def lead(self):
        """Руководство для офиса и цеха: зам, нет — директор."""
        return self.first("deputy") or self.first("director")

    @property
    def office_head(self):
        """Старший менеджер (большая СТО), иначе главный менеджер (маленькая)."""
        return self.first("manager", True) or self.first(HEAD_MANAGER)


def default_boss(u: User, org: Org):
    code = u.role.code if u.role else ""
    lead, head = org.lead, org.office_head
    if code == "director":
        return None
    if code in ("deputy", "accountant"):
        b = org.first("director")
    elif code in (HEAD_MANAGER, "headkeeper"):
        b = lead
    elif code in ("storekeeper", "content"):
        b = org.first("headkeeper") or lead
    elif code == "manager":
        b = lead if u.senior else (head or lead)
    elif code == "partsman":
        b = head or lead
    elif code in MASTERS:
        b = None
        if not u.senior:
            b = org.first(code, True)
            if not b and code in SENIOR_FALLBACK:
                b = org.first(SENIOR_FALLBACK[code], True)
        b = b or head or lead
    else:
        b = lead
    return None if b is u else b


def boss_of(u: User, org: Org):
    """Кому подчиняется: выбрал админ (если человек работает и это не замкнёт круг) или по правилам."""
    if u.boss_id and u.boss_id in org.by_id and u.boss_id != u.id and not _loops(u, org.by_id[u.boss_id], org):
        return org.by_id[u.boss_id]
    return default_boss(u, org)


def _loops(u: User, b: User, org: Org) -> bool:
    """Поставить b начальником u замкнёт круг (b сам — подчинённый u)?"""
    seen = set()
    x = b
    while x is not None and x.id not in seen:
        if x.id == u.id:
            return True
        seen.add(x.id)
        manual = org.by_id.get(x.boss_id) if x.boss_id and x.boss_id != x.id else None
        x = manual if manual is not None else default_boss(x, org)
    return False


def can_report_to(u: User, b: User, org: Org) -> bool:
    return b is not None and b.id != u.id and not _loops(u, b, org)


def tree(db: Session, branch_id) -> dict:
    """Дерево подчинения: {"roots": [узел], "boss": {id: начальник}}. Узел — {"u", "kids", "manual"}."""
    org = Org(staff(db, branch_id))
    boss = {u.id: boss_of(u, org) for u in org.people}
    kids: dict = {}
    roots = []
    for u in org.people:
        b = boss[u.id]
        (kids.setdefault(b.id, []) if b else roots).append(u)

    def node(u, depth=0):
        return {"u": u, "manual": bool(u.boss_id and boss[u.id] and boss[u.id].id == u.boss_id),
                "kids": [node(k, depth + 1) for k in kids.get(u.id, [])] if depth < 12 else []}
    return {"roots": [node(u) for u in roots], "boss": boss, "org": org}


def teams(db: Session, branch_id) -> dict:
    """Команды менеджеров: менеджер (главный / старший / обычный) + запчастисты + мастера «в паре»."""
    org = Org(staff(db, branch_id))
    managers = org.by_role.get(HEAD_MANAGER, []) + sorted(org.by_role.get("manager", []), key=lambda m: not m.senior)
    head = org.first(HEAD_MANAGER)
    out, used = [], set()
    for m in managers:
        parts = [p for p in org.by_role.get("partsman", []) if p.works_with_id == m.id]
        by_head = False
        if m.role.code == HEAD_MANAGER:
            parts = [m] + parts
        elif not parts and head:
            parts, by_head = [head], True
        masters = [u for u in org.people if u.role.code in MASTERS and u.works_with_id == m.id]
        used |= {p.id for p in parts if p is not head} | {u.id for u in masters}
        out.append({"m": m, "parts": parts, "masters": masters, "by_head": by_head})
    free = [u for u in org.people if u.role.code in TEAM_ROLES and u.id not in used]
    return {"teams": out, "free": free, "managers": managers}
