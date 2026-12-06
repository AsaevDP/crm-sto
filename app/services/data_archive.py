"""Архивы разделов CRM (02.12.2026, брат, архивы — шаг 3 из 12 и дальше).

Один механизм на все разделы: склад, разбор и сайт, инструмент, люди и деньги, настройки. У раздела — папка в папке
архива (та же, что у архива клиентов; по умолчанию data/archive):
  <Раздел>/<Раздел>.xlsx  — прочитать глазами: итоговый лист (у склада — «Остатки»), затем лист на каждую таблицу,
                            вместо служебных номеров — имена, номера нарядов, названия деталей;
  <Раздел>/данные.json    — точные строки всех таблиц раздела, по ним CRM восстанавливает;
  <Раздел>/фото/…         — фото раздела (те же пути, что в data/photos).
Обновляется каждую ночь (nightly.py) и кнопкой; файл переписывается, только если данные изменились.

Восстановление («Проверить → Восстановить»): добавляет только строки, которых нет (по id), повторно — без дублей.
Связь с тем, чего ещё нет в CRM (например, деталь от машины-донора, а разбор ещё не восстановлен), временно пустая;
следующее восстановление любого раздела заполняет её из архива («связи дозаполнены»). Поэтому «Восстановить всё» идёт
по порядку и проходит второй раз. Перед восстановлением — копия базы. Работает на любой базе (SQLite / PostgreSQL).
"""
import json
import shutil
import uuid
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

from sqlalchemy import Numeric, select, update
from sqlalchemy.orm import Session

from ..db import Base
from . import client_archive as ca

FORMAT = "crm-sto-section-archive"
VERSION = 1
JSON_NAME = "данные.json"
FILE_COLUMNS = ("file", "thumb", "photo", "photo_thumb")
# В архив не кладём: пароли и PIN (после восстановления админ задаёт заново — без пароля войти нельзя)
EXCLUDE = {"users": ("password_hash", "pin_hash")}

# Разделы. tables — порядок не важен (вставляем в порядке связей). summary — итоговый лист Excel.
SECTIONS: dict[str, dict] = {
    "stock": {
        "title": "Склад", "folder": "Склад",
        "tables": ["brands", "stock_categories", "parts_catalog", "part_fits", "locations", "suppliers", "stock_items",
                   "stock_photos", "purchases", "purchase_lines", "stock_movements", "stock_keep", "stock_losses",
                   "issue_requests", "issue_request_lines", "chem_requests", "part_leftovers"],
        "summary": "stock_summary",
        "check": "остатки по каждой позиции",
    },
    # 02.12.2026, шаг 4. Удержания за инструмент — строки зарплаты (раздел «Люди и деньги»).
    "tools": {
        "title": "Инструмент", "folder": "Инструмент",
        "tables": ["tool_cabinets", "tool_shelves", "tools", "tool_moves", "tool_requests", "tool_checks",
                   "tool_check_lines"],
        "summary": "tools_summary",
        "check": "у каждого инструмента тот же владелец, место и вся история передач",
    },
    # 02.12.2026, шаг 5. Сами детали б/у и их движения — в разделе «Склад» (общая таблица позиций).
    "razbor": {
        "title": "Разбор и сайт", "folder": "Разбор и сайт",
        "tables": ["razbor_makes", "razbor_models", "razbor_categories", "donors", "donor_photos", "razbor_prices",
                   "carriers", "used_sales", "site_new", "site_new_photos", "site_orders", "site_order_lines"],
        "summary": "razbor_summary",
        "check": "окупаемость каждого донора и все продажи",
    },
    # 02.12.2026, шаг 6. Пароли и PIN не архивируются. Оплаты нарядов — в архиве клиентов (вместе с нарядами).
    "people": {
        "title": "Люди и деньги", "folder": "Люди и деньги",
        "tables": ["roles", "role_permissions", "users", "user_permissions", "staff_cards", "access_points",
                   "attendance_events", "attendance_acks", "attendance_decisions", "attendance_leaves",
                   "pay_schemes", "pay_scheme_lines", "user_pay_schemes", "part_groups", "part_group_items",
                   "pay_bonuses", "pay_weeks", "pay_week_people", "payroll_accruals", "payroll_payouts", "payroll_access",
                   "cash_handovers"],
        "summary": "people_summary",
        "check": "итоги зарплаты каждого сотрудника и сдачи обеих касс",
        "note": "Пароли и PIN в архив не попадают. После восстановления сотрудник без пароля войти не сможет — "
                "задайте пароль в «Настройки → Сотрудники». Тот же логин — тот же человек: двойников не будет.",
    },
    # 02.12.2026, шаг 7. Справочник прав (permissions) — из программы, не архивируется.
    "settings": {
        "title": "Настройки и справочники", "folder": "Настройки",
        "tables": ["branches", "settings", "order_counters", "lifts", "wash_boxes", "wash_services"],
        "summary": "settings_summary",
        "check": "название и код СТО, нумерация нарядов, рабочие места, прайс мойки, все настройки",
        "note": "Восстанавливать первым. Название и код СТО переносятся на эту установку; счётчик номеров нарядов — "
                "большее из двух; настройки, уже изменённые здесь, не трогаются.",
    },
    # 02.12.2026, шаг 9: всё, что крутится вокруг нарядов и клиентов, но не входит в папку клиента
    "work": {
        "title": "Работа СТО", "folder": "Работа СТО",
        "tables": ["appointments", "master_queue", "master_queue_requests", "order_messages", "notifications",
                   "order_handovers", "order_reopen", "client_access", "order_access", "wo_work_sessions",
                   "wash_queue_requests"],
        "summary": "work_summary",
        "check": "записи клиентов, таймеры работ мастеров, переписка по нарядам, передачи и доступы",
        "note": "Восстанавливать после «Архива клиентов» (записи и таймеры привязаны к клиентам и нарядам).",
    },
    # 03.12.2026 (брат): вся бухгалтерия в одном Excel — по месяцам (выручка, закупки, зарплата, расходы, прибыль),
    # оплаты, продажи разбора, закупки, зарплата по людям, кассы, расходы. Своя таблица — только «Расходы СТО»;
    # остальное лежит в других архивах (восстанавливается оттуда), здесь — копия «для глаз», открыть без CRM.
    # always — Excel переписывается каждый раз (цифры берутся и из других разделов).
    "books": {
        "title": "Бухгалтерия", "folder": "Бухгалтерия",
        "tables": ["expenses"],
        "summary": "books_summary",
        "always": True,
        "check": "расходы СТО поле в поле; в Excel — итоги по месяцам, как в «Кабинете»",
        "note": "Из этого архива восстанавливаются расходы СТО. Оплаты — из «Архива клиентов», зарплата и кассы — "
                "из «Люди и деньги», закупки — из «Склада», продажи — из «Разбора»: в Excel они для просмотра.",
    },
}
# Чего нет ни в одном архиве — и почему (карта данных: новая таблица без строки здесь или в разделе — тест упадёт)
NOT_ARCHIVED = {"permissions": "справочник прав — берётся из самой программы"}


def coverage() -> dict[str, str]:
    """Карта данных: каждая таблица CRM → где её копия («Склад», «Архив клиентов», «Журнал» …) или почему её нет."""
    from .. import models  # noqa: F401 — все таблицы в Base.metadata
    out = {}
    for m in ca.MODELS:
        out[m.__tablename__] = "Архив клиентов"
    out["audit_log"] = "Архив журнала"
    for k, s in SECTIONS.items():
        for t in s["tables"]:
            out.setdefault(t, s["title"])
    for t, why in NOT_ARCHIVED.items():
        out.setdefault(t, f"не храним: {why}")
    return {t.name: out.get(t.name, "") for t in Base.metadata.sorted_tables}
# Строки настроек, которые относятся к этой установке, а не к данным СТО
SKIP_SETTINGS = {"archive_ids", "copy_places"}   # 05.12.2026: места для копий — диски этого компьютера


