"""Откат обновления (09.12.2026): вернуть базу из последней копии «перед обновлением».
Запуск (CRM остановлена): python -m app.rollback  — его вызывает «Пуск → CRM СТО → Откатить обновление»."""
import sys

from .services import dbversion

if __name__ == "__main__":
    src = dbversion.restore_last()
    if not src:
        print("Копии «перед обновлением» нет — откатывать нечего.")
        sys.exit(1)
    print(f"База возвращена из копии: {src.name}")
