"""Шаг 7: разбор — доноры, б/у детали, продажа (резерв → продано), экспорт для сайта."""
import uuid
from datetime import date
from decimal import Decimal, InvalidOperation

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import FileResponse, RedirectResponse, Response
from sqlalchemy import func, select

from ..models import Donor, DonorPhoto, Location, PartCatalog, StockItem, StockMovement, StockPhoto, UsedSale, User
from ..models.money import PAY_METHODS
from ..models.razbor import CONDITIONS, DELIVERY, DONOR_STATUS, SALE_STATUS
from ..models.stock import MOVEMENT_TYPES, RAZBOR_CATEGORIES
from ..services import orders as osvc
from ..services import razbor as svc
from ..services import stock as ssvc
from ..web import Ctx, Forbidden, flash, get_ctx
from .orders import _uuid

router = APIRouter()


def _dec(v, default="0") -> Decimal:
    try:
        return Decimal(str(v or default).replace(",", ".").replace(" ", ""))
    except InvalidOperation:
        return Decimal(default)


def _catsub(form) -> tuple[str | None, str | None]:
    """Поле «catsub» = «Категория||Подкатегория» (один выпадающий список с группами). Нет поля — (None, None)."""
    if "catsub" not in form:
        return (str(form.get("category")) if form.get("category") is not None else None,
                str(form.get("subcategory")) if form.get("subcategory") is not None else None)
    c, _, s = str(form.get("catsub") or "").partition("||")
    return c.strip()[:60], s.strip()[:60]


def _int(v):
    try:
        return int(str(v).replace(" ", "")) if str(v or "").strip() else None
    except ValueError:
        return None


def _to(url):
    return RedirectResponse(url, status_code=303)


def _locations(ctx: Ctx):
    return ctx.db.scalars(select(Location).where(Location.branch_id == ctx.branch.id).order_by(Location.rack, Location.shelf, Location.place)).all()


async def _photos(form, field="photos") -> list[str]:
    out = []
    for f in form.getlist(field):
        if hasattr(f, "read"):
            data = await f.read()
            if data and (p := svc.save_photo(data)):
                out.append(p)
    return out


def _item_rows(ctx: Ctx, items):
    db = ctx.db
    bal = ssvc.balances(db, ctx.branch.id, [i.id for i in items])
    states = svc.item_states(db, ctx.branch.id, items, bal)
    cats = {c.id: c for c in db.scalars(select(PartCatalog).where(PartCatalog.id.in_([i.catalog_id for i in items])))}
    donors = {d.id: d for d in db.scalars(select(Donor).where(Donor.branch_id == ctx.branch.id))}
    locs = {l.id: l for l in _locations(ctx)}
    first, nph = {}, {}
    for p in db.scalars(select(StockPhoto).where(StockPhoto.stock_item_id.in_([i.id for i in items])).order_by(StockPhoto.created_at)):
        first.setdefault(p.stock_item_id, p)
        nph[p.stock_item_id] = nph.get(p.stock_item_id, 0) + 1
    from ..services import site as site_svc   # 26.11.2026: чего не хватает для сайта (фото ≥ 2, описание)
    rows = []
    for i in items:
        rows.append({"i": i, "c": cats.get(i.catalog_id), "d": donors.get(i.donor_id), "b": bal[i.id], "state": states[i.id],
                     "loc": ssvc.location_label(locs.get(i.location_id)), "photo": first.get(i.id),
                     "n_photos": nph.get(i.id, 0), "missing": site_svc.post_missing(nph.get(i.id, 0), i.description)})
    return rows


RZ_FILTERS = {"": "Все", "stock": "В наличии", "reserved": "Резерв", "sent": "Отправлено", "sold": "Продано",
              "service": "В наряды СТО", "out": "Нет в наличии", "site": "Выложены на сайт", "nosite": "Выложить на сайт"}


# ======================= Склад разбора: марка → модель → категория =======================
@router.get("/razbor")
def razbor(ctx: Ctx = Depends(get_ctx), q: str = "", f: str = "", donor: str = "", cat: str = "", sub: str = "",
           make: str = "", model: str = "", v: str = "", empty: str = ""):
    ctx.need("razbor.view")
    # 19.11.2026 (брат): два вида — «Машины» и «Все детали» (дерево категорий слева, детали группами).
    # 28.11.2026 (брат): крупный переключатель убран — главное меню раздела = плитки состояний; по умолчанию детали,
    # «🚗 Машины» — серая кнопка в шапке (у кого есть доноры)
    if v not in ("cars", "parts"):
        v = "parts"
    if not ctx.can("razbor.manage", "razbor.sell", "reports.finance"):
        v = "parts"   # кто только смотрит (запчастист) — сразу детали
    db = ctx.db
    query = select(StockItem).join(PartCatalog, PartCatalog.id == StockItem.catalog_id).where(
        StockItem.branch_id == ctx.branch.id, PartCatalog.kind == "used")
    if donor:
        query = query.where(StockItem.donor_id == _uuid(donor))
    all_rows = _item_rows(ctx, db.scalars(query.order_by(StockItem.code.desc())).all())
    rows = all_rows
    if q.strip():
        ql = q.strip().lower()
        rows = [r for r in rows if ql in f"{r['i'].code} {r['c'].name} {r['c'].article} {r['i'].donor_make} {r['i'].donor_model} {r['i'].donor_vin}".lower()]
    # Плитки — по всем деталям; дальше фильтр по состоянию
    from ..models.razbor import ITEM_STATES
    tiles = {k: sum(1 for r in all_rows if r["state"] == k) for k in ITEM_STATES}
    tiles["stock_sum"] = sum((r["i"].sale_price * max(r["b"]["on_hand"], 0) for r in all_rows if r["state"] in ("stock", "reserved")), Decimal(0))
    tiles["site"] = sum(1 for r in all_rows if r["i"].publish_on_site and r["state"] == "stock")
    # 22.11.2026 (брат): «Нет на сайте» — утверждена, в наличии, а галочки «на сайт» нет (забыли, вернули, сняли)
    tiles["nosite"] = sum(1 for r in all_rows if not r["i"].publish_on_site and r["state"] == "stock")
    if f == "site":
        rows = [r for r in rows if r["i"].publish_on_site and r["state"] == "stock"]
    elif f == "nosite":
        rows = [r for r in rows if not r["i"].publish_on_site and r["state"] == "stock"]
    elif f == "out":
        rows = [r for r in rows if r["state"] in ("sold", "service", "writeoff", "out")]
    elif f in ITEM_STATES:
        rows = [r for r in rows if r["state"] == f]
    # Дерево: марка → модель (по тому, что сейчас в выборке состояния)
    mk_tree = {}
    for r in rows:
        mk = r["i"].donor_make or "Без марки"
        md = r["i"].donor_model or "—"
        mk_tree.setdefault(mk, {"n": 0, "models": {}})
        mk_tree[mk]["n"] += 1
        mk_tree[mk]["models"][md] = mk_tree[mk]["models"].get(md, 0) + 1
    if make:
        rows = [r for r in rows if (r["i"].donor_make or "Без марки") == make]
    if model:
        rows = [r for r in rows if (r["i"].donor_model or "—") == model]
    cat_counts, sub_counts = {}, {}
    for r in rows:
        c = r["c"].category or "Прочее"
        cat_counts[c] = cat_counts.get(c, 0) + 1
        if c == cat and r["c"].subcategory:
            sub_counts[r["c"].subcategory] = sub_counts.get(r["c"].subcategory, 0) + 1
    rows_mk = rows   # до выбора категории — для счётчиков дерева
    if cat:
        rows = [r for r in rows if (r["c"].category or "Прочее") == cat]
    if sub:
        rows = [r for r in rows if (r["c"].subcategory or "") == sub]
    donors = db.scalars(select(Donor).where(Donor.branch_id == ctx.branch.id).order_by(Donor.created_at.desc())).all()
    eco = {d.id: svc.economy(db, ctx.branch.id, d) for d in donors}
    # 11.11.2026: «Доноры и окупаемость» — плитками. Одинаковые машины (марка + модель + год) — одна плитка «×2»
    dphoto = {}
    for p in db.scalars(select(DonorPhoto).where(DonorPhoto.donor_id.in_([d.id for d in donors])).order_by(DonorPhoto.created_at)):
        dphoto.setdefault(p.donor_id, p)
    groups: dict = {}
    for d in donors:
        g = groups.setdefault((d.make.strip().lower(), d.model.strip().lower(), d.year or 0),
                              {"make": d.make, "model": d.model, "year": d.year, "items": []})
        g["items"].append(d)
    for g in groups.values():
        e = [eco[d.id] for d in g["items"]]
        g["earned"], g["invested"] = sum((x.earned for x in e), 0), sum((x.invested for x in e), 0)
        g["pct"] = int(g["earned"] / g["invested"] * 100) if g["invested"] else 0
        g["left"] = sum(x.parts_left for x in e)
        g["photo"] = next((dphoto[d.id] for d in g["items"] if d.id in dphoto), None)
    donor_groups = list(groups.values())   # порядок — как доноры: новые сверху
    n_sales = {s: db.scalar(select(func.count()).select_from(UsedSale).where(UsedSale.branch_id == ctx.branch.id,
                                                                             UsedSale.status == s)) or 0
               for s in ("reserved", "sent")}
    ref = svc.tree(db, ctx.branch.id)
    keep = {"v": v, "q": q, "f": f, "donor": donor, "make": make, "model": model, "cat": cat, "sub": sub, "empty": empty}

    def link(**kw):
        from urllib.parse import urlencode
        d = {**keep, **kw}
        return "/razbor?" + urlencode({k: val for k, val in d.items() if val})
    # 19.11.2026: карточка каждой машины — сколько деталей в каком состоянии
    by_donor: dict = {}
    for r in all_rows:
        if r["i"].donor_id:
            s = by_donor.setdefault(r["i"].donor_id, {})
            s[r["state"]] = s.get(r["state"], 0) + 1
    # «Все детали»: подкатегории каждой категории с количеством; детали — группами «категория → подкатегория»
    sub_all: dict = {}
    for r in rows_mk:
        c0 = r["c"].category or "Прочее"
        sub_all.setdefault(c0, {})
        s0 = r["c"].subcategory or ""
        sub_all[c0][s0] = sub_all[c0].get(s0, 0) + 1
    order = [c["c"].name for c in ref["cats"]]
    groups_map: dict = {}
    for r in rows:
        c0 = r["c"].category or "Прочее"
        groups_map.setdefault(c0, {}).setdefault(r["c"].subcategory or "", []).append(r)
    part_groups = [{"name": c0, "n": sum(len(x) for x in subs.values()),
                    "subs": sorted(subs.items(), key=lambda kv: (kv[0] == "", kv[0]))}
                   for c0, subs in sorted(groups_map.items(),
                                          key=lambda kv: (order.index(kv[0]) if kv[0] in order else 999, kv[0]))]
    makes_all = sorted({r["i"].donor_make for r in all_rows if r["i"].donor_make})
    models_all = sorted({r["i"].donor_model for r in all_rows if r["i"].donor_make == make and r["i"].donor_model}) if make else []
    return ctx.render("razbor/list.html", title="Разбор", rows=rows, q=q, f=f, donor=donor, donors=donors, eco=eco,
                      donor_groups=donor_groups, v=v, by_donor=by_donor, sub_all=sub_all, part_groups=part_groups,
                      show_empty=bool(empty), makes_all=makes_all, models_all=models_all, n_all=len(all_rows),
                      dphoto=dphoto,
                      cat=cat, sub=sub, make=make, model=model, cat_counts=cat_counts, sub_counts=sub_counts,
                      mk_tree=dict(sorted(mk_tree.items())), ref=ref, tiles=tiles, link=link, FILTERS=RZ_FILTERS,
                      ITEM_STATES=ITEM_STATES, n_sales=n_sales, CONDITIONS=CONDITIONS, DONOR_STATUS=DONOR_STATUS,
                      RAZBOR_CATEGORIES=RAZBOR_CATEGORIES, locations=_locations(ctx), loc_label=ssvc.location_label,
                      n_site=tiles["site"] if ctx.can("razbor.export") else 0, sw=_rz_switch(ctx))


