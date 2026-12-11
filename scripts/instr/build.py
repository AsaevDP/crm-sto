"""Сборка инструкций (10.12.2026): папка «Инструкции» в проекте — на каждую инструкцию своя папка с PDF и Word.

Запуск:  .venv\\Scripts\\python -m scripts.instr.build [ключ …] [--shots] [--only-shots]
  ключ         — какие собрать (manager, master, …); без ключей — все готовые
  --shots      — заново снять скриншоты (нужна запущенная копия CRM: preview «crmsto-instr», порт 8875)
Текст:        docs/instructions/<ключ>/text.md   (основной текст — правки вносить сюда)
Скриншоты:    docs/instructions/<ключ>/shots.py  (что снимать) → Инструкции/_снимки/<ключ>/*.png
Результат:    Инструкции/<группа>/<NN Название>/<NN Название>.pdf и .docx
"""
import importlib.util
import os
import re
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "docs" / "instructions"
OUT = ROOT / "Инструкции"
SHOTS = OUT / "_снимки"
BASE = "http://127.0.0.1:8875"

# ключ: (группа, номер, название, для кого)
CATALOG = {
    "start":      ("1 Для всех сотрудников", 1, "Начало работы в CRM", "Для всех сотрудников СТО"),
    "phone":      ("1 Для всех сотрудников", 2, "Подключить свой телефон", "Для всех сотрудников СТО"),
    "papers":     ("1 Для всех сотрудников", 3, "Бумаги по машине", "Менеджер и мастера · листок на стену"),
    "director":   ("2 Руководство", 4, "Директор", "Директор СТО"),
    "deputy":     ("2 Руководство", 5, "Заместитель директора", "Заместитель директора"),
    "accountant": ("2 Руководство", 6, "Бухгалтер", "Бухгалтер"),
    "manager":    ("3 Офис", 7, "Менеджер", "Менеджер (и старший менеджер)"),
    "headmanager": ("3 Офис", 8, "Главный менеджер", "Главный менеджер — маленькая СТО"),
    "partsman":   ("3 Офис", 9, "Запчастист", "Запчастист"),
    "storekeeper": ("4 Склад", 10, "Кладовщик", "Кладовщик склада"),
    "headkeeper": ("4 Склад", 11, "Главный кладовщик", "Главный кладовщик"),
    "razbor":     ("4 Склад", 12, "Кладовщик разбора", "Кладовщик разбора"),
    "master":     ("5 Цех", 13, "Мастер", "Слесарь, автоэлектрик, моторист (и старшие)"),
    "washer":     ("5 Цех", 14, "Мойщик и детейлер", "Мойщик, детейлер"),
    # инструкции владельца — свой номер 1…8 («инструкция владельца 2»), папка «В2 …»; сотрудникам не выдаются
    "owner1": ("6 Только владелец", 1, "Копии и восстановление", "Владелец СТО (админ)"),
    "owner2": ("6 Только владелец", 2, "Установка на Windows", "Владелец СТО (админ)"),
    "owner3": ("6 Только владелец", 3, "Шифрование и телефоны", "Владелец СТО (админ)"),
    "owner4": ("6 Только владелец", 4, "Версия Pro", "Владелец СТО (админ)"),
    "owner5": ("6 Только владелец", 5, "Сервер из старого ноутбука", "Владелец СТО (админ)"),
    "owner6": ("6 Только владелец", 6, "Настоящий сервер СТО", "Владелец СТО (админ)"),
    "owner7": ("6 Только владелец", 7, "Настройка CRM", "Владелец СТО (админ)"),
    "owner8": ("6 Только владелец", 8, "Перенос, переустановка, удаление", "Владелец СТО (админ)"),
}


def _load_shots(key: str) -> dict:
    f = SRC / key / "shots.py"
    if not f.exists():
        return {}
    spec = importlib.util.spec_from_file_location(f"shots_{key}", f)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.SHOTS


