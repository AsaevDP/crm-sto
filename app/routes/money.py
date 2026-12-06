"""Шаг 6: работы и цены, кнопки слесаря, оплаты, закрытие, печать, раздел «Деньги», зарплата."""
import uuid
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation

from fastapi import APIRouter, Depends, Form
from fastapi.responses import JSONResponse, RedirectResponse
from sqlalchemy import func, select

from ..db import now
from ..models import (Client, PartCatalog, PartGroup, PartGroupItem, Payment, PayrollAccrual, PaySchemeLine, User,
                      Vehicle, WoPart, WorkOrder, WoWork, WoWorkSession)
from ..models.money import PAY_IN, PAY_METHODS, PAY_PURPOSES
from ..models.orders import WO_STATUSES
from ..services import money as msvc
from ..services import orders as osvc
from ..services import payroll as psvc
from ..services import settings as st
from ..services.staff import staff_for_period
from ..web import Ctx, Forbidden, flash, get_ctx
from .orders import _order, _uuid
from ..models.orders import PART_OFF
from ..permissions import MASTERS, is_master

router = APIRouter()


def _dec(v, default="0") -> Decimal:
    try:
        return Decimal(str(v or default).replace(",", ".").replace(" ", ""))
    except InvalidOperation:
        return Decimal(default)


def _to(url):
    return RedirectResponse(url, status_code=303)


def _uuid_or_none(v):
    try:
        return uuid.UUID(str(v)) if v else None
    except ValueError:
        return None


def _is_admin(ctx: Ctx) -> bool:
    return ctx.user.role.code == "admin"


EDITABLE = ("created", "diag", "approve", "picking", "waiting", "instock", "work", "ready")


# ======================= Работы и цены =======================
def _apply_work(ctx: Ctx, w: WoWork, name, pricing, hours, rate, qty, mechanic_id, time_h=None):
    w.name = name.strip()[:200] or w.name
    if time_h is not None:   # 22.11.2026 (брат): «Время на выполнение» — пусто = подсказка (нормо-часы / 1 ч)
        th = _dec(time_h, "0")
        w.minutes = int(round(th * 60)) if th > 0 else None
    w.pricing = "fixed" if pricing == "fixed" else "hours"
    # Отрицательные цены и часы не принимаем (отчёт тестировщика: итог 100 вместо 1 000)
    w.hours = None if w.pricing == "fixed" else max(_dec(hours), Decimal(0))
    w.rate = max(msvc.money(_dec(rate)), Decimal(0))
    w.qty = max(_dec(qty, "1"), Decimal("0.01"))
    if mechanic_id is not None:
        uid = _uuid_or_none(mechanic_id)
        u = ctx.db.get(User, uid) if uid else None
        w.mechanic_id = u.id if u and u.branch_id == ctx.branch.id and u.role.code in MASTERS else None
    if w.is_warranty:   # гарантийная работа — бесплатно (12.11.2026)
        w.rate = Decimal(0)
    w.price = msvc.work_price(w)


@router.post("/orders/{order_id}/works")
def work_add(order_id: str, ctx: Ctx = Depends(get_ctx), name: str = Form(...), pricing: str = Form("hours"),
             hours: str = Form("1"), rate: str = Form(""), qty: str = Form("1"), mechanic_id: str = Form(""),
             time_h: str = Form("")):
    ctx.need("orders.approve")
    wo = _order(ctx, order_id)
    if wo.status not in EDITABLE or not name.strip():
        raise Forbidden()
    w = WoWork(work_order_id=wo.id, name=name, status="todo", is_warranty=wo.warranty == "open",
               approval=osvc.new_work_approval(wo))   # 23.11.2026: до согласования — ждёт ответа клиента
    if not rate:
        rate = str(st.get(ctx.db, ctx.branch.id, "pricing")["hour_rate"]) if pricing != "fixed" else "0"
    _apply_work(ctx, w, name, pricing, hours, rate, qty, mechanic_id or (str(wo.mechanic_id) if wo.mechanic_id else ""), time_h)
    ctx.db.add(w)
    ctx.db.flush()
    msvc.after_change(ctx.db, wo)   # машина была «Готово» — снова в ремонт
    ctx.db.commit()
    return _to(f"/orders/{order_id}")


@router.post("/orders/{order_id}/works/{work_id}")
def work_edit(order_id: str, work_id: str, ctx: Ctx = Depends(get_ctx), name: str = Form(""), pricing: str = Form("hours"),
              hours: str = Form("0"), rate: str = Form("0"), qty: str = Form("1"), mechanic_id: str = Form(None),
              delete: str = Form(""), time_h: str = Form(None)):
    ctx.need("orders.approve")
    wo = _order(ctx, order_id)
    w = ctx.db.get(WoWork, _uuid(work_id))
    if not w or w.work_order_id != wo.id or wo.status not in EDITABLE:
        raise Forbidden()
    if delete:
        if w.status == "done":
            flash(ctx.request, "Выполненную работу удалить нельзя", "error")
            return _to(f"/orders/{order_id}")
        for p in ctx.db.scalars(select(WoPart).where(WoPart.wo_work_id == w.id)):
            p.wo_work_id = None
        for s in ctx.db.scalars(select(WoWorkSession).where(WoWorkSession.wo_work_id == w.id)):
            ctx.db.delete(s)
        ctx.db.delete(w)
    else:
        _apply_work(ctx, w, name, pricing, hours, rate, qty, mechanic_id, time_h)
    ctx.db.flush()
    err = msvc.guard_total(ctx.db, wo)
    if err:
        ctx.db.rollback()
        if ctx.request.headers.get("x-requested-with") == "fetch":
            return JSONResponse({"ok": False, "error": err}, status_code=400)
        flash(ctx.request, err, "error")
        return _to(f"/orders/{order_id}")
    msvc.after_change(ctx.db, wo)   # удалили последнюю несделанную работу — наряд не зависает «В работе»
    ctx.db.commit()
    if ctx.request.headers.get("x-requested-with") == "fetch":
        t = msvc.totals(ctx.db, wo)
        return JSONResponse({"ok": True, "price": str(w.price) if not delete else "0", "total": str(t.total), "due": str(t.due)})
    return _to(f"/orders/{order_id}")


@router.post("/orders/{order_id}/works/{work_id}/state")
def work_state(order_id: str, work_id: str, ctx: Ctx = Depends(get_ctx), action: str = Form(...), reason: str = Form("")):
    """Слесарь: Начал / Пауза (с причиной) / Продолжить / Готово. Отрезки времени → пульт и реальное время работ."""
    wo = _order(ctx, order_id)
    w = ctx.db.get(WoWork, _uuid(work_id))
    # «Вернуть» (снять отметку «Готово») — менеджер, пока машину не выдали
    undo_ok = action == "undo" and ctx.can("orders.view_all") and wo.status in ("work", "ready")
    if not w or w.work_order_id != wo.id or (not osvc.can_start_work(ctx.db, wo, w) and not undo_ok):
        raise Forbidden()
    # 12.11.2026 (брат): отмечает только исполнитель этой работы (без исполнителя — ведущий мастер); «вернуть» — менеджер
    if not undo_ok and ctx.user.id != osvc.work_owner(wo, w):
        raise Forbidden()
    # 19.11.2026 (брат): мойщик / детейлер берёт машины только по очереди — «Начал» на чужой по порядку машине нельзя
    from ..permissions import WASHERS
    if ctx.user.role.code in WASHERS and action in ("start", "done") and w.status == "todo":
        from ..services import wash as wsvc
        err = wsvc.start_error(ctx.db, ctx.branch.id, wo, ctx.user)
        if err:
            flash(ctx.request, err, "error")
            return _to(f"/orders/{order_id}")
    # 27.11.2026 (брат): у мастера «Обязательная» очередь — «Начал» только у первой машины (другую — «Попросить первой»)
    if action == "start" and w.status == "todo" and is_master(ctx.user):
        from ..services import master_queue as mq
        err = mq.start_error(ctx.db, ctx.branch.id, wo, ctx.user)
        if err:
            flash(ctx.request, err, "error")
            return _to(f"/orders/{order_id}")
    # 20.11.2026 (брат): запчасти выданы, а мастер не нажал «Получил» — начинать нельзя
    from ..services import receipt as rsvc
    if action in ("start", "done") and rsvc.start_blocked(ctx.db, wo, w):
        flash(ctx.request, "Сначала подтвердите, что получили запчасти — кнопка «✓ Получил» у блока «Запчасти»", "error")
        return _to(f"/orders/{order_id}#parts")
    db, t = ctx.db, now()
    mech = ctx.user.id if is_master(ctx.user) else (w.mechanic_id or wo.mechanic_id)

    def close_open():
        for s in db.scalars(select(WoWorkSession).where(WoWorkSession.wo_work_id == w.id, WoWorkSession.ended_at.is_(None))):
            s.ended_at = t

    if action == "start" and w.status in ("todo", "paused"):
        close_open()
        from ..services import places as psvc
        if mech:
            psvc.seat(db, wo, mech)   # 21.11.2026 (брат): «Начал» — машина встаёт на рабочее место мастера
        db.add(WoWorkSession(work_order_id=wo.id, wo_work_id=w.id, mechanic_id=mech, lift_id=wo.lift_id, started_at=t))
        w.status = "doing"
    elif action == "pause" and w.status == "doing":
        close_open()
        db.add(WoWorkSession(work_order_id=wo.id, wo_work_id=w.id, mechanic_id=mech, lift_id=wo.lift_id, started_at=t,
                             kind="pause", pause_reason=(reason.strip() or "Без причины")[:200]))
        w.status = "paused"
    elif action == "done" and w.status in ("todo", "doing", "paused"):
        block = osvc.last_work_block(db, wo, w)
        if block:   # 19.11.2026: запчасти ещё едут — последнюю работу не закрываем
            flash(ctx.request, block, "error")
            return _to(f"/orders/{order_id}")
        close_open()
        w.status, w.done_at, w.done_by = "done", t, ctx.user.id
        if is_master(ctx.user):   # зарплата — тому, кто сделал (наряд могли передать другому)
            w.mechanic_id = ctx.user.id
        db.flush()
        msvc.after_change(db, wo)
        from ..services import wash as wsvc
        if ctx.user.role.code not in WASHERS:   # 20.11.2026: слесари закончили, осталась мойка — машина на мойку
            wsvc.repair_done(db, wo, by=ctx.user.id)
        else:   # 29.11.2026 (брат): детейлинг → мойка / мойка → полировка — место в очереди решает менеджер
            wsvc.service_done(db, wo, ctx.user)
    elif undo_ok and w.status == "done":
        w.status, w.done_at, w.done_by = "todo", None, None
        if wo.status == "ready":
            osvc.set_status(db, wo, "work", f"Работа «{w.name[:60]}» возвращена в работу")
    db.commit()
    return _to(f"/orders/{order_id}")


