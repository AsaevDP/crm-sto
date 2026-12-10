"""Данные владельца (25.11.2026, брат): «Фотоархив» и «Архив клиентов» в «Настройках».

Видит — право data.archive (по умолчанию только админ = владелец). Удаляет фото и меняет срок хранения — только админ.
"""
import uuid
from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, Depends, Form
from fastapi.responses import FileResponse, RedirectResponse

from ..models import WoPhoto, WorkOrder
from ..permissions import ADMIN_ROLE
from ..services import client_archive as ca
from ..services import photo_archive as pa
from ..services import settings as st
from ..web import Ctx, Forbidden, flash, get_ctx

router = APIRouter(prefix="/settings")
TABS = {"orders": "Наряды", "cars": "Машины", "razbor": "Склад и разбор", "tools": "Инструмент"}


def _to(url):
    return RedirectResponse(url, status_code=303)


def _admin(ctx: Ctx):
    ctx.need("data.archive")
    if ctx.user.role.code != ADMIN_ROLE:
        raise Forbidden()


# ---------- Фотоархив ----------
@router.get("/photos")
def photos(ctx: Ctx = Depends(get_ctx), tab: str = "orders", m: str = "", q: str = ""):
    ctx.need("data.archive")
    tab = tab if tab in TABS else "orders"
    b = ctx.branch.id
    data = {}
    if tab == "orders":
        data["groups"] = pa.order_groups(ctx.db, b, m, q)
        data["months"] = pa.months(ctx.db, b)
    elif tab == "cars":
        data["cars"] = pa.cars(ctx.db, b)
    elif tab == "razbor":
        data["files"] = pa.razbor_files(ctx.db, b)
    else:
        data["files"] = pa.tool_files(ctx.db, b)
    from ..services import photo_copy
    return ctx.render("settings/photos.html", title="Фотоархив", tab=tab, TABS=TABS, m=m, q=q,
                      pc=photo_copy.status(ctx.db),
                      sm=pa.summary(ctx.db, b), s=st.get(ctx.db, b, "photos"), KINDS=pa.KINDS,
                      is_admin=ctx.user.role.code == ADMIN_ROLE, STAGES={"intake": "Приёмка", "diag": "Диагностика",
                                                                          "work": "Работа"}, **data)


@router.get("/photos/file")
def photo_file(rel: str, ctx: Ctx = Depends(get_ctx)):
    ctx.need("data.archive")
    p = pa.path(rel)
    if p is None:
        raise Forbidden()
    return FileResponse(p, headers={"Cache-Control": "private, max-age=86400"})


@router.post("/photos/keep")
def photos_keep(ctx: Ctx = Depends(get_ctx), keep_days: str = Form("365")):
    _admin(ctx)
    try:
        d = int(keep_days)
    except ValueError:
        d = 0
    if not 30 <= d <= 3650:
        flash(ctx.request, "Срок хранения — от 30 до 3650 дней", "error")
        return _to("/settings/photos")
    st.put(ctx.db, ctx.branch.id, "photos", {"keep_days": d})
    ctx.db.commit()
    flash(ctx.request, f"Фото нарядов хранятся {d} дн.")
    return _to("/settings/photos")


@router.post("/photos/cleanup")
def photos_cleanup(ctx: Ctx = Depends(get_ctx)):
    _admin(ctx)
    n = pa.cleanup(ctx.db, ctx.branch.id)
    flash(ctx.request, f"Удалено старых фото: {n}" if n else "Старых фото нет — удалять нечего")
    return _to("/settings/photos")


@router.post("/photos/delete")
def photos_delete(ctx: Ctx = Depends(get_ctx), kind: str = Form(""), pid: str = Form(""), back: str = Form("")):
    """Удалить вручную — только админ: одно фото наряда, все фото наряда или фото склада / разбора."""
    _admin(ctx)
    try:
        u = uuid.UUID(pid)
    except ValueError:
        raise Forbidden()
    n = 0
    if kind == "wo":
        p = ctx.db.get(WoPhoto, u)
        if p and p.branch_id == ctx.branch.id:
            pa.delete_wo_photo(ctx.db, p)
            n = 1
    elif kind == "order":
        wo = ctx.db.get(WorkOrder, u)
        if wo and wo.branch_id == ctx.branch.id:
            n = pa.delete_order_photos(ctx.db, wo.id)
    elif kind in ("donor_photos", "stock_photos", "site_new_photos"):
        n = 1 if pa.delete_razbor_photo(ctx.db, kind, u) else 0
    ctx.db.commit()
    flash(ctx.request, f"Удалено фото: {n}")
    return _to(back if back.startswith("/settings/photos") else "/settings/photos")


