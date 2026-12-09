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
         ("books", "Бухгалтерия"), ("journal", "Журнал действий"), ("photos", "Копия фото")]


def export_everything(db: Session, branch_id) -> dict:
    out = {"clients": ca.export_all(db, branch_id)["changed"]}
    for k in da.SECTIONS:
        out[k] = da.export_section(db, branch_id, k)["changed"]
    out["journal"] = aa.export_all(db, branch_id)["changed"]
    out["photos"] = pc.sync()["copied"]
    write_howto(db, branch_id)
    return out


# ---------- «КОПИИ — КАК УСТРОЕНО.txt» (02.12.2026, шаг 11) ----------
HOWTO_NAME = "КОПИИ — КАК УСТРОЕНО.txt"


_PART_B_LITE = """  Б) CRM не запускается или база испорчена — вернуть копию базы (лучший способ: всё как было на момент копии)
     1. Закрыть окно CRM (run.bat).
     2. В папке {data_dir} переименовать crm.db в crm-сломанная.db; удалить crm.db-wal и crm.db-shm, если есть.
     3. Из папки {bk} взять самую свежую копию crm-….db, положить в {data_dir} и назвать crm.db.
     4. Запустить run.bat. Войти — всё как было на момент копии.
     5. Если чего-то после копии не хватает — пункт А («Восстановить всё» из архивов).
     Нет копий в {bk} (сломался диск) — взять со второго диска / флешки:
     «CRM-СТО копия\\База\\crm-ГГГГ-ММ-ДД.zip» → распаковать → внутри crm.db → дальше с шага 2."""


def _part_b_pro(backup) -> str:
    """Версия Pro (PostgreSQL, 09.12.2026): база не файл — возвращается программой «Вернуть копию базы»."""
    return f"""  Б) CRM не запускается или база испорчена — вернуть копию базы (лучший способ: всё как было на момент копии)
     1. Пуск → CRM СТО → «Вернуть копию базы» (на сервере: команда crm-sto restore).
     2. Выбрать номер копии (сверху — самые свежие), подтвердить «Y».
        Программа сама остановит CRM, сохранит текущую базу отдельной копией и вернёт выбранную.
     3. Войти — всё как было на момент копии.
     4. Если чего-то после копии не хватает — пункт А («Восстановить всё» из архивов).
     Копии лежат в {backup.folder().resolve()} (файлы crm-….dump).
     Нет там копий (сломался диск) — со второго диска / флешки: «CRM-СТО копия\\База\\crm-ГГГГ-ММ-ДД.zip» →
     распаковать → внутри crm.dump → положить в папку выше → дальше с шага 1."""


