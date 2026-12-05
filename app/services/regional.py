"""Страна и форматы (05.12.2026, брат): телефон, госномер, валюта — по настройке «Настройки → Страна и форматы».

По умолчанию — Украина (как было). Язык CRM не меняется — всегда русский.

- Текущие значения держим в памяти процесса (`CFG`): читаются при запуске (`load`) и сразу после сохранения настройки.
  Функции ниже вызываются без базы — из шаблонов, поиска, приёмки.
- Телефон храним цифрами с кодом страны (как раньше, 380671234567). Свой номер можно вводить без кода; иностранный —
  с «+» или «00» (например +48 512 345 678) — хранится как ввели, показывается по правилам его страны.
- Госномер храним как раньше (латиница, похожая на кириллицу, → кириллица: «AA1234BC» = «АА 1234 ВС», поиск в любом виде).
  Показываем по маскам выбранной страны; номер с латинскими буквами (иностранный) — латиницей.
- Валюта: в экранах, документах, сообщениях и Excel значок «₴» (и «грн») меняется на выбранный при выдаче страницы
  (`swap`, `CurrencyMiddleware`, `patch_openpyxl`). Суммы НЕ пересчитываются — меняется только подпись.
"""
import re

from . import countries as cn

SETTING = "locale"
CFG: dict = cn.preset("UA")

_LAT2CYR = str.maketrans("ABCEHIKMOPTXY", "АВСЕНІКМОРТХУ")
_CYR2LAT = str.maketrans("АВСЕНІКМОРТХУ", "ABCEHIKMOPTXY")
_GRN = re.compile(r"(?<![А-Яа-яЁёІіЇїЄє])грн(?![А-Яа-яЁёІіЇїЄє])")


# ---------------------------------------------------------------- настройка
def clean(v: dict) -> dict:
    """Проверить и дополнить значения (из формы или из базы). Пустое — из пресета страны."""
    base = cn.preset((v or {}).get("country") or "UA")
    out = dict(base)
    for k in base:
        x = (v or {}).get(k)
        if x not in (None, ""):
            out[k] = x
    out["dial"] = re.sub(r"\D", "", str(out["dial"]))[:4] or base["dial"]
    out["trunk"] = re.sub(r"\D", "", str(out["trunk"]))[:3]
    try:
        out["nlen"] = max(4, min(int(out["nlen"]), 13))
    except (TypeError, ValueError):
        out["nlen"] = base["nlen"]
    if str(out["group"]).count("X") != out["nlen"]:
        out["group"] = cn.GROUP_BY_LEN.get(out["nlen"], "X" * out["nlen"])
    if str(out["disp"]).count("X") != len(out["dial"]) + out["nlen"]:
        out["disp"] = "+" + "X" * len(out["dial"]) + " " + out["group"]
    s = re.sub(r"\D", "", str(out["sample"]))
    out["sample"] = s if len(s) == out["nlen"] else "".join(str((i + 1) % 10) for i in range(out["nlen"]))
    out["plate_masks"] = "|".join(m.strip().upper() for m in re.split(r"[|\n,;]", str(out["plate_masks"]))
                                  if m.strip() and re.fullmatch(r"[A9 \-]+", m.strip().upper()))
    out["plate_example"] = str(out["plate_example"]).strip()[:20]
    out["plate_alpha"] = "cyr" if out["plate_alpha"] == "cyr" else "lat"
    out["cur"] = str(out["cur"]).strip().upper()[:3] or base["cur"]
    out["cur_sym"] = str(out["cur_sym"]).strip()[:6] or out["cur"]
    out["cur_name"] = str(out["cur_name"]).strip()[:20] or out["cur"]
    return out


def load(db, branch_id=None) -> dict:
    """Прочитать настройку в память (при запуске и после сохранения)."""
    from sqlalchemy import select
    from ..models import Branch
    from . import settings as st
    if branch_id is None:
        branch_id = db.scalar(select(Branch.id).order_by(Branch.created_at))
    raw = st.get(db, branch_id, SETTING) if branch_id else {}
    CFG.clear()
    CFG.update(clean(raw))
    return CFG


