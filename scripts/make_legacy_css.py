"""Цвета для старых браузеров (09.12.2026, брат: старые телефоны и Windows 7/8).

Оформление CRM смешивает цвета функцией color-mix() — её не знают Chrome 109 (последний для Windows 7/8), Safari
до iOS 16.2, старые Android. В них плитки, полоски и подсветка теряли цвет. Этот скрипт читает app.css и layout.css
и пишет app/static/css/legacy.css: те же правила с уже посчитанными обычными цветами, внутри
`@supports not (color: color-mix(...))` — срабатывает ТОЛЬКО в старом браузере, новым ничего не меняет.

Цвета, которые задаются у самого элемента (--tc: var(--red) у плитки, --rim у окошка и т. п.), раскладываются по
палитре: «если у элемента или его родителя --tc = красный → такой цвет». Неизвестный — серый.
Запуск: python scripts/make_legacy_css.py  (тест tests/test_legacy_css.py проверяет, что файл свежий).
Тёмная тема в старом браузере — с цветами светлой (приблизительно, но читаемо)."""
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CSS = ROOT / "app" / "static" / "css"
SOURCES = ("app.css", "layout.css")
OUT = CSS / "legacy.css"
NAMED = {"transparent": (0, 0, 0, 0.0), "white": (255, 255, 255, 1.0), "black": (0, 0, 0, 1.0),
         "currentcolor": (60, 60, 67, 1.0)}
GRAY = (142, 142, 147, 1.0)


# ---------------------------------------------------------------- разбор CSS (простой, под наш код)
def strip_comments(t: str) -> str:
    return re.sub(r"/\*.*?\*/", "", t, flags=re.S)


def blocks(t: str, i: int = 0, end: int | None = None):
    """(prelude, body_start, body_end) верхнего уровня."""
    end = len(t) if end is None else end
    while i < end:
        j = t.find("{", i, end)
        if j < 0:
            return
        k = t.find(";", i, j)
        if k >= 0 and t[i:k].strip().startswith("@"):   # @import / @charset
            i = k + 1
            continue
        depth, m = 1, j + 1
        while m < end and depth:
            if t[m] == "{":
                depth += 1
            elif t[m] == "}":
                depth -= 1
            m += 1
        yield t[i:j].strip(), j + 1, m - 1
        i = m


def decls(body: str):
    out, depth, cur = [], 0, ""
    for ch in body:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        if ch == ";" and depth == 0:
            out.append(cur)
            cur = ""
        else:
            cur += ch
    out.append(cur)
    res = []
    for d in out:
        if ":" in d:
            p, v = d.split(":", 1)
            res.append((p.strip(), v.strip()))
    return res


def split_top(s: str, sep: str = ","):
    out, depth, cur = [], 0, ""
    for ch in s:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        if ch == sep and depth == 0:
            out.append(cur)
            cur = ""
        else:
            cur += ch
    out.append(cur)
    return [x.strip() for x in out]


# ---------------------------------------------------------------- цвета
def parse_hex(h: str):
    h = h.lstrip("#")
    if len(h) in (3, 4):
        h = "".join(c * 2 for c in h)
    r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    a = int(h[6:8], 16) / 255 if len(h) == 8 else 1.0
    return (r, g, b, a)


class Unknown(Exception):
    pass


def color(expr: str, env: dict):
    e = expr.strip()
    low = e.lower()
    if low in NAMED:
        return NAMED[low]
    if e.startswith("#"):
        return parse_hex(e)
    m = re.fullmatch(r"rgba?\((.*)\)", e, re.S)
    if m:
        parts = [p for p in re.split(r"[\s,/]+", m.group(1).strip()) if p]
        r, g, b = (float(x) for x in parts[:3])
        a = parts[3] if len(parts) > 3 else "1"
        a = float(a[:-1]) / 100 if a.endswith("%") else float(a)
        return (r, g, b, a)
    m = re.fullmatch(r"var\(\s*--([\w-]+)\s*(?:,(.*))?\)", e, re.S)
    if m:
        name, fb = m.group(1), m.group(2)
        if name in env:
            return color(env[name], env)
        if fb:
            return color(fb, env)
        raise Unknown(name)
    if low.startswith("color-mix("):
        return mix(e, env)
    raise Unknown(e)


def mix(e: str, env: dict):
    inner = e[e.index("(") + 1:e.rindex(")")]
    args = split_top(inner)
    space, a1, a2 = args[0], args[1], args[2]
    if "srgb" not in space:
        raise Unknown(space)

    def part(a):
        m = re.search(r"(?:^|\s)(\d+(?:\.\d+)?)%\s*$", a) or re.match(r"^\s*(\d+(?:\.\d+)?)%\s+", a)
        if m:
            p = float(m.group(1)) / 100
            c = (a[:m.start()] + a[m.end():]).strip()
            return color(c, env), p
        return color(a, env), None
    (c1, p1), (c2, p2) = part(a1), part(a2)
    if p1 is None and p2 is None:
        p1 = p2 = 0.5
    elif p1 is None:
        p1 = 1 - p2
    elif p2 is None:
        p2 = 1 - p1
    s = p1 + p2
    p1, p2 = p1 / s, p2 / s
    a = c1[3] * p1 + c2[3] * p2
    if a <= 0:
        return (0, 0, 0, 0.0)
    rgb = tuple((c1[i] * c1[3] * p1 + c2[i] * c2[3] * p2) / a for i in range(3))
    return (*rgb, a)


