"""27.11.2026 (брат): очередь у мастера можно выключить — ползунок «Выключить очередь» в колонке «Очереди мастеров»
(менеджер, директор, зам, админ). Выключена — нет «Моей очереди», номеров, «Обязательной», «Попросить первой»."""
from sqlalchemy import select

from app.db import SessionLocal
from app.models import MasterQueueRequest, User, WorkOrder, WoWork
from app.services import master_queue as mq

from .test_master_queue import _as, _order, _user


def test_queue_off_switch(client):
    w1, u1 = _order(client, "КА 7201 ВВ", "0507201000", 60)
    w2, u2 = _order(client, "КА 7202 ВВ", "0507202000", 60)
    andrey = _user("andrey")
    with SessionLocal() as db:
        bid = db.get(WorkOrder, w1).branch_id
        mq.set_strict(db, bid, andrey.id, True)
        db.commit()
    _as(client, "andrey")
    client.post(f"/orders/queue/{w2}/ask", data={"reason": "Клиент ждёт"})   # просьба висит до выключения
    # мастер сам выключить не может
    assert client.post("/orders/queue/off", data={"mech": str(andrey.id), "on": ""}).status_code == 403
    # менеджер видит ползунок и выключает
    _as(client, "irina")
    page = client.get("/orders/queue").text
    assert 'action="/orders/queue/off"' in page and "Очередь включена" in page
    client.post("/orders/queue/off", data={"mech": str(andrey.id), "on": ""})
    with SessionLocal() as db:
        assert mq.disabled(db, bid, andrey.id)
        col = mq.build(db, bid, ms=[db.get(User, andrey.id)])["cols"][andrey.id]
        assert col["disabled"] and not col["strict"] and all(b.pos is None for b in col["queue"])
        assert not mq.build(db, bid)["orders"][w1]["where"]          # «первая в очереди у …» не пишем
        assert db.scalar(select(MasterQueueRequest.status).where(MasterQueueRequest.work_order_id == w2)) == "cancelled"
    page = client.get("/orders/queue").text
    assert "Очередь выключена" in page and "/orders/queue/mode" not in page.split(f'id="m-{andrey.id}"')[1].split("</section>")[0]
    # 28.11.2026 (брат): у директора «Подсказка / Обязательная» остаются на месте, но серые и не нажимаются
    _as(client, "director")
    col = client.get("/orders/queue").text.split(f'id="m-{andrey.id}"')[1].split("</section>")[0]
    assert 'class="mq-mode off"' in col and "disabled" in col and "Очередь выключена" in col
    _as(client, "irina")
    # мастер: «Моей очереди» нет, начать можно любую (хотя режим был «Обязательная»)
    _as(client, "andrey")
    assert 'id="myq"' not in client.get("/orders").text
    with SessionLocal() as db:
        wk = db.scalar(select(WoWork).where(WoWork.work_order_id == w2, WoWork.name == "Работа очереди")).id
    client.post(f"{u2}/works/{wk}/state", data={"action": "start"})
    with SessionLocal() as db:
        assert db.get(WoWork, wk).status == "doing"
    # директор включает обратно
    _as(client, "director")
    client.post("/orders/queue/off", data={"mech": str(andrey.id), "on": "1"})
    with SessionLocal() as db:
        assert not mq.disabled(db, bid, andrey.id)
        mq.set_strict(db, bid, andrey.id, False)
        for wid in (w1, w2):
            db.get(WorkOrder, wid).status = "closed"
        db.commit()
