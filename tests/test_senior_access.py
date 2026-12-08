"""08.12.2026 (брат): загрузка запчастистов и мастеров при приёмке; главный менеджер видит и меняет все наряды;
старший менеджер видит наряды всех менеджеров (как свои: открытые + 3 дня), но только смотрит."""
import uuid

from sqlalchemy import select

from app.db import SessionLocal, current_branch_id
from app.models import User, WorkOrder
from app.services import assign_load as al

from .test_step3 import _create
from .test_step6 import _as


def _u(db, login):
    return db.scalar(select(User).where(User.login == login))


def test_load_formula():
    # пример из обсуждения: у Олега 6 нарядов и 10 позиций, у Юрия 4 наряда и 30 позиций
    assert al._pct({"oleg": (6, 10), "yuriy": (4, 30)}) == {"oleg": 43, "yuriy": 57}
    assert al._pct({"a": (2, 0), "b": (2, 0)}) == {"a": 50, "b": 50}          # позиций нет — только по нарядам
    assert al._pct({"a": (0, 0)}) == {"a": 0}


def test_intake_lists_team_and_load(client):
    with SessionLocal() as db:
        oleg, irina = _u(db, "oleg"), _u(db, "irina")
        current_branch_id.set(irina.branch_id)
        old, oleg.works_with_id = oleg.works_with_id, irina.id
        db.commit()
    try:
        _as(client, "irina")
        page = client.get("/orders/new").text
        assert 'label="Ваша команда"' in page and "Олег Запчастин · ваш ·" in page and " % · " in page and "поз." in page
        assert " ч</option>" in page                                           # у мастеров — часы
    finally:
        with SessionLocal() as db:
            current_branch_id.set(_u(db, "admin").branch_id)
            _u(db, "oleg").works_with_id = old
            db.commit()


def _order_of(client, login, plate, phone):
    _as(client, login)
    url = _create(client, scenario="A", photos=1, plate=plate, phone=phone).json()["url"]
    return uuid.UUID(url.rsplit("/", 1)[1])


def test_head_manager_sees_and_changes_all(client):
    wid = _order_of(client, "irina", "АА 0812 ГМ", "0670812001")
    _as(client, "glmen")
    assert client.get(f"/orders/{wid}").status_code == 200
    assert "менять нельзя" not in client.get(f"/orders/{wid}").text
    r = client.post(f"/orders/{wid}/assign", data={"partsman_id": "", "mechanic_id": "", "lift_id": ""}, follow_redirects=False)
    assert r.status_code in (200, 303)


def test_senior_manager_views_only(client):
    wid = _order_of(client, "glmen", "АА 0812 СМ", "0670812002")
    _as(client, "irina")                                                      # обычный менеджер — чужого не видит
    assert client.get(f"/orders/{wid}").status_code == 403
    with SessionLocal() as db:
        irina = _u(db, "irina")
        current_branch_id.set(irina.branch_id)
        irina.senior = True
        db.commit()
    try:
        _as(client, "irina")
        page = client.get(f"/orders/{wid}").text
        assert "вы смотрите как старший менеджер, менять нельзя" in page
        assert client.post(f"/orders/{wid}/assign", data={"partsman_id": ""}, follow_redirects=False).status_code == 403
        assert client.post(f"/orders/{wid}/messages", data={"text": "проверка"}, follow_redirects=False).status_code in (403, 404, 405)
        with SessionLocal() as db:
            assert db.get(WorkOrder, wid).number in client.get("/orders?tab=all").text   # в списке нарядов виден
    finally:
        with SessionLocal() as db:
            current_branch_id.set(_u(db, "admin").branch_id)
            _u(db, "irina").senior = False
            db.commit()
