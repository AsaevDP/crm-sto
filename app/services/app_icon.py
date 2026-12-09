"""Свой значок приложения (09.12.2026, брат): отдельно от логотипа СТО — значок на экране телефона (iPhone, Android)
и ярлык CRM на рабочем столе / в «Пуске» Windows.

«Настройки → Оформление → Значок приложения»: картинку обрезает до квадрата браузер (canvas) и присылает готовые
PNG 512 / 192 / 180 / 48 / 32 / 16 (без сторонних библиотек на сервере). Здесь: проверить, сохранить в
`<media>/appicon/<метка>/`, собрать .ico для Windows и поменять значок у ярлыков (у установленной CRM).
Метка в настройке `branding.app_icon`; пусто — стандартный синий «СТО»."""
import hashlib
import os
import shutil
import struct
from pathlib import Path

from ..config import DATA_DIR, MEDIA_DIR, PROD, ROOT

SIZES = (512, 192, 180, 48, 32, 16)
PNG_SIG = b"\x89PNG\r\n\x1a\n"
from ..config import APP_TITLE   # noqa: E402 — 10.12.2026: у версии Pro ярлыки «CRM СТО Pro»
SHORTCUTS = (f"{APP_TITLE}.url", f"{APP_TITLE} — открыть.url")


def folder() -> Path:
    return MEDIA_DIR / "appicon"


def png_size(data: bytes) -> tuple[int, int] | None:
    if not data.startswith(PNG_SIG) or data[12:16] != b"IHDR":
        return None
    return struct.unpack(">II", data[16:24])


def ico_from_pngs(pngs: list[tuple[int, bytes]]) -> bytes:
    head = struct.pack("<HHH", 0, 1, len(pngs))
    off = 6 + 16 * len(pngs)
    dirs, body = b"", b""
    for s, p in pngs:
        dirs += struct.pack("<BBBBHHII", s % 256, s % 256, 0, 0, 1, 32, len(p), off)
        off += len(p)
        body += p
    return head + dirs + body


def save(files: dict[int, bytes]) -> str:
    """{размер: PNG} → метка. Ошибка — ValueError с понятным текстом."""
    for s in SIZES:
        data = files.get(s)
        if not data or len(data) > 2 * 1024 * 1024:
            raise ValueError("Картинка не дошла — выберите её ещё раз")
        if png_size(data) != (s, s):
            raise ValueError("Картинка не того размера — выберите её ещё раз")
    tag = hashlib.sha1(b"".join(files[s] for s in SIZES)).hexdigest()[:10]
    d = folder() / tag
    d.mkdir(parents=True, exist_ok=True)
    for s in SIZES:
        (d / f"sto-{s}.png").write_bytes(files[s])
    (d / "crm.ico").write_bytes(ico_from_pngs([(s, files[s]) for s in (16, 32, 48, 512)]))   # 512 — для крупных значков
    return tag


def path_for(tag: str, name: str) -> Path | None:
    """Файл своего значка (или None — тогда стандартный)."""
    if not tag or not tag.isalnum():
        return None
    p = folder() / tag / name
    return p if p.exists() else None


def default_ico() -> Path:
    for p in (ROOT / "service" / "crm.ico", ROOT / "app" / "static" / "icons" / "favicon.ico"):
        if p.exists():
            return p
    return ROOT / "app" / "static" / "icons" / "favicon.ico"


def shortcut_files() -> list[Path]:
    if os.name != "nt":
        return []
    pub = Path(os.environ.get("PUBLIC", r"C:\Users\Public")) / "Desktop"
    menu = Path(os.environ.get("ProgramData", r"C:\ProgramData")) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / APP_TITLE
    return [p for p in (pub / SHORTCUTS[0], menu / SHORTCUTS[1]) if p.exists()]


def apply_shortcuts(tag: str) -> int:
    """Ярлыки установленной CRM (рабочий стол, «Пуск») — со своим значком или стандартным. Сколько поменяли.
    Значок кладём в папку данных под НОВЫМ именем — иначе Windows показывает старую картинку из своего запаса."""
    if not PROD:
        return 0
    files = shortcut_files()
    if not files:
        return 0
    src = path_for(tag, "crm.ico")
    if src:
        dst_dir = DATA_DIR / "icon"
        dst_dir.mkdir(parents=True, exist_ok=True)
        ico = dst_dir / f"crm-{tag}.ico"
        if not ico.exists():
            shutil.copy2(src, ico)
    else:
        ico = default_ico()
    changed = 0
    for f in files:
        try:
            raw = f.read_bytes().decode("latin-1")
            lines = [x for x in raw.splitlines() if not x.lower().startswith(("iconfile=", "iconindex="))]
            out = []
            for x in lines:
                out.append(x)
                if x.strip().lower() == "[internetshortcut]":
                    out += [f"IconFile={ico}", "IconIndex=0"]
            new = "\r\n".join(out) + "\r\n"
            if new != raw:
                f.write_bytes(new.encode("latin-1", errors="replace") if str(ico).isascii() else new.encode("mbcs"))
                changed += 1
        except OSError:
            continue
    if changed:
        try:
            import subprocess
            subprocess.run(["ie4uinit.exe", "-show"], capture_output=True, timeout=10)   # обновить картинки ярлыков
        except Exception:   # noqa: BLE001
            pass
    return changed