def save(db, branch_id, value: dict) -> dict:
    from . import settings as st
    v = clean(value)
    st.put(db, branch_id, SETTING, v)
    CFG.clear()
    CFG.update(v)
    return v


def reset():
    """Украина (для тестов)."""
    CFG.clear()
    CFG.update(cn.preset("UA"))


# ---------------------------------------------------------------- телефон
def _fill(pattern: str, digits: str) -> str:
    it = iter(digits)
    return "".join(next(it) if ch == "X" else ch for ch in pattern)


def norm_phone(s: str) -> str:
    """Только цифры с кодом страны. Свой номер — в любом виде (0671234567 / 671234567 / 380… / +38 (067)…);
    чужой — с «+» или «00» в начале (+48 512 345 678) — как ввели."""
    raw = (s or "").strip()
    d = re.sub(r"\D", "", raw)
    if not d:
        return ""
    dial, trunk, n = CFG["dial"], CFG["trunk"], CFG["nlen"]
    if raw.startswith("+"):
        return d
    if d.startswith("00") and len(d) > 8:
        return d[2:]
    if d.startswith(dial) and len(d) == len(dial) + n:
        return d
    if trunk and d.startswith(trunk) and len(d) == len(trunk) + n:
        return dial + d[len(trunk):]
    if len(d) == n and not (trunk and d.startswith(trunk)):
        return dial + d
    for k in range(1, len(dial)):                       # «80671234567» → 380… (код набрали не целиком)
        if len(d) == len(dial) - k + n and d.startswith(dial[k:]):
            return dial[:k] + d
    return d


def phone_ok(d: str) -> bool:
    """Полный номер (после norm_phone)? Свой — код + все цифры; чужой — от 8 до 15 цифр."""
    d = d or ""
    if d.startswith(CFG["dial"]) and len(d) == len(CFG["dial"]) + CFG["nlen"]:
        return True
    return 8 <= len(d) <= 15 and not d.startswith(CFG["dial"]) and bool(cn.by_dial(d))


def phone_key(q: str) -> str:
    """Кусок для поиска «содержит»: цифры без кода страны и без префикса (+380 63 12… и 063 12… → 6312…)."""
    d = re.sub(r"\D", "", q or "")
    dial, trunk = CFG["dial"], CFG["trunk"]
    for k in range(len(dial)):
        p = dial[k:]
        if len(p) >= 2 and d.startswith(p) and len(d) > len(p) + 1:
            return d[len(p):]
    return d[len(trunk):] if trunk and d.startswith(trunk) and len(d) > len(trunk) + 1 else d


def fmt_phone(d: str) -> str:
    """380671234567 → «+38 067 123 45 67»; чужой номер — по правилам его страны."""
    d = re.sub(r"\D", "", d or "")
    if not d:
        return ""
    if d.startswith(CFG["dial"]) and len(d) == len(CFG["dial"]) + CFG["nlen"]:
        return _fill(CFG["disp"], d)
    c = cn.by_dial(d)
    if c and len(d) == len(c["dial"]) + c["nlen"]:
        p = cn.preset(c["iso"])
        return _fill(p["disp"], d)
    if c:
        rest = d[len(c["dial"]):]
        return f"+{c['dial']} " + " ".join(rest[i:i + 3] for i in range(0, len(rest), 3))
    return f"+{d}"


def phone_example() -> str:
    """Образец для поля «Телефон»: как набирают внутри страны (067 123 45 67)."""
    return (CFG["trunk"] + " " if len(CFG["trunk"]) > 1 else CFG["trunk"]) + _fill(CFG["group"], CFG["sample"])


def phone_hint() -> str:
    return f"Номер телефона: {CFG['nlen']} цифр{'ы' if CFG['nlen'] in (2, 3, 4) else ''} без кода, например " \
           f"{phone_example()}; иностранный — с «+» и кодом страны"


# ---------------------------------------------------------------- госномер
def norm_plate(s: str) -> str:
    """Для хранения и поиска: без пробелов и «-», заглавные, похожая латиница → кириллица."""
    return re.sub(r"[\s\-]", "", (s or "").upper()).translate(_LAT2CYR)