# ---------- Копия фото (02.12.2026) ----------
@router.post("/photos/copy")
def photos_copy(ctx: Ctx = Depends(get_ctx)):
    _admin(ctx)
    from ..services import photo_copy
    r = photo_copy.sync()
    flash(ctx.request, f"Копия фото обновлена: добавлено {r['copied']}, всего в копии {r['n']}"
          if r["copied"] else f"Копия фото уже полная: {r['n']} фото")
    return _to("/settings/photos#copy")


@router.post("/photos/restore")
def photos_restore(ctx: Ctx = Depends(get_ctx)):
    """Вернуть недостающие фото из копии. Что есть — не трогаем, удалённое нарочно — не возвращаем."""
    _admin(ctx)
    from ..services import photo_copy
    r = photo_copy.restore(ctx.db)
    if r["restored"]:
        from .. import audit
        audit.write(ctx.db, "photo_copy", "all", "restore", {"restored": r["restored"]})
        ctx.db.commit()
    flash(ctx.request, f"Восстановлено фото: {r['restored']}" if r["restored"] else "Все фото на месте — возвращать нечего")
    return _to("/settings/photos#copy")


# ---------- Данные и восстановление — все архивы вместе (02.12.2026, шаг 10) ----------
@router.get("/data")
def data_all(ctx: Ctx = Depends(get_ctx)):
    ctx.need("data.archive")
    from ..services import archive_all as al
    from ..services import backup
    from ..services import copy_places as cp
    from ..config import SERVER
    from ..services import server_health
    return ctx.render("settings/data_all.html", title="Данные и восстановление", rows=al.status(ctx.db, ctx.branch.id),
                      server=server_health.overview() if SERVER else None,
                      root=str(ca.root(ctx.db, ctx.branch.id)), backups=backup.listing()[:3],
                      cp=cp.overview(ctx.db, ctx.branch.id), REMIND=cp.REMIND, CP_FOLDER=cp.FOLDER,
                      gb=cp._gb, open_add=ctx.request.query_params.get("add") == "1",
                      is_admin=ctx.user.role.code == ADMIN_ROLE, check=ctx.request.session.pop("all_check", None),
                      done=ctx.request.session.pop("all_done", None))


@router.post("/data/db-now")
def data_db_now(ctx: Ctx = Depends(get_ctx)):
    """10.12.2026 (брат): «Сделать копию базы сейчас» — свежая копия перед переездом на сервер (или просто на всякий
    случай). Та же копия, что ночью: файл crm-….db (Lite) / crm-….dump (Pro) в папке backups."""
    _admin(ctx)
    from ..services import backup
    try:
        p = backup.make("manual")
    except Exception as e:  # noqa: BLE001
        flash(ctx.request, f"Копия не сделана: {e}")
        return _to("/settings/data")
    from .. import audit
    audit.write(ctx.db, "backup", "db", "manual", {"файл": p.name if p else ""})
    ctx.db.commit()
    flash(ctx.request, f"Копия базы сделана: {p.name}" if p else "Копия базы не сделана")
    return _to("/settings/data")


# ---------- Места для копий (05.12.2026, брат): второй диск, флешка — КОПИЯ всех данных ----------
def _cp_back(pid: str = ""):
    return _to("/settings/data" + (f"#cp-{pid}" if pid else "#places"))


def _cp_log(ctx: Ctx, pid: str, action: str, data: dict):
    from .. import audit
    audit.write(ctx.db, "copy_places", pid or "all", action, data)


@router.post("/data/places")
def places_add(ctx: Ctx = Depends(get_ctx), path: str = Form(""), remind: str = Form("14"), now: str = Form("")):
    _admin(ctx)
    from ..services import copy_places as cp
    err = cp.add(ctx.db, ctx.branch.id, path, int(remind) if remind.isdigit() else cp.DEFAULT_REMIND)
    if err:
        flash(ctx.request, err, "error")
        return _to("/settings/data?add=1#places")
    pid = cp.places(ctx.db, ctx.branch.id)[-1]["id"]
    _cp_log(ctx, pid, "create", {"path": path.strip()})
    ctx.db.commit()
    if now:
        r = cp.run(ctx.db, ctx.branch.id, pid)[0]
        flash(ctx.request, "Место добавлено, копия сделана" if r["ok"] else f"Место добавлено, но копия не сделана: {r['error']}",
              "ok" if r["ok"] else "error")
    else:
        flash(ctx.request, "Место добавлено — копия сделается сама ночью")
    return _cp_back(pid)