# ======================= Оплата, скидка, предоплата =======================
@router.post("/orders/{order_id}/money")
def order_money(order_id: str, ctx: Ctx = Depends(get_ctx), payment_type: str = Form(None), prepay_amount: str = Form("0"),
                prepay_for: str = Form(""), discount_pct: str = Form(None), works_discount_pct: str = Form(None),
                payroll_ignore_discount: str = Form(None)):
    """Предоплата (своя форма) и скидки (своя форма, «спокойная» ссылка внизу блока) — поля без значения не трогаем."""
    ctx.need("money.accept")
    wo = _order(ctx, order_id)
    if wo.status in msvc.FROZEN:
        raise Forbidden()
    if payment_type is not None:
        wo.payment_type = "prepay" if payment_type == "prepay" else "post"
        wo.prepay_amount = max(msvc.money(_dec(prepay_amount)), Decimal(0)) if wo.payment_type == "prepay" else Decimal(0)
        wo.prepay_for = prepay_for.strip()[:500] if wo.payment_type == "prepay" else ""
    if discount_pct is not None:
        wo.discount_pct = msvc.pct(_dec(discount_pct))
    if works_discount_pct is not None:
        wo.works_discount_pct = msvc.pct(_dec(works_discount_pct))
    if payroll_ignore_discount is not None and _is_admin(ctx):   # только главный админ
        wo.payroll_ignore_discount = payroll_ignore_discount == "1"
    ctx.db.flush()
    err = msvc.guard_total(ctx.db, wo)
    if err:
        ctx.db.rollback()
        flash(ctx.request, err, "error")
        return _to(f"/orders/{order_id}")
    msvc.refresh_prepay(ctx.db, wo)
    msvc.after_change(ctx.db, wo)   # скидка закрыла остаток → «Оплачено» и зарплата (раньше наряд зависал в «Готово»)
    ctx.db.commit()
    flash(ctx.request, "Сохранено" + (" — подбор заблокирован до предоплаты" if wo.awaiting_prepay else ""))
    return _to(f"/orders/{order_id}")


@router.post("/orders/{order_id}/payments")
def payment_add(order_id: str, ctx: Ctx = Depends(get_ctx), amount: str = Form(...), method: str = Form("cash"),
                purpose: str = Form("full"), receipt_no: str = Form(""), comment: str = Form(""), token: str = Form("")):
    ctx.need("money.accept")
    wo = _order(ctx, order_id)
    token = token.strip()[:40]
    # Второе нажатие той же формы (двойной клик, «назад» в браузере) — второй платёж не создаём
    if token and ctx.db.scalar(select(Payment.id).where(Payment.work_order_id == wo.id, Payment.form_token == token)):
        flash(ctx.request, "Эта оплата уже проведена")
        return _to(f"/orders/{order_id}")
    a = msvc.money(_dec(amount))
    if method not in PAY_METHODS or purpose not in PAY_IN:
        flash(ctx.request, "Проверьте способ оплаты", "error")
        return _to(f"/orders/{order_id}")
    err = msvc.check_payment(ctx.db, wo, a, purpose)
    if err:
        flash(ctx.request, err, "error")
        return _to(f"/orders/{order_id}")
    if a == 0:   # 22.11.2026 (брат, наряд 21): клиент оплатил заранее — 0 ₴ отмечает «Оплачено», платежа нет
        msvc.confirm_paid(ctx.db, wo)
        ctx.db.commit()
        flash(ctx.request, "Оплачено заранее — наряд оплачен, можно выдавать авто")
        return _to(f"/orders/{order_id}#money")
    from sqlalchemy.exc import IntegrityError
    try:
        msvc.add_payment(ctx.db, wo, a, method, purpose, receipt_no, comment, token)
        ctx.db.commit()
    except IntegrityError:   # два нажатия одновременно — второе упёрлось в метку формы
        ctx.db.rollback()
        flash(ctx.request, "Эта оплата уже проведена")
        return _to(f"/orders/{order_id}")
    flash(ctx.request, f"Оплата {a} ₴ принята")
    return _to(f"/orders/{order_id}")


@router.post("/orders/{order_id}/refund")
def payment_refund(order_id: str, ctx: Ctx = Depends(get_ctx), amount: str = Form(...), method: str = Form("cash"),
                   reason: str = Form("")):
    """Возврат денег клиенту — оформляет менеджер (он принимает оплаты и говорит с клиентом)."""
    ctx.need("money.accept")
    wo = _order(ctx, order_id)
    if method not in PAY_METHODS or osvc.history_only(ctx, wo):   # прошлый визит у другого менеджера — только смотреть
        raise Forbidden()
    err = msvc.refund(ctx.db, wo, _dec(amount), method, reason)
    if err:
        ctx.db.rollback()
        flash(ctx.request, err, "error")
    else:
        ctx.db.commit()
        flash(ctx.request, f"Возврат {msvc.money(_dec(amount))} ₴ оформлен")
    return _to(f"/orders/{order_id}")


@router.post("/orders/{order_id}/close")
def order_close(order_id: str, ctx: Ctx = Depends(get_ctx), state: str = Form(""), defects: str = Form(""),
                advice: str = Form("")):
    ctx.need("money.accept")
    wo = _order(ctx, order_id)
    if wo.warranty == "open":
        flash(ctx.request, "Это ремонт по гарантии — закройте кнопкой «Выполнены гарантийные работы» (или «Не гарантийный случай»)", "error")
        return _to(f"/orders/{order_id}")
    err = msvc.close(ctx.db, wo, state, defects, advice)
    if err:
        ctx.db.rollback()
        flash(ctx.request, err, "error")
    else:
        ctx.db.commit()
        flash(ctx.request, "Автомобиль выдан клиенту, наряд закрыт")
    return _to(f"/orders/{order_id}")


# ======================= Печать =======================
def _print_data(ctx: Ctx, wo: WorkOrder) -> dict:
    db = ctx.db
    return dict(wo=wo, v=db.get(Vehicle, wo.vehicle_id), c=db.get(Client, wo.client_id),
                works=db.scalars(select(WoWork).where(WoWork.work_order_id == wo.id).order_by(WoWork.created_at)).all(),
                parts=db.scalars(select(WoPart).where(WoPart.work_order_id == wo.id, WoPart.status.notin_(PART_OFF))
                                 .order_by(WoPart.created_at)).all(),
                t=msvc.totals(db, wo), manager=db.get(User, wo.manager_id) if wo.manager_id else None,
                payments=db.scalars(select(Payment).where(Payment.work_order_id == wo.id).order_by(Payment.created_at)).all(),
                fmt_phone=osvc.fmt_phone, fmt_plate=osvc.fmt_plate, PAY_METHODS=PAY_METHODS)


@router.get("/orders/{order_id}/print")
def order_print(order_id: str, ctx: Ctx = Depends(get_ctx)):
    """Заказ-наряд для клиента: только название, кол-во, цена, сумма — без артикулов и закупки."""
    ctx.need("prices.view_sale", "money.view")
    wo = _order(ctx, order_id)
    return ctx.render("money/print_order.html", title=f"Заказ-наряд {wo.number}", **_print_data(ctx, wo))


@router.get("/orders/{order_id}/act/parts")
@router.get("/orders/{order_id}/act/works")
def act_old(order_id: str, ctx: Ctx = Depends(get_ctx)):
    """12.11.2026 (брат): «Акт запчастей» и «Акт выполненных работ» убраны — всё нужное теперь в Акте выдачи.
    Старые ссылки (закладки, история) ведут туда."""
    return _to(f"/orders/{order_id}/act/handover")


@router.get("/orders/{order_id}/act/handover")
def act_handover(order_id: str, ctx: Ctx = Depends(get_ctx)):
    """Акт выдачи: работы с исполнителем, установленные запчасти (без цен), старые запчасти, гарантийный ремонт,
    состояние при выдаче. Печатается заранее — с этапа «Оплачено»."""
    ctx.need("orders.view_all", "orders.view_own")
    wo = _order(ctx, order_id)
    data = _print_data(ctx, wo)
    from ..models import PartCatalog
    from ..permissions import MASTERS
    cats = {c.id: c for c in ctx.db.scalars(select(PartCatalog).where(
        PartCatalog.id.in_([p.catalog_id for p in data["parts"] if p.catalog_id])))}
    ids = {w.mechanic_id for w in data["works"] if w.mechanic_id} | ({wo.mechanic_id} if wo.mechanic_id else set())
    people = {u.id: u for u in ctx.db.scalars(select(User).where(User.id.in_(ids)))} if ids else {}
    done = [w.done_at for w in data["works"] if w.done_at]
    return ctx.render("money/act_handover.html", title=f"Акт выдачи {wo.number}", cats=cats, people=people,
                      MASTERS=MASTERS, done_at=max(done) if done else None, **data)


