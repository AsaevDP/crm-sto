"""06.12.2026 (брат: «что-то не открывается»): ссылки в «Сообщениях» и окошках — только туда, что человек может открыть.
У слесаря были «Запчасти готовы к выдаче» → /ready (экран менеджера) и «можно мыть» → /wash/queue (экран мойщика)."""
from sqlalchemy import select

from app.db import SessionLocal, current_branch_id
from app.models import Notification, User

from .conftest import login


def _note(login_, url, kind):
    with SessionLocal() as db:
        u = db.scalar(select(User).where(User.login == login_))
        current_branch_id.set(u.branch_id)
        db.add(Notification(user_id=u.id, branch_id=u.branch_id, kind=kind, title=f"Проверка {kind}", text="", url=url))
        db.commit()


def test_master_gets_own_links(client):
    _note("andrey", "/ready", "issue_ready")
    _note("andrey", "/wash/queue#queue", "wash_go")
    login(client, "andrey", "andrey123")
    page = client.get("/notifications").text
    assert 'href="/ready"' not in page and 'href="/wash/queue' not in page
    assert 'href="/my-requests"' in page
    assert client.get("/my-requests").status_code == 200
    assert client.get("/api/notify").status_code == 200   # окошки берут ссылку той же notes.link_for


def test_closed_client_link(client):
    """Доступ к чужому клиенту закончился — ссылка на его карточку текстом (06.12.2026, Марина)."""
    from app.models import Client
    with SessionLocal() as db:
        u = db.scalar(select(User).where(User.login == "irina"))
        current_branch_id.set(u.branch_id)
        c = Client(full_name="Чужой Клиент Тест", phone="380501112233", branch_id=u.branch_id)
        db.add(c)
        db.commit()
        cid = c.id
    _note("irina", f"/clients/{cid}", "client_ok")
    login(client, "irina", "irina123")
    assert client.get(f"/clients/{cid}").status_code == 403
    page = client.get("/notifications").text
    assert f'href="/clients/{cid}"' not in page


def test_manager_keeps_ready(client):
    _note("irina", "/ready", "issue_ready")
    login(client, "irina", "irina123")
    assert 'href="/ready"' in client.get("/notifications").text
