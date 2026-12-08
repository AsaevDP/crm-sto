"""Имитация роста СТО (08.12.2026, брат): маленькая → маленькая + менеджер → средняя → большая.

Как обычная имитация (scripts/simulate.py) — только кнопками, под тем сотрудником, кто это делает в жизни; в базу
напрямую не пишется. На каждом этапе: нанимаем / увольняем людей, применяем вариант в «Как устроена СТО», проводим
несколько машин от приёмки до выдачи, проверяем доступы (главный / старший менеджер), обходим меню каждого.

Своя база — data/growth (рабочую не трогает). Время не переносится: всё «сегодня».
    .venv\\Scripts\\python scripts\\sim_growth.py   →   data/growth/crm.db + data/growth/report.md
"""
import os
import random
import re
import shutil
import sys
import uuid
from collections import Counter
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SIM = ROOT / "data" / "growth"
sys.path.insert(0, str(ROOT))

if SIM.exists():
    shutil.rmtree(SIM)
SIM.mkdir(parents=True)
os.environ["DATABASE_URL"] = f"sqlite:///{(SIM / 'crm.db').as_posix()}"
os.environ["CRM_DATA_DIR"] = str(SIM)
os.environ.pop("DEMO", None)

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import select  # noqa: E402

from app import models as M  # noqa: E402
from app.db import SessionLocal  # noqa: E402
from app.main import app  # noqa: E402

rnd = random.Random(812)
PHOTO = sorted((ROOT / "app" / "demo" / "photos").glob("*.jpg"))[0].read_bytes()
TODAY = date.today()


# ================================================================ отчёт
class Report:
    def __init__(self):
        self.stage = "подготовка"
        self.fails, self.logic, self.notes = [], [], []
        self.ok = Counter()
        self.orders = Counter()
        self.pages = 0

    def fail(self, who, what, path, problem):
        self.fails.append((self.stage, who, what, path, problem))

    def check(self, cond, what, detail=""):
        if not cond:
            self.logic.append((self.stage, what, detail))
        return cond


R = Report()
FLASH_ERR = re.compile(r'<div class="flash error" role="status">(.*?)</div>', re.S)
PASS = {}


class People:
    def __init__(self):
        self.c = {}

    def __call__(self, login) -> TestClient:
        if login not in self.c:
            c = TestClient(app)
            r = c.post("/login", data={"login": login, "password": PASS.get(login, login + "123")}, follow_redirects=False)
            if r.status_code != 303:
                R.fail(login, "вход", "/login", f"не пустило ({r.status_code})")
            self.c[login] = c
        return self.c[login]

    def forget(self, login):
        self.c.pop(login, None)


P = People()


def post(who, path, data=None, files=None, what="", fetch=False, expect=None):
    """expect — какой код ответа ДОЛЖЕН быть (403 — «нельзя» это правильно)."""
    hdr = {"x-requested-with": "fetch"} if fetch else {}
    try:
        r = P(who).post(path, data=data or {}, files=files, headers=hdr, follow_redirects=not fetch and expect is None)
    except Exception as e:
        R.fail(who, what or path, path, f"ошибка сервера: {type(e).__name__}: {e}"[:300])
        return None
    if expect is not None:
        if r.status_code != expect:
            R.fail(who, what or path, path, f"ждали ответ {expect}, а пришёл {r.status_code}")
        else:
            R.ok[who] += 1
        return r
    if r.status_code >= 400:
        R.fail(who, what or path, path, f"ответ {r.status_code}: {r.text[:200]}".replace("\n", " "))
        return r
    if fetch or r.headers.get("content-type", "").startswith("application/json"):
        try:
            j = r.json()
            if isinstance(j, dict) and j.get("ok") is False:
                R.fail(who, what or path, path, "отказ: " + "; ".join(j.get("errors") or [str(j.get("error", ""))]))
        except ValueError:
            pass
        return r
    m = FLASH_ERR.search(r.text)
    if m:
        R.fail(who, what or path, path, "красное сообщение: " + re.sub(r"<[^>]+>", "", m.group(1)).strip())
    else:
        R.ok[who] += 1
    return r


