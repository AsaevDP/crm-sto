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
    "small": ("Маленькая СТО", "директор, главный менеджер, 1–3 мастера; без разбора, мойки и кассы разбора",
              {"razbor": False, "wash": False, "cash_razbor": False, "cards": True}, True),
    # 06.12.2026 (брат): четыре варианта развития СТО — как на схемах, которые он согласовал
    "small2": ("Маленькая + менеджер", "главный менеджер и обычный менеджер; запчасти и склад — у главного",
               {"razbor": False, "wash": False, "cash_razbor": False, "cards": True}, True),
    "mid": ("Средняя СТО", "главный менеджер, менеджер, запчастист, кладовщик, мойка; разбор — по желанию",
            {"razbor": False, "wash": True, "cash_razbor": False, "cards": True}, False),
    "big": ("Большая СТО", "зам, старший менеджер, запчастисты, главный кладовщик, разбор, мойка, две кассы",
            {"razbor": True, "wash": True, "cash_razbor": True, "cards": True}, False),
}

# Схема-пример каждого варианта: (должность, старший?, код для цвета, [подчинённые]). Только для показа.
EXAMPLES = {
    "small": ("Директор", False, "director", [
        ("Главный менеджер", False, HEAD_MANAGER, [
            ("Старший слесарь", True, "mechanic", [("Слесарь", False, "mechanic", []), ("Автоэлектрик", False, "electrician", [])])])]),
    "small2": ("Директор", False, "director", [
        ("Главный менеджер", False, HEAD_MANAGER, [
            ("Менеджер", False, "manager", []),
            ("Старший слесарь", True, "mechanic", [("Слесарь", False, "mechanic", []), ("Моторист", False, "motorist", [])])])]),
    "mid": ("Директор", False, "director", [
        ("Бухгалтер", False, "accountant", []),
        ("Главный менеджер", False, HEAD_MANAGER, [
            ("Менеджер", False, "manager", []), ("Запчастист", False, "partsman", []), ("Кладовщик", False, "storekeeper", []),
            ("Старший слесарь", True, "mechanic", [("Слесари", False, "mechanic", []), ("Мойщик", False, "washer", [])])])]),
    "big": ("Директор", False, "director", [
        ("Бухгалтер", False, "accountant", []),
        ("Заместитель директора", False, "deputy", [
            ("Старший менеджер", True, "manager", [
                ("Менеджер", False, "manager", []), ("Запчастисты ×3–5", False, "partsman", []),
                ("Старший слесарь", True, "mechanic", [("Слесари", False, "mechanic", []), ("Автоэлектрики", False, "electrician", []),
                                                       ("Мотористы", False, "motorist", [])]),
                ("Старший мойщик", True, "washer", [("Мойщики", False, "washer", []), ("Детейлеры", False, "detailer", [])])]),
            ("Главный кладовщик", False, "headkeeper", [("Кладовщики", False, "storekeeper", []),
                                                        ("Кладовщик разбора", False, "content", [])])])]),
}
# Команды в примере: (менеджер, запчасти, мастера)
EXAMPLE_TEAMS = {
    "small": [("Главный менеджер", "сам себе запчастист", "все мастера")],
    "small2": [("Главный менеджер", "сам себе запчастист", "старший слесарь"),
               ("Менеджер", "подбирает главный менеджер", "слесарь, моторист")],
    "mid": [("Главный менеджер", "запчастист", "старший слесарь, слесарь"), ("Менеджер", "запчастист", "слесарь, мойщик")],
    "big": [("Старший менеджер", "запчастисты 1, 2", "мастера A"), ("Менеджер", "запчастист 3", "мастера B")],
}
# Кто нужен варианту: (коды должностей — подходит любая, подпись, что будет, если нет)
NEEDS = {
    "small": [((HEAD_MANAGER,), "Главный менеджер", "приёмку, запчасти и склад вести некому"),
              (("mechanic", "electrician", "motorist"), "Мастер", "ремонтировать некому")],
    "small2": [((HEAD_MANAGER,), "Главный менеджер", "запчасти и склад вести некому"),
               (("manager",), "Менеджер", "второго менеджера нет — всё ведёт главный"),
               (("mechanic", "electrician", "motorist"), "Мастер", "ремонтировать некому")],
    "mid": [((HEAD_MANAGER, "manager"), "Менеджер", "принимать машины некому"),
            (("partsman",), "Запчастист", "подбирает главный менеджер (если есть)"),
            (("storekeeper", "headkeeper"), "Кладовщик", "склад вести некому — приход и выдача закрыты"),
            (("mechanic",), "Слесарь", "ремонтировать некому"),
            (("washer", "detailer"), "Мойщик", "мойку выполнять некому")],
    "big": [(("deputy",), "Заместитель директора", "руководит директор"),
            (("manager",), "Менеджер", "принимать машины некому"),
            (("partsman",), "Запчастист", "подбирать запчасти некому"),
            (("headkeeper",), "Главный кладовщик", "кладовщики подчиняются заму / директору"),
            (("storekeeper",), "Кладовщик", "склад вести некому"),
            (("content", "headkeeper"), "Кладовщик разбора", "б/у выдавать и продавать некому"),
            (("mechanic",), "Слесарь", "ремонтировать некому"),
            (("washer", "detailer"), "Мойщик", "мойку выполнять некому"),
            (("accountant",), "Бухгалтер", "зарплату проверяет директор")],
}


