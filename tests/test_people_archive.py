"""02.12.2026 (брат, архивы — шаг 6): архив «Люди и деньги» — без паролей и PIN; листы «Сотрудники», «Зарплата по
неделям», «Кассы»; восстановление: итоги зарплаты те же; после переустановки «тот же логин = тот же человек»."""
import json
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from openpyxl import load_workbook
from sqlalchemy import delete, func, select

from app.db import SessionLocal, current_branch_id
from app.models import Branch, Role, User
from app.models.money import CashHandover
from app.models.payroll import PayrollAccrual, PayrollPayout
from app.security import hash_secret
from app.services import data_archive as da

from .conftest import login


NOW = datetime.now(timezone.utc) - timedelta(days=400)   # давняя смена — не мешает кассам других тестов


def _as(c, who):
    c.post("/logout")
    login(c, who, who + "123")


def _sums(db, uid):
    acc = db.scalar(select(func.sum(PayrollAccrual.amount)).where(PayrollAccrual.user_id == uid)) or 0
    pay = db.scalar(select(func.sum(PayrollPayout.amount)).where(PayrollPayout.user_id == uid)) or 0
    return Decimal(acc), Decimal(pay)


def _wipe(db, uid):
    db.execute(delete(PayrollAccrual).where(PayrollAccrual.user_id == uid))
    db.execute(delete(PayrollPayout).where(PayrollPayout.user_id == uid))
    db.execute(delete(CashHandover).where(CashHandover.reason == "касса АРХ"))
    db.execute(delete(User).where(User.id == uid))
    db.commit()


def test_people_archive_restore(client):
    _as(client, "admin")
    with SessionLocal() as db:
        b = db.scalars(select(Branch)).first()
        current_branch_id.set(b.id)
        role = db.scalars(select(Role).where(Role.code == "mechanic")).first()
        u = User(branch_id=b.id, full_name="Архипов Архип", login="arxman", role_id=role.id, phone="0630000001",
                 hired_on=date(2026, 10, 1), password_hash=hash_secret("arxman123"), pin_hash=hash_secret("1234"))
        db.add(u)
        db.flush()
        db.add_all([
            CashHandover(branch_id=b.id, desk="razbor", opening=Decimal("0"), in_cash=Decimal("100"),
                         fact_cash=Decimal("100"), reason="касса АРХ", status="accepted", accepted_by=u.id, opened_at=NOW, closed_at=NOW),
            PayrollAccrual(branch_id=b.id, user_id=u.id, amount=Decimal("1000"), on_date=date(2026, 11, 24), kind="percent"),
            PayrollAccrual(branch_id=b.id, user_id=u.id, amount=Decimal("-200"), on_date=date(2026, 11, 25), kind="deduction",
                           note="Опоздание"),
            PayrollPayout(branch_id=b.id, user_id=u.id, amount=Decimal("500"), period_from=date(2026, 11, 24),
                          period_to=date(2026, 11, 30), paid_on=date(2026, 12, 1)),
            CashHandover(branch_id=b.id, desk="sto", opening=Decimal("500"), in_cash=Decimal("3000"),
                         fact_cash=Decimal("3400"), reason="касса АРХ", status="accepted", opened_at=NOW, closed_at=NOW),
        ])
        db.commit()
        uid = u.id
        before = _sums(db, uid)

    client.post("/settings/data-archive/people/run")
    with SessionLocal() as db:
        base = da.folder(db, b.id, "people")
    doc = json.loads((base / da.JSON_NAME).read_text(encoding="utf-8"))
    me = next(r for r in doc["tables"]["users"] if r["login"] == "arxman")
    assert "password_hash" not in me and "pin_hash" not in me          # пароли и PIN не в архиве
    wb = load_workbook(base / "Люди и деньги.xlsx", read_only=True)
    assert wb.sheetnames[:3] == ["Сотрудники", "Зарплата по неделям", "Кассы"]
    week = next(r for r in wb["Зарплата по неделям"].iter_rows(values_only=True)
                if r and len(r) > 2 and r[1] == "Архипов Архип")
    cash = next(r for r in wb["Кассы"].iter_rows(values_only=True) if r and len(r) > 14 and r[14] == "касса АРХ" and r[0] == "Касса СТО")
    wb.close()
    assert week[0] == "23.11.2026 – 29.11.2026" and (week[2], week[3], week[4]) == (1000, 200, 800)
    assert cash[0] == "Касса СТО" and cash[9] == -100                  # недостача 100 ₴
    assert "Пароли и PIN в архив не попадают" in client.get("/settings/data-archive").text

    # 1) Пропали сотрудник и его зарплата — вернулись, без пароля войти нельзя
    with SessionLocal() as db:
        _wipe(db, uid)
    client.post("/settings/data-archive/people/restore", data={"go": "1"})
    with SessionLocal() as db:
        u = db.get(User, uid)
        assert u is not None and u.login == "arxman" and u.password_hash == ""
        assert _sums(db, uid) == before
        assert db.scalar(select(CashHandover).where(CashHandover.reason == "касса АРХ"))
    client.post("/logout")
    bad = client.post("/login", data={"login": "arxman", "password": "arxman123"}, follow_redirects=False)
    assert bad.status_code != 303                                       # прежний пароль не подходит — пароля нет
    _as(client, "admin")

    # 2) Как после переустановки: сотрудник с тем же логином уже заведён заново (другой номер)
    with SessionLocal() as db:
        _wipe(db, uid)
        role = db.scalars(select(Role).where(Role.code == "mechanic")).first()
        fresh = User(branch_id=b.id, full_name="Архипов А.", login="arxman", role_id=role.id, phone="")
        db.add(fresh)
        db.commit()
        new_id = fresh.id
    r = client.post("/settings/data-archive/people/restore", data={})
    assert "привяжем" in r.text
    client.post("/settings/data-archive/people/restore", data={"go": "1"})
    with SessionLocal() as db:
        assert db.get(User, uid) is None                                # двойника нет
        assert db.scalar(select(func.count()).select_from(User).where(User.login == "arxman")) == 1
        assert _sums(db, new_id) == before                              # зарплата привязалась к нему
        assert da.load_ids(db, b.id)["users"][str(uid)] == str(new_id)
        f = db.get(User, new_id)
        # пустые поля дозаполнены из архива, заполненное (имя) не тронуто, пароль не появился
        assert f.phone == "0630000001" and f.hired_on == date(2026, 10, 1) and f.full_name == "Архипов А."
        assert f.password_hash == ""
        # «Кто принял кассу» — тоже переведён на него
        h = db.scalar(select(CashHandover).where(CashHandover.reason == "касса АРХ", CashHandover.desk == "razbor"))
        assert h is not None and h.accepted_by == new_id