def get(who, path, what="", expect=200):
    try:
        r = P(who).get(path)
    except Exception as e:
        R.fail(who, what or "открыть " + path, path, f"ошибка сервера: {type(e).__name__}: {e}"[:300])
        return None
    if r.status_code != expect:
        R.fail(who, what or "открыть " + path, path, f"ждали {expect}, ответ {r.status_code}")
    return r


def q(model, *where, order=None):
    with SessionLocal() as db:
        s = select(model).where(*where)
        if order is not None:
            s = s.order_by(order)
        return db.scalars(s).all()


def one(model, *where):
    with SessionLocal() as db:
        return db.scalar(select(model).where(*where).limit(1))


def user(login):
    return one(M.User, M.User.login == login)


def uid(login):
    return user(login).id


# ================================================================ люди и устройство СТО
def fire(login):
    u = user(login)
    if u and u.active:
        post("admin", f"/settings/users/{u.id}/dismiss", {"reason": "Ещё не наняли (имитация роста)",
                                                        "dismissed_on": str(TODAY)}, what=f"Уволить {login}")
        P.forget(login)


def hire(login):
    u = user(login)
    if u and not u.active:
        post("admin", f"/settings/users/{u.id}/rehire", what=f"Нанять {login}")


def create(login, name, role_code):
    if user(login):
        return hire(login)
    role = one(M.Role, M.Role.code == role_code)
    post("admin", "/settings/users", {"full_name": name, "login": login, "role_id": str(role.id),
                                      "password": login + "123", "pin": ""}, what=f"Новый сотрудник {name}")


def preset(key):
    post("admin", "/settings/structure/preset", {"key": key}, what=f"Вариант СТО: {key}")
    from app.services import structure as ss
    with SessionLocal() as db:
        bid = user("admin").branch_id
        looks = ss.looks_like(db, bid)
    R.check(looks == key, "«Сейчас ваша СТО похожа на» = выбранный вариант", f"похожа на {looks}, выбрали {key}")


def active_logins():
    return [u.login for u in q(M.User, M.User.active.is_(True)) if u.login != "admin"]


NAV = re.compile(r'<a[^>]+href="(/[^"#?]*)(?:\?[^"]*)?"[^>]*class="[^"]*nav-item', re.S)
NAV2 = re.compile(r'<nav[^>]*class="[^"]*side-nav[^"]*"[^>]*>(.*?)</nav>', re.S)


def sections_in_menu(expect_on: bool):
    """Выключенный раздел («Разбор», «Мойка») — нет в меню ни у кого; включённый — есть у директора."""
    for login in active_logins() + ["admin"]:
        r = get(login, "/", what="Главная")
        if r is None:
            continue
        has = {s: f'href="{s}"' in r.text for s in ("/razbor", "/wash")}
        if not expect_on:
            R.check(not any(has.values()), "выключенные разделы (разбор, мойка) не видны в меню", f"{login}: {has}")
        elif login == "director":
            R.check(all(has.values()), "включённые разделы видны директору", f"{has}")


def tour():
    """Каждый работающий: главная, все пункты своего меню, кружки (/api/notify), «Как устроена СТО» у админа."""
    for login in active_logins() + ["admin"]:
        r = get(login, "/", what="Главная")
        if r is None:
            continue
        links = set(re.findall(r'href="(/[a-z][a-z0-9/_-]*)"', r.text))
        menu = [h for h in links if not h.startswith(("/static", "/logout", "/photos", "/view-as", "/orders/", "/clients/"))]
        for h in sorted(menu)[:45]:
            rr = P(login).get(h)
            R.pages += 1
            if rr.status_code >= 500 or rr.status_code == 403:   # ссылка на странице ведёт на ошибку или «Нет доступа»
                R.fail(login, "ссылка на странице", h, f"ответ {rr.status_code}")
        rr = P(login).get("/api/notify")
        R.check(rr.status_code == 200, "кружки меню открываются", f"{login}: {rr.status_code}")
    get("admin", "/settings/structure", what="Как устроена СТО")
    get("admin", "/settings/structure?v=teams", what="Команды")


