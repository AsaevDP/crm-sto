"""Текст инструкции (Markdown) → PDF (Edge) и Word (python-docx). 10.12.2026.

Поддерживается простое подмножество Markdown — то, что нужно инструкциям:
  # / ## / ###          заголовки (## — разделы, попадают в оглавление)
  абзацы, **жирный**, `кнопка или адрес`
  1. / - списки (вложенность — отступ 3 пробела)
  | таблицы |
  > текст              рамка-пояснение;  > ⚠ … — внимание (красная), > 💡 … — совет (зелёная), > ⭐ … — для старших
  ![подпись](shot:ключ) скриншот (снимает scripts/instr/shooter.py по описанию из shots.py)
  ```                  команды
  ---                  с новой страницы
"""
import html
import re
import subprocess
import tempfile
from pathlib import Path

EDGE = [Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
        Path(r"C:\Program Files\Microsoft\Edge\Application\msedge.exe")]
IMG = re.compile(r"^!\[(.*?)\]\((?:shot:)?([^)]+)\)\s*$")


# ------------------------------------------------------------------ разбор текста
def parse(md: str) -> list[dict]:
    lines = md.splitlines()
    out, i = [], 0
    while i < len(lines):
        line = lines[i]
        s = line.strip()
        if not s:
            i += 1
            continue
        if s == "---":
            out.append({"t": "break"})
            i += 1
            continue
        if s.startswith("```"):
            code = []
            i += 1
            while i < len(lines) and not lines[i].strip().startswith("```"):
                code.append(lines[i])
                i += 1
            ind = min((len(c) - len(c.lstrip()) for c in code if c.strip()), default=0)
            out.append({"t": "code", "text": "\n".join(c[ind:] for c in code)})
            i += 1
            continue
        m = re.match(r"^(#{1,3})\s+(.*)$", s)
        if m and not line.startswith(" "):
            out.append({"t": f"h{len(m.group(1))}", "text": m.group(2)})
            i += 1
            continue
        m = IMG.match(s)
        if m:
            out.append({"t": "img", "cap": m.group(1), "key": m.group(2)})
            i += 1
            continue
        if s.startswith(">"):
            buf = []
            while i < len(lines) and lines[i].strip().startswith(">"):
                buf.append(lines[i].strip()[1:].strip())
                i += 1
            text = " ".join(b for b in buf if b)
            kind = "note"
            for mark, k in (("⚠", "warn"), ("💡", "tip"), ("⭐", "star")):
                if text.startswith(mark):
                    kind = k
            out.append({"t": "quote", "kind": kind, "text": text})
            continue
        if s.startswith("|"):
            rows = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                cells = [c.strip() for c in lines[i].strip().strip("|").split("|")]
                if not all(re.fullmatch(r":?-{3,}:?", c) for c in cells):
                    rows.append(cells)
                i += 1
            out.append({"t": "table", "rows": rows})
            continue
        if re.match(r"^([-*]|\d+\.)\s+", s):
            items, i = _list(lines, i)
            out.append(items)
            continue
        buf = [s]
        i += 1
        while i < len(lines) and lines[i].strip() and not re.match(r"^(#{1,3}\s|>|\||([-*]|\d+\.)\s|```|!\[|---$)", lines[i].strip()):
            buf.append(lines[i].strip())
            i += 1
        out.append({"t": "p", "text": " ".join(buf)})
    return out


def _list(lines, i, base=None):
    """Список: [{"text", "num", "kids": [блоки]}]; вложенные списки и картинки внутри пункта — в kids."""
    first = re.match(r"^(\s*)([-*]|\d+\.)\s+", lines[i])
    indent = len(first.group(1)) if base is None else base
    kind = "ol" if first.group(2)[0].isdigit() else "ul"
    lst = {"t": kind, "items": [], "start": int(first.group(2)[:-1]) if kind == "ol" else 1}
    while i < len(lines):
        line = lines[i]
        if not line.strip():
            # пустая строка: список продолжается, если дальше пункт / вложение с отступом
            j = i + 1
            while j < len(lines) and not lines[j].strip():
                j += 1
            if j < len(lines) and (len(lines[j]) - len(lines[j].lstrip()) > indent or
                                   (len(lines[j]) - len(lines[j].lstrip()) == indent and
                                    re.match(r"^\s*([-*]|\d+\.)\s+", lines[j]))):
                i = j
                continue
            break
        ind = len(line) - len(line.lstrip())
        m = re.match(r"^(\s*)([-*]|\d+\.)\s+(.*)$", line)
        if m and ind == indent:
            lst["items"].append({"text": m.group(3), "kids": []})
            i += 1
            continue
        if ind > indent and lst["items"]:
            s = line.strip()
            item = lst["items"][-1]
            if re.match(r"^([-*]|\d+\.)\s+", s):
                sub, i = _list(lines, i, ind)
                item["kids"].append(sub)
                continue
            mi = IMG.match(s)
            if mi:
                item["kids"].append({"t": "img", "cap": mi.group(1), "key": mi.group(2)})
            elif s.startswith(">"):
                text = s[1:].strip()
                kind = "warn" if text.startswith("⚠") else "tip" if text.startswith("💡") else "star" if text.startswith("⭐") else "note"
                item["kids"].append({"t": "quote", "kind": kind, "text": text})
            elif s.startswith("```"):
                code = []
                i += 1
                while i < len(lines) and not lines[i].strip().startswith("```"):
                    code.append(lines[i].strip())
                    i += 1
                item["kids"].append({"t": "code", "text": "\n".join(code)})
            elif item["kids"]:
                item["kids"].append({"t": "p", "text": s})
            else:
                item["text"] += " " + s
            i += 1
            continue
        break
    return lst, i