# ======================= Справочник: марки, модели, категории =======================
@router.get("/razbor/refs")
def refs_page(ctx: Ctx = Depends(get_ctx)):
    ctx.need("razbor.manage")
    db = ctx.db
    used_make = {}
    used_cat = {}
    for mk, md, c, sc in db.execute(select(StockItem.donor_make, StockItem.donor_model, PartCatalog.category,
                                           PartCatalog.subcategory).join(PartCatalog, PartCatalog.id == StockItem.catalog_id)
                                    .where(StockItem.branch_id == ctx.branch.id, PartCatalog.kind == "used")):
        used_make[(mk or "").lower()] = used_make.get((mk or "").lower(), 0) + 1
        used_make[((mk or "") + "|" + (md or "")).lower()] = used_make.get(((mk or "") + "|" + (md or "")).lower(), 0) + 1
        used_cat[(c or "").lower()] = used_cat.get((c or "").lower(), 0) + 1
        used_cat[((c or "") + "|" + (sc or "")).lower()] = used_cat.get(((c or "") + "|" + (sc or "")).lower(), 0) + 1
    return ctx.render("razbor/refs.html", title="Разбор · справочник", ref=svc.tree(db, ctx.branch.id),
                      used_make=used_make, used_cat=used_cat)


@router.post("/razbor/refs")
def refs_save(ctx: Ctx = Depends(get_ctx), action: str = Form(...), rid: str = Form(""), name: str = Form(""),
              years: str = Form(""), ret: str = Form("")):
    """Добавить / переименовать / удалить марку, модель, категорию, подкатегорию.
    Переименование меняет подпись и у деталей; удалить можно только то, что не используется."""
    from ..models import RazborCategory, RazborMake, RazborModel
    ctx.need("razbor.manage")
    db, bid = ctx.db, ctx.branch.id
    name = name.strip()[:60]
    back = _to(ret if ret.startswith("/") and not ret.startswith("//") else
               "/razbor/refs" + ("#cats" if "cat" in action or "sub" in action else "#makes"))

    def own(obj):
        if not obj or obj.branch_id != bid:
            raise Forbidden()
        return obj

    def used_parts(**where):
        q = select(func.count()).select_from(StockItem).join(PartCatalog, PartCatalog.id == StockItem.catalog_id).where(
            StockItem.branch_id == bid, PartCatalog.kind == "used")
        for col, val in where.items():
            q = q.where(func.lower({"make": StockItem.donor_make, "model": StockItem.donor_model,
                                   "cat": PartCatalog.category, "sub": PartCatalog.subcategory}[col]) == val.lower())
        return db.scalar(q) or 0
    if action == "add_make" and name:
        svc.ensure_make_model(db, bid, name)
        flash(ctx.request, f"Марка «{name}» добавлена")
    elif action == "add_model" and name:
        mk = own(db.get(RazborMake, _uuid(rid)))
        _, md = svc.ensure_make_model(db, bid, mk.name, name)
        if md and years.strip():
            md.years = years.strip()[:40]
        flash(ctx.request, f"{mk.name} {name} — добавлено")
    elif action == "rename_make" and name:
        mk = own(db.get(RazborMake, _uuid(rid)))
        for i in db.scalars(select(StockItem).where(StockItem.branch_id == bid, func.lower(StockItem.donor_make) == mk.name.lower())):
            i.donor_make = name
        for d in db.scalars(select(Donor).where(Donor.branch_id == bid, func.lower(Donor.make) == mk.name.lower())):
            d.make = name
        mk.name = name
        flash(ctx.request, "Переименовано — у деталей и доноров тоже")
    elif action == "rename_model" and name:
        md = own(db.get(RazborModel, _uuid(rid)))
        mk = db.get(RazborMake, md.make_id)
        for i in db.scalars(select(StockItem).where(StockItem.branch_id == bid, func.lower(StockItem.donor_make) == mk.name.lower(),
                                                    func.lower(StockItem.donor_model) == md.name.lower())):
            i.donor_model = name
        for d in db.scalars(select(Donor).where(Donor.branch_id == bid, func.lower(Donor.make) == mk.name.lower(),
                                                func.lower(Donor.model) == md.name.lower())):
            d.model = name
        md.name = name
        md.years = years.strip()[:40]
        flash(ctx.request, "Сохранено")
    elif action == "del_make":
        mk = own(db.get(RazborMake, _uuid(rid)))
        n = used_parts(make=mk.name)
        if n:
            flash(ctx.request, f"У марки «{mk.name}» есть детали ({n}) — удалить нельзя. Можно переименовать.", "error")
            return back
        for md in db.scalars(select(RazborModel).where(RazborModel.make_id == mk.id)):
            db.delete(md)
        db.delete(mk)
        flash(ctx.request, f"Марка «{mk.name}» удалена")
    elif action == "del_model":
        md = own(db.get(RazborModel, _uuid(rid)))
        mk = db.get(RazborMake, md.make_id)
        n = used_parts(make=mk.name, model=md.name)
        if n:
            flash(ctx.request, f"У модели «{md.name}» есть детали ({n}) — удалить нельзя", "error")
            return back
        db.delete(md)
        flash(ctx.request, f"Модель «{md.name}» удалена")
    elif action in ("add_cat", "add_sub") and name:
        parent = own(db.get(RazborCategory, _uuid(rid))) if action == "add_sub" else None
        n = db.scalar(select(func.count()).select_from(RazborCategory).where(
            RazborCategory.branch_id == bid, RazborCategory.parent_id == (parent.id if parent else None)
            if parent else RazborCategory.parent_id.is_(None))) or 0
        db.add(RazborCategory(name=name, parent_id=parent.id if parent else None, sort=n + 1))
        flash(ctx.request, f"Добавлено: {name}")
    elif action == "rename_cat" and name:
        c = own(db.get(RazborCategory, _uuid(rid)))
        parent = db.get(RazborCategory, c.parent_id) if c.parent_id else None
        for p in db.scalars(select(PartCatalog).where(PartCatalog.kind == "used")):
            if parent and (p.category or "").lower() == parent.name.lower() and (p.subcategory or "").lower() == c.name.lower():
                p.subcategory = name
            elif not parent and (p.category or "").lower() == c.name.lower():
                p.category = name
        c.name = name
        flash(ctx.request, "Переименовано — у деталей тоже")
    elif action == "del_cat":
        c = own(db.get(RazborCategory, _uuid(rid)))
        parent = db.get(RazborCategory, c.parent_id) if c.parent_id else None
        n = used_parts(cat=parent.name, sub=c.name) if parent else used_parts(cat=c.name)
        if n:
            flash(ctx.request, f"В «{c.name}» есть детали ({n}) — сначала перенесите их в другую категорию", "error")
            return back
        db.delete(c)
        flash(ctx.request, f"«{c.name}» удалено")
    db.commit()
    return back


