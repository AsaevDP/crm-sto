"""Запуск CRM службой Windows (09.12.2026): `python -m app.serve`.

Порт — из PORT (по умолчанию 8810). Шифрование — CRM_HTTPS=1 (ставит установщик «с шифрованием»): перед запуском
CRM сама делает / обновляет свой сертификат (services/tls.py) и работает по https://. Пока работает — раз в 10 минут
смотрит, не сменился ли адрес компьютера в Wi-Fi и не кончается ли срок сертификата; если да — выходит, служба
Windows сразу запускает CRM заново уже с новым сертификатом (телефонам ничего переставлять не нужно)."""
import logging
import os
import threading
import time

import uvicorn


def _watch_cert():
    from .services import tls
    while True:
        time.sleep(600)
        try:
            if tls.needs_renew():
                logging.getLogger("crm").warning("Сменился адрес компьютера или срок сертификата — перезапуск CRM")
                os._exit(3)   # служба (WinSW) перезапустит CRM, при запуске сертификат обновится
        except Exception:   # noqa: BLE001 — проверка не должна ронять CRM
            logging.getLogger("crm").exception("Проверка сертификата не удалась")


def main():
    port = int(os.getenv("PORT", "8810"))
    kw = {}
    if os.getenv("CRM_HTTPS") == "1":
        from .services import tls
        p = tls.ensure()
        kw = {"ssl_certfile": str(p["cert"]), "ssl_keyfile": str(p["key"])}
        print(f"Шифрование: https, адреса {', '.join(p['ips']) or '—'}", flush=True)
        threading.Thread(target=_watch_cert, name="crm-cert", daemon=True).start()
    uvicorn.run("app.main:app", host="0.0.0.0", port=port, **kw)


if __name__ == "__main__":
    main()