# ================================================================ склад
STOCK = [("Масло моторное 5W-30, 5 л", "Magnatec", "Castrol", 20, 1750), ("Фильтр масляный", "HU 7020", "MANN", 20, 230),
         ("Колодки тормозные передние", "GDB1550", "TRW", 10, 980), ("Фильтр воздушный", "LX 2620", "Mahle", 12, 350)]
JOBS = [("Плановое ТО", ["Масло моторное 5W-30, 5 л", "Фильтр масляный", "Фильтр воздушный"], ("Прокладка сливной пробки", "06L103801", "VAG", 60)),
        ("Замена передних колодок", ["Колодки тормозные передние"], ("Датчик износа колодок", "WK298", "Textar", 320)),
        ("Замена ремня генератора", [], ("Ремень поликлиновой", "6PK1070", "Gates", 640)),
        ("Компьютерная диагностика", [], None)]


def cells(keeper):
    if not q(M.Location):
        post(keeper, "/stock/locations", {"rack": "A", "shelves": "3", "places": "6"}, what="Стеллаж A")


def stock_purchase(pm, keeper):
    """Закупка на склад: заказ (запчастист / главный менеджер) → приёмка (кладовщик / главный менеджер)."""
    r = post(pm, "/purchases/new", {"supplier_new": "Автотехнікс"}, what="Закупка на склад")
    if r is None:
        return
    pid = r.url.path.rsplit("/", 1)[1]
    paste = "\n".join(f"{n}; {a}; {b}; {qty}; {c}" for n, a, b, qty, c in STOCK)
    post(pm, f"/purchases/{pid}/lines", {"paste": paste}, what="Строки списком")
    post(pm, f"/purchases/{pid}/ordered", {"back": "/my-orders" if pm != "pavel" else ""}, what="✓ Заказал (на склад)")
    receive(pid, keeper, need_cells=True)


def receive(pid, keeper, need_cells=None):
    lines = q(M.PurchaseLine, M.PurchaseLine.purchase_id == uuid.UUID(str(pid)), M.PurchaseLine.received.is_(False))
    if not lines:
        return
    locs = q(M.Location)
    data = {"all": str(pid), "invoice": f"ТТН-{rnd.randint(10000, 99999)}"}
    p = one(M.Purchase, M.Purchase.id == uuid.UUID(str(pid)))
    solo = keeper in ("glmen",)
    # под машину у главного менеджера (склад без кладовщика) — без ячейки, «у менеджера»; остальные — с ячейкой
    if need_cells or not (solo and p.work_order_id):
        from app.services import stock as ssvc
        for i, l in enumerate(lines):
            with SessionLocal() as db:
                dflt = ssvc.default_location(db, l.catalog_id) if l.catalog_id else None
            data[f"loc_{l.id}"] = str(dflt or locs[i % len(locs)].id)
    post(keeper, f"/purchases/{pid}/receive", data, what="✓ Принять на склад")
    p = one(M.Purchase, M.Purchase.id == uuid.UUID(str(pid)))
    R.check(p.status in ("received", "done", "closed") or not q(M.PurchaseLine, M.PurchaseLine.purchase_id == p.id,
                                                                M.PurchaseLine.received.is_(False)),
            "закупка принята полностью", f"{pid}: {p.status}")


# ================================================================ машина от приёмки до выдачи
N = [0]


def car():
    N[0] += 1
    k = N[0]
    return {"phone": f"+38067{8120000 + k:07d}", "name": f"Клиент Роста {k}", "plate": f"АА{1000 + k}ГР",
            "make": rnd.choice(("Toyota", "Skoda", "Volkswagen", "Hyundai")), "model": "Тест", "year": "2016",
            "mileage": str(100000 + k * 731)}


