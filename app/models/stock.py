"""Склад и закупки. Остаток не хранится — считается по stock_movements."""
import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import Boolean, Date, ForeignKey, Integer, Numeric, String, Text, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from ..db import Entity, UTCDateTime

MONEY = Numeric(12, 2)

MOVEMENT_TYPES = {
    "in": "приход", "reserve": "резерв", "unreserve": "снятие резерва", "issue": "выдача",
    "return": "возврат", "writeoff": "списание", "sale": "продажа (разбор)", "adjust": "инвентаризация",
}


# Склад делится на два основных раздела, внутри — категории (список можно дополнять: поле свободное)
# 12.11.2026: третий раздел — химия для мойки и детейлинга (расход СТО; отдельная полка на складе)
SECTIONS = {"to": "ТО", "repair": "Запчасти для ремонта", "chem": "Химия для ухода за авто"}
SECTION_SHORT = {"to": "ТО", "repair": "Запчасти", "chem": "Химия"}
CATEGORIES = {
    "to": ["Масла", "Фильтры", "Свечи", "Жидкости", "Ремни и ролики", "Щётки и лампы", "Расходники"],
    "repair": ["Двигатель", "Ходовая и подвеска", "Тормоза", "Рулевое", "Трансмиссия", "Охлаждение",
               "Электрика", "Выхлоп", "Кузов и оптика", "Салон"],
    "chem": ["Шампуни", "Полироли и воски", "Очистители", "Для салона", "Для шин и дисков", "Расходники для мойки"],
}
# Категории разбора (б/у детали)
from ..services.razbor_catalog_data import CATALOG as _RZ_CATALOG   # 18.11.2026: подробный справочник разбора
RAZBOR_CATEGORIES = [c for c, _ in _RZ_CATALOG]
_OLD_RAZBOR_CATEGORIES = ["Двигатель и навесное", "КПП и привод", "Ходовая и подвеска", "Тормоза", "Рулевое",
                     "Кузов", "Оптика", "Стёкла и зеркала", "Салон", "Электрика и блоки", "Охлаждение и климат",
                     "Диски и шины", "Выхлоп", "Прочее"]
_RAZBOR_WORDS = [("двигат", "Двигатель и навесное"), ("мотор", "Двигатель и навесное"), ("турбин", "Двигатель и навесное"),
                 ("генератор", "Электрика и блоки"), ("стартер", "Электрика и блоки"), ("блок", "Электрика и блоки"),
                 ("кпп", "КПП и привод"), ("короб", "КПП и привод"), ("акпп", "КПП и привод"), ("привод", "КПП и привод"),
                 ("кардан", "КПП и привод"), ("рычаг", "Ходовая и подвеска"), ("амортиз", "Ходовая и подвеска"),
                 ("стойк", "Ходовая и подвеска"), ("ступиц", "Ходовая и подвеска"), ("суппорт", "Тормоза"),
                 ("рулев", "Рулевое"), ("фара", "Оптика"), ("фонарь", "Оптика"), ("птф", "Оптика"),
                 ("зеркал", "Стёкла и зеркала"), ("стекл", "Стёкла и зеркала"), ("дверь", "Кузов"), ("капот", "Кузов"),
                 ("бампер", "Кузов"), ("крыло", "Кузов"), ("крышка багаж", "Кузов"), ("сиден", "Салон"),
                 ("торпед", "Салон"), ("руль", "Салон"), ("панел", "Салон"), ("радиатор", "Охлаждение и климат"),
                 ("компрессор кондиц", "Охлаждение и климат"), ("диск", "Диски и шины"), ("шин", "Диски и шины"),
                 ("глушит", "Выхлоп"), ("катализ", "Выхлоп")]


def guess_razbor_category(name: str) -> str:
    # 18.11.2026: категории разбора — по подробному справочнику (services/razbor_catalog.py)
    from ..services.razbor_catalog import guess
    return guess(name)[0]


def _old_guess_razbor_category(name: str) -> str:
    n = (name or "").lower()
    for word, cat in _RAZBOR_WORDS:
        if word in n:
            return cat
    return "Прочее"


# Только явная химия для мойки и ухода («очиститель тормозов» — расходник слесаря, не сюда)
_CHEM_WORDS = ("шампун", "активная пена", "полирол", "воск для", "чернител", "микрофибр", "кондиционер для кож",
               "для салона", "для мойки", "антидожд", "очиститель пластик", "очиститель кож", "очиститель битум",
               "очиститель стёк", "очиститель стек", "очиститель диск", "очиститель салон")
