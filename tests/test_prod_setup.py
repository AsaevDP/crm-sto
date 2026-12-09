"""Боевая установка (CRM_PROD=1, 09.12.2026): пустая база — только админ без пароля, тестовых входов нет; любая
страница ведёт на «Первый запуск»; после него — вход админом, название СТО и страна сохранены.
Запуск в отдельном процессе — режим читается при старте программы."""
import os
import subprocess
import sys
from pathlib import Path

SCRIPT = r'''
import os, tempfile
d = tempfile.mkdtemp()
os.environ["DATABASE_URL"] = "sqlite:///" + d.replace("\\", "/") + "/prod.db"
os.environ["CRM_DATA_DIR"] = d
from fastapi.testclient import TestClient
from sqlalchemy import select
from app.main import app
with TestClient(app) as c:
    from app.db import SessionLocal
    from app.models import Branch, User
    with SessionLocal() as db:
        users = db.scalars(select(User)).all()
        print("USERS", len(users), users[0].login, repr(users[0].password_hash))
    r = c.get("/orders", follow_redirects=False)
    print("REDIRECT", r.status_code, r.headers.get("location"))
    r = c.post("/login", data={"login": "admin", "password": "admin123"}, follow_redirects=False)
    print("OLDLOGIN", r.headers.get("location"))
    print("FORM", "Первый запуск" in c.get("/setup").text)
    r = c.post("/setup", data={"name": "СТО Тест", "city": "Киев", "country": "PL", "full_name": "Иван Владельцев",
                               "login": "owner", "password": "12", "password2": "12"})
    print("SHORT", r.status_code, "не короче" in r.text)
    r = c.post("/setup", data={"name": "СТО Тест", "city": "Киев", "country": "PL", "full_name": "Иван Владельцев",
                               "login": "owner", "password": "Krepkiy-2026", "password2": "Krepkiy-2026"},
               follow_redirects=False)
    print("DONE", r.status_code, r.headers.get("location"))
    print("SETTINGS", c.get("/settings").status_code)
    print("SETUP_AFTER", c.get("/setup", follow_redirects=False).headers.get("location"))
    c.post("/logout")
    r = c.post("/login", data={"login": "owner", "password": "Krepkiy-2026"}, follow_redirects=False)
    print("LOGIN", r.headers.get("location"))
    page = c.get("/").text
    print("BRAND", "СТО Тест" in page)
    from app.services import regional as rg
    print("COUNTRY", rg.CFG["country"])
    from app.config import DATA_DIR, MEDIA_DIR
    from app.version import VERSION
    print("MEDIA", MEDIA_DIR.resolve().parent == DATA_DIR.resolve())
    s = c.get("/settings").text
    print("VERSION", ("версия <b>" + VERSION + "</b>") in s and str(DATA_DIR.resolve()) in s)
'''


SCRIPT_INSTALLER = r'''
import json, os, tempfile
d = tempfile.mkdtemp()
os.environ["DATABASE_URL"] = "sqlite:///" + d.replace("\\", "/") + "/prod.db"
os.environ["CRM_DATA_DIR"] = d
# установщик положил админа (UTF-8 с BOM — так пишет Inno Setup)
open(os.path.join(d, "admin-setup.json"), "w", encoding="utf-8-sig").write(json.dumps(
    {"name": "Иван Владелец", "login": "Ivan", "password": "Krepkiy-2026"}, ensure_ascii=False))
from fastapi.testclient import TestClient
from app.main import app
with TestClient(app) as c:
    print("FILE", os.path.exists(os.path.join(d, "admin-setup.json")))
    page = c.get("/setup").text
    print("STO_ONLY", "задан при установке" in page and 'name="password"' not in page)
    r = c.post("/setup", data={"name": "СТО Из Установщика", "city": "", "country": "UA"}, follow_redirects=False)
    print("DONE", r.headers.get("location"))
    print("LOGINPAGE", "Войдите логином" in c.get("/login").text)
    r = c.post("/login", data={"login": "ivan", "password": "Krepkiy-2026"}, follow_redirects=False)
    print("LOGIN", r.headers.get("location"))
    print("SETUP_AFTER", c.get("/setup", follow_redirects=False).headers.get("location"))
    from app.db import SessionLocal
    from app.models import AuditLog
    from sqlalchemy import select
    with SessionLocal() as db:
        print("AUDIT", bool(db.scalar(select(AuditLog.id).where(AuditLog.action == "admin_from_installer"))))
'''


def test_prod_admin_from_installer():
    """09.12.2026: админ задан в установщике — «Первый запуск» спрашивает только СТО и страну, потом вход."""
    root = Path(__file__).resolve().parent.parent
    env = {**os.environ, "CRM_PROD": "1", "PYTHONIOENCODING": "utf-8"}
    env.pop("DEMO", None)
    r = subprocess.run([sys.executable, "-c", SCRIPT_INSTALLER], cwd=root, env=env, capture_output=True, text=True,
                       encoding="utf-8", timeout=300)
    assert r.returncode == 0, r.stderr[-3000:]
    out = dict(line.split(" ", 1) for line in r.stdout.splitlines() if " " in line)
    assert out["FILE"] == "False", out           # файл с паролем удалён сразу
    assert out["STO_ONLY"] == "True", out        # админа больше не спрашивают
    assert out["DONE"] == "/login", out
    assert out["LOGINPAGE"] == "True", out
    assert out["LOGIN"] == "/", out              # логин из установщика (регистр не важен)
    assert out["SETUP_AFTER"] == "/", out
    assert out["AUDIT"] == "True", out


def test_prod_first_run():
    root = Path(__file__).resolve().parent.parent
    env = {**os.environ, "CRM_PROD": "1", "PYTHONIOENCODING": "utf-8"}
    env.pop("DEMO", None)
    r = subprocess.run([sys.executable, "-c", SCRIPT], cwd=root, env=env, capture_output=True, text=True,
                       encoding="utf-8", timeout=300)
    assert r.returncode == 0, r.stderr[-3000:]
    out = dict(line.split(" ", 1) for line in r.stdout.splitlines() if " " in line)
    assert out["USERS"] == "1 admin ''", out           # один админ без пароля, тестовых нет
    assert out["REDIRECT"] == "303 /setup", out        # любая страница → «Первый запуск»
    assert out["OLDLOGIN"] == "/setup", out            # тестовый пароль admin123 не работает
    assert out["FORM"] == "True", out
    assert out["SHORT"] == "400 True", out             # короткий пароль — нельзя
    assert out["DONE"] == "303 /settings", out
    assert out["SETTINGS"] == "200", out               # сразу вошёл админом
    assert out["SETUP_AFTER"] == "/", out              # второй раз «Первый запуск» не открывается
    assert out["LOGIN"] == "/", out                    # вход с новым логином и паролем
    assert out["BRAND"] == "True", out
    assert out["COUNTRY"] == "PL", out
    assert out["MEDIA"] == "True", out                 # логотип и прочее — в папке данных, не в папке программы
    assert out["VERSION"] == "True", out               # номер версии и папка данных — внизу «Настроек»