def order(mgr, pm, master, keeper, issuer=None):
    """Полный путь машины: приёмка (сценарий А) → работы и цены → подбор (со склада + под заказ) → согласование →
    заказ → приход → выдача мастеру → «Получил» → работы → оплата → выдача авто."""
    issuer = issuer or keeper
    job = rnd.choice(JOBS)
    c = car()
    data = {**c, "scenario": "A", "complaint": job[0], "works": job[0], "partsman_id": str(uid(pm)),
            "mechanic_id": str(uid(master)), "lift_id": "", "fuel_level": "50", "intake_items": ["docs"],
            "intake_token": f"g-{rnd.random()}"}
    r = post(mgr, "/orders/new", data, files=[("photos", ("p.jpg", PHOTO, "image/jpeg"))], what=f"Приёмка {c['plate']}", fetch=True)
    if r is None or r.status_code != 200:
        return None
    wid = uuid.UUID(r.json()["url"].rsplit("/", 1)[1])
    url = f"/orders/{wid}"
    wo = lambda: one(M.WorkOrder, M.WorkOrder.id == wid)   # noqa: E731
    R.orders[R.stage] += 1
    # Работы: цена и исполнитель → на подбор
    for w in q(M.WoWork, M.WoWork.work_order_id == wid):
        post(mgr, f"{url}/works/{w.id}", {"name": w.name, "pricing": "fixed", "rate": "900", "qty": "1", "time_h": "1",
                                          "mechanic_id": str(uid(master))}, what="Цена и исполнитель")
    no_parts = not job[1] and not job[2]
    if wo().works_sent_at is None:
        post(mgr, f"{url}/works-sent", {"no_parts": "1"} if no_parts else {}, what="Работы записаны → на подбор")
    # Подбор
    w0 = q(M.WoWork, M.WoWork.work_order_id == wid)[0]
    if not no_parts:
        for name in job[1]:
            cat = one(M.PartCatalog, M.PartCatalog.name == name)
            post(pm, f"{url}/parts", {"catalog_id": str(cat.id) if cat else "", "name": name, "qty": "1", "cost": "",
                                      "markup_pct": "35", "wo_work_id": str(w0.id), "action": "auto"}, what=f"Подбор со склада: {name}")
        if job[2]:
            n, a, b, cost = job[2]
            post(pm, f"{url}/parts", {"name": n, "article": a, "brand": b, "qty": "1", "cost": str(cost), "markup_pct": "35",
                                      "wo_work_id": str(w0.id), "action": "order"}, what=f"Заказать: {n}")
    # сценарий А: работы из приёмки уже ушли на подбор. Деталей не нужно — менеджер «Запчасти не нужны» (08.12.2026),
    # иначе запчастист «Подбор завершён»
    if no_parts and wo().works_sent_at is not None and not wo().works_no_parts:
        post(mgr, f"{url}/works-sent", {"no_parts": "1"}, what="Запчасти не нужны — сразу к звонку")
        R.check(wo().works_no_parts, "менеджер отменил подбор — запчасти не нужны", wo().number)
    elif wo().works_sent_at is not None and wo().picked_at is None:
        post(pm, f"{url}/picking-done", what="Подбор завершён")
    # Звонок клиенту
    for w in q(M.WoWork, M.WoWork.work_order_id == wid, M.WoWork.approval == "pending"):
        post(mgr, f"{url}/works/{w.id}/approval", {"value": "yes"}, what="Клиент согласен на работу", fetch=True)
    for p in q(M.WoPart, M.WoPart.work_order_id == wid, M.WoPart.approval == "pending"):
        post(mgr, f"{url}/parts/{p.id}/approval", {"value": "yes"}, what="Клиент берёт запчасть", fetch=True)
    post(mgr, f"{url}/approval-done", {"no_parts": "1"} if no_parts else {}, what="Согласовал с клиентом")
    st = wo().status
    R.check(st in ("waiting", "instock", "work"), "после согласования: ждём / на складе / в работе", f"{wo().number}: {st}")
    # Заказ у поставщика и приход
    if st == "waiting":
        post(pm, f"/my-orders/wo/{wid}/supplier", {"supplier_new": "Элит-Украина"}, what="Поставщик на весь наряд")
        post(pm, f"/my-orders/wo/{wid}/ordered", {"expected_on": str(TODAY + timedelta(days=1))}, what="✓ Заказал всё")
        for pu in q(M.Purchase, M.Purchase.work_order_id == wid, M.Purchase.status.in_(("ordered", "partial"))):
            receive(pu.id, keeper)
        st = wo().status
        R.check(st == "instock", "запчасти пришли → «На складе»", f"{wo().number}: {st}")
    # Выдача мастеру
    if wo().status == "instock":
        post(master, f"{url}/issue-request", {"comment": ""}, what="Запросить выдачу")
        for rq in q(M.IssueRequest, M.IssueRequest.work_order_id == wid, M.IssueRequest.status == "new"):
            post(issuer, f"/stock/issues/{rq.id}/issue", {"back": "/stock/issues"}, what="Выдано")
        for rq in q(M.IssueRequest, M.IssueRequest.work_order_id == wid, M.IssueRequest.status == "issued",
                    M.IssueRequest.received_at.is_(None)):
            post(master, f"/stock/issues/{rq.id}/received", {"back": url}, what="✓ Получил")
        R.check(wo().status == "work", "после выдачи → «В работе»", f"{wo().number}: {wo().status}")
    # Ремонт
    for w in q(M.WoWork, M.WoWork.work_order_id == wid):
        if w.status != "done":
            post(master, f"{url}/works/{w.id}/state", {"action": "start"}, what=f"Начал: {w.name}")
            post(master, f"{url}/works/{w.id}/state", {"action": "done"}, what=f"Выполнено: {w.name}")
    R.check(wo().status == "ready", "все работы выполнены → «Готово»", f"{wo().number}: {wo().status}")
    # Оплата и выдача
    from app.services import money as msvc
    with SessionLocal() as db:
        due = msvc.totals(db, db.get(M.WorkOrder, wid)).due
    if due > 0:
        post(mgr, f"{url}/payments", {"amount": str(due), "method": rnd.choice(("cash", "terminal")), "purpose": "full",
                                      "token": f"t{rnd.random()}"}, what="Принять оплату")
    post(mgr, f"{url}/close", {"state": "ok", "defects": "", "advice": ""}, what="Выдать авто")
    R.check(wo().status == "closed", "после выдачи наряд закрыт", f"{wo().number}: {wo().status}")
    return wid


