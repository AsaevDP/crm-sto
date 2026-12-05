"""«Настройки → Страна и форматы» (05.12.2026): телефон, госномер, валюта по стране; язык не меняется."""
import pytest

from app.services import countries as cn
from app.services import regional as rg

from .conftest import login


@pytest.fixture(autouse=True)
def _ua():
    rg.reset()
    yield
    rg.reset()


def use(iso, **kw):
    rg.CFG.clear()
    rg.CFG.update(rg.clean({"country": iso, **kw}))


def test_all_countries_have_preset():
    assert len(cn.COUNTRIES) >= 230
    for iso in cn.COUNTRIES:
        p = rg.clean({"country": iso})
        assert p["group"].count("X") == p["nlen"], iso
        assert p["disp"].count("X") == len(p["dial"]) + p["nlen"], iso
        assert p["cur"] in cn.CURRENCIES, iso


def test_ukraine_as_before():
    for raw in ("067 123 45 67", "0671234567", "671234567", "+38 (067) 123-45-67", "80671234567", "380671234567"):
        assert rg.norm_phone(raw) == "380671234567", raw
    assert rg.fmt_phone("380671234567") == "+38 067 123 45 67"
    assert rg.phone_key("063 12") == "6312" and rg.phone_key("+380 63 12") == "6312"
    assert rg.phone_example() == "067 123 45 67"
    assert rg.norm_plate("aa 1234 bc") == rg.norm_plate("АА1234ВС")
    assert rg.fmt_plate(rg.norm_plate("AA1234BC")) == "АА 1234 ВС"
    assert not rg.changed() and rg.swap("100 ₴ грн") == "100 ₴ грн"


def test_foreign_phone_in_ukraine():
    d = rg.norm_phone("+48 512 345 678")
    assert d == "48512345678" and rg.phone_ok(d)
    assert rg.fmt_phone(d) == "+48 512 345 678"
    assert rg.norm_phone("0048 512 345 678") == d
    assert not rg.phone_ok(rg.norm_phone("067 123"))


def test_foreign_plate_in_ukraine_latin():
    p = rg.norm_plate("WA 12345")
    assert rg.fmt_plate(p) == "WA 12345"         # не украинский — латиницей, по виду своей страны (Польша)
    assert rg.fmt_plate(rg.norm_plate("BMW777X")) == "BMW777X"   # ни под какой вид — как ввели


def test_ukrainian_plate_abroad():
    use("DE")
    assert rg.fmt_plate(rg.norm_plate("АА1234ВС")) == "AA 1234 BC"


def test_poland():
    use("PL")
    assert rg.norm_phone("512 345 678") == "48512345678"
    assert rg.fmt_phone("48512345678") == "+48 512 345 678"
    assert rg.fmt_phone("380671234567") == "+38 067 123 45 67"   # украинский клиент — по-украински
    assert rg.norm_phone("+380 67 123 45 67") == "380671234567"
    assert rg.fmt_plate(rg.norm_plate("wa12345")) == "WA 12345"
    assert rg.cur() == "zł" and rg.swap("Итого 100 ₴, 5 грн") == "Итого 100 zł, 5 зл."


def test_usa_and_hungary_trunk():
    use("US")
    assert rg.norm_phone("(202) 555-0123") == "12025550123"
    assert rg.fmt_phone("12025550123") == "+1 (202) 555-0123"
    use("HU")
    assert rg.norm_phone("06 20 123 4567") == "36201234567"
    assert rg.phone_example() == "06 20 123 4567"


def test_settings_page_and_currency_everywhere(client):
    login(client, "admin", "admin123")
    r = client.get("/settings/locale")
    assert r.status_code == 200 and "Страна и форматы" in r.text
    data = {**cn.preset("DE")}
    r = client.post("/settings/locale", data={k: str(v) for k, v in data.items()}, follow_redirects=True)
    assert r.status_code == 200
    assert rg.CFG["country"] == "DE" and rg.cur() == "€"
    page = client.get("/settings/pricing").text
    assert "₴" not in page and "€" in page
    # страница настроек не портит список валют (гривна в нём остаётся гривной)
    assert client.get("/settings/locale").status_code == 200
    data = {**cn.preset("UA")}
    client.post("/settings/locale", data={k: str(v) for k, v in data.items()})
    assert rg.CFG["country"] == "UA" and rg.cur() == "₴"
