"""«Первый запуск» (09.12.2026, брат).

Боевая установка (CRM_PROD=1) начинается с пустой базы и одного админа.
- **Админ задаётся в установщике** (окно «Админ (владелец)»: имя и фамилия, логин, пароль). Установщик кладёт их в
  `<данные>/admin-setup.json` (файл видят только SYSTEM и администраторы Windows); CRM при запуске забирает
  (`apply_installer_admin`: пароль сразу превращается в «отпечаток», файл удаляется) и помечает `setup.pending`.
- Потом любая страница ведёт на «Первый запуск»: **название СТО, город, страна и форматы** → вход под админом.
- Установщика не было (ставили вручную) — у админа нет пароля, тогда «Первый запуск» спрашивает и админа (как раньше).
Обновление и откат установщик делает без окна «Админ» — логин и пароль не меняются."""
import json
import logging
import re
import time

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import audit
from ..config import DATA_DIR, PROD
from ..db import SessionLocal, current_branch_id, current_user_id, get_db
from ..models import Branch, Role, User
from ..security import hash_secret
from ..services import settings as st
from ..web import accent_style, templates

router = APIRouter()
log = logging.getLogger("crm")

MIN_PASSWORD = 8
TOO_SIMPLE = ("admin123", "12345678", "password", "qwerty123", "123456789", "11111111")
LOGIN_RE = r"[a-z0-9._-]{3,30}"
INSTALLER_FILE = DATA_DIR / "admin-setup.json"
_DONE = {"ok": not PROD}   # не боевой режим — настраивать нечего


def _admin(db: Session):
    return db.scalar(select(User).join(Role, Role.id == User.role_id).where(Role.code == "admin")
                     .order_by(User.created_at))


def password_error(password: str, password2: str, login: str = "") -> str:
    if len(password) < MIN_PASSWORD:
        return f"Пароль — не короче {MIN_PASSWORD} знаков"
    if password != password2:
        return "Пароли не совпадают"
    if password.lower() in TOO_SIMPLE or (login and password.lower() == login.lower()):
        return "Слишком простой пароль — придумайте другой"
    return ""


def apply_installer_admin() -> bool:
    """Админ из установщика (новая установка). Пароль — сразу в «отпечаток», файл удаляется в любом случае."""
    if not PROD or not INSTALLER_FILE.exists():
        return False
    try:
        data = json.loads(INSTALLER_FILE.read_text(encoding="utf-8-sig"))
        name, login, pw = (str(data.get(k) or "").strip() for k in ("name", "login", "password"))
        login = login.lower()
        if not name or not re.fullmatch(LOGIN_RE, login) or password_error(pw, pw, login):
            log.warning("admin-setup.json: данные не подошли — админа задаст «Первый запуск»")
            return False
        with SessionLocal() as db:
            admin = _admin(db)
            if not admin or admin.password_hash:   # данные уже были (продолжили со старыми) — админа не трогаем
                return False
            current_branch_id.set(admin.branch_id)
            current_user_id.set(admin.id)
            admin.full_name, admin.login, admin.password_hash = name, login, hash_secret(pw)
            audit.write(db, "users", admin.id, "admin_from_installer", {"логин": login})
            st.put(db, admin.branch_id, "setup", {"pending": True})
            db.commit()
        reset_cache()
        return True
    except Exception:   # noqa: BLE001 — не мешать запуску CRM
        log.exception("Не удалось прочитать admin-setup.json")
        return False
    finally:
        try:
            INSTALLER_FILE.unlink()
        except OSError:
            pass


def _state(db: Session) -> str:
    """'' — всё настроено; 'sto' — нужны СТО и страна (админ из установщика); 'full' — и админ тоже."""
    admin = _admin(db)
    if not admin or not admin.password_hash:
        return "full"
    if st.get(db, admin.branch_id, "setup").get("pending"):
        return "sto"
    return ""


def needed(db: Session | None = None) -> bool:
    """Нужен ли «Первый запуск» (только в боевом режиме)."""
    if _DONE["ok"]:
        return False
    own = db is None
    db = db or SessionLocal()
    try:
        state = _state(db)
    finally:
        if own:
            db.close()
    if not state:
        _DONE["ok"] = True
    return bool(state)


def reset_cache():
    """Для тестов и после установщика: снова спросить базу."""
    _DONE["ok"] = not PROD


class SetupMiddleware:
    """Пока «Первый запуск» не пройден — все страницы ведут на /setup (кроме самой формы и файлов оформления)."""
    FREE = ("/setup", "/static/", "/favicon", "/connect", "/apple-touch-icon", "/manifest.webmanifest", "/sw.js",
            "/app-icon/")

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
    admin = _admin(db)
    return templates.TemplateResponse(request, "setup.html", {
        "branding": branding, "accent": accent_style("blue"), "error": error, "mode": _state(db),
        "admin_name": admin.full_name if admin else "",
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
    mode = _state(db)
    form = {"name": name.strip(), "city": city.strip(), "country": country, "full_name": full_name.strip(),
            "login": login.strip().lower()}
    errors = []
    if not form["name"]:
        errors.append("Впишите название СТО")
    if country not in cn.COUNTRIES:
        errors.append("Выберите страну из списка")
    admin = _admin(db)
    if mode == "full":
        if not form["full_name"]:
            errors.append("Впишите имя и фамилию админа")
        if not re.fullmatch(LOGIN_RE, form["login"]):
            errors.append("Логин — латиница, цифры, точка, дефис; от 3 до 30 знаков")
        if e := password_error(password, password2, form["login"]):
            errors.append(e)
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
    st.put(db, branch.id, "setup", {"pending": False})
    if mode == "full":
        admin.full_name, admin.login, admin.password_hash = form["full_name"], form["login"], hash_secret(password)
    audit.write(db, "users", admin.id, "setup", {"СТО": form["name"], "страна": country})
    db.commit()
    _DONE["ok"] = True
    if mode == "full":
        request.session.clear()
        request.session["uid"] = str(admin.id)
        request.session["seen"] = time.time()
        request.session["flash"] = {"text": "Готово. Теперь заведите сотрудников: «Настройки → Сотрудники → ＋ Новый сотрудник»",
                                    "kind": "ok"}
        return RedirectResponse("/settings", status_code=303)
    # админ из установщика: входим его логином и паролем
    request.session.clear()
    request.session["flash"] = {"text": "Готово. Войдите логином и паролем админа, которые вписали при установке", "kind": "ok"}
    return RedirectResponse("/login", status_code=303)
