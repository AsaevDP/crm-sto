"""Скриншоты «Кладовщик» (Павел, pavel)."""
K = "pavel"

SHOTS = {
    "stock": dict(user=K, url="/stock", mark=[("main .ptile", "Приход"), ("main .ptile", "Выдача"),
                                              ("main .ptile", "Всегда в наличии")], arrow=False),
    "receive": dict(user=K, url="/stock/receive", mark=[("main th", "Ячейка"), ("main th", "№ накладной"),
                                                        ("main button", "Принять всё")], arrow=False),
    "issues": dict(user=K, url="/stock/issues", scroll=("main button", "Готово к выдаче"), mark=[("main button", "Готово к выдаче"), ("main button", "Выдано сразу")],
                   arrow=False),
    "tools": dict(user=K, url="/tools"),
    "always": dict(user=K, url="/stock/always", mark=("main *", "Заказать недостающее"), arrow=False),
    "purchases": dict(user=K, url="/purchases"),
    "by-partsman": dict(user=K, url="/purchases/by-partsman"),
    "losses": dict(user=K, url="/stock/losses"),
}