@router.post("/data/places/run")
def places_run_all(ctx: Ctx = Depends(get_ctx)):
    _admin(ctx)
    from ..services import copy_places as cp
    res = cp.run(ctx.db, ctx.branch.id, force=True)
    bad = [r for r in res if not r["ok"]]
    _cp_log(ctx, "", "run", {"ok": len(res) - len(bad), "bad": len(bad)})
    ctx.db.commit()
    if not res:
        flash(ctx.request, "Мест для копий нет — добавьте второй диск или флешку", "error")
    elif bad:
        flash(ctx.request, "Не везде получилось: " + "; ".join(f"{r['place']['path']} — {r['error']}" for r in bad), "error")
    else:
        flash(ctx.request, f"Копия сделана во все места: {len(res)}")
    return _cp_back()


@router.post("/data/places/{pid}/run")
def places_run(pid: str, ctx: Ctx = Depends(get_ctx)):
    _admin(ctx)
    from ..services import copy_places as cp
    res = cp.run(ctx.db, ctx.branch.id, pid)
    if not res:
        raise Forbidden()
    r = res[0]
    _cp_log(ctx, pid, "run", {"ok": r["ok"], "copied": r["copied"], "error": r["error"]})
    ctx.db.commit()
    flash(ctx.request, (f"Копия сделана: файлов обновлено {r['copied']}" if r["copied"] else "Копия сделана — всё уже было на месте")
          if r["ok"] else r["error"], "ok" if r["ok"] else "error")
    return _cp_back(pid)


@router.post("/data/places/{pid}/change")
def places_change(pid: str, ctx: Ctx = Depends(get_ctx), path: str = Form("")):
    _admin(ctx)
    from ..services import copy_places as cp
    old = next((p["path"] for p in cp.places(ctx.db, ctx.branch.id) if p.get("id") == pid), "")
    err = cp.change(ctx.db, ctx.branch.id, pid, path)
    if err:
        flash(ctx.request, err, "error")
        return _cp_back(pid)
    _cp_log(ctx, pid, "update", {"path": [old, path.strip()]})
    ctx.db.commit()
    r = cp.run(ctx.db, ctx.branch.id, pid)[0]
    flash(ctx.request, ("Папка сменена, полная копия сделана. Старая копия осталась в прежней папке — удалить её можно вручную"
                        if r["ok"] else f"Папка сменена, но копия не сделана: {r['error']}"), "ok" if r["ok"] else "error")
    return _cp_back(pid)


@router.post("/data/places/{pid}/set")
def places_set(pid: str, ctx: Ctx = Depends(get_ctx), active: str = Form(""), remind: str = Form("")):
    _admin(ctx)
    from ..services import copy_places as cp
    kw = {}
    if active in ("0", "1"):
        kw["active"] = active == "1"
    if remind.isdigit():
        kw["remind"] = int(remind)
    err = cp.update(ctx.db, ctx.branch.id, pid, **kw)
    if err:
        raise Forbidden()
    _cp_log(ctx, pid, "update", {k: v for k, v in kw.items()})
    ctx.db.commit()
    flash(ctx.request, {"1": "Место включено", "0": "Место выключено — копия туда не делается"}.get(active, "Сохранено"))
    return _cp_back(pid)


@router.post("/data/places/{pid}/remove")
def places_remove(pid: str, ctx: Ctx = Depends(get_ctx)):
    _admin(ctx)
    from ..services import copy_places as cp
    old = next((p["path"] for p in cp.places(ctx.db, ctx.branch.id) if p.get("id") == pid), "")
    if cp.remove(ctx.db, ctx.branch.id, pid):
        raise Forbidden()
    _cp_log(ctx, pid, "delete", {"path": old})
    ctx.db.commit()
    flash(ctx.request, f"Место убрано из списка. Файлы копии остались на диске: {old}")
    return _cp_back()


