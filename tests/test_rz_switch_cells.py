"""26.11.2026 (брат): «Разбор» — крупный переключатель «Машины / Все детали / Продажи и отправки» (у всех, у кого есть
«Разбор»); «Ячейки склада» — у ячейки число позиций, нажал — список, что лежит."""
from sqlalchemy import select

from app.db import SessionLocal
from app.models import Location, StockItem

from .conftest import login


def test_switch_everywhere(client):
    """28.11.2026 (брат): крупного переключателя больше нет. У всех с «Разбором» — одинаковые плитки, среди них
    сиреневая «Продажи и отправки» (вместо «Отправлено» и «Продано») и «Ждёт списания»; «🚗 Машины» — серая кнопка
    только у кого есть доноры (кладовщик разбора, директор; у запчастиста нет)."""
    for who, cars in (("dmitro", True), ("director", True), ("oleg", False), ("glav", True)):
        client.post("/logout")
        login(client, who, who + "123")
        r = client.get("/razbor")
        assert r.status_code == 200, who
        t = r.text
        assert "rz-switch" not in t and "Все детали" not in t, who
        assert 'href="/razbor/shipping"' in t and "Продажи разбора" in t and "Ждёт списания" in t, who
        assert 'ptile-t">Отправлено<' not in t and 'ptile-t">Продано<' not in t, who   # плиток нет (у деталей — плашки)
        assert ("🚗 Машины" in t) == cars, who
        # 28.11.2026 (брат): «Все марки» — в шапке, кнопки «На сайт · N» больше нет; плитки — три ряда
        assert "rz-head-filters" in t and "Все марки" in t and 'href="/site?t=used"' not in t, who
        assert t.count('class="pult-tiles vs-tiles rz-state-tiles"') == 3, who
        if cars:
            assert "rzc-grid" in client.get("/razbor?v=cars").text, who
        s = client.get("/razbor/sales")   # старый адрес → «Продажи разбора»
        assert s.status_code == 200 and "Продажи разбора" in s.text and ("Новая продажа" in s.text) == (who in ("dmitro", "glav")), who


def test_cells_show_contents(client):
    from .test_refuse_parts import _stock_item
    cat = _stock_item(client, "Ремень тест-ячейка", qty="2")
    client.post("/logout")
    login(client, "pavel", "pavel123")
    client.post("/stock/locations", data={"rack": "ЯЧ", "shelf": "1", "place": "1"})
    with SessionLocal() as db:
        from app.db import current_branch_id
        loc = db.scalar(select(Location).where(Location.rack == "ЯЧ"))
        it = db.scalar(select(StockItem).where(StockItem.catalog_id == cat.id))
        current_branch_id.set(it.branch_id)
        it.location_id = loc.id
        db.commit()
        lid = loc.id
    page = client.get("/stock/locations").text
    assert f"/stock/locations?c={lid}" in page
    one = client.get(f"/stock/locations?c={lid}").text
    assert 'id="cell"' in one and "Лежит" in one and "Ремень тест-ячейка" in one
