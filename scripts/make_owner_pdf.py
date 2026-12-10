"""Инструкции владельца (docs/owner/*.md) → PDF для печати (10.12.2026).

Запуск:  .venv\\Scripts\\python scripts\\make_owner_pdf.py docs\\owner\\05-….md [ещё.md …] --out <папка>
Markdown переводится в простую страницу (заголовки, списки, таблицы, код, цитаты), PDF печатает Microsoft Edge
без окна (--headless --print-to-pdf) — он есть на любой Windows 10 / 11. Ничего из интернета не берётся.
"""
import html
import re
import subprocess
import sys
import tempfile
from pathlib import Path

EDGE = [Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
        Path(r"C:\Program Files\Microsoft\Edge\Application\msedge.exe")]

CSS = """
@page { size: A4; margin: 16mm 15mm 16mm 15mm; }
body { font-family: "Segoe UI", Arial, sans-serif; font-size: 10.5pt; line-height: 1.45; color: #111; }
h1 { font-size: 18pt; margin: 0 0 10pt; }
h2 { font-size: 13.5pt; margin: 16pt 0 6pt; padding-top: 4pt; border-top: 1px solid #ccc; break-after: avoid; }
h3 { font-size: 11.5pt; margin: 12pt 0 4pt; break-after: avoid; }
p { margin: 5pt 0; }
ul, ol { margin: 4pt 0 6pt; padding-left: 20pt; }
li { margin: 2pt 0; }
li.task { list-style: none; margin-left: -16pt; }
code { font-family: Consolas, "Courier New", monospace; font-size: 9.5pt; background: #f1f1f1; padding: 0 3px; border-radius: 3px; }
pre { font-family: Consolas, "Courier New", monospace; font-size: 9.5pt; background: #f4f4f4; border: 1px solid #ddd;
      border-radius: 5px; padding: 6pt 8pt; white-space: pre-wrap; break-inside: avoid; }
pre code { background: none; padding: 0; }
table { border-collapse: collapse; width: 100%; margin: 6pt 0; font-size: 9.5pt; break-inside: auto; }
th, td { border: 1px solid #bbb; padding: 3pt 5pt; vertical-align: top; text-align: left; }
th { background: #eee; }
tr { break-inside: avoid; }
blockquote { margin: 6pt 0; padding: 4pt 10pt; border-left: 4px solid #999; background: #f7f7f7; }
.foot { margin-top: 18pt; font-size: 8.5pt; color: #777; }
"""


def inline(s: str) -> str:
    codes = []

    def keep(m):
        codes.append(f"<code>{html.escape(m.group(1))}</code>")
        return f"\x00{len(codes) - 1}\x00"
    t = html.escape(re.sub(r"`([^`]+)`", keep, s))
    t = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", t)
    t = re.sub(r"(?<![\w*])\*(?!\s)(.+?)(?<!\s)\*(?![\w*])", r"<i>\1</i>", t)
    return re.sub("\x00(\\d+)\x00", lambda m: codes[int(m.group(1))], t)