# ======================= Раздел «Деньги» =======================
@router.get("/money")
def money_view(ctx: Ctx = Depends(get_ctx), day: str = "", p: str = "", d: str = "", f: str = "", t: str = ""):
    """Деньги за период (по умолчанию — сегодня): оплаты, продажи разбора, долги, ждут предоплату."""
    ctx.need("money.view")
    from ..services import periods
    db = ctx.db
    per = periods.parse(p or ("day" if day else ""), d or day, f, t, default="day",
                        allowed=("day", "week", "month", "quarter", "year", "custom"))
    from ..services.attendance import day_bounds
    start, end = day_bounds(per.d1)[0], day_bounds(per.d2)[0] + timedelta(days=1)  # местные дни → UTC
    pays = db.scalars(select(Payment).where(Payment.branch_id == ctx.branch.id, Payment.created_at >= start,
                                            Payment.created_at < end).order_by(Payment.created_at.desc())).all()
    from ..models import UsedSale
    used = db.scalars(select(UsedSale).where(UsedSale.branch_id == ctx.branch.id, UsedSale.status == "sold",
                                             UsedSale.sold_at >= start, UsedSale.sold_at < end)
                      .order_by(UsedSale.sold_at.desc())).all()
    d = per.d1
    by_method = {m: sum((p.amount for p in pays if p.method == m), Decimal(0)) + sum((s.price for s in used if s.pay_method == m), Decimal(0))
                 for m in PAY_METHODS}
    orders = {o.id: o for o in db.scalars(select(WorkOrder).where(WorkOrder.id.in_([p.work_order_id for p in pays])))}
    # Ждут оплаты: машина готова, деньги ещё не приняты (в долг не работаем — машина стоит у нас).
    # «Закрыт с долгом» — только старые наряды, до 11.11.2026.
    debts, old_debts = [], []
    for wo in db.scalars(select(WorkOrder).where(WorkOrder.branch_id == ctx.branch.id,
                                                 WorkOrder.status.in_(("ready", "paid", "closed")))):
        t = msvc.totals(db, wo)
        if t.due > 0:
            (debts if wo.status == "ready" else old_debts).append((wo, t, db.get(Client, wo.client_id)))
    waiting_prepay = db.scalars(select(WorkOrder).where(WorkOrder.branch_id == ctx.branch.id, WorkOrder.awaiting_prepay.is_(True),
                                                        WorkOrder.status.not_in(("closed", "cancel")))).all()
    people = {u.id: u for u in db.scalars(select(User).where(User.branch_id == ctx.branch.id))}
    from ..models import PartCatalog, StockItem
    used_names = {}
    for s in used:
        si = db.get(StockItem, s.stock_item_id)
        used_names[s.id] = (si.code, db.get(PartCatalog, si.catalog_id).name, si.id)
    from ..services import cashbox   # 28.11.2026 (брат): две кассы — СТО и разбор, и выручка по направлениям
    split = cashbox.period_split(db, ctx.branch.id, start, end)
    return ctx.render("money/index.html", title="Деньги", d=d, pays=pays, by_method=by_method, orders=orders,
                      used=used, used_names=used_names, split=split,
                      total=sum(by_method.values(), Decimal(0)), debts=debts, old_debts=old_debts, waiting_prepay=waiting_prepay, people=people,
                      PAY_METHODS=PAY_METHODS, PAY_PURPOSES=PAY_PURPOSES, per=per, one_day=per.d1 == per.d2,
                      bar=periods.Bar(per, "/money", {}))


# ======================= Зарплата =======================
# 26.11.2026 (брат): + «Сегодня» (день) и «Весь период»
PAY_KINDS = ("day", "week", "month", "quarter", "year", "all", "custom")
PAY_NAMES = {"day": "Сегодня", "all": "Весь период"}
ALL_FROM = date(2020, 1, 1)


def _per(f: str = "", t: str = "", p: str = "", d: str = ""):
    """Период для зарплаты — общая панель дат; старые ссылки f=…&t=… — как «свой период». «Весь период» — с начала
    (у сотрудника — с его первого начисления / выплаты, см. payroll_view) по сегодня."""
    from ..services import periods
    per = periods.parse(p or ("custom" if f and t else ""), d, f, t, default="month", allowed=PAY_KINDS)
    if per.kind == "all":
        per.d1, per.d2 = ALL_FROM, date.today()
        per.label = "Весь период"
    elif per.kind == "day" and per.d1 == date.today():
        per.label = f"Сегодня, {per.d1:%d.%m.%Y}"
    return per


def _pay_bar(per, path: str, keep: dict):
    from ..services.periods import Bar
    return Bar(per, path, keep, names=PAY_NAMES, jump=False)


def _first_day(db, uid) -> date:
    """С какого дня у сотрудника есть зарплата: первое начисление или выплата (нет — сегодня)."""
    from sqlalchemy import func as _f
    from ..models import PayrollPayout
    a = db.scalar(select(_f.min(PayrollAccrual.on_date)).where(PayrollAccrual.user_id == uid))
    b = db.scalar(select(_f.min(PayrollPayout.paid_on)).where(PayrollPayout.user_id == uid))
    return min([x for x in (a, b) if x] or [date.today()])


def _period(f: str, t: str, p: str = "", d: str = ""):
    per = _per(f, t, p, d)
    return per.d1, per.d2


def _payroll_target(ctx: Ctx, user: str):
    see_all = ctx.can("payroll.view_all", "payroll.advance")   # зам выдаёт аванс — ему нужно открыть сотрудника
    target = ctx.db.get(User, _uuid(user)) if (user and see_all) else (None if see_all else ctx.user)
    if target and target.branch_id != ctx.branch.id:
        raise Forbidden()
    return see_all, target


def _payroll_user_data(ctx: Ctx, target: User, d1: date, d2: date) -> dict:
    db = ctx.db
    rows = psvc.accruals(db, [target.id], d1, d2)
    orders = {o.id: o for o in db.scalars(select(WorkOrder).where(WorkOrder.id.in_([a.work_order_id for a in rows if a.work_order_id])))}
    vehicles = {v.id: v for v in db.scalars(select(Vehicle).where(Vehicle.id.in_([o.vehicle_id for o in orders.values()])))}
    works = {w.id: w for w in db.scalars(select(WoWork).where(WoWork.id.in_([a.wo_work_id for a in rows if a.wo_work_id])))}
    summ = psvc.summary(db, [target], d1, d2)[target.id]
    # 26.11.2026 (брат): история по неделям — начислено, выдано, не выдано, этап; и работы, которые ждут оплаты наряда
    from ..services import payweek as wsvc
    weeks, wk = [], wsvc.monday(d2)
    n_wk = 0
    while wk >= wsvc.monday(d1) and n_wk < 260:   # «Весь период» — до 5 лет недель
        n_wk += 1
        r = wsvc.week_data(db, ctx.branch.id, wk, [target])["rows"][target.id]
        if r["active"]:
            weeks.append({"start": wk, "end": wk + timedelta(days=6), "r": r})
        wk -= timedelta(days=7)
    # 26.11.2026 (брат): начисления по дням → внутри дня по нарядам (новые дни сверху)
    days: dict = {}
    for a in rows:
        dd = days.setdefault(a.on_date, {"day": a.on_date, "sum": Decimal(0), "wos": {}, "other": 0})
        dd["sum"] += a.amount
        if a.kind == "addon":   # 03.12.2026: доплаты — одной группой дня, не «его наряды»
            g = dd["wos"].setdefault("addon", {"o": None, "addon": True, "lines": [], "sum": Decimal(0)})
        else:
            g = dd["wos"].setdefault(a.work_order_id, {"o": orders.get(a.work_order_id), "lines": [], "sum": Decimal(0)})
        g["lines"].append(a)
        g["sum"] += a.amount
        if not a.work_order_id and a.kind != "addon":
            dd["other"] += 1
        if a.kind == "addon":
            dd["addon"] = dd.get("addon", 0) + 1
    day_groups = []
    for dd in sorted(days.values(), key=lambda x: x["day"], reverse=True):
        wos = sorted(dd["wos"].values(), key=lambda g: (g["o"] is None, bool(g.get("addon")), g["o"].number if g["o"] else ""))
        day_groups.append({**dd, "wos": wos, "n_wo": sum(1 for g in wos if g["o"] is not None)})
    from ..models import PayBonus
    from ..services import pay_bonus as bsvc
    my_bonuses = db.scalars(select(PayBonus).where(PayBonus.user_id == target.id, PayBonus.active.is_(True))
                            .order_by(PayBonus.created_at)).all()
    gnames = {g.id: g.name for g in db.scalars(select(PartGroup).where(PartGroup.branch_id == ctx.branch.id))}
    bcats = {c.id: c.name for c in db.scalars(select(PartCatalog).where(PartCatalog.id.in_(
        [b.filter_catalog_id for b in my_bonuses if b.filter_catalog_id])))} if my_bonuses else {}
    calc_of = {b.id: b.calc for b in db.scalars(select(PayBonus).where(PayBonus.id.in_(
        {a.pay_bonus_id for a in rows if a.pay_bonus_id})))} if any(a.pay_bonus_id for a in rows) else {}
    pend = wsvc._pending(db, [target], d1, d2).get(target.id, [])
    for _w, wo, _e in pend:
        orders.setdefault(wo.id, wo)
    return dict(u=target, rows=rows, orders=orders, vehicles=vehicles, works=works, s=summ, d1=d1, d2=d2,
                weeks=weeks, pend=pend, pend_sum=sum((x[2] for x in pend), Decimal(0)), day_groups=day_groups,
                payouts=psvc.payouts(db, [target.id], d1, d2), COLS=psvc.COLS, column_of=psvc.column_of,
                today_sum=sum((a.amount for a in rows if a.on_date == date.today()), Decimal(0)),
                lines=[psvc.describe(l, {}) for l in (psvc.lines_for(db, target) or psvc.default_lines(db, target))],
                addon_lines=[bsvc.describe(b, gnames, bcats) for b in my_bonuses], calc_of=calc_of,
                fmt_plate=osvc.fmt_plate, PAY_METHODS=PAY_METHODS)


@router.get("/payroll/people/{uid}")
def payroll_person(uid: str, ctx: Ctx = Depends(get_ctx)):
    """26.11.2026 (брат): плитка сотрудника в «Зарплате сотрудников» — его история за весь период (период меняется)."""
    ctx.need("payroll.view_all", "payroll.advance")
    return _to(f"/payroll?user={_uuid(uid)}&p=all")