# ======================= Продажи и отправки =======================
SALE_TABS = {"reserved": "Резерв · собрать", "ship": "Отправить", "sent": "В пути · ждём деньги", "sold": "Продано",
             "returned": "Возвраты", "cancelled": "Отменено"}


def _rz_switch(ctx: Ctx) -> dict:
    """26.11.2026 (брат): крупный переключатель «Машины / Все детали / Продажи и отправки» — одинаково у всех ролей."""
    db, bid = ctx.db, ctx.branch.id
    parts = db.scalar(select(func.count()).select_from(StockItem).join(PartCatalog, PartCatalog.id == StockItem.catalog_id)
                      .where(StockItem.branch_id == bid, PartCatalog.kind == "used")) or 0
    todo = 0
    if ctx.can("razbor.export"):
        from ..services import site as site_svc
        todo = len(site_svc.used_to_post(db, bid))
    return {"cars": db.scalar(select(func.count()).select_from(Donor).where(Donor.branch_id == bid)) or 0, "parts": parts,
            "sales": db.scalar(select(func.count()).select_from(UsedSale).where(UsedSale.branch_id == bid,
                                                                                 UsedSale.status.in_(("reserved", "sent")))) or 0,
            "todo_parts": todo, "show_cars": ctx.can("razbor.manage", "razbor.sell", "reports.finance")}


@router.get("/razbor/sales")
def sales_page(ctx: Ctx = Depends(get_ctx), tab: str = "", q: str = ""):
    ctx.need("razbor.view")
    db = ctx.db
    from ..models.razbor import CHANNELS
    allsales = db.scalars(select(UsedSale).where(UsedSale.branch_id == ctx.branch.id)
                          .order_by(UsedSale.created_at.desc()).limit(500)).all()

    def tab_of(s):
        if s.status == "reserved":
            return "ship" if s.delivery in ("np", "other") else "reserved"
        return s.status
    counts = {k: sum(1 for s in allsales if tab_of(s) == k) for k in SALE_TABS}
    if tab not in SALE_TABS:
        tab = next((k for k in ("ship", "reserved", "sent") if counts[k]), "sold")
    rows = [s for s in allsales if tab_of(s) == tab]
    items = {i.id: i for i in db.scalars(select(StockItem).where(StockItem.id.in_([s.stock_item_id for s in rows])))}
    cats = {c.id: c for c in db.scalars(select(PartCatalog).where(PartCatalog.id.in_([i.catalog_id for i in items.values()])))}
    if q.strip():
        ql = q.strip().lower()
        rows = [s for s in rows if ql in f"{items[s.stock_item_id].code} {cats[items[s.stock_item_id].catalog_id].name} "
                                         f"{s.buyer_name} {s.buyer_phone} {s.ttn}".lower()]
    from datetime import datetime, timedelta, timezone
    month_ago = datetime.now(timezone.utc) - timedelta(days=30)
    sums = {
        "sent": sum((s.price for s in allsales if s.status == "sent"), Decimal(0)),
        "sent_cod": sum((s.price for s in allsales if s.status == "sent" and s.cod and not s.paid), Decimal(0)),
        "sold30": sum((s.price for s in allsales if s.status == "sold" and s.sold_at and
                       (s.sold_at if s.sold_at.tzinfo else s.sold_at.replace(tzinfo=timezone.utc)) >= month_ago), Decimal(0)),
    }
    return ctx.render("razbor/sales.html", title="Разбор · продажи", tab=tab, TABS=SALE_TABS, counts=counts, rows=rows,
                      items=items, cats=cats, q=q, sums=sums, DELIVERY=DELIVERY, SALE_STATUS=SALE_STATUS,
                      PAY_METHODS=PAY_METHODS, CHANNELS=CHANNELS, fmt_phone=osvc.fmt_phone, sw=_rz_switch(ctx))


# ======================= Выдача и отправка (12.11.2026) — рабочее место кладовщика разбора =======================
def _ship_rows(ctx: Ctx, sales) -> list[dict]:
    from ..models import Carrier, User
    db = ctx.db
    items = {i.id: i for i in db.scalars(select(StockItem).where(StockItem.id.in_([s.stock_item_id for s in sales])))} if sales else {}
    cats = {c.id: c for c in db.scalars(select(PartCatalog).where(PartCatalog.id.in_([i.catalog_id for i in items.values()])))} if items else {}
    locs = {l.id: l for l in db.scalars(select(Location).where(Location.id.in_([i.location_id for i in items.values() if i.location_id])))} if items else {}
    carr = {c.id: c for c in db.scalars(select(Carrier).where(Carrier.branch_id == ctx.branch.id))}
    people = {u.id: u for u in db.scalars(select(User).where(User.branch_id == ctx.branch.id))}
    out = []
    for s in sales:
        i = items.get(s.stock_item_id)
        out.append({"s": s, "i": i, "c": cats.get(i.catalog_id) if i else None, "stage": svc.stage_of(s),
                    "cell": ssvc.location_label(locs.get(i.location_id)) if i and i.location_id else "",
                    "carrier": carr.get(s.carrier_id), "packer": people.get(s.packed_by), "seller": people.get(s.created_by),
                    "ttn_need": svc.needs_ttn(ctx.db, s) if svc.is_ship(s) else False})
    return out


def _recent(s, days=30) -> bool:
    from datetime import datetime, timedelta, timezone
    t = s.sold_at or s.closed_at or s.updated_at
    if not t:
        return False
    t = t if t.tzinfo else t.replace(tzinfo=timezone.utc)
    return t >= datetime.now(timezone.utc) - timedelta(days=days)


@router.get("/razbor/shipping")
def shipping(ctx: Ctx = Depends(get_ctx), st: str = ""):
    """Выдача и отправка: подготовить → готово к выдаче / к отправке → отправлено → получено."""
    ctx.need("razbor.manage", "razbor.sell")
    db = ctx.db
    carriers = svc.carriers(db, ctx.branch.id)
    db.commit()
    sales = db.scalars(select(UsedSale).where(UsedSale.branch_id == ctx.branch.id, UsedSale.status.in_(
        ("reserved", "sent", "sold", "returned"))).order_by(UsedSale.created_at)).all()
    sales = [s for s in sales if s.status in ("reserved", "sent") or _recent(s)]
    counts = {k: sum(1 for s in sales if svc.stage_of(s) == k) for k in svc.SHIP_STAGES}
    if st not in svc.SHIP_STAGES:
        st = next((k for k in ("prepare", "ready_ship", "ready_pickup", "sent") if counts[k]), "prepare")
    rows = _ship_rows(ctx, [s for s in sales if svc.stage_of(s) == st])
    if st in ("sold", "returned"):
        rows.reverse()
    return ctx.render("razbor/shipping.html", title="Разбор · выдача и отправка", rows=rows, counts=counts, st=st,
                      STAGES=svc.SHIP_STAGES, carriers=carriers, DELIVERY=DELIVERY, PAY_METHODS=PAY_METHODS,
                      fmt_phone=osvc.fmt_phone)