# Заголовки и значения в Excel — по-русски (то, чего нет в audit_view.FIELD_NAMES)
HEAD = {
    "id": "Номер записи", "created_at": "Создано", "updated_at": "Изменено", "created_by": "Кто создал",
    "type": "Вид движения", "stock_item_id": "Позиция", "wo_part_id": "Запчасть наряда", "purchase_id": "Закупка",
    "purchase_line_id": "Строка закупки", "chem_request_id": "Запрос химии", "loss_id": "Списание",
    "invoice": "№ накладной", "supplier_invoice": "№ накладной", "ordered_on": "Заказано", "expected_on": "Привезут",
    "expected_time": "Время привоза", "delivered_at": "Привезли", "delivered_by": "Принял", "catalog_id": "Деталь",
    "request_id": "Запрос", "issued_qty": "Выдано", "received_qty": "Принято", "received": "Пришло всё",
    "ordered_at": "Заказал — когда", "ordered_by": "Заказал", "issued_by": "Выдал", "issued_at": "Выдано — когда",
    "ready_at": "Готово — когда", "ready_by": "Подготовил", "received_at": "Получил — когда", "received_by": "Получил",
    "zone": "Зона", "decided_at": "Решено — когда", "decided_by": "Решил", "reason": "Причина", "answer": "Ответ",
    "unit_cost": "Закупка за шт", "unit_price": "Цена за шт", "charge_user_id": "С кого удержали",
    "accrual_id": "Удержание", "seen_at": "Прочитал", "parent_id": "Входит в", "sort": "Порядок", "section": "Раздел",
    "subcategory": "Подкатегория", "unit": "Ед.", "revision": "Ревизия", "fits": "Подходит для", "year_from": "Год с",
    "year_to": "Год по", "rack": "Стеллаж", "shelf": "Полка", "place": "Место", "donor_id": "Донор",
    "donor_make": "Марка донора", "donor_model": "Модель донора", "donor_year": "Год донора", "donor_vin": "VIN донора",
    "condition": "Состояние", "sale_price": "Цена продажи", "publish_on_site": "Выложено на сайт",
    "site_posted_at": "Выложено — когда", "site_posted_by": "Выложил", "barcode": "Штрихкод",
    "price_state": "Цена", "min_qty": "Не меньше", "decision": "Решение", "plan": "План",
    "tool_id": "Инструмент", "cabinet_id": "Шкаф", "shelf_id": "Полка", "check_id": "Проверка", "from_user": "От кого",
    "to_user": "Кому", "wo_work_id": "Работа", "approved_by": "Утвердил", "approved_at": "Утверждено — когда",
    "charge_approved": "Удержание утверждено", "result_note": "Что с инструментом", "done_by": "Закрыл",
    "done_at": "Закрыто — когда",
    "make_id": "Марка", "years": "Годы", "engine": "Двигатель", "gearbox": "КПП", "body": "Кузов",
    "bought_on": "Куплен", "purchase_price": "Покупка", "expenses": "Расходы", "expenses_note": "На что расходы",
    "old_price": "Была цена", "repeat": "Повторно", "final_price": "Утверждённая цена", "buyer_name": "Покупатель",
    "buyer_phone": "Телефон покупателя", "delivery": "Доставка", "ttn": "ТТН", "pay_method": "Оплата",
    "sold_at": "Продано — когда", "np_address": "Адрес Новой Почты", "cod": "Наложенный платёж", "paid": "Оплачено",
    "sent_at": "Отправлено — когда", "closed_at": "Закрыто — когда", "channel": "Откуда", "carrier_id": "Служба доставки",
    "packed_at": "Упаковано — когда", "packed_by": "Упаковал", "site_new_id": "Новая деталь с сайта",
    "state": "Цена", "source": "Откуда", "leftover_id": "Лишнее после отказа", "publish": "Показывать",
    "posted_at": "Выложено — когда", "posted_by": "Выложил", "last_name": "Фамилия", "first_name": "Имя",
    "city": "Город", "np_branch": "Отделение", "address": "Адрес", "pay": "Оплата", "site_order_id": "Заявка",
    "sale_id": "Продажа", "active": "Работает",
    "is_system": "Системная", "valid_from": "Действует с", "valid_to": "Действует по", "salary_period": "Оклад за",
    "base": "От чего %", "filter_group_id": "Группа запчастей", "filter_catalog_id": "Деталь", "filter_source": "Откуда",
    "priority": "Порядок", "scheme_id": "Схема", "group_id": "Группа", "week_start": "Неделя с", "week_id": "Неделя",
    "period_from": "Период с", "period_to": "Период по", "account": "Счёт", "desk": "Касса", "opening": "Размен",
    "in_cash": "Наличные за смену", "in_terminal": "Терминал за смену", "in_card": "Безнал за смену",
    "side_sto": "Из них выручка СТО", "fact_cash": "Факт наличных", "fact_terminal": "Факт терминал",
    "float_left": "Оставил на размен", "short_state": "Недостача", "short_by": "Решил по недостаче",
    "short_at": "Решено — когда", "accepted_by": "Принял", "accepted_at": "Принято — когда", "opened_at": "Смена с",
    "t_from": "С", "t_to": "До", "day": "День", "side": "Кто принял к сведению", "acked_by": "Принял к сведению",
    "counts_presence": "Считать присутствие", "point_id": "Проходная", "card_id": "Карта", "deduct_id": "Удержание",
    "fine_id": "Штраф", "bonus_id": "Премия", "base_amount": "От суммы", "scheme_line_id": "Строка схемы",
    "tool_line_id": "Строка проверки инструмента", "until": "До", "pay_account": "Реквизиты", "pay_bank": "Банк",
    "works_with_id": "Работает в паре с", "senior": "Старший", "boss_id": "Подчиняется", "checked_by": "Проверил", "checked_at": "Проверено — когда",
    "pay_mode": "Как платим",
    "pay_bonus_id": "Доплата", "used_sale_id": "Продажа", "calc": "От чего", "scope": "Чьё",
    "filter_section": "Раздел склада", "filter_category": "Категория",
    "spent_on": "Когда потратили", "from_desk": "Из кассы", "removed_at": "Убран — когда", "removed_by": "Убрал",
    "removed_reason": "Почему убран", "out_cash": "Расходы из кассы",
    "price_car": "Легковая", "price_suv": "Кроссовер", "price_bus": "Бус", "minutes": "Минут", "city": "Город",
}
VALUES = {
    "type": {"in": "приход", "return": "возврат", "issue": "выдача", "writeoff": "списание", "sale": "продажа",
             "adjust": "инвентаризация", "reserve": "резерв", "unreserve": "снятие резерва"},
    "status": {"draft": "черновик", "ordered": "заказано", "partial": "неполная поставка", "arrived": "пришло",
               "delivered": "привезли", "new": "новый", "ready": "готово", "issued": "выдано", "cancelled": "отменён",
               "pending": "ждёт решения", "approved": "утверждено", "declined": "отказано", "done": "сделано",
               "rejected": "отказано", "wait": "ждём", "stock": "на складе", "sold": "продано",
               "ok": "исправен", "worn": "износ", "broken": "сломан", "lost": "утерян", "written_off": "списан",
               "cancel": "отменён", "accepted": "принята", "reserved": "в резерве", "sent": "отправлено",
               "returned": "возврат", "on": "на продаже", "off": "снята", "dismantling": "на разборке",
               "scrapped": "утилизирован", "accrued": "начислено", "paid": "выдано", "checked": "проверено",
               "open": "открыта", "handed": "сдана", "closed": "закрыт"},
    "state": {"pending": "ждёт утверждения", "approved": "утверждена", "declined": "отказано"},
    "kind": {"new": "новые", "used": "б/у", "chem": "химия", "writeoff": "списание", "shortage": "недостача",
             "issue": "выдача", "return": "сдача", "lost": "утерян", "planned": "плановая",
             "hire": "при приёме на работу", "dismissal": "при увольнении", "change": "изменение цены",
             "post": "служба доставки (ТТН)", "courier": "курьер", "percent": "процент", "per_unit": "за штуку",
             "salary": "оклад", "deduction": "удержание", "bonus": "премия", "fine": "штраф", "advance": "аванс",
             "late": "опоздание", "absent": "неявка", "no_out": "не отметил уход", "early": "ранний уход",
             "over": "задержался", "gate": "проходная", "login": "вход в CRM", "addon": "доплата"},
    "calc": {"profit": "от прибыли", "sum": "от суммы", "unit": "за штуку"},
    "method": {"cash": "наличные", "card": "карта / безнал", "terminal": "терминал", "transfer": "перевод со счёта"},
    "from_desk": {"sto": "касса СТО", "razbor": "касса разбора"},
    "scope": {"all": "всё по СТО", "own": "только его"},
    "desk": {"sto": "касса СТО", "razbor": "касса разбора"},
    "pay_mode": {"": "процент + оклад", "percent": "только процент", "salary": "только оклад"},
    "salary_period": {"day": "в день", "week": "в неделю", "month": "в месяц"},
    "direction": {"in": "пришёл", "out": "ушёл", "sto": "СТО", "razbor": "разбор"},
    "side": {"self": "сам сотрудник", "boss": "руководство", "remind": "напомнили"},
    "short_state": {"pending": "ждёт решения", "ok": "списано на СТО", "charge": "удержано с кассира"},
    "delivery": {"pickup": "самовывоз", "np": "Нова Пошта", "other": "другая доставка", "courier": "курьер"},
    "pay_method": {"cash": "наличные", "card": "карта", "terminal": "терминал", "transfer": "перевод", "cod": "наложка"},
    "channel": {"phone": "звонок", "site": "сайт", "olx": "OLX", "social": "соцсети", "walkin": "пришёл сам",
                "other": "другое"},
    "result": {"ok": "исправен", "worn": "естественный износ", "fault": "сломан по вине", "lost": "утерян",
               "broken": "сломан"},
    "zone": {"new": "запчасти", "razbor": "б/у · разбор"},
    "section": {"to": "ТО", "repair": "запчасти", "chem": "химия"},
    "price_state": {"": "утверждена", "pending": "ждёт утверждения", "declined": "отказано", "ok": "утверждена"},
}


def root(db: Session, branch_id) -> Path:
    return ca.root(db, branch_id)


def folder(db: Session, branch_id, key: str) -> Path:
    return root(db, branch_id) / SECTIONS[key]["folder"]


def _tables(key: str):
    """Таблицы раздела в порядке связей; сопоставляемые (люди, должности…) — первыми: на них ссылаются и колонки
    без связи в базе («кто принял кассу»), а замены номеров должны быть известны до вставки остального."""
    want = set(SECTIONS[key]["tables"])
    ordered = [t for t in Base.metadata.sorted_tables if t.name in want]
    return [t for t in ordered if t.name in MATCH] + [t for t in ordered if t.name not in MATCH]


def _model(table):
    return next((m.class_ for m in Base.registry.mappers if m.local_table is table), None)


