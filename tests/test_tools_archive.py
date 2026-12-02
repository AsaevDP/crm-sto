"""02.12.2026 (брат, архивы — шаг 4): архив раздела «Инструмент» — листы «У кого» и «История» человеческим языком,
восстановление: у каждого инструмента тот же владелец, место и вся история передач."""
from decimal import Decimal

from openpyxl import load_workbook
from sqlalchemy import delete, select

from app.db import SessionLocal, current_branch_id
from app.models import Branch, User
from app.models.tools import Tool, ToolCabinet, ToolMove, ToolRequest, ToolShelf
from app.services import data_archive as da

from .conftest import login


def _as(c, who):
    c.post("/logout")
    login(c, who, who + "123")


def test_tools_archive_restore(client):
    _as(client, "admin")
    with SessionLocal() as db:
        b = db.scalars(select(Branch)).first()
        current_branch_id.set(b.id)
        mech = db.scalars(select(User).where(User.login == "andrey")).first()
        keeper = db.scalars(select(User).where(User.login == "admin")).first()
        cab = ToolCabinet(branch_id=b.id, name="Шкаф АРХ")
        db.add(cab)
        db.flush()
        sh = ToolShelf(branch_id=b.id, cabinet_id=cab.id, name="Полка 7")
        db.add(sh)
        db.flush()
        t1 = Tool(branch_id=b.id, inv_no="И-АРХ1", name="Ключ динамометрический", category="to", shelf_id=sh.id,
                  cost=Decimal("2500"))
        t2 = Tool(branch_id=b.id, inv_no="И-АРХ2", name="Съёмник шаровых", category="pullers", holder_id=mech.id)
        db.add_all([t1, t2])
        db.flush()
        db.add_all([
            ToolMove(branch_id=b.id, tool_id=t2.id, kind="issue", from_user=None, to_user=mech.id, comment="под работу"),
            ToolMove(branch_id=b.id, tool_id=t1.id, kind="issue", from_user=None, to_user=mech.id),
            ToolMove(branch_id=b.id, tool_id=t1.id, kind="return", from_user=mech.id, to_user=None, comment="чистый"),
            ToolRequest(branch_id=b.id, tool_id=t2.id, user_id=mech.id, kind="return", status="new"),
        ])
        db.commit()
        ids = {t1.id: (None, sh.id), t2.id: (mech.id, None)}
        moves_before = {str(m.id) for m in db.scalars(select(ToolMove).where(ToolMove.tool_id.in_(list(ids))))}
        cab_id, sh_id = cab.id, sh.id

    client.post("/settings/data-archive/tools/run")
    with SessionLocal() as db:
        base = da.folder(db, b.id, "tools")
    wb = load_workbook(base / "Инструмент.xlsx", read_only=True)
    assert wb.sheetnames[:2] == ["У кого", "История"]
    now = list(wb["У кого"].iter_rows(values_only=True))
    hist = list(wb["История"].iter_rows(values_only=True))
    wb.close()
    r2 = next(r for r in now if r and r[0] == "И-АРХ2")
    assert r2[4] == "на руках" and r2[5] == mech.full_name
    r1 = next(r for r in now if r and r[0] == "И-АРХ1")
    assert r1[5] == "Шкаф АРХ · Полка 7"
    mine = [r for r in hist if r and len(r) > 3 and str(r[1]).startswith("И-АРХ1")]
    assert any(f"выдан: склад → {mech.full_name}" in str(r[3]) for r in mine)
    assert any(f"сдан: {mech.full_name} → склад" in str(r[3]) for r in mine)

    # Стёрли весь инструмент этого шкафа
    with SessionLocal() as db:
        db.execute(delete(ToolRequest).where(ToolRequest.tool_id.in_(list(ids))))
        db.execute(delete(ToolMove).where(ToolMove.tool_id.in_(list(ids))))
        db.execute(delete(Tool).where(Tool.id.in_(list(ids))))
        db.execute(delete(ToolShelf).where(ToolShelf.id == sh_id))
        db.execute(delete(ToolCabinet).where(ToolCabinet.id == cab_id))
        db.commit()
    r = client.post("/settings/data-archive/tools/restore", data={})
    assert "Добавится" in r.text
    client.post("/settings/data-archive/tools/restore", data={"go": "1"})
    with SessionLocal() as db:
        for tid, (holder, shelf) in ids.items():
            t = db.get(Tool, tid)
            assert t is not None and t.holder_id == holder and t.shelf_id == shelf
        assert {str(m.id) for m in db.scalars(select(ToolMove).where(ToolMove.tool_id.in_(list(ids))))} == moves_before
        assert db.scalar(select(ToolRequest).where(ToolRequest.tool_id.in_(list(ids))))
