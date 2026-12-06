"""Старшие, подчинение, команды (06.12.2026, брат): «Как устроена СТО → Подчинение / Команды»."""
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import select

from app.db import SessionLocal, current_branch_id
from app.models import PayBonus, PayrollAccrual, User
from app.services import hierarchy as hs
from app.services import pay_bonus as bsvc
from app.services import payweek as wsvc

from .test_step6 import _as


def _u(db, login):
    return db.scalar(select(User).where(User.login == login))


def _clean():
    with SessionLocal() as db:
        current_branch_id.set(_u(db, "admin").branch_id)
        for u in db.scalars(select(User)):
            u.senior, u.boss_id = False, None
            if u.role.code != "partsman":
                u.works_with_id = None
        db.commit()


def test_senior_one_per_role_and_position(client):
    try:
        _as(client, "admin")
        with SessionLocal() as db:
            a, s = _u(db, "andrey"), _u(db, "sergey")
            aid, sid = a.id, s.id
        client.post(f"/settings/structure/person/{aid}", data={"senior": "1"})
        with SessionLocal() as db:
            assert _u(db, "andrey").position == "Старший слесарь"
        client.post(f"/settings/structure/person/{sid}", data={"senior": "1"})      # новый старший — с прежнего снимается
        with SessionLocal() as db:
            assert not _u(db, "andrey").senior and _u(db, "sergey").senior
            # Андрей теперь подчиняется старшему слесарю, электрик и моторист — тоже (своего старшего нет)
            org = hs.Org(hs.staff(db, _u(db, "andrey").branch_id))
            assert hs.boss_of(_u(db, "andrey"), org).id == sid
            assert hs.boss_of(_u(db, "elektro"), org).id == sid
            # старший слесарь — главному менеджеру (старшего менеджера нет)
            assert hs.boss_of(_u(db, "sergey"), org).login == "glmen"
        # права и меню — как у обычного слесаря
        _as(client, "sergey")
        assert client.get("/settings/structure").status_code == 403
        # запчастисту «старшего» не бывает
        _as(client, "admin")
        with SessionLocal() as db:
            oid = _u(db, "oleg").id
        client.post(f"/settings/structure/person/{oid}", data={"senior": "1"})
        with SessionLocal() as db:
            assert not _u(db, "oleg").senior
    finally:
        _clean()


def test_default_bosses_and_senior_manager(client):
    try:
        with SessionLocal() as db:
            bid = _u(db, "irina").branch_id
            current_branch_id.set(bid)
            org = hs.Org(hs.staff(db, bid))
            boss = lambda login: hs.boss_of(_u(db, login), org)   # noqa: E731
            assert boss("director") is None
            assert boss("deputy").login == "director" and boss("buh").login == "director"
            assert boss("glav").login == "deputy" and boss("pavel").login == "glav" and boss("dmitro").login == "glav"
            assert boss("irina").login == "glmen" and boss("oleg").login == "glmen"
            hs.set_senior(db, _u(db, "irina"), True)                 # большая СТО: старший менеджер
            db.commit()
            org = hs.Org(hs.staff(db, bid))
            assert hs.boss_of(_u(db, "irina"), org).login == "deputy"
            assert hs.boss_of(_u(db, "andrey"), org).login == "irina"
            assert hs.boss_of(_u(db, "moyka"), org).login == "irina"
    finally:
        _clean()


def test_manual_boss_and_no_loop(client):
    try:
        _as(client, "admin")
        with SessionLocal() as db:
            a, s = _u(db, "andrey"), _u(db, "sergey")
            aid, sid = a.id, s.id
        client.post(f"/settings/structure/person/{sid}", data={"boss": str(aid)})     # Сергей → Андрею
        with SessionLocal() as db:
            assert _u(db, "sergey").boss_id == aid
        client.post(f"/settings/structure/person/{aid}", data={"boss": str(sid)})     # круг — нельзя
        with SessionLocal() as db:
            assert _u(db, "andrey").boss_id is None
        page = client.get(f"/settings/structure?t=u-{sid}").text
        assert "вручную" in page and "Подчиняется" in page
        # директор смотрит, не меняет
        _as(client, "director")
        assert client.post(f"/settings/structure/person/{sid}", data={"boss": ""}).status_code == 403
        assert client.get("/settings/structure").status_code == 200
    finally:
        _clean()


