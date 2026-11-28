"""Кабинет (10.11.2026): разделы СТО / Разбор, отчёты «Выполненные работы», «Проданные запчасти», «Продажи б/у»,
«Доноры»; документ для печати с шаблоном шапки и подписей; Excel."""
import io

from .test_step6 import _as, _order_to_work


def test_cabinet_sections_docs_excel(client):
    _order_to_work(client, "AA5151CB", "0675151515", "Колодки (тест кабинета)")
    _as(client, "director")
    page = client.get("/reports").text
    assert "СТО" in page and "Разбор" in page and "Выполненные работы" in page and "Проданные запчасти" in page
    assert "Продажи б/у" in client.get("/reports?sec=razbor").text
    for tab in ("works", "parts", "razbor", "donors", "overview", "staff", "quarters", "accounting", "rzoverview",
                "losses", "rzlosses"):
        assert client.get(f"/reports?tab={tab}&period=year").status_code == 200, tab
    # 28.11.2026 (брат): переключатель — у каждого раздела свои вкладки; работы и запчасти — по дням / по нарядам
    rz = client.get("/reports?sec=razbor").text
    assert "Доноры" in rz and "Выполненные работы" not in rz
    for g in ("day", "wo"):
        w = client.get(f"/reports?tab=works&g={g}&period=year").text
        assert "По нарядам" not in w and "Развернуть все" not in w and "По мастерам:" not in w, g   # 28.11.2026: убраны
        assert client.get(f"/reports?tab=parts&g={g}&period=year").status_code == 200
    from datetime import date
    from decimal import Decimal
    from app.services.cabinet import grouped
    rows = [{"day": date(2026, 11, 23), "order": "000010", "order_id": "a", "car": "", "sum": Decimal(100)},
            {"day": date(2026, 11, 25), "order": "000011", "order_id": "b", "car": "", "sum": Decimal(50)},
            {"day": date(2026, 11, 23), "order": "000010", "order_id": "a", "car": "", "sum": Decimal(30)},
            {"day": date(2026, 11, 25), "order": "000010", "order_id": "a", "car": "", "sum": Decimal(5)}]
    days = grouped(rows, "day")
    assert [d["day"].day for d in days] == [25, 23]                       # свежий день сверху
    assert days[1]["sum"] == 130 and len(days[1]["orders"]) == 1 and days[1]["orders"][0]["count"] == 2
    wos = grouped(rows, "wo")
    assert wos[0]["order"] == "000011" or wos[0]["d2"].day == 25
    assert {w["order"]: w["sum"] for w in wos} == {"000010": 135, "000011": 50}
    assert "Доля в выручке за работы" in client.get("/reports?tab=staff&period=year").text
    assert "/print" in client.get("/reports?tab=rzoverview").text
    assert client.get("/reports/print?tab=rzoverview").status_code == 200
    assert client.get("/reports/print?tab=accounting").status_code == 200

    # Документ: шапка и подписи из шаблона, сохраняются как шаблон
    doc = client.get("/reports/doc?tab=works&period=year").text
    assert "ВЫПОЛНЕННЫЕ РАБОТЫ" in doc and "contenteditable" in doc and "Директор" in doc
    r = client.post("/reports/template", json={"header": "ФОП Тестов Т.Т.\nг. Киев", "footer": "Подвал теста",
                                               "signer1": "Руководитель", "signer2": "Кассир"})
    assert r.status_code == 200
    doc = client.get("/reports/doc?tab=parts&period=year").text
    assert "ФОП Тестов Т.Т." in doc and "Кассир" in doc and "Подвал теста" in doc

    x = client.get("/reports/export.xlsx?tab=works&period=year")
    assert x.status_code == 200 and "spreadsheetml" in x.headers["content-type"]
    from openpyxl import load_workbook
    ws = load_workbook(io.BytesIO(x.content)).active
    assert "Выполненные работы" in ws["A1"].value and ws["A3"].value == "Дата"

    # Слесарь в кабинет не попадает
    _as(client, "sergey")
    assert client.get("/reports").status_code == 403
