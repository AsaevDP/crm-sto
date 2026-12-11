"""Скриншоты «Настройка CRM» (админ)."""
A = "admin"
U = "/settings/users/04b3a88a-9361-4bd1-8527-99216d0e0da0"

SHOTS = {
    "settings": dict(user=A, url="/settings", clip="full", maxh=1500),
    "branding": dict(user=A, url="/settings/branding"),
    "numbering": dict(user=A, url="/settings/numbering"),
    "users": dict(user=A, url="/settings/users",
                  do="[...document.querySelectorAll('main details')].filter(d=>d.textContent.includes('Новый сотрудник')).forEach(d=>d.open=true);",
                  scroll=("main summary", "Новый сотрудник"), mark=("main summary", "Новый сотрудник"), arrow=False),
    "rights": dict(user=A, url=U, scroll=("main h2, main h3, main summary, main b", "Права сотрудника")),
    "structure": dict(user=A, url="/settings/structure", load=2),
    "payroll": dict(user=A, url="/settings/payroll"),
}