_TO_WORDS = ("масл", "фильтр", "свеч", "антифриз", "тосол", "жидкост", "омывай", "ремень", "ремня", "ролик",
             "щётк", "щетк", "дворник", "лампа", "смазк", "присадк", "oil", "filter")


def guess_section(name: str) -> str:
    """Раздел по названию: расходники ТО — «ТО», химия для мойки — «Химия», остальное — «Запчасти для ремонта»."""
    n = (name or "").lower()
    if any(w in n for w in _CHEM_WORDS):
        return "chem"
    return "to" if any(w in n for w in _TO_WORDS) else "repair"


def guess_category(name: str, section: str) -> str:
    n = (name or "").lower()
    rules = {
        "to": [("фильтр", "Фильтры"), ("масл", "Масла"), ("свеч", "Свечи"), ("антифриз", "Жидкости"),
               ("жидкост", "Жидкости"), ("ремень", "Ремни и ролики"), ("ремня", "Ремни и ролики"),
               ("ролик", "Ремни и ролики"), ("щётк", "Щётки и лампы"), ("щетк", "Щётки и лампы"), ("лампа", "Щётки и лампы")],
        "repair": [("колод", "Тормоза"), ("тормоз", "Тормоза"), ("диск торм", "Тормоза"), ("амортиз", "Ходовая и подвеска"),
                   ("рычаг", "Ходовая и подвеска"), ("сайлент", "Ходовая и подвеска"), ("шаров", "Ходовая и подвеска"),
                   ("стойк", "Ходовая и подвеска"), ("пружин", "Ходовая и подвеска"), ("подшип", "Ходовая и подвеска"),
                   ("рулев", "Рулевое"), ("наконечник", "Рулевое"), ("тяга", "Рулевое"), ("сцеплен", "Трансмиссия"),
                   ("шрус", "Трансмиссия"), ("радиатор", "Охлаждение"), ("помпа", "Охлаждение"), ("термостат", "Охлаждение"),
                   ("датчик", "Электрика"), ("генератор", "Электрика"), ("стартер", "Электрика"), ("аккумул", "Электрика"),
                   ("глушит", "Выхлоп"), ("катализ", "Выхлоп"), ("фара", "Кузов и оптика"), ("бампер", "Кузов и оптика"),
                   ("прокладк", "Двигатель"), ("поршн", "Двигатель"), ("грм", "Двигатель")],
        "chem": [("шампун", "Шампуни"), ("пена", "Шампуни"), ("полирол", "Полироли и воски"), ("воск", "Полироли и воски"),
                 ("чернител", "Для шин и дисков"), ("диск", "Для шин и дисков"), ("кож", "Для салона"), ("пластик", "Для салона"),
                 ("салон", "Для салона"), ("очистит", "Очистители"), ("микрофибр", "Расходники для мойки"), ("губк", "Расходники для мойки")],
    }
    for word, cat in rules.get(section, []):
        if word in n:
            return cat
    return ""


class PartCatalog(Entity):
    __tablename__ = "parts_catalog"
    article: Mapped[str] = mapped_column(String(80), default="", index=True)
    name: Mapped[str] = mapped_column(String(200), index=True)
    brand: Mapped[str] = mapped_column(String(80), default="")
    fits: Mapped[str] = mapped_column(Text, default="")  # применимость: марки/модели, текстом
    kind: Mapped[str] = mapped_column(String(10), default="new")  # new / used
    revision: Mapped[str] = mapped_column(String(40), default="")  # ревизия детали (внутреннее)
    unit: Mapped[str] = mapped_column(String(10), default="шт")
    # Раздел склада: to — ТО, repair — запчасти для ремонта (у б/у не используется)
    section: Mapped[str] = mapped_column(String(10), default="", index=True)
    # Категория внутри раздела (или категория разбора для б/у)
    category: Mapped[str] = mapped_column(String(60), default="", index=True)
    subcategory: Mapped[str | None] = mapped_column(String(60), default="", nullable=True, index=True)


class Brand(Entity):
    """Справочник брендов запчастей (11.11.2026): добавили один раз — выбирают все. Правится в «Настройки → Бренды»."""
    __tablename__ = "brands"
    name: Mapped[str] = mapped_column(String(80), index=True)


class StockCategory(Entity):
    """Дерево категорий склада (10.11.2026): раздел → категория → подкатегория. Правится на «Склад → Категории».
    У запчасти в справочнике хранится название категории/подкатегории (переименование меняет и их)."""
    __tablename__ = "stock_categories"
    section: Mapped[str] = mapped_column(String(10), index=True)       # to / repair
    name: Mapped[str] = mapped_column(String(60))
    parent_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("stock_categories.id", ondelete="CASCADE"), nullable=True)
    sort: Mapped[int] = mapped_column(Integer, default=0)


