"""Скриншоты «Начало работы в CRM» (копия рабочей базы). Пример — слесарь Андрей (andrey), меню с кружками — менеджер."""

TAB_LOGIN = "[...document.querySelectorAll('button')].find(b => b.textContent.trim() === 'Логин').click()"
TAB_PIN = "[...document.querySelectorAll('button')].find(b => b.textContent.trim() === 'PIN').click()"
OPEN_BADGE = "document.querySelector('.sidebar a[href=\"/orders\"] .nbadges span').click()"

SHOTS = {
    "login-card": dict(user=None, url="/login", size="phone", clip="view"),
    "login-pass": dict(user=None, url="/login", size="phone", clip="view", do=TAB_LOGIN,
                       mark=[("button", "Логин"), "input[type=password]"], arrow=False),
    "login-pin": dict(user=None, url="/login", size="phone", clip="view", do=TAB_PIN, mark=("button", "PIN"), arrow=False),
    "menu": dict(user="andrey", url="/orders", clip="aside", pad=0, load=2),
    "badge": dict(user="marina", url="/orders", load=2.5, do=OPEN_BADGE, clip="mark",
                  mark=".nb-menu", arrow=False, pad=60),
    "tiles": dict(user="andrey", url="/orders", mark=".ord-rows", arrow=False),
    "back": dict(user="andrey", url="/orders/75e724df-2f3b-46d8-99cd-abad361de5fb", mark="#nav-back"),
    "toasts": dict(user="marina", url="/pult", load=4, toasts=True, clip="view"),
    "messages": dict(user="andrey", url="/notifications"),
    "timesheet": dict(user="andrey", url="/timesheet"),
    "payroll": dict(user="andrey", url="/payroll/my"),
    "logout": dict(user="andrey", url="/orders", clip="mark", mark=("aside button", "Выйти"), arrow=False, pad=70),
    "phone": dict(user="andrey", url="/orders", size="phone", clip="view"),
}
