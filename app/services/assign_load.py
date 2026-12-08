"""Загрузка запчастистов и мастеров для выбора при приёмке (08.12.2026, брат).

Считается среди ВСЕХ сотрудников этой должности (не только команды): нагрузка должна распределяться ровно по всем
командам. Загрузка — доля от общей работы, в сумме по должности 100 %:
- запчастист: (доля его нарядов, где ещё есть его работа — до «ждём запчасти», + доля его позиций) ÷ 2. Позиции — детали в его открытых нарядах, которые
  ещё не у нас: «нужна» (подобрать / заказать), «заказана» (едет), варианты на выбор клиенту;
- мастер: (доля нарядов, где у него есть несделанная работа + доля часов этих работ) ÷ 2. Часы — «Время на
  выполнение», не вписано — по нормо-часам (`workload.work_minutes`). Мастера сравниваются внутри своей должности.
Если у всех по второй мерке ноль — считаем только по нарядам. Один в должности — «один в должности» вместо 100 %.
"""
from collections import defaultdict

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import WoPart, WoWork, WorkOrder
from ..models.orders import WO_ACTIVE

PART_TODO = ("need", "ordered", "option")
# Наряды, где у запчастиста ещё есть работа: до «всё на складе» (дальше — ремонт и выдача, его дело сделано)
PARTSMAN_OPEN = ("created", "diag", "approve", "picking", "waiting")


def _pct(rows: dict) -> dict:
    """rows: {uid: (наряды, вторая мерка)} → {uid: процент}."""
    so = sum(r[0] for r in rows.values())
    sx = sum(r[1] for r in rows.values())
    raw = {}
    for uid, (o, x) in rows.items():
        parts = []
        if so:
            parts.append(o / so)
        if sx:
            parts.append(x / sx)
        raw[uid] = sum(parts) / len(parts) * 100 if parts else 0
    # округляем «половину вверх», а лишний / недостающий процент — у самого загруженного: в сумме ровно 100 %
    out = {u: int(v + 0.5) for u, v in raw.items()}
    if so or sx:
        diff = 100 - sum(out.values())
        if diff and out:
            top = max(out, key=lambda u: raw[u])
            out[top] += diff
    return out


def partsmen(db: Session, branch_id, people) -> dict:
    """{uid: {"orders", "items", "pct"}} для списка запчастистов (главный менеджер тоже — он сам себе запчастист)."""
    ids = [p.id for p in people]
    rows = {i: [0, 0] for i in ids}
    if ids:
        for wid, pid in db.execute(select(WorkOrder.id, WorkOrder.partsman_id).where(
                WorkOrder.branch_id == branch_id, WorkOrder.status.in_(PARTSMAN_OPEN), WorkOrder.partsman_id.in_(ids))):
            rows[pid][0] += 1
        for pid, _ in db.execute(select(WorkOrder.partsman_id, WoPart.id).join(WorkOrder, WorkOrder.id == WoPart.work_order_id)
                                 .where(WorkOrder.branch_id == branch_id, WorkOrder.status.in_(PARTSMAN_OPEN),
                                        WorkOrder.partsman_id.in_(ids), WoPart.status.in_(PART_TODO))):
            rows[pid][1] += 1
    pct = _pct({k: tuple(v) for k, v in rows.items()})
    return {k: {"orders": v[0], "items": v[1], "pct": pct[k], "alone": len(rows) == 1} for k, v in rows.items()}


def masters(db: Session, branch_id, people) -> dict:
    """{uid: {"orders", "hours", "pct"}}; процент — среди мастеров той же должности."""
    from .workload import work_minutes
    ids = {p.id for p in people}
    orders, mins = defaultdict(set), defaultdict(int)
    q = select(WoWork, WorkOrder.mechanic_id).join(WorkOrder, WorkOrder.id == WoWork.work_order_id).where(
        WorkOrder.branch_id == branch_id, WorkOrder.status.in_(WO_ACTIVE), WoWork.status != "done")
    for w, lead in db.execute(q):
        uid = w.mechanic_id or lead
        if uid in ids:
            orders[uid].add(w.work_order_id)
            mins[uid] += work_minutes(w)[0]
    out = {}
    by_role = defaultdict(list)
    for p in people:
        by_role[p.role.code].append(p.id)
    for code, uids in by_role.items():
        pct = _pct({u: (len(orders[u]), mins[u]) for u in uids})
        for u in uids:
            out[u] = {"orders": len(orders[u]), "hours": round(mins[u] / 60, 1), "pct": pct[u], "alone": len(uids) == 1}
    return out


def label(x: dict, kind: str) -> str:
    """«43 % · 6 нар., 10 поз.» / «40 % · 3 нар., 7 ч»."""
    from ..web import num
    tail = f"{x['items']} поз." if kind == "parts" else f"{num(x['hours'])} ч"
    if x.get("alone"):   # один в должности — процент всегда 100, он ничего не говорит
        return f"один в должности · {x['orders']} нар., {tail}"
    return f"{x['pct']} % · {x['orders']} нар., {tail}"
