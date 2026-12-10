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


def to_pdf(blocks: list[dict], img_dir: Path, pdf: Path, kind: str, who: str, date: str):
    m = meta(blocks)
    body = [b for b in blocks if b["t"] != "h1"]
    cover = (f'<div class="cover"><div class="kind">{html.escape(kind)}</div><h1>{html.escape(m["title"])}</h1>'
             f'<div class="who">{_inline_html(who)}</div><div class="date">CRM СТО · {html.escape(date)}</div></div>'
             '<div class="brk"></div>')
    toc = ('<div class="toc"><h2>Содержание</h2><ol>' + "".join(f"<li>{_inline_html(x)}</li>" for x in m["toc"]) +
           '</ol></div><div class="brk"></div>') if len(m["toc"]) > 2 else ""
    page = (f'<!DOCTYPE html><html lang="ru"><head><meta charset="utf-8"><title>{html.escape(m["title"])}</title>'
            f"<style>{CSS}</style></head><body>{cover}{toc}" + "\n".join(_block_html(b, img_dir) for b in body) +
            "</body></html>")
    edge = next(e for e in EDGE if e.exists())
    with tempfile.TemporaryDirectory() as td:
        h = Path(td) / "page.html"
        h.write_text(page, encoding="utf-8")
        pdf.parent.mkdir(parents=True, exist_ok=True)
        if pdf.exists():
            pdf.unlink()
        subprocess.run([str(edge), "--headless=new", "--disable-gpu", "--no-pdf-header-footer",
                        "--allow-file-access-from-files", f"--user-data-dir={Path(td) / 'edge'}",
                        f"--print-to-pdf={pdf}", h.as_uri()], capture_output=True, timeout=300)
        if not pdf.exists():
            raise RuntimeError(f"PDF не получился: {pdf}")
        (Path(td) / "page.html").replace(pdf.with_suffix(".html")) if False else None


# ------------------------------------------------------------------ Word
def to_docx(blocks: list[dict], img_dir: Path, path: Path, kind: str, who: str, date: str):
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

    m = meta(blocks)
    # титульный лист
    for _ in range(8):
        doc.add_paragraph()
    p = doc.add_paragraph()
    r = p.add_run(kind.upper())
    r.font.size, r.font.color.rgb = Pt(13), RGBColor(0x55, 0x55, 0x55)
    p = doc.add_paragraph()
    r = p.add_run(m["title"])
    r.bold, r.font.size = True, Pt(30)
    p = doc.add_paragraph()
    runs(p, who)
    p = doc.add_paragraph()
    r = p.add_run(f"CRM СТО · {date}")
    r.font.size, r.font.color.rgb = Pt(11), RGBColor(0x77, 0x77, 0x77)
    doc.add_paragraph().add_run().add_break(WD_BREAK.PAGE)
    if len(m["toc"]) > 2:
        doc.add_heading("Содержание", 2)
        for n, x in enumerate(m["toc"], 1):
            par = doc.add_paragraph()
            runs(par, f"{n}. {x}")
        doc.add_paragraph().add_run().add_break(WD_BREAK.PAGE)
    for b in blocks:
        if b["t"] != "h1":
            block(b)
    path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(path))
