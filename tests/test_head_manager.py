"""«Главный менеджер» (06.12.2026, брат): маленькая СТО — один человек за менеджера и запчастиста; галочкой «Склад ведёт
главный менеджер» — ещё и за кладовщика (приход без ячейки под машину — «у менеджера», выдача мастерам)."""
from sqlalchemy import func, select

from app.db import SessionLocal, current_branch_id
from app.models import Branch, IssueRequest, Location, Notification, PurchaseLine, User, WoPart
from app.services import orders as osvc
from app.services import solo_keeper as sk

from .conftest import yes_all_works
from .test_step3 import _create, _ids
from .test_step6 import _as, _wo


def _solo(on: bool):
    with SessionLocal() as db:
        bid = db.scalar(select(Branch.id))
        current_branch_id.set(bid)
        sk.set_on(db, bid, on)
        db.commit()


def _uid(login_):
    with SessionLocal() as db:
        return db.scalar(select(User.id).where(User.login == login_))


def test_head_manager_role_and_pairs(client):
    gm, irina, oleg = _uid("glmen"), _uid("irina"), _uid("oleg")
    assert gm, "тестовый вход glmen заводится сам"
    with SessionLocal() as db:
        bid = db.scalar(select(Branch.id))
        partsmen = osvc.staff_by_role(db, bid, "partsman")
        managers = osvc.staff_by_role(db, bid, "manager")
        assert gm in {p.id for p in partsmen} and gm in {m.id for m in managers}
        assert osvc.paired_partsman(db, gm, partsmen).id == gm            # сам себе запчастист
        p_irina = osvc.paired_partsman(db, irina, partsmen)
        mine = [p for p in partsmen if p.works_with_id == irina]
        # 06.12.2026: у менеджера без своего запчастиста подбирает главный менеджер (маленькая СТО)
        assert (p_irina.id != gm) if mine else (p_irina.id == gm)
    _as(client, "glmen")
    page = client.get("/orders").text
    assert 'href="/my-orders"' in page and 'href="/purchases/by-partsman"' not in page
    assert client.get("/stock/receive").status_code == 403                # склад — только галочкой
    assert oleg


def test_head_manager_full_cycle_without_keeper(client):
    u, _ = _ids()
    gm = _uid("glmen")
    _solo(True)
    try:
        _as(client, "glmen")
        r = _create(client, scenario="A", photos=1, plate="ГМ0601ГМ", phone="0505550601", works="Замена колодок",
                    partsman_id=str(gm))
        url = r.json()["url"]
        wo = _wo(url)
        assert wo.manager_id == gm and wo.partsman_id == gm
        # подбирает сам (как запчастист) и согласует сам (как менеджер)
        client.post(f"{url}/parts", data={"name": "Колодки ГМ", "qty": "1", "cost": "800", "markup_pct": "25", "action": "order"})
        client.post(f"{url}/picking-done")
        yes_all_works(url)
        client.post(f"{url}/approval-done")
        with SessionLocal() as db:
            part = db.scalar(select(WoPart).where(WoPart.work_order_id == wo.id, WoPart.name == "Колодки ГМ"))
            pid = db.scalar(select(PurchaseLine.purchase_id).where(PurchaseLine.wo_part_id == part.id))
            # сообщений «самому себе» нет (подбор готов, на подбор, закажите)
            mine = db.scalar(select(func.count()).select_from(Notification).where(
                Notification.user_id == gm, Notification.work_order_id == wo.id,
                Notification.kind.in_(("picked", "works_sent", "to_order", "works_todo")))) or 0
        assert pid and mine == 0
        client.post(f"/purchases/{pid}", data={"action": "ordered", "supplier_new": "Поставщик ГМ"})
        # приход: под машину ячейку не выбирает — «у менеджера», сразу в резерве под наряд
        page = client.get("/stock/receive").text
        assert "— у менеджера (под машину) —" in page
        client.post(f"/purchases/{pid}/receive", data={"invoice": "ТН-ГМ-1", "no_cell": "1"})
        with SessionLocal() as db:
            part = db.get(WoPart, part.id)
            assert part.status == "reserved"
            line = db.scalar(select(PurchaseLine).where(PurchaseLine.wo_part_id == part.id))
            assert line.received and db.get(Location, line.location_id).label == sk.HOLD_LABEL
        # мастер просит выдачу — главный менеджер выдаёт сам
        _as(client, "andrey")
        client.post(f"{url}/issue-request", data={})
        _as(client, "glmen")
        with SessionLocal() as db:
            rid = db.scalar(select(IssueRequest.id).where(IssueRequest.work_order_id == wo.id))
        menu = client.get("/stock/issues").text
        assert 'href="/stock/issues"' in menu and 'href="/ready"' not in menu   # один пункт «Запросы на выдачу»
        client.post(f"/stock/issues/{rid}/issue")
        assert _wo(url).status == "work"
        # на склад без машины — по-прежнему с ячейкой
        r = client.post("/purchases/new", data={"supplier_new": "Поставщик ГМ"})
        assert r.status_code == 200
    finally:
        _solo(False)
    # выключили — права склада сняты
    _as(client, "glmen")
    assert client.get("/stock/receive").status_code == 403


def test_receive_without_cell_still_refused_for_keeper(client):
    """Обычный кладовщик (большая СТО) по-прежнему без ячейки не принимает — «у менеджера» только главному менеджеру."""
    _as(client, "pavel")
    page = client.get("/stock/receive").text
    assert "— у менеджера (под машину) —" not in page
