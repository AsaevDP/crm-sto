import os
"""Места для копий (05.12.2026, брат): второй диск / флешка — туда только КОПИЯ всех данных.
- добавить место (проверки адреса), «Сделать копию сейчас»: база (zip), архивы, копия фото, «КОПИИ — КАК УСТРОЕНО»;
- переписывается только изменившееся, пропавшее из CRM — убирается (пропало больше половины — ничего не удаляем);
- хранение копий базы: 14 дней + неделя за 2 месяца + месяц за год;
- флешку вынули: до срока — «ждём диск», после — «!» админу; мало места — не пишем;
- сменить папку — полная копия на новом месте, старая остаётся; убрать из списка — файлы остаются;
- восстановить из места 2 (архивы оттуда); «Другая папка» в архиве клиентов убрана."""
import zipfile
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

from sqlalchemy import delete, select

from app.db import SessionLocal, current_branch_id
from app.models import Branch, Expense
from app.services import client_archive as ca
from app.services import copy_places as cp

from .test_step6 import _as


def _bid():
    with SessionLocal() as db:
        return db.scalar(select(Branch.id))


def _places():
    with SessionLocal() as db:
        return cp.places(db, _bid())


def _clear():
    with SessionLocal() as db:
        bid = db.scalar(select(Branch.id))
        current_branch_id.set(bid)
        cp._save(db, bid, [])
        db.commit()


def test_keep_dates():
    today = date(2031, 6, 30)
    days = [today - timedelta(days=k) for k in range(500)]
    keep = cp.keep_dates(days, today)
    assert all(d in keep for d in days[:14])                       # 14 последних дней — все
    assert today - timedelta(days=400) not in keep                 # старше года — нет
    assert len(keep) <= 14 + 8 + 12
    old = sorted(d for d in keep if d <= today - timedelta(days=14))
    assert old and min(old) > today - timedelta(days=366)
    months = {(d.year, d.month) for d in keep}
    assert len(months) >= 12                                      # по копии на каждый месяц за год


def test_add_copy_mirror_and_retention(client, tmp_path):
    _clear()
    _as(client, "admin")
    client.post("/settings/data/run")                              # архивы — в основном месте
    # Проверки адреса
    for bad in ("relative\\path", str(Path(ca.__file__).resolve().parent)):
        client.post("/settings/data/places", data={"path": bad, "remind": "2"})
    assert _places() == []
    place = tmp_path / "диск D"
    r = client.post("/settings/data/places", data={"path": str(place), "remind": "2", "now": "1"}, follow_redirects=False)
    assert r.status_code == 303
    lst = _places()
    assert len(lst) == 1 and lst[0]["last_at"] and not lst[0]["last_error"]
    pid = lst[0]["id"]
    client.post("/settings/data/places", data={"path": str(place), "remind": "2"})   # то же место второй раз — нельзя
    assert len(_places()) == 1
    base = place / cp.FOLDER
    zips = list((base / cp.DB_DIR).glob("crm-*.zip"))
    assert len(zips) == 1
    with zipfile.ZipFile(zips[0]) as z:
        name = "crm.dump" if os.getenv("CRM_TEST_PG") else "crm.db"   # 09.12.2026: у версии Pro — копия pg_dump
        assert z.namelist() == [name] and z.getinfo(name).file_size > 0
    with SessionLocal() as db:
        main_arch = ca.root(db, _bid())
    assert (base / cp.ARCH_DIR / "Бухгалтерия" / "Бухгалтерия.xlsx").exists()
    assert len(cp._scan(base / cp.ARCH_DIR)) == len(cp._scan(main_arch))
    assert (base / "КОПИИ — КАК УСТРОЕНО.txt").exists()
    assert str(place) in (base / "КОПИИ — КАК УСТРОЕНО.txt").read_text(encoding="utf-8")
    # Новый файл в архиве — допишется; пропавший — уберётся
    (main_arch / "проверка.txt").write_text("1", encoding="utf-8")
    client.post(f"/settings/data/places/{pid}/run")
    assert (base / cp.ARCH_DIR / "проверка.txt").exists()
    (main_arch / "проверка.txt").unlink()
    client.post(f"/settings/data/places/{pid}/run")
    assert not (base / cp.ARCH_DIR / "проверка.txt").exists()
    # Хранение копий базы: старые лишние уходят сами
    for k in range(20, 400, 3):
        (base / cp.DB_DIR / f"crm-{date.today() - timedelta(days=k):%Y-%m-%d}.zip").write_bytes(b"x")
    cp.prune(base / cp.DB_DIR)
    left = {cp._zip_date(p) for p in (base / cp.DB_DIR).glob("crm-*.zip")}
    assert left <= cp.keep_dates(list(left)) and len(left) <= 14 + 8 + 12
    page = client.get("/settings/data").text
    assert "Места для копий" in page and "Место 2" in page and str(place) in page and "в порядке" in page
    if Path(str(place)).drive == Path.cwd().drive:   # временная папка на том же диске, что программа
        assert "тот же диск, что программа" in page
    # Сменить папку — полная копия на новом месте, старая остаётся
    new = tmp_path / "диск E"
    client.post(f"/settings/data/places/{pid}/change", data={"path": str(new)})
    assert (new / cp.FOLDER / cp.ARCH_DIR).exists() and base.exists()
    # Убрать из списка — файлы на диске остаются
    client.post(f"/settings/data/places/{pid}/remove")
    assert _places() == [] and (new / cp.FOLDER).exists()


