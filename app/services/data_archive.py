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
}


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
               "scrapped": "утилизирован"},
    "state": {"pending": "ждёт утверждения", "approved": "утверждена", "declined": "отказано"},
    "kind": {"new": "новые", "used": "б/у", "chem": "химия", "writeoff": "списание", "shortage": "недостача",
             "issue": "выдача", "return": "сдача", "lost": "утерян", "planned": "плановая",
             "hire": "при приёме на работу", "dismissal": "при увольнении", "change": "изменение цены",
             "post": "служба доставки (ТТН)", "courier": "курьер"},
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
    want = set(SECTIONS[key]["tables"])
    return [t for t in Base.metadata.sorted_tables if t.name in want]


def _model(table):
    return next((m.class_ for m in Base.registry.mappers if m.local_table is table), None)


# ---------- Выгрузка ----------
def collect(db: Session, branch_id, key: str) -> dict:
    tables = {}
    for t in _tables(key):
        q = select(t)
        if "branch_id" in t.c:
            q = q.where(t.c.branch_id == branch_id)
        if "created_at" in t.c:
            q = q.order_by(t.c.created_at, t.c.id)
        tables[t.name] = [{k: ca._val(v) for k, v in r._mapping.items()} for r in db.execute(q)]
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
    changed = force or not js.exists() or not xl.exists() or js.read_text(encoding="utf-8") != text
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


def restore(db: Session, doc: dict, branch_id, user_id, dry: bool = False, base: Path | None = None) -> dict:
    """Добавить строки, которых нет (по id); дозаполнить пустые связи из архива. dry — только посчитать."""
    added: dict = {}
    skipped: dict = {}
    relinked = 0
    known: dict[str, set] = {}

    def has(table, value) -> bool:
        s = known.setdefault(table.name, set())
        if value in s:
            return True
        if db.scalar(select(table.c.id).where(table.c.id == value)) is not None:
            s.add(value)
            return True
        return False

    key = doc["section"]
    tables = _tables(key)
    for t in tables:
        rows = {r["id"]: r for r in doc["tables"].get(t.name, []) if r.get("id")}
        if not rows:
            continue
        cols = {c.key: c for c in t.columns}
        present = ca._existing(db, t, {uuid.UUID(i) for i in rows})
        known.setdefault(t.name, set()).update(present)
        new = []
        for rid, r in rows.items():
            u = uuid.UUID(rid)
            if u in present:
                continue
            vals = {k: ca._py(cols[k], v) for k, v in r.items() if k in cols}
            if "branch_id" in cols:
                vals["branch_id"] = branch_id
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
        rows = doc["tables"].get(t.name, [])
        for col in t.columns:
            if col.key in ("id", "branch_id") or not col.nullable or not col.foreign_keys:
                continue
            target = next(iter(col.foreign_keys)).column.table
            want = {r["id"]: r[col.key] for r in rows if r.get(col.key)}
            if not want:
                continue
            ids = [uuid.UUID(i) for i in want]
            empty = set()
            for i in range(0, len(ids), 500):
                empty |= set(db.scalars(select(t.c.id).where(t.c.id.in_(ids[i:i + 500]), t.c[col.key].is_(None))))
            for rid in empty:
                v = ca._py(col, want[str(rid)])
                if v is not None and (v in known.get(target.name, set()) or has(target, v)):
                    relinked += 1
                    if not dry:
                        vals = {col.key: v}
                        if "updated_at" in t.c:   # «изменено» — как в архиве, а не сейчас
                            orig = next((r for r in rows if r["id"] == str(rid)), {}).get("updated_at")
                            if orig:
                                vals["updated_at"] = ca._py(t.c.updated_at, orig)
                        db.execute(update(t).where(t.c.id == rid).values(vals))
    dupes = 0 if dry else _drop_seeded_dupes(db, doc, branch_id)
    photos = 0
    if base is not None and not dry:
        photos = restore_photos(doc, base)
    if not dry:
        from ..audit import write
        write(db, "data_archive", key, "restore",
              {"added": sum(added.values()), "relinked": relinked, "skipped": sum(skipped.values()), "photos": photos,
               "dupes": dupes})
        db.commit()
    return {"added": added, "total": sum(added.values()), "skipped": skipped, "relinked": relinked, "photos": photos,
            "dupes": dupes, "in_archive": sum(len(v) for v in doc["tables"].values())}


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


def status(db: Session, branch_id) -> list[dict]:
    out = []
    for k, s in SECTIONS.items():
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
                    "xlsx": f"{s['folder']}.xlsx"})
    return out