class PartFit(Entity):
    """Применимость запчасти: марка, модель, годы (для фильтра склада по марке и модели)."""
    __tablename__ = "part_fits"
    catalog_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("parts_catalog.id", ondelete="CASCADE"), index=True)
    make: Mapped[str] = mapped_column(String(60), index=True)
    model: Mapped[str] = mapped_column(String(60), default="")
    year_from: Mapped[int | None] = mapped_column(Integer, nullable=True)
    year_to: Mapped[int | None] = mapped_column(Integer, nullable=True)


class Location(Entity):
    __tablename__ = "locations"
    rack: Mapped[str] = mapped_column(String(10))
    shelf: Mapped[str] = mapped_column(String(10), default="")
    place: Mapped[str] = mapped_column(String(10), default="")
    label: Mapped[str] = mapped_column(String(40), default="")  # «B / 2 / 3»


class StockItem(Entity):
    __tablename__ = "stock_items"
    catalog_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("parts_catalog.id"))
    location_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("locations.id"), nullable=True)
    cost: Mapped[Decimal] = mapped_column(MONEY, default=0)
    # Для б/у (разбор)
    donor_make: Mapped[str] = mapped_column(String(60), default="")
    donor_model: Mapped[str] = mapped_column(String(60), default="")
    donor_year: Mapped[int | None] = mapped_column(Integer, nullable=True)
    donor_vin: Mapped[str] = mapped_column(String(32), default="")
    condition: Mapped[str] = mapped_column(String(120), default="")
    sale_price: Mapped[Decimal] = mapped_column(MONEY, default=0)
    # 26.11.2026 (брат): publish_on_site = «✓ Выложил на сайт» нажали (кладовщик разбора: фото ≥ 2 и описание) —
    # только тогда деталь «Выложена» и идёт в выгрузку; кто и когда — site_posted_at / site_posted_by
    publish_on_site: Mapped[bool] = mapped_column(Boolean, default=False)
    site_posted_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    site_posted_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    # Разбор (б/у): донор, код для бирки и сайта, описание для объявления
    donor_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("donors.id"), nullable=True, index=True)
    code: Mapped[str] = mapped_column(String(20), default="", index=True)   # Р-0001
    description: Mapped[str] = mapped_column(Text, default="")
    # Штрихкод наклейки (10.11.2026): 12 цифр «20…», у каждой позиции — новой и б/у. Сканер «печатает» его в поиск.
    barcode: Mapped[str | None] = mapped_column(String(20), default=None, nullable=True, index=True)
    # Цена разбора утверждена? (18.11.2026, брат): "" — утверждена (и все старые детали), "pending" — новая, ждёт директора,
    # "declined" — отказано (висит в «Отказано в утверждении», пока не утвердят; можно отправлять ещё раз).
    # Пока не утверждена — продать, зарезервировать, поставить в наряд, отправить, списать нельзя (services/razbor_price.py)
    price_state: Mapped[str | None] = mapped_column(String(10), default="", server_default="", nullable=True, index=True)


class StockPhoto(Entity):
    __tablename__ = "stock_photos"
    stock_item_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("stock_items.id", ondelete="CASCADE"))
    file: Mapped[str] = mapped_column(String(255))


class Supplier(Entity):
    __tablename__ = "suppliers"
    name: Mapped[str] = mapped_column(String(160))
    phone: Mapped[str] = mapped_column(String(40), default="")
    notes: Mapped[str] = mapped_column(Text, default="")


class Purchase(Entity):
    __tablename__ = "purchases"
    supplier_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("suppliers.id"), nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="draft")  # draft / ordered / partial / arrived
    supplier_invoice: Mapped[str] = mapped_column(String(80), default="")
    note: Mapped[str] = mapped_column(Text, default="")
    # 11.11.2026: когда отправили поставщику и когда обещали привезти
    ordered_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    expected_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    # 22.11.2026 (брат): время привоза в этот день — «ЧЧ:ММ» из общего списка (у поставщиков развозка по часам)
    expected_time: Mapped[str | None] = mapped_column(String(5), default="", nullable=True)
    # 12.11.2026: у каждого запчастиста свои закупки (кто заказал = created_by), под наряд — отдельная на каждый наряд
    work_order_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True, index=True)
    # 12.11.2026: кладовщик отметил «Привезли» — товар на СТО, ждёт приёмки (пересчёт, ячейки). Только кладовщик.
    delivered_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    delivered_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    # 12.11.2026: "chem" — закупка химии для мойки (заводят менеджер / директор / зам из «Мойки», право wash.buy)
    kind: Mapped[str] = mapped_column(String(10), default="", server_default="")