def build(key: str, take: bool, only: list[str] | None = None):
    sys.path.insert(0, str(ROOT))
    from scripts.instr import render
    group, num, title, who = CATALOG[key]
    text = (SRC / key / "text.md").read_text(encoding="utf-8")
    # строки «@назначение: …» в начале текста — для титульного листа
    head = dict(re.findall(r"^@(\w+):\s*(.+)$", text, flags=re.M))
    # «@history: 1.0 | 10.12.2026 | Первая редакция» — строк сколько угодно (история версий инструкции)
    history = [tuple(x.strip() for x in h.split("|", 2)) for h in re.findall(r"^@history:\s*(.+)$", text, flags=re.M)]
    text = re.sub(r"^@\w+:.*\n", "", text, flags=re.M)
    blocks = render.parse(text)
    img_dir = SHOTS / key
    shots = _load_shots(key)
    used = {k["key"] for k in _all_imgs(blocks)}
    miss = used - set(shots)
    if miss:
        raise SystemExit(f"[{key}] в тексте есть снимки без описания в shots.py: {sorted(miss)}")
    need = [k for k in shots if k in used and (take or not (img_dir / f"{k}.png").exists())]
    if only:
        need = [k for k in need if k in only]
    if need:
        from scripts.instr.shooter import Shooter
        sh = Shooter(BASE, img_dir)
        try:
            for k in need:
                print(f"  снимок {key}/{k}")
                sh.take(k, shots[k])
        finally:
            sh.close()
    owner = group.startswith("6")
    name = f"В{num} {title}" if owner else f"{num:02d} {title}"
    folder = OUT / group / name
    from app.version import VERSION
    info = {"kind": f"Инструкция владельца № {num}" if owner else "Инструкция по работе в CRM СТО", "title": title,
            "purpose": head.get("purpose", ""), "who": head.get("who", who), "version": VERSION,
            "date": date.today().strftime("%d.%m.%Y"),
            "note": head.get("note") or ("**Только для владельца СТО (админа).** Сотрудникам не выдаётся: здесь "
                                         "установка, копии и настройка программы." if owner else None) or ("Это инструкция по работе с **программой CRM**: где нажимать и что увидеть на "
                                         "экране. Обязанности сотрудника, порядок работы и ответственность — в его "
                                         "**должностной инструкции**.")}
    info["doc_version"] = head.get("version", "1.0")
    info["changes"] = int(head.get("changes", "0"))
    info["history"] = history or [(info["doc_version"], info["date"], "Первая редакция")]
    # два варианта: основной экземпляр (кабинет директора, с листом ознакомления) и копия для рабочего места
    for variant, suffix in (("main", ""), ("copy", " — копия")):
        info["variant"] = variant
        render.to_pdf(blocks, img_dir, folder / f"{name}{suffix}.pdf", info)
        render.to_docx(blocks, img_dir, folder / f"{name}{suffix}.docx", info)
    print(f"[{key}] готово: {folder} · страниц: основной {render.pdf_pages(folder / f'{name}.pdf')}, "
          f"копия {render.pdf_pages(folder / f'{name} — копия.pdf')}")


def _all_imgs(blocks):
    for b in blocks:
        if b["t"] == "img":
            yield b
        for it in b.get("items", []):
            yield from _all_imgs(it["kids"])


# кому какие инструкции выдать (номера из CATALOG; «В…» — инструкции владельца)
GIVE = [
    ("Каждый сотрудник", "01, 02"),
    ("Менеджер, старший менеджер", "01, 02, 03, 07"),
    ("Главный менеджер (маленькая СТО)", "01, 02, 03, 07, 08"),
    ("Запчастист", "01, 02, 09"),
    ("Кладовщик", "01, 02, 10"),
    ("Главный кладовщик", "01, 02, 10, 11, 12"),
    ("Кладовщик разбора", "01, 02, 12"),
    ("Слесарь, автоэлектрик, моторист (и старшие)", "01, 02, 03, 13"),
    ("Мойщик, детейлер", "01, 02, 14"),
    ("Бухгалтер", "01, 02, 06"),
    ("Заместитель директора", "01, 02, 04, 05, 07"),
    ("Директор", "01, 02, 04 — и для справки все инструкции сотрудников"),
    ("Владелец СТО (админ)", "В1–В8 — только ему; инструкции сотрудников — для справки"),
]


def _key_name(key):
    group, num, title, _ = CATALOG[key]
    return (f"В{num}" if group.startswith("6") else f"{num:02d}"), title


