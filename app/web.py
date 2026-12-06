"""Общее для всех экранов: шаблоны, текущий пользователь, проверка прав, цвета."""
import re
import time
import uuid
from dataclasses import dataclass, field

from fastapi import Depends, Request
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session

from .config import DEMO, ROOT
from .db import acting_admin_id, current_branch_id, current_user_id, get_db
from .models import Branch, User
from .permissions import SYSTEM_COLORS, effective_permissions, menu_for
from .services import settings as st

templates = Jinja2Templates(directory=str(ROOT / "app" / "templates"))


class NotLoggedIn(Exception):
    pass


class Forbidden(Exception):
    pass


class ViewOnly(Exception):
    """Админ работает глазами сотрудника, а это действие ему так делать нельзя (пароль / PIN сотрудника)."""
    def __init__(self, back: str = "/"):
        self.back = back


# 12.11.2026: «Глазами сотрудника» — админ может всё, что может этот сотрудник; записи идут от имени сотрудника
# с пометкой «через админа» (AuditLog.via_admin_id). Нельзя только менять пароль и PIN.
VIEW_AS_BLOCKED_SUFFIX = ("/secret",)


def accent_style(color: str) -> str:
    """CSS для акцента: системный цвет (адаптируется к тёмной теме) или свой #hex."""
    if color in SYSTEM_COLORS:
        on = "var(--bg)" if color in ("graphite", "yellow") else "#fff"
        return f"--accent: var(--{color}); --on-accent: {on};"
    hexv = color.lstrip("#")
    try:
        r, g, b = (int(hexv[i:i + 2], 16) for i in (0, 2, 4))
    except ValueError:
        return ""
    # Яркий цвет — тёмный текст на кнопках, тёмный — белый
    lum = 0.299 * r + 0.587 * g + 0.114 * b
    return f"--accent: #{hexv}; --on-accent: {'#1c1c1e' if lum > 170 else '#fff'};"


def num(x) -> str:
    """Число без лишних нулей и без «3E+1»: 30 → «30», 1.50 → «1,5», 5.0 → «5»."""
    from decimal import Decimal
    if x is None:
        return ""
    d = Decimal(str(x))
    s = format(d.normalize(), "f")
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    return s.replace(".", ",")


def color_css(color: str) -> str:
    """Просто цвет для превью-кружка."""
    return f"var(--{color})" if color in SYSTEM_COLORS else color


def asset(path: str) -> str:
    """/static/... с меткой версии (время изменения файла), чтобы браузер и iPhone
    не держали старый CSS/JS из кэша после обновления."""
    f = ROOT / "app" / path.lstrip("/")
    try:
        return f"{path}?v={int(f.stat().st_mtime)}"
    except OSError:
        return path


from .models.orders import WO_STATUS_SHORT  # noqa: E402
from .models.stock import CATEGORIES, RAZBOR_CATEGORIES, SECTION_SHORT, SECTIONS  # noqa: E402

def money_fmt(x, digits: int = 2) -> str:
    """12345.5 → «12 345,50» — деньги в таблицах и печати."""
    from decimal import Decimal
    return f"{Decimal(str(x or 0)):,.{digits}f}".replace(",", " ").replace(".", ",")


def now_local():
    from datetime import datetime
    from .services.attendance import local_tz
    return datetime.now(local_tz())


templates.env.globals["now_local"] = now_local
from .models.orders import INTAKE_LABELS  # noqa: E402
templates.env.globals["INTAKE_LABELS"] = INTAKE_LABELS
templates.env.filters["num"] = num
templates.env.filters["money"] = money_fmt


def size_fmt(n) -> str:
    """Размер файла по-русски: 820 КБ, 12,4 МБ, 3,1 ГБ (25.11.2026, фотоархив)."""
    n = float(n or 0)
    for unit, k in (("ГБ", 1 << 30), ("МБ", 1 << 20), ("КБ", 1 << 10)):
        if n >= k:
            return f"{n / k:.1f}".replace(".", ",").replace(",0", "") + f" {unit}"
    return f"{int(n)} Б"


templates.env.filters["size"] = size_fmt
templates.env.globals.update(color_css=color_css, SYSTEM_COLORS=SYSTEM_COLORS, asset=asset, DEMO=DEMO,
                             STATUS_SHORT=WO_STATUS_SHORT, SECTIONS=SECTIONS, SECTION_SHORT=SECTION_SHORT, CATEGORIES=CATEGORIES,
                             RAZBOR_CATEGORIES=RAZBOR_CATEGORIES)
