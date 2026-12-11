"""Скриншоты «Запчастист» (Олег, oleg)."""
O_PICK = "/orders/df32c48e-96a8-45fc-9b8d-9f8926a2b465"   # 000042 — подбор идёт
O_WAIT = "/orders/cd594104-aee9-4bce-a3ed-d36c5b0c7a6a"
WO_ORDER = "/my-orders/wo/fced05fa-8ade-439a-b8eb-aa37c95eee14"   # заказ по наряду 000044

OPEN_ADD = "(document.querySelector('#addpart').closest('details') || document.querySelector('#addpart')).open = true"

SHOTS = {
    "orders": dict(user="oleg", url="/orders"),
    "pick": dict(user="oleg", url=O_PICK, scroll="#parts", clip="#parts", maxh=520,
                 mark=["#btn-picked"], arrow=False),
    "add": dict(user="oleg", url=O_PICK, scroll="#addpart", do=OPEN_ADD, clip=("#addpart", ""), pad=12,
                mark=[("#addpart button", "Со склада или заказать"), ("#addpart button", "Только заказать"),
                      ("#addpart button", "Вариант на выбор"), "#pstock"], arrow=False),
    "my-orders": dict(user="oleg", url="/my-orders"),
    "wo-order": dict(user="oleg", url=WO_ORDER, mark=[("main *", "Один поставщик на весь наряд"), ("main button", "Заказал всё")],
                     arrow=False),
    "leftovers": dict(user="oleg", url="/stock/leftovers"),
    "wash": dict(user="oleg", url="/wash", mark=("main *", "Заказать химию")),
}