@router.get("/razbor/shipping/labels")
def shipping_labels(ctx: Ctx = Depends(get_ctx), ids: str = ""):
    """Наша наклейка на посылку / на деталь к выдаче: код, деталь, донор, покупатель, куда, ТТН, наложка, штрихкод."""
    ctx.need("razbor.manage", "razbor.sell")
    from ..services import barcode as bc
    from ..services import settings as st_
    want = [x for x in (_uuid(v) for v in ids.split(",") if v.strip()) if x]
    sales = [s for s in ctx.db.scalars(select(UsedSale).where(UsedSale.id.in_(want))) if s.branch_id == ctx.branch.id]
    rows = _ship_rows(ctx, sales)
    for r in rows:
        r["svg"] = bc.svg((r["i"].code or r["i"].barcode or "0") if r["i"] else "0")
    return ctx.render("razbor/ship_labels.html", title="Наклейки на посылки", rows=rows,
                      cfg=st_.get(ctx.db, ctx.branch.id, "labels"), fmt_phone=osvc.fmt_phone,
                      back=ctx.request.headers.get("referer", "/razbor/shipping"))


def _parcels(ctx: Ctx, q: str = "", carrier: str = "", d: str = ""):
    sales = ctx.db.scalars(select(UsedSale).where(UsedSale.branch_id == ctx.branch.id, UsedSale.delivery.in_(("np", "other")),
                                                  UsedSale.status.in_(("reserved", "sent", "sold", "returned")))
                           .order_by(UsedSale.created_at.desc()).limit(500)).all()
    rows = _ship_rows(ctx, sales)
    if carrier:
        rows = [r for r in rows if str(r["s"].carrier_id) == carrier]
    if d:
        rows = [r for r in rows if r["s"].sent_at and r["s"].sent_at.astimezone().date().isoformat() == d]
    if q.strip():
        ql = q.strip().lower()
        rows = [r for r in rows if ql in f"{r['s'].ttn} {r['s'].buyer_name} {r['s'].buyer_phone} {r['s'].np_address} "
                                          f"{r['i'].code if r['i'] else ''} {r['c'].name if r['c'] else ''}".lower()]
    return rows


@router.get("/razbor/parcels")
def parcels(ctx: Ctx = Depends(get_ctx), q: str = "", carrier: str = "", d: str = ""):
    """Справочная таблица посылок: ТТН, кому, куда, что, сколько, наложка, где лежит, статус. Поиск и фильтры."""
    ctx.need("razbor.manage", "razbor.sell")
    rows = _parcels(ctx, q, carrier, d)
    return ctx.render("razbor/parcels.html", title="Разбор · посылки", rows=rows, q=q, carrier=carrier, d=d,
                      carriers=svc.carriers(ctx.db, ctx.branch.id, active_only=False), STAGES=svc.SHIP_STAGES,
                      today=date.today().isoformat(), fmt_phone=osvc.fmt_phone)


@router.get("/razbor/parcels/print")
def parcels_print(ctx: Ctx = Depends(get_ctx), carrier: str = "", d: str = ""):
    """Реестр отправок за день (для курьера / отделения): ТТН, кому, куда, что, наложка, подписи."""
    ctx.need("razbor.manage", "razbor.sell")
    from ..models import Carrier
    d = d or date.today().isoformat()
    rows = [r for r in _parcels(ctx, "", carrier, d) if r["s"].status in ("sent", "sold", "returned")]
    c = ctx.db.get(Carrier, _uuid(carrier)) if carrier else None
    return ctx.render("razbor/parcels_print.html", title="Реестр отправок", rows=rows, d=date.fromisoformat(d),
                      carrier=c, fmt_phone=osvc.fmt_phone)


@router.get("/razbor/carriers")
def carriers_page(ctx: Ctx = Depends(get_ctx)):
    """Справочник служб доставки: Нова Пошта, Укрпошта, Meest, свой курьер, организация — добавить, поправить, скрыть."""
    ctx.need("razbor.manage", "settings.access")
    from ..models.razbor import CARRIER_KINDS
    rows = svc.carriers(ctx.db, ctx.branch.id, active_only=False)
    ctx.db.commit()
    return ctx.render("razbor/carriers.html", title="Службы доставки", rows=rows, KINDS=CARRIER_KINDS)


@router.post("/razbor/carriers")
def carrier_save(ctx: Ctx = Depends(get_ctx), cid: str = Form(""), name: str = Form(""), kind: str = Form("post"),
                 phone: str = Form(""), note: str = Form(""), action: str = Form("save")):
    ctx.need("razbor.manage", "settings.access")
    from ..models import Carrier
    from ..models.razbor import CARRIER_KINDS
    svc.carriers(ctx.db, ctx.branch.id)   # сначала стандартные (Нова Пошта и др.), если их ещё нет
    c = ctx.db.get(Carrier, _uuid(cid)) if cid else None
    if c and c.branch_id != ctx.branch.id:
        raise Forbidden()
    if action == "toggle" and c:
        c.active = not c.active
        flash(ctx.request, f"{c.name}: {'снова в списке' if c.active else 'скрыта из выбора'}")
    elif name.strip():
        if c is None:
            c = Carrier(sort=100)
            ctx.db.add(c)
        c.name, c.kind = name.strip()[:80], kind if kind in CARRIER_KINDS else "post"
        c.phone, c.note = phone.strip()[:40], note.strip()[:200]
        flash(ctx.request, f"Сохранено: {c.name}")
    else:
        flash(ctx.request, "Впишите название службы или курьера", "error")
    ctx.db.commit()
    return _to("/razbor/carriers")


@router.get("/api/razbor/free")
def free_parts(ctx: Ctx = Depends(get_ctx), q: str = ""):
    """Поиск свободной б/у детали для новой продажи: код, название, марка, модель."""
    ctx.need("razbor.sell")
    ql = q.strip().lower()
    if len(ql) < 2:
        return {"items": []}
    items = ctx.db.scalars(select(StockItem).join(PartCatalog, PartCatalog.id == StockItem.catalog_id).where(
        StockItem.branch_id == ctx.branch.id, PartCatalog.kind == "used").order_by(StockItem.code.desc())).all()
    rows = [r for r in _item_rows(ctx, items) if r["state"] == "stock"
            and ql in f"{r['i'].code} {r['c'].name} {r['i'].donor_make} {r['i'].donor_model}".lower()][:12]
    return {"items": [{"id": str(r["i"].id), "code": r["i"].code, "name": r["c"].name,
                       "car": f"{r['i'].donor_make} {r['i'].donor_model} {r['i'].donor_year or ''}".strip(),
                       "price": float(r["i"].sale_price), "free": float(r["b"]["free"]), "loc": r["loc"]} for r in rows]}


@router.post("/razbor/sales/new")
async def sale_new(request: Request, ctx: Ctx = Depends(get_ctx)):
    """Новая продажа с экрана «Продажи»: выбрали деталь → покупатель, доставка → в резерв или сразу продано."""
    ctx.need("razbor.sell")
    form = await request.form()
    i = _item(ctx, str(form.get("item_id", "")))
    return await _sell(request, ctx, i, form, back="/razbor/sales")


# ======================= Донор =======================
@router.post("/razbor/donors")
async def donor_add(request: Request, ctx: Ctx = Depends(get_ctx)):
    ctx.need("razbor.manage")
    form = await request.form(max_files=30)
    make, model = str(form.get("make", "")).strip(), str(form.get("model", "")).strip()
    if not make or not model:
        flash(request, "Марка и модель обязательны", "error")
        return _to("/razbor")
    d = Donor(code=svc.next_donor_code(ctx.db, ctx.branch.id), make=make[:60], model=model[:60], year=_int(form.get("year")),
              vin=str(form.get("vin", "")).strip().upper()[:32], mileage=_int(form.get("mileage")),
              purchase_price=_dec(form.get("purchase_price")), bought_on=date.today())
    ctx.db.add(d)
    ctx.db.flush()
    svc.ensure_make_model(ctx.db, ctx.branch.id, d.make, d.model)   # новая марка/модель — сразу в справочник
    for p in await _photos(form):
        ctx.db.add(DonorPhoto(donor_id=d.id, file=p))
    ctx.db.commit()
    flash(request, f"Донор {d.code} заведён — добавляйте детали")
    return _to(f"/razbor/donors/{d.id}")


def _donor(ctx: Ctx, did: str) -> Donor:
    d = ctx.db.get(Donor, _uuid(did))
    if not d or d.branch_id != ctx.branch.id:
        raise Forbidden()
    return d


TILE_COLORS = ["blue", "orange", "green", "purple", "teal", "indigo", "red", "yellow", "graphite"]


