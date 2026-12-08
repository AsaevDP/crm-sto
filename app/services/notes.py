"""Уведомления на странице «Сообщения» (20.11.2026, брат): группы для плиток-фильтров и «✓ сделано».

Уведомление о деле (подбор готов, пришли запчасти, просят химию, вам передали наряд…) после того, как дело сделано,
помечается «✓ сделано» и в красную цифру «Сообщений» больше не идёт — даже если его не открывали.
Сообщения «для сведения» (ответ менеджера, переписка, отказ) — просто прочитано / не прочитано.
"""
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import IssueRequest, Notification, OrderMessage, WoPart, WorkOrder

# Плитки-фильтры: ключ → (подпись, виды уведомлений)
GROUPS = {
    "parts": ("Запчасти", {"parts_in", "parts_ready", "picked", "to_order", "new_problem", "diag_to_mgr", "order_cancel", "refused", "refused_done",
                           "refused_info", "urgent_in", "urgent_ask", "works_todo", "works_sent", "works_no_parts"}),
    "stock": ("Склад и выдача", {"prepare", "held_info", "issue_ready", "issued", "part_go", "part_ask", "part_ask_info", "part_ok", "part_no",
                                 "tool_ready", "tool_issued", "chem_ask", "chem_ready", "chem_ok", "chem_no", "site_post"}),
    "msg": ("Переписка", {"msg"}),
    "people": ("Передачи и доступы", {"handover", "access_req", "access_ok", "access_no", "client_req", "client_ok",
                                      "client_no", "reopen_req", "reopen_no", "self_decided", "payroll_req", "payroll_ok",
                                      "payroll_no", "wash_queue", "wash_queue_ok", "wash_queue_no", "to_wash", "wash_go",
                                      "arrived", "wash_place", "wash_jump", "wash_placed"}),
}
CLOSED = ("closed", "cancel", "cancelled")


def group_of(kind: str) -> str:
    return next((k for k, (_, kinds) in GROUPS.items() if kind in kinds), "other")


def _count(db, q) -> int:
    return db.scalar(select(func.count()).select_from(q.subquery())) or 0


def link_for(ctx, n: Notification) -> str:
    """06.12.2026 (брат): ссылка уведомления — только туда, что этот человек может открыть.
    «Запросы на выдачу» (экран менеджера) мастеру → «Мои запросы»; очередь мойки не мойщику → наряд;
    наряд, который ему уже не виден (передали другому мастеру), — без ссылки ("")."""
    url = n.url or ""
    if url.startswith("/ready") and not ctx.can("stock.pickup", "stock.issue"):
        url = "/my-requests" if ctx.can("stock.request_issue", "chem.ask") else ""
    if url.startswith("/wash/queue") and not ctx.can("chem.ask"):
        from ..routes.wash import queue_ok
        if not queue_ok(ctx):
            url = ""
    if url.startswith("/clients/") and len(url) >= 45:   # карточка клиента: доступ к нему мог закончиться
        import uuid as _uuid
        from ..models import Client
        from . import clients_card as ccsvc
        from . import orders as osvc
        try:
            c = ctx.db.get(Client, _uuid.UUID(url[9:45]))
        except ValueError:
            c = None
        c = ccsvc.alive(ctx.db, c) if c is not None and c.merged_into else c
        if c is None or not ctx.can("clients.view") or not osvc.can_see_client(ctx, c.id):
            return ""
    if not url and n.work_order_id:
        url = f"/orders/{n.work_order_id}"
    if url.startswith("/orders/") and n.work_order_id:
        from . import orders as osvc
        wo = ctx.db.get(WorkOrder, n.work_order_id)
        if not wo or not osvc.can_view(ctx, wo):
            return ""
    return url


