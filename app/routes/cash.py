"""«Касса» (28.11.2026, брат): две кассы (СТО и разбор), сдача кассы, приём, недостача (services/cashbox.py).
Плитки — меню: Касса СТО · Касса разбора · Принять кассу · Недостача · История."""
import uuid

from fastapi import APIRouter, Depends, Form
from fastapi.responses import RedirectResponse
from sqlalchemy import select

from ..models import CashHandover, User
from ..models.money import PAY_METHODS
from ..services import cashbox as svc
from ..services import expenses as esvc
from ..web import Ctx, Forbidden, flash, get_ctx

router = APIRouter()
SEE = ("cash.sto", "cash.razbor", "cash.accept", "cash.decide")


def _uuid(v):
    try:
        return uuid.UUID(str(v))
    except (ValueError, TypeError):
        raise Forbidden()


def _back(back: str, default: str):
    return RedirectResponse(back if back.startswith("/") and not back.startswith("//") else default, status_code=303)


def _h(ctx: Ctx, hid: str) -> CashHandover:
    h = ctx.db.get(CashHandover, _uuid(hid))
    if not h or h.branch_id != ctx.branch.id:
        raise Forbidden()
    return h


def _desks(ctx: Ctx) -> list[str]:
    """Какие кассы видит: свою (кассир) или обе (принимает / решает)."""
    if ctx.can("cash.accept", "cash.decide"):
        return list(svc.DESKS)
    return [d for d in svc.DESKS if ctx.can(svc.DESK_PERM[d])]


@router.get("/cash")
def cash_page(ctx: Ctx = Depends(get_ctx), v: str = ""):
    ctx.need(*SEE)
    db, bid = ctx.db, ctx.branch.id
    desks = _desks(ctx)
    cur = {d: svc.current(db, bid, d) for d in desks}
    db.commit()   # первая смена — запомнили начало
    c = svc.counts(db, bid)
    views = desks + ["accept", "short", "history"]
    if v not in views:
        v = next((d for d in desks if ctx.can(svc.DESK_PERM[d]) and svc.overdue(db, bid, d, cur[d])), "")
        v = v or ("accept" if c["accept"] and ctx.can("cash.accept") else "short" if c["short"] and ctx.can("cash.decide")
                  else (desks[0] if desks else "history"))
    tiles = []
    for d in desks:
        od = ctx.can(svc.DESK_PERM[d]) and svc.overdue(db, bid, d, cur[d])
        tiles.append({"t": svc.DESKS[d], "n": f"{cur[d]['sums']['total']:,.0f} ₴".replace(",", " "),
                      "s": ("сдайте кассу" if od else f"наличных должно быть {cur[d]['exp_cash']:,.0f} ₴".replace(",", " ")),
                      "c": "red" if od else ("teal" if d == "sto" else "purple"), "href": f"/cash?v={d}", "on": v == d,
                      "zero": False})
    tiles.append({"t": "Принять кассу", "n": c["accept"], "s": "сдали — ждут приёма",
                  "c": "red" if c["accept"] and ctx.can("cash.accept") else "orange", "href": "/cash?v=accept", "on": v == "accept"})
    tiles.append({"t": "Недостача", "n": c["short"], "s": "списать или удержать",
                  "c": "red" if c["short"] and ctx.can("cash.decide") else "orange", "href": "/cash?v=short", "on": v == "short"})
    tiles.append({"t": "История", "n": "", "s": "кто сдал, кто принял", "c": "gray", "href": "/cash?v=history",
                  "on": v == "history", "zero": False})
    hs = []
    if v in ("accept", "short", "history"):
        hs = svc.handovers(db, bid, v)
        if not ctx.can("cash.accept", "cash.decide"):
            hs = [h for h in hs if h.desk in desks]
    people = {u.id: u for u in db.scalars(select(User).where(User.branch_id == bid))}
    return ctx.render("money/cash.html", title="Касса", v=v, tiles=tiles, cur=cur.get(v), hs=hs, people=people,
                      DESKS=svc.DESKS, PAY_METHODS=PAY_METHODS, EXP_CATS=esvc.CATEGORIES,
                      can_hand=(v in svc.DESKS and ctx.can(svc.DESK_PERM.get(v, "-"))),
                      od=(v in svc.DESKS and svc.overdue(db, bid, v, cur[v])) if v in cur else False)


@router.post("/cash/{desk}/hand")
def cash_hand(desk: str, ctx: Ctx = Depends(get_ctx), fact_cash: str = Form(""), fact_terminal: str = Form("0"),
              float_left: str = Form("0"), reason: str = Form("")):
    if desk not in svc.DESKS:
        raise Forbidden()
    ctx.need(svc.DESK_PERM[desk])
    err, h = svc.hand_over(ctx.db, ctx.branch.id, desk, ctx.user, fact_cash, fact_terminal, float_left, reason)
    if err:
        ctx.db.rollback()
        flash(ctx.request, err, "error")
        return _back(f"/cash?v={desk}", "/cash")
    ctx.db.commit()
    flash(ctx.request, "Касса сдана — ждёт приёма бухгалтером, директором или замом")
    return _back(f"/cash?v=history#h-{h.id}", "/cash")


@router.post("/cash/handovers/{hid}/accept")
def cash_accept(hid: str, ctx: Ctx = Depends(get_ctx), back: str = Form("/cash?v=accept")):
    ctx.need("cash.accept")
    err = svc.accept(ctx.db, _h(ctx, hid), ctx.user)
    if err:
        flash(ctx.request, err, "error")
    else:
        ctx.db.commit()
        flash(ctx.request, "Касса принята")
    return _back(back, "/cash?v=accept")


@router.post("/cash/handovers/{hid}/short")
def cash_short(hid: str, ctx: Ctx = Depends(get_ctx), action: str = Form(...), back: str = Form("/cash?v=short")):
    ctx.need("cash.decide")
    err = svc.decide_short(ctx.db, _h(ctx, hid), ctx.user, action == "charge")
    if err:
        flash(ctx.request, err, "error")
    else:
        ctx.db.commit()
        flash(ctx.request, "Удержано из зарплаты кассира" if action == "charge" else "Недостача списана")
    return _back(back, "/cash?v=short")