@router.get("/razbor/donors/{did}")
def donor_view(did: str, ctx: Ctx = Depends(get_ctx), cat: str = "", empty: str = ""):
    """Машина-донор (11.11.2026): как «Пульт» — плитки категорий; открыл плитку — детали этой категории."""
    ctx.need("razbor.view")
    d = _donor(ctx, did)
    db = ctx.db
    rows = _item_rows(ctx, db.scalars(select(StockItem).where(StockItem.donor_id == d.id).order_by(StockItem.code)).all())
    photos = db.scalars(select(DonorPhoto).where(DonorPhoto.donor_id == d.id).order_by(DonorPhoto.created_at)).all()
    from ..models.razbor import ITEM_STATES
    ref = svc.tree(db, ctx.branch.id)
    # Плитки: все категории справочника + те, что есть у деталей, но не в справочнике
    # 18.11.2026: «Кузов» и «Кузов » / «кузов» — одна плитка (раньше было две одинаковые)
    def norm(x):
        return " ".join((x or "Прочее").split()).lower()
    names, seen = [], set()
    for nm in [c["c"].name for c in ref["cats"]] + [r["c"].category or "Прочее" for r in rows]:
        if norm(nm) not in seen:
            seen.add(norm(nm))
            names.append(" ".join(nm.split()))
    if cat and norm(cat) in seen:
        cat = next(n for n in names if norm(n) == norm(cat))
    tiles = []
    for k, name in enumerate(names):
        mine = [r for r in rows if norm(r["c"].category) == norm(name)]
        tiles.append({"name": name, "n": len(mine), "color": TILE_COLORS[k % len(TILE_COLORS)],
                      "stock": sum(1 for r in mine if r["state"] in ("stock", "reserved")),
                      "sold": sum(1 for r in mine if r["state"] in ("sold", "sent", "service")),
                      "sum": sum((r["i"].sale_price * max(r["b"]["on_hand"], 0) for r in mine), Decimal(0)),
                      "ref": next((c for c in ref["cats"] if c["c"].name == name), None)})
    # Сколько деталей в категории у ВСЕХ машин — убрать можно только пустую везде
    used = {}
    for c, in db.execute(select(PartCatalog.category).join(StockItem, StockItem.catalog_id == PartCatalog.id)
                         .where(StockItem.branch_id == ctx.branch.id, PartCatalog.kind == "used")):
        used[c or "Прочее"] = used.get(c or "Прочее", 0) + 1
    if cat and cat not in names:
        cat = ""
    open_rows = [r for r in rows if norm(r["c"].category) == norm(cat)] if cat else []
    subs = {}
    for r in open_rows:
        subs.setdefault(r["c"].subcategory or "", []).append(r)
    # 19.11.2026 (брат): все детали машины сразу — группами «категория → подкатегория», в порядке справочника
    groups = []
    for t in tiles:
        mine = [r for r in rows if norm(r["c"].category) == norm(t["name"])]
        if not mine:
            continue
        subs_g: dict = {}
        for r in mine:
            subs_g.setdefault(r["c"].subcategory or "", []).append(r)
        groups.append({"name": t["name"], "n": len(mine), "ref": t["ref"], "stock": t["stock"], "sum": t["sum"],
                       "subs": sorted(subs_g.items(), key=lambda kv: (kv[0] == "", kv[0]))})
    can_delete = svc.deletable(db, [r["i"] for r in rows]) if rows else set()
    return ctx.render("razbor/donor.html", title=f"{d.code} {d.make} {d.model}", d=d, rows=rows, photos=photos,
                      e=svc.economy(db, ctx.branch.id, d), locations=_locations(ctx), CONDITIONS=CONDITIONS,
                      DONOR_STATUS=DONOR_STATUS, loc_label=ssvc.location_label, ref=ref, ITEM_STATES=ITEM_STATES,
                      tiles=tiles, cat=cat, show_empty=bool(empty), used=used, open_rows=open_rows,
                      subs=dict(sorted(subs.items(), key=lambda x: (x[0] == "", x[0]))), can_delete=can_delete,
                      open_tile=next((t for t in tiles if t["name"] == cat), None), hints=_hints(), groups=groups)


def _hints():
    from ..services.razbor_catalog import hints
    return hints()


@router.get("/api/razbor/guess")
def razbor_guess(ctx: Ctx = Depends(get_ctx), name: str = ""):
    """18.11.2026: категория и подкатегория по названию детали — для формы «＋ Деталь»."""
    ctx.need("razbor.manage")
    from ..services.razbor_catalog import guess
    c, s = guess(name)
    return {"catsub": f"{c}||{s}" if c != "Прочее" or s else ""}


def _donor_back(d: Donor, cat: str = "") -> str:
    from urllib.parse import quote
    return f"/razbor/donors/{d.id}" + (f"?cat={quote(cat)}#cat" if cat else "")


@router.post("/razbor/donors/{did}/parts/bulk")
def parts_bulk(did: str, ctx: Ctx = Depends(get_ctx), lines: str = Form(""), category: str = Form(""),
               subcategory: str = Form(""), condition: str = Form("good"), location_id: str = Form(""),
               catsub: str = Form(None)):
    """Несколько деталей сразу, по строке: «Название; цена; кол-во» (цена и кол-во — по желанию).
    19.11.2026: категория — одним списком «категория › подкатегория» (catsub); пусто — угадываем по каждому названию."""
    ctx.need("razbor.manage")
    d = _donor(ctx, did)
    if catsub is not None:
        category, _, subcategory = catsub.partition("||")
    loc = ctx.db.get(Location, _uuid(location_id)) if location_id else None
    n, no_price = 0, []
    for raw in lines.splitlines():
        parts = [x.strip() for x in raw.replace("\t", ";").split(";")]
        if not parts or not parts[0]:
            continue
        price = _dec(parts[1]) if len(parts) > 1 and parts[1] else Decimal(0)
        qty = _dec(parts[2], "1") if len(parts) > 2 and parts[2] else Decimal(1)
        if price <= 0:   # 13.11.2026 (брат): без цены на склад не заводим
            no_price.append(parts[0])
            continue
        svc.add_part(ctx.db, ctx.branch.id, d, parts[0], max(qty, Decimal(1)), price, condition,
                     loc.id if loc and loc.branch_id == ctx.branch.id else None, publish=True,
                     category=category, subcategory=subcategory)
        n += 1
    ctx.db.commit()
    msg = f"Добавлено деталей: {n} — подпишите бирки и сфотографируйте" if n else "Ничего не добавлено"
    if no_price:
        msg += f". Без цены не добавлено: {', '.join(no_price[:5])} — строка «Название; цена; кол-во»"
    flash(ctx.request, msg, "ok" if n and not no_price else "error")
    return _to(_donor_back(d, category))


@router.post("/razbor/parts/{iid}/move")
def part_move(iid: str, ctx: Ctx = Depends(get_ctx), catsub: str = Form(""), back: str = Form("")):
    """Перенести деталь в другую категорию / подкатегорию."""
    ctx.need("razbor.manage")
    i = _item(ctx, iid)
    c = ctx.db.get(PartCatalog, i.catalog_id)
    cat, _, sub = catsub.partition("||")
    if cat.strip():
        c.category, c.subcategory = cat.strip()[:60], sub.strip()[:60]
        ctx.db.commit()
        flash(ctx.request, f"{i.code} → {c.category}{' › ' + c.subcategory if c.subcategory else ''}")
    return _to(back if back.startswith("/") and not back.startswith("//") else f"/razbor/parts/{iid}")


@router.post("/razbor/parts/{iid}/delete")
def part_delete(iid: str, ctx: Ctx = Depends(get_ctx), back: str = Form("")):
    """Удалить деталь, заведённую по ошибке: только если её не продавали, не резервировали, не ставили в наряд."""
    ctx.need("razbor.manage")
    i = _item(ctx, iid)
    if i.id not in svc.deletable(ctx.db, [i]):
        flash(ctx.request, "С деталью уже были продажи, резерв или выдача — удалить нельзя, только «Списать»", "error")
        return _to(f"/razbor/parts/{iid}")
    code = i.code
    svc.delete_part(ctx.db, i)
    ctx.db.commit()
    flash(ctx.request, f"Деталь {code} удалена")
    return _to(back if back.startswith("/") and not back.startswith("//") else "/razbor")


@router.post("/razbor/donors/{did}")
async def donor_save(did: str, request: Request, ctx: Ctx = Depends(get_ctx)):
    ctx.need("razbor.manage")
    d = _donor(ctx, did)
    form = await request.form(max_files=30)
    for k in ("make", "model", "vin", "engine", "gearbox", "body", "color", "expenses_note", "notes"):
        if k in form:
            setattr(d, k, str(form.get(k, "")).strip()[:200 if k not in ("expenses_note", "notes") else 2000])
    d.vin = d.vin.upper()
    d.year, d.mileage = _int(form.get("year")), _int(form.get("mileage"))
    d.purchase_price, d.expenses = _dec(form.get("purchase_price")), _dec(form.get("expenses"))
    if form.get("status") in DONOR_STATUS:
        d.status = str(form.get("status"))
    try:
        d.bought_on = date.fromisoformat(str(form.get("bought_on"))) if form.get("bought_on") else d.bought_on
    except ValueError:
        pass
    for p in await _photos(form):
        ctx.db.add(DonorPhoto(donor_id=d.id, file=p))
    ctx.db.commit()
    flash(request, "Сохранено")
    return _to(f"/razbor/donors/{did}")


