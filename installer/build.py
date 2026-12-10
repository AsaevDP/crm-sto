"""Сборка установщиков CRM СТО для Windows (09.12.2026).

Запуск (из папки проекта):  .venv\\Scripts\\python installer\\build.py            — оба установщика
                            .venv\\Scripts\\python installer\\build.py win10      — только Windows 10/11
                            .venv\\Scripts\\python installer\\build.py win7       — только Windows 7/8
                            … --no-setup — только папка программы (без Setup.exe)
                            … http | https — только без шифрования / только с шифрованием
Результат (09.12.2026 — два комплекта для флешки):
  installer/out/Для Windows без шифрования/CRM-STO-Setup-<версия>-Win10-11.exe, …-Win7-8.exe
  installer/out/Для Windows с шифрованием/CRM-STO-Setup-<версия>-Win10-11-HTTPS.exe, …-Win7-8-HTTPS.exe
  (+ в каждом — браузер Supermium и обновления Windows 7). Программа в них одна, разница — в установщике.

Нужно один раз (installer/tools, в git не попадает):
  Windows 10/11: python-3.11.9-embed-amd64.zip (python.org), WinSW.NET461.exe (github.com/winsw);
  Windows 7/8:   python-3.11.18-embed-win32.zip (github.com/adang1345/PythonWin7 — неофициальный Python 3.11 для
                 Windows 7, 32-разрядный: работает и на 32-, и на 64-разрядной Windows), WinSW.NET2.exe и WinSW.NET4.exe
                 (служба под тот .NET, что есть: в Windows 7 — 3.5, в Windows 8 — 4.5),
                 win7-wheels/pydantic-1.10.*.whl (старая pydantic без скомпилированных частей — новая на Windows 7
                 не запускается; CRM pydantic напрямую не использует, её берёт FastAPI);
  inno/ISCC.exe или обычная установка Inno Setup 7.

Что внутри (папка installer/build/<цель>/CRM-STO = будущая C:\\Program Files\\CRM-STO):
  python/   — встроенный Python 3.11 + библиотеки из .venv (без тестовых: pytest, httpx…)
  app/      — программа CRM
  service/  — служба Windows (WinSW + настройки), «Откатить обновление», значок
  VERSION   — номер версии
"""
import os
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HERE = ROOT / "installer"
TOOLS = HERE / "tools"
OUT = HERE / "out"
SITE = ROOT / ".venv" / "Lib" / "site-packages"

TARGETS = {
    "win10": {"label": "Win10-11", "py": TOOLS / "python-3.11.9-embed-amd64.zip",
              "winsw": {"CRM-STO-service.exe": TOOLS / "WinSW.NET461.exe"}},
    # Windows 7 / 8 / 8.1: 32-разрядный Python 3.11 для Windows 7; служба — две версии, установщик ставит подходящую
    "win7": {"label": "Win7-8", "py": TOOLS / "python-3.11.18-embed-win32.zip",
             "winsw": {"winsw-net4.exe": TOOLS / "WinSW.NET4.exe", "winsw-net2.exe": TOOLS / "WinSW.NET2.exe"}},
    # 10.12.2026: версия Pro — Windows 10/11, внутри ещё PostgreSQL (bin, lib, share — без pgAdmin и справки)
    "pro": {"label": "Win10-11", "py": TOOLS / "python-3.11.9-embed-amd64.zip",
            "winsw": {"CRM-STO-service.exe": TOOLS / "WinSW.NET461.exe"},
            "pg": TOOLS / "postgresql-18.7-3-windows-x64-binaries.zip"},
}
PG_KEEP = ("pgsql/bin/", "pgsql/lib/", "pgsql/share/")
# драйвер PostgreSQL нужен только Pro
SKIP_LITE = re.compile(r"^(psycopg|psycopg_binary|psycopg_c)([-_.].*)?$", re.I)
# Только для тестов и разработки — в установщик не кладём
SKIP_PKGS = re.compile(r"^(pytest|_pytest|pluggy|iniconfig|pip|setuptools|wheel|_distutils_hack|httpx|httpcore|"
                       r"certifi|distutils-precedence\.pth|py\.py|"
                       r"docx|python_docx|lxml)([-_.].*)?$", re.I)   # 10.12.2026: Word для инструкций — только разработчику