# ------------------------------------------------------------------ PDF
CSS = """
@page { size: A4; margin: 15mm 14mm 16mm 14mm; @bottom-right { content: counter(page); } }
@page :first { @bottom-right { content: none; } }
body { font-family: "Segoe UI", Arial, sans-serif; font-size: 12pt; line-height: 1.5; color: #111; }
.cover { height: 250mm; display: flex; flex-direction: column; justify-content: center; }
.cover .kind { font-size: 13pt; color: #555; text-transform: uppercase; letter-spacing: .06em; }
.cover h1 { font-size: 30pt; line-height: 1.15; margin: 6pt 0 14pt; border: 0; }
.cover .who { font-size: 14pt; color: #333; }
.cover .date { margin-top: 30pt; font-size: 11pt; color: #777; }
.toc h2 { border: 0; }
.toc ol { font-size: 13pt; line-height: 1.8; }
h1 { font-size: 22pt; margin: 0 0 10pt; }
h2 { font-size: 17pt; margin: 22pt 0 8pt; padding: 6pt 10pt; background: #eef3fb; border-left: 6px solid #0a63d6;
     border-radius: 6px; break-after: avoid; }
h3 { font-size: 13.5pt; margin: 16pt 0 6pt; break-after: avoid; }
p { margin: 6pt 0; }
ol, ul { margin: 6pt 0 8pt; padding-left: 24pt; }
li { margin: 5pt 0; }
ol > li::marker { font-weight: 700; color: #0a63d6; }
code { font-family: "Segoe UI", Arial, sans-serif; font-weight: 600; background: #f0f2f5; border: 1px solid #d5d9de;
       padding: 0 4px; border-radius: 4px; white-space: nowrap; }
pre { font-family: Consolas, monospace; font-size: 10.5pt; background: #f4f5f7; border: 1px solid #ddd; border-radius: 6px;
      padding: 7pt 9pt; white-space: pre-wrap; break-inside: avoid; }
pre code { font-family: inherit; font-weight: 400; background: none; border: 0; padding: 0; white-space: pre-wrap; }
table { border-collapse: collapse; width: 100%; margin: 8pt 0; font-size: 11pt; }
th, td { border: 1px solid #c4c9cf; padding: 4pt 6pt; vertical-align: top; text-align: left; }
th { background: #eef0f3; }
tr { break-inside: avoid; }
figure { margin: 8pt 0 12pt; break-inside: avoid; text-align: center; }
figure img { max-width: 100%; border: 1px solid #c9ced6; border-radius: 6px; }
figcaption { font-size: 10.5pt; color: #555; margin-top: 3pt; }
.q { margin: 8pt 0; padding: 7pt 11pt; border-radius: 8px; break-inside: avoid; border-left: 6px solid; }
.q.note { background: #f3f6fa; border-color: #8a9bb0; }
.q.warn { background: #fdecea; border-color: #e0352b; }
.q.tip { background: #eaf7ee; border-color: #2e9e55; }
.q.star { background: #f3edfb; border-color: #8a4fd8; }
.brk { break-after: page; }
"""


def _inline_html(s: str) -> str:
    codes = []

    def keep(m):
        codes.append(f"<code>{html.escape(m.group(1))}</code>")
        return f"\x00{len(codes) - 1}\x00"
    t = html.escape(re.sub(r"`([^`]+)`", keep, s))
    t = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", t)
    return re.sub("\x00(\\d+)\x00", lambda m: codes[int(m.group(1))], t)


def _img_size(p: Path) -> tuple[int, int]:
    import struct
    try:
        with open(p, "rb") as f:
            head = f.read(24)
        return struct.unpack(">II", head[16:24])
    except (OSError, struct.error):
        return 1000, 600


def _img_mm(p: Path) -> float:
    """Ширина картинки на листе: экран 1100 px ≈ 175 мм (почти вся ширина), узкий кусок — поуже; высота — не больше
    95 мм, чтобы шаг и его снимок помещались на одну страницу."""
    w, h = _img_size(p)
    mm = min(178.0, w / 1.5 * 0.2)
    if mm * h / w > 95:
        mm = 95 * w / h
    return max(mm, 40.0)