@router.get("/data/places/{pid}/db/{name}")
def places_db_file(pid: str, name: str, ctx: Ctx = Depends(get_ctx)):
    """Скачать копию базы за выбранный день (zip) — для восстановления всей базы (см. инструкцию владельца)."""
    _admin(ctx)
    from ..services import copy_places as cp
    p = cp.find_backup(ctx.db, ctx.branch.id, pid, name)
    if p is None:
        raise Forbidden()
    return FileResponse(p, filename=p.name, media_type="application/zip")


@router.get("/data/howto")
def data_all_howto(ctx: Ctx = Depends(get_ctx)):
    """«КОПИИ — КАК УСТРОЕНО» — тот же текст, что в файле в папке программы и архива."""
    ctx.need("data.archive")
    from fastapi.responses import PlainTextResponse
    from ..config import DATA_DIR
    from ..services import archive_all as al
    from ..services import copy_places as cp
    return PlainTextResponse(al.howto_text(ca.root(ctx.db, ctx.branch.id).resolve(), DATA_DIR.resolve(),
                                           [p["path"] for p in cp.places(ctx.db, ctx.branch.id) if p.get("active", True)]))


@router.post("/data/run")
def data_all_run(ctx: Ctx = Depends(get_ctx)):
    _admin(ctx)
    from ..services import archive_all as al
    al.export_everything(ctx.db, ctx.branch.id)
    flash(ctx.request, "Все архивы обновлены")
    return _to("/settings/data")


@router.get("/data/zip")
def data_all_zip(ctx: Ctx = Depends(get_ctx)):
    _admin(ctx)
    p = ca.make_zip(ctx.db, ctx.branch.id)
    return FileResponse(p, filename=f"архив-crm-{datetime.now():%Y-%m-%d}.zip", media_type="application/zip")


@router.post("/data/restore")
def data_all_restore(ctx: Ctx = Depends(get_ctx), folder: str = Form(""), go: str = Form(""), place: str = Form("")):
    """Проверить (сколько добавится по каждому шагу) или восстановить всё по порядку. Существующее не трогаем.
    place — из «Места для копий» (второй диск, флешка) вместо основной папки."""
    _admin(ctx)
    from ..services import archive_all as al
    if place:
        from ..services import copy_places as cp
        x = next((p for p in cp.places(ctx.db, ctx.branch.id) if p.get("id") == place), None)
        if not x:
            raise Forbidden()
        folder = str(Path(x["path"]))
    base = Path(folder.strip()) if folder.strip() else None
    if base is not None and not base.exists():
        flash(ctx.request, f"Папка не найдена: {base}", "error")
        return _to("/settings/data#restore")
    if go:
        from ..services import backup
        backup.make("before-restore-all")
        steps = al.restore_everything(ctx.db, ctx.branch.id, ctx.user.id, base=base)
        ctx.request.session["all_done"] = {"steps": steps, "folder": folder.strip()}
        flash(ctx.request, "Восстановление закончено — итоги ниже")
        return _to("/settings/data#restore")
    steps = al.restore_everything(ctx.db, ctx.branch.id, ctx.user.id, base=base, dry=True)
    ctx.db.rollback()
    ctx.request.session["all_check"] = {"steps": steps, "folder": folder.strip(),
                                        "any": any(s.get("n") for s in steps)}
    return _to("/settings/data#restore")


# ---------- Архивы разделов: склад и дальше (02.12.2026) ----------
@router.get("/data-archive")
def data_archive(ctx: Ctx = Depends(get_ctx)):
    ctx.need("data.archive")
    from ..services import data_archive as da
    from ..services import audit_view as av
    cov: dict = {}
    for t, where in da.coverage().items():   # карта данных: где копия каждой таблицы
        cov.setdefault(where or "НЕТ В АРХИВЕ", []).append(av.TABLE_NAMES.get(t, t))
    return ctx.render("settings/data_archive.html", title="Архивы разделов", sections=da.status(ctx.db, ctx.branch.id),
                      coverage=sorted(cov.items(), key=lambda x: (x[0].startswith("не храним"), x[0])),
                      is_admin=ctx.user.role.code == ADMIN_ROLE, check=ctx.request.session.pop("darch_check", None))