@router.post("/razbor/donors/{did}/parts")
async def part_add(did: str, request: Request, ctx: Ctx = Depends(get_ctx)):
    """Деталь с донора: название, состояние, цена, ячейка, фото, «на сайт». Код Р-0001 — сам."""
    ctx.need("razbor.manage")
    d = _donor(ctx, did)
    form = await request.form(max_files=30)
    name = str(form.get("name", "")).strip()
    if not name:
        flash(request, "Название детали обязательно", "error")
        return _to(f"/razbor/donors/{did}")
    if _dec(form.get("price")) <= 0:   # 13.11.2026 (брат): без цены на склад не заводим
        flash(request, "Укажите цену детали — без цены на склад не добавляется", "error")
        return _to(f"/razbor/donors/{did}")
    loc = ctx.db.get(Location, _uuid(str(form.get("location_id")))) if form.get("location_id") else None
    item = svc.add_part(ctx.db, ctx.branch.id, d, name, _dec(form.get("qty"), "1"), _dec(form.get("price")),
                        str(form.get("condition", "good")), loc.id if loc else None, str(form.get("description", "")),
                        publish=form.get("publish") == "1", article=str(form.get("article", "")),
                        category=_catsub(form)[0] or "", subcategory=_catsub(form)[1] or "")
    for p in await _photos(form):
        ctx.db.add(StockPhoto(stock_item_id=item.id, file=p))
    ctx.db.commit()
    flash(request, f"Деталь {item.code} добавлена — подпишите бирку")
    return _to(_donor_back(d, ctx.db.get(PartCatalog, item.catalog_id).category or ""))


# ======================= Деталь =======================
def _item(ctx: Ctx, iid: str) -> StockItem:
    i = ctx.db.get(StockItem, _uuid(iid))
    if not i or i.branch_id != ctx.branch.id or not i.code:
        raise Forbidden()
    return i


@router.get("/razbor/parts/{iid}")
def part_view(iid: str, ctx: Ctx = Depends(get_ctx)):
    ctx.need("razbor.view")
    i = _item(ctx, iid)
    db = ctx.db
    row = _item_rows(ctx, [i])[0]
    photos = db.scalars(select(StockPhoto).where(StockPhoto.stock_item_id == i.id).order_by(StockPhoto.created_at)).all()
    sales = db.scalars(select(UsedSale).where(UsedSale.stock_item_id == i.id).order_by(UsedSale.created_at.desc())).all()
    moves = db.scalars(select(StockMovement).where(StockMovement.stock_item_id == i.id).order_by(StockMovement.created_at.desc())).all()
    people = {u.id: u for u in db.scalars(select(User).where(User.branch_id == ctx.branch.id))}
    from ..models.razbor import CHANNELS, ITEM_STATES, RazborPrice
    from ..services import razbor_price as rp
    last_change = db.scalar(select(RazborPrice).where(RazborPrice.stock_item_id == i.id, RazborPrice.kind == "change")
                            .order_by(RazborPrice.created_at.desc()).limit(1))
    price = {"blocked": rp.blocked(i), "state": i.price_state or "", "wait_new": rp.pending(db, i.id, "new"),
             "decline": rp.last_decline(db, i.id) if i.price_state == "declined" else None, "change": last_change}
    from ..services import site as site_svc   # 26.11.2026: блок «На сайт» — что не хватает, кто выложил
    poster = db.get(User, i.site_posted_by) if i.site_posted_by else None
    site = {"missing": site_svc.post_missing(len(photos), i.description), "min": site_svc.MIN_PHOTOS,
            "poster": poster, "can": ctx.can("razbor.export"), "edit": ctx.can("razbor.manage", "razbor.export")}
    from ..services import losses as lsvc   # 28.11.2026: просьба о списании / недостаче ждёт директора, отказ
    loss = {"wait": lsvc.pending_for(db, i.id), "no": lsvc.last_declined(db, i.id), "KINDS": lsvc.KINDS}
    return ctx.render("razbor/part.html", title=f"{i.code} {row['c'].name}", r=row, i=i, photos=photos, sales=sales, price=price,
                      site=site, loss=loss,
                      moves=moves, people=people, locations=_locations(ctx), CONDITIONS=CONDITIONS, DELIVERY=DELIVERY,
                      SALE_STATUS=SALE_STATUS, PAY_METHODS=PAY_METHODS, MOVEMENT_TYPES=MOVEMENT_TYPES,
                      loc_label=ssvc.location_label, fmt_phone=osvc.fmt_phone, ref=svc.tree(db, ctx.branch.id),
                      CHANNELS=CHANNELS, ITEM_STATES=ITEM_STATES)


@router.post("/razbor/parts/{iid}")
async def part_save(iid: str, request: Request, ctx: Ctx = Depends(get_ctx)):
    ctx.need("razbor.manage")
    i = _item(ctx, iid)
    form = await request.form(max_files=30)
    cat = ctx.db.get(PartCatalog, i.catalog_id)
    cat.name = str(form.get("name", cat.name)).strip()[:200] or cat.name
    c, s = _catsub(form)
    if c is not None:
        from ..models.stock import guess_razbor_category
        cat.category = c.strip()[:60] or guess_razbor_category(cat.name)
    if s is not None:
        cat.subcategory = s.strip()[:60]
    # 18.11.2026 (брат): утверждённую цену кладовщик не меняет — только «Запросить изменение цены».
    # Пока не утверждена (ждёт / отказано) — поправить можно, директор увидит новую цену.
    from ..services import razbor_price as rp
    if rp.blocked(i) and form.get("price") and _dec(form.get("price")) > 0:
        i.sale_price = ssvc.money(_dec(form.get("price")))
        req = rp.pending(ctx.db, i.id, "new")
        if req:
            req.price = i.sale_price
    if form.get("condition") in CONDITIONS:
        i.condition = str(form.get("condition"))
    # 26.11.2026 (брат): описание и фото — в блоке «На сайт»; здесь меняем, только если поле пришло
    if "description" in form:
        i.description = str(form.get("description", "")).strip()
        # «на сайт» — только кнопкой «✓ Выложил на сайт» (фото ≥ 2, описание); убрали описание — снимаем
        if i.publish_on_site and not i.description:
            from ..services import site as site_svc
            site_svc.unpost_used(i)
    if "location_id" in form:
        loc = ctx.db.get(Location, _uuid(str(form.get("location_id")))) if form.get("location_id") else None
        i.location_id = loc.id if loc else None
    for p in await _photos(form):
        ctx.db.add(StockPhoto(stock_item_id=i.id, file=p))
    ctx.db.commit()
    flash(request, "Сохранено")
    return _to(f"/razbor/parts/{iid}")


def _site_editor(ctx: Ctx):
    """Фото и описание для сайта: кладовщик разбора (razbor.manage) или кто выкладывает (razbor.export)."""
    ctx.need("razbor.manage", "razbor.export")


@router.post("/razbor/parts/{iid}/photos")
async def part_photos(iid: str, request: Request, ctx: Ctx = Depends(get_ctx)):
    """26.11.2026 (брат): «📷 Добавить фото» в блоке «На сайт» — выбрал файлы, сразу загрузились."""
    _site_editor(ctx)
    i = _item(ctx, iid)
    form = await request.form(max_files=30)
    added = await _photos(form)
    for p in added:
        ctx.db.add(StockPhoto(stock_item_id=i.id, file=p))
    ctx.db.commit()
    flash(request, f"Фото добавлено: {len(added)}" if added else "Фото не добавлено — выберите картинку (jpg, png)",
          "ok" if added else "error")
    return _to(f"/razbor/parts/{iid}#site")


@router.post("/razbor/parts/{iid}/photos/{pid}/delete")
def part_photo_delete(iid: str, pid: str, ctx: Ctx = Depends(get_ctx)):
    """26.11.2026 (брат): «✕» у фото. Фото стало меньше 2 у выложенной — снова «Выложить на сайт»."""
    _site_editor(ctx)
    i = _item(ctx, iid)
    p = ctx.db.get(StockPhoto, _uuid(pid))
    if not p or p.stock_item_id != i.id:
        raise Forbidden()
    ctx.db.delete(p)
    ctx.db.flush()
    from ..services import site as site_svc
    msg = "Фото удалено"
    if i.publish_on_site and site_svc.used_photo_count(ctx.db, i.id) < site_svc.MIN_PHOTOS:
        site_svc.unpost_used(i)
        msg += f" — фото меньше {site_svc.MIN_PHOTOS}, деталь снова в «Выложить на сайт»"
    ctx.db.commit()
    flash(ctx.request, msg)
    return _to(f"/razbor/parts/{iid}#site")