# Windows 7: новые pydantic (pydantic_core — Rust) и greenlet там не запускаются — заменяем / убираем
SKIP_WIN7 = re.compile(r"^(pydantic|pydantic_core|annotated_types|typing_inspection|greenlet)([-_.].*)?$", re.I)


def _iscc() -> Path:
    """Inno Setup: своя папка installer/tools/inno или обычная установка («Далее, Далее, Готово»)."""
    for p in (TOOLS / "inno",
              Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Inno Setup 7",
              Path(os.environ.get("ProgramFiles", "")) / "Inno Setup 7",
              Path(os.environ.get("ProgramFiles(x86)", "")) / "Inno Setup 7",
              Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Inno Setup 6",
              Path(os.environ.get("ProgramFiles(x86)", "")) / "Inno Setup 6"):
        if (p / "ISCC.exe").exists():
            return p / "ISCC.exe"
    return TOOLS / "inno" / "ISCC.exe"


def version() -> str:
    text = (ROOT / "app" / "version.py").read_text(encoding="utf-8")
    return re.search(r'VERSION = "([^"]+)"', text).group(1)


def _ignore(_dir, names):   # чужие .pyc из .venv не берём — compileall сделает свои (precompile)
    return [n for n in names if n in ("__pycache__",) or n.endswith((".pyc", ".pyo"))]


def build_dir(target: str) -> Path:
    return HERE / "build" / target / "CRM-STO"