def _block_html(b: dict, img_dir: Path) -> str:
    t = b["t"]
    if t in ("h1", "h2", "h3"):
        return f"<{t}>{_inline_html(b['text'])}</{t}>"
    if t == "p":
        return f"<p>{_inline_html(b['text'])}</p>"
    if t == "break":
        return '<div class="brk"></div>'
    if t == "code":
        return f"<pre><code>{html.escape(b['text'])}</code></pre>"
    if t == "quote":
        return f'<div class="q {b["kind"]}">{_inline_html(b["text"])}</div>'
    if t == "img":
        p = img_dir / f"{b['key']}.png"
        cap = f"<figcaption>{_inline_html(b['cap'])}</figcaption>" if b["cap"] else ""
        w_mm = _img_mm(p)
        return f'<figure><img src="{p.as_uri()}" style="width:{w_mm:.0f}mm">{cap}</figure>'
    if t == "table":
        rows = b["rows"]
        h = "".join(f"<th>{_inline_html(c)}</th>" for c in rows[0])
        body = "".join("<tr>" + "".join(f"<td>{_inline_html(c)}</td>" for c in r) + "</tr>" for r in rows[1:])
        return f"<table><tr>{h}</tr>{body}</table>"
    if t in ("ol", "ul"):
        start = f' start="{b["start"]}"' if t == "ol" and b["start"] != 1 else ""
        items = "".join("<li>" + _inline_html(it["text"]) + "".join(_block_html(k, img_dir) for k in it["kids"]) + "</li>"
                        for it in b["items"])
        return f"<{t}{start}>{items}</{t}>"
    return ""


def meta(blocks: list[dict]) -> dict:
    title = next((b["text"] for b in blocks if b["t"] == "h1"), "Инструкция")
    toc = [b["text"] for b in blocks if b["t"] == "h2"]
    return {"title": title, "toc": toc}


def sections(blocks: list[dict]) -> tuple[list[dict], list[list[dict]]]:
    """Вступление (до первого раздела) и разделы: каждый — заголовок ## и всё до следующего ##."""
    intro, secs = [], []
    for b in blocks:
        if b["t"] == "h1":
            continue
        if b["t"] == "h2":
            secs.append([b])
        elif secs:
            secs[-1].append(b)
        else:
            intro.append(b)
    return intro, secs


COVER_CSS = """
.cover { height: 262mm; display: flex; flex-direction: column; }
.cv-top { display: flex; justify-content: space-between; gap: 18mm; font-size: 11.5pt; line-height: 1.9; }
.cv-left { flex: 1; }
.cv-right { width: 78mm; }
.cv-cap { font-weight: 700; letter-spacing: .08em; }
.line { display: inline-block; border-bottom: 1px solid #222; min-width: 40mm; height: 1.25em; vertical-align: bottom; }
.line.w { min-width: 100%; display: block; }
.sub { display: block; font-size: 8.5pt; color: #666; line-height: 1.1; margin-top: 1pt; }
.cv-mid { flex: 1; display: flex; flex-direction: column; justify-content: center; text-align: center; padding: 0 6mm; }
.cv-kind { font-size: 14pt; font-weight: 700; letter-spacing: .12em; color: #333; }
.cv-title { font-size: 34pt; font-weight: 800; line-height: 1.1; margin: 10pt 0 6pt; color: #0a3e8a; }
.cv-purpose { font-size: 13.5pt; color: #222; margin: 6pt 0 14pt; line-height: 1.45; }
.cv-who { font-size: 12pt; color: #333; }
.cv-note { font-size: 10.5pt; color: #555; margin-top: 16pt; padding: 7pt 10pt; border: 1px dashed #b7bec8; border-radius: 6px; }
.cv-bottom { display: flex; justify-content: space-between; font-size: 10.5pt; color: #444; border-top: 1px solid #c9ced6; padding-top: 6pt; }
.toc-title { font-size: 20pt; font-weight: 800; margin: 0 0 10pt; }
.toc-row { display: flex; align-items: baseline; font-size: 12.5pt; line-height: 1.85; }
.toc-row .n { width: 9mm; font-weight: 700; color: #0a63d6; }
.toc-row .dots { flex: 1; border-bottom: 1.5px dotted #9aa3ad; margin: 0 6px; transform: translateY(-4px); }
.toc-row .pg { font-weight: 700; min-width: 8mm; text-align: right; }
.intro { margin-top: 14pt; }
h2.sec { break-before: page; margin-top: 0; }
h2 .num { color: #0a63d6; margin-right: 6pt; }
.cv-copy { margin: 14pt auto 0; max-width: 150mm; padding: 8pt 12pt; border-radius: 8px; text-align: center; font-size: 11pt; }
.cv-copy b.big { display: block; font-size: 17pt; letter-spacing: .14em; margin-bottom: 2pt; }
.cv-copy.main { border: 2px solid #0a63d6; background: #eef3fb; color: #0a3e8a; }
.cv-copy.copy { border: 3px solid #d32f2f; background: #fdecea; color: #a31515; }
table.sheet { font-size: 10.5pt; }
table.sheet td { height: 9mm; }
table.sheet th { text-align: center; vertical-align: middle; font-size: 9.5pt; }
table.sheet td:first-child { text-align: center; width: 8mm; color: #777; }
.sheet-note { font-size: 10.5pt; color: #444; margin: 4pt 0 8pt; }
"""