class PurchaseLine(Entity):
    __tablename__ = "purchase_lines"
    purchase_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("purchases.id", ondelete="CASCADE"))
    catalog_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("parts_catalog.id"))
    qty: Mapped[Decimal] = mapped_column(Numeric(10, 2))
    price: Mapped[Decimal] = mapped_column(MONEY, default=0)
    wo_part_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("wo_parts.id"), nullable=True)  # пусто = на склад
    # Купили больше, чем нужно наряду: qty — всего, под наряд уходит wo_part.qty, остальное — на склад
    received: Mapped[bool] = mapped_column(Boolean, default=False)   # пришло всё (got >= qty)
    location_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("locations.id"), nullable=True)
    # Сколько уже пришло (11.11.2026, приход частями). Старые строки: пусто → «всё» или «ничего» по received
    received_qty: Mapped[Decimal | None] = mapped_column(Numeric(10, 2), default=0, nullable=True)
    # 13.11.2026 (брат): «Заказал» по каждой строке; все строки заказаны — закупка сама становится «заказано»
    ordered_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    ordered_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    # 14.11.2026 (брат): № накладной поставщика — у каждой строки (одну закупку могут привезти по разным бумагам).
    # Без номера кладовщик не примет. Пришла частями по разным накладным — номера через запятую.
    invoice: Mapped[str] = mapped_column(String(160), default="", server_default="")

    @property
    def got(self) -> Decimal:
        if self.received_qty is None:
            return Decimal(self.qty) if self.received else Decimal(0)
        return Decimal(self.received_qty)

    @property
    def left(self) -> Decimal:
        return max(Decimal(self.qty) - self.got, Decimal(0))


class StockMovement(Entity):
    __tablename__ = "stock_movements"
    type: Mapped[str] = mapped_column(String(12), index=True)
    stock_item_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("stock_items.id"), index=True)
    qty: Mapped[Decimal] = mapped_column(Numeric(10, 2))  # +/−
    work_order_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("work_orders.id"), nullable=True)
    wo_part_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("wo_parts.id"), nullable=True)
    purchase_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("purchases.id"), nullable=True)
    chem_request_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)   # 19.11.2026: резерв химии под запрос
    loss_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True, index=True)   # 28.11.2026: отложено — ждёт решения о списании
    comment: Mapped[str] = mapped_column(Text, default="")
    # 17.11.2026 (брат): приход — по какой накладной и какой строке закупки (вкладка «Приняты» по накладным)
    invoice: Mapped[str] = mapped_column(String(80), default="", server_default="")
    purchase_line_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True, index=True)


class StockLoss(Entity):
    """«Списания и недостачи» (28.11.2026, брат). Кладовщик сам не списывает и не уменьшает остаток — просит:
    kind writeoff — «разбилась, не годится» (разбор), shortage — инвентаризация: на полке меньше, чем в CRM.
    Пока ждёт решения — количество отложено (резерв с loss_id), продать / отложить / в наряд нельзя.
    Решают директор, зам, админ (право stock.loss): утвердить (можно удержать с сотрудника — PayrollAccrual) или
    отказать с причиной (резерв снят, деталь снова свободна)."""
    __tablename__ = "stock_losses"
    stock_item_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("stock_items.id"), index=True)
    kind: Mapped[str] = mapped_column(String(10), default="writeoff")      # writeoff / shortage
    qty: Mapped[Decimal] = mapped_column(Numeric(10, 2), default=1)
    unit_cost: Mapped[Decimal] = mapped_column(MONEY, default=0)            # закупка за 1 шт на момент просьбы
    unit_price: Mapped[Decimal] = mapped_column(MONEY, default=0)           # цена продажи за 1 шт
    reason: Mapped[str] = mapped_column(Text, default="")
    photo: Mapped[str] = mapped_column(String(255), default="")             # фото (по желанию), data/photos/losses
    status: Mapped[str] = mapped_column(String(10), default="pending", index=True)   # pending / approved / declined
    answer: Mapped[str] = mapped_column(Text, default="")                   # причина отказа
    decided_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    charge_user_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)   # с кого удержали
    charge: Mapped[Decimal] = mapped_column(MONEY, default=0)
    accrual_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    seen_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)  # кладовщик прочитал отказ

    @property
    def amount(self) -> Decimal:
        """Сумма потери: по цене продажи (б/у) или по закупке (новые)."""
        return (self.unit_price or self.unit_cost or 0) * (self.qty or 0)


