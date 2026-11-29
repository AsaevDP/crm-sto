"""29.11.2026 (брат): место в очереди мойки после смежных работ решает менеджер, который ведёт наряд.
- детейлер закончил химчистку, мойка ещё не начата — машина в очереди серая «ждёт решения менеджера» (мойщик не берёт),
  менеджеру наряда 🔴 «Поставьте в очередь», плитка «Поставить в очередь»;
- другой менеджер поставить / двигать её не может;
- «Первой» перед чужой машиной — сначала предупреждение, после «Да» менеджеру обогнанной машины — сообщение;
- машина встала — мойщику «можно мыть», «ждёт решения» снято;
- в очереди мыть некого — машина встаёт сама (менеджеру — для сведения)."""
from sqlalchemy import select

from app.db import SessionLocal, current_branch_id
from app.models import Notification, Role, User, WorkOrder, WoWork
from app.security import hash_secret
from app.services import wash as wsvc

from .conftest import login
from .test_wash import _intake, _wo_by_plate
from .test_wash_queue import _repair_car, _user


def _second_manager():
    with SessionLocal() as db:
        u = db.scalar(select(User).where(User.login == "manager2"))
        if u:
            return u
        role = db.scalar(select(Role).where(Role.code == "manager"))
        current_branch_id.set(role.branch_id)
        u = User(full_name="Марина Второва", login="manager2", role_id=role.id, password_hash=hash_secret("manager2123"),
                 branch_id=role.branch_id)
        db.add(u)
        db.commit()
        return u


def test_detailing_done_waits_for_manager_place(client):
    m2 = _second_manager()
    # чужая машина в очереди (её ведёт второй менеджер) — мыть можно
    login(client, "manager2", "manager2123")
    client.get("/wash/prices")
    assert _intake(client, "АА 2911 ЧЖ", "0672911001", ["Экспресс-мойка (поверхностная)"]).json()["ok"]
    client.post("/logout")
    other = _wo_by_plate("АА 2911 ЧЖ")
    # машина Ирины: ремонт сделан, химчистка детейлера и мойка мойщика
    wo = _repair_car(client, "АА 2911 МЕ", "0672911002", status="work")
    irina, detail, moyka = _user("irina"), _user("detail"), _user("moyka")
    current_branch_id.set(wo.branch_id)
    with SessionLocal() as db:
        db.get(WorkOrder, wo.id).manager_id = irina.id
        for x in db.scalars(select(WoWork).where(WoWork.work_order_id == wo.id)):
            if x.name == "Замена ремня ГРМ":
                x.status = "done"
        chem = WoWork(work_order_id=wo.id, name="Химчистка салона", mechanic_id=detail.id, pricing="fixed", rate=3500,
                      qty=1, price=3500, branch_id=wo.branch_id)
        db.add(chem)
        db.commit()
        cid = chem.id
    login(client, "detail", "detail123")
    for a in ("start", "done"):
        client.post(f"/orders/{wo.id}/works/{cid}/state", data={"action": a})
    client.post("/logout")
    with SessionLocal() as db:
        o = db.get(WorkOrder, wo.id)
        assert o.wash_pending_at is not None and "Химчистка салона" in (o.wash_pending_why or "")
        c = next(c for c in wsvc.board(db, wo.branch_id)["queue"] if c.o.id == wo.id)
        assert c.pending and c.blocked == wsvc.PENDING_WHY and not wsvc.can_take(moyka, c)
        assert db.scalar(select(Notification.id).where(Notification.work_order_id == wo.id, Notification.user_id == irina.id,
                                                       Notification.kind == "wash_place"))
    # второй менеджер (не ведёт наряд) поставить не может
    login(client, "manager2", "manager2123")
    client.post(f"/wash/{wo.id}/move", data={"where": "first", "back": "place"})
    with SessionLocal() as db:
        assert db.get(WorkOrder, wo.id).wash_pending_at is not None
    client.post("/logout")
    # Ирина: 🔴 и плитка; «Первой» — перед чужой машиной → сначала предупреждение
    login(client, "irina", "irina123")
    assert "машина готова к мойке — поставьте в очередь" in str(client.get("/api/notify").json()["badges"].get("/wash", []))
    page = client.get("/wash?tab=place").text
    assert "Поставить в очередь" in page and "В конец очереди" in page
    r = client.post(f"/wash/{wo.id}/move", data={"where": "first", "back": "place"}, follow_redirects=False)
    assert "cf=" in r.headers["location"]
    with SessionLocal() as db:
        assert db.get(WorkOrder, wo.id).wash_pending_at is not None       # без «Да» ничего не поменялось
    warn = client.get(r.headers["location"]).text
    assert "перед чужими машинами" in warn and "Марина Второва" in warn
    client.post(f"/wash/{wo.id}/move", data={"where": "first", "back": "place", "confirm": "1"})
    with SessionLocal() as db:
        o = db.get(WorkOrder, wo.id)
        assert o.wash_pending_at is None
        q = [c.o.id for c in wsvc.board(db, wo.branch_id)["queue"] if not c.blocked]
        assert q[0] == wo.id and other.id in q
        kinds = {(n.user_id, n.kind) for n in db.scalars(select(Notification))}
        assert (m2.id, "wash_jump") in kinds and (moyka.id, "wash_go") in kinds
    client.post("/logout")


def test_empty_queue_places_at_once(client, monkeypatch):
    """Мыть некого — нечестности нет: машина встаёт сама, менеджеру — для сведения."""
    wo = _repair_car(client, "АА 2911 ПУ", "0672911003", status="work")
    irina = _user("irina")
    current_branch_id.set(wo.branch_id)
    real = wsvc.board

    def only_this(db, bid):   # в общей тестовой базе есть другие машины — делаем вид, что мыть больше некого
        b = real(db, bid)
        b["queue"] = [c for c in b["queue"] if c.o.id == wo.id or c.blocked]
        return b
    monkeypatch.setattr(wsvc, "board", only_this)
    with SessionLocal() as db:
        o = db.get(WorkOrder, wo.id)
        o.manager_id = irina.id
        for x in db.scalars(select(WoWork).where(WoWork.work_order_id == wo.id, WoWork.name == "Замена ремня ГРМ")):
            x.status = "done"
        db.flush()
        assert wsvc.repair_done(db, o, by=None)
        assert o.wash_pending_at is None
        db.commit()
        assert db.scalar(select(Notification.id).where(Notification.work_order_id == wo.id, Notification.kind == "wash_placed"))