# ---------- Выгрузка ----------
def collect(db: Session, branch_id, key: str) -> dict:
    tables = {}
    for t in _tables(key):
        q = select(t)
        if "branch_id" in t.c:
            q = q.where(t.c.branch_id == branch_id)
        elif t.name == "branches":
            q = q.where(t.c.id == branch_id)
        if t.name == "settings":
            q = q.where(t.c.key.not_in(list(SKIP_SETTINGS)))
        if "created_at" in t.c:
            q = q.order_by(t.c.created_at, t.c.id)
        skip = EXCLUDE.get(t.name, ())
        tables[t.name] = [{k: ca._val(v) for k, v in r._mapping.items() if k not in skip} for r in db.execute(q)]
    return {"format": FORMAT, "version": VERSION, "section": key, "title": SECTIONS[key]["title"],
            "counts": {k: len(v) for k, v in tables.items()}, "tables": tables}


def _photo_paths(data: dict) -> set[str]:
    out = set()
    for rows in data["tables"].values():
        for r in rows:
            for c in FILE_COLUMNS:
                v = r.get(c)
                if v:
                    out.add(str(v).replace("\\", "/"))
    return out


def _copy_photos(paths: set[str], dst: Path) -> int:
    from .orders import PHOTO_DIR
    n = 0
    for rel in paths:
        src = PHOTO_DIR / rel
        tgt = (dst / rel).resolve()
        if dst.resolve() not in tgt.parents or not src.is_file():
            continue
        if tgt.exists() and tgt.stat().st_size == src.stat().st_size:
            continue
        tgt.parent.mkdir(parents=True, exist_ok=True)
        try:
            shutil.copy2(src, tgt)
            n += 1
        except OSError:
            pass
    return n


def export_section(db: Session, branch_id, key: str, force: bool = False) -> dict:
    base = folder(db, branch_id, key)
    data = collect(db, branch_id, key)
    text = json.dumps(data, ensure_ascii=False, default=str)
    js = base / JSON_NAME
    xl = base / f"{SECTIONS[key]['folder']}.xlsx"
    changed = (force or SECTIONS[key].get("always") or not js.exists() or not xl.exists()
               or js.read_text(encoding="utf-8") != text)
    base.mkdir(parents=True, exist_ok=True)
    if changed:
        tmp = base / (JSON_NAME + ".tmp")
        tmp.write_text(text, encoding="utf-8")
        tmp.replace(js)
        write_xlsx(db, branch_id, key, data, xl)
    photos = _copy_photos(_photo_paths(data), base / "фото")
    meta = {"last_at": datetime.now().isoformat(timespec="minutes"), "rows": sum(data["counts"].values()),
            "counts": data["counts"]}
    (base / "_index.json").write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
    return {"changed": changed, "rows": meta["rows"], "photos": photos}


def export_all(db: Session, branch_id) -> dict:
    return {k: export_section(db, branch_id, k) for k in SECTIONS}


# ---------- Excel ----------
def _labels(db: Session, data: dict, key: str) -> dict:
    """uuid (строкой) → понятная подпись: имена сотрудников, номера нарядов, названия деталей, ячейки…"""
    from ..models import PartCatalog, StockItem, User, WoPart, WorkOrder
    from . import audit_view as av
    out = {str(u.id): u.full_name for u in db.scalars(select(User))}
    orders = {o.id: o.number for o in db.scalars(select(WorkOrder))}
    out.update({str(k): v for k, v in orders.items()})
    cat = {c.id: c for c in db.scalars(select(PartCatalog))}
    for c in cat.values():
        out[str(c.id)] = " ".join(x for x in (c.article, c.name) if x)
    for s in db.scalars(select(StockItem)):
        c = cat.get(s.catalog_id)
        out[str(s.id)] = " · ".join(x for x in (s.code, c.name if c else "") if x)
    for p in db.scalars(select(WoPart)):
        nm = p.name or (cat[p.catalog_id].name if p.catalog_id in cat else "")
        out[str(p.id)] = f"{nm} · наряд {orders.get(p.work_order_id, '')}".strip(" ·")
    from ..models import Purchase, PurchaseLine, Supplier
    sup = {s.id: s.name for s in db.scalars(select(Supplier))}
    for p in db.scalars(select(Purchase)):
        out[str(p.id)] = " · ".join(x for x in ("Закупка", sup.get(p.supplier_id, ""), p.supplier_invoice,
                                                 p.ordered_on.strftime("%d.%m.%Y") if p.ordered_on else "") if x)
    for ln in db.scalars(select(PurchaseLine)):
        c = cat.get(ln.catalog_id)
        out[str(ln.id)] = f"{c.name if c else 'строка'} · {Decimal(ln.qty or 0).normalize():f} шт"
    for t in _tables(key):
        m = _model(t)
        if m is None or t.name in ("parts_catalog", "stock_items", "purchases", "purchase_lines"):
            continue
        for o in db.scalars(select(m)):
            lab = av._label_of(o, orders)
            if lab:
                out.setdefault(str(o.id), lab)
    return out


def _cell(col, v, labels: dict):
    if v is None or v == "":
        return ""
    if col is not None and col.key in VALUES and isinstance(v, str):
        return VALUES[col.key].get(v, v)
    if isinstance(v, bool):
        return "да" if v else "нет"
    if isinstance(v, (dict, list)):
        return json.dumps(v, ensure_ascii=False)[:500]
    s = str(v)
    if len(s) == 36 and s.count("-") == 4:
        return labels.get(s, s[:8])
    if col is not None and len(s) >= 19 and s[4:5] == "-" and s[10:11] == "T":
        try:
            from .attendance import local_tz
            return datetime.fromisoformat(s).astimezone(local_tz()).strftime("%d.%m.%Y %H:%M")
        except ValueError:
            return s
    if len(s) == 10 and s[4:5] == "-" and s[7:8] == "-":
        try:
            return date.fromisoformat(s).strftime("%d.%m.%Y")
        except ValueError:
            return s
    if col is not None and isinstance(ca._impl(col.type), Numeric):
        try:
            return float(Decimal(s))
        except (ArithmeticError, ValueError):
            pass
    return v


def stock_summary(db: Session, branch_id, data: dict, labels: dict):
    """Лист «Остатки»: позиция, ячейка, на складе, в резерве, свободно — посчитано по движениям из архива."""
    from .stock import ON_HAND_SIGN
    items = {r["id"]: r for r in data["tables"].get("stock_items", [])}
    cat = {r["id"]: r for r in data["tables"].get("parts_catalog", [])}
    loc = {r["id"]: r for r in data["tables"].get("locations", [])}
    bal: dict = {}
    for m in data["tables"].get("stock_movements", []):
        b = bal.setdefault(m["stock_item_id"], [Decimal(0), Decimal(0)])
        q = Decimal(str(m["qty"] or 0))
        b[0] += ON_HAND_SIGN.get(m["type"], 0) * q
        if m["type"] == "reserve":
            b[1] += q
        elif m["type"] == "unreserve" or (m["type"] == "issue" and m.get("wo_part_id")):
            b[1] -= q
    head = ["Код", "Артикул", "Название", "Бренд", "Раздел", "Ячейка", "На складе", "В резерве", "Свободно", "Закупка, ₴"]
    rows = []
    for iid, it in items.items():
        c = cat.get(it["catalog_id"], {})
        on, rs = bal.get(iid, [Decimal(0), Decimal(0)])
        rows.append([it.get("code") or "", c.get("article") or "", c.get("name") or "", c.get("brand") or "",
                     {"new": "новые", "used": "б/у"}.get(c.get("kind"), c.get("kind") or ""),
                     (loc.get(it.get("location_id")) or {}).get("label") or "", float(on), float(rs), float(on - rs),
                     float(Decimal(str(it.get("cost") or 0)))])
    rows.sort(key=lambda r: (r[4], r[2]))
    return "Остатки", head, rows


