"""29.11.2026 (брат): машину передали другому мастеру после выдачи запчастей — вместе с ней передаются уже выданные
запчасти и инструмент под наряд. В плашке «Вам передали этот наряд» — раскрывающийся список; одна кнопка «✓ Принял»
принимает и наряд, и всё это: инструмент числится на новом мастере, неподтверждённая выдача запчастей — «получено» им.
Отдельного «Подтвердить получение» до «Принял» нет (одно дело — «вам передали наряд»)."""
import uuid

from sqlalchemy import select

from app.db import SessionLocal, current_branch_id
from app.models import IssueRequest, IssueRequestLine, Tool, ToolRequest, User, WorkOrder, WoPart

from .conftest import login
from .test_receipt import _issued_tool


def _as(c, who):
    c.post("/logout")
    login(c, who, who + "123")


def _uid(login_):
    with SessionLocal() as db:
        return db.scalar(select(User.id).where(User.login == login_))


def test_handover_moves_parts_and_tools(client, monkeypatch):
    monkeypatch.setattr("app.services.badges._compact", lambda o: o)
    tool, rid, url = _issued_tool(client, "Съёмник (передача наряда)", "КА 2913 КА", "0502913000")
    wid = uuid.UUID(url.rsplit("/", 1)[1])
    andrey, motor = _uid("andrey"), _uid("motor")
    with SessionLocal() as db:   # наряд в работе у Андрея, ему выдали со склада деталь (ещё не нажал «Получил»)
        wo = db.get(WorkOrder, wid)
        current_branch_id.set(wo.branch_id)
        wo.status, wo.mechanic_id = "work", andrey
        p = WoPart(work_order_id=wid, name="Помпа тестовая", qty=1, price=1000, status="issued")
        db.add(p)
        db.flush()
        r = IssueRequest(work_order_id=wid, status="issued")
        db.add(r)
        db.flush()
        db.add(IssueRequestLine(request_id=r.id, wo_part_id=p.id, qty=1, issued_qty=1))
        # Андрей попросил ещё инструмент — кладовщик не выдал: просьба переходит новому мастеру
        other = db.scalar(select(Tool).where(Tool.holder_id.is_(None), Tool.id != tool.id, Tool.category != "personal"))
        open_tr = ToolRequest(tool_id=other.id, user_id=andrey, kind="issue", status="new", work_order_id=wid) if other else None
        if open_tr:
            db.add(open_tr)
        db.commit()
        req_id, open_id = r.id, open_tr.id if open_tr else None
    _as(client, "irina")   # менеджер передаёт машину мотористу
    r = client.post(f"/orders/{wid}/assign", data={"mechanic_id": str(motor), "partsman_id": "", "lift_id": "",
                                                   "manager_id": ""}, follow_redirects=False)
    assert r.status_code == 303
    _as(client, "motor")
    page = client.get(url).text
    assert 'id="ho-accept"' in page and "Вместе с машиной передают" in page
    assert "Помпа тестовая" in page and "Съёмник (передача наряда)" in page
    b = client.get("/api/notify").json()["badges"].get("/orders", [])
    assert any("вам передали наряд" in x["t"] and str(wid) in x["wo"] for x in b)
    assert not any("Подтвердить получение" in x["t"] and str(wid) in x["wo"] for x in b)   # одно дело, не два
    client.post(f"/orders/{wid}/handover-ack")
    with SessionLocal() as db:
        t = db.get(Tool, tool.id)
        assert t.holder_id == motor and t.work_order_id == wid
        tr = db.get(ToolRequest, rid)
        assert tr.user_id == motor and tr.received_at
        ir = db.get(IssueRequest, req_id)
        assert ir.received_at and ir.received_by == motor
        if open_id:
            ot = db.get(ToolRequest, open_id)
            assert ot.user_id == motor
            current_branch_id.set(ot.branch_id)
            ot.status = "cancel"
            db.commit()
    page = client.get(url).text
    assert 'id="ho-accept"' not in page
    # инструмент — у моториста, «Сдаю» потом жмёт он; у Андрея его больше нет
    _as(client, "andrey")
    assert "Съёмник (передача наряда)" not in client.get(f"/tools/staff/{andrey}").text
    with SessionLocal() as db:   # вернуть в шкаф и закрыть наряд — база общая
        wo = db.get(WorkOrder, wid)
        current_branch_id.set(wo.branch_id)
        wo.status = "cancel"
        db.commit()
    _as(client, "pavel")
    client.post(f"/tools/{tool.id}/returned")


def test_no_items_no_list(client):
    """Передали машину, где ничего не выдано, — списка нет, плашка как раньше."""
    from .test_step3 import _create
    _as(client, "irina")
    url = _create(client, scenario="A", photos=1, plate="КА 2914 КА", phone="0502914000").json()["url"]
    wid = url.rsplit("/", 1)[1]
    client.post(f"/orders/{wid}/assign", data={"mechanic_id": str(_uid("motor")), "partsman_id": "", "lift_id": "",
                                               "manager_id": ""})
    _as(client, "motor")
    page = client.get(url).text
    assert 'id="ho-accept"' in page and "Вместе с машиной передают" not in page
