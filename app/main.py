"""CRM СТО — точка входа. Запуск: run.bat (или uvicorn app.main:app --port 8810)."""
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware

from . import audit  # noqa: F401 — подключает автоматический журнал
from .services import clients_card  # noqa: F401 — номер клиента и телефоны выдаются сами (25.11.2026)
from .config import COOKIE_SECURE, DEMO, MEDIA_DIR, ROOT, SECRET_KEY
from .db import Base, add_missing_columns, engine
from .routes import (attendance, auth, cash, connect, data_admin, diagnosis, expenses, folders, losses, money, mqueue, orders, pages, razbor,
                     reports, schedule, settings, setup, site, stock, tools, wash)
from .seed import seed
from .web import Forbidden, NotLoggedIn, ViewOnly, flash, templates


@asynccontextmanager
async def lifespan(_app):
    # До шага 8 таблицы создаются напрямую. Перед боевой базой подключим Alembic-миграции.
    from .services import backup, dbversion
    dbversion.before_start()   # 09.12.2026: версия базы — копия «перед обновлением»; база новее программы — стоп
    backup.on_start()   # копия базы ДО любых изменений при запуске (11.11.2026)
    Base.metadata.create_all(engine)
    add_missing_columns()
    from .db import ensure_unique_indexes
    ensure_unique_indexes()
    seed()
    from .routes import setup as setup_route
    setup_route.apply_installer_admin()   # 09.12.2026: админ из установщика (новая установка) — и файл удаляется
    from .db import SessionLocal
    from .services.stock import backfill_categories
    from .services.stock_cat import backfill_barcodes  # импорт включает и штрихкод у новых позиций
    with SessionLocal() as db:
        backfill_categories(db)
        backfill_barcodes(db)
        from .services.stock import fix_half_ordered
        fix_half_ordered(db)   # 13.11.2026: «Заказал» по строке — сразу в накладную у кладовщика
        from .services.stock import fix_delivered
        fix_delivered(db)      # 14.11.2026: шага «Привезли» нет — такие накладные снова «Ждём» / «Неполная поставка»
        from .services import keys as keys_svc
        keys_svc.fill_open(db)  # 18.11.2026: машинам на станции без номера — ячейка ключей по порядку приезда
        from .services.orders import fill_activity, fill_works_sent
        fill_activity(db)       # 18.11.2026: время последнего действия по наряду — из журнала (плитки: свежие сверху)
        fill_works_sent(db)     # 23.11.2026: согласование по шагам — наряды на согласовании: шаг «Работы» пройден
        from .services.orders import fill_parts_pending
        fill_parts_pending(db)  # 25.11.2026: запчасти нарядов на согласовании ждут «Да / Нет» клиента (как работы)
        from .services import clients_card
        clients_card.fill_once(db)  # 25.11.2026: номера клиентов, все телефоны, точные дубли карточек — объединить
        from .services.stock import split_mixed_open
        split_mixed_open(db)   # 20.11.2026: открытые запросы, где вместе новые и б/у, — на две зоны
        from .services import receipt as receipt_svc
        receipt_svc.fill_old(db)  # 20.11.2026: выданное раньше — «получено» (один раз), чтобы «Начал» не встал
        from .services import chem as chem_svc
        chem_svc.fill_old(db)     # 23.11.2026: химия, выданная раньше, — «получено» (один раз)
        from .services import site as _site_svc
        _site_svc.reset_posted_once(db)   # 26.11.2026: всё «на сайте» — снова «Выложить на сайт» (шаг «✓ Выложил»)
        from sqlalchemy import select
        from .models import Branch
        from .services import brands
        for b in db.scalars(select(Branch)).all():
            brands.seed(db, b.id)   # справочник брендов: стартовый список (11.11.2026)
            from .services import tools as tools_svc
            tools_svc.adopt_text_places(db, b.id)   # «Шкаф 1 · полка 2» текстом → шкафы и полки (11.11.2026)
            from .services import razbor as razbor_svc
            razbor_svc.seed_refs(db, b.id)          # справочники разбора: категории, марки и модели (11.11.2026)
            from .services import places as places_svc
            places_svc.ensure(db, b.id)   # 21.11.2026: рабочие места — вид и номер, всего 40 (лишние выключены)
        db.commit()
        from .services import regional
        regional.load(db)   # 05.12.2026: «Страна и форматы» — телефон, госномер, валюта
    dbversion.stamp()   # 09.12.2026: структура базы дополнена — записываем версию программы
    try:   # 09.12.2026: свой значок приложения — у ярлыков (после обновления установщик ставит стандартный)
        from sqlalchemy import select as _sel
        from .models import Branch as _B
        from .services import app_icon, settings as _st
        with SessionLocal() as db:
            bid = db.scalar(_sel(_B.id))
            if bid:
                app_icon.apply_shortcuts(_st.get(db, bid, "branding").get("app_icon") or "")
    except Exception:   # noqa: BLE001 — значок не должен мешать запуску
        pass
    if DEMO:
        from .demo_data import populate
        populate()  # демо: выдуманные клиенты, наряды на всех этапах, склад
        with SessionLocal() as db:   # после демо-доноров — марки и модели в справочник разбора
            from sqlalchemy import select
            from .models import Branch
            from .services import razbor as razbor_svc
            for b in db.scalars(select(Branch)).all():
                razbor_svc.seed_refs(db, b.id)
            from .services import keys as keys_svc
            keys_svc.fill_open(db)   # демо-наряды — тоже с ячейками ключей
            db.commit()
    backup.start_daily()   # и раз в сутки, пока CRM работает
    if not DEMO:
        from .services import nightly
        nightly.start()    # 25.11.2026: ночью — старые фото удалить, архив клиентов (Excel + JSON) обновить
    yield


