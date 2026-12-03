"""Демо (Render, DEMO=1) заполняется полностью (03.12.2026). Раньше наполнение молча падало на наряде «в работе»
без работ: демо проводило согласование по старому порядку (до 23.11 работы появлялись из «Да» по проблеме).
Запуск в отдельном процессе — режим демо читается при старте программы."""
import os
import subprocess
import sys
from pathlib import Path

SCRIPT = r'''
import os, tempfile
d = tempfile.mkdtemp()
os.environ["DATABASE_URL"] = "sqlite:///" + d.replace("\\", "/") + "/demo.db"
os.environ["CRM_DATA_DIR"] = d
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from app.main import app
with TestClient(app):
    from app.db import SessionLocal
    from app.models import PayBonus, WorkOrder, WoWork
    with SessionLocal() as db:
        wos = db.scalars(select(WorkOrder)).all()
        empty_work = [w.number for w in wos if w.status == "work" and not db.scalar(
            select(func.count()).select_from(WoWork).where(WoWork.work_order_id == w.id))]
        print("ORDERS", len(wos), "BONUSES", db.scalar(select(func.count()).select_from(PayBonus)),
              "EMPTY_WORK", len(empty_work))
'''


def test_demo_fills_completely():
    root = Path(__file__).resolve().parent.parent
    env = {**os.environ, "DEMO": "1", "DEMO_PASSWORD": "demo-test-12345", "PYTHONIOENCODING": "utf-8"}
    r = subprocess.run([sys.executable, "-c", SCRIPT], cwd=root, env=env, capture_output=True, text=True,
                       encoding="utf-8", timeout=600)
    assert r.returncode == 0, r.stderr[-3000:]
    line = next(x for x in r.stdout.splitlines() if x.startswith("ORDERS"))
    parts = line.split()
    assert int(parts[1]) >= 15, line           # наряды на всех этапах
    assert int(parts[3]) >= 1, line            # пример доплат
    assert parts[5] == "0", line               # «в работе» без работ — нет
