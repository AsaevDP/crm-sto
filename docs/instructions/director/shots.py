"""Скриншоты «Директор» (Виктор, director)."""
D = "director"
OPEN_LOSS = "true"

SHOTS = {
    "menu": dict(user=D, url="/pult", clip="aside", pad=0, load=2),
    "pult": dict(user=D, url="/pult"),
    "reports": dict(user=D, url="/reports"),
    "access": dict(user=D, url="/access-requests", mark=[("main button", "1 час"), ("main button", "Отказать")], arrow=False),
    "prices": dict(user=D, url="/razbor/prices"),
    "losses": dict(user=D, url="/stock/losses"),
    "cash": dict(user=D, url="/cash", mark=("main .ptile", "Недостача"), arrow=False),
    "timesheet": dict(user=D, url="/timesheet?v=boss"),
    "payroll": dict(user=D, url="/payroll/weeks", mark=("main .ptile", "Утвердить"), arrow=False),
    "expenses": dict(user=D, url="/expenses", mark=("main *", "Добавить расход"), arrow=False),
    "settings": dict(user=D, url="/settings"),
}