from .permissions import MASTERS, WASHERS, is_master  # noqa: E402
templates.env.globals.update(MASTERS=MASTERS, WASHERS=WASHERS, is_master=is_master)


def _exp_label(p):   # 22.11.2026 (брат): «привезут 24.11 к 14:00»
    from .services.stock import expected_label
    return expected_label(p)


def _exp_late(p):
    from .services.stock import is_late
    return is_late(p)


from .services.stock import EXPECT_TIMES  # noqa: E402
templates.env.globals.update(exp_label=_exp_label, exp_late=_exp_late, EXPECT_TIMES=EXPECT_TIMES)

# 05.12.2026 (брат): «Страна и форматы» — телефон, госномер, валюта (services/regional.py). «₴» в шаблонах меняется на
# выбранную валюту при выдаче страницы (CurrencyMiddleware); в новых местах можно писать {{ cur() }}.
from .services import regional as _rg  # noqa: E402
def _order_open(ctx, wo) -> bool:   # 06.12.2026: ссылка на наряд — только если он откроется (иначе «Нет доступа»)
    from .services.orders import can_view
    return bool(wo) and can_view(ctx, wo)


from jinja2 import pass_context  # noqa: E402
from markupsafe import Markup, escape  # noqa: E402


@pass_context
def _olink(context, wo, text, anchor: str = "", cls: str = ""):
    """Номер / название наряда: ссылка, если наряд у смотрящего откроется, иначе просто текст (06.12.2026)."""
    ctx = context.get("ctx")
    c = f' class="{escape(cls)}"' if cls else ""
    if wo is not None and (ctx is None or _order_open(ctx, wo)):
        return Markup(f'<a{c} href="/orders/{wo.id}{escape(anchor)}">{escape(text)}</a>')
    return Markup(f"<span{c}>{escape(text)}</span>")


@pass_context
def _solo_keeper(context) -> bool:
    """06.12.2026: смотрит главный менеджер, который сам ведёт склад (без кладовщика)."""
    ctx = context.get("ctx")
    if ctx is None:
        return False
    from .services.solo_keeper import solo
    return solo(ctx)


templates.env.globals["solo_keeper"] = _solo_keeper
templates.env.globals["order_open"] = _order_open
templates.env.globals["olink"] = _olink
templates.env.globals.update(fmt_phone=_rg.fmt_phone, fmt_plate=_rg.fmt_plate, cur=_rg.cur, cur_name=_rg.cur_name,
                             phone_example=_rg.phone_example, plate_example=_rg.plate_example)


@dataclass
class Ctx:
    request: Request
    db: Session
    user: User
    branch: Branch
    perms: set[str]
    branding: dict
    menu: list = field(default_factory=list)
    real_user: User | None = None   # если админ смотрит глазами сотрудника — это сам админ

    @property
    def viewing_as(self) -> bool:
        return self.real_user is not None

    def can(self, *codes: str) -> bool:
        return any(c in self.perms for c in codes)

    def need(self, *codes: str):
        if not self.can(*codes):
            raise Forbidden()

    def render(self, template: str, **kw):
        kw.setdefault("active", self.request.url.path)
        resp = templates.TemplateResponse(self.request, template, {
            "ctx": self, "user": self.user, "branding": self.branding, "menu": self.menu,
            "accent": accent_style(self.user.role.color), "role_code": self.user.role.code,
            "flash": self.request.session.pop("flash", None), **kw,
        })
        return _closed_order_links(self, resp)


_PURCHASE_HREF = re.compile(r'href="/purchases(?!/by-partsman|/[0-9a-f-]{36}/print)[^"]*"')
_CLIENT_HREF = re.compile(r'href="/clients/([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})(?:[#?][^"]*)?"')
_ORDER_HREF = re.compile(r'href="/orders/([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})[^"]*"')


