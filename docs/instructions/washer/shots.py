"""Скриншоты «Мойщик и детейлер». Артём (moyka) — старший мойщик, Ольга (detail) — детейлер."""
O_WASH = "/orders/e9ab17e9-fccb-48e1-8508-9ebec066b575"   # 000054 — Артём моет сейчас

SHOTS = {
    "queue": dict(user="moyka", url="/wash/queue", mark=("main *", "Открыть · отметить"),
                  arrow=False),
    "handed": dict(user="moyka", url="/wash/queue", clip="mark", mark=("main *", "Принял"),
                   arrow=False, pad=50),
    "order": dict(user="moyka", url=O_WASH, mark=[("main *", "Пауза"), ("main *", "Выполнено")], arrow=False),
    "msgs": dict(user="moyka", url=O_WASH, scroll="#msgs", clip="#msgs", mark=("#msgs *", "Химия"), arrow=False),
    "chem": dict(user="moyka", url="/wash/my"),
    "detail": dict(user="detail", url="/wash/queue"),
    "prices": dict(user="moyka", url="/wash/prices"),
}