COPY_TEXT = {
    "main": ("ОСНОВНОЙ ЭКЗЕМПЛЯР", "Хранится в кабинете директора. Сотрудники расписываются об ознакомлении в листе "
                                  "ознакомления в конце этого экземпляра. Изменения вносятся только сюда."),
    "copy": ("КОПИЯ", "Для рабочего места. Ознакомление и изменения — только в основном экземпляре (кабинет "
                      "директора). Сверяйте версию: копия может быть устаревшей."),
}


def _footer_css(info: dict) -> str:
    left = ("Основной экземпляр" if info["variant"] == "main" else "КОПИЯ") + f" · версия инструкции {info['doc_version']}"
    return f'@page {{ @bottom-left {{ content: "{left}"; font-family: \"Segoe UI\", Arial, sans-serif; font-size: 8.5pt; color: #777; }} }}'


def _table(head: list[str], rows: list[list[str]], widths: list[str]) -> str:
    cols = "".join(f'<col style="width:{w}">' for w in widths)
    th = "".join(f"<th>{html.escape(h)}</th>" for h in head)
    body = "".join("<tr>" + "".join(f"<td>{_inline_html(c)}</td>" for c in r) + "</tr>" for r in rows)
    return f'<table class="sheet"><colgroup>{cols}</colgroup><tr>{th}</tr>{body}</table>'


CHANGES_HEAD = ["№", "Дата", "Раздел, страница", "Что изменено (кратко)", "Кто внёс, подпись",
                "Утверждено: подпись директора, дата / «не утверждено»", "В какой версии напечатано"]
CHANGES_W = ["9mm", "18mm", "20mm", "46mm", "24mm", "34mm", "20mm"]
HISTORY_HEAD = ["Версия", "Дата", "Что изменилось"]
READ_HEAD = ["№", "Фамилия, имя", "Должность", "Версия инструкции", "Дата", "Подпись"]
READ_W = ["9mm", "51mm", "38mm", "22mm", "24mm", "36mm"]


def tails(info: dict) -> list[str]:
    """Листы в конце: основной экземпляр — регистрация изменений и лист ознакомления, копия — только история версий."""
    return ["Лист регистрации изменений", "Лист ознакомления"] if info["variant"] == "main" else ["История версий"]


def _history_rows(info: dict, empty: int) -> list[list[str]]:
    return [list(h) for h in info["history"]] + [["", "", ""] for _ in range(empty)]


def tail_html(name: str, info: dict) -> str:
    full = f"«{info['kind']} — {info['title']}»"
    if name == "Лист регистрации изменений":
        return (f'<h2 class="sec">{name}</h2><p class="sheet-note">Сюда записывают изменения инструкции {full}, '
                "дописанные от руки. Изменение действует после подписи директора. При перепечатке утверждённые изменения "
                "входят в новую версию инструкции — её номер вписывают в последнюю колонку.</p>" +
                _table(CHANGES_HEAD, [[str(i), "", "", "", "", "", ""] for i in range(1, 11)], CHANGES_W) +
                '<h3 style="margin-top:14pt">История версий</h3>' +
                _table(HISTORY_HEAD, _history_rows(info, 2), ["22mm", "28mm", "130mm"]))
    if name == "История версий":
        return (f'<h2 class="sec">{name}</h2><p class="sheet-note">Действующая версия — в основном экземпляре (кабинет '
                f"директора). Если там версия новее, чем {info['doc_version']}, — эта копия устарела.</p>" +
                _table(HISTORY_HEAD, _history_rows(info, 4), ["22mm", "28mm", "130mm"]))
    return (f'<h2 class="sec">{name}</h2><p class="sheet-note">С инструкцией {full} ознакомлен(а), содержание понятно, '
            "обязуюсь работать в CRM по этой инструкции.</p>" +
            _table(READ_HEAD, [[str(i), "", "", "", "", ""] for i in range(1, 19)], READ_W))


def cover_html(info: dict) -> str:
    """Титульный лист: шапка «СТО / Утверждаю» с пустыми строками (заполнить от руки), развёрнутое название."""
    return f"""<div class="cover">
  <div class="cv-top">
    <div class="cv-left"><div class="cv-cap">СТО</div><span class="line w"></span><span class="sub">название СТО</span>
      <span class="line w" style="margin-top:6pt"></span><span class="sub">адрес</span></div>
    <div class="cv-right"><div class="cv-cap">УТВЕРЖДАЮ</div>
      <span class="line w"></span><span class="sub">должность</span>
      <span class="line" style="min-width:30mm"></span> / <span class="line" style="min-width:40mm"></span> /
      <span class="sub">подпись &nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp; фамилия, инициалы</span>
      «<span class="line" style="min-width:9mm"></span>» <span class="line" style="min-width:32mm"></span> 20<span class="line" style="min-width:9mm"></span> г.</div>
  </div>
  <div class="cv-mid">
    <div class="cv-kind">{html.escape(info["kind"].upper())}</div>
    <div class="cv-title">{html.escape(info["title"])}</div>
    <div class="cv-purpose">{_inline_html(info["purpose"])}</div>
    <div class="cv-who">Для кого: <b>{_inline_html(info["who"])}</b></div>
    <div class="cv-note">{_inline_html(info["note"])}</div>
    <div class="cv-copy {info["variant"]}"><b class="big">{COPY_TEXT[info["variant"]][0]}</b>{COPY_TEXT[info["variant"]][1]}</div>
  </div>
  <div class="cv-bottom"><span><b>Версия инструкции {html.escape(info["doc_version"])}</b> · изменений: {info["changes"]}
    · CRM {html.escape(info["version"])} · подготовлено {html.escape(info["date"])}</span>
    <span>{"Экземпляр" if info["variant"] == "main" else "Копия"} № <span class="line" style="min-width:14mm"></span></span></div>
</div><div class="brk"></div>"""