@router.get("/payroll")
def payroll_view(ctx: Ctx = Depends(get_ctx), user: str = "", f: str = "", t: str = "", p: str = "", d: str = ""):
    ctx.need("payroll.view_own", "payroll.view_all")
    if not (user or f or t or p or d):   # 11.11.2026: главный экран зарплаты — недельные ведомости
        return _to("/payroll/weeks" if ctx.can("payroll.view_all") else "/payroll/my")
    db = ctx.db
    per = _per(f, t, p, d)
    see_all, target = _payroll_target(ctx, user)
    if target and per.kind == "all":   # весь период сотрудника — с его первого начисления / выплаты
        per.d1 = _first_day(db, target.id)
    d1, d2 = per.d1, per.d2
    if target:
        return ctx.render("money/payroll_user.html", title="Зарплата", see_all=see_all, pq=per.qs, per=per,
                          bar=_pay_bar(per, "/payroll", {"user": str(target.id) if see_all else ""}),
                          **_payroll_user_data(ctx, target, d1, d2))
    staff = staff_for_period(db, ctx.branch.id, d1)  # уволенные в периоде — тоже, для расчёта
    summ = psvc.summary(db, staff, d1, d2)
    tot = {k: sum((r[k] for r in summ.values()), Decimal(0)) for k in (*psvc.COLS, "accrued", "paid", "due", "hours")}
    return ctx.render("money/payroll_all.html", title="Зарплата", staff=staff, summ=summ, tot=tot, d1=d1, d2=d2,
                      COLS=psvc.COLS, pq=per.qs, bar=_pay_bar(per, "/payroll", {}))


# ======================= Недельная зарплата (11.11.2026) =======================
def _week_start(d: str, own: bool = False) -> date:
    from ..services import payweek as wsvc
    try:
        x = date.fromisoformat(d) if d else None
    except ValueError:
        x = None
    if x is None:
        # Сотрудник видит свою текущую неделю. Бухгалтер и админ в будни — прошлую (её выплачивают),
        # в выходные — текущую (её как раз проверяют)
        x = date.today() if own or date.today().weekday() >= 5 else date.today() - timedelta(days=7)
    return wsvc.monday(x)


def _week_users(ctx: Ctx, start: date, mine: bool = False):
    if ctx.can("payroll.view_all") and not mine:
        return staff_for_period(ctx.db, ctx.branch.id, start)
    return [ctx.user]


@router.get("/payroll/my")
def payroll_my(ctx: Ctx = Depends(get_ctx), d: str = ""):
    """«Моя зарплата» (20.11.2026, брат) — у каждого, кто получает зарплату, в т. ч. бухгалтера, директора и зама."""
    ctx.need("payroll.view_own")
    return _weeks_page(ctx, d, "", mine=True)


@router.get("/payroll/weeks")
def payroll_weeks(ctx: Ctx = Depends(get_ctx), d: str = "", open_user: str = "", f: str = ""):
    """«Зарплата сотрудников» (20.11.2026, брат): бухгалтер; директор — когда админ дал «payroll.view_all»; зам — когда
    директор открыл доступ на срок. Без доступа — экран «как открыть» (зам — запрос директору)."""
    if not ctx.can("payroll.view_all"):
        if ctx.can("payroll.approve"):
            from ..services import payroll_access as pa
            from ..models.payroll import PayrollAccess
            last = ctx.db.scalar(select(PayrollAccess).where(PayrollAccess.user_id == ctx.user.id)
                                 .order_by(PayrollAccess.created_at.desc()))
            return ctx.render("money/payroll_locked.html", title="Зарплата сотрудников", last=last,
                              pending=pa.pending(ctx.db, ctx.user.id), can_grant=ctx.can("payroll.grant"))
        ctx.need("payroll.view_own")
        return _to("/payroll/my")
    if not d:
        # 23.11.2026 (брат): из меню — неделя, где есть незаконченные дела (проверить / утвердить / выдать), а не пустая
        # текущая; кружок в меню ведёт туда же. Дел нет — текущая неделя, как раньше.
        from datetime import date as _date, timedelta as _td
        from ..services import payweek as _pw
        from ..services.staff import staff_for_period
        prev = _pw.monday(_date.today()) - _td(days=7)
        data = _pw.week_data(ctx.db, ctx.branch.id, prev, staff_for_period(ctx.db, ctx.branch.id, prev))
        if any(r["accrued"] > 0 and r["state"] != "paid" for r in data["rows"].values()):
            return _to(f"/payroll/weeks?d={prev.isoformat()}")
    return _weeks_page(ctx, d, open_user, mine=False, flt=f)


@router.post("/payroll/access-request")
def payroll_access_request(ctx: Ctx = Depends(get_ctx), reason: str = Form("")):
    """Зам просит у директора доступ к «Зарплате сотрудников» (20.11.2026, брат)."""
    ctx.need("payroll.approve")
    from ..services import payroll_access as pa
    if ctx.can("payroll.view_all"):
        return _to("/payroll/weeks")
    err = pa.request(ctx.db, ctx.user, reason)
    if err:
        ctx.db.rollback()
        flash(ctx.request, err, "error")
    else:
        ctx.db.commit()
        flash(ctx.request, "Запрос отправлен директору — ответ придёт сообщением")
    return _to("/payroll/weeks")


@router.post("/payroll-access/{aid}")
def payroll_access_decide(aid: str, ctx: Ctx = Depends(get_ctx), action: str = Form(""), hours: int = Form(0)):
    """Директор: разрешить заму «Зарплату сотрудников» на 1 день / неделю / месяц, отказать или закрыть досрочно."""
    ctx.need("payroll.grant")
    from ..models.payroll import PayrollAccess
    from ..services import payroll_access as pa
    a = ctx.db.get(PayrollAccess, _uuid(aid))
    if not a or a.branch_id != ctx.branch.id:
        raise Forbidden()
    err = pa.decide(ctx.db, a, ctx.user, action, hours)
    if err:
        ctx.db.rollback()
        flash(ctx.request, err, "error")
    else:
        ctx.db.commit()
        who = ctx.db.get(User, a.user_id)
        flash(ctx.request, f"{who.full_name if who else ''}: " + {"approve": "доступ открыт", "decline": "отказано",
                                                                   "close": "доступ закрыт"}.get(action, "готово"))
    return _to("/access-requests#payroll")


def _weeks_page(ctx: Ctx, d: str, open_user: str, mine: bool, flt: str = "", single: User | None = None):
    from ..models.payroll import WEEK_STATUS
    from ..services import payweek as wsvc
    db = ctx.db
    all_view = ctx.can("payroll.view_all") and not mine
    start = _week_start(d, own=not all_view)
    users = [single] if single else _week_users(ctx, start, mine)
    data = wsvc.week_data(db, ctx.branch.id, start, users)
    all_ids = set()
    for r in data["rows"].values():
        all_ids |= r["orders"]
        all_ids |= {x[1].id for x in r["pending"]}
        all_ids |= {a.work_order_id for a in r["items"] if a.kind == "addon" and a.work_order_id}
    orders = {o.id: o for o in db.scalars(select(WorkOrder).where(WorkOrder.id.in_(list(all_ids))))}
    vehicles = {v.id: v for v in db.scalars(select(Vehicle).where(Vehicle.id.in_([o.vehicle_id for o in orders.values()])))}
    works = {w.id: w for w in db.scalars(select(WoWork).where(WoWork.id.in_(
        [a.wo_work_id for r in data["rows"].values() for a in r["items"] if a.wo_work_id])))}
    people = {u.id: u for u in db.scalars(select(User).where(User.branch_id == ctx.branch.id))}
    hist = wsvc.history(db, ctx.branch.id, users, start, 6) if all_view and not single else []
    from ..models import ToolCheckLine
    from ..models.payroll import PERSON_STATUS
    tl_ids = [a.tool_line_id for r in data["rows"].values() for a in r["items"] if a.tool_line_id]
    tool_checks = {l.id: l.check_id for l in db.scalars(select(ToolCheckLine).where(ToolCheckLine.id.in_(tl_ids)))} if tl_ids else {}
    # 20.11.2026 (брат): утверждает директор (и зам с доступом) — право payroll.approve; админ — payroll.edit
    can_approve = all_view and ctx.can("payroll.approve", "payroll.edit")
    # 24.11.2026 (брат): что в табеле ещё ждёт решения директора — проверить такого сотрудника нельзя
    from ..services import lateness as late_svc
    att_wait = {u.id: late_svc.undecided(db, ctx.branch.id, u.id, start, data["end"]) for u in users} if all_view else {}
    # 03.12.2026: доплаты — подпись каждой строки доплаты
    from ..models import PayBonus
    from ..services import pay_bonus as bsvc
    b_ids = {a.pay_bonus_id for r in data["rows"].values() for a in r["items"] if a.pay_bonus_id}
    bl = db.scalars(select(PayBonus).where(PayBonus.id.in_(b_ids))).all() if b_ids else []
    gnames = {g.id: g.name for g in db.scalars(select(PartGroup).where(PartGroup.branch_id == ctx.branch.id))} if bl else {}
    bcats = {c.id: c.name for c in db.scalars(select(PartCatalog).where(PartCatalog.id.in_(
        [b.filter_catalog_id for b in bl if b.filter_catalog_id])))} if bl else {}
    addon_desc = {b.id: bsvc.describe(b, gnames, bcats) for b in bl}
    return ctx.render("money/payroll_weeks.html", att_wait=att_wait, addon_desc=addon_desc, att_kind=late_svc.KIND_NAME, title="Моя зарплата" if mine else "Зарплата сотрудников",
                      all_view=all_view, mine=mine, base="/payroll/my" if mine else "/payroll/weeks",
                      can_approve=can_approve, start=start, end=data["end"], data=data,
                      users=users, orders=orders, vehicles=vehicles, works=works, people=people, hist=hist,
                      PERSON_STATUS=PERSON_STATUS, tool_checks=tool_checks,
                      WEEK_STATUS=WEEK_STATUS, COLS=wsvc.COLS, PAY_METHODS=PAY_METHODS, PAY_TO=PAY_TO,
                      prev=(start - timedelta(days=7)).isoformat(), next=(start + timedelta(days=7)).isoformat(),
                      this_week=wsvc.monday(date.today()), open_user=open_user, fmt_plate=osvc.fmt_plate,
                      column_of=psvc.column_of, mask=_mask_account,
                      flt=flt if flt in ("open", "checked", "approved", "paid") else "", single=single,
                      # 26.11.2026 (брат): выбор недели по нажатию на дату — следующая, эта и 25 прошлых
                      week_list=[wsvc.monday(date.today()) + timedelta(days=7 * k) for k in range(1, -26, -1)],
                      timedelta=timedelta)


