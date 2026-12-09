"""Свой значок приложения (09.12.2026): «Настройки → Оформление → Значок приложения» — PNG всех размеров из браузера,
телефон (/apple-touch-icon.png, /app-icon/512.png) и вкладка (/favicon.ico) получают его; «Вернуть стандартный»."""
import sys
from pathlib import Path

from .test_step6 import _as

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "installer"))
import make_icon  # noqa: E402


def test_custom_app_icon(client):
    std = client.get("/apple-touch-icon.png").content
    _as(client, "admin")
    page = client.get("/settings/branding").text
    assert 'id="app-icon"' in page and "Значок приложения" in page
    files = {f"i{s}": (f"{s}.png", make_icon._png(s, radius=0.5), "image/png") for s in (512, 192, 180, 48, 32, 16)}
    r = client.post("/settings/app-icon", files=files, headers={"x-requested-with": "fetch"})
    assert r.status_code == 200 and r.json()["ok"]
    own = client.get("/apple-touch-icon.png").content
    assert own != std and own[:8] == b"\x89PNG\r\n\x1a\n"
    assert client.get("/app-icon/512.png").content == files["i512"][1]
    ico = client.get("/favicon.ico").content
    assert ico[:4] == b"\x00\x00\x01\x00"
    assert "app-icon/192.png?v=" in client.get("/manifest.webmanifest").text
    # неправильный размер — понятная ошибка
    bad = dict(files)
    bad["i180"] = ("180.png", make_icon._png(100), "image/png")
    assert client.post("/settings/app-icon", files=bad).status_code == 400
    # вернуть стандартный
    client.post("/settings/app-icon/reset")
    assert client.get("/apple-touch-icon.png").content == std
    _as(client, "irina")
    assert client.post("/settings/app-icon", files=files).status_code == 403
