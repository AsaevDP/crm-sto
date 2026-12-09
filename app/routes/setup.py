"""«Первый запуск» (09.12.2026, брат): боевая установка (CRM_PROD=1) начинается с пустой базы и одного админа без
пароля. Пока у админа нет пароля, любая страница ведёт сюда: пароль админа, название СТО, город, страна. После —
вход под админом, дальше он сам заводит сотрудников («Настройки → Сотрудники»).

Проверка «настройка нужна» — по базе (нет ни одного активного админа с паролем), поэтому переживает перезапуск,
восстановление из архива и т. п. Когда настроено — запоминаем в памяти и больше базу не спрашиваем."""
import re
import time

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import audit
from ..config import PROD
from ..db import SessionLocal, current_branch_id, current_user_id, get_db
from ..models import Branch, Role, User
from ..security import hash_secret
from ..services import settings as st
from ..web import accent_style, templates

router = APIRouter()

MIN_PASSWORD = 8
_DONE = {"ok": not PROD}   # не боевой режим — настраивать нечего


def needed(db: Session | None = None) -> bool:
    """Нужен ли «Первый запуск» (только в боевом режиме и пока у админа нет пароля)."""
    if _DONE["ok"]:
        return False
    own = db is None
    db = db or SessionLocal()
    try:
        has = db.scalar(select(User.id).join(Role, Role.id == User.role_id).where(
            Role.code == "admin", User.active.is_(True), User.password_hash != "").limit(1))
    finally:
        if own:
            db.close()
    if has:
        _DONE["ok"] = True
    return not has


def reset_cache():
    """Для тестов: снова спросить базу."""
    _DONE["ok"] = not PROD


class SetupMiddleware:
    """Пока «Первый запуск» не пройден — все страницы ведут на /setup (кроме самой формы и файлов оформления)."""
    FREE = ("/setup", "/static/", "/favicon", "/connect", "/apple-touch-icon", "/manifest.webmanifest", "/sw.js")

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and not _DONE["ok"] and not scope["path"].startswith(self.FREE) and needed():
            resp = RedirectResponse("/setup", status_code=303)
            await resp(scope, receive, send)
            return
        await self.app(scope, receive, send)


def _page(request: Request, db: Session, error: str = "", form: dict | None = None, status: int = 200):
    from ..services import countries as cn
    from ..services import regional as rg
    branding = st.get(db, db.scalar(select(Branch.id)), "branding")
    return templates.TemplateResponse(request, "setup.html", {
        "branding": branding, "accent": accent_style("blue"), "error": error,
        "form": form or {"name": "", "city": "", "country": rg.CFG.get("country", "UA"), "full_name": "", "login": "admin"},
        "countries": cn.sorted_list(), "popular": [cn.COUNTRIES[i] for i in cn.POPULAR], "min_pw": MIN_PASSWORD,
    }, status_code=status)


@router.get("/setup")
def setup_form(request: Request, db: Session = Depends(get_db)):
    if not needed(db):
        return RedirectResponse("/", status_code=303)
    return _page(request, db)


@router.post("/setup")
def setup_save(request: Request, db: Session = Depends(get_db), name: str = Form(""), city: str = Form(""),
               country: str = Form("UA"), full_name: str = Form(""), login: str = Form("admin"),
               password: str = Form(""), password2: str = Form("")):
    if not needed(db):
        return RedirectResponse("/", status_code=303)
    from ..services import countries as cn
    form = {"name": name.strip(), "city": city.strip(), "country": country, "full_name": full_name.strip(),
            "login": login.strip().lower()}
    errors = []
    if not form["name"]:
        errors.append("Впишите название СТО")
    if not form["full_name"]:
        errors.append("Впишите имя и фамилию админа")
    if not re.fullmatch(r"[a-z0-9._-]{3,30}", form["login"]):
        errors.append("Логин — латиница, цифры, точка, дефис; от 3 до 30 знаков")
    if len(password) < MIN_PASSWORD:
        errors.append(f"Пароль — не короче {MIN_PASSWORD} знаков")
    elif password != password2:
        errors.append("Пароли не совпадают")
    elif password.lower() in ("admin123", "12345678", "password", "qwerty123", form["login"]):
        errors.append("Слишком простой пароль — придумайте другой")
    if country not in cn.COUNTRIES:
        errors.append("Выберите страну из списка")
    admin = db.scalar(select(User).join(Role, Role.id == User.role_id).where(Role.code == "admin")
                      .order_by(User.created_at))
    if admin and db.scalar(select(User.id).where(User.login == form["login"], User.id != admin.id)):
        errors.append("Такой логин уже есть")
    if errors or not admin:
        return _page(request, db, " · ".join(errors) or "Нет учётной записи админа — переустановите CRM", form, 400)

    branch = db.get(Branch, admin.branch_id)
    current_branch_id.set(branch.id)
    current_user_id.set(admin.id)
    branch.name, branch.city = form["name"], form["city"]
    st.put(db, branch.id, "branding", {"name": form["name"]})
    from ..services import regional as rg
    rg.save(db, branch.id, {"country": country})
    admin.full_name, admin.login, admin.password_hash = form["full_name"], form["login"], hash_secret(password)
    audit.write(db, "users", admin.id, "setup", {"СТО": form["name"], "страна": country})
    db.commit()
    _DONE["ok"] = True
    request.session.clear()
    request.session["uid"] = str(admin.id)
    request.session["seen"] = time.time()
    request.session["flash"] = {"text": "Готово. Теперь заведите сотрудников: «Настройки → Сотрудники → ＋ Новый сотрудник»",
                                "kind": "ok"}
    return RedirectResponse("/settings", status_code=303)
