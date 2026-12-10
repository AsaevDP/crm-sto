"""«Подключить телефон или компьютер» (09.12.2026, брат: телефоны, сертификаты, значок на экран).

- `/settings/connect` (админ, «Настройки»): QR-код с адресом CRM в Wi-Fi СТО — навести камеру телефона.
- `/connect` (без входа — телефон ещё не вошёл): по телефону сама показывает шаги для iPhone / Android / компьютера:
  у версии с шифрованием — скачать и поставить сертификат СТО, потом значок на экран; без шифрования — сразу значок.
- `/connect/sto.mobileconfig` (iPhone) и `/connect/crm-sto.crt` (Android, Windows) — корневой сертификат СТО
  (только открытая часть — её можно раздавать; ключ остаётся на компьютере СТО)."""
import socket

from fastapi import APIRouter, Depends, Request
from fastapi.responses import FileResponse, HTMLResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import APP_TITLE, DATA_DIR, HTTPS, SERVER
from ..db import get_db
from ..models import Branch
from ..services import settings as st
from ..web import Ctx, accent_style, get_ctx, templates

router = APIRouter()


def lan_urls(request: Request) -> list[str]:
    """Адреса CRM в Wi-Fi СТО (как внизу «Настроек»)."""
    from ..services import tls
    port = request.url.port or (443 if request.url.scheme == "https" else 80)
    return [f"{request.url.scheme}://{ip}:{port}" for ip in tls.local_ips()]


def qr_svg(text: str) -> str:
    import qrcode
    import qrcode.image.svg
    img = qrcode.make(text, image_factory=qrcode.image.svg.SvgPathImage, box_size=10, border=2)
    return img.to_string(encoding="unicode")


def _device(request: Request) -> str:
    ua = request.headers.get("user-agent", "")
    if "iPhone" in ua or "iPad" in ua or ("Macintosh" in ua and "Mobile" in ua):
        return "ios"
    if "Android" in ua:
        return "android"
    return "pc"


@router.get("/settings/connect")
def connect_admin(ctx: Ctx = Depends(get_ctx)):
    ctx.need("settings.access")
    urls = lan_urls(ctx.request)
    main = urls[0] if urls else f"{ctx.request.url.scheme}://{socket.gethostname()}:{ctx.request.url.port}"
    return ctx.render("settings/connect.html", title="Подключить телефон или компьютер", https=HTTPS,
                      urls=urls, main=main, qr=qr_svg(main + "/connect"),
                      tls_dir=str(DATA_DIR / "tls"), app_title=APP_TITLE,   # 10.12.2026: у Pro — своя папка и группа
                      server=SERVER)


@router.get("/connect", response_class=HTMLResponse)
def connect_public(request: Request, db: Session = Depends(get_db), d: str = ""):
    branch = db.scalar(select(Branch))
    branding = st.get(db, branch.id, "branding") if branch else {"name": "CRM СТО"}
    dev = d if d in ("ios", "android", "pc") else _device(request)
    return templates.TemplateResponse(request, "connect.html", {
        "branding": branding, "accent": accent_style(branding.get("accent", "blue")), "https": HTTPS,
        "dev": dev, "home": str(request.base_url).rstrip("/")})


def _ca_file(name: str):
    from ..services import tls
    if not HTTPS:
        return None
    tls.ensure()
    f = tls.folder() / name
    return f if f.exists() else None


# ---------------------------------------------------------------- приложение на экране (09.12.2026, шаг 4)
def _static(name: str):
    from ..config import ROOT
    return ROOT / "app" / "static" / "icons" / name


def _icon_tag(db: Session) -> str:
    """Свой значок из «Настройки → Оформление» (метка) или пусто — стандартный «СТО»."""
    branch = db.scalar(select(Branch))
    return (st.get(db, branch.id, "branding").get("app_icon") or "") if branch else ""


def _icon(db: Session, own: str, default: str, media: str):
    from ..services import app_icon
    p = app_icon.path_for(_icon_tag(db), own) or _static(default)
    return FileResponse(p, media_type=media, headers={"Cache-Control": "no-cache"})


@router.get("/apple-touch-icon.png")
@router.get("/apple-touch-icon-precomposed.png")
def apple_icon(db: Session = Depends(get_db)):
    """iPhone сам просит значок по этим адресам («На экран „Домой“»): квадрат, углы скругляет iPhone."""
    return _icon(db, "sto-180.png", "sto-180.png", "image/png")


@router.get("/favicon.ico")
def favicon(db: Session = Depends(get_db)):
    return _icon(db, "crm.ico", "favicon.ico", "image/x-icon")


@router.get("/app-icon/{size}.png")
def app_icon_png(size: int, db: Session = Depends(get_db)):
    """Значок приложения 192 / 512 (Android, «паспорт приложения»)."""
    if size not in (192, 512):
        size = 512
    return _icon(db, f"sto-{size}.png", f"sto-{size}.png", "image/png")


@router.get("/manifest.webmanifest")
def manifest(db: Session = Depends(get_db)):
    """«Паспорт приложения»: имя и значок на экране телефона, открывается на весь экран (без адресной строки)."""
    from fastapi.responses import JSONResponse
    branch = db.scalar(select(Branch))
    name = (st.get(db, branch.id, "branding").get("name") if branch else "") or "CRM СТО"
    return JSONResponse({
        "name": f"CRM · {name}", "short_name": name[:12], "start_url": "/", "scope": "/", "display": "standalone",
        "background_color": "#ffffff", "theme_color": "#007aff", "lang": "ru",
        "icons": [{"src": f"/app-icon/192.png?v={_icon_tag(db) or 'std'}", "sizes": "192x192", "type": "image/png"},
                  {"src": f"/app-icon/512.png?v={_icon_tag(db) or 'std'}", "sizes": "512x512", "type": "image/png"},
                  {"src": f"/app-icon/512.png?v={_icon_tag(db) or 'std'}", "sizes": "512x512", "type": "image/png",
                   "purpose": "maskable"}],
    }, media_type="application/manifest+json")


SW = """// CRM СТО: служебный скрипт, чтобы Android предлагал «Установить приложение».
// Ничего не запоминает (страницы всегда свежие с компьютера СТО) — просто пропускает запросы.
self.addEventListener('install', function () { self.skipWaiting(); });
self.addEventListener('activate', function (e) { e.waitUntil(self.clients.claim()); });
self.addEventListener('fetch', function () {});
"""


@router.get("/sw.js")
def service_worker():
    from fastapi.responses import Response
    return Response(SW, media_type="application/javascript", headers={"Cache-Control": "no-cache"})


@router.get("/connect/sto.mobileconfig")
def connect_ios():
    f = _ca_file("sto.mobileconfig")
    if not f:
        return HTMLResponse("Шифрование не включено — сертификат не нужен.", status_code=404)
    return FileResponse(f, media_type="application/x-apple-aspen-config", filename="CRM-STO.mobileconfig")


@router.get("/connect/crm-sto.crt")
def connect_crt():
    f = _ca_file("ca.der")
    if not f:
        return HTMLResponse("Шифрование не включено — сертификат не нужен.", status_code=404)
    return FileResponse(f, media_type="application/x-x509-ca-cert", filename="crm-sto.crt")
