"""Скриншоты «Подключить свой телефон». Страница подключения — с копии CRM в режиме шифрования (порт 8876)."""
HTTPS = "http://127.0.0.1:8876"

SHOTS = {
    "qr": dict(user="admin", url="/settings/connect", clip=(".card", "Наведите камеру"), pad=10),
    "ios": dict(user=None, base=HTTPS, url="/connect?d=ios", size="phone", clip="view"),
    "android": dict(user=None, base=HTTPS, url="/connect?d=android", size="phone", clip="view"),
    "pc": dict(user=None, base=HTTPS, url="/connect?d=pc", size="pc", clip=(".card", "Скачать сертификат"), pad=10),
}