@router.get("/payroll/weeks/{d}/sheet")
def payroll_week_sheet(d: str, ctx: Ctx = Depends(get_ctx), user: str = ""):
    """Расчётный лист за неделю: один сотрудник (?user=) или все, у кого есть начисления."""
    ctx.need("payroll.view_own", "payroll.view_all")
    from ..models.payroll import PERSON_STATUS
    from ..services import payweek as wsvc
    db = ctx.db
    see_all = ctx.can("payroll.view_all")
    start = _week_start(d, own=not see_all)
    users = _week_users(ctx, start)
    if user:
        users = [u for u in users if str(u.id) == user]
        if not users:
            raise Forbidden()
    data = wsvc.week_data(db, ctx.branch.id, start, users)
    sheet_users = [u for u in users if data["rows"][u.id]["active"]]
    ids = {g for r in data["rows"].values() for g, _ in r["groups"]}
    orders = {o.id: o for o in db.scalars(select(WorkOrder).where(WorkOrder.id.in_(list(ids))))}
    vehicles = {v.id: v for v in db.scalars(select(Vehicle).where(Vehicle.id.in_([o.vehicle_id for o in orders.values()])))}
    people = {u.id: u for u in db.scalars(select(User).where(User.branch_id == ctx.branch.id))}
    title = f"Расчётный лист — {sheet_users[0].full_name}" if len(sheet_users) == 1 else "Расчётные листы за неделю"
    return ctx.render("money/payroll_sheet.html", title=title, start=start, end=data["end"], data=data,
                      sheet_users=sheet_users, orders=orders, vehicles=vehicles, people=people, COLS=wsvc.COLS,
                      PERSON_STATUS=PERSON_STATUS, PAY_TO=PAY_TO, mask=_mask_account, fmt_plate=osvc.fmt_plate)


PAY_TO = {"cash": "Наличными", "card": "На карту", "account": "На счёт (IBAN)"}


def _mask_account(v: str | None) -> str:
    v = (v or "").replace(" ", "")
    return f"•••• {v[-4:]}" if len(v) > 4 else v


def _week_back(ctx: Ctx, start: date, uid=None) -> str:
    """Куда вернуться после действия по неделе. 26.11.2026 (брат): пришли со страницы недели одного сотрудника —
    туда же (/payroll/weeks/{d}/people/{uid}), иначе — общий список с раскрытым сотрудником."""
    from urllib.parse import urlparse
    ref = urlparse(ctx.request.headers.get("referer", "")).path
    if uid and ref == f"/payroll/weeks/{start.isoformat()}/people/{uid}":
        return ref
    return f"/payroll/weeks?d={start.isoformat()}" + (f"&open_user={uid}#u-{uid}" if uid else "")


def _week_of(ctx: Ctx, d: str):
    from ..services import payweek as wsvc
    start = _week_start(d)
    return start, wsvc.get_week(ctx.db, ctx.branch.id, start, create=True)


@router.post("/payroll/weeks/{d}/status")
def payroll_week_status(d: str, ctx: Ctx = Depends(get_ctx), status: str = Form(...), note: str = Form("")):
    """Бухгалтер: «Проверил всех» — отметка «проверено» у всех, кого ещё не проверяли.
    Утверждение и выдача — только по каждому сотруднику отдельно (решение 11.11.2026)."""
    from ..services import payweek as wsvc
    if status != "checked":
        raise Forbidden()
    ctx.need("payroll.check")
    start, w = _week_of(ctx, d)
    users = staff_for_period(ctx.db, ctx.branch.id, start)
    data = wsvc.week_data(ctx.db, ctx.branch.id, start, users)
    n, skipped = 0, []
    from ..services import lateness as late_svc
    for uid, r in data["rows"].items():
        if (r["accrued"] > 0 or r["paid"]) and r["pst"] == "open":
            if late_svc.undecided(ctx.db, ctx.branch.id, uid, start, start + timedelta(days=6)):
                skipped.append(next((u.short_name for u in users if u.id == uid), ""))   # 24.11.2026: ждёт решения
                continue
            wsvc.set_person(ctx.db, w, uid, "checked", ctx.user)
            n += 1
    w.checked_by, w.checked_at = ctx.user.id, now()
    if note.strip():
        w.note = (w.note + "\n" if w.note else "") + f"{date.today():%d.%m} {ctx.user.short_name}: {note.strip()}"
    wsvc.refresh_paid(ctx.db, w, users)
    ctx.db.commit()
    flash(ctx.request, (f"Проверено: {n} чел. — ждут утверждения директора" if n else "Проверять некого — все уже проверены")
          + (f". Не отмечены — в табеле ждёт решения директора: {', '.join(skipped)}" if skipped else ""))
    return _to(_week_back(ctx, start))


@router.get("/payroll/weeks/{d}/people/{uid}")
def payroll_person_week(d: str, uid: str, ctx: Ctx = Depends(get_ctx)):
    """26.11.2026 (брат): неделя одного сотрудника — отдельная страница (вид как в общем списке, всё раскрыто, все
    кнопки), «Назад» — в историю сотрудника. Открывается из «По неделям» в карточке сотрудника."""
    ctx.need("payroll.view_all")
    u = ctx.db.get(User, _uuid(uid))
    if not u or u.branch_id != ctx.branch.id:
        raise Forbidden()
    return _weeks_page(ctx, d, str(u.id), mine=False, single=u)


@router.post("/payroll/weeks/{d}/people/{uid}")
def payroll_person_status(d: str, uid: str, ctx: Ctx = Depends(get_ctx), status: str = Form(...)):
    """Один сотрудник: проверено (бухгалтер) → утверждено к выплате (админ / кому дали право) ; вернуть на проверку."""
    from ..services import payweek as wsvc
    # 20.11.2026 (брат): утверждает директор (и зам, пока у него доступ) — payroll.approve; админ — payroll.edit
    need = {"checked": ("payroll.check",), "approved": ("payroll.approve", "payroll.edit"),
            "open": ("payroll.approve", "payroll.edit")}.get(status)
    if not need:
        raise Forbidden()
    ctx.need(*need)
    ctx.need("payroll.view_all")
    u = ctx.db.get(User, _uuid(uid))
    if not u or u.branch_id != ctx.branch.id:
        raise Forbidden()
    start, w = _week_of(ctx, d)
    users = staff_for_period(ctx.db, ctx.branch.id, start)
    if status in ("checked", "approved"):
        # 24.11.2026 (брат): опоздание / неявка / ранний уход / задержка от часа без решения директора — не проверять
        from ..services import lateness as late_svc
        wait = late_svc.undecided(ctx.db, ctx.branch.id, u.id, start, start + timedelta(days=6))
        if wait:
            flash(ctx.request, f"{u.short_name}: в табеле ждёт решения директора — "
                  + ", ".join(f"{late_svc.KIND_NAME[f.kind].lower()} {f.day:%d.%m}" for f in wait), "error")
            return _to(_week_back(ctx, start, u.id))
    wsvc.set_person(ctx.db, w, u.id, status, ctx.user)
    wsvc.refresh_paid(ctx.db, w, users)
    ctx.db.commit()
    flash(ctx.request, {"checked": f"{u.short_name}: проверено — ждёт утверждения", "approved": f"{u.short_name}: утверждено — можно выдавать",
                        "open": f"{u.short_name}: вернули на проверку"}[status])
    return _to(_week_back(ctx, start, u.id))


@router.post("/payroll/weeks/{d}/pay")
async def payroll_week_pay(d: str, ctx: Ctx = Depends(get_ctx)):
    """Выдать зарплату за неделю — одному сотруднику (каждый приходит и получает сам). Только утверждённому."""
    from ..services import payweek as wsvc
    ctx.need("payroll.pay")
    start, w = _week_of(ctx, d)
    form = await ctx.request.form()
    users = staff_for_period(ctx.db, ctx.branch.id, start)
    data = wsvc.week_data(ctx.db, ctx.branch.id, start, users)
    targets = [u for u in users if str(u.id) == str(form.get("user_id", ""))]
    if targets and data["rows"][targets[0].id]["pst"] != "approved":
        flash(ctx.request, f"{targets[0].short_name}: сначала бухгалтер проверяет, директор утверждает — тогда выдача", "error")
        return _to(_week_back(ctx, start, targets[0].id))
    n, total = 0, Decimal(0)
    for u in targets:
        due = data["rows"][u.id]["due"]
        amount = msvc.money(_dec(form.get("amount"))) if form.get("amount") else due
        if amount <= 0:
            continue
        method = str(form.get("method") or u.pay_method or "cash")
        method = method if method in PAY_TO else "cash"
        wsvc.pay(ctx.db, w, u, amount, method="cash" if method == "cash" else "card",
                 account="" if method == "cash" else f"{PAY_TO[method]} {u.pay_account or ''} {u.pay_bank or ''}".strip(),
                 note=str(form.get("note", "")).strip())
        n, total = n + 1, total + amount
    ctx.db.flush()
    wsvc.refresh_paid(ctx.db, w, users)
    ctx.db.commit()
    flash(ctx.request, f"Выдано: {n} чел. на {msvc.money(total)} ₴" if n else "Выдавать некому — всё уже выдано", "ok" if n else "error")
    return _to(_week_back(ctx, start, targets[0].id if len(targets) == 1 else None))


def _edit_guard(ctx: Ctx):
    """Исправлять зарплату — только админ или кому админ дал право «payroll.edit»."""
    ctx.need("payroll.edit")