class IssueRequest(Entity):
    __tablename__ = "issue_requests"
    work_order_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("work_orders.id"))
    status: Mapped[str] = mapped_column(String(10), default="new")  # new / ready / issued / cancelled
    comment: Mapped[str] = mapped_column(Text, default="")
    issued_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id"), nullable=True)
    # 12.11.2026: кладовщик собрал запчасти у окошка — «Готово к выдаче»; менеджер приходит, выдачу закрывает любой из двух
    ready_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    ready_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    issued_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    # 20.11.2026 (брат): мастер подтверждает «✓ Получил» — пока не подтвердил, «Начал» по его работам не нажимается
    received_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    received_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    # 20.11.2026 (брат): склад делится на две зоны со своими окошками — "new" (новые запчасти, кладовщик) и "razbor"
    # (б/у, кладовщик разбора). Новые и б/у в наряде — два разных запроса на выдачу.
    zone: Mapped[str] = mapped_column(String(8), default="new", server_default="new")


ISSUE_ZONES = {"new": "склад новых запчастей", "razbor": "разбор (б/у)"}


class IssueRequestLine(Entity):
    __tablename__ = "issue_request_lines"
    request_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("issue_requests.id", ondelete="CASCADE"))
    wo_part_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("wo_parts.id"))
    qty: Mapped[Decimal] = mapped_column(Numeric(10, 2))
    issued_qty: Mapped[Decimal] = mapped_column(Numeric(10, 2), default=0)


class ChemRequest(Entity):
    """Мойщик / детейлер просит химию у кладовщика (12.11.2026). Химия — расход СТО, в счёт клиенту не идёт.
    Кладовщик «Выдал» → движение «выдача» со склада (остаток уменьшается), в журнале — кто и сколько взял."""
    __tablename__ = "chem_requests"
    catalog_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("parts_catalog.id"))
    qty: Mapped[Decimal] = mapped_column(Numeric(10, 2), default=1)
    work_order_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("work_orders.id"), nullable=True)  # для какой машины
    note: Mapped[str] = mapped_column(Text, default="")
    # new / ready (19.11.2026: «Готово к выдаче» — химия отложена в резерв, ждём, когда заберут) / issued / declined / cancelled
    status: Mapped[str] = mapped_column(String(10), default="new")
    issued_qty: Mapped[Decimal] = mapped_column(Numeric(10, 2), default=0)   # при «Готово» — сколько подготовлено
    ready_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    ready_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    decided_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    reason: Mapped[str] = mapped_column(String(200), default="")
    # 23.11.2026 (брат): выдали — мойщик / детейлер подтверждает «✓ Получил» (работу не блокирует, банка на несколько машин)
    received_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    received_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)


class PartLeftover(Entity):
    """«Лишнее после отказов» (19.11.2026, брат): клиент отказался от детали уже после согласования.
    Деталь уже заказана у поставщика → запчастист решает: «Отменил у поставщика» или «Пусть приедет — на склад».
    Деталь на складе (приехала / ждала в резерве) → она свободная у СТО: оставить, вернуть поставщику или «Продать».
    status: decide — ждёт решения запчастиста (заказана, едет); wait — приедет на склад; stock — лежит на складе, решить;
    kept — оставили на складе; sale — на продажу; returned — вернули поставщику; cancelled — отменили у поставщика;
    undone — клиент передумал, деталь снова в наряде."""
    __tablename__ = "part_leftovers"
    work_order_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("work_orders.id"), index=True)
    wo_part_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("wo_parts.id"), index=True)
    catalog_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("parts_catalog.id"), nullable=True)
    purchase_line_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    qty: Mapped[Decimal] = mapped_column(Numeric(10, 2), default=1)
    cost: Mapped[Decimal] = mapped_column(Numeric(12, 2), default=0)
    reason: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(10), default="decide", index=True)
    note: Mapped[str] = mapped_column(Text, default="")
    decided_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)


class StockKeep(Entity):
    """«Всегда в наличии» (17.11.2026, брат): запчасти и товары, которые всегда должны быть на складе в достаточном
    объёме (часто идут в ремонт). Норма — не меньше `min_qty`. Список ведут кладовщик, директор, зам (право stock.keep)."""
    __tablename__ = "stock_keep"
    catalog_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("parts_catalog.id"), index=True)
    min_qty: Mapped[Decimal] = mapped_column(Numeric(10, 2), default=1)
    note: Mapped[str] = mapped_column(Text, default="", server_default="")