def is_done(db: Session, n: Notification, user) -> bool:
    """Дело, о котором уведомление, уже сделано (или наряд закрыт). Сообщения «для сведения» — False."""
    k, wid, bid = n.kind, n.work_order_id, n.branch_id
    wo = db.get(WorkOrder, wid) if wid else None
    if wo is not None and wo.status in CLOSED and k not in ("reopen_req",):
        return True
    if k in ("parts_in", "parts_ready", "urgent_in"):   # пришло — пока всё не выдано мастеру
        return wo is not None and not _count(db, select(WoPart.id).where(WoPart.work_order_id == wid,
                                                                         WoPart.status == "reserved"))
    if k == "picked":   # подбор готов — менеджеру согласовать
        return wo is not None and wo.status != "approve"
    if k == "chem_ok":   # 23.11.2026: химия выдана — пока не нажал «Получил»
        from . import chem as _chem
        return not _chem.unreceived_for(db, bid, user.id)
    if k == "diag_to_mgr":   # 23.11.2026: мастер закончил — менеджеру вписать проблемы и «На согласование»
        return wo is not None and wo.status != "diag"
    if k == "new_problem":   # 23.11.2026: новая проблема — пока наряд на согласовании (запчастисту — пока не подобрал)
        return wo is not None and (wo.status != "approve" or (user.id == wo.partsman_id and wo.picked_at is not None)
                                   or (user.id == wo.manager_id and wo.works_sent_at is not None))
    if k == "works_todo":   # 23.11.2026: менеджеру — вписать работы и «Работы записаны»
        return wo is not None and (wo.status != "approve" or wo.works_sent_at is not None)
    if k == "works_sent":   # запчастисту — подобрать (пока не нажал «Подбор завершён»)
        # 08.12.2026: менеджер отметил «запчасти не нужны» — подбирать больше нечего
        return wo is not None and (wo.status != "approve" or wo.picked_at is not None or bool(wo.works_no_parts))
    if k in ("prepare", "held_info"):   # кладовщику: подготовить к выдаче / отложено под наряд
        from . import keeper_watch as kw
        zones = kw.zones_for(db, user)
        rows = kw.prepare(db, bid, zones) if k == "prepare" else kw.held(db, bid, zones)
        return wid not in rows
    if k == "to_order":   # запчастисту: заказать (черновик закупки по наряду)
        from ..models import Purchase
        return wo is not None and not _count(db, select(Purchase.id).where(Purchase.work_order_id == wid,
                                                                           Purchase.status == "draft"))
    if k == "refused":   # отказ от заказанного — запчастист решает
        from ..models import PartLeftover
        return not _count(db, select(PartLeftover.id).where(PartLeftover.work_order_id == wid,
                                                            PartLeftover.status.in_(("decide", "stock"))))
    if k == "issue_ready":   # кладовщик подготовил — забрать
        return not _count(db, select(IssueRequest.id).where(IssueRequest.work_order_id == wid,
                                                            IssueRequest.status == "ready"))
    if k == "part_go":   # кладовщику: выдать
        return not _count(db, select(IssueRequest.id).where(IssueRequest.work_order_id == wid,
                                                            IssueRequest.status.in_(("new", "ready"))))
    if k in ("part_ask", "part_ask_info"):   # мастер просит со склада — пока менеджер не решил
        return not _count(db, select(OrderMessage.id).where(OrderMessage.work_order_id == wid, OrderMessage.kind == "part",
                                                            OrderMessage.status == "pending"))
    if k == "issued":   # выдано — мастеру подтвердить «Получил»
        from . import receipt
        return not any(w.id == wid for _, w in receipt.for_master(db, bid, user.id))
    if k == "tool_ready":
        from ..models import ToolRequest
        return not _count(db, select(ToolRequest.id).where(ToolRequest.user_id == user.id, ToolRequest.status == "ready"))
    if k == "tool_issued":
        from . import receipt
        return not receipt.tools_for_master(db, bid, user.id)
    if k == "chem_ask":   # кладовщику: просят химию
        from ..models import ChemRequest
        return not _count(db, select(ChemRequest.id).where(ChemRequest.branch_id == bid, ChemRequest.status == "new"))
    if k == "chem_ready":
        from ..models import ChemRequest
        return not _count(db, select(ChemRequest.id).where(ChemRequest.created_by == user.id, ChemRequest.status == "ready"))
    if k == "handover":
        from .handover import pending_orders
        return wid not in set(pending_orders(db, bid, user.id))
    if k == "access_req":
        from ..models import OrderAccess
        return not _count(db, select(OrderAccess.id).where(OrderAccess.branch_id == bid, OrderAccess.status == "pending"))
    if k == "client_req":
        from ..models import ClientAccess
        return not _count(db, select(ClientAccess.id).where(ClientAccess.branch_id == bid, ClientAccess.status == "pending"))
    if k == "reopen_req":
        from ..models import OrderReopen
        return not _count(db, select(OrderReopen.id).where(OrderReopen.work_order_id == wid, OrderReopen.status == "pending"))
    if k == "arrived":   # 25.11.2026: клиент приехал по записи — пока ведущий менеджер не оформил приёмку
        return wo is None or not wo.intake_pending
    if k in ("to_wash", "wash_go"):   # 20.11.2026: машина с ремонта ждёт мойки — пока мойку не сделали
        from ..models import WoWork
        return wo is None or not _count(db, select(WoWork.id).where(WoWork.work_order_id == wid, WoWork.status != "done"))
    if k == "wash_place":   # 29.11.2026: машина готова к мойке — пока ведущий менеджер не поставил её в очередь
        return wo is None or wo.wash_pending_at is None
    if k == "wash_queue":
        from ..models import WashQueueRequest
        return not _count(db, select(WashQueueRequest.id).where(WashQueueRequest.work_order_id == wid,
                                                                WashQueueRequest.status == "new"))
    if k == "site_post":   # 26.11.2026: цену утвердили — пока есть что выложить на сайт
        from . import site as _site
        return not _site.to_post_total(db, bid)
    if k == "payroll_req":
        from ..models.payroll import PayrollAccess
        return not _count(db, select(PayrollAccess.id).where(PayrollAccess.branch_id == bid, PayrollAccess.status == "pending"))
    # 28.11.2026: касса сдана — пока кто-то не принял; недостача — пока не решили; просьба о списании — пока не решили
    if k == "cash_hand":
        from ..models import CashHandover
        return not _count(db, select(CashHandover.id).where(CashHandover.branch_id == bid, CashHandover.status == "handed"))
    if k == "cash_short":
        from ..models import CashHandover
        return not _count(db, select(CashHandover.id).where(CashHandover.branch_id == bid, CashHandover.short_state == "pending"))
    if k == "loss_ask":
        from ..models import StockLoss
        return not _count(db, select(StockLoss.id).where(StockLoss.branch_id == bid, StockLoss.status == "pending"))
    return False


def unread_open(db: Session, user, limit: int = 10) -> list[Notification]:
    """Непрочитанные, дело по которым ещё не сделано (для красной цифры «Сообщений» и окошек): сделанные
    не считаются и окошком не всплывают."""
    out = []
    for n in db.scalars(select(Notification).where(Notification.user_id == user.id, Notification.read_at.is_(None))
                        .order_by(Notification.created_at.desc()).limit(200)):
        if is_done(db, n, user):
            continue
        out.append(n)
        if len(out) >= limit:
            break
    return out
