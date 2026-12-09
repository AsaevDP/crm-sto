"""«Сбросить пароль админа» (09.12.2026): новый пароль задаётся в окне (старый не показывается), простой не
принимается, сброс — в журнал. Запускается из «Пуска» только с правами администратора Windows (reset-admin.bat)."""
from sqlalchemy import select

from app import reset_admin
from app.db import SessionLocal
from app.models import AuditLog, User
from app.security import check_secret

from .conftest import login


def test_reset_admin_password(client, monkeypatch, capsys):
    answers = iter(["1", "1", "123", "123", "Novyi-parol-2026", "Novyi-parol-2026"])
    monkeypatch.setattr("builtins.input", lambda _p="": next(answers))
    monkeypatch.setattr(reset_admin.getpass, "getpass", lambda _p="": next(answers))
    with SessionLocal() as db:
        admins = db.scalars(select(User).where(User.login == "admin")).all()
        old = admins[0].password_hash
    try:
        assert reset_admin.main() == 0
        out = capsys.readouterr().out
        assert "Пароль — не короче" in out and "Готово" in out and "Старый пароль не показывается" in out
        with SessionLocal() as db:
            u = db.scalar(select(User).where(User.login == "admin"))
            assert check_secret("Novyi-parol-2026", u.password_hash)
            assert db.scalar(select(AuditLog.id).where(AuditLog.action == "password_reset_local",
                                                       AuditLog.record_id == str(u.id)))
        r = login(client, "admin", "Novyi-parol-2026")
        assert r is None or getattr(r, "status_code", 303) in (200, 303)
    finally:
        with SessionLocal() as db:
            u = db.scalar(select(User).where(User.login == "admin"))
            u.password_hash = old
            db.commit()