@router.post("/payroll/weeks/{d}/adjust")
def payroll_week_adjust(d: str, ctx: Ctx = Depends(get_ctx), user_id: str = Form(...), amount: str = Form(...),
                        kind: str = Form("bonus"), note: str = Form(""), on_date: str = Form(""), qty: str = Form("1")):
    """Премия (+), штраф/удержание (−) или исправление за эту неделю.
    03.12.2026: разовая «Оплата за день / неделю / месяц» вручную — ставка × сколько (дней / недель / месяцев),
    идёт в колонку «Оклад», схему сотрудника не меняет."""
    _edit_guard(ctx)
    from ..services import payweek as wsvc
    from ..web import num
    start, w = _week_of(ctx, d)
    u = ctx.db.get(User, _uuid(user_id))
    if not u or u.branch_id != ctx.branch.id:
        raise Forbidden()
    a = msvc.money(_dec(amount))
    if a == 0 or not note.strip():
        flash(ctx.request, "Нужны сумма и причина", "error")
        return _to(_week_back(ctx, start, u.id))
    try:
        day = date.fromisoformat(on_date) if on_date else start + timedelta(days=6)
    except ValueError:
        day = start + timedelta(days=6)
    day = min(max(day, start), start + timedelta(days=6))
    if kind in psvc.MANUAL_PAY:
        n = _dec(qty or "1")
        if n <= 0:
            flash(ctx.request, "Сколько — больше нуля", "error")
            return _to(_week_back(ctx, start, u.id))
        rate = abs(a)
        total = msvc.money(rate * n)
        what, unit = psvc.MANUAL_PAY[kind]
        ctx.db.add(PayrollAccrual(user_id=u.id, base_amount=n, rate=rate, amount=total, on_date=day, kind="salary",
                                  note=f"Вручную: оплата {what} — {num(n)} {unit} × {num(rate)} ₴: {note.strip()}"[:300]))
        ctx.db.flush()
        wsvc.refresh_paid(ctx.db, w, staff_for_period(ctx.db, ctx.branch.id, start))
        ctx.db.commit()
        flash(ctx.request, f"Оплата {what}: {total} ₴ — {u.short_name}")
        return _to(_week_back(ctx, start, u.id))
    a = -abs(a) if kind == "fine" else abs(a)
    ctx.db.add(PayrollAccrual(user_id=u.id, base_amount=abs(a), rate=0, amount=a, on_date=day,
                              kind="deduction" if kind == "fine" else "adjust",
                              note=f"{'Штраф' if kind == 'fine' else 'Премия'}: {note.strip()}"[:300]))
    ctx.db.flush()
    wsvc.refresh_paid(ctx.db, w, staff_for_period(ctx.db, ctx.branch.id, start))
    ctx.db.commit()
    flash(ctx.request, f"{'Штраф' if a < 0 else 'Премия'} {a} ₴ — {u.short_name}")
    return _to(_week_back(ctx, start, u.id))


@router.post("/payroll/accruals/{aid}")
def payroll_accrual_edit(aid: str, ctx: Ctx = Depends(get_ctx), amount: str = Form(""), reason: str = Form(""),
                         action: str = Form("save"), d: str = Form("")):
    """Исправить сумму начисления или отменить его. Причина обязательна — видна в строке и в журнале."""
    _edit_guard(ctx)
    from ..services import payweek as wsvc
    a = ctx.db.get(PayrollAccrual, _uuid(aid))
    if not a or a.branch_id != ctx.branch.id:
        raise Forbidden()
    start = wsvc.monday(a.on_date)
    if not reason.strip():
        flash(ctx.request, "Напишите причину исправления", "error")
        return _to(_week_back(ctx, start, a.user_id))
    if action == "cancel":
        a.status = "cancelled"
        a.note = f"{a.note} · отменено: {reason.strip()}"[:300]
        msg = "Начисление отменено"
    else:
        new = msvc.money(_dec(amount))
        a.note = f"{a.note} · было {a.amount} ₴: {reason.strip()}"[:300]
        a.amount = new
        msg = f"Исправлено: {new} ₴"
    ctx.db.flush()
    w = wsvc.get_week(ctx.db, ctx.branch.id, start)
    if w:
        wsvc.refresh_paid(ctx.db, w, staff_for_period(ctx.db, ctx.branch.id, start))
    ctx.db.commit()
    flash(ctx.request, msg)
    return _to(_week_back(ctx, start, a.user_id))


@router.post("/payroll/weeks/{d}/salary")
def payroll_week_salary(d: str, ctx: Ctx = Depends(get_ctx)):
    """Начислить оклад за неделю: «в день» — по табелю, «в неделю» — целиком, «в месяц» — часть по рабочим дням."""
    _edit_guard(ctx)
    from ..services import payweek as wsvc
    start, w = _week_of(ctx, d)
    total = wsvc.accrue_week_salary(ctx.db, ctx.branch.id, start, staff_for_period(ctx.db, ctx.branch.id, start))
    ctx.db.commit()
    flash(ctx.request, f"Оклад за неделю начислен: {msvc.money(total)} ₴" if total else "Начислять нечего: нет окладов или уже начислено")
    return _to(_week_back(ctx, start))


@router.post("/payroll/account/{uid}")
def payroll_account(uid: str, ctx: Ctx = Depends(get_ctx), pay_method: str = Form("cash"), pay_account: str = Form(""),
                    pay_bank: str = Form(""), back: str = Form("")):
    """Куда платить сотруднику: наличными / на карту / на счёт, номер карты или IBAN, банк."""
    _edit_guard(ctx)
    u = ctx.db.get(User, _uuid(uid))
    if not u or u.branch_id != ctx.branch.id:
        raise Forbidden()
    u.pay_method = pay_method if pay_method in PAY_TO else "cash"
    u.pay_account = "".join(ch for ch in pay_account.upper() if ch.isalnum())[:64]
    u.pay_bank = pay_bank.strip()[:60]
    ctx.db.commit()
    flash(ctx.request, f"Реквизиты {u.short_name} сохранены")
    return _to(back if back.startswith("/") and not back.startswith("//") else "/payroll/weeks")


@router.get("/payroll/print")
def payroll_print(ctx: Ctx = Depends(get_ctx), user: str = "", f: str = "", t: str = "", p: str = "", d: str = ""):
    """Расчётный лист сотрудника или ведомость на всех — для бумажной папки."""
    ctx.need("payroll.view_own", "payroll.view_all")
    d1, d2 = _period(f, t, p, d)
    see_all, target = _payroll_target(ctx, user)
    if target:
        return ctx.render("money/payroll_print_user.html", title=f"Расчётный лист — {target.full_name}",
                          **_payroll_user_data(ctx, target, d1, d2))
    staff = staff_for_period(ctx.db, ctx.branch.id, d1)
    summ = psvc.summary(ctx.db, staff, d1, d2)
    tot = {k: sum((r[k] for r in summ.values()), Decimal(0)) for k in (*psvc.COLS, "accrued", "paid", "due", "hours")}
    return ctx.render("money/payroll_print_all.html", title="Ведомость по зарплате", staff=staff, summ=summ, tot=tot,
                      d1=d1, d2=d2, COLS=psvc.COLS)