def _codes(db: Session, branch_id) -> dict:
    out = {}
    for u in _staff(db, branch_id):
        out[u.role.code] = out.get(u.role.code, 0) + 1
    return out


def missing(db: Session, branch_id, key: str) -> list[dict]:
    """Кого не хватает варианту по сравнению с работающими сотрудниками."""
    have = _codes(db, branch_id)
    return [{"role": name, "what": what} for codes, name, what in NEEDS.get(key, []) if not any(have.get(c) for c in codes)]


def looks_like(db: Session, branch_id) -> str:
    """На какой вариант похожа СТО сейчас — по тем, кто работает."""
    from .hierarchy import Org, staff
    have = _codes(db, branch_id)
    org = Org(staff(db, branch_id))
    if have.get("deputy") or have.get("headkeeper") or org.first("manager", True) or have.get("manager", 0) >= 2:
        return "big"
    if have.get("partsman") or have.get("storekeeper"):
        return "mid"
    if have.get(HEAD_MANAGER) and have.get("manager"):
        return "small2"
    return "small"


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
                tiles.append({"kind": "person", "user": u, "role": u.position, "duties": duties,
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


def size_hint(db: Session, branch_id) -> dict | None:
    """09.12.2026 (брат): админ завёл / уволил сотрудников — СТО стала похожа на другой вариант, а разделы и склад
    настроены по-старому. Подсказка «СТО похожа на … — применить?» (меняет только админ, кнопкой). Нет, если:
    кроме админа никого; вариант уже применён; админ нажал «Оставить как есть» для этого варианта; применять нечего."""
    if not [u for u in _staff(db, branch_id) if u.role.code != "admin"]:
        return None
    key = looks_like(db, branch_id)
    cfg = st.get(db, branch_id, KEY)
    if cfg.get("preset") == key or cfg.get("hint_skip") == key:
        return None
    changes = preset_changes(db, branch_id, key)
    if not changes:
        return None
    return {"key": key, "name": PRESETS[key][0], "changes": changes}


def skip_hint(db: Session, branch_id, key: str):
    """«Оставить как есть» — для этого варианта больше не напоминаем (станет похожа на другой — напомним)."""
    st.put(db, branch_id, KEY, {"hint_skip": key})


def apply_preset(db: Session, branch_id, key: str):
    from . import solo_keeper as sk
    _, _, secs, solo = PRESETS[key]
    st.put(db, branch_id, KEY, {"sections": dict(secs), "preset": key, "hint_skip": ""})
    if not solo or sk.role_exists(db):
        sk.set_on(db, branch_id, solo)