def tools_summary(db: Session, branch_id, data: dict, labels: dict):
    """Листы «У кого» (где сейчас каждый инструмент) и «История» (кто → кому, когда, под какой наряд)."""
    from ..models.tools import CHECK_KINDS, CHECK_RESULTS, TOOL_CATEGORIES, TOOL_REQ_KINDS, TOOL_STATUS
    T = data["tables"]
    cabs = {r["id"]: r["name"] for r in T.get("tool_cabinets", [])}
    shelves = {r["id"]: f"{cabs.get(r['cabinet_id'], '')} · {r['name']}".strip(" ·") for r in T.get("tool_shelves", [])}
    tools = {r["id"]: r for r in T.get("tools", [])}

    def tname(tid):
        t = tools.get(tid) or {}
        return f"{t.get('inv_no', '')} {t.get('name', '')}".strip()

    def who(uid):
        return labels.get(uid, "") if uid else ""

    def ts(s):
        try:
            from .attendance import local_tz
            return datetime.fromisoformat(s).astimezone(local_tz()).strftime("%d.%m.%Y %H:%M")
        except (TypeError, ValueError):
            return s or ""

    now_rows = []
    for t in sorted(tools.values(), key=lambda r: r.get("inv_no") or ""):
        where = who(t.get("holder_id")) or shelves.get(t.get("shelf_id")) or t.get("place") or "склад инструмента"
        now_rows.append([t.get("inv_no") or "", t.get("name") or "", TOOL_CATEGORIES.get(t.get("category"), t.get("category") or ""),
                         TOOL_STATUS.get(t.get("status"), t.get("status") or ""),
                         "на руках" if t.get("holder_id") else "в шкафу / на складе", where,
                         labels.get(t.get("work_order_id"), "") if t.get("work_order_id") else "",
                         float(Decimal(str(t.get("cost") or 0)))])
    MOVE = {"issue": "выдан", "return": "сдан", "writeoff": "списан", "lost": "утерян"}
    hist = []
    for m in T.get("tool_moves", []):
        frm, to = who(m.get("from_user")) or "склад", who(m.get("to_user")) or "склад"
        wo = labels.get(m.get("work_order_id"), "") if m.get("work_order_id") else ""
        text = f"{MOVE.get(m['kind'], m['kind'])}: {frm} → {to}" + (f" · под наряд {wo}" if wo else "")
        hist.append([m["created_at"], ts(m["created_at"]), tname(m["tool_id"]), "передача", text, m.get("comment") or "",
                     who(m.get("created_by"))])
    for r in T.get("tool_requests", []):
        wo = labels.get(r.get("work_order_id"), "") if r.get("work_order_id") else ""
        st = {"new": "ждёт кладовщика", "ready": "готово к выдаче", "done": "сделано", "cancel": "отменён"}.get(
            r.get("status"), r.get("status") or "")
        text = f"{TOOL_REQ_KINDS.get(r['kind'], r['kind'])}: {who(r['user_id'])}" + (f" · наряд {wo}" if wo else "") + \
            f" · {st}" + (f" · закрыл {who(r.get('done_by'))}" if r.get("done_by") else "") + \
            (f" · получил {ts(r.get('received_at'))}" if r.get("received_at") else "")
        hist.append([r["created_at"], ts(r["created_at"]), tname(r["tool_id"]), "запрос", text,
                     " ".join(x for x in (r.get("comment"), r.get("result_note")) if x), who(r.get("created_by"))])
    checks = {c["id"]: c for c in T.get("tool_checks", [])}
    for ln in T.get("tool_check_lines", []):
        c = checks.get(ln["check_id"], {})
        text = f"проверка ({CHECK_KINDS.get(c.get('kind'), c.get('kind') or '')}) у {who(c.get('user_id'))}: " \
               f"{CHECK_RESULTS.get(ln.get('result'), ln.get('result') or '')}"
        if Decimal(str(ln.get("charge") or 0)):
            text += f" · удержание {Decimal(str(ln['charge'])):.2f} ₴" + (" (утверждено)" if ln.get("charge_approved") else "")
        hist.append([ln["created_at"], ts(ln["created_at"]), tname(ln["tool_id"]), "проверка", text, ln.get("comment") or "",
                     who(ln.get("created_by"))])
    hist.sort(key=lambda r: (r[2], r[0]))
    return [("У кого", ["Инв. №", "Название", "Категория", "Состояние", "Где", "У кого / шкаф", "Под наряд",
                        "Стоимость, ₴"], now_rows),
            ("История", ["Когда", "Инструмент", "Вид", "Что было", "Комментарий", "Кто записал"],
             [r[1:] for r in hist])]


def razbor_summary(db: Session, branch_id, data: dict, labels: dict):
    """Листы «Доноры» (вложено, продано, в наряды, на полке, окупаемость — как в CRM) и «Продажи»."""
    from ..models import Donor
    from ..models.razbor import DELIVERY, DONOR_STATUS, SALE_STATUS
    from . import razbor as rz
    T = data["tables"]
    donors = []
    for d in sorted(db.scalars(select(Donor).where(Donor.branch_id == branch_id)), key=lambda d: d.code or ""):
        e = rz.economy(db, branch_id, d)
        donors.append([d.code or "", f"{d.make} {d.model}".strip(), d.year or "", d.vin or "",
                       d.bought_on.strftime("%d.%m.%Y") if d.bought_on else "", DONOR_STATUS.get(d.status, d.status),
                       float(d.purchase_price or 0), float(d.expenses or 0), float(e.invested), float(e.sold),
                       float(e.used_in_orders), float(e.on_shelf), float(e.profit), e.pct, e.parts_total, e.parts_left])
    carriers = {r["id"]: r["name"] for r in T.get("carriers", [])}
    sales = []
    for s in sorted(T.get("used_sales", []), key=lambda r: r.get("created_at") or ""):
        sales.append([_cell(Base.metadata.tables["used_sales"].c.created_at, s.get("created_at"), labels),
                      labels.get(s["stock_item_id"], ""), float(Decimal(str(s.get("qty") or 0))),
                      float(Decimal(str(s.get("price") or 0))), s.get("buyer_name") or "", s.get("buyer_phone") or "",
                      DELIVERY.get(s.get("delivery"), s.get("delivery") or ""),
                      carriers.get(s.get("carrier_id"), "") if s.get("carrier_id") else "", s.get("ttn") or "",
                      SALE_STATUS.get(s.get("status"), s.get("status") or ""),
                      _cell(Base.metadata.tables["used_sales"].c.sold_at, s.get("sold_at"), labels),
                      "новая с сайта" if s.get("site_new_id") else "б/у"])
    return [("Доноры", ["Код", "Машина", "Год", "VIN", "Куплен", "Статус", "Покупка, ₴", "Расходы, ₴", "Вложено, ₴",
                        "Продано, ₴", "В наряды СТО, ₴", "На полке, ₴", "Прибыль, ₴", "Окупаемость, %", "Деталей",
                        "Осталось деталей"], donors),
            ("Продажи", ["Когда", "Деталь", "Кол-во", "Сумма, ₴", "Покупатель", "Телефон", "Доставка", "Служба",
                         "ТТН", "Статус", "Продано", "Что"], sales)]


def people_summary(db: Session, branch_id, data: dict, labels: dict):
    """Листы «Сотрудники», «Зарплата по неделям» (начислено / удержано / выдано по каждому) и «Кассы» (сдачи)."""
    from datetime import timedelta
    T = data["tables"]
    roles = {r["id"]: r["name"] for r in T.get("roles", [])}
    cards = {}
    for c in T.get("staff_cards", []):
        cards.setdefault(c["user_id"], []).append(c.get("label") or c.get("uid") or "")
    people = []
    for u in sorted(T.get("users", []), key=lambda r: (not r.get("active"), r.get("full_name") or "")):
        people.append([u.get("full_name") or "", u.get("login") or "", roles.get(u.get("role_id"), ""), u.get("phone") or "",
                       _cell(None, u.get("hired_on"), labels), _cell(None, u.get("dismissed_on"), labels),
                       "работает" if u.get("active") else "не работает",
                       VALUES["pay_method"].get(u.get("pay_method") or "", u.get("pay_method") or ""),
                       ", ".join(cards.get(u["id"], []))])
    D = lambda x: Decimal(str(x or 0))   # noqa: E731

    def monday(s):
        d = date.fromisoformat(str(s)[:10])
        return d - timedelta(days=d.weekday())

    weeks: dict = {}
    for a in T.get("payroll_accruals", []):
        if a.get("status") == "cancelled":
            continue
        w = weeks.setdefault((monday(a["on_date"]), a["user_id"]), [D(0), D(0), D(0)])
        amt = D(a.get("amount"))
        if a.get("kind") == "deduction" or amt < 0:
            w[1] += abs(amt)
        else:
            w[0] += amt
    for p in T.get("payroll_payouts", []):
        if not p.get("paid_on"):
            continue
        w = weeks.setdefault((monday(p["period_from"]), p["user_id"]), [D(0), D(0), D(0)])
        w[2] += D(p.get("amount"))
    wk_status = {}
    pw = {r["id"]: r for r in T.get("pay_weeks", [])}
    for pp in T.get("pay_week_people", []):
        w = pw.get(pp["week_id"])
        if w:
            wk_status[(date.fromisoformat(str(w["week_start"])[:10]), pp["user_id"])] = pp.get("status") or ""
    ST = {"open": "открыта", "checked": "проверено", "approved": "утверждено", "paid": "выдано"}
    pay = []
    for (mon, uid), (acc, ded, paid) in sorted(weeks.items(), key=lambda x: (x[0][0], labels.get(x[0][1], "")), reverse=True):
        pay.append([f"{mon:%d.%m.%Y} – {mon + timedelta(days=6):%d.%m.%Y}", labels.get(uid, ""), float(acc), float(ded),
                    float(acc - ded), float(paid), float(acc - ded - paid),
                    ST.get(wk_status.get((mon, uid), ""), wk_status.get((mon, uid), ""))])
    DESK = {"sto": "Касса СТО", "razbor": "Касса разбора"}
    SHORT = {"": "", "pending": "ждёт решения директора", "ok": "списано на СТО", "charge": "удержано с кассира"}
    cash = []
    for h in sorted(T.get("cash_handovers", []), key=lambda r: r.get("closed_at") or "", reverse=True):
        expect = D(h.get("opening")) + D(h.get("in_cash")) - D(h.get("out_cash"))
        diff = D(h.get("fact_cash")) - expect
        cash.append([DESK.get(h.get("desk"), h.get("desk") or ""), _cell(Base.metadata.tables["cash_handovers"].c.opened_at,
                     h.get("opened_at"), labels), _cell(Base.metadata.tables["cash_handovers"].c.closed_at, h.get("closed_at"), labels),
                     labels.get(h.get("created_by"), "") if h.get("created_by") else "", float(D(h.get("opening"))),
                     float(D(h.get("in_cash"))), float(D(h.get("in_terminal"))), float(D(h.get("fact_cash"))),
                     float(D(h.get("fact_terminal"))), float(diff), float(D(h.get("float_left"))),
                     "принята" if h.get("status") == "accepted" else "сдана, ждёт приёма",
                     labels.get(h.get("accepted_by"), "") if h.get("accepted_by") else "",
                     SHORT.get(h.get("short_state") or "", h.get("short_state") or ""), h.get("reason") or ""])
    return [("Сотрудники", ["ФИО", "Логин", "Должность", "Телефон", "Принят", "Уволен", "Сейчас", "Как платим", "Карты"],
             people),
            ("Зарплата по неделям", ["Неделя", "Сотрудник", "Начислено, ₴", "Удержано, ₴", "К выдаче, ₴", "Выдано, ₴",
                                     "Осталось выдать, ₴", "Этап"], pay),
            ("Кассы", ["Касса", "Смена с", "Сдана", "Кассир", "Размен, ₴", "Наличные за смену, ₴", "Терминал, ₴",
                       "Факт наличных, ₴", "Факт терминал, ₴", "Разница наличных, ₴", "Оставил на размен, ₴", "Статус",
                       "Принял", "Недостача", "Причина"], cash)]


