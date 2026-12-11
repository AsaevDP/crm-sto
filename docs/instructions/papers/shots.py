"""Скриншоты «Бумаги по машине»: три документа из CRM (наряд 000024 — оплачен, есть все три)."""
O = "/orders/cfbe8921-15f0-4fce-a946-1d3a791fd30f"

SHOTS = {
    "act-in": dict(user="marina", url=O + "/act/intake", clip="view", size="pc"),
    "order": dict(user="marina", url=O + "/print", clip="view", size="pc"),
    "act-out": dict(user="marina", url=O + "/act/handover", clip="view", size="pc"),
}
