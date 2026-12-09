"""Переезд Lite → Pro (09.12.2026): все данные из базы SQLite (crm.db) — в пустую базу PostgreSQL.

Запуск (CRM Lite остановлена, CRM Pro ещё не запускалась на этой базе или база пустая):
    python -m app.to_pro --from <путь к crm.db> --to postgresql+psycopg://user:pass@host:port/db [--yes]

Что делает:
1. Проверяет: исходная база от ЭТОЙ версии CRM (иначе — сначала обновить Lite и запустить её один раз);
   в PostgreSQL ещё нет данных CRM (чужое не перетираем).
2. Создаёт таблицы в PostgreSQL по программе (как при первом запуске).
3. Переносит каждую таблицу пачками, со всеми полями как есть (id, даты, суммы, связи).
4. Сверяет: число строк в каждой таблице и суммы денег (оплаты, закупки, зарплата, касса, расходы) — должны совпасть.
5. Отчёт «Переезд на Pro — ГГГГ-ММ-ДД.txt» рядом с базой SQLite.
Исходная база не меняется (открывается только для чтения). Фото и архивы — файлы, их переносит установщик (папка данных).
"""
import argparse
import sqlite3
import sys
from datetime import datetime
from decimal import Decimal
from pathlib import Path

from sqlalchemy import create_engine, func, inspect, select, text

BATCH = 2000
# Суммы, которые сверяем после переезда (таблица, колонка)
MONEY = [("payments", "amount"), ("purchase_lines", "price"), ("payroll_accruals", "amount"),
         ("cash_handovers", "fact_cash"), ("expenses", "amount"), ("used_sales", "price")]


def _src_version(path: Path) -> str:
    con = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
    try:
        row = con.execute("SELECT value FROM crm_meta WHERE key = 'version'").fetchone()
        return row[0] if row else ""
    except sqlite3.Error:
        return ""
    finally:
        con.close()


def _sum(conn, table: str, col: str):
    try:
        return conn.execute(text(f'SELECT COALESCE(SUM("{col}"), 0) FROM "{table}"')).scalar()
    except Exception:  # noqa: BLE001 — колонки нет в этой версии
        conn.rollback() if hasattr(conn, "rollback") else None
        return None


def migrate(src_path: Path, dst_url: str, say=print, check_version: bool = True) -> dict:
    from .db import Base
    from . import models  # noqa: F401 — все таблицы в Base.metadata
    from .version import VERSION

    src_path = Path(src_path)
    if not src_path.exists():
        raise RuntimeError(f"Нет файла базы: {src_path}")
    ver = _src_version(src_path)
    if check_version and ver != VERSION:
        raise RuntimeError(f"База Lite от версии {ver or 'без номера'}, а переносчик — от {VERSION}. "
                           f"Сначала обновите CRM Lite до {VERSION} и запустите её один раз.")
    src = create_engine(f"sqlite:///{src_path.as_posix()}?mode=ro", connect_args={"uri": True})
    dst = create_engine(dst_url)

    with dst.connect() as c:
        if inspect(c).has_table("branches") and c.execute(text("SELECT count(*) FROM branches")).scalar():
            raise RuntimeError("В базе PostgreSQL уже есть данные CRM — переносить можно только в пустую базу.")
    Base.metadata.create_all(dst)
    src_cols = {t: {c["name"] for c in inspect(src).get_columns(t)} for t in inspect(src).get_table_names()}

    report = {"version": ver, "tables": [], "money": [], "ok": True}
    with src.connect() as s, dst.begin() as d:
        # связи проверяет PostgreSQL в конце переноса, а не на каждой строке (таблицы ссылаются друг на друга по кругу)
        d.execute(text("SET session_replication_role = replica"))
        for table in Base.metadata.sorted_tables:
            if table.name not in src_cols:
                report["tables"].append((table.name, 0, 0))
                continue
            cols = [c for c in table.columns if c.name in src_cols[table.name]]
            n = 0
            res = s.execute(select(*cols))
            while True:
                rows = res.fetchmany(BATCH)
                if not rows:
                    break
                d.execute(table.insert(), [dict(r._mapping) for r in rows])
                n += len(rows)
            say(f"  {table.name}: {n}")
            report["tables"].append((table.name, n, None))
        # номер версии — в новую базу тоже
        d.execute(text("CREATE TABLE IF NOT EXISTS crm_meta (key TEXT PRIMARY KEY, value TEXT)"))
        d.execute(text("INSERT INTO crm_meta (key, value) VALUES ('version', :v) "
                       "ON CONFLICT (key) DO UPDATE SET value = excluded.value"), {"v": ver or VERSION})
        d.execute(text("SET session_replication_role = origin"))

    # сверка
    with src.connect() as s, dst.connect() as d:
        checked = []
        for name, n, _ in report["tables"]:
            got = d.execute(text(f'SELECT count(*) FROM "{name}"')).scalar()
            checked.append((name, n, got))
            if got != n:
                report["ok"] = False
        report["tables"] = checked
        for t, col in MONEY:
            if t in src_cols and col in src_cols[t]:
                # SQLite складывает суммы дробями (40.019999…) — сравниваем до копейки
                a = Decimal(str(_sum(s, t, col) or 0)).quantize(Decimal("0.01"))
                b = Decimal(str(_sum(d, t, col) or 0)).quantize(Decimal("0.01"))
                report["money"].append((t, col, a, b))
                if a != b:
                    report["ok"] = False
        # связи: каждая ссылка ведёт на существующую строку (проверка, которую мы отложили)
        bad = []
        for table in Base.metadata.sorted_tables:
            for fk in table.foreign_keys:
                q = (f'SELECT count(*) FROM "{table.name}" a WHERE a."{fk.parent.name}" IS NOT NULL AND NOT EXISTS '
                     f'(SELECT 1 FROM "{fk.column.table.name}" b WHERE b."{fk.column.name}" = a."{fk.parent.name}")')
                k = d.execute(text(q)).scalar()
                if k:
                    bad.append((table.name, fk.parent.name, k))
        report["broken_links"] = bad
    src.dispose()
    dst.dispose()
    return report