@router.post("/data-archive/{key}/run")
def data_archive_run(key: str, ctx: Ctx = Depends(get_ctx)):
    _admin(ctx)
    from ..services import data_archive as da
    if key not in da.SECTIONS:
        raise Forbidden()
    r = da.export_section(ctx.db, ctx.branch.id, key)
    flash(ctx.request, f"Архив «{da.SECTIONS[key]['title']}» обновлён: записей {r['rows']}"
          + ("" if r["changed"] else " (без изменений)") + (f", новых фото {r['photos']}" if r["photos"] else ""))
    return _to(f"/settings/data-archive#{key}")


@router.get("/data-archive/{key}/xlsx")
def data_archive_xlsx(key: str, ctx: Ctx = Depends(get_ctx)):
    _admin(ctx)
    from ..services import data_archive as da
    if key not in da.SECTIONS:
        raise Forbidden()
    name = f"{da.SECTIONS[key]['folder']}.xlsx"
    p = da.folder(ctx.db, ctx.branch.id, key) / name
    if not p.is_file():
        raise Forbidden()
    return FileResponse(p, filename=name)


@router.post("/data-archive/{key}/restore")
def data_archive_restore(key: str, ctx: Ctx = Depends(get_ctx), folder: str = Form(""), go: str = Form("")):
    """Проверить (сколько добавится) или восстановить раздел из архива. Существующее не трогаем."""
    _admin(ctx)
    from ..services import data_archive as da
    if key not in da.SECTIONS:
        raise Forbidden()
    base = Path(folder.strip()) if folder.strip() else da.folder(ctx.db, ctx.branch.id, key)
    doc, err, base = da.read_doc(base, key)
    if doc is None:
        flash(ctx.request, err, "error")
        return _to(f"/settings/data-archive#{key}")
    if go:
        from ..services import backup
        backup.make("before-restore")
        r = da.restore(ctx.db, doc, ctx.branch.id, ctx.user.id, base=base)
        flash(ctx.request, f"«{da.SECTIONS[key]['title']}» восстановлен: добавлено записей {r['total']}"
              + (f", дозаполнено связей {r['relinked']}" if r["relinked"] else "")
              + (f", фото {r['photos']}" if r["photos"] else "")
              + (f", убрано двойников справочника {r['dupes']}" if r["dupes"] else "")
              + (f", привязано к уже существующим (тот же логин / код) {sum(r['matched'].values())}" if r["matched"] else "")
              + (f", у них дозаполнено пустых полей {r['filled']}" if r["filled"] else "")
              + (f", не подошло {sum(r['skipped'].values())}" if r["skipped"] else ""))
        return _to(f"/settings/data-archive#{key}")
    r = da.restore(ctx.db, doc, ctx.branch.id, ctx.user.id, dry=True)
    ctx.db.rollback()
    from ..services import audit_view as av
    ctx.request.session["darch_check"] = {
        "key": key, "folder": folder.strip(), "in_archive": r["in_archive"], "total": r["total"],
        "relinked": r["relinked"], "skipped": sum(r["skipped"].values()), "matched": sum(r["matched"].values()),
        "by": [[av.TABLE_NAMES.get(t, t), n] for t, n in r["added"].items() if n]}
    return _to(f"/settings/data-archive#{key}")


# ---------- Архив журнала действий (02.12.2026) ----------
@router.get("/journal-archive")
def journal_archive(ctx: Ctx = Depends(get_ctx)):
    ctx.need("data.archive")
    from ..services import audit_archive as aa
    return ctx.render("settings/journal_archive.html", title="Архив журнала", s=aa.status(ctx.db, ctx.branch.id),
                      is_admin=ctx.user.role.code == ADMIN_ROLE, check=ctx.request.session.pop("jarch_check", None))


@router.post("/journal-archive/run")
def journal_archive_run(ctx: Ctx = Depends(get_ctx)):
    _admin(ctx)
    from ..services import audit_archive as aa
    r = aa.export_all(ctx.db, ctx.branch.id)
    flash(ctx.request, f"Архив журнала обновлён: месяцев {r['months']}, переписано {r['changed']}, записей {r['rows']}")
    return _to("/settings/journal-archive")


@router.get("/journal-archive/file")
def journal_archive_file(name: str, ctx: Ctx = Depends(get_ctx)):
    """Скачать Excel одного месяца."""
    _admin(ctx)
    from ..services import audit_archive as aa
    base = aa.folder(ctx.db, ctx.branch.id)
    p = (base / name).resolve()
    if base.resolve() not in p.parents or not p.is_file() or not name.startswith("Журнал ") or p.suffix != ".xlsx":
        raise Forbidden()
    return FileResponse(p, filename=name)