def _page(info: dict, parts: str) -> str:
    return (f'<!DOCTYPE html><html lang="ru"><head><meta charset="utf-8"><title>{html.escape(info["title"])}</title>'
            f"<style>{CSS}{COVER_CSS}{_footer_css(info)}</style></head><body>{parts}</body></html>")


def _sec_html(num: int, sec: list[dict], img_dir: Path) -> str:
    h = sec[0]
    return (f'<h2 class="sec"><span class="num">{num}.</span>{_inline_html(h["text"])}</h2>' +
            "\n".join(_block_html(b, img_dir) for b in sec[1:]))


def _toc_html(secs: list[list[dict]], intro: list[dict], img_dir: Path, pages: list[int] | None,
              tail_names: tuple = ()) -> str:
    names = [(f"{i}.", s[0]["text"]) for i, s in enumerate(secs, 1)] + [("", t) for t in tail_names]
    rows = "".join(f'<div class="toc-row"><span class="n">{n}</span><span>{_inline_html(t)}</span>'
                   f'<span class="dots"></span><span class="pg">{pages[k] if pages else "00"}</span></div>'
                   for k, (n, t) in enumerate(names))
    return (f'<div class="toc"><div class="toc-title">Содержание</div>{rows}</div>'
            f'<div class="intro">{"".join(_block_html(b, img_dir) for b in intro)}</div>')


def _print(page: str, pdf: Path):
    edge = next(e for e in EDGE if e.exists())
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
        h = Path(td) / "page.html"
        h.write_text(page, encoding="utf-8")
        pdf.parent.mkdir(parents=True, exist_ok=True)
        if pdf.exists():
            pdf.unlink()
        import time
        for attempt in range(4):   # компьютер под нагрузкой — Edge иногда не стартует с первого раза
            try:
                subprocess.run([str(edge), "--headless=new", "--disable-gpu", "--no-pdf-header-footer",
                                "--allow-file-access-from-files", f"--user-data-dir={Path(td) / f'edge{attempt}'}",
                                f"--print-to-pdf={pdf}", h.as_uri()], capture_output=True, timeout=300)
            except (OSError, subprocess.TimeoutExpired):   # Edge завис — следующая попытка
                pass
            if pdf.exists():
                break
            time.sleep(3)
        if not pdf.exists():
            raise RuntimeError(f"PDF не получился: {pdf}")


_COUNTS: dict = {}


def pdf_pages(pdf: Path) -> int:
    return len(re.findall(rb"/Type\s*/Page[^s]", pdf.read_bytes()))


def to_pdf(blocks: list[dict], img_dir: Path, pdf: Path, info: dict):
    """Каждый раздел — с новой страницы, в содержании — номера страниц. Чтобы их узнать, сначала печатаем отдельно
    титул + содержание и каждый раздел (раздел всегда с новой страницы — значит, страницы складываются)."""
    intro, secs = sections(blocks)
    cover = cover_html(info)
    names = tails(info)
    parts = [_sec_html(i, s, img_dir) for i, s in enumerate(secs, 1)] + [tail_html(n, info) for n in names]
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
        tmp = Path(td) / "count.pdf"
        _print(_page(info, cover + _toc_html(secs, intro, img_dir, None, names)), tmp)
        page = pdf_pages(tmp) + 1
        starts = []
        # страницы разделов у основного экземпляра и копии одинаковые — считаем один раз (сборка вдвое быстрее)
        key = (id(blocks), len(secs))
        counts = _COUNTS.get(key)
        if counts is None:
            counts = []
            for part in parts[:len(secs)]:
                _print(_page(info, part), tmp)
                counts.append(pdf_pages(tmp))
            _COUNTS[key] = counts
        for k, part in enumerate(parts):
            starts.append(page)
            if k < len(secs):
                page += counts[k]
            else:
                _print(_page(info, part), tmp)
                page += pdf_pages(tmp)
    body = cover + _toc_html(secs, intro, img_dir, starts, names) + "\n".join(parts)
    _print(_page(info, body), pdf)
    return starts