def report_text(rep: dict, src: Path, dst_url: str) -> str:
    safe = dst_url.split("@")[-1]
    lines = [f"Переезд CRM Lite → Pro, {datetime.now():%d.%m.%Y %H:%M}",
             f"Откуда: {src}", f"Куда: PostgreSQL {safe}", f"Версия CRM: {rep['version']}", "",
             "ИТОГ: " + ("ВСЁ СОВПАЛО" if rep["ok"] else "ЕСТЬ РАСХОЖДЕНИЯ — CRM Pro не запускать, сообщите разработчику"),
             "", "Таблицы (было → стало):"]
    for name, a, b in rep["tables"]:
        if a or b:
            lines.append(f"  {'✓' if a == b else '✗'} {name}: {a} → {b}")
    lines += ["", "Суммы денег (было → стало):"]
    for t, col, a, b in rep["money"]:
        lines.append(f"  {'✓' if a == b else '✗'} {t}.{col}: {a} → {b}")
    if rep.get("broken_links"):
        lines += ["", "Ссылки на несуществующие строки (были и в старой базе, перенесены как есть):"]
        lines += [f"  {t}.{c}: {k}" for t, c, k in rep["broken_links"]]
    return "\n".join(lines) + "\n"


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description="Переезд CRM Lite (SQLite) → Pro (PostgreSQL)")
    ap.add_argument("--from", dest="src", required=True)
    ap.add_argument("--to", dest="dst", required=True)
    ap.add_argument("--yes", action="store_true")
    a = ap.parse_args(argv)
    src = Path(a.src)
    print("\n  Переезд CRM Lite → Pro\n  ----------------------")
    print(f"  Откуда: {src}\n  Куда:   {a.dst.split('@')[-1]}")
    if not a.yes and input("  Продолжить? Y = да: ").strip().lower() not in ("y", "yes", "д", "да", "н"):
        print("  Отменено.")
        return 1
    try:
        rep = migrate(src, a.dst)
    except RuntimeError as e:
        print(f"  {e}")
        return 1
    txt = report_text(rep, src, a.dst)
    out = src.with_name(f"Переезд на Pro — {datetime.now():%Y-%m-%d_%H-%M}.txt")
    out.write_text(txt, encoding="utf-8")
    print(txt)
    print(f"  Отчёт: {out}")
    return 0 if rep["ok"] else 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
