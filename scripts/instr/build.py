"""Сборка инструкций (10.12.2026): папка «Инструкции» в проекте — на каждую инструкцию своя папка с PDF и Word.

Запуск:  .venv\\Scripts\\python -m scripts.instr.build [ключ …] [--shots] [--only-shots]
  ключ         — какие собрать (manager, master, …); без ключей — все готовые
  --shots      — заново снять скриншоты (нужна запущенная копия CRM: preview «crmsto-instr», порт 8875)
Текст:        docs/instructions/<ключ>/text.md   (основной текст — правки вносить сюда)
Скриншоты:    docs/instructions/<ключ>/shots.py  (что снимать) → Инструкции/_снимки/<ключ>/*.png
Результат:    Инструкции/<группа>/<NN Название>/<NN Название>.pdf и .docx
"""
import importlib.util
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
    name = f"{num:02d} {title}"
    folder = OUT / group / name
    today = date.today().strftime("%d.%m.%Y")
    kind = "Инструкция" if not group.startswith("6") else "Инструкция владельца"
    render.to_pdf(blocks, img_dir, folder / f"{name}.pdf", kind, who, today)
    render.to_docx(blocks, img_dir, folder / f"{name}.docx", kind, who, today)
    print(f"[{key}] готово: {folder}")


def _all_imgs(blocks):
    for b in blocks:
        if b["t"] == "img":
            yield b
        for it in b.get("items", []):
            yield from _all_imgs(it["kids"])


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    only = [a.split("=", 1)[1] for a in sys.argv[1:] if a.startswith("--only=")]
    keys = args or [k for k in CATALOG if (SRC / k / "text.md").exists()]
    for k in keys:
        build(k, "--shots" in sys.argv, only or None)
