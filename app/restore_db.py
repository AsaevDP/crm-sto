"""Вернуть копию базы (09.12.2026, версия Pro; работает и у Lite).

У Lite базу можно вернуть руками (переименовать файл crm.db). У Pro база — в PostgreSQL, руками так не сделать,
поэтому — эта программа: «Пуск → CRM СТО → Вернуть копию базы» (или на сервере `crm-sto restore`).
    python -m app.restore_db [--service <CRM-STO-service.exe>] [--file <копия>]
Показывает последние копии (ежедневные и «перед обновлением»), спрашивает номер и «да», останавливает CRM, сохраняет
текущую базу отдельной копией «перед возвратом» и возвращает выбранную. Потом CRM нужно запустить (служба / сервер).
"""
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

from .services import backup, dbversion, pgtools


def copies() -> list[Path]:
    ext = dbversion.EXT
    found = []
    for d in (backup.folder(), dbversion.folder()):
        if d.exists():
            found += [p for p in d.glob("crm-*" + ext) if not p.name.endswith(".part")]
    return sorted(found, key=lambda p: p.stat().st_mtime, reverse=True)


def restore(src: Path) -> Path:
    """Вернуть базу из копии. CRM должна быть остановлена. Возвращает путь копии текущей базы «перед возвратом»."""
    stamp = f"{datetime.now():%Y-%m-%d_%H-%M-%S}"
    keep = backup.folder() / f"crm-перед-возвратом-{stamp}{dbversion.EXT}"
    if dbversion.PG:
        if pgtools.other_connections():
            raise RuntimeError("CRM ещё работает (к базе подключены) — ничего не изменено")
        pgtools.dump(keep)
        pgtools.restore(src)
        return keep
    p = dbversion._path()
    if not p:
        raise RuntimeError("Не найден файл базы")
    if not dbversion.db_free(p):
        raise RuntimeError("CRM ещё работает (файл базы занят) — ничего не изменено")
    if p.exists():
        shutil.copyfile(p, keep)
    for extra in (p.with_name(p.name + "-wal"), p.with_name(p.name + "-shm")):
        if extra.exists():
            extra.unlink()
    shutil.copyfile(src, p)
    return keep


def main(argv: list[str]) -> int:
    svc = argv[argv.index("--service") + 1] if "--service" in argv else ""
    print("\n  Вернуть копию базы CRM СТО\n  --------------------------")
    if "--file" in argv:
        src = Path(argv[argv.index("--file") + 1])
    else:
        lst = copies()[:15]
        if not lst:
            print("  Копий базы нет. Ничего не изменено.")
            return 1
        for i, p in enumerate(lst, start=1):
            print(f"  {i:>2}. {datetime.fromtimestamp(p.stat().st_mtime):%d.%m.%Y %H:%M}   {p.name}")
        ans = input("\n  Номер копии (Enter — отмена): ").strip()
        if not ans.isdigit() or not 1 <= int(ans) <= len(lst):
            print("  Отменено. Ничего не изменено.")
            return 1
        src = lst[int(ans) - 1]
    if not src.exists():
        print(f"  Нет файла {src}. Ничего не изменено.")
        return 1
    print(f"\n  Вернуть базу из копии: {src.name}")
    print("  Всё, что внесли в CRM ПОСЛЕ этой копии, из базы пропадёт (текущая база сохранится отдельной копией).")
    if input("  Продолжить? Y = да, N = нет: ").strip().lower() not in ("y", "yes", "д", "да", "н"):
        print("  Отменено. Ничего не изменено.")
        return 1
    if svc:
        print("  Останавливаю CRM…")
        subprocess.run([svc, "stop"], capture_output=True)
    for _ in range(120):
        if dbversion.is_free():
            break
        time.sleep(1)
    else:
        print("  CRM не остановилась за 2 минуты — ничего не изменено. Перезагрузите компьютер и попробуйте снова.")
        return 1
    try:
        keep = restore(src)
    except RuntimeError as e:
        print(f"  {e}")
        return 1
    print(f"  Готово: база возвращена из {src.name}.")
    print(f"  Текущая база до возврата сохранена: {keep.name}")
    if svc:
        subprocess.run([svc, "start"], capture_output=True)
        print("  CRM запущена снова.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