@router.post("/journal-archive/restore")
def journal_archive_restore(ctx: Ctx = Depends(get_ctx), folder: str = Form(""), go: str = Form("")):
    """Проверить (сколько добавится) или восстановить журнал из папки архива. Существующее не трогаем."""
    _admin(ctx)
    from ..services import audit_archive as aa
    base = Path(folder.strip()) if folder.strip() else aa.folder(ctx.db, ctx.branch.id)
    docs, errors = aa.read_docs(base)
    if not docs:
        flash(ctx.request, "; ".join(errors) or "В папке нет файлов «Журнал ….json»", "error")
        return _to("/settings/journal-archive")
    if go:
        from ..services import backup
        backup.make("before-restore")
        r = aa.restore(ctx.db, docs, ctx.branch.id)
        flash(ctx.request, f"Журнал восстановлен: добавлено записей {r['added']}" if r["added"]
              else "Все записи из архива уже есть в журнале")
        return _to("/settings/journal-archive")
    r = aa.restore(ctx.db, docs, ctx.branch.id, dry=True)
    ctx.request.session["jarch_check"] = {"folder": folder.strip(), "months": r["months"], "in_archive": r["in_archive"],
                                          "added": r["added"], "errors": errors[:10]}
    return _to("/settings/journal-archive#restore")


# ---------- Архив клиентов ----------
@router.get("/archive")
def archive(ctx: Ctx = Depends(get_ctx)):
    ctx.need("data.archive")
    from ..services import backup
    s = ca.status(ctx.db, ctx.branch.id)
    last = None
    if s.get("last_at"):
        try:
            last = datetime.fromisoformat(s["last_at"]).astimezone()
        except ValueError:
            pass
    return ctx.render("settings/client_archive.html", title="Архив клиентов", s=s, last=last, backups=backup.listing()[:5],
                      is_admin=ctx.user.role.code == ADMIN_ROLE, check=ctx.request.session.pop("arch_check", None))


@router.post("/archive/run")
def archive_run(ctx: Ctx = Depends(get_ctx)):
    _admin(ctx)
    r = ca.export_all(ctx.db, ctx.branch.id)
    flash(ctx.request, f"Архив обновлён: клиентов {r['clients']}, изменилось {r['changed']}")
    return _to("/settings/archive")


@router.get("/archive/zip")
def archive_zip(ctx: Ctx = Depends(get_ctx)):
    _admin(ctx)
    p = ca.make_zip(ctx.db, ctx.branch.id)
    return FileResponse(p, filename=f"архив-клиентов-{datetime.now():%Y-%m-%d}.zip", media_type="application/zip")


@router.post("/archive/restore")
def archive_restore(ctx: Ctx = Depends(get_ctx), folder: str = Form(""), go: str = Form("")):
    """Проверить (сколько добавится) или восстановить из папки архива. Существующее не трогаем."""
    _admin(ctx)
    base = Path(folder.strip()) if folder.strip() else ca.root(ctx.db, ctx.branch.id)
    docs, errors = ca.read_docs(base)
    if not docs:
        flash(ctx.request, "; ".join(errors) or "В папке нет файлов «данные.json»", "error")
        return _to("/settings/archive")
    if go:
        from ..services import backup
        backup.make("before-restore")   # на всякий случай — копия базы до восстановления
        r = ca.restore(ctx.db, docs, ctx.branch.id, ctx.user.id)
        flash(ctx.request, f"Восстановлено: клиентов {r['stats']['clients']}, машин {r['stats']['vehicles']}, "
                           f"нарядов {r['stats']['work_orders']}" + (f", фото {r['photos']}" if r["photos"] else "")
                           + (f", пропущено {r['skipped']}" if r["skipped"] else ""))
        return _to("/settings/archive")
    r = ca.restore(ctx.db, docs, ctx.branch.id, ctx.user.id, dry=True)
    ctx.db.rollback()
    ctx.request.session["arch_check"] = {"folder": folder.strip(), "docs": r["docs"], "errors": errors[:10],
                                         "clients": r["stats"]["clients"], "vehicles": r["stats"]["vehicles"],
                                         "orders": r["stats"]["work_orders"], "works": r["stats"]["wo_works"],
                                         "payments": r["stats"]["payments"], "skipped": r["skipped"],
                                         "photos": r["photos"]}
    return _to("/settings/archive#restore")