def open_order(mgr, pm, master):
    """Наряд, который остаётся открытым (для проверок доступа)."""
    c = car()
    data = {**c, "scenario": "A", "complaint": "Проверка доступа", "works": "Диагностика подвески", "partsman_id": str(uid(pm)),
            "mechanic_id": str(uid(master)), "lift_id": "", "fuel_level": "50", "intake_items": ["docs"],
            "intake_token": f"g-{rnd.random()}"}
    r = post(mgr, "/orders/new", data, files=[("photos", ("p.jpg", PHOTO, "image/jpeg"))], what="Приёмка (останется открытым)", fetch=True)
    return uuid.UUID(r.json()["url"].rsplit("/", 1)[1]) if r is not None and r.status_code == 200 else None


def default_partsman(mgr):
    """Кого подставляет приёмка этому менеджеру (выбранный в списке «Запчастист»)."""
    r = get(mgr, "/orders/new", what="Приёмка — кто подставлен запчастистом")
    m = re.search(r'name="partsman_id">.*?<option value="([0-9a-f-]{36})" selected', r.text, re.S) if r is not None else None
    return one(M.User, M.User.id == uuid.UUID(m.group(1))).login if m else None


def close_open(wid, mgr, pm, master):
    """Довести открытый наряд до выдачи (перед увольнением главного менеджера)."""
    url = f"/orders/{wid}"
    for w in q(M.WoWork, M.WoWork.work_order_id == wid):
        post(mgr, f"{url}/works/{w.id}", {"name": w.name, "pricing": "fixed", "rate": "500", "qty": "1", "time_h": "1",
                                          "mechanic_id": str(uid(master))}, what="Цена")
    post(mgr, f"{url}/works-sent", {"no_parts": "1"}, what="Работы — запчасти не нужны")
    for w in q(M.WoWork, M.WoWork.work_order_id == wid, M.WoWork.approval == "pending"):
        post(mgr, f"{url}/works/{w.id}/approval", {"value": "yes"}, fetch=True, what="Да")
    post(mgr, f"{url}/approval-done", {"no_parts": "1"}, what="Согласовал")
    for w in q(M.WoWork, M.WoWork.work_order_id == wid):
        post(master, f"{url}/works/{w.id}/state", {"action": "start"}, what="Начал")
        post(master, f"{url}/works/{w.id}/state", {"action": "done"}, what="Выполнено")
    from app.services import money as msvc
    with SessionLocal() as db:
        due = msvc.totals(db, db.get(M.WorkOrder, wid)).due
    if due > 0:
        post(mgr, f"{url}/payments", {"amount": str(due), "method": "cash", "purpose": "full", "token": f"t{rnd.random()}"}, what="Оплата")
    post(mgr, f"{url}/close", {"state": "ok", "defects": "", "advice": ""}, what="Выдать авто")


