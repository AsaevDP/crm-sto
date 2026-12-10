"""Настройки: бренд, номер наряда, роли и права, сотрудники и карты."""
import re
import secrets
import uuid
from datetime import date
from decimal import Decimal

from fastapi import APIRouter, Depends, File, Form, UploadFile
from fastapi.responses import JSONResponse, RedirectResponse
from sqlalchemy import func, select

from ..config import MEDIA_DIR
from ..models import Permission, Role, RolePermission, StaffCard, User, UserPermission
from ..permissions import ADMIN_ROLE, MASTERS, SYSTEM_COLORS, effective_permissions
from ..security import hash_secret
from ..services import numbering
from ..services import settings as st
from ..web import Ctx, Forbidden, flash, get_ctx

router = APIRouter(prefix="/settings")

HEX = re.compile(r"^#[0-9a-fA-F]{6}$")
IMG_EXT = {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp"}  # SVG не берём: в нём может быть скрипт


def _color(value: str) -> str | None:
    return value if value in SYSTEM_COLORS or HEX.match(value or "") else None


def _perm_groups(ctx: Ctx) -> dict[str, list[Permission]]:
    groups: dict[str, list[Permission]] = {}
    for p in ctx.db.scalars(select(Permission)):
        groups.setdefault(p.group, []).append(p)
    return groups


def _back(path: str):
    return RedirectResponse(path, status_code=303)


# ---------- Главная настроек ----------
@router.get("")
def index(ctx: Ctx = Depends(get_ctx)):
    ctx.need("settings.access", "users.manage", "staff.dismiss", "orders.grant_access")
    if not ctx.can("settings.access", "users.manage", "orders.grant_access"):
        return _back("/settings/users")  # только увольнение: сразу сотрудники и архив
    n_users = ctx.db.scalar(select(func.count()).select_from(User).where(User.branch_id == ctx.branch.id))
    from ..services import countries as cn
    from ..services import regional as rg
    from ..services import structure as ss
    hint = ss.size_hint(ctx.db, ctx.branch.id) if ctx.user.role.code == ADMIN_ROLE and not ctx.viewing_as else None
    from ..config import DATA_DIR
    from ..version import VERSION
    lan = []
    if ctx.can("settings.access"):   # 09.12.2026: адрес для телефонов и других ПК в Wi-Fi СТО
        # 10.12.2026: адреса — как у сертификата (tls.local_ips): на сервере Ubuntu имя компьютера ведёт на 127.0.1.1,
        # и прежний способ не находил адрес в сети вообще
        from ..services import tls
        ips = set(tls.local_ips())
        port = ctx.request.url.port or 80

        def _lan_ip(ip: str) -> bool:   # домашние / офисные сети (Wi-Fi роутера); не VPN (Tailscale 100.64–127.x)
            a = [int(x) for x in ip.split(".")]
            return a[0] == 10 or (a[0] == 192 and a[1] == 168) or (a[0] == 172 and 16 <= a[1] <= 31)
        scheme = ctx.request.url.scheme   # 09.12.2026: у версии с шифрованием — https
        lan = [f"{scheme}://{ip}:{port}" for ip in sorted(ips) if _lan_ip(ip)]
    return ctx.render("settings/index.html", title="Настройки", n_users=n_users, size_hint=hint, version=VERSION, lan=lan,
                      data_dir=str(DATA_DIR.resolve()) if ctx.user.role.code == ADMIN_ROLE else "",
                      locale_name=cn.COUNTRIES.get(rg.CFG["country"], {}).get("name", ""))


# ---------- Мои настройки (27.11.2026, брат): кружки «для сведения» у директора, зама, админа ----------
BOSSES = ("director", "deputy", "admin")


@router.get("/my")
def my_settings(ctx: Ctx = Depends(get_ctx)):
    from ..services import info_badges as ib
    if ctx.user.role.code not in BOSSES:
        raise Forbidden()
    return ctx.render("settings/my.html", title="Мои настройки", info_admin=ib.by_admin(ctx),
                      info_self=ib.by_self(ctx.db, ctx.branch.id, ctx.user.id))


@router.post("/my/info-badges")
def my_info_badges(ctx: Ctx = Depends(get_ctx), show: str = Form("")):
    from ..services import info_badges as ib
    if ctx.user.role.code not in BOSSES or ib.by_admin(ctx):   # выключил админ — сам не включает
        raise Forbidden()
    ib.set_self(ctx.db, ctx.branch.id, ctx.user.id, off=not show)
    ctx.db.commit()
    flash(ctx.request, "Кружки «для сведения» " + ("включены" if show else "выключены"))
    return _back("/settings/my")


# ---------- Бренд ----------
@router.get("/branding")
def branding_form(ctx: Ctx = Depends(get_ctx)):
    ctx.need("settings.access")
    return ctx.render("settings/branding.html", title="Оформление",
                      session_cfg=st.get(ctx.db, ctx.branch.id, "session"))


async def _save_image(upload: UploadFile, prefix: str) -> str | None:
    if not upload or not upload.filename:
        return None
    ext = IMG_EXT.get(upload.content_type or "")
    data = await upload.read()
    if not ext or len(data) > 3 * 1024 * 1024:
        return ""
    folder = MEDIA_DIR / "branding"
    folder.mkdir(exist_ok=True)
    name = f"{prefix}-{secrets.token_hex(4)}.{ext}"
    (folder / name).write_bytes(data)
    return f"/media/branding/{name}"


@router.post("/app-icon")
async def app_icon_save(ctx: Ctx = Depends(get_ctx)):
    """09.12.2026 (брат): свой значок приложения — телефон и ярлыки на компьютере (отдельно от логотипа СТО).
    Браузер присылает готовые квадратные PNG всех размеров (обрезал сам, превью показал)."""
    ctx.need("settings.access")
    from ..services import app_icon
    form = await ctx.request.form()
    files = {}
    for s in app_icon.SIZES:
        f = form.get(f"i{s}")
        if f is not None and hasattr(f, "read"):
            files[s] = await f.read()
    try:
        tag = app_icon.save(files)
    except ValueError as e:
        return JSONResponse({"ok": False, "error": str(e)}, status_code=400)
    st.put(ctx.db, ctx.branch.id, "branding", {"app_icon": tag})
    ctx.db.commit()
    n = app_icon.apply_shortcuts(tag)
    return JSONResponse({"ok": True, "shortcuts": n})


@router.post("/app-icon/reset")
def app_icon_reset(ctx: Ctx = Depends(get_ctx)):
    ctx.need("settings.access")
    from ..services import app_icon
    st.put(ctx.db, ctx.branch.id, "branding", {"app_icon": ""})
    ctx.db.commit()
    app_icon.apply_shortcuts("")
    flash(ctx.request, "Значок приложения — снова стандартный «СТО»")
    return _back("/settings/branding#app-icon")


@router.post("/branding")
async def branding_save(ctx: Ctx = Depends(get_ctx), name: str = Form(""), accent: str = Form("blue"),
                        idle_minutes: int = Form(60), logo: UploadFile = File(None), icon: UploadFile = File(None),
                        remove_logo: str = Form("")):
    ctx.need("settings.access")
    value = {"name": name.strip()[:60] or "СТО"}
    if _color(accent):
        value["accent"] = accent
    for field, upload in (("logo", logo), ("icon", icon)):
        path = await _save_image(upload, field)
        if path == "":
            flash(ctx.request, "Картинка: только PNG, JPG или WEBP до 3 МБ", "error")
            return _back("/settings/branding")
        if path:
            value[field] = path
    if remove_logo:
        value["logo"] = ""
    st.put(ctx.db, ctx.branch.id, "branding", value)
    st.put(ctx.db, ctx.branch.id, "session", {"idle_minutes": max(0, min(idle_minutes, 24 * 60))})
    ctx.db.commit()
    flash(ctx.request, "Сохранено")
    return _back("/settings/branding")


# ---------- Номер наряда ----------
@router.get("/numbering")
def numbering_form(ctx: Ctx = Depends(get_ctx)):
    ctx.need("settings.access")
    cfg = st.get(ctx.db, ctx.branch.id, "order_number")
    return ctx.render("settings/numbering.html", title="Номер наряда", cfg=cfg,
                      example=numbering.preview(cfg["template"], ctx.branch.code),
                      scfg=numbering.search_cfg(ctx.db, ctx.branch.id), search_hint=numbering.hint(ctx.db, ctx.branch.id))


@router.post("/numbering")
def numbering_save(ctx: Ctx = Depends(get_ctx), template: str = Form(...), code: str = Form(...),
                   reset_yearly: str = Form(""), search_year: str = Form(""), search_code: str = Form("")):
    ctx.need("settings.access")
    template, code = template.strip(), code.strip()
    if "{номер" not in template:
        flash(ctx.request, "В шаблоне обязательно должен быть {номер}", "error")
        return _back("/settings/numbering")
    if not code or len(code) > 20:
        flash(ctx.request, "Код СТО: от 1 до 20 символов", "error")
        return _back("/settings/numbering")
    ctx.branch.code = code
    # 25.11.2026 (брат): по каким частям искать наряд коротким номером (номер по порядку — всегда)
    st.put(ctx.db, ctx.branch.id, "order_number", {"template": template[:80], "reset_yearly": bool(reset_yearly),
                                                    "search": {"year": bool(search_year), "code": bool(search_code)}})
    ctx.db.commit()
    flash(ctx.request, "Сохранено")
    return _back("/settings/numbering")


# ---------- Страна и форматы (05.12.2026, брат): телефон, госномер, валюта. Язык CRM — всегда русский ----------
@router.get("/locale")
def locale_form(ctx: Ctx = Depends(get_ctx)):
    ctx.need("settings.access")
    from ..services import countries as cn
    from ..services import regional as rg
    presets = {c["iso"]: cn.preset(c["iso"]) for c in cn.sorted_list()}
    return ctx.render("settings/locale.html", title="Страна и форматы", cfg=dict(rg.CFG), presets=presets,
                      countries=cn.sorted_list(), popular=[cn.COUNTRIES[i] for i in cn.POPULAR],
                      currencies=sorted(cn.CURRENCIES.items()))


@router.post("/locale")
async def locale_save(ctx: Ctx = Depends(get_ctx)):
    ctx.need("settings.access")
    from ..services import regional as rg
    form = await ctx.request.form()
    keys = ("country", "dial", "trunk", "nlen", "group", "disp", "sample", "plate_masks", "plate_example",
            "plate_alpha", "cur", "cur_sym", "cur_name")
    v = rg.save(ctx.db, ctx.branch.id, {k: str(form.get(k) or "").strip() for k in keys})
    ctx.db.commit()
    from ..services import countries as cn
    flash(ctx.request, f"Сохранено: {cn.COUNTRIES[v['country']]['name']} · +{v['dial']} · {v['cur_sym']}")
    return _back("/settings/locale")


# ---------- Роли и права ----------
@router.get("/roles")
def roles(ctx: Ctx = Depends(get_ctx)):
    ctx.need("users.manage")
    rows = ctx.db.scalars(select(Role).where(Role.branch_id == ctx.branch.id).order_by(Role.sort)).all()
    counts = dict(ctx.db.execute(select(User.role_id, func.count()).where(User.active.is_(True)).group_by(User.role_id)).all())
    return ctx.render("settings/roles.html", title="Роли и доступ", roles=rows, counts=counts)


def _role(ctx: Ctx, role_id: str) -> Role:
    try:
        role = ctx.db.get(Role, uuid.UUID(role_id))
    except ValueError:
        raise Forbidden()
    if not role or role.branch_id != ctx.branch.id:
        raise Forbidden()
    return role


@router.get("/roles/{role_id}")
def role_view(role_id: str, ctx: Ctx = Depends(get_ctx)):
    ctx.need("users.manage")
    role = _role(ctx, role_id)
    on = set(ctx.db.scalars(select(RolePermission.permission).where(RolePermission.role_id == role.id)))
    return ctx.render("settings/role.html", title=role.name, role=role, on=on, groups=_perm_groups(ctx),
                      is_admin=role.code == ADMIN_ROLE)


@router.post("/roles/{role_id}/color")
def role_color(role_id: str, ctx: Ctx = Depends(get_ctx), color: str = Form(...), name: str = Form("")):
    ctx.need("users.manage")
    role = _role(ctx, role_id)
    if _color(color):
        role.color = color
    if name.strip():
        role.name = name.strip()[:80]
    ctx.db.commit()
    flash(ctx.request, "Сохранено")
    return _back(f"/settings/roles/{role_id}")


@router.post("/roles/{role_id}/perm")
def role_perm(role_id: str, ctx: Ctx = Depends(get_ctx), perm: str = Form(...), on: str = Form("")):
    """Переключатель права у роли. Вызывается из JS без перезагрузки страницы."""
    ctx.need("users.manage")
    role = _role(ctx, role_id)
    if role.code == ADMIN_ROLE:
        return JSONResponse({"ok": False, "error": "У админа все права всегда"}, status_code=400)
    if not ctx.db.get(Permission, perm):
        return JSONResponse({"ok": False}, status_code=400)
    row = ctx.db.scalar(select(RolePermission).where(RolePermission.role_id == role.id, RolePermission.permission == perm))
    if on and not row:
        ctx.db.add(RolePermission(role_id=role.id, permission=perm))
    elif not on and row:
        ctx.db.delete(row)
    ctx.db.commit()
    return {"ok": True}


# ---------- Приёмка без кладовщика (17.11.2026, брат) ----------
# Резерв на случай, если кладовщиков нет (заболели, уволились): по старшинству — зам, директор, менеджер.
# Переключатель даёт роли право «Принимать на склад» (stock.receive). Логика та же: без № накладной не принять.
RESERVE_ROLES = [("deputy", "Заместитель директора", "первым — если кладовщика нет"),
                 ("director", "Директор", "если нет и зама"),
                 ("manager", "Менеджер", "крайний случай")]


def _can_reserve(ctx: Ctx) -> bool:
    return ctx.can("users.manage") or ctx.user.role.code in ("director", ADMIN_ROLE)


def _reserve_state(ctx: Ctx) -> list[dict]:
    out = []
    for code, name, sub in RESERVE_ROLES:
        roles = ctx.db.scalars(select(Role).where(Role.code == code)).all()
        on = any(ctx.db.scalar(select(RolePermission).where(RolePermission.role_id == r.id,
                                                           RolePermission.permission == "stock.receive")) for r in roles)
        out.append({"code": code, "name": name, "sub": sub, "on": on, "exists": bool(roles)})
    return out


@router.get("/receive-backup")
def receive_backup(ctx: Ctx = Depends(get_ctx)):
    if not _can_reserve(ctx):
        raise Forbidden()
    from ..services import solo_keeper as sk
    return ctx.render("settings/receive_backup.html", title="Склад без кладовщика", rows=_reserve_state(ctx),
                      solo={"on": sk.is_on(ctx.db, ctx.branch.id), "exists": sk.role_exists(ctx.db)})


@router.post("/solo-keeper")
def solo_keeper_set(ctx: Ctx = Depends(get_ctx), on: str = Form("")):
    """06.12.2026 (брат): «Склад ведёт главный менеджер» — маленькая СТО без кладовщика."""
    if not _can_reserve(ctx):
        raise Forbidden()
    from ..services import solo_keeper as sk
    sk.set_on(ctx.db, ctx.branch.id, bool(on))
    ctx.db.commit()
    flash(ctx.request, "Склад ведёт главный менеджер" if on else "Склад снова ведёт кладовщик")
    return _back("/settings/receive-backup")


@router.post("/receive-backup")
def receive_backup_set(ctx: Ctx = Depends(get_ctx), code: str = Form(...), on: str = Form("")):
    if not _can_reserve(ctx) or code not in {c for c, *_ in RESERVE_ROLES}:
        raise Forbidden()
    name = next(n for c, n, _ in RESERVE_ROLES if c == code)
    for r in ctx.db.scalars(select(Role).where(Role.code == code)).all():
        row = ctx.db.scalar(select(RolePermission).where(RolePermission.role_id == r.id, RolePermission.permission == "stock.receive"))
        if on and not row:
            ctx.db.add(RolePermission(role_id=r.id, permission="stock.receive", branch_id=r.branch_id))
        elif not on and row:
            ctx.db.delete(row)
    ctx.db.commit()
    flash(ctx.request, f"{name}: {'может принимать запчасти на склад' if on else 'приёмка выключена'}")
    return _back("/settings/receive-backup")


# ---------- Как устроена СТО (06.12.2026, брат): пирамида, пустые места, разделы, заготовки. Меняет только админ ----------
def _structure_view(ctx: Ctx):
    if not (ctx.can("settings.access") or ctx.user.role.code == "director"):
        raise Forbidden()


def _structure_admin(ctx: Ctx):
    if ctx.user.role.code != ADMIN_ROLE or ctx.viewing_as:
        raise Forbidden()


@router.get("/structure")
def structure_page(ctx: Ctx = Depends(get_ctx), t: str = "", preset: str = "", v: str = "tree"):
    """06.12.2026 (брат): три вида — «Подчинение» (дерево со стрелками), «Команды» (менеджер + запчастист + мастера),
    «Должности» (плитки и разделы). Нажали на человека — справа окошко: старший, кому подчиняется, в паре с кем."""
    _structure_view(ctx)
    from ..services import hierarchy as hs
    from ..services import structure as ss
    v = v if v in ("tree", "teams") else "tree"   # 06.12.2026: «Должности и разделы» слиты в «Подчинение»
    data = ss.pyramid(ctx.db, ctx.branch.id)
    tr = hs.tree(ctx.db, ctx.branch.id)
    org = tr["org"]
    sel = None
    for row in data["rows"]:
        for x in row["tiles"]:
            if x["key"] == t:
                sel = x
    person = None
    if t.startswith("u-"):
        u = next((p for p in org.people if f"u-{p.id}" == t), None)
        if u:
            sel = None
            boss = tr["boss"].get(u.id)
            person = {"u": u, "boss": boss, "auto": hs.default_boss(u, org), "manual": bool(u.boss_id and boss and boss.id == u.boss_id),
                      "subs": [p for p in org.people if tr["boss"].get(p.id) is u],
                      "bosses": [p for p in org.people if hs.can_report_to(u, p, org)],
                      "can_senior": hs.can_be_senior(u),
                      "senior_now": next((p for p in org.by_role.get(u.role.code, []) if p.senior and p.id != u.id), None),
                      "team_role": u.role.code in hs.TEAM_ROLES,
                      "team_with": org.by_id.get(u.works_with_id) if u.works_with_id else None}
    sec = next((s for s in data["sections"] if f"sec-{s['key']}" == t), None)
    # Каждый вариант — своё окно поверх страницы (06.12.2026, брат); ?preset=… открывает его сразу
    pvs = []
    for key, (name, sub, _, _) in ss.PRESETS.items():
        pvs.append({"key": key, "name": name, "sub": sub, "changes": ss.preset_changes(ctx.db, ctx.branch.id, key),
                    "example": ss.EXAMPLES[key], "teams": ss.EXAMPLE_TEAMS[key], "missing": ss.missing(ctx.db, ctx.branch.id, key)})
    open_pv = preset if preset in ss.PRESETS else ""
    return ctx.render("settings/structure.html", title="Как устроена СТО", d=data, t=t, sel=sel, sec=sec, pvs=pvs,
                      open_pv=open_pv, v=v,
                      tree=tr, teams=hs.teams(ctx.db, ctx.branch.id), person=person, ROLE_COLOR=ss.ROLE_COLOR, DUTIES=ss.DUTIES,
                      presets=ss.PRESETS, looks=ss.looks_like(ctx.db, ctx.branch.id), can_edit=ctx.user.role.code == ADMIN_ROLE and not ctx.viewing_as,
                      cur_preset=st.get(ctx.db, ctx.branch.id, ss.KEY).get("preset", ""),
                      size_hint=ss.size_hint(ctx.db, ctx.branch.id) if ctx.user.role.code == ADMIN_ROLE and not ctx.viewing_as else None)


@router.post("/structure/team")
def structure_team(ctx: Ctx = Depends(get_ctx), user_id: str = Form(...), team: str = Form("")):
    """«Команды» (06.12.2026, брат): перетащили плитку запчастиста / мастера в команду менеджера или в «Без команды».
    Меняется только пара (works_with_id): подчинение, права и меню — нет. Только админ."""
    _structure_admin(ctx)
    from ..services import hierarchy as hs
    u = _user(ctx, user_id)
    if u.role.code not in hs.TEAM_ROLES or not u.active:
        return JSONResponse({"ok": False, "error": "Эту плитку не перетаскивают"}, status_code=400)
    try:
        m = ctx.db.get(User, uuid.UUID(team)) if team else None
    except ValueError:
        m = None
    if team and not (m and m.branch_id == ctx.branch.id and m.active and m.role.code in ("manager", "headmanager")):
        return JSONResponse({"ok": False, "error": "Команда не найдена"}, status_code=400)
    if (m.id if m else None) != u.works_with_id:
        u.works_with_id = m.id if m else None
        ctx.db.commit()
    msg = f"{u.short_name} — в команде {m.full_name}" if m else f"{u.short_name} — без команды"
    flash(ctx.request, msg)
    return JSONResponse({"ok": True, "msg": msg})


@router.post("/structure/person/{user_id}")
def structure_person(user_id: str, ctx: Ctx = Depends(get_ctx), senior: str = Form(""), boss: str = Form(""),
                     team: str = Form(""), v: str = Form("tree")):
    """Старший / кому подчиняется / в паре с менеджером. Меняет только админ."""
    _structure_admin(ctx)
    from ..services import hierarchy as hs
    from ..services import pay_bonus as bsvc
    u = _user(ctx, user_id)
    org = hs.Org(hs.staff(ctx.db, ctx.branch.id))
    msgs = []
    if hs.can_be_senior(u) and bool(senior) != bool(u.senior):
        if not senior:
            bsvc.end_senior(ctx.db, u)
        else:
            for o in org.by_role.get(u.role.code, []):
                if o.senior and o.id != u.id:
                    bsvc.end_senior(ctx.db, o)
                    msgs.append(f"{o.short_name} больше не старший")
        hs.set_senior(ctx.db, u, bool(senior))
        msgs.insert(0, f"{u.short_name}: {u.position.lower()}" if senior else f"{u.short_name}: уже не старший")
    try:
        b = org.by_id.get(uuid.UUID(boss)) if boss else None
    except ValueError:
        b = None
    new_boss = b.id if b and hs.can_report_to(u, b, org) else None
    if boss and not new_boss:
        flash(ctx.request, "Так нельзя: получится круг (начальник подчиняется своему подчинённому)", "error")
    elif new_boss != u.boss_id:
        u.boss_id = new_boss
        msgs.append(f"подчиняется: {b.full_name}" if b else "подчиняется — по правилам")
    if u.role.code in hs.TEAM_ROLES:
        try:
            m = org.by_id.get(uuid.UUID(team)) if team else None
        except ValueError:
            m = None
        m = m if m and m.role.code in ("manager", "headmanager") else None
        if (m.id if m else None) != u.works_with_id:
            u.works_with_id = m.id if m else None
            msgs.append(f"в паре с менеджером {m.full_name}" if m else "без пары с менеджером")
    ctx.db.commit()
    if msgs:
        flash(ctx.request, "; ".join(msgs))
    return _back(f"/settings/structure?v={v if v in ('tree', 'teams') else 'tree'}&t=u-{u.id}")


@router.post("/structure/section")
def structure_section(ctx: Ctx = Depends(get_ctx), key: str = Form(...), on: str = Form("")):
    _structure_admin(ctx)
    from ..services import structure as ss
    if key not in ss.SECTIONS:
        raise Forbidden()
    ss.set_section(ctx.db, ctx.branch.id, key, bool(on))
    ctx.db.commit()
    flash(ctx.request, f"{ss.SECTIONS[key][0]}: {'включено' if on else 'выключено — раздела нет в меню ни у кого (данные сохранены)'}")
    return _back(f"/settings/structure?t=sec-{key}")


@router.post("/structure/keeper")
def structure_keeper(ctx: Ctx = Depends(get_ctx), doer: str = Form("")):
    """Пустое место «Кладовщик»: склад ведёт главный менеджер (head) или никто."""
    _structure_admin(ctx)
    from ..services import solo_keeper as sk
    sk.set_on(ctx.db, ctx.branch.id, doer == "head")
    ctx.db.commit()
    flash(ctx.request, "Склад ведёт главный менеджер" if doer == "head" else "Склад: главный менеджер больше не ведёт")
    return _back("/settings/structure?t=slot-keeper")


@router.post("/structure/preset")
def structure_preset(ctx: Ctx = Depends(get_ctx), key: str = Form(...)):
    _structure_admin(ctx)
    from ..services import structure as ss
    if key not in ss.PRESETS:
        raise Forbidden()
    ss.apply_preset(ctx.db, ctx.branch.id, key)
    ctx.db.commit()
    flash(ctx.request, f"Применено: {ss.PRESETS[key][0]}")
    return _back("/settings/structure")


@router.post("/structure/hint-skip")
def structure_hint_skip(ctx: Ctx = Depends(get_ctx), key: str = Form(...), back: str = Form("/settings/structure")):
    """09.12.2026 (брат): подсказка «СТО похожа на … — применить?» → «Оставить как есть»."""
    _structure_admin(ctx)
    from ..services import structure as ss
    if key not in ss.PRESETS:
        raise Forbidden()
    ss.skip_hint(ctx.db, ctx.branch.id, key)
    ctx.db.commit()
    flash(ctx.request, "Оставили как есть. Варианты СТО — «Настройки → Как устроена СТО»")
    return _back(back if back.startswith("/settings") else "/settings")


# ---------- Сотрудники ----------
@router.get("/users")
def users(ctx: Ctx = Depends(get_ctx), tab: str = ""):
    """Сотрудники: вкладки «Работают» и «Архив» (уволенные — вся их история сохраняется)."""
    ctx.need("users.manage", "staff.dismiss")
    rows = ctx.db.scalars(select(User).where(User.branch_id == ctx.branch.id)
                          .order_by(User.dismissed_on.desc(), User.full_name)).all()
    working = [u for u in rows if u.active]
    archive = [u for u in rows if not u.active]
    roles = ctx.db.scalars(select(Role).where(Role.branch_id == ctx.branch.id).order_by(Role.sort)).all()
    tab = "archive" if tab == "archive" else "work"
    return ctx.render("settings/users.html", title="Сотрудники", users=archive if tab == "archive" else working,
                      tab=tab, n_work=len(working), n_archive=len(archive), roles=roles)


def _date(v: str) -> date | None:
    try:
        return date.fromisoformat(v) if v else None
    except ValueError:
        return None


LOGIN_RE = re.compile(r"^[a-z0-9._-]{2,40}$")


@router.post("/users")
def user_create(ctx: Ctx = Depends(get_ctx), full_name: str = Form(...), login: str = Form(...),
                role_id: str = Form(...), password: str = Form(""), pin: str = Form("")):
    ctx.need("users.manage")
    login = login.strip().lower()
    err = _check_login(ctx, login) or _check_pin(pin) or _check_password(password)
    if err:
        flash(ctx.request, err, "error")
        return _back("/settings/users")
    role = _role(ctx, role_id)
    u = User(full_name=full_name.strip()[:120], login=login, role_id=role.id,
             password_hash=hash_secret(password) if password else "", pin_hash=hash_secret(pin) if pin else "")
    ctx.db.add(u)
    ctx.db.commit()
    flash(ctx.request, "Сотрудник добавлен")
    return _back(f"/settings/users/{u.id}")


def _check_login(ctx: Ctx, login: str, exclude=None) -> str:
    if not LOGIN_RE.match(login):
        return "Логин: латиница, цифры, точка, дефис — от 2 символов"
    q = select(User).where(User.login == login)
    if exclude:
        q = q.where(User.id != exclude)
    return "Такой логин уже есть" if ctx.db.scalar(q) else ""


def _check_pin(pin: str) -> str:
    # Ровно 4 цифры: клавиатура на iPhone входит сама после 4-й цифры
    return "" if not pin or (pin.isdigit() and len(pin) == 4) else "PIN: ровно 4 цифры"


def _check_password(pwd: str) -> str:
    return "" if not pwd or len(pwd) >= 6 else "Пароль: минимум 6 символов"


def _user(ctx: Ctx, user_id: str) -> User:
    try:
        u = ctx.db.get(User, uuid.UUID(user_id))
    except ValueError:
        raise Forbidden()
    if not u or u.branch_id != ctx.branch.id:
        raise Forbidden()
    return u


@router.get("/users/{user_id}")
def user_view(user_id: str, ctx: Ctx = Depends(get_ctx)):
    ctx.need("users.manage")
    u = _user(ctx, user_id)
    roles = ctx.db.scalars(select(Role).where(Role.branch_id == ctx.branch.id).order_by(Role.sort)).all()
    role_perms = set(ctx.db.scalars(select(RolePermission.permission).where(RolePermission.role_id == u.role_id)))
    overrides = {p.permission: p.allow for p in ctx.db.scalars(select(UserPermission).where(UserPermission.user_id == u.id))}
    cards = ctx.db.scalars(select(StaffCard).where(StaffCard.user_id == u.id).order_by(StaffCard.created_at)).all()
    from ..services.tools import holding
    held = holding(ctx.db, u.id)
    return ctx.render("settings/user.html", title=u.full_name, u=u, roles=roles, groups=_perm_groups(ctx),
                      n_tools=len(held), n_tools_temp=sum(1 for t in held if not t.is_personal),
                      role_perms=role_perms, overrides=overrides, cards=cards,
                      managers=[m for m in ctx.db.scalars(select(User).where(User.branch_id == ctx.branch.id, User.active.is_(True))
                                                          .order_by(User.full_name)) if m.role.code in ("manager", "headmanager")],
                      effective=effective_permissions(ctx.db, u), is_admin=u.role.code == ADMIN_ROLE)


@router.post("/users/{user_id}")
def user_save(user_id: str, ctx: Ctx = Depends(get_ctx), full_name: str = Form(...), login: str = Form(...),
              role_id: str = Form(...), phone: str = Form(""), hired_on: str = Form(""), works_with_id: str = Form(""),
              direction: str = Form("")):
    """Профиль. Увольнение — отдельной кнопкой (страница «Уволить»), тут не меняется."""
    ctx.need("users.manage")
    u = _user(ctx, user_id)
    login = login.strip().lower()
    if err := _check_login(ctx, login, exclude=u.id):
        flash(ctx.request, err, "error")
        return _back(f"/settings/users/{user_id}")
    new_role = _role(ctx, role_id)
    # Себя нельзя лишить роли админа — иначе можно потерять доступ к настройкам
    if u.id == ctx.user.id and u.role.code == ADMIN_ROLE and new_role.code != ADMIN_ROLE:
        flash(ctx.request, "Нельзя снять с себя роль админа", "error")
        return _back(f"/settings/users/{user_id}")
    u.full_name, u.login, u.role_id, u.phone = full_name.strip()[:120], login, new_role.id, phone.strip()[:40]
    u.direction = direction if direction in ("sto", "razbor") else ""   # 28.11.2026: зарплата — в расходы направления
    if (d := _date(hired_on)) and d != u.hired_date:
        u.hired_on = d
    if new_role.id != u.role_id and u.senior:   # 06.12.2026: сменили должность — «старший» снимается
        from ..services import pay_bonus as bsvc
        bsvc.end_senior(ctx.db, u)
        u.senior = False
    from ..services.hierarchy import TEAM_ROLES
    if new_role.code == "partsman":   # пара «менеджер ↔ запчастист» (11.11.2026)
        try:
            m = ctx.db.get(User, uuid.UUID(works_with_id)) if works_with_id else None
        except ValueError:
            m = None
        u.works_with_id = m.id if m and m.branch_id == ctx.branch.id else None
    elif new_role.code not in TEAM_ROLES:   # мастера: пара с менеджером — в «Как устроена СТО», тут не трогаем
        u.works_with_id = None
    ctx.db.commit()
    flash(ctx.request, "Сохранено")
    return _back(f"/settings/users/{user_id}")


@router.post("/users/{user_id}/secret")
def user_secret(user_id: str, ctx: Ctx = Depends(get_ctx), password: str = Form(""), pin: str = Form("")):
    ctx.need("users.manage")
    u = _user(ctx, user_id)
    if err := (_check_password(password) or _check_pin(pin)):
        flash(ctx.request, err, "error")
        return _back(f"/settings/users/{user_id}")
    if password:
        u.password_hash = hash_secret(password)
    if pin:
        u.pin_hash = hash_secret(pin)
    ctx.db.commit()
    flash(ctx.request, "Пароль / PIN обновлён" if (password or pin) else "Ничего не изменено")
    return _back(f"/settings/users/{user_id}")


# ---------- Увольнение, возврат, архив ----------
@router.get("/users/{user_id}/dismiss")
def dismiss_form(user_id: str, ctx: Ctx = Depends(get_ctx)):
    ctx.need("staff.dismiss")
    u = _user(ctx, user_id)
    if not u.active:
        return _back(f"/settings/users/{u.id}/archive")
    from ..models import Vehicle
    from ..models.orders import WO_STATUSES
    from ..services import orders as osvc
    from ..services import staff as ssvc
    from ..services.tools import holding
    orders = ssvc.open_orders(ctx.db, u)
    vehicles = {v.id: v for v in ctx.db.scalars(select(Vehicle).where(Vehicle.id.in_([o.vehicle_id for o, _ in orders])))}
    return ctx.render("settings/dismiss.html", title=f"Уволить — {u.full_name}", u=u, orders=orders, vehicles=vehicles,
                      tools=holding(ctx.db, u.id), appts=ssvc.future_appointments(ctx.db, u),
                      cands=ssvc.candidates(ctx.db, u), SLOTS=ssvc.SLOTS, STATUSES=WO_STATUSES,
                      fmt_plate=osvc.fmt_plate, today=date.today(), is_me=u.id == ctx.user.id)


@router.post("/users/{user_id}/dismiss")
async def dismiss_save(user_id: str, ctx: Ctx = Depends(get_ctx)):
    ctx.need("staff.dismiss")
    u = _user(ctx, user_id)
    form = await ctx.request.form()
    if u.id == ctx.user.id:
        flash(ctx.request, "Себя уволить нельзя", "error")
        return _back(f"/settings/users/{u.id}/dismiss")
    if not u.active:
        return _back(f"/settings/users/{u.id}/archive")
    from ..services import staff as ssvc
    from ..services.tools import holding
    if held := holding(ctx.db, u.id):
        flash(ctx.request, f"За сотрудником числится инструмент ({len(held)} шт.) — сначала проведите проверку при увольнении", "error")
        return _back(f"/settings/users/{u.id}/dismiss")
    if miss := ssvc.missing_transfers(ctx.db, u, dict(form)):
        flash(ctx.request, "Сначала передайте открытые наряды — уволенный не сможет войти и их закончить: "
              + ", ".join(miss[:6]) + (" …" if len(miss) > 6 else ""), "error")
        return _back(f"/settings/users/{u.id}/dismiss")
    on = _date(str(form.get("dismissed_on", ""))) or date.today()
    moved = ssvc.dismiss(ctx.db, u, ctx.user, on, str(form.get("reason", "")), dict(form))
    ctx.db.commit()
    flash(ctx.request, f"Сотрудник {u.full_name} уволен и перенесён в архив" + (f". Передано нарядов: {moved}" if moved else ""))
    return _back(f"/settings/users/{u.id}/archive")


@router.post("/users/{user_id}/rehire")
def rehire(user_id: str, ctx: Ctx = Depends(get_ctx)):
    ctx.need("staff.dismiss")
    u = _user(ctx, user_id)
    if not u.active:
        from ..services import staff as ssvc
        ssvc.rehire(ctx.db, u, date.today())
        ctx.db.commit()
        flash(ctx.request, f"{u.full_name} снова в работе")
    return _back(f"/settings/users/{u.id}" if ctx.can("users.manage") else "/settings/users")


ARCHIVE_TABS = {"orders": "Наряды", "works": "Работы", "time": "Табель", "pay": "Зарплата", "tools": "Инструмент"}


@router.get("/users/{user_id}/archive")
def archive_view(user_id: str, ctx: Ctx = Depends(get_ctx), tab: str = "orders"):
    """Всё по сотруднику за всё время: наряды, выполненные работы, табель, зарплата, инструмент."""
    ctx.need("users.manage", "staff.dismiss")
    u = _user(ctx, user_id)
    db = ctx.db
    from sqlalchemy import or_
    from ..models import PayrollAccrual, PayrollPayout, ToolCheck, ToolMove, Tool, Vehicle, WorkOrder, WoWork
    from ..models.orders import WO_STATUSES
    from ..models.tools import CHECK_KINDS, CHECK_STATUS
    from ..services import orders as osvc
    from ..services import payroll as psvc
    from ..services import staff as ssvc
    from ..services.attendance import month_grid
    d1 = u.hired_date
    d2 = u.dismissed_on or date.today()
    tabs = {k: v for k, v in ARCHIVE_TABS.items()
            if (k != "pay" or ctx.can("payroll.view_all")) and (k != "time" or ctx.can("attendance.view_all"))}
    tab = tab if tab in tabs else "orders"

    works = db.scalars(select(WoWork).where(WoWork.mechanic_id == u.id, WoWork.status == "done")
                       .order_by(WoWork.done_at.desc())).all()
    work_wo = {w.work_order_id for w in works}
    orders = db.scalars(select(WorkOrder).where(WorkOrder.branch_id == ctx.branch.id, or_(
        WorkOrder.mechanic_id == u.id, WorkOrder.manager_id == u.id, WorkOrder.partsman_id == u.id,
        WorkOrder.id.in_(work_wo))).order_by(WorkOrder.created_at.desc())).all()
    omap = {o.id: o for o in orders}
    vehicles = {v.id: v for v in db.scalars(select(Vehicle).where(Vehicle.id.in_([o.vehicle_id for o in orders])))}
    hours = sum((Decimal(w.hours or 0) * Decimal(w.qty or 1) for w in works), Decimal(0))

    # Табель и зарплата — по месяцам, от приёма до сегодня (после увольнения бывает расчёт)
    last = date.today() if date.today() > d2 else d2
    months = []
    y, m = d1.year, d1.month
    while (y, m) <= (last.year, last.month):
        months.append((y, m))
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    time_rows, days_total, minutes_total = [], 0, 0
    if "time" in tabs:
        for y, m in months:
            grid = month_grid(db, ctx.branch.id, [u], y, m)[u.id]
            days = [d for d in grid.values() if d.minutes or d.open]
            if days:
                mins = sum(d.minutes for d in days)
                time_rows.append((date(y, m, 1), len(days), mins))
                days_total, minutes_total = days_total + len(days), minutes_total + mins
    pay_rows, pay = [], None
    if "pay" in tabs:
        acc = db.scalars(select(PayrollAccrual).where(PayrollAccrual.user_id == u.id, PayrollAccrual.status != "cancelled")).all()
        outs = db.scalars(select(PayrollPayout).where(PayrollPayout.user_id == u.id)).all()
        by = {}
        for a in acc:
            r = by.setdefault(a.on_date.replace(day=1), [Decimal(0), Decimal(0)])
            r[0] += a.amount
        for p in outs:
            r = by.setdefault(p.paid_on.replace(day=1), [Decimal(0), Decimal(0)])
            r[1] += p.amount
        from calendar import monthrange
        pay_rows = sorted(((k, k.replace(day=monthrange(k.year, k.month)[1]), a, p) for k, (a, p) in by.items()),
                          reverse=True)
        accrued, paid = sum((a.amount for a in acc), Decimal(0)), sum((p.amount for p in outs), Decimal(0))
        pay = {"accrued": accrued, "paid": paid, "due": accrued - paid}
    checks = db.scalars(select(ToolCheck).where(ToolCheck.user_id == u.id).order_by(ToolCheck.created_at.desc())).all()
    moves = db.scalars(select(ToolMove).where(or_(ToolMove.to_user == u.id, ToolMove.from_user == u.id))
                       .order_by(ToolMove.created_at.desc())).all()
    tools = {t.id: t for t in db.scalars(select(Tool).where(Tool.id.in_([mv.tool_id for mv in moves])))}
    by_user = db.get(User, u.dismissed_by) if u.dismissed_by else None
    return ctx.render("settings/archive.html", title=u.full_name, u=u, tab=tab, tabs=tabs, d1=d1, d2=d2,
                      tenure=ssvc.tenure(d1, d2), by_user=by_user, orders=orders, omap=omap, vehicles=vehicles,
                      works=works, hours=hours, time_rows=time_rows, days_total=days_total,
                      minutes_total=minutes_total, pay_rows=pay_rows, pay=pay, checks=checks, moves=moves,
                      tools=tools, STATUSES=WO_STATUSES, CHECK_KINDS=CHECK_KINDS, CHECK_STATUS=CHECK_STATUS,
                      fmt_plate=osvc.fmt_plate, MONTHS=MONTHS_RU)


MONTHS_RU = ["", "Январь", "Февраль", "Март", "Апрель", "Май", "Июнь", "Июль", "Август", "Сентябрь", "Октябрь",
             "Ноябрь", "Декабрь"]


@router.post("/users/{user_id}/cards")
def card_add(user_id: str, ctx: Ctx = Depends(get_ctx), uid: str = Form(...), label: str = Form("")):
    ctx.need("users.manage")
    u = _user(ctx, user_id)
    uid = uid.strip()
    if not uid or len(uid) > 64:
        flash(ctx.request, "Номер карты пустой", "error")
    elif ctx.db.scalar(select(StaffCard).where(StaffCard.uid == uid)):
        flash(ctx.request, "Эта карта уже привязана к сотруднику", "error")
    else:
        ctx.db.add(StaffCard(user_id=u.id, uid=uid, label=label.strip()[:80]))
        ctx.db.commit()
        flash(ctx.request, "Карта привязана")
    return _back(f"/settings/users/{user_id}")


@router.post("/users/{user_id}/cards/{card_id}/toggle")
def card_toggle(user_id: str, card_id: str, ctx: Ctx = Depends(get_ctx)):
    ctx.need("users.manage")
    u = _user(ctx, user_id)
    card = ctx.db.get(StaffCard, uuid.UUID(card_id))
    if card and card.user_id == u.id:
        card.active = not card.active
        ctx.db.commit()
    return _back(f"/settings/users/{user_id}")


@router.post("/users/{user_id}/perm")
def user_perm(user_id: str, ctx: Ctx = Depends(get_ctx), perm: str = Form(...), mode: str = Form(...)):
    """mode: role — как у роли, allow — разрешить, deny — запретить."""
    ctx.need("users.manage")
    u = _user(ctx, user_id)
    if not ctx.db.get(Permission, perm) or mode not in ("role", "allow", "deny"):
        return JSONResponse({"ok": False}, status_code=400)
    row = ctx.db.scalar(select(UserPermission).where(UserPermission.user_id == u.id, UserPermission.permission == perm))
    if mode == "role":
        if row:
            ctx.db.delete(row)
    elif row:
        row.allow = mode == "allow"
    else:
        ctx.db.add(UserPermission(user_id=u.id, permission=perm, allow=mode == "allow"))
    ctx.db.commit()
    return {"ok": True, "effective": perm in effective_permissions(ctx.db, u)}


# ---------- Рабочие места (21.11.2026, брат; было «Подъёмники и слесари») ----------
@router.get("/lifts")
def lifts_view(ctx: Ctx = Depends(get_ctx)):
    ctx.need("settings.access")
    from ..models.org import PLACE_KINDS
    from ..services import places as psvc
    from ..services.orders import staff_by_role
    if psvc.ensure(ctx.db, ctx.branch.id):
        ctx.db.commit()
    places = psvc.all_places(ctx.db, ctx.branch.id)
    masters = staff_by_role(ctx.db, ctx.branch.id, "masters")
    groups = [{"kind": k, "title": v[1], "one": v[0], "limit": v[3], "items": [p for p in places if p.kind == k]}
              for k, v in PLACE_KINDS.items()]
    return ctx.render("settings/lifts.html", title="Рабочие места", groups=groups, masters=masters,
                      by_id={m.id: m for m in masters}, KINDS=PLACE_KINDS, ROLE_KIND=psvc.ROLE_KIND)


@router.post("/lifts/{lift_id}")
def lift_save(lift_id: str, ctx: Ctx = Depends(get_ctx), name: str = Form(""), mechanic_id: str = Form(""),
              active: str = Form(""), kind: str = Form(""), number: str = Form("")):
    ctx.need("settings.access")
    from ..models import Lift
    from ..services import places as psvc
    lift = ctx.db.get(Lift, uuid.UUID(lift_id))
    if not lift or lift.branch_id != ctx.branch.id:
        raise Forbidden()
    mech = ctx.db.get(User, uuid.UUID(mechanic_id)) if mechanic_id else None
    if mech and (mech.branch_id != ctx.branch.id or mech.role.code not in MASTERS):
        mech = None
    try:
        n = int(number) if number else lift.number
    except ValueError:
        n = lift.number
    err = psvc.save(ctx.db, lift, kind or lift.kind, n, name, mech, bool(active))
    if err:
        ctx.db.rollback()
        flash(ctx.request, err, "error")
    else:
        ctx.db.commit()
        flash(ctx.request, f"{lift.label} — сохранено" + ("" if lift.active else " (выключено)"))
    return _back("/settings/lifts")


# ======================= Ячейки ключей (18.11.2026) =======================
@router.get("/keys")
def keys_view(ctx: Ctx = Depends(get_ctx)):
    """Сколько крючков в шкафу у каждого рабочего места и какие сейчас заняты (какой машиной)."""
    ctx.need("settings.access")
    return ctx.render("settings/keys.html", title="Ячейки ключей", editable=True, **keys_data(ctx))


def keys_data(ctx: Ctx) -> dict:
    """Таблица крючков (21.11.2026: и в «Настройках», и на «Пульте» менеджера — только смотреть)."""
    from ..models import Vehicle, WorkOrder
    from ..models.orders import WO_ACTIVE
    from ..services import keys as ksvc
    from ..services.orders import fmt_plate
    rows = ctx.db.scalars(select(WorkOrder).where(WorkOrder.branch_id == ctx.branch.id, WorkOrder.status.in_(WO_ACTIVE),
                                                 WorkOrder.key_slot.is_not(None))).all()
    vs = {v.id: v for v in ctx.db.scalars(select(Vehicle).where(Vehicle.id.in_([o.vehicle_id for o in rows])))} if rows else {}
    by_slot = {o.key_slot: o for o in rows if o.key_slot}
    without = [o for o in rows if o.key_slot == 0]
    return dict(s=ksvc.stats(ctx.db, ctx.branch.id), by_slot=by_slot, without=without, vs=vs, fmt_plate=fmt_plate)


@router.post("/keys")
def keys_save(ctx: Ctx = Depends(get_ctx), count: str = Form("50")):
    ctx.need("settings.access")
    from ..services import keys as ksvc
    try:
        n = int(count.strip())
    except ValueError:
        n = 0
    if not 1 <= n <= 500:
        flash(ctx.request, "Число крючков — от 1 до 500", "error")
        return _back("/settings/keys")
    top = ksvc.stats(ctx.db, ctx.branch.id)["max_busy"]
    if n < top:
        flash(ctx.request, f"Крючок {top} сейчас занят — меньше {top} поставить нельзя, пока машину не выдадут", "error")
        return _back("/settings/keys")
    st.put(ctx.db, ctx.branch.id, "keys", {"count": n})
    ctx.db.commit()
    flash(ctx.request, f"Крючков в шкафу: {n}")
    return _back("/settings/keys")


# ======================= Менеджеры и запчастисты (12.11.2026) =======================
# Пары «менеджер ↔ запчастист»: админ, директор, зам переставляют (не сработались, менеджер заболел).
# Открытые наряды остаются за прежней парой — они их дорабатывают; новые наряды идут по новой паре.
def _pairs_staff(ctx: Ctx):
    from ..services.orders import staff_by_role
    return staff_by_role(ctx.db, ctx.branch.id, "manager"), staff_by_role(ctx.db, ctx.branch.id, "partsman")


@router.get("/pairs")
def pairs(ctx: Ctx = Depends(get_ctx)):
    ctx.need("orders.grant_access")
    from ..models import WorkOrder
    from ..models.orders import WO_ACTIVE
    managers, partsmen = _pairs_staff(ctx)
    load = dict(ctx.db.execute(select(WorkOrder.partsman_id, func.count()).where(
        WorkOrder.branch_id == ctx.branch.id, WorkOrder.status.in_(WO_ACTIVE)).group_by(WorkOrder.partsman_id)).all())
    mload = dict(ctx.db.execute(select(WorkOrder.manager_id, func.count()).where(
        WorkOrder.branch_id == ctx.branch.id, WorkOrder.status.in_(WO_ACTIVE)).group_by(WorkOrder.manager_id)).all())
    ids = {m.id for m in managers}
    cols = [{"m": m, "p": [p for p in partsmen if p.works_with_id == m.id]} for m in managers]
    free = [p for p in partsmen if p.works_with_id not in ids]
    return ctx.render("settings/pairs.html", title="Менеджеры и запчастисты", cols=cols, free=free, managers=managers,
                      load=load, mload=mload)


@router.post("/pairs")
def pairs_save(ctx: Ctx = Depends(get_ctx), partsman_id: str = Form(""), manager_id: str = Form(""),
               swap_a: str = Form(""), swap_b: str = Form("")):
    ctx.need("orders.grant_access")
    managers, partsmen = _pairs_staff(ctx)
    mids = {str(m.id): m for m in managers}
    if swap_a and swap_b:   # поменять местами всех запчастистов двух менеджеров
        if swap_a in mids and swap_b in mids and swap_a != swap_b:
            a, b = mids[swap_a], mids[swap_b]
            pa = [p for p in partsmen if p.works_with_id == a.id]
            pb = [p for p in partsmen if p.works_with_id == b.id]
            for p in pa:
                p.works_with_id = b.id
            for p in pb:
                p.works_with_id = a.id
            ctx.db.commit()
            flash(ctx.request, f"Поменяли местами: запчастисты {a.short_name} ↔ {b.short_name}")
        return _back("/settings/pairs")
    p = next((x for x in partsmen if str(x.id) == partsman_id), None)
    if not p:
        raise Forbidden()
    m = mids.get(manager_id)
    p.works_with_id = m.id if m else None
    ctx.db.commit()
    flash(ctx.request, f"{p.full_name} теперь работает с {m.full_name}" if m else f"{p.full_name} — без закреплённого менеджера")
    return _back("/settings/pairs")