def books_summary(db: Session, branch_id, data: dict, labels: dict):
    """03.12.2026 (брат): вся бухгалтерия для глаз — «По месяцам» (как «Кабинет»), «Оплаты», «Продажи разбора»,
    «Закупки», «Зарплата по месяцам», «Кассы», «Расходы». Цифры — из базы (все разделы), не только из этого архива."""
    from sqlalchemy import func as F
    from ..models import (CashHandover, Client, Expense, Payment, PayrollAccrual, PayrollPayout, PartCatalog, Purchase,
                          PurchaseLine, StockItem, Supplier, UsedSale, User, WorkOrder)
    from ..models.money import PAY_METHODS, PAY_PURPOSES
    from . import expenses as esvc
    from . import reports as rsvc
    from .attendance import local_tz
    tz = local_tz()
    f = lambda v: float(Decimal(str(v or 0)))   # noqa: E731

    def loc(dt, fmt="%d.%m.%Y %H:%M"):
        if not dt:
            return ""
        from datetime import timezone as _tz
        return (dt if dt.tzinfo else dt.replace(tzinfo=_tz.utc)).astimezone(tz).strftime(fmt)

    people = {u.id: u.full_name for u in db.scalars(select(User).where(User.branch_id == branch_id))}
    # --- По месяцам: с первого месяца, где были деньги, по текущий ---
    firsts = [db.scalar(select(F.min(Payment.created_at)).where(Payment.branch_id == branch_id)),
              db.scalar(select(F.min(UsedSale.sold_at)).where(UsedSale.branch_id == branch_id, UsedSale.status == "sold")),
              db.scalar(select(F.min(Expense.spent_on)).where(Expense.branch_id == branch_id)),
              db.scalar(select(F.min(Purchase.created_at)).where(Purchase.branch_id == branch_id))]
    pa = db.scalar(select(F.min(PayrollAccrual.on_date)).where(PayrollAccrual.branch_id == branch_id))
    days = [x.date() if isinstance(x, datetime) else x for x in firsts if x] + ([pa] if pa else [])
    today = date.today()
    y, m = (min(days).year, min(days).month) if days else (today.year, today.month)
    months = []
    while (y, m) <= (today.year, today.month) and len(months) < 120:
        months.append((y, m))
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    by_month = []
    for y, m in reversed(months):
        d1, d2 = date(y, m, 1), rsvc._month_end(y, m)
        d = rsvc.directions(db, branch_id, d1, d2)
        mo = rsvc.money_for(db, branch_id, d1, d2)
        S, R, A = d["sto"], d["razbor"], d["all"]
        by_month.append([f"{rsvc.MONTHS_FULL[m - 1].capitalize()} {y}", f(mo.revenue), f(S["revenue"]), f(R["revenue"]),
                         S["n_orders"], f(S["parts_cost"] + S["side_cost"]), f(mo.purchases), f(S["payroll"] + R["payroll"]),
                         f(mo.payroll_paid), f(S["losses"]), f(R["invested"]), f(A["expenses"]), f(S["profit"]),
                         f(R["profit"]), f(A["profit"])])
    # --- Оплаты нарядов и возвраты ---
    pays = db.scalars(select(Payment).where(Payment.branch_id == branch_id).order_by(Payment.created_at.desc())).all()
    wos = {w.id: w for w in db.scalars(select(WorkOrder).where(WorkOrder.branch_id == branch_id))}
    cls = {c.id: c.full_name for c in db.scalars(select(Client).where(Client.branch_id == branch_id))}
    pay_rows = [[loc(p.created_at), wos[p.work_order_id].number if p.work_order_id in wos else "",
                 cls.get(wos[p.work_order_id].client_id, "") if p.work_order_id in wos else "",
                 PAY_PURPOSES.get(p.purpose, p.purpose), PAY_METHODS.get(p.method, p.method), f(p.amount),
                 people.get(p.created_by, ""), p.receipt_no or "", p.comment or ""] for p in pays]
    # --- Продажи разбора (и новые запчасти на сторону) ---
    sales = db.scalars(select(UsedSale).where(UsedSale.branch_id == branch_id, UsedSale.status.in_(("sold", "returned")))
                       .order_by(UsedSale.sold_at.desc())).all()
    items = {i.id: i for i in db.scalars(select(StockItem).where(StockItem.id.in_({s.stock_item_id for s in sales})))} if sales else {}
    cats = {c.id: c for c in db.scalars(select(PartCatalog).where(PartCatalog.id.in_({i.catalog_id for i in items.values()})))} if items else {}
    sale_rows = []
    for s in sales:
        i = items.get(s.stock_item_id)
        c = cats.get(i.catalog_id) if i else None
        new = bool(s.site_new_id) or bool(c and c.kind != "used")
        sale_rows.append([loc(s.sold_at), (i.code + " ") if i and i.code else "", c.name if c else "",
                          "новая (выручка СТО)" if new else "б/у (разбор)", f(s.qty), f(s.price),
                          VALUES["pay_method"].get(s.pay_method or "", s.pay_method or ""), s.buyer_name or "",
                          "возврат" if s.status == "returned" else "продано", people.get(s.created_by, "")])
    # --- Закупки у поставщиков ---
    sups = {x.id: x.name for x in db.scalars(select(Supplier))}
    purch = db.scalars(select(Purchase).where(Purchase.branch_id == branch_id, Purchase.status != "draft")
                       .order_by(Purchase.created_at.desc())).all()
    sums = dict(db.execute(select(PurchaseLine.purchase_id, F.sum(PurchaseLine.price * PurchaseLine.qty))
                           .group_by(PurchaseLine.purchase_id)).all())
    pur_rows = [[p.ordered_on.strftime("%d.%m.%Y") if p.ordered_on else loc(p.created_at, "%d.%m.%Y"),
                 sups.get(p.supplier_id, ""), p.supplier_invoice or "", wos[p.work_order_id].number if p.work_order_id in wos else "",
                 f(sums.get(p.id)), VALUES["status"].get(p.status, p.status), people.get(p.created_by, "")] for p in purch]
    # --- Зарплата по месяцам и людям ---
    pm: dict = {}
    for a in db.scalars(select(PayrollAccrual).where(PayrollAccrual.branch_id == branch_id,
                                                     PayrollAccrual.status != "cancelled")):
        r = pm.setdefault((a.on_date.year, a.on_date.month, a.user_id), [Decimal(0)] * 4)
        amt = Decimal(a.amount or 0)
        if a.kind == "deduction" or amt < 0:
            r[2] += abs(amt)
        elif a.kind == "addon":
            r[1] += amt
        else:
            r[0] += amt
    for p in db.scalars(select(PayrollPayout).where(PayrollPayout.branch_id == branch_id, PayrollPayout.paid_on.is_not(None))):
        r = pm.setdefault((p.paid_on.year, p.paid_on.month, p.user_id), [Decimal(0)] * 4)
        r[3] += Decimal(p.amount or 0)
    pay_people = [[f"{rsvc.MONTHS_FULL[mm - 1].capitalize()} {yy}", people.get(uid, ""), f(v[0]), f(v[1]), f(v[2]),
                   f(v[0] + v[1] - v[2]), f(v[3])]
                  for (yy, mm, uid), v in sorted(pm.items(), key=lambda x: (x[0][0], x[0][1], people.get(x[0][2], "")),
                                                 reverse=True)]
    # --- Кассы ---
    DESK = {"sto": "Касса СТО", "razbor": "Касса разбора"}
    cash = []
    for h in db.scalars(select(CashHandover).where(CashHandover.branch_id == branch_id).order_by(CashHandover.closed_at.desc())):
        cash.append([DESK.get(h.desk, h.desk), loc(h.opened_at), loc(h.closed_at), people.get(h.created_by, ""),
                     f(h.opening), f(h.in_cash), f(h.out_cash), f(h.exp_cash), f(h.fact_cash), f(h.in_terminal),
                     f(h.fact_terminal), f(h.diff), f(h.float_left),
                     "принята" if h.status == "accepted" else "ждёт приёма", people.get(h.accepted_by, ""), h.reason or ""])
    # --- Расходы ---
    exp_rows = []
    for e in db.scalars(select(Expense).where(Expense.branch_id == branch_id).order_by(Expense.spent_on.desc())):
        exp_rows.append([loc(e.spent_on, "%d.%m.%Y"), esvc.CATEGORIES.get(e.category, e.category), e.title or "",
                         esvc.DIRECTIONS.get(e.direction, e.direction), esvc.METHODS.get(e.method, e.method),
                         esvc.DESKS.get(e.from_desk or "", ""), f(e.amount), people.get(e.created_by, ""), e.note or "",
                         "убран: " + (e.removed_reason or "") if e.removed_at else "", "есть" if e.photo else ""])
    return [
        ("По месяцам", ["Месяц", "Пришло денег (обе кассы), ₴", "Выручка СТО, ₴", "Выручка разбора, ₴", "Нарядов оплачено",
                        "Себестоимость запчастей, ₴", "Закупки у поставщиков, ₴", "Зарплата начислена, ₴",
                        "Зарплата выдана, ₴", "Списания, ₴", "Вложено в машины разбора, ₴", "Расходы СТО, ₴",
                        "Прибыль СТО, ₴", "Прибыль разбора, ₴", "Прибыль всего, ₴"], by_month),
        ("Оплаты", ["Когда", "Наряд", "Клиент", "Назначение", "Способ", "Сумма, ₴", "Принял", "Чек", "Комментарий"], pay_rows),
        ("Продажи разбора", ["Когда", "Код", "Деталь", "Что", "Кол-во", "Сумма, ₴", "Оплата", "Покупатель", "Статус",
                             "Оформил"], sale_rows),
        ("Закупки", ["Заказано", "Поставщик", "Накладная", "Наряд", "Сумма, ₴", "Статус", "Заказал"], pur_rows),
        ("Зарплата по месяцам", ["Месяц", "Сотрудник", "Начислено, ₴", "Доплаты, ₴", "Удержано, ₴", "Итого, ₴",
                                 "Выдано, ₴"], pay_people),
        ("Кассы", ["Касса", "Смена с", "Сдана", "Кассир", "Размен, ₴", "Наличные за смену, ₴", "Расходы из кассы, ₴",
                   "Наличных должно быть, ₴", "Факт наличных, ₴", "Терминал, ₴", "Факт терминал, ₴", "Разница, ₴",
                   "Оставил на размен, ₴", "Статус", "Принял", "Причина"], cash),
        ("Расходы", ["Когда", "Категория", "На что", "Чей", "Как платили", "Из кассы", "Сумма, ₴", "Записал",
                     "Комментарий", "Убран", "Фото чека"], exp_rows),
    ]