# ================================================================ этапы
def stage_small():
    R.stage = "1. Маленькая СТО"
    for lg in ("irina", "oleg", "pavel", "dmitro", "sergey", "deputy", "buh", "motor", "moyka", "detail", "glav"):
        fire(lg)
    preset("small")
    with SessionLocal() as db:
        from app.services import solo_keeper as sk
        R.check(sk.is_on(db, user("admin").branch_id), "маленькая СТО: склад ведёт главный менеджер", "")
    cells("glmen")
    stock_purchase("glmen", "glmen")
    for master in ("andrey", "elektro", "andrey", "elektro", "andrey"):
        order("glmen", "glmen", master, "glmen")
    R.check(default_partsman("glmen") == "glmen", "главному менеджеру подставляется он сам (сам себе запчастист)",
            str(default_partsman("glmen")))
    sections_in_menu(False)
    tour()


def stage_small2():
    R.stage = "2. Маленькая + менеджер"
    hire("irina")
    preset("small2")
    R.check(default_partsman("irina") == "glmen", "менеджеру без своего запчастиста подставляется главный менеджер",
            str(default_partsman("irina")))
    for mgr, master in (("irina", "andrey"), ("glmen", "elektro"), ("irina", "elektro"), ("irina", "andrey"), ("glmen", "andrey")):
        order(mgr, "glmen", master, "glmen")
    # доступ: главный менеджер видит и меняет наряд Ирины, Ирина наряд главного — не видит
    wi = open_order("irina", "glmen", "andrey")
    wg = open_order("glmen", "glmen", "andrey")
    if wi and wg:
        get("glmen", f"/orders/{wi}", what="Главный менеджер открывает наряд менеджера")
        post("glmen", f"/orders/{wi}/assign", {"partsman_id": str(uid("glmen")), "mechanic_id": str(uid("andrey")), "lift_id": ""},
             what="Главный менеджер меняет наряд менеджера")
        get("irina", f"/orders/{wg}", what="Менеджер — наряд главного (нельзя)", expect=403)
        close_open(wi, "irina", "glmen", "andrey")
        close_open(wg, "glmen", "glmen", "andrey")
    tour()


def stage_mid():
    R.stage = "3. Средняя СТО"
    for lg in ("oleg", "pavel", "moyka", "buh"):
        hire(lg)
    post("admin", "/settings/structure/team", {"user_id": str(uid("oleg")), "team": str(uid("irina"))}, what="Команды: Олег к Ирине",
         fetch=True)
    preset("mid")
    with SessionLocal() as db:
        from app.services import solo_keeper as sk
        R.check(not sk.is_on(db, user("admin").branch_id), "средняя СТО: склад ведёт кладовщик", "")
    R.check(default_partsman("irina") == "oleg", "Ирине подставляется её запчастист из команды", str(default_partsman("irina")))
    stock_purchase("pavel", "pavel")
    for mgr, pm, master in (("irina", "oleg", "andrey"), ("glmen", "glmen", "elektro"), ("irina", "oleg", "elektro"),
                            ("glmen", "oleg", "andrey"), ("irina", "oleg", "andrey"), ("glmen", "glmen", "elektro")):
        order(mgr, pm, master, "pavel")
    tour()