def _mask_re(mask: str):
    body = "".join("[^\\W\\d_]" if ch == "A" else "\\d" for ch in mask if ch in "A9")
    return re.compile(body + r"\Z")


def fmt_plate(p: str) -> str:
    """Как показывать: по маске страны (АА1234ВС → АА 1234 ВС), иностранный (есть латиница) — латиницей."""
    p = (p or "").strip()
    if not p:
        return ""
    if CFG["plate_alpha"] != "cyr" or re.search(r"[A-Z]", p):
        p = p.translate(_CYR2LAT)
    compact = re.sub(r"[\s\-]", "", p)
    # сначала виды своей страны, потом — других (машина из-за границы: «AA1234BC» → «AA 1234 BC»)
    own = [m for m in CFG["plate_masks"].split("|") if m]
    other = [m for c in cn.PLATE.values() for m in (c.get("masks") or "").split("|") if m and m not in own]
    for mask in own + other:
        if _mask_re(mask).match(compact):
            it = iter(compact)
            return "".join(next(it) if ch in "A9" else ch for ch in mask)
    return p


def plate_example() -> str:
    return CFG["plate_example"] or "номер как на машине"


# ---------------------------------------------------------------- валюта
def cur() -> str:
    return CFG["cur_sym"]


def cur_name() -> str:
    return CFG["cur_name"]


def changed() -> bool:
    return CFG["cur_sym"] != "₴" or CFG["cur_name"] != "грн"


def swap(text: str) -> str:
    """«₴» и «грн» в готовом тексте → выбранная валюта (если валюта не гривна)."""
    if not text or not changed():
        return text
    text = text.replace("₴", CFG["cur_sym"])
    return _GRN.sub(CFG["cur_name"], text)


def money(x) -> str:
    """12345.5 → «12 345,50 €»."""
    from ..web import money_fmt
    return f"{money_fmt(x)} {cur()}"


class CurrencyMiddleware:
    """Меняет «₴» в ответах (страницы, сообщения, JSON, CSV) на выбранную валюту. Гривна — ничего не делает."""
    TYPES = (b"text/", b"application/json", b"application/javascript")

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or not changed() or scope.get("path", "").startswith(("/static", "/media")):
            return await self.app(scope, receive, send)
        start: dict = {}
        chunks: list[bytes] = []

        async def _send(msg):
            if msg["type"] not in ("http.response.start", "http.response.body"):
                return await send(msg)          # служебные сообщения (напр. http.response.debug в тестах)
            if msg["type"] == "http.response.start":
                ctype = dict(msg.get("headers") or []).get(b"content-type", b"")
                if not ctype.startswith(self.TYPES):
                    start["pass"] = True
                    return await send(msg)
                start["msg"] = msg
                return
            if start.get("pass"):
                return await send(msg)
            chunks.append(msg.get("body", b""))
            if msg.get("more_body"):
                return
            body = swap(b"".join(chunks).decode("utf-8", "replace")).encode("utf-8")
            m = start["msg"]
            m["headers"] = [(k, v) for k, v in m.get("headers") or [] if k != b"content-length"] + \
                [(b"content-length", str(len(body)).encode())]
            await send(m)
            await send({"type": "http.response.body", "body": body})

        return await self.app(scope, receive, _send)


def patch_openpyxl():
    """Excel (выгрузки и архивы): перед сохранением «₴»/«грн» в текстовых ячейках → выбранная валюта."""
    try:
        from openpyxl.workbook.workbook import Workbook
    except ImportError:
        return
    if getattr(Workbook.save, "_cur_patched", False):
        return
    orig = Workbook.save

    def save(self, filename):
        if changed():
            for ws in self.worksheets:
                for row in ws.iter_rows():
                    for c in row:
                        if isinstance(c.value, str) and ("₴" in c.value or "грн" in c.value):
                            c.value = swap(c.value)
                ws.title = swap(ws.title)
        return orig(self, filename)

    save._cur_patched = True
    Workbook.save = save