def build_tree(target: str) -> str:
    t = TARGETS[target]
    ver = version()
    for need in [t["py"], *t["winsw"].values(), *([t["pg"]] if "pg" in t else [])]:
        if not need.exists():
            sys.exit(f"Нет файла {need} — см. начало build.py")
    build = build_dir(target)
    if build.parent.exists():
        shutil.rmtree(build.parent)
    build.mkdir(parents=True)
    # 1) Python: встроенный пакет + путь к библиотекам и к программе
    py = build / "python"
    with zipfile.ZipFile(t["py"]) as z:
        z.extractall(py)
    pth = next(py.glob("python3*._pth"))
    pth.write_text("python311.zip\n.\nLib\\site-packages\n..\nimport site\n", encoding="utf-8")
    # 2) библиотеки из .venv (кроме тестовых; для Windows 7 — без скомпилированных частей)
    dst = py / "Lib" / "site-packages"
    dst.mkdir(parents=True)
    for item in SITE.iterdir():
        if SKIP_PKGS.match(item.name) or item.name == "__pycache__":
            continue
        if target == "win7" and SKIP_WIN7.match(item.name):
            continue
        if target != "pro" and SKIP_LITE.match(item.name):
            continue
        if item.is_dir():
            shutil.copytree(item, dst / item.name, ignore=_ignore)
        else:
            shutil.copy2(item, dst / item.name)
    if target == "win7":
        wheels = sorted((TOOLS / "win7-wheels").glob("pydantic-1.10*.whl"))
        if not wheels:
            sys.exit("Нет installer/tools/win7-wheels/pydantic-1.10*.whl — см. начало build.py")
        with zipfile.ZipFile(wheels[-1]) as z:
            z.extractall(dst)
        # скомпилированные ускорители (MarkupSafe, SQLAlchemy) — 64-разрядные, в 32-разрядном Python не загрузятся;
        # без них библиотеки сами работают на обычном Python (чуть медленнее, для СТО незаметно)
        for pyd in dst.rglob("*.pyd"):
            pyd.unlink()
    # 3) программа
    shutil.copytree(ROOT / "app", build / "app", ignore=_ignore)
    (build / "VERSION").write_text(ver, encoding="utf-8")
    # 4) служба, «Откатить обновление», значок
    svc = build / "service"
    svc.mkdir()
    for name, src in t["winsw"].items():
        shutil.copy2(src, svc / name)
    xml = (HERE / "service" / "CRM-STO-service.xml").read_text(encoding="utf-8")
    if not xml.isascii() or "__PORT__" not in xml or "__HTTPS__" not in xml:   # установщик правит как простой текст
        sys.exit("CRM-STO-service.xml: только латиница и метки __PORT__, __HTTPS__")
    if target == "pro":   # своя служба и папка данных, запуск после базы PostgreSQL
        xml = (xml.replace("<id>CRM-STO</id>", "<id>CRM-STO-Pro</id>").replace("<name>CRM STO</name>", "<name>CRM STO Pro</name>")
               .replace("%ProgramData%\\CRM-STO", "%ProgramData%\\CRM-STO-Pro")
               .replace("<startmode>", "<env name=\"CRM_EDITION\" value=\"pro\"/>\n  <depend>CRM-STO-PG</depend>\n  <startmode>"))
        if "<id>CRM-STO-Pro</id>" not in xml or "<depend>CRM-STO-PG</depend>" not in xml:
            sys.exit("CRM-STO-service.xml: не получилось сделать вариант Pro")
    (svc / "CRM-STO-service.xml").write_text(xml, encoding="ascii")
    # 09.12.2026: .bat — только латиница и концы строк CRLF, иначе cmd.exe читает файл кусками (первая версия сломалась)
    for name in ("rollback.bat", "reset-admin.bat", "restore.bat"):
        bat = (HERE / "service" / name).read_text(encoding="utf-8")
        if not bat.isascii():
            sys.exit(f"{name}: только латиница — русский текст в app/*.py")
        if target == "pro":   # 10.12.2026: папка данных Pro и «это Pro»
            bat = bat.replace("%ProgramData%\\CRM-STO\"", "%ProgramData%\\CRM-STO-Pro\"").replace(
                "set PYTHONUTF8=1", "set CRM_EDITION=pro\nset PYTHONUTF8=1")
            if "CRM-STO-Pro" not in bat:
                sys.exit(f"{name}: не получилось сделать вариант Pro")
        (svc / name).write_bytes(bat.replace("\r\n", "\n").replace("\n", "\r\n").encode("ascii"))
    if "pg" in t:   # PostgreSQL: только программы и их файлы
        with zipfile.ZipFile(t["pg"]) as z:
            for m in z.infolist():
                n = m.filename.replace("\\", "/")
                if n.startswith(PG_KEEP) and not n.endswith((".lib", ".pdb")) and not m.is_dir():
                    out = build / n
                    out.parent.mkdir(parents=True, exist_ok=True)
                    with z.open(m) as src, open(out, "wb") as dst_f:
                        shutil.copyfileobj(src, dst_f)
        if not (build / "pgsql" / "bin" / "postgres.exe").exists():
            sys.exit("В архиве PostgreSQL нет pgsql/bin/postgres.exe")
    sys.path.insert(0, str(HERE))
    import make_icon
    make_icon.make(svc / "crm.ico")   # значок ярлыков «СТО»
    return ver


def precompile(target: str) -> None:
    """09.12.2026: файлы CRM в быстрый вид (.pyc) — при сборке, тем же встроенным Python."""
    build = build_dir(target)
    subprocess.run([str(build / "python" / "python.exe"), "-m", "compileall", "-q", "-j", "0", "app",
                    "python\\Lib\\site-packages"], cwd=build, check=True)


