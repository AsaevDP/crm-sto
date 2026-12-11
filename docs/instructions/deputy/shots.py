"""Скриншоты «Заместитель директора» (Наталья, deputy)."""
Z = "deputy"
O_APPROVE = "/orders/75e724df-2f3b-46d8-99cd-abad361de5fb"

SHOTS = {
    "menu": dict(user=Z, url="/pult", clip="aside", pad=0, load=2),
    "payroll": dict(user=Z, url="/payroll/weeks", mark=("main *", "Попросить доступ"), arrow=False),
    "access": dict(user=Z, url="/access-requests"),
    "order": dict(user=Z, url=O_APPROVE, scroll="#works", clip="#works", maxh=360),
    "reports": dict(user=Z, url="/reports"),
}