def build_index():
    """«00 Оглавление» в корне папки «Инструкции»: все инструкции по группам и кому какие выдать (PDF и Word)."""
    sys.path.insert(0, str(ROOT))
    import html
    from scripts.instr import render
    from app.version import VERSION
    groups: dict[str, list] = {}
    for key, (group, num, title, who) in CATALOG.items():
        if not (SRC / key / "text.md").exists():
            continue
        no, _ = _key_name(key)
        name = f"{no} {title}"
        pdf = OUT / group / name / f"{name}.pdf"
        pages = render.pdf_pages(pdf) if pdf.exists() else ""
        groups.setdefault(group, []).append((no, title, who, pages))
    today = date.today().strftime("%d.%m.%Y")

    def table(head, rows, widths):
        return render._table(head, [[html.escape(str(c)) for c in r] for r in rows], widths)
    parts = [f'<div class="toc-title" style="font-size:20pt">Инструкции по работе в CRM СТО</div>'
             f'<p class="sheet-note">Полный комплект · CRM {VERSION} · {today}. У каждой инструкции — основной экземпляр '
             f'(кабинет директора, с листом ознакомления) и «— копия» (рабочее место), в PDF и Word. Номер «В…» — инструкции '
             f'владельца: <b>сотрудникам их не выдают</b>.</p>']
    for g, rows in groups.items():
        parts.append(f'<h3 style="margin-top:12pt">{html.escape(g)}</h3>')
        parts.append(table(["№", "Инструкция", "Для кого", "Стр."], rows, ["14mm", "62mm", "90mm", "14mm"]))
    parts.append('<div class="brk"></div><h2 class="sec">Кому какие выдать</h2>'
                 '<p class="sheet-note">Номера — из таблиц выше. «01 Начало работы» и «02 Подключить свой телефон» — '
                 'всем. «03 Бумаги по машине» — ещё и листком на стену у приёмки и в цеху.</p>')
    parts.append(table(["Должность", "Инструкции"], GIVE, ["80mm", "100mm"]))
    page = (f'<!DOCTYPE html><html lang="ru"><head><meta charset="utf-8"><title>Оглавление</title>'
            f'<style>{render.CSS}@page {{ @bottom-left {{ content: "Оглавление комплекта инструкций · CRM {VERSION}"; '
            f'font-family: "Segoe UI", Arial, sans-serif; font-size: 8.5pt; color: #777; }} }}</style></head>'
            f'<body>{"".join(parts)}</body></html>')
    if os.environ.get("INDEX_HTML"):   # посмотреть глазами без печати
        Path(os.environ["INDEX_HTML"]).write_text(page, encoding="utf-8")
    pdf = OUT / "00 Оглавление.pdf"
    render._print(page, pdf)
    from docx import Document
    from docx.shared import Pt
    doc = Document()
    doc.styles["Normal"].font.name = "Segoe UI"
    doc.styles["Normal"].font.size = Pt(10)
    doc.add_heading("Инструкции по работе в CRM СТО", 0)
    doc.add_paragraph(f"Полный комплект · CRM {VERSION} · {today}. У каждой инструкции — основной экземпляр (кабинет "
                      "директора, с листом ознакомления) и «— копия» (рабочее место), в PDF и Word. Номер «В…» — "
                      "инструкции владельца: сотрудникам их не выдают.")

    def dtable(head, rows):
        t = doc.add_table(rows=1, cols=len(head))
        t.style = "Table Grid"
        for c, h in zip(t.rows[0].cells, head):
            c.text = h
            c.paragraphs[0].runs[0].bold = True
        for r in rows:
            for c, v in zip(t.add_row().cells, r):
                c.text = str(v)
    for g, rows in groups.items():
        doc.add_heading(g, 2)
        dtable(["№", "Инструкция", "Для кого", "Стр."], rows)
    doc.add_page_break()
    doc.add_heading("Кому какие выдать", 1)
    doc.add_paragraph("«01 Начало работы» и «02 Подключить свой телефон» — всем. «03 Бумаги по машине» — ещё и листком "
                      "на стену у приёмки и в цеху.")
    dtable(["Должность", "Инструкции"], GIVE)
    doc.save(OUT / "00 Оглавление.docx")
    print(f"[index] готово: {pdf} · страниц: {render.pdf_pages(pdf)}")


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    only = [a.split("=", 1)[1] for a in sys.argv[1:] if a.startswith("--only=")]
    if args == ["index"]:
        build_index()
        raise SystemExit
    keys = args or [k for k in CATALOG if (SRC / k / "text.md").exists()]
    for k in keys:
        build(k, "--shots" in sys.argv, only or None)
    if not args:   # собрали всё — обновить и оглавление
        build_index()