SETTING_NAMES = {
    "branding": "Оформление и название", "order_number": "Номер наряда", "schedule": "Запись и рабочие часы",
    "attendance": "Табель", "payroll": "Зарплата", "pricing": "Цены и наценки", "cash": "Касса", "keys": "Ячейки ключей",
    "labels": "Наклейки и принтер", "photos": "Фото", "client_archive": "Архив", "master_queue": "Очередь мастеров",
    "report_doc": "Шаблон документов", "session": "Вход и выход", "razbor_catalog": "Справочник разбора",
    "grants_once": "Однократные обновления CRM",
}


def settings_summary(db: Session, branch_id, data: dict, labels: dict):
    """Лист «Настройки»: СТО, нумерация, каждая настройка строкой «раздел · параметр = значение»; рабочие места; мойка."""
    from ..models.org import PLACE_KINDS
    T = data["tables"]
    rows = []
    for b in T.get("branches", []):
        rows += [["СТО", "Название", b.get("name") or ""], ["СТО", "Город", b.get("city") or ""],
                 ["СТО", "Код (в номере наряда)", b.get("code") or ""]]
    for c in T.get("order_counters", []):
        rows.append(["Номер наряда", f"Последний номер за {c['year']}", c.get("last") or 0])
    for s in sorted(T.get("settings", []), key=lambda r: SETTING_NAMES.get(r["key"], r["key"])):
        val = s.get("value") or {}
        for k, v in (val.items() if isinstance(val, dict) else [("", val)]):
            if isinstance(v, (dict, list)):
                v = json.dumps(v, ensure_ascii=False)[:300]
            elif isinstance(v, bool):
                v = "да" if v else "нет"
            rows.append([SETTING_NAMES.get(s["key"], s["key"]), k, v if v not in (None,) else ""])
    places = []
    for p in sorted(T.get("lifts", []), key=lambda r: (r.get("kind") or "", r.get("number") or 0)):
        places.append([(PLACE_KINDS.get(p.get("kind") or "lift") or (p.get("kind") or "",))[0], p.get("number") or "", p.get("name") or "",
                       labels.get(p.get("mechanic_id"), "") if p.get("mechanic_id") else "", "да" if p.get("active") else "нет"])
    wash = []
    for w in sorted(T.get("wash_services", []), key=lambda r: (r.get("kind") or "", r.get("sort") or 0)):
        wash.append([{"wash": "мойка", "detail": "детейлинг"}.get(w.get("kind"), w.get("kind") or ""), w.get("name") or "",
                     float(Decimal(str(w.get("price_car") or 0))), float(Decimal(str(w.get("price_suv") or 0))),
                     float(Decimal(str(w.get("price_bus") or 0))), w.get("minutes") or 0, "да" if w.get("active") else "скрыта"])
    return [("Настройки", ["Раздел", "Параметр", "Значение"], rows),
            ("Рабочие места", ["Вид", "Номер", "Подпись", "Мастер", "Работает"], places),
            ("Прайс мойки", ["Вид", "Услуга", "Легковая, ₴", "Кроссовер, ₴", "Бус, ₴", "Минут", "Показывать"], wash)]


