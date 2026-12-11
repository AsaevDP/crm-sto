"""11.12.2026: плашка «Видны наряды, которые ведёте вы» + «Попросить доступ ко всем нарядам» — только у обычного менеджера.
Главный менеджер видит все наряды (с 08.12) — плашки у него нет (раньше осталась по ошибке)."""
from sqlalchemy import select

from app.db import SessionLocal
from app.models import Role, User

from .test_step6 import _as


def _login_of(code: str) -> str | None:
    with SessionLocal() as db:
        return db.scalar(select(User.login).join(Role, Role.id == User.role_id).where(Role.code == code, User.active.is_(True)))


def test_banner_only_for_plain_manager(client):
    _as(client, "irina")
    assert "Попросить доступ ко всем нарядам" in client.get("/orders").text
    glmen = _login_of("headmanager")
    if glmen:
        _as(client, glmen)
        page = client.get("/orders").text
        assert "Попросить доступ ко всем нарядам" not in page and "Видны наряды, которые ведёте вы" not in page
