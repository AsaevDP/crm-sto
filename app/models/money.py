"""Оплаты и журнал действий."""
import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import JSON, ForeignKey, Numeric, String, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from ..db import Entity, UTCDateTime


class Payment(Entity):
    __tablename__ = "payments"
    work_order_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("work_orders.id"), index=True)
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    method: Mapped[str] = mapped_column(String(10))   # cash / card / terminal
    purpose: Mapped[str] = mapped_column(String(10))  # prepay / extra / full
    receipt_no: Mapped[str] = mapped_column(String(60), default="")
    comment: Mapped[str] = mapped_column(String(300), default="")
    # Метка формы: второе нажатие «Провести оплату» той же формой не создаёт второй платёж (11.11.2026)
    form_token: Mapped[str | None] = mapped_column(String(40), default=None, nullable=True, index=True)

class CashHandover(Entity):
    """Сдача кассы (28.11.2026, брат). Две кассы: desk = sto (оплаты нарядов) / razbor (продажи разбора — б/у и новые
    запчасти на сторону). Смена = от прошлой сдачи (opened_at) до этой (closed_at). Кассир вписывает факт: наличные
    (пересчитал) и терминал (чек закрытия смены), сколько оставил на размен. Принимает бухгалтер / директор / зам.
    Недостача → решение директора: «Списать на СТО» или «Удержать с кассира» (PayrollAccrual)."""
    __tablename__ = "cash_handovers"
    desk: Mapped[str] = mapped_column(String(10), index=True)
    opened_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    closed_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True, index=True)
    opening: Mapped[Decimal] = mapped_column(Numeric(12, 2), default=0)        # размен с прошлой смены
    in_cash: Mapped[Decimal] = mapped_column(Numeric(12, 2), default=0)        # пришло за смену
    in_terminal: Mapped[Decimal] = mapped_column(Numeric(12, 2), default=0)
    in_card: Mapped[Decimal] = mapped_column(Numeric(12, 2), default=0)        # безнал (перевод, наложка) — справочно
    side_sto: Mapped[Decimal] = mapped_column(Numeric(12, 2), default=0)       # касса разбора: из них новые — выручка СТО
    fact_cash: Mapped[Decimal] = mapped_column(Numeric(12, 2), default=0)
    fact_terminal: Mapped[Decimal] = mapped_column(Numeric(12, 2), default=0)
    float_left: Mapped[Decimal] = mapped_column(Numeric(12, 2), default=0)     # оставил на размен
    reason: Mapped[str] = mapped_column(String(500), default="")
    status: Mapped[str] = mapped_column(String(10), default="handed", index=True)   # handed / accepted
    accepted_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    accepted_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    short_state: Mapped[str] = mapped_column(String(10), default="")          # "" / pending / ok / charge
    short_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    short_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    charge_user_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    charge: Mapped[Decimal] = mapped_column(Numeric(12, 2), default=0)
    accrual_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    # 03.12.2026: расходы СТО, оплаченные наличными из этой кассы за смену (Expense.from_desk)
    out_cash: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), default=0, nullable=True)

    @property
    def exp_cash(self) -> Decimal:
        return (self.opening or 0) + (self.in_cash or 0) - (self.out_cash or 0)

    @property
    def diff(self) -> Decimal:
        """Разница: факт − должно быть (наличные + терминал). Минус — недостача."""
        return (self.fact_cash or 0) - self.exp_cash + (self.fact_terminal or 0) - (self.in_terminal or 0)


class Expense(Entity):
    """Расход СТО (03.12.2026, брат): аренда, коммуналка, налоги, хозтовары… — всё, что не закупка запчастей и не
    зарплата. Входит в прибыль «Кабинета» (по направлению: СТО или разбор) и в архив «Бухгалтерия». Наличными из кассы
    (from_desk) — уменьшает кассу при сдаче. «Убрать» — не удаление: removed_at / removed_by / removed_reason
    (в прибыль и кассу больше не идёт, видно в «Убранных»)."""
    __tablename__ = "expenses"
    spent_on: Mapped[datetime] = mapped_column(UTCDateTime(), index=True)        # когда потратили
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    category: Mapped[str] = mapped_column(String(20), default="other")            # services/expenses.CATEGORIES
    title: Mapped[str] = mapped_column(String(200), default="")                   # на что (своими словами)
    direction: Mapped[str] = mapped_column(String(10), default="sto")             # sto / razbor
    method: Mapped[str] = mapped_column(String(10), default="cash")               # cash / card / transfer
    from_desk: Mapped[str | None] = mapped_column(String(10), default="", nullable=True)   # "" / sto / razbor
    note: Mapped[str | None] = mapped_column(String(300), default="", nullable=True)
    photo: Mapped[str | None] = mapped_column(String(200), default="", nullable=True)    # фото чека: expenses/…
    removed_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    removed_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    removed_reason: Mapped[str | None] = mapped_column(String(300), default="", nullable=True)


PAY_METHODS = {"cash": "Наличные", "card": "Безнал", "terminal": "Терминал"}
PAY_PURPOSES = {"prepay": "Предоплата", "extra": "Доплата", "full": "Полная оплата", "refund": "Возврат клиенту"}
PAY_IN = {k: v for k, v in PAY_PURPOSES.items() if k != "refund"}   # для формы «Принять оплату»


class AuditLog(Entity):
    """Кто, когда, что изменил. Пишется автоматически (app/audit.py)."""
    __tablename__ = "audit_log"
    table: Mapped[str] = mapped_column(String(60), index=True)
    record_id: Mapped[str] = mapped_column(String(40), index=True)
    action: Mapped[str] = mapped_column(String(10))  # create / update / delete / login / logout
    changes: Mapped[dict] = mapped_column(JSON, default=dict)
    # 12.11.2026: сделал админ «глазами сотрудника» (created_by — сотрудник, тут — кто из админов на самом деле)
    via_admin_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True, index=True)