def convert(md: str) -> str:
    lines = md.splitlines()
    out, i = [], 0
    stack: list[tuple[str, int]] = []   # открытые списки: (ul|ol, отступ)

    def close_lists(indent=-1):
        while stack and stack[-1][1] > indent:
            out.append(f"</li></{stack.pop()[0]}>")

    while i < len(lines):
        line = lines[i]
        if line.strip().startswith("```"):
            close_lists() if not line.startswith(" ") else None
            code = []
            i += 1
            while i < len(lines) and not lines[i].strip().startswith("```"):
                code.append(lines[i].strip("\n"))
                i += 1
            ind = min((len(c) - len(c.lstrip()) for c in code if c.strip()), default=0)
            out.append("<pre><code>" + html.escape("\n".join(c[ind:] for c in code)) + "</code></pre>")
            i += 1
            continue
        if not line.strip():
            i += 1
            continue
        m = re.match(r"^(#{1,3})\s+(.*)$", line)
        if m:
            close_lists()
            n = len(m.group(1))
            out.append(f"<h{n}>{inline(m.group(2))}</h{n}>")
            i += 1
            continue
        if line.startswith(">"):
            close_lists()
            buf = []
            while i < len(lines) and lines[i].startswith(">"):
                buf.append(lines[i][1:].strip())
                i += 1
            out.append("<blockquote>" + "<br>".join(inline(b) for b in buf) + "</blockquote>")
            continue
        if line.lstrip().startswith("|"):
            close_lists() if not line.startswith(" ") else None
            rows = []
            while i < len(lines) and lines[i].lstrip().startswith("|"):
                cells = [c.strip() for c in lines[i].strip().strip("|").split("|")]
                if not all(re.fullmatch(r":?-{3,}:?", c) for c in cells):
                    rows.append(cells)
                i += 1
            t = ["<table>"]
            for k, r in enumerate(rows):
                tag = "th" if k == 0 else "td"
                t.append("<tr>" + "".join(f"<{tag}>{inline(c)}</{tag}>" for c in r) + "</tr>")
            t.append("</table>")
            out.append("".join(t))
            continue
        m = re.match(r"^(\s*)([-*]|\d+\.)\s+(.*)$", line)
        if m:
            indent = len(m.group(1))
            kind = "ol" if m.group(2)[0].isdigit() else "ul"
            text = m.group(3)
            # продолжение пункта на следующих строках (с отступом, не новый пункт)
            i += 1
            while i < len(lines) and lines[i].strip() and lines[i].startswith(" " * (indent + 2)) \
                    and not re.match(r"^\s*([-*]|\d+\.)\s+", lines[i]) and not lines[i].strip().startswith(("```", "|")):
                text += " " + lines[i].strip()
                i += 1
            close_lists(indent)   # вложенные списки глубже этого пункта закончились
            if stack and stack[-1][1] == indent and stack[-1][0] != kind:
                close_lists(indent - 1)
            if stack and stack[-1][1] == indent:
                out.append("</li>")
            else:
                start = f' start="{m.group(2)[:-1]}"' if kind == "ol" and m.group(2) != "1." else ""
                out.append(f"<{kind}{start}>")
                stack.append((kind, indent))
            task = re.match(r"^\[( |x)\]\s+(.*)$", text)
            if task:
                out.append(f'<li class="task">{"☑" if task.group(1) == "x" else "☐"} {inline(task.group(2))}')
            else:
                out.append(f"<li>{inline(text)}")
            continue
        # абзац (внутри пункта списка — продолжение пункта)
        buf = [line.strip()]
        i += 1
        while i < len(lines) and lines[i].strip() and not re.match(r"^(#{1,3}\s|>|\s*\||\s*([-*]|\d+\.)\s|\s*```)", lines[i]):
            buf.append(lines[i].strip())
            i += 1
        if stack and line.startswith(" "):
            out.append("<p>" + inline(" ".join(buf)) + "</p>")
        else:
            close_lists()
            out.append("<p>" + inline(" ".join(buf)) + "</p>")
    close_lists()
    return "\n".join(out)


def render(md_path: Path, pdf_path: Path):
    md = md_path.read_text(encoding="utf-8")
    title = re.search(r"^#\s+(.*)$", md, flags=re.M).group(1)
    body = convert(md)
    page = (f'<!DOCTYPE html><html lang="ru"><head><meta charset="utf-8"><title>{html.escape(title)}</title>'
            f"<style>{CSS}</style></head><body>{body}"
            f'<div class="foot">CRM СТО · {html.escape(md_path.name)}</div></body></html>')
    edge = next((e for e in EDGE if e.exists()), None)
    if not edge:
        sys.exit("Нет Microsoft Edge — PDF не сделать")
    with tempfile.TemporaryDirectory() as td:
        h = Path(td) / "page.html"
        h.write_text(page, encoding="utf-8")
        pdf_path.parent.mkdir(parents=True, exist_ok=True)
        r = subprocess.run([str(edge), "--headless=new", "--disable-gpu", "--no-pdf-header-footer",
                            f"--user-data-dir={Path(td) / 'edge'}", f"--print-to-pdf={pdf_path}", h.as_uri()],
                           capture_output=True, timeout=180)
        if not pdf_path.exists():
            sys.exit(f"PDF не получился: {r.stderr.decode('utf-8', 'replace')[-800:]}")
        (pdf_path.with_suffix(".html")).write_text(page, encoding="utf-8") if "--html" in sys.argv else None
    print("PDF:", pdf_path)


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    out = Path(sys.argv[sys.argv.index("--out") + 1]) if "--out" in sys.argv else None
    files = [Path(a) for a in args if a.endswith(".md")]
    for f in files:
        name = re.sub(r"^Инструкция владельца\. ", "", re.search(r"^#\s+(.*)$", f.read_text(encoding="utf-8"), flags=re.M).group(1))
        name = re.sub(r'[\\/:*?"<>|]', "", name).replace(". ", " — ", 1)
        render(f, (out or f.parent) / f"{name}.pdf")
