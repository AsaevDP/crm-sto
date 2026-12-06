"""«Как устроена СТО» (06.12.2026, брат): пирамида, пустые места, выключаемые разделы, заготовки. Меняет только админ."""
from sqlalchemy import select

from app.db import SessionLocal, current_branch_id
from app.models import Branch
from app.services import lateness
from app.services import solo_keeper as sk
from app.services import structure as ss

from .test_step6 import _as


def _bid():
    with SessionLocal() as db:
        return db.scalar(select(Branch.id))


def _reset():
    with SessionLocal() as db:
        bid = db.scalar(select(Branch.id))
        current_branch_id.set(bid)
        ss.apply_preset(db, bid, "big")
        db.commit()


def test_pyramid_view_and_rights(client):
    _as(client, "admin")
    page = client.get("/settings/structure").text
    # 06.12.2026: вкладки «Должности и разделы» нет — разделы под схемой «Должности, подчинение и разделы»
    assert "Как устроена СТО" in page and "Должности, подчинение и разделы" in page and "Разделы CRM" in page
    assert "Главный менеджер" in page and "Николай Бондаренко" in page and "v=posts" not in page
    page = client.get("/settings/structure?t=sec-razbor").text
    assert "Раздел «Разбор»" in page and 'action="/settings/structure/section"' in page
    assert client.get("/settings/structure?v=posts").status_code == 200          # старая ссылка — открывает схему
    _as(client, "director")
    page = client.get("/settings/structure?t=sec-razbor").text
    assert "Менять может только админ" in page and 'action="/settings/structure/section"' not in page
    assert client.post("/settings/structure/section", data={"key": "razbor"}).status_code == 403
    _as(client, "irina")
    assert client.get("/settings/structure").status_code == 403


def test_section_off_hides_everywhere(client):
    try:
        _as(client, "admin")
        client.post("/settings/structure/section", data={"key": "razbor"})          # выключить
        with SessionLocal() as db:
            assert not ss.on(db, _bid(), "razbor") and not ss.on(db, _bid(), "cash_razbor")
        _as(client, "dmitro")
        assert client.get("/razbor").status_code == 403
        _as(client, "irina")
        assert 'href="/razbor"' not in client.get("/orders").text
        _as(client, "admin")
        assert 'href="/razbor"' not in client.get("/orders").text                  # и у админа
        client.post("/settings/structure/section", data={"key": "razbor", "on": "1"})
        _as(client, "dmitro")
        assert client.get("/razbor").status_code == 200                              # включили — всё на месте
    finally:
        _reset()


def test_cards_off_no_lateness(client):
    try:
        with SessionLocal() as db:
            bid = db.scalar(select(Branch.id))
            current_branch_id.set(bid)
            ss.set_section(db, bid, "cards", False)
            db.commit()
            assert lateness.flags(db, bid) == []
    finally:
        _reset()


def test_presets_small_and_big(client):
    try:
        _as(client, "admin")
        page = client.get("/settings/structure?preset=small").text
        assert "Маленькая СТО — как будет" in page and "Разбор: выключится" in page
        client.post("/settings/structure/preset", data={"key": "small"})
        with SessionLocal() as db:
            bid = db.scalar(select(Branch.id))
            assert not ss.on(db, bid, "wash") and sk.is_on(db, bid)                 # склад — у главного менеджера
        page = client.get("/settings/structure").text
        assert "делает: главный менеджер" not in page or "Кладовщик" in page
        client.post("/settings/structure/preset", data={"key": "big"})
        with SessionLocal() as db:
            bid = db.scalar(select(Branch.id))
            assert ss.on(db, bid, "wash") and not sk.is_on(db, bid)
    finally:
        _reset()


def test_four_presets_preview(client):
    _as(client, "admin")
    for k in ("small", "small2", "mid", "big"):
        page = client.get(f"/settings/structure?preset={k}").text
        assert "— как будет" in page and "Кого не хватает" in page and "Команды" in page, k
    page = client.get("/settings/structure").text
    assert "Сейчас ваша СТО похожа на" in page and "Маленькая + менеджер" in page and "Средняя СТО" in page
    with SessionLocal() as db:
        bid = db.scalar(select(Branch.id))
        assert ss.looks_like(db, bid) == "big"            # в тестовой базе есть зам и главный кладовщик
        assert ss.missing(db, bid, "big") == []
