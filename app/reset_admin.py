"""Сбросить пароль админа (09.12.2026, брат: «забыл пароль — что делать»).

Пароль CRM хранит только «отпечатком» — подсмотреть его нельзя никому. Забыли — задают НОВЫЙ здесь:
«Пуск → CRM СТО → Сбросить пароль админа» (service/reset-admin.bat: Windows спросит права администратора, т. е.
сделать это может только тот, кто знает пароль администратора Windows этого компьютера). Каждый сброс — в журнал CRM.
Запуск вручную (CRM можно не останавливать): python -m app.reset_admin"""
import getpass
import sys

from sqlalchemy import select

from . import audit
from .db import SessionLocal, current_branch_id
from .models import Role, User
from .routes.setup import password_error
from .security import hash_secret


def main() -> int:
    print()
    print("  Сбросить пароль админа CRM СТО")
    print("  ------------------------------")
    print("  Старый пароль не показывается (его нельзя подсмотреть) — вы зададите новый.")
    print()
    with SessionLocal() as db:
        admins = db.scalars(select(User).join(Role, Role.id == User.role_id).where(
            Role.code == "admin", User.active.is_(True)).order_by(User.created_at)).all()
        if not admins:
            print("  В CRM нет админа. Ничего не изменено.")
            return 1
        for i, a in enumerate(admins, 1):
            print(f"  {i}. {a.full_name} — логин «{a.login}»")
        user = admins[0]
        if len(admins) > 1:
            ans = input(f"  Чей пароль сбросить? Номер 1–{len(admins)}: ").strip()
            if not ans.isdigit() or not 1 <= int(ans) <= len(admins):
                print("  Отменено. Ничего не изменено.")
                return 1
            user = admins[int(ans) - 1]
        print()
        print(f"  Новый пароль для «{user.login}» (не короче 8 знаков; при наборе он не виден — так и задумано).")
        for _ in range(3):
            p1 = getpass.getpass("  Новый пароль: ")
            p2 = getpass.getpass("  Ещё раз: ")
            err = password_error(p1, p2, user.login)
            if not err:
                break
            print(f"  {err}. Попробуйте ещё раз.")
        else:
            print("  Отменено. Ничего не изменено.")
            return 1
        current_branch_id.set(user.branch_id)
        user.password_hash = hash_secret(p1)
        from .config import SERVER   # 10.12.2026: на сервере — команда sudo crm-sto reset-admin
        how = "сервер: sudo crm-sto reset-admin" if SERVER else "Пуск → Сбросить пароль админа"
        audit.write(db, "users", user.id, "password_reset_local", {"как": how})
        db.commit()
    print()
    print(f"  Готово: пароль для «{user.login}» изменён. Войдите в CRM с новым паролем.")
    print("  Запишите его и храните в надёжном месте.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