def work_summary(db: Session, branch_id, data: dict, labels: dict):
    """Листы «Записи» (кто, когда, к какому мастеру, что делать, чем закончилось) и «Работа мастеров» (таймеры)."""
    T = data["tables"]
    from ..models.schedule import APPT_STATUS as AST
    ac = Base.metadata.tables["appointments"].c
    appts = []
    for a in sorted(T.get("appointments", []), key=lambda r: r.get("start_at") or "", reverse=True):
        appts.append([_cell(ac.start_at, a.get("start_at"), labels), a.get("duration_min") or 0,
                      a.get("client_name") or labels.get(a.get("client_id"), "") if a.get("client_id") else a.get("client_name") or "",
                      a.get("phone") or "", " ".join(x for x in (a.get("car"), a.get("plate")) if x),
                      labels.get(a.get("mechanic_id"), "") if a.get("mechanic_id") else "", a.get("work") or "",
                      AST.get(a.get("status"), a.get("status") or ""), a.get("note") or ""])
    sc = Base.metadata.tables["wo_work_sessions"].c
    sess = []
    for s in sorted(T.get("wo_work_sessions", []), key=lambda r: r.get("started_at") or "", reverse=True):
        mins = ""
        try:
            if s.get("ended_at"):
                mins = int((datetime.fromisoformat(s["ended_at"]) - datetime.fromisoformat(s["started_at"])).total_seconds() // 60)
        except (TypeError, ValueError):
            pass
        sess.append([labels.get(s.get("mechanic_id"), ""), labels.get(s.get("work_order_id"), ""),
                     labels.get(s.get("wo_work_id"), "") if s.get("wo_work_id") else "",
                     "пауза" if s.get("kind") == "pause" else "работа", _cell(sc.started_at, s.get("started_at"), labels),
                     _cell(sc.ended_at, s.get("ended_at"), labels) or "идёт сейчас", mins, s.get("pause_reason") or ""])
    return [("Записи", ["Когда", "Минут", "Клиент", "Телефон", "Машина", "Мастер", "Что делать", "Итог", "Заметка"], appts),
            ("Работа мастеров", ["Мастер", "Наряд", "Работа", "Что", "Начал", "Закончил", "Минут", "Причина паузы"], sess)]


def write_xlsx(db: Session, branch_id, key: str, data: dict, path: Path):
    from openpyxl import Workbook
    from openpyxl.cell import WriteOnlyCell
    from openpyxl.styles import Font
    from . import audit_view as av
    labels = _labels(db, data, key)
    wb = Workbook(write_only=True)
    bold = Font(bold=True)

    def sheet(title, head, rows, note=""):
        import re
        ws = wb.create_sheet(re.sub(r"[\[\]:*?/\\]", "-", title)[:31])   # Excel не пускает эти знаки в названия листов
        if note:
            ws.append([WriteOnlyCell(ws, value=note)])
        cells = []
        for h in head:
            c = WriteOnlyCell(ws, value=h)
            c.font = bold
            cells.append(c)
        ws.append(cells)
        for r in rows:
            ws.append(r)

    fn = SECTIONS[key].get("summary")
    if fn:
        res = globals()[fn](db, branch_id, data, labels)
        for t, h, rows in (res if isinstance(res, list) else [res]):
            sheet(t, h, rows, f"{SECTIONS[key]['title']} · {t} · {datetime.now():%d.%m.%Y %H:%M}")
    used = set()
    for t in _tables(key):
        rows = data["tables"].get(t.name, [])
        cols = [c for c in t.columns if c.key not in ("branch_id",)]
        title = av.TABLE_NAMES.get(t.name, t.name)[:28]
        while title in used:
            title += "_"
        used.add(title)
        head = [HEAD.get(c.key) or av.FIELD_NAMES.get(c.key, c.key) for c in cols]
        sheet(title, head, [[_cell(c, r.get(c.key), labels) for c in cols] for r in rows],
              f"{av.TABLE_NAMES.get(t.name, t.name)} · строк: {len(rows)}")
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    wb.save(tmp)
    replace_file(tmp, path)


def replace_file(tmp: Path, path: Path) -> Path:
    """Заменить файл; если он открыт в Excel (Windows не даёт) — сохранить рядом «… (новый ДД.ММ ЧЧ-ММ).xlsx»."""
    try:
        tmp.replace(path)
        return path
    except PermissionError:
        alt = path.with_name(f"{path.stem} (новый {datetime.now():%d.%m %H-%M}){path.suffix}")
        try:
            tmp.replace(alt)
        except OSError:
            tmp.unlink(missing_ok=True)
            return path
        return alt


# ---------- Восстановление ----------
def read_doc(base: Path, key: str) -> tuple[dict | None, str, Path]:
    """Прочитать «данные.json» раздела. base — папка раздела или общая папка архива. → (данные, ошибка, папка раздела)."""
    f = base / JSON_NAME
    if not f.exists():
        alt = base / SECTIONS[key]["folder"] / JSON_NAME   # указали общую папку архива
        f = alt if alt.exists() else f
    try:
        d = json.loads(f.read_text(encoding="utf-8"))
    except OSError:
        return None, f"Нет файла «{JSON_NAME}» в папке {f.parent}", f.parent
    except ValueError:
        return None, f"Файл не читается: {f}", f.parent
    if d.get("format") != FORMAT or d.get("section") != key:
        return None, f"Это не архив раздела «{SECTIONS[key]['title']}»: {f}", f.parent
    return d, "", f.parent


# «То же самое под другим номером» (после переустановки CRM сама завела админа, должности, права): строка архива
# не добавляется, а привязывается к существующей — тот же логин = тот же человек, тот же код = та же должность.
# Все ссылки на неё (в любом разделе, и потом в журнале) переводятся на существующую. Замены хранятся в настройке
# «archive_ids», чтобы разделы, восстановленные позже, знали о них.
MATCH = {
    "roles": ("code",), "users": ("login",), "role_permissions": ("role_id", "permission"),
    "user_permissions": ("user_id", "permission"), "staff_cards": ("uid",), "access_points": ("name",),
    "pay_weeks": ("week_start",), "pay_week_people": ("week_id", "user_id"),
    "settings": ("key",), "order_counters": ("year",),
}
# Колонки со ссылкой на сотрудника без связи в базе (кто подготовил, кто решил …)
USER_COLS = {"user_id", "holder_id", "charge_user_id", "works_with_id", "boss_id", "via_admin_id", "site_posted_by", "from_id",
             "to_id", "to_ids", "handover_from"}


def is_user_col(col) -> bool:
    if col.foreign_keys:
        return next(iter(col.foreign_keys)).column.table.name == "users"
    return col.key in USER_COLS or col.key.endswith("_by")


def load_ids(db: Session, branch_id) -> dict:
    from . import settings as st
    return st.get(db, branch_id, "archive_ids").get("map") or {}


def map_value(col, v, ids: dict):
    """Значение колонки → с учётом замен «архивный номер → существующий»."""
    if v is None or not ids:
        return v
    if isinstance(v, list):   # список сотрудников («кому» в сообщении)
        if col.key in USER_COLS:
            return [ids.get("users", {}).get(str(x), x) for x in v]
        return v
    if col.foreign_keys:
        tname = next(iter(col.foreign_keys)).column.table.name
    elif is_user_col(col):
        tname = "users"
    else:
        return v
    new = ids.get(tname, {}).get(str(v))
    return uuid.UUID(new) if new else v


def restore(db: Session, doc: dict, branch_id, user_id, dry: bool = False, base: Path | None = None) -> dict:
    """Добавить строки, которых нет (по id); дозаполнить пустые связи из архива. dry — только посчитать."""
    added: dict = {}
    skipped: dict = {}
    matched: dict = {}
    relinked = filled = 0
    known: dict[str, set] = {}
    ids = load_ids(db, branch_id)
    ids_before = json.dumps(ids, sort_keys=True)

    def has(table, value) -> bool:
        s = known.setdefault(table.name, set())
        if value in s:
            return True
        pk = list(table.primary_key.columns)[0]   # обычно id; у справочника прав — code
        if db.scalar(select(pk).where(pk == value)) is not None:
            s.add(value)
            return True
        return False

    key = doc["section"]
    tables = _tables(key)
    for t in tables:
        rows = {r["id"]: r for r in doc["tables"].get(t.name, []) if r.get("id")}
        if not rows:
            continue
        if t.name == "branches":          # СТО одна — переносим её данные на эту установку, вторую не заводим
            filled += _restore_branch(db, t, rows, branch_id, ids, dry)
            continue
        if t.name == "settings":
            rows = {k: v for k, v in rows.items() if v.get("key") not in SKIP_SETTINGS}
        cols = {c.key: c for c in t.columns}
        present = ca._existing(db, t, {uuid.UUID(i) for i in rows})
        known.setdefault(t.name, set()).update(present)
        mkeys = MATCH.get(t.name)
        existing_keys: dict = {}
        if mkeys:
            q = select(t.c.id, *[t.c[k] for k in mkeys])
            if "branch_id" in t.c and t.name not in ("users",):
                q = q.where(t.c.branch_id == branch_id)
            for row in db.execute(q):
                existing_keys[tuple(str(x).strip().lower() for x in row[1:])] = row[0]
        new = []
        for rid, r in rows.items():
            u = uuid.UUID(rid)
            if u in present:
                continue
            if rid in ids.get(t.name, {}):        # уже привязан к существующей при прошлом восстановлении
                continue
            vals = {k: map_value(cols[k], ca._py(cols[k], v), ids) for k, v in r.items() if k in cols}
            if "branch_id" in cols:
                vals["branch_id"] = branch_id
            if mkeys:
                mk = tuple(str(vals.get(k)).strip().lower() for k in mkeys)
                hit = existing_keys.get(mk)
                if hit is not None:
                    ids.setdefault(t.name, {})[rid] = str(hit)
                    matched[t.name] = matched.get(t.name, 0) + 1
                    if not dry:   # у существующей дозаполнить только пустые поля (заполненное не трогаем)
                        filled += MERGE.get(t.name, _fill_empty)(db, t, hit, vals)
                    continue
                existing_keys[mk] = u
            ok = True
            for col in t.columns:
                if col.key in ("id", "branch_id") or not col.foreign_keys:
                    continue
                v = vals.get(col.key)
                if v is None:
                    continue
                target = next(iter(col.foreign_keys)).column.table
                if target is t and str(v) in rows:
                    vals[col.key] = None          # родитель из этой же таблицы — дозаполним ниже
                    continue
                if has(target, v):
                    continue
                if col.nullable:
                    vals[col.key] = None          # дозаполнится, когда восстановят тот раздел
                else:
                    ok = False
                    break
            if not ok:
                skipped[t.name] = skipped.get(t.name, 0) + 1
                continue
            new.append(vals)
            known[t.name].add(u)
        added[t.name] = len(new)
        if dry or not new:
            continue
        for i in range(0, len(new), 500):
            sp = db.begin_nested()
            try:
                db.execute(t.insert(), new[i:i + 500])
                sp.commit()
            except Exception:
                sp.rollback()
                for v in new[i:i + 500]:   # по одной — чтобы плохая строка не тянула остальные
                    sp2 = db.begin_nested()
                    try:
                        db.execute(t.insert().values(**v))
                        sp2.commit()
                    except Exception:
                        sp2.rollback()
                        added[t.name] -= 1
                        skipped[t.name] = skipped.get(t.name, 0) + 1
    # Дозаполнить пустые связи (родитель в той же таблице, другой раздел, сотрудник), если цель теперь есть
    for t in tables:
        relinked += relink(db, t, doc["tables"].get(t.name, []), ids, has, dry)
    dupes = 0 if dry else _drop_seeded_dupes(db, doc, branch_id)
    photos = 0
    if base is not None and not dry:
        photos = restore_photos(doc, base)
    if not dry:
        from ..audit import write
        if json.dumps(ids, sort_keys=True) != ids_before:
            from . import settings as st
            st.put(db, branch_id, "archive_ids", {"map": ids})
        write(db, "data_archive", key, "restore",
              {"added": sum(added.values()), "relinked": relinked, "skipped": sum(skipped.values()), "photos": photos,
               "dupes": dupes, "matched": sum(matched.values()), "filled": filled})
        db.commit()
    return {"added": added, "total": sum(added.values()), "skipped": skipped, "relinked": relinked, "photos": photos,
            "dupes": dupes, "matched": matched, "filled": filled,
            "in_archive": sum(len(v) for v in doc["tables"].values())}


def relink(db: Session, t, rows: list, ids: dict, has=None, dry: bool = False) -> int:
    """Строки уже в базе, а связь у них пустая (при восстановлении цели ещё не было) — заполнить из архива, если
    цель теперь есть. «Изменено» — как в архиве. Общая для разделов и архива клиентов. Возвращает, сколько связей."""
    if has is None:
        def has(table, value):
            pk = list(table.primary_key.columns)[0]
            return db.scalar(select(pk).where(pk == value)) is not None
    n = 0
    for col in t.columns:
        if col.key in ("id", "branch_id") or not col.nullable or not col.foreign_keys:
            continue
        target = next(iter(col.foreign_keys)).column.table
        want = {r["id"]: r[col.key] for r in rows if r.get(col.key)}
        if not want:
            continue
        row_ids = [uuid.UUID(i) for i in want]
        empty = set()
        for i in range(0, len(row_ids), 500):
            empty |= set(db.scalars(select(t.c.id).where(t.c.id.in_(row_ids[i:i + 500]), t.c[col.key].is_(None))))
        for rid in empty:
            v = map_value(col, ca._py(col, want[str(rid)]), ids)
            if v is not None and has(target, v):
                n += 1
                if not dry:
                    vals = {col.key: v}
                    if "updated_at" in t.c:   # «изменено» — как в архиве, а не сейчас
                        orig = next((r for r in rows if r["id"] == str(rid)), {}).get("updated_at")
                        if orig:
                            vals["updated_at"] = ca._py(t.c.updated_at, orig)
                    db.execute(update(t).where(t.c.id == rid).values(vals))
    return n


NO_FILL = {"id", "branch_id", "created_at", "updated_at", "created_by"}


def _restore_branch(db: Session, t, rows: dict, branch_id, ids: dict, dry: bool) -> int:
    """СТО в CRM одна. Архив от другой установки (номер другой) — название, город и код (идёт в номер наряда)
    переносим на эту. Та же установка — ничего не делаем."""
    r = next(iter(rows.values()))
    if r["id"].replace("-", "") == branch_id.hex:
        return 0
    ids.setdefault("branches", {})[r["id"]] = str(branch_id)
    upd = {k: r[k] for k in ("name", "city", "code") if r.get(k)}
    cur = db.execute(select(t).where(t.c.id == branch_id)).first()
    changed = {k: v for k, v in upd.items() if cur is not None and cur._mapping.get(k) != v}
    if changed and not dry:
        db.execute(update(t).where(t.c.id == branch_id).values(changed))
    return len(changed)


# Значения, которые CRM записывает сама при первом запуске (а не человек), — при восстановлении главный архив
AUTO_SET = {"attendance": {"alerts_from"}, "cash": {"start_sto", "start_razbor"}}


def _merge_setting(db: Session, t, row_id, vals: dict) -> int:
    """Настройка уже есть: то, что здесь уже изменили (отличается от заводского), остаётся; остальное — из архива."""
    from . import settings as st
    cur = db.execute(select(t).where(t.c.id == row_id)).first()
    if cur is None:
        return 0
    key, now_v = cur._mapping["key"], dict(cur._mapping["value"] or {})
    arch = dict(vals.get("value") or {})
    base = st.DEFAULTS.get(key, {})
    auto = AUTO_SET.get(key, set())
    mine = {k: v for k, v in now_v.items()                                         # изменено здесь
            if (k not in base or base.get(k) != v) and not (k in auto and k in arch)}
    new = {**now_v, **arch, **mine}
    if new == now_v:
        return 0
    db.execute(update(t).where(t.c.id == row_id).values(value=new))
    return sum(1 for k in new if now_v.get(k) != new[k])


def _merge_counter(db: Session, t, row_id, vals: dict) -> int:
    """Счётчик номеров нарядов: большее из двух — новые наряды не получат номера старых."""
    cur = db.execute(select(t.c.last).where(t.c.id == row_id)).scalar() or 0
    want = int(vals.get("last") or 0)
    if want > cur:
        db.execute(update(t).where(t.c.id == row_id).values(last=want))
        return 1
    return 0


MERGE = {"settings": _merge_setting, "order_counters": _merge_counter}


def _fill_empty(db: Session, t, row_id, vals: dict) -> int:
    """Строка уже есть (тот же логин / код): заполнить из архива поля, которые в CRM пустые. Возвращает, сколько полей."""
    cur = db.execute(select(t).where(t.c.id == row_id)).first()
    if cur is None:
        return 0
    cur = cur._mapping
    upd = {}
    for k, v in vals.items():
        if k in NO_FILL or k in EXCLUDE.get(t.name, ()) or v in (None, "") or k not in t.c:
            continue
        if cur.get(k) in (None, ""):
            upd[k] = v
    if upd:
        db.execute(update(t).where(t.c.id == row_id).values(upd))
    return len(upd)


# Справочники, которые CRM заводит сама, когда они пустые (бренды, категории склада). После переустановки они уже
# есть с новыми номерами — а из архива приходят те же с прежними. Двойник = строка не из архива с тем же
# названием (у категорий — тот же раздел и тот же путь «родитель › имя»), на которую никто не ссылается.
# keys — что сравниваем; parent_id — путь «родитель › имя»; owner — строка-хозяин в другой таблице (модель → марка).
# Порядок важен: модели раньше марок (иначе марку держит её модель-двойник).
SEEDED = {
    "brands": {"keys": ("name",)},
    "stock_categories": {"keys": ("section", "name")},
    "razbor_categories": {"keys": ("name",)},
    "carriers": {"keys": ("name",)},
    "razbor_models": {"keys": ("name",), "owner": ("make_id", "razbor_makes")},
    "razbor_makes": {"keys": ("name",)},
    "lifts": {"keys": ("kind", "number")},
    "wash_boxes": {"keys": ("number",)},
    "wash_services": {"keys": ("kind", "name")},
}


def _drop_seeded_dupes(db: Session, doc: dict, branch_id) -> int:
    from sqlalchemy import delete
    n = 0
    for tname, conf in SEEDED.items():
        keys, owner = conf["keys"], conf.get("owner")
        arch = doc["tables"].get(tname) or []
        if not arch:
            continue
        t = Base.metadata.tables[tname]
        rows = [dict(r._mapping) for r in db.execute(select(t).where(t.c.branch_id == branch_id))]
        by_id = {str(r["id"]): r for r in rows}
        a_ids = {r["id"] for r in arch}
        own_db, own_arch = {}, {}
        if owner:
            ot = Base.metadata.tables[owner[1]]
            own_db = {str(r.id): str(r.name or "").strip().lower() for r in db.execute(select(ot.c.id, ot.c.name))}
            own_arch = {r["id"]: str(r.get("name") or "").strip().lower() for r in doc["tables"].get(owner[1], [])}

        def path(r, src, owners):
            """(хозяин,) + путь «родитель › … › имя» в нижнем регистре."""
            head = (owners.get(str(r.get(owner[0])), "?"),) if owner else ()
            parts, seen = [], set()
            while r is not None and str(r["id"]) not in seen:
                seen.add(str(r["id"]))
                parts.append(tuple(str(r.get(k) or "").strip().lower() for k in keys))
                p = r.get("parent_id")
                r = src.get(str(p)) if p else None
            return head + tuple(reversed(parts))

        arch_src = {r["id"]: r for r in arch}

        def key_db(r):
            return path(r, by_id, own_db)

        def key_arch(r):
            return path(r, arch_src, {**own_db, **own_arch})

        arch_keys = {key_arch(r) for r in arch}
        a_hex = {i.replace("-", "") for i in a_ids}
        cand = [r for r in rows if r["id"].hex not in a_hex and key_db(r) in arch_keys]
        # на строку ссылается кто-то, кроме таких же двойников? — не трогаем
        refs = [(c, tt) for tt in Base.metadata.sorted_tables for c in tt.columns
                if c.foreign_keys and next(iter(c.foreign_keys)).column.table is t]
        cand_ids = {r["id"] for r in cand}
        safe = []
        for r in cand:
            used = False
            for c, tt in refs:
                q = select(tt.c.id).where(c == r["id"])
                if tt is t:
                    q = q.where(tt.c.id.not_in(list(cand_ids)))
                if db.scalar(q.limit(1)) is not None:
                    used = True
                    break
            if not used:
                safe.append(r)
        # детей — раньше родителей
        depth = {str(r["id"]): len(key_db(r)) for r in safe}
        for r in sorted(safe, key=lambda r: -depth[str(r["id"])]):
            db.execute(delete(t).where(t.c.id == r["id"]))
            n += 1
    return n


def restore_photos(doc: dict, base: Path) -> int:
    from .orders import PHOTO_DIR
    src_root = base / "фото"
    n = 0
    for rel in _photo_paths(doc):
        src, tgt = src_root / rel, (PHOTO_DIR / rel).resolve()
        if PHOTO_DIR.resolve() not in tgt.parents or tgt.exists() or not src.is_file():
            continue
        tgt.parent.mkdir(parents=True, exist_ok=True)
        try:
            shutil.copy2(src, tgt)
            n += 1
        except OSError:
            pass
    return n


# Порядок восстановления (и показа): настройки → люди → склад → разбор → инструмент (клиенты и журнал — свои экраны)
RESTORE_ORDER = ["settings", "people", "stock", "razbor", "tools", "work", "books"]


def status(db: Session, branch_id) -> list[dict]:
    out = []
    for k in RESTORE_ORDER + [x for x in SECTIONS if x not in RESTORE_ORDER]:
        s = SECTIONS[k]
        base = folder(db, branch_id, k)
        try:
            meta = json.loads((base / "_index.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            meta = {}
        last = None
        if meta.get("last_at"):
            try:
                last = datetime.fromisoformat(meta["last_at"])
            except ValueError:
                pass
        size = sum(f.stat().st_size for f in base.rglob("*") if f.is_file()) if base.exists() else 0
        n_photo = sum(1 for f in (base / "фото").rglob("*") if f.is_file()) if (base / "фото").exists() else 0
        out.append({"key": k, "title": s["title"], "folder": str(base), "last": last, "rows": meta.get("rows", 0),
                    "counts": meta.get("counts", {}), "size": size, "photos": n_photo, "check": s.get("check", ""),
                    "note": s.get("note", ""),
                    "xlsx": f"{s['folder']}.xlsx"})
    return out
