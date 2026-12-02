"""02.12.2026 (брат, архивы — шаг 7): архив «Настройки и справочники» — СТО (название, код), нумерация, все
настройки, рабочие места, прайс мойки. Восстановление на «другой установке»: данные СТО переносятся, счётчик —
большее из двух, настройки, изменённые здесь, не трогаются, самозаведённые места не двоятся."""
import copy
import json
import uuid

from openpyxl import load_workbook
from sqlalchemy import delete, select

from app.db import SessionLocal, current_branch_id
from app.models import Branch, Lift
from app.models.org import OrderCounter, Setting
from app.services import data_archive as da
from app.services import settings as st

from .conftest import login


def _as(c, who):
    c.post("/logout")
    login(c, who, who + "123")


def test_settings_archive_restore(client):
    _as(client, "admin")
    with SessionLocal() as db:
        b = db.scalars(select(Branch)).first()
        current_branch_id.set(b.id)
        orig = (b.name, b.city, b.code)
        st.put(db, b.id, "keys", {"count": 77, "last": 3})
        st.put(db, b.id, "archive_ids", {"map": {"users": {"x": "y"}}})   # своё для установки — не в архив
        db.add(Lift(branch_id=b.id, number=77, kind="lift", name="Развал АРХ"))
        cnt = db.scalar(select(OrderCounter).where(OrderCounter.branch_id == b.id))
        if cnt is None:
            cnt = OrderCounter(branch_id=b.id, year=2026, last=0)
            db.add(cnt)
        cnt.last = max(cnt.last, 120)
        db.commit()
        arch_last = cnt.last

    client.post("/settings/data-archive/settings/run")
    with SessionLocal() as db:
        base = da.folder(db, b.id, "settings")
    doc = json.loads((base / da.JSON_NAME).read_text(encoding="utf-8"))
    assert not any(r["key"] == "archive_ids" for r in doc["tables"]["settings"])
    wb = load_workbook(base / "Настройки.xlsx", read_only=True)
    assert wb.sheetnames[:3] == ["Настройки", "Рабочие места", "Прайс мойки"]
    rows = list(wb["Настройки"].iter_rows(values_only=True))
    wb.close()
    assert ("Ячейки ключей", "count", 77) in rows and ("СТО", "Название", orig[0]) in rows

    # «Другая установка»: в архиве СТО и настройки под другими номерами
    other = copy.deepcopy(doc)
    other["tables"]["branches"][0].update(id=str(uuid.uuid4()), name="СТО Архивная", code="АРХ")
    for s in other["tables"]["settings"]:
        s["id"] = str(uuid.uuid4())
        if s["key"] == "keys":
            s["value"] = {"count": 88, "last": 5}
    for c in other["tables"]["order_counters"]:
        c["id"] = str(uuid.uuid4())
    with SessionLocal() as db:
        # здесь «ячейки ключей» уже меняли (last 999 ≠ заводского) — это останется; count заводской — возьмём из архива
        db.execute(delete(Setting).where(Setting.branch_id == b.id, Setting.key == "keys"))
        db.add(Setting(branch_id=b.id, key="keys", value={"count": st.DEFAULTS["keys"]["count"], "last": 999}))
        c = db.scalar(select(OrderCounter).where(OrderCounter.branch_id == b.id))
        c.last = 5                                          # «новая установка» только начала нумерацию
        # место «Подъёмник 77» CRM завела сама заново — двойника не будет
        old_lift = db.scalar(select(Lift).where(Lift.name == "Развал АРХ"))
        arch_lift = old_lift.id
        db.delete(old_lift)
        db.add(Lift(branch_id=b.id, number=77, kind="lift", name=""))
        db.commit()
        r = da.restore(db, other, b.id, None)
        db.expire_all()
        bb = db.get(Branch, b.id)
        assert (bb.name, bb.code) == ("СТО Архивная", "АРХ")             # данные СТО перенесены
        assert db.scalar(select(OrderCounter.last).where(OrderCounter.branch_id == b.id)) == arch_last  # большее
        k = st.get(db, b.id, "keys")
        assert k["count"] == 88 and k["last"] == 999                      # заводское — из архива, своё — осталось
        l77 = db.scalars(select(Lift).where(Lift.kind == "lift", Lift.number == 77)).all()
        assert [x.id for x in l77] == [arch_lift] and l77[0].name == "Развал АРХ"
        assert r["dupes"] >= 1
        # вернуть как было — для остальных тестов
        bb.name, bb.city, bb.code = orig
        db.execute(delete(Lift).where(Lift.kind == "lift", Lift.number == 77))
        db.execute(delete(Setting).where(Setting.branch_id == b.id, Setting.key.in_(["keys", "archive_ids"])))
        db.commit()