def css_color(c) -> str:
    r, g, b, a = (round(c[0]), round(c[1]), round(c[2]), round(c[3], 3))
    return f"rgb({r},{g},{b})" if a >= 0.999 else f"rgba({r},{g},{b},{a})"


def replace_mixes(value: str, env: dict) -> str:
    """Все color-mix(...) в значении → посчитанный цвет (вложенные — изнутри)."""
    while "color-mix(" in value:
        i = value.rfind("color-mix(")
        depth, j = 0, i
        while j < len(value):
            if value[j] == "(":
                depth += 1
            elif value[j] == ")":
                depth -= 1
                if depth == 0:
                    break
            j += 1
        value = value[:i] + css_color(mix(value[i:j + 1], env)) + value[j + 1:]
    return value


# ---------------------------------------------------------------- сборка
def palette(text: str) -> dict:
    for pre, b, e in blocks(text):
        if pre == ":root":
            env = {p[2:]: v for p, v in decls(text[b:e]) if p.startswith("--")}
            return env
    return {}


def per_element_sources(texts: list[str], pal_colors: list[str]) -> dict:
    """{переменная: {цвет: [селекторы, которые её так задают]}} — из правил CSS (.rim-red { --rim: var(--red) })."""
    out: dict = {}

    def walk(t, i=0, end=None):
        for pre, b, e in blocks(t, i, end):
            if pre.startswith("@media") or pre.startswith("@supports"):
                walk(t, b, e)
                continue
            if pre.startswith("@"):
                continue
            for p, v in decls(t[b:e]):
                m = re.fullmatch(r"var\(--([\w-]+)\)", v)
                if p.startswith("--") and m and m.group(1) in pal_colors and pre.strip() != ":root":
                    out.setdefault(p[2:], {}).setdefault(m.group(1), []).append(pre)
    for t in texts:
        walk(t)
    return out


def with_is(selector: str, cond: str) -> str:
    """К каждому селектору списка добавить :is(cond) (до псевдоэлемента ::before / ::after)."""
    res = []
    for s in split_top(selector):
        m = re.search(r"::?(before|after|placeholder|marker|selection)\b.*$", s)
        if m:
            res.append(s[:m.start()] + f":is({cond})" + s[m.start():])
        else:
            res.append(s + f":is({cond})")
    return ", ".join(res)


def build() -> str:
    texts = [strip_comments((CSS / f).read_text(encoding="utf-8")) for f in SOURCES]
    pal = palette(texts[0])
    colors = [k for k, v in pal.items() if re.fullmatch(r"#[0-9a-fA-F]{3,8}", v.strip())
              and k not in ("bg", "surface", "surface-2", "seg-on", "text")]
    srcs = per_element_sources(texts, colors)
    lines, skipped = [], []

    def emit(sel, prop, val, media):
        rule = f"{sel} {{ {prop}: {val}; }}"
        lines.append((media, rule))

    def handle(sel, body, media):
        for prop, val in decls(body):
            if "color-mix(" not in val or prop.startswith("--"):
                continue
            used = list(dict.fromkeys(re.findall(r"var\(--([\w-]+)", val)))   # порядок как в тексте — файл одинаковый
            local = [v for v in used if v not in pal or v == "accent"]
            env = dict(pal)
            try:
                if not local:
                    emit(sel, prop, replace_mixes(val, env), media)
                    continue
                var = local[0]
                base = dict(env)
                base[var] = env.get(var, "#8e8e93") if var != "accent" else env["blue"]
                emit(sel, prop, replace_mixes(val, base), media)
                for c in colors:
                    conds = []
                    for sp in ("", " "):
                        a = f'[style*="--{var}:{sp}var(--{c})"]'
                        conds += [a, f"{a} *"]
                    for s in srcs.get(var, {}).get(c, []):
                        for one in split_top(s):
                            conds += [one, f"{one} *"]
                    env_c = dict(env)
                    env_c[var] = env[c]
                    emit(with_is(sel, ", ".join(conds)), prop, replace_mixes(val, env_c), media)
            except (Unknown, ValueError, IndexError) as e:
                skipped.append(f"{sel} {{ {prop}: {val} }} — {e}")

    def walk(t, i=0, end=None, media=""):
        for pre, b, e in blocks(t, i, end):
            if pre.startswith("@media"):
                walk(t, b, e, pre)
            elif pre.startswith("@"):
                continue   # @keyframes, @supports, @property — без изменений (анимации не важны)
            else:
                handle(pre, t[b:e], media)
    for t in texts:
        walk(t)

    out = ["/* СОЗДАН АВТОМАТИЧЕСКИ: scripts/make_legacy_css.py — не править руками.",
           "   Цвета для старых браузеров (без color-mix): Chrome 109 на Windows 7/8, iOS до 16.2, старые Android. */",
           "@supports not (color: color-mix(in srgb, red 50%, blue)) {"]
    cur = None
    for media, rule in lines:
        if media != cur:
            if cur:
                out.append("}")
            if media:
                out.append(media + " {")
            cur = media
        out.append(rule)
    if cur:
        out.append("}")
    out.append("}")
    if skipped:
        print("Не посчитано (оставлено как есть):", len(skipped), file=sys.stderr)
        for s in skipped[:20]:
            print("  ", s, file=sys.stderr)
    return "\n".join(out) + "\n"


if __name__ == "__main__":
    text = build()
    OUT.write_text(text, encoding="utf-8")
    print(OUT, len(text.splitlines()), "строк")
