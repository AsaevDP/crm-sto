"""29.11.2026 (брат, проверка под мотористом):
1) «Подтвердить получение» только за инструмент — кружок ведёт в блок «Инструмент под наряд» (#tools), не в «Запчасти»;
   свёрнутый блок мигает своей полоской (app.js).
2) Мастер уже начал работы в наряде — «Добавить проблему» / «Диагностика готова» не мигают (у всех мастеров).
3) Запись идёт за ведущим мастером наряда: записали к мотористу, мастером наряда стал другой — запись у нового,
   у моториста нет «Приехали» и «Открыть наряд» (было «Нет доступа»)."""
import uuid
from datetime import date

from sqlalchemy import select

from app.db import SessionLocal, current_branch_id
from app.models import Appointment, User, WorkOrder, WoWork, WoWorkSession
from app.services import receipt as rc
from app.services import schedule as ssvc

from .conftest import login
from .test_receipt import _issued_tool


def _as(c, who):
    c.post("/logout")
    login(c, who, who + "123")


def _uid(login_):
    with SessionLocal() as db:
        return db.scalar(select(User.id).where(User.login == login_))


def test_tool_receipt_leads_to_tools_block(client, monkeypatch):
    monkeypatch.setattr("app.services.badges._compact", lambda o: o)   # каждый кружок отдельно (не склеивать)
    tool, rid, url = _issued_tool(client, "Съёмник (блок инструмента)", "КА 2911 КА", "0502911000")
    wid = url.rsplit("/", 1)[1]
    _as(client, "andrey")
    b = [x for x in client.get("/api/notify").json()["badges"].get("/orders", [])
         if any("Подтвердить получение" in g["t"] for g in x.get("go", []))]
    assert b and wid in b[0]["wo"]
    with SessionLocal() as db:
        parts_too = bool(rc.for_master(db, db.get(User, _uid("andrey")).branch_id, _uid("andrey")))
    assert b[0]["blk"] == ("#parts" if parts_too else "#tools")
    page = client.get(url).text
    assert 'id="tools"' in page and "btn-recv" in page
    client.post(f"/tool-requests/{rid}/received")
    _as(client, "pavel")
    client.post(f"/tools/{tool.id}/returned")


def test_queue_switch_has_badge_slots(client):
    """29.11.2026 (брат): плашки «Наряды | Очередь мастеров» — места для кружков (рисует app.js по /api/notify)."""
    _as(client, "irina")
    for page in ("/orders", "/orders/queue"):
        html = client.get(page).text
        assert 'data-qsw="orders"' in html and 'data-qsw="queue"' in html and html.count('class="mq-sw-n"') == 2


def test_boss_partsman_drafts_lead_to_todo(client):
    """30.11.2026 (брат): «черновики запчастиста» у директора — в «Заказы запчастистов → Заказать», плитка = кружок."""
    _as(client, "director")
    page = client.get("/purchases/by-partsman?st=todo").text
    assert "Заказать" in page and 'class="ptile' in page
    assert "/my-orders/wo/" not in page   # руководство только смотрит — «Открыть заказ» запчастиста не показываем
    assert "Ждём" in client.get("/purchases/by-partsman").text   # раздел открывается, как раньше, на «Ждём»


def _diag_badge(c):
    return [x for x in c.get("/api/notify").json()["badges"].get("/orders", []) if "диагностика" in x["t"]]


def test_no_problem_blink_after_master_started(client, monkeypatch):
    monkeypatch.setattr("app.services.badges._compact", lambda o: o)
    tool, rid, url = _issued_tool(client, "Съёмник (диагностика)", "КА 2912 КА", "0502912000")
    wid = uuid.UUID(url.rsplit("/", 1)[1])
    with SessionLocal() as db:   # наряд на диагностике у Андрея
        wo = db.get(WorkOrder, wid)
        current_branch_id.set(wo.branch_id)
        wo.status, wo.mechanic_id, wo.lead_diag_at = "diag", _uid("andrey"), None
        db.commit()
    _as(client, "andrey")
    assert any(str(wid) in x["wo"] for x in _diag_badge(client))
    with SessionLocal() as db:   # мастер уже начал работу в этом наряде (передали — а он работает)
        wo = db.get(WorkOrder, wid)
        current_branch_id.set(wo.branch_id)
        w = db.scalar(select(WoWork).where(WoWork.work_order_id == wid))
        db.add(WoWorkSession(work_order_id=wid, wo_work_id=w.id if w else None, mechanic_id=_uid("andrey")))
        db.commit()
    assert not any(str(wid) in x["wo"] for x in _diag_badge(client))
    with SessionLocal() as db:   # вернуть, база общая
        wo = db.get(WorkOrder, wid)
        current_branch_id.set(wo.branch_id)
        wo.status = "cancel"
        db.commit()
    client.post(f"/tool-requests/{rid}/received")
    _as(client, "pavel")
    client.post(f"/tools/{tool.id}/returned")


def test_appointment_follows_order_master(client):
    d = date.today().isoformat()
    _as(client, "irina")
    client.post("/schedule", data={"day": d, "time": "10:00", "duration": "60", "mechanic_id": str(_uid("motor")),
                                   "client_name": "Тусон Записанный", "phone": "0673354000", "car": "Hyundai Tucson",
                                   "plate": "АХ 3354 КО", "work": "Двигатель троит"})
    with SessionLocal() as db:
        a = db.scalar(select(Appointment).where(Appointment.client_name == "Тусон Записанный"))
    client.post(f"/schedule/{a.id}/status", data={"status": "arrived"})
    with SessionLocal() as db:
        wid = db.get(Appointment, a.id).work_order_id
        assert db.get(WorkOrder, wid).mechanic_id == _uid("motor")
    # при приёмке менеджер выбрал мастером Андрея
    r = client.post(f"/orders/{wid}/intake", data={"mode": "save", "phone": "0673354000", "name": "Тусон Записанный",
                                                   "plate": "АХ 3354 КО", "make": "Hyundai", "model": "Tucson",
                                                   "complaint": "Двигатель троит", "scenario": "B", "fuel_level": "50",
                                                   "mechanic_id": str(_uid("andrey"))})
    assert r.json()["ok"], r.text
    with SessionLocal() as db:
        wo = db.get(WorkOrder, wid)
        current_branch_id.set(wo.branch_id)
        wo.intake_pending = False   # приёмка оформлена (фото / пробег здесь не проверяем)
        db.commit()
        assert wo.mechanic_id == _uid("andrey")
        assert db.get(Appointment, a.id).mechanic_id == _uid("andrey")   # запись перешла к новому мастеру
        bid = wo.branch_id
        assert not ssvc.master_signals(db, bid, _uid("motor"))["arrived"]
        assert any(x.id == a.id for x in ssvc.master_signals(db, bid, _uid("andrey"))["arrived"])
        # и наоборот: запись осталась на старом мастере (старые данные) — «Приехали» ему не показываем
        ap = db.get(Appointment, a.id)
        ap.mechanic_id = _uid("motor")
        db.flush()
        assert not ssvc.master_signals(db, bid, _uid("motor"))["arrived"]
        db.rollback()
    _as(client, "motor")
    assert "Тусон Записанный" not in client.get("/schedule").text
    with SessionLocal() as db:
        wo = db.get(WorkOrder, wid)
        current_branch_id.set(wo.branch_id)
        wo.status = "cancel"
        db.commit()
