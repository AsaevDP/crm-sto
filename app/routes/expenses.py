"""«Расходы СТО» (03.12.2026, брат): аренда, коммуналка, налоги… — «＋ Добавить расход», «Убрать» (с причиной),
«Повторить». Плитки — меню: Все / по категориям / Убранные. Записывают и убирают: директор, зам, бухгалтер, админ."""
import uuid
from datetime import date

from fastapi import APIRouter, Depends, Request
from fastapi.responses import FileResponse, RedirectResponse
from sqlalchemy import select

from ..models import Expense, User
from ..services import expenses as svc
from ..services import periods
from ..web import Ctx, Forbidden, flash, get_ctx

router = APIRouter()
PERM = "expenses.manage"


def _uuid(v):
    try:
        return uuid.UUID(str(v))
    except (ValueError, TypeError):
        raise Forbidden()


def _back(back: str) -> RedirectResponse:
    ok = back.startswith("/expenses") and not back.startswith("//")
    return RedirectResponse(back if ok else "/expenses", status_code=303)


def _exp(ctx: Ctx, eid: str) -> Expense:
    e = ctx.db.get(Expense, _uuid(eid))
    if not e or e.branch_id != ctx.branch.id:
        raise Forbidden()
    return e


@router.get("/expenses")
def expenses_page(ctx: Ctx = Depends(get_ctx), p: str = "", d: str = "", f: str = "", t: str = "", c: str = "",
                  v: str = "", new: str = ""):
    ctx.need(PERM)
    db = ctx.db
    per = periods.parse(p, d, f, t, default="month", allowed=("day", "week", "month", "quarter", "year", "custom"))
    keep = {"c": c if c in svc.CATEGORIES else "", "v": v if v == "removed" else ""}
    all_rows = svc.rows(db, ctx.branch.id, per.d1, per.d2)
    removed = svc.rows(db, ctx.branch.id, per.d1, per.d2, removed=True)
    cats = svc.by_category(all_rows)
    total = sum((e.amount for e in all_rows), svc.D0)
    by_dir = {k: sum((e.amount for e in all_rows if e.direction == k), svc.D0) for k in svc.DIRECTIONS}
    qs = per.qs
    tiles = [{"t": "Все расходы", "n": f"{total:,.0f} ₴".replace(",", " "), "zero": not total, "c": "blue",
              "s": f"СТО {by_dir['sto']:,.0f} · разбор {by_dir['razbor']:,.0f}".replace(",", " "),
              "href": f"/expenses?{qs}", "on": not keep["c"] and not keep["v"]}]
    for g in cats:
        tiles.append({"t": g["t"], "n": f"{g['sum']:,.0f} ₴".replace(",", " "), "c": "orange", "s": f"записей: {g['n']}",
                      "href": f"/expenses?{qs}&c={g['k']}", "on": keep["c"] == g["k"]})
    tiles.append({"t": "Убранные", "n": len(removed), "c": "gray", "s": "не идут в прибыль и кассу",
                  "href": f"/expenses?{qs}&v=removed", "on": keep["v"] == "removed"})
    if keep["v"]:
        show = removed
    elif keep["c"]:
        show = [e for e in all_rows if e.category == keep["c"]]
    else:
        show = all_rows
    people = {u.id: u for u in db.scalars(select(User).where(User.branch_id == ctx.branch.id))}
    locked = {e.id for e in show if e.from_desk and svc.in_handed_shift(db, e)}
    back = f"/expenses?{qs}" + (f"&c={keep['c']}" if keep["c"] else "") + ("&v=removed" if keep["v"] else "")
    return ctx.render("expenses/index.html", title="Расходы СТО", per=per, bar=periods.Bar(per, "/expenses", keep),
                      tiles=tiles, rows=show, total=total, people=people, locked=locked, keep=keep, back=back,
                      today=date.today(), open_new=bool(new), shown_sum=sum((e.amount for e in show), svc.D0),
                      CATS=svc.CATEGORIES, METHODS=svc.METHODS, DIRS=svc.DIRECTIONS, DESKS=svc.DESKS,
                      can_desk={k: ctx.can(p_) for k, p_ in (("sto", "cash.sto"), ("razbor", "cash.razbor"))},
                      is_admin=ctx.user.role.code == "admin")


