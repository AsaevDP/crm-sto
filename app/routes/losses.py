"""«Списания и недостачи» (28.11.2026, брат): кладовщики просят, директор / зам / админ решают (services/losses.py).
Плитки — меню: Ждут решения / Утверждено / Отказано / Все. Кладовщик видит только свои просьбы, без кнопок решения."""
import uuid
from decimal import Decimal, InvalidOperation

from fastapi import APIRouter, Depends, Form
from fastapi.responses import RedirectResponse
from sqlalchemy import select

from ..models import PartCatalog, StockItem, StockLoss, User
from ..services import losses as svc
from ..web import Ctx, Forbidden, flash, get_ctx

router = APIRouter()
VIEWS = ("wait", "done", "no", "all")
SEE = ("stock.loss", "stock.manage", "razbor.manage", "razbor.stock")


def _uuid(v):
    try:
        return uuid.UUID(str(v))
    except (ValueError, TypeError):
        raise Forbidden()


def _back(back: str, default: str):
    return RedirectResponse(back if back.startswith("/") and not back.startswith("//") else default, status_code=303)


def _loss(ctx: Ctx, lid: str) -> StockLoss:
    x = ctx.db.get(StockLoss, _uuid(lid))
    if not x or x.branch_id != ctx.branch.id:
        raise Forbidden()
    return x


@router.get("/stock/losses")
def losses_page(ctx: Ctx = Depends(get_ctx), v: str = ""):
    ctx.need(*SEE)
    db = ctx.db
    boss = ctx.can("stock.loss")
    mine = None if boss else ctx.user.id
    c = svc.counts(db, ctx.branch.id, mine)
    if v not in VIEWS:
        v = "wait" if c["wait"] or boss else ("no" if c["unseen"] else "all")
    rows = svc.rows(db, ctx.branch.id, v, mine)
    items = {i.id: i for i in db.scalars(select(StockItem).where(StockItem.id.in_([r.stock_item_id for r in rows])))} if rows else {}
    cats = {p.id: p for p in db.scalars(select(PartCatalog).where(PartCatalog.id.in_([i.catalog_id for i in items.values()])))} if items else {}
    people = {u.id: u for u in db.scalars(select(User).where(User.branch_id == ctx.branch.id))}
    staff = sorted([u for u in people.values() if u.active and u.role and u.role.code != "admin"], key=lambda u: u.full_name)
    tiles = [
        {"t": "Ждут решения", "n": c["wait"], "s": "утвердить или отказать" if boss else "ждут директора",
         "c": "red" if boss else "purple", "href": "/stock/losses?v=wait", "on": v == "wait"},
        {"t": "Утверждено", "n": c["done"], "s": "списано со склада", "c": "green", "href": "/stock/losses?v=done", "on": v == "done"},
        {"t": "Отказано", "n": c["no"], "s": (f"новых: {c['unseen']}" if c["unseen"] and not boss else "деталь снова свободна"),
         "c": "red" if (c["unseen"] and not boss) else "orange", "href": "/stock/losses?v=no", "on": v == "no"},
        {"t": "Все", "n": c["all"], "s": "вся история", "c": "gray", "href": "/stock/losses?v=all", "on": v == "all"},
    ]
    return ctx.render("stock/losses.html", title="Списания и недостачи", rows=rows, items=items, cats=cats, people=people,
                      staff=staff, tiles=tiles, v=v, boss=boss, KINDS=svc.KINDS, STATUS=svc.STATUS,
                      item_url=lambda i: (f"/razbor/parts/{i.id}" if cats.get(i.catalog_id) and cats[i.catalog_id].kind == "used"
                                          else f"/stock/items/{i.id}"))


@router.post("/stock/losses/{lid}/decide")
def loss_decide(lid: str, ctx: Ctx = Depends(get_ctx), action: str = Form(...), answer: str = Form(""),
                charge_user: str = Form(""), charge: str = Form(""), back: str = Form("/stock/losses?v=wait")):
    ctx.need("stock.loss")
    x = _loss(ctx, lid)
    if action == "no":
        err = svc.decline(ctx.db, x, ctx.user, answer)
    else:
        who = None
        if action == "charge":
            who = ctx.db.get(User, _uuid(charge_user)) if charge_user else None
            if who is not None and who.branch_id != ctx.branch.id:
                raise Forbidden()
            try:
                amt = Decimal((charge or "0").replace(",", ".").replace(" ", ""))
            except InvalidOperation:
                amt = Decimal(0)
            if who is None:
                err = "Выберите, с кого удержать"
            else:
                err = svc.approve(ctx.db, x, ctx.user, who, amt)
        else:
            err = svc.approve(ctx.db, x, ctx.user)
    if err:
        flash(ctx.request, err, "error")
        ctx.db.rollback()
    else:
        ctx.db.commit()
        flash(ctx.request, {"no": "Отказано — кладовщику отправлен ответ", "charge": "Утверждено, удержание — в зарплате"}
              .get(action, "Утверждено — списано со склада"))
    return _back(back, "/stock/losses?v=wait")


@router.post("/stock/losses/{lid}/seen")
def loss_seen(lid: str, ctx: Ctx = Depends(get_ctx), back: str = Form("/stock/losses?v=no")):
    """Кладовщик прочитал отказ — красный кружок гаснет."""
    ctx.need(*SEE)
    x = _loss(ctx, lid)
    if x.created_by == ctx.user.id and x.status == "declined":
        svc.mark_seen(ctx.db, x)
        ctx.db.commit()
    return _back(back, "/stock/losses?v=no")