def test_offline_low_space_and_alert(client, tmp_path, monkeypatch):
    _clear()
    _as(client, "admin")
    gone = tmp_path / "нет" / "флешки" / "E"
    client.post("/settings/data/places", data={"path": str(gone), "remind": "14", "now": "1"})
    p = _places()[0]
    assert "не подключён" in p["last_error"]
    with SessionLocal() as db:
        bid = _bid()
        current_branch_id.set(bid)
        lst = cp.places(db, bid)
        lst[0]["last_error"] = ""
        lst[0]["last_at"] = (datetime.now() - timedelta(days=5)).isoformat(timespec="minutes")
        cp._save(db, bid, lst)
        db.commit()
        assert cp.state(cp.places(db, bid)[0])["st"] == "wait"       # флешку вынули, срок не вышел — спокойно
        assert cp.alerts(db, bid) == []
        lst = cp.places(db, bid)
        lst[0]["last_at"] = (datetime.now() - timedelta(days=20)).isoformat(timespec="minutes")
        cp._save(db, bid, lst)
        db.commit()
        assert cp.state(cp.places(db, bid)[0])["st"] == "bad" and len(cp.alerts(db, bid)) == 1
    notify = client.get("/api/notify").text
    assert "копия данных на второй диск" in notify
    # Мало места — не пишем
    _clear()
    ok = tmp_path / "маленький"
    monkeypatch.setattr(cp, "disk", lambda place: {"free": 10, "total": 100})
    client.post("/settings/data/places", data={"path": str(ok), "remind": "2", "now": "1"})
    p = _places()[0]
    assert "Мало места" in p["last_error"] and not (ok / cp.FOLDER).exists()
    _clear()


def test_restore_from_place_and_no_other_folder(client, tmp_path):
    _clear()
    _as(client, "admin")
    client.post("/expenses", data={"amount": "777", "category": "rent", "title": "Аренда — проверка места 2",
                                   "direction": "sto", "method": "transfer"})
    client.post("/settings/data/run")
    place = tmp_path / "второй диск"
    client.post("/settings/data/places", data={"path": str(place), "remind": "2", "now": "1"})
    pid = _places()[0]["id"]
    with SessionLocal() as db:
        e = db.scalar(select(Expense).where(Expense.title == "Аренда — проверка места 2"))
        eid = e.id
        db.execute(delete(Expense).where(Expense.id == eid))
        db.commit()
    # Основной архив «испорчен» — расхода нет и там; берём из места 2
    with SessionLocal() as db:
        books = ca.root(db, _bid()) / "Бухгалтерия"
    import shutil
    shutil.rmtree(books)
    client.post("/settings/data/restore", data={"place": pid, "go": "1"})
    with SessionLocal() as db:
        x = db.get(Expense, eid)
        assert x is not None and x.amount == Decimal("777.00")
    # «Другая папка» (перенос архива) — больше нет
    assert client.post("/settings/archive/folder", data={"folder": str(tmp_path)}).status_code in (404, 405)
    assert "Места для копий" in client.get("/settings/archive").text
    _clear()
