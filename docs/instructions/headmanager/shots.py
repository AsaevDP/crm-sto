"""Скриншоты «Главный менеджер» (Николай, glmen)."""
O_PICK = "/orders/df32c48e-96a8-45fc-9b8d-9f8926a2b465"   # 000042 — подбор

SHOTS = {
    "menu": dict(user="glmen", url="/orders", clip="aside", pad=0, load=2),
    "orders": dict(user="glmen", url="/orders"),
    "pick": dict(user="glmen", url=O_PICK, scroll="#parts", clip="#parts", maxh=480, mark="#btn-picked"),
    "my-orders": dict(user="glmen", url="/my-orders"),
    "issues": dict(user="glmen", url="/ready"),
}
