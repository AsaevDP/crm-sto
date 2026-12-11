"""Скриншоты «Мастер». Андрей — старший слесарь (ведущий), Тарас — диагностика, Степан — запчасти на складе, Игорь — второй мастер."""


def U(h: str) -> str:
    return "/orders/" + f"{h[:8]}-{h[8:12]}-{h[12:16]}-{h[16:20]}-{h[20:]}"


O_RECV = U("58a60f3f86f14242b8d1194e4454f5b0")     # 000046 — запчасти выданы, «Получил» (Андрей)
O_DIAG = U("30e8f47128c74ee19c3777f09674e162")     # 000059 — диагностика (Тарас)
O_STOCK = U("642989b846f7462298263e2d6cc937bc")    # 000048 — запчасти на складе (Степан)
O_SECOND = U("75e724df2f3b46d899cdabad361de5fb")   # 000032 — Игорь — второй мастер (компьютерная диагностика)

SHOTS = {
    "orders": dict(user="andrey", url="/orders", mark="#myq", arrow=False),
    "place": dict(user="andrey", url="/orders", clip="mark", mark="main select", arrow=False, pad=30),
    "diag": dict(user="taras", url=O_DIAG, scroll="#problems",
                 clip="#problems", mark=[("#problems button", "Сохранить проблему"), "#btn-diag-done", "#btn-diag-mgr"],
                 arrow=False),
    "request": dict(user="stepan", url=O_STOCK, scroll="#parts", clip="#parts", mark="#btn-request-issue"),
    "received": dict(user="andrey", url=O_RECV, scroll=("#parts button", "Получил"), clip="#parts",
                     mark=("#parts button", "Получил")),
    "works": dict(user="andrey", url=O_RECV, scroll="#works", clip="#works", maxh=340,
                  mark=[("#works button", "Начал"), ("#works button", "Выполнено")], arrow=False),
    "tools": dict(user="stepan", url=O_STOCK, scroll="#tools",
                  clip="#tools", mark=("#tools *", "Попросить инструмент"), arrow=False),
    "my-requests": dict(user="andrey", url="/my-requests"),
    "my-tools": dict(user="andrey", url="/tools", mark=("main button", "Сдаю"), arrow=False),
    "msgs": dict(user="stepan", url=O_STOCK, scroll="#msgs", clip="#msgs"),
    "second": dict(user="igor", url=O_SECOND, scroll=("#works *", "Игорь Руденко"), clip=("#works .work", "Игорь Руденко"),
                   mark=("#works .work *", "Игорь Руденко"), arrow=False, pad=14),
    "schedule": dict(user="andrey", url="/schedule"),
    "stock": dict(user="andrey", url="/stock"),
}
