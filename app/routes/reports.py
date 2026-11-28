"""Кабинет директора и заместителя (пункт 8). Директор видит прибыль и бухгалтерию (reports.finance),
заместитель — операционные отчёты: выручка, наряды, загрузка мастеров, склад (reports.view)."""
import csv
import io
from datetime import date

from fastapi import APIRouter, Depends, Request
from fastapi.responses import Response

from ..models.money import PAY_METHODS
from ..services import orders as osvc
from ..services import reports as svc
from ..web import Ctx, get_ctx

router = APIRouter()
# Кабинет (10.11.2026): два раздела — СТО и Разбор; у СТО отдельно «Выполненные работы» и «Проданные запчасти»
# 28.11.2026 (брат): крупный переключатель «СТО / Разбор / Бухгалтерия» — у каждого раздела свои вкладки и свои цифры;
# общая таблица «СТО и разбор» и кассы — только в «Бухгалтерии». Вкладку «Кварталы» убрали: при периоде «Год»
# кварталы видны в «Обзоре» и «Бухгалтерии».
SECTIONS = {"sto": "СТО", "razbor": "Разбор", "acc": "Бухгалтерия"}
SEC_INFO = {"sto": ("🔧", "наряды, работы, запчасти, мастера"), "razbor": ("🚗", "продажи б/у, доноры, списания"),
            "acc": ("📒", "кассы, СТО и разбор вместе, долги")}
TABS = {"overview": "Обзор", "works": "Выполненные работы", "parts": "Проданные запчасти", "staff": "Мастера",
        "losses": "Списания", "rzoverview": "Обзор", "razbor": "Продажи б/у", "donors": "Доноры",
        "rzlosses": "Списания", "accounting": "Бухгалтерия"}
TAB_SECTION = {"rzoverview": "razbor", "razbor": "razbor", "donors": "razbor", "rzlosses": "razbor", "accounting": "acc"}
SEC_FIRST = {"sto": "overview", "razbor": "rzoverview", "acc": "accounting"}
DOC_TABS = ("works", "parts", "razbor", "donors", "losses", "rzlosses")   # отчёты-документы: печать с правкой и Excel
GROUP_TABS = ("works", "parts")   # 28.11.2026: «По дням | По нарядам», сворачиваются


PERIOD_KINDS = ("week", "month", "quarter", "year", "custom")