# ------------------------------------------------------------------ Word
def to_docx(blocks: list[dict], img_dir: Path, path: Path, info: dict):
    from docx import Document
    from docx.enum.section import WD_SECTION
    from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Cm, Pt, RGBColor

    doc = Document()
    sec = doc.sections[0]
    sec.page_height, sec.page_width = Cm(29.7), Cm(21.0)
    sec.left_margin = sec.right_margin = Cm(1.6)
    sec.top_margin, sec.bottom_margin = Cm(1.5), Cm(1.6)
    st = doc.styles["Normal"]
    st.font.name, st.font.size = "Segoe UI", Pt(12)
    st.element.rPr.rFonts.set(qn("w:eastAsia"), "Segoe UI")
    for name, size, color in (("Heading 1", 22, "111111"), ("Heading 2", 17, "0A63D6"), ("Heading 3", 13.5, "111111")):
        h = doc.styles[name]
        h.font.name, h.font.size, h.font.bold = "Segoe UI", Pt(size), True
        h.font.color.rgb = RGBColor.from_string(color)
        h.element.rPr.rFonts.set(qn("w:asciiTheme"), "")   # без темы — наш шрифт
    width = sec.page_width - sec.left_margin - sec.right_margin

    def runs(par, text, bold=False):
        for part in re.split(r"(\*\*.+?\*\*|`[^`]+`)", text):
            if not part:
                continue
            if part.startswith("**") and part.endswith("**"):
                runs(par, part[2:-2], True)
            elif part.startswith("`") and part.endswith("`"):
                r = par.add_run(part[1:-1])
                r.bold = True
                _shade(r, "EEF0F3")
            else:
                r = par.add_run(part)
                r.bold = bold or None

    def _shade(run, fill):
        rpr = run._element.get_or_add_rPr()
        sh = OxmlElement("w:shd")
        sh.set(qn("w:val"), "clear")
        sh.set(qn("w:color"), "auto")
        sh.set(qn("w:fill"), fill)
        rpr.append(sh)

    def cell_fill(cell, fill):
        tcpr = cell._element.get_or_add_tcPr()
        sh = OxmlElement("w:shd")
        sh.set(qn("w:val"), "clear")
        sh.set(qn("w:color"), "auto")
        sh.set(qn("w:fill"), fill)
        tcpr.append(sh)

    def picture(b, indent_cm=0.0):
        p = img_dir / f"{b['key']}.png"
        if not p.exists():
            doc.add_paragraph(f"[нет снимка {b['key']}]")
            return
        w = min(width - Cm(indent_cm), Cm(_img_mm(p) / 10))   # тот же размер, что в PDF
        par = doc.add_paragraph()
        par.alignment = WD_ALIGN_PARAGRAPH.CENTER
        par.add_run().add_picture(str(p), width=int(w))
        if b["cap"]:
            c = doc.add_paragraph()
            c.alignment = WD_ALIGN_PARAGRAPH.CENTER
            r = c.add_run(re.sub(r"[`*]", "", b["cap"]))
            r.italic, r.font.size = True, Pt(10)
            r.font.color.rgb = RGBColor(0x55, 0x55, 0x55)

    def block(b, level=0):
        t = b["t"]
        if t in ("h1", "h2", "h3"):
            doc.add_heading(re.sub(r"[`*]", "", b["text"]), int(t[1]))
        elif t == "p":
            par = doc.add_paragraph()
            par.paragraph_format.left_indent = Cm(0.9 * level)
            runs(par, b["text"])
        elif t == "break":
            doc.add_paragraph().add_run().add_break(WD_BREAK.PAGE)
        elif t == "code":
            for line in b["text"].splitlines():
                par = doc.add_paragraph()
                par.paragraph_format.left_indent = Cm(0.6 + 0.9 * level)
                par.paragraph_format.space_after = Pt(0)
                r = par.add_run(line)
                r.font.name, r.font.size = "Consolas", Pt(10.5)
        elif t == "quote":
            tbl = doc.add_table(rows=1, cols=1)
            fill = {"warn": "FDECEA", "tip": "EAF7EE", "star": "F3EDFB"}.get(b["kind"], "F3F6FA")
            c = tbl.rows[0].cells[0]
            cell_fill(c, fill)
            runs(c.paragraphs[0], b["text"])
            doc.add_paragraph().paragraph_format.space_after = Pt(0)
        elif t == "img":
            picture(b, 0.9 * level)
        elif t == "table":
            rows = b["rows"]
            tbl = doc.add_table(rows=len(rows), cols=len(rows[0]))
            tbl.style = "Table Grid"
            for ri, r in enumerate(rows):
                for ci, txt in enumerate(r[:len(rows[0])]):
                    cell = tbl.rows[ri].cells[ci]
                    runs(cell.paragraphs[0], txt, bold=ri == 0)
                    if ri == 0:
                        cell_fill(cell, "EEF0F3")
            doc.add_paragraph()
        elif t in ("ol", "ul"):
            for n, it in enumerate(b["items"], start=b.get("start", 1)):
                par = doc.add_paragraph()
                pf = par.paragraph_format
                pf.left_indent = Cm(0.9 * (level + 1))
                pf.first_line_indent = Cm(-0.7)
                pf.space_after = Pt(4)
                mark = f"{n}.\t" if t == "ol" else "•\t"
                r = par.add_run(mark)
                r.bold = True
                if t == "ol":
                    r.font.color.rgb = RGBColor(0x0A, 0x63, 0xD6)
                runs(par, it["text"])
                for k in it["kids"]:
                    block(k, level + 1)

    def field(par, code, placeholder=""):
        """Поле Word (номер страницы, содержание) — Word сам считает его при открытии / обновлении."""
        def el(tag, **attrs):
            e = OxmlElement(tag)
            for k, v in attrs.items():
                e.set(qn(k), v)
            return e
        r = par.add_run()
        r._r.append(el("w:fldChar", **{"w:fldCharType": "begin", "w:dirty": "true"}))
        r = par.add_run()
        it = el("w:instrText", **{"xml:space": "preserve"})
        it.text = f" {code} "
        r._r.append(it)
        r = par.add_run()
        r._r.append(el("w:fldChar", **{"w:fldCharType": "separate"}))
        par.add_run(placeholder)
        r = par.add_run()
        r._r.append(el("w:fldChar", **{"w:fldCharType": "end"}))

    def para(text="", size=None, bold=False, color=None, align=None, after=None, italic=False):
        p = doc.add_paragraph()
        if text:
            r = p.add_run(text)
            r.bold, r.italic = bold or None, italic or None
            if size:
                r.font.size = Pt(size)
            if color:
                r.font.color.rgb = RGBColor.from_string(color)
        if align is not None:
            p.alignment = align
        if after is not None:
            p.paragraph_format.space_after = Pt(after)
        return p

    intro, secs = sections(blocks)
    # ---- титульный лист: шапка «СТО / УТВЕРЖДАЮ» с пустыми строками
    top = doc.add_table(rows=1, cols=2)
    top.autofit = False
    lc, rc = top.rows[0].cells
    lc.width, rc.width = Cm(8.5), Cm(8.5)
    line = "_" * 34

    def cell_lines(cell, rows):
        cell.paragraphs[0].text = ""
        first = True
        for text, size, bold, color in rows:
            p = cell.paragraphs[0] if first else cell.add_paragraph()
            first = False
            p.paragraph_format.space_after = Pt(0)
            r = p.add_run(text)
            r.font.size, r.bold = Pt(size), bold or None
            if color:
                r.font.color.rgb = RGBColor.from_string(color)
    cell_lines(lc, [("СТО", 11, True, None), (line, 11, False, None), ("название СТО", 8, False, "666666"),
                    ("", 6, False, None), (line, 11, False, None), ("адрес", 8, False, "666666")])
    cell_lines(rc, [("УТВЕРЖДАЮ", 11, True, None), (line, 11, False, None), ("должность", 8, False, "666666"),
                    ("____________ / ____________________ /", 11, False, None),
                    ("подпись                    фамилия, инициалы", 8, False, "666666"),
                    ("«____» ________________ 20____ г.", 11, False, None)])
    for _ in range(6):
        para()
    para(info["kind"].upper(), 14, True, "333333", WD_ALIGN_PARAGRAPH.CENTER, 4)
    para(info["title"], 34, True, "0A3E8A", WD_ALIGN_PARAGRAPH.CENTER, 6)
    p = para(align=WD_ALIGN_PARAGRAPH.CENTER, after=10)
    runs(p, info["purpose"])
    p = para("Для кого: ", 12, False, "333333", WD_ALIGN_PARAGRAPH.CENTER, 14)
    r = p.add_run(info["who"])
    r.bold, r.font.size = True, Pt(12)
    note = doc.add_table(rows=1, cols=1)
    cell_fill(note.rows[0].cells[0], "F5F7FA")
    runs(note.rows[0].cells[0].paragraphs[0], info["note"])
    para(after=4)
    big, small = COPY_TEXT[info["variant"]]
    ban = doc.add_table(rows=1, cols=1)
    bc = ban.rows[0].cells[0]
    cell_fill(bc, "EEF3FB" if info["variant"] == "main" else "FDECEA")
    color = "0A3E8A" if info["variant"] == "main" else "A31515"
    p = bc.paragraphs[0]
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    r = p.add_run(big)
    r.bold, r.font.size, r.font.color.rgb = True, Pt(17), RGBColor.from_string(color)
    p = bc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    r = p.add_run(small)
    r.font.size, r.font.color.rgb = Pt(10.5), RGBColor.from_string(color)
    for _ in range(3):
        para()
    p = para(after=0)
    r = p.add_run(f"Версия инструкции {info['doc_version']}")
    r.bold, r.font.size = True, Pt(10)
    r = p.add_run(f" · изменений: {info['changes']} · CRM {info['version']} · подготовлено {info['date']}      "
                  f"{'Экземпляр' if info['variant'] == 'main' else 'Копия'} № ______")
    r.font.size = Pt(10)
    doc.add_paragraph().add_run().add_break(WD_BREAK.PAGE)
    # ---- содержание: поле Word (номера страниц считает сам Word)
    para("Содержание", 20, True, None, None, 8)
    field(doc.add_paragraph(), 'TOC \\o "2-2" \\h \\z', "Обновите содержание: правой кнопкой → «Обновить поле».")
    for b in intro:
        block(b)
    # ---- разделы: каждый с новой страницы, с номером
    for i, s in enumerate(secs, 1):
        h = doc.add_heading(f"{i}. " + re.sub(r"[`*]", "", s[0]["text"]), 2)
        h.paragraph_format.page_break_before = True
        for b in s[1:]:
            block(b)
    # ---- листы в конце: регистрация изменений и ознакомление (основной), история версий (копия)
    def sheet(head, rows, widths_mm, row_h=0.9):
        from docx.shared import Mm
        tbl = doc.add_table(rows=len(rows) + 1, cols=len(head))
        tbl.style = "Table Grid"
        tbl.autofit = False
        for ri in range(len(rows) + 1):
            row = tbl.rows[ri]
            if ri:
                from docx.enum.table import WD_ROW_HEIGHT_RULE
                row.height = Cm(row_h)
                row.height_rule = WD_ROW_HEIGHT_RULE.AT_LEAST
            for ci in range(len(head)):
                c = row.cells[ci]
                c.width = Mm(widths_mm[ci])
                txt = head[ci] if ri == 0 else rows[ri - 1][ci]
                c.paragraphs[0].text = ""
                rr = c.paragraphs[0].add_run(txt)
                rr.font.size = Pt(9 if ri == 0 else 10)
                rr.bold = ri == 0 or None
                if ri == 0:
                    cell_fill(c, "EEF0F3")
        para(after=4)

    def mm(ws):
        return [float(w.rstrip("mm")) for w in ws]
    full = f"«{info['kind']} — {info['title']}»"
    for name in tails(info):
        h = doc.add_heading(name, 2)
        h.paragraph_format.page_break_before = True
        if name == "Лист регистрации изменений":
            para(f"Сюда записывают изменения инструкции {full}, дописанные от руки. Изменение действует после подписи "
                 "директора. При перепечатке утверждённые изменения входят в новую версию инструкции — её номер вписывают "
                 "в последнюю колонку.", 10, after=6)
            sheet(CHANGES_HEAD, [[str(i), "", "", "", "", "", ""] for i in range(1, 11)], mm(CHANGES_W))
            doc.add_heading("История версий", 3)
            sheet(HISTORY_HEAD, _history_rows(info, 3), [22, 28, 130], 0.7)
        elif name == "История версий":
            para(f"Действующая версия — в основном экземпляре (кабинет директора). Если там версия новее, чем "
                 f"{info['doc_version']}, — эта копия устарела.", 10, after=6)
            sheet(HISTORY_HEAD, _history_rows(info, 4), [22, 28, 130], 0.7)
        else:
            para(f"С инструкцией {full} ознакомлен(а), содержание понятно, обязуюсь работать в CRM по этой инструкции.",
                 10, after=6)
            sheet(READ_HEAD, [[str(i), "", "", "", "", ""] for i in range(1, 19)], mm(READ_W))
    # ---- внизу: какой экземпляр и версия — слева, номер страницы — справа
    fp = sec.footer.paragraphs[0]
    from docx.enum.text import WD_TAB_ALIGNMENT
    from docx.shared import Inches
    ts = fp.paragraph_format.tab_stops   # у стиля «Нижний колонтитул» свои табуляции (по центру и справа) — убираем
    ts.add_tab_stop(Inches(3.25), WD_TAB_ALIGNMENT.CLEAR)
    ts.add_tab_stop(Inches(6.5), WD_TAB_ALIGNMENT.CLEAR)
    ts.add_tab_stop(width, WD_TAB_ALIGNMENT.RIGHT)
    r = fp.add_run(("Основной экземпляр" if info["variant"] == "main" else "КОПИЯ") +
                   f" · версия инструкции {info['doc_version']}\t")
    r.font.size, r.font.color.rgb = Pt(8.5), RGBColor(0x77, 0x77, 0x77)
    field(fp, "PAGE", "1")
    sec.different_first_page_header_footer = True   # на титуле номера нет
    path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(path))
    _word_update(path)


def _word_update(path: Path):
    """Если на компьютере есть Word — он сам проставляет номера страниц в содержании и сохраняет файл. Нет Word —
    содержание обновится, когда файл откроют (правой кнопкой → «Обновить поле»)."""
    ps = (f"$w=New-Object -ComObject Word.Application; $w.Visible=$false; $w.DisplayAlerts=0; "
          f"try {{ $d=$w.Documents.Open('{str(path)}'); $d.TablesOfContents | ForEach-Object {{ $_.Update() }}; "
          f"$d.Fields.Update() | Out-Null; $d.Save(); $d.Close() }} finally {{ $w.Quit() }}")
    try:
        subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, timeout=240)
    except Exception:
        pass