app = FastAPI(title="CRM СТО", lifespan=lifespan, docs_url=None, redoc_url=None)
from .services.regional import CurrencyMiddleware, patch_openpyxl  # noqa: E402
app.add_middleware(CurrencyMiddleware)   # 05.12.2026: «₴» → выбранная валюта (если не гривна)
app.add_middleware(setup.SetupMiddleware)   # 09.12.2026: боевая установка — сначала «Первый запуск»
patch_openpyxl()                         # и в Excel
# 09.12.2026: браузер хранит вход по имени компьютера, не различая порт — у двух CRM на одном ПК (8810 и 8812) вход
# путался. Не на 8810 — своё имя «пропуска» (на 8810 прежнее, чтобы никого не выкинуло из рабочей CRM).
from .config import PORT  # noqa: E402
app.add_middleware(SessionMiddleware, secret_key=SECRET_KEY,
                   session_cookie="crm_session" if PORT == 8810 else f"crm_session_{PORT}",
                   max_age=14 * 24 * 3600, same_site="lax", https_only=COOKIE_SECURE)

app.mount("/static", StaticFiles(directory=ROOT / "app" / "static"), name="static")
app.mount("/media", StaticFiles(directory=MEDIA_DIR), name="media")

app.include_router(setup.router)
app.include_router(connect.router)   # 09.12.2026: «Подключить телефон или компьютер» (до settings — свой адрес)
app.include_router(auth.router)
app.include_router(pages.router)
app.include_router(mqueue.router)   # 27.11.2026: «Очередь мастеров» — до orders, иначе /orders/queue = наряд «queue»
app.include_router(orders.router)
app.include_router(diagnosis.router)
app.include_router(losses.router)   # 28.11.2026: «Списания и недостачи»
app.include_router(expenses.router)   # 03.12.2026: «Расходы СТО»
app.include_router(stock.router)
app.include_router(cash.router)    # 28.11.2026: две кассы и сдача кассы
app.include_router(money.router)
app.include_router(tools.router)
app.include_router(razbor.router)
app.include_router(attendance.router)
app.include_router(folders.router)
app.include_router(schedule.router)
app.include_router(reports.router)
app.include_router(data_admin.router)   # 25.11.2026: фотоархив и архив клиентов
app.include_router(settings.router)
app.include_router(wash.router)
app.include_router(site.router)


@app.exception_handler(NotLoggedIn)
async def _not_logged_in(request: Request, _exc):
    if request.method != "GET" or request.headers.get("x-requested-with") == "fetch":
        from fastapi.responses import JSONResponse
        return JSONResponse({"ok": False, "error": "Нужно войти заново"}, status_code=401)
    return RedirectResponse("/login", status_code=303)


@app.exception_handler(Forbidden)
async def _forbidden(request: Request, _exc):
    return templates.TemplateResponse(request, "forbidden.html", {}, status_code=403)


def _problem(request: Request, text: str, code: int):
    """Понятный ответ вместо «Internal Server Error» (отчёт тестировщика 11.11.2026)."""
    from fastapi.responses import HTMLResponse, JSONResponse
    if request.headers.get("x-requested-with") == "fetch" or "application/json" in request.headers.get("accept", ""):
        return JSONResponse({"ok": False, "error": text, "errors": [text]}, status_code=code)
    back = request.headers.get("referer") or "/"
    from html import escape
    return HTMLResponse(
        f'<!doctype html><html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width">'
        f'<title>Не получилось</title><link rel="stylesheet" href="/static/css/app.css"></head>'
        f'<body style="padding:32px;font-family:-apple-system,Segoe UI,sans-serif"><h2>Не получилось</h2>'
        f'<p>{escape(text)}</p><p><a class="btn" href="{escape(back)}">← Назад</a></p></body></html>', status_code=code)


from sqlalchemy.exc import OperationalError  # noqa: E402


@app.exception_handler(OperationalError)
async def _db_busy(request: Request, exc: OperationalError):
    if "locked" in str(exc).lower() or "busy" in str(exc).lower():
        return _problem(request, "База сейчас занята — изменения не сохранены. Подождите пару секунд и нажмите ещё раз.", 503)
    return _problem(request, "Ошибка базы данных — изменения не сохранены. Сообщите админу, что вы делали.", 500)


@app.exception_handler(Exception)
async def _any_error(request: Request, exc: Exception):
    import logging
    logging.getLogger("crm").exception("Ошибка на %s %s", request.method, request.url.path)
    return _problem(request, "Что-то пошло не так — изменения не сохранены. Проверьте введённые данные и попробуйте ещё раз.", 500)


@app.exception_handler(ViewOnly)
async def _view_only(request: Request, exc: ViewOnly):
    """«Глазами сотрудника»: это действие так нельзя (пароль / PIN) — возвращаем назад с пояснением."""
    from fastapi.responses import JSONResponse
    if request.headers.get("x-requested-with") == "fetch":
        return JSONResponse({"ok": False, "error": "Глазами сотрудника пароль и PIN менять нельзя"}, status_code=403)
    flash(request, "Глазами сотрудника пароль и PIN менять нельзя — вернитесь к себе", "error")
    return RedirectResponse(exc.back, status_code=303)