def _p(period: str, y: int, n: int, f: str, t: str, p: str = "", d: str = ""):
    """Период Кабинета: новая панель дат (p, d, f, t); старые ссылки period=…&y=…&n=… тоже понимаем."""
    from ..services import periods
    if not p and (y or period in ("quarter", "year", "custom")):
        p = period if period in PERIOD_KINDS else "month"
        today = date.today()
        yy = y or today.year
        m = {"quarter": 3 * (n or (today.month - 1) // 3 + 1) - 2, "year": 1}.get(p, n or today.month)
        d = date(yy, max(1, min(m, 12)), 1).isoformat()
    return periods.parse(p, d, f, t, default="month", allowed=PERIOD_KINDS)


def _data(ctx: Ctx, tab: str, p) -> dict:
    db, bid = ctx.db, ctx.branch.id
    fin = ctx.can("reports.finance")
    out = {"fin": fin}
    if tab in ("overview", "rzoverview", "accounting"):   # 28.11.2026 (брат): итоги по направлениям СТО | Разбор | Всего
        out["dirs"] = svc.directions(db, bid, p.d1, p.d2)
    if tab in ("overview", "rzoverview", "accounting"):
        months = svc.dir_months(db, bid, p.d1.year)
        key = {"overview": "sto", "rzoverview": "rz", "accounting": "all"}[tab]
        out.update(months=months, ch=svc.chart(months, (key, key + "_profit") if fin else (key,)), mkey=key)
        if p.kind == "year":
            out["qlist"] = svc.dir_quarters(db, bid, p.d1.year)
    if tab == "overview":
        out.update(m=svc.money_for(db, bid, p.d1, p.d2), funnel=svc.orders_funnel(db, bid),
                   stock=svc.stock_value(db, bid), top=svc.mechanics_load(db, bid, p.d1, p.d2)[:5])
    elif tab == "rzoverview":
        from ..services import cabinet as cab
        rows = cab.donors(db, bid, p.d1, p.d2, fin).rows
        out.update(stock=svc.stock_value(db, bid), sales=cab.razbor_sales(db, bid, p.d1, p.d2, fin),
                   donors_top=sorted(rows, key=lambda x: -x["profit"])[:6], donors_n=len(rows))
    elif tab == "staff":
        out.update(load=svc.mechanics_load(db, bid, p.d1, p.d2))
    elif tab == "accounting":
        out.update(m=svc.money_for(db, bid, p.d1, p.d2), stock=svc.stock_value(db, bid))
        if fin:
            out.update(debts=svc.debts(db, bid), suppliers=svc.purchases_by_supplier(db, bid, p.d1, p.d2))
    elif tab in DOC_TABS:
        from ..services import cabinet as cab
        out.update(rep=cab.BUILDERS[tab](db, bid, p.d1, p.d2, fin))
    out["qtable"] = _qtable(tab, out)
    return out


# Строки таблицы «по кварталам»: (подпись, вид, откуда взять). Вид: sum — итоговая строка, sub — «в т. ч.», n — штуки.
Q_ROWS = {
    "overview": ("СТО", [("Выручка СТО", "sum", "sto.revenue", False), ("работы", "sub", "m.works", False),
                         ("запчасти", "sub", "m.parts", False), ("Нарядов оплачено", "n", "sto.n_orders", False),
                         ("Зарплата СТО", "", "sto.payroll", True), ("Прибыль СТО", "sum", "sto.profit", True)]),
    "rzoverview": ("Разбор", [("Выручка разбора", "sum", "razbor.revenue", False), ("покупателям", "sub", "razbor.sales", False),
                              ("в наряды СТО", "sub", "razbor.internal", False), ("Вложено в машины", "", "razbor.invested", True),
                              ("Зарплата разбора", "", "razbor.payroll", True), ("Прибыль разбора", "sum", "razbor.profit", True)]),
    "accounting": ("СТО и разбор", [("Выручка СТО", "", "sto.revenue", False), ("Выручка разбора", "", "razbor.revenue", False),
                                    ("Выручка всего", "sum", "all.revenue", False), ("Прибыль СТО", "", "sto.profit", True),
                                    ("Прибыль разбора", "", "razbor.profit", True), ("Прибыль всего", "sum", "all.profit", True)]),
}


def _qtable(tab: str, out: dict) -> dict | None:
    if not out.get("qlist") or tab not in Q_ROWS:
        return None
    title, rows = Q_ROWS[tab]

    def get(d, m, path):
        a, b = path.split(".")
        return getattr(m, b) if a == "m" else d[a][b]
    year_m = out.get("m")
    res = []
    for label, kind, path, fin_only in rows:
        if fin_only and not out["fin"]:
            continue
        vals = [None if q["future"] else get(q["d"], q["m"], path) for q in out["qlist"]]
        res.append((label, kind, vals, get(out["dirs"], year_m, path) if (year_m or not path.startswith("m.")) else sum(v for v in vals if v is not None)))
    return {"title": title, "rows": res}


def _tabs(ctx: Ctx, sec: str) -> dict:
    return {k: v for k, v in TABS.items() if TAB_SECTION.get(k, "sto") == sec}


def _sections(ctx: Ctx) -> list:
    """Крупный переключатель: (ключ, значок, название, подпись, первая вкладка). Без права «Прибыль и бухгалтерия» —
    третий раздел называется «Итоги» (кассы и выручка СТО и разбора, без прибыли и долгов)."""
    fin = ctx.can("reports.finance")
    out = []
    for k, name in SECTIONS.items():
        ic, sub = SEC_INFO[k]
        if k == "acc" and not fin:
            name, sub = "Итоги", "кассы, выручка СТО и разбора вместе"
        out.append((k, ic, name, sub, SEC_FIRST[k]))
    return out


def _qs(p) -> str:
    return p.qs


@router.get("/reports")
def reports(ctx: Ctx = Depends(get_ctx), tab: str = "", sec: str = "", period: str = "month", y: int = 0, n: int = 0,
            f: str = "", t: str = "", p: str = "", d: str = "", g: str = ""):
    ctx.need("reports.view", "reports.finance")
    if tab == "quarters":   # старые ссылки: вкладки «Кварталы» больше нет — кварталы в «Обзоре» за год
        tab, p = "overview", p or "year"
    if tab not in TABS:
        tab = SEC_FIRST.get(sec, "overview")
    sec = TAB_SECTION.get(tab, "sto")
    g = "day"   # 28.11.2026 (брат): только по дням, внутри дня — наряды (переключатель «По нарядам» убран)
    p = _p(period, y, n, f, t, p, d)
    from ..services.periods import Bar
    data = _data(ctx, tab, p)
    if tab in GROUP_TABS:
        from ..services import cabinet as cab
        data["groups_view"] = cab.grouped(data["rep"].rows, g)
    return ctx.render("reports/index.html", title="Кабинет", tab=tab, sec=sec, sections=_sections(ctx), tabs=_tabs(ctx, sec),
                      p=p, qs=_qs(p), bar=Bar(p, "/reports", {"tab": tab, **({"g": g} if tab in GROUP_TABS else {})}),
                      PAY_METHODS=PAY_METHODS, fmt_plate=osvc.fmt_plate, MONTHS=svc.MONTHS,
                      DOC_TABS=DOC_TABS, GROUP_TABS=GROUP_TABS, g=g, **data)


@router.get("/reports/doc")
def reports_doc(ctx: Ctx = Depends(get_ctx), tab: str = "works", period: str = "month", y: int = 0, n: int = 0,
                f: str = "", t: str = "", p: str = "", d: str = ""):
    """Отчётный документ: шапка с реквизитами и подписи берутся из шаблона, всё можно поправить на листе перед печатью."""
    ctx.need("reports.view", "reports.finance")
    if tab not in DOC_TABS:
        tab = "works"
    from ..services import settings as st
    p = _p(period, y, n, f, t, p, d)
    data = _data(ctx, tab, p)
    return ctx.render("reports/doc.html", title=f"{TABS[tab]} — {p.label}", tab=tab, p=p, qs=_qs(p),
                      tpl=st.get(ctx.db, ctx.branch.id, "report_doc"), **data)


@router.post("/reports/template")
async def reports_template(request: Request, ctx: Ctx = Depends(get_ctx)):
    """Сохранить шапку, подвал и подписи документа как шаблон — подставятся во все следующие отчёты."""
    ctx.need("reports.view", "reports.finance")
    from ..services import settings as st
    data = await request.json()
    st.put(ctx.db, ctx.branch.id, "report_doc", {k: str(data.get(k, ""))[:2000] for k in ("header", "footer", "signer1", "signer2")})
    ctx.db.commit()
    return {"ok": True}


@router.get("/reports/export.xlsx")
def reports_xlsx(ctx: Ctx = Depends(get_ctx), tab: str = "works", period: str = "month", y: int = 0, n: int = 0,
                 f: str = "", t: str = "", p: str = "", d: str = ""):
    """Отчёт-документ в Excel (.xlsx) — браузер предложит сохранить файл на ПК."""
    ctx.need("reports.view", "reports.finance")
    if tab not in DOC_TABS:
        tab = "works"
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    p = _p(period, y, n, f, t, p, d)
    rep = _data(ctx, tab, p)["rep"]
    wb = Workbook()
    ws = wb.active
    ws.title = TABS[tab][:31]
    ws.append([f"{rep.title} — {p.label}"])
    ws["A1"].font = Font(bold=True, size=13)
    ws.append([])
    ws.append([c[1] for c in rep.columns])
    for c in ws[3]:
        c.font = Font(bold=True)
        c.fill = PatternFill("solid", fgColor="EEEEF2")
    for r in rep.rows:
        ws.append([float(r[k]) if kind in ("num", "money") else r[k] for k, _, kind in rep.columns])
    total_row = ["Итого"] + ["" for _ in rep.columns[1:]]
    for i, (k, _, kind) in enumerate(rep.columns):
        if kind and k in rep.totals and i:
            total_row[i] = float(rep.totals[k])
    ws.append(total_row)
    for c in ws[ws.max_row]:
        c.font = Font(bold=True)
    for i, (k, _, kind) in enumerate(rep.columns, start=1):
        letter = ws.cell(row=3, column=i).column_letter
        ws.column_dimensions[letter].width = 14 if kind else max(12, min(40, max((len(str(r[k])) for r in rep.rows), default=10) + 2))
        if kind == "money":
            for row in ws.iter_rows(min_row=4, min_col=i, max_col=i):
                row[0].number_format = '# ##0.00'
                row[0].alignment = Alignment(horizontal="right")
    ws.freeze_panes = "A4"
    buf = io.BytesIO()
    wb.save(buf)
    return Response(buf.getvalue(), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="otchet_{tab}_{p.d1}_{p.d2}.xlsx"'})


@router.get("/reports/print")
def reports_print(ctx: Ctx = Depends(get_ctx), tab: str = "overview", period: str = "month", y: int = 0, n: int = 0,
                  f: str = "", t: str = "", p: str = "", d: str = ""):
    ctx.need("reports.view", "reports.finance")
    if tab in DOC_TABS:
        from fastapi.responses import RedirectResponse
        return RedirectResponse(f"/reports/doc?tab={tab}&{_qs(_p(period, y, n, f, t, p, d))}", status_code=303)
    if tab not in TABS or (tab == "accounting" and not ctx.can("reports.finance")):
        tab = "overview"
    p = _p(period, y, n, f, t, p, d)
    return ctx.render("reports/print.html", title=f"Отчёт — {TABS[tab]} — {p.label}", tab=tab, tabs=TABS, p=p,
                      PAY_METHODS=PAY_METHODS, MONTHS=svc.MONTHS, **_data(ctx, tab, p))


def _num(x) -> str:
    return str(x).replace(".", ",")


@router.get("/reports/export.csv")
def reports_csv(ctx: Ctx = Depends(get_ctx), tab: str = "overview", period: str = "month", y: int = 0, n: int = 0,
                f: str = "", t: str = "", p: str = "", d: str = ""):
    """Выгрузка в Excel (CSV с разделителем «;» — Excel открывает сразу)."""
    ctx.need("reports.view", "reports.finance")
    fin = ctx.can("reports.finance")
    p = _p(period, y, n, f, t, p, d)
    db, bid = ctx.db, ctx.branch.id
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";")
    if tab == "quarters":
        w.writerow(["Квартал", "Выручка", "Работы", "Запчасти", "Скидки", "Нарядов", "Средний чек",
                    *(["Себестоимость запчастей", "Зарплата", "Валовая прибыль", "Маржа %"] if fin else [])])
        for q in svc.quarters(db, bid, p.d1.year):
            if q["future"]:
                continue
            r = q["r"]
            w.writerow([f"{q['q']} кв. {p.d1.year}", _num(r.revenue), _num(r.works), _num(r.parts), _num(r.discount),
                        r.orders_paid, _num(r.avg_check),
                        *([_num(r.parts_cost), _num(r.payroll), _num(r.gross), r.margin_pct] if fin else [])])
    elif tab == "staff":
        w.writerow(["Мастер", "Работ выполнено", "Нормо-часов", "Сумма работ", "Нарядов"])
        for x in svc.mechanics_load(db, bid, p.d1, p.d2):
            w.writerow([x["u"].full_name, x["works"], _num(x["hours"]), _num(x["sum"]), x["orders"]])
    elif tab == "accounting" and fin:
        w.writerow(["Ждут оплаты (машина готова)"])
        w.writerow(["Наряд", "Клиент", "Итого", "Оплачено", "Остаток"])
        for d in svc.debts(db, bid):
            w.writerow([d["wo"].number, d["c"].full_name if d["c"] else "", _num(d["t"].total), _num(d["t"].paid), _num(d["t"].due)])
        w.writerow([])
        w.writerow(["Закупки по поставщикам", p.label])
        w.writerow(["Поставщик", "Закупок", "Сумма"])
        for s in svc.purchases_by_supplier(db, bid, p.d1, p.d2):
            w.writerow([s["name"], s["n"], _num(s["sum"])])
    else:
        w.writerow(["Месяц", "Выручка (пришло денег)", "По нарядам (оплачено)", "Нарядов", *(["Валовая прибыль"] if fin else [])])
        for r in svc.by_months(db, bid, p.d1.year):
            if not r["future"]:
                w.writerow([f"{r['m']} {p.d1.year}", _num(r["revenue"]), _num(r["billed"]), r.get("orders", 0),
                            *([_num(r["gross"])] if fin else [])])
    return Response(("﻿" + buf.getvalue()).encode("utf-8"), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="otchet_{tab}_{p.d1}_{p.d2}.csv"'})