def test_teams_masters_with_manager(client):
    try:
        _as(client, "admin")
        with SessionLocal() as db:
            aid, iid = _u(db, "andrey").id, _u(db, "irina").id
        client.post(f"/settings/structure/person/{aid}", data={"team": str(iid)})
        with SessionLocal() as db:
            t = hs.teams(db, _u(db, "irina").branch_id)
            irina = next(x for x in t["teams"] if x["m"].id == iid)
            assert aid in {m.id for m in irina["masters"]}
        page = client.get("/settings/structure?v=teams").text
        assert "Андрей Демченко" in page and "Мастера" in page
        # сохранение профиля мастера не сбрасывает пару
        with SessionLocal() as db:
            a = _u(db, "andrey")
            data = {"full_name": a.full_name, "login": a.login, "role_id": str(a.role_id)}
        client.post(f"/settings/users/{aid}", data=data)
        with SessionLocal() as db:
            assert _u(db, "andrey").works_with_id == iid
    finally:
        _clean()


def test_fixed_bonus_week_and_end_senior(client):
    with SessionLocal() as db:
        a = _u(db, "andrey")
        current_branch_id.set(a.branch_id)
        start = wsvc.monday(date.today()) - timedelta(days=14)
        b = PayBonus(user_id=a.id, source=bsvc.FIXED, calc="week", rate=Decimal("700"), scope="all",
                     valid_from=start + timedelta(days=2), active=True, senior=True)
        db.add(b)
        a.senior = True
        db.flush()
        off = wsvc._days_off(db, a.branch_id)
        total = bsvc.accrue_fixed(db, a, start, off)
        work = [start + timedelta(days=k) for k in range(7) if (start + timedelta(days=k)).weekday() not in off]
        on = [d for d in work if d >= b.valid_from and d >= a.hired_date]
        assert total == bsvc.money(Decimal(700) * len(on) / len(work))
        assert bsvc.accrue_fixed(db, a, start, off) == 0                       # повторно — нет
        bsvc.end_senior(db, a)
        assert b.valid_to == date.today()
        assert "надбавка старшего" in bsvc.describe(b)
        db.rollback()


def test_tree_page_renders(client):
    _as(client, "admin")
    page = client.get("/settings/structure").text
    assert "og-tree" in page and "Виктор Директоров" in page and "Должности, подчинение и разделы" in page
    assert client.get("/settings/structure?v=teams").status_code == 200


def test_drag_team_endpoint(client):
    try:
        _as(client, "admin")
        with SessionLocal() as db:
            aid, iid, did = _u(db, "andrey").id, _u(db, "irina").id, _u(db, "director").id
        r = client.post("/settings/structure/team", data={"user_id": str(aid), "team": str(iid)})
        assert r.json()["ok"]
        with SessionLocal() as db:
            assert _u(db, "andrey").works_with_id == iid
        page = client.get("/settings/structure?v=teams").text
        assert f'data-drag="{aid}"' in page and 'data-team=""' in page and "teams-drag.js" in page
        r = client.post("/settings/structure/team", data={"user_id": str(aid), "team": ""})   # в «Без команды»
        with SessionLocal() as db:
            assert _u(db, "andrey").works_with_id is None
        # менеджера и директора не таскают; в команду можно только к менеджеру
        assert client.post("/settings/structure/team", data={"user_id": str(iid), "team": ""}).status_code == 400
        assert client.post("/settings/structure/team", data={"user_id": str(aid), "team": str(did)}).status_code == 400
        _as(client, "director")
        assert client.post("/settings/structure/team", data={"user_id": str(aid), "team": str(iid)}).status_code == 403
        assert "teams-drag.js" not in client.get("/settings/structure?v=teams").text
    finally:
        _clean()