def smoke(target: str) -> None:
    """Встроенный Python видит библиотеки и программу; CRM целиком загружается (import app.main)."""
    build = build_dir(target)
    env = {**os.environ, "CRM_DATA_DIR": str(HERE / "build" / target / "smoke-data"), "CRM_PROD": "1"}
    r = subprocess.run([str(build / "python" / "python.exe"), "-c",
                        ("import psycopg, app.pro_setup, app.to_pro; " if target == "pro" else "") +
                        "import struct, pydantic, app.main, app.version as v; "
                        "print(v.VERSION, struct.calcsize('P') * 8, 'бит, pydantic', pydantic.VERSION)"],
                       cwd=build, capture_output=True, text=True, env=env, encoding="utf-8")
    if r.returncode != 0:
        sys.exit(f"[{target}] встроенный Python не запускает CRM:\n" + r.stderr[-3000:])
    print(f"[{target}] проверка сборки: версия {r.stdout.strip()}")


# 09.12.2026 (брат): два комплекта для флешки — каждый в своей папке installer/out
# 10.12.2026: брат переименовал папки Lite («… Lite»); Pro — своя папка, всегда с шифрованием
KITS = {"http": "Для Windows без шифрования Lite", "https": "Для Windows с шифрованием Lite", "pro": "Для Windows 10-11 Pro"}
# что ещё кладём в каждый комплект (из папки «без шифрования», где они лежат с первого раза)
KIT_EXTRAS = ("Браузер-Supermium-для-Win7-8.exe", "Обновление-Windows7-32-бит-KB3063858.msu",
              "Обновление-Windows7-64-бит-KB3063858.msu")


def compile_setup(target: str, ver: str, kit: str) -> Path:
    iscc = _iscc()
    if not iscc.exists():
        sys.exit("Нет Inno Setup — установите installer/tools/innosetup-7.1.1-x64.exe (Далее → Далее → Готово)")
    (OUT / KITS[kit]).mkdir(parents=True, exist_ok=True)
    label = TARGETS[target]["label"]
    args = [str(iscc), f"/DAppVer={ver}", f"/DBuildDir={build_dir(target)}", f"/DTarget={label}"]
    if target == "win7":
        args.append("/DWin7")
    if kit in ("https", "pro"):
        args.append("/DHttps")
    if kit == "pro":
        args.append("/DPro")
    r = subprocess.run(args + [str(HERE / "crm-sto.iss")], cwd=HERE, capture_output=True, text=True,
                       encoding="cp866", errors="replace")
    if r.returncode != 0:
        sys.exit(f"[{target}/{kit}] Inno Setup:\n" + (r.stdout + r.stderr)[-3000:])
    for extra in (KIT_EXTRAS if kit != "pro" else ()):   # браузер и обновления Windows 7 — в комплекты Lite
        src, dst = OUT / KITS["http"] / extra, OUT / KITS[kit] / extra
        if src.exists() and not dst.exists():
            shutil.copy2(src, dst)
    if kit == "pro":
        return OUT / KITS[kit] / f"CRM-STO-Pro-Setup-{ver}-{label}.exe"
    return OUT / KITS[kit] / f"CRM-STO-Setup-{ver}-{label}{'-HTTPS' if kit == 'https' else ''}.exe"


if __name__ == "__main__":
    if "server" in sys.argv[1:]:   # 10.12.2026: версия для сервера (Ubuntu) — installer/build_server.py
        sys.path.insert(0, str(HERE))
        import build_server
        build_server.build()
        sys.exit(0)
    targets =[a for a in sys.argv[1:] if a in TARGETS] or list(TARGETS)
    lite_kits = [a for a in sys.argv[1:] if a in ("http", "https")] or ["http", "https"]
    for tg in targets:
        kits = ["pro"] if tg == "pro" else lite_kits
        v = build_tree(tg)
        precompile(tg)
        smoke(tg)
        if "--no-setup" in sys.argv:
            print(f"[{tg}] папка программы собрана:", build_dir(tg))
            continue
        for kit in kits:
            print(f"[{tg}/{kit}] готово:", compile_setup(tg, v, kit))