def _closed_order_links(ctx: "Ctx", resp):
    """06.12.2026 (брат: «что-то не открывается»): ссылка на наряд, который у этого человека не откроется (чужой
    менеджер, наряд передали другому мастеру…), становится обычным текстом — без перехода на «Нет доступа».
    Одно правило на все экраны: шаблоны могут ставить ссылку на наряд как раньше."""
    from .services import orders as osvc
    body = resp.body.decode("utf-8", "replace") if resp.body else ""
    if not ctx.can("purchases.view") and 'href="/purchases' in body:   # «Закупки» — так же (кладовщик разбора)
        body = _PURCHASE_HREF.sub('data-closed="1"', body)
        resp.body = body.encode("utf-8")
        resp.headers["content-length"] = str(len(resp.body))
    cids = set(_CLIENT_HREF.findall(body))   # карточка клиента: доступ к клиенту кончился / чужой клиент
    if cids:
        from .models import Client
        from .services import clients_card as ccsvc
        shut = set()
        for s in cids:
            c = ctx.db.get(Client, uuid.UUID(s))
            c = ccsvc.alive(ctx.db, c) if c is not None and c.merged_into else c
            if (not ctx.can("clients.view") or c is None or c.branch_id != ctx.branch.id
                    or not osvc.can_see_client(ctx, c.id)):
                shut.add(s)
        if shut:
            body = _CLIENT_HREF.sub(lambda m: 'data-closed="1" title="Карточка клиента у вас не открывается"'
                                    if m.group(1) in shut else m.group(0), body)
            resp.body = body.encode("utf-8")
            resp.headers["content-length"] = str(len(resp.body))
    ids = set(_ORDER_HREF.findall(body))
    if not ids or osvc.sees_all_orders(ctx):
        return resp
    from .models import WorkOrder
    closed = set()
    for s in ids:
        wo = ctx.db.get(WorkOrder, uuid.UUID(s))
        if wo is None or not osvc.can_view(ctx, wo):
            closed.add(s)
    if not closed:
        return resp
    # без href ссылка не нажимается (кнопки внутри карточки работают как прежде); вид — a[data-closed] в layout.css
    body = _ORDER_HREF.sub(lambda m: 'data-closed="1" title="Наряд у вас не открывается"'
                           if m.group(1) in closed else m.group(0), body)
    resp.body = body.encode("utf-8")
    resp.headers["content-length"] = str(len(resp.body))
    return resp


def flash(request: Request, text: str, kind: str = "ok"):
    request.session["flash"] = {"text": text, "kind": kind}


async def get_ctx(request: Request, db: Session = Depends(get_db)) -> Ctx:
    # async — чтобы current_user_id/current_branch_id «доехали» до обработчика экрана
    uid = request.session.get("uid")
    if not uid:
        raise NotLoggedIn()
    user = db.get(User, uuid.UUID(uid))
    if user is None or not user.active:
        request.session.clear()
        raise NotLoggedIn()
    branding = st.get(db, user.branch_id, "branding")
    idle = st.get(db, user.branch_id, "session")["idle_minutes"]
    now = time.time()
    if idle and now - request.session.get("seen", now) > idle * 60:
        request.session.clear()
        raise NotLoggedIn()
    request.session["seen"] = now

    current_branch_id.set(user.branch_id)

    # «Глазами сотрудника»: только главный админ. Действует как сотрудник (его права, его имя в записях),
    # а в журнале у каждой записи — кто из админов это сделал на самом деле.
    real_user = None
    as_uid = request.session.get("as_uid")
    if as_uid:
        target = db.get(User, uuid.UUID(as_uid))
        if user.role.code == "admin" and target and target.active and target.branch_id == user.branch_id:
            real_user, user = user, target
        else:
            request.session.pop("as_uid", None)
    current_user_id.set(user.id)
    acting_admin_id.set(real_user.id if real_user else None)
    if real_user and request.method != "GET" and request.url.path.endswith(VIEW_AS_BLOCKED_SUFFIX):
        raise ViewOnly(request.headers.get("referer") or "/")

    perms = effective_permissions(db, user)
    # 20.11.2026 (брат): заму директор открыл «Зарплату сотрудников» на срок — пока срок не вышел, видит всех
    if "payroll.approve" in perms and "payroll.view_all" not in perms:
        from .services.payroll_access import active_until
        if active_until(db, user.id):
            perms = set(perms) | {"payroll.view_all"}
    return Ctx(request=request, db=db, user=user, branch=db.get(Branch, user.branch_id),
               perms=perms, branding=branding, menu=menu_for(perms), real_user=real_user)
