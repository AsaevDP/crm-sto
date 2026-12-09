"""Подсказка размера СТО (09.12.2026, брат): состав сотрудников изменился — у админа «!» у «Настроек» и плашка
«СТО теперь похожа на … — применить?»; «Посмотреть и применить» или «Оставить как есть»."""
from sqlalchemy import select

from app.db import SessionLocal, current_branch_id
from app.models import Branch
from app.services import settings as st
from app.services import structure as ss

from .test_step6 import _as


def _setup(preset: str):
    with SessionLocal() as db:
        bid = db.scalar(select(Branch.id))
        current_branch_id.set(bid)
        ss.apply_preset(db, bid, preset)
        db.commit()
        return bid, ss.looks_like(db, bid)


def _badge(client):
    return [x for x in client.get("/api/notify").json()["badges"].get("/settings", []) if "похожа на" in x["t"]]


def test_size_hint_apply_and_skip(client):
    bid, looks = _setup("big")
    other = "small" if looks != "small" else "big"
    try:
        _setup(other)   # настроено как другой вариант — состав «не совпадает»
        with SessionLocal() as db:
            h = ss.size_hint(db, bid)
        assert h and h["key"] == looks and h["changes"]
        _as(client, "admin")
        b = _badge(client)
        assert b and b[0]["owner"] and b[0]["c"] == "red"          # «!» у «Настроек» — дело только админа
        page = client.get("/settings").text
        assert 'id="size-hint"' in page and f"/settings/structure?preset={looks}" in page
        assert 'id="size-hint"' in client.get("/settings/structure").text
        # директор плашку не видит и не может «Оставить как есть»
        _as(client, "director")
        assert 'id="size-hint"' not in client.get("/settings").text
        assert client.post("/settings/structure/hint-skip", data={"key": looks}).status_code == 403
        # «Оставить как есть» — подсказка гаснет
        _as(client, "admin")
        client.post("/settings/structure/hint-skip", data={"key": looks, "back": "/settings"})
        assert not _badge(client) and 'id="size-hint"' not in client.get("/settings").text
        # применили вариант — подсказки нет, «пропуск» сброшен
        _setup(other)
        with SessionLocal() as db:
            st.put(db, bid, ss.KEY, {"hint_skip": ""})
            db.commit()
        assert _badge(client)
        client.post("/settings/structure/preset", data={"key": looks})
        assert not _badge(client)
    finally:
        _setup(looks)
