"""Зарплата: конструктор схем (см. docs/schema.md, раздел 2а)."""
import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import Boolean, Date, ForeignKey, Integer, Numeric, String, Text, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from ..db import Entity, UTCDateTime

MONEY = Numeric(12, 2)


class PayScheme(Entity):
    __tablename__ = "pay_schemes"
    name: Mapped[str] = mapped_column(String(120))
    valid_from: Mapped[date | None] = mapped_column(Date, nullable=True)
    valid_to: Mapped[date | None] = mapped_column(Date, nullable=True)


class PaySchemeLine(Entity):
    __tablename__ = "pay_scheme_lines"
    scheme_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("pay_schemes.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(20))          # salary / percent / per_unit
    salary_period: Mapped[str | None] = mapped_column(String(10), nullable=True)  # day / month
    base: Mapped[str | None] = mapped_column(String(20), nullable=True)  # works / parts_sale / parts_margin
    # Фильтр (всё необязательно): группа, конкретная деталь, откуда деталь
    filter_group_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("part_groups.id"), nullable=True)
    filter_catalog_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("parts_catalog.id"), nullable=True)
    filter_source: Mapped[str | None] = mapped_column(String(20), nullable=True)  # purchased / from_stock
    rate: Mapped[Decimal] = mapped_column(Numeric(12, 4))  # % или сумма
    priority: Mapped[int] = mapped_column(Integer, default=0)


class UserPayScheme(Entity):
    __tablename__ = "user_pay_schemes"
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id"))
    scheme_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("pay_schemes.id"))
    valid_from: Mapped[date] = mapped_column(Date)
    valid_to: Mapped[date | None] = mapped_column(Date, nullable=True)


class PartGroup(Entity):
    __tablename__ = "part_groups"
    name: Mapped[str] = mapped_column(String(120))


class PartGroupItem(Entity):
    __tablename__ = "part_group_items"
    group_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("part_groups.id", ondelete="CASCADE"))
    catalog_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("parts_catalog.id"))


class PayBonus(Entity):
    """Доплата (03.12.2026, брат): мотивационная строка СВЕРХ основной зарплаты — небольшая доля от заработка СТО.
    Основная (по умолчанию или своя схема) не меняется. Работы: база — доля СТО (сумма работ минус основная зарплата
    мастера за них); запчасти — прибыль (цена − закупка − основная зарплата запчастиста). Чужие доплаты базу не уменьшают.
    Начисляется при оплате наряда / продаже; отмена наряда или возврат продажи — доплата отменяется."""
    __tablename__ = "pay_bonuses"
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id"), index=True)
    source: Mapped[str] = mapped_column(String(20))                 # services/pay_bonus.SOURCES
    calc: Mapped[str] = mapped_column(String(10), default="profit")  # profit / sum / unit
    rate: Mapped[Decimal] = mapped_column(Numeric(12, 4))            # % или ₴ за штуку
    scope: Mapped[str] = mapped_column(String(10), default="all")    # all — всё по СТО / own — только его
    filter_section: Mapped[str | None] = mapped_column(String(10), default="", nullable=True)
    filter_category: Mapped[str | None] = mapped_column(String(60), default="", nullable=True)
    filter_group_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("part_groups.id"), nullable=True)
    filter_catalog_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("parts_catalog.id"), nullable=True)
    filter_source: Mapped[str | None] = mapped_column(String(20), default="", nullable=True)   # purchased / from_stock
    valid_from: Mapped[date] = mapped_column(Date)
    valid_to: Mapped[date | None] = mapped_column(Date, nullable=True)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    note: Mapped[str | None] = mapped_column(String(200), default="", nullable=True)   # за что
    # 06.12.2026: надбавка старшего (твёрдая сумма: calc week / month) — сняли «старшего», доплата заканчивается сама
    senior: Mapped[bool | None] = mapped_column(Boolean, default=False, nullable=True)