@router.get("/payroll/export.csv")
def payroll_csv(ctx: Ctx = Depends(get_ctx), f: str = "", t: str = "", p: str = "", d: str = ""):
    ctx.need("payroll.view_all")
    import csv
    import io
    if p:
        f, t = (x.isoformat() for x in _period(f, t, p, d))
    from fastapi.responses import Response
    d1, d2 = _period(f, t)
    staff = staff_for_period(ctx.db, ctx.branch.id, d1)
    summ = psvc.summary(ctx.db, staff, d1, d2)
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";")
    w.writerow(["Сотрудник", "Должность", "Нарядов", "Нормо-часы", *psvc.COLS.values(), "Начислено", "Выплачено", "К выплате"])
    for u in staff:
        r = summ[u.id]
        w.writerow([u.full_name, u.position, r["n_orders"], str(r["hours"]).replace(".", ","),
                    *[str(r[k]).replace(".", ",") for k in psvc.COLS], *[str(r[k]).replace(".", ",") for k in ("accrued", "paid", "due")]])
    return Response(("﻿" + buf.getvalue()).encode("utf-8"), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="zarplata_{d1}_{d2}.csv"'})


@router.post("/payroll/payouts")
def payroll_payout(ctx: Ctx = Depends(get_ctx), user_id: str = Form(...), amount: str = Form(...), method: str = Form("cash"),
                   note: str = Form(""), f: str = Form(""), t: str = Form("")):
    """Аванс сотруднику (12.11.2026): выдают только директор и зам (право payroll.advance), бухгалтер — нет.
    Обычная зарплата выдаётся по неделям (бухгалтер, «Выдать»)."""
    ctx.need("payroll.advance")
    u = ctx.db.get(User, _uuid(user_id))
    if not u or u.branch_id != ctx.branch.id:
        raise Forbidden()
    d1, d2 = _period(f, t)
    a = msvc.money(_dec(amount))
    back = f"/payroll?user={u.id}&f={d1}&t={d2}"
    if a <= 0:
        flash(ctx.request, "Сумма выплаты должна быть больше нуля", "error")
        return _to(back)
    from ..models import PayrollPayout
    ctx.db.add(PayrollPayout(user_id=u.id, period_from=d1, period_to=d2, amount=a, paid_on=date.today(),
                             method=method if method in PAY_METHODS else "cash", note=note.strip()[:300]))
    ctx.db.commit()
    flash(ctx.request, f"Выплата {a} ₴ записана")
    return _to(back)


@router.post("/payroll/payouts/{pid}/delete")
def payroll_payout_delete(pid: str, ctx: Ctx = Depends(get_ctx)):
    """Удалить ошибочную выплату — только админ или кому дано право исправлять зарплату."""
    ctx.need("payroll.edit")
    from ..models import PayrollPayout, PayWeek
    p = ctx.db.get(PayrollPayout, _uuid(pid))
    if not p or p.branch_id != ctx.branch.id:
        raise Forbidden()
    uid, wid = p.user_id, p.week_id
    ctx.db.delete(p)
    ctx.db.flush()
    if wid:
        from ..services import payweek as wsvc
        w = ctx.db.get(PayWeek, wid)
        wsvc.refresh_paid(ctx.db, w, staff_for_period(ctx.db, ctx.branch.id, w.week_start))
        ctx.db.commit()
        flash(ctx.request, "Выплата удалена — сумма снова «к выдаче»")
        return _to(_week_back(ctx, w.week_start, uid))
    ctx.db.commit()
    flash(ctx.request, "Выплата удалена")
    return _to(f"/payroll?user={uid}")


@router.get("/settings/payroll")
def payroll_settings(ctx: Ctx = Depends(get_ctx), role: str = ""):
    """Схемы и оклад (11.11.2026): сначала плитки должностей, внутри — сотрудники этой должности."""
    ctx.need("settings.access")
    db = ctx.db
    everyone = db.scalars(select(User).where(User.branch_id == ctx.branch.id, User.active.is_(True)).order_by(User.full_name)).all()
    roles = {}
    for u in everyone:
        roles.setdefault(u.role.code, {"role": u.role, "n": 0, "salary": 0})["n"] += 1
    staff = [u for u in everyone if u.role.code == role] if role in roles else []
    groups = db.scalars(select(PartGroup).where(PartGroup.branch_id == ctx.branch.id).order_by(PartGroup.name)).all()
    gnames = {g.id: g.name for g in groups}
    group_items = {g.id: db.scalars(select(PartCatalog).join(PartGroupItem, PartGroupItem.catalog_id == PartCatalog.id)
                                    .where(PartGroupItem.group_id == g.id).order_by(PartCatalog.name)).all() for g in groups}
    schemes = {}
    for u in everyone:
        own = psvc.lines_for(db, u)
        if any(l.kind == "salary" for l in own):
            roles[u.role.code]["salary"] += 1
        if u in staff:
            schemes[u.id] = [(l, psvc.describe(l, gnames), psvc.mode_allows(u, l)) for l in own]
    from ..services.attendance import days_present
    t = date.today()
    present = {u.id: days_present(db, ctx.branch.id, u.id, t.year, t.month) for u in staff}
    # 03.12.2026 (брат): доплаты — сверх основной, у каждого свои; пример «за 30 дней было бы»
    from ..models import PayBonus
    from ..services import pay_bonus as bsvc
    ids = [u.id for u in staff]
    blist = db.scalars(select(PayBonus).where(PayBonus.user_id.in_(ids)).order_by(PayBonus.created_at)).all() if ids else []
    bcats = {c.id: c.name for c in db.scalars(select(PartCatalog).where(PartCatalog.id.in_(
        [b.filter_catalog_id for b in blist if b.filter_catalog_id])))} if blist else {}
    sample = bsvc.sample_items(db, ctx.branch.id) if blist else []
    bonuses = {}
    for b in blist:
        amt, n = bsvc.sample(b, sample)
        bonuses.setdefault(b.user_id, []).append({"b": b, "desc": bsvc.describe(b, gnames, bcats),
                                                  "period": bsvc.period_text(b), "sample": amt, "n": n})
    n_addon = {}   # на плитке должности — сколько человек с доплатами
    for b in db.scalars(select(PayBonus).where(PayBonus.branch_id == ctx.branch.id, PayBonus.active.is_(True))):
        n_addon[b.user_id] = n_addon.get(b.user_id, 0) + 1
    for u in everyone:
        if n_addon.get(u.id):
            roles[u.role.code]["addon"] = roles[u.role.code].get("addon", 0) + 1
    cat_names = sorted({c for c in db.scalars(select(PartCatalog.category).where(
        PartCatalog.branch_id == ctx.branch.id, PartCatalog.category != "").distinct()) if c}, key=str.lower)
    order = ["mechanic", "electrician", "motorist", "washer", "detailer", "partsman", "manager", "headmanager", "headkeeper", "storekeeper", "content", "accountant", "director", "admin"]
    role_list = sorted(roles.values(), key=lambda x: (order.index(x["role"].code) if x["role"].code in order else 99, x["role"].name))
    return ctx.render("money/payroll_settings.html", title="Зарплата: схемы", staff=staff, schemes=schemes, groups=groups,
                      present=present, role_list=role_list, role=role if role in roles else "",
                      role_name=roles[role]["role"].name if role in roles else "",
                      group_items=group_items, defaults=st.get(db, ctx.branch.id, "payroll"), is_admin=_is_admin(ctx),
                      KINDS=psvc.KINDS, BASES=psvc.BASES, SOURCES=psvc.SOURCES, PERIODS=psvc.PERIODS,
                      PAY_MODES=psvc.PAY_MODES, bonuses=bonuses, cat_names=cat_names, today=t,
                      B_SOURCES=bsvc.SOURCES, B_CALCS=bsvc.CALCS, B_SECTIONS=bsvc.SECTIONS, B_PART_SOURCES=bsvc.PART_SOURCES,
                      B_OWN=bsvc.OWN_HINT, B_PART_LIKE=sorted(bsvc.PART_LIKE),
                      default_desc={u.id: [psvc.describe(l, gnames) for l in psvc.default_lines(db, u)] for u in staff})


def _admin_only(ctx: Ctx):
    if not _is_admin(ctx):
        raise Forbidden()


@router.post("/settings/payroll/defaults")
def payroll_defaults(ctx: Ctx = Depends(get_ctx), mechanic_works_pct: str = Form("30"), partsman_margin_pct: str = Form("7")):
    _admin_only(ctx)
    st.put(ctx.db, ctx.branch.id, "payroll", {
        "mechanic_works_pct": float(max(Decimal(0), min(Decimal(100), _dec(mechanic_works_pct)))),
        "partsman_margin_pct": float(max(Decimal(0), min(Decimal(30), _dec(partsman_margin_pct))))})
    ctx.db.commit()
    flash(ctx.request, "Проценты по умолчанию сохранены")
    return _to("/settings/payroll")


@router.post("/settings/payroll/{user_id}/mode")
def payroll_mode(user_id: str, ctx: Ctx = Depends(get_ctx), pay_mode: str = Form("")):
    """Как платим (03.12.2026): процент + оклад / только процент / только оклад. Пишется в журнал."""
    _admin_only(ctx)
    u = ctx.db.get(User, _uuid(user_id))
    if not u or u.branch_id != ctx.branch.id or pay_mode not in psvc.PAY_MODES:
        raise Forbidden()
    u.pay_mode = pay_mode
    ctx.db.commit()
    msg = f"{u.short_name}: {psvc.PAY_MODES[pay_mode].lower()}"
    if pay_mode == "salary" and not any(l.kind == "salary" for l in psvc.lines_for(ctx.db, u)):
        msg += ". Добавьте строку «Оклад» — иначе начислять нечего"
    flash(ctx.request, msg)
    return _to(f"/settings/payroll?role={u.role.code}#u-{user_id}")


@router.post("/settings/payroll/{user_id}/lines")
def payroll_line_add(user_id: str, ctx: Ctx = Depends(get_ctx), kind: str = Form("percent"), base: str = Form("works"),
                     rate: str = Form("0"), salary_period: str = Form("day"), filter_source: str = Form(""),
                     filter_group_id: str = Form("")):
    _admin_only(ctx)
    u = ctx.db.get(User, _uuid(user_id))
    if not u or u.branch_id != ctx.branch.id or kind not in psvc.KINDS:
        raise Forbidden()
    r = _dec(rate)
    if kind == "percent" and base == "parts_margin" and u.role.code in ("partsman", "headmanager"):
        r = min(r, Decimal(30))  # запчастисту — не больше 30 % от наценки
    s = psvc.user_scheme(ctx.db, u, create=True)
    g = ctx.db.get(PartGroup, uuid.UUID(filter_group_id)) if filter_group_id else None
    ctx.db.add(PaySchemeLine(scheme_id=s.id, kind=kind, base=base if kind != "salary" else None,
                             salary_period=(salary_period if salary_period in psvc.PERIODS else "day") if kind == "salary" else None,
                             rate=max(r, Decimal(0)),
                             filter_source=filter_source if filter_source in psvc.SOURCES and filter_source else None,
                             filter_group_id=g.id if g and g.branch_id == ctx.branch.id else None,
                             priority=0))
    ctx.db.commit()
    return _to(f"/settings/payroll?role={u.role.code}#u-{user_id}")


@router.post("/settings/payroll/lines/{line_id}")
def payroll_line_edit(line_id: str, ctx: Ctx = Depends(get_ctx), rate: str = Form(...), role: str = Form("")):
    """Исправить сумму оклада (или процент) в строке схемы, не удаляя её. Пишется в журнал."""
    _admin_only(ctx)
    l = ctx.db.get(PaySchemeLine, _uuid(line_id))
    if not l or l.branch_id != ctx.branch.id:
        raise Forbidden()
    r = max(_dec(rate), Decimal(0))
    if l.kind == "percent" and l.base == "parts_margin":
        r = min(r, Decimal(30))   # запчастисту — не больше 30 % от наценки
    old = l.rate
    l.rate = r
    # Уже начислено по этой строке, но ещё не выдано — пересчитываем по новой ставке.
    # Если за ту неделю сотруднику уже выдали деньги — не трогаем (исправить вручную: «Зарплата» → «Исправить»).
    from ..models import PayrollPayout
    from ..services import payweek as wsvc
    from ..web import num
    fixed, paid_weeks = 0, set()
    if old != r:
        for a in ctx.db.scalars(select(PayrollAccrual).where(PayrollAccrual.scheme_line_id == l.id,
                                                             PayrollAccrual.status != "cancelled")):
            wk = wsvc.get_week(ctx.db, ctx.branch.id, wsvc.monday(a.on_date))
            if wk and ctx.db.scalar(select(PayrollPayout.id).where(PayrollPayout.week_id == wk.id,
                                                                   PayrollPayout.user_id == a.user_id)):
                paid_weeks.add(wsvc.monday(a.on_date))
                continue
            if l.kind == "percent":
                new = msvc.money(a.base_amount * r / 100)
            elif l.kind == "salary" and l.salary_period == "day":
                new = msvc.money(a.base_amount * r)            # база — дни
            elif l.kind == "salary" and old:
                new = msvc.money(a.amount * r / old)           # неделя / месяц (часть) — та же доля от ставки
            elif old:
                new = msvc.money(a.amount * r / old)           # «за штуку»: та же доля, что и у ставки
            else:
                continue
            if new != a.amount:
                a.note = f"{a.note} · ставка исправлена: было {num(old)}"[:300]
                a.amount, a.rate = new, r
                fixed += 1
    ctx.db.commit()
    msg = f"Сохранено: было {num(old)}, стало {num(r)}"
    if fixed:
        msg += f". Пересчитано начислений: {fixed}"
    if paid_weeks:
        msg += (". За недели " + ", ".join(d.strftime("%d.%m") for d in sorted(paid_weeks)) +
                " деньги уже выданы — там исправьте в «Зарплате» кнопкой «Исправить»")
    flash(ctx.request, msg)
    return _to("/settings/payroll" + (f"?role={role}" if role.isidentifier() else ""))


@router.post("/settings/payroll/lines/{line_id}/delete")
def payroll_line_delete(line_id: str, ctx: Ctx = Depends(get_ctx), role: str = Form("")):
    _admin_only(ctx)
    l = ctx.db.get(PaySchemeLine, _uuid(line_id))
    if l and l.branch_id == ctx.branch.id:
        # По строке уже начисляли — начисления остаются как есть (сумма и подпись), только отвязываем от строки
        for a in ctx.db.scalars(select(PayrollAccrual).where(PayrollAccrual.scheme_line_id == l.id)):
            a.scheme_line_id = None
        ctx.db.flush()
        ctx.db.delete(l)
        ctx.db.commit()
        flash(ctx.request, "Строка схемы убрана. Уже начисленное остаётся в зарплате.")
    return _to("/settings/payroll" + (f"?role={role}" if role.isidentifier() else ""))


# ---------- 03.12.2026 (брат): доплаты — мотивация сверх основной зарплаты ----------
def _bonus_back(ctx: Ctx, b) -> RedirectResponse:
    u = ctx.db.get(User, b.user_id)
    return _to(f"/settings/payroll?role={u.role.code}#u-{u.id}")


@router.post("/settings/payroll/{user_id}/bonuses")
def bonus_add(user_id: str, ctx: Ctx = Depends(get_ctx), source: str = Form(...), calc: str = Form("profit"),
              rate: str = Form("0"), scope: str = Form("all"), filter_section: str = Form(""),
              filter_category: str = Form(""), filter_group_id: str = Form(""), filter_catalog_id: str = Form(""),
              filter_source: str = Form(""), valid_from: str = Form(""), valid_to: str = Form(""), note: str = Form(""),
              senior: str = Form("")):
    """Добавить доплату. Только админ. Задним числом не начисляем: «с какого числа» не раньше сегодня."""
    from ..models import PayBonus
    from ..services import pay_bonus as bsvc
    _admin_only(ctx)
    u = ctx.db.get(User, _uuid(user_id))
    if not u or u.branch_id != ctx.branch.id or source not in bsvc.SOURCES or calc not in bsvc.CALCS \
            or scope not in bsvc.SCOPES:
        raise Forbidden()
    fixed = source == bsvc.FIXED   # 06.12.2026: твёрдая сумма в неделю / в месяц (надбавка старшего)
    if fixed:
        calc, scope = (calc if calc in bsvc.FIXED_CALCS else "week"), "all"
    elif calc in bsvc.FIXED_CALCS:
        flash(ctx.request, "«₴ в неделю / в месяц» — только для «твёрдой суммы»", "error")
        return _to(f"/settings/payroll?role={u.role.code}#u-{u.id}")
    r = max(_dec(rate), Decimal(0))
    if calc in ("profit", "sum"):
        r = min(r, Decimal(100))
    if r <= 0:
        flash(ctx.request, "Впишите процент или сумму доплаты", "error")
        return _to(f"/settings/payroll?role={u.role.code}#u-{u.id}")
    today = date.today()
    try:
        d1 = max(date.fromisoformat(valid_from), today) if valid_from else today
    except ValueError:
        d1 = today
    try:
        d2 = date.fromisoformat(valid_to) if valid_to else None
    except ValueError:
        d2 = None
    if d2 and d2 < d1:
        d2 = None
    part = source in bsvc.PART_LIKE
    g = ctx.db.get(PartGroup, _uuid(filter_group_id)) if (part and filter_group_id) else None
    c = ctx.db.get(PartCatalog, _uuid(filter_catalog_id)) if (part and filter_catalog_id) else None
    b = PayBonus(user_id=u.id, source=source, calc=calc, rate=r, scope=scope,
                 filter_section=filter_section if (part and filter_section in bsvc.SECTIONS) else "",
                 filter_category=filter_category.strip()[:60] if part else "",
                 filter_group_id=g.id if g and g.branch_id == ctx.branch.id else None,
                 filter_catalog_id=c.id if c and c.branch_id == ctx.branch.id else None,
                 filter_source=filter_source if (source == "parts_new" and filter_source in bsvc.PART_SOURCES) else "",
                 valid_from=d1, valid_to=d2, active=True, note=note.strip()[:200],
                 senior=bool(fixed and senior and u.senior))
    ctx.db.add(b)
    ctx.db.commit()
    flash(ctx.request, f"{u.short_name}: доплата добавлена — {bsvc.describe(b, {g.id: g.name} if g else {}, {c.id: c.name} if c else {})}")
    return _bonus_back(ctx, b)


@router.post("/settings/payroll/bonuses/{bonus_id}")
def bonus_edit(bonus_id: str, ctx: Ctx = Depends(get_ctx), rate: str = Form(...)):
    """Исправить ставку доплаты. Уже начисленное, но не выданное — пересчитывается (как у строк схемы)."""
    from ..models import PayBonus, PayrollPayout
    from ..services import payweek as wsvc
    from ..web import num
    _admin_only(ctx)
    b = ctx.db.get(PayBonus, _uuid(bonus_id))
    if not b or b.branch_id != ctx.branch.id:
        raise Forbidden()
    r = max(_dec(rate), Decimal(0))
    if b.calc in ("profit", "sum"):
        r = min(r, Decimal(100))
    old, b.rate = b.rate, r
    fixed = 0
    if old != r:
        for a in ctx.db.scalars(select(PayrollAccrual).where(PayrollAccrual.pay_bonus_id == b.id,
                                                             PayrollAccrual.status == "accrued")):
            wk = wsvc.get_week(ctx.db, ctx.branch.id, wsvc.monday(a.on_date))
            if wk and ctx.db.scalar(select(PayrollPayout.id).where(PayrollPayout.week_id == wk.id,
                                                                   PayrollPayout.user_id == a.user_id)):
                continue
            if b.calc in ("week", "month"):   # твёрдая сумма: начисленная часть недели — в той же доле
                new = msvc.money(Decimal(a.amount) * r / old) if old else a.amount
            else:
                new = msvc.money(a.base_amount * r) if b.calc == "unit" else msvc.money(a.base_amount * r / 100)
            if new != a.amount:
                a.amount, a.rate = new, r
                a.note = f"{a.note} · ставка исправлена: было {num(old)}"[:300]
                fixed += 1
    ctx.db.commit()
    flash(ctx.request, f"Доплата: было {num(old)}, стало {num(r)}" + (f". Пересчитано начислений: {fixed}" if fixed else ""))
    return _bonus_back(ctx, b)


@router.post("/settings/payroll/bonuses/{bonus_id}/toggle")
def bonus_toggle(bonus_id: str, ctx: Ctx = Depends(get_ctx)):
    """Выключить / включить доплату. Уже начисленное остаётся."""
    from ..models import PayBonus
    _admin_only(ctx)
    b = ctx.db.get(PayBonus, _uuid(bonus_id))
    if not b or b.branch_id != ctx.branch.id:
        raise Forbidden()
    b.active = not b.active
    if b.active and b.valid_from < date.today():
        b.valid_from = date.today()   # включили снова — действует с сегодня (задним числом не начисляем)
    ctx.db.commit()
    flash(ctx.request, "Доплата включена" if b.active else "Доплата выключена — уже начисленное остаётся")
    return _bonus_back(ctx, b)


@router.post("/settings/payroll/bonuses/{bonus_id}/delete")
def bonus_delete(bonus_id: str, ctx: Ctx = Depends(get_ctx)):
    """Удалить доплату совсем — только если по ней ничего не начисляли (иначе — «Выключить»)."""
    from ..models import PayBonus
    _admin_only(ctx)
    b = ctx.db.get(PayBonus, _uuid(bonus_id))
    if not b or b.branch_id != ctx.branch.id:
        raise Forbidden()
    if ctx.db.scalar(select(PayrollAccrual.id).where(PayrollAccrual.pay_bonus_id == b.id).limit(1)):
        flash(ctx.request, "По доплате уже начисляли — её можно только выключить", "error")
        return _bonus_back(ctx, b)
    back = _bonus_back(ctx, b)
    ctx.db.delete(b)
    ctx.db.commit()
    flash(ctx.request, "Доплата удалена")
    return back


@router.post("/settings/payroll/groups")
def group_add(ctx: Ctx = Depends(get_ctx), name: str = Form(...)):
    _admin_only(ctx)
    if name.strip():
        ctx.db.add(PartGroup(name=name.strip()[:120]))
        ctx.db.commit()
    return _to("/settings/payroll#groups")


@router.post("/settings/payroll/groups/{group_id}/items")
def group_item(group_id: str, ctx: Ctx = Depends(get_ctx), catalog_id: str = Form(...), remove: str = Form("")):
    _admin_only(ctx)
    g = ctx.db.get(PartGroup, _uuid(group_id))
    c = ctx.db.get(PartCatalog, _uuid(catalog_id))
    if not g or not c or g.branch_id != ctx.branch.id:
        raise Forbidden()
    row = ctx.db.scalar(select(PartGroupItem).where(PartGroupItem.group_id == g.id, PartGroupItem.catalog_id == c.id))
    if remove and row:
        ctx.db.delete(row)
    elif not remove and not row:
        ctx.db.add(PartGroupItem(group_id=g.id, catalog_id=c.id))
    ctx.db.commit()
    return _to("/settings/payroll#groups")


@router.post("/settings/payroll/salary")
async def salary_accrue(ctx: Ctx = Depends(get_ctx)):
    """Оклад за период: по каждому сотруднику — сколько дней отработал (для дневной ставки) и/или месяц."""
    _admin_only(ctx)
    form = await ctx.request.form()
    note = str(form.get("note", "")).strip() or f"Оклад за {date.today():%m.%Y}"
    total = Decimal(0)
    for u in ctx.db.scalars(select(User).where(User.branch_id == ctx.branch.id, User.active.is_(True))):
        days = int(_dec(form.get(f"days_{u.id}", "0")))
        months = 1 if form.get(f"month_{u.id}") else 0
        total += psvc.accrue_salary(ctx.db, u, max(days, 0), months, note)
    ctx.db.commit()
    flash(ctx.request, f"Оклад начислен: {msvc.money(total)} ₴")
    role = str(form.get("role", ""))
    return _to("/settings/payroll" + (f"?role={role}" if role.isidentifier() else ""))
