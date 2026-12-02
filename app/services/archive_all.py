"""Все архивы вместе (02.12.2026, брат, архивы — шаг 10): экран «Настройки → Данные и восстановление».

Обновить всё: архив клиентов (с фото нарядов), разделы (настройки, люди и деньги, склад, разбор, инструмент, работа СТО),
журнал по месяцам, копия фото. Скачать всё — один zip папки архива (для флешки).
Восстановить всё — по порядку, чтобы связи вставали на место:
  настройки → люди и деньги → клиенты и наряды → склад → разбор → инструмент → работа СТО → журнал → фото,
затем второй проход по разделам: дозаполнить связи, которые в первый раз ждали ещё не восстановленный раздел.
Каждый шаг добавляет только то, чего нет (по номеру записи), повторно — без дублей; перед этим — копия базы.
"""
from datetime import datetime
from pathlib import Path

from sqlalchemy.orm import Session

from . import audit_archive as aa
from . import client_archive as ca
from . import data_archive as da
from . import photo_copy as pc

STEPS = [("settings", "Настройки и справочники"), ("people", "Люди и деньги"), ("clients", "Клиенты и наряды"),
         ("stock", "Склад"), ("razbor", "Разбор и сайт"), ("tools", "Инструмент"), ("work", "Работа СТО"),
         ("journal", "Журнал действий"), ("photos", "Копия фото")]


def export_everything(db: Session, branch_id) -> dict:
    out = {"clients": ca.export_all(db, branch_id)["changed"]}
    for k in da.SECTIONS:
        out[k] = da.export_section(db, branch_id, k)["changed"]
    out["journal"] = aa.export_all(db, branch_id)["changed"]
    out["photos"] = pc.sync()["copied"]
    return out


def status(db: Session, branch_id) -> list[dict]:
    """Строка на каждый архив: что это, когда обновлён, сколько записей, место, куда смотреть подробно."""
    secs = {s["key"]: s for s in da.status(db, branch_id)}
    cl = ca.status(db, branch_id)
    jr = aa.status(db, branch_id)
    ph = pc.status(db)
    rows = []
    for key, title in STEPS:
        if key in secs:
            s = secs[key]
            rows.append({"key": key, "title": title, "last": s["last"], "n": s["rows"], "unit": "записей",
                         "size": s["size"], "href": f"/settings/data-archive#{key}"})
        elif key == "clients":
            last = None
            if cl.get("last_at"):
                try:
                    last = datetime.fromisoformat(cl["last_at"]).astimezone().replace(tzinfo=None)
                except ValueError:
                    pass
            rows.append({"key": key, "title": title, "last": last, "n": cl.get("n_folders", 0), "unit": "клиентов",
                         "size": cl.get("size", 0), "href": "/settings/archive", "note": "размер — вся папка архива"})
        elif key == "journal":
            rows.append({"key": key, "title": title, "last": jr["last"].replace(tzinfo=None) if jr["last"] else None,
                         "n": jr["rows"], "unit": "записей", "size": jr["size"], "href": "/settings/journal-archive"})
        elif key == "photos":
            rows.append({"key": key, "title": title, "last": ph["last"], "n": ph["n"], "unit": "фото", "size": ph["size"],
                         "href": "/settings/photos#copy", "warn": ph["missing"]})
    return rows


def restore_everything(db: Session, branch_id, user_id, base: Path | None = None, dry: bool = False) -> list[dict]:
    """Восстановить всё по порядку. base — общая папка архива (с флешки); пусто — папка архива этой CRM.
    Возвращает строки «шаг · что добавлено». dry — только посчитать (у последующих шагов — примерно: они
    рассчитывают на то, что вернут предыдущие)."""
    root = base or ca.root(db, branch_id)
    out = []

    def section(key, title):
        doc, err, folder = da.read_doc(root, key)
        if doc is None:
            out.append({"title": title, "text": f"нет архива ({err})", "bad": True})
            return None
        r = da.restore(db, doc, branch_id, user_id, dry=dry, base=folder)
        bits = [f"добавится {r['total']}" if dry else f"добавлено {r['total']}"]
        if r.get("matched"):
            bits.append(f"привязано к существующим {sum(r['matched'].values())}")
        if r["relinked"]:
            bits.append(f"связей {r['relinked']}")
        if r["photos"]:
            bits.append(f"фото {r['photos']}")
        if r["skipped"]:
            bits.append(f"не подошло {sum(r['skipped'].values())}")
        out.append({"title": title, "text": ", ".join(bits), "n": r["total"]})
        return doc, folder

    docs = {}
    cdocs_all = []
    for key, title in STEPS:
        if key in da.SECTIONS:
            got = section(key, title)
            if got:
                docs[key] = got
        elif key == "clients":
            cdocs, errors = ca.read_docs(root / "clients" if (root / "clients").exists() else root)
            if not cdocs:
                out.append({"title": title, "text": "нет архива клиентов", "bad": True})
                continue
            r = ca.restore(db, cdocs, branch_id, user_id, dry=dry)
            cdocs_all = cdocs
            st = r["stats"]
            out.append({"title": title, "n": sum(st.values()),
                        "text": (f"клиентов {st['clients']}, машин {st['vehicles']}, нарядов {st['work_orders']}, "
                                 f"оплат {st['payments']}, фото {r['photos']}")
                        + (f", не подошло {r['skipped']}" if r["skipped"] else "")})
        elif key == "journal":
            jdocs, _ = aa.read_docs(root / "journal" if (root / "journal").exists() else root)
            if not jdocs:
                out.append({"title": title, "text": "нет архива журнала", "bad": True})
                continue
            r = aa.restore(db, jdocs, branch_id, dry=dry)
            out.append({"title": title, "text": f"записей {r['added']} (месяцев {r['months']})", "n": r["added"]})
        elif key == "photos":
            p = pc.plan(db)
            n = p["n"] if dry else pc.restore(db)["restored"]
            out.append({"title": title, "text": f"фото {n}", "n": n})
    # Второй проход: связи, которые ждали разделы, восстановленные позже (деталь → донор, инструмент → наряд …)
    if not dry:
        again = 0
        for key, (doc, folder) in docs.items():
            again += da.restore(db, doc, branch_id, user_id, base=folder)["relinked"]
        if cdocs_all:   # наряды и их запчасти — ссылки на справочник склада, восстановленный после клиентов
            again += ca.restore(db, cdocs_all, branch_id, user_id)["relinked"]
        if again:
            out.append({"title": "Второй проход", "text": f"дозаполнено связей {again}", "n": again})
    return out
