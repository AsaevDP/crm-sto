"""«Как устроена СТО» (06.12.2026, брат): пирамида сотрудников, пустые места («кто делает»), выключаемые разделы и
заготовки «Маленькая СТО / Большая СТО». Меняет только админ (владелец).

- Разделы (`SECTIONS`) выключаются для ВСЕХ: их права убираются в `permissions.effective_permissions` (`off_perms`) —
  пропадают пункты меню, кружки и экраны. Данные не удаляются: включили снова — всё на месте.
- «Табель по картам» выключен — опоздания, неявки и уход без отметки не считаются (`lateness.flags` пустой).
- Пустое место «Кладовщик» — склад ведёт главный менеджер (`solo_keeper`) или никто.
- Маленькая СТО может вырасти в большую: поставили человека на пустое место / включили раздел — открытые наряды
  доходят как шли, новые идут по новой схеме (история привязана к людям, не к должностям).
"""
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Role, User
from ..permissions import HEAD_MANAGER
from . import settings as st

KEY = "structure"

# раздел → (название, подпись, права, которые выключаются)
SECTIONS = {
    "razbor": ("Разбор", "б/у детали, сайт, продажи разбора",
               ("razbor.view", "razbor.manage", "razbor.export", "razbor.sell", "razbor.issue", "razbor.stock",
                "razbor.price", "site.orders", "cash.razbor")),
    "wash": ("Мойка", "мойка, детейлинг, химия", ("wash.view", "wash.buy", "wash.prices", "chem.ask")),
    "cash_razbor": ("Касса разбора", "отдельная касса продаж б/у", ("cash.razbor",)),
    "cards": ("Табель по картам", "опоздания, неявки, уход без отметки", ()),
}

# Ряды пирамиды: (название, должности)
ROWS = [("Руководство", ("director",)), ("Заместитель", ("deputy",)),
        ("Офис", (HEAD_MANAGER, "manager", "partsman", "headkeeper", "accountant")),
        ("Склад", ("storekeeper", "content")),
        ("Цех", ("mechanic", "electrician", "motorist", "washer", "detailer"))]

# Что делает должность (плашки на плитке)
DUTIES = {"director": ["всё видит"], "deputy": ["согласует", "решает"], HEAD_MANAGER: ["приёмка", "согласование", "подбор", "заказ"],
          "manager": ["приёмка", "согласование"], "partsman": ["подбор", "заказ"], "headkeeper": ["склад", "разбор"],
          "accountant": ["зарплата", "кассы"], "storekeeper": ["приход", "выдача", "инструмент"],
          "content": ["разбор", "сайт"], "mechanic": ["ремонт"], "electrician": ["электрика"], "motorist": ["двигатель"],
          "washer": ["мойка"], "detailer": ["детейлинг"]}
ROLE_COLOR = {"director": "purple", "deputy": "yellow", HEAD_MANAGER: "blue", "manager": "blue", "partsman": "indigo",
              "headkeeper": "orange", "storekeeper": "orange", "content": "teal", "accountant": "teal",
              "mechanic": "green", "electrician": "yellow", "motorist": "red", "washer": "teal", "detailer": "indigo"}

PRESETS = {
    "small": ("Маленькая СТО", "главный менеджер, 1–3 мастера, директор; без разбора, мойки и кассы разбора",
              {"razbor": False, "wash": False, "cash_razbor": False, "cards": True}, True),
    "big": ("Большая СТО", "менеджеры, запчастисты, кладовщики, разбор, мойка, две кассы",
            {"razbor": True, "wash": True, "cash_razbor": True, "cards": True}, False),
}


# ---------------------------------------------------------------- разделы
def sections(db: Session, branch_id) -> dict:
    """{раздел: включён}. По умолчанию всё включено (как было до 06.12.2026)."""
    raw = (st.get(db, branch_id, KEY).get("sections") or {}) if branch_id else {}
    return {k: bool(raw.get(k, True)) for k in SECTIONS}


def on(db: Session, branch_id, key: str) -> bool:
    return sections(db, branch_id).get(key, True)


