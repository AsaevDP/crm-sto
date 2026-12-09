"""«Подключить телефон или компьютер» (09.12.2026): QR-код у админа, страница /connect без входа с шагами для
iPhone / Android / компьютера; у версии без шифрования сертификат не отдаётся."""
from .test_step6 import _as


def test_connect_pages(client):
    _as(client, "admin")
    page = client.get("/settings/connect").text
    assert "<svg" in page and "/connect" in page and "том же Wi-Fi" in page
    assert "/settings/connect" in client.get("/settings").text
    _as(client, "irina")
    assert client.get("/settings/connect").status_code == 403
    client.post("/logout")
    # без входа — страница подключения открывается, по телефону свои шаги
    ios = client.get("/connect", headers={"user-agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X)"}).text
    assert "На экран" in ios and "Safari" in ios
    android = client.get("/connect", headers={"user-agent": "Mozilla/5.0 (Linux; Android 13)"}).text
    assert "Chrome" in android and "главный экран" in android
    pc = client.get("/connect?d=pc").text
    assert "закладку" in pc
    # приложение на экране: значок iPhone, значок вкладки, «паспорт приложения», служебный скрипт — без входа
    r = client.get("/apple-touch-icon.png")
    assert r.status_code == 200 and r.content[:8] == b"\x89PNG\r\n\x1a\n"
    assert client.get("/apple-touch-icon-precomposed.png").status_code == 200
    assert client.get("/favicon.ico").status_code == 200
    m = client.get("/manifest.webmanifest").json()
    assert m["display"] == "standalone" and any(i["sizes"] == "512x512" for i in m["icons"])
    assert "serviceWorker" not in client.get("/sw.js").text and "fetch" in client.get("/sw.js").text
    assert 'rel="manifest"' in client.get("/login").text and 'apple-touch-icon' in client.get("/login").text
    # тесты идут без шифрования — сертификат не нужен и не отдаётся
    assert client.get("/connect/crm-sto.crt").status_code == 404
    assert client.get("/connect/sto.mobileconfig").status_code == 404