@router.post("/razbor/parts/{iid}/description")
def part_description(iid: str, ctx: Ctx = Depends(get_ctx), description: str = Form("")):
    """26.11.2026 (брат): «Описание для сайта» в блоке «На сайт»."""
    _site_editor(ctx)
    i = _item(ctx, iid)
    i.description = description.strip()[:2000]
    msg = "Описание сохранено"
    if i.publish_on_site and not i.description:
        from ..services import site as site_svc
        site_svc.unpost_used(i)
        msg = "Описание пустое — деталь снова в «Выложить на сайт»"
    ctx.db.commit()
    flash(ctx.request, msg)
    return _to(f"/razbor/parts/{iid}#site")


@router.post("/razbor/parts/{iid}/to-site")
def part_to_site(iid: str, ctx: Ctx = Depends(get_ctx), back: str = Form("")):
    """26.11.2026 (брат): «✓ Выложил на сайт» — кладовщик разбора добавил фото (≥ 2) и описание и выложил деталь."""
    ctx.need("razbor.export")
    from ..services import site as site_svc
    i = _item(ctx, iid)
    err = site_svc.post_used(ctx.db, i, ctx.user)
    if err:
        flash(ctx.request, err, "error")
        return _to(f"/razbor/parts/{iid}#site")
    ctx.db.commit()
    flash(ctx.request, f"{i.code} — выложена на сайт")
    return _to(back if back.startswith(("/razbor", "/site")) else f"/razbor/parts/{iid}")


@router.post("/razbor/parts/{iid}/off-site")
def part_off_site(iid: str, ctx: Ctx = Depends(get_ctx), back: str = Form("")):
    """26.11.2026: «Снять с сайта» — деталь снова в «Выложить на сайт»."""
    ctx.need("razbor.export")
    from ..services import site as site_svc
    i = _item(ctx, iid)
    site_svc.unpost_used(i)
    ctx.db.commit()
    flash(ctx.request, f"{i.code} — снята с сайта, снова в «Выложить на сайт»")
    return _to(back if back.startswith(("/razbor", "/site")) else f"/razbor/parts/{iid}")


# ======================= Утверждение цен разбора (18.11.2026, брат) =======================
@router.post("/razbor/parts/{iid}/resubmit")
def part_resubmit(iid: str, ctx: Ctx = Depends(get_ctx), note: str = Form("")):
    """Отказано → «Отправить ещё раз»: сколько угодно раз; деталь висит в «Отказано», пока не утвердят."""
    ctx.need("razbor.manage")
    from ..services import razbor_price as rp
    i = _item(ctx, iid)
    if not rp.blocked(i):
        raise Forbidden()
    rp.submit_new(ctx.db, i, note)
    ctx.db.commit()
    flash(ctx.request, f"{i.code} — отправлено директору ещё раз")
    return _to(f"/razbor/parts/{iid}")


@router.post("/razbor/parts/{iid}/price-request")
def part_price_request(iid: str, ctx: Ctx = Depends(get_ctx), price: str = Form(""), note: str = Form("")):
    """Утверждённая цена — кладовщик разбора просит изменить (новая цена + причина), решает директор / зам."""
    ctx.need("razbor.manage")
    from ..services import razbor_price as rp
    i = _item(ctx, iid)
    err = rp.request_change(ctx.db, i, ssvc.money(_dec(price)), note)
    if err:
        flash(ctx.request, err, "error")
    else:
        ctx.db.commit()
        flash(ctx.request, "Запрос на изменение цены отправлен директору")
    return _to(f"/razbor/parts/{iid}")


PRICE_TABS = {"new": ("Новые детали", "red"), "change": ("Изменение цены", "orange"), "history": ("История", "gray")}


@router.get("/razbor/prices")
def razbor_prices(ctx: Ctx = Depends(get_ctx), tab: str = "new", donor: str = ""):
    """«Цены разбора» (директор, зам, админ): плитки по машинам → неутверждённые детали → «Утвердить» / «Отказать»;
    запросы на изменение цены; история решений."""
    ctx.need("razbor.price")
    from ..models.razbor import RazborPrice
    from ..services import razbor_price as rp
    db, bid = ctx.db, ctx.branch.id
    tab = tab if tab in PRICE_TABS else "new"
    c = rp.counts(db, bid)
    data = dict(tab=tab, TABS=PRICE_TABS, c=c, donor=None, reqs=[], tiles=[])
    q = select(RazborPrice).where(RazborPrice.branch_id == bid)
    if tab == "history":
        q = q.where(RazborPrice.status != "pending").order_by(RazborPrice.decided_at.desc()).limit(150)
    else:
        q = q.where(RazborPrice.status == "pending", RazborPrice.kind == tab).order_by(RazborPrice.created_at)
    reqs = db.scalars(q).all()
    if tab == "new":
        data["tiles"] = rp.by_donor(db, bid)
        if donor:
            d = _donor(ctx, donor)
            data["donor"] = d
            reqs = [r for r in reqs if db.get(StockItem, r.stock_item_id).donor_id == d.id]
        else:
            reqs = []
    items = {i.id: i for i in db.scalars(select(StockItem).where(StockItem.id.in_([r.stock_item_id for r in reqs])))} if reqs else {}
    cats = {x.id: x for x in db.scalars(select(PartCatalog).where(PartCatalog.id.in_([i.catalog_id for i in items.values()])))} if items else {}
    photos = {}
    for p in db.scalars(select(StockPhoto).where(StockPhoto.stock_item_id.in_(list(items))).order_by(StockPhoto.created_at)) if items else []:
        photos.setdefault(p.stock_item_id, p)
    declines = {}
    for r in reqs:
        if r.repeat:
            declines[r.id] = rp.last_decline(db, r.stock_item_id)
    data.update(reqs=reqs, items=items, cats=cats, photos=photos, declines=declines, CONDITIONS=CONDITIONS,
                back_url="/razbor/prices?tab=" + tab + (f"&donor={data['donor'].id}" if data["donor"] else ""),
                people={u.id: u for u in db.scalars(select(User).where(User.branch_id == bid))})
    return ctx.render("razbor/prices.html", title="Цены разбора", **data)


def _price_req(ctx: Ctx, rid: str):
    from ..models.razbor import RazborPrice
    r = ctx.db.get(RazborPrice, _uuid(rid))
    if not r or r.branch_id != ctx.branch.id:
        raise Forbidden()
    return r


def _prices_back(ctx: Ctx, r, back: str):
    return back if back.startswith("/razbor/prices") else "/razbor/prices"


@router.post("/razbor/prices/{rid}/approve")
def razbor_price_approve(rid: str, ctx: Ctx = Depends(get_ctx), price: str = Form(""), back: str = Form("")):
    ctx.need("razbor.price")
    from ..services import razbor_price as rp
    r = _price_req(ctx, rid)
    err = rp.approve(ctx.db, r, ctx.user, ssvc.money(_dec(price)) if price.strip() else None)
    if err:
        flash(ctx.request, err, "error")
    else:
        i = ctx.db.get(StockItem, r.stock_item_id)
        if r.kind == "new":   # 26.11.2026: кладовщику разбора — подготовить и «✓ Выложил на сайт»
            from ..services import site as site_svc
            c = ctx.db.get(PartCatalog, i.catalog_id)
            site_svc.notify_post(ctx.db, ctx.branch.id, f"{i.code} {c.name if c else ''} · {r.final_price:.0f} ₴",
                                 f"/razbor/parts/{i.id}#site", skip=ctx.user.id)
        ctx.db.commit()
        flash(ctx.request, f"{i.code} — цена {r.final_price} ₴ утверждена" + (" — деталь в наличии, кладовщик разбора выложит её на сайт" if r.kind == "new" else ""))
    return _to(_prices_back(ctx, r, back))


@router.post("/razbor/prices/{rid}/decline")
def razbor_price_decline(rid: str, ctx: Ctx = Depends(get_ctx), answer: str = Form(""), back: str = Form("")):
    ctx.need("razbor.price")
    from ..services import razbor_price as rp
    r = _price_req(ctx, rid)
    err = rp.decline(ctx.db, r, ctx.user, answer)
    if err:
        flash(ctx.request, err, "error")
    else:
        ctx.db.commit()
        flash(ctx.request, "Отказано — кладовщик разбора увидит причину" if r.kind == "new" else "Отказано — цена осталась прежней")
    return _to(_prices_back(ctx, r, back))