def off_perms(db: Session, branch_id) -> set:
    s = sections(db, branch_id)
    out = set()
    for k, (_, _, perms) in SECTIONS.items():
        if not s[k]:
            out |= set(perms)
    return out


def set_section(db: Session, branch_id, key: str, value: bool):
    if key not in SECTIONS:
        return
    cur = sections(db, branch_id)
    cur[key] = bool(value)
    if key == "razbor" and not value:   # нет разбора — нет и кассы разбора
        cur["cash_razbor"] = False
    st.put(db, branch_id, KEY, {"sections": cur})


# ---------------------------------------------------------------- пирамида
def _staff(db: Session, branch_id) -> list[User]:
    return db.scalars(select(User).join(Role, User.role_id == Role.id).where(
        User.branch_id == branch_id, User.active.is_(True)).order_by(Role.sort, User.full_name)).all()


def pyramid(db: Session, branch_id) -> dict:
    """Ряды плиток: люди по должностям + пустые места (запчастист, кладовщик, кладовщик разбора) с «кто делает»."""
    from . import solo_keeper as sk
    people = _staff(db, branch_id)
    by = {}
    for u in people:
        by.setdefault(u.role.code, []).append(u)
    sec = sections(db, branch_id)
    solo = sk.is_on(db, branch_id)
    head = by.get(HEAD_MANAGER, [])
    rows = []
    for title, codes in ROWS:
        tiles = []
        for code in codes:
            for u in by.get(code, []):
                duties = list(DUTIES.get(code, []))
                if code == HEAD_MANAGER and solo:
                    duties.append("склад")
                tiles.append({"kind": "person", "user": u, "role": u.role.name, "duties": duties,
                              "color": ROLE_COLOR.get(code, "gray"), "key": f"u-{u.id}"})
        # пустые места
        if title == "Офис" and not by.get("partsman"):
            tiles.append({"kind": "empty", "key": "slot-partsman", "role": "Запчастист",
                          "doer": "главный менеджер" if head else "", "warn": not head})
        if title == "Склад":
            keeper = by.get("storekeeper") or by.get("headkeeper")
            if not keeper:
                tiles.append({"kind": "empty", "key": "slot-keeper", "role": "Кладовщик",
                              "doer": "главный менеджер" if solo and head else "", "warn": not (solo and head)})
            if sec["razbor"] and not (by.get("content") or by.get("headkeeper")):
                tiles.append({"kind": "empty", "key": "slot-content", "role": "Кладовщик разбора", "doer": "", "warn": True})
        if tiles:
            rows.append({"title": title, "tiles": tiles})
    return {"rows": rows, "sections": [{"key": k, "title": t, "sub": sub, "on": sec[k]} for k, (t, sub, _) in SECTIONS.items()],
            "solo": solo, "has_head": bool(head), "head": head, "count": len(people)}


# ---------------------------------------------------------------- заготовки
def preset_changes(db: Session, branch_id, key: str) -> list[str]:
    """Что изменится, если применить заготовку (для окошка перед «Применить»)."""
    from . import solo_keeper as sk
    if key not in PRESETS:
        return []
    _, _, secs, solo = PRESETS[key]
    cur = sections(db, branch_id)
    out = []
    for k, v in secs.items():
        if cur[k] != v:
            out.append(f"{SECTIONS[k][0]}: {'включится' if v else 'выключится — пропадёт из меню у всех (данные останутся)'}")
    if sk.is_on(db, branch_id) != solo and (not solo or sk.role_exists(db)):
        out.append("Склад: " + ("ведёт главный менеджер" if solo else "ведёт кладовщик (у главного менеджера склад снимется)"))
    return out


def apply_preset(db: Session, branch_id, key: str):
    from . import solo_keeper as sk
    _, _, secs, solo = PRESETS[key]
    st.put(db, branch_id, KEY, {"sections": dict(secs), "preset": key})
    if not solo or sk.role_exists(db):
        sk.set_on(db, branch_id, solo)
