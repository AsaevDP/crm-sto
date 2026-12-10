"""Откат обновления (09.12.2026): вернуть базу из последней копии «перед обновлением».

Запуск — «Пуск → CRM СТО → Откатить обновление» (service/rollback.bat: права администратора, потом
`python -m app.rollback --service <CRM-STO-service.exe>`). Весь русский текст — здесь: в .bat-файле русские буквы
ломают командную строку Windows (так и случилось в первой версии).
Делает только это: останавливает службу «CRM СТО», сохраняет текущую базу отдельным файлом, возвращает базу из
копии «перед обновлением». Windows и другие программы не трогает."""
import subprocess
import sys
import time

from .services import dbversion


def main(argv: list[str]) -> int:
    svc = argv[argv.index("--service") + 1] if "--service" in argv else ""
    # 10.12.2026: на сервере (crm-sto rollback) CRM уже остановлена, прежнюю программу команда вернёт сама
    server = "--server" in argv
    src = dbversion.last_backup()
    print()
    print("  Откат обновления CRM СТО")
    print("  ------------------------")
    if not src:
        print("  Копии «перед обновлением» нет — откатывать нечего. Ничего не изменено.")
        return 1
    print(f"  Копия базы перед обновлением: {src.name}")
    print("  1) CRM будет остановлена")
    print("  2) база вернётся из этой копии (текущая база тоже сохранится отдельным файлом)")
    if server:
        print("  3) вернётся прежняя версия программы, и CRM запустится")
    else:
        print("  3) потом поставьте ПРЕЖНЮЮ версию программы (её CRM-STO-Setup-….exe) — она запустит CRM")
        print("  Другие программы и Windows не затрагиваются.")
    print()
    ans = input("  Продолжить? Y = да, N = нет: ").strip().lower()
    # клавиша Y на русской раскладке даёт «н» — тоже «да»; «нет» целиком — «нет»
    if ans not in ("y", "yes", "д", "да", "н"):
        print("  Отменено. Ничего не изменено.")
        return 1
    if svc:
        print("  Останавливаю CRM…")
        # чтобы CRM не запустилась сама снова (служба перезапускается при сбое, и после перезагрузки)
        from .config import SERVICE_ID   # 10.12.2026: у Pro служба «CRM-STO-Pro»
        subprocess.run(["sc", "config", SERVICE_ID, "start=", "demand"], capture_output=True)
        subprocess.run([svc, "stop"], capture_output=True)
    # 09.12.2026: ждём, пока CRM ДЕЙСТВИТЕЛЬНО закроется и отпустит файл базы (до 2 минут)
    for _ in range(120):
        if dbversion.is_free():   # 09.12.2026: и для PostgreSQL (версия Pro)
            break
        time.sleep(1)
    else:
        print("  CRM не остановилась за 2 минуты — откат не сделан, ничего не изменено.")
        print("  Перезагрузите компьютер и запустите «Откатить обновление» ещё раз.")
        return 1
    try:
        done = dbversion.restore_last()
    except RuntimeError as e:
        print(f"  {e}")
        return 1
    if not done:
        print("  Не получилось вернуть базу. Ничего не изменено.")
        return 1
    print(f"  Готово: база возвращена из копии {done.name}.")
    if not server:
        print("  Теперь запустите установщик ПРЕЖНЕЙ версии CRM (CRM-STO-Setup-….exe).")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