class PayrollAccrual(Entity):
    __tablename__ = "payroll_accruals"
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id"), index=True)
    work_order_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("work_orders.id"), nullable=True)
    wo_work_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("wo_works.id"), nullable=True)
    wo_part_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("wo_parts.id"), nullable=True)
    scheme_line_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("pay_scheme_lines.id"), nullable=True)
    base_amount: Mapped[Decimal] = mapped_column(MONEY, default=0)
    rate: Mapped[Decimal] = mapped_column(Numeric(12, 4), default=0)
    amount: Mapped[Decimal] = mapped_column(MONEY, default=0)
    on_date: Mapped[date] = mapped_column(Date, index=True)
    status: Mapped[str] = mapped_column(String(20), default="accrued")  # accrued / paid / cancelled
    kind: Mapped[str] = mapped_column(String(20), default="percent")  # percent / per_unit / salary / deduction
    note: Mapped[str] = mapped_column(String(300), default="")
    # 11.11.2026: удержание за инструмент — строка проверки (за что и в какой проверке)
    tool_line_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True, index=True)
    # 03.12.2026: доплата (kind="bonus") — какая и с какой продажи разбора / склада
    pay_bonus_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("pay_bonuses.id"), nullable=True, index=True)
    used_sale_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("used_sales.id"), nullable=True, index=True)


class PayrollPayout(Entity):
    __tablename__ = "payroll_payouts"
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id"))
    period_from: Mapped[date] = mapped_column(Date)
    period_to: Mapped[date] = mapped_column(Date)
    amount: Mapped[Decimal] = mapped_column(MONEY)
    paid_on: Mapped[date | None] = mapped_column(Date, nullable=True, index=True)   # когда выдали деньги
    method: Mapped[str] = mapped_column(String(10), default="cash")
    note: Mapped[str] = mapped_column(String(300), default="")
    # 11.11.2026: выплата по недельной ведомости и куда перевели (карта / счёт — снимок на момент выплаты)
    week_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("pay_weeks.id"), nullable=True, index=True)
    account: Mapped[str | None] = mapped_column(String(80), default="", nullable=True)


# Недельная зарплата (11.11.2026): работали пн–вс, в выходные бухгалтер проверяет, в понедельник выплата.
WEEK_STATUS = {"open": "Идёт / не проверена", "checked": "Проверена бухгалтером", "approved": "Утверждена к выплате",
               "paid": "Выплачена"}


class PayWeek(Entity):
    __tablename__ = "pay_weeks"
    week_start: Mapped[date] = mapped_column(Date, index=True)     # понедельник
    status: Mapped[str] = mapped_column(String(10), default="open")
    checked_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id"), nullable=True)
    checked_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    approved_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id"), nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    note: Mapped[str] = mapped_column(Text, default="")


# 11.11.2026 (решение брата): проверка, утверждение и выдача — по каждому сотруднику отдельно.
PERSON_STATUS = {"open": "Ждёт проверки", "checked": "Проверено", "approved": "Утверждено к выплате"}


class PayWeekPerson(Entity):
    __tablename__ = "pay_week_people"
    week_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("pay_weeks.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id"), index=True)
    status: Mapped[str] = mapped_column(String(10), default="open")
    checked_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id"), nullable=True)
    checked_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    approved_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id"), nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)


# 20.11.2026 (брат): зам открывает «Зарплату сотрудников» по запросу — директор разрешает на срок
PAYROLL_ACCESS_HOURS = {24: "1 день", 168: "неделю", 720: "месяц"}


class PayrollAccess(Entity):
    """Запрос зама «Зарплата сотрудников»: причина → директор разрешает на 1 день / неделю / месяц (или отказ) →
    действует до `until`; директор может закрыть досрочно. Пока действует — у зама права «видеть всех» и «утверждать»."""
    __tablename__ = "payroll_access"
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id"), index=True)
    reason: Mapped[str] = mapped_column(String(300), default="")
    status: Mapped[str] = mapped_column(String(10), default="pending", index=True)   # pending / approved / declined / closed
    hours: Mapped[int | None] = mapped_column(Integer, nullable=True)
    until: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    decided_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)