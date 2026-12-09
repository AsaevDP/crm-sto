"""Цвета для старых браузеров (09.12.2026): app/static/css/legacy.css собран из свежих app.css / layout.css
(после правки оформления — запустить scripts/make_legacy_css.py) и подключается только в браузере без color-mix."""
import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_legacy_css_is_fresh(client):
    spec = importlib.util.spec_from_file_location("mk", ROOT / "scripts" / "make_legacy_css.py")
    mk = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mk)
    built = mk.build()
    assert (ROOT / "app" / "static" / "css" / "legacy.css").read_text(encoding="utf-8") == built, \
        "Оформление менялось — запустите: python scripts/make_legacy_css.py"
    assert built.count("@supports not (color: color-mix") == 1 and "color-mix(in srgb, var(" not in built
    # плитки по цвету: красная плитка — красноватый фон
    assert '[style*="--tc:var(--red)"]' in built
    page = client.get("/login").text
    assert "legacy.css" in page and "CSS.supports('color', 'color-mix" in page
    assert page.index("layout.css") < page.index("legacy.css")   # после основных стилей