@router.post("/expenses")
async def expense_add(request: Request, ctx: Ctx = Depends(get_ctx)):
    ctx.need(PERM)
    form = await request.form()
    try:
        day = date.fromisoformat(str(form.get("spent_on") or date.today().isoformat()))
    except ValueError:
        day = date.today()
    photo = ""
    up = form.get("photo")
    if up is not None and hasattr(up, "read"):
        data = await up.read()
        if data:
            photo = svc.save_photo(data)
            if not photo:
                flash(ctx.request, "Фото чека не подошло (нужна картинка до 8 МБ) — расход не записан", "error")
                return _back(str(form.get("back") or "/expenses") + "&new=1")
    err, e = svc.add(ctx.db, spent_on=day, amount=form.get("amount"), category=str(form.get("category") or "other"),
                     title=str(form.get("title") or ""), direction=str(form.get("direction") or "sto"),
                     method=str(form.get("method") or "cash"), from_desk=str(form.get("from_desk") or ""),
                     note=str(form.get("note") or ""), photo=photo)
    back = str(form.get("back") or "/expenses")
    if err:
        ctx.db.rollback()
        flash(ctx.request, err, "error")
        return _back(back + ("&" if "?" in back else "?") + "new=1")
    ctx.db.commit()
    flash(ctx.request, f"Расход записан: {svc.CATEGORIES[e.category].split(' (')[0]} · {e.amount:,.2f} ₴".replace(",", " ")
          + (f" · {svc.DESKS[e.from_desk]}" if e.from_desk else ""))
    return _back(back)


@router.post("/expenses/{eid}/remove")
async def expense_remove(eid: str, request: Request, ctx: Ctx = Depends(get_ctx)):
    ctx.need(PERM)
    form = await request.form()
    e = _exp(ctx, eid)
    err = svc.remove(ctx.db, e, ctx.user, str(form.get("reason") or ""))
    if err:
        ctx.db.rollback()
        flash(ctx.request, err, "error")
    else:
        ctx.db.commit()
        flash(ctx.request, "Расход убран — в прибыль и кассу больше не идёт (виден в «Убранных»)")
    return _back(str(form.get("back") or "/expenses"))


@router.post("/expenses/{eid}/restore")
async def expense_restore(eid: str, request: Request, ctx: Ctx = Depends(get_ctx)):
    ctx.need(PERM)
    form = await request.form()
    err = svc.restore(ctx.db, _exp(ctx, eid))
    if err:
        flash(ctx.request, err, "error")
    else:
        ctx.db.commit()
        flash(ctx.request, "Расход возвращён")
    return _back(str(form.get("back") or "/expenses"))


@router.post("/expenses/{eid}/repeat")
async def expense_repeat(eid: str, request: Request, ctx: Ctx = Depends(get_ctx)):
    ctx.need(PERM)
    form = await request.form()
    err, e = svc.repeat(ctx.db, _exp(ctx, eid))
    if err:
        ctx.db.rollback()
        flash(ctx.request, err, "error")
    else:
        ctx.db.commit()
        flash(ctx.request, f"Повторено сегодняшним числом: {e.amount:,.2f} ₴".replace(",", " "))
    return _back(str(form.get("back") or "/expenses"))


@router.get("/expenses/files/{name}")
def expense_file(name: str, ctx: Ctx = Depends(get_ctx)):
    ctx.need(PERM)
    path = (svc.PHOTO_DIR / name).resolve()
    if svc.PHOTO_DIR.resolve() not in path.parents or not path.exists():
        raise Forbidden()
    return FileResponse(path, headers={"Cache-Control": "private, max-age=86400"})