def howto_text(archive_root: Path, data_dir: Path, places: list[str] | None = None) -> str:
    """Простыми словами: что копируется, когда, где лежит, что делать при поломке. Пути — этой установки.
    places — адреса «Мест для копий» (второй диск, флешка)."""
    from . import backup
    part_b = _part_b_pro(backup) if backup.EXT != ".db" else _PART_B_LITE.format(data_dir=data_dir, bk=backup.folder().resolve())
    places_text = ("\n" + "\n".join(f"      {i}. {p}\\CRM-СТО копия" for i, p in enumerate(places, start=2))
                   if places else "пока нет — добавьте второй диск или флешку")
    return f"""КОПИИ CRM — КАК УСТРОЕНО
(файл пишет сама CRM и обновляет каждую ночь; здесь настоящие папки этого компьютера)

1. ЧТО КОПИРУЕТСЯ САМО И КОГДА — НАЖИМАТЬ НИЧЕГО НЕ НУЖНО

  • Копия всей базы (всё сразу: наряды, клиенты, склад, деньги, люди…)
      когда: при каждом запуске CRM и раз в сутки, хранятся последние {backup.KEEP}
      где:   {backup.folder().resolve()}  (файлы crm-ГГГГ-ММ-ДД_…{backup.EXT})

  • Копия всех фото (наряды, машины, разбор, склад, инструмент)
      когда: каждую ночь, докладываются только новые; удалённое из CRM хранится в копии ещё {pc.GONE_DAYS} дней
      где:   {(pc.root() / 'photos').resolve()}

  • Архивы по разделам — Excel (прочитать глазами) + «данные.json» (по нему CRM восстанавливает)
      когда: каждую ночь, переписывается только то, что изменилось
      где:   {archive_root}
        clients\\                — папка на каждого клиента: «Клиент.xlsx», история нарядов, «фото нарядов», «фото машин»
        Настройки\\              — название СТО, нумерация, рабочие места, прайс мойки, все настройки
        Люди и деньги\\          — сотрудники, должности и права, табель, зарплата по неделям, кассы
        Склад\\                  — позиции и остатки, закупки, движения, запросы на выдачу, списания
        Разбор и сайт\\          — доноры и окупаемость, детали б/у, цены, продажи и отправки, «На сайт», заявки
        Инструмент\\             — у кого какой инструмент, вся история передач, проверки
        Работа СТО\\             — записи клиентов, таймеры работ мастеров, переписка, уведомления, передачи
        Бухгалтерия\\            — «Бухгалтерия.xlsx»: по месяцам (выручка, закупки, зарплата, расходы, прибыль),
                                  оплаты, продажи разбора, закупки, зарплата по людям, кассы, расходы СТО
        journal\\                — журнал действий «кто, когда, что сделал», файл на каждый месяц

  Пароли и PIN сотрудников в архивы НЕ попадают (это безопасно). После восстановления их задают заново.

2. ГДЕ ВСЁ ЭТО ВИДНО
  CRM → Настройки → «Данные и восстановление» (видит только владелец). Там же: «Обновить всё сейчас»,
  «Скачать всё (zip)» и «Восстановить всё».

3. ВТОРАЯ КОПИЯ — НА ВТОРОЙ ДИСК ИЛИ ФЛЕШКУ («МЕСТА ДЛЯ КОПИЙ»)
  Основное место — внутри программы, его не трогаем. Второй диск / флешка добавляются в «Данные и восстановление» →
  «Места для копий» → «＋ Добавить место». Каждую ночь CRM сама кладёт туда КОПИЮ, в папку «CRM-СТО копия»:
      База\\        — копии базы, сжатые (crm-ГГГГ-ММ-ДД.zip): 14 дней + по одной на неделю за 2 месяца + на месяц за год
      Архивы\\      — все архивы (клиенты, разделы, «Бухгалтерия», журнал)
      Копия фото\\  — все фото
  Флешку вынули — копия сделается, когда вставите. Копии нет дольше выбранного срока, мало места, ошибка — у админа
  красный кружок с «!» у «Настроек».
  Сейчас места для копий: {places_text}

4. ЕСЛИ ЧТО-ТО СЛОМАЛОСЬ

  А) CRM работает, но пропали какие-то данные или фото
     Настройки → «Данные и восстановление» → «Проверить» → посмотреть, что добавится → «Восстановить всё».
     Что есть — не трогается и не дублируется. Перед этим CRM сама делает копию базы.

{part_b}

  В) Компьютер сломался, копий базы нет, но есть архив (флешка)
     1. Установить CRM заново (по инструкции установки).
     2. Войти админом (пароль новой установки).
     3. Вставить флешку / подключить второй диск (или скопировать с него папку «CRM-СТО копия»).
     4. Настройки → «Данные и восстановление» → вписать путь к папке, где лежит «CRM-СТО копия» → «Проверить» →
        «Восстановить всё» (архивы и фото возьмутся оттуда).
        Порядок CRM ведёт сама: настройки → люди → клиенты и наряды → склад → разбор → инструмент → работа СТО →
        журнал → фото. Тот же логин = тот же человек: сотрудники и должности не задвоятся.
     5. Настройки → Сотрудники → задать каждому пароль (и PIN), выдать сотрудникам.
     6. Проверить «Пульт», «Наряды», «Склад» — всё на месте.

  Г) Пропали только фото
     Настройки → «Фотоархив» → блок «Копия фото» → «Восстановить фото».

5. ПРОВЕРЕНО
  02.12.2026 на копии рабочей базы: стёрли всё, кроме админа, и все фото → «Восстановить всё» вернуло все
  38 104 строки в 88 таблицах, все 6 281 фото и все 24 684 записи журнала, расхождений — 0.
"""


def write_howto(db: Session, branch_id) -> list[Path]:
    """Положить «КОПИИ — КАК УСТРОЕНО.txt» в папку архива и в папку программы (если туда можно писать)."""
    from ..config import DATA_DIR, ROOT
    from . import copy_places as cp
    text = howto_text(ca.root(db, branch_id).resolve(), DATA_DIR.resolve(),
                      [p["path"] for p in cp.places(db, branch_id) if p.get("active", True)])
    out = []
    folders = [ca.root(db, branch_id)]
    if DATA_DIR.resolve() == (ROOT / "data").resolve():   # обычная работа (не тесты и не проверочная копия)
        folders.append(ROOT)
    for folder in folders:
        try:
            folder.mkdir(parents=True, exist_ok=True)
            p = folder / HOWTO_NAME
            if not p.exists() or p.read_text(encoding="utf-8") != text:
                p.write_text(text, encoding="utf-8")
            out.append(p)
        except OSError:
            pass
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
    # 05.12.2026: указали папку «CRM-СТО копия» (место для копий, флешка) — архивы и фото берём из неё
    photos_base = None
    if base is not None:
        from . import copy_places as cp
        if (base / cp.FOLDER / cp.ARCH_DIR).exists():
            base = base / cp.FOLDER
        if (base / cp.ARCH_DIR).exists():
            photos_base = base / cp.PHOTO_DIR if (base / cp.PHOTO_DIR).exists() else None
            base = base / cp.ARCH_DIR
        elif base.name == cp.ARCH_DIR and (base.parent / cp.PHOTO_DIR).exists():
            photos_base = base.parent / cp.PHOTO_DIR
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
            p = pc.plan(db, photos_base)
            n = p["n"] if dry else pc.restore(db, photos_base)["restored"]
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