@router.post("/razbor/prices/donor/{did}/approve-all")
def razbor_price_approve_all(did: str, ctx: Ctx = Depends(get_ctx)):
    """«Утвердить все по машине» — по ценам, которые указал кладовщик."""
    ctx.need("razbor.price")
    from ..models.razbor import RazborPrice
    from ..services import razbor_price as rp
    d = _donor(ctx, did)
    n = 0
    for r in ctx.db.scalars(select(RazborPrice).join(StockItem, StockItem.id == RazborPrice.stock_item_id).where(
            StockItem.donor_id == d.id, RazborPrice.status == "pending", RazborPrice.kind == "new")):
        if not rp.approve(ctx.db, r, ctx.user):
            n += 1
    if n:   # 26.11.2026: одно сообщение на машину
        from ..services import site as site_svc
        site_svc.notify_post(ctx.db, ctx.branch.id, f"{d.code} {d.make} {d.model}: утверждено деталей — {n}",
                             "/razbor?v=parts&f=nosite", skip=ctx.user.id)
    ctx.db.commit()
    flash(ctx.request, f"{d.code} {d.make} {d.model}: утверждено деталей — {n}")
    return _to(f"/razbor/prices?tab=new")


async def _sell(request: Request, ctx: Ctx, i: StockItem, form, back: str):
    from ..models.razbor import CHANNELS
    action = str(form.get("action", "reserve"))
    args = dict(qty=_dec(form.get("qty"), "1"), price=_dec(form.get("price")), buyer_name=str(form.get("buyer_name", "")),
                buyer_phone=str(form.get("buyer_phone", "")),
                delivery=str(form.get("delivery", "pickup")) if form.get("delivery") in DELIVERY else "pickup",
                pay_method=str(form.get("pay_method", "cash")) if form.get("pay_method") in PAY_METHODS else "cash")
    if action == "sold":
        res = svc.sell_now(ctx.db, ctx.branch.id, i, ttn=str(form.get("ttn", "")), **args)
        if not isinstance(res, str):
            res.channel = str(form.get("channel", "")) if form.get("channel") in CHANNELS else ""
            res.paid = True
    else:
        res = svc.reserve_for_buyer(ctx.db, ctx.branch.id, i, comment=str(form.get("comment", "")),
                                    np_address=str(form.get("np_address", "")), cod=form.get("cod") == "1",
                                    channel=str(form.get("channel", "")) if form.get("channel") in CHANNELS else "", **args)
    if isinstance(res, str):
        flash(request, res, "error")
    else:
        ctx.db.commit()
        flash(request, f"{i.code} — продано" if action == "sold" else
              f"{i.code} в резерве под покупателя" + (" — теперь во вкладке «Отправить»" if args["delivery"] != "pickup" else ""))
    return _to(back)


@router.post("/razbor/parts/{iid}/sell")
async def part_sell(iid: str, request: Request, ctx: Ctx = Depends(get_ctx)):
    """Резерв под покупателя или сразу «Продано»."""
    ctx.need("razbor.sell")
    i = _item(ctx, iid)
    form = await request.form()
    return await _sell(request, ctx, i, form, back=f"/razbor/parts/{iid}")


@router.post("/razbor/parts/{iid}/writeoff")
async def part_writeoff(iid: str, request: Request, ctx: Ctx = Depends(get_ctx)):
    """28.11.2026 (брат): «Попросить списать» — решает директор / зам / админ («Списания и недостачи»)."""
    ctx.need("razbor.manage")
    i = _item(ctx, iid)
    form = await request.form()
    photo = ""
    f = form.get("photo")
    if f is not None and hasattr(f, "read"):
        data = await f.read()
        if data:
            photo = svc.save_photo(data)
    err = svc.writeoff(ctx.db, ctx.branch.id, i, _dec(str(form.get("qty", "1")), "1"), str(form.get("reason", "")),
                       ctx.user, photo)
    if err:
        flash(ctx.request, err, "error")
    else:
        ctx.db.commit()
        flash(ctx.request, "Отправлено директору — деталь отложена до решения")
    return _to(f"/razbor/parts/{iid}")


@router.post("/razbor/sales/{sid}")
async def sale_update(sid: str, request: Request, ctx: Ctx = Depends(get_ctx)):
    """Резерв → продано (самовывоз) / отправлено (ТТН) → получено и оплачено / возврат; отмена резерва."""
    ctx.need("razbor.sell")
    s = ctx.db.get(UsedSale, _uuid(sid))
    if not s or s.branch_id != ctx.branch.id:
        raise Forbidden()
    form = await request.form()
    action = str(form.get("action", "sold"))
    back = str(form.get("back", ""))
    back = back if back.startswith("/") and not back.startswith("//") else f"/razbor/parts/{s.stock_item_id}"
    pm = str(form.get("pay_method")) if form.get("pay_method") in PAY_METHODS else None
    err, msg = "", ""
    if action == "pack":   # 12.11.2026: кладовщик достал и упаковал → «Готово к выдаче / к отправке»
        cid = _uuid(str(form.get("carrier_id", ""))) if form.get("carrier_id") else None
        err = svc.pack(ctx.db, s, ctx.user, str(form.get("place", "")), cid, str(form.get("ttn", "")))
        msg = ("Готово к отправке" if svc.is_ship(s) else "Готово к выдаче — ждём покупателя") + \
              (f" · лежит: {s.place}" if s.place else "")
    elif action == "unpack":
        svc.unpack(ctx.db, s)
        msg = "Снова «Подготовить»"
    elif action == "cancel":
        svc.cancel_reserve(ctx.db, s)
        msg = "Резерв отменён — деталь снова свободна"
    elif action == "ship":
        err = svc.ship(ctx.db, s, str(form.get("ttn", "")), cod=form.get("cod") == "1" if "cod" in form else None,
                       paid=form.get("paid") == "1")
        msg = f"Отправлено, ТТН {s.ttn}" if s.ttn else "Отправлено"
    elif action == "complete":
        err = svc.complete(ctx.db, s, pm)
        msg = "Покупатель получил, деньги есть — продано"
    elif action == "return":
        err = svc.return_sale(ctx.db, s, str(form.get("note", "")))
        msg = "Возврат: деталь снова на складе разбора"
    elif action == "save":   # поправить данные покупателя / адрес / ТТН
        s.buyer_name = str(form.get("buyer_name", s.buyer_name)).strip()[:160]
        s.buyer_phone = osvc.norm_phone(str(form.get("buyer_phone", s.buyer_phone)))
        s.np_address = str(form.get("np_address", s.np_address or "")).strip()[:200]
        if form.get("ttn") is not None:
            s.ttn = str(form.get("ttn", "")).strip()[:40]
        if form.get("place") is not None:
            s.place = str(form.get("place", "")).strip()[:60]
        if form.get("carrier_id"):
            s.carrier_id = _uuid(str(form.get("carrier_id")))
        if form.get("price") and s.status in ("reserved", "sent"):
            s.price = ssvc.money(_dec(form.get("price")))
        msg = "Сохранено"
    elif s.status == "reserved":
        svc.mark_sold(ctx.db, s, price=_dec(form.get("price")) if form.get("price") else None,
                      ttn=str(form.get("ttn", "")), pay_method=pm)
        s.paid = True
        msg = "Продано"
    if err:
        ctx.db.rollback()
        flash(request, err, "error")
    else:
        ctx.db.commit()
        if msg:
            flash(request, msg)
    return _to(back)


@router.get("/razbor/files/{name}")
def razbor_file(name: str, ctx: Ctx = Depends(get_ctx)):
    ctx.need("razbor.view", "parts.pick", "stock.view")
    path = (svc.PHOTO_DIR / name).resolve()
    if svc.PHOTO_DIR.resolve() not in path.parents or not path.exists():
        raise Forbidden()
    return FileResponse(path, headers={"Cache-Control": "private, max-age=86400"})


# ======================= Экспорт =======================
@router.get("/razbor/export.{fmt}")
def export(fmt: str, ctx: Ctx = Depends(get_ctx)):
    ctx.need("razbor.export")
    # 22.11.2026 (брат): один файл для сайта — б/у разбора и новые на продажу (колонка «Тип»)
    from ..services import site as site_svc
    site_svc.sync_leftovers(ctx.db, ctx.branch.id)
    rows = svc.export_rows(ctx.db, ctx.branch.id) + site_svc.export_rows(ctx.db, ctx.branch.id)
    ctx.db.commit()
    stamp = date.today().strftime("%Y-%m-%d")
    makers = {"xlsx": (svc.export_xlsx, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
              "csv": (svc.export_csv, "text/csv; charset=utf-8"), "json": (svc.export_json, "application/json"),
              "zip": (svc.export_zip, "application/zip")}
    if fmt not in makers:
        raise Forbidden()
    make, mime = makers[fmt]
    return Response(make(rows), media_type=mime,
                    headers={"Content-Disposition": f'attachment; filename="razbor-{stamp}.{fmt}"'})
