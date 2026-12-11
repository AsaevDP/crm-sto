"""Скриншоты «Кладовщик разбора» (Дмитрий, dmitro)."""
R = "dmitro"
DONOR = "/razbor/donors/763fba3b-ee39-4447-a3dd-54bba4ea4f33"
PART = "/razbor/parts/f8c7efec-b4f8-4b1b-8abf-1eef1ce1596c"

SHOTS = {
    "razbor": dict(user=R, url="/razbor", mark=[("main .ptile", "Не утверждено"), ("main .ptile", "Отказано"),
                                                ("main .ptile", "Выложить на сайт")], arrow=False),
    "donor": dict(user=R, url=DONOR),
    "part": dict(user=R, url=PART),
    "part-site": dict(user=R, url=PART, scroll="#site", clip="#site"),
    "site": dict(user=R, url="/site"),
    "shipping": dict(user=R, url="/razbor/shipping"),
    "site-orders": dict(user=R, url="/site/orders"),
    "issues": dict(user=R, url="/stock/issues"),
    "cash": dict(user=R, url="/cash",
                 do="[...document.querySelectorAll('summary')].find(s => s.textContent.includes('Сдать кассу')).parentElement.open = true",
                 mark=("main button", "Сдать кассу"), arrow=False),
}