def stage_big():
    R.stage = "4. Большая СТО"
    for lg in ("deputy", "glav", "dmitro", "motor", "detail", "sergey"):
        hire(lg)
    create("marina", "Марина Ткаченко", "manager")
    create("yuriy", "Юрий Кравчук", "partsman")
    post("admin", "/settings/structure/team", {"user_id": str(uid("yuriy")), "team": str(uid("marina"))}, what="Команды: Юрий к Марине",
         fetch=True)
    post("admin", f"/settings/structure/person/{uid('irina')}", {"senior": "1"}, what="Ирина — старший менеджер")
    post("admin", f"/settings/structure/person/{uid('andrey')}", {"senior": "1", "team": str(uid("irina"))}, what="Андрей — старший слесарь")
    fire("glmen")   # большая СТО: главного менеджера нет — вместо него старший менеджер
    preset("big")
    R.check(default_partsman("marina") == "yuriy", "Марине подставляется её запчастист", str(default_partsman("marina")))
    for mgr, pm, master, keeper in (("irina", "oleg", "andrey", "pavel"), ("marina", "yuriy", "sergey", "pavel"),
                                    ("marina", "yuriy", "elektro", "glav"), ("irina", "oleg", "motor", "glav"),
                                    ("marina", "oleg", "sergey", "pavel"), ("irina", "yuriy", "andrey", "glav")):
        order(mgr, pm, master, keeper)
    # доступ: старший менеджер видит наряд Марины, но только смотрит; Марина наряд Ирины не видит
    wm = open_order("marina", "yuriy", "sergey")
    wi = open_order("irina", "oleg", "andrey")
    if wm and wi:
        r = get("irina", f"/orders/{wm}", what="Старший менеджер открывает наряд Марины")
        R.check(r is not None and "вы смотрите как старший менеджер" in r.text, "у старшего — плашка «только просмотр»", "")
        post("irina", f"/orders/{wm}/assign", {"partsman_id": ""}, what="Старший менеджер пытается менять (нельзя)", expect=403)
        get("marina", f"/orders/{wi}", what="Менеджер — наряд старшего (нельзя)", expect=403)
        r = get("irina", "/orders?tab=all", what="Наряды у старшего менеджера")
        R.check(r is not None and one(M.WorkOrder, M.WorkOrder.id == wm).number in r.text, "старший видит наряд Марины в списке", "")
    # схема: подчинение по правилам
    from app.services import hierarchy as hs
    with SessionLocal() as db:
        org = hs.Org(hs.staff(db, user("admin").branch_id))
        b = lambda lg: (hs.boss_of(db.scalar(select(M.User).where(M.User.login == lg)), org) or M.User(login="—")).login   # noqa: E731
        R.check(b("andrey") == "irina", "старший слесарь подчиняется старшему менеджеру", b("andrey"))
        R.check(b("sergey") == "andrey", "слесарь подчиняется старшему слесарю", b("sergey"))
        R.check(b("pavel") == "glav", "кладовщик подчиняется главному кладовщику", b("pavel"))
        R.check(b("marina") == "irina", "менеджер подчиняется старшему менеджеру", b("marina"))
        R.check(b("irina") == "deputy", "старший менеджер подчиняется заму", b("irina"))
    sections_in_menu(True)
    tour()


def write_report(sec):
    out = [f"# Имитация роста СТО — {datetime.now():%d.%m.%Y %H:%M}", "",
           f"Время: {sec // 60} мин {sec % 60} с · действий без ошибок: {sum(R.ok.values())} · открыто страниц из меню: {R.pages} · нарядов по этапам: "
           + ", ".join(f"{k} — {v}" for k, v in R.orders.items()), "",
           f"## Ошибки кнопок и экранов: {len(R.fails)}"]
    out += [f"- **{s}** · {who} · {what} · `{path}` — {pr}" for s, who, what, path, pr in R.fails] or ["- нет"]
    out += ["", f"## Проверки логики не прошли: {len(R.logic)}"]
    out += [f"- **{s}** · {what}" + (f" — {d}" if d else "") for s, what, d in R.logic] or ["- нет"]
    (SIM / "report.md").write_text("\n".join(out), encoding="utf-8")
    print("\n".join(out))


if __name__ == "__main__":
    t0 = datetime.now()
    with TestClient(app):   # запуск программы: таблицы, роли, тестовые входы
        stage_small()
        stage_small2()
        stage_mid()
        stage_big()
    write_report(int((datetime.now() - t0).total_seconds()))
